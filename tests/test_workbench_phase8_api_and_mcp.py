"""Phase 8 Step 1-C / Step 2: 4IQ 積み上げ・意思決定バケット・Content Understanding OCR・正本セルのライブ編集・4 ツール MCP API のテスト。"""

from __future__ import annotations

import base64
import io
import sqlite3
import struct
import zipfile
import zlib
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.content_understanding import ContentUnderstandingResult, content_understanding_to_workbench_text
from src.domain_packs import reset_domain_pack_cache
from src.egov_law_client import EgovArticle, EgovEnrichmentResult, EgovLawSnapshot
from src.main import app
from src.workbench import EvidenceSourceRecord, clear_workbench_store
from src.workbench_4iq import FoundryIqCitation, FoundryIqSearchResult
from src.workbench_store import reset_store_backend_cache

_SAMPLES = Path(__file__).resolve().parents[1] / "data" / "workbench_samples" / "real_estate"
_DOCX = (_SAMPLES / "sample_brochure_draft.docx").read_bytes()
_XLSX = (_SAMPLES / "sample_property_master.xlsx").read_bytes()
_CU_NOTE = "Content Understanding GA (prebuilt-layout) で画像 PDF を OCR・表構造抽出しました"
_UNITS = [
    ("301", "3LDK", "66.0㎡", "8,780万円", "販売中"),
    ("402", "3LDK", "68.4㎡", "9,180万円", "販売中"),
    ("502", "3LDK", "70.5㎡", "9,680万円", "販売中"),
    ("601", "2LDK", "58.2㎡", "7,680万円", "販売中"),
    ("704", "3LDK", "66.0㎡", "7,880万円", "販売中"),
    ("901", "3LDK", "72.1㎡", "10,280万円", "販売中"),
    ("1102", "4LDK", "81.5㎡", "11,880万円", "販売中"),
    ("1401", "4LDK", "85.0㎡", "12,980万円", "販売中"),
]
# 画像マイソク PDF（2 ページ）を prebuilt-layout で解析した応答（markdown の HTML 表・PageBreak・PageFooter）
_MAISOKU_MARKDOWN = (
    "新築分譲マンション 第2期販売\n# パークテラス中原\n物件ID P-001\n駅近の特選住戸。\n"
    "<table><tr><th>交通</th><td>東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）</td></tr>"
    "<tr><th>販売価格</th><td>8,780万円（税込）</td></tr></table>\n"
    '<!-- PageFooter="宅地建物取引業 免許番号: TBD" -->\n<!-- PageBreak -->\n'
    "# パークテラス中原 第2期 販売住戸一覧 物件ID P-001\n"
    "<table><tr><th>住戸番号</th><th>間取り</th><th>専有面積</th><th>販売価格(税込)</th><th>販売状況</th></tr>"
    + "".join(f"<tr><td>{u}</td><td>{lay}</td><td>{a}</td><td>{p}</td><td>{s}</td></tr>" for u, lay, a, p, s in _UNITS)
    + "</table>\n取引態様: 売主\n"
)


@pytest.fixture(autouse=True)
def _isolated_workbench(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "phase8_api.db"))
    for name in ("TRUSTED_AUTH_HEADER_NAME", "TRUSTED_AUTH_HEADER_VALUE", "ENVIRONMENT", "WORKBENCH_MCP_REQUIRE_APIM"):
        monkeypatch.delenv(name, raising=False)
    limiter = app.state.limiter
    was_enabled = limiter.enabled
    limiter.enabled = False
    reset_store_backend_cache()
    clear_workbench_store()
    reset_domain_pack_cache()
    yield
    limiter.enabled = was_enabled
    clear_workbench_store()
    reset_domain_pack_cache()
    reset_store_backend_cache()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _mock_content_understanding(monkeypatch, markdown: str = _MAISOKU_MARKDOWN, *, pages: int = 2) -> list[str]:
    """Content Understanding GA の解析をモックする（正規化は実装の content_understanding_to_workbench_text を通す）。"""
    calls: list[str] = []
    payload = {"status": "Succeeded", "result": {"contents": [{"markdown": markdown, "startPageNumber": 1, "endPageNumber": pages}]}}

    async def _fake(raw: bytes, *, content_type: str, endpoint: str | None = None, **_kwargs) -> ContentUnderstandingResult:
        calls.append(content_type)
        text, page_count, table_count, units = content_understanding_to_workbench_text(payload)
        return ContentUnderstandingResult(
            text=text, page_count=page_count, table_count=table_count, extracted_units=units, status="completed", elapsed_ms=3
        )

    monkeypatch.setattr("src.content_understanding.analyze_binary_with_content_understanding", _fake)
    return calls


def _citations(case: dict) -> set[tuple[str, str, str]]:
    return {
        (f["rule_id"], f["master_citation"]["sheet_name"], f["master_citation"]["cell_ref"])
        for f in case["findings"]
        if f["master_citation"]
    }


def _assert_priority_order(findings: list[dict]) -> None:
    order = {"block_publish": 0, "needs_review": 1, "reference": 2}
    ranks = [order[f["decision_bucket"]] for f in findings]
    assert ranks == sorted(ranks)
    assert [f["finding_id"] for f in findings] == [f"REV-{i:03d}" for i in range(1, len(findings) + 1)]


def _tiny_png() -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + _chunk(b"IEND", b"")


