"""SSE チャットエンドポイント。Workflow の結果を SSE ストリームで返す。"""

import asyncio
import hmac
import inspect
import json
import logging
import math
import random
import re
import secrets
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from enum import StrEnum
from html import escape
from html.parser import HTMLParser
from typing import Literal, NotRequired, TypedDict

from fastapi import APIRouter, BackgroundTasks, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from slowapi import Limiter
from slowapi.util import get_remote_address

from src.api.sources import create_pdf_source_from_upload
from src.config import get_settings
from src.continuous_monitoring import build_pipeline_monitoring_record, schedule_pipeline_evaluation_monitoring
from src.conversations import (
    append_conversation_events,
    get_conversation,
    replace_conversation_metadata,
    save_conversation,
)
from src.foundry_tracing import (
    end_foundry_span,
    set_foundry_span_attributes,
    start_foundry_agent_span,
)
from src.foundry_tracing import (
    resolve_model_deployment as resolve_tracing_model_deployment,
)
from src.improvement_mcp import ImprovementBriefResult, generate_improvement_brief, is_improvement_mcp_configured
from src.middleware import check_prompt_shield, check_tool_response
from src.model_deployments import ModelDeploymentUnavailableError, parse_bool_setting, resolve_model_deployment
from src.request_identity import RequestIdentityError, extract_request_identity, request_has_bearer_token
from src.source_ingestion import build_contextual_chat_input
from src.tool_telemetry import (
    ToolEventPayload,
    build_tool_event_data,
    normalize_tool_name,
    resolve_step_key,
    tool_event_context,
)
from src.work_iq_context import generate_workplace_context_brief
from src.work_iq_session import (
    CONVERSATION_SETTINGS_METADATA_KEY,
    WORK_IQ_SESSION_METADATA_KEY,
    ConversationSettings,
    WorkIQSessionMetadata,
    build_work_iq_session_metadata,
    conversation_settings_conflict,
    get_conversation_settings_from_metadata,
    has_work_iq_overrides,
    normalize_conversation_settings,
    sanitize_work_iq_session_for_storage,
)

router = APIRouter(prefix="/api", tags=["chat"])
logger = logging.getLogger(__name__)
limiter = Limiter(key_func=get_remote_address)
_BROCHURE_AGENT_MAX_WAIT_SECONDS = 240.0
# Container Apps ingress timeout is 240s. Keep some headroom under that so the
# Foundry Work IQ tool has a chance to recover before the platform aborts the
# stream. Smoke testing on 2026-05-03 showed 150s was tight for cold-start
# WorkIQ runs; bumping to 200s gives ~40s margin.
_WORK_IQ_TIMEOUT_CAP_SECONDS = 200.0

_APPROVAL_KEYWORDS = {
    "approve",
    "approved",
    "go",
    "ok",
    "yes",
    "承認",
    "了承",
    "進めて",
    "批准",
    "同意",
}


# --- SSE イベント定義 ---


class SSEEventType(StrEnum):
    """SSE イベント種別（§3.4 準拠）"""

    AGENT_PROGRESS = "agent_progress"
    TOOL_EVENT = "tool_event"
    TEXT = "text"
    IMAGE = "image"
    APPROVAL_REQUEST = "approval_request"
    ERROR = "error"
    DONE = "done"


