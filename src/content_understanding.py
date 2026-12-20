"""Azure Content Understanding GA（`api-version=2025-11-01`）の共通非同期クライアント。

- `prebuilt-layout:analyzeBinary` へ PDF / PNG / JPEG のバイナリを送り、`202 Accepted` の `Operation-Location` を
  ポーリングして解析結果を取得する（`200 OK` の同期応答にもフォールバック対応）。
- 認証は DefaultAzureCredential（`https://cognitiveservices.azure.com/.default`）のみ。API キーは使わない。
- SSRF 防御: `Operation-Location` はスキーム `https`・ホスト名・ポートが設定済み endpoint と厳密一致し、パスが
  endpoint 配下の `/contentunderstanding/` である URL だけを追跡する。HTTP リダイレクトは一切追跡しない。
- 解析結果は `content_understanding_to_workbench_text` でワークベンチの表形式（`[表 N]` + `セル | セル` 行）へ
  正規化する。結合セル（rowspan / colspan）は上限付きで論理グリッドへ展開し、HTML タグの残骸・スクリプト・制御文字は
  除去し、応答本文やトークンはログへ出さない。
- トークン取得・解析要求の POST・結果のポーリングは共通の期限（`timeout_seconds`）で打ち切る。
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Literal, Protocol, TypeVar
from urllib.parse import urlsplit

from azure.core.exceptions import ClientAuthenticationError

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

API_VERSION = "2025-11-01"
DEFAULT_ANALYZER_ID = "prebuilt-layout"
TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"
SUPPORTED_CONTENT_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
DEFAULT_TIMEOUT_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 1.0
MAX_POLL_ATTEMPTS = 120
MAX_INPUT_BYTES = 50 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_OUTPUT_TEXT_CHARS = 500_000
_MAX_TIMEOUT_SECONDS = 300.0
_HTTP_REQUEST_TIMEOUT_SECONDS = 30.0
_MAX_MARKDOWN_CHARS = 2_000_000
_MAX_CONTENTS = 20
_MAX_TABLE_ROWS = 2_000
_MAX_TABLE_COLS = 100
# 結合セル（rowspan / colspan）を論理グリッドへ展開する際のセル数上限（表 1 つ・解析結果全体。DoS 防止）
_MAX_TABLE_GRID_CELLS = 50_000
_MAX_TOTAL_GRID_CELLS = 400_000
_MAX_OPERATION_LOCATION_CHARS = 2_048
_CONTENT_TYPE_ALIASES = {"image/jpg": "image/jpeg", "application/x-pdf": "application/pdf"}
_ANALYZER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TRANSIENT_POLL_STATUSES = frozenset({408, 429, 500, 502, 503, 504})

ContentUnderstandingStatus = Literal["completed", "empty", "unavailable", "failed"]


@dataclass(frozen=True)
class ContentUnderstandingResult:
    """Content Understanding 解析の結果（`error` は応答本文を含まない短いエラーコード）。

    `extracted_page_count` は実際に文字を抽出できたページ数（ページごとの OCR 結果から数える。空ページは含めない）。
    None は未算出（呼び出し側が本文のページ見出しから控えめに数える）。
    """

    text: str
    page_count: int
    table_count: int
    extracted_units: int
    status: ContentUnderstandingStatus
    elapsed_ms: int
    error: str | None = None
    extracted_page_count: int | None = None


@dataclass(frozen=True)
class NormalizedContent:
    """解析結果をワークベンチの本文形式へ正規化した結果。"""

    text: str
    page_count: int
    table_count: int
    extracted_units: int
    extracted_page_count: int


class ContentUnderstandingError(Exception):
    """解析失敗を短いエラーコードで表す内部例外。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UnsafeOperationLocationError(ValueError):
    """`Operation-Location` が設定済み endpoint と同一オリジンの解析結果 URL ではない。"""


class _TokenCredential(Protocol):
    def get_token(self, *scopes: str) -> object: ...


@dataclass(frozen=True)
class _Endpoint:
    base_url: str
    host: str
    port: int
    path_prefix: str


@dataclass(frozen=True)
class _HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


# ---------------------------------------------------------------------------
# URL 検証（SSRF 防御）
# ---------------------------------------------------------------------------

_UNSAFE_URL_CHARS_RE = re.compile(r"[\s\\\x00-\x1f\x7f]")


def _parse_endpoint(endpoint: str) -> _Endpoint:
    """設定済み endpoint を検証し、`https://host[:port][/prefix]` の基底 URL に正規化する。"""
    candidate = (endpoint or "").strip()
    if not candidate or len(candidate) > _MAX_OPERATION_LOCATION_CHARS or _UNSAFE_URL_CHARS_RE.search(candidate):
        raise ValueError("Content Understanding endpoint が不正です")
    parts = urlsplit(candidate)
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() != "https" or not host or not host.isascii():
        raise ValueError("Content Understanding endpoint は https のホスト名である必要があります")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise ValueError("Content Understanding endpoint に資格情報・クエリ・フラグメントは指定できません")
    port = parts.port or 443
    path_prefix = parts.path.rstrip("/")
    netloc = host if port == 443 else f"{host}:{port}"
    return _Endpoint(base_url=f"https://{netloc}{path_prefix}", host=host, port=port, path_prefix=path_prefix)


