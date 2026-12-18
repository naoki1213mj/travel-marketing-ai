"""根拠付き審査・差分修正ワークベンチ API ルーター。

- GET  /api/domains                                    : 公開 Domain Pack 一覧
- GET  /api/architecture/summary                       : アーキテクチャ表示用の非機密ランタイム情報
- GET  /api/workbench/cases                            : 所有者の審査案件一覧
- POST /api/workbench/cases                            : テキストから新規案件作成（domain_id 固定）
- POST /api/workbench/cases/upload                     : Office (.docx/.pptx/.xlsx) / PDF / MD / TXT アップロード作成（正本 .xlsx/.csv 任意添付）
- GET  /api/workbench/cases/{case_id}                  : 案件詳細取得
- DELETE /api/workbench/cases/{case_id}                : 案件と保管済み原本・正本・承認版・2 稿目の完全削除
- POST /api/workbench/cases/{case_id}/review           : 二層審査（決定的 + 正本突合 / 全文チャンク AI 確認候補）実行（修正版の非破壊再検査を含む）
- PATCH /api/workbench/cases/{case_id}/findings/{fid}  : 指摘単位の採用/却下/コメント更新
- POST /api/workbench/cases/{case_id}/apply            : 採用分のみの局所差分パッチ適用
- POST /api/workbench/cases/{case_id}/master-data      : 構造化正本（物件台帳・価格表・商品マスター）の添付・差し替えと再審査
- POST /api/workbench/cases/{case_id}/request-approval : 承認者への回付（承認者リンク発行・変更ロック）
- POST /api/workbench/cases/{case_id}/withdraw-approval: 回付の取下げ（承認者リンクの即時失効）
- GET  /api/workbench/cases/{case_id}/review-portal     : 承認者ポータルの案件閲覧（X-Reviewer-Token ヘッダー必須）
- POST /api/workbench/cases/{case_id}/review-portal/decision : 承認者の決裁（承認 / 差し戻し・職務分掌）
- POST /api/workbench/cases/{case_id}/upload-revision  : 2 稿目の取込（未承諾の変更履歴は拒否）と再審査
- POST /api/workbench/cases/{case_id}/verify-artifact  : 提出ファイルと不変承認版の SHA-256 照合
- GET  /api/workbench/cases/{case_id}/export           : Office (.xlsx / .docx / Word 変更履歴) / Markdown エクスポート（承認済みの原本は不変承認版）
"""

from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.api.chat import limiter
from src.config import get_settings, is_production_environment
from src.domain_packs import DomainPack, get_domain_pack, list_domain_packs
from src.model_deployments import (
    get_workbench_default_review_model,
    get_workbench_review_models,
    parse_bool_setting,
    resolve_model_deployment,
)
from src.pack_studio import (
    PackStudioDraft,
    PackVersionConflictError,
    draft_to_domain_pack,
    export_pack_json,
    finalize_custom_pack,
    generate_pack_draft,
    pack_to_draft,
    preview_pack_draft,
)
from src.pack_studio_store import (
    delete_custom_pack_sync,
    get_custom_pack_sync,
    list_custom_packs_sync,
    save_custom_pack_sync,
)
from src.request_identity import RequestIdentity, RequestIdentityError, extract_request_identity
from src.workbench import (
    MAX_APPROVAL_COMMENT_CHARS,
    MAX_CUSTOM_REGULATION_CHARS,
    MAX_UPLOAD_BYTES,
    CaseLockedError,
    FindingDecision,
    ItemTooLargeError,
    OfficePatchAuditSummary,
    RevisionConflictError,
    StorageUnavailableError,
    WorkbenchCodedError,
    apply_case_findings,
    approve_review_case,
    attach_case_master_data,
    bulk_update_finding_decisions,
    create_review_case,
    delete_review_case,
    ensure_master_binary_storable,
    export_case_docx,
    export_case_docx_redline,
    export_case_markdown,
    export_case_original_office,
    export_case_pptx,
    export_case_xlsx,
    extract_text_from_upload,
    extract_upload_with_coverage,
    get_review_case,
    list_review_case_summaries,
    redline_mode_for_case,
    resolve_case_pack_sync,
    resolve_pack_for_owner_sync,
    run_review_for_case,
    update_finding_decision,
    verify_approval_chain,
)
from src.workbench_approval_flow import (
    decide_case_from_review_portal,
    dual_approval_required,
    load_or_restore_approved_artifact,
    request_case_approval,
    resolve_review_portal_access,
    review_portal_payload,
    upload_case_revision,
    verify_case_artifact,
    withdraw_case_approval,
)
from src.workbench_benchmark import (
    BenchmarkInputCase,
    generate_benchmark_template_xlsx,
    get_benchmark_run_with_pack,
    parse_benchmark_cases_xlsx,
    register_benchmark_run,
    run_benchmark_for_domain,
)
from src.workbench_binary_store import (
    MAX_COSMOS_BINARY_BYTES,
    PRESERVABLE_OFFICE_EXTENSIONS,
    get_active_binary_storage_info,
    get_max_office_upload_bytes,
)
from src.workbench_master_reconcile import MAX_MASTER_UPLOAD_BYTES, parse_master_table, validate_selected_row_index
from src.workbench_office_patch import OFFICE_MEDIA_TYPES
from src.workbench_poc_report import export_poc_report_docx, export_poc_report_pptx
from src.workbench_store import get_active_storage_backend

router = APIRouter(tags=["workbench"])
logger = logging.getLogger(__name__)

_NO_STORE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}


def _coded_json(status_code: int, code: str, message: str) -> JSONResponse:
    """機械可読コード付きエラー（`{"error": "CODE: メッセージ", "code": "CODE"}`）を返す。"""
    return JSONResponse(status_code=status_code, content={"error": message, "code": code}, headers=_NO_STORE_HEADERS)


def _coded_error_response(exc: WorkbenchCodedError) -> JSONResponse:
    return _coded_json(exc.status_code, exc.code, str(exc))


def _locked_response(exc: CaseLockedError) -> JSONResponse:
    return _coded_json(409, CaseLockedError.code, str(exc))


async def _read_upload_bounded(upload: UploadFile, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
    """メモリ枯渇を防ぐため上限+1バイトで読み取りを打ち切る。"""
    data = await upload.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"ファイルサイズが上限（{max_bytes // (1024 * 1024)}MB）を超えています。",
        )
    return data


class CreateCaseRequest(BaseModel):
    """テキスト入力による案件作成リクエスト。"""

    domain_id: str = Field(..., min_length=1, max_length=40)
    title: str = Field(default="", max_length=120)
    document: str = Field(..., min_length=1, max_length=100_000)
    custom_regulations: str = Field(default="", max_length=30_000)
    source_filename: str = Field(default="", max_length=120)
    auto_review: bool = Field(default=True)
    enable_llm_review: bool = Field(default=True)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)


