"""Work IQ brief retrieval via Microsoft Graph Copilot Chat API."""

import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, NotRequired, TypedDict

import httpx

from src.config import get_settings
from src.http_client import get_http_client
from src.work_iq_session import WorkIQSourceMetadata

logger = logging.getLogger(__name__)

_GRAPH_CONVERSATIONS_URL = "https://graph.microsoft.com/beta/copilot/conversations"
_GRAPH_STREAM_SUFFIX = "chatOverStream"
_GRAPH_SYNC_SUFFIX = "chat"
_DEFAULT_TIMEOUT_SECONDS = 120.0
_MAX_RETRY_ATTEMPTS = 3
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_BASE_RETRY_DELAY_SECONDS = 1.0
_MAX_RETRY_DELAY_SECONDS = 8.0
_MAX_BRIEF_CHARS = 1200
_SYNC_FALLBACK_STATUS_CODES = {404, 405, 406, 415, 501}
_JSON_BLOCK_PATTERN = re.compile(r"\{.*\}", re.DOTALL)
_HTML_TAG_PATTERN = re.compile(r"</?[^>]+>")
_WHITESPACE_PATTERN = re.compile(r"[ \t]+")
_SOURCE_LABELS = {
    "meeting_notes": "会議メモ",
    "emails": "メール",
    "teams_chats": "Teams チャット",
    "documents_notes": "文書 / ノート",
}


class WorkIQContextResult(TypedDict):
    """Work IQ brief retrieval result."""

    brief_summary: str
    brief_source_metadata: list[WorkIQSourceMetadata]
    status: str
    warning_code: NotRequired[str]


def _sanitize_text(value: object) -> str:
    """レスポンス断片を軽量に正規化する。"""
    return str(value).strip() if value is not None else ""


def _failure_result(status: str) -> WorkIQContextResult:
    """fail-closed 用の結果を返す。"""
    return {
        "brief_summary": "",
        "brief_source_metadata": [],
        "status": status,
        "warning_code": status,
    }


def _resolve_timeout_seconds() -> float:
    """Work IQ 向け timeout を返す。"""
    settings = get_settings()
    raw_timeout = _sanitize_text(settings.get("work_iq_timeout_seconds"))
    try:
        timeout_seconds = float(raw_timeout)
    except ValueError:
        return _DEFAULT_TIMEOUT_SECONDS
    return timeout_seconds if timeout_seconds > 0 else _DEFAULT_TIMEOUT_SECONDS


def _parse_retry_after_seconds(value: str | None) -> float | None:
    """Retry-After を秒数へ正規化する。"""
    raw_value = _sanitize_text(value)
    if not raw_value:
        return None
    try:
        return max(float(raw_value), 0.0)
    except ValueError:
        pass

    try:
        retry_at = parsedate_to_datetime(raw_value)
    except (TypeError, ValueError, OverflowError):
        return None

    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    return max((retry_at - datetime.now(timezone.utc)).total_seconds(), 0.0)


def _compute_retry_delay(attempt: int, retry_after_header: str | None) -> float:
    """Retry-After または指数バックオフから待機秒数を計算する。"""
    retry_after_seconds = _parse_retry_after_seconds(retry_after_header)
    if retry_after_seconds is not None:
        return min(retry_after_seconds, _MAX_RETRY_DELAY_SECONDS)
    return min(_BASE_RETRY_DELAY_SECONDS * (2 ** (attempt - 1)), _MAX_RETRY_DELAY_SECONDS)


