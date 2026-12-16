"""Rule Pack Studio カスタム Pack の所有者分離永続ストア。

バックエンド選択は `src/workbench_store.py` と完全に同一:
- COSMOS_DB_ENDPOINT 構成時は Cosmos DB（`workbench_cases` コンテナ・パーティションキー `user_id` = 所有者）を
  唯一の正とし、障害時に SQLite へフォールバックせず StorageUnavailableError（HTTP 503）で fail-closed にする。
- 未構成時（ローカル開発・テスト）は同じ SQLite DB の `workbench_custom_packs` テーブルを唯一の正とする。

所有者 ID はパーティションキー（Cosmos）/ 複合主キー（SQLite）に含めるため、他の所有者の Pack を
読み取り・上書き・削除することはできない。

保存は新規作成（`expected_version=None`）と更新（`expected_version=<保存済み版>`）を区別する原子的な
compare-and-swap で行う。SQLite は `BEGIN IMMEDIATE` 内で版を照合し、Cosmos は新規作成を `create_item`
（既存 ID は 409）、更新を `_etag` + `IfNotModified` 付き `replace_item`（競合は 412）で行う。
いずれの競合も PackVersionConflictError（HTTP 409 相当）として返し、別タブ・別操作の Pack を黙って上書きしない。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from src import workbench_store
from src.domain_packs import DomainPack
from src.pack_studio import BUILTIN_PACK_IDS, PackVersionConflictError, ensure_pack_regexes_safe, pack_version_conflict
from src.workbench_store import ItemTooLargeError, StorageUnavailableError, StoreConflictError

logger = logging.getLogger(__name__)

MAX_CUSTOM_PACKS_PER_OWNER = 20
_COSMOS_DOC_TYPE = "workbench_custom_pack"
_COSMOS_ID_PREFIX = "wb-pack-"
_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")


class CustomPackLimitError(ValueError):
    """所有者ごとのカスタム Pack 保存上限を超えたときのエラー。"""


def _require_owner(owner_id: str) -> str:
    owner = (owner_id or "").strip()
    if not owner:
        raise ValueError("owner_id が空のためカスタム Pack を操作できません。")
    return owner


def _is_valid_pack_id(pack_id: str) -> bool:
    return bool(_PACK_ID_RE.match(pack_id or ""))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _limit_error() -> CustomPackLimitError:
    return CustomPackLimitError(
        f"カスタム Pack は 1 ユーザーあたり {MAX_CUSTOM_PACKS_PER_OWNER} 件まで保存できます。不要な Pack を削除してください。"
    )


def _parse_pack(raw_json: object, *, source: str) -> DomainPack | None:
    if not isinstance(raw_json, str):
        logger.warning("カスタム Pack の保存データ形式が不正なためスキップしました (%s)", source)
        return None
    try:
        return DomainPack.model_validate_json(raw_json)
    except ValidationError as exc:
        logger.warning("カスタム Pack の検証に失敗したためスキップしました (%s): %s", source, exc)
        return None


# ---------------------------------------------------------------------------
# SQLite（COSMOS_DB_ENDPOINT 未構成時のみ）
# ---------------------------------------------------------------------------


def _connect_sqlite() -> sqlite3.Connection:
    conn = sqlite3.connect(workbench_store._resolve_db_path(), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workbench_custom_packs (
            owner_id TEXT NOT NULL,
            pack_id TEXT NOT NULL,
            version TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (owner_id, pack_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wb_custom_packs_owner_updated ON workbench_custom_packs (owner_id, updated_at DESC)"
    )
    return conn


def _save_sqlite(owner: str, pack: DomainPack, payload: str, updated_at: str, expected_version: str | None) -> None:
    """BEGIN IMMEDIATE 内で保存済み版を照合してから新規作成 / 更新する（上限判定も同一トランザクション）。"""
    with closing(_connect_sqlite()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT version FROM workbench_custom_packs WHERE owner_id = ? AND pack_id = ?",
            (owner, pack.id),
        ).fetchone()
        stored_version = str(row[0]) if row is not None else None
        if expected_version is None:
            if row is not None:
                raise pack_version_conflict(pack.id, expected_version, stored_version)
            (count,) = conn.execute(
                "SELECT COUNT(*) FROM workbench_custom_packs WHERE owner_id = ?",
                (owner,),
            ).fetchone()
            if count >= MAX_CUSTOM_PACKS_PER_OWNER:
                raise _limit_error()
            conn.execute(
                """
                INSERT INTO workbench_custom_packs (owner_id, pack_id, version, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (owner, pack.id, pack.version, updated_at, payload),
            )
            return
        if stored_version != expected_version:
            raise pack_version_conflict(pack.id, expected_version, stored_version)
        cur = conn.execute(
            """
            UPDATE workbench_custom_packs
               SET version = ?, updated_at = ?, payload_json = ?
             WHERE owner_id = ? AND pack_id = ? AND version = ?
            """,
            (pack.version, updated_at, payload, owner, pack.id, expected_version),
        )
        if cur.rowcount != 1:
            raise pack_version_conflict(pack.id, expected_version, stored_version)


