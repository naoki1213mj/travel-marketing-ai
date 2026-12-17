"""チャット逐次オーケストレーションのテスト"""

import asyncio
import json
import time
import urllib.parse
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request

from src import config as config_module
from src.api import chat as chat_module


def _parse_sse(event: str) -> tuple[str, dict]:
    lines = event.strip().split("\n")
    event_name = lines[0].replace("event: ", "")
    payload = json.loads(lines[1].replace("data: ", "", 1)) if len(lines) > 1 else {}
    return event_name, payload


class TestExtractOauthConsentLink:
    """_extract_oauth_consent_link のテスト"""

    def test_prefers_camel_case_attribute(self):
        consent_request = MagicMock()
        consent_request.consentLink = " https://example.com/consent "
        consent_request.consent_link = ""

        assert chat_module._extract_oauth_consent_link(consent_request) == "https://example.com/consent"

    def test_falls_back_to_as_dict_payload(self):
        consent_request = MagicMock()
        consent_request.consentLink = ""
        consent_request.consent_link = ""
        consent_request.as_dict.return_value = {"auth_uri": "https://example.com/auth"}

        assert chat_module._extract_oauth_consent_link(consent_request) == "https://example.com/auth"


class TestExtractTerminalToolEvents:
    """_extract_terminal_tool_events のテスト"""

    def test_keeps_error_message_containing_data_prefix(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.TOOL_EVENT,
            {
                "tool": "foundry_prompt_agent",
                "status": "failed",
                "error_message": "OpenAI rejected request: Invalid data: field is required",
            },
        )

        matched = chat_module._extract_terminal_tool_events(
            [event],
            tool_names={"foundry_prompt_agent"},
            statuses={"failed"},
        )

        assert matched == [event]
        _, payload = _parse_sse(matched[0])
        assert payload["error_message"] == "OpenAI rejected request: Invalid data: field is required"


class TestWorkIqFoundryRuntimeHelpers:
    """Foundry Work IQ runtime の出力検出と UI metadata のテスト。"""

    def test_extract_mcp_calls_handles_mapping_outputs(self) -> None:
        """OpenAI SDK が dict 形状を返しても MCP call を検出する。"""
        result = SimpleNamespace(
            output=[
                {"type": "mcp_list_tools", "server_label": "mcp_M365Copilot"},
                {
                    "type": "run_summary",
                    "output": [
                        {
                            "type": "mcp_call",
                            "server_label": "mcp_M365Copilot",
                            "status": "completed",
                        }
                    ],
                },
            ]
        )

        calls = chat_module._extract_mcp_calls(result, server_label="mcp_M365Copilot")

        assert len(calls) == 1
        assert chat_module._is_successful_mcp_call(calls[0]) is True

    def test_extract_mcp_calls_accepts_new_and_legacy_work_iq_labels(self) -> None:
        """WorkIQMCP 移行中は新旧 server_label のどちらも Work IQ 実行として扱う。"""
        result = SimpleNamespace(
            output=[
                {"type": "mcp_call", "server_label": "WorkIQMCP", "status": "completed"},
                {"type": "mcp_call", "server_label": "mcp_M365Copilot", "status": "completed"},
                {"type": "mcp_call", "server_label": "other", "status": "completed"},
            ]
        )

        calls = chat_module._extract_mcp_calls(result, server_labels=chat_module._WORK_IQ_MCP_SERVER_LABELS)

        assert [_call["server_label"] for _call in calls] == ["WorkIQMCP", "mcp_M365Copilot"]

    def test_failed_mcp_call_is_not_successful(self) -> None:
        """MCP call の raw error は成功判定にも UI message にも使わない。"""
        failed_call = {
            "type": "mcp_call",
            "server_label": "mcp_M365Copilot",
            "status": "failed",
            "error": "Confidential workplace snippet: customer renewal details",
        }

        assert chat_module._is_successful_mcp_call(failed_call) is False
        assert chat_module._summarize_mcp_call_failure(failed_call) == "MCP call returned an upstream error."
        assert "Confidential" not in chat_module._summarize_mcp_call_failure(failed_call)

    def test_failed_mcp_call_handles_structured_error_without_leaking(self) -> None:
        """Preview SDK が error を dict で返しても SSE stream を落とさず汎用メッセージにする。"""
        failed_call = {
            "type": "mcp_call",
            "server_label": "WorkIQMCP",
            "status": "failed",
            "error": {"message": "Confidential workplace snippet"},
        }

        assert chat_module._is_successful_mcp_call(failed_call) is False
        assert chat_module._summarize_mcp_call_failure(failed_call) == "MCP call returned an upstream error."
        assert "Confidential" not in chat_module._summarize_mcp_call_failure(failed_call)

    def test_foundry_workiq_source_metadata_includes_safe_preview_marker(self) -> None:
        """Foundry MCP 経路でも UI が実行済みと分かる非機密 summary を保存する。"""
        session = {
            "enabled": True,
            "source_scope": ["emails", "teams_chats"],
            "auth_mode": "anonymous",
            "owner_oid": "",
            "owner_tid": "",
            "owner_upn": "",
        }

        metadata = chat_module._build_foundry_workiq_source_metadata(session)

        assert metadata == [
            {
                "source": "emails",
                "label": "メール",
                "status": "connector_used",
                "summary": "「メール」は Foundry Work IQ MCP connector 経由で確認しました（件数・原文プレビューは表示しません）。",
            },
            {
                "source": "teams_chats",
                "label": "Teams チャット",
                "status": "connector_used",
                "summary": "「Teams チャット」は Foundry Work IQ MCP connector 経由で確認しました（件数・原文プレビューは表示しません）。",
            },
        ]
        assert session["brief_source_metadata"] == metadata

    def test_workiq_not_used_and_call_failed_are_graph_fallback_candidates(self) -> None:
        """Foundry MCP が呼ばれない/失敗した場合は graph_prefetch fallback 対象にする。"""
        for error_code in ("WORKIQ_NOT_USED", "WORKIQ_CALL_FAILED"):
            event = chat_module.format_sse(
                chat_module.SSEEventType.TOOL_EVENT,
                {
                    "tool": "workiq_foundry_tool",
                    "status": "failed",
                    "error_code": error_code,
                },
            )

            assert chat_module._should_retry_marketing_plan_with_graph_prefetch(
                {"success": False, "events": [event]}
            ) is True


class TestSSEEventPersistenceParsing:
    """SSE イベント保存用 parser の後方互換テスト"""

    def test_record_sse_event_preserves_data_prefix_inside_json_strings(self) -> None:
        collected: list[dict] = []
        event = chat_module.format_sse(
            chat_module.SSEEventType.TOOL_EVENT,
            {
                "tool": "foundry_prompt_agent",
                "status": "failed",
                "error_message": "OpenAI rejected request: Invalid data: field is required",
            },
        )

        chat_module._record_sse_event(collected, event, 0.0)

        assert collected[0]["data"]["error_message"] == "OpenAI rejected request: Invalid data: field is required"

    def test_sse_to_event_dict_preserves_data_prefix_inside_json_strings(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.ERROR,
            {"message": "Invalid data: field is required", "code": "BAD_PAYLOAD"},
        )

        converted = chat_module._sse_to_event_dict(event)

        assert converted is not None
        assert converted["data"]["message"] == "Invalid data: field is required"

    def test_sse_to_event_dict_adds_background_version(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.TEXT,
            {"content": "品質レビュー", "agent": "quality-review-agent"},
        )

        converted = chat_module._sse_to_event_dict(event, background_update=True, artifact_version=2)

        assert converted == {
            "event": chat_module.SSEEventType.TEXT.value,
            "data": {
                "content": "品質レビュー",
                "agent": "quality-review-agent",
                "background_update": True,
                "version": 2,
            },
        }


class TestNormalizeModelSettings:
    """_normalize_model_settings のテスト"""

    def test_resolves_configured_gpt55_deployment_and_supported_image_settings(self, monkeypatch) -> None:
        """GPT-5.5 は設定済み deployment 名へ解決して残す。"""
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.services.ai.azure.com/api/projects/demo")
        monkeypatch.setenv("ENABLE_GPT_55", "true")
        monkeypatch.setenv("GPT_55_DEPLOYMENT_NAME", "gpt-5-5-prod")

        normalized = chat_module._normalize_model_settings(
            {
                "model": "gpt-5.5",
                "temperature": 0.4,
                "max_tokens": 4096,
                "top_p": 0.9,
                "iq_search_results": 8,
                "iq_score_threshold": 0.25,
                "image_settings": {
                    "image_model": "gpt-image-2",
                    "image_quality": "high",
                    "image_width": 1024,
                    "image_height": 1024,
                    "unexpected": "ignored",
                },
                "unexpected": "ignored",
            }
        )

        assert normalized == {
            "model": "gpt-5-5-prod",
            "temperature": 0.4,
            "max_tokens": 4096,
            "top_p": 0.9,
            "iq_search_results": 8,
            "iq_score_threshold": 0.25,
            "image_settings": {
                "image_model": "gpt-image-2",
                "image_quality": "high",
                "image_width": 1024,
                "image_height": 1024,
            },
        }

    def test_resolves_configured_model_router_deployment(self, monkeypatch) -> None:
        """Model Router は明示有効化時だけ deployment として受け付ける。"""
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.services.ai.azure.com/api/projects/demo")
        monkeypatch.setenv("ENABLE_MODEL_ROUTER", "true")
        monkeypatch.setenv("MODEL_ROUTER_DEPLOYMENT_NAME", "router-prod")

        normalized = chat_module._normalize_model_settings({"model": "model-router"})

        assert normalized == {"model": "router-prod"}

    def test_rejects_unavailable_optional_model(self, monkeypatch) -> None:
        """未設定の optional model は明示的な MODEL_DEPLOYMENT_UNAVAILABLE にする。"""
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
        monkeypatch.delenv("FOUNDRY_PROJECT_ENDPOINT", raising=False)
        monkeypatch.delenv("ENABLE_GPT_55", raising=False)
        monkeypatch.delenv("GPT_55_AVAILABLE", raising=False)
        monkeypatch.delenv("GPT_55_DEPLOYMENT_NAME", raising=False)
        monkeypatch.delenv("GPT_5_5_DEPLOYMENT_NAME", raising=False)

        with pytest.raises(chat_module.ModelDeploymentUnavailableError):
            chat_module._normalize_model_settings({"model": "gpt-5.5"})


# --- _extract_result_text テスト ---


class TestExtractResultText:
    """_extract_result_text のテスト"""

    def test_none_returns_empty(self):
        assert chat_module._extract_result_text(None) == ""

    def test_direct_message_text(self):
        """message.contents[].text からテキストを取得できること"""
        content = MagicMock()
        content.text = "直接テキスト"
        result = MagicMock()
        result.contents = [content]
        assert chat_module._extract_result_text(result) == "直接テキスト"

    def test_fallback_to_get_outputs(self):
        """contents がない場合 get_outputs() から取得"""
        inner_content = MagicMock()
        inner_content.text = "出力テキスト"
        inner_msg = MagicMock()
        inner_msg.contents = [inner_content]

        result = MagicMock()
        result.contents = None
        result.get_outputs.return_value = [[inner_msg]]
        assert chat_module._extract_result_text(result) == "出力テキスト"

    def test_fallback_to_str(self):
        """get_outputs も空の場合 str(result) にフォールバック"""
        result = MagicMock()
        result.contents = None
        result.get_outputs.return_value = []
        result.__str__ = lambda self: "fallback string"
        assert chat_module._extract_result_text(result) == "fallback string"

    def test_get_outputs_raises_exception(self):
        """get_outputs() が例外を投げた場合"""
        result = MagicMock()
        result.contents = None
        result.get_outputs.side_effect = RuntimeError("broken")
        result.__str__ = lambda self: "error fallback"
        assert chat_module._extract_result_text(result) == "error fallback"

    def test_multiple_messages_returns_last(self):
        """複数 message の場合、最後の非空テキストを返す"""
        c1 = MagicMock()
        c1.text = "第1メッセージ"
        msg1 = MagicMock()
        msg1.contents = [c1]

        c2 = MagicMock()
        c2.text = "第2メッセージ"
        msg2 = MagicMock()
        msg2.contents = [c2]

        result = MagicMock()
        result.contents = None
        result.get_outputs.return_value = [msg1, msg2]
        assert chat_module._extract_result_text(result) == "第2メッセージ"

    def test_output_text_strips_foundry_citation_markers(self):
        """Foundry/Web Search citation marker はユーザー表示前に除去する"""
        result = MagicMock()
        result.output_text = "需要が高い。 \ue200cite\ue202turn0search0\ue201"

        assert chat_module._extract_result_text(result) == "需要が高い。"

    def test_message_text_strips_multiple_foundry_citation_markers(self):
        """複数 citation marker もまとめて除去する"""
        content = MagicMock()
        content.text = "市場は拡大中。 \ue200cite\ue202turn0search0, turn0search1\ue201"
        result = MagicMock()
        result.contents = [content]

        assert chat_module._extract_result_text(result) == "市場は拡大中。"


class TestWebSearchEvidence:
    """Web Search citation の evidence 変換テスト"""

    def test_extract_web_search_evidence_from_url_annotations(self):
        annotation = SimpleNamespace(type="url_citation", url="https://example.com/safety", title="Safety report")
        content = SimpleNamespace(annotations=[annotation])
        result = SimpleNamespace(output=[SimpleNamespace(content=[content])])

        evidence = chat_module._extract_web_search_evidence(result, "安全情報を確認しました。")

        assert evidence == [
            {
                "id": "web-search-1",
                "title": "Safety report",
                "source": "web",
                "url": "https://example.com/safety",
                "relevance": 0.75,
                "metadata": {"provider": "foundry_web_search"},
            }
        ]

    def test_extract_web_search_evidence_falls_back_to_summary(self):
        evidence = chat_module._extract_web_search_evidence(SimpleNamespace(output=[]), "市場トレンドを確認しました。")

        assert evidence[0]["source"] == "web"
        assert evidence[0]["quote"] == "市場トレンドを確認しました。"


class TestTokenUsageMetrics:
    """token usage と概算コストの抽出テスト"""

    def test_extracts_responses_api_usage_aliases(self) -> None:
        result = SimpleNamespace(usage={"input_tokens": "120", "output_tokens": 30})

        usage = chat_module._extract_token_usage(result)

        assert usage == {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}
        assert chat_module._extract_total_tokens(result) == 150

    def test_extracts_nested_output_usage_without_text_content(self) -> None:
        output = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15))
        result = SimpleNamespace(get_outputs=lambda: [[output]])

        assert chat_module._extract_token_usage(result) == {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        }

    def test_estimated_cost_requires_enable_cost_metrics(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.setenv("MODEL_NAME", "gpt-5-4-mini")
        monkeypatch.delenv("ENABLE_COST_METRICS", raising=False)
        usage: chat_module.TokenUsage = {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}

        assert chat_module._estimate_cost_usd(usage) is None

        monkeypatch.setenv("ENABLE_COST_METRICS", "true")
        assert chat_module._estimate_cost_usd(usage) == 0.00125

    def test_build_done_metrics_adds_agent_metrics_additively(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.setenv("ENABLE_COST_METRICS", "true")
        metrics = chat_module._build_done_metrics(
            latency_seconds=2.5,
            tool_calls=3,
            total_tokens=30,
            prompt_tokens=10,
            completion_tokens=20,
            agent_metrics={
                "marketing-plan-agent": {
                    "latency_seconds": 1.2,
                    "total_tokens": 30,
                    "prompt_tokens": 10,
                    "completion_tokens": 20,
                    "estimated_cost_usd": 0.002,
                }
            },
        )

        assert metrics["latency_seconds"] == 2.5
        assert metrics["total_tokens"] == 30
        assert metrics["prompt_tokens"] == 10
        assert metrics["agent_latencies"] == {"marketing-plan-agent": 1.2}
        assert metrics["agent_tokens"] == {"marketing-plan-agent": 30}
        assert metrics["estimated_cost_usd"] == 0.002

    def test_build_done_metrics_omits_agent_metrics_when_flag_disabled(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
        monkeypatch.delenv("ENABLE_COST_METRICS", raising=False)

        metrics = chat_module._build_done_metrics(
            latency_seconds=2.5,
            tool_calls=3,
            total_tokens=30,
            agent_metrics={
                "marketing-plan-agent": {
                    "latency_seconds": 1.2,
                    "total_tokens": 30,
                    "estimated_cost_usd": 0.002,
                }
            },
        )

        assert "agent_latencies" not in metrics
        assert "estimated_cost_usd" not in metrics


class TestExtractLatestEvaluationResult:
    """_extract_latest_evaluation_result のテスト"""

    def test_ignores_malformed_version_during_evaluation_rerun(self) -> None:
        conversation = {
            "messages": [
                {
                    "event": "evaluation_result",
                    "data": {"version": "draft", "result": {"builtin": {"relevance": {"score": 1}}}},
                },
                {
                    "event": "evaluation_result",
                    "data": {"version": 2, "result": {"builtin": {"relevance": {"score": 4}}}},
                },
            ]
        }

        result = chat_module._extract_latest_evaluation_result(conversation, artifact_version=2)

        assert result == {"builtin": {"relevance": {"score": 4}}}


# --- _extract_brochure_html テスト ---


class TestExtractBrochureHtml:
    """_extract_brochure_html のテスト"""

    def test_code_block_html(self):
        text = "```html\n<html><body>Hello</body></html>\n```"
        result = chat_module._extract_brochure_html(text)
        assert result is not None
        assert result.startswith("<html>")

    def test_code_block_html_case_insensitive(self):
        text = "```HTML\n<div>content</div>\n```"
        result = chat_module._extract_brochure_html(text)
        assert result is not None

    def test_doctype_html_fallback(self):
        text = "Some text before\n<!DOCTYPE html>\n<html><body>Content</body></html>"
        result = chat_module._extract_brochure_html(text)
        assert result is not None
        assert result.startswith("<!DOCTYPE html>")

    def test_html_tag_fallback(self):
        text = 'Prefix text\n<html lang="ja"><body>コンテンツ</body></html>'
        result = chat_module._extract_brochure_html(text)
        assert result is not None
        assert '<html lang="ja">' in result

    def test_no_html_returns_none(self):
        text = "This is just plain text without any HTML"
        result = chat_module._extract_brochure_html(text)
        assert result is None

    def test_empty_string_returns_none(self):
        result = chat_module._extract_brochure_html("")
        assert result is None


class TestExtractPlanSummary:
    """_extract_plan_summary のテスト"""

    def test_skips_reference_lines_and_headings(self):
        markdown = """[参考パンフレット: C:/tmp/ref.pdf]
## タイトル
春の北海道絶景ツアー
## キャッチコピー
雪景色と温泉を満喫
## プラン概要
美食と雪遊びを楽しむ旅
"""

        result = chat_module._extract_plan_summary(markdown)

        assert "参考パンフレット" not in result
        assert "タイトル" not in result
        assert result.startswith("春の北海道絶景ツアー。雪景色と温泉を満喫")


class TestMarketingPlanRuntimeSettings:
    """marketing-plan-agent runtime selector のテスト"""

    def test_resolve_runtime_defaults_to_foundry_preprovisioned(self, monkeypatch) -> None:
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"marketing_plan_runtime": "foundry_preprovisioned"})
        assert chat_module._resolve_marketing_plan_runtime(None) == "foundry_preprovisioned"

    def test_resolve_runtime_request_override_wins(self, monkeypatch) -> None:
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"marketing_plan_runtime": "foundry_preprovisioned"})
        assert (
            chat_module._resolve_marketing_plan_runtime({"marketing_plan_runtime": "legacy"})
            == "legacy"
        )

    def test_resolve_runtime_accepts_foundry_prompt_alias(self, monkeypatch) -> None:
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"marketing_plan_runtime": "foundry_prompt"})
        assert chat_module._resolve_marketing_plan_runtime(None) == "foundry_preprovisioned"

    def test_build_effective_workflow_settings_includes_runtime(self, monkeypatch) -> None:
        monkeypatch.setattr(
            chat_module,
            "get_settings",
            lambda: {"marketing_plan_runtime": "foundry_preprovisioned", "work_iq_runtime": "foundry_tool"},
        )
        assert chat_module._build_effective_workflow_settings(
            {
                "manager_approval_enabled": True,
                "manager_email": "manager@example.com",
            }
        ) == {
            "manager_approval_enabled": True,
            "manager_email": "manager@example.com",
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
            "data_search_runtime": "foundry_preprovisioned",
        }

    def test_parse_saved_workflow_settings_keeps_backward_compatibility(self) -> None:
        assert chat_module._parse_saved_workflow_settings(
            {
                "manager_approval_enabled": True,
                "manager_email": "manager@example.com",
            }
        ) == {
            "manager_approval_enabled": True,
            "manager_email": "manager@example.com",
        }

    def test_resolve_work_iq_runtime_defaults_to_foundry_tool(self, monkeypatch) -> None:
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"work_iq_runtime": "foundry_tool"})
        assert chat_module._resolve_work_iq_runtime(None) == "foundry_tool"

    def test_resolve_work_iq_timeout_seconds_caps_foundry_timeout(self, monkeypatch) -> None:
        """env で大きすぎる timeout 値が来ても 200 秒で頭打ちにする。"""
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"work_iq_timeout_seconds": "300"})
        assert chat_module._resolve_work_iq_timeout_seconds() == 200.0

    def test_resolve_work_iq_timeout_seconds_falls_back_to_default_when_unparseable(self, monkeypatch) -> None:
        """env 値が数値でない場合は安全側の既定 200 秒を返す。"""
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"work_iq_timeout_seconds": "not-a-number"})
        assert chat_module._resolve_work_iq_timeout_seconds() == 200.0

    def test_resolve_work_iq_timeout_seconds_falls_back_to_default_when_zero_or_negative(self, monkeypatch) -> None:
        """env 値が 0 以下なら既定 200 秒に戻す。"""
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"work_iq_timeout_seconds": "0"})
        assert chat_module._resolve_work_iq_timeout_seconds() == 200.0

    def test_resolve_work_iq_timeout_seconds_honors_lower_value(self, monkeypatch) -> None:
        """cap 未満の env 値は尊重する。"""
        monkeypatch.setattr(chat_module, "get_settings", lambda: {"work_iq_timeout_seconds": "30"})
        assert chat_module._resolve_work_iq_timeout_seconds() == 30.0

    def test_foundry_work_iq_not_used_can_fall_back_to_graph_prefetch(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.TOOL_EVENT,
            {
                "tool": "workiq_foundry_tool",
                "status": "failed",
                "error_code": "WORKIQ_NOT_USED",
            },
        )
        assert chat_module._should_retry_marketing_plan_with_graph_prefetch(
            {"success": False, "events": [event]}
        ) is True

    def test_foundry_work_iq_obo_auth_failure_can_fall_back_to_graph_prefetch(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.TOOL_EVENT,
            {
                "tool": "workiq_foundry_tool",
                "status": "auth_required",
                "error_code": "WORKIQ_OBO_TOKEN_FAILED",
            },
        )
        assert chat_module._should_retry_marketing_plan_with_graph_prefetch(
            {"success": False, "events": [event]}
        ) is True

    def test_foundry_work_iq_timeout_can_fall_back_to_graph_prefetch(self) -> None:
        event = chat_module.format_sse(
            chat_module.SSEEventType.TOOL_EVENT,
            {
                "tool": "workiq_foundry_tool",
                "status": "timeout",
                "error_code": "WORKIQ_TIMEOUT",
            },
        )
        assert chat_module._should_retry_marketing_plan_with_graph_prefetch(
            {"success": False, "events": [event]}
        ) is True

    def test_build_effective_workflow_settings_rejects_legacy_foundry_tool_combo(self, monkeypatch) -> None:
        monkeypatch.setattr(
            chat_module,
            "get_settings",
            lambda: {"marketing_plan_runtime": "legacy", "work_iq_runtime": "foundry_tool"},
        )
        with pytest.raises(ValueError, match="work_iq_runtime=foundry_tool"):
            chat_module._build_effective_workflow_settings(
                {
                    "manager_approval_enabled": False,
                    "manager_email": "",
                }
            )

    def test_build_effective_workflow_settings_ignores_foundry_tool_when_work_iq_off(self, monkeypatch) -> None:
        """Work IQ OFF では foundry_tool 既定値を legacy runtime の妨げにしない。"""
        monkeypatch.setattr(
            chat_module,
            "get_settings",
            lambda: {"marketing_plan_runtime": "legacy", "work_iq_runtime": "foundry_tool"},
        )

        assert chat_module._build_effective_workflow_settings(
            {
                "manager_approval_enabled": False,
                "manager_email": "",
            },
            work_iq_enabled=False,
        ) == {
            "manager_approval_enabled": False,
            "manager_email": "",
            "marketing_plan_runtime": "legacy",
            "work_iq_runtime": "graph_prefetch",
            "data_search_runtime": "foundry_preprovisioned",
        }


