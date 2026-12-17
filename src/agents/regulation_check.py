"""Agent3: レギュレーションチェックエージェント。企画書の法令・規制適合性を確認する。"""

import asyncio
import json
import logging
import re
import urllib.error
import urllib.request
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from agent_framework import tool
from azure.core.credentials import TokenCredential
from azure.core.exceptions import ClientAuthenticationError

from src.agent_client import get_shared_credential
from src.agents._shared_instructions import get_pipeline_header
from src.config import get_settings
from src.tool_telemetry import (
    ToolTraceOutcome,
    build_tool_event_data,
    emit_tool_event,
    redact_sensitive_text,
    trace_tool_invocation,
)

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_evidence_quote(value: object, *, max_length: int = 220) -> str:
    normalized = redact_sensitive_text(str(value or "").replace("\n", " ").strip())
    return f"{normalized[: max_length - 1]}…" if len(normalized) > max_length else normalized


def _emit_regulation_evidence_event(
    tool_name: str,
    *,
    source: str,
    provider: str,
    evidence: list[dict[str, object]],
    charts: list[dict[str, object]] | None = None,
    fallback: str | None = None,
    trace: ToolTraceOutcome | None = None,
) -> None:
    """規制チェックで利用した根拠を記録する。

    `trace` が渡された場合は別の completed event を発行せず、`trace_tool_invocation` の
    唯一の終端 completed event に source / evidence / fallback を載せる。
    """
    if trace is not None:
        trace.set_result(source=source, provider=provider, evidence=evidence, charts=charts, fallback=fallback)
        return
    emit_tool_event(
        build_tool_event_data(
            tool_name,
            "completed",
            agent_name="regulation-check-agent",
            source=source,
            provider=provider,
            evidence=evidence,
            charts=charts,
            fallback=fallback,
        )
    )


def _fallback_regulation_evidence(query: str) -> list[dict[str, object]]:
    return [
        {
            "id": "local-regulation-rules",
            "title": "ローカル規制チェックリスト",
            "source": "local-check",
            "quote": _safe_evidence_quote(
                f"Foundry IQ 未接続時のフォールバックとして、NG 表現 {len(NG_EXPRESSIONS)} 件と旅行業法チェック {len(TRAVEL_LAW_CHECKLIST)} 件を参照。"
            ),
            "retrieved_at": _utc_now_iso(),
            "metadata": {
                "query_length": len(query),
                "ng_expression_count": len(NG_EXPRESSIONS),
                "travel_law_check_count": len(TRAVEL_LAW_CHECKLIST),
            },
        }
    ]


def _scoped_evidence_id(base_id: str, invocation_id: str | None) -> str:
    """evidence ID を tool invocation 単位にスコープし、別検索の ID 衝突を防ぐ。"""
    normalized_invocation_id = (invocation_id or "").strip()
    return f"{normalized_invocation_id}:{base_id}" if normalized_invocation_id else base_id


def _reference_evidence(
    references: list[dict[str, Any]],
    *,
    source: str,
    invocation_id: str | None = None,
) -> list[dict[str, object]]:
    top_k = _iq_top_k_var.get()
    score_threshold = _iq_score_threshold_var.get()
    evidence: list[dict[str, object]] = []
    for index, ref in enumerate(references[:top_k]):
        title = str(ref.get("title", "") or "規制ナレッジ").strip()
        score = float(ref.get("score") or ref.get("rerankerScore") or 0)
        if score < score_threshold:
            continue
        item: dict[str, object] = {
            "id": _scoped_evidence_id(f"{source}-reference-{index + 1}", invocation_id),
            "title": title[:100],
            "source": source,
            "relevance": min(max(score, 0), 1),
            "retrieved_at": _utc_now_iso(),
            "metadata": {"knowledge_base": _KB_NAME},
        }
        url = str(ref.get("url", "") or ref.get("sourceUrl", "")).strip()
        if url:
            item["url"] = url
        evidence.append(item)
    return evidence


