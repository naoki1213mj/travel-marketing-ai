"""ワークベンチ案件の原本 Office バイナリ（.docx / .pptx / .xlsx）保管ストア。

- バックエンド選択は `src/workbench_store.py` と完全に同一（Cosmos DB 構成時は Cosmos を唯一の正とし、
  障害時に SQLite へフォールバックせず StorageUnavailableError を送出する）。
- Cosmos DB では同一コンテナ (`workbench_cases`) に `doc_type = "workbench_source_binary"` の
  コンパニオン項目として保存する。パーティションキー `user_id` に所有者 ID を入れることで、
  他の所有者のパーティションからは物理的に読めない（所有者分離）。
  案件一覧クエリは `doc_type = 'workbench_case'` で絞り込むため一覧を汚染しない。
- Cosmos 項目の 2MB 上限に対する安全マージンとして生バイト 1.2MB 超は保存をスキップし、
  案件作成は失敗させない（テキスト審査・監査エクスポートは引き続き利用可能）。
- 案件作成時の原本保存は `save_case_and_binary_sync` で案件と原子的に行い（SQLite は単一トランザクション、
  Cosmos は Transactional Batch またはステージング TTL + 補償削除）、失敗した案件作成が永続 (ttl=-1) の
  孤児原本を残さないようにする。保存は新規作成のみで、既存項目を上書きしない。
- 読み込み時は保存済み SHA-256 と実データを照合し、改ざん・破損を検出したら ValueError を送出する。
- 案件削除時は `delete_case_and_binary_sync` で案件と原本を所有者チェック付きで削除する。
- `WORKBENCH_BLOB_STORAGE_ACCOUNT_URL` 構成時は Azure Blob Storage（Managed Identity・共有キー不使用）に
  最大 50MB まで保管する。Blob 名は `{所有者 ID の SHA-256 先頭 32 桁}/{案件 ID}{拡張子}` で
  所有者ごとに名前空間を分離し、メタデータの所有者ハッシュと SHA-256 を読み込み時に検証する。案件作成は
  Blob を先に新規作成（上書き禁止）してから案件を保存する。案件保存が例外になった場合は、案件が未コミットと
  確定できたときだけ Blob を補償削除し、応答ロスト等でコミット済み・確認不能な場合は Blob を保持する。
  案件削除は案件を先に削除し、成功後に原本 Blob を削除する（案件削除の失敗で原本だけが消えることはない）。
  Blob Storage 障害時は Cosmos DB / SQLite へフォールバックせず StorageUnavailableError（503）を送出する。
- 原本の保管先は案件ごとに `storage_backend`（"blob" / "cosmos_inline" / "sqlite"）として記録し、読込・削除は
  記録された保管先へ直接ルーティングする。Blob の有効化・無効化（ロールバック）で既存原本を孤児化・喪失させない。
  保管先が未記録の旧案件は構成中のバックエンドを先に参照し、未検出（404）のときだけ旧ストアへフォールバックする。
- 正本（"master:{SHA-256 先頭 16 桁}:{nonce}"）・固定承認版（"approved_artifact:{SHA-256 先頭 16 桁}:{nonce}"）・2 稿目以降の
  原本（"rev-{n}-{SHA-256 先頭 8 桁}:{nonce}"）は段階保存ごとに一意な物理スロットとして別途保管し（`save_case_slot_binary_sync` /
  `load_case_slot_binary_sync`）、案件の CAS 保存より前に段階保存する。同一内容でも操作ごとに nonce が異なるため、CAS に
  敗れた要求の補償削除が別の操作の確定済みスロットを削除・上書きすることはない。
  旧形式のスロット名（"master" / "approved_artifact" / "rev-{n}" / nonce なし）も読込・削除できる。案件削除時に原本と合わせて一括削除する。
- SQLite のロック競合・I/O 障害（`sqlite3.Error`、一意制約違反を除く）は StorageUnavailableError（503）へ変換する。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError

from src import workbench_store

if TYPE_CHECKING:
    from src.workbench import ReviewCase

logger = logging.getLogger(__name__)

MAX_COSMOS_BINARY_BYTES = 1_200_000  # 生 1.2MB → base64 約 1.6MB（Cosmos 2MB 項目上限に対する安全マージン）
MAX_COSMOS_BATCH_BYTES = 1_850_000  # Transactional Batch の 2MB 要求上限に対する安全マージン
COSMOS_STAGING_TTL_SECONDS = 3_600  # 段階作成時、案件作成が確定するまで原本項目に付与する自動失効 TTL
MAX_SQLITE_BINARY_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_BLOB_BINARY_BYTES = 50 * 1024 * 1024  # 50 MB（Azure Blob Storage バックエンド）
DEFAULT_MAX_OFFICE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB（Blob 非構成時の Office アップロード上限）
PRESERVABLE_OFFICE_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx"})

SourceBinaryStorageBackend = Literal["blob", "cosmos_inline", "sqlite"]
STORAGE_BACKEND_BLOB: SourceBinaryStorageBackend = "blob"
STORAGE_BACKEND_COSMOS_INLINE: SourceBinaryStorageBackend = "cosmos_inline"
STORAGE_BACKEND_SQLITE: SourceBinaryStorageBackend = "sqlite"
# ReviewCase 上で原本の保管先を記録するフィールド名（モデルに定義されている場合だけ記録する）
CASE_STORAGE_BACKEND_FIELD = "source_binary_storage_backend"
_STORAGE_BACKEND_ALIASES: dict[str, SourceBinaryStorageBackend] = {
    "blob": STORAGE_BACKEND_BLOB,
    "cosmos_inline": STORAGE_BACKEND_COSMOS_INLINE,
    "cosmos": STORAGE_BACKEND_COSMOS_INLINE,
    "sqlite": STORAGE_BACKEND_SQLITE,
}

_COSMOS_BINARY_DOC_TYPE = "workbench_source_binary"
_COSMOS_BINARY_ID_PREFIX = "wb-bin-"
_MAX_FILENAME_CHARS = 120
_FILENAME_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BLOB_DEFAULT_CONTAINER = "workbench-originals"
_BLOB_CASE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BLOB_OWNER_PREFIX_CHARS = 32
_OFFICE_CONTENT_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_blob_container_cache: Any = None
_blob_container_cache_key: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class BinaryStoreResult:
    """原本バイナリ保存の結果（保存スキップ時も例外ではなく stored=False と理由を返す）。

    `backend` は判定時に構成されていた案件ストア種別（blob / cosmos / sqlite・後方互換用）、
    `storage_backend` は原本を実際に保管する場所（blob / cosmos_inline / sqlite。保管しない場合は None）。
    """

    stored: bool
    sha256: str
    size_bytes: int
    ext: str
    note: str = ""
    backend: str = ""
    storage_backend: SourceBinaryStorageBackend | None = None


@dataclass(frozen=True, slots=True)
class StoredSourceBinary:
    """所有者チェックと SHA-256 照合を通過した原本バイナリ（`storage_backend` は読み込んだ保管先）。"""

    case_id: str
    ext: str
    filename: str
    sha256: str
    size_bytes: int
    payload: bytes
    created_at: str
    storage_backend: SourceBinaryStorageBackend | None = None


@dataclass(frozen=True, slots=True)
class PreparedSourceBinary:
    """保存前に検証済みの原本バイナリ（`result.stored=False` の場合は保管しない理由付き）。"""

    case_id: str
    owner_id: str
    filename: str
    ext: str
    sha256: str
    size_bytes: int
    payload: bytes
    result: BinaryStoreResult


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_source_filename(filename: str) -> tuple[str, str]:
    """パス要素と制御文字を除去したファイル名（最大 120 文字・拡張子は保持）と小文字拡張子を返す。"""
    base = re.split(r"[\\/]", filename or "")[-1]
    cleaned = _FILENAME_CONTROL_RE.sub("", base).strip()
    suffix = PurePath(cleaned).suffix if cleaned else ""
    if len(cleaned) > _MAX_FILENAME_CHARS:
        if suffix and len(suffix) < _MAX_FILENAME_CHARS:
            cleaned = cleaned[: _MAX_FILENAME_CHARS - len(suffix)] + suffix
        else:
            cleaned = cleaned[:_MAX_FILENAME_CHARS]
    return cleaned, suffix.lower()


def _ensure_binary_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workbench_binaries (
            case_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            ext TEXT NOT NULL,
            filename TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            payload BLOB NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )


def _connect_sqlite() -> sqlite3.Connection:
    """案件テーブルと原本テーブルを同一 DB・同一接続で扱う（案件＋原本の単一トランザクション作成用）。"""
    conn = workbench_store._connect_sqlite()
    _ensure_binary_table(conn)
    return conn


def _skip(sha256: str, size_bytes: int, ext: str, backend: str, note: str) -> BinaryStoreResult:
    return BinaryStoreResult(
        stored=False,
        sha256=sha256,
        size_bytes=size_bytes,
        ext=ext,
        note=note,
        backend=backend,
    )


# ---------------------------------------------------------------------------
# Azure Blob Storage バックエンド（最大 50MB・所有者名前空間分離・Managed Identity）
# ---------------------------------------------------------------------------


def is_blob_binary_store_configured() -> bool:
    """原本保管に Azure Blob Storage を使う構成か（`WORKBENCH_DISABLE_BLOB` で明示的に無効化可能）。"""
    if os.environ.get("WORKBENCH_DISABLE_BLOB", "").strip().lower() in {"1", "true", "yes"}:
        return False
    return bool(os.environ.get("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", "").strip())


def _blob_container_name() -> str:
    return os.environ.get("WORKBENCH_BLOB_CONTAINER", _BLOB_DEFAULT_CONTAINER).strip() or _BLOB_DEFAULT_CONTAINER


def get_max_office_upload_bytes() -> int:
    """Office 原本として受け付ける最大サイズ（Blob 構成時 50MB・それ以外 10MB）を返す。"""
    return MAX_BLOB_BINARY_BYTES if is_blob_binary_store_configured() else DEFAULT_MAX_OFFICE_UPLOAD_BYTES


def normalize_storage_backend(value: object) -> SourceBinaryStorageBackend | None:
    """記録済みの原本保管先を正規化する（未記録は None、旧表記 "cosmos" は "cosmos_inline"、未知の値は ValueError）。"""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    normalized = _STORAGE_BACKEND_ALIASES.get(text)
    if normalized is None:
        raise ValueError(f"未知の原本保管先です: {text[:32]}")
    return normalized


def configured_storage_backend() -> SourceBinaryStorageBackend:
    """新規の原本保存に使う保管先（Blob > Cosmos DB > SQLite）を返す。"""
    if is_blob_binary_store_configured():
        return STORAGE_BACKEND_BLOB
    return STORAGE_BACKEND_COSMOS_INLINE if workbench_store._is_cosmos_configured() else STORAGE_BACKEND_SQLITE


def get_active_binary_storage_info() -> dict[str, object]:
    """原本保管に使用中のバックエンドと保管可能な最大サイズ（バイト）を返す。"""
    if is_blob_binary_store_configured():
        return {"backend": "blob", "max_binary_bytes": MAX_BLOB_BINARY_BYTES}
    if workbench_store._is_cosmos_configured():
        return {"backend": "cosmos", "max_binary_bytes": MAX_COSMOS_BINARY_BYTES}
    return {"backend": "sqlite", "max_binary_bytes": MAX_SQLITE_BINARY_BYTES}


def reset_blob_client_cache() -> None:
    """テスト用: Blob コンテナクライアントのキャッシュをリセットする。"""
    global _blob_container_cache, _blob_container_cache_key
    _blob_container_cache = None
    _blob_container_cache_key = None


def _get_blob_container_client() -> Any:
    """Managed Identity（DefaultAzureCredential）で認証した Blob コンテナクライアントを返す（不可なら 503）。

    `WORKBENCH_DISABLE_BLOB` は新規保存先の選択だけを無効化し、保管先が Blob と記録された既存原本の読込・削除は継続できる。
    """
    global _blob_container_cache, _blob_container_cache_key
    account_url = os.environ.get("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", "").strip()
    container_name = _blob_container_name()
    cache_key = (account_url, container_name)
    if _blob_container_cache is not None and _blob_container_cache_key == cache_key:
        return _blob_container_cache
    if not account_url:
        logger.error("Workbench 原本が Blob Storage に保管されていますが WORKBENCH_BLOB_STORAGE_ACCOUNT_URL が未構成です。")
        raise workbench_store.StorageUnavailableError(
            "原本ファイルは Azure Blob Storage に保管されていますが、保管ストアの接続先が未構成です。"
        )
    if not account_url.lower().startswith("https://"):
        logger.error("Workbench Blob Storage の URL が https ではないため接続を拒否しました。")
        raise workbench_store.StorageUnavailableError("原本保管ストア（Azure Blob Storage）の構成が不正です（https 必須）。")
    try:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        service = BlobServiceClient(account_url, credential=DefaultAzureCredential())
        container = service.get_container_client(container_name)
    except Exception as exc:
        logger.error("Workbench Blob Storage クライアントの初期化に失敗しました（フォールバックせず 503）: %s", exc)
        raise workbench_store.StorageUnavailableError("原本保管ストア（Azure Blob Storage）へ接続できませんでした。") from exc
    _blob_container_cache = container
    _blob_container_cache_key = cache_key
    return container


def _blob_status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        return status
    try:
        from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
    except ImportError:
        return None
    if isinstance(exc, ResourceNotFoundError):
        return 404
    if isinstance(exc, ResourceExistsError):
        return 409
    return None


def _owner_sha256(owner_id: str) -> str:
    return hashlib.sha256(owner_id.encode("utf-8")).hexdigest()


def _blob_prefix(case_id: str, owner_id: str) -> str:
    """所有者ハッシュで名前空間を分離した Blob 名の接頭辞（`{owner_hash}/{case_id}`）を返す。"""
    if not _BLOB_CASE_ID_RE.fullmatch(case_id):
        raise ValueError("Blob Storage に保管できない案件 ID です（英数字・ハイフン・アンダースコア 64 文字以内）。")
    return f"{_owner_sha256(owner_id)[:_BLOB_OWNER_PREFIX_CHARS]}/{case_id}"


def _blob_unavailable(action: str, exc: Exception) -> workbench_store.StorageUnavailableError:
    logger.error("Workbench 原本バイナリの Blob %s に失敗しました（フォールバックせず 503）: %s", action, exc)
    return workbench_store.StorageUnavailableError(f"原本ファイルの{action}に失敗しました（Azure Blob Storage 障害）。")


def _find_case_blob_names(container: Any, case_id: str, owner_id: str) -> list[str]:
    """所有者名前空間内にある案件の原本 Blob 名（保持対象拡張子のみ）を返す。"""
    prefix = _blob_prefix(case_id, owner_id)
    allowed = {f"{prefix}{ext}" for ext in PRESERVABLE_OFFICE_EXTENSIONS}
    try:
        return sorted(
            str(item.name)
            for item in container.list_blobs(name_starts_with=f"{prefix}.")
            if str(getattr(item, "name", "")) in allowed
        )
    except Exception as exc:
        raise _blob_unavailable("確認", exc) from exc


def _upload_source_blob(binary: PreparedSourceBinary) -> str:
    """原本を新規作成のみ（overwrite=False）で Blob へ保存し、Blob 名を返す（既存は StoreConflictError）。"""
    try:
        from azure.storage.blob import ContentSettings
    except ImportError as exc:
        raise _blob_unavailable("保存", exc) from exc

    container = _get_blob_container_client()
    if _find_case_blob_names(container, binary.case_id, binary.owner_id):
        raise workbench_store.StoreConflictError("同じ案件 ID の原本ファイルが既に存在するため保存できませんでした。")
    blob_name = f"{_blob_prefix(binary.case_id, binary.owner_id)}{binary.ext}"
    metadata = {
        "owner_id_sha256": _owner_sha256(binary.owner_id),
        "case_id": binary.case_id,
        "sha256": binary.sha256,
        "filename_b64": base64.urlsafe_b64encode(binary.filename.encode("utf-8")).decode("ascii"),
        "size_bytes": str(binary.size_bytes),
        "created_at": _utc_now_iso(),
    }
    try:
        container.upload_blob(
            name=blob_name,
            data=binary.payload,
            overwrite=False,
            metadata=metadata,
            content_settings=ContentSettings(content_type=_OFFICE_CONTENT_TYPES.get(binary.ext, "application/octet-stream")),
        )
    except Exception as exc:
        if _blob_status(exc) == 409:
            raise workbench_store.StoreConflictError(
                "同じ案件 ID の原本ファイルが既に存在するため保存できませんでした。"
            ) from exc
        raise _blob_unavailable("保存", exc) from exc
    return blob_name


def _compensate_blob_delete(blob_name: str) -> None:
    """未コミットと確定した案件作成の後始末として作成済み Blob を削除する（顧客原本の孤児を残さない）。"""
    try:
        _get_blob_container_client().delete_blob(blob_name, delete_snapshots="include")
    except Exception as exc:
        if _blob_status(exc) == 404:
            return
        logger.error("Workbench 案件作成失敗後の原本 Blob 補償削除に失敗しました（%s）: %s", blob_name, exc)


def _delete_blob_names(container: Any, blob_names: list[str]) -> bool:
    """指定 Blob を削除する（404 は無視、WORM 保持中・その他の障害は 503）。"""
    deleted = False
    for blob_name in blob_names:
        try:
            container.delete_blob(blob_name, delete_snapshots="include")
            deleted = True
        except Exception as exc:
            if _blob_status(exc) == 404:
                continue
            if "immutab" in str(getattr(exc, "error_code", "") or "").lower():
                logger.error("Workbench 原本 Blob が不変ポリシー（WORM）保持期間中のため削除できません: %s", blob_name)
                raise workbench_store.StorageUnavailableError(
                    "不変保持ポリシー（WORM）の保持期間中のため原本ファイルを削除できません。保持期間の経過後に再度削除してください。"
                ) from exc
            raise _blob_unavailable("削除", exc) from exc
    return deleted


def _delete_case_blobs(case_id: str, owner_id: str) -> bool:
    """所有者名前空間内の案件原本 Blob を削除する（404 は無視、その他の障害は 503）。"""
    if not _BLOB_CASE_ID_RE.fullmatch(case_id):
        return False
    container = _get_blob_container_client()
    return _delete_blob_names(container, _find_case_blob_names(container, case_id, owner_id))


def _load_source_binary_blob(case_id: str, owner_id: str, expected_sha256: str) -> StoredSourceBinary | None:
    if not _BLOB_CASE_ID_RE.fullmatch(case_id):
        return None
    container = _get_blob_container_client()
    names = _find_case_blob_names(container, case_id, owner_id)
    if not names:
        return None
    if len(names) > 1:
        raise ValueError("同一案件に複数の原本ファイルが保管されています（改ざんまたは不整合の可能性）。")
    blob_name = names[0]
    try:
        downloader = container.get_blob_client(blob_name).download_blob(max_concurrency=1)
        size = getattr(downloader, "size", None)
        if isinstance(size, int) and size > MAX_BLOB_BINARY_BYTES:
            raise ValueError("保管済み原本のサイズが上限を超えています（改ざんの可能性）。")
        payload = bytes(downloader.readall())
        properties = getattr(downloader, "properties", None)
        raw_metadata = getattr(properties, "metadata", None) or {}
    except ValueError:
        raise
    except Exception as exc:
        if _blob_status(exc) == 404:
            return None
        raise _blob_unavailable("読み込み", exc) from exc

    metadata = {str(k).lower(): str(v) for k, v in dict(raw_metadata).items()}
    if not hmac.compare_digest(metadata.get("owner_id_sha256", ""), _owner_sha256(owner_id)):
        raise ValueError("保管済み原本の所有者情報が一致しません（改ざんまたは別所有者の原本の可能性）。")
    if metadata.get("case_id", "") != case_id:
        raise ValueError("保管済み原本の案件 ID が一致しません（改ざんまたは別案件の原本の可能性）。")
    ext = PurePath(blob_name).suffix.lower()
    try:
        filename = base64.urlsafe_b64decode(metadata.get("filename_b64", "").encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeError, ValueError):
        filename = ""
    size_text = metadata.get("size_bytes", "")
    record = StoredSourceBinary(
        case_id=case_id,
        ext=ext,
        filename=safe_source_filename(filename)[0] or f"{case_id}{ext}",
        sha256=metadata.get("sha256", ""),
        size_bytes=int(size_text) if size_text.isdigit() else -1,
        payload=payload,
        created_at=metadata.get("created_at", ""),
        storage_backend=STORAGE_BACKEND_BLOB,
    )
    return _verify_integrity(record, expected_sha256)


def _committed_case_matches(case: ReviewCase) -> bool:
    """保存しようとした案件そのものがコミット済みかを確認する（同 ID の別案件は False・障害は 503）。"""
    record = workbench_store.load_case_record_sync(case.case_id, case.owner_id)
    if record is None:
        return False
    try:
        stored = type(case).model_validate(record)
    except ValidationError:
        return False
    # 保存直後に並行審査等で可変フィールド（revision / findings / status）が進行しても
    # 同一案件の不変アイデンティティ（case_id / owner_id / source_binary_sha256 / created_at）が一致すればコミット済みと判定する
    return (
        stored.case_id == case.case_id
        and stored.owner_id == case.owner_id
        and stored.source_binary_sha256 == case.source_binary_sha256
        and stored.created_at == case.created_at
    )


def _probe_case_commit(case: ReviewCase, verify_case_exists_fn: Callable[[], bool] | None) -> bool | None:
    """案件保存が例外になった後のコミット状態を返す（True: コミット済み / False: 未コミット確定 / None: 確認不能）。"""
    verify = verify_case_exists_fn or (lambda: _committed_case_matches(case))
    try:
        return bool(verify())
    except Exception as exc:
        logger.warning(
            "Workbench 案件 %s のコミット状態を確認できないため、作成済みの原本を削除せず保持します（GC 突合対象）: %s",
            case.case_id,
            exc,
        )
        return None


def _save_case_and_binary_blob(
    case: ReviewCase,
    binary: PreparedSourceBinary,
    verify_case_exists_fn: Callable[[], bool] | None,
) -> BinaryStoreResult:
    """Blob を先に新規作成してから案件を保存する。

    案件保存が例外になった場合は、案件が未コミットと確定したときだけ Blob を補償削除する。応答ロスト等で
    案件がコミット済みと確認できた場合は Blob を保持して成功を返し、確認不能な場合は Blob を保持したまま再送出する
    （コミット済みかもしれない案件の原本を破壊しない）。
    """
    blob_name = _upload_source_blob(binary)
    try:
        workbench_store.save_case_sync(case)
    except Exception as exc:
        committed = _probe_case_commit(case, verify_case_exists_fn)
        if committed is True:
            logger.warning(
                "Workbench 案件 %s の保存応答は失敗しましたが、案件はコミット済みのため原本 Blob を保持して処理を継続します: %s",
                case.case_id,
                exc,
            )
            return binary.result
        if committed is False:
            _compensate_blob_delete(blob_name)
        else:
            logger.warning("Workbench 原本 Blob %s を補償削除せず保持しました（案件のコミット状態が不明）。", blob_name)
        raise
    return binary.result


def prepare_source_binary(case_id: str, owner_id: str, filename: str, raw_bytes: bytes) -> PreparedSourceBinary:
    """原本 Office バイナリを検証し、保管するか（stored=True）・保管しない理由（stored=False）を確定する。

    永続化は行わない。案件作成と同時に保存する場合は `save_case_and_binary_sync` に渡すこと。
    """
    if not case_id or not owner_id:
        raise ValueError("原本バイナリの保存には case_id と owner_id が必須です。")

    safe_name, ext = safe_source_filename(filename)
    payload = bytes(raw_bytes or b"")
    sha256 = hashlib.sha256(payload).hexdigest()
    size_bytes = len(payload)
    storage_backend = configured_storage_backend()
    blob_mode = storage_backend == STORAGE_BACKEND_BLOB
    backend = "blob" if blob_mode else workbench_store.get_active_storage_backend()

    def _prepared(result: BinaryStoreResult) -> PreparedSourceBinary:
        return PreparedSourceBinary(
            case_id=case_id,
            owner_id=owner_id,
            filename=safe_name,
            ext=ext,
            sha256=sha256,
            size_bytes=size_bytes,
            payload=payload,
            result=result,
        )

    def _stored() -> PreparedSourceBinary:
        return _prepared(
            BinaryStoreResult(
                stored=True,
                sha256=sha256,
                size_bytes=size_bytes,
                ext=ext,
                backend=backend,
                storage_backend=storage_backend,
            )
        )

    if ext not in PRESERVABLE_OFFICE_EXTENSIONS:
        return _prepared(
            _skip(
                sha256,
                size_bytes,
                ext,
                backend,
                f"書式保持出力の対象外形式（{ext or '拡張子なし'}）のため原本は保管しません。テキスト審査は利用できます。",
            )
        )
    if size_bytes == 0:
        return _prepared(_skip(sha256, size_bytes, ext, backend, "空ファイルのため原本は保管しません。"))
    if blob_mode:
        _blob_prefix(case_id, owner_id)  # Blob 名に使えない案件 ID はここで ValueError として拒否する
        if size_bytes > MAX_BLOB_BINARY_BYTES:
            return _prepared(
                _skip(
                    sha256,
                    size_bytes,
                    ext,
                    backend,
                    f"{MAX_BLOB_BINARY_BYTES // (1024 * 1024)}MB を超えるファイル（{size_bytes:,} バイト）のため"
                    "書式保持用原本の保管をスキップしました。テキスト審査・差分修正・監査エクスポートは引き続き利用できます。",
                )
            )
        return _stored()
    if workbench_store._is_cosmos_configured() and size_bytes > MAX_COSMOS_BINARY_BYTES:
        return _prepared(
            _skip(
                sha256,
                size_bytes,
                ext,
                backend,
                f"Cosmos DB モードでは {MAX_COSMOS_BINARY_BYTES / 1_000_000:.1f}MB を超えるファイル"
                f"（{size_bytes:,} バイト）の書式保持用原本保管をスキップしました。"
                "テキスト審査・差分修正・監査エクスポートは引き続き利用できます。",
            )
        )
    if not workbench_store._is_cosmos_configured() and size_bytes > MAX_SQLITE_BINARY_BYTES:
        return _prepared(
            _skip(
                sha256,
                size_bytes,
                ext,
                backend,
                f"{MAX_SQLITE_BINARY_BYTES // (1024 * 1024)}MB を超えるファイルのため書式保持用原本の保管をスキップしました。",
            )
        )
    return _stored()


def apply_binary_result_to_case(case: ReviewCase, result: BinaryStoreResult) -> None:
    """原本保管結果を案件の原本メタデータ（保管有無・拡張子・SHA-256・保管先・注記・審査カバレッジ）へ反映する。"""
    case.has_preserved_source_binary = result.stored
    case.source_binary_ext = result.ext.lstrip(".") if result.stored else ""
    case.source_binary_sha256 = result.sha256 if result.stored else ""
    case.source_binary_note = result.note
    if CASE_STORAGE_BACKEND_FIELD in type(case).model_fields:
        setattr(case, CASE_STORAGE_BACKEND_FIELD, result.storage_backend if result.stored else None)
    # 保存時点で保管をスキップした場合（Cosmos 413 等）も、カバレッジ表示が「原本あり」のまま残らないようにする
    if case.coverage is not None and not result.stored:
        case.coverage.preserved_original_available = False
        case.coverage.preserved_original_reason = result.note or case.coverage.preserved_original_reason


def _cosmos_binary_item_id(case_id: str) -> str:
    return f"{_COSMOS_BINARY_ID_PREFIX}{case_id}"


def _cosmos_binary_doc(binary: PreparedSourceBinary, *, ttl: int) -> dict[str, object]:
    return {
        "id": _cosmos_binary_item_id(binary.case_id),
        "user_id": binary.owner_id,
        "doc_type": _COSMOS_BINARY_DOC_TYPE,
        "case_id": binary.case_id,
        "ext": binary.ext,
        "filename": binary.filename,
        "sha256": binary.sha256,
        "size_bytes": binary.size_bytes,
        "payload_b64": base64.b64encode(binary.payload).decode("ascii"),
        "created_at": _utc_now_iso(),
        "ttl": ttl,
    }


def _cosmos_too_large_skip(binary: PreparedSourceBinary) -> BinaryStoreResult:
    logger.warning("Workbench 原本バイナリが Cosmos 項目上限を超過したため保管をスキップ: %s", binary.case_id)
    return _skip(
        binary.sha256,
        binary.size_bytes,
        binary.ext,
        binary.result.backend,
        "Cosmos DB の項目サイズ上限により書式保持用原本の保管をスキップしました。"
        "テキスト審査・監査エクスポートは引き続き利用できます。",
    )


def _cosmos_binary_write_error(exc: Exception) -> Exception:
    if workbench_store._is_cosmos_status(exc, 409):
        return workbench_store.StoreConflictError("同じ案件 ID の原本ファイルが既に存在するため保存できませんでした。")
    logger.error("Workbench 原本バイナリの Cosmos 保存失敗: %s", exc)
    return workbench_store.StorageUnavailableError("原本ファイルの保存に失敗しました（Cosmos DB 障害）。")


def _compensate_cosmos_delete(container: Any, item_id: str, owner_id: str) -> None:
    """失敗した案件作成の後始末として作成済み項目を削除する（失敗時もステージング TTL で自動失効する）。"""
    try:
        container.delete_item(item=item_id, partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return
        logger.error("Workbench 案件作成失敗後の補償削除に失敗しました（%s）: %s", item_id, exc)


def _promote_cosmos_binary(container: Any, staged_doc: dict[str, object], owner_id: str) -> None:
    """ステージング TTL 付きで作成した原本項目を、案件作成成功後に永続 (ttl=-1) へ確定する。"""
    item_id = str(staged_doc["id"])
    patch_item = getattr(container, "patch_item", None)
    if callable(patch_item):
        patch_item(
            item=item_id,
            partition_key=owner_id,
            patch_operations=[{"op": "set", "path": "/ttl", "value": -1}],
        )
        return
    container.replace_item(item=item_id, body={**staged_doc, "ttl": -1})


def _save_case_and_binary_cosmos(
    case: ReviewCase,
    binary: PreparedSourceBinary,
    verify_case_exists_fn: Callable[[], bool] | None,
) -> BinaryStoreResult:
    container = workbench_store._get_cosmos_container()
    case_doc, case_bytes = workbench_store.build_cosmos_case_doc(case)
    binary_doc = _cosmos_binary_doc(binary, ttl=-1)

    # 同一パーティション (user_id = 所有者) の 2 項目を Transactional Batch で原子的に新規作成する
    execute_batch = getattr(container, "execute_item_batch", None)
    if callable(execute_batch) and case_bytes + workbench_store.cosmos_wire_size(binary_doc) <= MAX_COSMOS_BATCH_BYTES:
        try:
            execute_batch(
                batch_operations=[("create", (case_doc,)), ("create", (binary_doc,))],
                partition_key=case.owner_id,
            )
            return binary.result
        except Exception as exc:
            if not workbench_store._is_cosmos_status(exc, 413):
                # Transactional Batch は原子的なため、応答ロストでコミット済みなら案件と原本の両方が確定している
                if _probe_case_commit(case, verify_case_exists_fn) is True:
                    logger.warning("Workbench 案件＋原本の作成応答は失敗しましたがコミット済みでした: %s", case.case_id)
                    return binary.result
                raise workbench_store.cosmos_case_write_error(exc) from exc
            logger.warning("Workbench 案件＋原本の Transactional Batch がサイズ上限に達したため段階作成へ切替: %s", case.case_id)

    # 段階作成: 原本をステージング TTL 付きで作成 → 案件作成 → 原本を永続化。未コミット確定時のみ補償削除する
    staged_doc = {**binary_doc, "ttl": COSMOS_STAGING_TTL_SECONDS}
    try:
        container.create_item(body=staged_doc)
    except Exception as exc:
        if not workbench_store._is_cosmos_status(exc, 413):
            raise _cosmos_binary_write_error(exc) from exc
        skipped = _cosmos_too_large_skip(binary)
        apply_binary_result_to_case(case, skipped)
        workbench_store.save_case_sync(case)
        return skipped

    binary_id = str(staged_doc["id"])
    case_item_id = str(case_doc["id"])

    # 原本を事前ステージング済みのため、「案件作成 + 原本 TTL=-1 昇格パッチ」の合計サイズは
    # case_doc + 約120バイトに収まり、1 回の同一パーティション Transactional Batch で原子確定できる
    if callable(execute_batch) and case_bytes + 512 <= MAX_COSMOS_BATCH_BYTES:
        try:
            execute_batch(
                batch_operations=[
                    ("create", (case_doc,)),
                    ("patch", (binary_id, [{"op": "set", "path": "/ttl", "value": -1}])),
                ],
                partition_key=case.owner_id,
            )
            return binary.result
        except Exception as exc:
            # 応答ロスト等で実際にはコミット済みかもしれないため、未コミットと確定した時のみ補償削除する
            # （確認不能な場合はステージング TTL に任せ、コミット済みの案件の原本を削除しない）
            committed = _probe_case_commit(case, verify_case_exists_fn)
            if committed is True:
                logger.warning("Workbench 案件作成＋原本確定の応答は失敗しましたがコミット済みでした: %s", case.case_id)
                return binary.result
            if committed is False:
                _compensate_cosmos_delete(container, binary_id, case.owner_id)
            raise workbench_store.cosmos_case_write_error(exc) from exc

    # execute_item_batch 非対応環境（テスト用軽量モック等）のフォールバック
    try:
        workbench_store.save_case_sync(case)
    except Exception as exc:
        committed = _probe_case_commit(case, verify_case_exists_fn)
        if committed is not True:
            if committed is False:
                _compensate_cosmos_delete(container, binary_id, case.owner_id)
            raise
        logger.warning("Workbench 案件の保存応答は失敗しましたがコミット済みのため原本の確定を続行します: %s (%s)", case.case_id, exc)

    try:
        _promote_cosmos_binary(container, staged_doc, case.owner_id)
    except Exception as exc:
        logger.error("Workbench 原本バイナリの永続化確定に失敗したため案件作成を取り消します: %s", exc)
        _compensate_cosmos_delete(container, case_item_id, case.owner_id)
        _compensate_cosmos_delete(container, binary_id, case.owner_id)
        raise workbench_store.StorageUnavailableError(
            "原本ファイルの保存確定に失敗しました（Cosmos DB 障害）。時間をおいて再度アップロードしてください。"
        ) from exc
    return binary.result


def _insert_binary_sqlite(conn: sqlite3.Connection, binary: PreparedSourceBinary) -> None:
    """新規作成のみで原本を挿入する（既存 case_id の上書きは IntegrityError として拒否）。"""
    conn.execute(
        """
        INSERT INTO workbench_binaries
            (case_id, owner_id, ext, filename, sha256, size_bytes, payload, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            binary.case_id,
            binary.owner_id,
            binary.ext,
            binary.filename,
            binary.sha256,
            binary.size_bytes,
            sqlite3.Binary(binary.payload),
            _utc_now_iso(),
        ),
    )