def validate_operation_location(operation_location: str, endpoint: str) -> str:
    """`Operation-Location` が設定済み endpoint と同一オリジンの解析結果 URL であることを検証して返す。

    スキーム `https`・ホスト名・ポートの厳密一致と、endpoint 配下の `/contentunderstanding/` パスであることを要求し、
    資格情報付き URL・フラグメント・相対パス区切り（`.` / `..`・エンコード済みスラッシュ）・制御文字を含む URL を拒否する。
    一致しない場合は `UnsafeOperationLocationError`（`ValueError` のサブクラス）を送出する。
    """
    base = _parse_endpoint(endpoint)
    candidate = (operation_location or "").strip()
    if not candidate:
        raise UnsafeOperationLocationError("Operation-Location がありません")
    if len(candidate) > _MAX_OPERATION_LOCATION_CHARS or _UNSAFE_URL_CHARS_RE.search(candidate):
        raise UnsafeOperationLocationError("Operation-Location に不正な文字が含まれています")
    parts = urlsplit(candidate)
    if parts.scheme.lower() != "https":
        raise UnsafeOperationLocationError("Operation-Location のスキームが https ではありません")
    if parts.username is not None or parts.password is not None:
        raise UnsafeOperationLocationError("Operation-Location に資格情報を含めることはできません")
    host = parts.hostname or ""
    if not host.isascii() or host.lower() != base.host:
        raise UnsafeOperationLocationError("Operation-Location のホストが設定済み endpoint と一致しません")
    try:
        port = parts.port or 443
    except ValueError as exc:
        raise UnsafeOperationLocationError("Operation-Location のポートが不正です") from exc
    if port != base.port:
        raise UnsafeOperationLocationError("Operation-Location のポートが設定済み endpoint と一致しません")
    if parts.fragment:
        raise UnsafeOperationLocationError("Operation-Location にフラグメントを含めることはできません")
    path = parts.path
    lowered_path = path.lower()
    if not path.startswith(f"{base.path_prefix}/contentunderstanding/"):
        raise UnsafeOperationLocationError("Operation-Location のパスが Content Understanding の解析結果ではありません")
    if any(segment in {".", ".."} for segment in path.split("/")) or "%2e" in lowered_path or "%2f" in lowered_path:
        raise UnsafeOperationLocationError("Operation-Location のパスに相対参照が含まれています")
    return candidate