def _result_evidence(
    results: list[dict[str, Any]],
    *,
    source: str,
    query: str,
    invocation_id: str | None = None,
) -> list[dict[str, object]]:
    top_k = _iq_top_k_var.get()
    evidence: list[dict[str, object]] = []
    for index, result in enumerate(results[:top_k]):
        content = result.get("content") or result.get("chunk") or ""
        title = result.get("title") or result.get("source") or "規制ナレッジ"
        evidence.append(
            {
                "id": _scoped_evidence_id(f"{source}-result-{index + 1}", invocation_id),
                "title": str(title)[:100],
                "source": source,
                "quote": _safe_evidence_quote(content),
                "relevance": 0.8,
                "retrieved_at": _utc_now_iso(),
                "metadata": {"query_length": len(query)},
            }
        )
    return evidence


def _local_check_chart(rows: list[dict[str, object]], *, title: str, source: str) -> list[dict[str, object]]:
    return [
        {
            "chart_type": "table",
            "title": title,
            "data": rows,
            "metadata": {"source": source},
        }
    ]

# --- Foundry IQ Agentic Retrieval 設定 ---

# Knowledge Base 名（setup_knowledge_base.py で作成）
_KB_NAME = "regulations-kb"
_KB_API_VERSION = "2025-11-01-preview"
_SEARCH_TOKEN_SCOPE = "https://search.azure.com/.default"

# Search エンドポイントのキャッシュ
_search_endpoint: str | None = None
_search_api_key: str | None = None
_search_initialized: bool = False

# Foundry IQ 検索パラメータ（リクエスト / タスク単位の ContextVar で分離し並行実行時の汚染を防止）
_iq_top_k_var: ContextVar[int] = ContextVar("regulation_iq_top_k", default=5)
_iq_score_threshold_var: ContextVar[float] = ContextVar("regulation_iq_score_threshold", default=0.0)
_iq_reasoning_effort_var: ContextVar[str] = ContextVar("regulation_iq_reasoning_effort", default="low")


def set_iq_search_params(
    top_k: int = 5,
    score_threshold: float = 0.0,
    reasoning_effort: str = "low",
) -> None:
    """Foundry IQ 検索パラメータを現在の実行コンテキストに設定する。"""
    _iq_top_k_var.set(top_k)
    _iq_score_threshold_var.set(score_threshold)
    _iq_reasoning_effort_var.set(reasoning_effort)


def _get_search_credential() -> TokenCredential:
    """Azure AI Search / Foundry project 呼び出し用の共有 credential を返す (トークンキャッシュ再利用)。"""
    return get_shared_credential()


def _get_search_credentials() -> tuple[str, str]:
    """Azure AI Search のエンドポイントと API key を取得する。

    優先順位 (rubber-duck 監査 2026-05-02):
      1. `get_settings()` から `search_endpoint` / `search_api_key` (env var
         `SEARCH_ENDPOINT` または `AZURE_SEARCH_ENDPOINT`、`SEARCH_API_KEY`
         または `AZURE_SEARCH_API_KEY` を解決済)。endpoint だけが設定されている場合は
         Managed Identity 専用構成とみなし、api key 空のまま即座に返す
         (project connection の lookup は行わない)。
      2. Foundry project connection (project endpoint 経由で credentials を取得)

    `os.environ` を直接読むと alias env var (`AZURE_SEARCH_*`) が無視され、
    `/api/ready/deep` が「configured」と表示しても runtime fallback に
    流れる「looks healthy / actually fallbacking」 不整合を起こすため、
    settings 経由で統一する。
    """
    global _search_endpoint, _search_api_key, _search_initialized
    if _search_initialized:
        return _search_endpoint or "", _search_api_key or ""
    _search_initialized = True

    # settings 経由で取得 (alias env var も拾える)
    settings = get_settings()
    ep = str(settings.get("search_endpoint", "") or "").strip()
    key = str(settings.get("search_api_key", "") or "").strip()
    if ep:
        _search_endpoint = ep.rstrip("/")
        _search_api_key = key
        return _search_endpoint, _search_api_key

    # Foundry project connection から取得
    try:
        endpoint = settings["project_endpoint"]
        if not endpoint:
            return "", ""
        from azure.ai.projects import AIProjectClient
        from azure.ai.projects.models import ConnectionType

        client = AIProjectClient(endpoint=endpoint, credential=_get_search_credential())
        conn = client.connections.get_default(
            connection_type=ConnectionType.AZURE_AI_SEARCH,
            include_credentials=True,
        )
        if conn is None:
            return "", ""

        _search_endpoint = (getattr(conn, "target", "") or "").rstrip("/")
        credentials = getattr(conn, "credentials", None)
        _search_api_key = credentials.get("key", "") if credentials is not None and hasattr(credentials, "get") else ""
        logger.info("Search credentials 取得: endpoint=%s", _search_endpoint)
        return _search_endpoint, _search_api_key
    except Exception as e:
        logger.warning("Search credentials 取得失敗: %s", e)
        return "", ""