@pytest.mark.asyncio
async def test_execute_agent_uses_legacy_marketing_agent_when_work_iq_is_off(monkeypatch) -> None:
    """Work IQ OFF では Work IQ 付き Prompt Agent を避けて legacy 経路を使う。"""

    captured: dict[str, object] = {}

    class _FakeLegacyAgent:
        async def run(self, user_input: str):
            captured["legacy_user_input"] = user_input
            return SimpleNamespace(output_text="legacy output")

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        captured["legacy_model_settings"] = model_settings
        return _FakeLegacyAgent()

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise AssertionError("Foundry prompt agent should not run when Work IQ is off")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)

    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="沖縄プラン",
        conversation_id="conv-foundry-no-workiq",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={"marketing_plan_runtime": "foundry_preprovisioned"},
        work_iq_access_token="",
    )

    assert outcome["success"] is True
    assert outcome["text"] == "legacy output"
    assert captured == {
        "legacy_user_input": "沖縄プラン",
        "legacy_model_settings": {"model": "gpt-5-4-mini"},
    }
    parsed = [_parse_sse(event) for event in outcome["events"]]
    assert any(
        event_name == chat_module.SSEEventType.AGENT_PROGRESS
        and payload.get("agent") == "marketing-plan-agent"
        and payload.get("status") == "completed"
        for event_name, payload in parsed
    )
    assert not any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") in {"foundry_prompt_agent", "workiq_foundry_tool"}
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_execute_agent_brochure_timeout_returns_fallback(monkeypatch) -> None:
    """ブローシャ生成が長時間化しても bounded fallback で SSE を完了する。"""

    class _SlowBrochureAgent:
        async def run(self, user_input: str):
            del user_input
            await asyncio.sleep(1)
            return SimpleNamespace(output_text="<html><body>too late</body></html>")

    def fake_create_brochure_agent(model_settings: dict | None = None):
        del model_settings
        return _SlowBrochureAgent()

    monkeypatch.setattr(chat_module, "_BROCHURE_AGENT_MAX_WAIT_SECONDS", 0.01)
    monkeypatch.setattr("src.agents.create_brochure_gen_agent", fake_create_brochure_agent)

    outcome = await chat_module._execute_agent(
        agent_name="brochure-gen-agent",
        agent_step=5,
        user_input="# テスト旅行プラン\n規制チェック済みの企画書本文",
        conversation_id="conv-brochure-timeout",
        model_settings={"model": "gpt-5-4-mini"},
        include_done=True,
    )

    parsed = [_parse_sse(event) for event in outcome["events"]]

    assert outcome["success"] is True
    assert "フォールバック生成" in outcome["text"]
    assert any(
        event_name == chat_module.SSEEventType.AGENT_PROGRESS
        and payload.get("agent") == "brochure-gen-agent"
        and payload.get("status") == "completed"
        for event_name, payload in parsed
    )
    assert parsed[-1][0] == chat_module.SSEEventType.DONE


@pytest.mark.asyncio
async def test_execute_agent_does_not_fallback_when_work_iq_token_is_missing(monkeypatch) -> None:
    """Work IQ ON の delegated token 欠落は legacy fallback で隠さない。"""

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        del model_settings
        raise AssertionError("Legacy marketing agent should not run when Work IQ auth is missing")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise ValueError("Work IQ is enabled for the Foundry marketing-plan path, but no delegated access token was supplied.")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)

    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="沖縄プラン",
        conversation_id="conv-workiq-missing-token",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        work_iq_session={"enabled": True, "source_scope": ["emails"]},
        work_iq_access_token="",
    )

    assert outcome["success"] is False
    parsed = [_parse_sse(event) for event in outcome["events"]]
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and "no delegated access token" in str(payload.get("error_message", ""))
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_execute_agent_maps_foundry_work_iq_obo_failure_to_auth_required(monkeypatch) -> None:
    """Foundry Work IQ OBO 失敗は汎用 Agent エラーではなく再サインイン要求にする。"""

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        del model_settings
        raise AssertionError("Legacy marketing agent should not run for Work IQ OBO failures")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise RuntimeError(
            "Error code: 400 - {'error': {'message': 'Failed to fetch access token. "
            'Status: BadRequest. Details: "ARA OBO token request failed with status BadRequest", '
            "'code': 'tool_user_error'}}"
        )

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)

    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="沖縄プラン",
        conversation_id="conv-workiq-obo-failure",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        work_iq_session={"enabled": True, "source_scope": ["emails"]},
        work_iq_access_token="delegated-token",
    )

    assert outcome["success"] is False
    parsed = [_parse_sse(event) for event in outcome["events"]]
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "auth_required"
        and payload.get("error_code") == "WORKIQ_OBO_TOKEN_FAILED"
        for event_name, payload in parsed
    )
    assert any(
        event_name == chat_module.SSEEventType.ERROR and payload.get("code") == "WORKIQ_AUTH_REQUIRED"
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_execute_agent_maps_foundry_work_iq_timeout_to_unavailable(monkeypatch) -> None:
    """Foundry Work IQ timeout は汎用 Agent エラーではなく Work IQ timeout にする。"""

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        del model_settings
        raise AssertionError("Legacy marketing agent should not run for Work IQ timeout failures")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise TimeoutError("Foundry Work IQ connector timed out after 95s")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)

    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="沖縄プラン",
        conversation_id="conv-workiq-timeout",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        work_iq_session={"enabled": True, "source_scope": ["emails"]},
        work_iq_access_token="delegated-token",
    )

    assert outcome["success"] is False
    parsed = [_parse_sse(event) for event in outcome["events"]]
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "timeout"
        and payload.get("error_code") == "WORKIQ_TIMEOUT"
        for event_name, payload in parsed
    )
    # 実際の timeout 値 (例: "after 95s") を SSE に転送し、UI で原因が分かるようにする。
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "timeout"
        and "after 95s" in str(payload.get("error_message", ""))
        for event_name, payload in parsed
    )
    assert any(
        event_name == chat_module.SSEEventType.ERROR and payload.get("code") == "WORKIQ_UNAVAILABLE"
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_execute_agent_times_out_blocking_foundry_work_iq_call(monkeypatch) -> None:
    """停止不能な Foundry Work IQ 呼び出しでも SSE 応答は timeout で戻す。"""

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        del model_settings
        raise AssertionError("Legacy marketing agent should not run for Work IQ timeout failures")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        time.sleep(0.2)
        return SimpleNamespace(output_text="late response")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)
    monkeypatch.setattr(chat_module, "_resolve_work_iq_timeout_seconds", lambda: 0.01)

    start = time.monotonic()
    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="沖縄プラン",
        conversation_id="conv-workiq-blocking-timeout",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        work_iq_session={"enabled": True, "source_scope": ["emails"]},
        work_iq_access_token="delegated-token",
    )

    assert time.monotonic() - start < 0.15
    assert outcome["success"] is False
    parsed = [_parse_sse(event) for event in outcome["events"]]
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "timeout"
        and payload.get("error_code") == "WORKIQ_TIMEOUT"
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_execute_agent_falls_back_to_legacy_when_foundry_prompt_agent_is_unavailable(monkeypatch) -> None:
    """Foundry Agent 未作成時は Agent Framework 経路へ 1 回だけフォールバックする。"""

    captured: dict[str, object] = {"foundry_calls": 0, "legacy_calls": 0}

    class _FakeLegacyAgent:
        async def run(self, user_input: str):
            captured["legacy_calls"] += 1
            captured["legacy_user_input"] = user_input
            return SimpleNamespace(output_text="legacy fallback output")

    def fake_create_marketing_plan_agent(model_settings: dict | None = None):
        captured["legacy_model_settings"] = model_settings
        return _FakeLegacyAgent()

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        captured["foundry_calls"] += 1
        raise ValueError("marketing-plan Foundry Agent が未作成です")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", fake_create_marketing_plan_agent)
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)

    outcome = await chat_module._execute_agent(
        agent_name="marketing-plan-agent",
        agent_step=2,
        user_input="北海道プラン",
        conversation_id="conv-foundry-fallback",
        model_settings={"model": "gpt-5-4-mini"},
        workflow_settings={"marketing_plan_runtime": "foundry_preprovisioned"},
        work_iq_session={"enabled": True, "source_scope": ["emails"]},
        work_iq_access_token="delegated-token",
    )

    assert outcome["success"] is True
    assert outcome["text"] == "legacy fallback output"
    assert captured == {
        "foundry_calls": 1,
        "legacy_calls": 1,
        "legacy_user_input": "北海道プラン",
        "legacy_model_settings": {"model": "gpt-5-4-mini"},
    }


# --- _extract_inline_images テスト ---


class TestExtractInlineImages:
    """_extract_inline_images のテスト"""

    def test_data_uri_images(self):
        html = '<html><body><img src="data:image/png;base64,abc123" alt="Test" /></body></html>'
        images = chat_module._extract_inline_images(html)
        assert len(images) == 1
        assert images[0]["url"] == "data:image/png;base64,abc123"
        assert images[0]["alt"] == "Test"

    def test_no_images(self):
        html = "<html><body><p>No images</p></body></html>"
        images = chat_module._extract_inline_images(html)
        assert images == []

    def test_non_data_uri_images_ignored(self):
        html = '<img src="https://example.com/image.png" alt="External" />'
        images = chat_module._extract_inline_images(html)
        assert images == []

    def test_multiple_images(self):
        html = (
            '<img src="data:image/png;base64,aaa" alt="First" /><img src="data:image/jpeg;base64,bbb" alt="Second" />'
        )
        images = chat_module._extract_inline_images(html)
        assert len(images) == 2

    def test_missing_alt_uses_default(self):
        html = '<img src="data:image/png;base64,abc" />'
        images = chat_module._extract_inline_images(html)
        assert images[0]["alt"] == "Generated image"


# --- _extract_code_interpreter_images テスト ---


class TestExtractCodeInterpreterImages:
    """_extract_code_interpreter_images のテスト"""

    def test_no_get_outputs(self):
        """get_outputs が無い場合は空リスト"""
        result = MagicMock(spec=[])
        images = chat_module._extract_code_interpreter_images(result)
        assert images == []

    def test_get_outputs_raises_exception(self):
        result = MagicMock()
        result.get_outputs.side_effect = RuntimeError("error")
        images = chat_module._extract_code_interpreter_images(result)
        assert images == []

    def test_code_interpreter_with_base64_image(self):
        """base64 画像データを含む code_interpreter_call"""
        image_obj = MagicMock()
        image_obj.data = "base64data"
        image_obj.b64_json = ""
        image_obj.file_id = ""

        ci_out = MagicMock()
        ci_out.type = "image"
        ci_out.image = image_obj

        ci_result = MagicMock()
        ci_result.outputs = [ci_out]

        item = MagicMock()
        item.type = "code_interpreter_call"
        item.code_interpreter = ci_result

        result = MagicMock()
        result.get_outputs.return_value = [item]

        images = chat_module._extract_code_interpreter_images(result)
        assert len(images) == 1
        assert images[0]["url"].startswith("data:image/png;base64,")

    def test_non_code_interpreter_items_skipped(self):
        """code_interpreter_call 以外のアイテムは無視"""
        item = MagicMock()
        item.type = "text"

        result = MagicMock()
        result.get_outputs.return_value = [item]

        images = chat_module._extract_code_interpreter_images(result)
        assert images == []

    def test_nested_list_outputs(self):
        """get_outputs がリストのリストを返す場合"""
        item = MagicMock()
        item.type = "text"

        result = MagicMock()
        result.get_outputs.return_value = [[item]]

        images = chat_module._extract_code_interpreter_images(result)
        assert images == []


# --- _is_approval_response テスト ---


class TestIsApprovalResponse:
    """_is_approval_response のテスト"""

    @pytest.mark.parametrize(
        "text",
        [
            "承認",
            "了承",
            "進めて",
            "批准",
            "同意",
            "approve",
            "approved",
            "ok",
            "yes",
            "go",
            "  承認  ",
            "APPROVE",
            "OK",
        ],
    )
    def test_approval_keywords(self, text):
        assert chat_module._is_approval_response(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "キャッチコピーを修正して",
            "もっと詳しく",
            "却下",
            "no",
            "",
        ],
    )
    def test_non_approval_keywords(self, text):
        assert chat_module._is_approval_response(text) is False


# --- _build_marketing_plan_prompt テスト ---