# ---------------------------------------------------------------------------
# HTTP（リダイレクト非追跡）
# ---------------------------------------------------------------------------


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """3xx を追跡せず HTTPError として呼び出し側へ返す（検証済み URL 以外へ到達させない）。"""

    def redirect_request(
        self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _send_request(method: str, url: str, *, headers: dict[str, str], data: bytes | None, timeout: float) -> _HttpResponse:
    """https の URL にだけ HTTP 要求を送り、ステータス・ヘッダー（小文字キー）・本文（上限付き）を返す。"""
    if urlsplit(url).scheme.lower() != "https":
        raise ContentUnderstandingError("insecure_url")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            status = int(response.status)
            response_headers = {key.lower(): value for key, value in response.headers.items()}
    except urllib.error.HTTPError as exc:
        error_headers = {key.lower(): value for key, value in (exc.headers.items() if exc.headers else [])}
        exc.close()
        return _HttpResponse(status=int(exc.code), headers=error_headers, body=b"")
    if len(body) > MAX_RESPONSE_BYTES:
        raise ContentUnderstandingError("response_too_large")
    return _HttpResponse(status=status, headers=response_headers, body=body)


def _decode_json(body: bytes) -> dict:
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ContentUnderstandingError("invalid_response")
    return payload


def _remaining_seconds(deadline: float) -> float:
    """共通の期限までの残り秒数（期限切れは timeout）。"""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ContentUnderstandingError("timeout")
    return remaining


async def _call_with_deadline(func: Callable[..., _T], *args: object, deadline: float, **kwargs: object) -> _T:
    """ブロッキング処理（トークン取得・HTTP 要求）をワーカースレッドで実行し、共通の期限までに終わらなければ timeout とする。

    トークン取得・解析要求の POST・結果のポーリングをすべて同じ `deadline` で制限し、どの段階の遅延でも
    `timeout_seconds` を超えて待たない。
    """
    remaining = _remaining_seconds(deadline)
    try:
        return await asyncio.wait_for(asyncio.to_thread(func, *args, **kwargs), timeout=remaining)
    except TimeoutError as exc:
        raise ContentUnderstandingError("timeout") from exc


async def _acquire_token(credential: _TokenCredential | None, *, deadline: float) -> str:
    if credential is None:
        from src.agent_client import get_shared_credential

        credential = get_shared_credential()
    token = await _call_with_deadline(credential.get_token, TOKEN_SCOPE, deadline=deadline)
    value = getattr(token, "token", "")
    if not isinstance(value, str) or not value:
        raise ContentUnderstandingError("authentication_failed")
    return value


def _normalize_content_type(content_type: str) -> str:
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    return _CONTENT_TYPE_ALIASES.get(normalized, normalized)


def _payload_status(payload: dict) -> str:
    return str(payload.get("status") or "").strip().lower()


def _has_result(payload: dict) -> bool:
    return isinstance(payload.get("result"), dict) or isinstance(payload.get("contents"), list)


async def _poll_operation(
    operation_location: str,
    *,
    headers: dict[str, str],
    deadline: float,
    poll_interval: float,
) -> dict:
    """`Operation-Location` を期限・回数の上限付きでポーリングし、成功した解析結果を返す。"""
    for _attempt in range(MAX_POLL_ATTEMPTS):
        remaining = _remaining_seconds(deadline)
        if poll_interval > 0:
            await asyncio.sleep(min(poll_interval, remaining))
        remaining = _remaining_seconds(deadline)
        response = await _call_with_deadline(
            _send_request,
            "GET",
            operation_location,
            headers=headers,
            data=None,
            timeout=min(_HTTP_REQUEST_TIMEOUT_SECONDS, remaining),
            deadline=deadline,
        )
        if response.status in _TRANSIENT_POLL_STATUSES:
            continue
        if response.status != 200:
            raise ContentUnderstandingError(f"http_{response.status}")
        payload = _decode_json(response.body)
        status = _payload_status(payload)
        if status == "succeeded":
            return payload
        if status in {"failed", "canceled", "cancelled"}:
            raise ContentUnderstandingError(f"analysis_{'canceled' if status.startswith('cancel') else 'failed'}")
    raise ContentUnderstandingError("timeout")


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _failed(started: float, code: str) -> ContentUnderstandingResult:
    return ContentUnderstandingResult(
        text="", page_count=0, table_count=0, extracted_units=0, status="failed", elapsed_ms=_elapsed_ms(started), error=code
    )


async def analyze_binary_with_content_understanding(
    raw: bytes,
    *,
    content_type: str,
    endpoint: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    analyzer_id: str = DEFAULT_ANALYZER_ID,
    poll_interval_seconds: float | None = None,
    credential: _TokenCredential | None = None,
) -> ContentUnderstandingResult:
    """PDF / PNG / JPEG を Content Understanding GA の `analyzeBinary` で解析し、ワークベンチ形式の本文を返す。

    - `endpoint` 省略時は設定 `CONTENT_UNDERSTANDING_ENDPOINT` を使い、未設定なら `status="unavailable"` を返す。
    - 失敗（認証・HTTP エラー・SSRF 検証違反・タイムアウト・不正応答）は例外を送出せず `status="failed"` と短い
      エラーコードを返す。解析成功でも本文が空なら `status="empty"`。
    """
    started = time.monotonic()
    if endpoint is None:
        from src.config import get_settings

        endpoint = str(get_settings().get("content_understanding_endpoint", "") or "")
    if not endpoint.strip():
        return ContentUnderstandingResult(
            text="", page_count=0, table_count=0, extracted_units=0, status="unavailable", elapsed_ms=_elapsed_ms(started)
        )

    normalized_type = _normalize_content_type(content_type)
    if normalized_type not in SUPPORTED_CONTENT_TYPES:
        return _failed(started, "unsupported_content_type")
    if not _ANALYZER_ID_RE.match(analyzer_id or ""):
        return _failed(started, "invalid_analyzer_id")
    if not raw:
        return _failed(started, "empty_input")
    if len(raw) > MAX_INPUT_BYTES:
        return _failed(started, "input_too_large")
    try:
        base = _parse_endpoint(endpoint)
    except ValueError:
        return _failed(started, "invalid_endpoint")

    timeout = min(max(float(timeout_seconds), 0.1), _MAX_TIMEOUT_SECONDS)
    poll_interval = POLL_INTERVAL_SECONDS if poll_interval_seconds is None else max(float(poll_interval_seconds), 0.0)
    deadline = started + timeout
    analyze_url = f"{base.base_url}/contentunderstanding/analyzers/{analyzer_id}:analyzeBinary?api-version={API_VERSION}"

    try:
        token = await _acquire_token(credential, deadline=deadline)
        auth_headers = {"Authorization": f"Bearer {token}"}
        response = await _call_with_deadline(
            _send_request,
            "POST",
            analyze_url,
            headers={**auth_headers, "Content-Type": normalized_type},
            data=raw,
            timeout=min(_HTTP_REQUEST_TIMEOUT_SECONDS, _remaining_seconds(deadline)),
            deadline=deadline,
        )
        operation_location = response.headers.get("operation-location", "")
        if response.status == 200:
            payload = _decode_json(response.body)
            status = _payload_status(payload)
            if status in {"failed", "canceled", "cancelled"}:
                raise ContentUnderstandingError(f"analysis_{'canceled' if status.startswith('cancel') else 'failed'}")
            if not (_has_result(payload) and status in {"", "succeeded"}):
                if not operation_location:
                    raise ContentUnderstandingError("invalid_response")
                payload = await _poll_operation(
                    validate_operation_location(operation_location, endpoint),
                    headers=auth_headers,
                    deadline=deadline,
                    poll_interval=poll_interval,
                )
        elif response.status == 202:
            payload = await _poll_operation(
                validate_operation_location(operation_location, endpoint),
                headers=auth_headers,
                deadline=deadline,
                poll_interval=poll_interval,
            )
        elif 300 <= response.status < 400:
            raise ContentUnderstandingError("unexpected_redirect")
        else:
            raise ContentUnderstandingError(f"http_{response.status}")
        normalized = normalize_content_understanding_result(payload)
    except UnsafeOperationLocationError:
        logger.warning("Content Understanding の Operation-Location が endpoint と一致しないため追跡を拒否しました")
        return _failed(started, "invalid_operation_location")
    except ContentUnderstandingError as exc:
        logger.warning("Content Understanding 解析に失敗しました: %s", exc.code)
        return _failed(started, exc.code)
    except ClientAuthenticationError:
        logger.warning("Content Understanding のトークン取得に失敗しました")
        return _failed(started, "authentication_failed")
    except TimeoutError:
        logger.warning("Content Understanding 要求がタイムアウトしました")
        return _failed(started, "timeout")
    except urllib.error.URLError as exc:
        logger.warning("Content Understanding への接続に失敗しました: %s", type(exc).__name__)
        return _failed(started, "network_error")
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("Content Understanding の応答を解釈できませんでした")
        return _failed(started, "invalid_response")
    except (ImportError, OSError, ValueError) as exc:
        logger.warning("Content Understanding 解析をスキップしました: %s", type(exc).__name__)
        return _failed(started, "request_failed")
    except Exception as exc:
        logger.warning("Content Understanding 解析で予期しないエラー: %s", type(exc).__name__)
        return _failed(started, "unexpected_error")

    return ContentUnderstandingResult(
        text=normalized.text,
        page_count=normalized.page_count,
        table_count=normalized.table_count,
        extracted_units=normalized.extracted_units,
        status="completed" if normalized.text else "empty",
        elapsed_ms=_elapsed_ms(started),
        extracted_page_count=normalized.extracted_page_count,
    )


# ---------------------------------------------------------------------------
# 解析結果の正規化（ワークベンチの表形式）
# ---------------------------------------------------------------------------

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_DANGEROUS_BLOCK_RE = re.compile(
    r"<(script|style|iframe|object|embed|noscript|template|svg|math)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_DANGEROUS_OPEN_RE = re.compile(r"<(?:script|style|iframe|object|embed|noscript|template|svg|math)\b[^>]*>", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
# GA は `<!-- PageFooter: 本文 -->`、旧形式は `<!-- PageFooter="本文" -->` で出力する
_PAGE_META_RE = re.compile(r'^\s*(PageHeader|PageFooter)\s*(?:=\s*"(.*)"|:\s*(.*?))\s*$', re.DOTALL)
_PAGE_BREAK_RE = re.compile(r"^\s*PageBreak\s*$")
_TABLE_BLOCK_RE = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)
_BREAK_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|figure|figcaption|h[1-6]|li|ul|ol|section|caption|header|footer|blockquote|pre)\b[^>]*>", re.IGNORECASE
)
_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s[^<>]*)?/?>")
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)")
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t\u3000]+")
# 制御文字を先に除去した本文へ差し込むため、原稿の文字列と衝突しない NUL 区切りの目印を使う
_PAGE_BREAK_MARKER = "\n\x00P\x00\n"
_TABLE_MARKER_RE = re.compile(r"\x00T(\d+)\x00")
_SKIPPED_TABLE_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math"})


