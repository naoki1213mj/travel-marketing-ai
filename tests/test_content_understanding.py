"""Content Understanding GA（2025-11-01）共通クライアントのテスト。"""

from __future__ import annotations

import json
import time
import urllib.error
from datetime import date
from pathlib import Path

import pytest

from src import content_understanding as cu
from src.workbench_master_reconcile import parse_master_table, reconcile_document_with_master

_SAMPLE_MASTER = Path(__file__).resolve().parents[1] / "data" / "workbench_samples" / "real_estate" / "sample_property_master.xlsx"

_ENDPOINT = "https://cu-demo.cognitiveservices.azure.com/"
_OPERATION_LOCATION = "https://cu-demo.cognitiveservices.azure.com/contentunderstanding/analyzerResults/op-42?api-version=2025-11-01"
_MAISOKU_MARKDOWN = """# パークテラス中原（第2期販売）

<!-- PageHeader="新築分譲マンション 販売図面" -->

東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）

<table>
<tr><th>住戸番号</th><th>間取り</th><th>専有面積</th><th>販売価格(税込)</th><th>販売状況</th></tr>
<tr><td>301</td><td>3LDK</td><td>66.0㎡</td><td>8,780万円</td><td>販売中</td></tr>
<tr><td>704</td><td>3LDK</td><td>66.0㎡</td><td>7,880万円</td><td>販売中</td></tr>
</table>

<!-- PageFooter: 宅地建物取引業 免許番号: TBD -->
<!-- PageNumber="1" -->
<!-- PageBreak -->

<figure>

![](figures/2.1)

</figure>

管理費: 月額18,500円〜

<table><tr><td>取引態様</td><td>売主</td></tr></table>
"""


class _Token:
    token = "test-token"


class _Credential:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    def get_token(self, *scopes: str) -> _Token:
        self.scopes.extend(scopes)
        return _Token()


def _succeeded(markdown: str = _MAISOKU_MARKDOWN, **content: object) -> dict:
    return {
        "id": "op-42",
        "status": "Succeeded",
        "result": {
            "analyzerId": "prebuilt-layout",
            "apiVersion": "2025-11-01",
            "contents": [{"kind": "document", "startPageNumber": 1, "endPageNumber": 2, "markdown": markdown, **content}],
        },
    }


class _FakeTransport:
    """`_send_request` の代替。POST・GET の応答を順に返し、送信内容を記録する。"""

    def __init__(self, responses: list[cu._HttpResponse | BaseException]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def __call__(self, method: str, url: str, *, headers: dict[str, str], data: bytes | None, timeout: float):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "data": data})
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, BaseException):
            raise response
        return response