def format_sse(event_type: str, data: dict) -> str:
    """SSE フォーマットに変換する"""
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _error_stream(message: str, code: str, *, status_code: int = 200) -> StreamingResponse:
    """単一 error event を返す共通レスポンス。"""
    return StreamingResponse(
        iter([format_sse(SSEEventType.ERROR, {"message": message, "code": code})]),
        status_code=status_code,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _is_approval_response(response_text: str) -> bool:
    """承認レスポンスかどうかを言語非依存で判定する。"""
    normalized = response_text.strip().lower()
    return any(keyword in normalized for keyword in _APPROVAL_KEYWORDS)


# 制御文字除去パターン（改行は許可）
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")
_RESPONSES_CITATION_RE = re.compile(
    r"[\s\uE000-\uF8FF]*cite[\uE000-\uF8FF]*(?:turn\d+[a-z_]+\d+(?:\s*,?\s*turn\d+[a-z_]+\d+)*)[\s\uE000-\uF8FF]*",
    re.IGNORECASE,
)
_BROCHURE_HTML_BLOCK_RE = re.compile(r"```html\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_EMAIL_ADDRESS_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_MANAGER_APPROVAL_TOKEN_METADATA_KEY = "manager_approval_callback_token"
_PENDING_APPROVAL_TOKEN_METADATA_KEY = "pending_approval_token"
_BACKGROUND_UPDATES_PENDING_METADATA_KEY = "background_updates_pending"
_USER_MESSAGES_METADATA_KEY = "user_messages"
_PIPELINE_TOTAL_STEPS = 5
_VIDEO_AGENT_SUBMISSION_MAX_WAIT_SECONDS = 180
_VIDEO_POLL_MAX_WAIT_SECONDS = 600
_VIDEO_BACKGROUND_PENDING_MESSAGE = "販促動画をバックグラウンドで生成しています。動画タブは完了後に自動更新されます。"
_VIDEO_SUBMISSION_TIMEOUT_MESSAGE = (
    "⚠️ 動画生成ジョブの送信がタイムアウトしました。企画書とブローシャは完了しています。"
    "時間をおいて再実行してください。"
)
_VIDEO_POLL_TIMEOUT_MESSAGE = (
    "⚠️ 販促動画の生成完了を確認できませんでした。Photo Avatar ジョブがタイムアウトまたは失敗した可能性があります。"
)


def _build_video_poll_completion_events(
    video_url: str | dict | None,
    *,
    background_update: bool = False,
    artifact_version: int | None = None,
) -> list[dict]:
    """動画ジョブのポーリング結果を保存用イベントへ正規化する。"""

    def _build_text_event(content: str, content_type: str) -> dict:
        data = {
            "content": content,
            "agent": "video-gen-agent",
            "content_type": content_type,
        }
        if background_update:
            data["background_update"] = True
        if artifact_version is not None:
            data["version"] = artifact_version
        return {"event": SSEEventType.TEXT.value, "data": data}

    if isinstance(video_url, dict):
        status = _sanitize_optional_text(str(video_url.get("status", ""))).lower()
        resolved_video_url = _sanitize_optional_text(str(video_url.get("video_url") or ""))
        detail = _sanitize_optional_text(str(video_url.get("message") or ""))

        if resolved_video_url.startswith("https://"):
            return [_build_text_event(resolved_video_url, "video")]

        if resolved_video_url:
            logger.warning("Photo Avatar: 無効な video_url を無視: %s", resolved_video_url[:100])

        if status in {"failed", "cancelled", "error"}:
            failure_message = "⚠️ 販促動画の生成に失敗しました。"
            if detail:
                failure_message = f"{failure_message} {detail}"
            return [_build_text_event(failure_message, "text")]

        if status == "timeout" and detail:
            return [_build_text_event(f"{_VIDEO_POLL_TIMEOUT_MESSAGE} {detail}", "text")]

    elif video_url and video_url.startswith("https://"):
        return [_build_text_event(video_url, "video")]
    elif video_url:
        logger.warning("Photo Avatar: 無効な video_url を無視: %s", str(video_url)[:100])

    return [_build_text_event(_VIDEO_POLL_TIMEOUT_MESSAGE, "text")]


class WorkflowSettings(TypedDict):
    """承認フローの設定。"""

    manager_approval_enabled: bool
    manager_email: str
    marketing_plan_runtime: NotRequired[str]
    work_iq_runtime: NotRequired[str]
    data_search_runtime: NotRequired[str]


MarketingPlanRuntime = Literal["legacy", "foundry_preprovisioned"]
WorkIQRuntime = Literal["graph_prefetch", "foundry_tool"]
DataSearchRuntime = Literal["legacy", "foundry_preprovisioned"]


class PendingApprovalContext(TypedDict):
    """承認待ちの企画書コンテキスト。"""

    user_input: str
    analysis_markdown: str
    plan_markdown: str
    model_settings: dict | None
    workflow_settings: WorkflowSettings | None
    approval_scope: str
    manager_callback_token: str | None
    owner_id: NotRequired[str]
    conversation_settings: NotRequired[ConversationSettings]
    work_iq_session: NotRequired[WorkIQSessionMetadata | None]
    previous_versions: NotRequired[list[dict[str, object]]]
    agent_metrics: NotRequired[dict[str, AgentMetricSnapshot]]
    initial_tool_calls: NotRequired[int]
    # 承認 POST を bearer-token 認証相当に格上げするための per-conversation 一時 token。
    # `chat()` が pending 保存時に発行し、approval_request イベントで client に返す。
    # client は `/api/chat/{id}/approve` の body に `approval_token` として echo する。
    approval_token: NotRequired[str]


class AgentExecutionOutcome(TypedDict):
    """単一エージェント実行の結果。"""

    events: list[str]
    text: str
    success: bool
    latency_seconds: float
    tool_calls: int
    total_tokens: int
    prompt_tokens: NotRequired[int]
    completion_tokens: NotRequired[int]
    estimated_cost_usd: NotRequired[float]


def _build_video_submission_timeout_outcome() -> AgentExecutionOutcome:
    """video agent のジョブ送信が長時間戻らない場合に、UI を完了/注意状態へ進める。"""
    return {
        "events": [
            format_sse(
                SSEEventType.AGENT_PROGRESS,
                {
                    "agent": "video-gen-agent",
                    "status": "running",
                    "step": _PIPELINE_TOTAL_STEPS,
                    "total_steps": _PIPELINE_TOTAL_STEPS,
                },
            ),
            format_sse(
                SSEEventType.TEXT,
                {
                    "content": _VIDEO_SUBMISSION_TIMEOUT_MESSAGE,
                    "agent": "video-gen-agent",
                    "content_type": "text",
                },
            ),
            _format_tool_event_sse(
                _build_agent_tool_event(
                    "generate_promo_video",
                    "failed",
                    agent_name="video-gen-agent",
                    step=_PIPELINE_TOTAL_STEPS,
                    source="foundry",
                    provider="foundry",
                    error_code="VIDEO_SUBMISSION_TIMEOUT",
                    error_message="Video generation agent did not submit the Photo Avatar job before the timeout.",
                )
            ),
            format_sse(
                SSEEventType.AGENT_PROGRESS,
                {
                    "agent": "video-gen-agent",
                    "status": "completed",
                    "step": _PIPELINE_TOTAL_STEPS,
                    "total_steps": _PIPELINE_TOTAL_STEPS,
                },
            ),
        ],
        "text": _VIDEO_SUBMISSION_TIMEOUT_MESSAGE,
        "success": False,
        "latency_seconds": float(_VIDEO_AGENT_SUBMISSION_MAX_WAIT_SECONDS),
        "tool_calls": 0,
        "total_tokens": 0,
    }


def _build_agent_failure_outcome(
    events: list[str],
    *,
    agent_name: str,
    step: int,
    total_steps: int,
    start_time: float,
    text: str = "",
) -> AgentExecutionOutcome:
    """エージェント失敗時の outcome を一貫した形で組み立てる。

    UI の workflow stepper は ``agent_progress`` の ``completed`` ステータスを受け取って
    初めてその step の spinner を停止する。失敗パスで terminal ``agent_progress`` を
    送らないと、video-gen-agent などで例外が起きたときに UI が永遠に "実行中" 表示
    のままになる (Bug #3)。本ヘルパーを通すことで、success / failure いずれの経路でも
    必ず terminal ``agent_progress`` が SSE ストリームに乗ることを保証する。
    """
    events.append(
        format_sse(
            SSEEventType.AGENT_PROGRESS,
            {
                "agent": agent_name,
                "status": "completed",
                "step": step,
                "total_steps": total_steps,
            },
        )
    )
    elapsed = round(time.monotonic() - start_time, 1)
    return {
        "events": events,
        "text": text,
        "success": False,
        "latency_seconds": elapsed,
        "tool_calls": 0,
        "total_tokens": 0,
    }


async def _await_video_submission_outcome(video_outcome_task: asyncio.Task[AgentExecutionOutcome]) -> AgentExecutionOutcome:
    """video agent のジョブ送信待ちを bounded にし、SSE の完了をブロックしない。"""
    try:
        return await asyncio.wait_for(video_outcome_task, timeout=_VIDEO_AGENT_SUBMISSION_MAX_WAIT_SECONDS)
    except TimeoutError:
        logger.warning(
            "video-gen-agent のジョブ送信が %.0f 秒以内に完了しませんでした",
            _VIDEO_AGENT_SUBMISSION_MAX_WAIT_SECONDS,
        )
        return _build_video_submission_timeout_outcome()


class TokenUsage(TypedDict, total=False):
    """モデル応答から抽出した token usage。"""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class AgentMetricSnapshot(TypedDict, total=False):
    """done.metrics 用の agent 別メトリクス。"""

    latency_seconds: float
    total_tokens: int
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float


class RefineContext(BaseModel):
    """改善リクエストの補助文脈。"""

    source: Literal["evaluation", "post_completion"] | None = Field(default=None)
    artifact_version: int | None = Field(default=None, ge=1)


class PostCompletionUpdateContext(TypedDict):
    """完了後にバックグラウンドで継続する処理の入力。"""

    conversation_id: str
    review_input: str
    revised_plan_markdown: str
    brochure_html: str
    video_job_id: str | None
    owner_id: str
    artifact_version: NotRequired[int]
    # Snapshot of messages at finally-time of /approve. Used by
    # _append_post_completion_updates to AVOID re-reading possibly-stale
    # Cosmos state (Bug 4: when the approval-time save silently fell back
    # to in-memory, a later Cosmos read returned the pre-approval doc and
    # subsequent background appends erased post-approval phases).
    base_messages_snapshot: NotRequired[list[dict]]
    base_user_input: NotRequired[str]
    base_user_messages: NotRequired[list[str]]


_pending_approvals: dict[str, PendingApprovalContext] = {}
# クライアント切断後も残す必要があるバックグラウンドタスクの参照保持。GC で先に消えないよう
# strong reference を保持し、完了時に discard する。
_BACKGROUND_TASK_REGISTRY: set[asyncio.Task] = set()
_WORK_IQ_SOURCE_LABELS = {
    "meeting_notes": "会議メモ",
    "emails": "メール",
    "teams_chats": "Teams チャット",
    "documents_notes": "文書 / ノート",
}
_WORK_IQ_VALID_SOURCES = frozenset(_WORK_IQ_SOURCE_LABELS.keys())
_WORK_IQ_BLOCKING_STATUSES = {
    "auth_required",
    "consent_required",
    "identity_mismatch",
    "unavailable",
    "timeout",
    "failed",
    "error",
}
# Prompt Agent 不在で Work IQ connector の無い legacy marketing-plan に退避したことを示す fallback 理由
_WORK_IQ_LEGACY_MARKETING_PLAN_FALLBACK = "legacy_marketing_plan"
# marketing-plan 実行中に Foundry Work IQ が既に終端失敗として報告済みであることを示す status
_WORK_IQ_FOUNDRY_FAILURE_STATUSES = {"failed", "unavailable", "auth_required", "timeout"}
# running 送出済みの Foundry Work IQ invocation を閉じたとみなす終端 status
_WORK_IQ_FOUNDRY_TERMINAL_STATUSES = frozenset(
    {"completed", "failed", "timeout", "auth_required", "consent_required", "unavailable", "skipped", "partial"}
)
# running 後の早期終了で failed に上書きせず、そのまま終端 status として尊重する session status
_WORK_IQ_PRESERVED_ABORT_STATUSES = frozenset({"auth_required", "consent_required", "timeout"})
# agent 実行前の Work IQ preflight 拒否 (`_build_foundry_work_iq_blocked_events`) が返す error code
_WORK_IQ_PREFLIGHT_BLOCK_ERROR_CODES = frozenset({"WORKIQ_AUTH_REQUIRED", "WORKIQ_UNAVAILABLE"})


def _format_tool_event_sse(payload: ToolEventPayload) -> str:
    """Canonical tool_event payload を SSE へ変換する。"""
    return format_sse(SSEEventType.TOOL_EVENT, payload)


def _build_foundry_workiq_source_metadata(
    work_iq_session: WorkIQSessionMetadata | None,
) -> list[dict[str, object]]:
    """Foundry MCP 経由で Work IQ が成功したときの per-source metadata を組み立て、session に永続化する。

    Foundry MCP の出力は per-source attribution を含まないため、各選択ソースに対して
    `status="connector_used"` を返す（"使用済み" と断定せず "コネクタ実行済" として表現する）。
    件数や原文 preview は持たせず、UI が実行済み状態を確認できる非機密 summary だけを添える。
    結果は `work_iq_session["brief_source_metadata"]` にも保存し、永続化 / 再開 時にも UI が同じ
    badge を再現できるようにする。
    """
    if not isinstance(work_iq_session, dict):
        return []
    raw_scope = work_iq_session.get("source_scope")
    if not isinstance(raw_scope, list):
        return []

    seen: set[str] = set()
    metadata: list[dict[str, object]] = []
    for raw_source in raw_scope:
        source = _sanitize_optional_text(raw_source)
        if not source or source in seen or source not in _WORK_IQ_VALID_SOURCES:
            continue
        seen.add(source)
        label = _WORK_IQ_SOURCE_LABELS[source]
        metadata.append(
            {
                "source": source,
                "label": label,
                "status": "connector_used",
                "summary": f"「{label}」は Foundry Work IQ MCP connector 経由で確認しました（件数・原文プレビューは表示しません）。",
            }
        )

    if metadata:
        work_iq_session["brief_source_metadata"] = metadata
    else:
        work_iq_session.pop("brief_source_metadata", None)
    return metadata


def _build_agent_tool_event(
    tool_name: str,
    status: str,
    *,
    agent_name: str,
    step: int,
    display_name: str | None = None,
    source: str | None = None,
    provider: str | None = None,
    version: int | None = None,
    round_number: int | None = None,
    fallback: str | None = None,
    inferred: bool = False,
    background_update: bool = False,
    started_at: str | None = None,
    finished_at: str | None = None,
    duration_ms: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    source_scope: list[str] | None = None,
    evidence: list[Mapping[str, object]] | None = None,
    charts: list[Mapping[str, object]] | None = None,
    source_metadata: Sequence[Mapping[str, object]] | None = None,
    invocation_id: str | None = None,
) -> ToolEventPayload:
    """agent 実行由来の canonical tool_event payload を構築する。"""
    return build_tool_event_data(
        tool_name,
        status,
        agent_name=agent_name,
        step=step,
        step_key=resolve_step_key(agent_name),
        display_name=display_name,
        source=source,
        provider=provider,
        version=version,
        round_number=round_number,
        fallback=fallback,
        inferred=inferred,
        background_update=background_update,
        started_at=started_at,
        finished_at=finished_at,
        duration_ms=duration_ms,
        error_code=error_code,
        error_message=error_message,
        source_scope=source_scope,
        evidence=evidence,
        charts=charts,
        source_metadata=source_metadata,
        invocation_id=invocation_id,
    )


def _new_work_iq_invocation_id() -> str:
    """Foundry Work IQ 1 試行分の running / 終端 event を束ねる invocation_id を発行する。"""
    return uuid.uuid4().hex[:12]


def _dedupe_tool_event_payloads(events: list[ToolEventPayload]) -> list[ToolEventPayload]:
    """同一 tool/status/agent/step/source/fallback/invocation の重複イベントを順序を保って除外する。

    fallback を key に含めることで、ローカル代替で終わった事前検索 (`fallback` 付き) が
    後続の grounded な実検索 (`fallback` なし) を潰さないようにする。`invocation_id` も key に
    含め、同じ tool の別 invocation (例: grounded prefetch + モデル起点の KB 検索 2 回) は
    evidence と tool_calls 件数を保ったまま全件残す。同一 key (= 同一 invocation の重複 emit) が
    再出現し、後続だけが evidence を持つ場合はより情報量の多い後続 event を採用する。
    """
    deduped: list[ToolEventPayload] = []
    index_by_key: dict[tuple[str, str, str, str, str, str, str], int] = {}
    for event in events:
        key = (
            str(event.get("tool", "")),
            str(event.get("status", "")),
            str(event.get("agent", "")),
            str(event.get("step_key", "")),
            str(event.get("source", "")),
            str(event.get("fallback") or ""),
            str(event.get("invocation_id") or ""),
        )
        existing_index = index_by_key.get(key)
        if existing_index is None:
            index_by_key[key] = len(deduped)
            deduped.append(event)
            continue
        if event.get("evidence") and not deduped[existing_index].get("evidence"):
            deduped[existing_index] = event
    return deduped


class _InlineImageExtractor(HTMLParser):
    """HTML 内の data URI 画像を抽出する。"""

    def __init__(self) -> None:
        super().__init__()
        self.images: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "img":
            return
        attr_map = {key.lower(): value or "" for key, value in attrs}
        src = attr_map.get("src", "")
        if not src.startswith("data:image/"):
            return
        self.images.append({"url": src, "alt": attr_map.get("alt", "Generated image")})


def _sanitize_text(value: str) -> str:
    """前後空白除去・制御文字除去・空文字拒否の共通バリデーション"""
    value = value.strip()
    value = _CONTROL_CHAR_RE.sub("", value)
    if not value:
        raise ValueError("メッセージが空です")
    return value


def _sanitize_optional_text(value: object | None) -> str:
    """空文字を許可する軽量サニタイズ。"""
    if value is None:
        return ""
    return _CONTROL_CHAR_RE.sub("", str(value)).strip()


def _strip_response_citation_markers(value: str) -> str:
    """Responses/Web Search citation marker を本文から除去する。"""
    without_markers = _RESPONSES_CITATION_RE.sub(" ", value)
    without_markers = re.sub(r"[\uE000-\uF8FF]", "", without_markers)
    without_markers = re.sub(r"[ \t]+", " ", without_markers)
    without_markers = re.sub(r" *\n *", "\n", without_markers)
    return without_markers.strip()


def _extract_oauth_consent_link(oauth_consent_request: object) -> str:
    """oauth_consent_request から consent link を抽出する。"""
    for attr_name in ("consentLink", "consent_link", "authUri", "auth_uri"):
        raw_value = getattr(oauth_consent_request, attr_name, "")
        if isinstance(raw_value, str):
            link = _sanitize_optional_text(raw_value)
            if link:
                return link

    as_dict = getattr(oauth_consent_request, "as_dict", None)
    if callable(as_dict):
        try:
            payload = as_dict()
        except (TypeError, ValueError, RuntimeError, OSError):
            payload = None
        if isinstance(payload, dict):
            for key in ("consentLink", "consent_link", "authUri", "auth_uri"):
                raw_value = payload.get(key)
                if isinstance(raw_value, str):
                    link = _sanitize_optional_text(raw_value)
                    if link:
                        return link
    return ""


def _resolve_context_owner_lookup(
    context: Mapping[str, object] | None,
    fallback_owner_id: str | None = None,
) -> tuple[str, bool]:
    """context と fallback から会話 lookup 用の owner 条件を組み立てる。"""
    normalized_fallback_owner_id = _sanitize_optional_text(fallback_owner_id)
    owner_id_provided = normalized_fallback_owner_id != ""
    raw_owner_id: object | None = None
    if context is not None:
        owner_id_provided = owner_id_provided or "owner_id" in context
        raw_owner_id = context.get("owner_id")
    owner_id = _sanitize_optional_text(str(raw_owner_id or normalized_fallback_owner_id))
    return owner_id, not owner_id_provided


def _pending_approval_key(conversation_id: str, owner_id: str | None = None) -> str:
    """pending approval の辞書キーを返す。"""
    normalized_owner_id = _sanitize_optional_text(owner_id)
    return f"{normalized_owner_id}:{conversation_id}" if normalized_owner_id else conversation_id


def _get_pending_approval_context_from_memory(
    conversation_id: str,
    owner_id: str | None = None,
    approval_token: str | None = None,
) -> PendingApprovalContext | None:
    """in-memory pending approval を owner / token 単位で取得する。

    `approval_token` が渡された場合は最優先で照合する (定数時間比較)。
    トークン未指定 (legacy / 認証済ユーザー直接 lookup) の場合は owner_id 比較に
    フォールバックする。

    匿名フィンガープリント (anon-* prefix) の owner_id は同一クライアントでも
    リクエスト間で僅かなヘッダ揺らぎ (Connection 再利用や Envoy 経由の
    X-Forwarded-For 並び順) で安定しないことが実機で確認されている。
    会話 ID はサーバ側で発行する UUID4 (122 bit エントロピ) で推測不可能だが
    ID の漏洩リスクを考慮し、匿名同士の cross-owner アクセスは
    `approval_token` の一致を必須とする。
    """
    normalized_owner_id = _sanitize_optional_text(owner_id)
    normalized_token = _sanitize_optional_text(approval_token)

    if normalized_owner_id:
        direct = _pending_approvals.get(_pending_approval_key(conversation_id, normalized_owner_id))
        if isinstance(direct, dict) and _matches_approval_credentials(direct, normalized_owner_id, normalized_token):
            return direct

    legacy = _pending_approvals.get(conversation_id)
    if isinstance(legacy, dict) and _matches_approval_credentials(legacy, normalized_owner_id, normalized_token):
        return legacy

    for key, context in _pending_approvals.items():
        if not isinstance(context, dict):
            continue
        if key == conversation_id or key.endswith(f":{conversation_id}"):
            if _matches_approval_credentials(context, normalized_owner_id, normalized_token):
                return context
    return None


def _matches_approval_credentials(
    context: Mapping[str, object],
    lookup_owner_id: str,
    lookup_token: str,
) -> bool:
    """pending approval への access 権限を判定する。

    認証強度に応じた階層判定:
    - 両 token が提示されたら必ず一致必須 (定数時間比較) — 不一致は明示的拒否
    - 同一 owner_id (Entra Bearer 認証相当 or 同一 fingerprint) → 許可
    - cross-owner かつ token なし → 拒否 (ただし legacy 互換で anon-anon 旧 entry のみ許可)

    Server-internal lookup (save_conversation 等) は owner_id を渡せば token 不要で動く。
    匿名 fingerprint 揺らぎは `_load_pending_approval_context` で token 必須化することで防ぐ。
    """
    stored_owner_id = _sanitize_optional_text(str(context.get("owner_id") or ""))
    stored_token = _sanitize_optional_text(str(context.get("approval_token") or ""))

    # 両 token が提示されたら必ず一致必須 (token mismatch は常に拒否)
    if stored_token and lookup_token:
        return hmac.compare_digest(stored_token, lookup_token)

    # legacy / 匿名 store path: どちらか empty owner → 許可
    if not stored_owner_id or not lookup_owner_id:
        return True

    # 厳密な owner_id 一致 → 許可 (server-internal lookup や 同一 fingerprint same-session)
    if stored_owner_id == lookup_owner_id:
        return True

    # Cross-owner かつ token 不在 → legacy 互換で anon-anon 旧 entry のみ許可
    if not stored_token and not lookup_token:
        if stored_owner_id.startswith("anon-") and lookup_owner_id.startswith("anon-"):
            return True
    return False


def _can_access_pending_approval(stored_owner_id: str, lookup_owner_id: str) -> bool:
    """後方互換のための薄い wrapper。新コードは `_matches_approval_credentials` を使う。"""
    if not stored_owner_id or not lookup_owner_id:
        return True
    if stored_owner_id == lookup_owner_id:
        return True
    if stored_owner_id.startswith("anon-") and lookup_owner_id.startswith("anon-"):
        return True
    return False


def _store_pending_approval_context(conversation_id: str, context: PendingApprovalContext) -> None:
    """pending approval を owner 付きキーで保存する。"""
    owner_id = _sanitize_optional_text(str(context.get("owner_id") or ""))
    _pending_approvals[_pending_approval_key(conversation_id, owner_id)] = context


def _pop_pending_approval_context(conversation_id: str, owner_id: str | None = None) -> PendingApprovalContext | None:
    """pending approval を owner 単位で破棄する。"""
    normalized_owner_id = _sanitize_optional_text(owner_id)
    candidates = [_pending_approval_key(conversation_id, normalized_owner_id)] if normalized_owner_id else [conversation_id]
    if conversation_id not in candidates:
        candidates.append(conversation_id)

    for candidate in candidates:
        context = _pending_approvals.pop(candidate, None)
        if isinstance(context, dict):
            return context

    for key in list(_pending_approvals.keys()):
        if key.endswith(f":{conversation_id}"):
            context = _pending_approvals.pop(key)
            if isinstance(context, dict):
                return context
    return None


def _create_manager_callback_token() -> str:
    """外部 workflow callback 用の共有トークンを生成する。"""
    return secrets.token_urlsafe(32)


def _build_manager_callback_url(base_url: str, conversation_id: str) -> str:
    """manager approval callback URL を構築する。"""
    normalized_base_url = base_url.rstrip("/")
    encoded_conversation_id = urllib.parse.quote(conversation_id, safe="")
    return f"{normalized_base_url}/api/chat/{encoded_conversation_id}/manager-approval-callback"


def _build_manager_approval_url(base_url: str, conversation_id: str, approval_token: str) -> str:
    """上司向け承認ページ URL を構築する。"""
    normalized_base_url = base_url.rstrip("/")
    query = urllib.parse.urlencode({"manager_conversation_id": conversation_id})
    fragment = urllib.parse.urlencode({"manager_approval_token": approval_token})
    return f"{normalized_base_url}/?{query}#{fragment}"


def _build_public_base_url(request: Request) -> str:
    """設定済みの公開 URL または現在の request.base_url を返す。"""
    configured_base_url = _sanitize_optional_text(get_settings().get("public_app_base_url")).rstrip("/")
    if configured_base_url:
        return configured_base_url
    return str(request.base_url).rstrip("/")


def _get_conversation_metadata(conversation: dict | None) -> dict[str, object]:
    """会話ドキュメントの metadata を安全に取り出す。"""
    if not isinstance(conversation, dict):
        return {}
    metadata = conversation.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    return dict(metadata)


def _get_conversation_owner_id(conversation: dict | None) -> str:
    """保存済み会話の owner_id を返す。"""
    if not isinstance(conversation, dict):
        return ""
    return _sanitize_optional_text(str(conversation.get("user_id", "")))


def _get_conversation_settings(conversation: dict | None) -> ConversationSettings:
    """保存済み metadata から conversation_settings を復元する。"""
    return get_conversation_settings_from_metadata(_get_conversation_metadata(conversation))


def _get_work_iq_session_from_conversation(conversation: dict | None) -> WorkIQSessionMetadata | None:
    """保存済み metadata から sanitized Work IQ session を復元する。"""
    metadata = _get_conversation_metadata(conversation)
    return sanitize_work_iq_session_for_storage(metadata.get(WORK_IQ_SESSION_METADATA_KEY))


def _get_manager_callback_token_from_conversation(conversation: dict | None) -> str:
    """保存済み会話 metadata から callback token を取得する。"""
    metadata = _get_conversation_metadata(conversation)
    value = metadata.get(_MANAGER_APPROVAL_TOKEN_METADATA_KEY)
    return _sanitize_optional_text(str(value) if value is not None else "")


def _get_pending_approval_token_from_conversation(conversation: dict | None) -> str:
    """保存済み会話 metadata から pending approval token を取得する。"""
    metadata = _get_conversation_metadata(conversation)
    value = metadata.get(_PENDING_APPROVAL_TOKEN_METADATA_KEY)
    return _sanitize_optional_text(str(value) if value is not None else "")


def _has_background_updates_pending(conversation: dict | None) -> bool:
    """保存済み会話 metadata から background update の pending 状態を返す。"""
    metadata = _get_conversation_metadata(conversation)
    return _to_bool(metadata.get(_BACKGROUND_UPDATES_PENDING_METADATA_KEY))


def _extract_user_message_history(conversation: dict | None) -> list[str]:
    """保存済み metadata からユーザー入力履歴を復元する。"""
    metadata = _get_conversation_metadata(conversation)
    raw_messages = metadata.get(_USER_MESSAGES_METADATA_KEY)
    restored_messages: list[str] = []

    if isinstance(raw_messages, list):
        for value in raw_messages:
            if not isinstance(value, str):
                continue
            sanitized = _sanitize_optional_text(value)
            if sanitized:
                restored_messages.append(sanitized)

    if restored_messages:
        return restored_messages

    if not isinstance(conversation, dict):
        return []

    fallback_input = _sanitize_optional_text(str(conversation.get("input", "")))
    return [fallback_input] if fallback_input else []


def _append_user_message_history(conversation: dict | None, message: str | None = None) -> list[str]:
    """既存履歴へ新しいユーザー入力を追加する。"""
    history = _extract_user_message_history(conversation)
    sanitized_message = _sanitize_optional_text(message)
    if not sanitized_message:
        return history
    return [*history, sanitized_message]


def _extract_latest_evaluation_result(
    conversation: dict | None,
    artifact_version: int | None = None,
) -> dict | None:
    """保存済み会話から対象 version の最新 evaluation_result を返す。"""
    if not isinstance(conversation, dict):
        return None
    latest: dict | None = None
    for message in conversation.get("messages", []):
        if not isinstance(message, dict) or message.get("event") != "evaluation_result":
            continue
        data = message.get("data")
        if not isinstance(data, dict):
            continue
        if artifact_version is not None:
            try:
                event_version = int(data.get("version", 0) or 0)
            except (TypeError, ValueError):
                continue
            if event_version != artifact_version:
                continue
        result = data.get("result")
        if isinstance(result, dict):
            latest = result
    return latest


def _extract_latest_agent_text(conversation: dict | None, agent_names: set[str]) -> str:
    """対象エージェント群の最新 text イベントを返す。"""
    if not isinstance(conversation, dict):
        return ""
    latest_text = ""
    for message in conversation.get("messages", []):
        if not isinstance(message, dict) or message.get("event") != SSEEventType.TEXT.value:
            continue
        data = message.get("data")
        if not isinstance(data, dict):
            continue
        if data.get("agent") not in agent_names:
            continue
        content = data.get("content")
        if isinstance(content, str) and content:
            latest_text = content
    return latest_text


def _count_completed_artifact_versions(events: object) -> int:
    """done イベント数から確定済み成果物 version 数を返す。"""
    if not isinstance(events, list):
        return 0
    return sum(
        1
        for event in events
        if isinstance(event, dict) and event.get("event") == SSEEventType.DONE.value
    )


def _coerce_artifact_version(value: object) -> int | None:
    """artifact version を正の int へ安全に正規化する。"""
    try:
        version = int(value)
    except (TypeError, ValueError):
        return None
    return version if version > 0 else None


def _extract_agent_text_for_version(
    conversation: dict | None,
    agent_names: set[str],
    artifact_version: int | None,
) -> str:
    """指定 artifact version 内の対象 agent の最新 text を返す。"""
    if artifact_version is None:
        return _extract_latest_agent_text(conversation, agent_names)
    if not isinstance(conversation, dict):
        return ""

    target_version = max(1, artifact_version)
    current_version = 1
    latest_text = ""

    for message in conversation.get("messages", []):
        if not isinstance(message, dict):
            continue

        event_name = message.get("event")
        data = message.get("data")

        if current_version == target_version and event_name == SSEEventType.TEXT.value and isinstance(data, dict):
            if data.get("agent") in agent_names:
                content = data.get("content")
                if isinstance(content, str) and content:
                    latest_text = content

        if event_name == SSEEventType.DONE.value:
            if current_version >= target_version:
                break
            current_version += 1

    return latest_text


def _format_improvement_brief_for_prompt(result: ImprovementBriefResult, original_feedback: str) -> str:
    """MCP の改善ブリーフを agent 用プロンプトへ整形する。"""
    lines: list[str] = []
    evaluation_summary = _sanitize_optional_text(result["evaluation_summary"])
    if evaluation_summary:
        lines.extend(["## 評価サマリ", evaluation_summary, ""])

    improvement_brief = _sanitize_optional_text(result["improvement_brief"])
    if improvement_brief:
        lines.extend(["## 改善ブリーフ", improvement_brief, ""])

    if result["priority_issues"]:
        lines.append("## 優先課題")
        for issue in result["priority_issues"]:
            lines.append(f"- {issue['label']}: {issue['suggested_action']}（{issue['reason']}）")
        lines.append("")

    if result["must_keep"]:
        lines.append("## 維持すべき要素")
        for item in result["must_keep"]:
            lines.append(f"- {item}")
        lines.append("")

    lines.extend(["## 元の評価フィードバック", original_feedback])
    return "\n".join(lines)


def _format_work_iq_brief_for_prompt(work_iq_session: WorkIQSessionMetadata | None) -> str:
    """保存済み Work IQ brief を agent prompt へ整形する。"""
    if not isinstance(work_iq_session, dict):
        return ""

    brief_summary = _sanitize_optional_text(work_iq_session.get("brief_summary"))
    if not brief_summary:
        return ""

    lines = [
        "## Work IQ の職場コンテキスト",
        brief_summary,
    ]
    raw_source_metadata = work_iq_session.get("brief_source_metadata")
    if isinstance(raw_source_metadata, list):
        source_lines: list[str] = []
        for item in raw_source_metadata:
            if not isinstance(item, dict):
                continue
            source = _sanitize_optional_text(item.get("source"))
            if not source:
                continue
            label = _sanitize_optional_text(item.get("label")) or _WORK_IQ_SOURCE_LABELS.get(source, source)
            count = item.get("count")
            item_status = _sanitize_optional_text(item.get("status")).lower()
            if isinstance(count, int) and count > 0:
                source_lines.append(f"- {label}: {count} 件")
            elif item_status == "connector_used":
                # Foundry MCP 経由は per-source attribution が無いため、prompt 側ではソースを列挙しない
                # (LLM に「全ソース参照済み」と誤認させない)。UI には connector_used バッジで表示する。
                continue
            else:
                source_lines.append(f"- {label}")
        if source_lines:
            lines.extend(["", "### 参照ソース", *source_lines])
    return "\n".join(lines)


def _build_work_iq_tool_event_data(
    work_iq_session: WorkIQSessionMetadata,
    status: str,
    *,
    work_iq_runtime: WorkIQRuntime = "graph_prefetch",
    invocation_id: str | None = None,
) -> dict[str, object]:
    """Work IQ status を UI 向け tool_event payload に整形する。

    `workiq_foundry_tool` event は試行ごとに一意な `invocation_id` を持たせ、同一 version 内の
    別 revision の Work IQ 試行が UI の collapse で 1 件に潰れないようにする。running と終端を
    束ねる場合は呼び出し元が同じ `invocation_id` を渡す。
    completed 以外 (auth_required / failed / timeout など) では、前 revision の Foundry 成功時に
    保存した `connector_used` attribution を載せず、失敗 event が stale な成功 badge を表示しないようにする。
    """
    raw_source_metadata = work_iq_session.get("brief_source_metadata")
    source_metadata: Sequence[Mapping[str, object]] | None = None
    if isinstance(raw_source_metadata, list) and raw_source_metadata:
        cleaned: list[Mapping[str, object]] = [
            item
            for item in raw_source_metadata
            if isinstance(item, Mapping)
            and (status == "completed" or _sanitize_optional_text(item.get("status")).lower() != "connector_used")
        ]
        source_metadata = cleaned or None

    resolved_invocation_id = _sanitize_optional_text(invocation_id)
    if not resolved_invocation_id and work_iq_runtime == "foundry_tool":
        resolved_invocation_id = _new_work_iq_invocation_id()

    payload: dict[str, object] = _build_agent_tool_event(
        "workiq_foundry_tool" if work_iq_runtime == "foundry_tool" else "generate_workplace_context_brief",
        status,
        agent_name="marketing-plan-agent",
        step=2,
        source="workiq",
        provider="foundry" if work_iq_runtime == "foundry_tool" else "workiq",
        display_name="Work IQ context tools" if work_iq_runtime == "foundry_tool" else None,
        source_scope=None,
        source_metadata=source_metadata,
        invocation_id=resolved_invocation_id or None,
    )
    source_scope = work_iq_session.get("source_scope")
    if isinstance(source_scope, list) and source_scope:
        payload["source_scope"] = list(source_scope)
    return payload


def _resolve_stored_foundry_work_iq_blocking_status(
    work_iq_session: WorkIQSessionMetadata | None,
    *,
    work_iq_runtime: WorkIQRuntime,
) -> str:
    """session に保存済みの Foundry Work IQ 拒否状態 (認証 / 同意 / identity 不一致など) を返す。"""
    if (
        work_iq_runtime != "foundry_tool"
        or not isinstance(work_iq_session, dict)
        or not work_iq_session.get("enabled")
    ):
        return ""
    status = _sanitize_optional_text(work_iq_session.get("status") or work_iq_session.get("warning_code")).lower()
    if status not in _WORK_IQ_BLOCKING_STATUSES:
        return ""
    # 前回 revision が legacy marketing-plan へ退避して記録した unavailable では修正を止めず、
    # Foundry 経路を再試行する (結果は _reconcile_foundry_work_iq_after_marketing_plan で再判定する)
    legacy_plan_fallback = (
        status == "unavailable"
        and _sanitize_optional_text(work_iq_session.get("fallback_reason")) == _WORK_IQ_LEGACY_MARKETING_PLAN_FALLBACK
    )
    return "" if legacy_plan_fallback else status


def _resolve_foundry_work_iq_blocking_status(
    work_iq_session: WorkIQSessionMetadata | None,
    *,
    work_iq_runtime: WorkIQRuntime,
    work_iq_access_token: str,
) -> str:
    """Foundry Work IQ 実行前に fail-closed すべき状態を返す。"""
    if (
        work_iq_runtime != "foundry_tool"
        or not isinstance(work_iq_session, dict)
        or not work_iq_session.get("enabled")
    ):
        return ""
    stored_status = _resolve_stored_foundry_work_iq_blocking_status(work_iq_session, work_iq_runtime=work_iq_runtime)
    if stored_status:
        return stored_status
    if not _sanitize_optional_text(work_iq_access_token):
        return "auth_required"
    return ""


def _build_work_iq_blocked_error(status: str) -> dict[str, str]:
    """Foundry Work IQ が使えない場合の UI 向けエラー情報を返す。"""
    messages = {
        "auth_required": "Work IQ を使うにはサインインが必要です。サインイン後に再試行してください。",
        "consent_required": "Work IQ を使うには追加の権限同意が必要です。権限付与後に再試行してください。",
        "identity_mismatch": "Work IQ のサインイン情報が会話の所有者と一致しません。同じアカウントで再度サインインしてください。",
        "unavailable": "Work IQ が利用できないため、Foundry 経路を安全に続行できません。時間をおいて再試行してください。",
        "timeout": "Work IQ の応答がタイムアウトしました。Graph 先読み経路で再試行するか、時間をおいて再実行してください。",
        "failed": "Work IQ の利用準備に失敗したため、企画書生成を停止しました。再試行してください。",
        "error": "Work IQ の利用準備中にエラーが発生したため、企画書生成を停止しました。",
    }
    return {
        "message": messages.get(status, "Work IQ が利用できないため、企画書生成を停止しました。"),
        "code": "WORKIQ_AUTH_REQUIRED" if status in {"auth_required", "consent_required", "identity_mismatch"} else "WORKIQ_UNAVAILABLE",
    }


def _build_foundry_work_iq_blocked_events(
    work_iq_session: WorkIQSessionMetadata | None,
    *,
    workflow_settings: WorkflowSettings | None,
    work_iq_access_token: str,
) -> list[str]:
    """Foundry Work IQ が未認証なら agent 実行前に明示的な SSE error を返す。"""
    work_iq_runtime = _resolve_work_iq_runtime(workflow_settings)
    blocking_status = _resolve_foundry_work_iq_blocking_status(
        work_iq_session,
        work_iq_runtime=work_iq_runtime,
        work_iq_access_token=work_iq_access_token,
    )
    if not blocking_status or not isinstance(work_iq_session, dict):
        return []

    # token 欠落は一時的な preflight 失敗なので、pending approval context と共有する保存済み session を
    # 書き換えず shallow copy で event を組み立てる (後続の token 付き修正を恒久的に止めない)。
    # session に永続化済みの拒否状態 (認証 / 同意 / identity 不一致など) はそのまま反映する。
    stored_blocking_status = _resolve_stored_foundry_work_iq_blocking_status(
        work_iq_session,
        work_iq_runtime=work_iq_runtime,
    )
    event_work_iq_session = work_iq_session if stored_blocking_status else work_iq_session.copy()
    event_work_iq_session["status"] = blocking_status
    event_work_iq_session["warning_code"] = blocking_status
    tool_event = _build_work_iq_tool_event_data(
        event_work_iq_session,
        blocking_status,
        work_iq_runtime=work_iq_runtime,
    )
    if blocking_status in {"auth_required", "consent_required", "identity_mismatch"}:
        tool_event["error_code"] = "WORKIQ_AUTH_REQUIRED"
    else:
        tool_event["error_code"] = "WORKIQ_UNAVAILABLE"
    return [
        _format_tool_event_sse(tool_event),
        format_sse(SSEEventType.ERROR, _build_work_iq_blocked_error(blocking_status)),
    ]


def _is_work_iq_preflight_block_stream(collected_events: Sequence[Mapping[str, object]]) -> bool:
    """保存用 event 列が `_build_foundry_work_iq_blocked_events` の preflight 拒否だけか判定する。

    preflight 拒否は agent を実行せず Work IQ tool_event と error だけを返すため、agent_progress を
    伴う失敗 (agent 実行中の OBO 失敗など) や成功した修正とは区別できる。
    """
    has_error = False
    for event in collected_events:
        event_name = event.get("event")
        data = event.get("data")
        if not isinstance(data, Mapping):
            return False
        if event_name == SSEEventType.TOOL_EVENT:
            if (
                data.get("tool") not in {"workiq_foundry_tool", "generate_workplace_context_brief"}
                or data.get("status") not in _WORK_IQ_BLOCKING_STATUSES
                or data.get("error_code") not in _WORK_IQ_PREFLIGHT_BLOCK_ERROR_CODES
            ):
                return False
        elif event_name == SSEEventType.ERROR:
            if data.get("code") not in _WORK_IQ_PREFLIGHT_BLOCK_ERROR_CODES:
                return False
            has_error = True
        else:
            return False
    return has_error


def _should_preserve_pending_approval_after_refine(
    collected_events: Sequence[Mapping[str, object]],
    *,
    conversation_id: str,
    owner_id: str,
    approval_token: str,
) -> bool:
    """承認待ち修正が Work IQ preflight 拒否だけで終わり、pending approval が有効なままか判定する。

    preflight 拒否は企画書も approval_token も変更しないため、`error` で保存すると永続化済みの
    `awaiting_approval` / `pending_approval_token` を失い、再起動後に有効な token で再試行しても
    承認待ちを復元できなくなる。
    """
    if not _is_work_iq_preflight_block_stream(collected_events):
        return False
    return _get_pending_approval_context_from_memory(conversation_id, owner_id, approval_token) is not None


def _build_evaluation_refine_workflow_settings(workflow_settings: WorkflowSettings | None) -> WorkflowSettings:
    """評価改善では Work IQ tool を再実行しない Agent Framework 経路に固定する。"""
    source = workflow_settings or {}
    return {
        "manager_approval_enabled": _to_bool(source.get("manager_approval_enabled")),
        "manager_email": _sanitize_optional_text(source.get("manager_email")),
        "marketing_plan_runtime": "legacy",
        "work_iq_runtime": "graph_prefetch",
        "data_search_runtime": "legacy",
    }


def _iter_sse_tool_event_payloads(raw_events: object) -> Iterator[tuple[str, dict[str, object]]]:
    """SSE 文字列配列から tool_event の (元 SSE, payload) を順に取り出す。"""
    if not isinstance(raw_events, list):
        return
    for event in raw_events:
        if not isinstance(event, str):
            continue
        lines = event.strip().split("\n")
        event_type = lines[0].replace("event: ", "") if lines else ""
        if event_type != SSEEventType.TOOL_EVENT:
            continue
        try:
            payload = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            yield event, payload


def _extract_terminal_tool_events(
    raw_events: object,
    *,
    tool_names: set[str],
    statuses: set[str],
) -> list[str]:
    """SSE 配列から fallback 後も残すべき終端 tool_event を抽出する。"""
    matched_events: list[str] = []
    for event, payload in _iter_sse_tool_event_payloads(raw_events):
        tool_name = _sanitize_optional_text(payload.get("tool"))
        status = _sanitize_optional_text(payload.get("status"))
        if tool_name not in tool_names or status not in statuses:
            continue
        matched_events.append(event)
    return matched_events


def _drop_foundry_connector_source_metadata(work_iq_session: WorkIQSessionMetadata) -> None:
    """Foundry MCP 由来の connector_used attribution だけを brief_source_metadata から除去する。

    Graph prefetch 由来の再利用可能な metadata は残し、何も残らなければ key ごと削除する。
    """
    raw_source_metadata = work_iq_session.get("brief_source_metadata")
    remaining: list[Mapping[str, object]] = []
    if isinstance(raw_source_metadata, list):
        remaining = [
            item
            for item in raw_source_metadata
            if isinstance(item, Mapping) and _sanitize_optional_text(item.get("status")).lower() != "connector_used"
        ]
    if remaining:
        work_iq_session["brief_source_metadata"] = remaining
    else:
        work_iq_session.pop("brief_source_metadata", None)


def _reconcile_foundry_work_iq_after_marketing_plan(
    work_iq_session: WorkIQSessionMetadata | None,
    *,
    work_iq_runtime: WorkIQRuntime,
    plan_outcome: Mapping[str, object],
    conversation_id: str = "",
    invocation_id: str | None = None,
) -> list[str]:
    """marketing-plan-agent 成功後に Foundry Work IQ の実使用有無を session と SSE へ反映する。

    初回フロー (`workflow_event_generator`) と承認前の修正 (`_refine_events`) の共通処理。
    - 終端 `workiq_foundry_tool` completed がある → completed に確定し、追加 event は出さない
    - この turn で graph_prefetch 退避 (`generate_workplace_context_brief` の終端 event) が走った →
      その結果を尊重して session を変更しない
    - それ以外 (Prompt Agent 不在で Work IQ connector の無い legacy marketing-plan に退避) →
      前回 revision の Foundry 成功 attribution (brief_source_metadata の connector_used) と completed を
      消して unavailable を記録し、終端 Work IQ event が未送出なら unavailable event を返す。
      以前の turn で保存した Graph brief (`brief_summary`) は再利用可能な職場コンテキストなので残す
    `invocation_id` は初回フローで送出済みの running event と unavailable event を束ねるために使う。
    """
    if (
        work_iq_runtime != "foundry_tool"
        or not isinstance(work_iq_session, dict)
        or not work_iq_session.get("enabled")
        or plan_outcome.get("success") is not True
    ):
        return []

    terminal_work_iq_statuses: set[str] = set()
    graph_prefetch_reported = False
    for _event, payload in _iter_sse_tool_event_payloads(plan_outcome.get("events")):
        tool_name = _sanitize_optional_text(payload.get("tool"))
        status = _sanitize_optional_text(payload.get("status"))
        if not status or status == "running":
            continue
        if tool_name == "workiq_foundry_tool":
            terminal_work_iq_statuses.add(status)
        elif tool_name == "generate_workplace_context_brief":
            graph_prefetch_reported = True

    if "completed" in terminal_work_iq_statuses:
        # _execute_agent が Work IQ MCP 呼び出しを確認した completed event を送出済みなので再送しない
        work_iq_session["status"] = "completed"
        work_iq_session.pop("warning_code", None)
        work_iq_session.pop("fallback_reason", None)
        return []
    if graph_prefetch_reported:
        work_iq_session.pop("fallback_reason", None)
        return []

    logger.warning(
        "marketing-plan-agent は Work IQ connector を使わずに完了しました (conversation=%s)。Work IQ を unavailable として記録します。",
        conversation_id,
    )
    work_iq_session["status"] = "unavailable"
    work_iq_session["warning_code"] = "unavailable"
    work_iq_session["fallback_reason"] = _WORK_IQ_LEGACY_MARKETING_PLAN_FALLBACK
    _drop_foundry_connector_source_metadata(work_iq_session)
    if terminal_work_iq_statuses & _WORK_IQ_FOUNDRY_FAILURE_STATUSES:
        return []
    unavailable_event = _build_work_iq_tool_event_data(
        work_iq_session,
        "unavailable",
        work_iq_runtime=work_iq_runtime,
        invocation_id=invocation_id,
    )
    unavailable_event["fallback"] = _WORK_IQ_LEGACY_MARKETING_PLAN_FALLBACK
    # Foundry 試行の unavailable には Graph brief 由来の metadata も載せず、UI の connector badge を残さない
    unavailable_event.pop("source_metadata", None)
    return [format_sse(SSEEventType.TOOL_EVENT, unavailable_event)]


def _has_foundry_work_iq_terminal_event(raw_events: object, invocation_id: str) -> bool:
    """`invocation_id` の running を閉じる終端 `workiq_foundry_tool` event が SSE 配列にあるか判定する。

    invocation_id を持たない終端 event も同じ試行の終端として扱い、二重送出を避ける。
    """
    for _event, payload in _iter_sse_tool_event_payloads(raw_events):
        if _sanitize_optional_text(payload.get("tool")) != "workiq_foundry_tool":
            continue
        if _sanitize_optional_text(payload.get("status")) not in _WORK_IQ_FOUNDRY_TERMINAL_STATUSES:
            continue
        event_invocation_id = _sanitize_optional_text(payload.get("invocation_id"))
        if not event_invocation_id or event_invocation_id == invocation_id:
            return True
    return False


def _extract_last_sse_error_code(raw_events: object) -> str:
    """SSE 配列で最後に送出された error event の code を返す。"""
    if not isinstance(raw_events, list):
        return ""
    for event in reversed(raw_events):
        if not isinstance(event, str):
            continue
        lines = event.strip().split("\n")
        if not lines or lines[0].replace("event: ", "") != SSEEventType.ERROR:
            continue
        try:
            payload = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            return _sanitize_optional_text(payload.get("code"))
    return ""


def _build_foundry_work_iq_abort_events(
    work_iq_session: WorkIQSessionMetadata | None,
    *,
    invocation_id: str,
    emitted_events: Sequence[str] = (),
    reason_code: str = "",
) -> list[str]:
    """running 送出後に終端 event 無しで打ち切る場合の終端 `workiq_foundry_tool` event を返す。

    初回フローは marketing-plan 実行前に running を送出するため、分析不足 / deployment 不在 /
    agent 実行失敗 / 例外で打ち切ると UI の spinner が running のまま残る。`emitted_events` に
    同じ invocation の終端 event が無いときだけ 1 件返す (正常系や `_execute_agent` が終端を
    送出済みの失敗では二重送出しない)。session の auth_required / consent_required / timeout は
    上書きせず、それ以外は failed として記録する。stale な connector_used attribution は載せない。
    """
    if not invocation_id or not isinstance(work_iq_session, dict):
        return []
    if _has_foundry_work_iq_terminal_event(list(emitted_events), invocation_id):
        return []
    current_status = _sanitize_optional_text(work_iq_session.get("status")).lower()
    if current_status in _WORK_IQ_PRESERVED_ABORT_STATUSES:
        terminal_status = current_status
    else:
        terminal_status = "failed"
        work_iq_session["status"] = "failed"
        work_iq_session["warning_code"] = "failed"
    _drop_foundry_connector_source_metadata(work_iq_session)
    abort_event = _build_work_iq_tool_event_data(
        work_iq_session,
        terminal_status,
        work_iq_runtime="foundry_tool",
        invocation_id=invocation_id,
    )
    abort_event.pop("source_metadata", None)
    abort_event["error_code"] = "WORKIQ_NOT_COMPLETED"
    abort_event["error_message"] = (
        f"marketing-plan-agent stopped ({_sanitize_optional_text(reason_code) or 'UNKNOWN'}) "
        "before Foundry Work IQ completed."
    )
    return [format_sse(SSEEventType.TOOL_EVENT, abort_event)]


def _should_retry_marketing_plan_with_graph_prefetch(plan_outcome: dict[str, object]) -> bool:
    """Foundry Work IQ の失敗が graph_prefetch fallback 対象か判定する。"""
    if plan_outcome.get("success") is not False:
        return False

    for event in plan_outcome.get("events", []):
        if not isinstance(event, str):
            continue
        lines = event.strip().split("\n")
        event_name = lines[0].replace("event: ", "") if lines else ""
        if event_name != SSEEventType.TOOL_EVENT:
            continue
        try:
            payload = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if (
            payload.get("tool") == "workiq_foundry_tool"
            and (
                (
                    payload.get("status") == "auth_required"
                    and payload.get("error_code") == "WORKIQ_OBO_TOKEN_FAILED"
                )
                or (
                    payload.get("status") == "timeout"
                    and payload.get("error_code") == "WORKIQ_TIMEOUT"
                )
                or (
                    payload.get("status") == "failed"
                    and payload.get("error_code") in {"WORKIQ_NOT_USED", "WORKIQ_CALL_FAILED"}
                )
            )
        ):
            return True
    return False


def _extract_bearer_token(header_value: str) -> str:
    """Authorization ヘッダーから bearer token を安全に取り出す。"""
    value = _sanitize_optional_text(header_value)
    return value.split(" ", 1)[1] if value.lower().startswith("bearer ") else ""


async def _retry_marketing_plan_with_graph_prefetch(
    *,
    user_input: str,
    analysis_markdown: str,
    conversation_id: str,
    model_settings: dict | None,
    workflow_settings: WorkflowSettings | None,
    work_iq_session: WorkIQSessionMetadata,
    work_iq_access_token: str,
    work_iq_graph_access_token: str,
    user_time_zone: str,
) -> dict[str, object] | None:
    """Foundry Work IQ 失敗時に graph_prefetch へ安全に退避する。"""
    source_scope = work_iq_session.get("source_scope")
    if not isinstance(source_scope, list) or not source_scope:
        return None
    if not _sanitize_optional_text(work_iq_graph_access_token):
        return None

    fallback_events = [
        format_sse(
            SSEEventType.TOOL_EVENT,
            _build_work_iq_tool_event_data(
                work_iq_session,
                "running",
                work_iq_runtime="graph_prefetch",
            ),
        )
    ]

    try:
        logger.warning(
            "Foundry Work IQ marketing-plan failure detected. Falling back to graph_prefetch for conversation %s.",
            conversation_id,
        )
        work_iq_result = await generate_workplace_context_brief(
            user_input=user_input,
            source_scope=list(source_scope),
            access_token=work_iq_graph_access_token,
            user_time_zone=user_time_zone,
        )
        await _apply_work_iq_result_to_session(work_iq_session, work_iq_result)
        current_status = _sanitize_optional_text(work_iq_session.get("status")) or "completed"
        fallback_events.append(
            format_sse(
                SSEEventType.TOOL_EVENT,
                _build_work_iq_tool_event_data(
                    work_iq_session,
                    current_status,
                    work_iq_runtime="graph_prefetch",
                ),
            )
        )
        fallback_workflow_settings = dict(workflow_settings or {})
        fallback_workflow_settings["work_iq_runtime"] = "graph_prefetch"
        fallback_workflow_settings["marketing_plan_runtime"] = "legacy"
        fallback_input = _build_marketing_plan_prompt(
            user_input,
            analysis_markdown,
            work_iq_session,
            "graph_prefetch",
        )
    except ValueError as exc:
        logger.warning("graph_prefetch fallback preparation failed: %s", exc)
        if isinstance(work_iq_session, dict):
            work_iq_session["status"] = "failed"
            work_iq_session["warning_code"] = "failed"
        fallback_events.append(
            _format_tool_event_sse(
                _build_agent_tool_event(
                    "generate_workplace_context_brief",
                    "failed",
                    agent_name="marketing-plan-agent",
                    step=2,
                    source="workiq",
                    provider="workiq",
                    error_code="WORKIQ_GRAPH_PREFETCH_FAILED",
                    error_message="Work IQ Graph prefetch failed; continuing without workplace context.",
                    source_scope=list(source_scope),
                )
            )
        )
        fallback_workflow_settings = dict(workflow_settings or {})
        fallback_workflow_settings["work_iq_runtime"] = "graph_prefetch"
        fallback_workflow_settings["marketing_plan_runtime"] = "legacy"
        fallback_input = _build_marketing_plan_prompt(user_input, analysis_markdown, None, "graph_prefetch")
    except Exception as exc:
        logger.warning("graph_prefetch fallback prefetch failed: %s", exc)
        if isinstance(work_iq_session, dict):
            work_iq_session["status"] = "failed"
            work_iq_session["warning_code"] = "failed"
        fallback_events.append(
            _format_tool_event_sse(
                _build_agent_tool_event(
                    "generate_workplace_context_brief",
                    "failed",
                    agent_name="marketing-plan-agent",
                    step=2,
                    source="workiq",
                    provider="workiq",
                    error_code="WORKIQ_GRAPH_PREFETCH_FAILED",
                    error_message="Work IQ Graph prefetch failed; continuing without workplace context.",
                    source_scope=list(source_scope),
                )
            )
        )
        fallback_workflow_settings = dict(workflow_settings or {})
        fallback_workflow_settings["work_iq_runtime"] = "graph_prefetch"
        fallback_workflow_settings["marketing_plan_runtime"] = "legacy"
        fallback_input = _build_marketing_plan_prompt(user_input, analysis_markdown, None, "graph_prefetch")

    fallback_outcome = await _execute_agent_with_runtime(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input=fallback_input,
        conversation_id=conversation_id,
        model_settings=model_settings,
        workflow_settings=fallback_workflow_settings,
        work_iq_session=work_iq_session,
        work_iq_access_token="",
    )
    fallback_outcome["events"] = fallback_events + list(fallback_outcome.get("events", []))
    return fallback_outcome


async def _apply_work_iq_result_to_session(
    work_iq_session: WorkIQSessionMetadata,
    work_iq_result: dict[str, object],
) -> None:
    """Work IQ 取得結果を session metadata に反映する。"""
    brief_summary = _sanitize_optional_text(work_iq_result.get("brief_summary"))
    brief_status = _sanitize_optional_text(work_iq_result.get("status")) or "completed"
    warning_code = _sanitize_optional_text(work_iq_result.get("warning_code"))

    if brief_summary:
        shield_result = await check_tool_response(brief_summary)
        if shield_result.is_safe:
            work_iq_session["brief_summary"] = brief_summary
            raw_source_metadata = work_iq_result.get("brief_source_metadata")
            if isinstance(raw_source_metadata, list) and raw_source_metadata:
                work_iq_session["brief_source_metadata"] = raw_source_metadata
            else:
                work_iq_session.pop("brief_source_metadata", None)
            work_iq_session["status"] = "completed"
            work_iq_session.pop("warning_code", None)
            return

        work_iq_session.pop("brief_summary", None)
        work_iq_session.pop("brief_source_metadata", None)
        work_iq_session["status"] = "unavailable"
        work_iq_session["warning_code"] = "unavailable"
        return

    work_iq_session.pop("brief_summary", None)
    work_iq_session.pop("brief_source_metadata", None)
    # 空 summary は brief_status の値に関わらず "unavailable" に正規化する。
    # graph_prefetch / foundry_tool 双方で "completed" + 空 brief という不整合が
    # 観測されており、UI では Work IQ 利用済みのように見えて要約が空になる問題があった。
    if brief_status in ("completed", "succeeded", "success", ""):
        work_iq_session["status"] = "unavailable"
        work_iq_session["warning_code"] = warning_code or "empty_result"
        return
    work_iq_session["status"] = brief_status
    if warning_code:
        work_iq_session["warning_code"] = warning_code
    else:
        work_iq_session.pop("warning_code", None)


def _build_conversation_metadata_for_save(
    conversation_id: str,
    existing_conversation: dict | None,
    conversation_status: str,
    background_updates_pending: bool | None = None,
    user_messages: list[str] | None = None,
    owner_id: str | None = None,
    conversation_settings: ConversationSettings | None = None,
    work_iq_session: WorkIQSessionMetadata | None = None,
) -> dict | None:
    """会話保存時の metadata を構築する。"""
    metadata = _get_conversation_metadata(existing_conversation)
    resolved_owner_id = _sanitize_optional_text(owner_id) or _get_conversation_owner_id(existing_conversation)
    pending_context = _get_pending_approval_context_from_memory(conversation_id, resolved_owner_id)
    pending_token = ""
    if pending_context is not None:
        pending_token = _sanitize_optional_text(pending_context.get("manager_callback_token"))

    resolved_conversation_settings = (
        conversation_settings
        or (pending_context.get("conversation_settings") if pending_context else None)
        or _get_conversation_settings(existing_conversation)
    )
    metadata[CONVERSATION_SETTINGS_METADATA_KEY] = resolved_conversation_settings

    resolved_work_iq_session = (
        work_iq_session
        or (pending_context.get("work_iq_session") if pending_context else None)
        or _get_work_iq_session_from_conversation(existing_conversation)
    )
    sanitized_work_iq_session = sanitize_work_iq_session_for_storage(resolved_work_iq_session)
    if sanitized_work_iq_session is not None:
        metadata[WORK_IQ_SESSION_METADATA_KEY] = sanitized_work_iq_session
    else:
        metadata.pop(WORK_IQ_SESSION_METADATA_KEY, None)

    if conversation_status == "awaiting_manager_approval":
        callback_token = pending_token or _get_manager_callback_token_from_conversation(existing_conversation)
        if callback_token:
            metadata[_MANAGER_APPROVAL_TOKEN_METADATA_KEY] = callback_token
    else:
        metadata.pop(_MANAGER_APPROVAL_TOKEN_METADATA_KEY, None)

    # pending approval 用 bearer token の永続化。`awaiting_approval` 中だけ Cosmos へ保存し、
    # それ以外の状態 (completed / error など) では破棄する。
    if conversation_status in {"awaiting_approval", "awaiting_manager_approval"}:
        approval_bearer_token = ""
        if pending_context is not None:
            approval_bearer_token = _sanitize_optional_text(str(pending_context.get("approval_token") or ""))
        if not approval_bearer_token:
            approval_bearer_token = _get_pending_approval_token_from_conversation(existing_conversation)
        if approval_bearer_token:
            metadata[_PENDING_APPROVAL_TOKEN_METADATA_KEY] = approval_bearer_token
    else:
        metadata.pop(_PENDING_APPROVAL_TOKEN_METADATA_KEY, None)

    if background_updates_pending is True:
        metadata[_BACKGROUND_UPDATES_PENDING_METADATA_KEY] = True
    elif background_updates_pending is False:
        metadata.pop(_BACKGROUND_UPDATES_PENDING_METADATA_KEY, None)

    if user_messages is not None:
        normalized_messages = [
            sanitized for message in user_messages if (sanitized := _sanitize_optional_text(message))
        ]
        if normalized_messages:
            metadata[_USER_MESSAGES_METADATA_KEY] = normalized_messages
        else:
            metadata.pop(_USER_MESSAGES_METADATA_KEY, None)

    return metadata or None


def _to_bool(value: object) -> bool:
    """入力値を bool に正規化する。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _sanitize_email_value(value: object) -> str:
    """メールアドレスを正規化し、形式が不正なら例外を送出する。"""
    email = _sanitize_optional_text(str(value) if value is not None else "")
    if not email:
        return ""
    if not _EMAIL_ADDRESS_RE.fullmatch(email):
        raise ValueError("上司メールアドレスの形式が不正です")
    return email


def _resolve_raw_user_settings(user_settings: dict | None, legacy_settings: dict | None) -> dict | None:
    """新旧 request contract から mutable user_settings を解決する。"""
    if isinstance(user_settings, dict):
        return user_settings
    if isinstance(legacy_settings, dict):
        return legacy_settings
    return None


def _sanitize_marketing_plan_runtime(value: object) -> MarketingPlanRuntime | None:
    """marketing-plan-agent の runtime selector を正規化する。"""
    if not isinstance(value, str):
        return None
    normalized = _sanitize_optional_text(value).lower().replace("-", "_")
    if normalized == "foundry_prompt":
        normalized = "foundry_preprovisioned"
    if normalized in {"legacy", "foundry_preprovisioned"}:
        return normalized
    if normalized:
        raise ValueError("marketing_plan_runtime は legacy または foundry_preprovisioned を指定してください")
    return None


def _sanitize_work_iq_runtime(value: object) -> WorkIQRuntime | None:
    """Work IQ sourcing runtime を正規化する。"""
    if not isinstance(value, str):
        return None
    normalized = _sanitize_optional_text(value).lower().replace("-", "_")
    if normalized in {"graph_prefetch", "foundry_tool"}:
        return normalized
    if normalized:
        raise ValueError("work_iq_runtime は graph_prefetch または foundry_tool を指定してください")
    return None


def _sanitize_data_search_runtime(value: object) -> DataSearchRuntime | None:
    """data-search-agent の runtime selector を正規化する。"""
    if not isinstance(value, str):
        return None
    normalized = _sanitize_optional_text(value).lower().replace("-", "_")
    if normalized == "foundry_prompt":
        normalized = "foundry_preprovisioned"
    if normalized in {"legacy", "foundry_preprovisioned"}:
        return normalized
    if normalized:
        raise ValueError("data_search_runtime は legacy または foundry_preprovisioned を指定してください")
    return None


def _resolve_work_iq_timeout_seconds() -> float:
    """Foundry connector 側で使う Work IQ タイムアウトを返す。

    Microsoft 365 MCP (mcp_M365Copilot) は cold start や大きいメールボックスだと
    1 回の MCP 呼び出しで 30〜120 秒近く掛かるため、env 由来の値 (既定 180s) を
    200 秒で頭打ちにする。200 秒は Container Apps の ingress timeout (240s) や
    OpenAI クライアントの既定 timeout (600s) を下回り、SSE keepalive にも干渉しない安全な上限。
    """
    raw_timeout = _sanitize_optional_text(get_settings().get("work_iq_timeout_seconds"))
    try:
        timeout_seconds = float(raw_timeout)
    except ValueError:
        return _WORK_IQ_TIMEOUT_CAP_SECONDS
    if timeout_seconds <= 0:
        return _WORK_IQ_TIMEOUT_CAP_SECONDS
    return min(timeout_seconds, _WORK_IQ_TIMEOUT_CAP_SECONDS)


def _resolve_marketing_plan_runtime(workflow_settings: WorkflowSettings | None) -> MarketingPlanRuntime:
    """request override と環境変数から marketing-plan-agent runtime を解決する。"""
    if workflow_settings:
        runtime_override = _sanitize_marketing_plan_runtime(workflow_settings.get("marketing_plan_runtime"))
        if runtime_override is not None:
            return runtime_override
    return _sanitize_marketing_plan_runtime(get_settings()["marketing_plan_runtime"]) or "foundry_preprovisioned"


def _resolve_work_iq_runtime(workflow_settings: WorkflowSettings | None) -> WorkIQRuntime:
    """request override と環境変数から Work IQ runtime を解決する。"""
    if workflow_settings:
        runtime_override = _sanitize_work_iq_runtime(workflow_settings.get("work_iq_runtime"))
        if runtime_override is not None:
            return runtime_override
    return _sanitize_work_iq_runtime(get_settings()["work_iq_runtime"]) or "graph_prefetch"


def _resolve_data_search_runtime(workflow_settings: WorkflowSettings | None) -> DataSearchRuntime:
    """request override と環境変数から data-search-agent runtime を解決する。"""
    if workflow_settings:
        runtime_override = _sanitize_data_search_runtime(workflow_settings.get("data_search_runtime"))
        if runtime_override is not None:
            return runtime_override
    settings_value = get_settings().get("data_search_runtime")
    return _sanitize_data_search_runtime(settings_value) or "foundry_preprovisioned"


def _build_effective_workflow_settings(
    workflow_settings: WorkflowSettings | None,
    *,
    work_iq_enabled: bool = True,
) -> WorkflowSettings:
    """実行時に使う完全な workflow settings を構築する。"""
    source = workflow_settings or {}
    marketing_plan_runtime = _resolve_marketing_plan_runtime(workflow_settings)
    work_iq_runtime = _resolve_work_iq_runtime(workflow_settings)
    data_search_runtime = _resolve_data_search_runtime(workflow_settings)
    if not work_iq_enabled and work_iq_runtime == "foundry_tool":
        work_iq_runtime = "graph_prefetch"
    if marketing_plan_runtime != "foundry_preprovisioned" and work_iq_runtime == "foundry_tool":
        raise ValueError(
            "work_iq_runtime=foundry_tool は marketing_plan_runtime=foundry_preprovisioned と組み合わせてください"
        )
    return {
        "manager_approval_enabled": _to_bool(source.get("manager_approval_enabled")),
        "manager_email": _sanitize_optional_text(source.get("manager_email")),
        "marketing_plan_runtime": marketing_plan_runtime,
        "work_iq_runtime": work_iq_runtime,
        "data_search_runtime": data_search_runtime,
    }


def _parse_saved_workflow_settings(raw_settings: dict | None) -> WorkflowSettings | None:
    """保存済みイベントから workflow settings を後方互換込みで復元する。"""
    if not isinstance(raw_settings, dict):
        return None
    parsed: WorkflowSettings = {
        "manager_approval_enabled": _to_bool(raw_settings.get("manager_approval_enabled")),
        "manager_email": _sanitize_optional_text(raw_settings.get("manager_email")),
    }
    runtime = _sanitize_optional_text(raw_settings.get("marketing_plan_runtime"))
    if runtime:
        parsed["marketing_plan_runtime"] = runtime
    work_iq_runtime = _sanitize_optional_text(raw_settings.get("work_iq_runtime"))
    if work_iq_runtime:
        parsed["work_iq_runtime"] = work_iq_runtime
    data_search_runtime = _sanitize_optional_text(raw_settings.get("data_search_runtime"))
    if data_search_runtime:
        parsed["data_search_runtime"] = data_search_runtime
    return parsed


def _normalize_model_settings(raw_settings: dict | None) -> dict | None:
    """モデル設定だけを抽出して正規化する。"""
    if not isinstance(raw_settings, dict):
        return None

    normalized: dict[str, object] = {}
    for key in ("model", "temperature", "max_tokens", "top_p", "iq_search_results", "iq_score_threshold"):
        if key in raw_settings:
            normalized[key] = raw_settings[key]

    if "model" in normalized:
        normalized["model"] = resolve_model_deployment(str(normalized["model"]))

    image_settings = raw_settings.get("image_settings")
    if isinstance(image_settings, dict):
        normalized["image_settings"] = {
            key: image_settings[key]
            for key in ("image_model", "image_quality", "image_width", "image_height")
            if key in image_settings
        }

    return normalized or None


def _normalize_workflow_settings(
    raw_settings: dict | None, raw_workflow_settings: dict | None
) -> WorkflowSettings | None:
    """ワークフロー設定を抽出して正規化する。"""
    source = (
        raw_workflow_settings
        if isinstance(raw_workflow_settings, dict)
        else raw_settings
        if isinstance(raw_settings, dict)
        else {}
    )
    enabled = _to_bool(source.get("manager_approval_enabled")) if isinstance(source, dict) else False
    if not enabled and isinstance(source, dict):
        enabled = _to_bool(source.get("managerApprovalEnabled"))

    email = ""
    if isinstance(source, dict):
        email = _sanitize_email_value(source.get("manager_email") or source.get("managerEmail"))
        runtime = _sanitize_marketing_plan_runtime(
            source.get("marketing_plan_runtime") or source.get("marketingPlanRuntime")
        )
        work_iq_runtime = _sanitize_work_iq_runtime(source.get("work_iq_runtime") or source.get("workIqRuntime"))
        data_search_runtime = _sanitize_data_search_runtime(
            source.get("data_search_runtime") or source.get("dataSearchRuntime")
        )
    else:
        runtime = None
        work_iq_runtime = None
        data_search_runtime = None

    if enabled and not email:
        raise ValueError("上司承認を有効化する場合は上司メールアドレスが必要です")
    if not enabled and not email and runtime is None and work_iq_runtime is None and data_search_runtime is None:
        return None

    workflow_settings: WorkflowSettings = {
        "manager_approval_enabled": enabled,
        "manager_email": email,
    }
    if runtime is not None:
        workflow_settings["marketing_plan_runtime"] = runtime
    if work_iq_runtime is not None:
        workflow_settings["work_iq_runtime"] = work_iq_runtime
    if data_search_runtime is not None:
        workflow_settings["data_search_runtime"] = data_search_runtime
    return workflow_settings


def _validate_manager_approval_configuration(workflow_settings: WorkflowSettings | None) -> None:
    """上司承認の追加設定を検証する。"""
    if not workflow_settings or not workflow_settings.get("manager_approval_enabled"):
        return


def _build_approval_request_data(
    *,
    prompt: str,
    conversation_id: str,
    plan_markdown: str,
    model_settings: dict | None,
    workflow_settings: WorkflowSettings | None,
    approval_scope: str,
    manager_comment: str | None = None,
    manager_approval_url: str | None = None,
    manager_delivery_mode: str | None = None,
    approval_token: str | None = None,
) -> dict:
    """approval_request の payload を共通生成する。"""
    data = {
        "prompt": prompt,
        "conversation_id": conversation_id,
        "plan_markdown": plan_markdown,
        "model_settings": model_settings,
        "approval_scope": approval_scope,
    }
    if workflow_settings:
        data["workflow_settings"] = workflow_settings
        if workflow_settings.get("manager_email"):
            data["manager_email"] = workflow_settings["manager_email"]
    if manager_comment:
        data["manager_comment"] = manager_comment
    # 上司承認 token を含む URL は manual 配信時のみ payload に含める。workflow 配信では
    # 上司が Logic App 経由で別途リンクを受け取るため、申請者(=会話 owner)へ token を
    # 渡すと自己承認で segregation-of-duty を回避できてしまう (security 監査 2026-06-23)。
    # frontend も manual 時のみ URL を表示するため、workflow での省略は UX を変えない。
    if manager_approval_url and manager_delivery_mode == "manual":
        data["manager_approval_url"] = manager_approval_url
    if manager_delivery_mode:
        data["manager_delivery_mode"] = manager_delivery_mode
    if approval_token:
        data["approval_token"] = approval_token
    return data


def _extract_manager_approval_token(request: Request, body_token: str | None = None) -> str:
    """body / header から manager approval token を抽出する。

    クエリ文字列 (`?token=...`) からの受け取りは、Application Insights の
    リクエストログ・referer ヘッダー・ブラウザ履歴に平文 token が漏洩するリスクが
    あるため受け入れない (SEC-H4)。
    """
    return (
        _sanitize_optional_text(body_token)
        or _sanitize_optional_text(request.headers.get("x-manager-approval-token"))
    )


def _is_manager_approval_token_valid(callback_token: str, expected_token: str) -> bool:
    """上司承認 callback token を定数時間比較で検証する。"""
    return bool(expected_token and callback_token and hmac.compare_digest(callback_token, expected_token))


def _record_sse_event(collected_events: list[dict], event: str, start: float) -> None:
    """SSE 文字列を保存用イベント dict に変換して追加する。"""
    try:
        lines = event.strip().split("\n")
        ev_type = lines[0].replace("event: ", "") if lines else ""
        ev_data = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
        collected_events.append({"time": round(time.monotonic() - start, 2), "event": ev_type, "data": ev_data})
    except Exception as exc:
        logger.warning("SSE イベント収集のパースに失敗: %s", exc)


def _schedule_pipeline_monitoring(
    background_tasks: BackgroundTasks | None,
    *,
    conversation_id: str,
    collected_events: list[dict],
    conversation_status: str,
) -> None:
    """完了済み pipeline を privacy-safe な継続監視へ非同期登録する。"""
    if conversation_status != "completed":
        return
    plan_markdown = ""
    brochure_html = ""
    for event in collected_events:
        if event.get("event") != SSEEventType.TEXT.value:
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        content = _sanitize_optional_text(data.get("content"))
        if not content:
            continue
        agent = _sanitize_optional_text(data.get("agent"))
        content_type = _sanitize_optional_text(data.get("content_type")).lower()
        if content_type == "html" or agent == "brochure-gen-agent":
            brochure_html = content
        elif agent in {"plan-revision-agent", "marketing-plan-agent"}:
            plan_markdown = content
    monitoring_record = build_pipeline_monitoring_record(
        conversation_id=conversation_id,
        events=collected_events,
        status=conversation_status,
    )
    schedule_pipeline_evaluation_monitoring(
        background_tasks,
        record=monitoring_record,
        sample_key=f"pipeline:{conversation_id}:{len(collected_events)}",
        plan_markdown=plan_markdown,
        brochure_html=brochure_html,
    )


def _sse_to_event_dict(
    event: str,
    *,
    background_update: bool = False,
    artifact_version: int | None = None,
) -> dict | None:
    """SSE 文字列を会話保存用イベント dict に変換する。"""
    try:
        lines = event.strip().split("\n")
        ev_type = lines[0].replace("event: ", "") if lines else ""
        ev_data = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
    except Exception as exc:
        logger.warning("SSE イベントの変換に失敗: %s", exc)
        return None

    if background_update and isinstance(ev_data, dict):
        ev_data = {**ev_data, "background_update": True}
        if artifact_version is not None:
            ev_data["version"] = artifact_version

    return {"event": ev_type, "data": ev_data}


def _extract_committed_plan_versions(conversation: dict | None) -> list[dict[str, object]]:
    """保存済み会話から確定済み企画書バージョン一覧を抽出する。"""
    if not isinstance(conversation, dict):
        return []

    messages = conversation.get("messages")
    if not isinstance(messages, list):
        return []

    versions: list[dict[str, object]] = []
    latest_plan_markdown = ""

    for event in messages:
        if not isinstance(event, dict):
            continue
        event_name = event.get("event")
        data = event.get("data")
        if not isinstance(data, dict):
            continue

        if event_name == "text" and data.get("agent") in {"marketing-plan-agent", "plan-revision-agent"}:
            latest_plan_markdown = _sanitize_optional_text(str(data.get("content") or ""))
            continue

        if event_name != SSEEventType.DONE.value or not latest_plan_markdown:
            continue

        version_number = len(versions) + 1
        versions.append(
            {
                "version": version_number,
                "plan_title": _extract_plan_title(latest_plan_markdown),
                "plan_markdown": latest_plan_markdown,
            }
        )

    return versions


def _extract_message_text(message: object) -> str:
    """Agent Framework の Message からテキストを抽出する。"""
    contents = getattr(message, "contents", None)
    if not contents:
        return ""

    text_parts: list[str] = []
    for content in contents:
        text = getattr(content, "text", None)
        if isinstance(text, str) and text.strip():
            text_parts.append(text)
    return _strip_response_citation_markers("".join(text_parts))


def _extract_result_text(result: object) -> str:
    """agent.run() の返り値からアシスタント本文を取り出す。"""
    if result is None:
        return ""

    output_text = getattr(result, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return _strip_response_citation_markers(output_text)

    direct_text = _extract_message_text(result)
    if direct_text:
        return direct_text

    try:
        outputs = result.get_outputs()
    except (AttributeError, TypeError) as exc:
        logger.debug("get_outputs() 失敗: %s", exc)
        outputs = []
    except (RuntimeError, OSError) as exc:
        logger.debug("get_outputs() で予期しないエラー: %s", exc)
        outputs = []

    messages: list[object] = []
    for output in outputs:
        if isinstance(output, list):
            messages.extend(output)
            continue
        messages.append(output)

    for message in reversed(messages):
        message_text = _extract_message_text(message)
        if message_text:
            return message_text

    return _strip_response_citation_markers(str(result))


_TOKEN_USAGE_PROMPT_KEYS = ("prompt_tokens", "input_tokens", "total_input_tokens", "input_token_count")
_TOKEN_USAGE_COMPLETION_KEYS = (
    "completion_tokens",
    "output_tokens",
    "total_output_tokens",
    "output_token_count",
)
_TOKEN_USAGE_TOTAL_KEYS = ("total_tokens", "tokens_total", "total_token_count")
_COST_ESTIMATE_RATES_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-5-4-mini": (0.25, 2.00),
    "gpt-5.4-mini": (0.25, 2.00),
    "gpt-5.4": (1.25, 10.00),
    "gpt-5-5": (1.25, 10.00),
    "gpt-5.5": (1.25, 10.00),
    "gpt-4-1-mini": (0.40, 1.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
}


def _coerce_non_negative_int(value: object) -> int | None:
    """usage metadata の数値を非負整数へ安全に変換する。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _safe_getattr(value: object, attr_name: str) -> object | None:
    """任意オブジェクトから副作用を抑えて属性を取得する。"""
    try:
        resolved = getattr(value, attr_name)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None
    if callable(resolved):
        return None
    return resolved


def _usage_to_mapping(usage: object) -> Mapping[str, object] | None:
    """usage オブジェクトを既知フィールドだけ読むための mapping に変換する。"""
    if isinstance(usage, Mapping):
        return usage
    for method_name in ("model_dump", "as_dict"):
        method = getattr(usage, method_name, None)
        if not callable(method):
            continue
        try:
            payload = method()
        except (TypeError, ValueError, RuntimeError, OSError):
            continue
        if isinstance(payload, Mapping):
            return payload

    extracted: dict[str, object] = {}
    for key in (*_TOKEN_USAGE_PROMPT_KEYS, *_TOKEN_USAGE_COMPLETION_KEYS, *_TOKEN_USAGE_TOTAL_KEYS):
        value = _safe_getattr(usage, key)
        if value is not None:
            extracted[key] = value
    return extracted or None


def _read_token_count(mapping: Mapping[str, object], keys: tuple[str, ...]) -> int | None:
    """usage mapping から最初に見つかった token count を返す。"""
    for key in keys:
        parsed = _coerce_non_negative_int(mapping.get(key))
        if parsed is not None:
            return parsed
    return None


def _extract_usage_from_candidate(candidate: object) -> TokenUsage | None:
    """usage 候補から token usage を抽出する。"""
    usage_mapping = _usage_to_mapping(candidate)
    if usage_mapping is None:
        return None

    prompt_tokens = _read_token_count(usage_mapping, _TOKEN_USAGE_PROMPT_KEYS)
    completion_tokens = _read_token_count(usage_mapping, _TOKEN_USAGE_COMPLETION_KEYS)
    total_tokens = _read_token_count(usage_mapping, _TOKEN_USAGE_TOTAL_KEYS)
    if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
        total_tokens = prompt_tokens + completion_tokens

    usage: TokenUsage = {}
    if prompt_tokens is not None:
        usage["prompt_tokens"] = prompt_tokens
    if completion_tokens is not None:
        usage["completion_tokens"] = completion_tokens
    if total_tokens is not None:
        usage["total_tokens"] = total_tokens
    return usage or None


def _merge_token_usage(usages: list[TokenUsage]) -> TokenUsage:
    """複数 output の usage を合算する。"""
    merged: TokenUsage = {}
    for field_name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        values = [usage[field_name] for usage in usages if field_name in usage]
        if values:
            merged[field_name] = sum(values)
    if "total_tokens" not in merged and "prompt_tokens" in merged and "completion_tokens" in merged:
        merged["total_tokens"] = merged["prompt_tokens"] + merged["completion_tokens"]
    return merged


def _flatten_output_items(value: object, *, max_items: int = 100) -> list[object]:
    """get_outputs() などのネストを浅く展開する。"""
    flattened: list[object] = []
    pending: list[object] = [value]
    while pending and len(flattened) < max_items:
        current = pending.pop(0)
        if isinstance(current, list | tuple):
            pending[0:0] = list(current)
            continue
        flattened.append(current)
    return flattened


def _extract_token_usage(result: object) -> TokenUsage:
    """agent.run() の返り値から prompt/completion/total token を安全に抽出する。"""
    if result is None:
        return {}

    direct_candidates = [
        _safe_getattr(result, "usage_details"),
        _safe_getattr(result, "usage"),
        _safe_getattr(_safe_getattr(result, "response"), "usage"),
        _safe_getattr(_safe_getattr(result, "raw_response"), "usage"),
        _safe_getattr(_safe_getattr(result, "raw_representation"), "usage"),
    ]
    for candidate in direct_candidates:
        usage = _extract_usage_from_candidate(candidate)
        if usage:
            return usage

    output_usages: list[TokenUsage] = []
    output_roots: list[object] = []
    try:
        if hasattr(result, "get_outputs"):
            output_roots.append(result.get_outputs())
    except (AttributeError, TypeError, ValueError, RuntimeError):
        pass
    for attr_name in ("outputs", "output"):
        attr_value = _safe_getattr(result, attr_name)
        if attr_value is not None:
            output_roots.append(attr_value)

    seen_usage_ids: set[int] = set()
    for output_root in output_roots:
        for output in _flatten_output_items(output_root):
            usage_candidate = output.get("usage") if isinstance(output, Mapping) else _safe_getattr(output, "usage")
            if usage_candidate is None or id(usage_candidate) in seen_usage_ids:
                continue
            seen_usage_ids.add(id(usage_candidate))
            usage = _extract_usage_from_candidate(usage_candidate)
            if usage:
                output_usages.append(usage)
    return _merge_token_usage(output_usages)


def _extract_total_tokens(result: object) -> int:
    """agent.run() の返り値からトークン使用量を取り出す。"""
    return _extract_token_usage(result).get("total_tokens", 0)


def _resolve_cost_model_name(model_settings: dict | None = None) -> str:
    """見積り用のモデル名を設定から解決する。"""
    selected_model = _sanitize_optional_text(str((model_settings or {}).get("model", "")))
    if selected_model:
        return selected_model
    return _sanitize_optional_text(get_settings().get("model_name"))


def _estimate_cost_usd(token_usage: TokenUsage, model_settings: dict | None = None) -> float | None:
    """ENABLE_COST_METRICS 有効時だけ token usage から概算コストを算出する。"""
    settings = get_settings()
    if not parse_bool_setting(settings.get("enable_cost_metrics")):
        return None
    prompt_tokens = token_usage.get("prompt_tokens", 0)
    completion_tokens = token_usage.get("completion_tokens", 0)
    if prompt_tokens <= 0 and completion_tokens <= 0:
        return None

    model_key = _resolve_cost_model_name(model_settings).lower().replace("_", "-")
    rates = _COST_ESTIMATE_RATES_USD_PER_1M.get(model_key)
    if rates is None:
        return None
    input_rate, output_rate = rates
    estimated = (prompt_tokens / 1_000_000) * input_rate + (completion_tokens / 1_000_000) * output_rate
    return round(estimated, 6)


def _build_agent_metric_snapshot(outcome: AgentExecutionOutcome) -> AgentMetricSnapshot:
    """AgentExecutionOutcome から保存・SSE 用メトリクスを抽出する。"""
    metric: AgentMetricSnapshot = {
        "latency_seconds": outcome.get("latency_seconds", 0),
        "total_tokens": outcome.get("total_tokens", 0),
    }
    if outcome.get("prompt_tokens", 0) > 0:
        metric["prompt_tokens"] = outcome["prompt_tokens"]
    if outcome.get("completion_tokens", 0) > 0:
        metric["completion_tokens"] = outcome["completion_tokens"]
    if outcome.get("estimated_cost_usd") is not None:
        metric["estimated_cost_usd"] = outcome["estimated_cost_usd"]
    return metric


def _merge_agent_metric_snapshots(
    *metric_maps: Mapping[str, AgentMetricSnapshot] | None,
) -> dict[str, AgentMetricSnapshot]:
    """複数フェーズの agent metrics を agent 名ごとに合算する。"""
    merged: dict[str, AgentMetricSnapshot] = {}
    for metric_map in metric_maps:
        if not metric_map:
            continue
        for agent_name, metric in metric_map.items():
            if not agent_name:
                continue
            current = merged.setdefault(agent_name, {})
            current["latency_seconds"] = round(
                float(current.get("latency_seconds", 0)) + float(metric.get("latency_seconds", 0)),
                1,
            )
            for key in ("total_tokens", "prompt_tokens", "completion_tokens"):
                value = metric.get(key)
                if isinstance(value, int) and value > 0:
                    current[key] = int(current.get(key, 0)) + value
            cost = metric.get("estimated_cost_usd")
            if isinstance(cost, int | float) and cost >= 0:
                current["estimated_cost_usd"] = round(float(current.get("estimated_cost_usd", 0)) + float(cost), 6)
    return merged


def _build_done_metrics(
    *,
    latency_seconds: float,
    tool_calls: int,
    total_tokens: int,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    agent_metrics: Mapping[str, AgentMetricSnapshot] | None = None,
) -> dict[str, object]:
    """done.metrics payload を後方互換のまま拡張する。"""
    metrics: dict[str, object] = {
        "latency_seconds": latency_seconds,
        "tool_calls": tool_calls,
        "total_tokens": total_tokens,
    }
    if prompt_tokens > 0:
        metrics["prompt_tokens"] = prompt_tokens
    if completion_tokens > 0:
        metrics["completion_tokens"] = completion_tokens

    if agent_metrics and parse_bool_setting(get_settings().get("enable_cost_metrics")):
        agent_latencies = {
            agent_name: metric.get("latency_seconds", 0)
            for agent_name, metric in agent_metrics.items()
            if "latency_seconds" in metric and metric.get("latency_seconds", 0) >= 0
        }
        agent_tokens = {
            agent_name: metric["total_tokens"]
            for agent_name, metric in agent_metrics.items()
            if metric.get("total_tokens", 0) > 0
        }
        agent_prompt_tokens = {
            agent_name: metric["prompt_tokens"]
            for agent_name, metric in agent_metrics.items()
            if metric.get("prompt_tokens", 0) > 0
        }
        agent_completion_tokens = {
            agent_name: metric["completion_tokens"]
            for agent_name, metric in agent_metrics.items()
            if metric.get("completion_tokens", 0) > 0
        }
        agent_costs = {
            agent_name: metric["estimated_cost_usd"]
            for agent_name, metric in agent_metrics.items()
            if metric.get("estimated_cost_usd") is not None
        }
        if agent_latencies:
            metrics["agent_latencies"] = agent_latencies
        if agent_tokens:
            metrics["agent_tokens"] = agent_tokens
        if agent_prompt_tokens:
            metrics["agent_prompt_tokens"] = agent_prompt_tokens
        if agent_completion_tokens:
            metrics["agent_completion_tokens"] = agent_completion_tokens
        if agent_costs:
            metrics["agent_estimated_costs_usd"] = agent_costs
            metrics["estimated_cost_usd"] = round(sum(agent_costs.values()), 6)
    return metrics


def _extract_brochure_html(result_text: str) -> str | None:
    """Agent4 の返答から HTML ブローシャ本体を抽出する。"""
    match = _BROCHURE_HTML_BLOCK_RE.search(result_text)
    if match:
        return match.group(1).strip()

    lowered = result_text.lower()
    html_start = lowered.find("<!doctype html")
    if html_start == -1:
        html_start = lowered.find("<html")
    if html_start == -1:
        return None
    return result_text[html_start:].strip()


def _extract_inline_images(html_content: str) -> list[dict[str, str]]:
    """HTML 内に埋め込まれた data URI 画像を抽出する。"""
    parser = _InlineImageExtractor()
    parser.feed(html_content)
    parser.close()
    return parser.images


def _inject_images_into_html(html: str, images: dict[str, str]) -> str:
    """生成画像をブローシャ HTML に埋め込む。"""
    hero = images.get("hero", "")
    instagram_banner = images.get("banner_instagram", "")
    x_banner = images.get("banner_x", images.get("banner_twitter", ""))

    # HERO_IMAGE プレースホルダーを置換
    if hero and "HERO_IMAGE" in html:
        html = html.replace("HERO_IMAGE", hero)

    # バナーのプレースホルダーを置換
    if instagram_banner and "INSTAGRAM_BANNER_IMAGE" in html:
        html = html.replace("INSTAGRAM_BANNER_IMAGE", instagram_banner)
    if x_banner:
        for placeholder in ["X_BANNER_IMAGE", "TWITTER_BANNER_IMAGE"]:
            if placeholder in html:
                html = html.replace(placeholder, x_banner)

    # プレースホルダーがない場合、最初の <main> または <body> タグの直後に挿入
    if hero and "HERO_IMAGE" not in html and hero not in html:
        img_tag = f'<img src="{hero}" alt="メインビジュアル" class="w-full rounded-lg mb-6" />'
        for insert_point in ["<main", "<body"]:
            idx = html.lower().find(insert_point)
            if idx >= 0:
                close = html.find(">", idx)
                if close >= 0:
                    html = html[: close + 1] + "\n" + img_tag + "\n" + html[close + 1 :]
                    break

    missing_banner_cards: list[str] = []
    if instagram_banner and instagram_banner not in html:
        missing_banner_cards.append(
            (
                '<figure style="margin:0;display:flex;flex-direction:column;gap:12px;">'
                '<figcaption style="font-size:14px;font-weight:600;color:#0f172a;">Instagram 投稿用</figcaption>'
                '<div style="aspect-ratio:1 / 1;overflow:hidden;border-radius:24px;border:1px solid #e2e8f0;background:#f8fafc;">'
                f'<img src="{instagram_banner}" alt="Instagramバナー" '
                'style="display:block;width:100%;height:100%;object-fit:cover;" />'
                "</div>"
                "</figure>"
            )
        )
    if x_banner and x_banner not in html:
        missing_banner_cards.append(
            (
                '<figure style="margin:0;display:flex;flex-direction:column;gap:12px;">'
                '<figcaption style="font-size:14px;font-weight:600;color:#0f172a;">X 投稿用</figcaption>'
                '<div style="aspect-ratio:1.91 / 1;overflow:hidden;border-radius:24px;border:1px solid #e2e8f0;background:#f8fafc;">'
                f'<img src="{x_banner}" alt="Xバナー" '
                'style="display:block;width:100%;height:100%;object-fit:cover;" />'
                "</div>"
                "</figure>"
            )
        )

    if missing_banner_cards:
        banner_section = (
            '<section style="margin-top:32px;">'
            '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">'
            '<h2 style="margin:0;font-size:24px;color:#0f172a;">SNS バナー</h2>'
            '<p style="margin:0;font-size:14px;color:#475569;">Instagram と X 向けの出稿イメージです。</p>'
            "</div>"
            '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:24px;margin-top:16px;">'
            + "".join(missing_banner_cards)
            + "</div>"
            "</section>"
        )
        footer_idx = html.lower().find("<footer")
        if footer_idx >= 0:
            html = html[:footer_idx] + banner_section + "\n" + html[footer_idx:]
        else:
            body_end = html.lower().find("</body")
            if body_end >= 0:
                html = html[:body_end] + banner_section + "\n" + html[body_end:]

    return html


def _resolve_brochure_pending_images(pending: dict[str, str]) -> dict[str, str]:
    """不足しているブローシャ画像を可視フォールバックで補完する。"""
    from src.agents.brochure_gen import _FALLBACK_IMAGE

    resolved = dict(pending)
    if "banner_twitter" in resolved and "banner_x" not in resolved:
        resolved["banner_x"] = resolved["banner_twitter"]

    missing_slots: list[str] = []
    for key in ("hero", "banner_instagram", "banner_x"):
        if not _sanitize_optional_text(resolved.get(key)):
            resolved[key] = _FALLBACK_IMAGE
            missing_slots.append(key)

    if missing_slots:
        logger.warning("ブローシャ画像が不足していたため可視フォールバックで補完します: %s", ", ".join(missing_slots))
    return resolved


def _extract_code_interpreter_images(result: object) -> list[dict[str, str]]:
    """Code Interpreter の出力から画像データを抽出する。

    Responses API の code_interpreter_call 出力アイテムを走査し、
    画像出力（base64 data URI または file_id）を収集する。
    Code Interpreter が画像を生成しなかった場合は空リストを返す。
    """
    images: list[dict[str, str]] = []
    try:
        outputs = result.get_outputs() if hasattr(result, "get_outputs") else []
    except (AttributeError, TypeError, RuntimeError, OSError) as exc:
        logger.debug("Code Interpreter 画像抽出で get_outputs() 失敗: %s", exc)
        return images

    all_items: list[object] = []
    for output in outputs:
        if isinstance(output, list):
            all_items.extend(output)
        else:
            all_items.append(output)

    for item in all_items:
        item_type = getattr(item, "type", "")
        if item_type != "code_interpreter_call":
            continue
        # code_interpreter_call の outputs を走査
        ci_result = getattr(item, "code_interpreter", None) or item
        ci_outputs = getattr(ci_result, "outputs", []) or []
        for ci_out in ci_outputs:
            out_type = getattr(ci_out, "type", "")
            if out_type == "image":
                image_obj = getattr(ci_out, "image", None)
                if image_obj is None:
                    continue
                # inline base64 データがある場合
                b64_data = getattr(image_obj, "data", "") or getattr(image_obj, "b64_json", "")
                if b64_data:
                    images.append(
                        {
                            "url": f"data:image/png;base64,{b64_data}",
                            "alt": "データ分析グラフ（Code Interpreter）",
                        }
                    )
                    continue
                # file_id 参照の場合（ログのみ。ダウンロードは別途対応）
                file_id = getattr(image_obj, "file_id", "")
                if file_id:
                    logger.info("Code Interpreter 画像ファイル検出: file_id=%s", file_id)

    return images


def _build_content_events(agent_name: str, result_text: str) -> list[str]:
    """エージェント出力を UI 用の SSE イベントに変換する。"""
    if agent_name == "brochure-gen-agent":
        html_content = _extract_brochure_html(result_text)
        if html_content:
            events = [
                format_sse(
                    SSEEventType.TEXT,
                    {"content": html_content, "agent": agent_name, "content_type": "html"},
                )
            ]
            for image in _extract_inline_images(html_content):
                events.append(
                    format_sse(
                        SSEEventType.IMAGE,
                        {"url": image["url"], "alt": image["alt"], "agent": agent_name},
                    )
                )
            return events

    if not result_text:
        return []

    if agent_name == "data-search-agent":
        # Bug 2 part 2 / B2 sanitizer 2026-05-02: LLM が出した架空の
        # ダウンロード CTA や sandbox: link を UI 表示前に除去する。
        from src.agents.data_search import _sanitize_data_search_text

        result_text = _sanitize_data_search_text(result_text)
        if not result_text:
            return []

    return [format_sse(SSEEventType.TEXT, {"content": result_text, "agent": agent_name})]


def _build_marketing_plan_prompt(
    user_input: str,
    analysis_markdown: str,
    work_iq_session: WorkIQSessionMetadata | None = None,
    work_iq_runtime: WorkIQRuntime = "graph_prefetch",
) -> str:
    """Agent2 に渡す企画書生成プロンプトを組み立てる。"""
    sanitized_analysis_markdown = _validate_marketing_plan_analysis(analysis_markdown)
    prompt = (
        "以下の依頼と分析結果をもとに、旅行マーケティング企画書を作成してください。\n\n"
        f"## ユーザー依頼\n{user_input}\n\n"
        f"## Agent1 の分析結果\n{sanitized_analysis_markdown}\n"
    )
    work_iq_brief = _format_work_iq_brief_for_prompt(work_iq_session)
    if work_iq_brief:
        return (
            f"{prompt}\n"
            f"{work_iq_brief}\n\n"
            "上記の職場コンテキストは補助情報として扱い、確認できない内容を断定しないでください。\n"
        )

    if work_iq_runtime != "foundry_tool" or not isinstance(work_iq_session, dict) or not work_iq_session.get("enabled"):
        return prompt
    source_scope = work_iq_session.get("source_scope")
    if not isinstance(source_scope, list) or not source_scope:
        return prompt
    labels = [_WORK_IQ_SOURCE_LABELS.get(_sanitize_optional_text(source), _sanitize_optional_text(source)) for source in source_scope]
    labels = [label for label in labels if label]
    if not labels:
        return prompt
    return (
        f"{prompt}\n\n"
        "## Work IQ / Microsoft 365 参照ガイド\n"
        f"- 必要な場合のみ、次の社内ソースを read-only connector で参照してかまいません: {', '.join(labels)}\n"
        "- 取得した社内情報は要約のみを反映し、原文や過度に具体的な個人情報は出力しないでください。\n"
        "- 社内情報で裏付けできない内容を断定しないでください。\n"
    )


def _extract_meaningful_analysis_lines(analysis_markdown: str) -> list[str]:
    """企画書生成に使える分析行だけを抽出する。"""
    meaningful_lines: list[str] = []
    for raw_line in analysis_markdown.splitlines():
        line = _sanitize_optional_text(raw_line)
        if not line:
            continue
        candidate = re.sub(r"^[#>\-\*\d\.\)\s]+", "", line).strip()
        if len(candidate) >= 4:
            meaningful_lines.append(candidate)
    return meaningful_lines


def _validate_marketing_plan_analysis(analysis_markdown: str) -> str:
    """企画書生成に十分な分析結果があるかを検証する。"""
    sanitized = _sanitize_optional_text(analysis_markdown)
    meaningful_lines = _extract_meaningful_analysis_lines(sanitized)
    if len(sanitized) < 4 or not meaningful_lines:
        raise ValueError(
            "Agent1 の分析結果が不足しているため、企画書を生成できません。データ検索結果を確認して再試行してください。"
        )
    return sanitized


def _build_revision_prompt(context: PendingApprovalContext, revision_text: str) -> str:
    """承認前の修正指示を Agent2 に渡すプロンプトを組み立てる。"""
    sections = [
        "以下の旅行企画書を、修正指示だけ反映して再作成してください。\n\n",
        f"## 元の依頼\n{context['user_input']}\n\n",
        f"## Agent1 の分析結果\n{context['analysis_markdown']}\n\n",
    ]
    work_iq_brief = _format_work_iq_brief_for_prompt(context.get("work_iq_session"))
    if work_iq_brief:
        sections.append(f"{work_iq_brief}\n\n")
    sections.extend(
        [
            f"## 現在の企画書\n{context['plan_markdown']}\n\n",
            f"## 修正指示\n{revision_text}\n",
        ]
    )
    return "".join(sections)


def _extract_plan_title(plan_markdown: str) -> str:
    """企画書 Markdown からタイトルを抽出する。"""
    for line in plan_markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped.lstrip("# ").strip() or "旅行マーケティング企画書"
    return "旅行マーケティング企画書"


async def _build_brochure_fallback_outcome(
    events: list[str],
    source_text: str,
    conversation_id: str,
    step: int,
    total_steps: int,
    include_done: bool,
    start_time: float,
    model_settings: dict | None = None,
) -> AgentExecutionOutcome:
    """Agent4 が失敗したときに最低限の販促物を返す。"""
    from src.agents.brochure_gen import _FALLBACK_IMAGE, set_current_conversation_id, set_current_image_settings

    title = _extract_plan_title(source_text)
    set_current_conversation_id(conversation_id)
    if model_settings and model_settings.get("image_settings"):
        set_current_image_settings(model_settings["image_settings"])
    hero_image = _FALLBACK_IMAGE
    instagram_banner_image = _FALLBACK_IMAGE
    x_banner_image = _FALLBACK_IMAGE
    escaped_source = escape(source_text).replace("\n", "<br />")
    html_content = f"""<!DOCTYPE html>
<html lang=\"ja\">
<head>
  <meta charset=\"UTF-8\" />
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />
  <title>{escape(title)}</title>
</head>
<body style=\"margin:0;font-family:'Noto Sans JP',system-ui,sans-serif;background:#f8fafc;color:#0f172a;\">
  <header style=\"padding:48px 24px;background:linear-gradient(135deg,#0f766e,#0ea5e9);color:white;\">
    <div style=\"max-width:960px;margin:0 auto;\">
      <p style=\"margin:0 0 12px;font-size:14px;letter-spacing:0.12em;text-transform:uppercase;opacity:0.82;\">Travel Marketing AI</p>
      <h1 style=\"margin:0 0 18px;font-size:40px;line-height:1.2;\">{escape(title)}</h1>
      <p style=\"margin:0;font-size:16px;line-height:1.8;max-width:720px;\">AI 生成が混雑したため、販促物をフォールバック生成で仕上げています。内容は最新の規制チェック済み企画書を反映しています。</p>
    </div>
  </header>
  <main style=\"max-width:960px;margin:0 auto;padding:32px 24px 48px;\">
    <section style=\"overflow:hidden;border:1px solid #dbeafe;border-radius:24px;background:white;box-shadow:0 18px 48px rgba(15,23,42,0.08);\">
      <img src=\"{hero_image}\" alt=\"{escape(title)} ヒーロー画像\" style=\"display:block;width:100%;height:auto;background:#e2e8f0;\" />
      <div style=\"padding:24px;\">
        <h2 style=\"margin:0 0 12px;font-size:24px;\">企画書サマリ</h2>
        <div style=\"font-size:15px;line-height:1.9;color:#334155;word-break:break-word;\">{escaped_source}</div>
      </div>
    </section>
        <section style=\"margin-top:24px;border:1px solid #e2e8f0;border-radius:24px;background:white;padding:24px;\">
            <div style=\"display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;\">
                <h2 style=\"margin:0;font-size:24px;\">SNS バナー</h2>
                <p style=\"margin:0;font-size:14px;line-height:1.7;color:#475569;\">Instagram と X に合わせた比率で出稿イメージを用意しています。</p>
            </div>
            <div style=\"display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:24px;margin-top:20px;\">
                <figure style=\"margin:0;display:flex;flex-direction:column;gap:12px;\">
                    <figcaption style=\"font-size:14px;font-weight:600;color:#0f172a;\">Instagram 投稿用</figcaption>
                    <div style=\"aspect-ratio:1 / 1;overflow:hidden;border-radius:24px;background:#e2e8f0;\">
                        <img src=\"{instagram_banner_image}\" alt=\"{escape(title)} Instagram バナー\" style=\"display:block;width:100%;height:100%;object-fit:cover;background:#e2e8f0;\" />
                    </div>
                </figure>
                <figure style=\"margin:0;display:flex;flex-direction:column;gap:12px;\">
                    <figcaption style=\"font-size:14px;font-weight:600;color:#0f172a;\">X 投稿用</figcaption>
                    <div style=\"aspect-ratio:1.91 / 1;overflow:hidden;border-radius:24px;background:#e2e8f0;\">
                        <img src=\"{x_banner_image}\" alt=\"{escape(title)} X バナー\" style=\"display:block;width:100%;height:100%;object-fit:cover;background:#e2e8f0;\" />
                    </div>
                </figure>
            </div>
    </section>
  </main>
  <footer style=\"padding:20px 24px;background:#0f172a;color:#cbd5e1;font-size:12px;line-height:1.8;\">
    旅行会社登録番号: 観光庁長官登録旅行業第0000号<br />
    詳細な取引条件は正式な募集要項をご確認ください。
  </footer>
</body>
</html>"""

    for tool_name in ["generate_hero_image", "generate_banner_image"]:
        events.append(
            _format_tool_event_sse(
                _build_agent_tool_event(
                    tool_name,
                    "completed",
                    agent_name="brochure-gen-agent",
                    step=step,
                )
            )
        )
    events.append(
        format_sse(
            SSEEventType.TEXT,
            {"content": html_content, "agent": "brochure-gen-agent", "content_type": "html"},
        )
    )
    events.append(
        format_sse(
            SSEEventType.IMAGE,
            {"url": hero_image, "alt": f"{title} ヒーロー画像", "agent": "brochure-gen-agent"},
        )
    )
    events.append(
        format_sse(
            SSEEventType.IMAGE,
            {"url": instagram_banner_image, "alt": f"{title} Instagram バナー", "agent": "brochure-gen-agent"},
        )
    )
    events.append(
        format_sse(
            SSEEventType.IMAGE,
            {"url": x_banner_image, "alt": f"{title} X バナー", "agent": "brochure-gen-agent"},
        )
    )
    events.append(
        format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": "brochure-gen-agent", "status": "completed", "step": step, "total_steps": total_steps},
        )
    )

    elapsed = round(time.monotonic() - start_time, 1)
    if include_done:
        events.append(
            format_sse(
                SSEEventType.DONE,
                {
                    "conversation_id": conversation_id,
                    "metrics": {"latency_seconds": elapsed, "tool_calls": 3, "total_tokens": 0},
                },
            )
        )

    return {
        "events": events,
        "text": html_content,
        "success": True,
        "latency_seconds": elapsed,
        "tool_calls": 3,
        "total_tokens": 0,
    }


def _conversation_status_from_events(events: list[dict]) -> str:
    """保存対象イベント列から会話ステータスを推定する。

    末尾の event だけでなく、後ろから最も近い control event
    (`done` / `approval_request` / `error`) を探して判定する。
    これにより、failure path で error の後に terminal `agent_progress`
    を append しても会話が誤って `completed` 判定されない。
    """
    if not events:
        return "completed"

    control_event_keys = {
        SSEEventType.DONE,
        SSEEventType.DONE.value,
        SSEEventType.APPROVAL_REQUEST,
        SSEEventType.APPROVAL_REQUEST.value,
        SSEEventType.ERROR,
        SSEEventType.ERROR.value,
    }
    for event in reversed(events):
        event_name = event.get("event")
        if event_name not in control_event_keys:
            continue
        if event_name in {SSEEventType.DONE, SSEEventType.DONE.value}:
            return "completed"
        if event_name in {
            SSEEventType.APPROVAL_REQUEST,
            SSEEventType.APPROVAL_REQUEST.value,
        }:
            last_data = event.get("data", {})
            if isinstance(last_data, dict) and last_data.get("approval_scope") == "manager":
                return "awaiting_manager_approval"
            return "awaiting_approval"
        if event_name in {SSEEventType.ERROR, SSEEventType.ERROR.value}:
            return "error"
    return "completed"


def _manager_continuation_status_from_events(events: list[dict]) -> str:
    """上司承認後のバックグラウンド継続中ステータスを推定する。

    上司承認 (`approval_request` with `approval_scope=manager`) はこの継続処理の
    トリガーであり、それ以降の event 列から状態を判定する。trigger 直後の
    `agent_progress` 等の非 control event しか無ければ `running`、
    `done` / `error` / 別の `approval_request` が来ていればそれを採用する。
    failure path で `error` の後に terminal `agent_progress` を append した場合も
    `error` が正しく維持される。
    """
    if not events:
        return "completed"

    approval_event_keys = {
        SSEEventType.APPROVAL_REQUEST,
        SSEEventType.APPROVAL_REQUEST.value,
    }
    last_manager_approval_idx = -1
    for idx in range(len(events) - 1, -1, -1):
        event = events[idx]
        if event.get("event") not in approval_event_keys:
            continue
        data = event.get("data", {})
        if isinstance(data, dict) and data.get("approval_scope") == "manager":
            last_manager_approval_idx = idx
            break

    if last_manager_approval_idx < 0:
        return _conversation_status_from_events(events)

    post_approval = events[last_manager_approval_idx + 1:]
    if not post_approval:
        return _conversation_status_from_events(events)

    control_event_keys = {
        SSEEventType.DONE,
        SSEEventType.DONE.value,
        SSEEventType.ERROR,
        SSEEventType.ERROR.value,
        SSEEventType.APPROVAL_REQUEST,
        SSEEventType.APPROVAL_REQUEST.value,
    }
    if any(event.get("event") in control_event_keys for event in post_approval):
        return _conversation_status_from_events(post_approval)
    return "running"


_TOOL_CALL_TYPE_MAP = {
    "code_interpreter_call": "code_interpreter",
    "code_interpreter_tool_call": "code_interpreter",
    "web_search_call": "web_search",
    "bing_grounding_call": "web_search",
}
_WORK_IQ_MCP_SERVER_LABEL = "WorkIQMCP"
_WORK_IQ_LEGACY_MCP_SERVER_LABEL = "mcp_M365Copilot"
_WORK_IQ_MCP_SERVER_LABELS = {_WORK_IQ_MCP_SERVER_LABEL, _WORK_IQ_LEGACY_MCP_SERVER_LABEL}


def _merge_tool_names(*tool_groups: list[str]) -> list[str]:
    """ツール名の順序を保って重複排除する。"""
    merged: list[str] = []
    for group in tool_groups:
        for tool_name in group:
            if tool_name and tool_name not in merged:
                merged.append(tool_name)
    return merged


def _collect_result_outputs(result: object) -> list[object]:
    """agent.run() の戻り値から tool 呼び出し候補を再帰的に収集する。"""
    if result is None:
        return []

    collected: list[object] = []
    queue: list[object] = []
    seen_ids: set[int] = set()

    def _enqueue(items: object) -> None:
        if isinstance(items, list | tuple):
            queue.extend(items)
        elif items is not None:
            queue.append(items)

    _enqueue(_read_mapping_or_attr(result, "contents"))
    _enqueue(_read_mapping_or_attr(result, "messages"))
    _enqueue(_read_mapping_or_attr(result, "output"))
    _enqueue(_read_mapping_or_attr(result, "raw_representation"))

    try:
        outputs = result.get_outputs() if hasattr(result, "get_outputs") else []
    except (AttributeError, TypeError, RuntimeError, OSError):
        outputs = []

    if isinstance(outputs, list):
        queue.extend(outputs)

    while queue:
        item = queue.pop(0)
        if item is None:
            continue
        if isinstance(item, list | tuple):
            queue[:0] = list(item)
            continue
        item_id = id(item)
        if item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        collected.append(item)

        for nested_key in ("contents", "content", "messages", "output", "raw_representation"):
            nested_items = _read_mapping_or_attr(item, nested_key)
            if isinstance(nested_items, list | tuple):
                queue.extend(nested_items)
            elif nested_items is not None and nested_key == "raw_representation":
                queue.append(nested_items)

    return collected


_FAILED_TOOL_STATUSES = frozenset({"failed", "error", "incomplete", "cancelled", "canceled", "timeout"})
_FAILED_OUTPUT_TYPE_SUFFIXES = ("_failed", "_error", "_cancelled", "_canceled", "_incomplete")


def _is_successful_tool_output(output: object, output_type: str) -> bool:
    """Responses API のツール呼び出し出力が失敗・未完了でないことを検証する。"""
    lowered_type = output_type.lower()
    if lowered_type.endswith(_FAILED_OUTPUT_TYPE_SUFFIXES):
        return False
    status = str(_read_mapping_or_attr(output, "status") or "").strip().lower()
    if status and status in _FAILED_TOOL_STATUSES:
        return False
    if _read_mapping_or_attr(output, "error"):
        return False
    return True


def _extract_tool_names(result: object, agent_name: str, result_text: str) -> list[str]:
    """Responses 出力から実際に成功実行されたツール名を推定する。"""
    tool_names: list[str] = []

    for output in _collect_result_outputs(result):
        output_type = _read_mapping_or_attr(output, "type") or ""
        if not isinstance(output_type, str) or not output_type:
            continue

        if output_type == "function_call":
            if not _is_successful_tool_output(output, output_type):
                continue
            name = _read_mapping_or_attr(output, "name")
            if not isinstance(name, str) or not name:
                function_obj = _read_mapping_or_attr(output, "function")
                name = _read_mapping_or_attr(function_obj, "name") if function_obj is not None else None
            if isinstance(name, str) and name:
                tool_names.append(normalize_tool_name(name))
            continue

        if output_type == "search_tool_call":
            if not _is_successful_tool_output(output, output_type):
                continue
            search_tool_name = _read_mapping_or_attr(output, "tool_name")
            if search_tool_name == "web_search":
                tool_names.append(normalize_tool_name("web_search"))
            continue

        mapped = _TOOL_CALL_TYPE_MAP.get(output_type)
        if not mapped and (
            output_type.startswith("web_search_call") or output_type.startswith("bing_grounding_call")
        ):
            mapped = "web_search"
        if mapped:
            if not _is_successful_tool_output(output, output_type):
                continue
            tool_names.append(normalize_tool_name(mapped))

    if agent_name == "video-gen-agent" and result_text.strip():
        tool_names.append(normalize_tool_name("generate_promo_video"))

    return _merge_tool_names(tool_names)


def _find_output_item_by_type(result: object, output_type: str) -> object | None:
    """指定 type の output item を最初の 1 件だけ返す。"""
    for output in _collect_result_outputs(result):
        if _read_mapping_or_attr(output, "type") == output_type:
            return output
    return None


def _extract_mcp_calls(
    result: object,
    *,
    server_label: str | None = None,
    server_labels: set[str] | None = None,
) -> list[object]:
    """Responses output から MCP call items を抽出する。"""
    calls: list[object] = []
    for output in _collect_result_outputs(result):
        if _read_mapping_or_attr(output, "type") != "mcp_call":
            continue
        actual_server_label = _sanitize_optional_text(_read_mapping_or_attr(output, "server_label"))
        if server_labels is not None and actual_server_label not in server_labels:
            continue
        if server_label is not None and actual_server_label != server_label:
            continue
        calls.append(output)
    return calls


def _is_successful_mcp_call(call: object) -> bool:
    """Responses MCP call item が実際に成功したかを判定する。"""
    error = _sanitize_optional_text(_read_mapping_or_attr(call, "error"))
    if error:
        return False
    status = _sanitize_optional_text(_read_mapping_or_attr(call, "status")).lower()
    return status in {"", "completed", "succeeded", "success", "ok"}


def _summarize_mcp_call_failure(call: object) -> str:
    """MCP call failure の詳細を UI / log 向けに短く整形する。"""
    error = _sanitize_optional_text(_read_mapping_or_attr(call, "error"))
    if error:
        return "MCP call returned an upstream error."
    status = _sanitize_optional_text(_read_mapping_or_attr(call, "status"))
    return f"MCP call status was {status or 'unknown'}."


def _read_mapping_or_attr(value: object, key: str) -> object | None:
    if isinstance(value, Mapping):
        return value.get(key)
    return _safe_getattr(value, key)


def _iter_content_items(value: object) -> list[object]:
    items: list[object] = []
    content = _read_mapping_or_attr(value, "content")
    if isinstance(content, list):
        items.extend(content)
    elif content is not None:
        items.append(content)
    return items


def _iter_annotations(value: object) -> list[object]:
    annotations = _read_mapping_or_attr(value, "annotations")
    return list(annotations) if isinstance(annotations, list | tuple) else []


def _extract_web_search_evidence(result: object, result_text: str) -> list[Mapping[str, object]]:
    """Foundry Web Search の URL citation を安全な evidence schema へ変換する。"""
    evidence: list[Mapping[str, object]] = []
    seen_urls: set[str] = set()
    for output in _collect_result_outputs(result):
        candidates = [output, *_iter_content_items(output)]
        for candidate in candidates:
            for annotation in _iter_annotations(candidate):
                annotation_type = str(_read_mapping_or_attr(annotation, "type") or "")
                raw_url = str(_read_mapping_or_attr(annotation, "url") or "")
                if annotation_type and annotation_type not in {"url_citation", "citation"}:
                    continue
                if not raw_url or raw_url in seen_urls:
                    continue
                seen_urls.add(raw_url)
                title = _sanitize_optional_text(str(_read_mapping_or_attr(annotation, "title") or "Web Search reference"))
                evidence.append(
                    {
                        "id": f"web-search-{len(evidence) + 1}",
                        "title": title or "Web Search reference",
                        "source": "web",
                        "url": raw_url,
                        "relevance": 0.75,
                        "metadata": {"provider": "foundry_web_search"},
                    }
                )
                if len(evidence) >= 5:
                    return evidence

    if not evidence and result_text.strip():
        evidence.append(
            {
                "id": "web-search-summary",
                "title": "Web Search summary",
                "source": "web",
                "quote": result_text[:240],
                "relevance": 0.6,
                "metadata": {"provider": "foundry_web_search", "citation_urls": 0},
            }
        )
    return evidence


_WORKIQ_BADGE_TO_SOURCE = {
    "📧": "emails",
    "💬": "teams_chats",
    "📝": "meeting_notes",
    "📄": "documents_notes",
}


def _extract_workiq_evidence_from_plan(result_text: str) -> list[Mapping[str, object]]:
    """B1「社内ナレッジ反映」セクションから Work IQ の参照元 evidence カードを抽出する (B2)。

    foundry_tool 経路では Foundry MCP 出力が per-source attribution を持たないため、企画書に
    出力させた「## 社内ナレッジ反映」(出所バッジ 📧/💬/📝/📄 付き) を構造化 evidence として
    再利用し、UI の evidence カードに「参照した社内ナレッジ」を一覧表示する。
    """
    if not result_text:
        return []
    match = re.search(r"#+\s*社内ナレッジ反映[^\n]*\n(.*?)(?:\n#+\s|\Z)", result_text, re.DOTALL)
    if not match:
        return []
    evidence: list[Mapping[str, object]] = []
    for raw_line in match.group(1).splitlines():
        line = raw_line.strip().lstrip("-*・ ").strip()
        badge = next((symbol for symbol in _WORKIQ_BADGE_TO_SOURCE if line.startswith(symbol)), None)
        if badge is None:
            continue
        text = line[len(badge):].strip()
        if not text:
            continue
        source = _WORKIQ_BADGE_TO_SOURCE[badge]
        label = _WORK_IQ_SOURCE_LABELS.get(source, "Work IQ")
        evidence.append(
            {
                "id": f"workiq-ref-{len(evidence) + 1}",
                "title": f"{badge} {label}",
                "source": "workiq",
                "quote": text[:240],
                "metadata": {"connector": source},
            }
        )
        if len(evidence) >= 6:
            break
    return evidence


async def _load_pending_approval_context(
    conversation_id: str,
    owner_id: str | None = None,
    approval_token: str | None = None,
) -> PendingApprovalContext | None:
    """承認待ちコンテキストをメモリまたは保存済み会話から復元する。

    外部 `/approve` から呼ばれる前提のため、匿名ユーザー (`anon-*`) は必ず
    `approval_token` を提示する必要がある。`conversation_id` 単独では bearer secret
    として弱く、漏洩したら誰でも他人の plan を approve できてしまうため。

    Server-internal 同一プロセス内の lookup (save_conversation 等) は
    `_get_pending_approval_context_from_memory` を直接呼ぶこと。
    """
    normalized_owner_id = _sanitize_optional_text(owner_id)
    normalized_token = _sanitize_optional_text(approval_token)
    is_anonymous_lookup = normalized_owner_id.startswith("anon-")

    # 匿名ユーザーの外部 lookup は token 必須。同一 fingerprint 偶然一致による
    # cross-session 漏洩攻撃を防ぐ。
    if is_anonymous_lookup and not normalized_token:
        return None

    context = _get_pending_approval_context_from_memory(conversation_id, normalized_owner_id, normalized_token)
    if context:
        return context

    # 安全装置 (rubber-duck pr2-final-rubber-duck blocker #1, 2026-05-02):
    # in-memory に同 owner:conv の active pending approval が既に存在し、
    # かつ提示された token が不一致の場合、Cosmos fallback は stale (outer
    # save 完了前) → 旧 token で旧 plan を承認できてしまうため reject する。
    # 「in-memory が active pending approval の真実の source」と扱い、
    # 別 token を持つ stale な要求は process restart シナリオ以外では拒否。
    # process restart 時は _pending_approvals が空なので影響しない。
    if normalized_owner_id and normalized_token:
        active_entry = _pending_approvals.get(_pending_approval_key(conversation_id, normalized_owner_id))
        if isinstance(active_entry, dict):
            stored_token = _sanitize_optional_text(str(active_entry.get("approval_token") or ""))
            if stored_token and not hmac.compare_digest(stored_token, normalized_token):
                return None

    # Cosmos fallback: token があれば cross-partition 検索を許可。
    # token 経由の検証で同一文書を確実に取れるため、ID 衝突攻撃も防げる。
    allow_cross_owner = bool(normalized_token) or not normalized_owner_id

    conversation = await get_conversation(
        conversation_id,
        owner_id=None if (allow_cross_owner and normalized_token) else (normalized_owner_id or None),
        allow_cross_owner=allow_cross_owner,
    )
    if not conversation:
        return None
    if conversation.get("status") not in {"awaiting_approval", "awaiting_manager_approval"}:
        return None

    # Cosmos doc の owner / token を検証
    stored_doc_owner_id = _sanitize_optional_text(_get_conversation_owner_id(conversation))
    stored_doc_token = _get_pending_approval_token_from_conversation(conversation)
    if (
        is_anonymous_lookup
        and stored_doc_owner_id
        and not stored_doc_owner_id.startswith("anon-")
    ):
        # 匿名 lookup から実ユーザー所有の doc には到達不可
        return None
    if normalized_token and stored_doc_token and not hmac.compare_digest(normalized_token, stored_doc_token):
        # token 不一致は明示的拒否
        return None
    if is_anonymous_lookup and stored_doc_token and not normalized_token:
        # 匿名 + token 必須の doc に対し token なし lookup は拒否
        return None
    # 実ユーザー → 実ユーザー の cross-owner は token 一致でも拒否する
    # (rubber-duck 監査 2026-05-01)。authenticated user の漏洩 token を別の
    # authenticated user が使って approve できないようにする (anon の
    # fingerprint shift だけ token rescue を許す)。
    lookup_is_real_user = bool(normalized_owner_id) and not is_anonymous_lookup
    stored_is_real_user = bool(stored_doc_owner_id) and not stored_doc_owner_id.startswith("anon-")
    if (
        lookup_is_real_user
        and stored_is_real_user
        and stored_doc_owner_id != normalized_owner_id
    ):
        return None

    analysis_markdown = ""
    plan_markdown = ""
    previous_versions = _extract_committed_plan_versions(conversation)
    model_settings: dict | None = None
    workflow_settings: WorkflowSettings | None = None
    approval_scope = "manager" if conversation.get("status") == "awaiting_manager_approval" else "user"
    manager_callback_token = _get_manager_callback_token_from_conversation(conversation)
    conversation_settings = _get_conversation_settings(conversation)
    work_iq_session = _get_work_iq_session_from_conversation(conversation)
    for message in conversation.get("messages", []):
        event_name = message.get("event")
        data = message.get("data", {})
        if event_name == SSEEventType.APPROVAL_REQUEST.value:
            plan_markdown = data.get("plan_markdown", plan_markdown)
            event_model_settings = data.get("model_settings")
            if isinstance(event_model_settings, dict):
                model_settings = event_model_settings
            event_workflow_settings = data.get("workflow_settings")
            if isinstance(event_workflow_settings, dict):
                workflow_settings = _parse_saved_workflow_settings(event_workflow_settings)
            if data.get("approval_scope") == "manager":
                approval_scope = "manager"
        if event_name != SSEEventType.TEXT.value:
            continue
        agent_name = data.get("agent")
        if agent_name == "data-search-agent" and not analysis_markdown:
            analysis_markdown = data.get("content", "")
        if agent_name == "marketing-plan-agent":
            plan_markdown = data.get("content", plan_markdown)

    if not plan_markdown:
        return None

    context = {
        "user_input": conversation.get("input", ""),
        "analysis_markdown": analysis_markdown,
        "plan_markdown": plan_markdown,
        "model_settings": model_settings,
        "workflow_settings": workflow_settings,
        "approval_scope": approval_scope,
        "manager_callback_token": manager_callback_token or None,
        "owner_id": _get_conversation_owner_id(conversation),
        "conversation_settings": conversation_settings,
        "work_iq_session": work_iq_session,
    }
    # Preserve approval_token in restored context so re-caching in memory does not
    # drop it (rubber-duck audit 2026-05-01). Without this, a 2nd /approve POST
    # after restore would lose the token binding and degrade to anonymous lookup.
    if stored_doc_token:
        context["approval_token"] = stored_doc_token
    if previous_versions:
        context["previous_versions"] = previous_versions
    _store_pending_approval_context(conversation_id, context)
    return context


def _is_retryable_agent_error(exc: Exception) -> bool:
    """一時的な失敗かどうかを判定する。"""
    message = str(exc).lower()
    # コンテキスト長超過やバリデーションエラーはリトライしても無駄
    if any(kw in message for kw in ["context_length_exceeded", "invalid_payload", "invalid_request_error"]):
        return False
    return any(
        keyword in message
        for keyword in [
            "429",
            "rate limit",
            "too many requests",
            "timeout",
            "temporarily",
            "500",
            "server_error",
            "502",
            "503",
            "504",
        ]
    )


def _is_foundry_prompt_agent_unavailable(exc: Exception) -> bool:
    """Foundry Prompt Agent 自体の未設定だけ legacy fallback を許可する。"""
    if not isinstance(exc, ValueError):
        return False
    message = str(exc)
    return "AZURE_AI_PROJECT_ENDPOINT" in message or "Foundry Agent が未作成" in message


def _is_foundry_data_search_auth_error(exc: Exception) -> bool:
    """data-search-agent の 401/403 または OBO 認可エラー（Fail-Closed 対象）かを判定する。"""
    message = str(exc).lower()
    if "tool_user_error" in message and (
        "ara obo token request failed" in message or "failed to fetch access token" in message
    ):
        return True
    return any(
        token in message
        for token in (" 401 ", "401:", "401 ", "unauthorized", "forbidden", " 403 ", "403:", "user_impersonation")
    )


def _is_foundry_data_search_recoverable_error(exc: Exception) -> bool:
    """data-search-agent Foundry path で legacy fallback を許可するエラーかを判定する。

    Fail-Closed 原則: 401/403 や OBO 認可エラーではアプリ MI（legacy）へ降格させない。
    Foundry Agent 未作成または connection 設定不備のみ legacy fallback を許可する。
    """
    if _is_foundry_data_search_auth_error(exc):
        return False
    if _is_foundry_prompt_agent_unavailable(exc):
        return True
    message = str(exc).lower()
    if "project connection" in message and ("not found" in message or "missing" in message):
        return True
    if "foundry_fabric_connection_id" in message:
        return True
    return False


def _is_model_deployment_unavailable_error(exc: Exception) -> bool:
    """Foundry/OpenAI の deployment 未配置エラーを判定する。"""
    if isinstance(exc, ModelDeploymentUnavailableError):
        return True
    message = str(exc).lower()
    return (
        "deployment" in message
        and any(keyword in message for keyword in ["not found", "notfound", "does not exist", "unavailable"])
    ) or "model_deployment_unavailable" in message


def _is_foundry_work_iq_auth_error(exc: Exception) -> bool:
    """Foundry Work IQ delegated auth の OBO 失敗かを判定する。"""
    message = str(exc).lower()
    return "tool_user_error" in message and (
        "ara obo token request failed" in message or "failed to fetch access token" in message
    )


def _is_foundry_work_iq_timeout_error(exc: Exception) -> bool:
    """Foundry Work IQ connector の明示的な timeout かを判定する。"""
    return isinstance(exc, TimeoutError) and "foundry work iq connector timed out" in str(exc).lower()


def _is_code_interpreter_404(exc: Exception) -> bool:
    """Code Interpreter の 404 エラーかを判定する。

    Responses API が Code Interpreter コンテナを見つけられない場合に
    返す 404 エラーを検出する。
    """
    message = str(exc).lower()
    return "404" in message and "resource not found" in message


async def _await_blocking_call_with_timeout(call_coro: Awaitable[object], timeout_seconds: float) -> object:
    """to_thread 実行を応答待ちだけ timeout し、停止不能な thread を待ち続けない。"""
    task = asyncio.create_task(call_coro)
    done, _pending = await asyncio.wait({task}, timeout=timeout_seconds)
    if task in done:
        return await task
    task.cancel()
    raise TimeoutError(f"Foundry Work IQ connector timed out after {timeout_seconds:.0f}s")


def _derive_regulation_kb_query(user_input: str) -> str:
    """企画書テキストから規制チェック用の Foundry IQ 検索クエリを生成する。"""
    regulation_terms = "旅行広告 景品表示法 有利誤認 優良誤認 旅行業法 取引条件明示 表示規制"
    snippet = re.sub(r"[#*`>|\-]", " ", user_input or "")
    snippet = re.sub(r"\s+", " ", snippet).strip()[:80]
    return f"{snippet} {regulation_terms}".strip() if snippet else regulation_terms


# KB 未作成 (404) 時の Azure AI Search 直接 index 検索も実データ応答なので grounded として扱う
_GROUNDED_REGULATION_KB_SOURCES = frozenset({"Foundry IQ Agentic Retrieval", "Azure AI Search (直接検索)"})


async def _prefetch_regulation_foundry_iq(
    user_input: str,
    step: int,
    collector: list[ToolEventPayload],
) -> tuple[str, str]:
    """規制チェック判定の「前」に Foundry IQ ナレッジベース検索を実行し、(参照状態, 安全な根拠抜粋) を返す。

    - 取得テキストはモデル入力へ注入する前に必ず check_tool_response ガードを通し、指示上書きを含む場合は拒否する。
    - 応答の provenance (source が Foundry IQ Agentic Retrieval / Azure AI Search 直接検索 かつ results 非空) を
      厳密に検査し、'grounded' / 'fallback' / 'blocked' / 'error' を明確に区別する。
    """
    from src.agents.regulation_check import search_knowledge_base

    query = _derive_regulation_kb_query(user_input)
    before_len = len(collector)
    try:
        with tool_event_context(
            collector.append,
            agent_name="regulation-check-agent",
            step=step,
            step_key=resolve_step_key("regulation-check-agent"),
            provider="foundry",
        ):
            raw_result = await search_knowledge_base(query)
        full_text = str(raw_result or "").strip()
        if full_text:
            shield = await check_tool_response(full_text)
            if not shield.is_safe:
                logger.warning("事前取得した規制 KB 応答に危険パターンを検知したため注入を拒否しました: %s", shield.details)
                for ev in collector[before_len:]:
                    if ev.get("tool") == "foundry_iq_search":
                        ev["fallback"] = "blocked_by_guard"
                return "blocked", ""

        # 3000 文字へ切り詰める「前」に全文 JSON を解析して出所を厳密判定する
        provenance = "fallback"
        try:
            parsed = json.loads(full_text) if full_text else None
            if isinstance(parsed, dict):
                source_name = str(parsed.get("source", ""))
                if source_name == "blocked_by_guard":
                    for ev in collector[before_len:]:
                        if ev.get("tool") == "foundry_iq_search":
                            ev["fallback"] = "blocked_by_guard"
                    return "blocked", ""
                if source_name in _GROUNDED_REGULATION_KB_SOURCES and bool(parsed.get("results")):
                    provenance = "grounded"
        except json.JSONDecodeError:
            provenance = "fallback"

        if provenance != "grounded":
            for ev in collector[before_len:]:
                if ev.get("tool") == "foundry_iq_search" and not ev.get("fallback"):
                    ev["fallback"] = "local-regulation-rules"

        return provenance, full_text[:3000]
    except Exception as exc:
        logger.warning("規制チェックの Foundry IQ 事前取得に失敗しました: %s", exc)
        return "error", ""


async def _ensure_regulation_foundry_iq_used(
    user_input: str,
    step: int,
    collector: list[ToolEventPayload],
) -> bool:
    """互換ヘルパー: 規制チェックで Foundry IQ が未実行の場合に 1 回検索する。"""
    state, _ = await _prefetch_regulation_foundry_iq(user_input, step, collector)
    return state in ("grounded", "fallback")


async def _execute_agent(
    agent_name: str,
    agent_step: int,
    user_input: str,
    conversation_id: str,
    model_settings: dict | None = None,
    workflow_settings: WorkflowSettings | None = None,
    work_iq_session: WorkIQSessionMetadata | None = None,
    work_iq_access_token: str = "",
    work_iq_mcp_access_token: str = "",
    total_steps: int = _PIPELINE_TOTAL_STEPS,
    include_done: bool = False,
    caller_auth_mode: str = "anonymous",
    work_iq_invocation_id: str = "",
) -> AgentExecutionOutcome:
    """単一エージェントを実行し、SSE イベント列と結果テキストを返す。

    `work_iq_invocation_id` は呼び出し元が送出済みの `workiq_foundry_tool` running event と
    終端 event を束ねる ID。未指定なら実行ごとに一意な ID を発行する。
    """
    from src.agents import (
        create_brochure_gen_agent,
        create_data_search_agent,
        create_marketing_plan_agent,
        create_plan_revision_agent,
        create_regulation_check_agent,
        create_video_gen_agent,
    )
    from src.agents.data_search import original_user_prompt_context

    resolved_work_iq_invocation_id = _sanitize_optional_text(work_iq_invocation_id) or _new_work_iq_invocation_id()
    work_iq_enabled_for_span = bool(isinstance(work_iq_session, dict) and work_iq_session.get("enabled"))
    work_iq_status_for_span = (
        _sanitize_optional_text(work_iq_session.get("status") or work_iq_session.get("warning_code"))
        if isinstance(work_iq_session, dict)
        else "disabled"
    )
    model_deployment = resolve_tracing_model_deployment(model_settings)
    span = start_foundry_agent_span(
        agent_name=agent_name,
        conversation_id=conversation_id,
        step=agent_step,
        model_deployment=model_deployment,
        work_iq_enabled=work_iq_enabled_for_span,
        work_iq_status=work_iq_status_for_span or "disabled",
    )

    def _finish_agent_span(
        *,
        success: bool,
        latency_seconds: float,
        tool_calls: int = 0,
        total_tokens: int = 0,
        tool_events: list[ToolEventPayload] | None = None,
        error_code: str | None = None,
    ) -> None:
        current_work_iq_status = (
            _sanitize_optional_text(work_iq_session.get("status") or work_iq_session.get("warning_code"))
            if isinstance(work_iq_session, dict)
            else "disabled"
        )
        set_foundry_span_attributes(
            span,
            {
                "app.agent.latency_ms": int(latency_seconds * 1000),
                "app.agent.success": success,
                "app.tool.count": tool_calls,
                "app.tool.names": sorted(
                    {str(payload.get("tool", "")) for payload in tool_events or [] if payload.get("tool")}
                ),
                "app.work_iq.status": current_work_iq_status or "disabled",
                "gen_ai.usage.total_tokens": total_tokens,
            },
        )
        end_foundry_span(span, success=success, error_code=error_code)

    # brochure-gen-agent の場合、side-channel の conversation_id と画像設定を設定
    if agent_name == "brochure-gen-agent":
        from src.agents.brochure_gen import set_current_conversation_id, set_current_image_settings

        set_current_conversation_id(conversation_id)
        # model_settings 内の image_settings を画像コンテキスト変数にセット
        if model_settings and model_settings.get("image_settings"):
            set_current_image_settings(model_settings["image_settings"])
    if agent_name == "video-gen-agent":
        from src.agents.video_gen import set_current_conversation_id

        set_current_conversation_id(conversation_id)

    start_time = time.monotonic()
    agent_map = {
        "data-search-agent": (create_data_search_agent, 1),
        "marketing-plan-agent": (create_marketing_plan_agent, 2),
        "regulation-check-agent": (create_regulation_check_agent, 4),
        "plan-revision-agent": (create_plan_revision_agent, 4),
        "brochure-gen-agent": (create_brochure_gen_agent, 5),
        "video-gen-agent": (create_video_gen_agent, 5),
    }
    create_fn, default_step = agent_map.get(agent_name, (create_marketing_plan_agent, 2))
    step = agent_step or default_step
    collected_tool_events: list[ToolEventPayload] = []
    events = [
        format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": agent_name, "status": "running", "step": step, "total_steps": total_steps},
        )
    ]

    result = None
    delay_seconds = 5.0
    max_attempts = 5
    used_foundry_prompt_agent = False
    marketing_plan_runtime = _resolve_marketing_plan_runtime(workflow_settings) if agent_name == "marketing-plan-agent" else "legacy"
    if (
        agent_name == "marketing-plan-agent"
        and marketing_plan_runtime == "foundry_preprovisioned"
        and not (isinstance(work_iq_session, dict) and work_iq_session.get("enabled"))
    ):
        marketing_plan_runtime = "legacy"

    # data-search-agent runtime 解決と gating
    data_search_runtime: DataSearchRuntime = "legacy"
    fabric_connection_id_for_data_search = ""
    code_interpreter_for_data_search = False
    if agent_name == "data-search-agent":
        data_search_runtime = _resolve_data_search_runtime(workflow_settings)
        if data_search_runtime == "foundry_preprovisioned":
            settings_obj = get_settings()
            fabric_connection_id_for_data_search = _sanitize_optional_text(
                settings_obj.get("foundry_fabric_connection_id")
            )
            code_interpreter_for_data_search = _to_bool(settings_obj.get("enable_code_interpreter"))
            delegated_token_present = bool(_sanitize_optional_text(work_iq_access_token))
            # Gate: caller delegated AND token present AND connection_id 設定済
            gate_reasons: list[str] = []
            if caller_auth_mode != "delegated":
                gate_reasons.append("anonymous")
            if not delegated_token_present:
                gate_reasons.append("no_token")
            if not fabric_connection_id_for_data_search:
                gate_reasons.append("no_connection_id")
            if gate_reasons:
                logger.info(
                    "data-search-agent foundry_preprovisioned ゲートを満たさないため legacy に切替: %s",
                    ",".join(gate_reasons),
                )
                data_search_runtime = "legacy"

    for attempt in range(1, max_attempts + 1):
        attempt_tool_events: list[ToolEventPayload] = []
        try:
            if agent_name == "marketing-plan-agent" and marketing_plan_runtime == "foundry_preprovisioned":
                from src.foundry_prompt_agents import run_marketing_plan_prompt_agent

                work_iq_enabled_for_prompt = bool(
                    work_iq_session
                    and work_iq_session.get("enabled")
                    and _resolve_work_iq_runtime(workflow_settings) == "foundry_tool"
                )
                with tool_event_context(
                    attempt_tool_events.append,
                    agent_name=agent_name,
                    step=step,
                    step_key=resolve_step_key(agent_name),
                    provider="foundry",
                ):
                    run_prompt_agent = asyncio.to_thread(
                        run_marketing_plan_prompt_agent,
                        user_input,
                        model_settings,
                        work_iq={
                            "enabled": work_iq_enabled_for_prompt,
                            "source_scope": list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                        },
                        work_iq_access_token=work_iq_access_token,
                        work_iq_mcp_access_token=work_iq_mcp_access_token,
                    )
                    if work_iq_enabled_for_prompt:
                        timeout_seconds = _resolve_work_iq_timeout_seconds()
                        result = await _await_blocking_call_with_timeout(run_prompt_agent, timeout_seconds)
                    else:
                        result = await run_prompt_agent
                    used_foundry_prompt_agent = True
            elif agent_name == "data-search-agent" and data_search_runtime == "foundry_preprovisioned":
                from src.foundry_prompt_agents import run_data_search_prompt_agent

                with tool_event_context(
                    attempt_tool_events.append,
                    agent_name=agent_name,
                    step=step,
                    step_key=resolve_step_key(agent_name),
                    provider="foundry",
                ):
                    result = await run_data_search_prompt_agent(
                        user_input,
                        model_settings,
                        delegated_user_access_token=work_iq_access_token,
                        fabric_connection_id=fabric_connection_id_for_data_search,
                        code_interpreter_enabled=code_interpreter_for_data_search,
                    )
                    used_foundry_prompt_agent = True
            else:
                agent = create_fn(model_settings)
                effective_input = user_input
                prefetched_kb_state = "none"
                if agent_name == "regulation-check-agent":
                    prefetched_kb_state, kb_excerpt = await _prefetch_regulation_foundry_iq(
                        user_input,
                        step,
                        attempt_tool_events,
                    )
                    if prefetched_kb_state == "grounded" and kb_excerpt:
                        effective_input = (
                            f"{user_input}\n\n"
                            "## 事前取得した規制ナレッジベース参照結果（Foundry IQ / grounded）\n"
                            "以下の参照結果を根拠として規制チェックおよび修正提案を行ってください。\n"
                            f"```json\n{kb_excerpt}\n```"
                        )
                    elif prefetched_kb_state == "fallback" and kb_excerpt:
                        effective_input = (
                            f"{user_input}\n\n"
                            "## ローカル規程フォールバック参照結果（Foundry IQ 未接続/応答なし / fallback）\n"
                            "Foundry IQ への実接続応答が得られなかったため、以下のローカル規程を補助参照してください（Foundry IQ 参照済みとは断定しないこと）。\n"
                            f"```json\n{kb_excerpt}\n```"
                        )
                with tool_event_context(
                    attempt_tool_events.append,
                    agent_name=agent_name,
                    step=step,
                    step_key=resolve_step_key(agent_name),
                ), original_user_prompt_context(
                    user_input if agent_name == "data-search-agent" else ""
                ):
                    run_agent = agent.run(effective_input)
                    if agent_name == "brochure-gen-agent":
                        try:
                            result = await asyncio.wait_for(run_agent, timeout=_BROCHURE_AGENT_MAX_WAIT_SECONDS)
                        except TimeoutError as exc:
                            raise TimeoutError(
                                f"brochure-gen-agent timed out after {_BROCHURE_AGENT_MAX_WAIT_SECONDS:.0f}s"
                            ) from exc
                    else:
                        result = await run_agent
            collected_tool_events = attempt_tool_events
            break
        except Exception as exc:
            if _is_model_deployment_unavailable_error(exc):
                logger.warning("モデル deployment が利用できません: %s", exc)
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {
                            "message": "選択されたモデル deployment はこの環境で利用できません。設定を確認してください。",
                            "code": "MODEL_DEPLOYMENT_UNAVAILABLE",
                        },
                    )
                )
                for payload in _dedupe_tool_event_payloads(attempt_tool_events):
                    events.append(_format_tool_event_sse(payload))
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    tool_events=attempt_tool_events,
                    error_code="MODEL_DEPLOYMENT_UNAVAILABLE",
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )

            if agent_name == "marketing-plan-agent" and marketing_plan_runtime == "foundry_preprovisioned":
                attempt_tool_events.append(
                    _build_agent_tool_event(
                        "foundry_prompt_agent",
                        "failed",
                        agent_name=agent_name,
                        step=step,
                        source="foundry",
                        provider="foundry",
                        error_code="PROMPT_AGENT_RUNTIME_FAILED",
                        error_message=str(exc),
                    )
                )
                if _is_foundry_work_iq_auth_error(exc):
                    logger.warning("Foundry Work IQ delegated auth に失敗: %s", exc)
                    if isinstance(work_iq_session, dict):
                        work_iq_session["status"] = "auth_required"
                        work_iq_session["warning_code"] = "auth_required"
                    source_scope = (
                        list(work_iq_session.get("source_scope", []))
                        if isinstance(work_iq_session, dict) and isinstance(work_iq_session.get("source_scope"), list)
                        else []
                    )
                    events.append(
                        _format_tool_event_sse(
                            _build_agent_tool_event(
                                "workiq_foundry_tool",
                                "auth_required",
                                agent_name=agent_name,
                                step=step,
                                source="workiq",
                                provider="foundry",
                                display_name="Work IQ context tools",
                                invocation_id=resolved_work_iq_invocation_id,
                                error_code="WORKIQ_OBO_TOKEN_FAILED",
                                error_message="Foundry Work IQ delegated auth failed during OBO token exchange.",
                                source_scope=source_scope,
                            )
                        )
                    )
                    events.append(format_sse(SSEEventType.ERROR, _build_work_iq_blocked_error("auth_required")))
                    _finish_agent_span(
                        success=False,
                        latency_seconds=round(time.monotonic() - start_time, 1),
                        error_code="WORKIQ_OBO_TOKEN_FAILED",
                    )
                    return _build_agent_failure_outcome(
                        events,
                        agent_name=agent_name,
                        step=step,
                        total_steps=total_steps,
                        start_time=start_time,
                    )
                if _is_foundry_work_iq_timeout_error(exc):
                    logger.warning("Foundry Work IQ connector がタイムアウトしました: %s", exc)
                    if isinstance(work_iq_session, dict):
                        work_iq_session["status"] = "timeout"
                        work_iq_session["warning_code"] = "timeout"
                    source_scope = (
                        list(work_iq_session.get("source_scope", []))
                        if isinstance(work_iq_session, dict) and isinstance(work_iq_session.get("source_scope"), list)
                        else []
                    )
                    events.append(
                        _format_tool_event_sse(
                            _build_agent_tool_event(
                                "workiq_foundry_tool",
                                "timeout",
                                agent_name=agent_name,
                                step=step,
                                source="workiq",
                                provider="foundry",
                                display_name="Work IQ context tools",
                                invocation_id=resolved_work_iq_invocation_id,
                                error_code="WORKIQ_TIMEOUT",
                                error_message=str(exc) or "Foundry Work IQ connector timed out.",
                                source_scope=source_scope,
                            )
                        )
                    )
                    events.append(format_sse(SSEEventType.ERROR, _build_work_iq_blocked_error("timeout")))
                    _finish_agent_span(
                        success=False,
                        latency_seconds=round(time.monotonic() - start_time, 1),
                        error_code="WORKIQ_TIMEOUT",
                    )
                    return _build_agent_failure_outcome(
                        events,
                        agent_name=agent_name,
                        step=step,
                        total_steps=total_steps,
                        start_time=start_time,
                    )
                # Foundry 設定・プロビジョニング不備の場合は初回のみ
                # Agent Framework にフォールバックしてリトライ回数を消費しない
                if attempt == 1 and _is_foundry_prompt_agent_unavailable(exc):
                    logger.warning(
                        "Foundry marketing-plan-agent が利用できないため Agent Framework にフォールバックします: %s",
                        exc,
                    )
                    marketing_plan_runtime = "legacy"
                    continue
            # data-search-agent: Foundry path 失敗時は recoverable のときだけ legacy fallback
            if (
                agent_name == "data-search-agent"
                and data_search_runtime == "foundry_preprovisioned"
                and attempt == 1
                and _is_foundry_data_search_recoverable_error(exc)
            ):
                logger.warning(
                    "Foundry data-search-agent が recoverable error のため Agent Framework にフォールバックします: %s",
                    exc,
                )
                attempt_tool_events.append(
                    _build_agent_tool_event(
                        "foundry_data_search_prompt_agent",
                        "failed",
                        agent_name=agent_name,
                        step=step,
                        source="foundry",
                        provider="foundry",
                        error_code="DATA_SEARCH_FOUNDRY_FALLBACK",
                        error_message=str(exc),
                    )
                )
                # 集めた tool events を保持して legacy retry に進む
                events.extend(_format_tool_event_sse(p) for p in _dedupe_tool_event_payloads(attempt_tool_events))
                data_search_runtime = "legacy"
                used_foundry_prompt_agent = False
                continue
            # Code Interpreter 404: 無効化してリトライ（リトライ回数を消費しない）
            if agent_name == "data-search-agent" and _is_code_interpreter_404(exc):
                from src.agents.data_search import _should_enable_code_interpreter, set_code_interpreter_available

                if _should_enable_code_interpreter():
                    set_code_interpreter_available(False)
                    logger.warning("Code Interpreter 404 を検出。無効化してリトライします: %s", exc)
                    continue

            if agent_name == "brochure-gen-agent" and (
                isinstance(exc, TimeoutError) or attempt == max_attempts
            ):
                logger.warning("brochure-gen-agent の通常生成に失敗したためフォールバックを返します: %s", exc)
                fallback_outcome = await _build_brochure_fallback_outcome(
                    events=events,
                    source_text=user_input,
                    conversation_id=conversation_id,
                    step=step,
                    total_steps=total_steps,
                    include_done=include_done,
                    start_time=start_time,
                    model_settings=model_settings,
                )
                _finish_agent_span(
                    success=fallback_outcome["success"],
                    latency_seconds=fallback_outcome["latency_seconds"],
                    tool_calls=fallback_outcome["tool_calls"],
                    total_tokens=fallback_outcome["total_tokens"],
                    error_code=exc.__class__.__name__,
                )
                return fallback_outcome

            if attempt == max_attempts or not _is_retryable_agent_error(exc):
                logger.exception("エージェント(%s)の実行に失敗", agent_name)
                # クライアントには内部詳細を返さない
                error_msg = f"{agent_name} の実行に失敗しました。しばらく待ってから再試行してください。"
                error_code = "AGENT_RUNTIME_ERROR"
                if agent_name == "data-search-agent" and _is_foundry_data_search_auth_error(exc):
                    error_msg = (
                        "Fabric データエージェントへのアクセス権限がありません（401/403）。"
                        "管理者に Fabric ワークスペース権限を確認してください。"
                    )
                    error_code = "FABRIC_ACCESS_DENIED"
                elif "429" in str(exc) or "too many requests" in str(exc).lower():
                    error_msg = "API のレート制限に達しました。30 秒ほど待ってから再試行してください。"
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {"message": error_msg, "code": error_code},
                    )
                )
                for payload in _dedupe_tool_event_payloads(attempt_tool_events):
                    events.append(_format_tool_event_sse(payload))
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    tool_events=attempt_tool_events,
                    error_code=exc.__class__.__name__,
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )

            logger.warning(
                "エージェント(%s)で一時エラーが発生。%d 回目を %.1f 秒後に再試行します: %s",
                agent_name,
                attempt + 1,
                delay_seconds,
                exc,
            )
            await asyncio.sleep(delay_seconds)
            # 連続失敗時の待ち時間爆発を防ぐため上限を 30 秒に制限
            delay_seconds = min(delay_seconds * 2 + random.uniform(0, delay_seconds * 0.3), 30.0)

    result_text = _extract_result_text(result)
    token_usage = _extract_token_usage(result)
    total_tokens = token_usage.get("total_tokens", 0)
    prompt_tokens = token_usage.get("prompt_tokens", 0)
    completion_tokens = token_usage.get("completion_tokens", 0)
    estimated_cost_usd = _estimate_cost_usd(token_usage, model_settings)
    tool_names = _extract_tool_names(result, agent_name, result_text)
    if agent_name == "regulation-check-agent" and "foundry_iq_search" not in tool_names:
        # ライブ Foundry IQ 応答が得られた場合のみ foundry_iq_search 完了として計上する（ローカルフォールバックを実接続扱いしない）
        if prefetched_kb_state == "grounded" and any(
            ev.get("tool") == "foundry_iq_search" and ev.get("status") == "completed" for ev in collected_tool_events
        ):
            tool_names = _merge_tool_names(tool_names, ["foundry_iq_search"])
    if agent_name == "marketing-plan-agent" and used_foundry_prompt_agent:
        work_iq_enabled_for_prompt = bool(
            work_iq_session
            and work_iq_session.get("enabled")
            and _resolve_work_iq_runtime(workflow_settings) == "foundry_tool"
        )
        if work_iq_enabled_for_prompt:
            oauth_consent_request = _find_output_item_by_type(result, "oauth_consent_request")
            if oauth_consent_request is not None:
                consent_link = _extract_oauth_consent_link(oauth_consent_request)
                consent_payload = _build_agent_tool_event(
                    "workiq_foundry_tool",
                    "auth_required",
                    agent_name=agent_name,
                    step=step,
                    source="workiq",
                    provider="foundry",
                    display_name="Work IQ context tools",
                    invocation_id=resolved_work_iq_invocation_id,
                    error_code="WORKIQ_CONSENT_REQUIRED",
                    error_message="Foundry Work IQ requires OAuth consent before the marketing plan can run.",
                    source_scope=list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                )
                if consent_link:
                    consent_payload["consent_link"] = consent_link
                events.append(_format_tool_event_sse(consent_payload))
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {
                            "message": "Foundry Work IQ の同意が必要です。サインイン後に再実行してください。",
                            "code": "WORKIQ_AUTH_REQUIRED",
                            "consent_link": consent_link,
                        },
                    )
                )
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    tool_events=[consent_payload],
                    error_code="WORKIQ_CONSENT_REQUIRED",
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )
            mcp_approval_request = _find_output_item_by_type(result, "mcp_approval_request")
            if mcp_approval_request is not None:
                approval_payload = _build_agent_tool_event(
                    "workiq_foundry_tool",
                    "failed",
                    agent_name=agent_name,
                    step=step,
                    source="workiq",
                    provider="foundry",
                    display_name="Work IQ context tools",
                    invocation_id=resolved_work_iq_invocation_id,
                    error_code="WORKIQ_APPROVAL_REQUIRED",
                    error_message="Foundry Work IQ returned an MCP approval request.",
                    source_scope=list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                )
                approval_payload["approval_request_id"] = _sanitize_optional_text(getattr(mcp_approval_request, "id", ""))
                events.append(_format_tool_event_sse(approval_payload))
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {
                            "message": "Foundry Work IQ の承認待ちが発生したため、企画書生成を中断しました。",
                            "code": "WORKIQ_APPROVAL_REQUIRED",
                        },
                    )
                )
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    tool_events=[approval_payload],
                    error_code="WORKIQ_APPROVAL_REQUIRED",
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )
            work_iq_mcp_calls = _extract_mcp_calls(result, server_labels=_WORK_IQ_MCP_SERVER_LABELS)
            if not work_iq_mcp_calls:
                events.append(
                    _format_tool_event_sse(
                        _build_agent_tool_event(
                            "workiq_foundry_tool",
                            "failed",
                            agent_name=agent_name,
                            step=step,
                            source="workiq",
                            provider="foundry",
                            display_name="Work IQ context tools",
                            invocation_id=resolved_work_iq_invocation_id,
                            error_code="WORKIQ_NOT_USED",
                            error_message="Foundry marketing-plan completed without any Work IQ MCP calls.",
                            source_scope=list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                        )
                    )
                )
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {
                            "message": "Foundry Work IQ tool が実行されなかったため、企画書生成を中断しました。",
                            "code": "WORKIQ_NOT_USED",
                        },
                    )
                )
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    error_code="WORKIQ_NOT_USED",
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )
            failed_mcp_calls = [call for call in work_iq_mcp_calls if not _is_successful_mcp_call(call)]
            if failed_mcp_calls:
                failure_message = _summarize_mcp_call_failure(failed_mcp_calls[0])
                events.append(
                    _format_tool_event_sse(
                        _build_agent_tool_event(
                            "workiq_foundry_tool",
                            "failed",
                            agent_name=agent_name,
                            step=step,
                            source="workiq",
                            provider="foundry",
                            display_name="Work IQ context tools",
                            invocation_id=resolved_work_iq_invocation_id,
                            error_code="WORKIQ_CALL_FAILED",
                            error_message=failure_message,
                            source_scope=list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                        )
                    )
                )
                events.append(
                    format_sse(
                        SSEEventType.ERROR,
                        {
                            "message": "Foundry Work IQ tool の実行に失敗したため、企画書生成を中断しました。",
                            "code": "WORKIQ_CALL_FAILED",
                        },
                    )
                )
                _finish_agent_span(
                    success=False,
                    latency_seconds=round(time.monotonic() - start_time, 1),
                    error_code="WORKIQ_CALL_FAILED",
                )
                return _build_agent_failure_outcome(
                    events,
                    agent_name=agent_name,
                    step=step,
                    total_steps=total_steps,
                    start_time=start_time,
                )
            workiq_evidence = _extract_workiq_evidence_from_plan(result_text)
            collected_tool_events.append(
                _build_agent_tool_event(
                    "workiq_foundry_tool",
                    "completed",
                    agent_name=agent_name,
                    step=step,
                    source="workiq",
                    provider="foundry",
                    display_name="Work IQ context tools",
                    invocation_id=resolved_work_iq_invocation_id,
                    source_scope=list(work_iq_session.get("source_scope", [])) if work_iq_session else [],
                    source_metadata=_build_foundry_workiq_source_metadata(work_iq_session) or None,
                    evidence=workiq_evidence or None,
                )
            )
        collected_tool_events.append(
            _build_agent_tool_event(
                "foundry_prompt_agent",
                "completed",
                agent_name=agent_name,
                step=step,
                source="foundry",
                provider="foundry",
            )
        )
    explicit_completed_tools = {
        str(payload.get("tool", ""))
        for payload in collected_tool_events
        if payload.get("status") == "completed"
    }

    tool_shield = await check_tool_response(result_text)
    if not tool_shield.is_safe:
        events.append(
            format_sse(
                SSEEventType.ERROR,
                {"message": "ツール応答が安全性チェックに失敗しました", "code": "TOOL_RESPONSE_BLOCKED"},
            )
        )
        _finish_agent_span(
            success=False,
            latency_seconds=round(time.monotonic() - start_time, 1),
            tool_events=collected_tool_events,
            error_code="TOOL_RESPONSE_BLOCKED",
        )
        return _build_agent_failure_outcome(
            events,
            agent_name=agent_name,
            step=step,
            total_steps=total_steps,
            start_time=start_time,
        )

    events.extend(_build_content_events(agent_name, result_text))

    # Side-channel 画像の取得（brochure-gen-agent のツールが画像を side-channel に保存する）
    if agent_name == "brochure-gen-agent":
        from src.agents.brochure_gen import pop_pending_images, set_current_conversation_id

        set_current_conversation_id(conversation_id)
        pending = pop_pending_images(conversation_id)
        brochure_tools: list[str] = []
        if "hero" in pending:
            brochure_tools.append("generate_hero_image")
        if any(key.startswith("banner_") for key in pending):
            brochure_tools.append("generate_banner_image")
        tool_names = _merge_tool_names(tool_names, brochure_tools)

        # ブローシャ HTML に画像を埋め込む
        resolved_pending = pending
        for i, evt in enumerate(events):
            if '"content_type": "html"' in evt and '"brochure-gen-agent"' in evt:
                data_match = re.search(r"data: ({.*})", evt)
                if data_match:
                    try:
                        data = json.loads(data_match.group(1))
                        html_content = data.get("content", "")
                        if "<html" in html_content.lower() or "<!doctype" in html_content.lower():
                            resolved_pending = _resolve_brochure_pending_images(pending)
                            data["content"] = _inject_images_into_html(html_content, resolved_pending)
                            events[i] = (
                                f"event: {SSEEventType.TEXT.value}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                            )
                    except (json.JSONDecodeError, AttributeError):
                        pass
                break

        # IMAGE イベントも別途送出（Images タブ用）
        for img_key, img_data_uri in resolved_pending.items():
            events.append(
                format_sse(
                    SSEEventType.IMAGE,
                    {"url": img_data_uri, "alt": f"Generated {img_key} image", "agent": agent_name},
                )
            )

        # 注: 動画ジョブの pop + polling は _post_approval_events() で一括処理する。
        # ここで pop すると二重消費になるため、通知メッセージのみ出す。

    # Code Interpreter 画像の取得（data-search-agent がグラフを生成する場合）
    if agent_name == "data-search-agent" and result is not None:
        ci_images = _extract_code_interpreter_images(result)
        if ci_images:
            tool_names = _merge_tool_names(tool_names, ["code_interpreter"])
        for ci_img in ci_images:
            events.append(
                format_sse(
                    SSEEventType.IMAGE,
                    {"url": ci_img["url"], "alt": ci_img["alt"], "agent": agent_name},
                )
            )

    inferred_tool_events: list[ToolEventPayload] = []
    web_search_evidence = _extract_web_search_evidence(result, result_text) if "web_search" in tool_names else []
    for tool_name in tool_names:
        if tool_name in explicit_completed_tools:
            continue
        inferred_tool_events.append(
            _build_agent_tool_event(
                tool_name,
                "completed",
                agent_name=agent_name,
                step=step,
                source="web_iq" if tool_name == "web_search" else "foundry",
                provider="foundry",
                inferred=True,
                evidence=web_search_evidence if tool_name == "web_search" else None,
            )
        )

    all_tool_events = _dedupe_tool_event_payloads([*collected_tool_events, *inferred_tool_events])
    for payload in all_tool_events:
        events.append(_format_tool_event_sse(payload))

    events.append(
        format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": agent_name, "status": "completed", "step": step, "total_steps": total_steps},
        )
    )

    elapsed = round(time.monotonic() - start_time, 1)
    tool_calls = sum(1 for payload in all_tool_events if payload.get("status") == "completed")

    _finish_agent_span(
        success=True,
        latency_seconds=elapsed,
        tool_calls=tool_calls,
        total_tokens=total_tokens,
        tool_events=all_tool_events,
    )

    outcome: AgentExecutionOutcome = {
        "events": events,
        "text": result_text,
        "success": True,
        "latency_seconds": elapsed,
        "tool_calls": tool_calls,
        "total_tokens": total_tokens,
    }
    if prompt_tokens > 0:
        outcome["prompt_tokens"] = prompt_tokens
    if completion_tokens > 0:
        outcome["completion_tokens"] = completion_tokens
    if estimated_cost_usd is not None:
        outcome["estimated_cost_usd"] = estimated_cost_usd

    if include_done:
        events.append(
            format_sse(
                SSEEventType.DONE,
                {
                    "conversation_id": conversation_id,
                    "metrics": _build_done_metrics(
                        latency_seconds=elapsed,
                        tool_calls=tool_calls,
                        total_tokens=total_tokens,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        agent_metrics={agent_name: _build_agent_metric_snapshot(outcome)},
                    ),
                },
            )
        )

    return outcome