def _sample(client: TestClient, **overrides: object) -> dict:
    payload = {"domain_id": "real_estate", "enable_llm_review": False, **overrides}
    resp = client.post("/api/workbench/cases/sample", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestSampleVariants:
    def test_demo_meeting_note_holds_publication_without_replacement_and_sorts_by_decision_priority(self) -> None:
        client = TestClient(app)
        body = _sample(client, include_demo_meeting_note=True)
        assert (body["sample_variant"], body["used_demo_meeting_note"]) == ("docx", True)
        case = body["case"]
        assert "502号室の販売価格を9,680万円から9,480万円へ見直す" in case["meeting_context_text"]

        conflicts = [f for f in case["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert {(f["master_citation"]["sheet_name"], f["master_citation"]["cell_ref"]) for f in conflicts} == {("住戸価格", "F4"), ("住戸価格", "H4")}
        assert all(f["suggested_replacement"] is None and f["decision_bucket"] == "needs_review" for f in conflicts)
        assert all(f["evidence_source"] == "work_iq_demo_note" and f["evidence_state"] == "fallback" for f in conflicts)
        demo = next(s for s in case["evidence_sources"] if s["source"] == "work_iq_demo_note")
        assert demo["state"] == "fallback" and "ライブ Work IQ ではありません" in demo["title"]

        _assert_priority_order(case["findings"])
        assert case["findings"][0]["rule_id"] == "MASTER-SOLD-OUT-BAIT"
        assert case["decision_bucket_counts"]["needs_review"] >= 2
        assert sum(case["decision_bucket_counts"].values()) == len(case["findings"])
        work_status = next(s for s in case["iq_layer_statuses"] if s["layer"] == "work_iq")
        assert (work_status["state"], work_status["source"], work_status["sent_queries"]) == ("demo_note", "work_iq_demo_note", [])
        sheets = {sheet["name"]: sheet for sheet in case["master_dataset"]["available_sheets"]}
        assert sheets["物件マスタ"]["selected"] is True and sheets["住戸価格"]["role"] == "detail"

    def test_image_pdf_sample_is_ocred_by_content_understanding_and_reconciles_multiple_units(self, monkeypatch) -> None:
        calls = _mock_content_understanding(monkeypatch)
        client = TestClient(app)
        body = _sample(client, sample_variant="pdf_image")
        assert (body["sample_variant"], body["used_master_sample"]) == ("pdf_image", True)
        case = body["case"]
        assert calls == ["application/pdf"]
        coverage = case["coverage"]
        assert (coverage["source_format"], coverage["ocr_engine"], coverage["total_units"], coverage["extracted_units"]) == (
            "pdf",
            "content_understanding_ga",
            2,
            2,
        )
        assert coverage["exclusions"][0].startswith(_CU_NOTE)
        assert "[表 2]" in case["original_document"] and "704 | 3LDK | 66.0㎡ | 7,880万円 | 販売中" in case["original_document"]
        assert {("MASTER-PRICE-MISMATCH", "住戸価格", "F2"), ("MASTER-SOLD-OUT-BAIT", "住戸価格", "K6")} <= _citations(case)
        assert case["has_preserved_source_binary"] is False
        _assert_priority_order(case["findings"])

    def test_image_pdf_without_content_understanding_and_unsupported_variants_are_rejected(self) -> None:
        client = TestClient(app)
        resp = client.post("/api/workbench/cases/sample", json={"domain_id": "real_estate", "enable_llm_review": False, "sample_variant": "pdf_image"})
        assert resp.status_code == 400 and "CONTENT_UNDERSTANDING_ENDPOINT" in resp.json()["error"]
        for payload in (
            {"domain_id": "legal_regulatory", "sample_variant": "pdf_image"},
            {"domain_id": "travel", "include_demo_meeting_note": True},
        ):
            rejected = client.post("/api/workbench/cases/sample", json={**payload, "enable_llm_review": False})
            assert rejected.status_code == 400, payload
        assert client.get("/api/workbench/cases").json()["cases"] == []


class TestIqLayerStacking:
    def test_layers_stack_from_foundry_only_to_full_4iq_with_disclosed_queries(self, monkeypatch) -> None:
        import src.workbench as wb

        foundry_queries: list[str] = []

        async def _foundry(query: str, *, categories=(), keywords=(), **_kwargs) -> FoundryIqSearchResult:
            foundry_queries.append(query)
            citation = FoundryIqCitation(
                title="差し戻し事例 RJ-002", category="過去差し戻し", source_file="real_estate_advertising_guidelines.md",
                excerpt="成約済み住戸を販売中として掲載継続", score=3.1, matched_terms=tuple(keywords[:1] or categories[:1]),
            )
            return FoundryIqSearchResult(
                state="grounded", used_in_verdict=True, query=query, citations=[citation], hit_count=1,
                auth_mode="managed_identity", note="社内規程・過去差し戻し 1 件を引用",
                sent_queries=[f"Azure AI Search（regulations-index）: {query}"],
            )

        def _egov(findings: list) -> EgovEnrichmentResult:
            return EgovEnrichmentResult(1, 1, 0, ["宅地建物取引業法 第32条"], [], "grounded")

        async def _web_iq(pack, findings, *, used_in_verdict: bool = False) -> EvidenceSourceRecord:
            return EvidenceSourceRecord(source="web_iq", state="grounded", title="Web IQ 最新規程照会", excerpt="要約", used_in_verdict=False)

        monkeypatch.setattr("src.workbench_4iq.search_foundry_iq_regulations", _foundry)
        monkeypatch.setattr(wb, "enrich_findings_with_egov_laws", _egov)
        monkeypatch.setattr(wb, "_prefetch_web_iq_for_pack", _web_iq)
        monkeypatch.setattr(wb, "_project_endpoint_configured", lambda: True)

        client = TestClient(app)
        case = _sample(client, include_demo_meeting_note=True)["case"]
        document_lines = [line for line in case["original_document"].splitlines() if len(line) >= 12]
        previous: set[str] = set()
        for mode in ("foundry_only", "foundry_fabric", "foundry_fabric_work", "full_4iq"):
            resp = client.post(
                f"/api/workbench/cases/{case['case_id']}/review",
                json={"expected_revision": case["revision"], "enable_llm_review": False, "enable_web_iq": True, "iq_layer_mode": mode},
            )
            assert resp.status_code == 200, resp.text
            case = resp.json()["case"]
            assert case["iq_layer_mode"] == mode
            sources = {s["source"] for s in case["evidence_sources"]}
            rule_ids = {f["rule_id"] for f in case["findings"]}
            assert previous < sources, (mode, previous, sources)
            previous = sources
            assert case["master_dataset"] is not None  # 正本突合を使わないモードでも添付した正本は失われない
            _assert_priority_order(case["findings"])
            statuses = {s["layer"]: s for s in case["iq_layer_statuses"]}
            foundry = next(s for s in case["evidence_sources"] if s["source"] == "foundry_iq")
            # 判定後の参考引用（補助根拠）は grounded でも used_in_verdict=False のまま表示する（判定に使ったと過大表示しない）
            assert (foundry["state"], foundry["used_in_verdict"]) == ("grounded", False)
            assert "参考引用" in foundry["title"]
            assert (statuses["foundry_iq"]["state"], statuses["foundry_iq"]["used_in_verdict"]) == ("grounded", False)
            assert foundry["citations"][0]["source_file"] == "real_estate_advertising_guidelines.md"
            linked_ids = set(foundry["citations"][0]["finding_ids"].split(", "))
            assert linked_ids and linked_ids <= {f["finding_id"] for f in case["findings"]}
            assert foundry["sent_queries"][0].startswith("Azure AI Search（regulations-index）: ")
            if mode == "foundry_only":
                assert sources == {"pack_rule", "custom_regulation", "foundry_iq"}
                assert not any(rule.startswith(("MASTER-", "WORKIQ-")) for rule in rule_ids)
                assert [statuses[layer]["enabled"] for layer in ("fabric_iq", "work_iq", "web_iq")] == [False, False, False]
            elif mode == "foundry_fabric":
                assert "master_data" in sources and "MASTER-PRICE-MISMATCH" in rule_ids and "WORKIQ-MASTER-CONFLICT" not in rule_ids
                assert (statuses["fabric_iq"]["source"], statuses["fabric_iq"]["state"]) == ("master_data", "deterministic")
            elif mode == "foundry_fabric_work":
                assert "work_iq_demo_note" in sources and "WORKIQ-MASTER-CONFLICT" in rule_ids
                assert statuses["web_iq"]["enabled"] is False
            else:
                egov = next(s for s in case["evidence_sources"] if s["source"] == "egov_law")
                web = next(s for s in case["evidence_sources"] if s["source"] == "web_iq")
                assert egov["sent_queries"] and all(q.startswith("e-Gov 法令 API v2: GET https://laws.e-gov.go.jp/") for q in egov["sent_queries"])
                assert web["sent_queries"] and web["sent_queries"][0].startswith("Web IQ（Foundry Web Search）: 対象領域=")
                assert statuses["web_iq"]["sent_queries"] == [*web["sent_queries"], *egov["sent_queries"]]
                assert "原稿本文は 1 文字も送信していません" in statuses["web_iq"]["note"]
                sent = [*egov["sent_queries"], *web["sent_queries"], *foundry["sent_queries"]]
                assert not any(line in query for query in sent for line in document_lines)
        assert foundry_queries and not any(line in query for query in foundry_queries for line in document_lines)

    def test_unconfigured_foundry_iq_is_not_recorded_but_reported_honestly(self) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        assert all(s["source"] != "foundry_iq" for s in case["evidence_sources"])
        foundry = next(s for s in case["iq_layer_statuses"] if s["layer"] == "foundry_iq")
        assert (foundry["state"], foundry["used_in_verdict"], foundry["sent_queries"]) == ("unused", False, [])
        assert "SEARCH_ENDPOINT 未設定" in foundry["note"]

    async def test_live_work_iq_and_demo_note_conflicts_are_recorded_separately(self) -> None:
        from src.workbench import _extract_docx_text, _work_iq_evidence_records
        from src.workbench_4iq import evaluate_work_iq_conflicts
        from src.workbench_master_reconcile import parse_master_table

        result = await evaluate_work_iq_conflicts(
            parse_master_table(_XLSX, "台帳.xlsx"),
            document=_extract_docx_text(_DOCX)[0],
            work_iq_brief="502号室の販売価格を9,480万円へ見直すことで合意（台帳反映待ち）",
            meeting_context_text="・502号室の管理費を改定することで合意（台帳は12/25反映予定）",
        )
        assert (result.source, result.state) == ("work_iq", "grounded")
        records = {record.source: record for record in _work_iq_evidence_records(result)}
        assert (records["work_iq"].state, records["work_iq"].used_in_verdict) == ("grounded", True)
        assert "矛盾 1 件" in records["work_iq"].title
        assert (records["work_iq_demo_note"].state, records["work_iq_demo_note"].used_in_verdict) == ("fallback", True)
        assert "ライブ Work IQ ではありません" in records["work_iq_demo_note"].title and "矛盾 1 件" in records["work_iq_demo_note"].title

    def test_revised_recheck_does_not_report_work_iq_holds_as_resolved(self) -> None:
        client = TestClient(app)
        case = _sample(client, include_demo_meeting_note=True)["case"]
        price = next(f for f in case["findings"] if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["suggested_replacement"])
        work_ids = {f["finding_id"] for f in case["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"}
        accepted = client.patch(
            f"/api/workbench/cases/{case['case_id']}/findings/{price['finding_id']}",
            json={"decision": "accepted", "expected_revision": case["revision"]},
        ).json()["case"]
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted["revision"]}).json()["case"]
        rechecked = client.post(
            f"/api/workbench/cases/{case['case_id']}/review",
            json={"expected_revision": applied["revision"], "target_source": "revised"},
        )
        assert rechecked.status_code == 200, rechecked.text
        summary = rechecked.json()["case"]["recheck_summary"]
        assert price["finding_id"] in summary["resolved_finding_ids"]
        assert not work_ids & set(summary["resolved_finding_ids"])
        assert summary["excluded_unrecheckable_finding_count"] == len(work_ids) == 2


def _owner_id(case_id: str) -> str:
    from src.workbench_store import _connect_sqlite

    with closing(_connect_sqlite()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT owner_id FROM workbench_cases WHERE case_id = ?", (case_id,)).fetchone()
    assert row is not None
    return str(row["owner_id"])


class TestLiveMasterCellEdit:
    def test_cell_edit_resolves_the_200_man_yen_mismatch_immediately_and_records_history(self) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        assert {("MASTER-PRICE-MISMATCH", "住戸価格", "F2"), ("MASTER-PRICE-MISMATCH", "物件マスタ", "C2")} <= _citations(case)

        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8780", "expected_revision": case["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        edited = resp.json()["case"]
        assert edited["revision"] == case["revision"] + 1
        assert ("MASTER-PRICE-MISMATCH", "住戸価格", "F2") not in _citations(edited)
        assert ("MASTER-PRICE-MISMATCH", "物件マスタ", "C2") in _citations(edited)
        history = edited["master_cell_edit_history"]
        assert [(h["sheet_name"], h["cell_ref"], h["previous_value"], h["new_value"]) for h in history] == [("住戸価格", "F2", "8980", "8780")]
        assert history[0]["previous_master_sha256"] != history[0]["new_master_sha256"]
        _assert_priority_order(edited["findings"])

        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "物件マスタ", "cell_ref": "C2", "new_value": "8780", "expected_revision": edited["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        fixed = resp.json()["case"]
        assert not any(f["rule_id"] == "MASTER-PRICE-MISMATCH" for f in fixed["findings"])
        assert len(fixed["master_cell_edit_history"]) == 2

    def test_cell_edit_in_foundry_only_mode_still_refreshes_master_metadata(self) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        assert case["master_dataset"]["matched_row_values"]["販売価格(万円)"] == "8980"
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={
                "sheet_name": "物件マスタ",
                "cell_ref": "C2",
                "new_value": "12345",
                "expected_revision": case["revision"],
                "iq_layer_mode": "foundry_only",
                "enable_llm_review": False,
            },
        )
        assert resp.status_code == 200, resp.text
        edited = resp.json()["case"]
        assert edited["iq_layer_mode"] == "foundry_only"
        assert edited["master_dataset"]["matched_row_values"]["販売価格(万円)"] == "12345"
        assert edited["master_dataset"]["available_sheets"]
        assert not any(f["rule_id"].startswith("MASTER-") for f in edited["findings"])

    @pytest.mark.parametrize(
        ("sheet_name", "cell_ref", "new_value"),
        [
            ("住戸価格", "F2", "=HYPERLINK(\"https://evil.example\")"),
            ("住戸価格", "F2", "+1"),
            ("住戸価格", "F2", "　@SUM(A1)"),
            ("住戸価格", "ZZZZ1", "8780"),
            ("存在しないシート", "F2", "8780"),
        ],
    )
    def test_formula_injection_invalid_cell_and_unknown_sheet_are_rejected_without_changes(
        self, sheet_name: str, cell_ref: str, new_value: str
    ) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": sheet_name, "cell_ref": cell_ref, "new_value": new_value, "expected_revision": case["revision"]},
        )
        assert resp.status_code == 400, resp.text
        after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert after["revision"] == case["revision"] and after["master_cell_edit_history"] == []

    def test_locked_case_and_stale_revision_return_409(self) -> None:
        from src.workbench import ReviewCase
        from src.workbench_store import load_case_sync, save_case_sync

        client = TestClient(app)
        case = _sample(client)["case"]
        stale = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8780", "expected_revision": case["revision"] - 1},
        )
        assert stale.status_code == 409

        stored = load_case_sync(case["case_id"], _owner_id(case["case_id"]), ReviewCase)
        assert stored is not None
        stored.status = "pending_review"
        save_case_sync(stored, expected_revision=stored.revision)
        locked = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8780", "expected_revision": stored.revision},
        )
        assert locked.status_code == 409 and locked.json()["code"] == "CASE_LOCKED_PENDING_REVIEW"