def _json_response(payload: dict, status: int = 200) -> cu._HttpResponse:
    return cu._HttpResponse(status, {}, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


async def _analyze(monkeypatch, transport: _FakeTransport, **kwargs: object) -> cu.ContentUnderstandingResult:
    monkeypatch.setattr(cu, "_send_request", transport)
    options: dict[str, object] = {
        "content_type": "application/pdf",
        "endpoint": _ENDPOINT,
        "poll_interval_seconds": 0.0,
        "credential": _Credential(),
    }
    options.update(kwargs)
    return await cu.analyze_binary_with_content_understanding(b"%PDF-1.7 sample", **options)


async def test_analyze_binary_posts_ga_request_and_polls_operation_location_until_succeeded(monkeypatch) -> None:
    transport = _FakeTransport(
        [
            cu._HttpResponse(202, {"operation-location": _OPERATION_LOCATION}, b""),
            _json_response({"id": "op-42", "status": "Running"}),
            _json_response(_succeeded()),
        ]
    )
    credential = _Credential()

    result = await _analyze(monkeypatch, transport, credential=credential)

    assert (result.status, result.error, result.page_count, result.table_count) == ("completed", None, 2, 2)
    post, *polls = transport.calls
    assert post["method"] == "POST"
    assert post["url"] == (
        "https://cu-demo.cognitiveservices.azure.com/contentunderstanding/analyzers/prebuilt-layout:analyzeBinary"
        "?api-version=2025-11-01"
    )
    assert post["headers"] == {"Authorization": "Bearer test-token", "Content-Type": "application/pdf"}
    assert post["data"] == b"%PDF-1.7 sample"
    assert [(call["method"], call["url"]) for call in polls] == [("GET", _OPERATION_LOCATION)] * 2
    assert polls[0]["headers"] == {"Authorization": "Bearer test-token"}
    assert credential.scopes == ["https://cognitiveservices.azure.com/.default"]
    assert "[表 1]\n住戸番号 | 間取り | 専有面積 | 販売価格(税込) | 販売状況\n301 | 3LDK | 66.0㎡ | 8,780万円 | 販売中" in result.text


async def test_synchronous_200_response_is_used_without_polling(monkeypatch) -> None:
    transport = _FakeTransport([_json_response(_succeeded("駅徒歩5分の新築分譲マンション"))])

    result = await _analyze(monkeypatch, transport, content_type="image/jpg")

    assert (result.status, result.text, result.table_count) == ("completed", "駅徒歩5分の新築分譲マンション", 0)
    assert [call["method"] for call in transport.calls] == ["POST"]
    assert transport.calls[0]["headers"]["Content-Type"] == "image/jpeg"


@pytest.mark.parametrize(
    "operation_location",
    [
        "https://attacker.example.net/contentunderstanding/analyzerResults/op-42",
        "http://cu-demo.cognitiveservices.azure.com/contentunderstanding/analyzerResults/op-42",
        "https://cu-demo.cognitiveservices.azure.com@attacker.example.net/contentunderstanding/analyzerResults/op-42",
        "https://cu-demo.cognitiveservices.azure.com.attacker.example.net/contentunderstanding/analyzerResults/op-42",
        "https://cu-demo.cognitiveservices.azure.com:8443/contentunderstanding/analyzerResults/op-42",
        "https://cu-demo.cognitiveservices.azure.com/metadata/identity/oauth2/token",
        "https://cu-demo.cognitiveservices.azure.com/contentunderstanding/../metadata",
        "https://cu-demo.cognitiveservices.azure.com/contentunderstanding/%2e%2e/metadata",
        "",
    ],
)
async def test_foreign_operation_location_is_rejected_without_following(monkeypatch, operation_location: str) -> None:
    with pytest.raises(ValueError):
        cu.validate_operation_location(operation_location, _ENDPOINT)
    transport = _FakeTransport([cu._HttpResponse(202, {"operation-location": operation_location}, b"")])

    result = await _analyze(monkeypatch, transport)

    assert (result.status, result.error, result.text) == ("failed", "invalid_operation_location", "")
    assert [call["method"] for call in transport.calls] == ["POST"]


async def test_polling_stops_at_timeout_and_returns_failed_status(monkeypatch) -> None:
    transport = _FakeTransport(
        [cu._HttpResponse(202, {"operation-location": _OPERATION_LOCATION}, b""), _json_response({"status": "Running"})]
    )

    result = await _analyze(monkeypatch, transport, timeout_seconds=0.2, poll_interval_seconds=0.02)

    assert (result.status, result.error) == ("failed", "timeout")
    assert 2 <= len(transport.calls) <= 12


@pytest.mark.parametrize(
    ("responses", "error"),
    [
        ([cu._HttpResponse(403, {}, b"")], "http_403"),
        ([cu._HttpResponse(302, {"location": "https://attacker.example.net/"}, b"")], "unexpected_redirect"),
        ([urllib.error.URLError("connection refused")], "network_error"),
        ([cu._HttpResponse(200, {}, b"<html>not json</html>")], "invalid_response"),
        (
            [cu._HttpResponse(202, {"operation-location": _OPERATION_LOCATION}, b""), _json_response({"status": "Failed"})],
            "analysis_failed",
        ),
    ],
)
async def test_http_and_analysis_errors_fall_back_to_failed_status(monkeypatch, responses: list, error: str) -> None:
    result = await _analyze(monkeypatch, _FakeTransport(responses))

    assert (result.status, result.error, result.text, result.page_count) == ("failed", error, "", 0)


async def test_missing_endpoint_returns_unavailable_without_network(monkeypatch) -> None:
    transport = _FakeTransport([cu._HttpResponse(500, {}, b"")])

    result = await _analyze(monkeypatch, transport, endpoint="")

    assert (result.status, result.error) == ("unavailable", None)
    assert transport.calls == []


def test_normalizer_converts_html_tables_footers_and_pages_to_workbench_format() -> None:
    text, page_count, table_count, units = cu.content_understanding_to_workbench_text(_succeeded())

    assert text.splitlines() == [
        "## [ページ 1]",
        "# パークテラス中原（第2期販売）",
        "[ヘッダー] 新築分譲マンション 販売図面",
        "東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）",
        "[表 1]",
        "住戸番号 | 間取り | 専有面積 | 販売価格(税込) | 販売状況",
        "301 | 3LDK | 66.0㎡ | 8,780万円 | 販売中",
        "704 | 3LDK | 66.0㎡ | 7,880万円 | 販売中",
        "[フッター] 宅地建物取引業 免許番号: TBD",
        "## [ページ 2]",
        "管理費: 月額18,500円〜",
        "[表 2]",
        "取引態様 | 売主",
    ]
    assert (page_count, table_count, units) == (2, 2, 7)


def test_normalizer_removes_scripts_tag_remnants_and_control_characters() -> None:
    markdown = (
        "広告\x07文<script>alert('x')</script>&amp;<b>注記</b>\u202e\n"
        "<table><tr><td>価格<style>td{}</style></td><td>8,980万円<br>（税込）</td><td>A|B &lt;i&gt;</td></tr></table>"
    )

    text, _pages, table_count, _units = cu.content_understanding_to_workbench_text({"contents": [{"markdown": markdown}]})

    assert text.splitlines() == ["広告文&注記", "[表 1]", "価格 | 8,980万円 （税込） | A｜B"]
    assert table_count == 1


def test_normalizer_falls_back_to_structured_tables_when_markdown_has_none() -> None:
    result = _succeeded(
        "物件概要",
        tables=[
            {
                "rowCount": 2,
                "columnCount": 2,
                "cells": [
                    {"rowIndex": 1, "columnIndex": 1, "content": "売主"},
                    {"rowIndex": 0, "columnIndex": 0, "content": "項目"},
                    {"rowIndex": 0, "columnIndex": 1, "content": "内容"},
                    {"rowIndex": 1, "columnIndex": 0, "content": "取引態様"},
                ],
            }
        ],
    )

    text, _pages, table_count, _units = cu.content_understanding_to_workbench_text(result)

    assert text.splitlines() == ["物件概要", "[表 1]", "項目 | 内容", "取引態様 | 売主"]
    assert table_count == 1


# ---------------------------------------------------------------------------
# 結合セル（rowspan / colspan）の論理グリッド展開（B3）
# ---------------------------------------------------------------------------

_ROWSPAN_MARKDOWN = (
    "# パークテラス中原 第2期 販売住戸一覧\n"
    "<table>"
    "<tr><th>物件ID</th><th>住戸番号</th><th>間取り</th><th>販売価格</th><th>販売状況</th></tr>"
    '<tr><td rowspan="2">P-001</td><td>301</td><td>3LDK</td><td>8,780万円</td><td>販売中</td></tr>'
    "<tr><td>704</td><td>3LDK</td><td>7,880万円</td><td>販売中</td></tr>"
    "</table>"
)


def test_rowspan_property_id_is_carried_down_and_both_unit_defects_are_detected() -> None:
    text, _pages, table_count, _units = cu.content_understanding_to_workbench_text({"contents": [{"markdown": _ROWSPAN_MARKDOWN}]})

    assert table_count == 1
    assert text.splitlines()[1:] == [
        "[表 1]",
        "物件ID | 住戸番号 | 間取り | 販売価格 | 販売状況",
        "P-001 | 301 | 3LDK | 8,780万円 | 販売中",
        "P-001 | 704 | 3LDK | 7,880万円 | 販売中",
    ]
    result = reconcile_document_with_master(text, parse_master_table(_SAMPLE_MASTER.read_bytes(), "台帳.xlsx"), today=date(2026, 12, 18))
    got = {
        (f.rule_id, f.original_excerpt, f.suggested_replacement, f"{f.master_citation.sheet_name}!{f.master_citation.cell_ref}")
        for f in result.findings
        if f.master_citation is not None
    }
    assert got == {
        ("MASTER-PRICE-MISMATCH", "8,780万円", "8,980万円", "住戸価格!F2"),
        ("MASTER-SOLD-OUT-BAIT", "販売中", "成約済（掲載削除）", "住戸価格!K6"),
    }
    assert "MASTER-SCOPE-AMBIGUOUS" not in {f.rule_id for f in result.findings}


def test_colspan_and_rowspan_expand_into_an_aligned_logical_grid() -> None:
    markdown = (
        '<table><tr><th colspan="2">住戸</th><th>販売価格</th></tr>'
        '<tr><td rowspan="3">P-001</td><td>301</td><td>8,780万円</td></tr>'
        '<tr><td>402</td><td rowspan="2">9,180万円</td></tr>'
        "<tr><td>502</td></tr></table>"
    )

    text, *_ = cu.content_understanding_to_workbench_text({"contents": [{"markdown": markdown}]})

    assert text.splitlines() == [
        "[表 1]",
        "住戸 |  | 販売価格",
        "P-001 | 301 | 8,780万円",
        "P-001 | 402 | 9,180万円",
        "P-001 | 502 | 9,180万円",
    ]


def test_structured_cells_expand_row_and_column_spans() -> None:
    result = _succeeded(
        "住戸一覧",
        tables=[
            {
                "rowCount": 3,
                "columnCount": 3,
                "cells": [
                    {"rowIndex": 0, "columnIndex": 0, "content": "物件ID"},
                    {"rowIndex": 0, "columnIndex": 1, "columnSpan": 2, "content": "住戸"},
                    {"rowIndex": 1, "columnIndex": 0, "rowSpan": 2, "content": "P-001"},
                    {"rowIndex": 1, "columnIndex": 1, "content": "301"},
                    {"rowIndex": 1, "columnIndex": 2, "content": "8,780万円"},
                    {"rowIndex": 2, "columnIndex": 1, "content": "704"},
                    {"rowIndex": 2, "columnIndex": 2, "content": "7,880万円"},
                ],
            }
        ],
    )

    text, *_ = cu.content_understanding_to_workbench_text(result)

    assert text.splitlines() == ["住戸一覧", "[表 1]", "物件ID | 住戸 | ", "P-001 | 301 | 8,780万円", "P-001 | 704 | 7,880万円"]


def test_huge_spans_are_clipped_to_real_rows_and_bounded_by_the_cell_budget() -> None:
    markdown = '<table><tr><td rowspan="999999" colspan="999999">x</td></tr><tr></tr><tr><td>y</td></tr></table>'
    started = time.monotonic()

    rows = cu._html_table_rows(markdown)

    assert time.monotonic() - started < 2.0
    assert len(rows) == 3 and all(len(row.split(" | ")) <= cu._MAX_TABLE_COLS for row in rows)
    budget = cu._CellBudget(5)
    limited = cu._html_table_rows('<table><tr><td colspan="50">a</td></tr><tr><td>b</td></tr></table>', budget)
    assert budget.remaining == 0 and limited == ["a |  |  |  | "]


# ---------------------------------------------------------------------------
# 共通の期限（トークン取得・POST・ポーリング）（N1）
# ---------------------------------------------------------------------------


class _SlowCredential:
    def get_token(self, *scopes: str) -> _Token:
        time.sleep(0.6)
        return _Token()


async def test_slow_token_acquisition_counts_against_the_overall_deadline(monkeypatch) -> None:
    transport = _FakeTransport([_json_response(_succeeded())])
    started = time.monotonic()

    result = await _analyze(monkeypatch, transport, credential=_SlowCredential(), timeout_seconds=0.2)

    assert (result.status, result.error) == ("failed", "timeout")
    assert transport.calls == []
    assert time.monotonic() - started < 0.5


async def test_slow_post_is_cut_off_at_the_shared_deadline(monkeypatch) -> None:
    calls: list[str] = []

    def _slow_send(method: str, url: str, *, headers: dict[str, str], data: bytes | None, timeout: float) -> cu._HttpResponse:
        calls.append(method)
        time.sleep(0.6)
        return _json_response(_succeeded())

    monkeypatch.setattr(cu, "_send_request", _slow_send)
    started = time.monotonic()

    result = await cu.analyze_binary_with_content_understanding(
        b"%PDF-1.7", content_type="application/pdf", endpoint=_ENDPOINT, credential=_Credential(), timeout_seconds=0.2
    )

    assert (result.status, result.error, calls) == ("failed", "timeout", ["POST"])
    assert time.monotonic() - started < 0.5


# ---------------------------------------------------------------------------
# 実際に文字を抽出できたページ数（N2）
# ---------------------------------------------------------------------------


def test_extracted_pages_count_only_pages_with_ocr_text() -> None:
    result = _succeeded(
        "表紙の本文\n<!-- PageBreak -->\n<!-- PageFooter=\"免許番号: TBD\" -->",
        pages=[
            {"pageNumber": 1, "words": [{"content": "表紙の本文"}], "spans": [{"offset": 0, "length": 5}]},
            {"pageNumber": 2, "words": [], "lines": [{"content": "  "}], "spans": []},
        ],
    )

    normalized = cu.normalize_content_understanding_result(result)

    assert (normalized.page_count, normalized.extracted_page_count) == (2, 1)


def test_extracted_pages_are_not_inflated_without_page_breaks_or_page_details() -> None:
    normalized = cu.normalize_content_understanding_result(
        {"contents": [{"markdown": "1 ページ分だけの本文", "startPageNumber": 1, "endPageNumber": 3}]}
    )
    footer_only = cu.normalize_content_understanding_result(
        {"contents": [{"markdown": "本文\n<!-- PageBreak -->\n<!-- PageFooter=\"免許番号: TBD\" -->", "startPageNumber": 1, "endPageNumber": 2}]}
    )

    assert (normalized.page_count, normalized.extracted_page_count) == (3, 1)
    assert (footer_only.page_count, footer_only.extracted_page_count) == (2, 1)


async def test_analysis_result_and_workbench_coverage_use_the_real_extracted_page_count(monkeypatch) -> None:
    from src import workbench

    result = await _analyze(
        monkeypatch,
        _FakeTransport([_json_response(_succeeded("本文だけ", pages=[{"words": [{"content": "本文だけ"}]}, {"words": []}]))]),
    )
    assert (result.status, result.page_count, result.extracted_page_count) == ("completed", 2, 1)

    async def _fake(raw: bytes, **_kwargs: object) -> cu.ContentUnderstandingResult:
        return result

    monkeypatch.setattr(cu, "analyze_binary_with_content_understanding", _fake)
    extracted = await workbench.extract_document_text_async("scan.pdf", b"%PDF-1.4 broken", content_understanding_endpoint=_ENDPOINT)

    assert (extracted.coverage.total_units, extracted.coverage.extracted_units) == (2, 1)
    assert workbench._ocr_units("本文", 3, 3) == (3, 1)
    assert workbench._ocr_units("## [ページ 1]\na\n## [ページ 3]\nb", 3, 3) == (3, 2)