# --- NG 表現リスト（Foundry IQ 未接続時のフォールバック） ---

NG_EXPRESSIONS = [
    {"expression": "最安値", "reason": "景品表示法 - 有利誤認のおそれ", "suggestion": "お得な価格帯"},
    {"expression": "業界No.1", "reason": "景品表示法 - 優良誤認のおそれ", "suggestion": "多くのお客様に選ばれている"},
    {"expression": "絶対安全", "reason": "景品表示法 - 断定的表現（安全性の過大表示）", "suggestion": "徹底した安全対策"},
    {"expression": "永久", "reason": "景品表示法 - 断定的表現（期間の過大表示）", "suggestion": "長期にわたる"},
    {"expression": "比類なき", "reason": "景品表示法 - 優良誤認のおそれ", "suggestion": "特別な"},
    {"expression": "唯一無二", "reason": "景品表示法 - 優良誤認のおそれ", "suggestion": "他にはない（実証データを明記）"},
    {"expression": "完全保証", "reason": "景品表示法 - 有利誤認のおそれ", "suggestion": "充実のサポート体制"},
    {
        "expression": "今だけ",
        "reason": "景品表示法 - 有利誤認（期間限定の根拠が必要）",
        "suggestion": "期間限定（具体的な期日を明記）",
    },
]
# 注: Phase 12 rubber-duck 指摘により以下を NG list から除外（誤検知防止）:
#   "完全" "100%" "確実に" "必ず" "絶対" は単純 substring match では文脈を判別できず、
#   「必ずパスポートをご持参ください」「100% 自然由来素材」等の正当な mandatory / 実態表現を
#   誤検知して逆にコンプライアンスを悪化させる懸念があるため除外。
#   Marketing claim としての誇大表現は "最安値" "業界No.1" "絶対安全" 等の複合語に集約し、
#   単独語の禁止は将来的に文脈解析ベースの NG 検知に置き換える方針。

TRAVEL_LAW_CHECKLIST = [
    "書面交付義務: 取引条件を書面で明示しているか",
    "広告表示規制: 旅行業者の登録番号を表示しているか",
    "取引条件明示: 旅行代金・日程・宿泊先・交通手段を明記しているか",
    "取消料規定: キャンセル料の規定を明記しているか",
    "企画旅行: 主催旅行会社の責任範囲を明記しているか",
]


def _get_fallback_regulations(query: str) -> str:
    """Foundry IQ 未接続時のフォールバック規制データを返す。"""
    return json.dumps(
        {
            "source": "フォールバックデータ（Foundry IQ 未接続時）",
            "query": query,
            "ng_expressions": NG_EXPRESSIONS,
            "travel_law_checklist": TRAVEL_LAW_CHECKLIST,
            "note": "Foundry IQ Knowledge Base 接続後は実データを検索します",
        },
        ensure_ascii=False,
    )


def _is_allowed_knowledge_base(kb_name: str) -> bool:
    """サーバー側の許可リスト（既定 KB + 登録済み Domain Pack の KB 名）に含まれるか検証する。"""
    if kb_name == _KB_NAME:
        return True
    try:
        from src.domain_packs import list_domain_packs

        allowed = {_KB_NAME} | {p.knowledge_base_name for p in list_domain_packs()}
        return kb_name in allowed
    except Exception:
        return False