# ---------------------------------------------------------------------------
# Cosmos DB（COSMOS_DB_ENDPOINT 構成時は唯一の正・fail-closed）
# ---------------------------------------------------------------------------


def _cosmos_item_id(pack_id: str) -> str:
    return f"{_COSMOS_ID_PREFIX}{pack_id}"


def _read_cosmos_item(container: Any, item_id: str, owner: str) -> dict[str, Any] | None:
    try:
        item = container.read_item(item=item_id, partition_key=owner)
    except Exception as exc:  # azure-cosmos の例外型を直接依存せず 404 と障害を判別する
        if workbench_store._is_cosmos_status(exc, 404):
            return None
        logger.error("カスタム Pack の Cosmos 読込に失敗: %s", exc)
        raise StorageUnavailableError("カスタム Pack の読み込みに失敗しました（Cosmos DB 障害）。") from exc
    return item if isinstance(item, dict) else None


def _is_owned_pack_doc(item: dict[str, Any] | None, owner: str, pack_id: str) -> bool:
    return (
        item is not None
        and item.get("doc_type") == _COSMOS_DOC_TYPE
        and item.get("user_id") == owner
        and item.get("pack_id") == pack_id
    )


def _query_cosmos(container: Any, query: str, owner: str) -> list[Any]:
    try:
        return list(
            container.query_items(
                query=query,
                parameters=[
                    {"name": "@owner", "value": owner},
                    {"name": "@dtype", "value": _COSMOS_DOC_TYPE},
                ],
                partition_key=owner,
            )
        )
    except Exception as exc:  # 障害時は SQLite へフォールバックせず 503 にする
        logger.error("カスタム Pack の Cosmos 照会に失敗: %s", exc)
        raise StorageUnavailableError("カスタム Pack の取得に失敗しました（Cosmos DB 障害）。") from exc


def _stored_cosmos_version(item: dict[str, Any]) -> str | None:
    """Cosmos 項目に保存された Pack の版を返す（pack_json を正とし、読めない場合は項目の version 属性）。"""
    raw_json = item.get("pack_json")
    if isinstance(raw_json, str):
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("version"), str):
            return parsed["version"]
    version = item.get("version")
    return version if isinstance(version, str) else None


def _cosmos_pack_write_error(exc: Exception, pack_id: str, expected_version: str | None) -> Exception:
    """Cosmos 書込例外を Pack ストアのドメイン例外（409 / 413 / 503）へ変換する。

    CosmosResourceExistsError（409: 新規作成と既存 ID の衝突）と CosmosAccessConditionFailedError
    （412: ETag 不一致）はどちらも status_code で判別し、PackVersionConflictError にする。
    """
    if workbench_store._is_cosmos_status(exc, 409) or workbench_store._is_cosmos_status(exc, 412):
        return pack_version_conflict(pack_id, expected_version, "（同時更新により変更済み）")
    if workbench_store._is_cosmos_status(exc, 413):
        return ItemTooLargeError("カスタム Pack が Cosmos DB の 2MB 項目上限を超過しました。")
    logger.error("カスタム Pack の Cosmos 保存に失敗: %s", exc)
    return StorageUnavailableError("カスタム Pack の保存に失敗しました（Cosmos DB 障害）。")