def _clean_inline_text(value: str) -> str:
    """HTML 実体参照を戻し、タグの残骸・制御文字・連続空白を除去した 1 行のテキストにする。"""
    text = html.unescape(value)
    text = _TAG_RE.sub("", text)
    text = _CONTROL_CHARS_RE.sub("", text)
    return _HORIZONTAL_SPACE_RE.sub(" ", text.replace("\r", " ").replace("\n", " ")).strip()


def _clean_cell_text(value: str) -> str:
    # 列区切りの「 | 」と衝突しないよう、セル内の半角縦線は全角へ置き換える
    return _clean_inline_text(value).replace("|", "｜")


class _CellBudget:
    """結合セルの展開で作る論理セル数の上限（解析結果全体で共有し、巨大な rowspan / colspan による DoS を防ぐ）。"""

    __slots__ = ("remaining",)

    def __init__(self, total: int = _MAX_TOTAL_GRID_CELLS) -> None:
        self.remaining = total

    def take(self) -> bool:
        if self.remaining <= 0:
            return False
        self.remaining -= 1
        return True


def _span_value(raw: object, limit: int) -> int:
    """rowspan / colspan の値（数字以外・0 以下は 1。上限で打ち切る）。"""
    if isinstance(raw, bool):
        return 1
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw.strip().isascii() and raw.strip().isdigit():
        value = int(raw.strip()[:6])
    else:
        return 1
    return min(max(value, 1), limit)


