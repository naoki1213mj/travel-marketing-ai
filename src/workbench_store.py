"""ワークベンチ案件の永続ストア（Cosmos DB 単一正ストア + 非構成時のみ SQLite WAL）。

- COSMOS_DB_ENDPOINT が構成されている環境では Cosmos DB 専用コンテナ (`workbench_cases`) を
  唯一の正 (Single Source of Truth) として扱い、ETag による原子的 CAS (412 -> Conflict) を実行する。
  障害時にローカル SQLite へフォールバックして split-brain や承認喪失を起こすことを禁止し、
  StorageUnavailableError (HTTP 503) として明示的に失敗させる。
- COSMOS_DB_ENDPOINT 未構成（ローカル開発・テスト）では SQLite WAL を唯一の正とする。
- SQLite のロック競合・I/O 障害（`sqlite3.OperationalError` 等）は `translate_sqlite_errors` で
  StorageUnavailableError (HTTP 503) へ変換する（一意制約違反 `sqlite3.IntegrityError` は競合の意味を保つため対象外）。
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.workbench import ReviewCase

logger = logging.getLogger(__name__)

_COSMOS_DOC_TYPE = "workbench_case"
_COSMOS_ID_PREFIX = "wb-"
_COSMOS_INIT_RETRY_SECONDS = 60.0
MAX_COSMOS_ITEM_BYTES = 1_900_000  # Cosmos DB 2MB 上限に対する安全マージン
_cosmos_container_cache = None
_cosmos_retry_after_monotonic = 0.0


class StorageUnavailableError(Exception):
    """構成済みの永続ストア（Cosmos DB）に接続・書込できないときのエラー（HTTP 503）。"""


class StoreConflictError(Exception):
    """永続ストアの原子的条件更新（ETag 412 / revision 不一致）で競合したときのエラー（HTTP 409）。"""


class CaseDeleteLockedError(StoreConflictError):
    """承認者へ回付中（pending_review）の案件を削除しようとしたときの競合（HTTP 409 CASE_LOCKED_PENDING_REVIEW）。"""


class ItemTooLargeError(ValueError):
    """案件ペイロードが Cosmos DB の 2MB 項目上限を超えるときのエラー（HTTP 413）。"""


def translate_sqlite_errors[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """SQLite の障害（ロック競合 "database is locked"・I/O エラー等）を StorageUnavailableError（503）へ変換する。

    一意制約違反（`sqlite3.IntegrityError`）は呼び出し側が競合（409）として扱うため変換せずに再送出する。
    """

    @functools.wraps(func)
    def _wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except sqlite3.IntegrityError:
            raise
        except sqlite3.Error as exc:
            logger.error("Workbench SQLite ストアの操作（%s）に失敗しました: %s", func.__name__, exc)
            raise StorageUnavailableError(
                "保管ストア（SQLite）を一時的に利用できません。時間をおいて再試行してください。"
            ) from exc

    return _wrapper


def _is_cosmos_configured() -> bool:
    if os.environ.get("WORKBENCH_DISABLE_COSMOS", "").strip().lower() in {"1", "true", "yes"}:
        return False
    return bool(os.environ.get("COSMOS_DB_ENDPOINT", "").strip())


def _resolve_db_path() -> Path:
    configured = os.environ.get("WORKBENCH_DB_PATH", "").strip()
    if configured:
        path = Path(configured)
    else:
        path = Path(tempfile.gettempdir()) / "travel-marketing-workbench" / "cases.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect_sqlite() -> sqlite3.Connection:
    conn = sqlite3.connect(_resolve_db_path(), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workbench_cases (
            case_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )
    # 既存テーブルに revision 列が無い場合のマイグレーション
    cols = {row[1] for row in conn.execute("PRAGMA table_info(workbench_cases)").fetchall()}
    if "revision" not in cols:
        conn.execute("ALTER TABLE workbench_cases ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wb_owner_updated ON workbench_cases (owner_id, updated_at DESC)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workbench_review_tokens (
            token_sha256 TEXT PRIMARY KEY,
            case_id TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_by_auth_mode TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    return conn


def _get_cosmos_container():
    """Cosmos DB コンテナを返す（一時障害時はバックオフ後に再試行、構成済みなのに不可なら 503）。"""
    global _cosmos_container_cache, _cosmos_retry_after_monotonic
    if not _is_cosmos_configured():
        return None
    if _cosmos_container_cache is not None:
        return _cosmos_container_cache

    now = time.monotonic()
    if now < _cosmos_retry_after_monotonic:
        raise StorageUnavailableError("Cosmos DB ストアへの接続を一時待機中です。しばらく待ってから再試行してください。")

    endpoint = os.environ.get("COSMOS_DB_ENDPOINT", "").strip()
    try:
        from azure.cosmos import CosmosClient
        from azure.identity import DefaultAzureCredential

        db_name = os.environ.get("COSMOS_DB_DATABASE", "travel-marketing").strip() or "travel-marketing"
        container_name = os.environ.get("WORKBENCH_COSMOS_CONTAINER", "workbench_cases").strip() or "workbench_cases"
        client = CosmosClient(endpoint, credential=DefaultAzureCredential())
        database = client.get_database_client(db_name)
        _cosmos_container_cache = database.get_container_client(container_name)
        logger.info("Workbench Cosmos ストアを初期化しました: %s/%s", db_name, container_name)
        return _cosmos_container_cache
    except Exception as exc:
        _cosmos_retry_after_monotonic = time.monotonic() + _COSMOS_INIT_RETRY_SECONDS
        logger.error("Workbench Cosmos 初期化に失敗（split-brain 防止のため 503 返却）: %s", exc)
        raise StorageUnavailableError("永続ストア（Cosmos DB）へ接続できませんでした。") from exc


def reset_store_backend_cache() -> None:
    """テスト用: Cosmos クライアントキャッシュをリセットする。"""
    global _cosmos_container_cache, _cosmos_retry_after_monotonic
    _cosmos_container_cache = None
    _cosmos_retry_after_monotonic = 0.0


def get_active_storage_backend() -> str:
    """現在構成されている永続バックエンド名（cosmos / sqlite）を返す。"""
    return "cosmos" if _is_cosmos_configured() else "sqlite"


def _is_cosmos_status(exc: Exception, code: int) -> bool:
    status = getattr(exc, "status_code", None)
    return status == code or f"({code})" in str(exc)


def cosmos_wire_size(doc: dict[str, object]) -> int:
    """azure-cosmos の既定 JSON 送信形式（ensure_ascii=True・区切り最小）でのバイト数を返す。

    日本語は \\uXXXX（6 バイト）で送信されるため、UTF-8 換算では 2MB 上限超過を見逃す。
    """
    return len(json.dumps(doc, ensure_ascii=True, separators=(",", ":")).encode("ascii"))


def build_cosmos_case_doc(case: ReviewCase) -> tuple[dict[str, object], int]:
    """Cosmos 保存用の案件項目と送信サイズを返す（2MB 上限超過は ItemTooLargeError）。"""
    doc = json.loads(case.model_dump_json())
    doc["id"] = f"{_COSMOS_ID_PREFIX}{case.case_id}"
    doc["user_id"] = case.owner_id
    doc["doc_type"] = _COSMOS_DOC_TYPE
    doc["ttl"] = -1  # 承認監査記録の自動削除を禁止
    serialized_bytes = cosmos_wire_size(doc)
    if serialized_bytes > MAX_COSMOS_ITEM_BYTES:
        raise ItemTooLargeError(
            f"案件データ（{serialized_bytes:,} バイト）が Cosmos DB の 2MB 上限を超過しました。"
            "原稿または修正対象を分割して審査してください。"
        )
    return doc, serialized_bytes


def cosmos_case_write_error(exc: Exception) -> Exception:
    """Cosmos 書込例外をワークベンチのドメイン例外（409 / 413 / 503）へ変換する。"""
    if _is_cosmos_status(exc, 412) or _is_cosmos_status(exc, 409):
        return StoreConflictError("他の操作により案件が同時に更新されました。最新状態を再読込してください。")
    if _is_cosmos_status(exc, 413):
        return ItemTooLargeError(
            "案件データが Cosmos DB の 2MB 項目上限を超過しました。原稿または修正対象を分割してください。"
        )
    logger.error("Workbench Cosmos 保存失敗: %s", exc)
    return StorageUnavailableError("案件の保存に失敗しました（Cosmos DB 障害）。")


def insert_case_sqlite(conn: sqlite3.Connection, case: ReviewCase) -> None:
    """呼び出し側のトランザクション内で案件を新規作成のみで挿入する（既存 case_id は IntegrityError）。"""
    conn.execute(
        """
        INSERT INTO workbench_cases (case_id, owner_id, revision, updated_at, payload_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        (case.case_id, case.owner_id, case.revision, case.updated_at, case.model_dump_json()),
    )