class TestBuildMarketingPlanPrompt:
    """_build_marketing_plan_prompt のテスト"""

    def test_contains_user_input_and_analysis(self):
        result = chat_module._build_marketing_plan_prompt("沖縄プラン", "売上データ分析")
        assert "沖縄プラン" in result
        assert "売上データ分析" in result
        assert "ユーザー依頼" in result
        assert "Agent1 の分析結果" in result

    def test_includes_work_iq_brief_when_available(self):
        result = chat_module._build_marketing_plan_prompt(
            "沖縄プラン",
            "売上データ分析",
            {
                "enabled": True,
                "source_scope": ["emails"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
                "brief_summary": "メールで家族向け訴求を重視していました。",
                "brief_source_metadata": [{"source": "emails", "label": "メール", "count": 2}],
            },
        )
        assert "Work IQ の職場コンテキスト" in result
        assert "家族向け訴求" in result
        assert "メール: 2 件" in result

    def test_includes_work_iq_tool_guidance_for_foundry_tool(self):
        result = chat_module._build_marketing_plan_prompt(
            "沖縄プラン",
            "売上データ分析",
            {
                "enabled": True,
                "source_scope": ["emails", "teams_chats"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            "foundry_tool",
        )
        assert "Microsoft 365 参照ガイド" in result
        assert "メール" in result
        assert "Teams チャット" in result

    def test_rejects_insufficient_analysis(self):
        with pytest.raises(ValueError, match="Agent1 の分析結果が不足"):
            chat_module._build_marketing_plan_prompt("沖縄プラン", "分析")


# --- _build_revision_prompt テスト ---


class TestBuildRevisionPrompt:
    """_build_revision_prompt のテスト"""

    def test_contains_all_context(self):
        context = {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "企画書内容",
            "model_settings": None,
        }
        result = chat_module._build_revision_prompt(context, "キャッチコピーを変更")
        assert "沖縄プラン" in result
        assert "分析結果" in result
        assert "企画書内容" in result
        assert "キャッチコピーを変更" in result

    def test_includes_work_iq_brief_when_saved(self):
        context = {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "企画書内容",
            "model_settings": None,
            "work_iq_session": {
                "enabled": True,
                "source_scope": ["teams_chats"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
                "brief_summary": "Teams で沖縄より北海道案の反応が良かったです。",
            },
        }
        result = chat_module._build_revision_prompt(context, "キャッチコピーを変更")
        assert "Work IQ の職場コンテキスト" in result
        assert "北海道案の反応" in result


# --- _extract_plan_title テスト ---


class TestExtractPlanTitle:
    """_extract_plan_title のテスト"""

    def test_heading_extraction(self):
        md = "# 春の沖縄プラン\n\n## 概要\nsome content"
        assert chat_module._extract_plan_title(md) == "春の沖縄プラン"

    def test_no_heading_returns_default(self):
        md = "テキストのみ"
        assert chat_module._extract_plan_title(md) == "旅行マーケティング企画書"

    def test_h2_heading(self):
        md = "## サマープラン\ncontent"
        assert chat_module._extract_plan_title(md) == "サマープラン"


# --- _sanitize_text テスト ---


class TestSanitizeText:
    """_sanitize_text のテスト"""

    def test_strips_whitespace(self):
        assert chat_module._sanitize_text("  hello  ") == "hello"

    def test_removes_control_chars(self):
        assert chat_module._sanitize_text("hello\x00world") == "helloworld"

    def test_empty_string_raises(self):
        with pytest.raises(ValueError, match="空"):
            chat_module._sanitize_text("")

    def test_whitespace_only_raises(self):
        with pytest.raises(ValueError, match="空"):
            chat_module._sanitize_text("   ")


# --- _build_content_events テスト ---


class TestBuildContentEvents:
    """_build_content_events のテスト"""

    def test_brochure_agent_with_html(self):
        text = "```html\n<html><body>Content</body></html>\n```"
        events = chat_module._build_content_events("brochure-gen-agent", text)
        assert len(events) >= 1
        _, payload = _parse_sse(events[0])
        assert payload["content_type"] == "html"

    def test_brochure_agent_with_html_and_images(self):
        text = '```html\n<html><body><img src="data:image/png;base64,abc" alt="hero" /></body></html>\n```'
        events = chat_module._build_content_events("brochure-gen-agent", text)
        assert len(events) == 2  # text + image
        _, img_payload = _parse_sse(events[1])
        assert img_payload["url"] == "data:image/png;base64,abc"

    def test_non_brochure_agent_text(self):
        events = chat_module._build_content_events("data-search-agent", "分析結果テキスト")
        assert len(events) == 1
        _, payload = _parse_sse(events[0])
        assert payload["content"] == "分析結果テキスト"

    def test_empty_text_returns_empty(self):
        events = chat_module._build_content_events("some-agent", "")
        assert events == []


class TestResolveBrochurePendingImages:
    """ブローシャ画像の不足補完テスト"""

    def test_fills_missing_slots_with_fallback_image(self):
        resolved = chat_module._resolve_brochure_pending_images({"hero": "data:image/png;base64,hero"})

        assert resolved["hero"] == "data:image/png;base64,hero"
        assert resolved["banner_instagram"] == resolved["banner_x"]
        assert resolved["banner_instagram"].startswith("data:image/svg+xml")

    def test_normalizes_banner_twitter_to_banner_x(self):
        resolved = chat_module._resolve_brochure_pending_images({"banner_twitter": "data:image/png;base64,x"})

        assert resolved["banner_x"] == "data:image/png;base64,x"


# --- _conversation_status_from_events テスト ---


class TestConversationStatusFromEvents:
    """_conversation_status_from_events のテスト"""

    def test_empty_events(self):
        assert chat_module._conversation_status_from_events([]) == "completed"

    def test_done_event(self):
        events = [{"event": "done"}]
        assert chat_module._conversation_status_from_events(events) == "completed"

    def test_approval_request_event(self):
        events = [{"event": "approval_request"}]
        assert chat_module._conversation_status_from_events(events) == "awaiting_approval"

    def test_manager_approval_request_event(self):
        events = [{"event": "approval_request", "data": {"approval_scope": "manager"}}]
        assert chat_module._conversation_status_from_events(events) == "awaiting_manager_approval"

    def test_error_event(self):
        events = [{"event": "error"}]
        assert chat_module._conversation_status_from_events(events) == "error"

    def test_error_followed_by_terminal_agent_progress_still_error(self):
        """failure path で terminal agent_progress が error の後ろに append されても error 判定を維持する。"""
        events = [
            {"event": "error", "data": {"code": "WORKIQ_TIMEOUT"}},
            {"event": "agent_progress", "data": {"status": "completed", "success": False}},
        ]
        assert chat_module._conversation_status_from_events(events) == "error"

    def test_done_followed_by_agent_progress_still_completed(self):
        """post-completion で agent_progress が後続しても completed 判定を維持する。"""
        events = [
            {"event": "done"},
            {"event": "agent_progress", "data": {"status": "completed"}},
        ]
        assert chat_module._conversation_status_from_events(events) == "completed"

    def test_approval_request_followed_by_agent_progress_still_awaiting(self):
        """approval_request 後の agent_progress (post-completion update) でも awaiting を維持する。"""
        events = [
            {"event": "approval_request"},
            {"event": "agent_progress", "data": {"status": "completed"}},
        ]
        assert chat_module._conversation_status_from_events(events) == "awaiting_approval"

    def test_only_non_control_events_defaults_completed(self):
        """control event が一つもない event 列は completed フォールバック。"""
        events = [
            {"event": "text"},
            {"event": "agent_progress"},
            {"event": "tool_event"},
        ]
        assert chat_module._conversation_status_from_events(events) == "completed"


class TestManagerContinuationStatusFromEvents:
    """_manager_continuation_status_from_events のテスト"""

    def test_empty_events_completed(self):
        assert chat_module._manager_continuation_status_from_events([]) == "completed"

    def test_only_progress_events_no_approval_completed(self):
        """approval_request が無ければ通常の status 推定にフォールバック。"""
        events = [
            {"event": "agent_progress", "data": {"status": "running"}},
            {"event": "text"},
        ]
        assert chat_module._manager_continuation_status_from_events(events) == "completed"

    def test_post_manager_approval_progress_event_running(self):
        """manager approval_request 直後の running 進捗で running を返す。"""
        events = [
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "agent_progress", "data": {"status": "running"}},
        ]
        assert chat_module._manager_continuation_status_from_events(events) == "running"

    def test_post_manager_approval_done_completed(self):
        events = [
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "agent_progress", "data": {"status": "running"}},
            {"event": "done"},
        ]
        assert chat_module._manager_continuation_status_from_events(events) == "completed"

    def test_post_manager_approval_error_followed_by_terminal_progress_still_error(self):
        """failure path: error の後ろに terminal agent_progress を append しても error を維持。"""
        events = [
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "agent_progress", "data": {"status": "running"}},
            {"event": "error", "data": {"code": "WORKIQ_TIMEOUT"}},
            {"event": "agent_progress", "data": {"status": "completed", "success": False}},
        ]
        assert chat_module._manager_continuation_status_from_events(events) == "error"

    def test_user_scope_approval_does_not_trigger_running_branch(self):
        """user-scope approval は manager continuation の trigger ではない。"""
        events = [
            {"event": "approval_request"},
            {"event": "agent_progress", "data": {"status": "running"}},
        ]
        # manager approval が無いので _conversation_status_from_events に委譲
        # backwards scan: agent_progress (skip) → approval_request → "awaiting_approval"
        assert chat_module._manager_continuation_status_from_events(events) == "awaiting_approval"

    def test_repeated_manager_approval_uses_latest(self):
        """リファイン round で manager approval が再発火したとき、最新の trigger 後の状態を採用。"""
        events = [
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "done"},
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "agent_progress", "data": {"status": "running"}},
        ]
        assert chat_module._manager_continuation_status_from_events(events) == "running"

    def test_mixed_user_scope_approval_after_manager_returns_awaiting(self):
        """manager approval 後に user-scope approval_request が来たら awaiting_approval。"""
        events = [
            {"event": "approval_request", "data": {"approval_scope": "manager"}},
            {"event": "agent_progress", "data": {"status": "running"}},
            {"event": "approval_request"},
        ]
        # post_approval = [agent_progress, approval_request(user)]
        # backward scan: approval_request (no manager scope) → "awaiting_approval"
        assert chat_module._manager_continuation_status_from_events(events) == "awaiting_approval"

    def test_malformed_approval_data_is_skipped_safely(self):
        """approval_request の data が dict でなくても crash しない。"""
        events = [
            {"event": "approval_request", "data": "unexpected_string_payload"},
            {"event": "agent_progress", "data": {"status": "running"}},
        ]
        # data が dict でないので manager scope と判定されない → fallback
        # _conversation_status_from_events backward scan finds approval_request → "awaiting_approval"
        assert chat_module._manager_continuation_status_from_events(events) == "awaiting_approval"


def test_build_public_base_url_prefers_configured_setting(monkeypatch):
    """公開 URL は明示設定があればそれを優先する"""
    monkeypatch.setattr(chat_module, "get_settings", lambda: {"public_app_base_url": "https://app.example.com"})
    request = Request(
        {
            "type": "http",
            "scheme": "http",
            "method": "POST",
            "path": "/api/chat/conv/approve",
            "raw_path": b"/api/chat/conv/approve",
            "query_string": b"",
            "headers": [
                (b"host", b"internal.local"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"app.example.com"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("internal.local", 80),
            "root_path": "",
            "http_version": "1.1",
        }
    )

    assert chat_module._build_public_base_url(request) == "https://app.example.com"


def test_build_public_base_url_falls_back_to_request_base_url(monkeypatch):
    """公開 URL 設定が無ければ request.base_url を使う"""
    monkeypatch.setattr(chat_module, "get_settings", lambda: {"public_app_base_url": ""})
    request = Request(
        {
            "type": "http",
            "scheme": "http",
            "method": "POST",
            "path": "/api/chat/conv/approve",
            "raw_path": b"/api/chat/conv/approve",
            "query_string": b"",
            "headers": [
                (b"host", b"internal.local"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"app.example.com"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("internal.local", 80),
            "root_path": "",
            "http_version": "1.1",
        }
    )

    assert chat_module._build_public_base_url(request) == "http://internal.local"

    def test_other_event_defaults_completed(self):
        events = [{"event": "text"}]
        assert chat_module._conversation_status_from_events(events) == "completed"


# --- _is_retryable_agent_error テスト ---


class TestIsRetryableAgentError:
    """_is_retryable_agent_error のテスト"""

    def test_rate_limit_is_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("429 Too Many Requests")) is True

    def test_timeout_is_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("Request timeout")) is True

    def test_context_length_not_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("context_length_exceeded")) is False

    def test_invalid_payload_not_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("invalid_payload error")) is False

    def test_generic_error_not_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("some unknown error")) is False

    def test_temporarily_is_retryable(self):
        assert chat_module._is_retryable_agent_error(Exception("temporarily unavailable")) is True


# --- _load_pending_approval_context テスト ---


class TestLoadPendingApprovalContext:
    """_load_pending_approval_context のテスト"""

    @pytest.mark.asyncio
    async def test_from_memory(self):
        """メモリにあるコンテキストを返す"""
        chat_module._pending_approvals["test-ctx"] = {
            "user_input": "テスト",
            "analysis_markdown": "分析",
            "plan_markdown": "企画",
            "model_settings": None,
        }
        result = await chat_module._load_pending_approval_context("test-ctx")
        assert result is not None
        assert result["user_input"] == "テスト"
        chat_module._pending_approvals.pop("test-ctx", None)

    @pytest.mark.asyncio
    async def test_not_found(self, monkeypatch):
        """メモリにもDBにもない場合は None"""
        chat_module._pending_approvals.clear()
        monkeypatch.setattr(
            "src.api.chat.get_conversation",
            lambda cid: None,
        )

        async def mock_get_conv(cid, owner_id: str | None = None, allow_cross_owner: bool = False):
            return None

        monkeypatch.setattr("src.api.chat.get_conversation", mock_get_conv)
        result = await chat_module._load_pending_approval_context("missing-ctx")
        assert result is None

    @pytest.mark.asyncio
    async def test_restores_model_settings_from_saved_approval_request(self, monkeypatch):
        """保存済み approval_request から model_settings を復元できる"""
        chat_module._pending_approvals.clear()

        async def mock_get_conv(_cid, owner_id: str | None = None, allow_cross_owner: bool = False):
            return {
                "status": "awaiting_approval",
                "input": "沖縄プラン",
                "messages": [
                    {
                        "event": "text",
                        "data": {"agent": "data-search-agent", "content": "分析結果"},
                    },
                    {
                        "event": "text",
                        "data": {"agent": "marketing-plan-agent", "content": "企画書本文"},
                    },
                    {
                        "event": "approval_request",
                        "data": {
                            "conversation_id": "saved-approval",
                            "plan_markdown": "企画書本文",
                            "model_settings": {"temperature": 0.4},
                        },
                    },
                ],
            }

        monkeypatch.setattr("src.api.chat.get_conversation", mock_get_conv)
        result = await chat_module._load_pending_approval_context("saved-approval")
        assert result is not None
        assert result["model_settings"] == {"temperature": 0.4}

    @pytest.mark.asyncio
    async def test_restores_manager_workflow_settings_from_saved_approval_request(self, monkeypatch):
        """保存済み manager approval_request から workflow_settings を復元できる"""
        chat_module._pending_approvals.clear()

        async def mock_get_conv(_cid, owner_id: str | None = None, allow_cross_owner: bool = False):
            return {
                "status": "awaiting_manager_approval",
                "input": "沖縄プラン",
                "metadata": {
                    "manager_approval_callback_token": "token-123",
                    "conversation_settings": {"work_iq_enabled": True, "source_scope": ["emails"]},
                    "work_iq_session": {
                        "enabled": True,
                        "source_scope": ["emails"],
                        "auth_mode": "delegated",
                        "owner_oid": "oid-123",
                        "owner_tid": "tid-123",
                        "owner_upn": "user@example.com",
                        "brief_summary": "要約",
                        "raw_excerpt": "should-not-persist",
                    },
                },
                "messages": [
                    {
                        "event": "text",
                        "data": {"agent": "data-search-agent", "content": "分析結果"},
                    },
                    {
                        "event": "text",
                        "data": {"agent": "plan-revision-agent", "content": "修正版企画書"},
                    },
                    {
                        "event": "approval_request",
                        "data": {
                            "conversation_id": "saved-manager-approval",
                            "plan_markdown": "修正版企画書",
                            "approval_scope": "manager",
                            "workflow_settings": {
                                "manager_approval_enabled": True,
                                "manager_email": "manager@example.com",
                            },
                        },
                    },
                ],
            }

        monkeypatch.setattr("src.api.chat.get_conversation", mock_get_conv)
        result = await chat_module._load_pending_approval_context("saved-manager-approval")
        assert result is not None
        assert result["approval_scope"] == "manager"
        assert result["manager_callback_token"] == "token-123"
        assert result["workflow_settings"] == {
            "manager_approval_enabled": True,
            "manager_email": "manager@example.com",
        }
        assert result["conversation_settings"] == {"work_iq_enabled": True, "source_scope": ["emails"]}
        assert result["work_iq_session"] == {
            "enabled": True,
            "source_scope": ["emails"],
            "auth_mode": "delegated",
            "owner_oid": "oid-123",
            "owner_tid": "tid-123",
            "owner_upn": "user@example.com",
            "brief_summary": "要約",
        }


def test_build_conversation_metadata_for_save_sanitizes_work_iq_session():
    """会話 metadata 保存時は raw Work IQ フィールドを除去する"""
    metadata = chat_module._build_conversation_metadata_for_save(
        "conv-workiq",
        existing_conversation=None,
        conversation_status="completed",
        conversation_settings={"work_iq_enabled": True, "source_scope": ["emails"]},
        work_iq_session={
            "enabled": True,
            "source_scope": ["emails"],
            "auth_mode": "delegated",
            "owner_oid": "oid-123",
            "owner_tid": "tid-123",
            "owner_upn": "user@example.com",
            "brief_summary": "安全な要約",
            "raw_excerpt": "should-not-persist",
        },
    )

    assert metadata is not None
    assert metadata["conversation_settings"] == {"work_iq_enabled": True, "source_scope": ["emails"]}
    assert metadata["work_iq_session"] == {
        "enabled": True,
        "source_scope": ["emails"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "brief_summary": "安全な要約",
    }


def test_build_work_iq_session_metadata_uses_preflight_status():
    """frontend preflight の auth status を新規 Work IQ session に反映する"""
    session = chat_module.build_work_iq_session_metadata(
        {"work_iq_enabled": True, "source_scope": ["emails"]},
        {
            "user_id": "anon-123",
            "auth_mode": "anonymous",
            "oid": "",
            "tid": "",
            "upn": "",
            "auth_error": "missing_token",
        },
        preflight_status="consent_required",
    )

    assert session["status"] == "consent_required"
    assert session["warning_code"] == "consent_required"


def test_build_work_iq_session_metadata_clears_stale_warning_for_delegated_identity():
    """delegated request では既存 session の stale warning を引き継がない"""
    session = chat_module.build_work_iq_session_metadata(
        {"work_iq_enabled": True, "source_scope": ["emails"]},
        {
            "user_id": "user-123",
            "auth_mode": "delegated",
            "oid": "oid-123",
            "tid": "tid-123",
            "upn": "user@example.com",
            "auth_error": "",
        },
        existing_session={
            "enabled": True,
            "source_scope": ["emails"],
            "auth_mode": "anonymous",
            "owner_oid": "",
            "owner_tid": "",
            "owner_upn": "",
            "warning_code": "auth_required",
            "status": "auth_required",
        },
        preflight_status="auth_required",
    )

    assert "status" not in session
    assert "warning_code" not in session
    assert session["auth_mode"] == "delegated"
    assert session["owner_oid"] == "oid-123"


def test_build_work_iq_session_metadata_allows_untrusted_identity_with_delegated_token():
    """署名検証境界外の bearer でも Work IQ delegated token があれば pre-block しない。"""
    session = chat_module.build_work_iq_session_metadata(
        {"work_iq_enabled": True, "source_scope": ["emails"]},
        {
            "user_id": "anon-123",
            "auth_mode": "anonymous",
            "oid": "",
            "tid": "",
            "upn": "",
            "auth_error": "untrusted_token",
        },
        existing_session={
            "enabled": True,
            "source_scope": ["emails"],
            "auth_mode": "anonymous",
            "owner_oid": "",
            "owner_tid": "",
            "owner_upn": "",
            "warning_code": "auth_required",
            "status": "auth_required",
        },
        preflight_status="auth_required",
        delegated_token_present=True,
    )

    assert "status" not in session
    assert "warning_code" not in session
    assert session["auth_mode"] == "anonymous"


@pytest.mark.asyncio
async def test_post_approval_events_falls_back_to_manual_manager_share(monkeypatch):
    """notification workflow 未設定でも manager approval URL を返して待機する"""

    lookup: dict[str, object] = {}

    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {
            "project_endpoint": "https://example.test/project",
            "content_understanding_endpoint": "",
            "manager_approval_trigger_url": "",
            "logic_app_callback_url": "",
        },
    )

    async def fake_load_pending(_conversation_id: str, owner_id: str | None = None, approval_token: str | None = None):
        return {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "旧企画書",
            "model_settings": {"temperature": 0.3},
            "workflow_settings": {
                "manager_approval_enabled": True,
                "manager_email": "manager@example.com",
            },
            "approval_scope": "user",
            "manager_callback_token": None,
            "owner_id": "",
        }

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        text = "規制チェック結果" if agent_name == "regulation-check-agent" else "修正版企画書"
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": text, "agent": agent_name},
                )
            ],
            "text": text,
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 10,
        }

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        lookup["owner_id"] = owner_id
        lookup["allow_cross_owner"] = allow_cross_owner
        return {"messages": []}

    monkeypatch.setattr(chat_module, "_load_pending_approval_context", fake_load_pending)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)

    events = [
        event async for event in chat_module._post_approval_events("承認", "conv-manual", "https://app.example.com")
    ]

    assert any("event: approval_request" in event for event in events)
    approval_event = next(event for event in events if "event: approval_request" in event)
    assert '"approval_scope": "manager"' in approval_event
    assert '"manager_delivery_mode": "manual"' in approval_event
    assert "manager_conversation_id=conv-manual" in approval_event
    assert "manager_approval_token=" in approval_event
    assert lookup["owner_id"] is None
    assert lookup["allow_cross_owner"] is False


# --- _extract_message_text テスト ---


class TestExtractMessageText:
    """_extract_message_text のテスト"""

    def test_no_contents(self):
        msg = MagicMock()
        msg.contents = None
        assert chat_module._extract_message_text(msg) == ""

    def test_empty_contents(self):
        msg = MagicMock()
        msg.contents = []
        assert chat_module._extract_message_text(msg) == ""

    def test_with_text_content(self):
        content = MagicMock()
        content.text = "Hello World"
        msg = MagicMock()
        msg.contents = [content]
        assert chat_module._extract_message_text(msg) == "Hello World"

    def test_non_string_text_skipped(self):
        content = MagicMock()
        content.text = 42
        msg = MagicMock()
        msg.contents = [content]
        assert chat_module._extract_message_text(msg) == ""

    def test_whitespace_only_skipped(self):
        content = MagicMock()
        content.text = "   "
        msg = MagicMock()
        msg.contents = [content]
        assert chat_module._extract_message_text(msg) == ""


class TestExtractToolNames:
    """実際のツール呼び出し推定のテスト"""

    def test_extracts_function_and_web_search_calls(self):
        function_call = MagicMock()
        function_call.type = "function_call"
        function_call.name = "generate_hero_image"

        web_search_call = MagicMock()
        web_search_call.type = "web_search_call"

        result = MagicMock()
        result.contents = None
        result.get_outputs.return_value = [function_call, web_search_call]

        assert chat_module._extract_tool_names(result, "brochure-gen-agent", "") == [
            "generate_hero_image",
            "web_search",
        ]

    def test_video_agent_falls_back_to_single_actual_tool(self):
        result = MagicMock()
        result.contents = None
        result.get_outputs.return_value = []

        assert chat_module._extract_tool_names(result, "video-gen-agent", "submitted") == ["generate_promo_video"]


# --- format_sse テスト ---