class _LogicalGrid:
    """結合セル（rowspan / colspan）を展開した表の論理グリッド（行番号 → 列番号 → セル文字列）。

    結合セルの本文は左上の位置と、rowspan で下へ広がる同じ列（後続行の同じ列へ引き継ぐ）に置き、colspan で右へ
    広がる列は空文字で埋めて列の位置を揃える（見出し・タイトル行の本文を複数列へ重複させない）。
    """

    def __init__(self, budget: _CellBudget) -> None:
        self.cells: dict[int, dict[int, str]] = {}
        # 列見出しの行（HTML の `<thead>` / `<th>` だけの行、`cells[]` の kind が columnHeader だけの行）と、
        # 結合セル（rowspan / colspan > 1）の起点を含む行（多段見出しの親見出しの判定に使う）
        self.header_rows: set[int] = set()
        self.spanned_rows: set[int] = set()
        self._budget = budget
        self._count = 0

    def occupied(self, row: int, col: int) -> bool:
        return col in self.cells.get(row, {})

    def place(self, row: int, col: int, text: str, rowspan: int = 1, colspan: int = 1) -> None:
        if rowspan > 1 or colspan > 1:
            self.spanned_rows.add(row)
        for r in range(row, min(row + rowspan, _MAX_TABLE_ROWS)):
            row_cells = self.cells.setdefault(r, {})
            for c in range(col, min(col + colspan, _MAX_TABLE_COLS)):
                if c in row_cells:
                    continue
                if self._count >= _MAX_TABLE_GRID_CELLS or not self._budget.take():
                    return
                row_cells[c] = text if c == col else ""
                self._count += 1

    def _merge_header_rows(self, indexes: list[int]) -> list[int]:
        """先頭の多段の列見出し行（2 行以上）を列ごとに末端の見出しへ統合した 1 行にし、残す行番号を返す。

        結合した親見出し（「販売条件」）の下に具体的な見出し（「販売価格」「販売状況」）が並ぶ場合は、列ごとに最も下の
        空でない見出しを採用する（縦に結合した「物件ID」等は同じ見出しのため畳み込まれる）。見出しが 1 セルだけの行
        （表のタイトル行）は統合せずタイトル行として残す。親の見出し行に結合セル（rowspan / colspan）がない場合は
        階層見出しではない（全セルが `<th>` の項目・値の表や単位の行）ため統合しない。
        """
        start = 0
        while start < len(indexes) and sum(1 for text in self.cells[indexes[start]].values() if text) <= 1:
            start += 1
        end = start
        while (
            end < len(indexes)
            and indexes[end] in self.header_rows
            and sum(1 for text in self.cells[indexes[end]].values() if text) >= 2
        ):
            end += 1
        block = indexes[start:end]
        if len(block) < 2 or not any(row in self.spanned_rows for row in block[:-1]):
            return indexes
        merged: dict[int, str] = {}
        for col in sorted({c for r in block for c in self.cells[r]}):
            merged[col] = next((self.cells[r][col] for r in reversed(block) if self.cells[r].get(col)), "")
        self.cells[block[0]] = merged
        return [*indexes[:start], block[0], *indexes[end:]]

    def rows(self, *, max_rows: int | None, uniform_width: bool) -> list[str]:
        """論理行を ` | ` 区切りの行へ変換する（`max_rows` 以降の行は rowspan のはみ出しとして捨てる）。

        先頭の多段の列見出し行は列ごとに末端の見出しへ統合した 1 行の列見出しにする（突合側が 2 段目の見出しを
        データ行と誤認しないようにする）。
        """
        indexes = [r for r in sorted(self.cells) if self.cells[r] and (max_rows is None or r < max_rows)]
        if not indexes:
            return []
        indexes = self._merge_header_rows(indexes)
        table_width = max(max(self.cells[r]) for r in indexes) + 1
        lines: list[str] = []
        for r in indexes:
            width = table_width if uniform_width else max(self.cells[r]) + 1
            cells = [self.cells[r].get(c, "") for c in range(width)]
            if any(cells):
                lines.append(" | ".join(cells))
        return lines