@workbench_store.translate_sqlite_errors
def save_case_and_binary_sync(
    case: ReviewCase,
    binary: PreparedSourceBinary | None,
    *,
    verify_case_exists_fn: Callable[[], bool] | None = None,
) -> BinaryStoreResult | None:
    """新規案件と原本 Office バイナリを原子的に作成する（どちらか一方だけが残る孤児レコードを作らない）。

    - SQLite: 同一接続・同一トランザクション内で `workbench_cases` と `workbench_binaries` を新規挿入する
    - Cosmos: 同一パーティションの Transactional Batch で 2 項目を新規作成する。サイズ上限等で batch を
      使えない場合は原本をステージング TTL 付きで先に作成し、案件作成の未コミット確定時は補償削除、成功時のみ
      ttl=-1 へ確定するため、失敗した案件作成が永続 (ttl=-1) の孤児原本を残すことはない
    - Blob Storage: 原本 Blob を先に新規作成してから案件を保存する

    案件保存が例外になった場合は `verify_case_exists_fn`（省略時は保存しようとした案件と同一内容の案件が
    コミット済みかを確認）でコミット状態を確認する。未コミット（False）と確定したときだけ原本を補償削除し、
    コミット済み（True・応答ロスト）なら原本を保持して成功を返す。確認自体が失敗した場合は原本を保持したまま
    元の例外を再送出する（コミット済みかもしれない案件の原本を破壊しない）。

    原本は `prepare_source_binary` 時点で確定した保管先（`binary.result.storage_backend`）へ保存する。
    戻り値は最終的な原本保管結果（Cosmos 413 で保管をスキップした場合は stored=False で案件へ反映済み）。
    """
    if binary is None or not binary.result.stored:
        workbench_store.save_case_sync(case)
        return binary.result if binary is not None else None
    if binary.case_id != case.case_id or binary.owner_id != case.owner_id:
        raise ValueError("原本バイナリの案件 ID・所有者が保存対象の案件と一致しません。")

    target = binary.result.storage_backend or configured_storage_backend()
    if target != configured_storage_backend():
        raise workbench_store.StorageUnavailableError(
            "原本保管ストアの構成が変更されたため保存を中止しました。もう一度アップロードしてください。"
        )
    if target == STORAGE_BACKEND_BLOB:
        return _save_case_and_binary_blob(case, binary, verify_case_exists_fn)
    if target == STORAGE_BACKEND_COSMOS_INLINE:
        return _save_case_and_binary_cosmos(case, binary, verify_case_exists_fn)

    with closing(_connect_sqlite()) as conn, conn:
        try:
            _insert_binary_sqlite(conn, binary)
            workbench_store.insert_case_sqlite(conn, case)
        except sqlite3.IntegrityError as exc:
            raise workbench_store.StoreConflictError(
                "同じ案件 ID の案件または原本ファイルが既に存在するため作成できませんでした。"
            ) from exc
    return binary.result