class TestUploadWiring:
    def test_png_upload_is_ocred_and_requires_content_understanding(self, monkeypatch) -> None:
        client = TestClient(app)
        png = _tiny_png()
        unavailable = client.post(
            "/api/workbench/cases/upload", data={"domain_id": "real_estate"}, files={"file": ("maisoku.png", png, "image/png")}
        )
        assert unavailable.status_code == 400 and "OCR" in unavailable.json()["error"]

        calls = _mock_content_understanding(monkeypatch, pages=1)
        resp = client.post(
            "/api/workbench/cases/upload",
            data={"domain_id": "real_estate", "enable_llm_review": "false", "iq_layer_mode": "foundry_fabric", "master_sheet_name": "物件マスタ"},
            files={"file": ("maisoku.png", png, "image/png"), "master_file": ("台帳.xlsx", _XLSX, "application/octet-stream")},
        )
        assert resp.status_code == 201, resp.text
        case = resp.json()["case"]
        assert calls == ["image/png"]
        assert (case["coverage"]["source_format"], case["coverage"]["unit_label"], case["coverage"]["ocr_engine"]) == ("png", "画像", "content_understanding_ga")
        assert "画像ファイルを OCR" in case["coverage"]["exclusions"][0]
        assert (case["iq_layer_mode"], case["master_sheet_name"]) == ("foundry_fabric", "物件マスタ")
        assert "MASTER-SOLD-OUT-BAIT" in {f["rule_id"] for f in case["findings"]}

    def test_attach_master_honours_sheet_choice_and_rejects_unknown_sheet_or_mode(self) -> None:
        client = TestClient(app)
        created = client.post(
            "/api/workbench/cases/upload",
            data={"domain_id": "real_estate", "enable_llm_review": "false"},
            files={"file": ("draft.docx", _DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        ).json()["case"]
        bad_sheet = client.post(
            f"/api/workbench/cases/{created['case_id']}/master-data",
            data={"expected_revision": str(created["revision"]), "master_sheet_name": "存在しない", "enable_llm_review": "false"},
            files={"master_file": ("台帳.xlsx", _XLSX, "application/octet-stream")},
        )
        assert bad_sheet.status_code == 400 and "存在しない" in bad_sheet.json()["error"]
        bad_mode = client.post(
            f"/api/workbench/cases/{created['case_id']}/master-data",
            data={"expected_revision": str(created["revision"]), "iq_layer_mode": "everything"},
            files={"master_file": ("台帳.xlsx", _XLSX, "application/octet-stream")},
        )
        assert bad_mode.status_code == 400

        attached = client.post(
            f"/api/workbench/cases/{created['case_id']}/master-data",
            data={
                "expected_revision": str(created["revision"]),
                "master_sheet_name": "住戸価格",
                "iq_layer_mode": "foundry_fabric_work",
                "meeting_context_text": "・502号室の販売価格を9,680万円から9,480万円へ見直すことで合意（台帳は12/25反映予定）",
                "enable_llm_review": "false",
            },
            files={"master_file": ("台帳.xlsx", _XLSX, "application/octet-stream")},
        )
        assert attached.status_code == 200, attached.text
        case = attached.json()["case"]
        assert (case["master_sheet_name"], case["master_dataset"]["sheet_name"], case["iq_layer_mode"]) == ("住戸価格", "住戸価格", "foundry_fabric_work")
        selected = [sheet["name"] for sheet in case["master_dataset"]["available_sheets"] if sheet["selected"]]
        assert selected == ["住戸価格"]
        assert "WORKIQ-MASTER-CONFLICT" in {f["rule_id"] for f in case["findings"]}


class TestMcpEndpoints:
    def test_extract_structured_returns_text_tables_and_ocr_status(self, monkeypatch) -> None:
        client = TestClient(app)
        resp = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(_DOCX)})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert resp.headers["cache-control"] == "no-store"
        assert (body["source_format"], body["stored"], body["content_understanding"]["attempted"]) == ("docx", False, False)
        units = body["tables"][0]
        assert units["header"][:4] == ["住戸番号", "間取り", "専有面積", "販売価格(税込)"]
        assert units["rows"][0][:4] == ["301", "3LDK", "66.0㎡", "8,780万円"]
        assert body["text"].splitlines()[units["start_line"] - 2] == "[表 1]"

        calls = _mock_content_understanding(monkeypatch)
        ocr = client.post(
            "/api/mcp/workbench/extract-structured",
            json={"filename": "maisoku.pdf", "content_base64": _b64((_SAMPLES / "sample_maisoku_image.pdf").read_bytes())},
        ).json()
        assert calls == ["application/pdf"]
        assert (ocr["content_understanding"]["used"], ocr["content_understanding"]["api_version"], ocr["coverage"]["ocr_engine"]) == (
            True,
            "2025-11-01",
            "content_understanding_ga",
        )
        assert [table["index"] for table in ocr["tables"]] == [1, 2] and len(ocr["tables"][1]["rows"]) == 8

    @pytest.mark.parametrize(
        ("payload", "status"),
        [
            ({"filename": "malware.exe", "content_base64": _b64(b"MZ")}, 400),
            ({"filename": "draft.docx", "content_base64": "%%%not-base64%%%"}, 400),
            ({"filename": "photo.png", "content_base64": _b64(b"GIF89a-not-a-png")}, 400),
            ({"filename": "draft.docx", "content_base64": _b64(b"PK-not-a-zip")}, 400),
        ],
    )
    def test_extract_structured_rejects_unsupported_or_malformed_files(self, payload: dict, status: int) -> None:
        resp = TestClient(app).post("/api/mcp/workbench/extract-structured", json=payload)
        assert resp.status_code == status, resp.text

    def test_extract_structured_rejects_oversized_files(self, monkeypatch) -> None:
        import src.api.workbench_mcp as mcp

        monkeypatch.setattr(mcp, "MAX_MCP_FILE_BYTES", 64)
        resp = TestClient(app).post("/api/mcp/workbench/extract-structured", json={"filename": "a.txt", "content_base64": _b64(b"x" * 65)})
        assert resp.status_code == 413

    def test_reconcile_master_returns_bucketed_findings_and_work_iq_holds(self) -> None:
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(_DOCX)}).json()["text"]
        note = "・502号室の販売価格を9,680万円から9,480万円へ見直すことで合意（台帳は12/25反映予定）"
        resp = client.post(
            "/api/mcp/workbench/reconcile-master",
            json={"document_text": text, "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", "meeting_context_text": note},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        findings = body["findings"]
        assert [f["finding_id"] for f in findings] == [f"MCP-{i:03d}" for i in range(1, len(findings) + 1)]
        assert findings[0]["rule_id"] == "MASTER-SOLD-OUT-BAIT" and findings[0]["decision_bucket_label"] == "公開阻止"
        summary = body["summary"]
        assert (summary["overall_decision"], summary["work_iq_conflict_count"], summary["document_text_sent"]) == ("block_publish", 1, False)
        assert summary["decision_bucket_counts"]["block_publish"] == sum(f["decision_bucket"] == "block_publish" for f in findings)
        conflict = next(f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT")
        assert conflict["suggested_replacement"] is None and conflict["decision_bucket"] == "needs_review"
        assert summary["master"]["available_sheets"][0]["name"] == "物件マスタ"
        assert {s["source"] for s in body["evidence_sources"]} == {"pack_rule", "master_data", "work_iq_demo_note"}

        without_work = client.post(
            "/api/mcp/workbench/reconcile-master",
            json={"document_text": text, "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", "meeting_context_text": note, "iq_layer_mode": "foundry_fabric"},
        ).json()
        assert "WORKIQ-MASTER-CONFLICT" not in {f["rule_id"] for f in without_work["findings"]}

    @pytest.mark.parametrize(
        "overrides",
        [
            {"domain_id": "unknown_pack"},
            {"preferred_sheet": "存在しないシート"},
            {"master_filename": "台帳.pdf"},
            {"master_base64": _b64(b"not-an-xlsx")},
        ],
    )
    def test_reconcile_master_rejects_invalid_inputs(self, overrides: dict) -> None:
        payload = {"document_text": "物件ID: P-001", "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", **overrides}
        assert TestClient(app).post("/api/mcp/workbench/reconcile-master", json=payload).status_code == 400

    def test_fetch_law_article_resolves_names_and_discloses_only_the_law_id(self, monkeypatch) -> None:
        import src.api.workbench_mcp as mcp

        snapshot = EgovLawSnapshot(
            law_id="327AC1000000176",
            law_title="宅地建物取引業法",
            law_num="昭和二十七年法律第百七十六号",
            enforcement_date="2025-06-01",
            articles={"32": EgovArticle(num="32", label="第三十二条（誇大広告等の禁止）", excerpt="宅地建物取引業者は、その業務に関して広告をするときは…")},
        )
        requested: list[str] = []
        monkeypatch.setattr(mcp, "fetch_egov_law_snapshot", lambda law_id: requested.append(law_id) or snapshot)
        monkeypatch.setattr(mcp, "is_egov_api_enabled", lambda: True)
        client = TestClient(app)
        for article in ("32", "第32条", "第三十二条"):
            resp = client.post("/api/mcp/workbench/fetch-law-article", json={"law_name": "宅建業法", "article": article})
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert (body["verification_status"], body["article_verified"], body["article_num"]) == ("article_verified", True, "32")
            assert body["egov_url"] == "https://laws.e-gov.go.jp/law/327AC1000000176" and body["enforcement_date"] == "2025-06-01"
            assert body["sent_queries"] == ["e-Gov 法令 API v2: GET https://laws.e-gov.go.jp/api/2/law_data/327AC1000000176（宅地建物取引業法・法令 ID のみ送信。キャッシュ有効時は再送信しない）"]
        assert requested == ["327AC1000000176"] * 3
        missing = client.post("/api/mcp/workbench/fetch-law-article", json={"law_id": "327AC1000000176", "article": "999"}).json()
        assert (missing["verification_status"], missing["article_verified"]) == ("article_not_found", False)

    def test_fetch_law_article_rejects_unknown_laws_and_document_text_and_reports_unavailable(self) -> None:
        client = TestClient(app)
        assert client.post("/api/mcp/workbench/fetch-law-article", json={"law_name": "架空法", "article": "1"}).status_code == 400
        assert client.post("/api/mcp/workbench/fetch-law-article", json={"law_id": "999AC0000000001", "article": "1"}).status_code == 400
        assert client.post("/api/mcp/workbench/fetch-law-article", json={"law_name": "景品表示法", "article": "abc"}).status_code == 400
        leak = client.post(
            "/api/mcp/workbench/fetch-law-article",
            json={"law_name": "景品表示法", "article": "5", "document_text": "原稿本文"},
        )
        assert leak.status_code == 422
        # pytest 実行中は e-Gov 照会が無効化されているため、送信クエリなしで unavailable を返す
        unavailable = client.post("/api/mcp/workbench/fetch-law-article", json={"law_name": "景品表示法", "article": "5"}).json()
        assert (unavailable["verification_status"], unavailable["sent_queries"], unavailable["law_id"]) == ("unavailable", [], "337AC0000000134")

    def test_apply_redline_writes_tracked_changes_and_reports_audit(self) -> None:
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(_DOCX)}).json()["text"]
        findings = client.post(
            "/api/mcp/workbench/reconcile-master",
            json={"document_text": text, "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx"},
        ).json()["findings"]
        accepted = [f for f in findings if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["suggested_replacement"]]
        assert accepted
        resp = client.post(
            "/api/mcp/workbench/apply-redline",
            json={"docx_base64": _b64(_DOCX), "filename": "draft.docx", "original_document": text, "findings": accepted, "author": "審査部 AI"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["filename"] == "draft_redline.docx" and body["stored"] is False
        audit = body["audit"]
        assert sorted(audit["patched_finding_ids"]) == sorted(f["finding_id"] for f in accepted)
        assert audit["unmapped_finding_ids"] == [] and audit["author"] == "審査部 AI"
        patched = base64.b64decode(body["docx_base64"])
        with zipfile.ZipFile(io.BytesIO(patched)) as archive:
            document_xml = archive.read("word/document.xml").decode("utf-8")
        assert "<w:del " in document_xml and "<w:ins " in document_xml and 'w:author="審査部 AI"' in document_xml
        assert "8,980万円" in document_xml

        without_text = client.post(
            "/api/mcp/workbench/apply-redline", json={"docx_base64": _b64(_DOCX), "findings": accepted}
        ).json()
        assert sorted(without_text["audit"]["patched_finding_ids"]) == sorted(f["finding_id"] for f in accepted)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"filename": "draft.pdf"},
            {"docx_base64": _b64(b"PK-not-a-docx")},
        ],
    )
    def test_apply_redline_rejects_non_docx_inputs(self, overrides: dict) -> None:
        payload = {"docx_base64": _b64(_DOCX), "filename": "draft.docx", "findings": [{"title": "x"}], **overrides}
        assert TestClient(app).post("/api/mcp/workbench/apply-redline", json=payload).status_code == 400

    def test_mcp_boundary_requires_the_apim_trusted_header(self, monkeypatch) -> None:
        client = TestClient(app)
        payload = {"law_name": "景品表示法", "article": "5"}
        monkeypatch.setenv("ENVIRONMENT", "production")
        assert client.post("/api/mcp/workbench/fetch-law-article", json=payload).status_code == 503

        monkeypatch.setenv("TRUSTED_AUTH_HEADER_NAME", "X-Apim-Trusted")
        monkeypatch.setenv("TRUSTED_AUTH_HEADER_VALUE", "unit-test-boundary-value-0123456789abcdef")
        assert client.post("/api/mcp/workbench/fetch-law-article", json=payload).status_code == 401
        assert client.post("/api/mcp/workbench/fetch-law-article", json=payload, headers={"X-Apim-Trusted": "wrong"}).status_code == 401
        ok = client.post(
            "/api/mcp/workbench/fetch-law-article",
            json=payload,
            headers={"X-Apim-Trusted": "unit-test-boundary-value-0123456789abcdef"},
        )
        assert ok.status_code == 200

    def test_openapi_exposes_the_four_mcp_operation_ids(self) -> None:
        paths = TestClient(app).get("/openapi.json").json()["paths"]
        operation_ids = {path: paths[path]["post"]["operationId"] for path in paths if path.startswith("/api/mcp/workbench/")}
        assert operation_ids == {
            "/api/mcp/workbench/extract-structured": "extract_structured",
            "/api/mcp/workbench/reconcile-master": "reconcile_master",
            "/api/mcp/workbench/fetch-law-article": "fetch_law_article",
            "/api/mcp/workbench/apply-redline": "apply_redline",
        }


# ---------------------------------------------------------------------------
# rubber-duck Round 1（GPT-6.3 Astra）: API・MCP の回帰テスト（B1 / B5 / N3）
# ---------------------------------------------------------------------------

_AGREED_NOTE = "・502号室の販売価格を9,680万円から9,480万円へ見直すことで合意（基幹台帳は12/25反映予定）"


def _docx_with_502_price(price: str) -> bytes:
    """同梱の Word 原本の住戸一覧で 502 号室の販売価格だけを書き換えた原稿（会議合意どおり 9,480万円 等）。"""
    from docx import Document

    document = Document(io.BytesIO(_DOCX))
    row = next(row for table in document.tables for row in table.rows if row.cells[0].text.strip() == "502")
    row.cells[3].text = price
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _assert_no_rollback_to_old_ledger(findings: list[dict]) -> None:
    conflict = next(f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT" and f["master_citation"]["cell_ref"] == "F4")
    assert conflict["suggested_replacement"] is None and conflict["decision_bucket"] == "needs_review"
    same_cell = [
        f for f in findings
        if f["rule_id"].startswith("MASTER-") and f["master_citation"] and (f["master_citation"]["sheet_name"], f["master_citation"]["cell_ref"]) == ("住戸価格", "F4")
    ]
    assert [f["rule_id"] for f in same_cell] == ["MASTER-PRICE-MISMATCH"]
    held = same_cell[0]
    assert (held["original_excerpt"], held["suggested_replacement"], held["requires_evidence"]) == ("9,480万円", None, True)
    assert (held["severity"], held["decision_bucket"]) == ("medium", "needs_review")
    assert held["title"].startswith("【公開保留・会議合意と競合】")
    assert not any(f["suggested_replacement"] == "9,680万円" for f in findings)


class TestWorkIqHoldDisablesMasterRollback:
    """B5: 会議合意どおりの原稿（502 号室 9,480万円）に、旧台帳 9,680万円 へ戻す一括採用可能な置換案を共存させない。"""

    def test_workbench_review_downgrades_the_same_cell_replacement_and_bulk_accept_skips_it(self) -> None:
        client = TestClient(app)
        resp = client.post(
            "/api/workbench/cases/upload",
            data={"domain_id": "real_estate", "enable_llm_review": "false", "iq_layer_mode": "foundry_fabric_work", "meeting_context_text": _AGREED_NOTE},
            files={
                "file": ("draft.docx", _docx_with_502_price("9,480万円"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                "master_file": ("台帳.xlsx", _XLSX, "application/octet-stream"),
            },
        )
        assert resp.status_code == 201, resp.text
        case = resp.json()["case"]
        _assert_no_rollback_to_old_ledger(case["findings"])
        held = next(f for f in case["findings"] if f["title"].startswith("【公開保留・会議合意と競合】"))
        bulk = client.post(
            f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
            json={"finding_ids": [held["finding_id"]], "decision": "accepted", "expected_revision": case["revision"]},
        )
        assert bulk.status_code == 200, bulk.text
        after = next(f for f in bulk.json()["case"]["findings"] if f["finding_id"] == held["finding_id"])
        assert after["decision"] == "pending"
        # 会議合意と無関係な 301 号室の旧価格（8,780万円 → 8,980万円）の置換案はそのまま残る
        assert any(f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["suggested_replacement"] == "8,980万円" for f in case["findings"])

    def test_mcp_reconcile_master_applies_the_same_hold(self) -> None:
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(_DOCX)}).json()["text"]
        edited = text.replace("502 | 3LDK | 70.5㎡ | 9,680万円", "502 | 3LDK | 70.5㎡ | 9,480万円")
        assert edited != text
        resp = client.post(
            "/api/mcp/workbench/reconcile-master",
            json={"document_text": edited, "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", "meeting_context_text": _AGREED_NOTE},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        _assert_no_rollback_to_old_ledger(body["findings"])
        assert body["summary"]["held_master_finding_count"] == 1
        candidates = [f for f in body["findings"] if f["suggested_replacement"]]
        assert all(f["master_citation"] is None or f["master_citation"]["cell_ref"] != "F4" for f in candidates)

    def test_mcp_reconcile_master_rejects_the_foundry_only_mode(self) -> None:
        resp = TestClient(app).post(
            "/api/mcp/workbench/reconcile-master",
            json={"document_text": "物件ID: P-001", "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", "iq_layer_mode": "foundry_only"},
        )
        assert resp.status_code == 400 and "foundry_only" in resp.json()["error"]


class TestMasterCellEditTyping:
    """B1: ライブ編集で数値セルへ整形表示値を書き込ませない・同一値は何も変更しない。"""

    @pytest.mark.parametrize("new_value", ["道路距離 640m → 徒歩 8分", "66.0㎡（19.97坪）"])
    def test_display_strings_are_rejected_for_numeric_cells(self, new_value: str) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        cell_ref = "F2" if "道路" in new_value else "D2"
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "物件マスタ", "cell_ref": cell_ref, "new_value": new_value, "expected_revision": case["revision"]},
        )
        assert resp.status_code == 400 and "数値セル" in resp.json()["error"]
        after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert after["revision"] == case["revision"] and after["master_cell_edit_history"] == []

    def test_identical_value_is_a_no_op(self) -> None:
        client = TestClient(app)
        case = _sample(client)["case"]
        walk = next(f for f in case["findings"] if f["rule_id"] == "MASTER-WALK-MISMATCH" and f["master_citation"]["cell_ref"] == "F2")
        assert (walk["master_citation"]["raw_cell_value"], walk["master_citation"]["cell_kind"]) == ("640", "number")
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "物件マスタ", "cell_ref": "F2", "new_value": walk["master_citation"]["raw_cell_value"], "expected_revision": case["revision"]},
        )
        assert resp.status_code == 200, resp.text
        unchanged = resp.json()["case"]
        assert unchanged["revision"] == case["revision"] and unchanged["master_cell_edit_history"] == []