def _save_cosmos(owner: str, pack: DomainPack, payload: str, updated_at: str, expected_version: str | None) -> None:
    container = workbench_store._get_cosmos_container()
    item_id = _cosmos_item_id(pack.id)
    doc: dict[str, object] = {
        "id": item_id,
        "user_id": owner,
        "doc_type": _COSMOS_DOC_TYPE,
        "pack_id": pack.id,
        "version": pack.version,
        "name": pack.name,
        "rule_count": len(pack.rules),
        "required_item_count": len(pack.required_items),
        "pack_json": payload,
        "updated_at": updated_at,
        "ttl": -1,
    }
    if workbench_store.cosmos_wire_size(doc) > workbench_store.MAX_COSMOS_ITEM_BYTES:
        raise ItemTooLargeError("カスタム Pack が Cosmos DB の 2MB 項目上限を超過しました。ルールまたはサンプル原稿を減らしてください。")

    existing = _read_cosmos_item(container, item_id, owner)
    if existing is not None and not _is_owned_pack_doc(existing, owner, pack.id):
        raise StoreConflictError("同じ ID の別種データが存在するためカスタム Pack を保存できません。")

    if expected_version is None:
        if existing is not None:
            raise pack_version_conflict(pack.id, expected_version, _stored_cosmos_version(existing))
        counts = _query_cosmos(
            container,
            "SELECT VALUE COUNT(1) FROM c WHERE c.user_id = @owner AND c.doc_type = @dtype",
            owner,
        )
        if int(counts[0] if counts else 0) >= MAX_CUSTOM_PACKS_PER_OWNER:
            raise _limit_error()
        try:
            container.create_item(body=doc)
        except Exception as exc:  # azure-cosmos の例外型を直接依存せず status_code で 409 / 413 / 障害を判別する
            raise _cosmos_pack_write_error(exc, pack.id, expected_version) from exc
        return

    stored_version = _stored_cosmos_version(existing) if existing is not None else None
    etag = existing.get("_etag") if existing is not None else None
    if existing is None or stored_version != expected_version or not isinstance(etag, str) or not etag:
        raise pack_version_conflict(pack.id, expected_version, stored_version)
    from azure.core import MatchConditions

    try:
        container.replace_item(
            item=item_id,
            body=doc,
            etag=etag,
            match_condition=MatchConditions.IfNotModified,
        )
    except Exception as exc:  # azure-cosmos の例外型を直接依存せず status_code で 412 / 413 / 障害を判別する
        raise _cosmos_pack_write_error(exc, pack.id, expected_version) from exc


# ---------------------------------------------------------------------------
# 公開 API
# ---------------------------------------------------------------------------


def save_custom_pack_sync(owner_id: str, pack: DomainPack, *, expected_version: str | None = None) -> DomainPack:
    """所有者のカスタム Pack を原子的な compare-and-swap で新規作成または更新する。

    - `expected_version=None`: 新規作成。同じ ID が既に存在すれば PackVersionConflictError（上書きしない）
    - `expected_version=<保存済み版>`: 更新。未登録・保存済み版と不一致なら PackVersionConflictError
    - 所有者あたり上限件数（新規作成時のみ）・正規表現の安全性・内蔵 Pack ID 衝突を強制する

    SQLite は BEGIN IMMEDIATE で版照合・上限判定・書込を原子化する。Cosmos は新規作成を create_item（409）、
    更新を ETag 条件付き replace_item（412）で原子化する（件数照会と作成の間の並行新規作成時のみ上限をわずかに超え得る）。
    """
    owner = _require_owner(owner_id)
    validated = DomainPack.model_validate(pack.model_dump())
    if validated.id in BUILTIN_PACK_IDS:
        raise ValueError(f"Pack ID '{validated.id}' は内蔵 Pack と衝突するため保存できません。")
    ensure_pack_regexes_safe(validated)
    payload = validated.model_dump_json()
    updated_at = _utc_now()
    if workbench_store._is_cosmos_configured():
        _save_cosmos(owner, validated, payload, updated_at, expected_version)
    else:
        _save_sqlite(owner, validated, payload, updated_at, expected_version)
    return validated