class UpdateFindingRequest(BaseModel):
    """単一指摘の採否更新リクエスト（閲覧済みリビジョンの明示が必須）。"""

    decision: FindingDecision
    custom_replacement: str | None = Field(default=None, max_length=500)
    delete_match: bool | None = Field(default=None)
    reviewer_comment: str | None = Field(default=None, max_length=500)
    domain_id: str | None = Field(default=None, max_length=40)
    expected_revision: int = Field(..., ge=1)


class BulkDecisionRequest(BaseModel):
    """複数指摘の原子的・1 リビジョン一括採否更新リクエスト。"""

    finding_ids: list[str] = Field(..., min_length=1, max_length=500)
    decision: FindingDecision
    reviewer_comment: str = Field(default="", max_length=500)
    expected_revision: int = Field(..., ge=1)


class ExpectedRevisionRequest(BaseModel):
    """楽観ロック用オプションリクエスト（審査実行リクエストを兼ねる）。

    `target_source="revised"` は審査エンドポイントで局所反映済み修正版の非破壊再検査を行う（適用エンドポイントでは無視）。
    `enable_llm_review` は全文チャンク AI 確認候補（Layer 2）の実行可否で既定 ON（Foundry 未接続時は自動フォールバック）。
    `selected_master_row_index` は正本の対象行（1 始まり）の手動指定で、0 は手動指定の解除（自動同定）を表す。
    """

    expected_revision: int | None = Field(default=None, ge=1)
    enable_llm_review: bool = Field(default=True)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)
    target_source: Literal["original", "revised"] = Field(default="original")
    migrate_to_latest_pack: bool = Field(default=False)
    selected_master_row_index: int | None = Field(default=None, ge=0, le=100_000)


RunReviewRequest = ExpectedRevisionRequest


class RequestApprovalRequest(BaseModel):
    """承認者への回付依頼（作成者側の未解決 High / Office 例外の確認と回付コメント）。"""

    expected_revision: int | None = Field(default=None, ge=1)
    reviewer_email: str = Field(default="", max_length=254)
    request_comment: str = Field(default="", max_length=MAX_APPROVAL_COMMENT_CHARS)
    requester_name: str = Field(default="", max_length=120)
    acknowledge_open_high: bool = Field(default=False)
    acknowledge_office_exceptions: bool = Field(default=False)


class WithdrawApprovalRequest(BaseModel):
    """回付の取下げリクエスト。"""

    expected_revision: int | None = Field(default=None, ge=1)


class ReviewPortalDecisionRequest(BaseModel):
    """承認者ポータルからの決裁（承認 / 差し戻し）。コメントは承認レコードと同じ 500 文字上限（超過は 422）。"""

    decision: Literal["approve", "return"]
    comment: str = Field(default="", max_length=MAX_APPROVAL_COMMENT_CHARS)
    reviewer_name: str = Field(default="", max_length=120)
    acknowledge_open_high: bool = Field(default=False)
    acknowledge_office_exceptions: bool = Field(default=False)
    expected_revision: int | None = Field(default=None, ge=1)


class ApproveCaseRequest(BaseModel):
    """本人確認付き承認リクエスト（閲覧済みリビジョンの明示が必須）。"""

    approver_name: str = Field(default="", max_length=120)
    approval_comment: str = Field(default="", max_length=MAX_APPROVAL_COMMENT_CHARS)
    acknowledge_open_high: bool = Field(default=False)
    acknowledge_office_exceptions: bool = Field(
        default=False,
        description="原本 Office へ書き込めなかった採用指摘（数式セル・対応付け不能・衝突）を確認済みとして承認する",
    )
    expected_revision: int = Field(..., ge=1)


class BenchmarkRequest(BaseModel):
    """過去審査案件ベンチマーク実行リクエスト。"""

    domain_id: str = Field(..., min_length=1, max_length=40)
    custom_cases: list[BenchmarkInputCase] | None = Field(default=None, max_length=100)


class BenchmarkReportRequest(BaseModel):
    """稟議・報告用 PoC 評価レポート出力リクエスト。

    クライアント送信の集計値は改ざん・Pack 変更との不整合を防ぐため受け入れず、
    サーバー側で発行した `evaluation_run_id` の確定スナップショット、または `custom_cases` の
    再計算結果のみを権威ソースとしてレポート生成する。
    """

    domain_id: str = Field(..., min_length=1, max_length=40)
    evaluation_run_id: str | None = Field(default=None, max_length=64)
    custom_cases: list[BenchmarkInputCase] | None = Field(default=None, max_length=100)
    customer_name: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=1000)
    format: Literal["pptx", "docx"] = Field(default="pptx")


class PackStudioDraftRequest(BaseModel):
    """規程テキストからカスタム Pack 下書きを生成するリクエスト。"""

    policy_text: str = Field(..., min_length=1, max_length=30_000)
    pack_name: str = Field(default="", max_length=80)
    audience: str = Field(default="", max_length=80)
    pack_id: str = Field(default="", max_length=40)
    base_domain_id: str | None = Field(default=None, max_length=40)
    enable_ai: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)
    sample_document: str = Field(default="", max_length=20_000)


class PackStudioPreviewRequest(BaseModel):
    """カスタム Pack 下書きのライブ当て試しリクエスト。"""

    draft: PackStudioDraft
    sample_document: str = Field(..., min_length=1, max_length=20_000)
    custom_regulations: str = Field(default="", max_length=10_000)


class PackStudioSaveRequest(BaseModel):
    """カスタム Pack 下書きの検証・所有者保存リクエスト（新規作成時は expected_version=None、更新時は取得済み版を指定）。"""

    draft: PackStudioDraft
    expected_version: str | None = Field(default=None, max_length=32)


def _resolve_identity(request: Request) -> RequestIdentity:
    """既存リクエスト認証・匿名セッション Cookie の仕組みで呼び出し元 identity を解決する。"""
    try:
        return extract_request_identity(request, enforce_owner_boundary=True)
    except RequestIdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None


def _resolve_owner(request: Request) -> str:
    return _resolve_identity(request)["user_id"]


def _build_content_disposition(stem: str, ext: str) -> str:
    """ヘッダーインジェクションを防ぎつつ日本語ファイル名にも対応した Content-Disposition を返す。"""
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "review-report"
    ascii_name = f"{safe_stem[:48]}.{ext}"
    utf8_name = urllib.parse.quote(f"{stem[:60]}.{ext}")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"


def _try_resolve_owner(request: Request) -> str:
    """公開一覧など認証任意のエンドポイントで所有者 ID を解決する（未認証時は空文字）。"""
    try:
        return extract_request_identity(request, enforce_owner_boundary=False)["user_id"]
    except RequestIdentityError:
        return ""


def _custom_pack_summary(pack: DomainPack) -> dict[str, object]:
    """所有者専用カスタム Pack の公開メタデータ（内蔵 Pack と ID が重なっても階層は常に custom）。"""
    return {**pack.public_summary(), "is_custom": True, "pack_tier": "custom"}