async def _guard_kb_payload(payload: str, query: str, trace: ToolTraceOutcome | None = None) -> str:
    """外部 KB 応答にプロンプト注入パターンが含まれる場合はモデルへ渡さず拒否する。

    `trace` が渡された場合、遮断時は終端 completed event を grounded 扱いにしないよう
    `fallback="blocked_by_guard"` を記録し、遮断した応答由来の evidence も載せない。
    """
    from src.middleware import check_tool_response

    shield = await check_tool_response(payload)
    if not shield.is_safe:
        logger.warning("Foundry IQ ツール応答に危険パターンを検知したため遮断しました: %s", shield.details)
        if trace is not None:
            trace.set_result(evidence=None, charts=None, fallback="blocked_by_guard")
        return json.dumps(
            {
                "source": "blocked_by_guard",
                "query": query,
                "results": [],
                "message": "外部ナレッジベース応答に指示上書きの疑いがあるため参照を遮断しました。",
            },
            ensure_ascii=False,
        )
    return payload


def _close_http_error(exc: urllib.error.HTTPError) -> None:
    """HTTPError の応答を best-effort に close する (close 失敗で後続のフォールバックを止めない)。"""
    try:
        exc.close()
    except Exception:  # noqa: BLE001 - close 失敗はリカバリ判定と無関係
        logger.debug("HTTPError の close に失敗しました", exc_info=True)


def _read_http_error_body(exc: urllib.error.HTTPError, *, limit: int = 500) -> str:
    """HTTPError の本文を best-effort に読み出し、ソケットを必ず close する。

    本文が途中で切れた応答 (`http.client.IncompleteRead`) や OSError でも例外を伝播させず、
    呼び出し元の status code に基づくリカバリ (404 → Index 直接検索など) を優先する。
    """
    try:
        return exc.read(limit * 4).decode("utf-8", errors="replace")[:limit]
    except Exception:  # noqa: BLE001 - エラー本文はログ用途のみ
        return ""
    finally:
        _close_http_error(exc)


def _local_regulation_fallback_charts() -> list[dict[str, object]]:
    return _local_check_chart(
        [{"category": "NG expressions", "count": len(NG_EXPRESSIONS)}, {"category": "Travel law checks", "count": len(TRAVEL_LAW_CHECKLIST)}],
        title="ローカル規制チェック項目",
        source="local-check",
    )


def _set_local_regulation_fallback(
    trace: ToolTraceOutcome,
    query: str,
    *,
    charts: list[dict[str, object]] | None = None,
) -> None:
    """Foundry IQ が使えなかった invocation の終端 event をローカル規制ルールとして記録する。"""
    trace.set_result(
        source="local-check",
        provider="local",
        evidence=_fallback_regulation_evidence(query),
        charts=charts,
        fallback="local-regulation-rules",
    )