class TestFormatSSE:
    """format_sse のテスト"""

    def test_basic_format(self):
        result = chat_module.format_sse("text", {"content": "hello"})
        assert result.startswith("event: text\n")
        assert result.endswith("\n\n")

    def test_japanese_text(self):
        result = chat_module.format_sse("text", {"content": "日本語テスト"})
        assert "日本語テスト" in result

    def test_parseable_json(self):
        result = chat_module.format_sse("agent_progress", {"agent": "test", "step": 1})
        data_line = result.split("\n")[1]
        payload = json.loads(data_line.replace("data: ", ""))
        assert payload["agent"] == "test"


# --- 既存テスト ---


def test_extract_brochure_html_and_images() -> None:
    """Agent4 の HTML と埋め込み画像を抽出できる"""
    result_text = '```html\n<html><body><img src="data:image/png;base64,abc" alt="Hero image" /></body></html>\n```'

    html = chat_module._extract_brochure_html(result_text)
    assert html is not None
    assert html.startswith("<html>")

    images = chat_module._extract_inline_images(html)
    assert images == [{"url": "data:image/png;base64,abc", "alt": "Hero image"}]


def test_inject_images_into_html_replaces_banner_placeholders() -> None:
    """HTML 内のヒーロー画像とバナープレースホルダーを置換できる"""
    html = (
        "<html><body><main>"
        '<img src="HERO_IMAGE" alt="ヒーロー" />'
        '<img src="INSTAGRAM_BANNER_IMAGE" alt="Instagram" />'
        '<img src="X_BANNER_IMAGE" alt="X" />'
        "</main></body></html>"
    )

    result = chat_module._inject_images_into_html(
        html,
        {
            "hero": "data:image/png;base64,hero",
            "banner_instagram": "data:image/png;base64,instagram",
            "banner_x": "data:image/png;base64,xbanner",
        },
    )

    assert "HERO_IMAGE" not in result
    assert "INSTAGRAM_BANNER_IMAGE" not in result
    assert "X_BANNER_IMAGE" not in result
    assert "data:image/png;base64,hero" in result
    assert "data:image/png;base64,instagram" in result
    assert "data:image/png;base64,xbanner" in result


def test_inject_images_into_html_adds_platform_specific_banner_gallery() -> None:
    """プレースホルダーがない場合はプラットフォーム別バナーセクションを挿入する"""
    html = "<html><body><main><p>body</p></main><footer>footer</footer></body></html>"

    result = chat_module._inject_images_into_html(
        html,
        {
            "banner_instagram": "data:image/png;base64,instagram",
            "banner_x": "data:image/png;base64,xbanner",
        },
    )

    assert "Instagram 投稿用" in result
    assert "X 投稿用" in result
    assert "aspect-ratio:1 / 1" in result
    assert "aspect-ratio:1.91 / 1" in result
    assert result.index("SNS バナー") < result.index("<footer>")


@pytest.mark.asyncio
async def test_build_brochure_fallback_outcome_uses_static_fallback_banners(monkeypatch) -> None:
    """フォールバック販促物は外部画像 API を呼ばずに即時完了する。"""
    monkeypatch.setattr("src.agents.brochure_gen.set_current_conversation_id", lambda _conversation_id: None)
    monkeypatch.setattr("src.agents.brochure_gen.set_current_image_settings", lambda _settings: None)

    outcome = await chat_module._build_brochure_fallback_outcome(
        events=[],
        source_text="# 雪灯りのご褒美ステイ北海道",
        conversation_id="conv-brochure",
        step=5,
        total_steps=5,
        include_done=True,
        start_time=0.0,
    )

    assert outcome["tool_calls"] == 3
    assert "Instagram 投稿用" in outcome["text"]
    assert "X 投稿用" in outcome["text"]
    assert "Image unavailable" in urllib.parse.unquote(outcome["text"])
    image_events = [event for event in outcome["events"] if event.startswith("event: image")]
    assert len(image_events) == 3


@pytest.mark.asyncio
async def test_workflow_event_generator_creates_pending_approval(monkeypatch) -> None:
    """Azure 経路でも Agent2 の後に approval_request で停止する"""

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": f"{agent_name} output", "agent": agent_name},
                )
            ],
            "text": f"{agent_name} output",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [
        event async for event in chat_module.workflow_event_generator("沖縄プラン", "conv-azure", {"temperature": 0.2})
    ]
    parsed = [_parse_sse(event) for event in events]

    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _ in parsed)
    approval_payload = next(
        payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.APPROVAL_REQUEST
    )
    assert approval_payload["model_settings"] == {"temperature": 0.2}

    assert chat_module._pending_approvals["conv-azure"]["analysis_markdown"] == "data-search-agent output"
    assert chat_module._pending_approvals["conv-azure"]["model_settings"] == {"temperature": 0.2}


@pytest.mark.asyncio
async def test_workflow_event_generator_injects_work_iq_brief_and_emits_tool_event(monkeypatch) -> None:
    """Work IQ brief を Agent2 prompt に注入し、sanitized tool_event を返す"""

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        if agent_name == "marketing-plan-agent":
            captured["marketing_prompt"] = user_input
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": f"{agent_name} output", "agent": agent_name},
                )
            ],
            "text": f"{agent_name} output",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    async def fake_generate_workplace_context_brief(**kwargs):
        captured["work_iq_args"] = kwargs
        return {
            "brief_summary": "メールでは家族向け訴求と春休み需要が重視されていました。",
            "brief_source_metadata": [{"source": "emails", "label": "メール", "count": 2}],
            "status": "completed",
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "generate_workplace_context_brief", fake_generate_workplace_context_brief)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "沖縄プラン",
            "conv-workiq",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": False, "manager_email": "", "work_iq_runtime": "graph_prefetch"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["emails"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["emails"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_graph_access_token="graph-token",
            user_time_zone="Asia/Tokyo",
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert "Work IQ の職場コンテキスト" in str(captured["marketing_prompt"])
    assert "春休み需要" in str(captured["marketing_prompt"])
    assert captured["work_iq_args"] == {
        "user_input": "沖縄プラン",
        "source_scope": ["emails"],
        "access_token": "graph-token",
        "user_time_zone": "Asia/Tokyo",
    }
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("source") == "workiq"
        and payload.get("status") == "completed"
        for event_name, payload in parsed
    )
    assert chat_module._pending_approvals["conv-workiq"]["work_iq_session"]["brief_summary"] == (
        "メールでは家族向け訴求と春休み需要が重視されていました。"
    )


@pytest.mark.asyncio
async def test_workflow_event_generator_returns_error_when_analysis_is_insufficient(monkeypatch) -> None:
    """分析結果が不足している場合は marketing-plan を実行せず明示エラーを返す。"""

    calls: list[str] = []

    async def fake_execute_agent_with_runtime(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        caller_auth_mode: str = "anonymous",
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_session, work_iq_access_token, total_steps, caller_auth_mode
        calls.append(agent_name)
        if agent_name != "data-search-agent":
            raise AssertionError("marketing-plan-agent should not run with insufficient analysis")
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": "分析", "agent": "data-search-agent"},
                )
            ],
            "text": "分析",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    monkeypatch.setattr(chat_module, "_execute_agent_with_runtime", fake_execute_agent_with_runtime)
    monkeypatch.setattr(chat_module, "_resolve_work_iq_runtime", lambda _settings: "graph_prefetch")

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "沖縄プラン",
            "conv-insufficient-analysis",
            {"temperature": 0.2},
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert calls == ["data-search-agent"]
    assert (
        chat_module.SSEEventType.ERROR,
        {
            "message": "Agent1 の分析結果が不足しているため、企画書を生成できません。データ検索結果を確認して再試行してください。",
            "code": "INSUFFICIENT_ANALYSIS_INPUT",
        },
    ) in parsed


@pytest.mark.asyncio
async def test_workflow_event_generator_blocks_foundry_tool_when_sign_in_is_required(monkeypatch) -> None:
    """Foundry Work IQ が auth_required の場合は marketing-plan を実行せず fail-closed にする。"""

    captured: dict[str, object] = {"fetch_called": False, "marketing_called": False}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_session, work_iq_access_token, total_steps, include_done
        if agent_name == "marketing-plan-agent":
            captured["marketing_called"] = True
        return {
            "events": [],
            "text": f"{agent_name} output",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    async def fake_generate_workplace_context_brief(**kwargs):
        del kwargs
        captured["fetch_called"] = True
        return {
            "brief_summary": "should not run",
            "brief_source_metadata": [],
            "status": "completed",
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "generate_workplace_context_brief", fake_generate_workplace_context_brief)

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "沖縄プラン",
            "conv-workiq-auth",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": False, "manager_email": "", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["emails"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["emails"],
                "auth_mode": "anonymous",
                "owner_oid": "",
                "owner_tid": "",
                "owner_upn": "",
                "warning_code": "auth_required",
                "status": "auth_required",
            },
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert captured["fetch_called"] is False
    assert captured["marketing_called"] is False
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "auth_required"
        and payload.get("agent") == "marketing-plan-agent"
        and payload.get("provider") == "foundry"
        and payload.get("display_name") == "Work IQ context tools"
        and payload.get("source_scope") == ["emails"]
        for event_name, payload in parsed
    )
    assert (
        chat_module.SSEEventType.ERROR,
        {
            "message": "Work IQ を使うにはサインインが必要です。サインイン後に再試行してください。",
            "code": "WORKIQ_AUTH_REQUIRED",
        },
    ) in parsed


@pytest.mark.asyncio
async def test_workflow_event_generator_keeps_foundry_failure_without_graph_prefetch_fallback(monkeypatch) -> None:
    """foundry_tool が marketing-plan で失敗しても graph_prefetch へ自動退避しない。"""

    captured: dict[str, object] = {"marketing_calls": []}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        if agent_name == "data-search-agent":
            return {
                "events": [],
                "text": "analysis output",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        captured["marketing_calls"].append(
            {
                "prompt": user_input,
                "workflow_settings": dict(workflow_settings or {}),
                "access_token": work_iq_access_token,
            }
        )
        runtime = (workflow_settings or {}).get("work_iq_runtime")
        if runtime == "graph_prefetch":
            return {
                "events": [
                    chat_module.format_sse(
                        chat_module.SSEEventType.TEXT,
                        {"content": "# graph fallback plan", "agent": "marketing-plan-agent"},
                    )
                ],
                "text": "# graph fallback plan",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TOOL_EVENT,
                    {
                        "tool": "foundry_prompt_agent",
                        "status": "failed",
                        "agent": "marketing-plan-agent",
                        "error_code": "PROMPT_AGENT_RUNTIME_FAILED",
                        "error_message": "Error code: 500 - {'error': {'code': 'server_error'}}",
                    },
                )
            ]
            + [
                chat_module.format_sse(
                    chat_module.SSEEventType.ERROR,
                    {"message": "marketing-plan-agent failed", "code": "AGENT_RUNTIME_ERROR"},
                )
            ],
            "text": "",
            "success": False,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "夏のハワイ学生旅行向けプランを企画して",
            "conv-workiq-fallback",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": True, "manager_email": "manager@example.com", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
            work_iq_graph_access_token="graph-token",
            user_time_zone="Asia/Tokyo",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]

    marketing_calls = captured["marketing_calls"]
    assert isinstance(marketing_calls, list)
    assert len(marketing_calls) == 1
    assert marketing_calls[0]["workflow_settings"]["work_iq_runtime"] == "foundry_tool"
    assert [payload["tool"] for payload in tool_events] == [
        "workiq_foundry_tool",
        "foundry_prompt_agent",
        "workiq_foundry_tool",
    ]
    assert [payload["status"] for payload in tool_events] == [
        "running",
        "failed",
        "failed",
    ]
    # agent 実行失敗でも running を同じ invocation の終端 failed で閉じ、spinner を残さない
    assert tool_events[0]["invocation_id"]
    assert tool_events[2]["invocation_id"] == tool_events[0]["invocation_id"]
    assert tool_events[2]["error_code"] == "WORKIQ_NOT_COMPLETED"
    assert "AGENT_RUNTIME_ERROR" in tool_events[2]["error_message"]
    assert not any(
        payload.get("tool") == "foundry_prompt_agent" and payload.get("status") == "completed"
        for payload in tool_events
    )
    assert any(event_name == chat_module.SSEEventType.ERROR and payload.get("code") == "AGENT_RUNTIME_ERROR" for event_name, payload in parsed)
    assert "conv-workiq-fallback" not in chat_module._pending_approvals


@pytest.mark.asyncio
async def test_workflow_event_generator_falls_back_to_graph_prefetch_on_foundry_work_iq_obo_failure(monkeypatch) -> None:
    """Foundry Work IQ の OBO 失敗時だけ graph_prefetch に退避する。"""

    captured: dict[str, object] = {"marketing_calls": []}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, conversation_id, model_settings, work_iq_session, total_steps, include_done
        if agent_name == "data-search-agent":
            return {
                "events": [],
                "text": "analysis output",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        if agent_name == "marketing-plan-agent":
            captured["marketing_calls"].append(
                {
                    "prompt": user_input,
                    "workflow_settings": dict(workflow_settings or {}),
                    "access_token": work_iq_access_token,
                }
            )
            runtime = (workflow_settings or {}).get("work_iq_runtime")
            if runtime == "graph_prefetch":
                return {
                    "events": [
                        chat_module.format_sse(
                            chat_module.SSEEventType.TEXT,
                            {"content": "# graph fallback plan", "agent": "marketing-plan-agent"},
                        )
                    ],
                    "text": "# graph fallback plan",
                    "success": True,
                    "latency_seconds": 0.1,
                    "tool_calls": 1,
                }
            return {
                "events": [
                    chat_module.format_sse(
                        chat_module.SSEEventType.TOOL_EVENT,
                        {
                            "tool": "workiq_foundry_tool",
                            "status": "auth_required",
                            "agent": "marketing-plan-agent",
                            "error_code": "WORKIQ_OBO_TOKEN_FAILED",
                        },
                    ),
                    chat_module.format_sse(
                        chat_module.SSEEventType.ERROR,
                        {
                            "message": "Work IQ を使うにはサインインが必要です。サインイン後に再試行してください。",
                            "code": "WORKIQ_AUTH_REQUIRED",
                        },
                    ),
                ],
                "text": "",
                "success": False,
                "latency_seconds": 0.1,
                "tool_calls": 0,
            }
        raise AssertionError(f"unexpected agent: {agent_name}")

    async def fake_generate_workplace_context_brief(**kwargs):
        captured["work_iq_args"] = kwargs
        return {
            "brief_summary": "メールでは家族向け訴求を重視していました。",
            "brief_source_metadata": [{"source": "emails", "label": "メール", "count": 2}],
            "status": "completed",
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "generate_workplace_context_brief", fake_generate_workplace_context_brief)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "夏のハワイ学生旅行向けプランを企画して",
            "conv-workiq-obo-fallback",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": True, "manager_email": "manager@example.com", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["emails"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["emails"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
            work_iq_graph_access_token="graph-token",
            user_time_zone="Asia/Tokyo",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]
    marketing_calls = captured["marketing_calls"]

    assert isinstance(marketing_calls, list)
    assert len(marketing_calls) == 2
    assert marketing_calls[0]["workflow_settings"]["work_iq_runtime"] == "foundry_tool"
    assert marketing_calls[0]["access_token"] == "foundry-token"
    assert marketing_calls[1]["workflow_settings"]["work_iq_runtime"] == "graph_prefetch"
    assert marketing_calls[1]["workflow_settings"]["marketing_plan_runtime"] == "legacy"
    assert marketing_calls[1]["access_token"] == ""
    assert "家族向け訴求" in str(marketing_calls[1]["prompt"])
    assert captured["work_iq_args"] == {
        "user_input": "夏のハワイ学生旅行向けプランを企画して",
        "source_scope": ["emails"],
        "access_token": "graph-token",
        "user_time_zone": "Asia/Tokyo",
    }
    assert any(
        payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "auth_required"
        and payload.get("error_code") == "WORKIQ_OBO_TOKEN_FAILED"
        for payload in tool_events
    )
    assert any(
        payload.get("tool") == "generate_workplace_context_brief"
        and payload.get("status") == "completed"
        and payload.get("provider") == "workiq"
        for payload in tool_events
    )
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in parsed)
    assert "conv-workiq-obo-fallback" in chat_module._pending_approvals


@pytest.mark.asyncio
async def test_workflow_event_generator_falls_back_to_graph_prefetch_on_foundry_work_iq_timeout(monkeypatch) -> None:
    """Foundry Work IQ timeout 時も graph_prefetch に退避して企画書生成を継続する。"""

    captured: dict[str, object] = {"marketing_calls": []}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, conversation_id, model_settings, work_iq_session, total_steps, include_done
        if agent_name == "data-search-agent":
            return {
                "events": [],
                "text": "analysis output",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        captured["marketing_calls"].append(
            {
                "prompt": user_input,
                "workflow_settings": dict(workflow_settings or {}),
                "access_token": work_iq_access_token,
            }
        )
        runtime = (workflow_settings or {}).get("work_iq_runtime")
        if runtime == "graph_prefetch":
            return {
                "events": [
                    chat_module.format_sse(
                        chat_module.SSEEventType.TEXT,
                        {"content": "# graph fallback plan", "agent": "marketing-plan-agent"},
                    )
                ],
                "text": "# graph fallback plan",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TOOL_EVENT,
                    {
                        "tool": "workiq_foundry_tool",
                        "status": "timeout",
                        "agent": "marketing-plan-agent",
                        "error_code": "WORKIQ_TIMEOUT",
                    },
                ),
                chat_module.format_sse(
                    chat_module.SSEEventType.ERROR,
                    {
                        "message": "Work IQ の応答がタイムアウトしました。",
                        "code": "WORKIQ_UNAVAILABLE",
                    },
                ),
            ],
            "text": "",
            "success": False,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    async def fake_generate_workplace_context_brief(**kwargs):
        captured["work_iq_args"] = kwargs
        return {
            "brief_summary": "会議メモでは子連れ安心訴求が重視されていました。",
            "brief_source_metadata": [{"source": "meeting_notes", "label": "会議メモ", "count": 1}],
            "status": "completed",
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "generate_workplace_context_brief", fake_generate_workplace_context_brief)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "春の沖縄ファミリー向け施策を分析して",
            "conv-workiq-timeout-fallback",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": True, "manager_email": "manager@example.com", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
            work_iq_graph_access_token="graph-token",
            user_time_zone="Asia/Tokyo",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]
    marketing_calls = captured["marketing_calls"]

    assert isinstance(marketing_calls, list)
    assert len(marketing_calls) == 2
    assert marketing_calls[0]["workflow_settings"]["work_iq_runtime"] == "foundry_tool"
    assert marketing_calls[1]["workflow_settings"]["work_iq_runtime"] == "graph_prefetch"
    assert marketing_calls[1]["workflow_settings"]["marketing_plan_runtime"] == "legacy"
    assert "子連れ安心訴求" in str(marketing_calls[1]["prompt"])
    assert any(
        payload.get("tool") == "workiq_foundry_tool"
        and payload.get("status") == "timeout"
        and payload.get("error_code") == "WORKIQ_TIMEOUT"
        for payload in tool_events
    )
    assert any(
        payload.get("tool") == "generate_workplace_context_brief"
        and payload.get("status") == "completed"
        for payload in tool_events
    )
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in parsed)
    assert "conv-workiq-timeout-fallback" in chat_module._pending_approvals


@pytest.mark.asyncio
async def test_workflow_event_generator_continues_when_graph_prefetch_fallback_fails(monkeypatch) -> None:
    """Foundry Work IQ と Graph prefetch が両方不安定でも企画書生成は継続する。"""

    captured: dict[str, object] = {"marketing_calls": []}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, conversation_id, model_settings, work_iq_session, work_iq_access_token, total_steps, include_done
        if agent_name == "data-search-agent":
            return {
                "events": [],
                "text": "analysis output",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        captured["marketing_calls"].append(
            {
                "prompt": user_input,
                "workflow_settings": dict(workflow_settings or {}),
            }
        )
        runtime = (workflow_settings or {}).get("work_iq_runtime")
        if runtime == "graph_prefetch":
            return {
                "events": [
                    chat_module.format_sse(
                        chat_module.SSEEventType.TEXT,
                        {"content": "# fallback plan without Work IQ", "agent": "marketing-plan-agent"},
                    )
                ],
                "text": "# fallback plan without Work IQ",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TOOL_EVENT,
                    {
                        "tool": "workiq_foundry_tool",
                        "status": "timeout",
                        "agent": "marketing-plan-agent",
                        "error_code": "WORKIQ_TIMEOUT",
                    },
                ),
                chat_module.format_sse(
                    chat_module.SSEEventType.ERROR,
                    {"message": "Work IQ の応答がタイムアウトしました。", "code": "WORKIQ_UNAVAILABLE"},
                ),
            ],
            "text": "",
            "success": False,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    async def fake_generate_workplace_context_brief(**kwargs):
        del kwargs
        raise RuntimeError("Graph API temporary failure")

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "generate_workplace_context_brief", fake_generate_workplace_context_brief)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "春の沖縄ファミリー向け施策を分析して",
            "conv-workiq-graph-prefetch-failure",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": True, "manager_email": "manager@example.com", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
            work_iq_graph_access_token="graph-token",
            user_time_zone="Asia/Tokyo",
        )
    ]

    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]
    marketing_calls = captured["marketing_calls"]

    assert isinstance(marketing_calls, list)
    assert len(marketing_calls) == 2
    assert marketing_calls[1]["workflow_settings"]["work_iq_runtime"] == "graph_prefetch"
    assert marketing_calls[1]["workflow_settings"]["marketing_plan_runtime"] == "legacy"
    assert "職場コンテキスト" not in str(marketing_calls[1]["prompt"])
    assert any(
        payload.get("tool") == "generate_workplace_context_brief"
        and payload.get("status") == "failed"
        and payload.get("error_code") == "WORKIQ_GRAPH_PREFETCH_FAILED"
        for payload in tool_events
    )
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in parsed)
    assert "conv-workiq-graph-prefetch-failure" in chat_module._pending_approvals