class _HtmlTableParser(HTMLParser):
    """`<table>` の `<tr>` / `<th>` / `<td>` を論理グリッドへ展開する（`rowspan` / `colspan` の結合セルを解釈する）。"""

    def __init__(self, budget: _CellBudget) -> None:
        super().__init__(convert_charrefs=False)
        self.grid = _LogicalGrid(budget)
        self.row_count = 0
        self._row: int | None = None
        self._col = 0
        self._cell: list[str] | None = None
        self._span = (1, 1)
        self._skip_depth = 0
        self._in_thead = False
        self._header_cell = False
        # 行番号 → その行の実セルがすべて見出しセル（`<th>` または `<thead>` 内）か
        self._row_header: dict[int, bool] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _SKIPPED_TABLE_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "thead":
            self._in_thead = True
        elif tag in {"tbody", "tfoot"}:
            self._in_thead = False
        if tag == "tr":
            self._finish_row()
            self._start_row()
        elif tag in {"td", "th"}:
            self._finish_cell()
            if self._row is None:
                self._start_row()
            self._cell = []
            self._header_cell = tag == "th" or self._in_thead
            values = {name.lower(): value for name, value in attrs}
            self._span = (
                _span_value(values.get("rowspan"), _MAX_TABLE_ROWS),
                _span_value(values.get("colspan"), _MAX_TABLE_COLS),
            )
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIPPED_TABLE_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in {"td", "th"}:
            self._finish_cell()
        elif tag in {"tr", "table"}:
            self._finish_row()
        elif tag == "thead":
            self._in_thead = False

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and self._cell is not None:
            self._cell.append(data)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.handle_data(f"&#{name};")

    def _start_row(self) -> None:
        # 行数の上限を超えた行は読み捨てる（-1）
        self._row = self.row_count if self.row_count < _MAX_TABLE_ROWS else -1
        self.row_count = min(self.row_count + 1, _MAX_TABLE_ROWS)
        self._col = 0

    def _finish_cell(self) -> None:
        if self._cell is not None and self._row is not None and self._row >= 0:
            text = _clean_cell_text("".join(self._cell))
            col = self._col
            # 上の行の rowspan が占有している列は飛ばして、次の空いている列へ置く
            while col < _MAX_TABLE_COLS and self.grid.occupied(self._row, col):
                col += 1
            rowspan, colspan = self._span
            if col < _MAX_TABLE_COLS:
                self.grid.place(self._row, col, text, rowspan, colspan)
            self._row_header[self._row] = self._row_header.get(self._row, True) and self._header_cell
            self._col = col + colspan
        self._cell = None
        self._span = (1, 1)

    def _finish_row(self) -> None:
        self._finish_cell()
        self._row = None

    def close(self) -> None:
        super().close()
        self._finish_row()

    def table_rows(self) -> list[str]:
        self.grid.header_rows = {row for row, is_header in self._row_header.items() if is_header}
        return self.grid.rows(max_rows=self.row_count, uniform_width=False)


def _html_table_rows(table_html: str, budget: _CellBudget | None = None) -> list[str]:
    parser = _HtmlTableParser(budget or _CellBudget())
    parser.feed(table_html)
    parser.close()
    return parser.table_rows()


def _structured_table_rows(table: object, budget: _CellBudget | None = None) -> list[str]:
    """`contents[].tables[]` の `cells`（rowIndex / columnIndex / rowSpan / columnSpan / content）を論理グリッドの表へ変換する。"""
    if not isinstance(table, dict) or not isinstance(table.get("cells"), list):
        return []
    grid = _LogicalGrid(budget or _CellBudget())
    anchors: list[tuple[int, int, str, int, int]] = []
    header_kinds: dict[int, bool] = {}
    for cell in table["cells"]:
        if not isinstance(cell, dict):
            continue
        row_index, col_index = cell.get("rowIndex"), cell.get("columnIndex")
        if not isinstance(row_index, int) or not isinstance(col_index, int):
            continue
        if not (0 <= row_index < _MAX_TABLE_ROWS and 0 <= col_index < _MAX_TABLE_COLS):
            continue
        text = _clean_cell_text(str(cell.get("content") or ""))
        header_kinds[row_index] = header_kinds.get(row_index, True) and cell.get("kind") in {"columnHeader", "stubHead"}
        anchors.append(
            (row_index, col_index, text, _span_value(cell.get("rowSpan"), _MAX_TABLE_ROWS),
             _span_value(cell.get("columnSpan"), _MAX_TABLE_COLS))
        )
    # 実セルの位置を先に確定し、結合で広がる位置は空いている場合だけ埋める（実セルを結合の引き継ぎで上書きしない）
    for row_index, col_index, text, _rowspan, _colspan in anchors:
        grid.place(row_index, col_index, text)
    for row_index, col_index, text, rowspan, colspan in anchors:
        if rowspan > 1 or colspan > 1:
            grid.place(row_index, col_index, text, rowspan, colspan)
    grid.header_rows = {row_index for row_index, is_header in header_kinds.items() if is_header}
    row_count = table.get("rowCount")
    max_rows = row_count if isinstance(row_count, int) and not isinstance(row_count, bool) and row_count > 0 else None
    if max_rows is None and anchors:
        max_rows = max(row_index for row_index, *_rest in anchors) + 1
    return grid.rows(max_rows=max_rows, uniform_width=True)