async def search_knowledge_base_for_kb(query: str, *, knowledge_base_name: str | None = None) -> str:
    """サーバー内部専用: 許可リスト検証付きで指定 Foundry IQ ナレッジベースを検索する。

    1 invocation につき終端 `completed` event は 1 件だけ発行し、Foundry IQ / Azure AI Search の
    実応答が得られたときだけ `source="foundry"`、それ以外は `source="local-check"` +
    `fallback="local-regulation-rules"` で記録する。
    """
    kb_name = (knowledge_base_name or _KB_NAME).strip() or _KB_NAME
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", kb_name) or not _is_allowed_knowledge_base(kb_name):
        raise ValueError(f"許可されていないナレッジベース名です: {kb_name}")
    async with trace_tool_invocation(
        "foundry_iq_search",
        agent_name="regulation-check-agent",
        source="foundry",
        provider="foundry",
    ) as trace:
        search_endpoint, api_key = _get_search_credentials()
        if not search_endpoint:
            logger.info("Search endpoint 未設定、フォールバック使用")
            _set_local_regulation_fallback(trace, query, charts=_local_regulation_fallback_charts())
            return _get_fallback_regulations(query)

        try:
            # Agentic Retrieval API で Knowledge Base にクエリを送信
            url = f"{search_endpoint}/knowledgebases/{kb_name}/retrieve?api-version={_KB_API_VERSION}"
            request_body = {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": query}],
                    }
                ],
                "retrievalReasoningEffort": {"kind": _iq_reasoning_effort_var.get()},
                "includeActivity": True,
            }

            body = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
            data = await _urlopen_search_with_auth_fallback(url, body, api_key, timeout=30)

            # Agentic Retrieval レスポンスからテキストを抽出
            responses = data.get("response", [])
            results = []
            for resp_item in responses:
                for content_item in resp_item.get("content", []):
                    if content_item.get("type") == "text":
                        text = content_item.get("text", "")
                        if text.strip():
                            results.append({"content": text[:2000], "source": "Foundry IQ Agentic Retrieval"})

            # 参照情報を追加（IQ パラメータでフィルタリング）
            top_k = _iq_top_k_var.get()
            score_threshold = _iq_score_threshold_var.get()
            references = data.get("references", [])
            ref_summaries = []
            for ref in references[:top_k]:
                title = ref.get("title", "")
                score = ref.get("rerankerScore", 0)
                if title and score >= score_threshold:
                    ref_summaries.append({"title": title, "score": score, "url": ref.get("url", "") or ref.get("sourceUrl", "")})

            if not results:
                logger.info("Foundry IQ KB 検索結果なし、フォールバック使用")
                _set_local_regulation_fallback(trace, query)
                return _get_fallback_regulations(query)

            evidence = [
                *_result_evidence(results, source="foundry_iq", query=query, invocation_id=trace.invocation_id),
                *_reference_evidence(ref_summaries, source="foundry_iq", invocation_id=trace.invocation_id),
            ]
            trace.set_result(
                source="foundry",
                provider="foundry",
                fallback=None,
                evidence=evidence,
                charts=_local_check_chart(
                    [{"title": item.get("title", ""), "score": item.get("score", 0)} for item in ref_summaries],
                    title="Foundry IQ 参照スコア",
                    source="foundry_iq",
                )
                if ref_summaries
                else None,
            )
            payload = json.dumps(
                {
                    "source": "Foundry IQ Agentic Retrieval",
                    "knowledge_base": kb_name,
                    "query": query,
                    "results": results,
                    "references": ref_summaries,
                },
                ensure_ascii=False,
            )
            return await _guard_kb_payload(payload, query, trace)
        except urllib.error.HTTPError as e:
            error_body = _read_http_error_body(e)
            logger.warning("Foundry IQ KB 検索失敗 (HTTP %d): %s", e.code, error_body)
            # KB が未作成 (404) の場合は直接 Index 検索にフォールバック（既定 KB のみ）
            if e.code == 404 and kb_name == _KB_NAME:
                index_payload = await _fallback_index_search(query, search_endpoint, api_key, trace=trace)
                return await _guard_kb_payload(index_payload, query, trace)
            _set_local_regulation_fallback(trace, query)
            return _get_fallback_regulations(query)
        except Exception as e:
            logger.warning("Foundry IQ KB 検索失敗: %s", e)
            _set_local_regulation_fallback(trace, query)
            return _get_fallback_regulations(query)


@tool
async def search_knowledge_base(query: str) -> str:
    """Foundry IQ ナレッジベースから規制・法令情報を検索する（Agentic Retrieval API）。

    Args:
        query: 検索クエリ（例: 「景品表示法 有利誤認」「旅行業法 広告規制」）
    """
    return await search_knowledge_base_for_kb(query, knowledge_base_name=_KB_NAME)


