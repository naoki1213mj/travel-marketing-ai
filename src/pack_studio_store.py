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
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import ValidationError

from src import workbench_store
from src.config import get_settings
from src.domain_packs import ORG_PACK_ID_PREFIX, DomainPack
from src.pack_studio import BUILTIN_PACK_IDS, PackVersionConflictError, ensure_pack_regexes_safe, pack_version_conflict
from src.request_identity import RequestIdentity
from src.workbench_store import ItemTooLargeError, StorageUnavailableError, StoreConflictError

logger = logging.getLogger(__name__)

MAX_CUSTOM_PACKS_PER_OWNER = 20
MAX_ORG_PACKS = 50
MAX_PACK_CHANGE_HISTORY = 20
MAX_CHANGELOG_CHARS = 500
# 組織共有 Pack の保管用の固定所有者 ID（利用者の所有者 ID は user- / anon- 接頭辞のため衝突しない）
ORG_SHARED_OWNER_ID = "__org__"
PACK_ADMIN_ROLE = "Workbench.PackAdmin"
_PACK_ADMIN_OIDS_ENV = "WORKBENCH_PACK_ADMIN_OIDS"
_COSMOS_DOC_TYPE = "workbench_custom_pack"
_COSMOS_ID_PREFIX = "wb-pack-"
_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")

PackScope = Literal["private", "organization"]


class CustomPackLimitError(ValueError):
    """所有者ごとのカスタム Pack 保存上限を超えたときのエラー。"""


@dataclass(frozen=True, slots=True)
class CustomPackRecord:
    """保存済みカスタム Pack と公開範囲・公開メタデータ（組織共有 Pack の公開者・公開日時・変更履歴）。"""

    pack: DomainPack
    scope: PackScope
    metadata: dict[str, Any] = field(default_factory=dict)


def is_org_pack_id(pack_id: str) -> bool:
    """組織共有 Pack の ID 名前空間（`org-` 接頭辞）かを返す。"""
    return (pack_id or "").strip().lower().startswith(ORG_PACK_ID_PREFIX)


def _audience_matches_app(audience: str, client_id: str) -> bool:
    """アクセストークンの `aud` がこのアプリ（`ENTRA_CLIENT_ID`）宛てかを返す。"""
    normalized = (audience or "").strip().lower()
    expected = client_id.strip().lower()
    return bool(normalized) and normalized in {expected, f"api://{expected}"}


def is_pack_admin(identity: RequestIdentity | None) -> bool:
    """組織共有 Pack を公開・更新・削除できる Entra ID 認証済みの管理者かを返す（前提が構成・検証できない場合は拒否）。

    次のすべてを満たす場合だけ True（匿名・信頼境界外のトークン・不正/期限切れの `exp` は identity 解決時点で匿名扱い）。

    1. Entra ID 認証済み（`auth_mode == "delegated"`）で `oid` / `tid` があり、`exp` claim が有効（`exp_valid`）。
       `exp` のないトークンでは管理者にしない
    2. `ENTRA_TENANT_ID` が構成済みで `tid` がそのテナントと一致する（未構成なら誰も管理者にしない）。`iss` claim がある場合は
       Microsoft Entra ID の正規発行者 URL と完全一致する（`iss_valid`）
    3. `oid` が `WORKBENCH_PACK_ADMIN_OIDS`（カンマ区切り）に含まれる、またはアプリロール `Workbench.PackAdmin` を持つ。
       アプリロールは `ENTRA_CLIENT_ID` が構成済みで、トークンの `aud` がこのアプリ（`<client_id>` / `api://<client_id>`）宛ての
       場合だけ信頼する（別アプリ宛てトークンの同名ロールで管理者権限を得る audience 混同を防ぐ）
    """
    if not identity or identity.get("auth_mode") != "delegated":
        return False
    oid = (identity.get("oid") or "").strip().lower()
    tid = (identity.get("tid") or "").strip().lower()
    if not oid or not tid or identity.get("exp_valid") is not True:
        return False
    settings = get_settings()
    expected_tenant = str(settings.get("entra_tenant_id", "") or "").strip().lower()
    if not expected_tenant or tid != expected_tenant:
        return False
    if identity.get("iss") and identity.get("iss_valid") is not True:
        return False
    admin_oids = {item.strip().lower() for item in os.environ.get(_PACK_ADMIN_OIDS_ENV, "").split(",") if item.strip()}
    if oid in admin_oids:
        return True
    roles = identity.get("roles")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles) or PACK_ADMIN_ROLE not in roles:
        return False
    client_id = str(settings.get("entra_client_id", "") or "").strip()
    return bool(client_id) and _audience_matches_app(str(identity.get("aud") or ""), client_id)