_PENDING_REVIEW_STATUS = "pending_review"
_DELETE_LOCKED_MESSAGE = "承認者へ回付中の案件は削除できません。先に回付を取り下げてください。"
_DELETE_CONFLICT_MESSAGE = "他の操作により案件が同時に更新されたため削除を中止しました。最新状態を再読込してください。"


def _payload_status(payload: object) -> str:
    data = payload
    if isinstance(payload, str):
        try:
            data = json.loads(payload)
        except ValueError:
            return ""
    return str(data.get("status", "") or "") if isinstance(data, dict) else ""


def delete_case_sqlite(
    conn: sqlite3.Connection,
    case_id: str,
    owner_id: str,
    *,
    expected_revision: int | None = None,
) -> bool:
    """所有者一致の案件を、回付中ロックと revision を検査したうえで条件付き削除し、削除できたかを返す。

    トランザクション未開始なら `BEGIN IMMEDIATE` で書込ロックを先に取得し、状態の読み取りから削除までの間に
    他の操作が案件を回付中（pending_review）へ遷移・更新できないようにする。回付中は CaseDeleteLockedError、
    revision が `expected_revision` と異なる場合は StoreConflictError（いずれも何も削除しない）。
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(
        "SELECT revision, payload_json FROM workbench_cases WHERE case_id = ? AND owner_id = ?",
        (case_id, owner_id),
    ).fetchone()
    if row is None:
        return False
    current_revision = int(row[0])
    if _payload_status(row[1]) == _PENDING_REVIEW_STATUS:
        raise CaseDeleteLockedError(_DELETE_LOCKED_MESSAGE)
    if expected_revision is not None and current_revision != expected_revision:
        raise StoreConflictError(_DELETE_CONFLICT_MESSAGE)
    cur = conn.execute(
        "DELETE FROM workbench_cases WHERE case_id = ? AND owner_id = ? AND revision = ?",
        (case_id, owner_id, current_revision),
    )
    if cur.rowcount == 0:
        raise StoreConflictError(_DELETE_CONFLICT_MESSAGE)
    return True


def cosmos_case_delete_etag(item: dict[str, object], expected_etag: str | None) -> str | None:
    """削除直前に読んだ Cosmos 案件項目の回付中ロックと ETag を検査し、条件付き削除に使う ETag を返す。

    回付中は CaseDeleteLockedError、呼び出し側が読んだ ETag と異なる場合は StoreConflictError。
    """
    if _payload_status(item) == _PENDING_REVIEW_STATUS:
        raise CaseDeleteLockedError(_DELETE_LOCKED_MESSAGE)
    current_etag = str(item.get("_etag", "") or "") or None
    if expected_etag and current_etag and current_etag != expected_etag:
        raise StoreConflictError(_DELETE_CONFLICT_MESSAGE)
    return current_etag or expected_etag or None


def delete_cosmos_case_item(container, item_id: str, owner_id: str, etag: str | None) -> bool:
    """Cosmos 案件項目を ETag 条件付き（If-Match）で削除する（404 は False、412 は StoreConflictError、障害は 503）。"""
    kwargs: dict[str, object] = {}
    if etag:
        from azure.core import MatchConditions

        kwargs = {"etag": etag, "match_condition": MatchConditions.IfNotModified}
    try:
        container.delete_item(item=item_id, partition_key=owner_id, **kwargs)
    except Exception as exc:
        if _is_cosmos_status(exc, 404):
            return False
        if _is_cosmos_status(exc, 412):
            raise StoreConflictError(_DELETE_CONFLICT_MESSAGE) from exc
        logger.error("Workbench Cosmos 案件の条件付き削除に失敗しました: %s", exc)
        raise StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc
    return True


@translate_sqlite_errors
def save_case_sync(
    case: ReviewCase,
    *,
    expected_revision: int | None = None,
    expected_etag: str | None = None,
) -> str | None:
    """案件を原子的に永続保存し、新しい ETag（Cosmos 時）を返す。

    Cosmos 構成時は split-brain を防ぐため SQLite へフォールバックせず、
    競合 (412) は StoreConflictError、障害は StorageUnavailableError を送出する。
    """
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        doc, _ = build_cosmos_case_doc(case)
        try:
            if expected_etag:
                from azure.core import MatchConditions

                saved = container.replace_item(
                    item=doc["id"],
                    body=doc,
                    etag=expected_etag,
                    match_condition=MatchConditions.IfNotModified,
                )
            else:
                saved = container.create_item(body=doc)
            return saved.get("_etag") if isinstance(saved, dict) else None
        except Exception as exc:
            raise cosmos_case_write_error(exc) from exc

    # SQLite WAL（単一環境・ローカル開発/テストの唯一の正）
    with closing(_connect_sqlite()) as conn, conn:
        if expected_revision is None:
            try:
                insert_case_sqlite(conn, case)
            except sqlite3.IntegrityError as exc:
                raise StoreConflictError("同じ案件 ID が既に存在するため作成できませんでした。") from exc
        else:
            cur = conn.execute(
                """
                UPDATE workbench_cases
                   SET revision = ?, updated_at = ?, payload_json = ?
                 WHERE case_id = ? AND owner_id = ? AND revision = ?
                """,
                (case.revision, case.updated_at, case.model_dump_json(), case.case_id, case.owner_id, expected_revision),
            )
            if cur.rowcount == 0:
                raise StoreConflictError("他の操作により案件が同時に更新されました。最新状態を再読込してください。")
    return None


@translate_sqlite_errors
def load_case_with_etag_sync(
    case_id: str,
    owner_id: str,
    model_cls: type[ReviewCase],
) -> tuple[ReviewCase | None, str | None]:
    """所有者チェック付きで (案件, ETag) を読み込む。"""
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        try:
            item = container.read_item(item=f"{_COSMOS_ID_PREFIX}{case_id}", partition_key=owner_id)
            if isinstance(item, dict) and item.get("doc_type") == _COSMOS_DOC_TYPE:
                etag = str(item.get("_etag", "") or "") or None
                return model_cls.model_validate(item), etag
            return None, None
        except Exception as exc:
            if _is_cosmos_status(exc, 404):
                return None, None
            logger.error("Workbench Cosmos 読込失敗: %s", exc)
            raise StorageUnavailableError("案件の読み込みに失敗しました（Cosmos DB 障害）。") from exc

    with closing(_connect_sqlite()) as conn:
        row = conn.execute(
            "SELECT payload_json FROM workbench_cases WHERE case_id = ? AND owner_id = ?",
            (case_id, owner_id),
        ).fetchone()
    if not row:
        return None, None
    return model_cls.model_validate_json(row[0]), None


def load_case_sync(case_id: str, owner_id: str, model_cls: type[ReviewCase]) -> ReviewCase | None:
    case, _ = load_case_with_etag_sync(case_id, owner_id, model_cls)
    return case


@translate_sqlite_errors
def load_case_record_sync(case_id: str, owner_id: str) -> dict[str, object] | None:
    """所有者一致の案件の保存済み生レコード（Cosmos 項目 / SQLite ペイロード）を返す（不在は None・障害は 503）。

    モデル検証を通さないため、原本バイナリの保管先（`source_binary_storage_backend`）のように
    旧バージョンのモデルに無いフィールドも参照できる。案件作成のコミット確認・削除前の保管先解決に使う。
    """
    if not case_id or not owner_id:
        return None
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        try:
            item = container.read_item(item=f"{_COSMOS_ID_PREFIX}{case_id}", partition_key=owner_id)
        except Exception as exc:
            if _is_cosmos_status(exc, 404):
                return None
            logger.error("Workbench Cosmos 案件レコードの読込に失敗しました: %s", exc)
            raise StorageUnavailableError("案件の読み込みに失敗しました（Cosmos DB 障害）。") from exc
        if isinstance(item, dict) and item.get("doc_type") == _COSMOS_DOC_TYPE and item.get("user_id") == owner_id:
            return item
        return None

    with closing(_connect_sqlite()) as conn:
        row = conn.execute(
            "SELECT payload_json FROM workbench_cases WHERE case_id = ? AND owner_id = ?",
            (case_id, owner_id),
        ).fetchone()
    if not row:
        return None
    data = json.loads(row[0])
    return data if isinstance(data, dict) else None


@translate_sqlite_errors
def list_case_summaries_sync(owner_id: str, *, limit: int = 100) -> list[dict[str, object]]:
    """本文全体を読まず、所有者の案件一覧サマリのみを新しい順で返す。"""
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        try:
            query = (
                "SELECT c.case_id, c.domain_id, c.pack_version, c.revision, c.title, c.status, "
                "c.updated_at, ARRAY_LENGTH(c.findings) AS finding_count "
                "FROM c WHERE c.user_id = @owner AND c.doc_type = @dtype "
                "ORDER BY c.updated_at DESC OFFSET 0 LIMIT @lim"
            )
            items = list(
                container.query_items(
                    query=query,
                    parameters=[
                        {"name": "@owner", "value": owner_id},
                        {"name": "@dtype", "value": _COSMOS_DOC_TYPE},
                        {"name": "@lim", "value": limit},
                    ],
                    partition_key=owner_id,
                )
            )
            return [
                {
                    "case_id": it.get("case_id", ""),
                    "domain_id": it.get("domain_id", ""),
                    "pack_version": it.get("pack_version", ""),
                    "revision": it.get("revision", 1),
                    "title": it.get("title", ""),
                    "status": it.get("status", "draft"),
                    "finding_count": int(it.get("finding_count") or 0),
                    "updated_at": it.get("updated_at", ""),
                }
                for it in items
            ]
        except Exception as exc:
            logger.error("Workbench Cosmos 一覧取得失敗: %s", exc)
            raise StorageUnavailableError("案件一覧の取得に失敗しました（Cosmos DB 障害）。") from exc

    with closing(_connect_sqlite()) as conn:
        rows = conn.execute(
            "SELECT payload_json FROM workbench_cases WHERE owner_id = ? ORDER BY updated_at DESC LIMIT ?",
            (owner_id, limit),
        ).fetchall()
    summaries: list[dict[str, object]] = []
    for (raw_json,) in rows:
        data = json.loads(raw_json)
        findings = data.get("findings") or []
        summaries.append(
            {
                "case_id": data.get("case_id", ""),
                "domain_id": data.get("domain_id", ""),
                "pack_version": data.get("pack_version", ""),
                "revision": data.get("revision", 1),
                "title": data.get("title", ""),
                "status": data.get("status", "draft"),
                "finding_count": len(findings),
                "high_count": sum(1 for f in findings if f.get("severity") == "high"),
                "accepted_count": sum(1 for f in findings if f.get("decision") == "accepted"),
                "updated_at": data.get("updated_at", ""),
            }
        )
    return summaries


def clear_sqlite_store_sync() -> None:
    """テスト用: SQLite ストアを初期化する。"""
    with closing(_connect_sqlite()) as conn, conn:
        conn.execute("DELETE FROM workbench_cases")
        conn.execute("DELETE FROM workbench_review_tokens")


# ---------------------------------------------------------------------------
# 承認者リンク（reviewer_token）の O(1) ルックアップ
#   平文トークンは保存せず SHA-256 だけを主キーにする。Cosmos DB では案件の所有者パーティションを
#   トークンから特定するため、専用パーティション `__review_token__` に案件 ID・所有者 ID のみを保存する。
# ---------------------------------------------------------------------------

REVIEW_TOKEN_PARTITION = "__review_token__"
_REVIEW_TOKEN_DOC_TYPE = "workbench_review_token"
_REVIEW_TOKEN_ID_PREFIX = "wb-review-token-"
_REVIEW_TOKEN_TTL_MARGIN_SECONDS = 86_400
_TOKEN_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REVIEW_TOKEN_FIELDS = ("case_id", "owner_id", "request_id", "created_by_auth_mode", "expires_at")


def _validate_token_sha256(token_sha256: str) -> str:
    if not _TOKEN_SHA256_RE.fullmatch(token_sha256 or ""):
        raise ValueError("承認者トークンのハッシュ形式が不正です。")
    return token_sha256


def _review_token_ttl_seconds(expires_at: str) -> int:
    """ルックアップ項目の Cosmos TTL（有効期限 + 1 日の猶予。期限解析不能時は 8 日）。"""
    try:
        expires = datetime.fromisoformat(expires_at)
    except ValueError:
        return 8 * 86_400
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    remaining = int((expires - datetime.now(timezone.utc)).total_seconds())
    return max(remaining, 0) + _REVIEW_TOKEN_TTL_MARGIN_SECONDS


@translate_sqlite_errors
def save_review_token_lookup_sync(
    *,
    token_sha256: str,
    case_id: str,
    owner_id: str,
    request_id: str,
    created_by_auth_mode: str,
    expires_at: str,
) -> None:
    """承認者トークン（SHA-256）→ 案件・所有者のルックアップを新規作成する（同一ハッシュの既存項目は 409）。"""
    _validate_token_sha256(token_sha256)
    record = {
        "case_id": case_id,
        "owner_id": owner_id,
        "request_id": request_id,
        "created_by_auth_mode": created_by_auth_mode,
        "expires_at": expires_at,
    }
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        doc = {
            "id": f"{_REVIEW_TOKEN_ID_PREFIX}{token_sha256}",
            "user_id": REVIEW_TOKEN_PARTITION,
            "doc_type": _REVIEW_TOKEN_DOC_TYPE,
            "token_sha256": token_sha256,
            **record,
            "ttl": _review_token_ttl_seconds(expires_at),
        }
        try:
            container.create_item(body=doc)
        except Exception as exc:
            raise cosmos_case_write_error(exc) from exc
        return

    with closing(_connect_sqlite()) as conn, conn:
        try:
            conn.execute(
                """
                INSERT INTO workbench_review_tokens
                    (token_sha256, case_id, owner_id, request_id, created_by_auth_mode, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (token_sha256, case_id, owner_id, request_id, created_by_auth_mode, expires_at),
            )
        except sqlite3.IntegrityError as exc:
            raise StoreConflictError("同じ承認者トークンが既に登録されています。") from exc