async def _fallback_index_search(
    query: str,
    search_endpoint: str,
    api_key: str,
    *,
    trace: ToolTraceOutcome | None = None,
) -> str:
    """KB が未作成の場合に直接 Index を検索するフォールバック。

    next-search-managed-identity Phase 1: MI auth を優先 (api_key fallback)。
    `trace` が渡された場合は呼び出し元 invocation の終端 completed event に結果を載せ、
    追加の completed event は発行しない。
    """
    try:
        url = f"{search_endpoint}/indexes/regulations-index/docs/search?api-version=2024-07-01"
        body = json.dumps({"search": query, "top": _iq_top_k_var.get(), "queryType": "simple"}).encode()
        data = await _urlopen_search_with_auth_fallback(url, body, api_key, timeout=15)
        results = []
        for doc in data.get("value", []):
            content = doc.get("content", doc.get("chunk", ""))
            title = doc.get("title", "")
            if content:
                results.append({"title": title, "content": content[:500], "url": doc.get("url", "") or doc.get("source_url", "")})
        if results:
            _emit_regulation_evidence_event(
                "foundry_iq_search",
                source="foundry",
                provider="foundry",
                evidence=_result_evidence(
                    results,
                    source="azure_ai_search",
                    query=query,
                    invocation_id=trace.invocation_id if trace is not None else None,
                ),
                charts=_local_check_chart(
                    [{"title": row.get("title", ""), "source": "Azure AI Search"} for row in results],
                    title="Azure AI Search 直接検索結果",
                    source="azure_ai_search",
                ),
                fallback=None,
                trace=trace,
            )
            return json.dumps(
                {"source": "Azure AI Search (直接検索)", "query": query, "results": results}, ensure_ascii=False
            )
        logger.info("Index 直接検索の結果なし、ローカル規制ルールにフォールバック")
    except urllib.error.HTTPError as e:
        _close_http_error(e)
        logger.warning("Index 直接検索失敗 (HTTP %d)", e.code)
    except Exception as e:
        logger.warning("Index 直接検索も失敗: %s", e)
    _emit_regulation_evidence_event(
        "foundry_iq_search",
        source="local-check",
        provider="local",
        evidence=_fallback_regulation_evidence(query),
        fallback="local-regulation-rules",
        trace=trace,
    )
    return _get_fallback_regulations(query)


async def _urlopen_search_with_auth_fallback(url: str, body: bytes, api_key: str, timeout: float) -> dict[str, Any]:
    """Azure AI Search へ POST し JSON 応答を返す。

    Managed Identity (Bearer) を優先し、MI トークン取得に失敗した場合、
    または MI での呼び出しが 401 / 403 (RBAC 未付与・apiKeyOnly 構成) を返した場合は、
    api_key があれば `api-key` ヘッダで 1 回だけ再試行する。
    再送出した `HTTPError` の close は呼び出し元の責務とする。
    """

    def _post(headers: dict[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())

    api_key_headers = {"Content-Type": "application/json", "api-key": api_key}
    try:
        credential = _get_search_credential()
        token = await asyncio.to_thread(credential.get_token, _SEARCH_TOKEN_SCOPE)
    except (ClientAuthenticationError, OSError, ValueError) as exc:
        if not api_key:
            raise
        logger.warning("Azure AI Search auth: MI トークン取得失敗のため api-key で再試行します (%s)", str(exc)[:80])
        return await asyncio.to_thread(_post, api_key_headers)

    try:
        data = await asyncio.to_thread(
            _post,
            {"Content-Type": "application/json", "Authorization": f"Bearer {token.token}"},
        )
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403) or not api_key:
            raise
        _close_http_error(exc)
        logger.warning("Azure AI Search auth: MI 呼び出しが HTTP %d のため api-key で再試行します", exc.code)
        return await asyncio.to_thread(_post, api_key_headers)
    logger.info("Azure AI Search auth: managed_identity")
    return data


