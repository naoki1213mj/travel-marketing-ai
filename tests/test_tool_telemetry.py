"""tool_telemetry の機密情報 redaction テスト。"""

import pytest

from src.tool_telemetry import (
    build_tool_event_data,
    redact_sensitive_mapping,
    redact_sensitive_text,
    tool_event_context,
    trace_tool_invocation,
)


@pytest.mark.asyncio
async def test_trace_tool_invocation_emits_single_completed_event_from_set_result() -> None:
    """set_result で上書きした帰属・根拠が唯一の completed event に載り、未指定フィールドは保持される。"""
    events: list[dict] = []

    with tool_event_context(events.append, agent_name="data-search-agent", step=1):
        async with trace_tool_invocation("search_sales_history", source="fabric_sql", provider="fabric", fallback="initial") as trace:
            trace.set_result(source="local", provider="local", evidence=[{"id": "csv", "title": "CSV", "source": "local"}])
            trace.set_result(fallback="local-csv")
        async with trace_tool_invocation("check_ng_expressions"):
            pass

    assert [(event["tool"], event["status"]) for event in events] == [
        ("search_sales_history", "running"),
        ("search_sales_history", "completed"),
        ("check_ng_expressions", "running"),
        ("check_ng_expressions", "completed"),
    ]
    completed = events[1]
    assert (completed["source"], completed["provider"], completed["fallback"]) == ("local", "local", "local-csv")
    assert completed["evidence"][0]["id"] == "csv"
    assert "fallback" not in events[3]
    assert events[3]["source"] == "local"


@pytest.mark.asyncio
async def test_trace_tool_invocation_shares_invocation_id_per_invocation() -> None:
    """running と終端 (completed / failed) は同じ invocation_id を持ち、別 invocation とは異なる。"""
    events: list[dict] = []

    with tool_event_context(events.append, agent_name="regulation-check-agent", step=4):
        for _ in range(2):
            async with trace_tool_invocation("search_knowledge_base", source="foundry", provider="foundry"):
                pass
        with pytest.raises(RuntimeError):
            async with trace_tool_invocation("search_knowledge_base", source="foundry", provider="foundry"):
                raise RuntimeError("search backend down")

    assert [event["status"] for event in events] == ["running", "completed"] * 2 + ["running", "failed"]
    invocation_ids = [event["invocation_id"] for event in events]
    assert invocation_ids[0::2] == invocation_ids[1::2]
    assert len(set(invocation_ids)) == 3


def test_redact_sensitive_text_masks_tokens_headers_and_query_values() -> None:
    """Bearer token・API key・署名 query をマスクする。"""
    text = (
        "Authorization: Bearer abc.def.ghi api_key=plain-secret "
        "url=https://example.test/mcp?sig=url-secret&safe=value"
    )

    redacted = redact_sensitive_text(text)

    assert "abc.def.ghi" not in redacted
    assert "plain-secret" not in redacted
    assert "url-secret" not in redacted
    assert "Bearer [REDACTED]" in redacted
    assert "safe=value" in redacted


def test_redact_sensitive_mapping_masks_sensitive_keys_recursively() -> None:
    """mapping 内の機密キーとネストした文字列値をマスクする。"""
    payload = {
        "headers": {"Authorization": "Bearer token-value", "x-safe": "ok"},
        "message": "x-functions-key=secret-key",
        "items": [{"token": "nested-token"}, "password=pw-value"],
    }

    redacted = redact_sensitive_mapping(payload)

    assert redacted["headers"] == {"Authorization": "[REDACTED]", "x-safe": "ok"}
    assert redacted["message"] == "x-functions-key=[REDACTED]"
    assert redacted["items"] == [{"token": "[REDACTED]"}, "password=[REDACTED]"]


def test_build_tool_event_data_redacts_error_message() -> None:
    """tool_event の error_message は送信前に redaction される。"""
    payload = build_tool_event_data(
        "generate_improvement_brief",
        "failed",
        agent_name="improvement-mcp",
        error_code="HTTPError",
        error_message="request failed with Authorization: Bearer secret-token",
    )

    assert payload["error_message"] == "request failed with Authorization: Bearer [REDACTED]"
    assert "secret-token" not in payload["error_message"]