# ---------------------------------------------------------------------------
# rubber-duck Round 2（GPT-6.3 Astra）: API・MCP の回帰テスト（R2-B1 / R2-B2 / R2-B3 / R2-B6 / R2-B7）
# ---------------------------------------------------------------------------

_HOLD_PREFIX = "【公開保留・会議合意と競合】"
# 必須記載（取引態様・免許・物件基本条件・公開日・管理費等・広告主）を満たした 704 号室だけの原稿（正本では 704 は成約済）
_DOC_704 = "\n".join(
    [
        "新築分譲マンション「パークテラス中原」704号室 販売図面",
        "物件ID: P-001 ／ 物件名: パークテラス中原",
        "所在地: 神奈川県川崎市中原区小杉町3丁目",
        "交通: 東急東横線「武蔵小杉」駅 徒歩8分（道路距離640m）",
        "取引態様: 売主 ／ 宅地建物取引業 免許番号: 国土交通大臣(3)第12345号",
        "情報公開日: 2026年12月1日／次回更新予定日: 2027年1月31日",
        "管理費: 月額18,500円 ／ 修繕積立金: 月額11,200円（2026年12月時点）",
        "広告主: 株式会社みなとみらいレジデンス（本店: 東京都千代田区丸の内／TEL 03-0000-0000）",
        "[表 1]",
        "住戸番号 | 間取り | 専有面積 | 販売価格(税込) | 管理費 | 販売状況",
        "704 | 3LDK | 66.0㎡ | 7,880万円 | 18,500円 | 販売中",
    ]
)
_DELIVERY_NOTE = "・704号室の引渡日を変更（台帳未反映）"