async def _execute_agent_with_runtime(
    *,
    agent_name: str,
    agent_step: int,
    user_input: str,
    conversation_id: str,
    model_settings: dict | None = None,
    workflow_settings: WorkflowSettings | None = None,
    work_iq_session: WorkIQSessionMetadata | None = None,
    work_iq_access_token: str = "",
    work_iq_mcp_access_token: str = "",
    total_steps: int = _PIPELINE_TOTAL_STEPS,
    include_done: bool = False,
    caller_auth_mode: str = "anonymous",
    work_iq_invocation_id: str = "",
) -> AgentExecutionOutcome:
    """workflow_settings 非対応の monkeypatch とも両立させる。"""
    kwargs = {
        "agent_name": agent_name,
        "agent_step": agent_step,
        "user_input": user_input,
        "conversation_id": conversation_id,
        "model_settings": model_settings,
        "workflow_settings": workflow_settings,
        "work_iq_session": work_iq_session,
        "work_iq_access_token": work_iq_access_token,
        "work_iq_mcp_access_token": work_iq_mcp_access_token,
        "total_steps": total_steps,
        "include_done": include_done,
        "caller_auth_mode": caller_auth_mode,
        "work_iq_invocation_id": work_iq_invocation_id,
    }
    if "workflow_settings" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("workflow_settings")
    if "work_iq_session" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("work_iq_session")
    if "work_iq_access_token" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("work_iq_access_token")
    if "work_iq_mcp_access_token" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("work_iq_mcp_access_token")
    if "caller_auth_mode" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("caller_auth_mode")
    if "work_iq_invocation_id" not in inspect.signature(_execute_agent).parameters:
        kwargs.pop("work_iq_invocation_id")
    return await _execute_agent(**kwargs)