@translate_sqlite_errors
def load_review_token_lookup_sync(token_sha256: str) -> dict[str, str] | None:
    """承認者トークン（SHA-256）から案件 ID・所有者 ID・依頼 ID・作成時認証方式・有効期限を返す（不在は None）。"""
    if not _TOKEN_SHA256_RE.fullmatch(token_sha256 or ""):
        return None
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        try:
            item = container.read_item(item=f"{_REVIEW_TOKEN_ID_PREFIX}{token_sha256}", partition_key=REVIEW_TOKEN_PARTITION)
        except Exception as exc:
            if _is_cosmos_status(exc, 404):
                return None
            logger.error("Workbench 承認者トークンの Cosmos 読込に失敗しました: %s", exc)
            raise StorageUnavailableError("承認者リンクの確認に失敗しました（Cosmos DB 障害）。") from exc
        if (
            not isinstance(item, dict)
            or item.get("doc_type") != _REVIEW_TOKEN_DOC_TYPE
            or item.get("user_id") != REVIEW_TOKEN_PARTITION
            or item.get("token_sha256") != token_sha256
        ):
            return None
        return {key: str(item.get(key, "") or "") for key in _REVIEW_TOKEN_FIELDS}

    with closing(_connect_sqlite()) as conn:
        row = conn.execute(
            """
            SELECT case_id, owner_id, request_id, created_by_auth_mode, expires_at
              FROM workbench_review_tokens
             WHERE token_sha256 = ?
            """,
            (token_sha256,),
        ).fetchone()
    if not row:
        return None
    return dict(zip(_REVIEW_TOKEN_FIELDS, (str(value) for value in row), strict=True))


@translate_sqlite_errors
def delete_review_token_lookup_sync(token_sha256: str) -> bool:
    """承認者トークン（SHA-256）のルックアップを削除し、削除できたかを返す（ワンタイム失効・取下げ時）。"""
    if not _TOKEN_SHA256_RE.fullmatch(token_sha256 or ""):
        return False
    if _is_cosmos_configured():
        container = _get_cosmos_container()
        try:
            container.delete_item(item=f"{_REVIEW_TOKEN_ID_PREFIX}{token_sha256}", partition_key=REVIEW_TOKEN_PARTITION)
        except Exception as exc:
            if _is_cosmos_status(exc, 404):
                return False
            logger.error("Workbench 承認者トークンの Cosmos 削除に失敗しました: %s", exc)
            raise StorageUnavailableError("承認者リンクの失効に失敗しました（Cosmos DB 障害）。") from exc
        return True

    with closing(_connect_sqlite()) as conn, conn:
        cur = conn.execute("DELETE FROM workbench_review_tokens WHERE token_sha256 = ?", (token_sha256,))
        return cur.rowcount > 0