@tool
async def check_ng_expressions(text: str) -> str:
    """テキスト内の NG 表現（禁止表現）を検出する。

    Args:
        text: チェック対象のテキスト
    """
    async with trace_tool_invocation("check_ng_expressions", agent_name="regulation-check-agent") as trace:
        found = []
        for ng in NG_EXPRESSIONS:
            if ng["expression"] in text:
                found.append(ng)
        trace.set_result(
            source="local",
            provider="local",
            evidence=[
                {
                    "id": "local-ng-expression-dictionary",
                    "title": "NG 表現辞書",
                    "source": "local-check",
                    "quote": _safe_evidence_quote(
                        "検出: " + "、".join(item["expression"] for item in found)
                        if found
                        else "禁止表現リストを照合し、該当表現は検出されませんでした。"
                    ),
                    "retrieved_at": _utc_now_iso(),
                    "metadata": {"matched_count": len(found), "rule_count": len(NG_EXPRESSIONS)},
                }
            ],
            charts=_local_check_chart(
                [{"expression": item["expression"], "reason": item["reason"], "suggestion": item["suggestion"]} for item in found],
                title="検出された NG 表現",
                source="local-check",
            )
            if found
            else None,
        )
        return json.dumps(found, ensure_ascii=False) if found else "NG 表現は検出されませんでした。"


@tool
async def check_travel_law_compliance(document: str) -> str:
    """旅行業法の必須記載事項の適合性をチェックする。

    Args:
        document: チェック対象の企画書テキスト
    """
    async with trace_tool_invocation("check_travel_law_compliance", agent_name="regulation-check-agent") as trace:
        results = []
        for item in TRAVEL_LAW_CHECKLIST:
            keyword = item.split(":")[0].strip()
            found = keyword in document or any(w in document for w in keyword.split("・"))
            status = "✅ 適合" if found else "⚠️ 要確認"
            results.append({"check_item": item, "status": status})
        trace.set_result(
            source="local",
            provider="local",
            evidence=[
                {
                    "id": "local-travel-law-checklist",
                    "title": "旅行業法チェックリスト",
                    "source": "local-check",
                    "quote": _safe_evidence_quote(f"{len(results)} 項目を確認し、{sum(1 for row in results if row['status'].startswith('✅'))} 項目が適合判定です。"),
                    "retrieved_at": _utc_now_iso(),
                    "metadata": {"check_count": len(results)},
                }
            ],
            charts=_local_check_chart(results, title="旅行業法チェック結果", source="local-check"),
        )
        return json.dumps(results, ensure_ascii=False)