async def _post_with_retry(
    url: str,
    *,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
    stage: str,
) -> httpx.Response:
    """一時的な Graph エラーに対して bounded retry 付きで POST する。"""
    last_error: Exception | None = None

    for attempt in range(1, _MAX_RETRY_ATTEMPTS + 1):
        try:
            response = await get_http_client().post(
                url,
                json=payload,
                headers=headers,
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            last_error = exc
            if exc.response.status_code not in _RETRYABLE_STATUS_CODES or attempt == _MAX_RETRY_ATTEMPTS:
                raise
            delay_seconds = _compute_retry_delay(attempt, exc.response.headers.get("Retry-After"))
        except httpx.RequestError as exc:
            last_error = exc
            if attempt == _MAX_RETRY_ATTEMPTS:
                raise
            delay_seconds = _compute_retry_delay(attempt, None)

        logger.info(
            "work iq graph call retrying after %.1fs during %s (attempt %s/%s)",
            delay_seconds,
            stage,
            attempt + 1,
            _MAX_RETRY_ATTEMPTS,
        )
        await asyncio.sleep(delay_seconds)

    if last_error is not None:
        raise last_error
    raise RuntimeError("unexpected retry state")


def _build_headers(access_token: str) -> dict[str, str]:
    """Graph API 呼び出しヘッダーを構築する。"""
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }


def _build_brief_prompt(user_input: str, source_scope: list[str]) -> str:
    """職場コンテキスト要約用のプロンプトを組み立てる。"""
    scope_labels = [_SOURCE_LABELS.get(source, source) for source in source_scope if source]
    source_text = "、".join(scope_labels) if scope_labels else "会議メモ、メール、Teams チャット、文書 / ノート"
    return (
        "あなたは旅行マーケティング企画の準備メモを作るアシスタントです。"
        "Microsoft 365 の職場コンテキストだけを使い、次の依頼に関係する事実・制約・過去の議論だけを短く整理してください。\n\n"
        f"優先ソース: {source_text}\n"
        "要件:\n"
        "- Web 情報は使わない\n"
        "- 長い引用や原文転載は避け、要点だけを書く\n"
        "- 個人情報や機微情報は必要最小限にする\n"
        "- 関連情報が乏しい場合は brief_summary を空文字にする\n"
        '- 必ず JSON だけを返す: {"brief_summary":"...","key_points":["..."]}\n\n'
        f"ユーザー依頼:\n{user_input}"
    )


def _build_chat_payload(user_input: str, source_scope: list[str], user_time_zone: str) -> dict[str, Any]:
    """Graph Chat API の request body を構築する。"""
    return {
        "message": {
            "text": _build_brief_prompt(user_input, source_scope),
        },
        "locationHint": {
            "timeZone": _sanitize_text(user_time_zone) or "UTC",
        },
        "contextualResources": {
            "webContext": {
                "isWebEnabled": False,
            }
        },
    }


def _extract_assistant_message(payload: object) -> dict[str, Any]:
    """Graph Chat API 応答から assistant message を取り出す。"""
    if not isinstance(payload, dict):
        raise ValueError("invalid graph chat payload")
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise ValueError("graph chat payload did not include messages")
    for item in reversed(messages):
        if isinstance(item, dict) and _sanitize_text(item.get("text")):
            return item
    raise ValueError("assistant message was missing")


def _sanitize_brief_summary(text: str) -> str:
    """prompt 注入用の brief summary をコンパクトに整える。"""
    normalized = _HTML_TAG_PATTERN.sub("", text)
    normalized = normalized.replace("```json", "").replace("```", "")
    normalized = _WHITESPACE_PATTERN.sub(" ", normalized)
    return normalized.strip()[:_MAX_BRIEF_CHARS]


_BRIEF_SUMMARY_KEYS = ("brief_summary", "workplace_context_brief", "summary")


