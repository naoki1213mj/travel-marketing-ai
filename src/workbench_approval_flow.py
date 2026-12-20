"""審査ワークベンチの 2 人承認回付ワークフロー（作成者 → 承認者の Maker-Checker 職務分掌）。

- 作成者は承認前提条件（適用済み・衝突なし・未記入なし・原本 Office 反映検証済み・未解決 High / Office 例外の確認）を
  満たした案件だけを承認者へ回付できる（`request_case_approval`）。回付中（pending_review）は案件の変更を 409 でロックする。
- 承認者リンクのトークンは 32-byte urlsafe 乱数で、平文は発行レスポンスで 1 回だけ返し、保存は SHA-256 のみ。
  ポータル API はヘッダー `X-Reviewer-Token` だけで受け取り、`hmac.compare_digest` で照合し、7 日で失効、決裁・取下げで即削除する。
- Entra ID 作成案件は、閲覧・決裁とも同一テナントの Entra ID 認証を必須とし、作成者本人の決裁は常に 403
  （`SELF_APPROVAL_FORBIDDEN`）。匿名デモ案件は作成者と異なる承認者名の入力を必須とし `reviewer_link_demo` と記録する。
- 承認時は提出用クリーン成果物を 1 回だけ生成して承認操作ごとに一意なスロット（`approved_artifact:{sha16}:{nonce}`）へ承認確定より前に
  段階保存し、保存に成功した場合だけ承認を CAS で確定する（保存失敗時は承認せず 503・承認者リンクも有効なまま）。
  以後の「提出用原本」出力はその固定バイナリを返し、`verify_case_artifact` は提出直前のファイルと承認版の SHA-256 を
  定数時間比較する。承認者リンクの公開ベース URL は `WORKBENCH_PUBLIC_BASE_URL` → `PUBLIC_APP_BASE_URL` → 受信リクエストの順。
- 差し戻し後は Word で修正した 2 稿目を `upload_case_revision` で取り込める（未承諾の変更履歴は 400 で拒否、
  保管ストアの上限を超える Office ファイルは 413 で拒否、直近 5 世代を保持し、直前の提出版との差分と二層審査の結果を
  1 回の CAS で確定する）。
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import hmac
import io
import logging
import os
import re
import secrets
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote

import httpx

from src.config import get_settings
from src.request_identity import RequestIdentity, _build_user_id, owner_authentication_required
from src.workbench import (
    CaseReviewRequest,
    ReviewCase,
    ReviewReturnRecord,
    RevisionConflictError,
    WorkbenchCodedError,
    _check_ooxml_zip_safety,
    _effective_document,
    _invalidate_active_approvals,
    _load_master_table_for_case_sync,
    _parse_iso_datetime,
    _save_case_atomic,
    _sha256_text,
    _utc_now_iso,
    apply_case_review,
    build_approval_record,
    collect_open_high_findings,
    compensate_staged_slot_sync,
    compute_case_review,
    discard_staged_approved_artifact,
    ensure_case_not_pending_review,
    evaluate_approval_gates,
    extract_upload_with_coverage,
    generate_approved_artifact,
    is_review_request_expired,
    normalize_approval_comment,
    release_superseded_approved_artifact,
    sanitize_xml_text,
    stage_approved_artifact,
    store_approved_artifact,
    validate_review_model,
    verify_approval_chain,
)
from src.workbench_binary_store import (
    CASE_SLOT_APPROVED_ARTIFACT,
    PRESERVABLE_OFFICE_EXTENSIONS,
    StoredSlotBinary,
    delete_case_slot_binary_sync,
    load_case_slot_binary_sync,
    max_case_slot_bytes,
    revision_slot,
    safe_source_filename,
    save_case_slot_binary_sync,
)
from src.workbench_store import (
    ItemTooLargeError,
    StorageUnavailableError,
    delete_review_token_lookup_sync,
    load_case_with_etag_sync,
    load_review_token_lookup_sync,
    save_review_token_lookup_sync,
)

logger = logging.getLogger(__name__)

REVIEW_TOKEN_TTL = timedelta(days=7)
MAX_SOURCE_REVISION_GENERATIONS = 5
MAX_REVISION_DIFF_CHARS = 30_000  # Cosmos の送信形式では日本語 1 文字 = 6 バイトのため案件項目 2MB 上限に余裕を残す
APPROVAL_TRIGGER_URL_ENV = "WORKBENCH_APPROVAL_TRIGGER_URL"
REQUIRE_DUAL_APPROVAL_ENV = "WORKBENCH_REQUIRE_DUAL_APPROVAL"
PUBLIC_BASE_URL_ENV = "WORKBENCH_PUBLIC_BASE_URL"
_APPROVAL_TRIGGER_TIMEOUT_SECONDS = 5.0
_MAX_TOKEN_CHARS = 256
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}$")
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_TRACK_CHANGE_TAGS = tuple(f"{{{_WORD_NS}}}{tag}" for tag in ("ins", "del", "moveFrom", "moveTo"))
_TRACKED_WORD_PART_RE = re.compile(r"^word/(?:document|header\d*|footer\d*|footnotes|endnotes)\.xml$")
_TRUE_VALUES = {"1", "true", "yes", "on"}


def dual_approval_required() -> bool:
    """`WORKBENCH_REQUIRE_DUAL_APPROVAL=true` のとき、Entra ID 案件の単独承認（/approve）を禁止する。"""
    return os.environ.get(REQUIRE_DUAL_APPROVAL_ENV, "").strip().lower() in _TRUE_VALUES


def resolve_review_portal_base_url(request_base_url: str = "") -> str:
    """承認者リンクの公開ベース URL を返す（`WORKBENCH_PUBLIC_BASE_URL` → `PUBLIC_APP_BASE_URL` → 受信リクエストの順）。

    APIM 等のゲートウェイ配下（例: `https://gateway.example/app`）でもパス（`/app`）を保ったまま末尾スラッシュだけを除く。
    """
    candidates = (
        os.environ.get(PUBLIC_BASE_URL_ENV, ""),
        str(get_settings().get("public_app_base_url", "") or ""),
        request_base_url or "",
    )
    for candidate in candidates:
        cleaned = candidate.strip().rstrip("/")
        if cleaned:
            return cleaned
    return ""


def build_review_portal_url(base_url: str, case_id: str, token: str) -> str:
    """承認者リンク（トークンは URL フラグメントに置き、サーバーログ・Referer へ送られないようにする）。"""
    base = resolve_review_portal_base_url(base_url)
    return f"{base}/?review_case_id={quote(case_id, safe='')}#reviewer_token={quote(token, safe='')}"


def _token_sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _coded(status_code: int, code: str, message: str) -> WorkbenchCodedError:
    return WorkbenchCodedError(status_code, code, message)


async def post_approval_trigger(url: str, payload: dict[str, object]) -> bool:
    """承認依頼を Logic Apps / Teams 等のワークフローへベストエフォートで通知する（https のみ・失敗時は False）。"""
    if not url.lower().startswith("https://"):
        logger.warning("承認通知ワークフローの URL が https ではないため通知しません。")
        return False
    try:
        async with httpx.AsyncClient(timeout=_APPROVAL_TRIGGER_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.post(url, json=payload)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("承認通知ワークフローの呼び出しに失敗しました（共有リンクの手動送付へ切替）: %s", exc.__class__.__name__)
        return False
    if not 200 <= response.status_code < 300:
        logger.warning("承認通知ワークフローが HTTP %s を返しました（共有リンクの手動送付へ切替）", response.status_code)
        return False
    return True


# ---------------------------------------------------------------------------
# 回付依頼・取下げ（作成者）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ApprovalRequestResult:
    """回付依頼の結果（平文トークン入りの承認者リンクはこのレスポンスでだけ返す）。"""

    case: ReviewCase
    review_portal_url: str
    delivery_mode: Literal["manual", "workflow"]
    expires_at: str


def _requester(identity: RequestIdentity, owner_id: str, requester_name: str) -> tuple[str, str, Literal["delegated", "local_demo"]]:
    if identity["auth_mode"] == "delegated":
        oid = identity["oid"] or owner_id
        return oid, (identity["upn"] or f"EntraID:{oid}")[:120], "delegated"
    name = sanitize_xml_text(requester_name or "").strip()[:120] or "作成者 (demo)"
    return owner_id, name, "local_demo"


async def request_case_approval(
    *,
    case_id: str,
    owner_id: str,
    identity: RequestIdentity,
    base_url: str,
    requester_name: str = "",
    reviewer_email: str = "",
    request_comment: str = "",
    acknowledge_open_high: bool = False,
    acknowledge_office_exceptions: bool = False,
    expected_revision: int | None = None,
) -> ApprovalRequestResult:
    """承認前提条件を検証して承認者リンクを発行し、案件を回付中（pending_review）へ遷移させる。"""
    case, etag = await asyncio.to_thread(load_case_with_etag_sync, case_id, owner_id, ReviewCase)
    if case is None:
        raise KeyError(case_id)
    base_revision = expected_revision if expected_revision is not None else case.revision
    if case.revision != base_revision:
        raise RevisionConflictError("他の操作により案件が更新されました。最新状態を読み込んで再実行してください。")
    ensure_case_not_pending_review(case)
    if case.status == "approved":
        raise ValueError("既に承認済みの案件です。修正版の承認を依頼する場合は 2 稿目を取り込むか新しい案件として作成してください。")

    safe_comment = normalize_approval_comment(request_comment, label="承認依頼コメント")
    email = sanitize_xml_text(reviewer_email or "").strip()[:254]
    if email and not _EMAIL_RE.fullmatch(email):
        raise ValueError("承認者のメールアドレスの形式が正しくありません。")
    gates = evaluate_approval_gates(
        case,
        acknowledge_open_high=acknowledge_open_high,
        acknowledge_office_exceptions=acknowledge_office_exceptions,
        comment=safe_comment,
        comment_label="承認依頼コメント（未解決事項の説明）",
    )

    requested_by_id, requested_by_name, created_by_auth_mode = _requester(identity, owner_id, requester_name)
    token = secrets.token_urlsafe(32)
    token_sha256 = _token_sha256(token)
    requested_at = _now()
    expires_at = (requested_at + REVIEW_TOKEN_TTL).isoformat(timespec="seconds")
    request_id = f"RQ-{uuid.uuid4().hex[:10].upper()}"
    next_revision = case.revision + 1
    round_trip_count = 1 + sum(1 for decision in case.review_decisions if decision.decision == "returned")

    await asyncio.to_thread(
        save_review_token_lookup_sync,
        token_sha256=token_sha256,
        case_id=case_id,
        owner_id=owner_id,
        request_id=request_id,
        created_by_auth_mode=created_by_auth_mode,
        expires_at=expires_at,
    )
    portal_url = build_review_portal_url(base_url, case_id, token)

    case.review_request = CaseReviewRequest(
        request_id=request_id,
        requested_by_id=requested_by_id,
        requested_by_name=requested_by_name,
        created_by_auth_mode=created_by_auth_mode,
        reviewer_email=email,
        reviewer_token_sha256=token_sha256,
        submitted_revision=next_revision,
        submitted_document_sha256=_sha256_text(_effective_document(case)),
        request_comment=safe_comment,
        requested_at=requested_at.isoformat(timespec="seconds"),
        expires_at=expires_at,
        delivery_mode="manual",
        round_trip_count=round_trip_count,
    )
    case.status = "pending_review"
    case.revision = next_revision
    case.updated_at = _utc_now_iso()
    try:
        committed_etag = await asyncio.to_thread(
            _save_case_atomic, case, expected_revision=base_revision, expected_etag=etag
        )
    except (RevisionConflictError, StorageUnavailableError, ItemTooLargeError):
        # 案件の遷移が確定しなかった承認者リンクは即時に失効させる（孤児トークンを残さない）
        try:
            await asyncio.to_thread(delete_review_token_lookup_sync, token_sha256)
        except StorageUnavailableError as cleanup_exc:
            logger.error("承認依頼の失敗後に承認者トークンを削除できませんでした（TTL で失効）: %s", cleanup_exc)
        raise

    # 回付中（pending_review）の確定後にだけ通知ワークフローを呼ぶ（CAS に敗れた要求の通知・未確定リンクの配布を防ぐ）
    delivery_mode: Literal["manual", "workflow"] = "manual"
    trigger_url = os.environ.get(APPROVAL_TRIGGER_URL_ENV, "").strip()
    if trigger_url:
        delivered = await post_approval_trigger(
            trigger_url,
            {
                "event": "workbench.approval_requested",
                "case_id": case_id,
                "title": case.title,
                "review_portal_url": portal_url,
                "expires_at": expires_at,
                "requested_by_name": requested_by_name,
                "reviewer_email": email,
                "request_comment": safe_comment,
                "round_trip_count": round_trip_count,
                "open_high_count": len(gates.open_high),
                "office_exception_count": len(gates.office_exceptions),
            },
        )
        if delivered:
            delivery_mode = "workflow"
            await _record_workflow_delivery(case, committed_etag)
    return ApprovalRequestResult(case=case, review_portal_url=portal_url, delivery_mode=delivery_mode, expires_at=expires_at)


async def _record_workflow_delivery(case: ReviewCase, etag: str | None) -> None:
    """通知ワークフローへの送付成功を回付依頼へ記録する（回付内容は変えないため revision は据え置き）。

    記録に失敗しても回付自体は確定済みで承認者リンクは有効なため、警告ログだけを残して処理を続ける。
    """
    request = case.review_request
    if request is None:
        return
    updated = case.model_copy(update={"review_request": request.model_copy(update={"delivery_mode": "workflow"})})
    try:
        await asyncio.to_thread(_save_case_atomic, updated, expected_revision=case.revision, expected_etag=etag)
    except (RevisionConflictError, StorageUnavailableError, ItemTooLargeError) as exc:
        logger.warning("案件 %s の通知ワークフロー送付記録を保存できませんでした（承認依頼は確定済み）: %s", case.case_id, exc)
        return
    request.delivery_mode = "workflow"


async def _revoke_token_quietly(token_sha256: str) -> None:
    try:
        await asyncio.to_thread(delete_review_token_lookup_sync, token_sha256)
    except StorageUnavailableError as exc:
        logger.error("承認者トークンの失効に失敗しました（案件側の状態で無効化済み・TTL で削除）: %s", exc)


async def withdraw_case_approval(*, case_id: str, owner_id: str, expected_revision: int | None = None) -> ReviewCase:
    """回付を取り下げて承認者リンクを即時失効させ、案件を局所適用済み（applied）へ戻して編集を再開できるようにする。"""
    case, etag = await asyncio.to_thread(load_case_with_etag_sync, case_id, owner_id, ReviewCase)
    if case is None:
        raise KeyError(case_id)
    base_revision = expected_revision if expected_revision is not None else case.revision
    if case.revision != base_revision:
        raise RevisionConflictError("他の操作により案件が更新されました。最新状態を読み込んで再実行してください。")
    if case.status != "pending_review" or case.review_request is None:
        raise ValueError("承認依頼中の案件ではないため取り下げできません。")
    token_sha256 = case.review_request.reviewer_token_sha256
    case.review_request = None
    case.status = "applied"
    case.revision += 1
    case.updated_at = _utc_now_iso()
    await asyncio.to_thread(_save_case_atomic, case, expected_revision=base_revision, expected_etag=etag)
    await _revoke_token_quietly(token_sha256)
    return case


# ---------------------------------------------------------------------------
# 承認者ポータル（閲覧・決裁）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReviewPortalAccess:
    """承認者リンクの検証に通過した案件（所有者パーティションから読み出した最新状態と ETag）。"""

    case: ReviewCase
    etag: str | None
    request: CaseReviewRequest
    token_sha256: str
    requires_entra_auth: bool


def _link_not_found() -> WorkbenchCodedError:
    return _coded(404, "REVIEW_LINK_NOT_FOUND", "承認者リンクが無効か、既に決裁・取り下げ済みです。作成者に承認依頼を出し直してもらってください。")


def _expired() -> WorkbenchCodedError:
    return _coded(410, "REVIEW_TOKEN_EXPIRED", "承認者リンクの有効期限（7 日）が切れています。作成者に承認依頼を出し直してもらってください。")


async def resolve_review_portal_access(case_id: str, token: str, identity: RequestIdentity) -> ReviewPortalAccess:
    """`X-Reviewer-Token` を照合し、期限・回付状態・Entra ID 認証（同一テナント）を検証した案件を返す。"""
    token = (token or "").strip()
    if not token:
        raise _coded(401, "REVIEWER_TOKEN_REQUIRED", "承認者リンクのトークン（X-Reviewer-Token ヘッダー）が必要です。")
    if len(token) > _MAX_TOKEN_CHARS:
        raise _link_not_found()
    token_sha256 = _token_sha256(token)
    lookup = await asyncio.to_thread(load_review_token_lookup_sync, token_sha256)
    if lookup is None or not hmac.compare_digest(lookup.get("case_id", ""), case_id or ""):
        raise _link_not_found()
    expires = _parse_iso_datetime(lookup.get("expires_at", ""))
    if expires is None or _now() >= expires:
        raise _expired()

    case, etag = await asyncio.to_thread(load_case_with_etag_sync, case_id, lookup["owner_id"], ReviewCase)
    if case is None:
        raise _link_not_found()
    request = case.review_request
    if case.status != "pending_review" or request is None:
        raise _coded(409, "REVIEW_NOT_PENDING", "この案件は現在承認依頼中ではありません（取り下げ済み・決裁済みの可能性）。")
    if not hmac.compare_digest(request.reviewer_token_sha256, token_sha256) or not hmac.compare_digest(
        request.request_id, lookup.get("request_id", "")
    ):
        raise _link_not_found()
    if is_review_request_expired(request):
        raise _expired()

    requires_entra = request.created_by_auth_mode == "delegated" or owner_authentication_required()
    if requires_entra:
        if identity["auth_mode"] != "delegated":
            raise _coded(
                401,
                "REVIEWER_AUTH_REQUIRED",
                "この案件の閲覧・決裁には、作成者と同じ組織の Microsoft Entra ID でのサインインが必要です。",
            )
        if request.created_by_auth_mode == "delegated" and not hmac.compare_digest(
            _build_user_id(request.requested_by_id, identity["tid"]), case.owner_id
        ):
            raise _coded(403, "REVIEWER_TENANT_MISMATCH", "作成者と異なる組織（テナント）のアカウントでは閲覧・決裁できません。")
    return ReviewPortalAccess(
        case=case,
        etag=etag,
        request=request,
        token_sha256=token_sha256,
        requires_entra_auth=requires_entra,
    )


def _office_exception_count(case: ReviewCase) -> int:
    if not case.has_preserved_source_binary or case.office_patch_audit is None:
        return 0
    if not any(f.decision == "accepted" for f in case.findings):
        return 0
    return len(case.office_patch_audit.exception_finding_ids)


def review_portal_payload(access: ReviewPortalAccess) -> dict[str, object]:
    """承認者ポータルへ返す案件情報（赤入れ・差分・採否・正本引用・カバレッジ・未解決事項・過去の差し戻し履歴）。"""
    return {
        "case": access.case.public_dict(),
        "requires_entra_auth": access.requires_entra_auth,
        "open_high_count": len(collect_open_high_findings(access.case)),
        "office_exception_count": _office_exception_count(access.case),
    }


def _normalize_person_name(name: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).casefold()


async def decide_case_from_review_portal(
    *,
    case_id: str,
    token: str,
    identity: RequestIdentity,
    decision: Literal["approve", "return"],
    comment: str = "",
    reviewer_name: str = "",
    acknowledge_open_high: bool = False,
    acknowledge_office_exceptions: bool = False,
    expected_revision: int | None = None,
) -> ReviewCase:
    """承認者リンクから承認・差し戻しを決裁する（職務分掌・承認者自身の例外確認・不変承認版の確定を強制）。"""
    access = await resolve_review_portal_access(case_id, token, identity)
    case, request = access.case, access.request
    if expected_revision is not None and case.revision != expected_revision:
        raise RevisionConflictError("承認対象の案件リビジョンが古いため中断しました。最新状態を確認してください。")

    if identity["auth_mode"] == "delegated":
        caller_oid = identity["oid"]
        if (caller_oid and hmac.compare_digest(caller_oid, request.requested_by_id)) or identity["user_id"] == case.owner_id:
            raise _coded(403, "SELF_APPROVAL_FORBIDDEN", "作成者本人は自分が承認を依頼した案件を決裁できません（職務分掌）。")
        approver_id = caller_oid or identity["user_id"]
        reviewer_display = (identity["upn"] or f"EntraID:{caller_oid}")[:120]
        auth_mode: Literal["reviewer_link_delegated", "reviewer_link_demo"] = "reviewer_link_delegated"
    else:
        reviewer_display = sanitize_xml_text(reviewer_name or "").strip()[:120]
        if not reviewer_display:
            raise _coded(400, "REVIEWER_NAME_REQUIRED", "承認者名を入力してください（作成者とは別の担当者名が必要です）。")
        if _normalize_person_name(reviewer_display) == _normalize_person_name(request.requested_by_name):
            raise _coded(403, "SELF_APPROVAL_FORBIDDEN", "作成者と同じ名前では決裁できません（職務分掌）。")
        approver_id = f"reviewer-link:{identity['user_id']}"
        auth_mode = "reviewer_link_demo"

    safe_comment = normalize_approval_comment(comment, label="決裁コメント")
    now = _utc_now_iso()
    base_revision = case.revision
    token_sha256 = access.token_sha256

    if decision == "return":
        if not safe_comment:
            raise _coded(400, "RETURN_COMMENT_REQUIRED", "差し戻す場合は、作成者への修正依頼コメントが必須です。")
        case.review_decisions.append(
            ReviewReturnRecord(
                decision_id=f"DEC-{uuid.uuid4().hex[:8].upper()}",
                decision="returned",
                revision=base_revision,
                reviewer_name=reviewer_display,
                reviewer_auth_mode=auth_mode,
                comment=safe_comment,
                decided_at=now,
            )
        )
        case.review_request = None
        case.status = "returned"
        case.revision = base_revision + 1
        case.updated_at = now
        await asyncio.to_thread(_save_case_atomic, case, expected_revision=base_revision, expected_etag=access.etag)
        await _revoke_token_quietly(token_sha256)
        return case

    if base_revision != request.submitted_revision or not hmac.compare_digest(
        _sha256_text(_effective_document(case)), request.submitted_document_sha256
    ):
        raise _coded(409, "REVIEW_CONTENT_CHANGED", "承認依頼の後に案件の内容が変更されたため承認できません。作成者に承認依頼を出し直してもらってください。")
    gates = evaluate_approval_gates(
        case,
        acknowledge_open_high=acknowledge_open_high,
        acknowledge_office_exceptions=acknowledge_office_exceptions,
        comment=safe_comment,
        comment_label="承認者の確認理由コメント",
    )
    if gates.office_exceptions and not safe_comment:
        raise ValueError("原本 Office へ反映できない採用指摘を残したまま承認する場合は、承認者の確認理由コメントが必須です。")

    # 承認版を承認確定（CAS）より前に内容アドレスのスロットへ段階保存する。保存に失敗した場合は承認を確定させず、
    # 承認者リンクも失効させない（503 → 承認者は同じリンクで再試行できる）
    staged = await stage_approved_artifact(case, case.owner_id)
    previous_slot = case.approved_artifact_slot or (CASE_SLOT_APPROVED_ARTIFACT if case.approval_history else "")
    try:
        next_revision = base_revision + 1
        _invalidate_active_approvals(case, "新しい承認レコードにより更新")
        case.approved_artifact_sha256 = staged.sha256
        case.approved_artifact_filename = staged.filename
        case.approved_artifact_slot = staged.slot
        case.approval_history.append(
            build_approval_record(
                case,
                approver_id=approver_id,
                approver_name=reviewer_display,
                approver_auth_mode=auth_mode,
                approval_comment=safe_comment,
                approved_revision=next_revision,
                approved_at=now,
            )
        )
        case.review_decisions.append(
            ReviewReturnRecord(
                decision_id=f"DEC-{uuid.uuid4().hex[:8].upper()}",
                decision="approved",
                revision=base_revision,
                reviewer_name=reviewer_display,
                reviewer_auth_mode=auth_mode,
                comment=safe_comment,
                decided_at=now,
            )
        )
        case.review_request = None
        case.status = "approved"
        case.revision = next_revision
        case.updated_at = now
        await asyncio.to_thread(_save_case_atomic, case, expected_revision=base_revision, expected_etag=access.etag)
    except BaseException:
        await discard_staged_approved_artifact(case.case_id, case.owner_id, staged)
        raise
    # 承認が確定した後にだけワンタイムの承認者リンクを失効させる
    await _revoke_token_quietly(token_sha256)
    await release_superseded_approved_artifact(case.case_id, case.owner_id, previous_slot, staged.slot)
    return case


# ---------------------------------------------------------------------------
# 2 稿目の取込・提出版の同一性検証
# ---------------------------------------------------------------------------


def docx_has_unaccepted_track_changes(raw: bytes) -> bool:
    """Word 文書の本文・ヘッダー・フッター・脚注に未承諾の変更履歴（w:ins / w:del / w:moveFrom / w:moveTo）があるかを返す。"""
    from docx.oxml import parse_xml

    _check_ooxml_zip_safety(raw)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for name in zf.namelist():
                if not _TRACKED_WORD_PART_RE.fullmatch(name):
                    continue
                root = parse_xml(zf.read(name))
                if next(root.iter(*_TRACK_CHANGE_TAGS), None) is not None:
                    return True
    except zipfile.BadZipFile as exc:
        raise ValueError("破損した Word ファイルです（有効な ZIP 構造ではありません）。") from exc
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f"Word ファイルの XML を解析できません: {exc.__class__.__name__}") from exc
    return False


def _revision_generations(case: ReviewCase) -> list[int]:
    generations: list[int] = []
    for entry in case.source_revision_history:
        value = entry.get("revision")
        if isinstance(value, int) and not isinstance(value, bool):
            generations.append(value)
    return generations


async def upload_case_revision(
    *,
    case_id: str,
    owner_id: str,
    filename: str,
    raw: bytes,
    expected_revision: int | None = None,
    enable_llm_review: bool = True,
    enable_web_iq: bool = False,
    review_model: str | None = None,
) -> ReviewCase:
    """差し戻し・審査後の案件へ 2 稿目（Word 等で修正したファイル）を取り込み、差分を記録して二層審査を再実行する。

    未承諾の変更履歴を含む .docx は 400（`UNACCEPTED_TRACK_CHANGES`）で拒否し、既存の原本・本文は変更しない。
    保管ストアの上限（Blob 50MB / Cosmos DB 1.2MB / SQLite 10MB）を超える Office ファイル（.docx / .pptx / .xlsx）は、
    案件を変更せずに 413（ItemTooLargeError）で拒否する（原本を保管せずにテキスト案件へ格下げして確定しない）。
    取り込んだファイルは案件の更新より前に世代・内容・操作で一意なスロット（`rev-{世代}-{SHA-256 先頭 8 桁}:{nonce}`）へ段階保存し、
    二層審査（Layer 1 + 正本突合 + Layer 2 + e-Gov）をメモリ上で完了させてから、新しい原稿・差分・指摘・根拠・世代履歴・
    原本メタデータ・審査済み状態を 1 回の CAS で確定する（新しい原稿と古い指摘が混在した案件を保存しない）。
    段階保存・審査・CAS のいずれかが失敗した場合は案件を一切変更せず、段階保存した世代だけを補償削除する。
    確定後に直近 5 世代を超えた古い世代を削除する。
    """
    case, etag = await asyncio.to_thread(load_case_with_etag_sync, case_id, owner_id, ReviewCase)
    if case is None:
        raise KeyError(case_id)
    base_revision = expected_revision if expected_revision is not None else case.revision
    if case.revision != base_revision:
        raise RevisionConflictError("他の操作により案件が更新されました。最新状態を読み込んで再実行してください。")
    ensure_case_not_pending_review(case)
    if case.status not in ("returned", "applied", "reviewed"):
        raise ValueError(
            "2 稿目を取り込めるのは審査済み・局所適用済み・差し戻し済みの案件だけです"
            f"（現在の状態: {case.status}）。承認済みの案件は新しい案件として作成してください。"
        )
    validated_model = validate_review_model(review_model)

    safe_name, ext = safe_source_filename(sanitize_xml_text(filename or "").strip())
    if not safe_name:
        raise ValueError("2 稿目のファイル名を確認してください。")
    slot_limit = max_case_slot_bytes()
    if ext in PRESERVABLE_OFFICE_EXTENSIONS and len(raw) > slot_limit:
        # 書式維持出力・承認版の根拠となる Office 原本を保管できない 2 稿目は、案件を変更せずに 413 で拒否する
        # （空のスロットのまま確定してテキスト案件へ黙って格下げしない）
        raise ItemTooLargeError(
            f"2 稿目の Office ファイル（{len(raw):,} バイト）が保管ストアの上限（{slot_limit / 1_000_000:.1f}MB）を"
            "超えるため取り込めません。画像の圧縮などでファイルサイズを減らしてから再度アップロードしてください。"
        )
    if ext == ".docx" and await asyncio.to_thread(docx_has_unaccepted_track_changes, raw):
        raise _coded(
            400,
            "UNACCEPTED_TRACK_CHANGES",
            "2 稿目の Word ファイルに未承諾の変更履歴が残っています。Word の［校閲］→［承諾］→［すべての変更を承諾］を"
            "実行してから 2 稿目をアップロードしてください。",
        )
    text, coverage = await extract_upload_with_coverage(safe_name, raw)
    master_table = await asyncio.to_thread(_load_master_table_for_case_sync, case, owner_id)

    generation = max(_revision_generations(case), default=1) + 1
    sha256 = hashlib.sha256(raw).hexdigest()
    slot = revision_slot(generation, sha256)
    store_slot = len(raw) <= slot_limit
    store_note = (
        ""
        if store_slot
        else f"2 稿目の原本（{len(raw):,} バイト）が保管ストアの上限を超えるため保管していません。テキスト審査・差分・監査出力は利用できます。"
    )

    prior_text = _effective_document(case)
    diff_text = "\n".join(
        difflib.unified_diff(
            prior_text.splitlines(),
            text.splitlines(),
            fromfile=f"submitted (revision {case.revision})",
            tofile=f"draft {generation}: {safe_name}",
            lineterm="",
            n=2,
        )
    )
    if len(diff_text) > MAX_REVISION_DIFF_CHARS:
        diff_text = diff_text[:MAX_REVISION_DIFF_CHARS] + "\n… (差分が長いため省略しました)"

    entry: dict[str, object] = {
        "revision": generation,
        "filename": safe_name,
        "ext": ext.lstrip("."),
        "sha256": sha256,
        "slot": slot if store_slot else "",
        "uploaded_at": _utc_now_iso(),
    }
    history = [*case.source_revision_history, entry]
    pruned = history[:-MAX_SOURCE_REVISION_GENERATIONS] if len(history) > MAX_SOURCE_REVISION_GENERATIONS else []
    history = history[-MAX_SOURCE_REVISION_GENERATIONS:]
    preserved = store_slot and ext in PRESERVABLE_OFFICE_EXTENSIONS

    if store_slot:
        # 案件を更新する前に 2 稿目の原本を一意なスロットへ段階保存する（失敗時は案件を一切変更しない）
        await asyncio.to_thread(
            save_case_slot_binary_sync, case_id, owner_id, slot, raw, ext or ".bin", sha256, filename=safe_name
        )
    try:
        case.original_document = text
        case.revised_document = text
        case.source_filename = safe_name
        case.has_preserved_source_binary = preserved
        case.source_binary_ext = ext.lstrip(".") if preserved else ""
        case.source_binary_sha256 = sha256 if preserved else ""
        case.source_binary_note = store_note if not preserved else ""
        case.source_revision_history = history
        case.revision_diff = diff_text
        computation = await compute_case_review(
            case,
            owner_id,
            master_table=master_table,
            selected_row=case.selected_master_row_index,
            enable_llm_review=enable_llm_review,
            enable_web_iq=enable_web_iq,
            validated_model=validated_model,
        )
        apply_case_review(
            case,
            computation,
            selected_row=case.selected_master_row_index,
            invalidation_reason="2 稿目を取り込んだため過去の承認が失効しました",
            coverage=coverage,
        )
        case.revision = base_revision + 1
        case.updated_at = _utc_now_iso()
        await asyncio.to_thread(_save_case_atomic, case, expected_revision=base_revision, expected_etag=etag)
    except BaseException:
        if store_slot:
            await asyncio.to_thread(compensate_staged_slot_sync, case_id, owner_id, slot)
        raise

    for old in pruned:
        old_slot = old.get("slot")
        if isinstance(old_slot, str) and old_slot:
            try:
                await asyncio.to_thread(delete_case_slot_binary_sync, case_id, owner_id, old_slot)
            except (StorageUnavailableError, ValueError) as exc:
                logger.warning("案件 %s の古い世代 %s の削除に失敗しました（案件削除時に一括削除）: %s", case_id, old_slot, exc)
    return case


def load_approved_artifact_sync(case: ReviewCase, owner_id: str) -> StoredSlotBinary | None:
    """承認済み案件の不変承認版（記録済みスロット・旧案件は "approved_artifact"、SHA-256 照合済み）を返す。"""
    if case.status != "approved" or not case.approved_artifact_sha256:
        return None
    return load_case_slot_binary_sync(
        case.case_id,
        owner_id,
        case.approved_artifact_slot or CASE_SLOT_APPROVED_ARTIFACT,
        expected_sha256=case.approved_artifact_sha256,
    )


async def load_or_restore_approved_artifact(case: ReviewCase, owner_id: str) -> tuple[bytes, str] | None:
    """承認済み案件の不変承認版 (バイト列, 拡張子) を返す（承認版の SHA-256 を記録していない旧承認は None）。

    承認確定後の保存に失敗して承認版が保管されていない場合だけ、承認時と同じ手順で再生成し、SHA-256 が
    承認記録と完全一致したときに限り保存し直して返す（一致しない場合は ValueError として再承認を求める）。
    """
    if case.status != "approved" or not case.approved_artifact_sha256:
        return None
    stored = await asyncio.to_thread(load_approved_artifact_sync, case, owner_id)
    if stored is not None:
        return stored.payload, stored.ext
    payload, ext, filename = await generate_approved_artifact(case, owner_id)
    if not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), case.approved_artifact_sha256):
        raise ValueError("保管済みの承認版が見つからず、再生成した成果物も承認時の SHA-256 と一致しません。再承認してください。")
    await store_approved_artifact(case, owner_id, payload, ext, case.approved_artifact_sha256, filename)
    return payload, ext


ArtifactVerificationStatus = Literal["matched", "mismatch", "invalid_approval", "not_approved"]


def verify_case_artifact(case: ReviewCase, raw: bytes) -> dict[str, Any]:
    """提出直前のファイルと承認時に不変保存した承認版の SHA-256 を定数時間比較する。

    `status` は `matched`（一致）/ `mismatch`（不一致）/ `invalid_approval`（承認記録の整合性検証に失敗）/
    `not_approved`（有効な承認版がない）のいずれか。`matched` は status が matched のときだけ True。
    """
    uploaded_sha256 = hashlib.sha256(raw).hexdigest()
    approved_sha256 = case.approved_artifact_sha256
    base = {
        "case_id": case.case_id,
        "uploaded_sha256": uploaded_sha256,
        "approved_artifact_sha256": approved_sha256,
        "approved_artifact_filename": case.approved_artifact_filename,
    }

    def _result(status: ArtifactVerificationStatus, message: str) -> dict[str, Any]:
        return {**base, "status": status, "matched": status == "matched", "message": message}

    if case.status != "approved" or not approved_sha256:
        return _result("not_approved", "この案件には有効な承認版がありません（承認後に照合できます）。")
    chain_ok, chain_message = verify_approval_chain(case)
    if not chain_ok:
        return _result("invalid_approval", f"承認記録の整合性検証に失敗したため照合できません: {chain_message}")
    if hmac.compare_digest(uploaded_sha256, approved_sha256):
        return _result("matched", "承認版と完全に一致します（SHA-256 一致）。このファイルを提出できます。")
    return _result(
        "mismatch",
        "承認版と一致しません。承認後に改変された可能性があります。「提出用原本」を再ダウンロードしてください。",
    )


__all__ = [
    "APPROVAL_TRIGGER_URL_ENV",
    "ApprovalRequestResult",
    "ArtifactVerificationStatus",
    "REQUIRE_DUAL_APPROVAL_ENV",
    "REVIEW_TOKEN_TTL",
    "ReviewPortalAccess",
    "build_review_portal_url",
    "decide_case_from_review_portal",
    "docx_has_unaccepted_track_changes",
    "dual_approval_required",
    "load_approved_artifact_sync",
    "load_or_restore_approved_artifact",
    "post_approval_trigger",
    "request_case_approval",
    "resolve_review_portal_access",
    "resolve_review_portal_base_url",
    "review_portal_payload",
    "upload_case_revision",
    "verify_case_artifact",
    "withdraw_case_approval",
]