async def _maybe_run_quality_review(review_input: str) -> list[str]:
    """Agent5 の品質レビューをオプショナルに実行する。"""
    if not review_input.strip():
        return []

    try:
        from src.agents import create_review_agent

        review_agent = create_review_agent()
        if review_agent is None:
            return []

        review_result = await review_agent.run(review_input)
        review_text = _extract_result_text(review_result)
        if not review_text:
            return []

        return [format_sse(SSEEventType.TEXT, {"content": review_text, "agent": "quality-review-agent"})]
    except (ImportError, ValueError, OSError) as exc:
        logger.warning("Agent5 品質レビューの実行に失敗（スキップ）: %s", exc)
        return []
    except (RuntimeError, TypeError):
        logger.warning("Agent5 品質レビューの実行に失敗（スキップ）", exc_info=True)
        return []


# --- リクエスト / レスポンスモデル ---


class ChatRequest(BaseModel):
    """チャットリクエスト"""

    message: str = Field(..., min_length=1)
    conversation_id: str | None = Field(None, max_length=100)
    settings: dict | None = Field(None, description="旧互換 settings。user_settings / conversation_settings へ段階移行中")
    user_settings: dict | None = Field(None, description="会話途中でも変更可能なモデル設定")
    conversation_settings: dict | None = Field(None, description="会話単位で固定する Work IQ 設定")
    workflow_settings: dict | None = Field(None, description="承認フロー設定")
    refine_context: RefineContext | None = Field(None, description="改善リクエストの補助文脈")

    @field_validator("message")
    @classmethod
    def sanitize_message(cls, v: str) -> str:
        """前後空白除去・制御文字除去・空文字拒否"""
        return _sanitize_text(v)


