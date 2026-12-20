"""審査ワークベンチの 4 ツール MCP 用 REST エンドポイント（Azure API Management の REST → MCP エクスポート対象）。

- POST /api/mcp/workbench/extract-structured （operation_id=extract_structured）: Office / PDF / 画像 / テキストの構造化抽出
- POST /api/mcp/workbench/reconcile-master   （operation_id=reconcile_master）  : 原稿 × 正本台帳の決定論的突合と意思決定バケット
- POST /api/mcp/workbench/fetch-law-article  （operation_id=fetch_law_article） : e-Gov 法令 API v2 の現行本則条文
- POST /api/mcp/workbench/apply-redline      （operation_id=apply_redline）     : Word 原本への書式維持の変更履歴 + コメント

設計方針:
- すべてステートレス（案件・ファイル・原稿を保存しない）。Pydantic の入出力スキーマと Base64 デコード後のサイズ上限で検証する
- 信頼境界: `TRUSTED_AUTH_HEADER_NAME` / `TRUSTED_AUTH_HEADER_VALUE` を構成した環境では、APIM が Entra ID の JWT を検証した後に
  注入する信頼ヘッダーを定数時間比較で必須とする（Container Apps へ直接届いた要求は 401）。本番相当環境で境界が未構成の
  場合は 503 で拒否する（開発環境だけ境界なしで利用できる）
- OBO の Work IQ は使わない（無人フロー・M365 Copilot からの呼び出しで利用者の委任トークンを扱わない）。会議合意は呼び出し側が
  `meeting_context_text` として渡した場合だけ評価し、ライブ Work IQ と偽装せず `work_iq_demo_note`（添付会議メモ）として扱う
- 外部へ送信するのは e-Gov の法令 ID だけ（原稿本文は送信しない）。Pack は組み込み Pack だけを使う
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import logging
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from src.api.chat import limiter
from src.config import get_settings, is_production_environment
from src.content_understanding import API_VERSION as CONTENT_UNDERSTANDING_API_VERSION
from src.content_understanding import DEFAULT_ANALYZER_ID as CONTENT_UNDERSTANDING_ANALYZER_ID
from src.domain_packs import get_domain_pack
from src.egov_law_client import (
    ALLOWED_LAW_IDS,
    EGOV_API_BASE_URL,
    EGOV_LAW_PAGE_BASE_URL,
    build_statutory_reference,
    extract_statutory_citation_targets,
    fetch_egov_law_snapshot,
    format_article_display,
    is_egov_api_enabled,
)
from src.workbench import (
    MAX_DOCUMENT_CHARS,
    MAX_MEETING_CONTEXT_CHARS,
    MAX_UPLOAD_BYTES,
    EvidenceSourceRecord,
    IqLayerMode,
    MasterDatasetSummary,
    ReviewCoverageSummary,
    ReviewFinding,
    SeverityLevel,
    evaluate_case_document_sync,
    extract_document_text_async,
    extract_text_from_bytes,
    master_key_columns_for_pack,
    master_sheet_listing,
    normalize_master_sheet_name,
    normalize_meeting_context_text,
    sanitize_xml_text,
)
from src.workbench_master_reconcile import (
    MAX_MASTER_UPLOAD_BYTES,
    has_pipe_delimiter,
    parse_master_table,
    pipe_row_cells,
    validate_selected_row_index,
)
from src.workbench_office_patch import DEFAULT_REDLINE_AUTHOR, OFFICE_MEDIA_TYPES, patch_docx_redline

logger = logging.getLogger(__name__)

MCP_REQUIRE_APIM_ENV = "WORKBENCH_MCP_REQUIRE_APIM"
MCP_EXTRACT_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx", ".pdf", ".png", ".jpg", ".jpeg", ".txt", ".md"})
MAX_MCP_FILE_BYTES = MAX_UPLOAD_BYTES
MAX_MCP_FINDINGS = 500
MAX_MCP_TABLES = 200
_NO_STORE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
_TRUTHY = frozenset({"1", "true", "yes"})
_TABLE_HEADING_RE = re.compile(r"^\[表 (\d{1,4})\]$")
_DATA_URL_PREFIX_RE = re.compile(r"^data:[A-Za-z0-9.+/-]{1,100};base64,", re.IGNORECASE)
_FINDING_ID_RE = re.compile(r"[^A-Za-z0-9_-]")
_DECISION_ORDER: tuple[str, ...] = ("block_publish", "needs_review", "reference")


def _base64_max_chars(max_bytes: int) -> int:
    """`max_bytes` を Base64 で表した最大文字数（改行・data URL の接頭辞の余裕として 1KB を加える）。"""
    return 4 * ((max_bytes + 2) // 3) + 1024


def _enforce_mcp_boundary(request: Request) -> None:
    """MCP ツールを APIM（Entra ID の JWT 検証済み）経由の要求だけに限定する。

    - 信頼ヘッダー（名前・値）を構成した環境: 一致しない要求は 401（`hmac.compare_digest` で定数時間比較）
    - 本番相当環境・`WORKBENCH_MCP_REQUIRE_APIM=true` で境界が未構成: 503（境界なしで公開しない）
    - 開発環境で境界が未構成: 許可（ローカル検証用）
    """
    settings = get_settings()
    header_name = str(settings.get("trusted_auth_header_name", "") or "").strip()
    expected = str(settings.get("trusted_auth_header_value", "") or "").strip()
    if header_name and expected:
        actual = (request.headers.get(header_name) or "").strip()
        if not actual or not hmac.compare_digest(actual.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=401, detail="MCP ツールは API Management（APIM）経由でのみ呼び出せます。")
        return
    if is_production_environment() or os.environ.get(MCP_REQUIRE_APIM_ENV, "").strip().lower() in _TRUTHY:
        raise HTTPException(
            status_code=503,
            detail="MCP ツールの信頼境界（TRUSTED_AUTH_HEADER_NAME / TRUSTED_AUTH_HEADER_VALUE）が未構成のため利用できません。",
        )


router = APIRouter(prefix="/api/mcp/workbench", tags=["workbench-mcp"], dependencies=[Depends(_enforce_mcp_boundary)])


def _decode_base64(value: str, *, label: str, max_bytes: int) -> bytes:
    """Base64（data URL 形式も可）をデコードする（不正は 400、空は 400、上限超過は 413）。"""
    compact = re.sub(r"\s+", "", value or "")
    compact = _DATA_URL_PREFIX_RE.sub("", compact, count=1)
    try:
        raw = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail=f"{label} の Base64 が不正です。") from None
    if not raw:
        raise HTTPException(status_code=400, detail=f"{label} が空です。")
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail=f"{label} がサイズ上限（{max_bytes // (1024 * 1024)}MB）を超えています。")
    return raw


def _safe_filename(filename: str, allowed: frozenset[str], *, label: str) -> tuple[str, str]:
    """パス要素・制御文字を除いたファイル名と小文字拡張子を返す（対応外の拡張子は 400）。"""
    base = re.split(r"[\\/]", filename or "")[-1]
    cleaned = sanitize_xml_text(base).replace("\n", "").strip()[:120]
    ext = PurePath(cleaned).suffix.lower()
    if not cleaned or ext not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"{label}の形式が対応外です（{ext or '拡張子なし'}）。対応形式: {', '.join(sorted(allowed))}",
        )
    return cleaned, ext


def _overall_decision(counts: dict[str, int]) -> Literal["block_publish", "needs_review", "reference", "clear"]:
    for bucket in _DECISION_ORDER:
        if counts.get(bucket):
            return bucket  # type: ignore[return-value]
    return "clear"


# ---------------------------------------------------------------------------
# 1. extract_structured
# ---------------------------------------------------------------------------


class ExtractStructuredRequest(BaseModel):
    """構造化抽出の入力（Base64 のファイル本体とファイル名。ファイルは保存しない）。"""

    filename: str = Field(..., min_length=1, max_length=200, description="拡張子付きファイル名（.docx/.pptx/.xlsx/.pdf/.png/.jpg/.txt/.md）")
    content_base64: str = Field(
        ..., min_length=4, max_length=_base64_max_chars(MAX_MCP_FILE_BYTES), description="ファイル本体の Base64（10MB 以内）"
    )
    force_ocr: bool = Field(default=False, description="PDF でも Content Understanding GA の OCR を必ず実行する")


class ExtractedTable(BaseModel):
    """本文中の `[表 N]` ブロックを構造化した表（`start_line` は本文の 1 始まりの行番号）。"""

    index: int
    start_line: int
    header: list[str]
    rows: list[list[str]]


class ContentUnderstandingRun(BaseModel):
    """Content Understanding GA（prebuilt-layout）の OCR 実行状況。"""

    attempted: bool
    used: bool
    status: str
    error: str | None = None
    page_count: int = 0
    table_count: int = 0
    api_version: str = CONTENT_UNDERSTANDING_API_VERSION
    analyzer_id: str = CONTENT_UNDERSTANDING_ANALYZER_ID


class ExtractStructuredResponse(BaseModel):
    filename: str
    source_format: str
    text: str
    char_count: int
    line_count: int
    tables: list[ExtractedTable]
    coverage: ReviewCoverageSummary
    content_understanding: ContentUnderstandingRun
    stored: bool = False


def _structured_tables(text: str) -> list[ExtractedTable]:
    """`[表 N]` 見出しと直後の `セル | セル` 行を表として切り出す（区切りのない行で表は終わる）。"""
    tables: list[ExtractedTable] = []
    current: ExtractedTable | None = None
    rows: list[list[str]] = []

    def _flush() -> None:
        if current is not None and rows:
            current.header = rows[0]
            current.rows = rows[1:]
            tables.append(current)

    for line_no, line in enumerate(text.splitlines(), 1):
        heading = _TABLE_HEADING_RE.match(line.strip())
        if heading is not None:
            _flush()
            current, rows = ExtractedTable(index=int(heading.group(1)), start_line=line_no + 1, header=[], rows=[]), []
            continue
        if current is not None and has_pipe_delimiter(line):
            # 空の最終セル（strip で後ろの空白が落ちた `販売中 |`）も空セルとして列数を保つ（原稿の表の突合と同じ区切り規則）
            rows.append(pipe_row_cells(line))
            continue
        _flush()
        current, rows = None, []
    _flush()
    return tables[:MAX_MCP_TABLES]


@router.post(
    "/extract-structured",
    operation_id="extract_structured",
    response_model=ExtractStructuredResponse,
    summary="資料（Office / PDF / 画像 / テキスト）を構造化テキストと表へ抽出する",
)
@limiter.limit("60/minute")
async def extract_structured_endpoint(
    payload: ExtractStructuredRequest, request: Request, response: Response
) -> ExtractStructuredResponse:
    """Word の表・PowerPoint・Excel・PDF（画像 PDF は Content Understanding GA で OCR）・画像を `[表 N]` 付きの本文と
    構造化した表へ抽出する。審査カバレッジ（読めなかった範囲・OCR の有無と出力形式の制約）も返す。"""
    response.headers.update(_NO_STORE_HEADERS)
    filename, ext = _safe_filename(payload.filename, MCP_EXTRACT_EXTENSIONS, label="ファイル")
    raw = _decode_base64(payload.content_base64, label="ファイル", max_bytes=MAX_MCP_FILE_BYTES)
    try:
        result = await extract_document_text_async(filename, raw, force_ocr=payload.force_ocr)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return ExtractStructuredResponse(
        filename=filename,
        source_format=result.coverage.source_format,
        text=result.text,
        char_count=len(result.text),
        line_count=len(result.text.splitlines()),
        tables=_structured_tables(result.text),
        coverage=result.coverage,
        content_understanding=ContentUnderstandingRun(
            attempted=result.ocr_attempted,
            used=result.ocr_used,
            status=result.ocr_status,
            error=result.ocr_error,
            page_count=result.ocr_page_count,
            table_count=result.ocr_table_count,
        ),
    )


# ---------------------------------------------------------------------------
# 2. reconcile_master
# ---------------------------------------------------------------------------


class ReconcileMasterRequest(BaseModel):
    """原稿テキストとマスター（Base64）をセル単位で照合する入力（原稿・マスターは保存しない）。"""

    document_text: str = Field(..., min_length=1, max_length=MAX_DOCUMENT_CHARS, description="extract_structured の text")
    master_base64: str = Field(
        ..., min_length=4, max_length=_base64_max_chars(MAX_MASTER_UPLOAD_BYTES), description="マスター .xlsx / .csv の Base64（5MB 以内）"
    )
    master_filename: str = Field(..., min_length=1, max_length=200)
    domain_id: str = Field(default="real_estate", min_length=1, max_length=40, description="組み込み Domain Pack の ID")
    preferred_sheet: str | None = Field(default=None, max_length=60, description="主テーブルとして照合するシート（未指定は自動選択）")
    selected_master_row_index: int | None = Field(default=None, ge=1, le=100_000)
    meeting_context_text: str | None = Field(
        default=None,
        max_length=MAX_MEETING_CONTEXT_CHARS,
        description="会議・メールの合意メモ（呼び出し側が渡したテキスト。ライブ Work IQ ではなく添付会議メモとして扱う）",
    )
    iq_layer_mode: IqLayerMode = Field(
        default="foundry_fabric_work",
        description=(
            "マスター照合を含むモード（foundry_fabric / foundry_fabric_work / full_4iq）だけ受け付ける（foundry_only は 400）。"
            "foundry_fabric_work / full_4iq の場合だけ会議メモとマスターの矛盾（公開保留）を評価する"
        ),
    )


class ReconcileSummary(BaseModel):
    total_findings: int
    decision_bucket_counts: dict[str, int]
    overall_decision: Literal["block_publish", "needs_review", "reference", "clear"]
    master_finding_count: int
    work_iq_conflict_count: int
    master: MasterDatasetSummary | None
    document_text_sent: bool = False
    # 会議合意（公開保留）と同じ対象のため自動置換案を無効化した正本突合の指摘数
    held_master_finding_count: int = 0


class ReconcileMasterResponse(BaseModel):
    domain_id: str
    pack_version: str
    iq_layer_mode: str
    findings: list[dict[str, Any]]
    summary: ReconcileSummary
    evidence_sources: list[EvidenceSourceRecord]
    iq_layer_statuses: list[dict[str, Any]]


@router.post(
    "/reconcile-master",
    operation_id="reconcile_master",
    response_model=ReconcileMasterResponse,
    summary="原稿とマスターをセル単位で照合し、公開不可 / 要確認 / 参考の指摘を返す",
)
@limiter.limit("60/minute")
async def reconcile_master_endpoint(
    payload: ReconcileMasterRequest, request: Request, response: Response
) -> ReconcileMasterResponse:
    """Pack の決定的ルール・計算チェック・マスター照合（価格・面積・徒歩・おとり広告・属性・鮮度、複数住戸の表の行照合）と、
    会議メモがあれば会議合意とマスターの矛盾（置換案なしの公開保留）を評価し、意思決定バケット付きの指摘を優先度順に返す。"""
    from src.workbench_4iq import (
        FabricMasterResult,
        classify_decision_bucket,
        decision_bucket_counts,
        evaluate_work_iq_conflicts,
        hold_master_replacements_for_work_iq,
        is_iq_layer_enabled,
        normalize_iq_layer_mode,
        sort_findings_by_decision_priority,
        summarize_iq_layers,
        with_decision_bucket,
    )

    response.headers.update(_NO_STORE_HEADERS)
    mode = normalize_iq_layer_mode(payload.iq_layer_mode)
    if not is_iq_layer_enabled(mode, "fabric_iq"):
        # 正本突合（Fabric IQ 層）を含まないモードで突合結果を返すと iq_layer_statuses（正本突合 disabled）と食い違うため拒否する
        raise HTTPException(
            status_code=400,
            detail=(
                "reconcile_master はマスター照合を含む iq_layer_mode（foundry_fabric / foundry_fabric_work / full_4iq）でのみ実行できます"
                "（foundry_only ではマスターと照合しないため指定できません）。"
            ),
        )
    pack = get_domain_pack(payload.domain_id.strip().lower())
    if pack is None:
        raise HTTPException(status_code=400, detail=f"未登録の Domain Pack です: {payload.domain_id[:40]}")
    document = sanitize_xml_text(payload.document_text).strip()
    if not document:
        raise HTTPException(status_code=400, detail="原稿テキストが空です。")
    master_name, _ext = _safe_filename(payload.master_filename, frozenset({".xlsx", ".csv"}), label="マスターファイル")
    raw = _decode_base64(payload.master_base64, label="マスターファイル", max_bytes=MAX_MASTER_UPLOAD_BYTES)
    try:
        sheet = normalize_master_sheet_name(payload.preferred_sheet)
        meeting = normalize_meeting_context_text(payload.meeting_context_text)
        table = await asyncio.to_thread(
            parse_master_table, raw, master_name, extra_key_columns=master_key_columns_for_pack(pack), preferred_sheet=sheet
        )
        validate_selected_row_index(table, payload.selected_master_row_index)
        evaluation = await asyncio.to_thread(
            evaluate_case_document_sync,
            pack,
            document,
            "",
            master_table=table,
            selected_master_row_index=payload.selected_master_row_index,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    findings: list[ReviewFinding] = list(evaluation.result.findings)
    evidence: list[EvidenceSourceRecord] = [
        EvidenceSourceRecord(
            source="pack_rule",
            state="deterministic",
            title=f"{pack.name} ルールセット v{pack.version}",
            excerpt=pack.regulations_summary[:280],
            used_in_verdict=True,
        )
    ]
    if evaluation.master_record is not None:
        evidence.append(evaluation.master_record)
    master_count = sum(1 for item in findings if item.rule_id.startswith("MASTER-"))
    work_result = None
    held_ids: list[str] = []
    if is_iq_layer_enabled(mode, "work_iq"):
        work_result = await evaluate_work_iq_conflicts(table, document=document, meeting_context_text=meeting or None)
        findings.extend(work_result.findings())
        # 公開保留（会議合意が台帳へ未反映）と同じ正本セル・原稿の範囲には、旧台帳の値へ戻す自動置換案を共存させない
        held_ids = hold_master_replacements_for_work_iq(findings, work_result.hold_items(), master=table)
        if work_result.source != "none":
            evidence.append(
                EvidenceSourceRecord(
                    source=work_result.source,
                    state="fallback",
                    title=f"添付会議メモ（呼び出し側提供・ライブ Work IQ ではありません）× マスター: 矛盾 {len(work_result.conflicts)} 件",
                    excerpt=work_result.note[:480],
                    used_in_verdict=bool(work_result.conflicts),
                )
            )
    if len(findings) > MAX_MCP_FINDINGS:
        raise HTTPException(status_code=400, detail=f"検出指摘総数が安全上限（{MAX_MCP_FINDINGS}件）を超えました。原稿を分割してください。")
    for item in findings:
        item.decision_bucket = classify_decision_bucket(item)
    ordered = sort_findings_by_decision_priority(findings)
    for index, item in enumerate(ordered, 1):
        item.finding_id = f"MCP-{index:03d}"
    counts = decision_bucket_counts(ordered)
    master_summary = evaluation.master_summary
    if master_summary is not None:
        master_summary.available_sheets = master_sheet_listing(table)
    fabric = FabricMasterResult(
        source="master_data",
        state="deterministic",
        table=table,
        used_in_verdict=True,
        note=f"添付マスター（{master_name}）とセル単位で照合",
        row_count=len(table.rows),
    )
    statuses = summarize_iq_layers(mode, fabric=fabric, work=work_result)
    return ReconcileMasterResponse(
        domain_id=pack.id,
        pack_version=pack.version,
        iq_layer_mode=mode,
        findings=[with_decision_bucket(item) for item in ordered],
        summary=ReconcileSummary(
            total_findings=len(ordered),
            decision_bucket_counts=counts,
            overall_decision=_overall_decision(counts),
            master_finding_count=master_count,
            work_iq_conflict_count=len(work_result.conflicts) if work_result is not None else 0,
            master=master_summary,
            held_master_finding_count=len(held_ids),
        ),
        evidence_sources=evidence,
        iq_layer_statuses=[status.to_dict() for status in statuses],
    )


# ---------------------------------------------------------------------------
# 3. fetch_law_article
# ---------------------------------------------------------------------------


class FetchLawArticleRequest(BaseModel):
    """e-Gov 法令 API v2 の条文照会の入力（法令名または法令 ID と条番号だけ。原稿本文は受け取らない）。"""

    model_config = ConfigDict(extra="forbid")

    law_name: str | None = Field(default=None, max_length=60, description="法令名・略称（例: 宅地建物取引業法・景品表示法）")
    law_id: str | None = Field(default=None, max_length=20, pattern=r"^[0-9A-Z]{10,20}$", description="e-Gov 法令 ID")
    article: str = Field(..., min_length=1, max_length=30, description="条番号（例: 第32条・32・第47条の2）")


class FetchLawArticleResponse(BaseModel):
    law_id: str
    law_title: str
    law_num: str = ""
    article_label: str = ""
    article_num: str
    excerpt: str = ""
    enforcement_date: str = ""
    egov_url: str
    verification_status: Literal["article_verified", "law_only", "article_not_found", "unavailable"]
    article_verified: bool
    sent_queries: list[str]
    document_text_sent: bool = False
    note: str = ""
    source: Literal["egov_api_v2"] = "egov_api_v2"


_ARTICLE_NUMBER_RE = re.compile(r"^\d{1,4}(?:_\d{1,4}){0,2}$")


def _article_citation(article: str) -> str:
    """条番号の入力（`32` / `32条` / `第32条` / `47_2` / `第四十七条の二`）を `第N条` 形式の引用表記へ揃える。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", article or ""))
    if _ARTICLE_NUMBER_RE.fullmatch(text):
        return format_article_display(text)
    if not text.startswith("第"):
        text = f"第{text}"
    if "条" not in text:
        text = f"{text}条"
    return text