@workbench_store.translate_sqlite_errors
def save_source_binary_sync(case_id: str, owner_id: str, filename: str, raw_bytes: bytes) -> BinaryStoreResult:
    """原本 Office バイナリ単体を所有者分離して新規保存する（上限超過・対象外形式は stored=False で返す）。

    既存の原本は上書きしない（別所有者の原本は PermissionError、同一所有者の重複は StoreConflictError）。
    案件作成と同時に保存する場合は孤児レコードを防ぐため `save_case_and_binary_sync` を使うこと。
    Cosmos 構成時は split-brain 防止のため SQLite へフォールバックせず、障害は StorageUnavailableError を送出する。
    Blob 構成時は所有者ごとに Blob 名前空間が分離されるため、同一所有者の重複のみ StoreConflictError となる。
    """
    prepared = prepare_source_binary(case_id, owner_id, filename, raw_bytes)
    if not prepared.result.stored:
        return prepared.result

    if is_blob_binary_store_configured():
        _upload_source_blob(prepared)
        return prepared.result

    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        try:
            container.create_item(body=_cosmos_binary_doc(prepared, ttl=-1))
        except Exception as exc:
            if workbench_store._is_cosmos_status(exc, 413):
                return _cosmos_too_large_skip(prepared)
            raise _cosmos_binary_write_error(exc) from exc
        return prepared.result

    with closing(_connect_sqlite()) as conn, conn:
        try:
            _insert_binary_sqlite(conn, prepared)
        except sqlite3.IntegrityError as exc:
            row = conn.execute("SELECT owner_id FROM workbench_binaries WHERE case_id = ?", (case_id,)).fetchone()
            if row and row[0] != owner_id:
                raise PermissionError("別の所有者に属する案件の原本は上書きできません。") from exc
            raise workbench_store.StoreConflictError("この案件の原本ファイルは既に保存されています。") from exc
    return prepared.result