def _parse_brief_summary(response_text: str) -> str:
    """Chat API 応答から brief summary を抽出する。

    構造化 JSON（`brief_summary` 等の要約キーまたは配列の項目を持つ JSON）は要約キー → `key_points` / `highlights` →
    その他の配列の項目の順に本文を取り出し、要約も全配列も空なら空文字（関連情報なし）を返す（JSON 文字列そのものを
    要約として採用しない）。JSON でない応答はテキストをそのまま要約にする。
    """
    stripped = response_text.strip()
    if not stripped:
        return ""

    candidate_payloads = [stripped]
    match = _JSON_BLOCK_PATTERN.search(stripped)
    if match:
        candidate_payloads.append(match.group(0))

    for candidate in candidate_payloads:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        summary = _sanitize_brief_summary(_sanitize_text(next((parsed.get(key) for key in _BRIEF_SUMMARY_KEYS if parsed.get(key)), "")))
        if summary:
            return summary
        list_fields = [
            (parsed.get("key_points"), False),
            (parsed.get("highlights"), False),
            *((value, True) for key, value in parsed.items() if key not in {"key_points", "highlights"}),
        ]
        for items, strings_only in list_fields:
            if not isinstance(items, list):
                continue
            bullet_summary = " / ".join(
                _sanitize_text(item) for item in items if _sanitize_text(item) and not (strings_only and not isinstance(item, str))
            )
            if bullet_summary:
                return _sanitize_brief_summary(bullet_summary)
        if any(key in parsed for key in (*_BRIEF_SUMMARY_KEYS, "key_points", "highlights")) or all(
            not _sanitize_text(value) if not isinstance(value, list) else not value for value in parsed.values()
        ):
            # 要約も全配列も空の構造化 JSON は「関連情報なし」（JSON 文字列を要約として grounded 扱いにしない）
            return ""

    return _sanitize_brief_summary(stripped)


def _classify_attribution_source(url: str, provider_name: str) -> str | None:
    """citation URL から大まかなソース種別を推定する。"""
    normalized_url = url.lower()
    normalized_provider = provider_name.lower()
    combined = f"{normalized_url} {normalized_provider}"

    if "teams.microsoft.com/l/meeting" in normalized_url or "meeting transcript" in combined or "meeting" in normalized_provider:
        return "meeting_notes"
    if "outlook" in combined or "mail" in combined or "email" in combined:
        return "emails"
    if "teams.microsoft.com" in normalized_url or "channel message" in combined or "chat" in combined:
        return "teams_chats"
    if "sharepoint.com" in normalized_url or "onedrive" in combined or any(
        extension in combined for extension in (".docx", ".pptx", ".xlsx", ".pdf", ".txt", ".md")
    ):
        return "documents_notes"
    return None


def _build_source_metadata(attributions: object, source_scope: list[str]) -> list[WorkIQSourceMetadata]:
    """Graph attributions から安全な source metadata を作る。"""
    if not isinstance(attributions, list):
        return []

    counts: Counter[str] = Counter()
    for item in attributions:
        if not isinstance(item, dict):
            continue
        source = _classify_attribution_source(
            _sanitize_text(item.get("seeMoreWebUrl")),
            _sanitize_text(item.get("providerDisplayName")),
        )
        if source and source in source_scope:
            counts[source] += 1

    metadata: list[WorkIQSourceMetadata] = []
    for source in source_scope:
        count = counts.get(source)
        if not count:
            continue
        item: WorkIQSourceMetadata = {"source": source, "count": count}
        label = _SOURCE_LABELS.get(source)
        if label:
            item["label"] = label
        metadata.append(item)
    return metadata


def _parse_sse_json_blocks(buffer: str) -> tuple[list[dict[str, Any]], str]:
    """SSE バッファから JSON payload 群を取り出し、未処理の末尾だけ返す。"""
    blocks = buffer.split("\n\n")
    remainder = blocks.pop() if blocks else ""
    payloads: list[dict[str, Any]] = []

    for block in blocks:
        data_lines: list[str] = []
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                value = line[5:].lstrip()
                if value == "[DONE]":
                    continue
                data_lines.append(value)
        if not data_lines:
            continue
        try:
            parsed = json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            payloads.append(parsed)

    return payloads, remainder


