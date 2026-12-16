"""根拠付き審査・差分修正ワークベンチ API ルーター。

- GET  /api/domains                                    : 公開 Domain Pack 一覧
- GET  /api/architecture/summary                       : アーキテクチャ表示用の非機密ランタイム情報
- GET  /api/workbench/cases                            : 所有者の審査案件一覧
- POST /api/workbench/cases                            : テキストから新規案件作成（domain_id 固定）
- POST /api/workbench/cases/upload                     : Office (.docx/.pptx/.xlsx) / PDF / MD / TXT アップロード作成
- GET  /api/workbench/cases/{case_id}                  : 案件詳細取得
- DELETE /api/workbench/cases/{case_id}                : 案件と保管済み原本の完全削除
- POST /api/workbench/cases/{case_id}/review           : 判定前グラウンディング + 審査実行（修正版の非破壊再検査を含む）
- PATCH /api/workbench/cases/{case_id}/findings/{fid}  : 指摘単位の採用/却下/コメント更新
- POST /api/workbench/cases/{case_id}/apply            : 採用分のみの局所差分パッチ適用
- GET  /api/workbench/cases/{case_id}/export           : Office (.xlsx / .docx / Word 変更履歴) / Markdown エクスポート
"""

from __future__ import annotations

import asyncio
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from src.api.chat import limiter
from src.config import get_settings, is_production_environment
from src.domain_packs import get_domain_pack, list_domain_packs
from src.model_deployments import (
    get_workbench_default_review_model,
    get_workbench_review_models,
    parse_bool_setting,
    resolve_model_deployment,
)
from src.request_identity import RequestIdentity, RequestIdentityError, extract_request_identity
from src.workbench import (
    MAX_CUSTOM_REGULATION_CHARS,
    MAX_UPLOAD_BYTES,
    FindingDecision,
    ItemTooLargeError,
    RevisionConflictError,
    StorageUnavailableError,
    apply_case_findings,
    approve_review_case,
    bulk_update_finding_decisions,
    create_review_case,
    delete_review_case,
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
    run_review_for_case,
    update_finding_decision,
    verify_approval_chain,
)
from src.workbench_benchmark import BenchmarkInputCase, run_benchmark_for_domain
from src.workbench_binary_store import MAX_COSMOS_BINARY_BYTES
from src.workbench_store import get_active_storage_backend

router = APIRouter(tags=["workbench"])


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
    enable_llm_review: bool = Field(default=False)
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
    """楽観ロック用オプションリクエスト。

    `target_source="revised"` は審査エンドポイントで局所反映済み修正版の非破壊再検査を行う（適用エンドポイントでは無視）。
    """

    expected_revision: int | None = Field(default=None, ge=1)
    enable_llm_review: bool = Field(default=False)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)
    target_source: Literal["original", "revised"] = Field(default="original")


class ApproveCaseRequest(BaseModel):
    """本人確認付き承認リクエスト（閲覧済みリビジョンの明示が必須）。"""

    approver_name: str = Field(default="", max_length=120)
    approval_comment: str = Field(default="", max_length=500)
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


@router.get("/api/domains")
async def get_domains() -> dict[str, object]:
    """利用可能な Domain Pack の公開メタデータ一覧と検証用モデル候補を返す。"""
    packs = list_domain_packs()
    return {
        "domains": [pack.public_summary() for pack in packs],
        "default_domain_id": packs[0].id if packs else "proposal_review",
        "review_models": get_workbench_review_models(),
    }


