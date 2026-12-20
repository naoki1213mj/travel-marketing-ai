"""根拠付き審査・差分修正ワークベンチ API ルーター。

- GET  /api/domains                                    : 公開 Domain Pack 一覧（組織共有 Pack は Entra ID 認証済みのみ）
- GET  /api/architecture/summary                       : アーキテクチャ表示用の非機密ランタイム情報
- GET  /api/workbench/cases                            : 所有者の審査案件一覧
- POST /api/workbench/cases                            : テキストから新規案件作成（domain_id 固定）
- POST /api/workbench/cases/upload                     : Office (.docx/.pptx/.xlsx) / PDF / 画像 (.png/.jpg) / MD / TXT アップロード作成（画像 PDF・画像は Content Understanding GA で OCR、正本 .xlsx/.csv 任意添付）
- POST /api/workbench/cases/sample                     : 「サンプルで体験」（同梱 Word 原本 or 画像マイソク PDF・物件台帳を実アップロード経路で取り込み即時審査）
- GET  /api/workbench/cases/{case_id}                  : 案件詳細取得
- DELETE /api/workbench/cases/{case_id}                : 案件と保管済み原本・正本・承認版・2 稿目の完全削除
- POST /api/workbench/cases/{case_id}/review           : 二層審査（決定的 + 正本突合 / 全文チャンク AI 確認候補）実行（修正版の非破壊再検査を含む）
- PATCH /api/workbench/cases/{case_id}/findings/{fid}  : 指摘単位の採用/却下/コメント更新
- POST /api/workbench/cases/{case_id}/apply            : 採用分のみの局所差分パッチ適用
- POST /api/workbench/cases/{case_id}/master-data      : 構造化正本（物件台帳・価格表・商品マスター）の添付・差し替えと再審査
- PATCH /api/workbench/cases/{case_id}/master-cell     : 添付済み正本 Excel の 1 セルのライブ編集と即時再審査
- POST /api/workbench/cases/{case_id}/request-approval : 承認者への回付（承認者リンク発行・変更ロック）
- POST /api/workbench/cases/{case_id}/withdraw-approval: 回付の取下げ（承認者リンクの即時失効）
- GET  /api/workbench/cases/{case_id}/review-portal     : 承認者ポータルの案件閲覧（X-Reviewer-Token ヘッダー必須）
- POST /api/workbench/cases/{case_id}/review-portal/decision : 承認者の決裁（承認 / 差し戻し・職務分掌）
- POST /api/workbench/cases/{case_id}/upload-revision  : 2 稿目の取込（未承諾の変更履歴は拒否）と再審査
- POST /api/workbench/cases/{case_id}/verify-artifact  : 提出ファイルと不変承認版の SHA-256 照合
- GET  /api/workbench/cases/{case_id}/export           : Office (.xlsx / .docx / Word 変更履歴) / Markdown エクスポート（承認済みの原本は不変承認版）
- POST /api/workbench/benchmarks/extract-docx-ground-truth : 赤入れ済み .docx から赤入れ前の原本と正解スパンを抽出
- POST /api/workbench/benchmarks/docx-gap-analysis     : 実 Word 赤入れギャップ診断（位置一致・Layer 1 / Layer 1+2）
- POST /api/workbench/pack-studio/compile-rule         : フォーム型ルール（禁止表現・必須記載・数値上限・正本突合列・AI 観点）の安全なコンパイル
- GET/POST/DELETE /api/workbench/pack-studio/packs     : 個人カスタム Pack と Entra ID 限定の組織共有 Pack（org-*・管理者のみ公開/削除）
"""