def _reconcile(client: TestClient, document: str, note: str) -> dict:
    resp = client.post(
        "/api/mcp/workbench/reconcile-master",
        json={"document_text": document, "master_base64": _b64(_XLSX), "master_filename": "台帳.xlsx", "meeting_context_text": note},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _upload(client: TestClient, filename: str, raw: bytes, note: str, *, master: bytes = _XLSX) -> dict:
    content_type = "text/plain" if filename.endswith(".txt") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    resp = client.post(
        "/api/workbench/cases/upload",
        data={"domain_id": "real_estate", "enable_llm_review": "false", "iq_layer_mode": "foundry_fabric_work", "meeting_context_text": note},
        files={"file": (filename, raw, content_type), "master_file": ("台帳.xlsx", master, "application/octet-stream")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["case"]


def _assert_bait_keeps_blocking_publication(findings: list[dict]) -> None:
    assert not [f["rule_id"] for f in findings if f["rule_id"].startswith("RE-REQ-")]
    (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
    assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"]) == ("high", "block_publish", "成約済（掲載削除）")
    assert (bait["master_citation"]["sheet_name"], bait["master_citation"]["cell_ref"]) == ("住戸価格", "K6")
    assert findings[0]["finding_id"] == bait["finding_id"]
    assert not any(f["title"].startswith(_HOLD_PREFIX) for f in findings)
    (conflict,) = [f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
    assert conflict["master_citation"] is None and conflict["decision_bucket"] == "needs_review"


class TestUnrelatedAgreementNeverLiftsPublicationBlock:
    """R2-B1: 正本セルを特定できない無関係な会議合意（704 号室の引渡日）で、同じ行のおとり広告の公開阻止を解除しない。"""

    def test_mcp_reconcile_master_keeps_the_sold_out_bait_blocking(self) -> None:
        body = _reconcile(TestClient(app), _DOC_704, _DELIVERY_NOTE)
        summary = body["summary"]
        assert (summary["overall_decision"], summary["held_master_finding_count"], summary["work_iq_conflict_count"]) == ("block_publish", 0, 1)
        _assert_bait_keeps_blocking_publication(body["findings"])

    def test_workbench_review_keeps_the_sold_out_bait_blocking(self) -> None:
        case = _upload(TestClient(app), "draft_704.txt", _DOC_704.encode(), _DELIVERY_NOTE)
        assert case["decision_bucket_counts"]["block_publish"] >= 1
        _assert_bait_keeps_blocking_publication(case["findings"])


_TWO_PROPERTY_502_DOC = "\n".join(
    [
        "パークテラス中原（P-001）・日吉ヒルトップレジデンス（P-004）合同 販売住戸一覧",
        "[表 1]",
        "物件ID | 住戸番号 | 販売価格 | 販売状況",
        "P-001 | 502 | 9,880万円 | 販売中",
        "P-004 | 502 | 7,480万円 | 販売中",
    ]
)


class TestOtherPropertySameUnitNumberIsNeverHeld:
    """R2-B2: P-004 の 502 号室の会議合意は P-004 の行だけを保留し、P-001 の 502 号室へ波及させない。"""

    def test_mcp_reconcile_master_holds_only_the_p004_row(self) -> None:
        body = _reconcile(TestClient(app), _TWO_PROPERTY_502_DOC, "・P-004の502号室を7,480万円に変更")
        findings = body["findings"]
        (conflict,) = [f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert (conflict["line_number"], conflict["original_excerpt"]) == (5, "7,480万円")
        assert _TWO_PROPERTY_502_DOC.splitlines()[conflict["line_number"] - 1].startswith("P-004 | 502")
        assert (conflict["master_citation"]["sheet_name"], conflict["master_citation"]["cell_ref"]) == ("住戸価格", "F35")
        held = [f for f in findings if f["title"].startswith(_HOLD_PREFIX)]
        assert [(f["master_citation"]["cell_ref"], f["suggested_replacement"], f["decision_bucket"]) for f in held] == [("F35", None, "needs_review")]
        p001 = next(f for f in findings if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["master_citation"]["cell_ref"] == "F4")
        assert (p001["original_excerpt"], p001["suggested_replacement"], p001["severity"], p001["decision_bucket"]) == (
            "9,880万円", "9,680万円", "high", "block_publish"
        )
        assert body["summary"]["held_master_finding_count"] == 1


def _docx_with_301_price(price: str) -> bytes:
    """同梱の Word 原本の代表住戸（本文の「販売価格: …」）と住戸一覧の 301 号室の販売価格を書き換えた原稿。"""
    from docx import Document

    document = Document(io.BytesIO(_DOCX))
    runs = [run for paragraph in document.paragraphs for run in paragraph.runs if "販売価格: 8,780万円" in run.text]
    assert len(runs) == 1
    runs[0].text = runs[0].text.replace("8,780万円", price)
    row = next(row for table in document.tables for row in table.rows if row.cells[0].text.strip() == "301")
    row.cells[3].text = price
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _bulk_accept_all(client: TestClient, case: dict) -> dict:
    resp = client.post(
        f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
        json={"finding_ids": [f["finding_id"] for f in case["findings"]], "decision": "accepted", "expected_revision": case["revision"]},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["case"]


class TestAgreedPriceIsNeverRolledBackByBulkAccept:
    """R2-B3: 会議合意済みの価格（台帳反映待ち）を旧台帳の価格へ戻す置換案が一括採用されない（3 ケース）。"""

    def test_parent_representative_price_and_unit_price_are_held_together(self) -> None:
        client = TestClient(app)
        note = "・301号室の販売価格を8,980万円から8,680万円へ見直すことで合意（台帳は12/25反映予定）"
        case = _upload(client, "draft.docx", _docx_with_301_price("8,680万円"), note)
        held = {
            f"{f['master_citation']['sheet_name']}!{f['master_citation']['cell_ref']}": f
            for f in case["findings"]
            if f["title"].startswith(_HOLD_PREFIX)
        }
        assert set(held) == {"物件マスタ!C2", "住戸価格!F2"}
        assert all(f["suggested_replacement"] is None and f["original_excerpt"] == "8,680万円" for f in held.values())
        assert not any(f["suggested_replacement"] == "8,980万円" for f in case["findings"])
        after = _bulk_accept_all(client, case)
        decisions = {f["finding_id"]: f["decision"] for f in after["findings"]}
        assert all(decisions[f["finding_id"]] == "pending" for f in held.values())
        assert not any(f["decision"] == "accepted" and f["suggested_replacement"] == "8,980万円" for f in after["findings"])

    def test_two_items_joined_without_a_comma_are_both_held(self) -> None:
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(_DOCX)}).json()["text"]
        edited = text.replace("502 | 3LDK | 70.5㎡ | 9,680万円 | 19,700円", "502 | 3LDK | 70.5㎡ | 9,480万円 | 19,000円")
        assert edited != text
        body = _reconcile(client, edited, "・502号室の販売価格を9,480万円とし管理費を19,000円に変更")
        conflicts = [f for f in body["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert sorted(f["master_citation"]["cell_ref"] for f in conflicts) == ["F4", "H4"]
        held = sorted((f["master_citation"]["cell_ref"], f["original_excerpt"]) for f in body["findings"] if f["title"].startswith(_HOLD_PREFIX))
        assert held == [("F4", "9,480万円"), ("H4", "19,000円")]
        assert body["summary"]["held_master_finding_count"] == 2
        assert not any(f["suggested_replacement"] in {"9,680万円", "19,700円"} for f in body["findings"])

    def test_fabric_master_holds_every_listing_of_the_unit_and_bulk_accept_skips_them(self, monkeypatch) -> None:
        from decimal import Decimal

        import src.workbench as wb
        from scripts import seed_real_estate_fabric_ontology as seed
        from src.workbench import _extract_docx_text
        from src.workbench_4iq import FabricMasterResult, _master_from_fabric_rows

        def _rows(table) -> list[dict[str, object]]:
            return [
                {c.name: Decimal(str(v)) if c.sql_type.startswith("DECIMAL") and v is not None else v for c, v in zip(table.columns, row, strict=True)}
                for row in table.rows
            ]

        tables = {table.name: table for table in seed.build_tables()}
        fabric = _master_from_fabric_rows(_rows(tables["re_property"]), "re_property", detail_rows={"re_unit": _rows(tables["re_unit"])})

        async def _live_fabric(_pack) -> FabricMasterResult:
            return FabricMasterResult(source="fabric_iq", state="grounded", table=fabric, used_in_verdict=True, note="Fabric", row_count=5)

        monkeypatch.setattr(wb, "_fetch_live_fabric_master", _live_fabric)
        document = _extract_docx_text(_DOCX)[0].replace("502 | 3LDK | 70.5㎡ | 9,680万円", "502 | 3LDK | 70.5㎡ | 9,480万円").replace(
            "物件概要\n", "第2期 価格改定住戸\n[表 3]\n住戸番号 | 販売価格(税込) | 販売状況\n502 | 9,480万円 | 販売中\n物件概要\n", 1
        )
        client = TestClient(app)
        resp = client.post(
            "/api/workbench/cases",
            json={
                "domain_id": "real_estate", "document": document, "enable_llm_review": False, "iq_layer_mode": "foundry_fabric_work",
                "meeting_context_text": _AGREED_NOTE,
            },
        )
        assert resp.status_code == 201, resp.text
        case = resp.json()["case"]
        (conflict,) = [f for f in case["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert (conflict["master_citation"]["filename"], conflict["master_citation"]["sheet_name"]) == ("Fabric:re_unit", "Fabric:re_unit")
        listings = [
            f for f in case["findings"]
            if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["master_citation"]["cell_ref"] == conflict["master_citation"]["cell_ref"]
        ]
        assert len({f["line_number"] for f in listings}) == 2
        assert all(f["title"].startswith(_HOLD_PREFIX) and f["suggested_replacement"] is None for f in listings)
        assert not any(f["suggested_replacement"] == "9,680万円" for f in case["findings"])
        after = _bulk_accept_all(client, case)
        assert all(f["decision"] == "pending" for f in after["findings"] if f["finding_id"] in {item["finding_id"] for item in listings})


def _percent_master_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物件マスタ"
    sheet.append(["物件ID", "物件名", "割引上限"])
    sheet.append(["P-001", "パークテラス中原", 0.2])
    sheet["C2"].number_format = "0%"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestPercentCellLiveEditIsRejected:
    """R2-B6: パーセント書式セル（内部値 0.2・表示 20%）の引用は生値・種類を返し、ライブ編集は 400 で拒否する。"""

    def test_percent_cell_citation_and_live_edit_rejection(self) -> None:
        client = TestClient(app)
        document = "物件ID: P-001 パークテラス中原\n期間限定 最大25%OFF".encode()
        case = _upload(client, "draft.txt", document, "", master=_percent_master_xlsx())
        (finding,) = [f for f in case["findings"] if f["master_citation"] and f["master_citation"]["cell_ref"] == "C2"]
        citation = finding["master_citation"]
        assert (citation["raw_cell_value"], citation["cell_kind"], citation["expected_value"]) == ("0.2", "percent", "20% まで")
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "物件マスタ", "cell_ref": "C2", "new_value": "25", "expected_revision": case["revision"]},
        )
        assert resp.status_code == 400 and "パーセント書式セルのライブ編集には未対応です" in resp.json()["error"]
        after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert after["revision"] == case["revision"] and after["master_cell_edit_history"] == []


class TestTextCaseInitialReviewUsesTheDelegatedWorkIqToken:
    """R2-B7: テキスト案件作成（auto_review）の初回自動審査にも Work IQ の委任トークンを渡す。"""

    def test_create_case_forwards_the_graph_token_to_live_work_iq(self, monkeypatch) -> None:
        import base64 as b64
        import json
        import time

        import src.workbench as wb
        from src.workbench import _extract_docx_text
        from src.workbench_4iq import FabricMasterResult
        from src.workbench_master_reconcile import parse_master_table

        tenant = "11111111-2222-3333-4444-555555555555"
        monkeypatch.setenv("TRUST_AUTH_HEADER_CLAIMS", "true")
        monkeypatch.setenv("ENTRA_TENANT_ID", tenant)

        def _segment(data: dict[str, object]) -> str:
            return b64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

        claims = {
            "oid": "bbbbbbbb-0000-0000-0000-00000000b002", "tid": tenant, "preferred_username": "user@contoso.example",
            "exp": int(time.time()) + 3600, "iss": f"https://login.microsoftonline.com/{tenant}/v2.0",
        }
        headers = {
            "Authorization": f"Bearer {_segment({'alg': 'none'})}.{_segment(claims)}.signature",
            "X-Work-IQ-Graph-Authorization": "Bearer graph-token-r2b7",
        }
        master = parse_master_table(_XLSX, "台帳.xlsx")

        async def _live_fabric(_pack) -> FabricMasterResult:
            return FabricMasterResult(source="fabric_iq", state="grounded", table=master, used_in_verdict=True, note="Fabric", row_count=5)

        received: list[str] = []

        async def _brief(query: str, scope: list[str], token: str, *_args: object) -> dict[str, object]:
            received.append(token)
            return {"status": "completed", "brief_summary": "502号室の販売価格を9,480万円へ見直すことで合意（台帳反映待ち）"}

        monkeypatch.setattr(wb, "_fetch_live_fabric_master", _live_fabric)
        monkeypatch.setattr("src.work_iq_context.generate_workplace_context_brief", _brief)
        resp = TestClient(app).post(
            "/api/workbench/cases",
            json={"domain_id": "real_estate", "document": _extract_docx_text(_DOCX)[0], "enable_llm_review": False, "iq_layer_mode": "foundry_fabric_work"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        assert received == ["graph-token-r2b7"]
        case = resp.json()["case"]
        live = [f for f in case["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert [(f["evidence_source"], f["evidence_state"], f["master_citation"]["cell_ref"]) for f in live] == [("work_iq", "grounded", "F4")]
        work_status = next(s for s in case["iq_layer_statuses"] if s["layer"] == "work_iq")
        assert (work_status["state"], work_status["source"]) == ("grounded", "work_iq")
        assert "graph-token-r2b7" not in resp.text


# ---------------------------------------------------------------------------
# rubber-duck Round 3（GPT-6.3 Astra）: API・MCP の回帰テスト（R3-B1〜R3-B5・R3-N1・R3-N2）
# ---------------------------------------------------------------------------


def _review_and_mcp(client: TestClient, document: str, note: str, *, master: bytes = _XLSX) -> list[tuple[str, list[dict], int]]:
    """同じ原稿・正本・会議メモを、ワークベンチの審査（upload）と MCP の reconcile_master の両方で評価する。"""
    case = _upload(client, "draft.txt", document.encode(), note, master=master)
    resp = client.post(
        "/api/mcp/workbench/reconcile-master",
        json={"document_text": document, "master_base64": _b64(master), "master_filename": "台帳.xlsx", "meeting_context_text": note},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    review_held = sum(1 for f in case["findings"] if f["title"].startswith(_HOLD_PREFIX))
    assert review_held == body["summary"]["held_master_finding_count"]
    return [("review", case["findings"], review_held), ("mcp", body["findings"], body["summary"]["held_master_finding_count"])]


def _held_cells(findings: list[dict]) -> list[str]:
    return sorted(
        f"{f['master_citation']['sheet_name']}!{f['master_citation']['cell_ref']}" for f in findings if f["title"].startswith(_HOLD_PREFIX)
    )


class TestSaleStatusParityBetweenReviewAndMcp:
    """R3-B1: 販売状況の誤認（修飾語・内覧のキャンセル・据え置きの価格）を審査と MCP の両方で同じく防ぐ。"""

    @pytest.mark.parametrize(
        "note",
        ["・販売中の704号室の引渡日を変更（台帳未反映）", "・704号室の内覧をキャンセルすることで合意"],
        ids=["modifier-before-unit", "viewing-cancelled"],
    )
    def test_unrelated_agreements_keep_the_sold_out_bait_blocking(self, note: str) -> None:
        for path, findings, held in _review_and_mcp(TestClient(app), _DOC_704, note):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"]) == ("high", "block_publish", "成約済（掲載削除）"), path
            assert held == 0 and findings[0]["finding_id"] == bait["finding_id"], path
            conflicts = [f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
            assert all(f["master_citation"] is None for f in conflicts), path

    @pytest.mark.parametrize(
        "note",
        ["・704号室の販売状況を販売中に変更（価格は据え置き、台帳未反映）", "・704号室の販売状況を販売中（再販）に変更（台帳未反映）"],
        ids=["unchanged-price-clause", "resale"],
    )
    def test_sale_status_agreement_holds_only_the_status_cell(self, note: str) -> None:
        for path, findings, held in _review_and_mcp(TestClient(app), _DOC_704, note):
            (conflict,) = [f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
            assert (conflict["master_citation"]["cell_ref"], conflict["master_citation"]["field_name"]) == ("K6", "販売状況"), path
            assert held == 1 and _held_cells(findings) == ["住戸価格!K6"], path
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["suggested_replacement"], bait["decision_bucket"]) == (None, "needs_review"), path


class TestNameKeyedDetailParity:
    """R3-B2: 物件名キーの住戸明細でも、P-004 の合意は P-004 の 502 号室だけを保留する（審査・MCP 共通）。"""

    def test_only_the_p004_unit_is_held(self) -> None:
        from tests.test_workbench_phase8_core import _NAME_KEYED_502_DOC, _name_keyed_master

        for path, findings, held in _review_and_mcp(
            TestClient(app), _NAME_KEYED_502_DOC, "・P-004の502号室を7,480万円に変更", master=_name_keyed_master()
        ):
            assert held == 1 and _held_cells(findings) == ["住戸価格!C6"], path
            p001 = next(f for f in findings if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["master_citation"]["cell_ref"] == "C3")
            assert (p001["suggested_replacement"], p001["decision_bucket"]) == ("9,680万円", "block_publish"), path


class TestPartialLedgerUpdateNeverRevertsTheAgreedPrice:
    """R3-B3: 住戸明細だけをライブ編集で更新した後の再審査でも、物件マスタの代表価格の旧値へ戻す一括採用を防ぐ。"""

    def test_live_edit_of_the_unit_price_keeps_the_parent_price_held_through_bulk_accept_and_apply(self) -> None:
        client = TestClient(app)
        case = _upload(client, "draft.docx", _docx_with_301_price("8,680万円"), "・301号室を8,680万円に変更（台帳未反映）")
        assert _held_cells(case["findings"]) == ["住戸価格!F2", "物件マスタ!C2"]
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8680", "expected_revision": case["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        edited = resp.json()["case"]
        (conflict,) = [f for f in edited["findings"] if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
        assert (conflict["master_citation"]["sheet_name"], conflict["master_citation"]["cell_ref"]) == ("物件マスタ", "C2")
        assert _held_cells(edited["findings"]) == ["物件マスタ!C2"]
        assert not any(f["suggested_replacement"] == "8,980万円" for f in edited["findings"])

        accepted = _bulk_accept_all(client, edited)
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted["revision"]})
        assert applied.status_code == 200, applied.text
        revised = applied.json()["case"]["revised_document"].splitlines()
        assert "販売価格: 8,680万円（税込）" in revised
        assert any(line.startswith("301 | 3LDK | 66.0㎡ | 8,680万円") for line in revised)
        assert not any("8,980万円" in line for line in revised if line.startswith(("販売価格", "301 |")))


def _docx_with_unit_remarks_table() -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph("パークテラス中原 704号室 販売図面")
    document.add_paragraph("物件ID: P-001 ／ 物件名: パークテラス中原")
    table = document.add_table(rows=2, cols=3)
    for cell, value in zip(table.rows[0].cells, ("住戸番号", "販売状況", "備考"), strict=True):
        cell.text = value
    for cell, value in zip(table.rows[1].cells, ("704", "販売中", "販売価格: 7,880万円"), strict=True):
        cell.text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _parent_only_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物件マスタ"
    sheet.append(["物件ID", "物件名", "販売価格(万円)"])
    sheet.append(["P-001", "パークテラス中原", 8980])
    sheet.append(["P-002", "フォレストガーデン元住吉", 7480])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestUnitRemarksAreNeverReplacedByTheParentPrice:
    """R3-B4: 住戸明細のない正本では、住戸の表（備考セルの価格を含む）を親の代表価格で置換・一括採用しない。"""

    def test_unit_detail_missing_and_bulk_accept_keeps_the_remark(self) -> None:
        client = TestClient(app)
        case = _upload(client, "draft.docx", _docx_with_unit_remarks_table(), "", master=_parent_only_xlsx())
        missing = [f for f in case["findings"] if f["rule_id"] == "MASTER-UNIT-DETAIL-MISSING"]
        assert len(missing) == 1 and (missing[0]["decision_bucket"], missing[0]["suggested_replacement"]) == ("needs_review", None)
        assert not any(f["suggested_replacement"] == "8,980万円" for f in case["findings"])
        accepted = _bulk_accept_all(client, case)
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted["revision"]})
        assert applied.status_code == 200, applied.text
        (row,) = [line for line in applied.json()["case"]["revised_document"].splitlines() if line.startswith("704 |")]
        assert "7,880万円" in row and "8,980万円" not in row


class TestMergedDocxThroughMcp:
    """R3-B5: 実際の結合セル（vMerge・gridSpan）の Word を MCP で抽出・突合・赤入れしても、論理列と変更履歴が壊れない。"""

    def test_extract_reconcile_and_redline_the_merged_table(self) -> None:
        from tests.test_workbench_phase8_core import _merged_header_docx

        raw = _merged_header_docx()
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(raw)}).json()["text"]
        assert "物件ID | 住戸番号 | 販売価格 | 販売状況" in text.splitlines()
        findings = _reconcile(client, text, "")["findings"]
        accepted = [
            f for f in findings if f["rule_id"] in {"MASTER-PRICE-MISMATCH", "MASTER-SOLD-OUT-BAIT"} and f["suggested_replacement"]
        ]
        assert sorted((f["rule_id"], f["original_excerpt"], f["suggested_replacement"]) for f in accepted) == [
            ("MASTER-PRICE-MISMATCH", "8,780万円", "8,980万円"),
            ("MASTER-SOLD-OUT-BAIT", "販売中", "成約済（掲載削除）"),
        ]
        resp = client.post(
            "/api/mcp/workbench/apply-redline",
            json={"docx_base64": _b64(raw), "filename": "draft.docx", "original_document": text, "findings": accepted},
        )
        assert resp.status_code == 200, resp.text
        audit = resp.json()["audit"]
        assert sorted(audit["patched_finding_ids"]) == sorted(f["finding_id"] for f in accepted)
        assert audit["unmapped_finding_ids"] == [] and audit["conflicted_finding_ids"] == []
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(resp.json()["docx_base64"]))) as archive:
            xml = archive.read("word/document.xml").decode("utf-8")
        assert xml.count("<w:del ") == 2 and xml.count("<w:ins ") == 2
        assert xml.count("<w:gridSpan ") == 1 and xml.count("<w:vMerge") == 4


def _mixed_percent_master() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物件マスタ"
    sheet.append(["物件ID", "物件名", "割引上限", "対象住戸", "ポイント倍率"])
    sheet.append(["P-001", "パークテラス中原", 0.2, "全住戸対象", 1.5])
    sheet["C2"].number_format = "0%"
    sheet["D2"].number_format = "0%"
    sheet["E2"].number_format = "0.0;[Red]-0.0%;0"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestPercentLiveEditMatchesCellKind:
    """R3-N1: PATCH /master-cell の拒否は引用の cell_kind（表示形式のセクション単位の percent 判定）と一致する。"""

    def test_only_cells_shown_as_percent_are_rejected(self) -> None:
        from src.workbench_master_reconcile import parse_master_table

        raw = _mixed_percent_master()
        kinds = {col: parse_master_table(raw, "m.xlsx").rows[0].raw_kind(col) for col in (2, 3, 4)}
        assert kinds == {2: "percent", 3: "text", 4: "number"}
        client = TestClient(app)
        case = _upload(client, "draft.txt", "物件ID: P-001 パークテラス中原\n期間限定 最大25%OFF".encode(), "", master=raw)
        revision = case["revision"]
        for cell_ref, new_value, status in (("C2", "25", 400), ("D2", "一部住戸を除く", 200), ("E2", "2", 200)):
            resp = client.patch(
                f"/api/workbench/cases/{case['case_id']}/master-cell",
                json={"sheet_name": "物件マスタ", "cell_ref": cell_ref, "new_value": new_value, "expected_revision": revision, "enable_llm_review": False},
            )
            assert resp.status_code == status, (cell_ref, resp.text)
            if status == 200:
                revision = resp.json()["case"]["revision"]
        after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert [(h["cell_ref"], h["new_value"]) for h in after["master_cell_edit_history"]] == [("D2", "一部住戸を除く"), ("E2", "2")]


def _delegated_headers(monkeypatch) -> dict[str, str]:
    import base64 as b64
    import json
    import time

    tenant = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setenv("TRUST_AUTH_HEADER_CLAIMS", "true")
    monkeypatch.setenv("ENTRA_TENANT_ID", tenant)

    def _segment(data: dict[str, object]) -> str:
        return b64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    claims = {
        "oid": "bbbbbbbb-0000-0000-0000-00000000b003", "tid": tenant, "preferred_username": "user@contoso.example",
        "exp": int(time.time()) + 3600, "iss": f"https://login.microsoftonline.com/{tenant}/v2.0",
    }
    return {
        "Authorization": f"Bearer {_segment({'alg': 'none'})}.{_segment(claims)}.signature",
        "X-Work-IQ-Graph-Authorization": "Bearer graph-token-r3n2",
    }


class TestWorkIqZeroMatchEvidence:
    """R3-N2: ライブ Work IQ の正常な 0 件は「取得失敗」と表示せず、認証・通信失敗とは区別して記録する。"""

    @pytest.mark.parametrize(
        ("response", "title", "state"),
        [
            ({"status": "completed", "brief_summary": ""}, "Work IQ（関連する会議メモ・メールなし）", "no_match"),
            ({"status": "timeout", "brief_summary": ""}, "Work IQ（会議・メール）未使用（ライブ取得に失敗）", "unavailable"),
        ],
        ids=["zero-matches", "timeout"],
    )
    def test_live_work_iq_outcome_is_recorded_honestly(self, monkeypatch, response: dict, title: str, state: str) -> None:
        import src.workbench as wb
        from src.workbench import _extract_docx_text
        from src.workbench_4iq import FabricMasterResult
        from src.workbench_master_reconcile import parse_master_table

        headers = _delegated_headers(monkeypatch)
        master = parse_master_table(_XLSX, "台帳.xlsx")

        async def _live_fabric(_pack) -> FabricMasterResult:
            return FabricMasterResult(source="fabric_iq", state="grounded", table=master, used_in_verdict=True, note="Fabric", row_count=5)

        async def _brief(*_args: object) -> dict[str, object]:
            return response

        monkeypatch.setattr(wb, "_fetch_live_fabric_master", _live_fabric)
        monkeypatch.setattr("src.work_iq_context.generate_workplace_context_brief", _brief)
        resp = TestClient(app).post(
            "/api/workbench/cases",
            json={"domain_id": "real_estate", "document": _extract_docx_text(_DOCX)[0], "enable_llm_review": False, "iq_layer_mode": "foundry_fabric_work"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        case = resp.json()["case"]
        (record,) = [s for s in case["evidence_sources"] if s["source"] == "work_iq"]
        assert (record["title"], record["used_in_verdict"]) == (title, False) and record["sent_queries"]
        work_status = next(s for s in case["iq_layer_statuses"] if s["layer"] == "work_iq")
        assert (work_status["state"], work_status["used_in_verdict"]) == (state, False)
        assert not any(f["rule_id"] == "WORKIQ-MASTER-CONFLICT" for f in case["findings"])


# ---------------------------------------------------------------------------
# rubber-duck Round 4（GPT-6.3 Astra）: API・MCP の回帰テスト（R4-B1〜R4-B8・R4-N1）
# ---------------------------------------------------------------------------

_DOC_704_AT_7680 = _DOC_704.replace("704 | 3LDK | 66.0㎡ | 7,880万円", "704 | 3LDK | 66.0㎡ | 7,680万円")


def _apply_all(client: TestClient, case: dict) -> list[str]:
    accepted = _bulk_accept_all(client, case)
    applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted["revision"]})
    assert applied.status_code == 200, applied.text
    return applied.json()["case"]["revised_document"].splitlines()


class TestNegatedResumptionParity:
    """R4-B1: 「販売再開しない」「再販価格」の合意で、審査・MCP ともにおとり広告の公開阻止を解除しない。"""

    @pytest.mark.parametrize(
        "note",
        ["・704号室は販売再開しないことで合意", "・704号室の再販価格を7,680万円に変更（台帳未反映）"],
        ids=["not-resume", "resale-price"],
    )
    def test_the_sold_out_bait_keeps_blocking(self, note: str) -> None:
        for path, findings, held in _review_and_mcp(TestClient(app), _DOC_704, note):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"]) == ("high", "block_publish", "成約済（掲載削除）"), path
            assert held == 0 and "住戸価格!K6" not in _held_cells(findings), path
            assert not any(
                f["rule_id"] == "WORKIQ-MASTER-CONFLICT" and (f["master_citation"] or {}).get("cell_ref") == "K6" for f in findings
            ), path


class TestExcludedPropertyNoteParity:
    """R4-B2: 「（P-001は変更なし）」の物件を合意の対象にせず、審査・MCP ともに P-004 の 502 号室だけを保留する。"""

    def test_only_the_p004_unit_is_held(self) -> None:
        from tests.test_workbench_phase8_core import _NAME_KEYED_502_DOC, _name_keyed_master

        for path, findings, held in _review_and_mcp(
            TestClient(app), _NAME_KEYED_502_DOC, "・P-004の502号室を7,480万円に変更（P-001は変更なし）", master=_name_keyed_master()
        ):
            assert held == 1 and _held_cells(findings) == ["住戸価格!C6"], path
            p001 = next(f for f in findings if f["rule_id"] == "MASTER-PRICE-MISMATCH" and f["master_citation"]["cell_ref"] == "C3")
            assert (p001["suggested_replacement"], p001["decision_bucket"]) == ("9,680万円", "block_publish"), path


def _xlsx_representative_variant(variant: str) -> bytes:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(_XLSX))
    sheet = workbook["物件マスタ"]
    if variant == "no-column":
        sheet.delete_cols(11)
    elif variant == "blank":
        sheet["K2"] = None
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestBlankRepresentativeUnitThroughBulkAccept:
    """R4-B3 / R4-B7: 代表住戸が 301・列なし・空欄のいずれでも、住戸明細の更新後の一括採用で 8,680万円を 8,980万円へ戻さない。"""

    @pytest.mark.parametrize("variant", ["K2=301", "no-column", "blank"])
    @pytest.mark.parametrize(
        "note", ["・301号室を8,680万円に変更（台帳未反映）", "・301号室を８，６８０万円に変更（台帳未反映）"], ids=["ascii", "fullwidth"]
    )
    def test_live_edit_then_bulk_accept_keeps_the_agreed_price(self, variant: str, note: str) -> None:
        client = TestClient(app)
        case = _upload(client, "draft.docx", _docx_with_301_price("8,680万円"), note, master=_xlsx_representative_variant(variant))
        assert _held_cells(case["findings"]) == ["住戸価格!F2", "物件マスタ!C2"]
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8680", "expected_revision": case["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        edited = resp.json()["case"]
        assert _held_cells(edited["findings"]) == ["物件マスタ!C2"]
        assert not any(f["suggested_replacement"] == "8,980万円" for f in edited["findings"])
        revised = _apply_all(client, edited)
        assert "販売価格: 8,680万円（税込）" in revised
        assert any(line.startswith("301 | 3LDK | 66.0㎡ | 8,680万円") for line in revised)
        assert not any("8,980万円" in line for line in revised if line.startswith(("販売価格", "301 |")))


def _docx_unit_remarks(unit: str) -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph(f"パークテラス中原 {unit} 住戸 販売図面")
    document.add_paragraph("物件ID: P-001 ／ 物件名: パークテラス中原")
    table = document.add_table(rows=2, cols=3)
    for cell, value in zip(table.rows[0].cells, ("住戸番号", "販売状況", "備考"), strict=True):
        cell.text = value
    for cell, value in zip(table.rows[1].cells, (unit, "販売中", "販売価格: 7,880万円"), strict=True):
        cell.text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _parent_and_301_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    parent = workbook.active
    parent.title = "物件マスタ"
    parent.append(["物件ID", "物件名", "販売価格(万円)"])
    parent.append(["P-001", "パークテラス中原", 8980])
    parent.append(["P-002", "フォレストガーデン元住吉", 7480])
    units = workbook.create_sheet("住戸価格")
    units.append(["物件ID", "住戸番号", "販売価格(万円)", "販売状況"])
    units.append(["P-001", "301", 8980, "販売中"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestUnitTableIsNeverReplacedByTheParentPrice:
    """R4-B4: 英字の住戸（A）・住戸明細にない住戸（704）の表も住戸の表として扱い、一括採用で親の代表価格へ置換しない。"""

    @pytest.mark.parametrize(
        ("unit", "master_kind", "rule_id"),
        [("A", "parent-only", "MASTER-UNIT-DETAIL-MISSING"), ("704", "301-only", "MASTER-ROW-NOT-FOUND"), ("A", "301-only", "MASTER-ROW-NOT-FOUND")],
        ids=["no-detail-letter-unit", "detail-missing-704", "detail-missing-letter-unit"],
    )
    def test_unit_row_keeps_its_remark_through_bulk_accept(self, unit: str, master_kind: str, rule_id: str) -> None:
        client = TestClient(app)
        master = _parent_only_xlsx() if master_kind == "parent-only" else _parent_and_301_xlsx()
        case = _upload(client, "draft.docx", _docx_unit_remarks(unit), "", master=master)
        (finding,) = [f for f in case["findings"] if f["rule_id"] == rule_id]
        assert (finding["original_excerpt"], finding["decision_bucket"], finding["suggested_replacement"]) == (unit, "needs_review", None)
        assert not any(f["suggested_replacement"] == "8,980万円" for f in case["findings"])
        (row,) = [line for line in _apply_all(client, case) if line.startswith(f"{unit} |")]
        assert "7,880万円" in row and "8,980万円" not in row


class TestVerticallyMergedCellThroughMcp:
    """R4-B5: データ行をまたぐ縦結合セルの赤入れは、MCP でも共有セルの衝突として報告し物理セルを書き換えない。"""

    def test_apply_redline_reports_the_shared_cell_conflict(self) -> None:
        from tests.test_workbench_phase8_core import _PRICE_MERGED_ROWS, _merged_cell_texts, _merged_unit_docx

        raw = _merged_unit_docx(2, _PRICE_MERGED_ROWS)
        client = TestClient(app)
        text = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(raw)}).json()["text"]
        findings = _reconcile(client, text, "")["findings"]
        accepted = [
            f for f in findings if f["rule_id"] in {"MASTER-PRICE-MISMATCH", "MASTER-SOLD-OUT-BAIT"} and f["suggested_replacement"]
        ]
        price = next(f for f in accepted if f["rule_id"] == "MASTER-PRICE-MISMATCH")
        bait = next(f for f in accepted if f["rule_id"] == "MASTER-SOLD-OUT-BAIT")
        resp = client.post(
            "/api/mcp/workbench/apply-redline",
            json={"docx_base64": _b64(raw), "filename": "draft.docx", "original_document": text, "findings": accepted},
        )
        assert resp.status_code == 200, resp.text
        audit = resp.json()["audit"]
        assert audit["conflicted_finding_ids"] == [price["finding_id"]] and audit["patched_finding_ids"] == [bait["finding_id"]]
        assert _merged_cell_texts(base64.b64decode(resp.json()["docx_base64"]), 2)[0] == "7,880万円"


class TestSimultaneousStatusAndPriceParity:
    """R4-B6: 販売状況と販売価格の同時変更は、順序によらず審査・MCP ともに両方を保留し、一括採用でどちらも戻さない。"""

    @pytest.mark.parametrize(
        "note",
        [
            "・704号室の販売状況を販売中に変更、販売価格を7,680万円に変更（台帳未反映）",
            "・704号室の販売価格を7,680万円に変更、販売状況を販売中に変更（台帳未反映）",
        ],
        ids=["status-then-price", "price-then-status"],
    )
    def test_both_cells_are_held_and_bulk_accept_reverts_neither(self, note: str) -> None:
        client = TestClient(app)
        for path, findings, held in _review_and_mcp(client, _DOC_704_AT_7680, note):
            assert held == 2 and _held_cells(findings) == ["住戸価格!F6", "住戸価格!K6"], path
            assert not any(f["suggested_replacement"] in {"7,880万円", "成約済（掲載削除）"} for f in findings), path
        case = _upload(client, "draft_704.txt", _DOC_704_AT_7680.encode(), note)
        (row,) = [line for line in _apply_all(client, case) if line.startswith("704 |")]
        assert row == "704 | 3LDK | 66.0㎡ | 7,680万円 | 18,500円 | 販売中"


class TestFullwidthThousandsSeparatorParity:
    """R4-B7: 全角の桁区切り（８，６８０万円）の合意金額を 680万円 と誤認せず、審査・MCP ともに 301 号室の 2 セルを保留する。"""

    def test_agreed_amount_is_parsed_whole(self) -> None:
        from src.workbench import _extract_docx_text

        document = _extract_docx_text(_docx_with_301_price("8,680万円"))[0]
        for path, findings, held in _review_and_mcp(TestClient(app), document, "・301号室を８，６８０万円に変更（台帳未反映）"):
            assert held == 2 and _held_cells(findings) == ["住戸価格!F2", "物件マスタ!C2"], path
            conflict = next(f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT")
            assert conflict["master_citation"]["observed_value"] == "8,680万円", path


class TestEmptyLastCellThroughReviewAndMcp:
    """R4-B8: 結合見出し + 備考列の Word 表で最終行の備考が空欄でも、審査・MCP ともにおとり広告を検出する。"""

    def test_bait_is_detected_on_both_paths(self) -> None:
        from tests.test_workbench_phase8_core import _merged_header_remarks_docx

        raw = _merged_header_remarks_docx()
        client = TestClient(app)
        extracted = client.post("/api/mcp/workbench/extract-structured", json={"filename": "draft.docx", "content_base64": _b64(raw)}).json()
        (table,) = extracted["tables"]
        assert table["rows"][-1] == ["P-001", "704", "7,880万円", "販売中", ""]
        mcp_findings = _reconcile(client, extracted["text"], "")["findings"]
        case = _upload(client, "draft.docx", raw, "")
        for path, findings in (("mcp", mcp_findings), ("review", case["findings"])):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["decision_bucket"], bait["suggested_replacement"], bait["master_citation"]["cell_ref"]) == (
                "block_publish", "成約済（掲載削除）", "K6"
            ), path
            assert not any(f["rule_id"] == "MASTER-SCOPE-AMBIGUOUS" for f in findings), path


class TestStringCellKindMatchesLiveEdit:
    """R4-N1: 数字に見える文字列セルの引用は cell_kind=text とし、PATCH /master-cell も文字列として受け付ける（UI と一致）。"""

    def test_text_kind_citation_and_text_patch_agree(self) -> None:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "物件マスタ"
        sheet.append(["物件ID", "物件名", "販売価格(万円)"])
        sheet.append(["P-001", "パークテラス中原", "8980"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        client = TestClient(app)
        case = _upload(client, "draft.txt", "物件ID: P-001 パークテラス中原\n販売価格: 8,780万円".encode(), "", master=buffer.getvalue())
        (price,) = [f for f in case["findings"] if f["rule_id"] == "MASTER-PRICE-MISMATCH"]
        assert (price["master_citation"]["raw_cell_value"], price["master_citation"]["cell_kind"]) == ("8980", "text")
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "物件マスタ", "cell_ref": "C2", "new_value": "8780（税込）", "expected_revision": case["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        history = resp.json()["case"]["master_cell_edit_history"]
        assert [(h["cell_ref"], h["new_value"]) for h in history] == [("C2", "8780（税込）")]


# ---------------------------------------------------------------------------
# rubber-duck Round 5（GPT-6.3 Astra）: API・MCP の回帰テスト（R4-B1 / R4-B2 / R4-B4 / R4-B6 の残件・R5-B1・R5-N1）
# ---------------------------------------------------------------------------


def _reconcile_with_master(client: TestClient, document: str, master: bytes, note: str = "") -> dict:
    resp = client.post(
        "/api/mcp/workbench/reconcile-master",
        json={"document_text": document, "master_base64": _b64(master), "master_filename": "台帳.xlsx", "meeting_context_text": note},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _mcp_extract_text(client: TestClient, filename: str, raw: bytes) -> str:
    resp = client.post("/api/mcp/workbench/extract-structured", json={"filename": filename, "content_base64": _b64(raw)})
    assert resp.status_code == 200, resp.text
    return resp.json()["text"]


class TestParentheticalVerdictParity:
    """R4-B1: 括弧内の決議結果（却下・延期）・否決・不承認の合意で、審査・MCP ともにおとり広告の公開阻止を解除しない。"""

    @pytest.mark.parametrize(
        "note",
        [
            "・704号室の販売状況を販売中に変更（却下）",
            "・704号室の販売状況を販売中に変更（延期）",
            "・704号室を販売中に変更する案は否決",
            "・704号室の販売再開は認めないことで合意",
        ],
        ids=["rejected-tag", "postponed-tag", "voted-down", "not-approved"],
    )
    def test_the_sold_out_bait_keeps_blocking(self, note: str) -> None:
        for path, findings, held in _review_and_mcp(TestClient(app), _DOC_704, note):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"]) == ("high", "block_publish", "成約済（掲載削除）"), path
            assert held == 0 and not any(f["rule_id"] == "WORKIQ-MASTER-CONFLICT" for f in findings), path


class TestNoChangeVariantAndUnknownPropertyParity:
    """R4-B2: 「（P-001は変更無し）」は P-004 だけを保留し、正本にない物件ID の併記（P-004とP-999）はどの指摘も保留しない。"""

    def test_kanji_no_change_note_holds_only_the_p004_unit_through_bulk_accept(self) -> None:
        from tests.test_workbench_phase8_core import _NAME_KEYED_502_DOC, _name_keyed_master

        client = TestClient(app)
        note = "・P-004の502号室を7,480万円に変更（P-001は変更無し）"
        for path, findings, held in _review_and_mcp(client, _NAME_KEYED_502_DOC, note, master=_name_keyed_master()):
            assert held == 1 and _held_cells(findings) == ["住戸価格!C6"], path
        case = _upload(client, "draft.txt", _NAME_KEYED_502_DOC.encode(), note, master=_name_keyed_master())
        revised = _apply_all(client, case)
        assert "P-004 | 502 | 7,480万円 | 販売中" in revised and "P-001 | 502 | 9,680万円 | 販売中" in revised

    def test_known_and_unknown_property_ids_hold_nothing(self) -> None:
        from tests.test_workbench_phase8_core import _NAME_KEYED_502_DOC, _name_keyed_master

        for path, findings, held in _review_and_mcp(
            TestClient(app), _NAME_KEYED_502_DOC, "・P-004とP-999の502号室を7,480万円に変更", master=_name_keyed_master()
        ):
            assert held == 0, path
            (conflict,) = [f for f in findings if f["rule_id"] == "WORKIQ-MASTER-CONFLICT"]
            assert conflict["master_citation"] is None, path


def _xlsx_draft(rows: list[list[object]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "原稿"
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestTwoColumnUnitTableInExcelDraft:
    """R4-B4: 実 Excel 原稿の 2 列の住戸表（`住戸番号 | 備考`）も住戸の表とし、審査・MCP ともに親の代表価格で置換しない。"""

    @pytest.mark.parametrize(
        ("unit", "master_kind", "rule_id"),
        [("A", "parent-only", "MASTER-UNIT-DETAIL-MISSING"), ("704", "301-only", "MASTER-ROW-NOT-FOUND"), ("A", "301-only", "MASTER-ROW-NOT-FOUND")],
        ids=["no-detail-letter-unit", "detail-missing-704", "detail-missing-letter-unit"],
    )
    def test_unit_remark_is_never_replaced(self, unit: str, master_kind: str, rule_id: str) -> None:
        client = TestClient(app)
        master = _parent_only_xlsx() if master_kind == "parent-only" else _parent_and_301_xlsx()
        raw = _xlsx_draft([["物件ID: P-001 パークテラス中原"], ["住戸番号", "備考"], [unit, "販売価格: 7,880万円"]])
        mcp = _reconcile_with_master(client, _mcp_extract_text(client, "draft.xlsx", raw), master)["findings"]
        case = _upload(client, "draft.xlsx", raw, "", master=master)
        for path, findings in (("mcp", mcp), ("review", case["findings"])):
            (finding,) = [f for f in findings if f["rule_id"] == rule_id]
            assert (finding["original_excerpt"], finding["decision_bucket"], finding["suggested_replacement"]) == (unit, "needs_review", None), path
            assert not any(f["suggested_replacement"] == "8,980万円" for f in findings), path
        (row,) = [line for line in _apply_all(client, case) if line.startswith(f"{unit} |")]
        assert row == f"{unit} | 販売価格: 7,880万円"


class TestContinuativeVerbParity:
    """R4-B6: 読点なしの「変更し」で並べた販売状況と販売価格の同時変更は、審査・MCP ともに両方を保留し一括採用で戻さない。"""

    @pytest.mark.parametrize(
        "note",
        ["・704号室の販売状況を販売中に変更し販売価格を7,680万円に変更", "・704号室の販売価格を7,680万円に変更し販売状況を販売中に変更"],
        ids=["status-then-price", "price-then-status"],
    )
    def test_both_cells_are_held_and_bulk_accept_reverts_neither(self, note: str) -> None:
        client = TestClient(app)
        for path, findings, held in _review_and_mcp(client, _DOC_704_AT_7680, note):
            assert held == 2 and _held_cells(findings) == ["住戸価格!F6", "住戸価格!K6"], path
        case = _upload(client, "draft_704.txt", _DOC_704_AT_7680.encode(), note)
        (row,) = [line for line in _apply_all(client, case) if line.startswith("704 |")]
        assert row == "704 | 3LDK | 66.0㎡ | 7,680万円 | 18,500円 | 販売中"


class TestExcelDraftEmptyCellParity:
    """R5-B1: 備考が空欄の Excel 原稿（5 列・3 列）でも、審査・MCP ともにおとり広告を検出し、原本 Excel の該当セルへ書き戻す。"""

    @pytest.mark.parametrize(
        "rows",
        [
            [["物件ID", "住戸番号", "販売価格", "販売状況", "備考"], ["P-001", "301", "8,980万円", "販売中", "角住戸"], ["P-001", "704", "7,880万円", "販売中", None]],
            [["住戸番号", "販売状況", "備考"], ["704", "販売中", None]],
        ],
        ids=["five-columns", "three-columns"],
    )
    def test_bait_is_detected_and_patched_on_the_status_cell(self, rows: list[list[object]]) -> None:
        from openpyxl import load_workbook

        client = TestClient(app)
        raw = _xlsx_draft([["物件ID: P-001 ／ 物件名: パークテラス中原"], *rows])
        mcp = _reconcile_with_master(client, _mcp_extract_text(client, "draft.xlsx", raw), _XLSX)["findings"]
        case = _upload(client, "draft.xlsx", raw, "")
        for path, findings in (("mcp", mcp), ("review", case["findings"])):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["decision_bucket"], bait["suggested_replacement"], bait["master_citation"]["cell_ref"]) == (
                "block_publish", "成約済（掲載削除）", "K6"
            ), path
            assert not any(f["rule_id"] == "MASTER-SCOPE-AMBIGUOUS" for f in findings), path
        (bait,) = [f for f in case["findings"] if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
        accepted = client.patch(
            f"/api/workbench/cases/{case['case_id']}/findings/{bait['finding_id']}",
            json={"decision": "accepted", "expected_revision": case["revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted.json()["case"]["revision"]})
        assert applied.status_code == 200, applied.text
        audit = applied.json()["case"]["office_patch_audit"]
        assert audit["patched_finding_ids"] == [bait["finding_id"]] and audit["unmapped_finding_ids"] == []
        exported = client.get(f"/api/workbench/cases/{case['case_id']}/export", params={"format": "original"})
        assert exported.status_code == 200, exported.text
        sheet = load_workbook(io.BytesIO(exported.content))["原稿"]
        status_col = rows[0].index("販売状況") + 1
        assert sheet.cell(len(rows) + 1, status_col).value == "成約済（掲載削除）"
        assert sheet.cell(len(rows) + 1, len(rows[0])).value is None


class TestRevisedRecheckKeepsTheParentPriceHeld:
    """R5-N1: 代表住戸が空欄で住戸明細（F2）だけ更新した案件を一括採用・反映した後の修正版の再検査でも、C2 を旧値へ戻さない。"""

    def test_revised_recheck_holds_the_stale_parent_price(self) -> None:
        client = TestClient(app)
        case = _upload(
            client, "draft.docx", _docx_with_301_price("8,680万円"), "・301号室を8,680万円に変更（台帳未反映）",
            master=_xlsx_representative_variant("blank"),
        )
        resp = client.patch(
            f"/api/workbench/cases/{case['case_id']}/master-cell",
            json={"sheet_name": "住戸価格", "cell_ref": "F2", "new_value": "8680", "expected_revision": case["revision"], "enable_llm_review": False},
        )
        assert resp.status_code == 200, resp.text
        edited = resp.json()["case"]
        assert _held_cells(edited["findings"]) == ["物件マスタ!C2"]
        accepted = _bulk_accept_all(client, edited)
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted["revision"]})
        assert applied.status_code == 200, applied.text
        rechecked = client.post(
            f"/api/workbench/cases/{case['case_id']}/review",
            json={"target_source": "revised", "expected_revision": applied.json()["case"]["revision"]},
        )
        assert rechecked.status_code == 200, rechecked.text
        findings = rechecked.json()["case"]["revised_recheck_findings"]
        assert _held_cells(findings) == ["物件マスタ!C2"]
        assert not any(f["suggested_replacement"] == "8,980万円" for f in findings)


# ---------------------------------------------------------------------------
# rubber-duck Round 6（GPT-6.3 Astra）: API・MCP の回帰テスト（R6-B1 / R6-B2 / R6-B3）
# ---------------------------------------------------------------------------

_PROPOSAL_704 = "・704号室の販売状況を販売中に変更し販売価格を7,680万円に変更"


class TestProposalWideRejectionParity:
    """R6-B1: 複合変更案全体の否決・却下は審査・MCP ともに全項目へ適用し、一括採用・反映でも 704 号室を販売中のまま残さない。"""

    @pytest.mark.parametrize(
        "note",
        [f"{_PROPOSAL_704}する案は否決", "・704号室の販売状況を販売中に変更（本件は否決）", f"{_PROPOSAL_704}（本案は却下）", f"{_PROPOSAL_704}（上記は見送り）"],
        ids=["proposal-voted-down", "honken", "honan", "jouki"],
    )
    def test_the_sold_out_bait_keeps_blocking_through_bulk_accept(self, note: str) -> None:
        client = TestClient(app)
        for path, findings, held in _review_and_mcp(client, _DOC_704_AT_7680, note):
            (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
            assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"]) == ("high", "block_publish", "成約済（掲載削除）"), path
            assert held == 0 and not any(f["rule_id"] == "WORKIQ-MASTER-CONFLICT" for f in findings), path
        case = _upload(client, "draft_704.txt", _DOC_704_AT_7680.encode(), note)
        (row,) = [line for line in _apply_all(client, case) if line.startswith("704 |")]
        assert row == "704 | 3LDK | 66.0㎡ | 7,880万円 | 18,500円 | 成約済（掲載削除）"


def _assert_excel_bait_on_review_and_mcp(client: TestClient, raw: bytes, *, unknown_units: tuple[str, ...] = ()) -> dict:
    """実 Excel 原稿を MCP（extract-structured → reconcile-master）と審査（upload）の両方で突合し、おとり広告の公開阻止を確かめる。

    `unknown_units` は正本にない住戸（英字の住戸番号 等）で、その行だけは正本行なし（MASTER-ROW-NOT-FOUND）を許す。
    """
    mcp = _reconcile_with_master(client, _mcp_extract_text(client, "draft.xlsx", raw), _XLSX)["findings"]
    case = _upload(client, "draft.xlsx", raw, "")
    for path, findings in (("mcp", mcp), ("review", case["findings"])):
        (bait,) = [f for f in findings if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
        assert (bait["severity"], bait["decision_bucket"], bait["suggested_replacement"], bait["master_citation"]["cell_ref"]) == (
            "high", "block_publish", "成約済（掲載削除）", "K6"
        ), path
        assert not any(f["rule_id"] == "MASTER-SCOPE-AMBIGUOUS" for f in findings), path
        not_found = [f["original_excerpt"] for f in findings if f["rule_id"] == "MASTER-ROW-NOT-FOUND"]
        assert not_found == list(unknown_units), path
    return case


def _accept_bait_and_export_sheet(client: TestClient, case: dict):
    """おとり広告の指摘だけを採用・反映し、書式保持で書き戻した原本 Excel の原稿シートを返す。"""
    from openpyxl import load_workbook

    (bait,) = [f for f in case["findings"] if f["rule_id"] == "MASTER-SOLD-OUT-BAIT"]
    accepted = client.patch(
        f"/api/workbench/cases/{case['case_id']}/findings/{bait['finding_id']}",
        json={"decision": "accepted", "expected_revision": case["revision"]},
    )
    assert accepted.status_code == 200, accepted.text
    applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": accepted.json()["case"]["revision"]})
    assert applied.status_code == 200, applied.text
    audit = applied.json()["case"]["office_patch_audit"]
    assert audit["patched_finding_ids"] == [bait["finding_id"]] and audit["unmapped_finding_ids"] == []
    exported = client.get(f"/api/workbench/cases/{case['case_id']}/export", params={"format": "original"})
    assert exported.status_code == 200, exported.text
    return load_workbook(io.BytesIO(exported.content))["原稿"]


class TestKeyValueRowsAboveExcelUnitTableParity:
    """R6-B2: 物件ID・物件名の項目と値の組の行が空行なしで住戸表（3 列・5 列）に隣接する実 Excel 原稿でも、審査・MCP ともにおとり広告を検出し、原本の該当セルへ書き戻す。"""

    @pytest.mark.parametrize("remark", [None, "角住戸"], ids=["empty-remark", "filled-remark"])
    @pytest.mark.parametrize("columns", ["three", "five"])
    def test_bait_is_detected_and_patched_on_the_status_cell(self, columns: str, remark: object) -> None:
        from tests.test_workbench_phase8_core import _KEY_VALUE_ROWS, _unit_table_rows

        client = TestClient(app)
        table_rows = _unit_table_rows(columns, remark)
        raw = _xlsx_draft([*_KEY_VALUE_ROWS, *table_rows])
        assert _mcp_extract_text(client, "draft.xlsx", raw).splitlines()[1:3] == ["物件ID | P-001", "物件名 | パークテラス中原"]
        sheet = _accept_bait_and_export_sheet(client, _assert_excel_bait_on_review_and_mcp(client, raw))
        assert sheet.cell(4, table_rows[0].index("販売状況") + 1).value == "成約済（掲載削除）"
        assert sheet.cell(4, len(table_rows[0])).value == remark
        assert [[sheet.cell(row, col).value for col in (1, 2, 3)] for row in (1, 2)] == [["物件ID", "P-001", None], ["物件名", "パークテラス中原", None]]


class TestBlankRowInsideExcelUnitTableParity:
    """R6-B3: 住戸表の途中の空行（301 と 704 の間）の後の 704 号室も、審査・MCP ともに同じ列見出しで突合し、原本の該当セルへ書き戻す。"""

    def test_bait_after_the_blank_row_is_detected_and_patched(self) -> None:
        client = TestClient(app)
        raw = _xlsx_draft(
            [
                ["物件ID: P-001 ／ 物件名: パークテラス中原"],
                ["住戸番号", "販売状況", "備考"],
                ["301", "販売中", "角住戸"],
                [None, None, None],
                ["704", "販売中", None],
            ]
        )
        assert _mcp_extract_text(client, "draft.xlsx", raw).splitlines()[-1] == "704 | 販売中 |"
        sheet = _accept_bait_and_export_sheet(client, _assert_excel_bait_on_review_and_mcp(client, raw))
        assert [[sheet.cell(row, col).value for col in (1, 2, 3)] for row in (3, 4, 5)] == [
            ["301", "販売中", "角住戸"],
            [None, None, None],
            ["704", "成約済（掲載削除）", None],
        ]

# ---------------------------------------------------------------------------
# rubber-duck Round 7（GPT-6.3 Astra）: R6-B3 残件の API・MCP の回帰テスト（空行で区切った・空行なしで縦に並べた 2 つの住戸表）
# ---------------------------------------------------------------------------


class TestTwoExcelUnitTablesWithNewHeaderParity:
    """R6-B3（Round 7）: 2 つ目の住戸表が新しい列見出し行（列の並びが違う場合を含む）で始まる実 Excel 原稿でも、審査・MCP ともに
    おとり広告を公開阻止にし、2 つ目の表の販売状況セルだけへ書き戻す。"""

    @pytest.mark.parametrize("layout", ["reordered", "same", "adjacent"])
    def test_bait_in_the_second_table_is_detected_and_patched(self, layout: str) -> None:
        from tests.test_workbench_phase8_core import _assert_two_table_patch, _two_table_xlsx_rows

        client = TestClient(app)
        raw = _xlsx_draft(_two_table_xlsx_rows(layout))
        assert ("" in _mcp_extract_text(client, "draft.xlsx", raw).splitlines()) is (layout != "adjacent")
        _assert_two_table_patch(_accept_bait_and_export_sheet(client, _assert_excel_bait_on_review_and_mcp(client, raw)), layout)

    @pytest.mark.parametrize("layout", ["reordered", "same"])
    def test_case_saved_without_the_separator_is_reviewed_and_patched(self, layout: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from tests.test_workbench_phase8_core import _assert_two_table_patch, _two_table_xlsx_rows

        client = TestClient(app)
        raw = _xlsx_draft(_two_table_xlsx_rows(layout))
        # 空行の後の新しい表の前に区切りの空行を残していなかった旧抽出形式で保存した案件（審査・MCP とも区切りのない原文を突合する）
        with monkeypatch.context() as legacy_extractor:
            legacy_extractor.setattr("src.workbench.xlsx_table_break_rows", lambda _rows: frozenset())
            case = _assert_excel_bait_on_review_and_mcp(client, raw)
        assert "" not in case["original_document"].splitlines()
        _assert_two_table_patch(_accept_bait_and_export_sheet(client, case), layout)


# ---------------------------------------------------------------------------
# rubber-duck Round 8（GPT-6.3 Astra）: R8-B1 の API・MCP の回帰テスト（見出し語の部分一致だけの英字住戸の行「A | 販売中 | QRコードで予約」）
# ---------------------------------------------------------------------------


class TestAlphaUnitRowWithPartialHeaderWordParity:
    """R8-B1: 英字住戸・備考「QRコードで予約」の行が表の途中の空行の直後にある実 Excel 原稿（704 は B6）と、その行だけの表の直後に
    列の並びが違う表を空行なしで並べた実 Excel 原稿（704 は C5）でも、審査・MCP ともにおとり広告を公開阻止にし、該当セルだけへ書き戻す。"""

    @pytest.mark.parametrize("layout", ["blank-then-alpha", "alpha-then-header"])
    def test_bait_after_the_alpha_unit_row_is_detected_and_patched(self, layout: str) -> None:
        from tests.test_workbench_phase8_core import _QR_LAYOUT_ROWS, _assert_qr_layout_patch

        client = TestClient(app)
        raw = _xlsx_draft(_QR_LAYOUT_ROWS[layout])
        extracted = _mcp_extract_text(client, "draft.xlsx", raw).splitlines()
        assert "" not in extracted and "A | 販売中 | QRコードで予約" in extracted
        case = _assert_excel_bait_on_review_and_mcp(client, raw, unknown_units=("A",))
        _assert_qr_layout_patch(_accept_bait_and_export_sheet(client, case), layout)


# ---------------------------------------------------------------------------
# rubber-duck Round 9（GPT-6.3 Astra）: R9-B1 の API・MCP の回帰テスト（親見出しを結合した 2 段見出しの「専有面積(㎡)」）
# ---------------------------------------------------------------------------


class TestMergedTwoRowHeaderWithUnitSymbolParity:
    """R9-B1: 親見出し（基本情報・販売条件）を横に結合した 2 段見出しの 2 段目に「専有面積(㎡)」（NFKC の「m2」の数字）がある
    実 Excel 原稿でも、2 段目を列見出しとして読み、審査・MCP ともにおとり広告を公開阻止にし、販売状況セル（D4）だけへ書き戻す。"""

    def test_bait_under_the_merged_two_row_header_is_detected_and_patched(self) -> None:
        from tests.test_workbench_phase8_core import _assert_merged_header_patch, _merged_two_row_header_xlsx

        client = TestClient(app)
        raw = _merged_two_row_header_xlsx()
        extracted = _mcp_extract_text(client, "draft.xlsx", raw).splitlines()
        assert extracted[-2:] == ["住戸番号 | 専有面積(㎡) | 販売価格（税込） | 販売状況", "704 | 66.0㎡ | 7,880万円 | 販売中"]
        case = _assert_excel_bait_on_review_and_mcp(client, raw)
        _assert_merged_header_patch(_accept_bait_and_export_sheet(client, case))