@router.post(
    "/fetch-law-article",
    operation_id="fetch_law_article",
    response_model=FetchLawArticleResponse,
    summary="e-Gov 法令 API v2 から現行本則の条文・施行日・公式 URL を取得する",
)
@limiter.limit("120/minute")
async def fetch_law_article_endpoint(
    payload: FetchLawArticleRequest, request: Request, response: Response
) -> FetchLawArticleResponse:
    """許可リストの法令（景品表示法・宅地建物取引業法 等）の条文を e-Gov から取得する。外部へ送るのは法令 ID だけ。"""

    response.headers.update(_NO_STORE_HEADERS)
    law_id = (payload.law_id or "").strip()
    if law_id:
        if law_id not in ALLOWED_LAW_IDS:
            raise HTTPException(status_code=400, detail="許可リストにない法令 ID です。")
    elif payload.law_name and payload.law_name.strip():
        targets = extract_statutory_citation_targets(unicodedata.normalize("NFKC", payload.law_name.strip()))
        if not targets:
            allowed = " / ".join(statute.short_name for statute in ALLOWED_LAW_IDS.values())
            raise HTTPException(status_code=400, detail=f"照会できる法令は許可リストのものだけです（{allowed}）。")
        law_id = targets[0][0]
    else:
        raise HTTPException(status_code=400, detail="law_name または law_id を指定してください。")
    statute = ALLOWED_LAW_IDS[law_id]
    citation = _article_citation(payload.article)
    targets = extract_statutory_citation_targets(f"{statute.short_name}{citation}")
    article_num = targets[0][1] if targets and targets[0][0] == law_id else None
    if not article_num:
        raise HTTPException(status_code=400, detail="条番号を解釈できません（例: 第32条・32・第47条の2）。")

    sent = (
        [f"e-Gov 法令 API v2: GET {EGOV_API_BASE_URL}{law_id}（{statute.short_name}・法令 ID のみ送信。キャッシュ有効時は再送信しない）"]
        if is_egov_api_enabled()
        else []
    )
    snapshot = await asyncio.to_thread(fetch_egov_law_snapshot, law_id)
    if snapshot is None:
        return FetchLawArticleResponse(
            law_id=law_id,
            law_title=statute.official_title,
            article_label=format_article_display(article_num),
            article_num=article_num,
            egov_url=f"{EGOV_LAW_PAGE_BASE_URL}{law_id}",
            verification_status="unavailable",
            article_verified=False,
            sent_queries=sent,
            note=(
                "e-Gov 法令 API v2 から取得できませんでした（通信失敗）。公式 URL で現行条文を確認してください。"
                if sent
                else "e-Gov 法令 API の照会が無効化されているため照会していません。公式 URL で現行条文を確認してください。"
            ),
        )
    reference = build_statutory_reference(snapshot, article_num)
    return FetchLawArticleResponse(
        law_id=reference.law_id,
        law_title=reference.law_title,
        law_num=reference.law_num,
        article_label=reference.article_label,
        article_num=article_num,
        excerpt=reference.excerpt,
        enforcement_date=reference.enforcement_date,
        egov_url=reference.egov_url,
        verification_status=reference.verification_status,
        article_verified=reference.article_verified,
        sent_queries=sent,
        note=(
            "現行本則（MainProvision）で条文を確認しました。"
            if reference.article_verified
            else "引用条番号を現行本則で確認できません（改正による条ずれ・削除の可能性）。法務で確認してください。"
        ),
    )