@router.get("/api/domains")
async def get_domains(request: Request) -> dict[str, object]:
    """利用可能な Domain Pack（内蔵＋所有者専用カスタム Pack）の公開メタデータ一覧と検証用モデル候補を返す。

    各 Pack の `pack_tier` は `primary`（重点パック）/ `template`（業種テンプレート）/ `custom`（利用者作成）。
    """
    packs = list_domain_packs()
    summaries: list[dict[str, object]] = [{**pack.public_summary(), "is_custom": False} for pack in packs]
    owner_id = _try_resolve_owner(request)
    if owner_id:
        try:
            custom_packs = await asyncio.to_thread(list_custom_packs_sync, owner_id)
            for cp in custom_packs:
                summaries.append(_custom_pack_summary(cp))
        except StorageUnavailableError:
            pass
    return {
        "domains": summaries,
        "default_domain_id": packs[0].id if packs else "real_estate",
        "review_models": get_workbench_review_models(),
    }


@router.get("/api/architecture/summary")
@limiter.limit("60/minute")
async def get_architecture_summary(request: Request) -> dict[str, object]:
    """アーキテクチャ表示用の非機密ランタイム情報だけを返す。

    接続有無は真偽値でのみ返し、エンドポイント URL・サブスクリプション/テナント ID・リソース名・シークレットは返さない。
    """
    settings = get_settings()
    binary_info = get_active_binary_storage_info()

    def _configured(*keys: str) -> bool:
        return any(str(settings.get(key, "") or "").strip() for key in keys)

    return {
        "environment": "production" if is_production_environment() else "development",
        "storage_backend": get_active_storage_backend(),
        "binary_storage_backend": binary_info["backend"],
        "max_binary_bytes": binary_info["max_binary_bytes"],
        "max_cosmos_binary_bytes": MAX_COSMOS_BINARY_BYTES,
        "foundry_configured": _configured("project_endpoint"),
        "search_configured": _configured("search_endpoint"),
        "fabric_configured": _configured("fabric_data_agent_url_v2", "fabric_data_agent_url", "fabric_sql_endpoint"),
        "speech_configured": _configured("speech_service_endpoint"),
        "logic_apps_configured": _configured("logic_app_callback_url", "manager_approval_trigger_url"),
        "require_authenticated_owner": parse_bool_setting(settings["require_authenticated_owner"]),
        "default_model": get_workbench_default_review_model(settings),
        "review_models": get_workbench_review_models(settings),
        "domain_count": len(list_domain_packs()),
        "web_iq_dpa_boundary": "outside_dpa_no_draft_sent",
    }


@router.get("/api/workbench/cases")
@limiter.limit("120/minute")
async def get_cases(request: Request) -> dict[str, object]:
    """現在の利用者が作成した審査案件の軽量サマリ一覧を返す。"""
    owner_id = _resolve_owner(request)
    try:
        summaries = await list_review_case_summaries(owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"cases": summaries}