def _replace_comment(match: re.Match[str]) -> str:
    body = match.group(1)
    meta = _PAGE_META_RE.match(body)
    if meta:
        value = _clean_inline_text(meta.group(2) if meta.group(2) is not None else meta.group(3) or "")
        if not value:
            return "\n"
        prefix = "[ヘッダー] " if meta.group(1) == "PageHeader" else "[フッター] "
        return f"\n{prefix}{value}\n"
    if _PAGE_BREAK_RE.match(body):
        return _PAGE_BREAK_MARKER
    return "\n"


def _content_page_count(content: dict) -> int:
    pages = content.get("pages")
    if isinstance(pages, list) and pages:
        return len(pages)
    start, end = content.get("startPageNumber"), content.get("endPageNumber")
    if isinstance(start, int) and isinstance(end, int) and end >= start:
        return end - start + 1
    return 0


def _content_start_page(content: dict) -> int:
    start = content.get("startPageNumber")
    return start if isinstance(start, int) and start > 0 else 1


_MAX_PAGES_PER_CONTENT = 2_000
_MAX_PAGE_ITEMS = 5_000
_MAX_PAGE_SPANS = 50
_PAGE_META_PREFIXES = ("[ヘッダー] ", "[フッター] ")


def _markdown_has_text(fragment: str) -> bool:
    """markdown の断片に本文の文字があるか（注記・タグ・画像参照・空白だけなら False）。"""
    text = _HTML_COMMENT_RE.sub(" ", fragment)
    text = _DANGEROUS_BLOCK_RE.sub(" ", text)
    text = _MARKDOWN_IMAGE_RE.sub(" ", text)
    return bool(_clean_inline_text(text))


def _page_has_text(page: object, markdown: str) -> bool | None:
    """ページの OCR 結果（words / lines / spans）に文字があるか（判定材料のないページは None）。"""
    if not isinstance(page, dict):
        return None
    known = False
    for key in ("words", "lines"):
        items = page.get(key)
        if isinstance(items, list):
            known = True
            if any(
                isinstance(item, dict) and _clean_inline_text(str(item.get("content") or ""))
                for item in items[:_MAX_PAGE_ITEMS]
            ):
                return True
    spans = page.get("spans")
    if isinstance(spans, list) and markdown:
        known = True
        for span in spans[:_MAX_PAGE_SPANS]:
            if not isinstance(span, dict):
                continue
            offset, length = span.get("offset"), span.get("length")
            if (
                isinstance(offset, int)
                and isinstance(length, int)
                and 0 <= offset < len(markdown)
                and length > 0
                and _markdown_has_text(markdown[offset : offset + length])
            ):
                return True
    return False if known else None


def _extracted_page_count(content: dict, markdown: str, segments: list[list[str]], content_pages: int) -> int:
    """実際に文字を抽出できたページ数（空ページ・ヘッダー / フッターだけのページは数えない）。

    `pages[]` の words / lines / spans がすべてのページで分かる場合はページごとに判定し、分からない場合は
    PageBreak で区切った本文の区間のうち本文行がある区間を数える（ページ数を上限にし、区切りがなければ水増ししない）。
    """
    page_items = content.get("pages")
    if isinstance(page_items, list) and page_items:
        states = [_page_has_text(page, markdown) for page in page_items[:_MAX_PAGES_PER_CONTENT]]
        if all(state is not None for state in states):
            return sum(1 for state in states if state)
    with_text = sum(1 for lines in segments if any(not line.startswith(_PAGE_META_PREFIXES) for line in lines))
    return min(with_text, content_pages) if content_pages else with_text