# ---------------------------------------------------------------------------
# 4. apply_redline
# ---------------------------------------------------------------------------


class RedlineFindingInput(BaseModel):
    """採用済みの指摘（reconcile_master の findings をそのまま渡せる。余分な項目は無視する）。"""

    model_config = ConfigDict(extra="ignore")

    finding_id: str = Field(default="", max_length=40)
    rule_id: str = Field(default="MCP-FINDING", max_length=80)
    category: str = Field(default="MCP 審査指摘", max_length=120)
    severity: SeverityLevel = "medium"
    title: str = Field(default="審査指摘", max_length=200)
    location: str = Field(default="", max_length=200)
    line_number: int | None = Field(default=None, ge=1, le=200_000)
    match_start: int | None = Field(default=None, ge=0, le=MAX_DOCUMENT_CHARS)
    match_end: int | None = Field(default=None, ge=0, le=MAX_DOCUMENT_CHARS)
    original_excerpt: str = Field(default="", max_length=2_000)
    issue: str = Field(default="", max_length=1_000)
    evidence_citation: str = Field(default="", max_length=500)
    requires_evidence: bool = False
    suggested_replacement: str | None = Field(default=None, max_length=500)
    custom_replacement: str | None = Field(default=None, max_length=500)
    delete_match: bool = False
    suggested_guidance: str = Field(default="", max_length=500)
    reviewer_comment: str = Field(default="", max_length=500)


