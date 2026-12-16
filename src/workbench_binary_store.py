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
- 案件削除時は `delete_case_and_binary_sync` で案件と原本を所有者チェック付きで同時に削除する。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from src import workbench_store

if TYPE_CHECKING:
    from src.workbench import ReviewCase

logger = logging.getLogger(__name__)

MAX_COSMOS_BINARY_BYTES = 1_200_000  # 生 1.2MB → base64 約 1.6MB（Cosmos 2MB 項目上限に対する安全マージン）
MAX_COSMOS_BATCH_BYTES = 1_850_000  # Transactional Batch の 2MB 要求上限に対する安全マージン
COSMOS_STAGING_TTL_SECONDS = 3_600  # 段階作成時、案件作成が確定するまで原本項目に付与する自動失効 TTL
MAX_SQLITE_BINARY_BYTES = 10 * 1024 * 1024  # 10 MB
PRESERVABLE_OFFICE_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx"})

_COSMOS_BINARY_DOC_TYPE = "workbench_source_binary"
_COSMOS_BINARY_ID_PREFIX = "wb-bin-"
_MAX_FILENAME_CHARS = 120
_FILENAME_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class BinaryStoreResult:
    """原本バイナリ保存の結果（保存スキップ時も例外ではなく stored=False と理由を返す）。"""

    stored: bool
    sha256: str
    size_bytes: int
    ext: str
    note: str = ""
    backend: str = ""


@dataclass(frozen=True, slots=True)
class StoredSourceBinary:
    """所有者チェックと SHA-256 照合を通過した原本バイナリ。"""

    case_id: str
    ext: str
    filename: str
    sha256: str
    size_bytes: int
    payload: bytes
    created_at: str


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
    backend = workbench_store.get_active_storage_backend()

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
    return _prepared(BinaryStoreResult(stored=True, sha256=sha256, size_bytes=size_bytes, ext=ext, backend=backend))


def apply_binary_result_to_case(case: ReviewCase, result: BinaryStoreResult) -> None:
    """原本保管結果を案件の原本メタデータ（保管有無・拡張子・SHA-256・注記・審査カバレッジ）へ反映する。"""
    case.has_preserved_source_binary = result.stored
    case.source_binary_ext = result.ext.lstrip(".") if result.stored else ""
    case.source_binary_sha256 = result.sha256 if result.stored else ""
    case.source_binary_note = result.note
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


def _save_case_and_binary_cosmos(case: ReviewCase, binary: PreparedSourceBinary) -> BinaryStoreResult:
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
                raise workbench_store.cosmos_case_write_error(exc) from exc
            logger.warning("Workbench 案件＋原本の Transactional Batch がサイズ上限に達したため段階作成へ切替: %s", case.case_id)

    # 段階作成: 原本をステージング TTL 付きで作成 → 案件作成 → 原本を永続化。失敗時は補償削除する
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
            # 応答ロスト等で実際にはコミット済みかもしれない場合は、案件が 404 不在と確認できた時のみ補償削除する
            case_absent = False
            try:
                container.read_item(item=case_item_id, partition_key=case.owner_id)
            except Exception as read_exc:
                case_absent = workbench_store._is_cosmos_status(read_exc, 404)
            if case_absent:
                _compensate_cosmos_delete(container, binary_id, case.owner_id)
            raise workbench_store.cosmos_case_write_error(exc) from exc

    # execute_item_batch 非対応環境（テスト用軽量モック等）のフォールバック
    try:
        workbench_store.save_case_sync(case)
    except Exception:
        case_absent = False
        try:
            container.read_item(item=case_item_id, partition_key=case.owner_id)
        except Exception as read_exc:
            case_absent = workbench_store._is_cosmos_status(read_exc, 404)
        if case_absent:
            _compensate_cosmos_delete(container, binary_id, case.owner_id)
        raise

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


def save_case_and_binary_sync(case: ReviewCase, binary: PreparedSourceBinary | None) -> BinaryStoreResult | None:
    """新規案件と原本 Office バイナリを原子的に作成する（どちらか一方だけが残る孤児レコードを作らない）。

    - SQLite: 同一接続・同一トランザクション内で `workbench_cases` と `workbench_binaries` を新規挿入する
    - Cosmos: 同一パーティションの Transactional Batch で 2 項目を新規作成する。サイズ上限等で batch を
      使えない場合は原本をステージング TTL 付きで先に作成し、案件作成の失敗時は補償削除、成功時のみ
      ttl=-1 へ確定するため、失敗した案件作成が永続 (ttl=-1) の孤児原本を残すことはない

    戻り値は最終的な原本保管結果（Cosmos 413 で保管をスキップした場合は stored=False で案件へ反映済み）。
    """
    if binary is None or not binary.result.stored:
        workbench_store.save_case_sync(case)
        return binary.result if binary is not None else None
    if binary.case_id != case.case_id or binary.owner_id != case.owner_id:
        raise ValueError("原本バイナリの案件 ID・所有者が保存対象の案件と一致しません。")

    if workbench_store._is_cosmos_configured():
        return _save_case_and_binary_cosmos(case, binary)

    with closing(_connect_sqlite()) as conn, conn:
        try:
            _insert_binary_sqlite(conn, binary)
            workbench_store.insert_case_sqlite(conn, case)
        except sqlite3.IntegrityError as exc:
            raise workbench_store.StoreConflictError(
                "同じ案件 ID の案件または原本ファイルが既に存在するため作成できませんでした。"
            ) from exc
    return binary.result