class ApproveRequest(BaseModel):
    """承認/修正リクエスト"""

    conversation_id: str = Field(..., max_length=100)
    response: str = Field(..., min_length=1)
    # `approval_request` イベントで配布した per-conversation token。匿名ユーザーの cross-owner
    # 承認バイパスを防ぐ bearer secret として機能する (cf. `_can_access_pending_approval`).
    approval_token: str | None = Field(None, max_length=128)

    @field_validator("response")
    @classmethod
    def sanitize_response(cls, v: str) -> str:
        """前後空白除去・制御文字除去・空文字拒否"""
        return _sanitize_text(v)


class ManagerApprovalCallbackRequest(BaseModel):
    """Logic Apps からの上司承認コールバック。"""

    conversation_id: str | None = Field(None, max_length=100)
    approved: bool
    comment: str | None = Field(None, max_length=2000)
    approver_email: str | None = Field(None, max_length=320)
    callback_token: str | None = Field(None, max_length=255)

    @field_validator("comment")
    @classmethod
    def sanitize_comment(cls, v: str | None) -> str | None:
        """コメントは空を許容しつつ制御文字だけ除去する。"""
        cleaned = _sanitize_optional_text(v)
        return cleaned or None

    @field_validator("approver_email")
    @classmethod
    def sanitize_approver_email(cls, v: str | None) -> str | None:
        """承認者メールアドレスを正規化する。"""
        email = _sanitize_email_value(v)
        return email or None

    @field_validator("callback_token")
    @classmethod
    def sanitize_callback_token(cls, v: str | None) -> str | None:
        """callback token を正規化する。"""
        token = _sanitize_optional_text(v)
        return token or None