@pytest.mark.asyncio
async def test_workflow_event_generator_keeps_foundry_tool_failure_when_graph_token_missing(monkeypatch) -> None:
    """graph token が無い場合は foundry_tool failure をそのまま返す。"""

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_session, work_iq_access_token, total_steps, include_done
        if agent_name == "data-search-agent":
            return {
                "events": [],
                "text": "analysis output",
                "success": True,
                "latency_seconds": 0.1,
                "tool_calls": 1,
            }
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TOOL_EVENT,
                    {
                        "tool": "foundry_prompt_agent",
                        "status": "failed",
                        "agent": "marketing-plan-agent",
                        "error_code": "PROMPT_AGENT_RUNTIME_FAILED",
                        "error_message": "Error code: 500 - {'error': {'code': 'server_error'}}",
                    },
                ),
                chat_module.format_sse(
                    chat_module.SSEEventType.ERROR,
                    {"message": "marketing-plan-agent failed", "code": "AGENT_RUNTIME_ERROR"},
                ),
            ],
            "text": "",
            "success": False,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "夏のハワイ学生旅行向けプランを企画して",
            "conv-workiq-no-graph-fallback",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": False, "manager_email": "", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
            work_iq_graph_access_token="",
            user_time_zone="Asia/Tokyo",
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert any(
        event_name == chat_module.SSEEventType.ERROR and payload.get("code") == "AGENT_RUNTIME_ERROR"
        for event_name, payload in parsed
    )
    assert "conv-workiq-no-graph-fallback" not in chat_module._pending_approvals


@pytest.mark.asyncio
async def test_workflow_event_generator_uses_foundry_work_iq_tool_event_semantics(monkeypatch) -> None:
    """foundry_tool 実行時は prefetch 名ではなく canonical Foundry Work IQ telemetry を流す。"""

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_access_token, total_steps, include_done
        events: list[str] = []
        if agent_name == "marketing-plan-agent":
            # 実 _execute_agent は Work IQ MCP 呼び出しを確認した場合だけ completed event を送出する
            events.append(
                chat_module._format_tool_event_sse(
                    chat_module._build_agent_tool_event(
                        "workiq_foundry_tool",
                        "completed",
                        agent_name="marketing-plan-agent",
                        step=2,
                        source="workiq",
                        provider="foundry",
                        display_name="Work IQ context tools",
                        source_scope=list((work_iq_session or {}).get("source_scope", [])),
                    )
                )
            )
        return {
            "events": events,
            "text": "analysis output" if agent_name == "data-search-agent" else "plan output",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "夏の北海道プランを企画して",
            "conv-foundry-workiq-semantics",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": False, "manager_email": "", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]

    assert [payload["tool"] for payload in tool_events] == ["workiq_foundry_tool", "workiq_foundry_tool"]
    assert [payload["status"] for payload in tool_events] == ["running", "completed"]
    assert all(payload["provider"] == "foundry" for payload in tool_events)
    assert all(payload["display_name"] == "Work IQ context tools" for payload in tool_events)
    assert all(payload["source_scope"] == ["meeting_notes"] for payload in tool_events)
    assert not any(payload.get("tool") == "generate_workplace_context_brief" for payload in tool_events)


@pytest.mark.asyncio
async def test_workflow_event_generator_marks_work_iq_unavailable_after_legacy_marketing_fallback(monkeypatch) -> None:
    """Prompt Agent 不在で Work IQ connector の無い legacy marketing-plan に退避した場合、Work IQ を completed と偽らない。"""

    class _FakeLegacyAgent:
        async def run(self, user_input: str):
            del user_input
            return SimpleNamespace(output_text="# 沖縄ファミリープラン\nlegacy plan output")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise ValueError("Foundry Agent が未作成です: travel-marketing-plan")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", lambda model_settings=None: _FakeLegacyAgent())
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)
    real_execute_agent = chat_module._execute_agent

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        work_iq_mcp_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
        caller_auth_mode: str = "anonymous",
    ):
        if agent_name == "data-search-agent":
            return {"events": [], "text": "analysis output", "success": True, "latency_seconds": 0.1, "tool_calls": 1}
        return await real_execute_agent(
            agent_name=agent_name,
            agent_step=agent_step,
            user_input=user_input,
            conversation_id=conversation_id,
            model_settings=model_settings,
            workflow_settings=workflow_settings,
            work_iq_session=work_iq_session,
            work_iq_access_token=work_iq_access_token,
            work_iq_mcp_access_token=work_iq_mcp_access_token,
            total_steps=total_steps,
            include_done=include_done,
            caller_auth_mode=caller_auth_mode,
        )

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()
    work_iq_session = {
        "enabled": True,
        "source_scope": ["meeting_notes"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
    }

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "沖縄のファミリープランを企画して",
            "conv-workiq-legacy-fallback",
            {"temperature": 0.2},
            workflow_settings={
                "manager_approval_enabled": False,
                "manager_email": "",
                "marketing_plan_runtime": "foundry_preprovisioned",
                "work_iq_runtime": "foundry_tool",
            },
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
            work_iq_session=work_iq_session,
            work_iq_access_token="foundry-token",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    work_iq_events = [
        payload
        for event_name, payload in parsed
        if event_name == chat_module.SSEEventType.TOOL_EVENT and payload.get("tool") == "workiq_foundry_tool"
    ]

    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert not any(payload.get("status") == "completed" for payload in work_iq_events)
    assert [payload["status"] for payload in work_iq_events] == ["running", "unavailable"]
    assert work_iq_events[-1]["fallback"] == "legacy_marketing_plan"
    # 初回フローの running と legacy 退避の unavailable は同じ試行として UI で束ねられる
    assert work_iq_events[0]["invocation_id"]
    assert work_iq_events[0]["invocation_id"] == work_iq_events[1]["invocation_id"]
    assert work_iq_session["status"] == "unavailable"


@pytest.mark.asyncio
async def test_refine_events_marks_work_iq_unavailable_after_prior_success_and_legacy_fallback(monkeypatch) -> None:
    """前 revision で Work IQ が成功していても、修正が legacy marketing-plan に退避したら stale な成功状態を消して unavailable を報告する。"""
    from src.work_iq_session import sanitize_work_iq_session_for_storage

    class _FakeLegacyAgent:
        async def run(self, user_input: str):
            del user_input
            return SimpleNamespace(output_text="# 沖縄ファミリープラン\nlegacy revision output")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise ValueError("Foundry Agent が未作成です: travel-marketing-plan")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", lambda model_settings=None: _FakeLegacyAgent())
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)
    chat_module._pending_approvals.clear()
    work_iq_session = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "status": "completed",
    }
    chat_module._build_foundry_workiq_source_metadata(work_iq_session)
    assert work_iq_session["brief_source_metadata"][0]["status"] == "connector_used"
    chat_module._pending_approvals["conv-refine-workiq-legacy"] = {
        "user_input": "沖縄のファミリープランを企画して",
        "analysis_markdown": "分析結果",
        "plan_markdown": "# 沖縄ファミリープラン\n初稿",
        "model_settings": None,
        "workflow_settings": {
            "manager_approval_enabled": False,
            "manager_email": "",
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        "work_iq_session": work_iq_session,
    }

    revision_invocation_ids: list[str] = []
    for revision in ("キャッチコピーを爽やかに", "価格表記を見直して"):
        events = [
            event
            async for event in chat_module._refine_events(
                revision,
                "conv-refine-workiq-legacy",
                work_iq_access_token="foundry-token",
            )
        ]
        parsed = [_parse_sse(event) for event in events]
        work_iq_events = [
            payload
            for event_name, payload in parsed
            if event_name == chat_module.SSEEventType.TOOL_EVENT and payload.get("tool") == "workiq_foundry_tool"
        ]

        # 2 回目の修正も前回の legacy 退避で記録した unavailable で止めず、Foundry 経路を再試行する
        assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in parsed)
        assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
        assert [(payload["status"], payload.get("fallback")) for payload in work_iq_events] == [
            ("unavailable", "legacy_marketing_plan")
        ]
        assert "source_metadata" not in work_iq_events[0]
        assert work_iq_session["status"] == "unavailable"
        assert "brief_source_metadata" not in work_iq_session
        assert "connector_used" not in json.dumps(work_iq_session, ensure_ascii=False)
        revision_invocation_ids.append(work_iq_events[0]["invocation_id"])

    # 同一 version 内の別 revision の Work IQ 試行は UI の collapse で潰れないよう別 ID を持つ
    assert all(revision_invocation_ids)
    assert len(set(revision_invocation_ids)) == 2

    stored_context = chat_module._get_pending_approval_context_from_memory("conv-refine-workiq-legacy")
    assert stored_context is not None
    assert stored_context["work_iq_session"]["status"] == "unavailable"
    # Cosmos 復元後も legacy 退避由来の unavailable と判別できる
    assert sanitize_work_iq_session_for_storage(work_iq_session)["fallback_reason"] == "legacy_marketing_plan"


def _install_legacy_marketing_plan_fallback(monkeypatch) -> None:
    """Foundry Prompt Agent 不在で legacy marketing-plan に退避する状況を再現する。"""

    class _FakeLegacyAgent:
        async def run(self, user_input: str):
            del user_input
            return SimpleNamespace(output_text="# 沖縄ファミリープラン\nlegacy revision output")

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise ValueError("Foundry Agent が未作成です: travel-marketing-plan")

    monkeypatch.setattr("src.agents.create_marketing_plan_agent", lambda model_settings=None: _FakeLegacyAgent())
    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)


def _store_foundry_work_iq_pending_context(conversation_id: str, work_iq_session: dict) -> None:
    chat_module._pending_approvals.clear()
    chat_module._pending_approvals[conversation_id] = {
        "user_input": "沖縄のファミリープランを企画して",
        "analysis_markdown": "分析結果",
        "plan_markdown": "# 沖縄ファミリープラン\n初稿",
        "model_settings": None,
        "workflow_settings": {
            "manager_approval_enabled": False,
            "manager_email": "",
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        "work_iq_session": work_iq_session,
    }


@pytest.mark.asyncio
async def test_refine_events_clears_foundry_attribution_over_saved_graph_brief_after_legacy_fallback(monkeypatch) -> None:
    """Graph brief 保存済み + 前 revision の Foundry connector_used でも、legacy 退避した修正では Foundry 帰属を消す。"""
    _install_legacy_marketing_plan_fallback(monkeypatch)
    graph_metadata = {"source": "emails", "label": "メール", "status": "completed", "count": 2}
    work_iq_session = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "brief_summary": "Graph 先読みで取得した職場コンテキストの要約",
        "brief_source_metadata": [
            dict(graph_metadata),
            {"source": "meeting_notes", "label": "会議メモ", "status": "connector_used"},
        ],
        "status": "completed",
    }
    _store_foundry_work_iq_pending_context("conv-refine-workiq-graph-brief", work_iq_session)

    events = [
        event
        async for event in chat_module._refine_events(
            "キャッチコピーを爽やかに",
            "conv-refine-workiq-graph-brief",
            work_iq_access_token="foundry-token",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    work_iq_events = [
        payload
        for event_name, payload in parsed
        if event_name == chat_module.SSEEventType.TOOL_EVENT and payload.get("tool") == "workiq_foundry_tool"
    ]

    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in parsed)
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert [(payload["status"], payload.get("fallback")) for payload in work_iq_events] == [
        ("unavailable", "legacy_marketing_plan")
    ]
    assert work_iq_events[0]["invocation_id"]
    assert "source_metadata" not in work_iq_events[0]
    assert work_iq_session["status"] == "unavailable"
    assert work_iq_session["warning_code"] == "unavailable"
    assert work_iq_session["fallback_reason"] == "legacy_marketing_plan"
    assert work_iq_session["brief_summary"] == "Graph 先読みで取得した職場コンテキストの要約"
    assert work_iq_session["brief_source_metadata"] == [graph_metadata]
    assert "connector_used" not in json.dumps(work_iq_session, ensure_ascii=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prior_status", "prior_fallback_reason"),
    [("unavailable", "legacy_marketing_plan"), ("completed", None)],
)
async def test_refine_events_missing_token_block_does_not_persist_auth_required(
    monkeypatch, prior_status: str, prior_fallback_reason: str | None
) -> None:
    """token 欠落の一時的な拒否で保存済み session を auth_required に書き換えず、次の token 付き修正を止めない。"""
    _install_legacy_marketing_plan_fallback(monkeypatch)
    work_iq_session = {
        "enabled": True,
        "source_scope": ["meeting_notes"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "status": prior_status,
    }
    if prior_fallback_reason:
        work_iq_session["warning_code"] = prior_status
        work_iq_session["fallback_reason"] = prior_fallback_reason
    conversation_id = "conv-refine-workiq-missing-token"
    _store_foundry_work_iq_pending_context(conversation_id, work_iq_session)
    stored_before = dict(work_iq_session)

    blocked = [_parse_sse(event) async for event in chat_module._refine_events("価格表記を見直して", conversation_id)]

    assert [(event_name, payload.get("status") or payload.get("code")) for event_name, payload in blocked] == [
        (chat_module.SSEEventType.TOOL_EVENT, "auth_required"),
        (chat_module.SSEEventType.ERROR, "WORKIQ_AUTH_REQUIRED"),
    ]
    stored_context = chat_module._get_pending_approval_context_from_memory(conversation_id)
    assert stored_context is not None
    assert stored_context["work_iq_session"] == stored_before

    retried = [
        _parse_sse(event)
        async for event in chat_module._refine_events(
            "価格表記を見直して",
            conversation_id,
            work_iq_access_token="foundry-token",
        )
    ]

    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _payload in retried)
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in retried)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("brief_source_metadata", "expected_sources"),
    [
        (
            [
                {"source": "meeting_notes", "label": "会議メモ", "status": "connector_used"},
                {"source": "emails", "label": "メール", "status": "connector_used"},
            ],
            None,
        ),
        (
            [
                {"source": "emails", "label": "メール", "status": "completed", "count": 2},
                {"source": "meeting_notes", "label": "会議メモ", "status": "connector_used"},
            ],
            ["emails"],
        ),
    ],
    ids=["connector_used_only", "graph_and_connector_used"],
)
async def test_refine_events_missing_token_block_strips_stale_connector_used_metadata(
    brief_source_metadata: list[dict], expected_sources: list[str] | None
) -> None:
    """前 revision の Foundry 成功後に token 欠落で拒否した auth_required は stale な connector_used を載せない。"""
    work_iq_session = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "status": "completed",
        "brief_source_metadata": brief_source_metadata,
    }
    conversation_id = "conv-refine-workiq-stale-connector"
    _store_foundry_work_iq_pending_context(conversation_id, work_iq_session)

    blocked = [_parse_sse(event) async for event in chat_module._refine_events("価格表記を見直して", conversation_id)]

    tool_events = [payload for event_name, payload in blocked if event_name == chat_module.SSEEventType.TOOL_EVENT]
    assert [(payload["tool"], payload["status"]) for payload in tool_events] == [("workiq_foundry_tool", "auth_required")]
    assert "connector_used" not in json.dumps(tool_events[0], ensure_ascii=False)
    if expected_sources is None:
        assert "source_metadata" not in tool_events[0]
    else:
        assert [item["source"] for item in tool_events[0]["source_metadata"]] == expected_sources
    # 実際に Work IQ が成功した completed event では connector_used badge を維持する
    completed_event = chat_module._build_work_iq_tool_event_data(
        work_iq_session,
        "completed",
        work_iq_runtime="foundry_tool",
    )
    assert any(item["status"] == "connector_used" for item in completed_event["source_metadata"])


_SUFFICIENT_ANALYSIS_TEXT = "## 分析結果\n- 30 代ファミリー層の沖縄予約が前年比で増加"


def _new_foundry_work_iq_initial_session() -> dict:
    return {
        "enabled": True,
        "source_scope": ["meeting_notes"],
        "auth_mode": "delegated",
        "owner_oid": "oid-123",
        "owner_tid": "tid-123",
        "owner_upn": "user@example.com",
        "brief_source_metadata": [{"source": "meeting_notes", "label": "会議メモ", "status": "connector_used"}],
    }


def _install_stub_analysis_with_real_marketing_plan(
    monkeypatch,
    *,
    analysis_text: str = _SUFFICIENT_ANALYSIS_TEXT,
    prompt_agent_error: Exception | None = None,
    execute_agent_error: Exception | None = None,
) -> None:
    """data-search は stub にし、marketing-plan は実 `_execute_agent` の Foundry Work IQ 経路で実行する。"""
    real_execute_agent = chat_module._execute_agent

    def fake_run_marketing_plan_prompt_agent(*args, **kwargs):
        del args, kwargs
        raise prompt_agent_error or AssertionError("marketing-plan Prompt Agent は呼ばれない想定")

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        work_iq_mcp_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
        caller_auth_mode: str = "anonymous",
        work_iq_invocation_id: str = "",
    ):
        if agent_name == "data-search-agent":
            return {"events": [], "text": analysis_text, "success": True, "latency_seconds": 0.1, "tool_calls": 1}
        if execute_agent_error is not None:
            raise execute_agent_error
        return await real_execute_agent(
            agent_name=agent_name,
            agent_step=agent_step,
            user_input=user_input,
            conversation_id=conversation_id,
            model_settings=model_settings,
            workflow_settings=workflow_settings,
            work_iq_session=work_iq_session,
            work_iq_access_token=work_iq_access_token,
            work_iq_mcp_access_token=work_iq_mcp_access_token,
            total_steps=total_steps,
            include_done=include_done,
            caller_auth_mode=caller_auth_mode,
            work_iq_invocation_id=work_iq_invocation_id,
        )

    monkeypatch.setattr("src.foundry_prompt_agents.run_marketing_plan_prompt_agent", fake_run_marketing_plan_prompt_agent)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()


async def _collect_foundry_work_iq_workflow(
    parsed: list[tuple[str, dict]],
    work_iq_session: dict,
    conversation_id: str,
) -> None:
    async for event in chat_module.workflow_event_generator(
        "沖縄のファミリープランを企画して",
        conversation_id,
        {"temperature": 0.2},
        workflow_settings={
            "manager_approval_enabled": False,
            "manager_email": "",
            "marketing_plan_runtime": "foundry_preprovisioned",
            "work_iq_runtime": "foundry_tool",
        },
        conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes"]},
        work_iq_session=work_iq_session,
        work_iq_access_token="foundry-token",
    ):
        parsed.append(_parse_sse(event))