class ApplyRedlineRequest(BaseModel):
    """Word 原本（Base64）へ採用済みの指摘を変更履歴 + コメントで書き込む入力（原本・出力は保存しない）。"""

    docx_base64: str = Field(..., min_length=4, max_length=_base64_max_chars(MAX_MCP_FILE_BYTES), description="Word 原本 .docx の Base64")
    filename: str = Field(default="document.docx", min_length=1, max_length=200)
    original_document: str = Field(
        default="",
        max_length=MAX_DOCUMENT_CHARS,
        description="指摘の行番号の基準になった本文（extract_structured の text）。空なら原本から抽出する",
    )
    findings: list[RedlineFindingInput] = Field(..., min_length=1, max_length=MAX_MCP_FINDINGS)
    author: str = Field(default=DEFAULT_REDLINE_AUTHOR, max_length=80, description="変更履歴・コメントの作成者名")


class RedlineAudit(BaseModel):
    patched_finding_ids: list[str]
    conflicted_finding_ids: list[str]
    skipped_formula_finding_ids: list[str]
    unmapped_finding_ids: list[str]
    appended_notes: int
    input_sha256: str
    output_sha256: str
    author: str
    generated_at: str


class ApplyRedlineResponse(BaseModel):
    filename: str
    media_type: str
    docx_base64: str
    audit: RedlineAudit
    stored: bool = False