def normalize_content_understanding_result(result: dict) -> NormalizedContent:
    """Content Understanding の解析結果をワークベンチの本文形式へ正規化する。

    - `result["result"]["contents"]`（`result` を省いた解析結果そのものも可）の `markdown` を本文にし、
      `prebuilt-layout` が返す HTML `<table>` は出現位置で `[表 N]` 見出し行 + `セル | セル` 行（行・列の順序を維持）へ、
      `PageHeader` / `PageFooter` 注記は `[ヘッダー] ` / `[フッター] ` 行へ変換する。`markdown` に表がない場合は
      `tables[].cells` から同じ形式の表を本文の後ろへ追記する。
    - 表の結合セル（HTML の `rowspan` / `colspan`、`cells[]` の `rowSpan` / `columnSpan`）は論理グリッドへ展開し、
      rowspan の本文は後続行の同じ列へ引き継ぐ（物件ID を縦に結合した住戸表でも各行が物件ID を持つ）。
    - 先頭の多段の列見出し（HTML の `<thead>` / `<th>` だけの行、`cells[]` の kind が columnHeader の行が 2 行以上）は、
      列ごとに末端の具体的な見出し（「販売条件」の下の「販売価格」「販売状況」）へ統合した 1 行の列見出しにする。
    - 複数ページの場合は各ページの先頭に `## [ページ N]` 行を置く（1 ページだけの場合は置かない）。
    - スクリプト等の危険なブロック・HTML タグの残骸・画像参照・制御文字は除去し、空行は出力しない。
    - `extracted_page_count` は実際に文字を抽出できたページ数（空ページを抽出済みに数えない）。
    """
    if not isinstance(result, dict):
        return NormalizedContent("", 0, 0, 0, 0)
    root = result.get("result") if isinstance(result.get("result"), dict) else result
    contents = root.get("contents") if isinstance(root.get("contents"), list) else []
    contents = [content for content in contents[:_MAX_CONTENTS] if isinstance(content, dict)]

    budget = _CellBudget()
    page_count = 0
    extracted_pages = 0
    table_count = 0
    unit_count = 0
    output: list[str] = []
    for content in contents:
        content_pages = _content_page_count(content)
        markdown = content.get("markdown")
        markdown = markdown[:_MAX_MARKDOWN_CHARS] if isinstance(markdown, str) else ""
        tables: list[list[str]] = []

        def _stash_table(match: re.Match[str], tables: list[list[str]] = tables) -> str:
            tables.append(_html_table_rows(match.group(0), budget))
            return f"\n\x00T{len(tables) - 1}\x00\n"

        text = _CONTROL_CHARS_RE.sub("", markdown)
        text = _DANGEROUS_BLOCK_RE.sub("", text)
        text = _DANGEROUS_OPEN_RE.sub("", text)
        text = _TABLE_BLOCK_RE.sub(_stash_table, text)
        text = _HTML_COMMENT_RE.sub(_replace_comment, text)
        text = _MARKDOWN_IMAGE_RE.sub("", text)
        text = _BREAK_TAG_RE.sub("\n", text)
        text = _BLOCK_TAG_RE.sub("\n", text)

        pages: list[list[str]] = [[]]
        for raw_line in text.split("\n"):
            marker = raw_line.strip()
            if marker == _PAGE_BREAK_MARKER.strip():
                pages.append([])
                continue
            table_marker = _TABLE_MARKER_RE.fullmatch(marker)
            if table_marker:
                rows = tables[int(table_marker.group(1))]
                if rows:
                    table_count += 1
                    unit_count += 1
                    pages[-1].append(f"[表 {table_count}]")
                    pages[-1].extend(rows)
                continue
            line = _clean_inline_text(raw_line)
            if line:
                unit_count += 1
                pages[-1].append(line)

        if not tables:
            for table in content.get("tables") if isinstance(content.get("tables"), list) else []:
                rows = _structured_table_rows(table, budget)
                if rows:
                    table_count += 1
                    unit_count += 1
                    pages[-1].append(f"[表 {table_count}]")
                    pages[-1].extend(rows)

        multi_page = len(pages) > 1
        start_page = _content_start_page(content)
        for index, lines in enumerate(pages):
            if not lines:
                continue
            if multi_page:
                output.append(f"## [ページ {start_page + index}]")
            output.extend(lines)
        resolved_pages = content_pages or (len(pages) if markdown else 0)
        page_count += resolved_pages
        extracted_pages += min(_extracted_page_count(content, markdown, pages, content_pages), resolved_pages or len(pages))

    return NormalizedContent(
        text="\n".join(output)[:MAX_OUTPUT_TEXT_CHARS],
        page_count=page_count,
        table_count=table_count,
        extracted_units=unit_count,
        extracted_page_count=min(extracted_pages, page_count) if page_count else extracted_pages,
    )


def content_understanding_to_workbench_text(result: dict) -> tuple[str, int, int, int]:
    """`normalize_content_understanding_result` の互換ラッパー。

    戻り値: (正規化テキスト, ページ数, 表の数, 抽出できた段落・表の数)
    """
    normalized = normalize_content_understanding_result(result)
    return normalized.text, normalized.page_count, normalized.table_count, normalized.extracted_units