# --- モック SSE ジェネレーター（Phase 1: Azure 未接続のデモ用） ---


async def mock_event_generator(user_input: str, conversation_id: str):
    """デモ用のモック SSE イベントを生成する。Phase 2 以降で実 Workflow に置き換える。"""

    # Agent1: データ検索
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "data-search-agent",
            "status": "running",
            "step": 1,
            "total_steps": 4,
        },
    )
    await asyncio.sleep(0.5)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "search_sales_history",
            "status": "completed",
            "agent": "data-search-agent",
            "evidence": [
                {
                    "id": "mock-fabric-sales",
                    "title": "販売履歴サマリ",
                    "source": "fabric",
                    "quote": "沖縄エリアの春季売上は前年比 +12% で推移。",
                    "relevance": 0.9,
                }
            ],
            "charts": [
                {
                    "chart_type": "bar",
                    "title": "春季売上",
                    "series": ["revenue"],
                    "data": [{"plan": "沖縄ファミリー", "revenue": 358400}],
                }
            ],
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": "## データ分析サマリ\n\n沖縄エリアの春季売上は前年比 **+12%** で推移。"
            "ファミリー層が全体の 45% を占め、特に 3〜4 月の需要が高い傾向です。",
            "agent": "data-search-agent",
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "data-search-agent",
            "status": "completed",
            "step": 1,
            "total_steps": 4,
        },
    )

    # Agent2: 施策生成
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "marketing-plan-agent",
            "status": "running",
            "step": 2,
            "total_steps": 4,
        },
    )
    await asyncio.sleep(0.5)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "web_search",
            "status": "completed",
            "agent": "marketing-plan-agent",
            "source": "local",
            "provider": "local",
            "evidence": [
                {
                    "id": "mock-web-trend",
                    "title": "旅行市場トレンド（モック）",
                    "source": "local",
                    "quote": "春休みのファミリー旅行需要が堅調に推移。",
                    "relevance": 0.7,
                }
            ],
        },
    )
    await asyncio.sleep(0.3)

    plan_markdown = (
        "# 春の沖縄ファミリープラン 企画書\n\n"
        "## キャッチコピー案\n"
        "1. 「家族で発見！春色おきなわ」\n"
        "2. 「ちゅら海と笑顔の春休み」\n\n"
        "## ターゲット\n"
        "- 小学生の子ども連れファミリー（30〜40代親）\n\n"
        "## プラン概要\n"
        "- 3泊4日　那覇 → 美ら海水族館 → 古宇利島\n"
        "- 価格帯: 1人あたり 89,800円〜\n"
    )
    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": plan_markdown,
            "agent": "marketing-plan-agent",
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "marketing-plan-agent",
            "status": "completed",
            "step": 2,
            "total_steps": 4,
        },
    )

    # 承認要求（ここでストリーム一旦終了。フロントエンドが approve EP を呼ぶ）
    yield format_sse(
        SSEEventType.APPROVAL_REQUEST,
        {
            "prompt": "上記の企画書を確認してください。承認する場合は「承認」、修正したい場合は修正内容を入力してください。",
            "conversation_id": conversation_id,
            "plan_markdown": plan_markdown,
        },
    )


async def _mock_post_approval_events(conversation_id: str):
    """承認後の Agent3 → Agent4 のモック SSE イベント"""

    # Agent3: 規制チェック
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "regulation-check-agent",
            "status": "running",
            "step": 3,
            "total_steps": 4,
        },
    )
    await asyncio.sleep(0.5)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "check_ng_expressions",
            "status": "completed",
            "agent": "regulation-check-agent",
            "evidence": [
                {
                    "id": "mock-local-ng",
                    "title": "NG 表現辞書",
                    "source": "local-check",
                    "quote": "禁止表現リストを照合し、該当表現は検出されませんでした。",
                }
            ],
        },
    )
    await asyncio.sleep(0.2)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "check_travel_law_compliance",
            "status": "completed",
            "agent": "regulation-check-agent",
            "evidence": [
                {
                    "id": "mock-travel-law",
                    "title": "旅行業法チェックリスト",
                    "source": "local-check",
                    "quote": "広告表示規制と登録番号表示を確認しました。",
                }
            ],
            "charts": [
                {
                    "chart_type": "table",
                    "title": "旅行業法チェック結果",
                    "data": [{"check_item": "広告表示規制", "status": "✅ 適合"}],
                }
            ],
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": "## レギュレーションチェック結果\n\n"
            "✅ 旅行業法: 適合（書面交付義務・広告表示規制を確認済み）\n"
            "✅ 景品表示法: 適合（有利誤認・優良誤認なし）\n"
            "⚠️ 修正提案: 価格表示に「税込」を追記することを推奨\n\n"
            "### 修正済み企画書\n"
            "- 価格帯: 1人あたり **89,800円〜（税込）** に修正\n"
            "- 旅行会社登録番号をフッターに追加\n",
            "agent": "regulation-check-agent",
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "regulation-check-agent",
            "status": "completed",
            "step": 3,
            "total_steps": 4,
        },
    )

    # Agent4: 販促物生成
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "brochure-gen-agent",
            "status": "running",
            "step": 4,
            "total_steps": 4,
        },
    )
    await asyncio.sleep(0.5)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "generate_hero_image",
            "status": "completed",
            "agent": "brochure-gen-agent",
        },
    )
    await asyncio.sleep(0.3)

    # HTML ブローシャ
    brochure_html = (
        "<!DOCTYPE html><html lang='ja'><head><meta charset='UTF-8'>"
        "<style>body{font-family:'Noto Sans JP',sans-serif;margin:0;}"
        ".hero{background:linear-gradient(135deg,#0066CC,#00A86B);color:#fff;padding:60px 40px;text-align:center;}"
        ".hero h1{font-size:2em;margin:0 0 10px;}.hero p{font-size:1.2em;opacity:0.9;}"
        ".content{padding:40px;max-width:800px;margin:0 auto;}"
        ".price{background:#f0f9ff;padding:20px;border-radius:8px;margin:20px 0;}"
        ".footer{background:#333;color:#aaa;padding:20px 40px;font-size:0.8em;text-align:center;}"
        "</style></head><body>"
        "<div class='hero'><h1>🌺 春の沖縄ファミリープラン</h1>"
        "<p>家族で発見！春色おきなわ</p></div>"
        "<div class='content'>"
        "<h2>プラン概要</h2>"
        "<p>3泊4日で沖縄の魅力を満喫するファミリー向けプラン。</p>"
        "<ul><li>1日目: 那覇到着 → 国際通り散策</li>"
        "<li>2日目: 美ら海水族館 → 海洋博公園</li>"
        "<li>3日目: 古宇利島 → ハートロック → ビーチ</li>"
        "<li>4日目: 首里城 → 那覇空港</li></ul>"
        "<div class='price'><h3>💰 料金</h3>"
        "<p><strong>1人あたり 89,800円〜（税込）</strong></p>"
        "<p>小学生以下: 59,800円〜（税込）</p></div></div>"
        "<div class='footer'>"
        "<p>株式会社トラベルマーケティング｜観光庁長官登録旅行業第○○○○号</p>"
        "<p>※写真はイメージです</p></div></body></html>"
    )
    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": brochure_html,
            "agent": "brochure-gen-agent",
            "content_type": "html",
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "generate_banner_image",
            "status": "completed",
            "agent": "brochure-gen-agent",
        },
    )
    await asyncio.sleep(0.2)

    # ヒーロー画像（SVG data URI — 沖縄の海をイメージ）
    hero_svg = (
        "data:image/svg+xml;charset=utf-8,"
        "%3Csvg xmlns='http://www.w3.org/2000/svg' width='800' height='400'%3E"
        "%3Cdefs%3E%3ClinearGradient id='sky' x1='0' y1='0' x2='0' y2='1'%3E"
        "%3Cstop offset='0%25' stop-color='%2387CEEB'/%3E"
        "%3Cstop offset='100%25' stop-color='%23E0F7FF'/%3E"
        "%3C/linearGradient%3E"
        "%3ClinearGradient id='sea' x1='0' y1='0' x2='0' y2='1'%3E"
        "%3Cstop offset='0%25' stop-color='%230099CC'/%3E"
        "%3Cstop offset='100%25' stop-color='%23006699'/%3E"
        "%3C/linearGradient%3E%3C/defs%3E"
        "%3Crect width='800' height='400' fill='url(%23sky)'/%3E"
        "%3Crect y='250' width='800' height='150' fill='url(%23sea)'/%3E"
        "%3Ccircle cx='650' cy='80' r='50' fill='%23FFD700' opacity='0.9'/%3E"
        "%3Cellipse cx='400' cy='250' rx='300' ry='20' fill='%23F5DEB3'/%3E"
        "%3Ctext x='400' y='180' text-anchor='middle' font-size='36' "
        "font-family='sans-serif' fill='%23333' font-weight='bold'%3E"
        "%F0%9F%8C%BA 春の沖縄ファミリープラン%3C/text%3E"
        "%3Ctext x='400' y='220' text-anchor='middle' font-size='18' "
        "font-family='sans-serif' fill='%23555'%3E"
        "家族で発見！春色おきなわ%3C/text%3E"
        "%3C/svg%3E"
    )
    yield format_sse(
        SSEEventType.IMAGE,
        {
            "url": hero_svg,
            "alt": "沖縄の美ら海をイメージしたヒーロー画像",
            "agent": "brochure-gen-agent",
        },
    )
    await asyncio.sleep(0.2)

    # バナー画像（SNS 用）
    banner_svg = (
        "data:image/svg+xml;charset=utf-8,"
        "%3Csvg xmlns='http://www.w3.org/2000/svg' width='1200' height='628'%3E"
        "%3Crect width='1200' height='628' fill='%230066CC'/%3E"
        "%3Crect x='40' y='40' width='1120' height='548' rx='16' "
        "fill='white' opacity='0.95'/%3E"
        "%3Ctext x='600' y='200' text-anchor='middle' font-size='48' "
        "font-family='sans-serif' fill='%230066CC' font-weight='bold'%3E"
        "✈️ 春の沖縄ファミリープラン%3C/text%3E"
        "%3Ctext x='600' y='280' text-anchor='middle' font-size='28' "
        "font-family='sans-serif' fill='%23333'%3E"
        "3泊4日 89,800円〜（税込）%3C/text%3E"
        "%3Ctext x='600' y='340' text-anchor='middle' font-size='22' "
        "font-family='sans-serif' fill='%23FF6B35'%3E"
        "🌺 家族で発見！春色おきなわ%3C/text%3E"
        "%3Crect x='450' y='400' width='300' height='60' rx='30' fill='%23FF6B35'/%3E"
        "%3Ctext x='600' y='440' text-anchor='middle' font-size='20' "
        "font-family='sans-serif' fill='white' font-weight='bold'%3E"
        "詳しくはこちら →%3C/text%3E"
        "%3C/svg%3E"
    )
    yield format_sse(
        SSEEventType.IMAGE,
        {
            "url": banner_svg,
            "alt": "SNS バナー画像（Instagram / Twitter 用）",
            "agent": "brochure-gen-agent",
        },
    )
    await asyncio.sleep(0.3)

    # 販促動画生成（モック）
    yield format_sse(
        SSEEventType.TOOL_EVENT,
        {
            "tool": "generate_promo_video",
            "status": "completed",
            "agent": "video-gen-agent",
        },
    )
    await asyncio.sleep(0.2)

    yield format_sse(
        SSEEventType.TEXT,
        {
            "agent": "video-gen-agent",
            "content": "🎬 販促動画を生成中です（ジョブID: promo-mock-12345）。完了まで数分かかります。",
            "content_type": "text",
        },
    )
    await asyncio.sleep(0.2)

    # Mock 販促動画 URL
    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": "https://example.com/mock-promo-video.mp4",
            "agent": "video-gen-agent",
            "content_type": "video",
        },
    )
    await asyncio.sleep(0.2)

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "brochure-gen-agent",
            "status": "completed",
            "step": 4,
            "total_steps": 4,
        },
    )

    # 完了
    yield format_sse(
        SSEEventType.DONE,
        {
            "conversation_id": conversation_id,
            "metrics": {
                "latency_seconds": 4.8,
                "tool_calls": 6,
                "total_tokens": 3200,
            },
        },
    )


async def _mock_revision_events(revision_text: str, conversation_id: str):
    """修正指示を受けて Agent2 を再実行するモック SSE イベント"""

    # Agent2 再実行
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "marketing-plan-agent",
            "status": "running",
            "step": 2,
            "total_steps": 4,
        },
    )
    await asyncio.sleep(0.5)

    revised_plan = (
        "# 春の沖縄ファミリープラン 企画書（修正版）\n\n"
        f"## 修正内容\n> {revision_text}\n\n"
        "## キャッチコピー案（修正後）\n"
        "1. 「わくわく発見！春の沖縄ファミリーアドベンチャー」\n"
        "2. 「ちゅら海で笑顔の春休み」\n"
        "3. 「家族の絆が深まる沖縄 3 泊 4 日」\n\n"
        "## ターゲット\n"
        "- 小学生の子ども連れファミリー（30〜40 代親）\n\n"
        "## プラン概要\n"
        "- 3 泊 4 日　那覇 → 美ら海水族館 → 古宇利島\n"
        "- 価格帯: 1 人あたり 89,800 円〜（税込）\n"
    )
    yield format_sse(
        SSEEventType.TEXT,
        {
            "content": revised_plan,
            "agent": "marketing-plan-agent",
        },
    )
    await asyncio.sleep(0.3)

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {
            "agent": "marketing-plan-agent",
            "status": "completed",
            "step": 2,
            "total_steps": 4,
        },
    )

    # 再度承認要求
    yield format_sse(
        SSEEventType.APPROVAL_REQUEST,
        {
            "prompt": "修正した企画書を確認してください。承認する場合は「承認」、さらに修正したい場合は修正内容を入力してください。",
            "conversation_id": conversation_id,
            "plan_markdown": revised_plan,
        },
    )


async def _run_single_agent(
    agent_name: str,
    agent_step: int,
    user_input: str,
    conversation_id: str,
    model_settings: dict | None = None,
    workflow_settings: WorkflowSettings | None = None,
    work_iq_access_token: str = "",
):
    """個別エージェントを実行して SSE イベントを生成する。"""
    outcome = await _execute_agent_with_runtime(
        agent_name=agent_name,
        agent_step=agent_step,
        user_input=user_input,
        conversation_id=conversation_id,
        model_settings=model_settings,
        workflow_settings=workflow_settings,
        work_iq_access_token=work_iq_access_token,
        include_done=True,
    )
    for event in outcome["events"]:
        yield event


async def _refine_events(
    refine_text: str,
    conversation_id: str,
    refine_context: RefineContext | None = None,
    owner_id: str | None = None,
    model_settings_override: dict | None = None,
    work_iq_session: WorkIQSessionMetadata | None = None,
    work_iq_access_token: str = "",
    work_iq_mcp_access_token: str = "",
    approval_token: str | None = None,
):
    """完了後のマルチターン修正リクエストを処理する SSE イベント"""
    pending_context = await _load_pending_approval_context(conversation_id, owner_id, approval_token)
    if pending_context is not None:
        effective_model_settings = model_settings_override or pending_context.get("model_settings")
        pending_work_iq_session = work_iq_session or pending_context.get("work_iq_session")
        if isinstance(pending_work_iq_session, dict):
            pending_context["work_iq_session"] = pending_work_iq_session
        blocked_events = _build_foundry_work_iq_blocked_events(
            pending_work_iq_session if isinstance(pending_work_iq_session, dict) else None,
            workflow_settings=pending_context.get("workflow_settings"),
            work_iq_access_token=work_iq_access_token,
        )
        if blocked_events:
            for event in blocked_events:
                yield event
            return
        outcome = await _execute_agent_with_runtime(
            agent_name="marketing-plan-agent",
            agent_step=2,
            user_input=_build_revision_prompt(pending_context, refine_text),
            conversation_id=conversation_id,
            model_settings=effective_model_settings,
            workflow_settings=pending_context.get("workflow_settings"),
            work_iq_session=pending_work_iq_session if isinstance(pending_work_iq_session, dict) else None,
            work_iq_access_token=work_iq_access_token,
        )
        for event in outcome["events"]:
            yield event
        if not outcome["success"]:
            return

        # 初回フローと同じ判定で Work IQ の実使用を再確認する (前 revision の completed /
        # connector_used を legacy 退避後の revision に持ち越さない)
        for event in _reconcile_foundry_work_iq_after_marketing_plan(
            pending_work_iq_session if isinstance(pending_work_iq_session, dict) else None,
            work_iq_runtime=_resolve_work_iq_runtime(pending_context.get("workflow_settings")),
            plan_outcome=outcome,
            conversation_id=conversation_id,
        ):
            yield event

        # 修正フローでも新しい approval_token を発行する (前 token を再利用すると
        # 漏洩時の影響範囲が広がるため per-revision で rotation)
        refreshed_approval_token = secrets.token_urlsafe(32)
        _store_pending_approval_context(
            conversation_id,
            {
                **pending_context,
                "plan_markdown": outcome["text"],
                "model_settings": effective_model_settings,
                "approval_scope": "user",
                "manager_callback_token": None,
                "approval_token": refreshed_approval_token,
            },
        )
        yield format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": "approval", "status": "running", "step": 3, "total_steps": _PIPELINE_TOTAL_STEPS},
        )
        yield format_sse(
            SSEEventType.APPROVAL_REQUEST,
            _build_approval_request_data(
                prompt="修正した企画書を確認してください。承認する場合は「承認」、さらに修正したい場合は修正内容を入力してください。",
                conversation_id=conversation_id,
                plan_markdown=outcome["text"],
                model_settings=effective_model_settings,
                workflow_settings=pending_context.get("workflow_settings"),
                approval_scope="user",
                approval_token=refreshed_approval_token,
            ),
        )
        return

    text_lower = refine_text.lower()
    # 評価フィードバックは承認フロー再入り (full pipeline)。それ以外 (post_completion 自由 refine /
    # legacy keyword match) は legacy keyword path で動作させ、現状の挙動を維持する。
    # Observability fix 2026-05-05: completed 状態の RefineChat が refineContext なしで送信
    # していた場合に、duplicate refine round が再発した際の root cause 切り分けが困難だった
    # ため、frontend が source を付けない caller を warn log で検知できるようにする
    # (frontend regression / 3rd party caller の検出器)。挙動は変更しない。
    is_eval_feedback = (
        (refine_context is not None and refine_context.source == "evaluation")
        or "品質評価" in refine_text
        or "評価結果" in refine_text
        or "evaluation" in text_lower
    )
    if refine_context is None or refine_context.source is None:
        # 完了後の自由テキスト refine は frontend が必ず source を付けるべき。
        # 観測された場合は古い frontend / 直接 API 呼出が疑われるので App Insights で
        # 検知できるよう warn log を残す (root cause: frontend regression or 3rd party caller)。
        logger.warning(
            "refine without explicit refineContext: conversation_id=%s text_first_60=%r "
            "is_eval_feedback=%s",
            conversation_id,
            refine_text[:60],
            is_eval_feedback,
        )
    if is_eval_feedback:
        # 評価フィードバック → 企画書を再生成して承認フローに再突入
        conversation = await get_conversation(conversation_id, owner_id=owner_id)
        user_messages = _extract_user_message_history(conversation)
        user_input = user_messages[0] if user_messages else ""
        rejection_history = user_messages[1:] if len(user_messages) > 1 else []
        target_artifact_version = refine_context.artifact_version if refine_context is not None else None
        original_plan = _extract_agent_text_for_version(
            conversation,
            {"marketing-plan-agent", "plan-revision-agent"},
            target_artifact_version,
        ) or _extract_latest_agent_text(conversation, {"marketing-plan-agent", "plan-revision-agent"})
        analysis_markdown = _extract_agent_text_for_version(
            conversation,
            {"data-search-agent"},
            target_artifact_version,
        ) or _extract_latest_agent_text(conversation, {"data-search-agent"})
        regulation_summary = _extract_agent_text_for_version(
            conversation,
            {"regulation-check-agent"},
            target_artifact_version,
        ) or _extract_latest_agent_text(conversation, {"regulation-check-agent"})
        saved_work_iq_session = _get_work_iq_session_from_conversation(conversation)
        effective_work_iq_session = work_iq_session or saved_work_iq_session
        latest_evaluation_result = _extract_latest_evaluation_result(
            conversation,
            refine_context.artifact_version if refine_context is not None else None,
        )
        model_settings: dict | None = model_settings_override
        workflow_settings: WorkflowSettings | None = None
        if conversation:
            if not user_input:
                user_input = conversation.get("input", "")
            for msg in conversation.get("messages", []):
                data = msg.get("data", {})
                if model_settings is None and msg.get("event") == SSEEventType.APPROVAL_REQUEST.value and isinstance(
                    data.get("model_settings"), dict
                ):
                    model_settings = data["model_settings"]
                if msg.get("event") == SSEEventType.APPROVAL_REQUEST.value and isinstance(
                    data.get("workflow_settings"), dict
                ):
                    workflow_settings = _parse_saved_workflow_settings(data["workflow_settings"])
        refine_workflow_settings = _build_evaluation_refine_workflow_settings(workflow_settings)

        improvement_instructions = refine_text
        mcp_configured = is_improvement_mcp_configured()
        improvement_brief = await generate_improvement_brief(
            plan_markdown=original_plan,
            evaluation_result=latest_evaluation_result,
            regulation_summary=regulation_summary,
            rejection_history=rejection_history,
            user_feedback=refine_text,
        )
        if improvement_brief is not None:
            improvement_instructions = _format_improvement_brief_for_prompt(improvement_brief, refine_text)
            yield format_sse(
                SSEEventType.TOOL_EVENT,
                _build_agent_tool_event(
                    "generate_improvement_brief",
                    "completed",
                    agent_name="improvement-mcp",
                    step=2,
                    source="mcp",
                    provider="mcp",
                ),
            )
        elif mcp_configured:
            yield format_sse(
                SSEEventType.TOOL_EVENT,
                _build_agent_tool_event(
                    "generate_improvement_brief",
                    "failed",
                    agent_name="improvement-mcp",
                    step=2,
                    source="mcp",
                    provider="mcp",
                    fallback="legacy_prompt",
                ),
            )

        revision_sections = [
            "以下の旅行企画書を、品質評価のフィードバックに基づいて改善してください。\n\n",
            f"## 元の依頼\n{user_input}\n\n",
            f"## 現在の企画書\n{original_plan}\n\n",
        ]
        work_iq_brief = _format_work_iq_brief_for_prompt(effective_work_iq_session)
        if work_iq_brief:
            revision_sections.append(f"{work_iq_brief}\n\n")
        if isinstance(effective_work_iq_session, dict) and effective_work_iq_session.get("enabled"):
            revision_sections.append(
                "## Work IQ 再実行方針\n"
                "初回企画書には Work IQ の職場コンテキストが反映済みです。"
                "この評価改善では Work IQ tool を再実行せず、現在の企画書と評価結果を根拠に改善してください。\n\n"
            )
        revision_sections.append(f"## 改善指示\n{improvement_instructions}")
        revision_prompt = "".join(revision_sections)

        blocked_events = _build_foundry_work_iq_blocked_events(
            effective_work_iq_session,
            workflow_settings=refine_workflow_settings,
            work_iq_access_token=work_iq_access_token,
        )
        if blocked_events:
            for event in blocked_events:
                yield event
            return

        outcome = await _execute_agent_with_runtime(
            agent_name="marketing-plan-agent",
            agent_step=2,
            user_input=revision_prompt,
            conversation_id=conversation_id,
            model_settings=model_settings,
            workflow_settings=refine_workflow_settings,
            work_iq_session=None,
            work_iq_access_token="",
        )
        for event in outcome["events"]:
            yield event
        if not outcome["success"]:
            return

        # 承認コンテキストを構築して承認フローに再突入。
        # 評価フィードバック経路でも token rotation する (per-revision rotation:
        # ラウンド N 用の旧 token が漏洩しても次ラウンドの approve には使えない)。
        # Bug B fix 2026-05-02: previously this path forgot to mint/store/emit
        # an approval_token, so frontend got `approval_token: undefined` and
        # subsequent /approve POST landed with empty token → anonymous lookup
        # rejected by hmac.compare_digest → APPROVAL_CONTEXT_NOT_FOUND.
        refreshed_approval_token = secrets.token_urlsafe(32)
        _store_pending_approval_context(
            conversation_id,
            {
                "user_input": user_input,
                "analysis_markdown": analysis_markdown,
                "plan_markdown": outcome["text"],
                "model_settings": model_settings,
                "workflow_settings": refine_workflow_settings,
                "approval_scope": "user",
                "manager_callback_token": None,
                "owner_id": owner_id or _get_conversation_owner_id(conversation),
                "conversation_settings": _get_conversation_settings(conversation),
                "work_iq_session": effective_work_iq_session,
                "approval_token": refreshed_approval_token,
            },
        )
        yield format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": "approval", "status": "running", "step": 3, "total_steps": _PIPELINE_TOTAL_STEPS},
        )
        yield format_sse(
            SSEEventType.APPROVAL_REQUEST,
            _build_approval_request_data(
                prompt="改善した企画書を確認してください。承認する場合は「承認」、さらに修正したい場合は修正内容を入力してください。",
                conversation_id=conversation_id,
                plan_markdown=outcome["text"],
                model_settings=model_settings,
                workflow_settings=refine_workflow_settings,
                approval_scope="user",
                approval_token=refreshed_approval_token,
            ),
        )
        return

    if any(k in text_lower for k in ["画像", "バナー", "イメージ", "色", "明るく"]):
        target_agent = "brochure-gen-agent"
        step = 5
    elif any(k in text_lower for k in ["規制", "法令", "チェック", "表現"]):
        target_agent = "regulation-check-agent"
        step = 4
    else:
        target_agent = "marketing-plan-agent"
        step = 2

    settings = get_settings()

    if settings["project_endpoint"]:
        async for event in _run_single_agent(
            target_agent,
            step,
            refine_text,
            conversation_id,
            workflow_settings=_build_effective_workflow_settings(None, work_iq_enabled=False),
            work_iq_access_token=work_iq_access_token,
        ):
            yield event
    else:
        async for event in _mock_revision_events(refine_text, conversation_id):
            yield event