def _redline_finding(item: RedlineFindingInput, index: int) -> ReviewFinding:
    finding_id = _FINDING_ID_RE.sub("", item.finding_id)[:40] or f"MCP-{index:03d}"
    return ReviewFinding(
        finding_id=finding_id,
        rule_id=sanitize_xml_text(item.rule_id)[:80] or "MCP-FINDING",
        category=sanitize_xml_text(item.category)[:120],
        severity=item.severity,
        title=sanitize_xml_text(item.title)[:200],
        location=sanitize_xml_text(item.location)[:200],
        line_number=item.line_number,
        match_start=item.match_start,
        match_end=item.match_end,
        original_excerpt=sanitize_xml_text(item.original_excerpt),
        issue=sanitize_xml_text(item.issue),
        evidence_source="mcp_client",
        evidence_citation=sanitize_xml_text(item.evidence_citation),
        evidence_state="deterministic",
        requires_evidence=item.requires_evidence,
        suggested_replacement=sanitize_xml_text(item.suggested_replacement) if item.suggested_replacement is not None else None,
        suggested_guidance=sanitize_xml_text(item.suggested_guidance),
        decision="accepted",
        custom_replacement=sanitize_xml_text(item.custom_replacement) if item.custom_replacement is not None else None,
        delete_match=item.delete_match,
        reviewer_comment=sanitize_xml_text(item.reviewer_comment),
    )