def save_source_binary_sync(case_id: str, owner_id: str, filename: str, raw_bytes: bytes) -> BinaryStoreResult:
    """原本 Office バイナリ単体を所有者分離して新規保存する（上限超過・対象外形式は stored=False で返す）。

    既存の原本は上書きしない（別所有者の原本は PermissionError、同一所有者の重複は StoreConflictError）。
    案件作成と同時に保存する場合は孤児レコードを防ぐため `save_case_and_binary_sync` を使うこと。
    Cosmos 構成時は split-brain 防止のため SQLite へフォールバックせず、障害は StorageUnavailableError を送出する。
    """
    prepared = prepare_source_binary(case_id, owner_id, filename, raw_bytes)
    if not prepared.result.stored:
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


def load_source_binary_sync(
    case_id: str,
    owner_id: str,
    *,
    expected_sha256: str = "",
) -> StoredSourceBinary | None:
    """所有者チェック付きで原本バイナリを読み込み、SHA-256 を検証する（不一致は ValueError）。"""
    if not case_id or not owner_id:
        return None

    if workbench_store._is_cosmos_configured():
        container = workbench_store._get_cosmos_container()
        try:
            item = container.read_item(item=f"{_COSMOS_BINARY_ID_PREFIX}{case_id}", partition_key=owner_id)
        except Exception as exc:
            if workbench_store._is_cosmos_status(exc, 404):
                return None
            logger.error("Workbench 原本バイナリの Cosmos 読込失敗: %s", exc)
            raise workbench_store.StorageUnavailableError(
                "原本ファイルの読み込みに失敗しました（Cosmos DB 障害）。"
            ) from exc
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
        )
        return _verify_integrity(record, expected_sha256)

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
    )
    return _verify_integrity(record, expected_sha256)


def clear_sqlite_binaries_sync() -> None:
    """テスト用: SQLite の原本バイナリテーブルを初期化する。"""
    with closing(_connect_sqlite()) as conn, conn:
        conn.execute("DELETE FROM workbench_binaries")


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


def _delete_case_and_binary_cosmos(case_id: str, owner_id: str) -> tuple[bool, bool]:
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
        try:
            execute_batch(
                batch_operations=[("delete", (binary_item_id,)), ("delete", (case_item_id,))],
                partition_key=owner_id,
            )
            return True, True
        except Exception as exc:
            if workbench_store._is_cosmos_status(exc, 404):
                # 原本が同時操作で既に消えていた場合は案件単体削除へフォールバック
                has_binary = False
            else:
                logger.error("Workbench Cosmos Transactional Batch 削除に失敗しました: %s", exc)
                raise workbench_store.StorageUnavailableError("案件の削除に失敗しました（Cosmos DB 障害）。") from exc

    if has_binary:
        # execute_item_batch 非対応環境（軽量テストモック等）のフォールバック
        binary_deleted = _delete_cosmos_item(container, binary_item_id, owner_id)
        case_deleted = _delete_cosmos_item(container, case_item_id, owner_id)
        return case_deleted, binary_deleted

    case_deleted = _delete_cosmos_item(container, case_item_id, owner_id)
    return case_deleted, False


def delete_case_and_binary_sync(case_id: str, owner_id: str) -> tuple[bool, bool]:
    """所有者一致の案件と保管済み原本バイナリを完全削除し、(案件を削除したか, 原本を削除したか) を返す。

    - SQLite: 単一トランザクションで案件と原本を削除する（別所有者の案件・原本には触れない）
    - Cosmos: 所有者パーティションで案件項目を確認してから原本 → 案件の順に削除する。案件が存在しない
      （別所有者を含む）場合は何も削除せず (False, False)。障害時は StorageUnavailableError（503）で失敗を明示する
    """
    if not case_id or not owner_id:
        return False, False
    if workbench_store._is_cosmos_configured():
        return _delete_case_and_binary_cosmos(case_id, owner_id)

    with closing(_connect_sqlite()) as conn, conn:
        if not workbench_store.delete_case_sqlite(conn, case_id, owner_id):
            return False, False
        cur = conn.execute(
            "DELETE FROM workbench_binaries WHERE case_id = ? AND owner_id = ?",
            (case_id, owner_id),
        )
        return True, cur.rowcount > 0