@router.get("/api/architecture/summary")
@limiter.limit("60/minute")
async def get_architecture_summary(request: Request) -> dict[str, object]:
    """アーキテクチャ表示用の非機密ランタイム情報だけを返す。

    接続有無は真偽値でのみ返し、エンドポイント URL・サブスクリプション/テナント ID・リソース名・シークレットは返さない。
    """
    settings = get_settings()

    def _configured(*keys: str) -> bool:
        return any(str(settings.get(key, "") or "").strip() for key in keys)

    return {
        "environment": "production" if is_production_environment() else "development",
        "storage_backend": get_active_storage_backend(),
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


@router.post("/api/workbench/cases/upload", status_code=201)
@limiter.limit("30/minute")
async def upload_case(
    request: Request,
    domain_id: str = Form(...),
    title: str = Form(default=""),
    custom_regulations: str = Form(default=""),
    auto_review: bool = Form(default=True),
    enable_llm_review: bool = Form(default=False),
    enable_web_iq: bool = Form(default=False),
    review_model: str = Form(default=""),
    file: UploadFile = File(...),
    regulation_file: UploadFile | None = File(default=None),
) -> dict[str, object]:
    """Office (.docx/.pptx/.xlsx) / PDF / MD / TXT を取り込んで新規審査案件を作成する。"""
    owner_id = _resolve_owner(request)
    if review_model and review_model.strip():
        try:
            resolve_model_deployment(review_model.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    raw_bytes = await _read_upload_bounded(file)
    try:
        extracted_doc, coverage = await extract_upload_with_coverage(file.filename or "document.txt", raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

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
        if auto_review:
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
    """審査案件と保管済み原本 Office バイナリを完全削除する（別所有者の案件は 404）。"""
    owner_id = _resolve_owner(request)
    try:
        case_deleted, binary_deleted = await delete_review_case(case_id, owner_id)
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
    """案件に対して判定前グラウンディングと審査を再実行する（`target_source="revised"` は修正版の非破壊再検査）。"""
    owner_id = _resolve_owner(request)
    try:
        case = await run_review_for_case(
            case_id,
            owner_id,
            expected_revision=payload.expected_revision if payload else None,
            enable_llm_review=payload.enable_llm_review if payload else False,
            enable_web_iq=payload.enable_web_iq if payload else False,
            review_model=payload.review_model if payload else None,
            target_source=payload.target_source if payload else "original",
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="指定された審査案件が見つかりません。") from None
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
    """本人確認情報＋整合性ハッシュチェーン付きで案件を厳格条件のもと承認する。"""
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    auth_mode: Literal["delegated", "local_demo"] = (
        "delegated" if identity["auth_mode"] == "delegated" else "local_demo"
    )
    if auth_mode == "delegated":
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


@router.post("/api/workbench/benchmark")
@limiter.limit("20/minute")
async def run_benchmark_endpoint(payload: BenchmarkRequest, request: Request) -> dict[str, object]:
    """過去審査案件（ゴールデンまたはカスタム）に対する再現率・適合率・誤指摘率を計測する。"""
    _resolve_owner(request)
    try:
        report = await asyncio.to_thread(
            run_benchmark_for_domain,
            payload.domain_id,
            payload.custom_cases,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"report": report.model_dump()}


_REVISION_HEADER = "X-Workbench-Case-Revision"


def _export_headers(case_revision: int, filename_disposition: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """エクスポート応答ヘッダー（出力した案件リビジョンを常に明示し、ブラウザから読めるよう公開する）。"""
    headers = {"Content-Disposition": filename_disposition, _REVISION_HEADER: str(case_revision), **(extra or {})}
    headers["Access-Control-Expose-Headers"] = ", ".join(
        name for name in headers if name != "Access-Control-Expose-Headers"
    )
    return headers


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

    pack = get_domain_pack(case.domain_id)
    stem = f"review-{case.domain_id}-{case.case_id}"
    base_source = re.split(r"[\\/]", case.source_filename or "")[-1]
    orig_stem = PurePath(base_source).stem if base_source else stem

    if format == "original":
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
                    "X-Workbench-Patched-Count": str(len(patch_res.patched_finding_ids)),
                    "X-Workbench-Conflicted-Count": str(len(patch_res.conflicted_finding_ids)),
                    "X-Workbench-Skipped-Formula-Count": str(len(patch_res.skipped_formula_finding_ids)),
                    "X-Workbench-Unmapped-Count": str(len(patch_res.unmapped_finding_ids)),
                    "X-Workbench-Appended-Notes": str(patch_res.appended_notes),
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