def _get_reference_brochure_path() -> str | None:
    """最新 data/*.pdf の暗黙参照は使わず、source ingestion のレビュー済み要約を使う。"""
    return None


def _extract_plan_summary(plan_text: str) -> str:
    """企画書から100〜200文字のサマリを抽出する。"""
    lines = plan_text.strip().split("\n")
    summary_parts = []
    ignored_headings = {
        "タイトル",
        "キャッチコピー",
        "ターゲットペルソナ",
        "プラン概要",
        "差別化ポイント",
        "改善ポイント",
        "販促チャネル",
        "KPI",
    }
    for line in lines[:30]:
        line = line.strip().lstrip("#").strip()
        if not line or line.startswith("|") or line.startswith("-") or line.startswith("[参考パンフレット:"):
            continue
        if line.rstrip(":：") in ignored_headings:
            continue
        normalized = line.replace("**", "").replace("`", "").strip()
        if normalized:
            summary_parts.append(normalized.rstrip("。"))
        if len("。".join(summary_parts)) > 240:
            break
    if not summary_parts:
        return plan_text[:240]
    return "。".join(summary_parts)[:240]


async def _post_approval_events(
    user_response: str,
    conversation_id: str,
    base_url: str | None = None,
    approval_context: PendingApprovalContext | None = None,
    owner_id: str | None = None,
    approval_token: str | None = None,
    register_background_job: Callable[[PostCompletionUpdateContext], None] | None = None,
):
    """承認後に Agent3 → Agent4 を実行する SSE イベント"""
    settings = get_settings()

    if not settings["project_endpoint"]:
        async for event in _mock_post_approval_events(conversation_id):
            yield event
        return

    context = approval_context or await _load_pending_approval_context(
        conversation_id, owner_id, approval_token
    )
    if context is None:
        yield format_sse(
            SSEEventType.ERROR,
            {
                "message": "承認対象の企画書が見つかりません。最初から再実行してください。",
                "code": "APPROVAL_CONTEXT_NOT_FOUND",
            },
        )
        return

    approval_start = time.monotonic()
    workflow_settings = context.get("workflow_settings")
    approval_scope = context.get("approval_scope", "user")
    manager_callback_token = context.get("manager_callback_token")
    context_owner_id, allow_cross_owner = _resolve_context_owner_lookup(context, owner_id)
    version_source_conversation = await get_conversation(
        conversation_id,
        owner_id=context_owner_id or None,
        allow_cross_owner=allow_cross_owner,
    )
    current_artifact_version = _count_completed_artifact_versions(
        version_source_conversation.get("messages", []) if version_source_conversation else []
    ) + 1
    regulation_text = ""
    revised_plan_markdown = context["plan_markdown"]
    hero_image_task = None
    destination_text = None
    video_outcome_task = None
    initial_agent_metrics = context.get("agent_metrics") if isinstance(context.get("agent_metrics"), dict) else {}
    total_agent_metrics = _merge_agent_metric_snapshots(initial_agent_metrics)
    total_tool_calls = int(context.get("initial_tool_calls", 0) or 0)
    total_tokens_sum = sum(metric.get("total_tokens", 0) for metric in total_agent_metrics.values())
    total_prompt_tokens = sum(metric.get("prompt_tokens", 0) for metric in total_agent_metrics.values())
    total_completion_tokens = sum(metric.get("completion_tokens", 0) for metric in total_agent_metrics.values())

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {"agent": "approval", "status": "completed", "step": 3, "total_steps": _PIPELINE_TOTAL_STEPS},
    )

    if approval_scope != "manager":
        yield format_sse(
            SSEEventType.AGENT_PROGRESS,
            {"agent": "regulation-check-agent", "status": "running", "step": 4, "total_steps": _PIPELINE_TOTAL_STEPS},
        )

        regulation_input = context["plan_markdown"]
        dest_match = re.search(r"(?:旅行先|目的地|プラン名)[：:]\s*(.+?)[\n。]", regulation_input)
        if dest_match:
            destination_text = dest_match.group(1).strip()
        else:
            for place in ["北海道", "沖縄", "京都", "東京", "九州", "東北", "四国", "北陸"]:
                if place in regulation_input:
                    destination_text = place
                    break

        if destination_text and settings["project_endpoint"]:
            from src.agents.brochure_gen import set_current_conversation_id, set_current_image_settings

            set_current_conversation_id(conversation_id)
            ctx_model_settings = context.get("model_settings")
            if ctx_model_settings and ctx_model_settings.get("image_settings"):
                set_current_image_settings(ctx_model_settings["image_settings"])

            async def _pregenerate_brochure_images():
                """ヒーロー画像 + 3 バナー (instagram / x / facebook) を並列で先行生成する。

                Agent4 brochure-gen-agent は通常 sequential に generate_hero_image →
                generate_banner_image (instagram) → (x) → (facebook) の 4 回 tool 呼出
                をするため 100s+ かかる。Agent3 (regulation_check) と並列で 4 画像を
                同時生成し、Agent4 のツール呼出を cache hit に倒すことで E2E latency を
                30-50s 短縮する (next-parallel-image-gen)。

                次に Agent4 LLM が tool 呼出するときは brochure_gen.py のキャッシュ
                チェックで即座にキャッシュ画像が返る。
                """
                from src.agents.brochure_gen import generate_banner_image, generate_hero_image

                hero_prompt = f"Beautiful travel destination scenery of {destination_text}"
                # 4 つの coroutine を asyncio.gather で並列実行 (return_exceptions で
                # 1 つ失敗しても他の 3 つは継続させる)
                results = await asyncio.gather(
                    generate_hero_image(
                        prompt=hero_prompt,
                        destination=destination_text,
                        style="photorealistic",
                    ),
                    generate_banner_image(
                        prompt=f"Travel promotional creative of {destination_text}",
                        platform="instagram",
                    ),
                    generate_banner_image(
                        prompt=f"Travel promotional creative of {destination_text}",
                        platform="x",
                    ),
                    generate_banner_image(
                        prompt=f"Travel promotional creative of {destination_text}",
                        platform="facebook",
                    ),
                    return_exceptions=True,
                )
                ok = sum(1 for r in results if not isinstance(r, BaseException))
                fail = len(results) - ok
                logger.info(
                    "ブローシャ画像 prewarm 完了: %d 成功 / %d 失敗 (destination=%s)",
                    ok, fail, destination_text,
                )

            hero_image_task = asyncio.create_task(_pregenerate_brochure_images())

        regulation_outcome = await _execute_agent_with_runtime(
            agent_name="regulation-check-agent",
            agent_step=4,
            user_input=regulation_input,
            conversation_id=conversation_id,
            model_settings=context.get("model_settings"),
            workflow_settings=workflow_settings,
        )
        for event in regulation_outcome["events"]:
            yield event
        if not regulation_outcome["success"]:
            # Cancel background image prewarm to avoid _pending_images leak
            # (rubber-duck audit 2026-05-02)
            if hero_image_task is not None and not hero_image_task.done():
                hero_image_task.cancel()
            return
        total_tool_calls += regulation_outcome["tool_calls"]
        total_tokens_sum += regulation_outcome.get("total_tokens", 0)
        total_prompt_tokens += regulation_outcome.get("prompt_tokens", 0)
        total_completion_tokens += regulation_outcome.get("completion_tokens", 0)
        total_agent_metrics = _merge_agent_metric_snapshots(
            total_agent_metrics,
            {"regulation-check-agent": _build_agent_metric_snapshot(regulation_outcome)},
        )
        regulation_text = regulation_outcome["text"]

        revision_input = f"## 元の企画書\n\n{context['plan_markdown']}\n\n## 規制チェック結果\n\n{regulation_text}"
        revision_outcome = await _execute_agent_with_runtime(
            agent_name="plan-revision-agent",
            agent_step=4,
            user_input=revision_input,
            conversation_id=conversation_id,
            model_settings=context.get("model_settings"),
            workflow_settings=workflow_settings,
        )
        for event in revision_outcome["events"]:
            yield event
        if not revision_outcome["success"]:
            # Cancel background image prewarm to avoid _pending_images leak
            # (rubber-duck audit 2026-05-02)
            if hero_image_task is not None and not hero_image_task.done():
                hero_image_task.cancel()
            return
        total_tool_calls += revision_outcome["tool_calls"]
        total_tokens_sum += revision_outcome.get("total_tokens", 0)
        total_prompt_tokens += revision_outcome.get("prompt_tokens", 0)
        total_completion_tokens += revision_outcome.get("completion_tokens", 0)
        total_agent_metrics = _merge_agent_metric_snapshots(
            total_agent_metrics,
            {"plan-revision-agent": _build_agent_metric_snapshot(revision_outcome)},
        )
        revised_plan_markdown = revision_outcome["text"] or context["plan_markdown"]

        if workflow_settings and workflow_settings.get("manager_approval_enabled"):
            manager_callback_token = manager_callback_token or _create_manager_callback_token()
            if not base_url:
                # Cancel background image prewarm to avoid _pending_images leak
                if hero_image_task is not None and not hero_image_task.done():
                    hero_image_task.cancel()
                yield format_sse(
                    SSEEventType.ERROR,
                    {
                        "message": "上司承認ページの URL を生成できませんでした。アプリの公開 URL を確認してください。",
                        "code": "MANAGER_APPROVAL_URL_BUILD_FAILED",
                    },
                )
                return

            manager_callback_url = _build_manager_callback_url(base_url, conversation_id)
            manager_approval_url = _build_manager_approval_url(base_url, conversation_id, manager_callback_token)
            manager_delivery_mode = "manual"
            manager_prompt = "修正版企画書の上司承認リンクを発行しました。リンクを上司へ共有してください。"

            if settings["manager_approval_trigger_url"]:
                try:
                    await _submit_manager_approval_request(
                        conversation_id=conversation_id,
                        plan_markdown=revised_plan_markdown,
                        workflow_settings=workflow_settings,
                        manager_callback_url=manager_callback_url,
                        manager_callback_token=manager_callback_token,
                        manager_approval_url=manager_approval_url,
                    )
                    manager_delivery_mode = "workflow"
                    manager_prompt = "修正版企画書を上司へ通知しました。承認ページまたは通知内リンクから承認できます。"
                except (ValueError, OSError) as exc:
                    logger.warning(
                        "上司承認 notification workflow の送信に失敗。共有リンクへフォールバックします: %s", exc
                    )
                    manager_prompt = "通知 workflow の送信に失敗しました。承認ページのリンクを上司へ共有してください。"

            previous_versions = _extract_committed_plan_versions(
                await get_conversation(
                    conversation_id,
                    owner_id=context_owner_id or None,
                    allow_cross_owner=allow_cross_owner,
                )
            )

            _store_pending_approval_context(
                conversation_id,
                {
                    **context,
                    "plan_markdown": revised_plan_markdown,
                    "approval_scope": "manager",
                    "manager_callback_token": manager_callback_token,
                    "previous_versions": previous_versions,
                    "owner_id": context_owner_id,
                    "agent_metrics": total_agent_metrics,
                    "initial_tool_calls": total_tool_calls,
                },
            )
            yield format_sse(
                SSEEventType.APPROVAL_REQUEST,
                _build_approval_request_data(
                    prompt=manager_prompt,
                    conversation_id=conversation_id,
                    plan_markdown=revised_plan_markdown,
                    model_settings=context.get("model_settings"),
                    workflow_settings=workflow_settings,
                    approval_scope="manager",
                    manager_approval_url=manager_approval_url,
                    manager_delivery_mode=manager_delivery_mode,
                ),
            )
            # Cancel background image prewarm — manager-approval flow defers
            # brochure generation until manager approves (rubber-duck audit 2026-05-02)
            if hero_image_task is not None and not hero_image_task.done():
                hero_image_task.cancel()
            return

    if destination_text is None:
        dest_match = re.search(r"(?:旅行先|目的地|プラン名)[：:]\s*(.+?)[\n。]", revised_plan_markdown)
        if dest_match:
            destination_text = dest_match.group(1).strip()
        else:
            for place in ["北海道", "沖縄", "京都", "東京", "九州", "東北", "四国", "北陸"]:
                if place in revised_plan_markdown:
                    destination_text = place
                    break

    video_summary = _extract_plan_summary(revised_plan_markdown)
    if video_summary:
            video_outcome_task = asyncio.create_task(
                _execute_agent_with_runtime(
                    agent_name="video-gen-agent",
                    agent_step=5,
                    user_input=video_summary,
                    conversation_id=conversation_id,
                    model_settings=context.get("model_settings"),
                workflow_settings=workflow_settings,
            )
        )

    # 規制チェック+修正完了 → 販促物生成フェーズへ即座に遷移（UI の待ち時間解消）
    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {"agent": "brochure-gen-agent", "status": "running", "step": 5, "total_steps": _PIPELINE_TOTAL_STEPS},
    )

    # Agent4 への入力は修正版企画書
    brochure_input = revised_plan_markdown

    # 旅行先を入力に明示（画像生成の精度向上）— 先行生成で抽出済みの destination_text を再利用
    if destination_text:
        brochure_input = f"[旅行先: {destination_text}]\n\n{brochure_input}"

    # 既存パンフレット参照（Content Understanding）
    reference_pdf = _get_reference_brochure_path()
    if reference_pdf:
        brochure_input = f"[参考パンフレット: {reference_pdf}]\n\n{brochure_input}"

    # 先行生成タスクの完了を待機（Agent4 開始前に画像が side-channel に入っている必要がある）
    if hero_image_task:
        await hero_image_task

    brochure_outcome = await _execute_agent_with_runtime(
        agent_name="brochure-gen-agent",
        agent_step=5,
        user_input=brochure_input,
        conversation_id=conversation_id,
        model_settings=context.get("model_settings"),
        workflow_settings=workflow_settings,
    )
    for event in brochure_outcome["events"]:
        yield event
    if not brochure_outcome["success"]:
        if video_outcome_task is not None:
            video_outcome_task.cancel()
        return
    total_tool_calls += brochure_outcome["tool_calls"]
    total_tokens_sum += brochure_outcome.get("total_tokens", 0)
    total_prompt_tokens += brochure_outcome.get("prompt_tokens", 0)
    total_completion_tokens += brochure_outcome.get("completion_tokens", 0)
    total_agent_metrics = _merge_agent_metric_snapshots(
        total_agent_metrics,
        {"brochure-gen-agent": _build_agent_metric_snapshot(brochure_outcome)},
    )

    if video_outcome_task is not None:
        video_outcome = await _await_video_submission_outcome(video_outcome_task)
        for event in video_outcome["events"]:
            yield event
        total_tool_calls += video_outcome["tool_calls"]
        total_tokens_sum += video_outcome.get("total_tokens", 0)
        total_prompt_tokens += video_outcome.get("prompt_tokens", 0)
        total_completion_tokens += video_outcome.get("completion_tokens", 0)
        total_agent_metrics = _merge_agent_metric_snapshots(
            total_agent_metrics,
            {"video-gen-agent": _build_agent_metric_snapshot(video_outcome)},
        )

    from src.agents.video_gen import pop_pending_video_job

    video_job = pop_pending_video_job(conversation_id)
    video_job_id = _sanitize_optional_text(video_job.get("job_id")) if isinstance(video_job, dict) else ""

    if video_job_id:
        yield format_sse(
            SSEEventType.TEXT,
            {
                "content": _VIDEO_BACKGROUND_PENDING_MESSAGE,
                "agent": "video-gen-agent",
                "content_type": "text",
                "version": current_artifact_version,
            },
        )

    review_input = "\n\n".join(
        part
        for part in [
            context["analysis_markdown"],
            revised_plan_markdown,
            regulation_text,
            brochure_outcome["text"],
        ]
        if part
    )
    brochure_html = _extract_brochure_html(brochure_outcome["text"]) or ""
    background_updates_pending = bool(video_job_id or review_input.strip() or settings.get("logic_app_callback_url", ""))

    if background_updates_pending and register_background_job is None:
        if video_job_id:
            from src.agents.video_gen import poll_video_job

            video_events = _build_video_poll_completion_events(
                await poll_video_job(video_job_id, max_wait=_VIDEO_POLL_MAX_WAIT_SECONDS),
                artifact_version=current_artifact_version,
            )
            for event_dict in video_events:
                yield format_sse(event_dict["event"], event_dict["data"])

        for event in await _maybe_run_quality_review(review_input):
            yield event

        await _trigger_logic_app(
            conversation_id=conversation_id,
            plan_markdown=revised_plan_markdown,
            brochure_html=brochure_html,
        )
        background_updates_pending = False
    elif background_updates_pending and register_background_job is not None:
        register_background_job(
            {
                "conversation_id": conversation_id,
                "review_input": review_input,
                "revised_plan_markdown": revised_plan_markdown,
                "brochure_html": brochure_html,
                "video_job_id": video_job_id or None,
                "owner_id": context_owner_id,
                "artifact_version": current_artifact_version,
            }
        )

    _pop_pending_approval_context(conversation_id, context_owner_id)

    yield format_sse(
        SSEEventType.DONE,
        {
            "conversation_id": conversation_id,
            "background_updates_pending": background_updates_pending,
            "metrics": _build_done_metrics(
                latency_seconds=round(time.monotonic() - approval_start, 1),
                tool_calls=total_tool_calls,
                total_tokens=total_tokens_sum,
                prompt_tokens=total_prompt_tokens,
                completion_tokens=total_completion_tokens,
                agent_metrics=total_agent_metrics,
            ),
        },
    )


async def _append_post_completion_updates(
    conversation_id: str,
    update_context: PostCompletionUpdateContext,
) -> None:
    """完了後の動画・品質レビュー・通知をバックグラウンドで追記する。

    Bug 4 fix: prefer ``base_messages_snapshot`` / ``base_user_input`` injected
    by the caller over re-reading Cosmos. The snapshot is always the freshest
    truth (it's what the caller just persisted). Re-reading Cosmos here would
    racey: if the approval-time save silently fell back to in-memory while
    Cosmos itself was stale, the read here returns the stale doc and the next
    ``save_conversation`` overwrites the post-approval phases with only the
    video / quality-review events. Falling back to Cosmos read is preserved
    only for non-approval call paths (legacy / safety net).
    """
    owner_id, allow_cross_owner = _resolve_context_owner_lookup(update_context)
    snapshot_messages = update_context.get("base_messages_snapshot")
    snapshot_user_input = update_context.get("base_user_input")
    snapshot_user_messages = update_context.get("base_user_messages")
    artifact_version_hint = _coerce_artifact_version(update_context.get("artifact_version"))
    video_job_id_hint = _sanitize_optional_text(update_context.get("video_job_id"))
    review_input_hint = _sanitize_optional_text(update_context.get("review_input"))
    logger.info(
        "post_completion_updates start: conversation_id=%s artifact_version=%s "
        "has_video_job=%s has_review_input=%s has_snapshot=%s owner_kind=%s",
        conversation_id,
        artifact_version_hint,
        bool(video_job_id_hint),
        bool(review_input_hint),
        snapshot_messages is not None,
        "anon" if owner_id and owner_id.startswith("anon-") else ("auth" if owner_id else "none"),
    )
    existing_conversation: dict | None = None
    base_messages: list[dict] = []
    base_user_input = ""
    base_user_messages: list[str] = []
    if snapshot_messages is not None:
        base_messages = list(snapshot_messages)
        base_user_input = snapshot_user_input or ""
        if snapshot_user_messages is not None:
            base_user_messages = list(snapshot_user_messages)
    else:
        existing_conversation = await get_conversation(
            conversation_id,
            owner_id=owner_id or None,
            allow_cross_owner=allow_cross_owner,
        )
        if not existing_conversation:
            logger.warning("background update 対象の会話が見つかりません: %s", conversation_id)
            return
        base_messages = list(existing_conversation.get("messages", []))
        base_user_input = existing_conversation.get("input", "")

    appended_events: list[dict] = []
    artifact_version = _coerce_artifact_version(update_context.get("artifact_version"))
    if artifact_version is None:
        artifact_version = _count_completed_artifact_versions(base_messages) or None

    video_job_id = _sanitize_optional_text(update_context.get("video_job_id"))
    if video_job_id:
        from src.agents.video_gen import poll_video_job

        appended_events.extend(
            _build_video_poll_completion_events(
                await poll_video_job(video_job_id, max_wait=_VIDEO_POLL_MAX_WAIT_SECONDS),
                background_update=True,
                artifact_version=artifact_version,
            )
        )

    review_input = _sanitize_optional_text(update_context.get("review_input"))
    if review_input:
        for event in await _maybe_run_quality_review(review_input):
            event_dict = _sse_to_event_dict(event, background_update=True, artifact_version=artifact_version)
            if event_dict is not None:
                appended_events.append(event_dict)

    await _trigger_logic_app(
        conversation_id=conversation_id,
        plan_markdown=update_context["revised_plan_markdown"],
        brochure_html=update_context["brochure_html"],
    )

    final_messages = [*base_messages, *appended_events]
    conversation_status = _conversation_status_from_events(final_messages)
    logger.info(
        "post_completion_updates appended: conversation_id=%s appended=%d "
        "base=%d total=%d derived_status=%s video_job=%s review_input=%s",
        conversation_id,
        len(appended_events),
        len(base_messages),
        len(final_messages),
        conversation_status,
        bool(video_job_id),
        bool(review_input),
    )

    # Resolve owner_id with sensible fallback if the snapshot path didn't
    # include the existing conversation doc.
    effective_owner_id = owner_id
    if not effective_owner_id and existing_conversation is not None:
        effective_owner_id = _get_conversation_owner_id(existing_conversation)

    metadata_for_save = replace_conversation_metadata(
        _build_conversation_metadata_for_save(
            conversation_id,
            existing_conversation,
            conversation_status,
            background_updates_pending=False,
            user_messages=base_user_messages or None,
            owner_id=effective_owner_id,
        )
    )
    # Use save_conversation directly with the merged snapshot+appended set.
    # This bypasses append_conversation_events' Cosmos re-read which is the
    # source of the Bug 4 stale-base race.
    await save_conversation(
        conversation_id=conversation_id,
        user_input=base_user_input,
        events=final_messages,
        metrics=metadata_for_save,
        status=conversation_status,
        owner_id=effective_owner_id,
    )
    logger.info(
        "post_completion_updates saved: conversation_id=%s status=%s "
        "appended_events=%d total_messages=%d",
        conversation_id,
        conversation_status,
        len(appended_events),
        len(final_messages),
    )


async def _append_post_completion_updates_safe(
    conversation_id: str,
    update_context: PostCompletionUpdateContext,
) -> None:
    """完了後の background update を安全に実行し、必ず pending 状態を解除する。"""
    try:
        await _append_post_completion_updates(conversation_id, update_context)
    except Exception:
        logger.exception("完了後の background update に失敗: conversation_id=%s", conversation_id)
        owner_id, allow_cross_owner = _resolve_context_owner_lookup(update_context)
        existing_conversation = await get_conversation(
            conversation_id,
            owner_id=owner_id or None,
            allow_cross_owner=allow_cross_owner,
        )
        if not existing_conversation:
            return

        await append_conversation_events(
            conversation_id=conversation_id,
            user_input=existing_conversation.get("input", ""),
            new_events=[],
            metrics=replace_conversation_metadata(
                _build_conversation_metadata_for_save(
                    conversation_id,
                    existing_conversation,
                    str(existing_conversation.get("status", "completed")),
                    background_updates_pending=False,
                    owner_id=owner_id,
                )
            ),
            status=str(existing_conversation.get("status", "completed")),
            owner_id=owner_id or _get_conversation_owner_id(existing_conversation),
        )