@router.post("/api/workbench/cases", status_code=201)
@limiter.limit("60/minute")
async def create_case(payload: CreateCaseRequest, request: Request) -> dict[str, object]:
    """既存原稿テキストから新規審査案件を作成し、既定で即時審査を実行する。"""
    owner_id = _resolve_owner(request)
    if payload.review_model and payload.review_model.strip():
        try:
            resolve_model_deployment(payload.review_model.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        case = await create_review_case(
            owner_id=owner_id,
            domain_id=payload.domain_id,
            title=payload.title,
            document=payload.document,
            custom_regulations=payload.custom_regulations,
            source_filename=payload.source_filename,
        )
        if payload.auto_review:
            case = await run_review_for_case(
                case.case_id,
                owner_id,
                enable_llm_review=payload.enable_llm_review,
                enable_web_iq=payload.enable_web_iq,
                review_model=payload.review_model,
            )
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


async def _discard_created_case(case_id: str, owner_id: str, created_revision: int) -> None:
    """同じ要求で作成した下書き案件を後続処理の失敗時にベストエフォートで削除する（失敗しても元の例外を優先）。

    削除は作成直後の revision（`created_revision`）の下書きに限る。並行する要求が既に審査・更新した案件（別 revision）は
    この要求の下書きではないため削除せず、競合として記録するだけにする（他の要求の確定結果を巻き戻さない）。
    """
    try:
        await delete_review_case(case_id, owner_id, expected_revision=created_revision)
    except (RevisionConflictError, StorageUnavailableError) as exc:
        logger.warning("正本添付に失敗した下書き案件 %s の削除を見送りました（並行更新・保管ストア障害）: %s", case_id, exc)


@router.post("/api/workbench/cases/upload", status_code=201)
@limiter.limit("30/minute")
async def upload_case(
    request: Request,
    domain_id: str = Form(...),
    title: str = Form(default=""),
    custom_regulations: str = Form(default=""),
    auto_review: bool = Form(default=True),
    enable_llm_review: bool = Form(default=True),
    enable_web_iq: bool = Form(default=False),
    review_model: str = Form(default=""),
    file: UploadFile = File(...),
    regulation_file: UploadFile | None = File(default=None),
    master_file: UploadFile | None = File(default=None),
    selected_master_row_index: int | None = Form(default=None, ge=0, le=100_000),
) -> dict[str, object]:
    """Office (.docx/.pptx/.xlsx) / PDF / MD / TXT を取り込んで新規審査案件を作成する（正本 .xlsx / .csv を任意添付）。"""
    owner_id = _resolve_owner(request)
    if review_model and review_model.strip():
        try:
            resolve_model_deployment(review_model.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    file_ext = PurePath(file.filename or "").suffix.lower()
    upload_limit = get_max_office_upload_bytes() if file_ext in PRESERVABLE_OFFICE_EXTENSIONS else MAX_UPLOAD_BYTES
    raw_bytes = await _read_upload_bounded(file, max_bytes=upload_limit)
    try:
        extracted_doc, coverage = await extract_upload_with_coverage(file.filename or "document.txt", raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    master_bytes: bytes | None = None
    master_name = ""
    if master_file is not None and master_file.filename:
        master_bytes = await _read_upload_bounded(master_file, max_bytes=MAX_MASTER_UPLOAD_BYTES)
        master_name = master_file.filename
        try:
            # 案件を作る前に正本の保管可否（保管ストアの上限）と内容を検証し、不正な正本で中途半端な案件を残さない
            ensure_master_binary_storable(len(master_bytes))
            table = await asyncio.to_thread(parse_master_table, master_bytes, master_name)
            validate_selected_row_index(table, selected_master_row_index or None)
        except ItemTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"正本ファイルの読込に失敗: {exc}") from None

    combined_reg = (custom_regulations or "").strip()
    if regulation_file is not None and regulation_file.filename:
        reg_bytes = await _read_upload_bounded(regulation_file)
        try:
            extracted_reg = await extract_text_from_upload(
                regulation_file.filename,
                reg_bytes,
                max_chars=MAX_CUSTOM_REGULATION_CHARS,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"規程ファイルの読込に失敗: {exc}") from None
        combined_reg = f"{combined_reg}\n\n{extracted_reg}".strip() if combined_reg else extracted_reg

    try:
        case = await create_review_case(
            owner_id=owner_id,
            domain_id=domain_id,
            title=title or (file.filename or ""),
            document=extracted_doc,
            custom_regulations=combined_reg,
            source_filename=file.filename or "",
            source_binary=raw_bytes,
            coverage=coverage,
        )
        if master_bytes is not None:
            created = case
            try:
                case = await attach_case_master_data(
                    case_id=created.case_id,
                    owner_id=owner_id,
                    raw=master_bytes,
                    filename=master_name,
                    selected_master_row_index=selected_master_row_index,
                    expected_revision=created.revision,
                    rerun_review=auto_review,
                    enable_llm_review=enable_llm_review,
                    enable_web_iq=enable_web_iq,
                    review_model=review_model.strip() or None,
                )
            except (ValueError, RevisionConflictError, StorageUnavailableError):
                # 正本の添付に失敗した場合は、この要求で作成した下書き案件（作成直後の revision）だけを残さない（孤児の下書き防止）
                await _discard_created_case(created.case_id, owner_id, created.revision)
                raise
        elif auto_review:
            case = await run_review_for_case(
                case.case_id,
                owner_id,
                enable_llm_review=enable_llm_review,
                enable_web_iq=enable_web_iq,
                review_model=review_model.strip() or None,
            )
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.get("/api/workbench/cases/{case_id}")
@limiter.limit("120/minute")
async def get_case_detail(case_id: str, request: Request) -> dict[str, object]:
    """審査案件の詳細（原文・修正版・指摘一覧・差分）を返す。"""
    owner_id = _resolve_owner(request)
    try:
        case = await get_review_case(case_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if case is None:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    return {"case": case.public_dict()}


@router.delete("/api/workbench/cases/{case_id}")
@limiter.limit("30/minute")
async def delete_case_endpoint(case_id: str, request: Request) -> dict[str, object]:
    """審査案件と保管済み原本 Office バイナリを完全削除する（別所有者の案件は 404・回付中・並行更新は 409）。"""
    owner_id = _resolve_owner(request)
    try:
        case_deleted, binary_deleted = await delete_review_case(case_id, owner_id)
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not case_deleted:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    return {
        "deleted": True,
        "case_id": case_id,
        "binary_deleted": binary_deleted,
        "deleted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


@router.post("/api/workbench/cases/{case_id}/review")
@limiter.limit("30/minute")
async def run_case_review_endpoint(
    case_id: str,
    request: Request,
    payload: ExpectedRevisionRequest | None = None,
) -> dict[str, object]:
    """案件に対して二層審査を再実行する（`target_source="revised"` は修正版の非破壊再検査）。"""
    owner_id = _resolve_owner(request)
    try:
        case = await run_review_for_case(
            case_id,
            owner_id,
            expected_revision=payload.expected_revision if payload else None,
            enable_llm_review=payload.enable_llm_review if payload else True,
            enable_web_iq=payload.enable_web_iq if payload else False,
            review_model=payload.review_model if payload else None,
            target_source=payload.target_source if payload else "original",
            migrate_to_latest_pack=payload.migrate_to_latest_pack if payload else False,
            selected_master_row_index=payload.selected_master_row_index if payload else None,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.patch("/api/workbench/cases/{case_id}/findings/{finding_id}")
@limiter.limit("120/minute")
async def patch_finding_decision(
    case_id: str,
    finding_id: str,
    payload: UpdateFindingRequest,
    request: Request,
) -> dict[str, object]:
    """指摘 1 件の採用 / 却下 / 削除 / コメント / 修正テキストを更新する（domain_id 変更・競合リビジョンは 409）。"""
    owner_id = _resolve_owner(request)
    try:
        existing = await get_review_case(case_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if existing is None:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    if payload.domain_id and payload.domain_id.strip().lower() != existing.domain_id:
        raise HTTPException(
            status_code=409,
            detail="進行中の審査案件では Domain Pack を変更できません。新規案件として作成してください。",
        )

    try:
        case = await update_finding_decision(
            case_id=case_id,
            owner_id=owner_id,
            finding_id=finding_id,
            decision=payload.decision,
            custom_replacement=payload.custom_replacement,
            delete_match=payload.delete_match,
            reviewer_comment=payload.reviewer_comment,
            expected_revision=payload.expected_revision,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except LookupError:
        raise HTTPException(status_code=404, detail="指定された指摘IDが見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.post("/api/workbench/cases/{case_id}/findings/bulk-decision")
@limiter.limit("60/minute")
async def bulk_decision_endpoint(
    case_id: str,
    payload: BulkDecisionRequest,
    request: Request,
) -> dict[str, object]:
    """複数の指摘（根拠確認不要かつ置換案あり）を 1 リビジョンで原子的に一括採否更新する。"""
    owner_id = _resolve_owner(request)
    try:
        case = await bulk_update_finding_decisions(
            case_id=case_id,
            owner_id=owner_id,
            finding_ids=payload.finding_ids,
            decision=payload.decision,
            reviewer_comment=payload.reviewer_comment,
            expected_revision=payload.expected_revision,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.post("/api/workbench/cases/{case_id}/apply")
@limiter.limit("60/minute")
async def apply_case_endpoint(
    case_id: str,
    request: Request,
    payload: ExpectedRevisionRequest | None = None,
) -> dict[str, object]:
    """採用された指摘だけを原文へ局所反映し、ユニファイド差分と監査サマリを返す。"""
    owner_id = _resolve_owner(request)
    try:
        case = await apply_case_findings(
            case_id,
            owner_id,
            expected_revision=payload.expected_revision if payload else None,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.post("/api/workbench/cases/{case_id}/approve")
@limiter.limit("30/minute")
async def approve_case_endpoint(
    case_id: str,
    payload: ApproveCaseRequest,
    request: Request,
) -> dict[str, object]:
    """本人確認情報＋整合性ハッシュチェーン付きで案件を厳格条件のもと承認する（単独承認・例外/デモ用）。

    `WORKBENCH_REQUIRE_DUAL_APPROVAL=true` の場合、Entra ID 案件の単独承認は 403（`DUAL_APPROVAL_REQUIRED`）で拒否し、
    承認者リンク（2 人承認回付）の利用を求める。承認者へ回付中の案件は職務分掌の判定より先に 409
    （`CASE_LOCKED_PENDING_REVIEW`）を返す。Entra ID 利用者の単独承認は `self_exception` として監査記録へ明示する。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    delegated = identity["auth_mode"] == "delegated"
    if delegated and dual_approval_required():
        try:
            existing = await get_review_case(case_id, owner_id)
        except StorageUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        if existing is None:
            raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
        if existing.status == "pending_review":
            return _locked_response(CaseLockedError())
        return _coded_json(
            403,
            "DUAL_APPROVAL_REQUIRED",
            "DUAL_APPROVAL_REQUIRED: この環境では作成者本人による単独承認は無効です。「承認者へ回付」から別の承認者に決裁を依頼してください。",
        )
    auth_mode: Literal["self_exception", "local_demo"] = "self_exception" if delegated else "local_demo"
    if delegated:
        approver_name = identity["upn"] or f"EntraID:{identity['oid'] or owner_id}"
    else:
        approver_name = payload.approver_name.strip() or "ローカル承認者 (demo)"

    try:
        case = await approve_review_case(
            case_id=case_id,
            owner_id=owner_id,
            approver_id=identity["oid"] or owner_id,
            approver_name=approver_name,
            approver_auth_mode=auth_mode,
            approval_comment=payload.approval_comment,
            acknowledge_open_high=payload.acknowledge_open_high,
            acknowledge_office_exceptions=payload.acknowledge_office_exceptions,
            expected_revision=payload.expected_revision,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.get("/api/workbench/cases/{case_id}/verify")
@limiter.limit("120/minute")
async def verify_case_endpoint(case_id: str, request: Request) -> dict[str, object]:
    """案件の承認ハッシュチェーンの整合性を検証する。"""
    owner_id = _resolve_owner(request)
    try:
        case = await get_review_case(case_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if case is None:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    valid, message = verify_approval_chain(case)
    return {
        "case_id": case.case_id,
        "revision": case.revision,
        "valid": valid,
        "message": message,
        "approval_count": len(case.approval_history),
    }


# ---------------------------------------------------------------------------
# 構造化正本の添付・差し替え
# ---------------------------------------------------------------------------


@router.post("/api/workbench/cases/{case_id}/master-data")
@limiter.limit("30/minute")
async def attach_master_data_endpoint(
    case_id: str,
    request: Request,
    master_file: UploadFile | None = File(default=None),
    file: UploadFile | None = File(default=None),
    selected_master_row_index: int | None = Form(default=None, ge=0, le=100_000),
    expected_revision: int | None = Form(default=None, ge=1),
    enable_llm_review: bool = Form(default=True),
    enable_web_iq: bool = Form(default=False),
    review_model: str | None = Form(default=None),
) -> dict[str, object]:
    """既存案件へ正本（物件台帳・価格表・商品マスター .xlsx / .csv）を添付・差し替えし、二層審査を再実行する。

    `enable_llm_review`（既定 ON）と `review_model`（サーバー側 allowlist で検証）は再審査の AI 文脈審査へ渡す。
    """
    owner_id = _resolve_owner(request)
    upload = master_file if master_file is not None and master_file.filename else file
    if upload is None or not upload.filename:
        raise HTTPException(status_code=400, detail="正本ファイル（.xlsx / .csv）を指定してください。")
    model = (review_model or "").strip() or None
    if model:
        try:
            resolve_model_deployment(model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    raw = await _read_upload_bounded(upload, max_bytes=MAX_MASTER_UPLOAD_BYTES)
    try:
        case = await attach_case_master_data(
            case_id=case_id,
            owner_id=owner_id,
            raw=raw,
            filename=upload.filename,
            selected_master_row_index=selected_master_row_index,
            expected_revision=expected_revision,
            enable_llm_review=enable_llm_review,
            enable_web_iq=enable_web_iq,
            review_model=model,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


# ---------------------------------------------------------------------------
# 2 人承認回付（作成者 → 承認者）・2 稿目再提出・提出版の同一性検証
# ---------------------------------------------------------------------------


def _request_base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.post("/api/workbench/cases/{case_id}/request-approval")
@limiter.limit("20/minute")
async def request_approval_endpoint(
    case_id: str,
    request: Request,
    payload: RequestApprovalRequest | None = None,
) -> Response:
    """承認前提条件を検証して承認者リンク（1 回だけ表示）を発行し、案件を回付中（変更ロック）へ遷移させる。"""
    identity = _resolve_identity(request)
    body = payload or RequestApprovalRequest()
    try:
        result = await request_case_approval(
            case_id=case_id,
            owner_id=identity["user_id"],
            identity=identity,
            base_url=_request_base_url(request),
            requester_name=body.requester_name,
            reviewer_email=body.reviewer_email,
            request_comment=body.request_comment,
            acknowledge_open_high=body.acknowledge_open_high,
            acknowledge_office_exceptions=body.acknowledge_office_exceptions,
            expected_revision=body.expected_revision,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return JSONResponse(
        content={
            "case": result.case.public_dict(),
            "review_portal_url": result.review_portal_url,
            "delivery_mode": result.delivery_mode,
            "expires_at": result.expires_at,
        },
        headers=_NO_STORE_HEADERS,
    )


@router.post("/api/workbench/cases/{case_id}/withdraw-approval")
@limiter.limit("30/minute")
async def withdraw_approval_endpoint(
    case_id: str,
    request: Request,
    payload: WithdrawApprovalRequest | None = None,
) -> dict[str, object]:
    """承認者への回付を取り下げ、承認者リンクを即時失効させて編集を再開できるようにする。"""
    owner_id = _resolve_owner(request)
    try:
        case = await withdraw_case_approval(
            case_id=case_id,
            owner_id=owner_id,
            expected_revision=payload.expected_revision if payload else None,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


def _reviewer_identity(request: Request) -> RequestIdentity:
    """承認者ポータルの呼び出し元（未認証でも匿名 identity を返し、Entra 必須かは案件ごとに判定する）。"""
    return extract_request_identity(request, enforce_owner_boundary=False)


@router.get("/api/workbench/cases/{case_id}/review-portal")
@limiter.limit("60/minute")
async def review_portal_endpoint(case_id: str, request: Request) -> Response:
    """承認者リンク（`X-Reviewer-Token` ヘッダー必須）で回付中の案件を閲覧する（Entra 案件は同一テナントの認証必須）。"""
    try:
        access = await resolve_review_portal_access(
            case_id, request.headers.get("x-reviewer-token", ""), _reviewer_identity(request)
        )
    except WorkbenchCodedError as exc:
        return _coded_error_response(exc)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return JSONResponse(content=review_portal_payload(access), headers=_NO_STORE_HEADERS)


@router.post("/api/workbench/cases/{case_id}/review-portal/decision")
@limiter.limit("30/minute")
async def review_portal_decision_endpoint(
    case_id: str,
    payload: ReviewPortalDecisionRequest,
    request: Request,
) -> Response:
    """承認者リンクから承認・差し戻しを決裁する（作成者本人は 403・承認者自身の例外確認と理由コメントを強制）。"""
    try:
        case = await decide_case_from_review_portal(
            case_id=case_id,
            token=request.headers.get("x-reviewer-token", ""),
            identity=_reviewer_identity(request),
            decision=payload.decision,
            comment=payload.comment,
            reviewer_name=payload.reviewer_name,
            acknowledge_open_high=payload.acknowledge_open_high,
            acknowledge_office_exceptions=payload.acknowledge_office_exceptions,
            expected_revision=payload.expected_revision,
        )
    except WorkbenchCodedError as exc:
        return _coded_error_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    latest_decision = case.review_decisions[-1].model_dump() if case.review_decisions else None
    return JSONResponse(content={"case": case.public_dict(), "decision": latest_decision}, headers=_NO_STORE_HEADERS)


@router.post("/api/workbench/cases/{case_id}/upload-revision")
@limiter.limit("20/minute")
async def upload_revision_endpoint(
    case_id: str,
    request: Request,
    file: UploadFile = File(...),
    expected_revision: int | None = Form(default=None, ge=1),
    enable_llm_review: bool = Form(default=True),
    enable_web_iq: bool = Form(default=False),
    review_model: str | None = Form(default=None),
) -> dict[str, object]:
    """差し戻し・審査後の案件へ 2 稿目（変更履歴をすべて承諾した Word 等）を取り込み、差分記録と二層審査を再実行する。

    `enable_llm_review`（既定 ON）と `review_model`（サーバー側 allowlist で検証）は再審査の AI 文脈審査へ渡す。
    """
    owner_id = _resolve_owner(request)
    model = (review_model or "").strip() or None
    if model:
        try:
            resolve_model_deployment(model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    file_ext = PurePath(file.filename or "").suffix.lower()
    upload_limit = get_max_office_upload_bytes() if file_ext in PRESERVABLE_OFFICE_EXTENSIONS else MAX_UPLOAD_BYTES
    raw = await _read_upload_bounded(file, max_bytes=upload_limit)
    try:
        case = await upload_case_revision(
            case_id=case_id,
            owner_id=owner_id,
            filename=file.filename or "",
            raw=raw,
            expected_revision=expected_revision,
            enable_llm_review=enable_llm_review,
            enable_web_iq=enable_web_iq,
            review_model=model,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
    except WorkbenchCodedError as exc:
        return _coded_error_response(exc)
    except CaseLockedError as exc:
        return _locked_response(exc)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ItemTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"case": case.public_dict()}


@router.post("/api/workbench/cases/{case_id}/verify-artifact")
@limiter.limit("60/minute")
async def verify_artifact_endpoint(case_id: str, request: Request, file: UploadFile = File(...)) -> dict[str, object]:
    """提出直前のファイルが承認時に不変保存した承認版と同一か（SHA-256）を照合する。"""
    owner_id = _resolve_owner(request)
    raw = await _read_upload_bounded(file, max_bytes=max(get_max_office_upload_bytes(), MAX_UPLOAD_BYTES))
    try:
        case = await get_review_case(case_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if case is None:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    return verify_case_artifact(case, raw)


async def _resolve_pack_for_request(domain_id: str, owner_id: str) -> DomainPack:
    """内蔵または所有者所有のカスタム Domain Pack を解決し、存在しなければ 400 を送出する。"""
    try:
        pack = await asyncio.to_thread(resolve_pack_for_owner_sync, domain_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if pack is None:
        raise HTTPException(status_code=400, detail=f"未登録の Domain Pack です: {domain_id}")
    return pack


@router.post("/api/workbench/benchmark")
@limiter.limit("20/minute")
async def run_benchmark_endpoint(payload: BenchmarkRequest, request: Request) -> dict[str, object]:
    """過去審査案件（ゴールデンまたはカスタム）に対する再現率・適合率・誤指摘率を計測する。"""
    owner_id = _resolve_owner(request)
    pack = await _resolve_pack_for_request(payload.domain_id, owner_id)
    pack_override = None if get_domain_pack(payload.domain_id) is not None else pack
    try:
        report = await asyncio.to_thread(
            run_benchmark_for_domain,
            payload.domain_id,
            payload.custom_cases,
            pack_override=pack_override,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    register_benchmark_run(owner_id, report, report.total_cases, pack=pack)
    return {"report": report.model_dump()}


@router.get("/api/workbench/benchmark/template")
@limiter.limit("60/minute")
async def download_benchmark_template_endpoint(
    request: Request,
    domain_id: str = Query(..., min_length=1, max_length=40),
) -> Response:
    """顧客の過去審査案件を一括入力するための PoC 評価 Excel テンプレートを返す。"""
    owner_id = _resolve_owner(request)
    pack = await _resolve_pack_for_request(domain_id, owner_id)
    xlsx_bytes = await asyncio.to_thread(generate_benchmark_template_xlsx, pack)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _build_content_disposition(f"poc-benchmark-template-{pack.id}", "xlsx")},
    )


@router.post("/api/workbench/benchmark/import")
@limiter.limit("20/minute")
async def import_benchmark_xlsx_endpoint(
    request: Request,
    domain_id: str = Form(..., min_length=1, max_length=40),
    file: UploadFile = File(...),
) -> dict[str, object]:
    """Excel (.xlsx) の顧客過去案件一覧を取り込み、即時ベンチマーク結果を返す。"""
    owner_id = _resolve_owner(request)
    pack = await _resolve_pack_for_request(domain_id, owner_id)
    pack_override = None if get_domain_pack(domain_id) is not None else pack
    raw_bytes = await _read_upload_bounded(file)
    try:
        cases = await asyncio.to_thread(parse_benchmark_cases_xlsx, raw_bytes)
        report = await asyncio.to_thread(
            run_benchmark_for_domain,
            domain_id,
            cases,
            pack_override=pack_override,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    register_benchmark_run(owner_id, report, len(cases), pack=pack)
    return {
        "imported_count": len(cases),
        "cases": [c.model_dump() for c in cases],
        "report": report.model_dump(),
    }


@router.post("/api/workbench/benchmark/report")
@limiter.limit("20/minute")
async def export_benchmark_report_endpoint(payload: BenchmarkReportRequest, request: Request) -> Response:
    """PoC 評価結果から稟議・経営報告用の PowerPoint (.pptx) または Word (.docx) レポートを生成する。"""
    owner_id = _resolve_owner(request)
    run_id = (payload.evaluation_run_id or "").strip()
    if run_id:
        # 評価後にカスタム Pack が削除・改版されても、有効なスナップショットは評価時点の Pack で出力できる
        stored = get_benchmark_run_with_pack(owner_id, run_id)
        if stored is None:
            raise HTTPException(
                status_code=404,
                detail="指定された評価実行（evaluation_run_id）が見つからないか期限切れです。評価を再実行してから出力してください。",
            )
        report, snapshot_pack = stored
        if report.domain_id != payload.domain_id:
            raise HTTPException(
                status_code=400,
                detail="評価実行の Domain Pack と指定された domain_id が一致しません。",
            )
        pack_for_report = snapshot_pack
        if pack_for_report is None:
            live_pack = await asyncio.to_thread(resolve_pack_for_owner_sync, payload.domain_id, owner_id)
            if live_pack is not None and live_pack.version == report.pack_version:
                pack_for_report = live_pack
        stem = f"poc-report-{report.domain_id}"
    else:
        pack = await _resolve_pack_for_request(payload.domain_id, owner_id)
        pack_override = None if get_domain_pack(payload.domain_id) is not None else pack
        try:
            report = await asyncio.to_thread(
                run_benchmark_for_domain,
                payload.domain_id,
                payload.custom_cases,
                pack_override=pack_override,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        register_benchmark_run(owner_id, report, report.total_cases, pack=pack)
        pack_for_report = pack
        stem = f"poc-report-{pack.id}"
    if payload.format == "docx":
        docx_bytes = await asyncio.to_thread(
            export_poc_report_docx,
            report,
            customer_name=payload.customer_name,
            notes=payload.notes,
            pack=pack_for_report,
        )
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": _build_content_disposition(stem, "docx")},
        )

    pptx_bytes = await asyncio.to_thread(
        export_poc_report_pptx,
        report,
        customer_name=payload.customer_name,
        notes=payload.notes,
        pack=pack_for_report,
    )
    return Response(
        content=pptx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": _build_content_disposition(stem, "pptx")},
    )


# ---------------------------------------------------------------------------
# Rule Pack Studio（規程 PDF/テキスト → カスタム Pack 生成・ライブ検証・所有者保存）
# ---------------------------------------------------------------------------


@router.post("/api/workbench/pack-studio/draft")
@limiter.limit("30/minute")
async def create_pack_studio_draft_endpoint(payload: PackStudioDraftRequest, request: Request) -> dict[str, object]:
    """規程テキストから編集可能なカスタム Domain Pack 下書きを生成する。"""
    _resolve_owner(request)
    try:
        draft = await generate_pack_draft(
            policy_text=payload.policy_text,
            pack_name=payload.pack_name,
            audience=payload.audience,
            pack_id=payload.pack_id,
            base_domain_id=payload.base_domain_id,
            enable_ai=payload.enable_ai,
            review_model=payload.review_model,
            sample_document=payload.sample_document,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"draft": draft.model_dump()}


@router.post("/api/workbench/pack-studio/draft-upload")
@limiter.limit("20/minute")
async def upload_pack_studio_draft_endpoint(
    request: Request,
    file: UploadFile = File(...),
    pack_name: str = Form(default=""),
    audience: str = Form(default=""),
    pack_id: str = Form(default=""),
    base_domain_id: str = Form(default=""),
    enable_ai: bool = Form(default=False),
    review_model: str = Form(default=""),
    sample_document: str = Form(default=""),
) -> dict[str, object]:
    """規程 PDF / Word / Excel / テキストをアップロードしてカスタム Pack 下書きを生成する。"""
    _resolve_owner(request)
    raw_bytes = await _read_upload_bounded(file)
    try:
        policy_text, _ = await extract_upload_with_coverage(
            file.filename or "policy.txt",
            raw_bytes,
            max_chars=MAX_CUSTOM_REGULATION_CHARS,
        )
        draft = await generate_pack_draft(
            policy_text=policy_text,
            pack_name=pack_name or PurePath(file.filename or "custom-pack").stem,
            audience=audience,
            pack_id=pack_id,
            base_domain_id=base_domain_id.strip() or None,
            enable_ai=enable_ai,
            review_model=review_model.strip() or None,
            sample_document=sample_document,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"draft": draft.model_dump(), "extracted_chars": len(policy_text)}


@router.post("/api/workbench/pack-studio/preview")
@limiter.limit("60/minute")
async def preview_pack_studio_draft_endpoint(payload: PackStudioPreviewRequest, request: Request) -> dict[str, object]:
    """保存前のカスタム Pack 下書きをサンプル原稿へリアルタイム適用してテストする。"""
    _resolve_owner(request)
    try:
        pack = draft_to_domain_pack(payload.draft)
        preview = await asyncio.to_thread(
            preview_pack_draft,
            pack,
            payload.sample_document,
            payload.custom_regulations,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"preview": preview.model_dump()}


@router.get("/api/workbench/pack-studio/packs")
@limiter.limit("120/minute")
async def list_custom_packs_endpoint(request: Request) -> dict[str, object]:
    """現在の利用者が作成したカスタム Domain Pack 一覧（編集用ドラフト付き）を返す。"""
    owner_id = _resolve_owner(request)
    try:
        packs = await asyncio.to_thread(list_custom_packs_sync, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {
        "packs": [
            {
                "summary": _custom_pack_summary(pack),
                "draft": pack_to_draft(pack).model_dump(),
            }
            for pack in packs
        ]
    }


@router.post("/api/workbench/pack-studio/packs", status_code=201)
@limiter.limit("30/minute")
async def save_custom_pack_endpoint(payload: PackStudioSaveRequest, request: Request) -> dict[str, object]:
    """検証済みカスタム Domain Pack を所有者分離ストアへ原子的に公開保存する（更新は expected_version 必須）。"""
    owner_id = _resolve_owner(request)
    try:
        existing = await asyncio.to_thread(get_custom_pack_sync, owner_id, payload.draft.id)
        pack = finalize_custom_pack(
            payload.draft,
            existing_pack=existing,
            expected_version=payload.expected_version,
        )
        saved = await asyncio.to_thread(
            save_custom_pack_sync,
            owner_id,
            pack,
            expected_version=payload.expected_version,
        )
    except PackVersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {
        "pack": _custom_pack_summary(saved),
        "draft": pack_to_draft(saved).model_dump(),
    }


@router.get("/api/workbench/pack-studio/packs/{pack_id}/export")
@limiter.limit("60/minute")
async def export_custom_pack_json_endpoint(pack_id: str, request: Request) -> Response:
    """所有するカスタム Pack を DOMAIN_PACKS_PATH overlay 互換 JSON としてダウンロードする。"""
    owner_id = _resolve_owner(request)
    try:
        pack = await asyncio.to_thread(get_custom_pack_sync, owner_id, pack_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if pack is None:
        raise HTTPException(status_code=404, detail="指定されたカスタム Pack が見つかりません。")
    json_bytes = export_pack_json(pack)
    return Response(
        content=json_bytes,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": _build_content_disposition(pack.id, "json")},
    )


@router.delete("/api/workbench/pack-studio/packs/{pack_id}")
@limiter.limit("30/minute")
async def delete_custom_pack_endpoint(pack_id: str, request: Request) -> dict[str, object]:
    """所有するカスタム Domain Pack を完全削除する。"""
    owner_id = _resolve_owner(request)
    try:
        deleted = await asyncio.to_thread(delete_custom_pack_sync, owner_id, pack_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="指定されたカスタム Pack が見つかりません。")
    return {"deleted": True, "pack_id": pack_id}


_REVISION_HEADER = "X-Workbench-Case-Revision"
_TEXT_ARTIFACT_MEDIA_TYPES = {".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


def _artifact_media_type(ext: str) -> str:
    normalized = ext if ext.startswith(".") else f".{ext}"
    return OFFICE_MEDIA_TYPES.get(normalized) or _TEXT_ARTIFACT_MEDIA_TYPES.get(normalized, "application/octet-stream")


def _export_headers(case_revision: int, filename_disposition: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """エクスポート応答ヘッダー（出力した案件リビジョンを常に明示し、ブラウザから読めるよう公開する）。"""
    headers = {"Content-Disposition": filename_disposition, _REVISION_HEADER: str(case_revision), **(extra or {})}
    headers["Access-Control-Expose-Headers"] = ", ".join(
        name for name in headers if name != "Access-Control-Expose-Headers"
    )
    return headers


def _office_count_headers(patched: int, conflicted: int, skipped_formula: int, unmapped: int, appended_notes: int) -> dict[str, str]:
    """原本 Office への反映件数ヘッダー（`X-Workbench-Office-*-Count` と従来名 `X-Workbench-*-Count` の両方）。"""
    counts = {"Patched": patched, "Conflicted": conflicted, "Skipped-Formula": skipped_formula, "Unmapped": unmapped}
    headers: dict[str, str] = {}
    for name, value in counts.items():
        headers[f"X-Workbench-Office-{name}-Count"] = str(value)
        headers[f"X-Workbench-{name}-Count"] = str(value)
    headers["X-Workbench-Appended-Notes"] = str(appended_notes)
    return headers


def _office_audit_headers(audit: OfficePatchAuditSummary | None) -> dict[str, str]:
    """承認時に確定した原本 Office 反映検証（office_patch_audit）の件数ヘッダー（未検証の場合は付与しない）。"""
    if audit is None:
        return {}
    return _office_count_headers(
        len(audit.patched_finding_ids),
        len(audit.conflicted_finding_ids),
        len(audit.skipped_formula_finding_ids),
        len(audit.unmapped_finding_ids),
        audit.appended_notes,
    )


@router.get("/api/workbench/cases/{case_id}/export")
@limiter.limit("60/minute")
async def export_case_endpoint(
    case_id: str,
    request: Request,
    format: Literal["xlsx", "docx", "pptx", "md", "original", "docx_redline"] = Query(default="xlsx"),
    expected_revision: int | None = Query(default=None, ge=1),
) -> Response:
    """指摘対応表 Excel / 審査記録 Word / 報告 PPTX / Markdown / 原本書式維持 Office / Word 変更履歴を出力する。

    `expected_revision` を指定した場合、画面表示中のリビジョンと最新の案件リビジョンが一致しなければ
    409 を返し、利用者が見ていない状態の成果物を出力しない。
    """
    owner_id = _resolve_owner(request)
    try:
        case = await get_review_case(case_id, owner_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if case is None:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。")
    if expected_revision is not None and case.revision != expected_revision:
        raise HTTPException(
            status_code=409,
            detail="表示中のリビジョンと最新の案件リビジョンが一致しません。最新状態を読み込んで再出力してください。",
        )

    pack, _ = await asyncio.to_thread(resolve_case_pack_sync, case, owner_id)
    stem = f"review-{case.domain_id}-{case.case_id}"
    base_source = re.split(r"[\\/]", case.source_filename or "")[-1]
    orig_stem = PurePath(base_source).stem if base_source else stem

    if format == "original":
        # 承認済み案件は承認確定時に不変保存した提出用成果物をそのまま返す（再生成しないため SHA-256 照合が決定的に一致する）
        try:
            artifact = await load_or_restore_approved_artifact(case, owner_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=f"承認版の整合性検証に失敗しました: {exc}") from None
        except StorageUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        if artifact is not None:
            artifact_payload, artifact_raw_ext = artifact
            artifact_ext = artifact_raw_ext.lstrip(".") or "bin"
            artifact_stem = PurePath(case.approved_artifact_filename).stem or f"approved-{orig_stem}"
            office_headers = (
                _office_audit_headers(case.office_patch_audit)
                if case.has_preserved_source_binary and f".{artifact_ext}" in PRESERVABLE_OFFICE_EXTENSIONS
                else {}
            )
            return Response(
                content=artifact_payload,
                media_type=_artifact_media_type(artifact_raw_ext),
                headers=_export_headers(
                    case.revision,
                    _build_content_disposition(artifact_stem, artifact_ext),
                    {
                        "X-Workbench-Artifact-Source": "approved_immutable",
                        "X-Workbench-Approved-Artifact": "true",
                        "X-Workbench-Artifact-Sha256": case.approved_artifact_sha256,
                        "X-Workbench-Approved-Artifact-Sha256": case.approved_artifact_sha256,
                        "X-Workbench-Preserved-Format": artifact_ext,
                        **office_headers,
                    },
                ),
            )
        try:
            patch_res = await export_case_original_office(case, owner_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except StorageUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        ext_clean = patch_res.ext.lstrip(".")
        return Response(
            content=patch_res.patched_bytes,
            media_type=patch_res.media_type,
            headers=_export_headers(
                case.revision,
                _build_content_disposition(f"patched-{orig_stem}", ext_clean),
                {
                    **_office_count_headers(
                        len(patch_res.patched_finding_ids),
                        len(patch_res.conflicted_finding_ids),
                        len(patch_res.skipped_formula_finding_ids),
                        len(patch_res.unmapped_finding_ids),
                        patch_res.appended_notes,
                    ),
                    "X-Workbench-Preserved-Format": ext_clean,
                },
            ),
        )

    if format == "docx_redline":
        try:
            redline = await export_case_docx_redline(case, owner_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except StorageUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        return Response(
            content=redline.patched_bytes,
            media_type=redline.media_type,
            headers=_export_headers(
                case.revision,
                _build_content_disposition(f"redline-{orig_stem}", "docx"),
                {
                    "X-Workbench-Patched-Count": str(len(redline.patched_finding_ids)),
                    "X-Workbench-Conflicted-Count": str(len(redline.conflicted_finding_ids)),
                    "X-Workbench-Unmapped-Count": str(len(redline.unmapped_finding_ids)),
                    "X-Workbench-Redline-Mode": redline_mode_for_case(case),
                },
            ),
        )

    if format == "xlsx":
        payload_bytes = await asyncio.to_thread(export_case_xlsx, case, pack)
        return Response(
            content=payload_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=_export_headers(case.revision, _build_content_disposition(stem, "xlsx")),
        )
    if format == "docx":
        payload_bytes = await asyncio.to_thread(export_case_docx, case, pack)
        return Response(
            content=payload_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers=_export_headers(case.revision, _build_content_disposition(stem, "docx")),
        )
    if format == "pptx":
        payload_bytes = await asyncio.to_thread(export_case_pptx, case, pack)
        return Response(
            content=payload_bytes,
            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            headers=_export_headers(case.revision, _build_content_disposition(stem, "pptx")),
        )

    md_text = export_case_markdown(case, pack)
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers=_export_headers(case.revision, _build_content_disposition(stem, "md")),
    )