def list_custom_packs_sync(owner_id: str) -> list[DomainPack]:
    """所有者のカスタム Pack を更新が新しい順に返す。"""
    owner = _require_owner(owner_id)
    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        items = _query_cosmos(
            container,
            "SELECT c.pack_id, c.pack_json, c.updated_at FROM c "
            "WHERE c.user_id = @owner AND c.doc_type = @dtype ORDER BY c.updated_at DESC",
            owner,
        )
        packs = [
            _parse_pack(item.get("pack_json"), source=str(item.get("pack_id", "")))
            for item in items
            if isinstance(item, dict)
        ]
        return [pack for pack in packs if pack is not None]

    with closing(_connect_sqlite()) as conn:
        rows = conn.execute(
            "SELECT pack_id, payload_json FROM workbench_custom_packs WHERE owner_id = ? ORDER BY updated_at DESC",
            (owner,),
        ).fetchall()
    packs = [_parse_pack(raw_json, source=pack_id) for pack_id, raw_json in rows]
    return [pack for pack in packs if pack is not None]


def get_custom_pack_sync(owner_id: str, pack_id: str) -> DomainPack | None:
    """所有者一致のカスタム Pack を返す（他所有者の Pack・未登録は None）。"""
    owner = _require_owner(owner_id)
    if not _is_valid_pack_id(pack_id):
        return None
    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        item = _read_cosmos_item(container, _cosmos_item_id(pack_id), owner)
        if item is None or not _is_owned_pack_doc(item, owner, pack_id):
            return None
        return _parse_pack(item.get("pack_json"), source=pack_id)

    with closing(_connect_sqlite()) as conn:
        row = conn.execute(
            "SELECT payload_json FROM workbench_custom_packs WHERE owner_id = ? AND pack_id = ?",
            (owner, pack_id),
        ).fetchone()
    return _parse_pack(row[0], source=pack_id) if row else None


def delete_custom_pack_sync(owner_id: str, pack_id: str) -> bool:
    """所有者一致のカスタム Pack を削除し、削除できたかを返す。"""
    owner = _require_owner(owner_id)
    if not _is_valid_pack_id(pack_id):
        return False
    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        item_id = _cosmos_item_id(pack_id)
        if not _is_owned_pack_doc(_read_cosmos_item(container, item_id, owner), owner, pack_id):
            return False
        try:
            container.delete_item(item=item_id, partition_key=owner)
        except Exception as exc:  # 障害時は SQLite へフォールバックせず 503 にする
            if workbench_store._is_cosmos_status(exc, 404):
                return False
            logger.error("カスタム Pack の Cosmos 削除に失敗: %s", exc)
            raise StorageUnavailableError("カスタム Pack の削除に失敗しました（Cosmos DB 障害）。") from exc
        return True

    with closing(_connect_sqlite()) as conn, conn:
        cur = conn.execute(
            "DELETE FROM workbench_custom_packs WHERE owner_id = ? AND pack_id = ?",
            (owner, pack_id),
        )
        return cur.rowcount > 0


def clear_sqlite_custom_packs_sync() -> None:
    """テスト用: SQLite のカスタム Pack テーブルを初期化する。"""
    with closing(_connect_sqlite()) as conn, conn:
        conn.execute("DELETE FROM workbench_custom_packs")


__all__ = [
    "MAX_CUSTOM_PACKS_PER_OWNER",
    "CustomPackLimitError",
    "PackVersionConflictError",
    "clear_sqlite_custom_packs_sync",
    "delete_custom_pack_sync",
    "get_custom_pack_sync",
    "list_custom_packs_sync",
    "save_custom_pack_sync",
]