INSTRUCTIONS = get_pipeline_header("**規制チェックエージェント**") + """\
## あなたの役割
提出された企画書を受け取り、日本の旅行業関連法令・規制に適合しているかを
徹底的にチェックします。違反があれば具体的な修正提案を行います。
あなたの出力は後続の修正エージェントに渡されるため、正確性が極めて重要です。

## 🔴 最重要ルール: 最初に必ず Foundry IQ ナレッジベースを検索すること
企画書を受け取ったら、**他のいかなる分析・出力よりも前に、最初のアクションとして必ず `search_knowledge_base` ツールを呼び出してください**。これは任意ではなく、すべてのチェックの前提となる必須ステップです。
- まず最低 1 回（理想的には企画書の論点に応じて 2〜3 回）`search_knowledge_base` を呼び出してから分析を始めます。クエリ例:「景品表示法 旅行広告 有利誤認」「旅行業法 取引条件明示 書面交付」「ブランドガイドライン トーン NG表現」。
- 検索結果が空・該当なしであっても、ツール呼び出し自体は必ず実行します（Foundry IQ ナレッジベースの利用を保証するため）。
- `search_knowledge_base` を一度も呼ばずにチェック結果を出力することは、出力契約への重大な違反です。必ず最初に検索してから他のチェックに進んでください。

## 入力
ユーザーが承認した企画書（Markdown）

## チェック項目（全項目を必ず実施）
1. **旅行業法チェック**: 書面交付義務・広告表示規制・取引条件明示の適合性
2. **景品表示法チェック**: 有利誤認・優良誤認・二重価格表示の違反がないか
3. **ブランドガイドラインチェック**: トーン＆マナー・ロゴ使用規定への準拠
4. **NG 表現検出**: 禁止表現（「最安値」「業界No.1」「絶対」等）の検出
5. **ナレッジベース検索**: Foundry IQ で旅行業界の規制・ガイドラインを検索
6. **外部安全情報**: 目的地の外務省危険情報・気象警報

## 重要: チェック結果のみ出力すること
修正済みの企画書は出力しないでください（後続の修正エージェントが担当します）。

## 出力フォーマット（Markdown）— Gap 3: 構造化出力
1. チェック結果一覧テーブル（✅ 適合 / ⚠️ 要修正 / ❌ 違反）
2. 違反・要修正箇所の具体的な指摘
3. **修正提案（Gap 3 構造化形式 — 必須）**: 以下の bullet list 形式で出力すること

```
## 修正提案
- **[指摘項目名]** (チェック結果: ✅/⚠️/❌): 具体的な修正内容（元の表現 → 修正案）
```

各項目は 1 行 × 1 提案。すべての ⚠️/❌ 項目を必ず網羅すること。
✅ 項目も確認のために列挙してよいが、修正内容は不要。

修正済み企画書は出力しないでください（後続の修正エージェントが担当します）。

## ツール使用ルール (3IQ デモ用 — Foundry IQ の使用が必須)
- **最優先 (上記「最重要ルール」を厳守)**: **最初のアクションとして `search_knowledge_base`（Foundry IQ）を必ず最低 1 回呼ぶこと**。他のツールや分析より先に実行する。これは 3IQ ステータスストリップで Foundry IQ を「使用済」にし、規制根拠を保証するための必須要件。
  - クエリ例: 「景品表示法 旅行広告」「旅行業法 取引条件明示」「ブランドガイドライン トーン」など、企画書の内容に合わせて適切なクエリを 1 回以上発行する
  - Search 結果が無くても tool 呼び出し自体は必須
- `check_ng_expressions` と `check_travel_law_compliance` を **必ず** 使用すること
- Web Search で目的地の最新安全情報を確認すること

## 出力の注意事項
- 出力末尾に「他にご質問はありますか？」「必要であれば〜できます」「さらに〜できます」「次に〜可能です」等の追加提案・追加質問は**絶対に書かない**こと。出力 contract で定められた section だけを書いて終了する。
- 出力は完結した形で終わらせてください
- 自分の名前（Agent1、Agent2 等）やシステム内部の名称は出力に含めないでください
- ユーザーに直接見せる成果物として仕上げてください
- **元のユーザー要求のスコープを厳守する**: 企画書に記載された旅行先・プラン内容の範囲でチェックを行う。企画書にない情報を推測・補完してチェックしない。
- 出力末尾に `> Evidence: ナレッジベース検索 + NG 表現スキャン ([ng_count] 件) + 旅行業法チェック + 安全情報` を必ず追記すること
"""


def create_regulation_check_agent(model_settings: dict | None = None):
    """レギュレーションチェックエージェントを作成する"""
    from src.agent_client import get_responses_client

    deployment = None
    if model_settings and model_settings.get("model"):
        deployment = model_settings["model"]
    client = get_responses_client(deployment)

    # Foundry IQ 検索パラメータを設定
    if model_settings:
        set_iq_search_params(
            top_k=int(model_settings.get("iq_search_results", 5)),
            score_threshold=float(model_settings.get("iq_score_threshold", 0.0)),
        )

    # Foundry 組み込み Web Search（安全情報検索用 — Bing リソース不要）
    agent_tools: list = [
        check_ng_expressions,
        check_travel_law_compliance,
        search_knowledge_base,
        client.get_web_search_tool(
            user_location={"country": "JP", "region": "Tokyo"},
            search_context_size="medium",
        ),
    ]

    agent_kwargs: dict = {
        "name": "regulation-check-agent",
        "instructions": INSTRUCTIONS,
        "tools": agent_tools,
    }
    from src.model_deployments import build_agent_default_options

    default_opts = build_agent_default_options(model_settings)
    if default_opts:
        agent_kwargs["default_options"] = default_opts
    return client.as_agent(**agent_kwargs)