from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path, PurePath
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.api.chat import limiter
from src.config import get_settings, is_production_environment
from src.domain_packs import DomainPack, get_domain_pack, list_domain_packs
from src.middleware import check_prompt_shield
from src.model_deployments import (
    get_workbench_default_review_model,
    get_workbench_review_models,
    parse_bool_setting,
    resolve_model_deployment,
)
from src.pack_studio import (
    PackStudioDraft,
    PackVersionConflictError,
    StructuredRuleInput,
    compile_structured_rule,
    draft_to_domain_pack,
    export_pack_json,
    finalize_custom_pack,
    generate_pack_draft,
    pack_to_draft,
    preview_pack_draft,
)
from src.pack_studio_store import (
    MAX_CHANGELOG_CHARS,
    ORG_PACK_ID_PREFIX,
    CustomPackRecord,
    delete_custom_pack_sync,
    delete_org_pack_sync,
    get_custom_pack_sync,
    get_org_pack_record_sync,
    is_org_pack_id,
    is_pack_admin,
    list_custom_pack_records_sync,
    list_org_pack_records_sync,
    save_custom_pack_sync,
    save_org_pack_sync,
)
from src.request_identity import RequestIdentity, RequestIdentityError, extract_request_identity
from src.workbench import (
    MAX_APPROVAL_COMMENT_CHARS,
    MAX_CUSTOM_REGULATION_CHARS,
    MAX_MEETING_CONTEXT_CHARS,
    MAX_UPLOAD_BYTES,
    CaseLockedError,
    FindingDecision,
    IqLayerMode,
    ItemTooLargeError,
    OfficePatchAuditSummary,
    ReviewCase,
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
    extract_document_text_async,
    extract_text_from_upload,
    extract_upload_with_coverage,
    get_review_case,
    list_review_case_summaries,
    master_key_columns_for_pack,
    normalize_master_sheet_name,
    normalize_meeting_context_text,
    redline_mode_for_case,
    resolve_case_pack_sync,
    resolve_pack_for_owner_sync,
    run_review_for_case,
    update_case_master_cell,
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
    MAX_REDLINE_DOCX_BYTES,
    MAX_REDLINE_SPANS,
    BenchmarkInputCase,
    GroundTruthSpan,
    extract_docx_redline_ground_truth,
    generate_benchmark_template_xlsx,
    get_benchmark_run_with_pack,
    parse_benchmark_cases_xlsx,
    register_benchmark_run,
    run_benchmark_for_domain,
    run_docx_redline_gap_analysis,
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
    iq_layer_mode: IqLayerMode = Field(default="full_4iq")
    meeting_context_text: str = Field(default="", max_length=MAX_MEETING_CONTEXT_CHARS)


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
    `iq_layer_mode`（4IQ の積み上げ）・`master_sheet_name`（正本の主テーブルのシート。空文字は自動選択）・
    `meeting_context_text`（Work IQ 検証用の添付会議メモ）は指定時だけ案件の設定を更新する（未指定は案件の設定）。
    """

    expected_revision: int | None = Field(default=None, ge=1)
    enable_llm_review: bool = Field(default=True)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)
    target_source: Literal["original", "revised"] = Field(default="original")
    migrate_to_latest_pack: bool = Field(default=False)
    selected_master_row_index: int | None = Field(default=None, ge=0, le=100_000)
    iq_layer_mode: IqLayerMode | None = Field(default=None)
    master_sheet_name: str | None = Field(default=None, max_length=60)
    meeting_context_text: str | None = Field(default=None, max_length=MAX_MEETING_CONTEXT_CHARS)


RunReviewRequest = ExpectedRevisionRequest
ReviewCaseRequest = ExpectedRevisionRequest


class UpdateMasterCellRequest(BaseModel):
    """添付済み正本 Excel の 1 セルのライブ編集と即時再審査のリクエスト（閲覧済みリビジョンの明示が必須）。"""

    sheet_name: str = Field(..., min_length=1, max_length=60)
    cell_ref: str = Field(..., min_length=2, max_length=8)
    new_value: str = Field(..., min_length=1, max_length=500)
    expected_revision: int = Field(..., ge=1)
    iq_layer_mode: IqLayerMode | None = Field(default=None)
    enable_llm_review: bool = Field(default=True)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)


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
    """カスタム Pack 下書きの検証・保存リクエスト（新規作成時は expected_version=None、更新時は取得済み版を指定）。

    `scope="organization"` は Entra ID 認証済みの Pack 管理者だけが `org-` 付き ID で公開でき、`changelog` は変更履歴に残る。
    """

    draft: PackStudioDraft
    expected_version: str | None = Field(default=None, max_length=32)
    scope: Literal["private", "organization"] = Field(default="private")
    changelog: str = Field(default="", max_length=MAX_CHANGELOG_CHARS)


class CreateSampleCaseRequest(BaseModel):
    """「サンプルで体験」の 1 クリック案件作成リクエスト（同梱の Word 原本・正本台帳があれば実アップロード経路で取り込む）。

    `sample_variant="pdf_image"`（不動産のみ）は同梱の画像マイソク PDF を Content Understanding GA で OCR・表構造抽出し、
    物件台帳 .xlsx と複数住戸を突合する。`include_demo_meeting_note=True`（不動産のみ）はデモ検証用の販売戦略定例メモを
    添付会議メモ（`work_iq_demo_note`・ライブ Work IQ ではない）として渡し、会議合意と台帳の矛盾による公開保留を実演する。
    """

    domain_id: str = Field(..., min_length=1, max_length=40)
    enable_llm_review: bool = Field(default=True)
    enable_web_iq: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)
    sample_variant: Literal["docx", "pdf_image"] = Field(default="docx")
    iq_layer_mode: IqLayerMode = Field(default="full_4iq")
    include_demo_meeting_note: bool = Field(default=False)


class DocxGapAnalysisRequest(BaseModel):
    """実 Word 赤入れギャップ診断リクエスト（抽出・補正済みの正解スパンと赤入れ前の原本）。"""

    domain_id: str = Field(..., min_length=1, max_length=40)
    filename: str = Field(default="", max_length=200)
    original_document: str = Field(..., min_length=1, max_length=100_000)
    spans: list[GroundTruthSpan] = Field(default_factory=list, max_length=MAX_REDLINE_SPANS)
    include_llm: bool = Field(default=False)
    review_model: str | None = Field(default=None, max_length=80)


def _expected_tenant_id() -> str:
    return str(get_settings().get("entra_tenant_id", "") or "").strip()


def _resolve_identity(request: Request) -> RequestIdentity:
    """既存リクエスト認証・匿名セッション Cookie の仕組みで呼び出し元 identity を解決する（`ENTRA_TENANT_ID` 構成時は tid / iss も照合）。"""
    try:
        return extract_request_identity(request, expected_tenant_id=_expected_tenant_id(), enforce_owner_boundary=True)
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


def _try_resolve_identity(request: Request) -> RequestIdentity | None:
    """公開一覧など認証任意のエンドポイントで呼び出し元 identity を解決する（解決できない場合は None）。"""
    try:
        return extract_request_identity(request, expected_tenant_id=_expected_tenant_id(), enforce_owner_boundary=False)
    except RequestIdentityError:
        return None


def _is_delegated(identity: RequestIdentity | None) -> bool:
    """Entra ID 認証済み（組織共有 Pack を閲覧・適用できる）呼び出し元かを返す。"""
    return identity is not None and identity.get("auth_mode") == "delegated"


def _publisher_name(identity: RequestIdentity) -> str:
    return identity.get("upn") or f"EntraID:{identity.get('oid') or identity.get('user_id', '')}"


_IQ_LAYER_MODES: tuple[str, ...] = ("foundry_only", "foundry_fabric", "foundry_fabric_work", "full_4iq")
_WORK_IQ_GRAPH_TOKEN_HEADER = "x-work-iq-graph-authorization"
_MAX_DELEGATED_TOKEN_CHARS = 16_384


def _parse_iq_layer_mode_form(value: str | None) -> IqLayerMode | None:
    """フォーム入力の 4IQ モードを検証する（未指定・空は None、未知の値は 400）。"""
    if value is None or not value.strip():
        return None
    mode = value.strip().lower()
    if mode not in _IQ_LAYER_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"iq_layer_mode は {' / '.join(_IQ_LAYER_MODES)} のいずれかを指定してください。",
        )
    return mode  # type: ignore[return-value]


def _work_iq_graph_token(request: Request, identity: RequestIdentity | None) -> str:
    """Entra サインイン済み利用者の Work IQ（Microsoft Graph）委任トークンを返す（匿名・未送信は空文字。保存しない）。

    無人フロー（Power Automate・MCP）は OBO の Work IQ を使わず、ブラウザが `X-Work-IQ-Graph-Authorization: Bearer ...`
    で明示的に渡した場合だけ使う（Foundry 向けの Authorization ヘッダーは流用しない）。
    """
    if not _is_delegated(identity):
        return ""
    header = (request.headers.get(_WORK_IQ_GRAPH_TOKEN_HEADER) or "").strip()
    scheme, _, token = header.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > _MAX_DELEGATED_TOKEN_CHARS or any(ch.isspace() for ch in token):
        return ""
    return token


def _custom_pack_summary(
    pack: DomainPack,
    *,
    scope: Literal["private", "organization"] = "private",
    metadata: dict[str, Any] | None = None,
) -> dict[str, object]:
    """カスタム Pack の公開メタデータ（内蔵 Pack と ID が重なっても階層は custom / organization）。

    組織共有 Pack は公開者・公開日時・変更内容・変更履歴（最新 20 件）を併せて返す。
    """
    summary: dict[str, object] = {
        **pack.public_summary(),
        "is_custom": True,
        "scope": scope,
        "pack_tier": "organization" if scope == "organization" else "custom",
    }
    if scope == "organization":
        meta = metadata or {}
        summary.update(
            {
                "published_by": str(meta.get("published_by", "")),
                "published_at": str(meta.get("published_at", "")),
                "changelog": str(meta.get("changelog", "")),
                "change_history": [item for item in meta.get("change_history", []) if isinstance(item, dict)],
            }
        )
    return summary


def _record_summary(record: CustomPackRecord) -> dict[str, object]:
    return _custom_pack_summary(record.pack, scope=record.scope, metadata=record.metadata)


def _record_publish_fields(record: CustomPackRecord) -> dict[str, object]:
    """保存・一覧応答の各項目に付ける公開範囲と（組織共有 Pack の）公開メタデータ。"""
    fields: dict[str, object] = {"scope": record.scope}
    if record.scope == "organization":
        fields.update(
            {
                "published_by": str(record.metadata.get("published_by", "")),
                "published_at": str(record.metadata.get("published_at", "")),
                "changelog": str(record.metadata.get("changelog", "")),
            }
        )
    return fields


@router.get("/api/domains")
async def get_domains(request: Request) -> dict[str, object]:
    """利用可能な Domain Pack（内蔵＋組織共有＋所有者専用カスタム Pack）の公開メタデータ一覧と検証用モデル候補を返す。

    各 Pack の `pack_tier` は `primary`（重点パック）/ `template`（業種テンプレート）/ `organization`（組織共有）/
    `custom`（利用者作成）。組織共有 Pack（`org-*`）は Entra ID 認証済み利用者だけに返し、匿名 Cookie の利用者には返さない。
    """
    packs = list_domain_packs()
    summaries: list[dict[str, object]] = [{**pack.public_summary(), "is_custom": False} for pack in packs]
    identity = _try_resolve_identity(request)
    owner_id = identity["user_id"] if identity is not None else ""
    if _is_delegated(identity):
        try:
            org_records = await asyncio.to_thread(list_org_pack_records_sync)
            summaries.extend(_record_summary(record) for record in org_records)
        except StorageUnavailableError:
            pass
    if owner_id:
        try:
            custom_records = await asyncio.to_thread(list_custom_pack_records_sync, owner_id)
            summaries.extend(_record_summary(record) for record in custom_records if not is_org_pack_id(record.pack.id))
        except StorageUnavailableError:
            pass
    return {
        "domains": summaries,
        "default_domain_id": packs[0].id if packs else "real_estate",
        "review_models": get_workbench_review_models(),
        "can_manage_org_packs": is_pack_admin(identity),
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
    """既存原稿テキストから新規審査案件を作成し、既定で即時審査を実行する。

    初回の自動審査でも、アップロード・再審査と同じく Entra サインイン済みの利用者が `X-Work-IQ-Graph-Authorization` を
    送った場合だけライブ Work IQ（OBO）で会議合意と正本の矛盾を検知する（委任トークンは保存しない）。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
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
            iq_layer_mode=payload.iq_layer_mode,
            meeting_context_text=payload.meeting_context_text,
        )
        if payload.auto_review:
            case = await run_review_for_case(
                case.case_id,
                owner_id,
                enable_llm_review=payload.enable_llm_review,
                enable_web_iq=payload.enable_web_iq,
                review_model=payload.review_model,
                delegated_user_access_token=_work_iq_graph_token(request, identity),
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

    削除は作成直後の revision（`created_revision`）の下書きに限る。並行する要求が既に審査・更新した案件（別 revision）・
    承認者へ回付中の案件はこの要求の下書きではないため削除せず、競合として記録するだけにする（他の要求の確定結果を巻き戻さない）。
    """
    try:
        await delete_review_case(case_id, owner_id, expected_revision=created_revision)
    except (RevisionConflictError, StorageUnavailableError) as exc:
        logger.warning("後続処理に失敗した下書き案件 %s の削除を見送りました（並行更新・保管ストア障害）: %s", case_id, exc)


# キャンセル後も完走させる補償削除タスク（イベントループは弱参照しか持たないため完了まで強参照を保持する）
_PENDING_DRAFT_CLEANUPS: set[asyncio.Task[None]] = set()


def _on_draft_cleanup_done(task: asyncio.Task[None]) -> None:
    _PENDING_DRAFT_CLEANUPS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.warning("下書き案件の補償削除に失敗しました: %s", task.exception())


async def _discard_created_case_shielded(case_id: str, owner_id: str, created_revision: int) -> None:
    """下書きの補償削除を、要求のキャンセル（`asyncio.CancelledError`）に中断されない独立タスクとして実行する。

    削除は `asyncio.shield` で待つため、待機中に要求が再度キャンセルされても削除タスク自体は最後まで実行される。
    補償削除の失敗・待機の中断は呼び出し側が再送出する元の例外を隠さないよう、記録だけして握りつぶす。
    """
    cleanup = asyncio.ensure_future(_discard_created_case(case_id, owner_id, created_revision))
    _PENDING_DRAFT_CLEANUPS.add(cleanup)
    cleanup.add_done_callback(_on_draft_cleanup_done)
    try:
        await asyncio.shield(cleanup)
    except BaseException as exc:  # 元の例外（キャンセルを含む）を呼び出し側で再送出するため、ここでは伝播させない
        logger.warning("下書き案件 %s の補償削除の待機が中断されました（削除はバックグラウンドで継続）: %r", case_id, exc)


_CASE_CREATION_ERRORS = (RevisionConflictError, ItemTooLargeError, ValueError, StorageUnavailableError)


def _case_creation_http_error(exc: Exception) -> HTTPException:
    """案件作成・審査の例外（`_CASE_CREATION_ERRORS`）を API の HTTP エラー（409 / 413 / 400 / 503）へ変換する。"""
    if isinstance(exc, RevisionConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ItemTooLargeError):
        return HTTPException(status_code=413, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=503, detail=str(exc))


async def _create_case_from_office_bytes(
    *,
    owner_id: str,
    domain_id: str,
    title: str,
    custom_regulations: str,
    filename: str,
    raw_bytes: bytes,
    master_bytes: bytes | None = None,
    master_name: str = "",
    selected_master_row_index: int | None = None,
    auto_review: bool = True,
    enable_llm_review: bool = True,
    enable_web_iq: bool = False,
    review_model: str | None = None,
    discard_on_review_failure: bool = False,
    iq_layer_mode: IqLayerMode = "full_4iq",
    meeting_context_text: str = "",
    master_sheet_name: str | None = None,
    delegated_user_access_token: str = "",
) -> ReviewCase:
    """取り込んだファイル（原本・正本）から案件を作成し審査する（アップロード API と 1 クリックサンプルで共通の経路）。

    抽出・正本検証は案件作成前に行い、不正な正本で中途半端な案件を残さない。正本の添付に失敗した場合は、この要求で
    作成した下書き案件だけを削除する。`discard_on_review_failure=True`（1 クリックサンプル）の場合は、正本添付・審査が
    どの例外で失敗しても同様に下書きを削除する。HTTP エラーは呼び出し側と同じ規約（400 / 409 / 413 / 503）で送出する。
    .pdf / .png / .jpg / .jpeg は `extract_document_text_async`（画像 PDF・画像は Content Understanding GA で OCR）で抽出する。
    """
    try:
        cleaned_meeting = normalize_meeting_context_text(meeting_context_text)
        cleaned_sheet = normalize_master_sheet_name(master_sheet_name)
        extraction = await extract_document_text_async(filename or "document.txt", raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    extracted_doc, coverage = extraction.text, extraction.coverage

    if master_bytes is not None:
        try:
            # 案件を作る前に正本の保管可否（保管ストアの上限）と内容を検証し、不正な正本で中途半端な案件を残さない
            ensure_master_binary_storable(len(master_bytes))
            # Pack の正本列突合ルールのキー列（「管理No」等）も識別キー列として扱う（未登録の Pack は案件作成時に 400）
            pack = await asyncio.to_thread(resolve_pack_for_owner_sync, domain_id, owner_id)
            table = await asyncio.to_thread(
                parse_master_table,
                master_bytes,
                master_name,
                extra_key_columns=master_key_columns_for_pack(pack),
                preferred_sheet=cleaned_sheet,
            )
            validate_selected_row_index(table, selected_master_row_index or None)
        except ItemTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        except StorageUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"正本ファイルの読込に失敗: {exc}") from None
    elif cleaned_sheet is not None:
        raise HTTPException(status_code=400, detail="正本ファイルを添付しない場合はシートを指定できません。")

    try:
        case = await create_review_case(
            owner_id=owner_id,
            domain_id=domain_id,
            title=title or filename,
            document=extracted_doc,
            custom_regulations=custom_regulations,
            source_filename=filename,
            source_binary=raw_bytes,
            coverage=coverage,
            iq_layer_mode=iq_layer_mode,
            meeting_context_text=cleaned_meeting,
            master_sheet_name=cleaned_sheet,
        )
        created = case
        try:
            if master_bytes is not None:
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
                    review_model=review_model,
                    master_sheet_name=cleaned_sheet,
                    delegated_user_access_token=delegated_user_access_token,
                )
            elif auto_review:
                case = await run_review_for_case(
                    case.case_id,
                    owner_id,
                    enable_llm_review=enable_llm_review,
                    enable_web_iq=enable_web_iq,
                    review_model=review_model,
                    delegated_user_access_token=delegated_user_access_token,
                )
        except BaseException as exc:
            # 正本の添付に失敗した場合（サンプルでは審査の失敗・要求のキャンセルも）は、この要求で作成した下書き案件
            # （作成直後の revision）だけを残さない（孤児の下書き防止。キャンセル中も補償削除を中断させない）
            attach_failed = master_bytes is not None and isinstance(
                exc, (ValueError, RevisionConflictError, StorageUnavailableError)
            )
            if attach_failed or discard_on_review_failure:
                await _discard_created_case_shielded(created.case_id, owner_id, created.revision)
            raise
    except _CASE_CREATION_ERRORS as exc:
        raise _case_creation_http_error(exc) from None
    return case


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
    iq_layer_mode: str = Form(default="full_4iq"),
    master_sheet_name: str = Form(default="", max_length=60),
    meeting_context_text: str = Form(default="", max_length=MAX_MEETING_CONTEXT_CHARS),
) -> dict[str, object]:
    """Office (.docx/.pptx/.xlsx) / PDF / 画像 (.png/.jpg) / MD / TXT を取り込んで新規審査案件を作成する（正本 .xlsx / .csv を任意添付）。

    画像 PDF・画像は Content Understanding GA（prebuilt-layout）で OCR・表構造抽出する（未設定時は理由付きで 400）。
    `iq_layer_mode` は 4IQ の積み上げ、`master_sheet_name` は正本の主テーブルとして突合するシート（空は自動選択）、
    `meeting_context_text` は Work IQ 検証用の添付会議メモ（ライブ Work IQ ではない）。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    mode = _parse_iq_layer_mode_form(iq_layer_mode) or "full_4iq"
    if review_model and review_model.strip():
        try:
            resolve_model_deployment(review_model.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    file_ext = PurePath(file.filename or "").suffix.lower()
    upload_limit = get_max_office_upload_bytes() if file_ext in PRESERVABLE_OFFICE_EXTENSIONS else MAX_UPLOAD_BYTES
    raw_bytes = await _read_upload_bounded(file, max_bytes=upload_limit)

    master_bytes: bytes | None = None
    master_name = ""
    if master_file is not None and master_file.filename:
        master_bytes = await _read_upload_bounded(master_file, max_bytes=MAX_MASTER_UPLOAD_BYTES)
        master_name = master_file.filename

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

    case = await _create_case_from_office_bytes(
        owner_id=owner_id,
        domain_id=domain_id,
        title=title,
        custom_regulations=combined_reg,
        filename=file.filename or "",
        raw_bytes=raw_bytes,
        master_bytes=master_bytes,
        master_name=master_name,
        selected_master_row_index=selected_master_row_index,
        auto_review=auto_review,
        enable_llm_review=enable_llm_review,
        enable_web_iq=enable_web_iq,
        review_model=review_model.strip() or None,
        iq_layer_mode=mode,
        meeting_context_text=meeting_context_text,
        master_sheet_name=master_sheet_name or None,
        delegated_user_access_token=_work_iq_graph_token(request, identity),
    )
    return {"case": case.public_dict()}


# 「サンプルで体験」で実アップロード経路と同じコードで取り込む同梱サンプル（(Domain Pack ID, 種類) → 原本, 正本 .xlsx）
_WORKBENCH_SAMPLES_DIR = Path(__file__).resolve().parents[2] / "data" / "workbench_samples"
_OFFICE_SAMPLE_BUNDLES: dict[str, tuple[str, str | None]] = {
    "real_estate": ("sample_brochure_draft.docx", "sample_property_master.xlsx"),
    "legal_regulatory": ("sample_terms_draft.docx", None),
}
_IMAGE_PDF_SAMPLE_BUNDLES: dict[str, tuple[str, str | None]] = {
    "real_estate": ("sample_maisoku_image.pdf", "sample_property_master.xlsx"),
}
# デモ検証用の会議メモ（ライブ Work IQ ではない。案件には `work_iq_demo_note` として正直に記録する）
DEMO_MEETING_NOTES: dict[str, str] = {
    "real_estate": (
        "12/15 販売戦略定例 議事録メモ（パークテラス中原 第2期・デモ検証用）\n"
        "・502号室の販売価格を9,680万円から9,480万円へ見直すことで合意（基幹台帳は12/25反映予定）\n"
        "・502号室の管理費を改定することで合意（改定額は基幹台帳へ12/25反映予定）"
    ),
}


def _load_office_sample_bundle(domain_id: str, variant: str = "docx") -> tuple[str, bytes, str, bytes | None] | None:
    """許可リストの Domain Pack に同梱したサンプル（原本・正本）を読み込む（未同梱・読込失敗は None）。"""
    bundles = _IMAGE_PDF_SAMPLE_BUNDLES if variant == "pdf_image" else _OFFICE_SAMPLE_BUNDLES
    bundle = bundles.get(domain_id)
    if bundle is None:
        return None
    docx_name, master_name = bundle
    sample_dir = _WORKBENCH_SAMPLES_DIR / domain_id
    try:
        docx_bytes = (sample_dir / docx_name).read_bytes()
        master_bytes = (sample_dir / master_name).read_bytes() if master_name else None
    except OSError as exc:
        logger.warning("同梱サンプル（%s / %s）を読み込めません: %s", domain_id, variant, exc)
        return None
    return docx_name, docx_bytes, master_name or "", master_bytes


@router.post("/api/workbench/cases/sample", status_code=201)
@limiter.limit("30/minute")
async def create_sample_case(payload: CreateSampleCaseRequest, request: Request) -> dict[str, object]:
    """「サンプルで体験」: Pack 同梱のサンプルで案件を作成して即時審査する。

    重点パック（不動産広告・法令/規程/約款）は同梱の Word 原本（不動産は物件台帳 .xlsx も）をアップロード API と
    同じ経路で取り込み、原本書式維持・Word 変更履歴出力・正本突合まで 1 回で完走させる。それ以外の Pack は
    Pack のサンプル原稿・持ち込み規程から作成する。不動産の `sample_variant="pdf_image"` は画像マイソク PDF を
    Content Understanding GA で OCR して複数住戸を突合し、`include_demo_meeting_note=True` はデモ検証用の会議メモで
    会議合意と台帳の矛盾（公開保留）を実演する。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    model = (payload.review_model or "").strip() or None
    if model:
        try:
            resolve_model_deployment(model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    pack = await _resolve_pack_for_request(payload.domain_id, owner_id, include_org_packs=_is_delegated(identity))
    builtin = get_domain_pack(pack.id) is not None
    if payload.sample_variant == "pdf_image" and not (builtin and pack.id in _IMAGE_PDF_SAMPLE_BUNDLES):
        raise HTTPException(status_code=400, detail="画像 PDF サンプルは不動産広告（real_estate）Pack だけで利用できます。")
    meeting_note = ""
    if payload.include_demo_meeting_note:
        if not builtin or pack.id not in DEMO_MEETING_NOTES:
            raise HTTPException(status_code=400, detail="デモ会議メモは不動産広告（real_estate）Pack だけで利用できます。")
        meeting_note = DEMO_MEETING_NOTES[pack.id]
    bundle = _load_office_sample_bundle(pack.id, payload.sample_variant) if builtin else None
    if bundle is None and payload.sample_variant == "pdf_image":
        raise HTTPException(status_code=503, detail="同梱の画像 PDF サンプルを読み込めませんでした。")
    if bundle is not None:
        docx_name, docx_bytes, master_name, master_bytes = bundle
        case = await _create_case_from_office_bytes(
            owner_id=owner_id,
            domain_id=pack.id,
            title=pack.sample_title,
            custom_regulations=pack.sample_custom_regulation,
            filename=docx_name,
            raw_bytes=docx_bytes,
            master_bytes=master_bytes,
            master_name=master_name,
            enable_llm_review=payload.enable_llm_review,
            enable_web_iq=payload.enable_web_iq,
            review_model=model,
            discard_on_review_failure=True,
            iq_layer_mode=payload.iq_layer_mode,
            meeting_context_text=meeting_note,
            delegated_user_access_token=_work_iq_graph_token(request, identity),
        )
        return {
            "case": case.public_dict(),
            "used_office_sample": True,
            "used_master_sample": master_bytes is not None,
            "sample_variant": payload.sample_variant,
            "used_demo_meeting_note": bool(meeting_note),
        }

    try:
        created = await create_review_case(
            owner_id=owner_id,
            domain_id=pack.id,
            title=pack.sample_title,
            document=pack.sample_document,
            custom_regulations=pack.sample_custom_regulation,
            iq_layer_mode=payload.iq_layer_mode,
        )
        try:
            case = await run_review_for_case(
                created.case_id,
                owner_id,
                enable_llm_review=payload.enable_llm_review,
                enable_web_iq=payload.enable_web_iq,
                review_model=model,
            )
        except BaseException:
            # 審査に失敗した・要求がキャンセルされたサンプル案件（作成直後の revision の下書き）は残さない
            await _discard_created_case_shielded(created.case_id, owner_id, created.revision)
            raise
    except _CASE_CREATION_ERRORS as exc:
        raise _case_creation_http_error(exc) from None
    return {
        "case": case.public_dict(),
        "used_office_sample": False,
        "used_master_sample": False,
        "sample_variant": "docx",
        "used_demo_meeting_note": False,
    }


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
    """案件に対して二層審査を再実行する（`target_source="revised"` は修正版の非破壊再検査）。

    `iq_layer_mode` / `master_sheet_name` / `meeting_context_text` は指定時だけ案件の設定を更新する。Entra サインイン済みの
    利用者が `X-Work-IQ-Graph-Authorization` を送った場合だけライブ Work IQ（OBO）で会議合意と正本の矛盾を検知する。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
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
            iq_layer_mode=payload.iq_layer_mode if payload else None,
            meeting_context_text=payload.meeting_context_text if payload else None,
            master_sheet_name=payload.master_sheet_name if payload else None,
            delegated_user_access_token=_work_iq_graph_token(request, identity),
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
    iq_layer_mode: str | None = Form(default=None),
    master_sheet_name: str | None = Form(default=None, max_length=60),
    meeting_context_text: str | None = Form(default=None, max_length=MAX_MEETING_CONTEXT_CHARS),
) -> dict[str, object]:
    """既存案件へ正本（物件台帳・価格表・商品マスター .xlsx / .csv）を添付・差し替えし、二層審査を再実行する。

    `enable_llm_review`（既定 ON）と `review_model`（サーバー側 allowlist で検証）は再審査の AI 文脈審査へ渡す。
    `master_sheet_name` は主テーブルとして突合するシート（未指定・空は自動選択）、`iq_layer_mode` /
    `meeting_context_text` は指定時だけ案件の設定を更新する。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    mode = _parse_iq_layer_mode_form(iq_layer_mode)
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
            iq_layer_mode=mode,
            master_sheet_name=master_sheet_name,
            meeting_context_text=meeting_context_text,
            delegated_user_access_token=_work_iq_graph_token(request, identity),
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


@router.patch("/api/workbench/cases/{case_id}/master-cell")
@limiter.limit("30/minute")
async def update_master_cell_endpoint(
    case_id: str,
    payload: UpdateMasterCellRequest,
    request: Request,
) -> dict[str, object]:
    """添付済みの正本 Excel の 1 セル（例: `住戸価格!F2`）を書き換え、即座に二層審査 + 4IQ を再実行する。

    数式インジェクション・数式セル・結合セル・不正なセル座標・存在しないシート・CSV 正本は 400、承認者へ回付中は 409
    （`CASE_LOCKED_PENDING_REVIEW`）、`expected_revision` の不一致は 409。編集はシート・セル・旧値・新値・正本の SHA-256 と
    ともに案件の `master_cell_edit_history` へ記録し、適用済みの修正版と有効な承認は失効させる。
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    model = (payload.review_model or "").strip() or None
    if model:
        try:
            resolve_model_deployment(model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    editor = _publisher_name(identity) if _is_delegated(identity) else "ローカル編集者 (demo)"
    try:
        case = await update_case_master_cell(
            case_id,
            owner_id,
            sheet_name=payload.sheet_name,
            cell_ref=payload.cell_ref,
            new_value=payload.new_value,
            expected_revision=payload.expected_revision,
            iq_layer_mode=payload.iq_layer_mode,
            enable_llm_review=payload.enable_llm_review,
            enable_web_iq=payload.enable_web_iq,
            review_model=model,
            delegated_user_access_token=_work_iq_graph_token(request, identity),
            edited_by=editor,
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


async def _resolve_pack_for_request(domain_id: str, owner_id: str, *, include_org_packs: bool = False) -> DomainPack:
    """内蔵・組織共有（Entra ID 認証済みのみ）・所有者所有のカスタム Domain Pack を解決し、存在しなければ 400 を送出する。

    `org-` ID は組織共有ストアだけの予約名前空間のため、Entra ID 認証済みでない呼び出し元には内蔵・overlay・個人 Pack を
    探さずに 400 を返す。
    """
    if is_org_pack_id(domain_id) and not include_org_packs:
        raise HTTPException(status_code=400, detail=f"未登録の Domain Pack です: {domain_id}")
    try:
        pack = await asyncio.to_thread(
            resolve_pack_for_owner_sync, domain_id, owner_id, include_org_packs=include_org_packs
        )
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if pack is None:
        raise HTTPException(status_code=400, detail=f"未登録の Domain Pack です: {domain_id}")
    return pack


@router.post("/api/workbench/benchmark")
@limiter.limit("20/minute")
async def run_benchmark_endpoint(payload: BenchmarkRequest, request: Request) -> dict[str, object]:
    """過去審査案件（ゴールデンまたはカスタム）に対する再現率・適合率・誤指摘率を計測する。"""
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    pack = await _resolve_pack_for_request(payload.domain_id, owner_id, include_org_packs=_is_delegated(identity))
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
    identity = _resolve_identity(request)
    pack = await _resolve_pack_for_request(domain_id, identity["user_id"], include_org_packs=_is_delegated(identity))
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
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    pack = await _resolve_pack_for_request(domain_id, owner_id, include_org_packs=_is_delegated(identity))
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
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    include_org = _is_delegated(identity)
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
            live_pack = await asyncio.to_thread(
                resolve_pack_for_owner_sync, payload.domain_id, owner_id, include_org_packs=include_org
            )
            if live_pack is not None and live_pack.version == report.pack_version:
                pack_for_report = live_pack
        stem = f"poc-report-{report.domain_id}"
    else:
        pack = await _resolve_pack_for_request(payload.domain_id, owner_id, include_org_packs=include_org)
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
# 実 Word 赤入れギャップ診断（docx_redline_gap: customer_poc の PoC 合否ゲートとは独立）
# ---------------------------------------------------------------------------


@router.post("/api/workbench/benchmarks/extract-docx-ground-truth")
@limiter.limit("20/minute")
async def extract_docx_ground_truth_endpoint(request: Request, file: UploadFile = File(...)) -> dict[str, object]:
    """法務の赤入れ済み .docx（変更履歴・コメント）から赤入れ前の原本と正解スパン候補を抽出する（保存はしない）。"""
    _resolve_owner(request)
    raw = await _read_upload_bounded(file, max_bytes=MAX_REDLINE_DOCX_BYTES)
    try:
        result = await asyncio.to_thread(extract_docx_redline_ground_truth, raw, file.filename or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return result.model_dump()


@router.post("/api/workbench/benchmarks/docx-gap-analysis")
@limiter.limit("20/minute")
async def docx_gap_analysis_endpoint(payload: DocxGapAnalysisRequest, request: Request) -> dict[str, object]:
    """正解スパンと審査指摘（Layer 1、`include_llm=true` で Layer 2 も）を位置一致で突合したギャップ診断を返す。"""
    identity = _resolve_identity(request)
    model = (payload.review_model or "").strip() or None
    if model:
        try:
            resolve_model_deployment(model)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    pack = await _resolve_pack_for_request(payload.domain_id, identity["user_id"], include_org_packs=_is_delegated(identity))
    pack_override = None if get_domain_pack(pack.id) is not None else pack
    try:
        report = await run_docx_redline_gap_analysis(
            pack.id,
            payload.original_document,
            payload.spans,
            filename=payload.filename,
            include_llm=payload.include_llm,
            review_model=model,
            pack_override=pack_override,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return report.model_dump()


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


@router.post("/api/workbench/pack-studio/compile-rule")
@limiter.limit("120/minute")
async def compile_pack_studio_rule_endpoint(payload: StructuredRuleInput, request: Request) -> dict[str, object]:
    """業務フォームの入力（禁止表現・必須記載・数値上限・正本突合列・AI 文脈観点）を ReDoS 安全なルールへ決定的に変換する。"""
    _resolve_owner(request)
    free_text = "\n".join(
        part for part in (payload.guideline_text, payload.guidance, payload.master_key_column, payload.master_target_column) if part
    )
    if free_text and not (await check_prompt_shield(free_text)).is_safe:
        raise HTTPException(
            status_code=400,
            detail="入力に AI への指示上書きと判定される表現が含まれるためルールを作成できません。判断観点を業務の言葉で記載してください。",
        )
    try:
        return compile_structured_rule(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/api/workbench/pack-studio/packs")
@limiter.limit("120/minute")
async def list_custom_packs_endpoint(request: Request) -> dict[str, object]:
    """現在の利用者の個人カスタム Pack と（Entra ID 認証済みの場合）組織共有 Pack を編集用ドラフト付きで返す。"""
    identity = _resolve_identity(request)
    try:
        records = list(await asyncio.to_thread(list_custom_pack_records_sync, identity["user_id"]))
        if _is_delegated(identity):
            records = [*await asyncio.to_thread(list_org_pack_records_sync), *records]
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {
        "packs": [
            {
                "summary": _record_summary(record),
                "draft": pack_to_draft(record.pack).model_dump(),
                **_record_publish_fields(record),
            }
            for record in records
            if record.scope == "organization" or not is_org_pack_id(record.pack.id)
        ],
        "can_manage_org_packs": is_pack_admin(identity),
    }


def _org_admin_required() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail="ORG_PACK_ADMIN_REQUIRED: 組織共有 Pack の公開・更新・削除は Entra ID で認証した Pack 管理者だけが実行できます。",
    )


@router.post("/api/workbench/pack-studio/packs", status_code=201)
@limiter.limit("30/minute")
async def save_custom_pack_endpoint(payload: PackStudioSaveRequest, request: Request) -> dict[str, object]:
    """検証済みカスタム Domain Pack を原子的に公開保存する（更新は expected_version 必須）。

    - `scope="private"`（既定）: 呼び出し元の所有者分離ストアへ保存（`org-` 付き ID は 400）
    - `scope="organization"`: Entra ID 認証済み Pack 管理者だけが `org-` 付き ID で組織共有 Pack として公開（他は 403 / 400）
    """
    identity = _resolve_identity(request)
    owner_id = identity["user_id"]
    organization = payload.scope == "organization"
    if organization and not is_pack_admin(identity):
        raise _org_admin_required()
    if organization and not is_org_pack_id(payload.draft.id):
        raise HTTPException(
            status_code=400, detail=f"組織共有 Pack の ID は「{ORG_PACK_ID_PREFIX}」で始めてください（例: org-real-estate-2026）。"
        )
    if not organization and is_org_pack_id(payload.draft.id):
        raise HTTPException(
            status_code=400,
            detail=f"「{ORG_PACK_ID_PREFIX}」で始まる Pack ID は組織共有 Pack 専用です。個人 Pack には別の ID を指定してください。",
        )
    try:
        if organization:
            existing_record = await asyncio.to_thread(get_org_pack_record_sync, payload.draft.id)
            pack = finalize_custom_pack(
                payload.draft,
                existing_pack=existing_record.pack if existing_record is not None else None,
                expected_version=payload.expected_version,
            )
            record = await asyncio.to_thread(
                lambda: save_org_pack_sync(
                    pack,
                    expected_version=payload.expected_version,
                    published_by=_publisher_name(identity),
                    changelog=payload.changelog,
                )
            )
        else:
            existing = await asyncio.to_thread(get_custom_pack_sync, owner_id, payload.draft.id)
            pack = finalize_custom_pack(payload.draft, existing_pack=existing, expected_version=payload.expected_version)
            saved = await asyncio.to_thread(
                lambda: save_custom_pack_sync(owner_id, pack, expected_version=payload.expected_version)
            )
            record = CustomPackRecord(pack=saved, scope="private")
    except PackVersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {
        "pack": _record_summary(record),
        "draft": pack_to_draft(record.pack).model_dump(),
        **_record_publish_fields(record),
    }


@router.get("/api/workbench/pack-studio/packs/{pack_id}/export")
@limiter.limit("60/minute")
async def export_custom_pack_json_endpoint(pack_id: str, request: Request) -> Response:
    """所有するカスタム Pack（Entra ID 認証済みなら組織共有 Pack も）を DOMAIN_PACKS_PATH overlay 互換 JSON で返す。"""
    identity = _resolve_identity(request)
    try:
        if is_org_pack_id(pack_id):
            record = await asyncio.to_thread(get_org_pack_record_sync, pack_id) if _is_delegated(identity) else None
            pack = record.pack if record is not None else None
        else:
            pack = await asyncio.to_thread(get_custom_pack_sync, identity["user_id"], pack_id)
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
async def delete_custom_pack_endpoint(
    pack_id: str,
    request: Request,
    scope: Literal["private", "organization"] | None = Query(default=None),
) -> dict[str, object]:
    """所有するカスタム Domain Pack を完全削除する（`org-` 付き組織共有 Pack は Entra ID 認証済み Pack 管理者のみ）。

    `scope` を明示した場合は ID の名前空間と一致しなければ 400（`scope=private` の `org-*`・`scope=organization` の非 `org-*`）。
    """
    identity = _resolve_identity(request)
    org_id = is_org_pack_id(pack_id)
    if scope == "private" and org_id:
        raise HTTPException(
            status_code=400,
            detail=f"「{ORG_PACK_ID_PREFIX}」で始まる Pack ID は組織共有 Pack 専用です（scope=private とは両立しません）。",
        )
    if scope == "organization" and not org_id:
        raise HTTPException(status_code=400, detail=f"組織共有 Pack の ID は「{ORG_PACK_ID_PREFIX}」で始まります。")
    organization = org_id
    if organization and not is_pack_admin(identity):
        raise _org_admin_required()
    try:
        if organization:
            deleted = await asyncio.to_thread(delete_org_pack_sync, pack_id)
        else:
            deleted = await asyncio.to_thread(delete_custom_pack_sync, identity["user_id"], pack_id)
    except StorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="指定されたカスタム Pack が見つかりません。")
    return {"deleted": True, "pack_id": pack_id, "scope": "organization" if organization else "private"}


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