def _work_iq_foundry_events(parsed: list[tuple[str, dict]]) -> list[dict]:
    return [
        payload
        for event_name, payload in parsed
        if event_name == chat_module.SSEEventType.TOOL_EVENT and payload.get("tool") == "workiq_foundry_tool"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("analysis_text", "prompt_agent_error", "expected_error_code"),
    [
        ("", None, "INSUFFICIENT_ANALYSIS_INPUT"),
        (
            _SUFFICIENT_ANALYSIS_TEXT,
            RuntimeError("The API deployment for this resource does not exist."),
            "MODEL_DEPLOYMENT_UNAVAILABLE",
        ),
        (
            _SUFFICIENT_ANALYSIS_TEXT,
            RuntimeError("invalid_request_error: upstream rejected the request"),
            "AGENT_RUNTIME_ERROR",
        ),
    ],
    ids=["insufficient_analysis", "deployment_unavailable", "agent_runtime_failure"],
)
async def test_workflow_event_generator_closes_running_work_iq_on_early_exit(
    monkeypatch,
    analysis_text: str,
    prompt_agent_error: Exception | None,
    expected_error_code: str,
) -> None:
    """running 送出後の早期終了でも同じ invocation の終端 failed を 1 件だけ送り、spinner を残さない。"""
    _install_stub_analysis_with_real_marketing_plan(
        monkeypatch,
        analysis_text=analysis_text,
        prompt_agent_error=prompt_agent_error,
    )
    work_iq_session = _new_foundry_work_iq_initial_session()
    parsed: list[tuple[str, dict]] = []

    await _collect_foundry_work_iq_workflow(parsed, work_iq_session, f"conv-workiq-early-exit-{expected_error_code}")

    work_iq_events = _work_iq_foundry_events(parsed)
    assert [payload["status"] for payload in work_iq_events] == ["running", "failed"]
    assert work_iq_events[0]["invocation_id"]
    assert work_iq_events[1]["invocation_id"] == work_iq_events[0]["invocation_id"]
    assert work_iq_events[1]["error_code"] == "WORKIQ_NOT_COMPLETED"
    assert expected_error_code in work_iq_events[1]["error_message"]
    assert "connector_used" not in json.dumps(work_iq_events, ensure_ascii=False)
    assert any(
        event_name == chat_module.SSEEventType.ERROR and payload.get("code") == expected_error_code
        for event_name, payload in parsed
    )
    assert not any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _payload in parsed)
    assert work_iq_session["status"] == "failed"
    assert "brief_source_metadata" not in work_iq_session


@pytest.mark.asyncio
async def test_workflow_event_generator_does_not_duplicate_terminal_work_iq_after_timeout(monkeypatch) -> None:
    """`_execute_agent` が timeout 終端を送出済みなら早期終了時に failed を重ねない。"""
    _install_stub_analysis_with_real_marketing_plan(
        monkeypatch,
        prompt_agent_error=TimeoutError("Foundry Work IQ connector timed out after 120s"),
    )
    work_iq_session = _new_foundry_work_iq_initial_session()
    parsed: list[tuple[str, dict]] = []

    await _collect_foundry_work_iq_workflow(parsed, work_iq_session, "conv-workiq-timeout-no-dup")

    work_iq_events = _work_iq_foundry_events(parsed)
    assert [payload["status"] for payload in work_iq_events] == ["running", "timeout"]
    assert work_iq_events[1]["invocation_id"] == work_iq_events[0]["invocation_id"]
    assert work_iq_session["status"] == "timeout"


@pytest.mark.asyncio
async def test_workflow_event_generator_closes_running_work_iq_before_unhandled_exception(monkeypatch) -> None:
    """想定外の例外でも running を終端 failed で閉じてから例外を伝播する。"""
    _install_stub_analysis_with_real_marketing_plan(
        monkeypatch,
        execute_agent_error=RuntimeError("unexpected marketing-plan crash"),
    )
    work_iq_session = _new_foundry_work_iq_initial_session()
    parsed: list[tuple[str, dict]] = []

    with pytest.raises(RuntimeError, match="unexpected marketing-plan crash"):
        await _collect_foundry_work_iq_workflow(parsed, work_iq_session, "conv-workiq-unhandled-exception")

    work_iq_events = _work_iq_foundry_events(parsed)
    assert [payload["status"] for payload in work_iq_events] == ["running", "failed"]
    assert work_iq_events[1]["invocation_id"] == work_iq_events[0]["invocation_id"]
    assert "UNHANDLED_EXCEPTION" in work_iq_events[1]["error_message"]
    assert work_iq_session["status"] == "failed"


def test_build_foundry_workiq_source_metadata_marks_selected_sources_connector_used() -> None:
    """Foundry MCP 成功時は選択ソースに connector_used と非機密 summary を付ける。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails", "documents_notes"],
    }

    metadata = chat_module._build_foundry_workiq_source_metadata(session)

    assert [(item["source"], item["status"]) for item in metadata] == [
        ("meeting_notes", "connector_used"),
        ("emails", "connector_used"),
        ("documents_notes", "connector_used"),
    ]
    assert all(item.get("label") for item in metadata)
    assert all("件数・原文プレビューは表示しません" in str(item.get("summary")) for item in metadata)
    # session にも永続化される (再開時に UI 状態を復元できる)
    assert session["brief_source_metadata"] == metadata


def test_build_foundry_workiq_source_metadata_filters_invalid_sources() -> None:
    """allow-list 外のソース名と空文字は除外し、重複も除去する。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes", "unknown_source", "", "meeting_notes", "emails"],
    }

    metadata = chat_module._build_foundry_workiq_source_metadata(session)

    assert [(item["source"], item["status"]) for item in metadata] == [
        ("meeting_notes", "connector_used"),
        ("emails", "connector_used"),
    ]


def test_build_foundry_workiq_source_metadata_empty_scope_clears_session_metadata() -> None:
    """source_scope が空なら brief_source_metadata は session から消す。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": [],
        "brief_source_metadata": [{"source": "emails", "status": "completed"}],
    }

    metadata = chat_module._build_foundry_workiq_source_metadata(session)

    assert metadata == []
    assert "brief_source_metadata" not in session


def test_build_foundry_workiq_source_metadata_handles_invalid_session() -> None:
    """session が None や非 dict なら空リストを返し副作用を起こさない。"""
    assert chat_module._build_foundry_workiq_source_metadata(None) == []
    assert chat_module._build_foundry_workiq_source_metadata({"enabled": True}) == []
    assert chat_module._build_foundry_workiq_source_metadata({"enabled": True, "source_scope": "not-a-list"}) == []


def test_build_work_iq_tool_event_data_propagates_source_metadata_from_session() -> None:
    """session に brief_source_metadata がある場合、tool_event SSE payload に source_metadata を載せる。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "brief_source_metadata": [
            {"source": "meeting_notes", "status": "connector_used"},
            {"source": "emails", "status": "connector_used"},
        ],
    }

    payload = chat_module._build_work_iq_tool_event_data(
        session,
        "completed",
        work_iq_runtime="foundry_tool",
    )

    assert payload["tool"] == "workiq_foundry_tool"
    assert payload["status"] == "completed"
    assert payload["source_scope"] == ["meeting_notes", "emails"]
    assert payload.get("source_metadata") == [
        {"source": "meeting_notes", "status": "connector_used"},
        {"source": "emails", "status": "connector_used"},
    ]


def test_build_work_iq_tool_event_data_omits_source_metadata_when_session_has_none() -> None:
    """session に brief_source_metadata が無いときは source_metadata field を含めない。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes"],
    }

    payload = chat_module._build_work_iq_tool_event_data(
        session,
        "running",
        work_iq_runtime="foundry_tool",
    )

    assert "source_metadata" not in payload


def test_format_work_iq_brief_for_prompt_skips_connector_used_in_source_listing() -> None:
    """status=connector_used のみのソースは prompt の '参照ソース' に列挙しない (LLM 過信防止)。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "brief_summary": "今週のチームは秋の京都プランを議論していました。",
        "brief_source_metadata": [
            {"source": "meeting_notes", "status": "connector_used"},
            {"source": "emails", "status": "connector_used"},
        ],
    }

    prompt = chat_module._format_work_iq_brief_for_prompt(session)

    assert "## Work IQ の職場コンテキスト" in prompt
    assert "今週のチーム" in prompt
    # connector_used のみのソースは "参照ソース" 行に出さない
    assert "### 参照ソース" not in prompt
    assert "会議メモ" not in prompt
    assert "メール" not in prompt


def test_format_work_iq_brief_for_prompt_keeps_count_based_listing() -> None:
    """count>0 のソース (graph_prefetch path) は従来どおり '参照ソース' に列挙する。"""
    session: dict[str, object] = {
        "enabled": True,
        "source_scope": ["meeting_notes", "emails"],
        "brief_summary": "Graph prefetch result summary.",
        "brief_source_metadata": [
            {"source": "meeting_notes", "label": "会議メモ", "count": 3},
            {"source": "emails", "label": "メール", "count": 2},
        ],
    }

    prompt = chat_module._format_work_iq_brief_for_prompt(session)

    assert "### 参照ソース" in prompt
    assert "- 会議メモ: 3 件" in prompt
    assert "- メール: 2 件" in prompt


@pytest.mark.asyncio
async def test_workflow_event_generator_propagates_connector_used_source_metadata(monkeypatch) -> None:
    """Foundry MCP 成功 simulation: completed tool_event に per-source connector_used metadata が乗る。"""

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: chat_module.WorkflowSettings | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_access_token
        del total_steps, include_done
        events: list[str] = []
        # 実 foundry 成功 path が brief_source_metadata を populate し、確認済み completed event を出すのを simulate する
        if (
            agent_name == "marketing-plan-agent"
            and isinstance(work_iq_session, dict)
            and work_iq_session.get("enabled")
        ):
            source_metadata = chat_module._build_foundry_workiq_source_metadata(work_iq_session)
            events.append(
                chat_module._format_tool_event_sse(
                    chat_module._build_agent_tool_event(
                        "workiq_foundry_tool",
                        "completed",
                        agent_name="marketing-plan-agent",
                        step=2,
                        source="workiq",
                        provider="foundry",
                        display_name="Work IQ context tools",
                        source_scope=list(work_iq_session.get("source_scope", [])),
                        source_metadata=source_metadata or None,
                    )
                )
            )
        return {
            "events": events,
            "text": "analysis output" if agent_name == "data-search-agent" else "plan output",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [
        event
        async for event in chat_module.workflow_event_generator(
            "夏の北海道プランを企画して",
            "conv-foundry-workiq-source-metadata",
            {"temperature": 0.2},
            workflow_settings={"manager_approval_enabled": False, "manager_email": "", "work_iq_runtime": "foundry_tool"},
            conversation_settings={"work_iq_enabled": True, "source_scope": ["meeting_notes", "emails"]},
            work_iq_session={
                "enabled": True,
                "source_scope": ["meeting_notes", "emails"],
                "auth_mode": "delegated",
                "owner_oid": "oid-123",
                "owner_tid": "tid-123",
                "owner_upn": "user@example.com",
            },
            work_iq_access_token="foundry-token",
        )
    ]
    parsed = [_parse_sse(event) for event in events]
    tool_events = [payload for event_name, payload in parsed if event_name == chat_module.SSEEventType.TOOL_EVENT]

    completed_events = [p for p in tool_events if p.get("tool") == "workiq_foundry_tool" and p.get("status") == "completed"]
    assert completed_events, "expected at least one workiq_foundry_tool completed event"
    completed = completed_events[-1]
    source_metadata = completed.get("source_metadata")
    assert isinstance(source_metadata, list)
    assert [(item["source"], item["status"]) for item in source_metadata] == [
        ("meeting_notes", "connector_used"),
        ("emails", "connector_used"),
    ]
    assert all("件数・原文プレビューは表示しません" in item["summary"] for item in source_metadata)


@pytest.mark.asyncio
async def test_refine_events_reuse_pending_plan_context(monkeypatch) -> None:
    """承認待ちの修正では元の分析・企画書を含めて Agent2 を再実行する"""
    chat_module._pending_approvals.clear()
    chat_module._pending_approvals["conv-pending"] = {
        "user_input": "春の沖縄ファミリープランを作成",
        "analysis_markdown": "分析結果",
        "plan_markdown": "現在の企画書",
        "model_settings": {"top_p": 0.9},
    }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured["agent_name"] = agent_name
        captured["user_input"] = user_input
        captured["model_settings"] = model_settings
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": "修正版企画書", "agent": agent_name},
                )
            ],
            "text": "修正版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    events = [event async for event in chat_module._refine_events("キャッチコピーをもっと爽やかに", "conv-pending")]
    parsed = [_parse_sse(event) for event in events]

    assert captured["agent_name"] == "marketing-plan-agent"
    assert "現在の企画書" in str(captured["user_input"])
    assert captured["model_settings"] == {"top_p": 0.9}
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _ in parsed)


@pytest.mark.asyncio
async def test_refine_events_completed_conversation_ignores_foundry_tool_when_work_iq_not_reused(monkeypatch) -> None:
    """完了後の通常修正では Work IQ tool を再実行しない runtime に補正する。"""

    captured: dict[str, object] = {}

    async def fake_load_pending_approval_context(_conversation_id: str, owner_id: str | None = None, approval_token: str | None = None):
        del owner_id
        return None

    async def fake_run_single_agent(
        agent_name: str,
        step: int,
        user_input: str,
        conversation_id: str,
        workflow_settings: dict | None = None,
        work_iq_access_token: str = "",
    ):
        del agent_name, step, user_input, conversation_id
        captured["workflow_settings"] = workflow_settings
        captured["work_iq_access_token"] = work_iq_access_token
        yield chat_module.format_sse(chat_module.SSEEventType.DONE, {"conversation_id": "conv-completed-refine"})

    monkeypatch.setattr(chat_module, "_load_pending_approval_context", fake_load_pending_approval_context)
    monkeypatch.setattr(chat_module, "_run_single_agent", fake_run_single_agent)
    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {
            "project_endpoint": "https://example.test",
            "marketing_plan_runtime": "legacy",
            "work_iq_runtime": "foundry_tool",
        },
    )

    events = [
        event
        async for event in chat_module._refine_events(
            "キャッチコピーをもっと爽やかに",
            "conv-completed-refine",
            work_iq_access_token="delegated-token",
        )
    ]

    assert events
    assert captured["workflow_settings"] == {
        "manager_approval_enabled": False,
        "manager_email": "",
        "marketing_plan_runtime": "legacy",
        "work_iq_runtime": "graph_prefetch",
        "data_search_runtime": "foundry_preprovisioned",
    }
    assert captured["work_iq_access_token"] == "delegated-token"


@pytest.mark.asyncio
async def test_refine_events_uses_mcp_brief_for_evaluation_feedback(monkeypatch) -> None:
    """品質評価の改善では MCP ブリーフを優先利用する"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "沖縄向け春休みプランを作って",
            "metadata": {"user_messages": ["沖縄向け春休みプランを作って", "ファミリー訴求を強めたい"]},
            "messages": [
                {"event": "text", "data": {"agent": "data-search-agent", "content": "分析結果"}},
                {"event": "text", "data": {"agent": "marketing-plan-agent", "content": "初稿企画書"}},
                {"event": "text", "data": {"agent": "plan-revision-agent", "content": "修正版企画書"}},
                {"event": "text", "data": {"agent": "regulation-check-agent", "content": "⚠ 最安値表現に注意"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"top_p": 0.9},
                        "workflow_settings": {"manager_approval_enabled": False, "manager_email": ""},
                    },
                },
                {
                    "event": "evaluation_result",
                    "data": {"result": {"builtin": {"relevance": {"score": 2, "reason": "具体性不足"}}}},
                },
            ],
        }

    mcp_capture: dict[str, object] = {}

    async def fake_generate_improvement_brief(**kwargs):
        mcp_capture.update(kwargs)
        return {
            "evaluation_summary": "優先課題 2 件を検出しました。",
            "improvement_brief": "差別化の根拠と注意書きを強化してください。",
            "priority_issues": [
                {
                    "label": "関連性",
                    "reason": "スコア 2.0/5。具体性不足",
                    "suggested_action": "ターゲットに刺さる便益を明確にする",
                }
            ],
            "must_keep": ["タイトル: 春の沖縄ファミリー旅"],
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured["agent_name"] = agent_name
        captured["user_input"] = user_input
        captured["model_settings"] = model_settings
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": "改善版企画書", "agent": agent_name},
                )
            ],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 50,
        }

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: True)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    events = [
        event
        async for event in chat_module._refine_events(
            "以下の品質評価結果に基づいて企画書を改善してください:\n- relevance が低い",
            "conv-eval-mcp",
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert mcp_capture["plan_markdown"] == "修正版企画書"
    assert mcp_capture["regulation_summary"] == "⚠ 最安値表現に注意"
    assert mcp_capture["rejection_history"] == ["ファミリー訴求を強めたい"]
    assert captured["agent_name"] == "marketing-plan-agent"
    assert "## 改善ブリーフ" in str(captured["user_input"])
    assert "## 維持すべき要素" in str(captured["user_input"])
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "generate_improvement_brief"
        and payload.get("source") == "mcp"
        for event_name, payload in parsed
    )
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _ in parsed)


@pytest.mark.asyncio
async def test_refine_events_evaluation_feedback_rotates_approval_token(monkeypatch) -> None:
    """評価フィードバック経由の再 approval でも token を rotate して emit する (Bug B regression)

    Bug B (2026-05-02): _refine_events の評価フィードバック分岐は approval_token を
    生成・保存・emit していなかったため、ラウンド 2 (v2) で approval_request SSE が
    {"approval_token": undefined} を返し、フロントエンドが /approve POST に
    空 token を送ると anonymous lookup が hmac.compare_digest で失敗し
    APPROVAL_CONTEXT_NOT_FOUND エラーになっていた。
    """

    chat_module._pending_approvals.clear()

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "京都の春旅プラン",
            "metadata": {"user_messages": ["京都の春旅プラン"]},
            "messages": [
                {"event": "text", "data": {"agent": "data-search-agent", "content": "分析"}},
                {"event": "text", "data": {"agent": "marketing-plan-agent", "content": "v1 plan"}},
                {"event": "approval_request", "data": {"workflow_settings": {}}},
                {"event": "evaluation_result", "data": {"result": {"builtin": {"relevance": {"score": 2}}}}},
            ],
        }

    async def fake_execute_agent(*args, **kwargs):  # noqa: ANN002, ANN003
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": "v2 plan", "agent": "marketing-plan-agent"},
                )
            ],
            "text": "v2 plan",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 0,
            "total_tokens": 10,
        }

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: False)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    eval_input = "以下の品質評価結果に基づいて企画書を改善してください:\n- relevance が低い"
    events = [
        event
        async for event in chat_module._refine_events(eval_input, "conv-bug-b-eval")
    ]
    parsed = [_parse_sse(event) for event in events]

    approval_events = [
        payload for name, payload in parsed if name == chat_module.SSEEventType.APPROVAL_REQUEST
    ]
    assert len(approval_events) == 1, "評価フィードバック経由でも approval_request は 1 回 emit する"
    emitted_token = approval_events[0].get("approval_token")
    assert isinstance(emitted_token, str) and len(emitted_token) > 0, (
        f"approval_request SSE は approval_token を含む必要がある (Bug B regression): payload={approval_events[0]}"
    )

    stored_context = chat_module._pending_approvals.get("conv-bug-b-eval")
    assert stored_context is not None, "stored pending approval context が存在する"
    assert stored_context.get("approval_token") == emitted_token, (
        "stored context の approval_token と emitted token が一致する"
    )

    correct_token = await chat_module._load_pending_approval_context(
        "conv-bug-b-eval", owner_id=None, approval_token=emitted_token
    )
    assert correct_token is not None, "正しい token なら lookup は成功する (positive)"

    wrong_token_lookup = await chat_module._load_pending_approval_context(
        "conv-bug-b-eval", owner_id=None, approval_token="WRONG_TOKEN_XYZ"
    )
    assert wrong_token_lookup is None, "間違った token は明示的拒否される (security invariant)"

    # anon-* owner からの empty-token lookup は production /approve の失敗パターン。
    # eval-feedback で token 未発行だった頃 (Bug B) はここで context_not_found だった。
    # token rotation 後は anon-* owner + 正しい token なら成功し、空 token は拒否される。
    anon_correct = await chat_module._load_pending_approval_context(
        "conv-bug-b-eval", owner_id="anon-fingerprint-test", approval_token=emitted_token
    )
    assert anon_correct is not None, "anon-* owner でも正しい token があれば lookup できる"

    anon_empty = await chat_module._load_pending_approval_context(
        "conv-bug-b-eval", owner_id="anon-fingerprint-test", approval_token=None
    )
    assert anon_empty is None, "anon-* owner + 空 token は拒否 (Bug B production failure mode)"

    chat_module._pending_approvals.clear()


@pytest.mark.asyncio
async def test_load_pending_approval_context_rejects_stale_token_without_cosmos_fallback(monkeypatch) -> None:
    """In-memory に新 token が存在する間、旧 token の lookup は Cosmos fallback せず即拒否

    rubber-duck pr2-final-rubber-duck blocker #1 (2026-05-02) の defense-in-depth:
    eval-feedback / user-revision で token rotation した直後、Cosmos の outer
    save が完了する前に旧 token POST が来ると、in-memory は新 token で hmac
    mismatch → Cosmos fallback → Cosmos の旧 token doc と一致 → 旧 plan 承認、
    という race が起こりうる。in-memory に同 owner:conv の active pending
    approval が別 token で存在する場合、Cosmos fallback は stale なので reject
    する安全装置を追加した。
    """

    chat_module._pending_approvals.clear()

    owner_id = "anon-fingerprint-stable"
    conv_id = "conv-stale-token-race"
    new_token = "NEW_TOKEN_AFTER_ROTATION_xyz"
    stale_token = "OLD_TOKEN_BEFORE_ROTATION_abc"

    # 新 token を in-memory に store (eval-feedback で rotation した直後の状態)
    chat_module._store_pending_approval_context(
        conv_id,
        {
            "user_input": "test",
            "analysis_markdown": "",
            "plan_markdown": "v2 plan",
            "model_settings": {},
            "workflow_settings": None,
            "approval_scope": "user",
            "manager_callback_token": None,
            "owner_id": owner_id,
            "conversation_settings": None,
            "work_iq_session": None,
            "approval_token": new_token,
        },
    )

    # Cosmos には旧 token + status="awaiting_approval" の doc が残っている
    # (outer save 未完了の race window をシミュレート)
    async def stale_cosmos(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "id": conv_id,
            "status": "awaiting_approval",
            "metadata": {
                "owner_id": owner_id,
                "pending_approval_token": stale_token,
            },
            "messages": [
                {
                    "event": "approval_request",
                    "data": {"plan_markdown": "v1 plan (stale)", "approval_scope": "user"},
                }
            ],
        }

    monkeypatch.setattr(chat_module, "get_conversation", stale_cosmos)

    # 新 token なら成功
    ok = await chat_module._load_pending_approval_context(
        conv_id, owner_id=owner_id, approval_token=new_token
    )
    assert ok is not None, "新 token は in-memory で match して成功"
    assert ok.get("approval_token") == new_token

    # 旧 token は in-memory mismatch → Cosmos fallback すると stale doc に
    # 当たって旧 plan を承認できてしまうため、defensive check で reject する
    stale = await chat_module._load_pending_approval_context(
        conv_id, owner_id=owner_id, approval_token=stale_token
    )
    assert stale is None, (
        "旧 token は in-memory に新 token がある限り即 reject (Cosmos の stale doc に "
        "fallback してはいけない — rubber-duck blocker #1 defense-in-depth)"
    )

    chat_module._pending_approvals.clear()


@pytest.mark.asyncio
async def test_refine_events_falls_back_when_mcp_brief_unavailable(monkeypatch) -> None:
    """MCP が未使用でも従来の改善フローを維持する"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "北海道プランを作って",
            "messages": [
                {"event": "text", "data": {"agent": "plan-revision-agent", "content": "現在の企画書"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"temperature": 0.2},
                        "workflow_settings": {"manager_approval_enabled": False, "manager_email": ""},
                    },
                },
                {"event": "evaluation_result", "data": {"result": {"builtin": {}}}},
            ],
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured["user_input"] = user_input
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    async def fake_generate_improvement_brief(**kwargs):
        return None

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: False)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    events = [
        event
        async for event in chat_module._refine_events(
            "品質評価を踏まえて改善してください",
            "conv-eval-fallback",
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert "## 改善ブリーフ" not in str(captured["user_input"])
    assert "品質評価を踏まえて改善してください" in str(captured["user_input"])
    assert not any(
        event_name == chat_module.SSEEventType.TOOL_EVENT and payload.get("tool") == "generate_improvement_brief"
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_refine_events_emits_failed_tool_event_when_mcp_falls_back(monkeypatch) -> None:
    """MCP が設定済みで失敗した場合は fallback を明示する"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "北海道プランを作って",
            "messages": [
                {"event": "text", "data": {"agent": "plan-revision-agent", "content": "現在の企画書"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"temperature": 0.2},
                        "workflow_settings": {"manager_approval_enabled": False, "manager_email": ""},
                    },
                },
                {"event": "evaluation_result", "data": {"result": {"builtin": {}}}},
            ],
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured["user_input"] = user_input
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    async def fake_generate_improvement_brief(**kwargs):
        return None

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: True)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    events = [
        event
        async for event in chat_module._refine_events(
            "品質評価を踏まえて改善してください",
            "conv-eval-failed-mcp",
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert "品質評価を踏まえて改善してください" in str(captured["user_input"])
    assert any(
        event_name == chat_module.SSEEventType.TOOL_EVENT
        and payload.get("tool") == "generate_improvement_brief"
        and payload.get("status") == "failed"
        and payload.get("source") == "mcp"
        and payload.get("fallback") == "legacy_prompt"
        for event_name, payload in parsed
    )


@pytest.mark.asyncio
async def test_refine_events_evaluation_reuses_saved_work_iq_brief(monkeypatch) -> None:
    """評価ベースの改善でも保存済み Work IQ brief を prompt に再利用する"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "北海道の春プランを作って",
            "metadata": {
                "work_iq_session": {
                    "enabled": True,
                    "source_scope": ["emails"],
                    "auth_mode": "delegated",
                    "owner_oid": "oid-123",
                    "owner_tid": "tid-123",
                    "owner_upn": "user@example.com",
                    "brief_summary": "メールでは上質感を重視し、値引き訴求は弱める方針でした。",
                }
            },
            "messages": [
                {"event": "text", "data": {"agent": "marketing-plan-agent", "content": "現在の企画書"}},
                {"event": "text", "data": {"agent": "data-search-agent", "content": "分析結果"}},
                {"event": "text", "data": {"agent": "regulation-check-agent", "content": "規制結果"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"temperature": 0.2},
                        "workflow_settings": {"manager_approval_enabled": False, "manager_email": ""},
                    },
                },
                {"event": "evaluation_result", "data": {"result": {"builtin": {}}}},
            ],
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured["user_input"] = user_input
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    async def fake_generate_improvement_brief(**kwargs):
        return None

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: False)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "_extract_user_message_history", lambda conversation: ["北海道の春プランを作って"])

    _ = [
        event
        async for event in chat_module._refine_events(
            "品質評価を踏まえて改善してください",
            "conv-eval-workiq",
            chat_module.RefineContext(source="evaluation"),
            work_iq_access_token="delegated-token",
        )
    ]

    assert "Work IQ の職場コンテキスト" in str(captured["user_input"])
    assert "値引き訴求は弱める方針" in str(captured["user_input"])