async def _trigger_logic_app(conversation_id: str, plan_markdown: str, brochure_html: str) -> None:
    """Logic Apps の HTTP トリガーを呼び出して承認後アクションを実行する。

    Teams チャネルへの通知と SharePoint への成果物保存を Logic Apps 側で処理する。
    """
    settings = get_settings()
    callback_url = settings["logic_app_callback_url"]
    if not callback_url:
        logger.info("LOGIC_APP_CALLBACK_URL 未設定。承認後アクションをスキップ")
        return

    payload = json.dumps(
        {
            "request_type": "post_approval_actions",
            "plan_title": _extract_plan_title(plan_markdown),
            "plan_markdown": plan_markdown,
            "brochure_html": brochure_html,
            "conversation_id": conversation_id,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    try:
        req = urllib.request.Request(
            callback_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        await asyncio.to_thread(urllib.request.urlopen, req, timeout=10)
        logger.info("Logic Apps コールバック送信完了: conversation_id=%s", conversation_id)
    except (ValueError, OSError) as exc:
        logger.warning("Logic Apps コールバック送信に失敗（非致命的）: %s", exc)
    except (RuntimeError, urllib.error.URLError):
        logger.warning("Logic Apps コールバック送信に失敗（非致命的）", exc_info=True)


async def _submit_manager_approval_request(
    conversation_id: str,
    plan_markdown: str,
    workflow_settings: WorkflowSettings,
    manager_callback_url: str | None = None,
    manager_callback_token: str = "",
    manager_approval_url: str = "",
) -> None:
    """上司承認 workflow に上司承認依頼を送信する。"""
    settings = get_settings()
    callback_url = settings["manager_approval_trigger_url"]
    if not callback_url:
        raise ValueError("MANAGER_APPROVAL_TRIGGER_URL が未設定です")

    manager_email = workflow_settings.get("manager_email", "")
    if not manager_email:
        raise ValueError("上司メールアドレスが未設定です")
    if not manager_callback_token:
        raise ValueError("callback token が未設定です")

    payload = json.dumps(
        {
            "request_type": "manager_approval",
            "plan_title": _extract_plan_title(plan_markdown),
            "plan_markdown": plan_markdown,
            "conversation_id": conversation_id,
            "manager_email": manager_email,
            "manager_callback_url": manager_callback_url or "",
            "manager_callback_token": manager_callback_token,
            "manager_approval_url": manager_approval_url,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    req = urllib.request.Request(
        callback_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    await asyncio.to_thread(urllib.request.urlopen, req, timeout=15)
    logger.info("上司承認依頼を送信: conversation_id=%s manager=%s", conversation_id, manager_email)


async def _continue_after_manager_approval(conversation_id: str) -> None:
    """上司承認後にバックグラウンドで成果物生成を再開する。"""
    await _continue_after_manager_approval_safe(conversation_id)


async def _continue_after_manager_approval_safe(
    conversation_id: str,
    approval_context: PendingApprovalContext | None = None,
) -> None:
    """上司承認後の継続処理を例外ログ付きで実行する。"""
    try:
        await _run_manager_approval_continuation(conversation_id, approval_context)
    except Exception:
        logger.exception("上司承認後の継続処理に失敗: conversation_id=%s", conversation_id)
        owner_id, allow_cross_owner = _resolve_context_owner_lookup(approval_context)
        existing_conversation = await get_conversation(
            conversation_id,
            owner_id=owner_id or None,
            allow_cross_owner=allow_cross_owner,
        )
        if not existing_conversation:
            return

        error_events: list[dict] = []
        _record_sse_event(
            error_events,
            format_sse(
                SSEEventType.ERROR,
                {
                    "message": "上司承認後の継続処理に失敗しました。会話を再読み込みして再度お試しください。",
                    "code": "MANAGER_APPROVAL_CONTINUATION_FAILED",
                },
            ),
            time.monotonic(),
        )
        conversation_status = _conversation_status_from_events(
            [*existing_conversation.get("messages", []), *error_events]
        )
        await append_conversation_events(
            conversation_id=conversation_id,
            user_input=existing_conversation.get("input", ""),
            new_events=error_events,
            metrics=replace_conversation_metadata(
                _build_conversation_metadata_for_save(
                    conversation_id,
                    existing_conversation,
                    conversation_status,
                    owner_id=owner_id,
                )
            ),
            status=conversation_status,
            owner_id=owner_id or _get_conversation_owner_id(existing_conversation),
        )


async def _run_manager_approval_continuation(
    conversation_id: str,
    approval_context: PendingApprovalContext | None = None,
) -> None:
    """上司承認後にバックグラウンドで成果物生成を再開する。"""
    owner_id, allow_cross_owner = _resolve_context_owner_lookup(approval_context)
    existing_conversation = await get_conversation(
        conversation_id,
        owner_id=owner_id or None,
        allow_cross_owner=allow_cross_owner,
    )
    if not existing_conversation:
        logger.warning("上司承認後の会話が見つかりません: %s", conversation_id)
        return

    collected_events: list[dict] = []
    start = time.monotonic()
    background_update_jobs: list[PostCompletionUpdateContext] = []
    resolved_owner_id = owner_id or _get_conversation_owner_id(existing_conversation)

    def _register_background_job(update_context: PostCompletionUpdateContext) -> None:
        background_update_jobs.append(update_context)

    async for event in _post_approval_events(
        "承認",
        conversation_id,
        approval_context=approval_context,
        owner_id=resolved_owner_id,
        register_background_job=_register_background_job,
    ):
        _record_sse_event(collected_events, event, start)
        latest_event = collected_events[-1:] if collected_events else []
        if not latest_event:
            continue
        conversation_status = _manager_continuation_status_from_events(
            [*existing_conversation.get("messages", []), *collected_events]
        )
        background_updates_pending = bool(background_update_jobs) if conversation_status != "running" else None
        await append_conversation_events(
            conversation_id=conversation_id,
            user_input=existing_conversation.get("input", ""),
            new_events=latest_event,
            metrics=replace_conversation_metadata(
                _build_conversation_metadata_for_save(
                    conversation_id,
                    existing_conversation,
                    conversation_status,
                    background_updates_pending=background_updates_pending,
                    owner_id=resolved_owner_id,
                )
            ),
            status=conversation_status,
            owner_id=resolved_owner_id,
        )

    if not collected_events:
        conversation_status = _conversation_status_from_events(existing_conversation.get("messages", []))
        await append_conversation_events(
            conversation_id=conversation_id,
            user_input=existing_conversation.get("input", ""),
            new_events=[],
            metrics=replace_conversation_metadata(
                _build_conversation_metadata_for_save(
                    conversation_id,
                    existing_conversation,
                    conversation_status,
                    background_updates_pending=False,
                    owner_id=resolved_owner_id,
                )
            ),
            status=conversation_status,
            owner_id=resolved_owner_id,
        )
    else:
        _schedule_pipeline_monitoring(
            None,
            conversation_id=conversation_id,
            collected_events=collected_events,
            conversation_status=_conversation_status_from_events(
                [*existing_conversation.get("messages", []), *collected_events]
            ),
        )

    for update_job in background_update_jobs:
        # Snapshot the current state we just persisted (existing + collected).
        # See Bug 4 — without this, the background runner re-reads Cosmos
        # which may not yet reflect our latest append on transient failure.
        merged_snapshot = [*existing_conversation.get("messages", []), *collected_events]
        update_job["base_messages_snapshot"] = list(merged_snapshot)
        update_job["base_user_input"] = existing_conversation.get("input", "")
        asyncio.create_task(_append_post_completion_updates_safe(conversation_id, update_job))


# --- エンドポイント ---


async def workflow_event_generator(
    user_input: str,
    conversation_id: str,
    model_settings: dict | None = None,
    workflow_settings: WorkflowSettings | None = None,
    owner_id: str | None = None,
    conversation_settings: ConversationSettings | None = None,
    work_iq_session: WorkIQSessionMetadata | None = None,
    work_iq_access_token: str = "",
    work_iq_mcp_access_token: str = "",
    work_iq_graph_access_token: str = "",
    user_time_zone: str = "UTC",
    caller_auth_mode: str = "anonymous",
):
    """実際の Workflow を実行して SSE イベントを生成する（Azure 接続時）"""
    work_iq_runtime = _resolve_work_iq_runtime(workflow_settings)
    # Foundry Work IQ の running / 終端 / legacy 退避時の unavailable event を 1 試行として束ねる
    work_iq_invocation_id = _new_work_iq_invocation_id() if work_iq_runtime == "foundry_tool" else ""
    # running 送出済みで終端未確定の Foundry Work IQ invocation。早期終了時は終端 event で閉じる
    open_work_iq_invocation_id = ""
    analysis_outcome = await _execute_agent_with_runtime(
        agent_name="data-search-agent",
        agent_step=1,
        user_input=user_input,
        conversation_id=conversation_id,
        model_settings=model_settings,
        workflow_settings=workflow_settings,
        work_iq_access_token=work_iq_access_token,
        caller_auth_mode=caller_auth_mode,
    )
    for event in analysis_outcome["events"]:
        yield event
    if not analysis_outcome["success"]:
        return

    if work_iq_session and work_iq_session.get("enabled"):
        existing_brief = _sanitize_optional_text(work_iq_session.get("brief_summary"))
        initial_status = _sanitize_optional_text(work_iq_session.get("status") or work_iq_session.get("warning_code"))
        if not existing_brief:
            yield format_sse(
                SSEEventType.AGENT_PROGRESS,
                {"agent": "marketing-plan-agent", "status": "running", "step": 2, "total_steps": _PIPELINE_TOTAL_STEPS},
            )
            blocking_status = _resolve_foundry_work_iq_blocking_status(
                work_iq_session,
                work_iq_runtime=work_iq_runtime,
                work_iq_access_token=work_iq_access_token,
            )
            if blocking_status:
                work_iq_session["status"] = blocking_status
                work_iq_session["warning_code"] = blocking_status
                yield format_sse(
                    SSEEventType.TOOL_EVENT,
                    _build_work_iq_tool_event_data(
                        work_iq_session,
                        blocking_status,
                        work_iq_runtime=work_iq_runtime,
                    ),
                )
                if work_iq_runtime == "foundry_tool":
                    yield format_sse(
                        SSEEventType.ERROR,
                        _build_work_iq_blocked_error(blocking_status),
                    )
                    return
            elif work_iq_runtime != "foundry_tool" and initial_status in _WORK_IQ_BLOCKING_STATUSES:
                work_iq_session["status"] = initial_status
                work_iq_session["warning_code"] = initial_status
                yield format_sse(
                    SSEEventType.TOOL_EVENT,
                    _build_work_iq_tool_event_data(
                        work_iq_session,
                        initial_status,
                        work_iq_runtime=work_iq_runtime,
                    ),
                )
            else:
                yield format_sse(
                    SSEEventType.TOOL_EVENT,
                    _build_work_iq_tool_event_data(
                        work_iq_session,
                        "running",
                        work_iq_runtime=work_iq_runtime,
                        invocation_id=work_iq_invocation_id,
                    ),
                )
                if work_iq_runtime == "foundry_tool":
                    open_work_iq_invocation_id = work_iq_invocation_id
                    work_iq_session.pop("brief_summary", None)
                    work_iq_session.pop("brief_source_metadata", None)
                    work_iq_session["status"] = "running"
                    work_iq_session.pop("warning_code", None)
                else:
                    work_iq_result = await generate_workplace_context_brief(
                        user_input=user_input,
                        source_scope=list(work_iq_session.get("source_scope", [])),
                        access_token=work_iq_graph_access_token,
                        user_time_zone=user_time_zone,
                    )
                    await _apply_work_iq_result_to_session(work_iq_session, work_iq_result)

                current_work_iq_status = _sanitize_optional_text(work_iq_session.get("status")) or "completed"
                if not (work_iq_runtime == "foundry_tool" and current_work_iq_status == "running"):
                    yield format_sse(
                        SSEEventType.TOOL_EVENT,
                        _build_work_iq_tool_event_data(
                            work_iq_session,
                            current_work_iq_status,
                            work_iq_runtime=work_iq_runtime,
                        ),
                    )

    try:
        marketing_plan_input = _build_marketing_plan_prompt(
            user_input,
            analysis_outcome["text"],
            work_iq_session,
            work_iq_runtime,
        )
    except ValueError as exc:
        for event in _build_foundry_work_iq_abort_events(
            work_iq_session,
            invocation_id=open_work_iq_invocation_id,
            reason_code="INSUFFICIENT_ANALYSIS_INPUT",
        ):
            yield event
        yield format_sse(
            SSEEventType.ERROR,
            {
                "message": str(exc),
                "code": "INSUFFICIENT_ANALYSIS_INPUT",
            },
        )
        return

    try:
        plan_outcome = await _execute_agent_with_runtime(
            agent_name="marketing-plan-agent",
            agent_step=2,
            user_input=marketing_plan_input,
            conversation_id=conversation_id,
            model_settings=model_settings,
            workflow_settings=workflow_settings,
            work_iq_session=work_iq_session,
            work_iq_access_token=work_iq_access_token,
            work_iq_mcp_access_token=work_iq_mcp_access_token,
            work_iq_invocation_id=work_iq_invocation_id,
        )
        if (
            work_iq_session
            and work_iq_session.get("enabled")
            and work_iq_runtime == "foundry_tool"
            and _should_retry_marketing_plan_with_graph_prefetch(plan_outcome)
        ):
            fallback_outcome = await _retry_marketing_plan_with_graph_prefetch(
                user_input=user_input,
                analysis_markdown=analysis_outcome["text"],
                conversation_id=conversation_id,
                model_settings=model_settings,
                workflow_settings=workflow_settings,
                work_iq_session=work_iq_session,
                work_iq_access_token=work_iq_access_token,
                work_iq_graph_access_token=work_iq_graph_access_token,
                user_time_zone=user_time_zone,
            )
            if fallback_outcome is not None and fallback_outcome.get("success"):
                foundry_terminal_events = _extract_terminal_tool_events(
                    plan_outcome.get("events"),
                    tool_names={"workiq_foundry_tool", "foundry_prompt_agent"},
                    statuses={"failed", "auth_required", "timeout"},
                )
                fallback_outcome["events"] = foundry_terminal_events + list(fallback_outcome.get("events", []))
                plan_outcome = fallback_outcome
    except Exception:
        # 想定外の例外でも running の spinner を残さないよう終端 event を送ってから再送出する
        for event in _build_foundry_work_iq_abort_events(
            work_iq_session,
            invocation_id=open_work_iq_invocation_id,
            reason_code="UNHANDLED_EXCEPTION",
        ):
            yield event
        raise
    for event in plan_outcome["events"]:
        yield event
    if not plan_outcome["success"]:
        for event in _build_foundry_work_iq_abort_events(
            work_iq_session,
            invocation_id=open_work_iq_invocation_id,
            emitted_events=plan_outcome["events"],
            reason_code=_extract_last_sse_error_code(plan_outcome["events"]),
        ):
            yield event
        return

    for event in _reconcile_foundry_work_iq_after_marketing_plan(
        work_iq_session,
        work_iq_runtime=work_iq_runtime,
        plan_outcome=plan_outcome,
        conversation_id=conversation_id,
        invocation_id=work_iq_invocation_id,
    ):
        yield event

    initial_agent_metrics = _merge_agent_metric_snapshots(
        {"data-search-agent": _build_agent_metric_snapshot(analysis_outcome)},
        {"marketing-plan-agent": _build_agent_metric_snapshot(plan_outcome)},
    )
    pending_approval_token = secrets.token_urlsafe(32)
    _store_pending_approval_context(
        conversation_id,
        {
            "user_input": user_input,
            "analysis_markdown": analysis_outcome["text"],
            "plan_markdown": plan_outcome["text"],
            "model_settings": model_settings,
            "workflow_settings": workflow_settings,
            "approval_scope": "user",
            "manager_callback_token": None,
            "owner_id": _sanitize_optional_text(owner_id),
            "conversation_settings": conversation_settings or {"work_iq_enabled": False, "source_scope": []},
            "work_iq_session": work_iq_session,
            "agent_metrics": initial_agent_metrics,
            "initial_tool_calls": analysis_outcome["tool_calls"] + plan_outcome["tool_calls"],
            "approval_token": pending_approval_token,
        },
    )

    yield format_sse(
        SSEEventType.AGENT_PROGRESS,
        {"agent": "approval", "status": "running", "step": 3, "total_steps": _PIPELINE_TOTAL_STEPS},
    )
    yield format_sse(
        SSEEventType.APPROVAL_REQUEST,
        _build_approval_request_data(
            prompt="上記の企画書を確認してください。承認する場合は「承認」、修正したい場合は修正内容を入力してください。",
            conversation_id=conversation_id,
            plan_markdown=plan_outcome["text"],
            model_settings=model_settings,
            workflow_settings=workflow_settings,
            approval_scope="user",
            approval_token=pending_approval_token,
        ),
    )


@router.post("/chat")
@limiter.limit("10/minute")
async def chat(request: Request, body: ChatRequest, background_tasks: BackgroundTasks) -> StreamingResponse:
    """チャットメッセージを受け取り、SSE ストリームでパイプライン結果を返す"""
    conversation_id = body.conversation_id or str(uuid.uuid4())
    settings = get_settings()
    project_endpoint_available = bool(settings["project_endpoint"])
    try:
        caller_identity = extract_request_identity(
            request,
            expected_tenant_id=settings["entra_tenant_id"],
            enforce_owner_boundary=True,
        )
    except RequestIdentityError as exc:
        return _error_stream(exc.message, exc.code, status_code=exc.status_code)
    work_iq_access_token = _extract_bearer_token(_sanitize_optional_text(request.headers.get("authorization")))
    work_iq_mcp_access_token = _extract_bearer_token(
        _sanitize_optional_text(request.headers.get("x-work-iq-mcp-authorization"))
    )
    work_iq_graph_access_token = _extract_bearer_token(
        _sanitize_optional_text(request.headers.get("x-work-iq-graph-authorization"))
    )
    work_iq_auth_status = _sanitize_optional_text(request.headers.get("x-work-iq-auth-status")).lower()
    user_time_zone = _sanitize_optional_text(request.headers.get("x-user-timezone")) or "UTC"
    raw_user_settings = _resolve_raw_user_settings(body.user_settings, body.settings)
    explicit_conversation_settings = has_work_iq_overrides(body.conversation_settings, body.settings)
    try:
        normalized_model_settings = _normalize_model_settings(raw_user_settings)
        normalized_conversation_settings = normalize_conversation_settings(body.conversation_settings, body.settings)
        normalized_workflow_settings = _build_effective_workflow_settings(
            _normalize_workflow_settings(body.settings, body.workflow_settings),
            work_iq_enabled=normalized_conversation_settings["work_iq_enabled"],
        )
        _validate_manager_approval_configuration(normalized_workflow_settings)
    except ModelDeploymentUnavailableError as exc:
        return _error_stream(str(exc), exc.code)
    except ValueError as exc:
        return _error_stream(str(exc), "INVALID_SETTINGS")
    if not work_iq_graph_access_token and _resolve_work_iq_runtime(normalized_workflow_settings) == "graph_prefetch":
        work_iq_graph_access_token = work_iq_access_token

    existing_conversation = (
        await get_conversation(conversation_id, owner_id=caller_identity["user_id"])
        if body.conversation_id
        else None
    )
    stored_conversation_settings = _get_conversation_settings(existing_conversation)
    if existing_conversation and explicit_conversation_settings and conversation_settings_conflict(
        normalized_conversation_settings,
        stored_conversation_settings,
    ):
        return _error_stream(
            "Work IQ 設定は会話開始後に変更できません。新しい会話を開始してください。",
            "CONVERSATION_SETTINGS_IMMUTABLE",
            status_code=409,
        )

    effective_conversation_settings = (
        stored_conversation_settings if existing_conversation else normalized_conversation_settings
    )
    effective_work_iq_session = build_work_iq_session_metadata(
        effective_conversation_settings,
        caller_identity,
        existing_session=_get_work_iq_session_from_conversation(existing_conversation),
        preflight_status=work_iq_auth_status,
        delegated_token_present=bool(work_iq_access_token),
    )

    project_endpoint_available = bool(settings["project_endpoint"])

    # 入力ガード
    shield_result = await check_prompt_shield(body.message)

    async def guarded_generator():
        collected_events: list[dict] = []
        start = time.monotonic()

        if not shield_result.is_safe:
            yield format_sse(
                SSEEventType.ERROR,
                {
                    "message": "入力が注入ガードによりブロックされました",
                    "code": "INPUT_GUARD_BLOCKED",
                },
            )
            return

        async def _collect_and_yield(gen):
            async for event in gen:
                _record_sse_event(collected_events, event, start)
                yield event

        contextual_message = await build_contextual_chat_input(
            owner_id=caller_identity["user_id"],
            conversation_id=conversation_id,
            user_input=body.message,
        )

        # conversation_id が保存済み会話の場合のみマルチターン修正。未保存 ID は source draft と同じ ID で初回実行する。
        if body.conversation_id and existing_conversation is not None:
            async for event in _collect_and_yield(
                _refine_events(
                    contextual_message,
                    conversation_id,
                    body.refine_context,
                    owner_id=caller_identity["user_id"],
                    model_settings_override=normalized_model_settings,
                    work_iq_session=effective_work_iq_session,
                    work_iq_access_token=work_iq_access_token,
                )
            ):
                yield event
        else:
            # Azure 設定がある場合は実 Workflow、なければモック
            if project_endpoint_available:
                async for event in _collect_and_yield(
                    workflow_event_generator(
                        contextual_message,
                        conversation_id,
                        normalized_model_settings,
                        normalized_workflow_settings,
                        owner_id=caller_identity["user_id"],
                        conversation_settings=effective_conversation_settings,
                        work_iq_session=effective_work_iq_session,
                        work_iq_access_token=work_iq_access_token,
                        work_iq_mcp_access_token=work_iq_mcp_access_token,
                        work_iq_graph_access_token=work_iq_graph_access_token,
                        user_time_zone=user_time_zone,
                        caller_auth_mode=caller_identity.get("auth_mode", "anonymous"),
                    )
                ):
                    yield event
            else:
                async for event in _collect_and_yield(mock_event_generator(contextual_message, conversation_id)):
                    yield event

        # 会話を非同期で保存（レスポンスには影響しない）
        try:
            current_conversation = existing_conversation
            if current_conversation is None and body.conversation_id:
                current_conversation = await get_conversation(conversation_id, owner_id=caller_identity["user_id"])
            previous_messages = current_conversation.get("messages", []) if current_conversation else []
            merged_messages = [*previous_messages, *collected_events] if body.conversation_id else collected_events
            conversation_status = _conversation_status_from_events(merged_messages)
            user_messages = _append_user_message_history(current_conversation, body.message)
            await save_conversation(
                conversation_id,
                current_conversation.get("input", body.message) if current_conversation else body.message,
                merged_messages,
                metrics=replace_conversation_metadata(
                    _build_conversation_metadata_for_save(
                        conversation_id,
                        current_conversation,
                        conversation_status,
                        user_messages=user_messages,
                        owner_id=caller_identity["user_id"],
                        conversation_settings=effective_conversation_settings,
                        work_iq_session=effective_work_iq_session,
                    )
                ),
                status=conversation_status,
                owner_id=caller_identity["user_id"],
            )
            _schedule_pipeline_monitoring(
                background_tasks,
                conversation_id=conversation_id,
                collected_events=collected_events,
                conversation_status=conversation_status,
            )
        except (ValueError, OSError) as exc:
            logger.debug("会話保存に失敗（非致命的）: %s", exc)
        except Exception as exc:
            logger.debug("会話保存で予期しないエラー（非致命的）: %s", exc)

        # Agent5: 品質レビュー（バックグラウンドで実行、オプショナル）
        if project_endpoint_available and not body.conversation_id and conversation_status == "completed":
            try:
                from src.agents import create_review_agent

                review_agent = create_review_agent()
                if review_agent:
                    # 収集済みテキストイベントを結合してレビュー対象にする
                    review_input = "\n".join(
                        ev.get("data", {}).get("content", "")
                        for ev in collected_events
                        if ev.get("event") == SSEEventType.TEXT
                    )
                    if review_input.strip():
                        review_result = await review_agent.run(review_input)
                        review_text = str(review_result) if review_result else ""
                        if review_text:
                            yield format_sse(
                                SSEEventType.TEXT,
                                {"content": review_text, "agent": "quality-review-agent"},
                            )
            except (ImportError, ValueError, OSError) as exc:
                logger.warning("Agent5 品質レビューの実行に失敗（スキップ）: %s", exc)
            except (RuntimeError, TypeError):
                logger.warning("Agent5 品質レビューの実行に失敗（スキップ）", exc_info=True)

    return StreamingResponse(
        guarded_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/{thread_id}/approve")
@limiter.limit("10/minute")
async def approve(
    thread_id: str, request: Request, body: ApproveRequest, background_tasks: BackgroundTasks
) -> StreamingResponse:
    """承認/修正レスポンスを受け取り、後続のパイプライン結果を SSE で返す"""
    try:
        caller_identity = extract_request_identity(
            request,
            expected_tenant_id=get_settings()["entra_tenant_id"],
            enforce_owner_boundary=True,
        )
    except RequestIdentityError as exc:
        return _error_stream(exc.message, exc.code, status_code=exc.status_code)
    # 入力ガード（承認レスポンスにも適用）
    shield_result = await check_prompt_shield(body.response)
    is_approved = _is_approval_response(body.response)
    background_update_jobs: list[PostCompletionUpdateContext] = []

    def _register_background_job(update_context: PostCompletionUpdateContext) -> None:
        background_update_jobs.append(update_context)

    async def approval_event_generator():
        collected_events: list[dict] = []
        start = time.monotonic()
        existing_conversation: dict | None = None
        # Resolve canonical owner from pending approval context. Anon user_id
        # is documented as unstable across requests (see line 554-557), so
        # `caller_identity["user_id"]` cannot be trusted as the partition key.
        # Loading context first (with cross-partition query via approval_token)
        # gives us the owner_id that was used at /chat time, which is the
        # correct partition for both the existing_conversation read and the
        # final save_conversation write.
        pending_context: PendingApprovalContext | None = None
        save_owner_id: str = _sanitize_optional_text(caller_identity["user_id"])

        async def _persist_and_register_background_jobs() -> None:
            """承認後の保存とバックグラウンドジョブ登録を行う。

            SSE 切断 (GeneratorExit) でも確実に走るよう finally から呼ばれる。
            video poll などの post-completion 更新は asyncio.create_task で
            起動して、StreamingResponse のライフサイクルから独立させる。
            承認待ち修正が Work IQ preflight 拒否だけで終わった場合は、永続化済みの
            `awaiting_approval` と `pending_approval_token` を `error` で上書きしない。
            """
            if (
                not is_approved
                and pending_context is not None
                and _should_preserve_pending_approval_after_refine(
                    collected_events,
                    conversation_id=thread_id,
                    owner_id=save_owner_id,
                    approval_token=_sanitize_optional_text(body.approval_token),
                )
            ):
                logger.info(
                    "approve revision stopped by Work IQ preflight block; keeping durable pending approval: conv=%s",
                    thread_id,
                )
                return
            previous_messages: list[dict] = []
            merged_messages: list[dict] = []
            user_messages: list[dict] = []
            try:
                previous_messages = existing_conversation.get("messages", []) if existing_conversation else []
                merged_messages = [*previous_messages, *collected_events]
                conversation_status = _conversation_status_from_events(merged_messages)
                user_messages = _append_user_message_history(
                    existing_conversation,
                    None if is_approved else body.response,
                )
                await save_conversation(
                    conversation_id=thread_id,
                    user_input=existing_conversation.get("input", body.response)
                    if existing_conversation
                    else body.response,
                    events=merged_messages,
                    metrics=replace_conversation_metadata(
                        _build_conversation_metadata_for_save(
                            thread_id,
                            existing_conversation,
                            conversation_status,
                            background_updates_pending=bool(background_update_jobs),
                            user_messages=user_messages,
                            owner_id=save_owner_id,
                        )
                    ),
                    status=conversation_status,
                    owner_id=save_owner_id,
                )
                _schedule_pipeline_monitoring(
                    background_tasks,
                    conversation_id=thread_id,
                    collected_events=collected_events,
                    conversation_status=conversation_status,
                )
            except (ValueError, OSError) as exc:
                logger.debug("承認系会話の保存に失敗（非致命的）: %s", exc)
            except (RuntimeError, TypeError):
                logger.debug("承認系会話の保存に失敗（非致命的）", exc_info=True)

            # Capture a snapshot of the events we just persisted so the
            # background task can build the next save on top of THIS state
            # rather than re-reading Cosmos (which may be stale if the save
            # above silently fell back to in-memory). See Bug 4.
            base_user_input_snapshot = (
                existing_conversation.get("input", body.response)
                if existing_conversation
                else body.response
            )
            for update_job in background_update_jobs:
                # Inject snapshot into the context so the background runner
                # uses it as base instead of re-reading Cosmos.
                update_job["base_messages_snapshot"] = list(merged_messages)
                update_job["base_user_input"] = base_user_input_snapshot
                update_job["base_user_messages"] = list(user_messages)
                task = asyncio.create_task(_append_post_completion_updates_safe(thread_id, update_job))
                _BACKGROUND_TASK_REGISTRY.add(task)
                task.add_done_callback(_BACKGROUND_TASK_REGISTRY.discard)
            if background_update_jobs:
                logger.info(
                    "background_update_jobs scheduled: conversation_id=%s job_count=%d "
                    "registry_size=%d",
                    thread_id,
                    len(background_update_jobs),
                    len(_BACKGROUND_TASK_REGISTRY),
                )

        if not shield_result.is_safe:
            yield format_sse(
                SSEEventType.ERROR,
                {"message": "入力が注入ガードによりブロックされました", "code": "INPUT_GUARD_BLOCKED"},
            )
            return

        async def _collect_and_yield(gen):
            async for event in gen:
                _record_sse_event(collected_events, event, start)
                yield event

        try:
            normalized_token = _sanitize_optional_text(body.approval_token)
            caller_owner_id = _sanitize_optional_text(caller_identity["user_id"])
            # Load pending context FIRST (uses cross-partition query when token
            # is present) so we can derive the canonical partition owner before
            # any other Cosmos call.
            pending_context = await _load_pending_approval_context(
                thread_id, caller_owner_id, normalized_token
            )
            context_owner_id, allow_cross_owner = _resolve_context_owner_lookup(
                pending_context, caller_owner_id
            )
            if context_owner_id:
                save_owner_id = context_owner_id
            # Diagnostic log: anon fingerprint shifts make APPROVAL_CONTEXT_NOT_FOUND
            # hard to reproduce. Record the lookup state explicitly so live
            # failures can be diagnosed from App Insights without re-running.
            logger.info(
                "approve POST: conv=%s caller_owner_kind=%s save_owner_kind=%s "
                "context_owner_kind=%s has_token=%s token_len=%d context_resolved=%s "
                "is_approved=%s",
                thread_id,
                "anon" if caller_owner_id.startswith("anon-") else ("auth" if caller_owner_id else "none"),
                "anon" if save_owner_id.startswith("anon-") else ("auth" if save_owner_id else "none"),
                "anon" if context_owner_id and context_owner_id.startswith("anon-") else ("auth" if context_owner_id else "none"),
                bool(normalized_token),
                len(normalized_token),
                pending_context is not None,
                is_approved,
            )
            existing_conversation = await get_conversation(
                thread_id,
                owner_id=context_owner_id or None,
                allow_cross_owner=allow_cross_owner,
            )
            base_url = _build_public_base_url(request)
            if is_approved:
                async for event in _collect_and_yield(
                    _post_approval_events(
                        body.response,
                        thread_id,
                        base_url,
                        approval_context=pending_context,
                        owner_id=save_owner_id,
                        approval_token=normalized_token,
                        register_background_job=_register_background_job,
                    )
                ):
                    yield event
            else:
                work_iq_access_token = _extract_bearer_token(_sanitize_optional_text(request.headers.get("authorization")))
                contextual_response = await build_contextual_chat_input(
                    owner_id=save_owner_id,
                    conversation_id=thread_id,
                    user_input=body.response,
                )
                async for event in _collect_and_yield(
                    _refine_events(
                        contextual_response,
                        thread_id,
                        owner_id=save_owner_id,
                        work_iq_access_token=work_iq_access_token,
                        approval_token=normalized_token,
                    )
                ):
                    yield event
        finally:
            # クライアント切断 (GeneratorExit) や例外でも保存・バックグラウンド登録を必ず実施
            await _persist_and_register_background_jobs()

    return StreamingResponse(
        approval_event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/{thread_id}/manager-approval-request")
@limiter.limit("30/minute")
async def get_manager_approval_request(thread_id: str, request: Request) -> JSONResponse:
    """上司向け承認ページで表示する承認対象データを返す。"""
    caller_identity = extract_request_identity(request, expected_tenant_id=get_settings()["entra_tenant_id"])
    context = await _load_pending_approval_context(thread_id)
    if context is None or context.get("approval_scope") != "manager":
        return JSONResponse(status_code=404, content={"error": "manager approval context not found"})

    context_owner_id = _sanitize_optional_text(str(context.get("owner_id") or ""))
    if request_has_bearer_token(request) and context_owner_id and caller_identity["user_id"] != context_owner_id:
        return JSONResponse(status_code=403, content={"error": "conversation owner mismatch"})

    _, allow_cross_owner = _resolve_context_owner_lookup(context)
    existing_conversation = await get_conversation(
        thread_id,
        owner_id=context_owner_id or None,
        allow_cross_owner=allow_cross_owner,
    )
    previous_versions = _extract_committed_plan_versions(existing_conversation)
    if not previous_versions:
        context_previous_versions = context.get("previous_versions")
        if isinstance(context_previous_versions, list):
            previous_versions = [version for version in context_previous_versions if isinstance(version, dict)]

    callback_token = _extract_manager_approval_token(request)
    expected_token = _sanitize_optional_text(context.get("manager_callback_token"))
    if not _is_manager_approval_token_valid(callback_token, expected_token):
        return JSONResponse(status_code=403, content={"error": "invalid manager approval token"})

    workflow_settings = context.get("workflow_settings") or {}
    plan_markdown = context["plan_markdown"]
    return JSONResponse(
        content={
            "conversation_id": thread_id,
            "current_version": len(previous_versions) + 1,
            "plan_title": _extract_plan_title(plan_markdown),
            "plan_markdown": plan_markdown,
            "manager_email": workflow_settings.get("manager_email"),
            "previous_versions": previous_versions,
        },
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@router.post("/chat/{thread_id}/manager-approval-callback")
@limiter.limit("20/minute")
async def manager_approval_callback(
    thread_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    body: ManagerApprovalCallbackRequest,
) -> JSONResponse:
    """上司承認 workflow からの承認結果を受け取り、後続処理を再開する。"""
    caller_identity = extract_request_identity(request, expected_tenant_id=get_settings()["entra_tenant_id"])
    if body.conversation_id and body.conversation_id != thread_id:
        return JSONResponse(status_code=400, content={"error": "conversation_id mismatch"})

    context = await _load_pending_approval_context(thread_id)
    if context is None or context.get("approval_scope") != "manager":
        return JSONResponse(status_code=404, content={"error": "manager approval context not found"})

    context_owner_id = _sanitize_optional_text(str(context.get("owner_id") or ""))
    if request_has_bearer_token(request) and context_owner_id and caller_identity["user_id"] != context_owner_id:
        return JSONResponse(status_code=403, content={"error": "conversation owner mismatch"})

    callback_token = _extract_manager_approval_token(request, body.callback_token)
    expected_token = _sanitize_optional_text(context.get("manager_callback_token"))
    if not _is_manager_approval_token_valid(callback_token, expected_token):
        return JSONResponse(status_code=403, content={"error": "invalid manager approval token"})

    _, allow_cross_owner = _resolve_context_owner_lookup(context)
    if body.approved:
        existing_conversation = await get_conversation(
            thread_id,
            owner_id=context_owner_id or None,
            allow_cross_owner=allow_cross_owner,
        )
        if existing_conversation:
            await save_conversation(
                conversation_id=thread_id,
                user_input=existing_conversation.get("input", context.get("user_input", "")),
                events=existing_conversation.get("messages", []),
                metrics=replace_conversation_metadata(
                    _build_conversation_metadata_for_save(
                        thread_id,
                        existing_conversation,
                        "running",
                        owner_id=context_owner_id,
                    )
                ),
                status="running",
                owner_id=context_owner_id or _get_conversation_owner_id(existing_conversation),
            )
        _pop_pending_approval_context(thread_id, context_owner_id)
        background_tasks.add_task(_continue_after_manager_approval_safe, thread_id, context)
        return JSONResponse(content={"status": "accepted", "conversation_id": thread_id})

    existing_conversation = await get_conversation(
        thread_id,
        owner_id=context_owner_id or None,
        allow_cross_owner=allow_cross_owner,
    )
    manager_comment = body.comment or "上司から差し戻しされました。内容を確認して修正してください。"
    workflow_settings = context.get("workflow_settings")
    # Manager-reopen path retains the original approval_token via {**context}
    # spread so backend still validates POST /approve. But the emitted SSE
    # event also needs to carry the token so frontend doesn't overwrite its
    # in-state token with `undefined` (which would degrade /approve POST to
    # an empty token submission and trigger APPROVAL_CONTEXT_NOT_FOUND).
    # Bug B fix 2026-05-02: pass approval_token explicitly.
    preserved_approval_token = _sanitize_optional_text(str(context.get("approval_token") or "")) or None
    _store_pending_approval_context(
        thread_id,
        {
            **context,
            "approval_scope": "user",
            "manager_callback_token": None,
            "owner_id": context_owner_id,
        },
    )

    reopened_events: list[dict] = []
    reopened_event = format_sse(
        SSEEventType.APPROVAL_REQUEST,
        _build_approval_request_data(
            prompt="上司から差し戻しがありました。コメントを確認し、修正するか承認してください。",
            conversation_id=thread_id,
            plan_markdown=context["plan_markdown"],
            model_settings=context.get("model_settings"),
            workflow_settings=workflow_settings,
            approval_scope="user",
            manager_comment=manager_comment,
            approval_token=preserved_approval_token,
        ),
    )
    _record_sse_event(reopened_events, reopened_event, time.monotonic())

    previous_messages = existing_conversation.get("messages", []) if existing_conversation else []
    merged_messages = [*previous_messages, *reopened_events]
    conversation_status = _conversation_status_from_events(merged_messages)
    await save_conversation(
        conversation_id=thread_id,
        user_input=existing_conversation.get("input", context["user_input"])
        if existing_conversation
        else context["user_input"],
        events=merged_messages,
        metrics=replace_conversation_metadata(
            _build_conversation_metadata_for_save(
                thread_id,
                existing_conversation,
                conversation_status,
                owner_id=context_owner_id,
            )
        ),
        status=conversation_status,
        owner_id=context_owner_id or _get_conversation_owner_id(existing_conversation),
    )
    return JSONResponse(content={"status": "reopened", "conversation_id": thread_id})


@router.post("/upload-pdf")
@limiter.limit("5/minute")
async def upload_pdf(request: Request, file: UploadFile) -> JSONResponse:
    """後方互換ルート。PDF は data/ へ保存せず、source review flow に登録する。"""
    return await create_pdf_source_from_upload(request, file)
