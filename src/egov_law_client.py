"""e-Gov 法令 API v2 クライアント（審査指摘の引用条文を公式の現行本則と照合する）。

データ境界と安全性:
- 顧客原稿本文・持ち込み規程テキストは一切送信しない。照会に使うのは Pack ルール由来の指摘
  （`evidence_source == "pack_rule"`）の `evidence_citation` から抽出した許可リスト内の法令 ID だけで、
  持ち込み規程（custom_regulation）や AI 文脈審査（foundry_llm）の引用は照会対象にしない。
  URL は固定のベース URL からのみ組み立てる（SSRF 防止）。
- リダイレクトは追従せず、応答サイズ・合計所要時間に上限を設ける。
- 附則（SupplProvision）の同番号条文で本則を上書きしないよう、条文は `MainProvision` 配下からだけ収集する。
- `WORKBENCH_DISABLE_EGOV_API` で無効化できる。pytest 実行中は `WORKBENCH_ENABLE_EGOV_API_IN_TESTS` を
  明示しない限り外部通信しない（テストの決定性・速度を保つ）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

import httpx
from pydantic import BaseModel

logger = logging.getLogger(__name__)

EGOV_API_BASE_URL = "https://laws.e-gov.go.jp/api/2/law_data/"
EGOV_LAW_PAGE_BASE_URL = "https://laws.e-gov.go.jp/law/"
MAX_EXCERPT_CHARS = 260
MAX_LAWS_PER_REVIEW = 6
MAX_CITATION_CHARS = 500
MAX_RESPONSE_BYTES = 12 * 1024 * 1024  # 金融商品取引法（約 4.5MB）でも余裕を持たせた上限
REQUEST_TIMEOUT_SECONDS = 6.0
DOWNLOAD_BUDGET_SECONDS = 8.0  # 接続から本文受信完了までの合計上限（大きな法令の低速受信で審査を止めない）
CACHE_TTL_SECONDS = 24 * 60 * 60
NEGATIVE_CACHE_TTL_SECONDS = 5 * 60

EgovEnrichmentStatus = Literal["grounded", "fallback", "unavailable", "unconfigured", "none"]
StatuteVerificationStatus = Literal["article_verified", "law_only", "article_not_found"]

# e-Gov 照会の対象にする指摘の根拠種別（キュレーション済み Pack ルールのみ。顧客持ち込み規程・LLM 引用は対象外）
EGOV_ELIGIBLE_EVIDENCE_SOURCES = frozenset({"pack_rule"})

_TRUTHY_VALUES = frozenset({"1", "true", "yes"})


@dataclass(frozen=True, slots=True)
class EgovStatute:
    """許可リストに登録した法令（e-Gov 法令 ID・正式名称・表示用略称・引用表記の別名）。"""

    law_id: str
    official_title: str
    short_name: str
    aliases: tuple[str, ...]


def _statute(law_id: str, official_title: str, short_name: str, *aliases: str) -> tuple[str, EgovStatute]:
    return law_id, EgovStatute(law_id, official_title, short_name, aliases)


# e-Gov 法令 API v2 で実在を確認済みの主要法令（許可リスト外の法令 ID は照会しない）
ALLOWED_LAW_IDS: Mapping[str, EgovStatute] = MappingProxyType(
    dict(
        [
            _statute(
                "337AC0000000134",
                "不当景品類及び不当表示防止法",
                "景品表示法",
                "景品表示法",
                "景表法",
                "不当景品類及び不当表示防止法",
            ),
            _statute(
                "335AC0000000145",
                "医薬品、医療機器等の品質、有効性及び安全性の確保等に関する法律",
                "薬機法",
                "薬機法",
                "医薬品医療機器等法",
                "医薬品、医療機器等の品質、有効性及び安全性の確保等に関する法律",
            ),
            _statute("363AC0000000108", "消費税法", "消費税法", "消費税法"),
            _statute("327AC0100000239", "旅行業法", "旅行業法", "旅行業法"),
            _statute("327AC1000000176", "宅地建物取引業法", "宅地建物取引業法", "宅地建物取引業法", "宅建業法"),
            _statute("407AC0000000105", "保険業法", "保険業法", "保険業法"),
            _statute("323AC0000000025", "金融商品取引法", "金融商品取引法", "金融商品取引法", "金商法"),
            _statute(
                "415AC0000000057",
                "個人情報の保護に関する法律",
                "個人情報保護法",
                "個人情報保護法",
                "個情法",
                "個人情報の保護に関する法律",
            ),
            _statute(
                "351AC0000000057",
                "特定商取引に関する法律",
                "特定商取引法",
                "特定商取引法",
                "特商法",
                "特定商取引に関する法律",
            ),
            _statute("412AC0000000061", "消費者契約法", "消費者契約法", "消費者契約法"),
            _statute("405AC0000000047", "不正競争防止法", "不正競争防止法", "不正競争防止法", "不競法"),
            _statute("416AC0000000122", "公益通報者保護法", "公益通報者保護法", "公益通報者保護法"),
        ]
    )
)

_ALIAS_TO_LAW_ID: dict[str, str] = {
    alias: statute.law_id for statute in ALLOWED_LAW_IDS.values() for alias in statute.aliases
}
_NUM = r"[0-9]{1,4}|[〇零一二三四五六七八九十百千]{1,8}"
# 「の一部」「の一般」等の語を枝番と誤認しない
_BRANCH = rf"(?:\s*の\s*({_NUM})(?![部般種切]))?"
_ALIAS_RE = re.compile(
    "(" + "|".join(re.escape(a) for a in sorted(_ALIAS_TO_LAW_ID, key=len, reverse=True)) + ")"
    r"(?!施行令|施行規則|施行細則)"
)
_ARTICLE_RE = re.compile(rf"\s*第\s*({_NUM})\s*条{_BRANCH}{_BRANCH}")
_KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KANJI_UNITS = {"十": 10, "百": 100, "千": 1000}
_WHITESPACE_RE = re.compile(r"\s+")
# 条文本文の区切り（号・項番号の後に空白を入れて可読性を保つ）
_TITLE_TAGS = frozenset({"ParagraphNum", "ItemTitle", *(f"Subitem{i}Title" for i in range(1, 11))})
_SKIP_TEXT_TAGS = frozenset({"ArticleCaption", "ArticleTitle", "Rt"})


class StatutoryReference(BaseModel):
    """e-Gov 法令 API v2 で照合した公式法令・条文の参照情報。

    `verification_status`:
    - article_verified: 引用条番号を現行本則（MainProvision）で確認でき、`excerpt` は当該条文の抜粋
    - law_only: 引用に条番号がなく、法令の存在・題名・番号のみを確認（`excerpt` は空）
    - article_not_found: 引用条番号を現行本則で確認できない（条ずれ・削除の可能性。`excerpt` は空）
    `enforcement_date` は e-Gov の `amendment_enforcement_date` のみ（公布日で代用しない。不明時は空）。
    """

    law_id: str
    law_title: str
    law_num: str
    article_label: str = ""
    enforcement_date: str = ""
    excerpt: str = ""
    egov_url: str = ""
    verification_status: StatuteVerificationStatus = "law_only"
    article_verified: bool = False
    source: Literal["egov_api_v2"] = "egov_api_v2"


class EgovEnrichmentResult(NamedTuple):
    """`enrich_findings_with_egov_laws` の集計結果。

    - cited_count: 許可リスト内の法令を引用した Pack ルール指摘数
    - verified_count: 条文確認済み（article_verified）または条番号指定なしで法令を確認（law_only）できた指摘数
    - not_found_count: 引用条番号を現行本則で確認できなかった指摘数（verified には数えない）
    - labels / unverified_labels: 確認済み・未確認の法令・条ラベル（重複なし）
    """

    cited_count: int
    verified_count: int
    not_found_count: int
    labels: list[str]
    unverified_labels: list[str]
    status: EgovEnrichmentStatus


@dataclass(frozen=True, slots=True)
class EgovArticle:
    """本則（MainProvision）の 1 条文（見出し付きラベルと抜粋）。"""

    num: str
    label: str
    excerpt: str


@dataclass(frozen=True, slots=True)
class EgovLawSnapshot:
    """e-Gov から取得した法令の要約スナップショット（本則条文のみ・抜粋は上限文字数で切り詰め済み）。"""

    law_id: str
    law_title: str
    law_num: str
    enforcement_date: str
    articles: Mapping[str, EgovArticle]


# ---------------------------------------------------------------------------
# 有効化判定
# ---------------------------------------------------------------------------


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY_VALUES


def _is_egov_api_enabled() -> bool:
    """e-Gov への外部照会を行うかを返す（無効化スイッチ・pytest 実行中は既定で無効）。"""
    if _env_truthy("WORKBENCH_DISABLE_EGOV_API"):
        return False
    if os.environ.get("PYTEST_CURRENT_TEST") and not _env_truthy("WORKBENCH_ENABLE_EGOV_API_IN_TESTS"):
        return False
    return True


def is_egov_api_enabled() -> bool:
    """e-Gov への外部照会が有効か（無効なら法令 ID も送信しない）。送信クエリの開示に使う。"""
    return _is_egov_api_enabled()


# ---------------------------------------------------------------------------
# 引用表記の解析（Pack 定義の evidence_citation のみを対象とし、原稿本文は扱わない）
# ---------------------------------------------------------------------------


def _numeral_to_int(token: str) -> int | None:
    """算用数字・漢数字（十百千の位取り / 「二〇」のような並び表記）を整数へ変換する。"""
    if token.isdigit():
        return int(token)
    total = 0
    current = 0
    for ch in token:
        if ch in _KANJI_DIGITS:
            current = current * 10 + _KANJI_DIGITS[ch]
        elif ch in _KANJI_UNITS:
            total += (current or 1) * _KANJI_UNITS[ch]
            current = 0
        else:
            return None
    value = total + current
    return value if value > 0 else None


def _article_num_from_match(match: re.Match[str]) -> str | None:
    parts: list[str] = []
    for token in match.groups():
        if token is None:
            continue
        value = _numeral_to_int(token)
        if value is None:
            return None
        parts.append(str(value))
    return "_".join(parts) if parts else None


def extract_statutory_citation_targets(citation: str) -> list[tuple[str, str | None]]:
    """引用表記から許可リスト内の (法令 ID, 条番号) を出現順・重複なしで返す。

    条番号は別名の直後にある「第N条」「第N条のM」だけを採用し、e-Gov の Article@Num 形式
    （例: 第47条の2 → "47_2"、第300条第1項第7号 → "300"）へ正規化する。条番号がなければ None。
    """
    if not isinstance(citation, str) or not citation:
        return []
    text = unicodedata.normalize("NFKC", citation[:MAX_CITATION_CHARS])
    targets: list[tuple[str, str | None]] = []
    for alias_match in _ALIAS_RE.finditer(text):
        law_id = _ALIAS_TO_LAW_ID[alias_match.group(1)]
        article_match = _ARTICLE_RE.match(text, alias_match.end())
        article_num = _article_num_from_match(article_match) if article_match else None
        target = (law_id, article_num)
        if target not in targets:
            targets.append(target)
    return targets


def format_article_display(article_num: str) -> str:
    """e-Gov 条番号を表示用に整形する（例: "47_2" → "第47条の2"）。"""
    head, *branches = article_num.split("_")
    return f"第{head}条" + "".join(f"の{b}" for b in branches)


# ---------------------------------------------------------------------------
# e-Gov 応答（JSON 形式の法令本文ツリー）の解析
# ---------------------------------------------------------------------------


def _children(node: Mapping[str, Any]) -> list[Any]:
    children = node.get("children")
    return children if isinstance(children, list) else []


def _node_text(node: Any) -> str:
    """要素配下のテキストを文書順に連結する（ルビの読み・見出し要素は除外、号番号の後は空白で区切る）。"""
    parts: list[str] = []
    stack: list[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            parts.append(current)
            continue
        if not isinstance(current, Mapping):
            continue
        tag = current.get("tag")
        if tag in _SKIP_TEXT_TAGS:
            continue
        if tag in _TITLE_TAGS:
            stack.append(" ")
        elif tag in ("Paragraph", "Item") or (isinstance(tag, str) and tag.startswith("Subitem")):
            parts.append(" ")
        stack.extend(reversed(_children(current)))
    return "".join(parts)


def _clean_text(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _truncate(text: str, limit: int = MAX_EXCERPT_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _first_child_text(node: Mapping[str, Any], tag: str) -> str:
    for child in _children(node):
        if isinstance(child, Mapping) and child.get("tag") == tag:
            return _clean_text(_node_text({"tag": "_", "children": _children(child)}))
    return ""


_DELETED_ARTICLE_RE = re.compile(r"^削除[。.]?$")


def _parse_article(node: Mapping[str, Any]) -> EgovArticle | None:
    attr = node.get("attr")
    if not isinstance(attr, Mapping):
        return None
    if str(attr.get("Delete", "")).strip().lower() == "true":
        return None
    num = str(attr.get("Num", "")).strip()
    if not num:
        return None
    caption = _first_child_text(node, "ArticleCaption")
    title = _first_child_text(node, "ArticleTitle") or format_article_display(num)
    body = _clean_text(_node_text(node))
    # e-Gov 本則の「削除」プレースホルダー条文（例: 第二十二条 削除）は有効条文として扱わない
    stripped_body = body
    for prefix in (caption, title):
        if prefix and stripped_body.startswith(prefix):
            stripped_body = stripped_body[len(prefix) :].strip()
    if not stripped_body or _DELETED_ARTICLE_RE.fullmatch(stripped_body):
        return None
    return EgovArticle(num=num, label=f"{title}{caption}", excerpt=_truncate(body))


def _collect_main_provision_articles(full_text: Mapping[str, Any]) -> dict[str, EgovArticle]:
    """本則（MainProvision）配下の Article だけを収集する（附則 SupplProvision の同番号条文で上書きしない）。"""
    main_provisions: list[Mapping[str, Any]] = []
    stack: list[Any] = [full_text]
    while stack:
        node = stack.pop()
        if not isinstance(node, Mapping):
            continue
        tag = node.get("tag")
        if tag == "MainProvision":
            main_provisions.append(node)
            continue
        if tag in ("SupplProvision", "TOC"):
            continue
        stack.extend(_children(node))

    articles: dict[str, EgovArticle] = {}
    for provision in main_provisions:
        stack = list(reversed(_children(provision)))
        while stack:
            node = stack.pop()
            if not isinstance(node, Mapping):
                continue
            tag = node.get("tag")
            if tag == "Article":
                article = _parse_article(node)
                if article is not None and article.num not in articles:
                    articles[article.num] = article
                continue
            if tag in ("SupplProvision", "AmendProvision"):
                continue
            stack.extend(reversed(_children(node)))
    return articles


def _find_law_title(full_text: Mapping[str, Any]) -> str:
    stack: list[Any] = [full_text]
    while stack:
        node = stack.pop()
        if not isinstance(node, Mapping):
            continue
        if node.get("tag") == "LawTitle":
            return _clean_text(_node_text({"tag": "_", "children": _children(node)}))
        if node.get("tag") in ("MainProvision", "SupplProvision"):
            continue
        stack.extend(_children(node))
    return ""


def parse_egov_law_payload(law_id: str, payload: Any) -> EgovLawSnapshot | None:
    """e-Gov 法令 API v2 の `law_data` 応答 JSON を検証してスナップショットへ変換する。"""
    if law_id not in ALLOWED_LAW_IDS or not isinstance(payload, Mapping):
        return None
    law_info = payload.get("law_info")
    revision_info = payload.get("revision_info")
    full_text = payload.get("law_full_text")
    if not isinstance(law_info, Mapping) or not isinstance(full_text, Mapping):
        return None
    if str(law_info.get("law_id", "")) != law_id:
        logger.warning("e-Gov 応答の法令 ID が照会 ID と一致しないため破棄しました: %s", law_id)
        return None
    revision = revision_info if isinstance(revision_info, Mapping) else {}
    title = (
        _clean_text(str(revision.get("law_title") or ""))
        or _find_law_title(full_text)
        or ALLOWED_LAW_IDS[law_id].official_title
    )
    # 現行版の改正施行日のみを使う（公布日は施行日ではないため代用しない。不明時は空のまま表示側で「情報なし」とする）
    enforcement_date = str(revision.get("amendment_enforcement_date") or "")
    return EgovLawSnapshot(
        law_id=law_id,
        law_title=title,
        law_num=_clean_text(str(law_info.get("law_num") or "")),
        enforcement_date=enforcement_date.strip(),
        articles=MappingProxyType(_collect_main_provision_articles(full_text)),
    )


# ---------------------------------------------------------------------------
# HTTP 取得（許可リスト + 固定 URL + 24 時間キャッシュ）
# ---------------------------------------------------------------------------

_LAW_CACHE: dict[str, tuple[float, EgovLawSnapshot | None]] = {}
_CACHE_LOCK = threading.Lock()
_FETCH_LOCKS: dict[str, threading.Lock] = {law_id: threading.Lock() for law_id in ALLOWED_LAW_IDS}


def _clock() -> float:
    return time.monotonic()


def clear_egov_law_cache() -> None:
    """法令スナップショットのキャッシュ（失敗時の短期キャッシュを含む）を消去する。"""
    with _CACHE_LOCK:
        _LAW_CACHE.clear()


def _build_law_data_url(law_id: str) -> str:
    return f"{EGOV_API_BASE_URL}{law_id}?response_format=json&law_full_text_format=json"


def _new_http_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
        follow_redirects=False,
        headers={"Accept": "application/json"},
    )


def _download_law_payload(law_id: str) -> Any | None:
    """固定 URL から法令 JSON を取得する（リダイレクト非追従・サイズ上限・合計時間上限付き）。"""
    deadline = _clock() + DOWNLOAD_BUDGET_SECONDS
    try:
        with _new_http_client() as client, client.stream("GET", _build_law_data_url(law_id)) as response:
            if response.status_code != 200:
                logger.warning("e-Gov 法令 API が HTTP %s を返しました (law_id=%s)", response.status_code, law_id)
                return None
            chunks: list[bytes] = []
            received = 0
            for chunk in response.iter_bytes():
                received += len(chunk)
                if received > MAX_RESPONSE_BYTES:
                    logger.warning("e-Gov 法令 API の応答がサイズ上限を超えたため破棄しました (law_id=%s)", law_id)
                    return None
                if _clock() > deadline:
                    logger.warning("e-Gov 法令 API の応答受信が時間上限を超えました (law_id=%s)", law_id)
                    return None
                chunks.append(chunk)
        return json.loads(b"".join(chunks))
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("e-Gov 法令 API の照会に失敗しました (law_id=%s): %s", law_id, exc.__class__.__name__)
        return None


def _cached_snapshot(law_id: str) -> tuple[bool, EgovLawSnapshot | None]:
    with _CACHE_LOCK:
        entry = _LAW_CACHE.get(law_id)
        if entry is None:
            return False, None
        expires_at, snapshot = entry
        if _clock() >= expires_at:
            _LAW_CACHE.pop(law_id, None)
            return False, None
        return True, snapshot


def fetch_egov_law_snapshot(law_id: str) -> EgovLawSnapshot | None:
    """許可リスト内の法令を e-Gov 法令 API v2 から取得する（24 時間キャッシュ・失敗は短期キャッシュ）。

    許可リスト外の ID・無効化設定時・通信失敗時は None を返す（例外は送出しない）。
    """
    if not isinstance(law_id, str) or law_id not in ALLOWED_LAW_IDS:
        logger.warning("許可リスト外の法令 ID の照会を拒否しました")
        return None
    if not _is_egov_api_enabled():
        return None

    hit, snapshot = _cached_snapshot(law_id)
    if hit:
        return snapshot
    with _FETCH_LOCKS[law_id]:
        hit, snapshot = _cached_snapshot(law_id)
        if hit:
            return snapshot
        payload = _download_law_payload(law_id)
        snapshot = parse_egov_law_payload(law_id, payload) if payload is not None else None
        ttl = CACHE_TTL_SECONDS if snapshot is not None else NEGATIVE_CACHE_TTL_SECONDS
        with _CACHE_LOCK:
            _LAW_CACHE[law_id] = (_clock() + ttl, snapshot)
        return snapshot


def _fetch_many(law_ids: list[str]) -> dict[str, EgovLawSnapshot]:
    if not law_ids:
        return {}
    with ThreadPoolExecutor(max_workers=len(law_ids), thread_name_prefix="egov-law") as pool:
        results = list(pool.map(fetch_egov_law_snapshot, law_ids))
    return {law_id: snap for law_id, snap in zip(law_ids, results, strict=True) if snap is not None}


# ---------------------------------------------------------------------------
# 審査指摘への公式条文付与
# ---------------------------------------------------------------------------


def build_statutory_reference(snapshot: EgovLawSnapshot, article_num: str | None) -> StatutoryReference:
    """スナップショットから指摘に付与する参照情報を作る。

    条番号を本則で確認できた場合だけ `article_verified` として条文抜粋を付与する。条番号の引用がない場合は
    `law_only`、本則に存在しない場合は `article_not_found` とし、無関係な抜粋で根拠付きに見せかけない。
    """
    article = snapshot.articles.get(article_num) if article_num else None
    status: StatuteVerificationStatus
    if article is not None:
        status, label, excerpt = "article_verified", article.label, article.excerpt
    elif article_num:
        status, label, excerpt = "article_not_found", f"{format_article_display(article_num)}（現行本則で未確認）", ""
    else:
        status, label, excerpt = "law_only", "", ""
    return StatutoryReference(
        law_id=snapshot.law_id,
        law_title=snapshot.law_title,
        law_num=snapshot.law_num,
        article_label=label,
        enforcement_date=snapshot.enforcement_date,
        excerpt=excerpt,
        egov_url=f"{EGOV_LAW_PAGE_BASE_URL}{snapshot.law_id}",
        verification_status=status,
        article_verified=status == "article_verified",
    )


def _display_label(law_id: str, article_num: str | None) -> str:
    name = ALLOWED_LAW_IDS[law_id].short_name
    return f"{name} {format_article_display(article_num)}" if article_num else name


def _is_egov_eligible(finding: Any) -> bool:
    """e-Gov 照会の対象となる指摘か（キュレーション済み Pack ルール由来のみ）。"""
    return getattr(finding, "evidence_source", None) in EGOV_ELIGIBLE_EVIDENCE_SOURCES


def enrich_findings_with_egov_laws(findings: list[Any]) -> EgovEnrichmentResult:
    """Pack ルール由来の指摘の引用表記から許可リスト内の法令を照会し、`statutory_reference` を付与する。

    顧客持ち込み規程（custom_regulation）・AI 文脈審査（foundry_llm）等の指摘は引用表記に顧客テキストや
    生成テキストを含み得るため照会対象にしない。状態は "grounded"（1 件以上を確認）/ "fallback"（取得できたが
    引用条番号をすべて本則で確認できず）/ "unavailable"（照会失敗）/ "unconfigured"（無効化）/ "none"（引用なし）。
    1 審査あたりの照会法令数は MAX_LAWS_PER_REVIEW 件まで（各指摘の第一引用を優先）。
    """
    cited: list[tuple[Any, list[tuple[str, str | None]]]] = []
    for finding in findings:
        if not _is_egov_eligible(finding):
            continue
        targets = extract_statutory_citation_targets(getattr(finding, "evidence_citation", "") or "")
        if targets:
            cited.append((finding, targets))
    if not cited:
        return EgovEnrichmentResult(0, 0, 0, [], [], "none")
    if not _is_egov_api_enabled():
        return EgovEnrichmentResult(len(cited), 0, 0, [], [], "unconfigured")

    primary_ids = [targets[0][0] for _, targets in cited]
    secondary_ids = [law_id for _, targets in cited for law_id, _ in targets[1:]]
    law_ids: list[str] = []
    for law_id in (*primary_ids, *secondary_ids):
        if law_id not in law_ids and len(law_ids) < MAX_LAWS_PER_REVIEW:
            law_ids.append(law_id)
    snapshots = _fetch_many(law_ids)

    verified = 0
    not_found = 0
    labels: list[str] = []
    unverified_labels: list[str] = []
    for finding, targets in cited:
        chosen: StatutoryReference | None = None
        chosen_label = ""
        for law_id, article_num in targets:
            snapshot = snapshots.get(law_id)
            if snapshot is None:
                continue
            reference = build_statutory_reference(snapshot, article_num)
            # 本則で確認できた引用を優先し、未確認の条番号しかない場合だけ article_not_found を付与する
            if chosen is None or chosen.verification_status == "article_not_found":
                chosen, chosen_label = reference, _display_label(law_id, article_num)
            if chosen.verification_status != "article_not_found":
                break
        if chosen is None:
            continue
        finding.statutory_reference = chosen
        if chosen.verification_status == "article_not_found":
            not_found += 1
            bucket = unverified_labels
        else:
            verified += 1
            bucket = labels
        if chosen_label not in bucket:
            bucket.append(chosen_label)

    if verified:
        status: EgovEnrichmentStatus = "grounded"
    elif not_found:
        status = "fallback"
    else:
        status = "unavailable"
    return EgovEnrichmentResult(len(cited), verified, not_found, labels, unverified_labels, status)


__all__ = [
    "ALLOWED_LAW_IDS",
    "EGOV_ELIGIBLE_EVIDENCE_SOURCES",
    "EgovArticle",
    "EgovEnrichmentResult",
    "EgovEnrichmentStatus",
    "EgovLawSnapshot",
    "EgovStatute",
    "StatuteVerificationStatus",
    "StatutoryReference",
    "build_statutory_reference",
    "clear_egov_law_cache",
    "enrich_findings_with_egov_laws",
    "extract_statutory_citation_targets",
    "fetch_egov_law_snapshot",
    "format_article_display",
    "is_egov_api_enabled",
    "parse_egov_law_payload",
]