@router.post(
    "/apply-redline",
    operation_id="apply_redline",
    response_model=ApplyRedlineResponse,
    summary="Word 原本へ採用済みの指摘を書式維持の変更履歴（w:del / w:ins）と根拠コメントで書き込む",
)
@limiter.limit("60/minute")
async def apply_redline_endpoint(
    payload: ApplyRedlineRequest, request: Request, response: Response
) -> ApplyRedlineResponse:
    """段落スタイル・非対象の run・既存コメントを保持したまま、指摘の範囲だけを変更履歴として書き込んだ .docx を返す。

    書き込めなかった指摘（原稿と対応付けできない・他の指摘と重なる）は `audit` に ID を返す（黙って欠落させない）。
    """

    response.headers.update(_NO_STORE_HEADERS)
    filename, _ext = _safe_filename(payload.filename, frozenset({".docx"}), label="Word 原本")
    raw = _decode_base64(payload.docx_base64, label="Word 原本", max_bytes=MAX_MCP_FILE_BYTES)
    author = re.sub(r"\s+", " ", sanitize_xml_text(payload.author)).strip()[:80] or DEFAULT_REDLINE_AUTHOR
    try:
        if payload.original_document.strip():
            original = sanitize_xml_text(payload.original_document).strip()
        else:
            original = sanitize_xml_text(await asyncio.to_thread(extract_text_from_bytes, filename, raw)).strip()
        findings = [_redline_finding(item, index) for index, item in enumerate(payload.findings, 1)]
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = await asyncio.to_thread(
            patch_docx_redline, raw, original, findings, author=author, timestamp_iso=generated_at
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    stem = PurePath(filename).stem or "document"
    return ApplyRedlineResponse(
        filename=f"{stem}_redline.docx",
        media_type=OFFICE_MEDIA_TYPES[".docx"],
        docx_base64=base64.b64encode(result.patched_bytes).decode("ascii"),
        audit=RedlineAudit(
            patched_finding_ids=result.patched_finding_ids,
            conflicted_finding_ids=result.conflicted_finding_ids,
            skipped_formula_finding_ids=result.skipped_formula_finding_ids,
            unmapped_finding_ids=result.unmapped_finding_ids,
            appended_notes=result.appended_notes,
            input_sha256=hashlib.sha256(raw).hexdigest(),
            output_sha256=hashlib.sha256(result.patched_bytes).hexdigest(),
            author=author,
            generated_at=generated_at,
        ),
    )


__all__ = ["router"]