async def _iter_stream_payloads(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Graph SSE レスポンスから conversation payload を順に取り出す。"""
    buffer = ""
    async for chunk in response.aiter_text():
        buffer += chunk.replace("\r\n", "\n").replace("\r", "\n")
        payloads, buffer = _parse_sse_json_blocks(buffer)
        for payload in payloads:
            yield payload

    trailing_payloads, _ = _parse_sse_json_blocks(f"{buffer}\n\n")
    for payload in trailing_payloads:
        yield payload


async def _chat_over_stream(
    conversation_id: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
) -> dict[str, Any]:
    """streaming endpoint を使って assistant message を取得する。"""
    stream_url = f"{_GRAPH_CONVERSATIONS_URL}/{conversation_id}/{_GRAPH_STREAM_SUFFIX}"
    latest_message: dict[str, Any] | None = None

    async with get_http_client().stream(
        "POST",
        stream_url,
        json=payload,
        headers=headers,
        timeout=timeout_seconds,
    ) as response:
        response.raise_for_status()
        async for stream_payload in _iter_stream_payloads(response):
            try:
                latest_message = _extract_assistant_message(stream_payload)
            except ValueError:
                continue

    if latest_message is None:
        raise ValueError("assistant message was missing from streamed graph response")
    return latest_message


async def _chat_synchronously(
    conversation_id: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
) -> dict[str, Any]:
    """同期 endpoint を使って assistant message を取得する。"""
    chat_response = await _post_with_retry(
        f"{_GRAPH_CONVERSATIONS_URL}/{conversation_id}/{_GRAPH_SYNC_SUFFIX}",
        payload=payload,
        headers=headers,
        timeout_seconds=timeout_seconds,
        stage="chat",
    )
    return _extract_assistant_message(chat_response.json())


def _map_http_error(exc: httpx.HTTPStatusError) -> str:
    """HTTP エラーを UI 向け status へ写像する。"""
    status_code = exc.response.status_code
    body = exc.response.text.lower()

    if status_code == 401:
        return "auth_required"
    if status_code == 403:
        if "consent" in body or "permission" in body or "grant" in body:
            return "consent_required"
        if "license" in body or "copilot" in body:
            return "unavailable"
        return "consent_required"
    return "unavailable"


async def generate_workplace_context_brief(
    user_input: str,
    source_scope: list[str],
    access_token: str,
    user_time_zone: str = "UTC",
) -> WorkIQContextResult:
    """Microsoft Graph Copilot Chat API から職場コンテキスト brief を取得する。"""
    if not _sanitize_text(access_token):
        return _failure_result("auth_required")

    headers = _build_headers(access_token)
    timeout_seconds = _resolve_timeout_seconds()
    stage = "conversation_create"
    chat_payload = _build_chat_payload(user_input, source_scope, user_time_zone)

    try:
        create_response = await _post_with_retry(
            _GRAPH_CONVERSATIONS_URL,
            payload={},
            headers=headers,
            timeout_seconds=timeout_seconds,
            stage=stage,
        )
        conversation_payload = create_response.json()
        conversation_id = (
            _sanitize_text(conversation_payload.get("id")) if isinstance(conversation_payload, dict) else ""
        )
        if not conversation_id:
            raise ValueError("graph conversation id was missing")

        stage = "chat"
        try:
            assistant_message = await _chat_synchronously(
                conversation_id=conversation_id,
                payload=chat_payload,
                headers=headers,
                timeout_seconds=timeout_seconds,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in _SYNC_FALLBACK_STATUS_CODES:
                logger.info("work iq sync endpoint unavailable; falling back to streaming chat")
                stage = "chat_stream"
                assistant_message = await _chat_over_stream(
                    conversation_id=conversation_id,
                    payload=chat_payload,
                    headers=headers,
                    timeout_seconds=timeout_seconds,
                )
            else:
                raise
    except httpx.TimeoutException:
        logger.warning("work iq graph call timed out during %s after %.1fs", stage, timeout_seconds)
        return _failure_result("timeout")
    except httpx.HTTPStatusError as exc:
        logger.warning("work iq graph call failed: %s", exc)
        return _failure_result(_map_http_error(exc))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        logger.warning("work iq graph call failed: %s", exc)
        return _failure_result("unavailable")

    brief_summary = _parse_brief_summary(_sanitize_text(assistant_message.get("text")))
    brief_source_metadata = _build_source_metadata(assistant_message.get("attributions"), source_scope)
    return {
        "brief_summary": brief_summary,
        "brief_source_metadata": brief_source_metadata,
        "status": "completed",
    }