def _require_owner(owner_id: str) -> str:
    owner = (owner_id or "").strip()
    if not owner:
        raise ValueError("owner_id が空のためカスタム Pack を操作できません。")
    return owner


def _is_valid_pack_id(pack_id: str) -> bool:
    return bool(_PACK_ID_RE.match(pack_id or ""))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _limit_for_owner(owner: str) -> int:
    return MAX_ORG_PACKS if owner == ORG_SHARED_OWNER_ID else MAX_CUSTOM_PACKS_PER_OWNER


def _limit_error(owner: str = "") -> CustomPackLimitError:
    if owner == ORG_SHARED_OWNER_ID:
        return CustomPackLimitError(f"組織共有 Pack は {MAX_ORG_PACKS} 件まで保存できます。不要な組織共有 Pack を削除してください。")
    return CustomPackLimitError(
        f"カスタム Pack は 1 ユーザーあたり {MAX_CUSTOM_PACKS_PER_OWNER} 件まで保存できます。不要な Pack を削除してください。"
    )


def _parse_meta(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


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
            meta_json TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (owner_id, pack_id)
        )
        """
    )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(workbench_custom_packs)").fetchall()}
    if "meta_json" not in columns:
        # Phase 7C 以前に作成したテーブルへ公開メタデータ列を追加する（並行接続の重複追加は無視）
        try:
            conn.execute("ALTER TABLE workbench_custom_packs ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wb_custom_packs_owner_updated ON workbench_custom_packs (owner_id, updated_at DESC)"
    )
    return conn


def _save_sqlite(
    owner: str,
    pack: DomainPack,
    payload: str,
    updated_at: str,
    expected_version: str | None,
    meta_json: str = "{}",
) -> None:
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
            if count >= _limit_for_owner(owner):
                raise _limit_error(owner)
            conn.execute(
                """
                INSERT INTO workbench_custom_packs (owner_id, pack_id, version, updated_at, payload_json, meta_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (owner, pack.id, pack.version, updated_at, payload, meta_json),
            )
            return
        if stored_version != expected_version:
            raise pack_version_conflict(pack.id, expected_version, stored_version)
        cur = conn.execute(
            """
            UPDATE workbench_custom_packs
               SET version = ?, updated_at = ?, payload_json = ?, meta_json = ?
             WHERE owner_id = ? AND pack_id = ? AND version = ?
            """,
            (pack.version, updated_at, payload, meta_json, owner, pack.id, expected_version),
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


def _save_cosmos(
    owner: str,
    pack: DomainPack,
    payload: str,
    updated_at: str,
    expected_version: str | None,
    meta: dict[str, Any] | None = None,
) -> None:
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
        "meta": meta or {},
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
        if int(counts[0] if counts else 0) >= _limit_for_owner(owner):
            raise _limit_error(owner)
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


def _enforce_pack_namespace(owner: str, pack_id: str) -> None:
    """組織共有 Pack（`org-` 必須）と個人 Pack（`org-` 禁止）の ID 名前空間を分離する。"""
    if owner == ORG_SHARED_OWNER_ID:
        if not is_org_pack_id(pack_id):
            raise ValueError(f"組織共有 Pack の ID は「{ORG_PACK_ID_PREFIX}」で始めてください（指定: {pack_id}）。")
    elif is_org_pack_id(pack_id):
        raise ValueError(
            f"「{ORG_PACK_ID_PREFIX}」で始まる Pack ID は組織共有 Pack 専用です。個人 Pack には別の ID を指定してください。"
        )


def _scope_for_owner(owner: str) -> PackScope:
    return "organization" if owner == ORG_SHARED_OWNER_ID else "private"


def save_custom_pack_sync(
    owner_id: str,
    pack: DomainPack,
    *,
    expected_version: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> DomainPack:
    """所有者のカスタム Pack を原子的な compare-and-swap で新規作成または更新する。

    - `expected_version=None`: 新規作成。同じ ID が既に存在すれば PackVersionConflictError（上書きしない）
    - `expected_version=<保存済み版>`: 更新。未登録・保存済み版と不一致なら PackVersionConflictError
    - 所有者あたり上限件数（新規作成時のみ）・正規表現の安全性・内蔵 Pack ID 衝突・`org-` 名前空間を強制する
    - `metadata` は公開メタデータ（組織共有 Pack の公開者・公開日時・変更履歴）として Pack 本体と同じ項目に保存する

    SQLite は BEGIN IMMEDIATE で版照合・上限判定・書込を原子化する。Cosmos は新規作成を create_item（409）、
    更新を ETag 条件付き replace_item（412）で原子化する（件数照会と作成の間の並行新規作成時のみ上限をわずかに超え得る）。
    """
    owner = _require_owner(owner_id)
    validated = DomainPack.model_validate(pack.model_dump())
    if validated.id in BUILTIN_PACK_IDS:
        raise ValueError(f"Pack ID '{validated.id}' は内蔵 Pack と衝突するため保存できません。")
    _enforce_pack_namespace(owner, validated.id)
    ensure_pack_regexes_safe(validated)
    payload = validated.model_dump_json()
    updated_at = _utc_now()
    meta = dict(metadata or {})
    if workbench_store._is_cosmos_configured():
        _save_cosmos(owner, validated, payload, updated_at, expected_version, meta)
    else:
        _save_sqlite(owner, validated, payload, updated_at, expected_version, json.dumps(meta, ensure_ascii=False))
    return validated


def _list_records(owner: str) -> list[CustomPackRecord]:
    scope = _scope_for_owner(owner)
    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        items = _query_cosmos(
            container,
            "SELECT c.pack_id, c.pack_json, c.meta, c.updated_at FROM c "
            "WHERE c.user_id = @owner AND c.doc_type = @dtype ORDER BY c.updated_at DESC",
            owner,
        )
        rows: list[tuple[str, object, object]] = [
            (str(item.get("pack_id", "")), item.get("pack_json"), item.get("meta")) for item in items if isinstance(item, dict)
        ]
    else:
        with closing(_connect_sqlite()) as conn:
            rows = conn.execute(
                "SELECT pack_id, payload_json, meta_json FROM workbench_custom_packs WHERE owner_id = ? ORDER BY updated_at DESC",
                (owner,),
            ).fetchall()
    records: list[CustomPackRecord] = []
    for pack_id, raw_json, raw_meta in rows:
        pack = _parse_pack(raw_json, source=pack_id)
        if pack is not None:
            records.append(CustomPackRecord(pack=pack, scope=scope, metadata=_parse_meta(raw_meta)))
    return records


def _get_record(owner: str, pack_id: str) -> CustomPackRecord | None:
    if not _is_valid_pack_id(pack_id):
        return None
    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        item = _read_cosmos_item(container, _cosmos_item_id(pack_id), owner)
        if item is None or not _is_owned_pack_doc(item, owner, pack_id):
            return None
        raw_json: object = item.get("pack_json")
        raw_meta: object = item.get("meta")
    else:
        with closing(_connect_sqlite()) as conn:
            row = conn.execute(
                "SELECT payload_json, meta_json FROM workbench_custom_packs WHERE owner_id = ? AND pack_id = ?",
                (owner, pack_id),
            ).fetchone()
        if row is None:
            return None
        raw_json, raw_meta = row
    pack = _parse_pack(raw_json, source=pack_id)
    if pack is None:
        return None
    return CustomPackRecord(pack=pack, scope=_scope_for_owner(owner), metadata=_parse_meta(raw_meta))


def list_custom_pack_records_sync(owner_id: str) -> list[CustomPackRecord]:
    """所有者のカスタム Pack を公開メタデータ付きで更新が新しい順に返す。"""
    return _list_records(_require_owner(owner_id))


def list_custom_packs_sync(owner_id: str) -> list[DomainPack]:
    """所有者のカスタム Pack を更新が新しい順に返す。"""
    return [record.pack for record in list_custom_pack_records_sync(owner_id)]


def get_custom_pack_record_sync(owner_id: str, pack_id: str) -> CustomPackRecord | None:
    """所有者一致のカスタム Pack を公開メタデータ付きで返す（他所有者の Pack・未登録は None）。"""
    return _get_record(_require_owner(owner_id), pack_id)


def get_custom_pack_sync(owner_id: str, pack_id: str) -> DomainPack | None:
    """所有者一致のカスタム Pack を返す（他所有者の Pack・未登録は None）。"""
    record = get_custom_pack_record_sync(owner_id, pack_id)
    return record.pack if record is not None else None


# ---------------------------------------------------------------------------
# 組織共有 Pack（owner_id = "__org__"・ID は org- 必須・Entra ID 認証済み利用者だけに API 層で返却）
# ---------------------------------------------------------------------------


def list_org_pack_records_sync() -> list[CustomPackRecord]:
    """組織共有 Pack を公開メタデータ付きで返す（呼び出し側で Entra ID 認証済みであることを確認すること）。"""
    return _list_records(ORG_SHARED_OWNER_ID)


def get_org_pack_record_sync(pack_id: str) -> CustomPackRecord | None:
    """組織共有 Pack を返す（`org-` 以外の ID は常に None）。"""
    if not is_org_pack_id(pack_id):
        return None
    return _get_record(ORG_SHARED_OWNER_ID, pack_id)


def get_org_pack_sync(pack_id: str) -> DomainPack | None:
    record = get_org_pack_record_sync(pack_id)
    return record.pack if record is not None else None


def save_org_pack_sync(
    pack: DomainPack,
    *,
    expected_version: str | None,
    published_by: str,
    changelog: str = "",
) -> CustomPackRecord:
    """組織共有 Pack を公開者・公開日時・変更履歴（最新 20 件）付きで CAS 保存する（管理者判定は呼び出し側）。"""
    if not is_org_pack_id(pack.id):
        raise ValueError(f"組織共有 Pack の ID は「{ORG_PACK_ID_PREFIX}」で始めてください（指定: {pack.id}）。")
    existing = get_org_pack_record_sync(pack.id) if expected_version is not None else None
    history = existing.metadata.get("change_history", []) if existing is not None else []
    published_at = _utc_now()
    entry = {
        "version": pack.version,
        "published_by": (published_by or "").strip()[:200],
        "published_at": published_at,
        "changelog": re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", changelog or "").strip()[:MAX_CHANGELOG_CHARS],
    }
    metadata: dict[str, Any] = {
        "published_by": entry["published_by"],
        "published_at": published_at,
        "changelog": entry["changelog"],
        "change_history": [entry, *[item for item in history if isinstance(item, dict)]][:MAX_PACK_CHANGE_HISTORY],
    }
    saved = save_custom_pack_sync(ORG_SHARED_OWNER_ID, pack, expected_version=expected_version, metadata=metadata)
    return CustomPackRecord(pack=saved, scope="organization", metadata=metadata)


def delete_org_pack_sync(pack_id: str) -> bool:
    """組織共有 Pack を削除する（管理者判定は呼び出し側）。"""
    if not is_org_pack_id(pack_id):
        return False
    return delete_custom_pack_sync(ORG_SHARED_OWNER_ID, pack_id)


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