@pytest.mark.asyncio
async def test_refine_events_evaluation_uses_legacy_runtime_without_work_iq_tool(monkeypatch) -> None:
    """評価ベースの改善再実行では Work IQ tool を再実行しない"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "北海道の春プランを作って",
            "messages": [
                {"event": "text", "data": {"agent": "marketing-plan-agent", "content": "現在の企画書"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"temperature": 0.2},
                        "workflow_settings": {
                            "manager_approval_enabled": False,
                            "manager_email": "",
                            "marketing_plan_runtime": "foundry_preprovisioned",
                            "work_iq_runtime": "foundry_tool",
                        },
                    },
                },
                {"event": "evaluation_result", "data": {"result": {"builtin": {}}}},
            ],
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_name, agent_step, user_input, conversation_id, model_settings, total_steps, include_done
        captured["workflow_settings"] = workflow_settings
        captured["work_iq_session"] = work_iq_session
        captured["work_iq_access_token"] = work_iq_access_token
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    async def fake_generate_improvement_brief(**kwargs):
        return None

    supplied_work_iq_session = {"enabled": True, "source_scope": ["emails"], "auth_mode": "delegated"}
    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: False)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    _ = [
        event
        async for event in chat_module._refine_events(
            "品質評価を踏まえて改善してください",
            "conv-eval-workiq-token",
            chat_module.RefineContext(source="evaluation"),
            work_iq_session=supplied_work_iq_session,
            work_iq_access_token="delegated-token",
        )
    ]

    assert captured["work_iq_session"] is None
    assert captured["work_iq_access_token"] == ""
    assert captured["workflow_settings"] == {
        "manager_approval_enabled": False,
        "manager_email": "",
        "marketing_plan_runtime": "legacy",
        "work_iq_runtime": "graph_prefetch",
        "data_search_runtime": "legacy",
    }


@pytest.mark.asyncio
async def test_refine_events_evaluation_does_not_require_work_iq_token(monkeypatch) -> None:
    """評価ベース改善では既存企画書を使うため Work IQ token を要求しない"""

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        return {
            "input": "北海道の春プランを作って",
            "messages": [
                {"event": "text", "data": {"agent": "marketing-plan-agent", "content": "現在の企画書"}},
                {
                    "event": "approval_request",
                    "data": {
                        "model_settings": {"temperature": 0.2},
                        "workflow_settings": {
                            "manager_approval_enabled": False,
                            "manager_email": "",
                            "marketing_plan_runtime": "foundry_preprovisioned",
                            "work_iq_runtime": "foundry_tool",
                        },
                    },
                },
                {"event": "evaluation_result", "data": {"result": {"builtin": {}}}},
            ],
            "metadata": {
                "work_iq_session": {"enabled": True, "source_scope": ["emails"], "auth_mode": "delegated"}
            },
        }

    captured: dict[str, object] = {}

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_name, agent_step, conversation_id, model_settings, total_steps, include_done
        captured["user_input"] = user_input
        captured["workflow_settings"] = workflow_settings
        captured["work_iq_session"] = work_iq_session
        captured["work_iq_access_token"] = work_iq_access_token
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    async def fake_generate_improvement_brief(**kwargs):
        return None

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "is_improvement_mcp_configured", lambda: False)
    monkeypatch.setattr(chat_module, "generate_improvement_brief", fake_generate_improvement_brief)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)

    events = [
        event
        async for event in chat_module._refine_events(
            "品質評価を踏まえて改善してください",
            "conv-eval-workiq-no-token",
            chat_module.RefineContext(source="evaluation"),
        )
    ]
    parsed = [_parse_sse(event) for event in events]

    assert captured["work_iq_session"] is None
    assert captured["work_iq_access_token"] == ""
    assert captured["workflow_settings"] == {
        "manager_approval_enabled": False,
        "manager_email": "",
        "marketing_plan_runtime": "legacy",
        "work_iq_runtime": "graph_prefetch",
        "data_search_runtime": "legacy",
    }
    assert "Work IQ tool を再実行せず" in str(captured["user_input"])
    assert not any(event_name == chat_module.SSEEventType.ERROR for event_name, _ in parsed)
    assert any(event_name == chat_module.SSEEventType.APPROVAL_REQUEST for event_name, _ in parsed)


@pytest.mark.asyncio
async def test_refine_events_post_completion_uses_legacy_keyword_path(monkeypatch, caplog) -> None:
    """`source='post_completion'` の refine は legacy keyword path で動く (現状挙動維持)。

    Observability fix 2026-05-05: completed RefineChat が refineContext なしで送信する
    と、duplicate refine round が発生した場合の root cause 切り分けが困難。frontend は
    `source='post_completion'` を必ず付けるが、backend は behavior を変えず legacy path
    のまま動かす (image/regulation などの単一エージェント rerun を維持)。warn log は
    refine_context が明示的に渡された時には fire しないことを確認する。
    """

    captured_calls: list[dict[str, object]] = []

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings
        del workflow_settings, work_iq_session, work_iq_access_token, total_steps
        captured_calls.append({"agent_name": agent_name, "include_done": include_done})
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {
            "project_endpoint": "https://example.test/project",
            "marketing_plan_runtime": "legacy",
            "work_iq_runtime": "graph_prefetch",
            "data_search_runtime": "legacy",
        },
    )

    with caplog.at_level("WARNING", logger="src.api.chat"):
        _ = [
            event
            async for event in chat_module._refine_events(
                "もっと明るくして",
                "conv-post-completion",
                chat_module.RefineContext(source="post_completion"),
            )
        ]

    # explicit refine_context なので warn log は fire しない (regression 検知器を誤発火させない)
    warn_records = [
        rec for rec in caplog.records
        if rec.levelname == "WARNING" and "refine without explicit refineContext" in rec.getMessage()
    ]
    assert warn_records == []

    # text に keyword「明るく」が含まれているので legacy path で brochure-gen-agent が呼ばれる
    # (observability-only fix: behavior は変えない、現状維持)
    assert any(call["agent_name"] == "brochure-gen-agent" for call in captured_calls)


@pytest.mark.asyncio
async def test_refine_events_without_context_warns(monkeypatch, caplog) -> None:
    """refine_context なしで refine を呼ぶと warn log を残す (frontend regression 検知用)。"""

    captured_calls: list[dict[str, object]] = []

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        captured_calls.append(
            {
                "agent_name": agent_name,
                "agent_step": agent_step,
                "include_done": include_done,
            }
        )
        return {
            "events": [],
            "text": "改善版企画書",
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 20,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {
            "project_endpoint": "https://example.test/project",
            "marketing_plan_runtime": "legacy",
            "work_iq_runtime": "graph_prefetch",
            "data_search_runtime": "legacy",
        },
    )

    with caplog.at_level("WARNING", logger="src.api.chat"):
        events = [
            event
            async for event in chat_module._refine_events(
                "もっと明るくして",
                "conv-no-context",
                None,
            )
        ]

    # warn log が記録される (frontend が refineContext を送り忘れている可能性を観測可能に)
    warn_records = [
        rec for rec in caplog.records
        if rec.levelname == "WARNING" and "refine without explicit refineContext" in rec.getMessage()
    ]
    assert len(warn_records) >= 1
    assert "conv-no-context" in warn_records[0].getMessage()

    # legacy heuristic は依然として動く (backward compatibility): text に「明るく」が
    # 含まれるので brochure-gen-agent に routing されるはず
    assert any(call["agent_name"] == "brochure-gen-agent" for call in captured_calls)
    # legacy path は include_done=True を保つ (frontend が完了を検知できるように)
    assert any(call["include_done"] is True for call in captured_calls)
    # SSE 出力は events リストに依存 (mocked agent returns events=[]、無問題)
    assert isinstance(events, list)
    assert any(call["include_done"] is True for call in captured_calls)
    # SSE 出力は events リストに依存 (mocked agent returns events=[]、無問題)
    assert isinstance(events, list)


@pytest.mark.asyncio
async def test_refine_context_accepts_post_completion_source() -> None:
    """RefineContext は 'post_completion' を valid source として accept する。"""

    ctx = chat_module.RefineContext(source="post_completion", artifact_version=2)
    assert ctx.source == "post_completion"
    assert ctx.artifact_version == 2

    # 既存の 'evaluation' も引き続き valid
    ctx_eval = chat_module.RefineContext(source="evaluation", artifact_version=1)
    assert ctx_eval.source == "evaluation"


@pytest.mark.asyncio
async def test_post_approval_uses_revised_plan_for_review_and_logic_app(monkeypatch) -> None:
    """承認後の品質レビューと Logic Apps 連携は修正版企画書を使う"""

    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {"project_endpoint": "https://example.test/project", "content_understanding_endpoint": ""},
    )

    async def fake_load_pending(_conversation_id, owner_id: str | None = None, approval_token: str | None = None):
        return {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "旧企画書",
            "model_settings": {"temperature": 0.3},
        }

    review_inputs: list[str] = []
    logic_app_calls: list[dict[str, str]] = []
    popped_video_conversation_ids: list[str] = []

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        payload_by_agent = {
            "regulation-check-agent": "規制チェック結果",
            "plan-revision-agent": "修正版企画書",
            "brochure-gen-agent": "```html\n<html><body>brochure</body></html>\n```",
            "video-gen-agent": '{"status": "submitted"}',
        }
        text = payload_by_agent[agent_name]
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": text, "agent": agent_name},
                )
            ],
            "text": text,
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 10,
        }

    async def fake_quality_review(review_input: str):
        review_inputs.append(review_input)
        return []

    async def fake_trigger_logic_app(conversation_id: str, plan_markdown: str, brochure_html: str):
        logic_app_calls.append(
            {
                "conversation_id": conversation_id,
                "plan_markdown": plan_markdown,
                "brochure_html": brochure_html,
            }
        )

    def fake_pop_pending_video_job(conversation_id: str):
        popped_video_conversation_ids.append(conversation_id)
        return None

    async def fake_poll_video_job(job_id: str, max_wait: int = 120):
        return None

    monkeypatch.setattr(chat_module, "_load_pending_approval_context", fake_load_pending)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "_maybe_run_quality_review", fake_quality_review)
    monkeypatch.setattr(chat_module, "_trigger_logic_app", fake_trigger_logic_app)
    monkeypatch.setattr("src.agents.video_gen.pop_pending_video_job", fake_pop_pending_video_job)
    monkeypatch.setattr("src.agents.video_gen.poll_video_job", fake_poll_video_job)

    events = [event async for event in chat_module._post_approval_events("承認", "conv-revised")]
    assert events
    assert review_inputs and "修正版企画書" in review_inputs[0]
    assert "旧企画書" not in review_inputs[0]
    assert logic_app_calls == [
        {
            "conversation_id": "conv-revised",
            "plan_markdown": "修正版企画書",
            "brochure_html": "<html><body>brochure</body></html>",
        }
    ]
    assert popped_video_conversation_ids == ["conv-revised"]


def test_build_video_poll_completion_events_returns_timeout_message_for_missing_video() -> None:
    """動画 URL を回収できない場合は明示的な warning メッセージを返す"""

    events = chat_module._build_video_poll_completion_events(None, background_update=True)

    assert events == [
        {
            "event": "text",
            "data": {
                "content": "⚠️ 販促動画の生成完了を確認できませんでした。Photo Avatar ジョブがタイムアウトまたは失敗した可能性があります。",
                "agent": "video-gen-agent",
                "content_type": "text",
                "background_update": True,
            },
        }
    ]


def test_build_video_poll_completion_events_returns_failure_detail() -> None:
    """動画ジョブ失敗時は timeout ではなく失敗詳細を返す"""

    events = chat_module._build_video_poll_completion_events(
        {
            "status": "failed",
            "video_url": None,
            "message": "Unsupported gesture for lisa/casual-sitting.",
        },
        background_update=True,
    )

    assert events == [
        {
            "event": "text",
            "data": {
                "content": "⚠️ 販促動画の生成に失敗しました。 Unsupported gesture for lisa/casual-sitting.",
                "agent": "video-gen-agent",
                "content_type": "text",
                "background_update": True,
            },
        }
    ]


class TestVersionArtifactRetention:
    """成果物 version ごとの動画・企画書保持の回帰テスト。"""

    def test_video_background_events_include_artifact_version(self) -> None:
        events = chat_module._build_video_poll_completion_events(
            "https://example.com/video-v1.mp4",
            background_update=True,
            artifact_version=1,
        )

        assert events == [
            {
                "event": chat_module.SSEEventType.TEXT.value,
                "data": {
                    "content": "https://example.com/video-v1.mp4",
                    "agent": "video-gen-agent",
                    "content_type": "video",
                    "background_update": True,
                    "version": 1,
                },
            }
        ]

    def test_extract_agent_text_for_requested_version(self) -> None:
        conversation = {
            "messages": [
                {"event": "text", "data": {"agent": "plan-revision-agent", "content": "# Plan v1"}},
                {"event": "done", "data": {}},
                {"event": "text", "data": {"agent": "plan-revision-agent", "content": "# Plan v2"}},
                {"event": "done", "data": {}},
            ]
        }

        assert chat_module._extract_agent_text_for_version(
            conversation,
            {"plan-revision-agent"},
            1,
        ) == "# Plan v1"
        assert chat_module._extract_agent_text_for_version(
            conversation,
            {"plan-revision-agent"},
            2,
        ) == "# Plan v2"


@pytest.mark.asyncio
async def test_post_approval_emits_video_timeout_message_when_polling_times_out(monkeypatch) -> None:
    """動画 polling が完了しない場合でも、永続化用の warning を SSE に流す"""

    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {"project_endpoint": "https://example.test/project", "content_understanding_endpoint": ""},
    )

    async def fake_load_pending(_conversation_id, owner_id: str | None = None, approval_token: str | None = None):
        return {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "旧企画書",
            "model_settings": {"temperature": 0.3},
        }

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, total_steps, include_done
        payload_by_agent = {
            "regulation-check-agent": "規制チェック結果",
            "plan-revision-agent": "修正版企画書",
            "brochure-gen-agent": "```html\n<html><body>brochure</body></html>\n```",
            "video-gen-agent": '{"status": "submitted", "message": "🎬 動画生成ジョブを送信しました"}',
        }
        text = payload_by_agent[agent_name]
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": text, "agent": agent_name},
                )
            ],
            "text": text,
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 10,
        }

    poll_waits: list[int] = []

    async def fake_poll_video_job(job_id: str, max_wait: int = 0):
        assert job_id == "video-job-123"
        poll_waits.append(max_wait)
        return None

    async def fake_quality_review(review_input: str):
        assert "修正版企画書" in review_input
        return []

    async def fake_trigger_logic_app(conversation_id: str, plan_markdown: str, brochure_html: str):
        assert conversation_id == "conv-video-timeout"
        assert plan_markdown == "修正版企画書"
        assert brochure_html == "<html><body>brochure</body></html>"

    def fake_pop_pending_video_job(conversation_id: str):
        assert conversation_id == "conv-video-timeout"
        return {"job_id": "video-job-123", "status": "submitted"}

    monkeypatch.setattr(chat_module, "_load_pending_approval_context", fake_load_pending)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "_maybe_run_quality_review", fake_quality_review)
    monkeypatch.setattr(chat_module, "_trigger_logic_app", fake_trigger_logic_app)
    monkeypatch.setattr("src.agents.video_gen.pop_pending_video_job", fake_pop_pending_video_job)
    monkeypatch.setattr("src.agents.video_gen.poll_video_job", fake_poll_video_job)

    parsed_events = [
        _parse_sse(event)
        for event in [event async for event in chat_module._post_approval_events("承認", "conv-video-timeout")]
    ]

    assert poll_waits == [600]
    assert (
        "text",
            {
                "content": "⚠️ 販促動画の生成完了を確認できませんでした。Photo Avatar ジョブがタイムアウトまたは失敗した可能性があります。",
                "agent": "video-gen-agent",
                "content_type": "text",
                "version": 1,
            },
        ) in parsed_events


@pytest.mark.asyncio
async def test_post_approval_does_not_block_done_when_video_agent_submission_hangs(monkeypatch) -> None:
    """video agent のジョブ送信が戻らない場合でも SSE は done まで進む。"""

    monkeypatch.setattr(
        chat_module,
        "get_settings",
        lambda: {
            "project_endpoint": "https://example.test/project",
            "content_understanding_endpoint": "",
            "logic_app_callback_url": "",
        },
    )
    monkeypatch.setattr(chat_module, "_VIDEO_AGENT_SUBMISSION_MAX_WAIT_SECONDS", 0.01)

    async def fake_load_pending(_conversation_id, owner_id: str | None = None, approval_token: str | None = None):
        return {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "旧企画書",
            "model_settings": {"temperature": 0.3},
        }

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        workflow_settings: dict | None = None,
        work_iq_session: dict | None = None,
        work_iq_access_token: str = "",
        total_steps: int = 5,
        include_done: bool = False,
    ):
        del agent_step, user_input, conversation_id, model_settings, workflow_settings, work_iq_session
        del work_iq_access_token, total_steps, include_done
        if agent_name == "video-gen-agent":
            await asyncio.sleep(1)

        payload_by_agent = {
            "regulation-check-agent": "規制チェック結果",
            "plan-revision-agent": "修正版企画書",
            "brochure-gen-agent": "```html\n<html><body>brochure</body></html>\n```",
            "video-gen-agent": '{"status": "submitted"}',
        }
        text = payload_by_agent[agent_name]
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.TEXT,
                    {"content": text, "agent": agent_name},
                )
            ],
            "text": text,
            "success": True,
            "latency_seconds": 0.1,
            "tool_calls": 1,
            "total_tokens": 10,
        }

    async def fake_quality_review(review_input: str):
        assert "修正版企画書" in review_input
        return []

    async def fake_trigger_logic_app(conversation_id: str, plan_markdown: str, brochure_html: str):
        assert conversation_id == "conv-video-submission-timeout"
        assert plan_markdown == "修正版企画書"
        assert brochure_html == "<html><body>brochure</body></html>"

    monkeypatch.setattr(chat_module, "_load_pending_approval_context", fake_load_pending)
    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    monkeypatch.setattr(chat_module, "_maybe_run_quality_review", fake_quality_review)
    monkeypatch.setattr(chat_module, "_trigger_logic_app", fake_trigger_logic_app)
    monkeypatch.setattr("src.agents.video_gen.pop_pending_video_job", lambda _conversation_id: None)

    parsed_events = [
        _parse_sse(event)
        for event in [
            event async for event in chat_module._post_approval_events("承認", "conv-video-submission-timeout")
        ]
    ]

    assert (
        "text",
        {
            "content": chat_module._VIDEO_SUBMISSION_TIMEOUT_MESSAGE,
            "agent": "video-gen-agent",
            "content_type": "text",
        },
    ) in parsed_events
    assert any(event_name == chat_module.SSEEventType.DONE for event_name, _ in parsed_events)


@pytest.mark.asyncio
async def test_append_post_completion_updates_does_not_enable_cross_owner_for_empty_owner_id(monkeypatch) -> None:
    """空の owner_id が入っていても background update で cross-owner を有効化しない"""

    lookup: dict[str, object] = {}

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        lookup["owner_id"] = owner_id
        lookup["allow_cross_owner"] = allow_cross_owner
        return {
            "input": "沖縄プラン",
            "messages": [],
            "status": "completed",
            "user_id": "user-123",
        }

    async def fake_trigger_logic_app(conversation_id: str, plan_markdown: str, brochure_html: str):
        assert conversation_id == "conv-owner"
        assert plan_markdown == "修正版企画書"
        assert brochure_html == "<html></html>"

    async def fake_append_conversation_events(**kwargs):
        lookup["saved_owner_id"] = kwargs["owner_id"]

    async def fake_save_conversation(**kwargs):
        # Bug 4 fix: _append_post_completion_updates now uses
        # save_conversation directly instead of append_conversation_events
        # so the snapshot-based path can build the next save on top of the
        # caller's merged events. Patch both so legacy tests stay valid.
        lookup["saved_owner_id"] = kwargs["owner_id"]

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "_trigger_logic_app", fake_trigger_logic_app)
    monkeypatch.setattr(chat_module, "append_conversation_events", fake_append_conversation_events)
    monkeypatch.setattr(chat_module, "save_conversation", fake_save_conversation)

    await chat_module._append_post_completion_updates(
        "conv-owner",
        {
            "conversation_id": "conv-owner",
            "review_input": "",
            "revised_plan_markdown": "修正版企画書",
            "brochure_html": "<html></html>",
            "video_job_id": None,
            "owner_id": "",
        },
    )

    assert lookup["owner_id"] is None
    assert lookup["allow_cross_owner"] is False
    assert lookup["saved_owner_id"] == "user-123"


@pytest.mark.asyncio
async def test_append_post_completion_updates_safe_does_not_enable_cross_owner_for_empty_owner_id(monkeypatch) -> None:
    """空の owner_id が入っていても recovery lookup で cross-owner を有効化しない"""

    lookup: dict[str, object] = {}

    async def fake_append_post_completion_updates(
        conversation_id: str,
        update_context: chat_module.PostCompletionUpdateContext,
    ) -> None:
        del conversation_id, update_context
        raise RuntimeError("boom")

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        lookup["owner_id"] = owner_id
        lookup["allow_cross_owner"] = allow_cross_owner
        return {
            "input": "沖縄プラン",
            "messages": [],
            "status": "completed",
            "user_id": "user-123",
        }

    async def fake_append_conversation_events(**kwargs):
        lookup["saved_owner_id"] = kwargs["owner_id"]

    monkeypatch.setattr(chat_module, "_append_post_completion_updates", fake_append_post_completion_updates)
    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "append_conversation_events", fake_append_conversation_events)

    await chat_module._append_post_completion_updates_safe(
        "conv-owner",
        {
            "conversation_id": "conv-owner",
            "review_input": "",
            "revised_plan_markdown": "修正版企画書",
            "brochure_html": "<html></html>",
            "video_job_id": None,
            "owner_id": "",
        },
    )

    assert lookup["owner_id"] is None
    assert lookup["allow_cross_owner"] is False
    assert lookup["saved_owner_id"] == "user-123"


@pytest.mark.asyncio
async def test_run_manager_approval_continuation_does_not_enable_cross_owner_for_empty_owner_id(monkeypatch) -> None:
    """空の owner_id が入っていても manager continuation で cross-owner を有効化しない"""

    lookup: dict[str, object] = {}

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        lookup["owner_id"] = owner_id
        lookup["allow_cross_owner"] = allow_cross_owner
        return {
            "input": "沖縄プラン",
            "messages": [],
            "status": "completed",
            "user_id": "user-123",
        }

    async def fake_post_approval_events(
        _response: str,
        _conversation_id: str,
        approval_context=None,
        owner_id: str | None = None,
        register_background_job=None,
    ):
        del approval_context, owner_id, register_background_job
        if False:
            yield ""
        return

    async def fake_append_conversation_events(**kwargs):
        lookup["saved_owner_id"] = kwargs["owner_id"]

    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "_post_approval_events", fake_post_approval_events)
    monkeypatch.setattr(chat_module, "append_conversation_events", fake_append_conversation_events)

    await chat_module._run_manager_approval_continuation(
        "conv-owner",
        {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "修正版企画書",
            "model_settings": {"temperature": 0.3},
            "workflow_settings": {"manager_approval_enabled": True, "manager_email": "manager@example.com"},
            "approval_scope": "manager",
            "manager_callback_token": "token-123",
            "owner_id": "",
        },
    )

    assert lookup["owner_id"] is None
    assert lookup["allow_cross_owner"] is False
    assert lookup["saved_owner_id"] == "user-123"


@pytest.mark.asyncio
async def test_continue_after_manager_approval_safe_does_not_enable_cross_owner_for_empty_owner_id(monkeypatch) -> None:
    """空の owner_id が入っていても manager continuation の recovery lookup で cross-owner を有効化しない"""

    lookup: dict[str, object] = {}

    async def fake_run_manager_approval_continuation(
        conversation_id: str,
        approval_context=None,
    ) -> None:
        del conversation_id, approval_context
        raise RuntimeError("boom")

    async def fake_get_conversation(
        _conversation_id: str,
        owner_id: str | None = None,
        allow_cross_owner: bool = False,
    ):
        lookup["owner_id"] = owner_id
        lookup["allow_cross_owner"] = allow_cross_owner
        return {
            "input": "沖縄プラン",
            "messages": [],
            "status": "completed",
            "user_id": "user-123",
        }

    async def fake_append_conversation_events(**kwargs):
        lookup["saved_owner_id"] = kwargs["owner_id"]

    monkeypatch.setattr(chat_module, "_run_manager_approval_continuation", fake_run_manager_approval_continuation)
    monkeypatch.setattr(chat_module, "get_conversation", fake_get_conversation)
    monkeypatch.setattr(chat_module, "append_conversation_events", fake_append_conversation_events)

    await chat_module._continue_after_manager_approval_safe(
        "conv-owner",
        {
            "user_input": "沖縄プラン",
            "analysis_markdown": "分析結果",
            "plan_markdown": "修正版企画書",
            "model_settings": {"temperature": 0.3},
            "workflow_settings": {"manager_approval_enabled": True, "manager_email": "manager@example.com"},
            "approval_scope": "manager",
            "manager_callback_token": "token-123",
            "owner_id": "",
        },
    )

    assert lookup["owner_id"] is None
    assert lookup["allow_cross_owner"] is False
    assert lookup["saved_owner_id"] == "user-123"


# --- _get_reference_brochure_path テスト ---


class TestGetReferenceBrochurePath:
    """_get_reference_brochure_path のテスト"""

    def test_no_endpoint_returns_none(self, monkeypatch):
        """CONTENT_UNDERSTANDING_ENDPOINT 未設定時は None"""
        monkeypatch.delenv("CONTENT_UNDERSTANDING_ENDPOINT", raising=False)
        result = chat_module._get_reference_brochure_path()
        assert result is None

    def test_with_endpoint_but_no_file(self, monkeypatch):
        """エンドポイントがあっても data/*.pdf の最新ファイルは暗黙参照しない。"""
        monkeypatch.setenv("CONTENT_UNDERSTANDING_ENDPOINT", "https://test.cognitiveservices.azure.com")
        result = chat_module._get_reference_brochure_path()
        assert result is None


# --- _maybe_run_quality_review テスト ---


class TestMaybeRunQualityReview:
    """_maybe_run_quality_review のテスト"""

    @pytest.mark.asyncio
    async def test_empty_input_returns_empty(self):
        """空文字列では空リストを返す"""
        result = await chat_module._maybe_run_quality_review("")
        assert result == []

    @pytest.mark.asyncio
    async def test_whitespace_input_returns_empty(self):
        result = await chat_module._maybe_run_quality_review("   ")
        assert result == []

    @pytest.mark.asyncio
    async def test_review_agent_none_returns_empty(self, monkeypatch):
        """レビューエージェントが None の場合は空リスト"""

        def mock_create():
            return None

        monkeypatch.setattr("src.agents.create_review_agent", mock_create)
        result = await chat_module._maybe_run_quality_review("some content")
        assert result == []

    @pytest.mark.asyncio
    async def test_review_agent_exception_returns_empty(self, monkeypatch):
        """レビューエージェントが例外を投げても空リスト"""

        def mock_create():
            raise RuntimeError("fail")

        monkeypatch.setattr("src.agents.create_review_agent", mock_create)
        result = await chat_module._maybe_run_quality_review("content")
        assert result == []


# --- _trigger_logic_app テスト ---


class TestTriggerLogicApp:
    """_trigger_logic_app のテスト"""

    @pytest.mark.asyncio
    async def test_no_callback_url_skips(self, monkeypatch):
        """LOGIC_APP_CALLBACK_URL 未設定時はスキップ"""
        monkeypatch.delenv("LOGIC_APP_CALLBACK_URL", raising=False)
        await chat_module._trigger_logic_app("conv-1", "# Plan", "<html>Brochure</html>")

    @pytest.mark.asyncio
    async def test_with_callback_url_network_error(self, monkeypatch):
        """ネットワークエラーでも例外をスローしない（非致命的）"""
        monkeypatch.setenv("LOGIC_APP_CALLBACK_URL", "https://example.com/webhook")

        import urllib.request
        from unittest.mock import patch

        with patch.object(urllib.request, "urlopen", side_effect=OSError("Connection refused")):
            await chat_module._trigger_logic_app("conv-1", "# Plan", "<html></html>")


# --- ChatRequest / ApproveRequest バリデーションテスト ---


class TestRequestValidation:
    """リクエストモデルのバリデーション"""

    def test_chat_request_strips_whitespace(self):
        req = chat_module.ChatRequest(message="  hello  ")
        assert req.message == "hello"

    def test_chat_request_rejects_empty(self):
        with pytest.raises(Exception):
            chat_module.ChatRequest(message="")

    def test_approve_request_strips_whitespace(self):
        req = chat_module.ApproveRequest(conversation_id="conv-1", response="  承認  ")
        assert req.response == "承認"


# --- workflow_event_generator 失敗シナリオ ---


@pytest.mark.asyncio
async def test_workflow_event_generator_agent1_failure(monkeypatch) -> None:
    """Agent1 が失敗した場合にジェネレータが停止すること"""

    async def fake_execute_agent(
        agent_name: str,
        agent_step: int,
        user_input: str,
        conversation_id: str,
        model_settings: dict | None = None,
        total_steps: int = 5,
        include_done: bool = False,
    ):
        return {
            "events": [
                chat_module.format_sse(
                    chat_module.SSEEventType.ERROR,
                    {"message": "Agent1 failed", "code": "AGENT_RUNTIME_ERROR"},
                )
            ],
            "text": "",
            "success": False,
            "latency_seconds": 0.1,
            "tool_calls": 0,
        }

    monkeypatch.setattr(chat_module, "_execute_agent", fake_execute_agent)
    chat_module._pending_approvals.clear()

    events = [event async for event in chat_module.workflow_event_generator("テスト", "conv-fail", None)]
    parsed = [_parse_sse(event) for event in events]

    assert any(event_name == "error" for event_name, _ in parsed)
    assert not any(event_name == "approval_request" for event_name, _ in parsed)


class TestBuildAgentFailureOutcome:
    """_build_agent_failure_outcome ヘルパーのテスト (Bug #3)。

    UI の workflow stepper は terminal ``agent_progress completed`` を受信しない限り
    spinner を停止しない。失敗パスでも必ず terminal イベントを送ることで、UI が
    「実行中」のまま固まる Bug #3 を防ぐ。
    """

    def test_appends_terminal_agent_progress_completed(self) -> None:
        events: list[str] = []
        outcome = chat_module._build_agent_failure_outcome(
            events,
            agent_name="video-gen-agent",
            step=5,
            total_steps=5,
            start_time=time.monotonic(),
        )

        assert outcome["success"] is False
        assert outcome["text"] == ""
        assert outcome["tool_calls"] == 0
        assert outcome["total_tokens"] == 0
        assert outcome["latency_seconds"] >= 0
        assert outcome["events"] is events
        assert len(events) == 1

        event_name, payload = _parse_sse(events[0])
        assert event_name == "agent_progress"
        assert payload["agent"] == "video-gen-agent"
        assert payload["status"] == "completed"
        assert payload["step"] == 5
        assert payload["total_steps"] == 5

    def test_preserves_existing_events(self) -> None:
        existing = chat_module.format_sse(
            chat_module.SSEEventType.ERROR,
            {"message": "boom", "code": "AGENT_RUNTIME_ERROR"},
        )
        events: list[str] = [existing]

        outcome = chat_module._build_agent_failure_outcome(
            events,
            agent_name="data-search-agent",
            step=1,
            total_steps=5,
            start_time=time.monotonic(),
        )

        assert len(events) == 2
        assert events[0] is existing
        assert outcome["events"] is events

        event_name, payload = _parse_sse(events[1])
        assert event_name == "agent_progress"
        assert payload["status"] == "completed"

    def test_optional_text_payload_is_propagated(self) -> None:
        events: list[str] = []
        outcome = chat_module._build_agent_failure_outcome(
            events,
            agent_name="marketing-plan-agent",
            step=2,
            total_steps=5,
            start_time=time.monotonic(),
            text="部分結果の説明",
        )

        assert outcome["text"] == "部分結果の説明"


class TestRealAgentFrameworkResponseExtraction:
    """実 agent-framework AgentResponse からの usage / tool / citation 抽出テスト"""

    def test_extracts_usage_tools_and_citations_from_agent_response(self) -> None:
        from agent_framework import AgentResponse, Content, Message, UsageDetails

        response = AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[
                        Content.from_code_interpreter_tool_call(call_id="ci-1"),
                        Content.from_function_call(call_id="fn-1", name="search_sales_history", arguments="{}"),
                        Content.from_text(
                            "沖縄の夏季需要が増加しています。",
                            annotations=[
                                {
                                    "type": "citation",
                                    "url": "https://example.com/okinawa-summer",
                                    "title": "沖縄夏季トレンド",
                                }
                            ],
                        ),
                    ],
                )
            ],
            usage_details=UsageDetails(
                input_token_count=120,
                output_token_count=45,
                total_token_count=165,
            ),
            raw_representation=SimpleNamespace(
                output=[{"type": "web_search_call", "status": "completed"}],
            ),
        )

        usage = chat_module._extract_token_usage(response)
        assert usage == {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}

        tool_names = chat_module._extract_tool_names(response, "marketing-plan-agent", "沖縄の夏季需要")
        assert "code_interpreter" in tool_names
        assert "search_sales_history" in tool_names
        assert "web_search" in tool_names

        evidence = chat_module._extract_web_search_evidence(response, "沖縄の夏季需要")
        assert len(evidence) == 1
        assert evidence[0]["url"] == "https://example.com/okinawa-summer"
        assert evidence[0]["title"] == "沖縄夏季トレンド"

    def test_distinguishes_web_search_from_file_search_tool_call(self) -> None:
        from agent_framework import AgentResponse, Content, Message

        web_response = AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[Content.from_search_tool_call(call_id="ws-1", tool_name="web_search")],
                )
            ]
        )
        file_response = AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[Content.from_search_tool_call(call_id="fs-1", tool_name="file_search")],
                )
            ]
        )

        assert chat_module._extract_tool_names(web_response, "marketing-plan-agent", "結果") == ["web_search"]
        assert chat_module._extract_tool_names(file_response, "marketing-plan-agent", "結果") == []

    def test_ignores_failed_or_incomplete_web_search_calls(self) -> None:
        bad_response = SimpleNamespace(
            output=[
                {"type": "web_search_call", "status": "failed"},
                {"type": "web_search_call", "status": "incomplete"},
                {"type": "bing_grounding_call_failed", "status": "completed"},
                {"type": "web_search_call", "error": "timeout"},
            ]
        )
        assert chat_module._extract_tool_names(bad_response, "marketing-plan-agent", "結果") == []
        good_response = SimpleNamespace(output=[{"type": "web_search_call", "status": "completed"}])
        assert chat_module._extract_tool_names(good_response, "marketing-plan-agent", "結果") == ["web_search"]