def _verify_integrity(record: StoredSourceBinary, expected_sha256: str) -> StoredSourceBinary:
    actual = hashlib.sha256(record.payload).hexdigest()
    if len(record.payload) != record.size_bytes or not hmac.compare_digest(actual, record.sha256.lower()):
        raise ValueError("保管済み原本の SHA-256 が一致しません（改ざんまたは破損の可能性）。")
    expected = (expected_sha256 or "").strip().lower()
    if expected and not hmac.compare_digest(actual, expected):
        raise ValueError("保管済み原本の SHA-256 が案件記録と一致しません（改ざんまたは別ファイルの可能性）。")
    return record


def _load_source_binary_cosmos(case_id: str, owner_id: str, expected_sha256: str) -> StoredSourceBinary | None:
    container = workbench_store._get_cosmos_container()
    if container is None:
        logger.error("Workbench 原本が Cosmos DB に保管されていますが COSMOS_DB_ENDPOINT が未構成です。")
        raise workbench_store.StorageUnavailableError(
            "原本ファイルは Cosmos DB に保管されていますが、Cosmos DB の接続先が未構成です。"
        )
    try:
        item = container.read_item(item=f"{_COSMOS_BINARY_ID_PREFIX}{case_id}", partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return None
        logger.error("Workbench 原本バイナリの Cosmos 読込失敗: %s", exc)
        raise workbench_store.StorageUnavailableError("原本ファイルの読み込みに失敗しました（Cosmos DB 障害）。") from exc
    if (
        not isinstance(item, dict)
        or item.get("doc_type") != _COSMOS_BINARY_DOC_TYPE
        or item.get("user_id") != owner_id
        or item.get("case_id") != case_id
    ):
        return None
    try:
        payload = base64.b64decode(str(item.get("payload_b64") or ""), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("保管済み原本のデータが破損しています。") from exc
    record = StoredSourceBinary(
        case_id=case_id,
        ext=str(item.get("ext", "")),
        filename=str(item.get("filename", "")),
        sha256=str(item.get("sha256", "")),
        size_bytes=int(item.get("size_bytes") or 0),
        payload=payload,
        created_at=str(item.get("created_at", "")),
        storage_backend=STORAGE_BACKEND_COSMOS_INLINE,
    )
    return _verify_integrity(record, expected_sha256)


def _load_source_binary_sqlite(case_id: str, owner_id: str, expected_sha256: str) -> StoredSourceBinary | None:
    with closing(_connect_sqlite()) as conn:
        row = conn.execute(
            """
            SELECT ext, filename, sha256, size_bytes, payload, created_at
              FROM workbench_binaries
             WHERE case_id = ? AND owner_id = ?
            """,
            (case_id, owner_id),
        ).fetchone()
    if not row:
        return None
    ext, stored_name, sha256, size_bytes, payload, created_at = row
    record = StoredSourceBinary(
        case_id=case_id,
        ext=str(ext),
        filename=str(stored_name),
        sha256=str(sha256),
        size_bytes=int(size_bytes),
        payload=bytes(payload),
        created_at=str(created_at),
        storage_backend=STORAGE_BACKEND_SQLITE,
    )
    return _verify_integrity(record, expected_sha256)


def _load_from_backend(
    backend: SourceBinaryStorageBackend,
    case_id: str,
    owner_id: str,
    expected_sha256: str,
) -> StoredSourceBinary | None:
    if backend == STORAGE_BACKEND_BLOB:
        return _load_source_binary_blob(case_id, owner_id, expected_sha256)
    if backend == STORAGE_BACKEND_COSMOS_INLINE:
        return _load_source_binary_cosmos(case_id, owner_id, expected_sha256)
    return _load_source_binary_sqlite(case_id, owner_id, expected_sha256)


def _legacy_inline_backend() -> SourceBinaryStorageBackend:
    """Blob 導入前の原本保管先（案件ストアと同じ Cosmos DB / SQLite）を返す。"""
    return STORAGE_BACKEND_COSMOS_INLINE if workbench_store._is_cosmos_configured() else STORAGE_BACKEND_SQLITE


@workbench_store.translate_sqlite_errors
def load_source_binary_sync(
    case_id: str,
    owner_id: str,
    *,
    expected_sha256: str = "",
    storage_backend: str | None = None,
) -> StoredSourceBinary | None:
    """所有者チェック付きで原本バイナリを読み込み、SHA-256 を検証する（不一致は ValueError）。

    `storage_backend`（案件に記録された保管先）を指定すると、現在の構成に関係なくその保管先から読み込む
    （Blob の有効化・無効化後も既存原本を参照でき、到達できない保管先は 503 として失敗を明示する）。
    未記録（None）の旧案件は構成中のバックエンドを先に参照し、Blob で未検出（404）のときだけ Blob 導入前の
    Cosmos DB / SQLite へフォールバックする。Blob 障害（503）時はフォールバックせず失敗させる。
    """
    if not case_id or not owner_id:
        return None

    recorded = normalize_storage_backend(storage_backend)
    if recorded is not None:
        return _load_from_backend(recorded, case_id, owner_id, expected_sha256)

    if is_blob_binary_store_configured():
        found = _load_source_binary_blob(case_id, owner_id, expected_sha256)
        if found is not None:
            return found
    return _load_from_backend(_legacy_inline_backend(), case_id, owner_id, expected_sha256)


def clear_sqlite_binaries_sync() -> None:
    """テスト用: SQLite の原本バイナリテーブルとスロットバイナリテーブルを初期化する。"""
    with closing(_connect_sqlite()) as conn, conn:
        conn.execute("DELETE FROM workbench_binaries")
        _ensure_slot_table(conn)
        conn.execute("DELETE FROM workbench_slot_binaries")


def _delete_cosmos_item(container: Any, item_id: str, owner_id: str) -> bool:
    """所有者パーティション内の項目を削除する（404 は False、その他の障害は 503 として失敗を明示）。"""
    try:
        container.delete_item(item=item_id, partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return False
        logger.error("Workbench Cosmos 項目の削除に失敗しました（%s）: %s", item_id, exc)
        raise workbench_store.StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc
    return True


def _delete_case_and_binary_cosmos(case_id: str, owner_id: str, expected_etag: str | None = None) -> tuple[bool, bool]:
    container = workbench_store._get_cosmos_container()
    case_item_id = f"{workbench_store._COSMOS_ID_PREFIX}{case_id}"
    binary_item_id = _cosmos_binary_item_id(case_id)
    try:
        item = container.read_item(item=case_item_id, partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return False, False
        logger.error("Workbench 削除対象案件の Cosmos 読込に失敗しました: %s", exc)
        raise workbench_store.StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc
    # 案件 ID に「bin-」等を指定して原本項目など案件以外の項目を消させない
    if (
        not isinstance(item, dict)
        or item.get("doc_type") != workbench_store._COSMOS_DOC_TYPE
        or item.get("user_id") != owner_id
    ):
        return False, False
    # 回付中ロックと ETag を検査し、以降の削除はこの ETag を条件（If-Match）にする（読込後の回付中遷移を 412 で検出）
    case_etag = workbench_store.cosmos_case_delete_etag(item, expected_etag)

    has_binary = False
    try:
        bin_item = container.read_item(item=binary_item_id, partition_key=owner_id)
        has_binary = isinstance(bin_item, dict) and bin_item.get("doc_type") == _COSMOS_BINARY_DOC_TYPE
    except Exception as exc:
        if not workbench_store._is_cosmos_status(exc, 404):
            logger.error("Workbench 原本バイナリの存在確認に失敗しました: %s", exc)
            raise workbench_store.StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc

    # 同一パーティション (user_id = 所有者) の案件＋原本を Transactional Batch で原子的に同時削除する (B4)
    execute_batch = getattr(container, "execute_item_batch", None)
    if has_binary and callable(execute_batch):
        case_operation: tuple[Any, ...] = (
            ("delete", (case_item_id,), {"if_match_etag": case_etag}) if case_etag else ("delete", (case_item_id,))
        )
        try:
            execute_batch(
                batch_operations=[("delete", (binary_item_id,)), case_operation],
                partition_key=owner_id,
            )
            return True, True
        except Exception as exc:
            if workbench_store._is_cosmos_status(exc, 412):
                raise workbench_store.StoreConflictError(
                    "他の操作により案件が同時に更新されたため削除を中止しました。最新状態を再読込してください。"
                ) from exc
            if workbench_store._is_cosmos_status(exc, 404):
                # 原本が同時操作で既に消えていた場合は案件単体削除へフォールバック
                has_binary = False
            else:
                logger.error("Workbench Cosmos Transactional Batch 削除に失敗しました: %s", exc)
                raise workbench_store.StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc

    if has_binary:
        # execute_item_batch 非対応環境（軽量テストモック等）のフォールバック。案件を先に（ETag 条件付きで）削除し、
        # 案件削除に失敗した場合は原本に触れない（案件だけが残り原本が消えた不整合を作らない）
        case_deleted = workbench_store.delete_cosmos_case_item(container, case_item_id, owner_id, case_etag)
        binary_deleted = _delete_cosmos_item(container, binary_item_id, owner_id) if case_deleted else False
        return case_deleted, binary_deleted

    case_deleted = workbench_store.delete_cosmos_case_item(container, case_item_id, owner_id, case_etag)
    return case_deleted, False


def _delete_case_and_binary_sqlite(
    case_id: str,
    owner_id: str,
    expected_revision: int | None = None,
) -> tuple[bool, bool]:
    with closing(_connect_sqlite()) as conn, conn:
        if not workbench_store.delete_case_sqlite(conn, case_id, owner_id, expected_revision=expected_revision):
            return False, False
        cur = conn.execute(
            "DELETE FROM workbench_binaries WHERE case_id = ? AND owner_id = ?",
            (case_id, owner_id),
        )
        return True, cur.rowcount > 0


def _delete_inline_binary_cosmos(case_id: str, owner_id: str) -> bool:
    container = workbench_store._get_cosmos_container()
    if container is None:
        raise workbench_store.StorageUnavailableError(
            "原本ファイルは Cosmos DB に保管されていますが、Cosmos DB の接続先が未構成です。"
        )
    binary_item_id = _cosmos_binary_item_id(case_id)
    try:
        item = container.read_item(item=binary_item_id, partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return False
        logger.error("Workbench 原本バイナリの Cosmos 読込に失敗しました: %s", exc)
        raise workbench_store.StorageUnavailableError("原本ファイルの削除に失敗しました（Cosmos DB 障害）。") from exc
    if not isinstance(item, dict) or item.get("doc_type") != _COSMOS_BINARY_DOC_TYPE or item.get("user_id") != owner_id:
        return False
    return _delete_cosmos_item(container, binary_item_id, owner_id)


def _delete_inline_binary_sqlite(case_id: str, owner_id: str) -> bool:
    with closing(_connect_sqlite()) as conn, conn:
        cur = conn.execute(
            "DELETE FROM workbench_binaries WHERE case_id = ? AND owner_id = ?",
            (case_id, owner_id),
        )
        return cur.rowcount > 0


@workbench_store.translate_sqlite_errors
def delete_source_binary_sync(case_id: str, owner_id: str, *, storage_backend: str | None = None) -> bool:
    """所有者一致の原本バイナリだけを削除し、削除できたかを返す（案件本体には触れない）。

    `storage_backend` を指定するとその保管先だけを削除する。未記録（None）の旧案件は構成中の Blob と
    Blob 導入前の Cosmos DB / SQLite の両方から削除する。障害時は StorageUnavailableError（503）。
    案件と同時に削除する場合は案件を先に削除する `delete_case_and_binary_sync` を使うこと。
    """
    if not case_id or not owner_id:
        return False
    recorded = normalize_storage_backend(storage_backend)
    targets: list[SourceBinaryStorageBackend]
    if recorded is not None:
        targets = [recorded]
    else:
        targets = ([STORAGE_BACKEND_BLOB] if is_blob_binary_store_configured() else []) + [_legacy_inline_backend()]
    deleted = False
    for target in targets:
        if target == STORAGE_BACKEND_BLOB:
            deleted = _delete_case_blobs(case_id, owner_id) or deleted
        elif target == STORAGE_BACKEND_COSMOS_INLINE:
            deleted = _delete_inline_binary_cosmos(case_id, owner_id) or deleted
        else:
            deleted = _delete_inline_binary_sqlite(case_id, owner_id) or deleted
    return deleted


def _recorded_storage_backend(record: dict[str, object]) -> SourceBinaryStorageBackend | None:
    try:
        return normalize_storage_backend(record.get(CASE_STORAGE_BACKEND_FIELD))
    except ValueError:
        logger.warning("Workbench 案件に未知の原本保管先が記録されているため未記録として扱います。")
        return None


def _cleanup_orphan_blobs(case_id: str, owner_id: str) -> bool:
    """案件が存在しない（削除済み・未コミット）案件 ID の所有者名前空間に残る原本 Blob をベストエフォートで削除する。"""
    if not _BLOB_CASE_ID_RE.fullmatch(case_id) or not is_blob_binary_store_configured():
        return False
    try:
        deleted = _delete_case_blobs(case_id, owner_id)
    except workbench_store.StorageUnavailableError as exc:
        logger.warning("Workbench 孤児原本 Blob の削除に失敗しました（GC 突合対象）: case_id=%s: %s", case_id, exc)
        return False
    if deleted:
        logger.info("Workbench 案件の存在しない孤児原本 Blob を削除しました: case_id=%s", case_id)
    return deleted


@workbench_store.translate_sqlite_errors
def delete_case_and_binary_sync(
    case_id: str,
    owner_id: str,
    *,
    expected_revision: int | None = None,
    expected_etag: str | None = None,
) -> tuple[bool, bool]:
    """所有者一致の案件と保管済み原本バイナリを完全削除し、(案件を削除したか, 原本を削除したか) を返す。

    原本の保管先は案件に記録された `source_binary_storage_backend`（未記録の旧案件は構成から推定）で解決する。
    案件の削除は条件付きで行い、承認者へ回付中（pending_review）の案件は CaseDeleteLockedError、
    `expected_revision` / `expected_etag`（呼び出し側が状態確認に使った版）と異なる場合は StoreConflictError とし、
    いずれの場合も原本・スロットのバイナリには一切触れない（読込から削除までの間の回付中遷移で成果物を消さない）。

    - SQLite / Cosmos（案件と同じストアの原本）: SQLite は `BEGIN IMMEDIATE` の単一トランザクション、Cosmos は
      ETag 条件付きの同一パーティション Transactional Batch で案件と原本を原子的に削除する。案件が存在しない
      （別所有者を含む）場合は何も削除せず (False, False)。障害時は StorageUnavailableError（503）で失敗を明示する
    - Blob Storage: 案件削除の前に Blob の到達性と削除対象を確認し（障害時は案件を残したまま 503）、
      案件を先に削除してから原本 Blob を削除する。案件削除に失敗した場合、原本 Blob には一切触れない。
      案件削除後の Blob 削除に失敗した場合は 503 を返し、再実行時は案件不在のまま所有者名前空間の孤児原本を削除する
    """
    if not case_id or not owner_id:
        return False, False
    record = workbench_store.load_case_record_sync(case_id, owner_id)
    if record is None:
        return False, _cleanup_orphan_blobs(case_id, owner_id)

    recorded = _recorded_storage_backend(record)
    use_blob = _BLOB_CASE_ID_RE.fullmatch(case_id) is not None and (
        recorded == STORAGE_BACKEND_BLOB or (recorded is None and is_blob_binary_store_configured())
    )
    blob_container: Any = None
    blob_names: list[str] = []
    if use_blob:
        # 案件削除の前に Blob Storage の到達性を確認する（障害時は案件・原本とも残したまま 503）
        blob_container = _get_blob_container_client()
        blob_names = _find_case_blob_names(blob_container, case_id, owner_id)

    if workbench_store._is_cosmos_configured():
        case_deleted, inline_deleted = _delete_case_and_binary_cosmos(case_id, owner_id, expected_etag)
    else:
        case_deleted, inline_deleted = _delete_case_and_binary_sqlite(case_id, owner_id, expected_revision)
    if not case_deleted:
        return False, False

    # 正本・固定承認版・2 稿目以降の原本（スロット）は案件削除後にベストエフォートで一括削除する
    slots_deleted = _delete_case_slots_after_case_delete(case_id, owner_id, _slot_hints_from_record(record))

    blob_deleted = False
    if blob_names:
        try:
            blob_deleted = _delete_blob_names(blob_container, blob_names)
        except workbench_store.StorageUnavailableError as exc:
            logger.error("Workbench 案件 %s は削除済みですが原本 Blob の削除に失敗しました（孤児原本・GC 突合対象）: %s", case_id, exc)
            raise workbench_store.StorageUnavailableError(
                f"案件は削除しましたが、原本ファイルを削除できませんでした。{exc}"
            ) from exc
    return True, blob_deleted or inline_deleted or slots_deleted


# ---------------------------------------------------------------------------
# 案件スロットバイナリ（正本 "master:{sha16}:{nonce}" / 固定承認版 "approved_artifact:{sha16}:{nonce}" /
# 2 稿目以降の原本 "rev-{n}-{sha8}:{nonce}"）
#   - 原本（案件作成時の第 1 稿）とは別に、案件ごとに名前付きスロットで保管する（同一スロットは上書き）
#   - 新規保存は段階保存ごとに一意な物理スロットへ案件 CAS より前に保存し、案件側にスロット名を記録する（旧形式名も読込可）
#   - 保管先は新規保存時点の構成（Blob > Cosmos DB > SQLite）。読込・削除は Blob（URL 構成時）→ 案件ストアの順に探す
#   - いずれも所有者分離（Blob は所有者ハッシュ名前空間、Cosmos は所有者パーティション、SQLite は owner_id 列）
#   - 読み込み時は保存済み SHA-256 と実データ、および呼び出し側が案件に記録した SHA-256 を照合する
# ---------------------------------------------------------------------------

CASE_SLOT_MASTER = "master"
CASE_SLOT_APPROVED_ARTIFACT = "approved_artifact"
MAX_REVISION_SLOT_GENERATION = 9_999
# 段階保存ごとの一意な物理スロット名に付与する操作 nonce（12 桁の 16 進数）
_SLOT_NONCE_HEX_CHARS = 12
_CASE_SLOT_RE = re.compile(
    r"^(?:master(?::[0-9a-f]{16}(?::[0-9a-f]{12})?)?"
    r"|approved_artifact(?::[0-9a-f]{16}(?::[0-9a-f]{12})?)?"
    r"|rev-[1-9]\d{0,3}(?:-[0-9a-f]{8}(?::[0-9a-f]{12})?)?)$"
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SLOT_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
_COSMOS_SLOT_DOC_TYPE = "workbench_slot_binary"
_COSMOS_SLOT_ID_PREFIX = "wb-slot-"
_SLOT_CONTENT_TYPES = {
    **_OFFICE_CONTENT_TYPES,
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".pdf": "application/pdf",
}


@dataclass(frozen=True, slots=True)
class StoredSlotBinary:
    """所有者チェックと SHA-256 照合を通過した案件スロットのバイナリ（`storage_backend` は読み込んだ保管先）。"""

    case_id: str
    slot: str
    ext: str
    filename: str
    sha256: str
    size_bytes: int
    payload: bytes
    created_at: str
    storage_backend: SourceBinaryStorageBackend | None = None


def _slot_sha(sha256: str) -> str:
    normalized = (sha256 or "").strip().lower()
    if not _SHA256_HEX_RE.fullmatch(normalized):
        raise ValueError("スロット名の生成に使う SHA-256 の形式が不正です。")
    return normalized


def _slot_nonce() -> str:
    """段階保存 1 回ごとに一意な nonce（同一内容でも操作ごとに別の物理スロットへ保存する）。"""
    return secrets.token_hex(_SLOT_NONCE_HEX_CHARS // 2)


def revision_slot(generation: int, sha256: str = "") -> str:
    """2 稿目以降の原本を保管するスロット名（`rev-{世代}-{SHA-256 先頭 8 桁}:{nonce}`。SHA-256 省略時は旧形式 `rev-{世代}`）を返す。

    呼び出しごとに一意な nonce を付けるため、同じ世代・同じ内容の並行取込でも物理スロットを共有しない
    （CAS に敗れた取込の補償削除が、確定済みの世代を削除・上書きすることはない）。
    """
    if not 1 <= generation <= MAX_REVISION_SLOT_GENERATION:
        raise ValueError("原本の世代番号が範囲外です。")
    return f"rev-{generation}-{_slot_sha(sha256)[:8]}:{_slot_nonce()}" if sha256 else f"rev-{generation}"


def master_slot_name(sha256: str) -> str:
    """正本を段階保存するスロット名（`master:{SHA-256 先頭 16 桁}:{nonce}`・呼び出しごとに一意）を返す。"""
    return f"{CASE_SLOT_MASTER}:{_slot_sha(sha256)[:16]}:{_slot_nonce()}"


def approved_artifact_slot_name(sha256: str) -> str:
    """不変承認版を段階保存するスロット名（`approved_artifact:{SHA-256 先頭 16 桁}:{nonce}`・呼び出しごとに一意）を返す。"""
    return f"{CASE_SLOT_APPROVED_ARTIFACT}:{_slot_sha(sha256)[:16]}:{_slot_nonce()}"


def _validate_slot(slot: str) -> str:
    if not _CASE_SLOT_RE.fullmatch(slot or ""):
        raise ValueError(f"未知のバイナリスロットです: {str(slot)[:32]}")
    return slot


def _normalize_slot_ext(ext: str) -> str:
    normalized = (ext or "").strip().lower()
    if normalized and not normalized.startswith("."):
        normalized = f".{normalized}"
    if not _SLOT_EXT_RE.fullmatch(normalized):
        raise ValueError(f"保管できない拡張子です: {normalized[:16] or '拡張子なし'}")
    return normalized


def _ensure_slot_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workbench_slot_binaries (
            case_id TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            slot TEXT NOT NULL,
            ext TEXT NOT NULL,
            filename TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            payload BLOB NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (case_id, owner_id, slot)
        )
        """
    )


def _connect_slot_sqlite() -> sqlite3.Connection:
    conn = _connect_sqlite()
    _ensure_slot_table(conn)
    return conn


def _slot_size_limit(backend: SourceBinaryStorageBackend) -> int:
    if backend == STORAGE_BACKEND_BLOB:
        return MAX_BLOB_BINARY_BYTES
    if backend == STORAGE_BACKEND_COSMOS_INLINE:
        return MAX_COSMOS_BINARY_BYTES
    return MAX_SQLITE_BINARY_BYTES


def max_case_slot_bytes() -> int:
    """新規に保存する案件スロットの最大サイズ（構成中の保管先: Blob 50MB / Cosmos DB 1.2MB / SQLite 10MB）。"""
    return _slot_size_limit(configured_storage_backend())


def _slot_read_backends() -> list[SourceBinaryStorageBackend]:
    """スロットを探す保管先（Blob URL 構成時は Blob → 案件ストア）。Blob 無効化後も保管済みスロットを参照できる。"""
    backends: list[SourceBinaryStorageBackend] = []
    if os.environ.get("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", "").strip():
        backends.append(STORAGE_BACKEND_BLOB)
    backends.append(_legacy_inline_backend())
    return backends


def _slot_blob_prefix(case_id: str, owner_id: str, slot: str | None = None) -> str:
    """スロット Blob 名の接頭辞（`{owner_hash}/{case_id}/slots/` + スロット名）。原本 Blob（`{case_id}.ext`）と衝突しない。"""
    base = f"{_blob_prefix(case_id, owner_id)}/slots/"
    return f"{base}{slot}" if slot else base


def _list_slot_blob_names(container: Any, case_id: str, owner_id: str, slot: str | None = None) -> list[str]:
    prefix = _slot_blob_prefix(case_id, owner_id, slot)
    list_prefix = f"{prefix}." if slot else prefix
    try:
        return sorted(str(item.name) for item in container.list_blobs(name_starts_with=list_prefix))
    except Exception as exc:
        raise _blob_unavailable("確認", exc) from exc


def _cosmos_slot_item_id(case_id: str, slot: str) -> str:
    return f"{_COSMOS_SLOT_ID_PREFIX}{case_id}-{slot}"


@workbench_store.translate_sqlite_errors
def save_case_slot_binary_sync(
    case_id: str,
    owner_id: str,
    slot: str,
    raw: bytes,
    ext: str,
    sha256: str,
    *,
    filename: str = "",
) -> BinaryStoreResult:
    """案件スロットへバイナリを所有者分離して保存する（同一スロットは上書き・サイズ超過は ItemTooLargeError）。

    `sha256` は呼び出し側が案件へ記録する SHA-256 で、実データと一致しなければ ValueError とする。
    """
    if not case_id or not owner_id:
        raise ValueError("スロットバイナリの保存には case_id と owner_id が必須です。")
    _validate_slot(slot)
    normalized_ext = _normalize_slot_ext(ext)
    payload = bytes(raw or b"")
    actual_sha = hashlib.sha256(payload).hexdigest()
    if not hmac.compare_digest(actual_sha, (sha256 or "").strip().lower()):
        raise ValueError("保存するバイナリの SHA-256 が記録値と一致しません。")
    safe_name = safe_source_filename(filename)[0] or f"{case_id}-{slot}{normalized_ext}"
    backend = configured_storage_backend()
    limit = _slot_size_limit(backend)
    if len(payload) > limit:
        raise workbench_store.ItemTooLargeError(
            f"ファイル（{len(payload):,} バイト）が保管ストアの上限（{limit / 1_000_000:.1f}MB）を超えるため保存できません。"
        )
    now = _utc_now_iso()

    if backend == STORAGE_BACKEND_BLOB:
        try:
            from azure.storage.blob import ContentSettings
        except ImportError as exc:
            raise _blob_unavailable("保存", exc) from exc
        container = _get_blob_container_client()
        previous = _list_slot_blob_names(container, case_id, owner_id, slot)
        blob_name = f"{_slot_blob_prefix(case_id, owner_id, slot)}{normalized_ext}"
        metadata = {
            "owner_id_sha256": _owner_sha256(owner_id),
            "case_id": case_id,
            "slot": slot,
            "sha256": actual_sha,
            "filename_b64": base64.urlsafe_b64encode(safe_name.encode("utf-8")).decode("ascii"),
            "size_bytes": str(len(payload)),
            "created_at": now,
        }
        try:
            container.upload_blob(
                name=blob_name,
                data=payload,
                overwrite=True,
                metadata=metadata,
                content_settings=ContentSettings(
                    content_type=_SLOT_CONTENT_TYPES.get(normalized_ext, "application/octet-stream")
                ),
            )
        except Exception as exc:
            raise _blob_unavailable("保存", exc) from exc
        stale = [name for name in previous if name != blob_name]
        if stale:
            _delete_blob_names(container, stale)
    elif backend == STORAGE_BACKEND_COSMOS_INLINE:
        container = workbench_store._get_cosmos_container()
        doc = {
            "id": _cosmos_slot_item_id(case_id, slot),
            "user_id": owner_id,
            "doc_type": _COSMOS_SLOT_DOC_TYPE,
            "case_id": case_id,
            "slot": slot,
            "ext": normalized_ext,
            "filename": safe_name,
            "sha256": actual_sha,
            "size_bytes": len(payload),
            "payload_b64": base64.b64encode(payload).decode("ascii"),
            "created_at": now,
            "ttl": -1,
        }
        try:
            container.upsert_item(body=doc)
        except Exception as exc:
            if workbench_store._is_cosmos_status(exc, 413):
                raise workbench_store.ItemTooLargeError(
                    "Cosmos DB の項目サイズ上限によりファイルを保存できませんでした。"
                ) from exc
            logger.error("Workbench スロットバイナリの Cosmos 保存失敗: %s", exc)
            raise workbench_store.StorageUnavailableError("ファイルの保存に失敗しました（Cosmos DB 障害）。") from exc
    else:
        with closing(_connect_slot_sqlite()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO workbench_slot_binaries
                    (case_id, owner_id, slot, ext, filename, sha256, size_bytes, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (case_id, owner_id, slot, normalized_ext, safe_name, actual_sha, len(payload), sqlite3.Binary(payload), now),
            )
    return BinaryStoreResult(
        stored=True,
        sha256=actual_sha,
        size_bytes=len(payload),
        ext=normalized_ext,
        backend="blob" if backend == STORAGE_BACKEND_BLOB else workbench_store.get_active_storage_backend(),
        storage_backend=backend,
    )


def _verify_slot_integrity(record: StoredSlotBinary, expected_sha256: str) -> StoredSlotBinary:
    actual = hashlib.sha256(record.payload).hexdigest()
    if len(record.payload) != record.size_bytes or not hmac.compare_digest(actual, record.sha256.lower()):
        raise ValueError("保管済みファイルの SHA-256 が一致しません（改ざんまたは破損の可能性）。")
    expected = (expected_sha256 or "").strip().lower()
    if expected and not hmac.compare_digest(actual, expected):
        raise ValueError("保管済みファイルの SHA-256 が案件記録と一致しません（改ざんまたは別ファイルの可能性）。")
    return record


def _load_slot_blob(case_id: str, owner_id: str, slot: str) -> StoredSlotBinary | None:
    if not _BLOB_CASE_ID_RE.fullmatch(case_id):
        return None
    container = _get_blob_container_client()
    names = _list_slot_blob_names(container, case_id, owner_id, slot)
    if not names:
        return None
    if len(names) > 1:
        raise ValueError("同一スロットに複数のファイルが保管されています（改ざんまたは不整合の可能性）。")
    blob_name = names[0]
    try:
        downloader = container.get_blob_client(blob_name).download_blob(max_concurrency=1)
        size = getattr(downloader, "size", None)
        if isinstance(size, int) and size > MAX_BLOB_BINARY_BYTES:
            raise ValueError("保管済みファイルのサイズが上限を超えています（改ざんの可能性）。")
        payload = bytes(downloader.readall())
        raw_metadata = getattr(getattr(downloader, "properties", None), "metadata", None) or {}
    except ValueError:
        raise
    except Exception as exc:
        if _blob_status(exc) == 404:
            return None
        raise _blob_unavailable("読み込み", exc) from exc
    metadata = {str(k).lower(): str(v) for k, v in dict(raw_metadata).items()}
    if not hmac.compare_digest(metadata.get("owner_id_sha256", ""), _owner_sha256(owner_id)):
        raise ValueError("保管済みファイルの所有者情報が一致しません（改ざんまたは別所有者のファイルの可能性）。")
    if metadata.get("case_id", "") != case_id or metadata.get("slot", "") != slot:
        raise ValueError("保管済みファイルの案件 ID・スロットが一致しません（改ざんまたは別案件のファイルの可能性）。")
    try:
        filename = base64.urlsafe_b64decode(metadata.get("filename_b64", "").encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeError, ValueError):
        filename = ""
    size_text = metadata.get("size_bytes", "")
    ext = PurePath(blob_name).suffix.lower()
    return StoredSlotBinary(
        case_id=case_id,
        slot=slot,
        ext=ext,
        filename=safe_source_filename(filename)[0] or f"{case_id}-{slot}{ext}",
        sha256=metadata.get("sha256", ""),
        size_bytes=int(size_text) if size_text.isdigit() else -1,
        payload=payload,
        created_at=metadata.get("created_at", ""),
        storage_backend=STORAGE_BACKEND_BLOB,
    )


def _load_slot_cosmos(case_id: str, owner_id: str, slot: str) -> StoredSlotBinary | None:
    container = workbench_store._get_cosmos_container()
    if container is None:
        raise workbench_store.StorageUnavailableError("Cosmos DB の接続先が未構成です。")
    try:
        item = container.read_item(item=_cosmos_slot_item_id(case_id, slot), partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return None
        logger.error("Workbench スロットバイナリの Cosmos 読込失敗: %s", exc)
        raise workbench_store.StorageUnavailableError("ファイルの読み込みに失敗しました（Cosmos DB 障害）。") from exc
    if (
        not isinstance(item, dict)
        or item.get("doc_type") != _COSMOS_SLOT_DOC_TYPE
        or item.get("user_id") != owner_id
        or item.get("case_id") != case_id
        or item.get("slot") != slot
    ):
        return None
    try:
        payload = base64.b64decode(str(item.get("payload_b64") or ""), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("保管済みファイルのデータが破損しています。") from exc
    return StoredSlotBinary(
        case_id=case_id,
        slot=slot,
        ext=str(item.get("ext", "")),
        filename=str(item.get("filename", "")),
        sha256=str(item.get("sha256", "")),
        size_bytes=int(item.get("size_bytes") or 0),
        payload=payload,
        created_at=str(item.get("created_at", "")),
        storage_backend=STORAGE_BACKEND_COSMOS_INLINE,
    )


def _load_slot_sqlite(case_id: str, owner_id: str, slot: str) -> StoredSlotBinary | None:
    with closing(_connect_slot_sqlite()) as conn:
        row = conn.execute(
            """
            SELECT ext, filename, sha256, size_bytes, payload, created_at
              FROM workbench_slot_binaries
             WHERE case_id = ? AND owner_id = ? AND slot = ?
            """,
            (case_id, owner_id, slot),
        ).fetchone()
    if not row:
        return None
    ext, filename, sha256, size_bytes, payload, created_at = row
    return StoredSlotBinary(
        case_id=case_id,
        slot=slot,
        ext=str(ext),
        filename=str(filename),
        sha256=str(sha256),
        size_bytes=int(size_bytes),
        payload=bytes(payload),
        created_at=str(created_at),
        storage_backend=STORAGE_BACKEND_SQLITE,
    )


@workbench_store.translate_sqlite_errors
def load_case_slot_binary_sync(
    case_id: str,
    owner_id: str,
    slot: str,
    *,
    expected_sha256: str = "",
) -> StoredSlotBinary | None:
    """所有者チェック付きで案件スロットのバイナリを読み込み、SHA-256 を検証する（不一致は ValueError・不在は None）。"""
    if not case_id or not owner_id:
        return None
    _validate_slot(slot)
    for backend in _slot_read_backends():
        if backend == STORAGE_BACKEND_BLOB:
            record = _load_slot_blob(case_id, owner_id, slot)
        elif backend == STORAGE_BACKEND_COSMOS_INLINE:
            record = _load_slot_cosmos(case_id, owner_id, slot)
        else:
            record = _load_slot_sqlite(case_id, owner_id, slot)
        if record is not None:
            return _verify_slot_integrity(record, expected_sha256)
    return None


def _delete_slot_cosmos(container: Any, case_id: str, owner_id: str, slot: str) -> bool:
    item_id = _cosmos_slot_item_id(case_id, slot)
    try:
        item = container.read_item(item=item_id, partition_key=owner_id)
    except Exception as exc:
        if workbench_store._is_cosmos_status(exc, 404):
            return False
        logger.error("Workbench スロットバイナリの Cosmos 読込に失敗しました: %s", exc)
        raise workbench_store.StorageUnavailableError("ファイルの削除に失敗しました（Cosmos DB 障害）。") from exc
    if not isinstance(item, dict) or item.get("doc_type") != _COSMOS_SLOT_DOC_TYPE or item.get("user_id") != owner_id:
        return False
    return _delete_cosmos_item(container, item_id, owner_id)


@workbench_store.translate_sqlite_errors
def delete_case_slot_binary_sync(case_id: str, owner_id: str, slot: str) -> bool:
    """所有者一致の案件スロット 1 件を全保管先から削除し、削除できたかを返す。"""
    if not case_id or not owner_id:
        return False
    _validate_slot(slot)
    deleted = False
    for backend in _slot_read_backends():
        if backend == STORAGE_BACKEND_BLOB:
            if not _BLOB_CASE_ID_RE.fullmatch(case_id):
                continue
            container = _get_blob_container_client()
            deleted = _delete_blob_names(container, _list_slot_blob_names(container, case_id, owner_id, slot)) or deleted
        elif backend == STORAGE_BACKEND_COSMOS_INLINE:
            deleted = _delete_slot_cosmos(workbench_store._get_cosmos_container(), case_id, owner_id, slot) or deleted
        else:
            with closing(_connect_slot_sqlite()) as conn, conn:
                cur = conn.execute(
                    "DELETE FROM workbench_slot_binaries WHERE case_id = ? AND owner_id = ? AND slot = ?",
                    (case_id, owner_id, slot),
                )
                deleted = cur.rowcount > 0 or deleted
    return deleted


def _slot_hints_from_record(record: dict[str, object] | None) -> list[str]:
    """案件レコードから削除対象となり得るスロット名（正本・承認版・記録済みの段階保存スロット・2 稿目以降）を返す。"""
    slots = [CASE_SLOT_MASTER, CASE_SLOT_APPROVED_ARTIFACT]
    if isinstance(record, dict):
        for key in ("master_binary_slot", "approved_artifact_slot"):
            slot = record.get(key)
            if isinstance(slot, str) and _CASE_SLOT_RE.fullmatch(slot) and slot not in slots:
                slots.append(slot)
    history = record.get("source_revision_history") if isinstance(record, dict) else None
    if isinstance(history, list):
        for entry in history:
            slot = entry.get("slot") if isinstance(entry, dict) else None
            if isinstance(slot, str) and _CASE_SLOT_RE.fullmatch(slot) and slot not in slots:
                slots.append(slot)
    return slots


@workbench_store.translate_sqlite_errors
def delete_all_case_slot_binaries_sync(case_id: str, owner_id: str, slots_hint: list[str] | None = None) -> bool:
    """所有者一致の案件スロット（正本・承認版・2 稿目以降の原本）を全保管先から削除する（障害時は 503）。"""
    if not case_id or not owner_id:
        return False
    deleted = False
    for backend in _slot_read_backends():
        if backend == STORAGE_BACKEND_BLOB:
            if not _BLOB_CASE_ID_RE.fullmatch(case_id):
                continue
            container = _get_blob_container_client()
            deleted = _delete_blob_names(container, _list_slot_blob_names(container, case_id, owner_id)) or deleted
        elif backend == STORAGE_BACKEND_COSMOS_INLINE:
            container = workbench_store._get_cosmos_container()
            slots = list(slots_hint or _slot_hints_from_record(None))
            query_items = getattr(container, "query_items", None)
            if callable(query_items):
                try:
                    for item in query_items(
                        query="SELECT c.slot FROM c WHERE c.user_id = @owner AND c.doc_type = @dtype AND c.case_id = @case",
                        parameters=[
                            {"name": "@owner", "value": owner_id},
                            {"name": "@dtype", "value": _COSMOS_SLOT_DOC_TYPE},
                            {"name": "@case", "value": case_id},
                        ],
                        partition_key=owner_id,
                    ):
                        slot = item.get("slot") if isinstance(item, dict) else None
                        if isinstance(slot, str) and _CASE_SLOT_RE.fullmatch(slot) and slot not in slots:
                            slots.append(slot)
                except Exception as exc:
                    logger.warning("Workbench スロット一覧の Cosmos クエリに失敗しました（既知スロットのみ削除）: %s", exc)
            for slot in slots:
                deleted = _delete_slot_cosmos(container, case_id, owner_id, slot) or deleted
        else:
            with closing(_connect_slot_sqlite()) as conn, conn:
                cur = conn.execute(
                    "DELETE FROM workbench_slot_binaries WHERE case_id = ? AND owner_id = ?",
                    (case_id, owner_id),
                )
                deleted = cur.rowcount > 0 or deleted
    return deleted


@workbench_store.translate_sqlite_errors
def delete_all_case_binaries_sync(
    case_id: str,
    owner_id: str,
    *,
    storage_backend: str | None = None,
    slots_hint: list[str] | None = None,
) -> bool:
    """所有者一致の案件の原本（第 1 稿）と全スロット（正本・承認版・2 稿目以降）を削除する（案件本体には触れない）。"""
    original_deleted = delete_source_binary_sync(case_id, owner_id, storage_backend=storage_backend)
    slots_deleted = delete_all_case_slot_binaries_sync(case_id, owner_id, slots_hint)
    return original_deleted or slots_deleted


def _delete_case_slots_after_case_delete(case_id: str, owner_id: str, slots_hint: list[str]) -> bool:
    """案件削除後のスロット一括削除（失敗しても案件削除は取り消せないため、孤児として記録して継続する）。"""
    try:
        return delete_all_case_slot_binaries_sync(case_id, owner_id, slots_hint)
    except (workbench_store.StorageUnavailableError, ValueError) as exc:
        logger.error("Workbench 案件 %s は削除済みですがスロットバイナリの削除に失敗しました（孤児・GC 突合対象）: %s", case_id, exc)
        return False
