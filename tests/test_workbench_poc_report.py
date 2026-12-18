"""PoC 評価センター（Excel テンプレート・ベンチマーク拡張・PoC レポート・評価 Run 正本）と 50MB Blob 原本ストアのテスト。"""

from __future__ import annotations

import hashlib
import io
import json
import random
import sqlite3
import zipfile
from types import SimpleNamespace

import pytest
from docx import Document as DocxDocument
from openpyxl import Workbook, load_workbook
from pptx import Presentation

from src import workbench_benchmark, workbench_store
from src import workbench_binary_store as binary_store
from src import workbench_office_patch as office_patch
from src.domain_packs import get_domain_pack
from src.domain_packs._schema import RequiredItemRule
from src.workbench import ReviewCase, ReviewFinding, evaluate_document_deterministic
from src.workbench_benchmark import (
    BENCHMARK_RUN_TTL_SECONDS,
    MAX_BENCHMARK_CASES,
    MAX_BENCHMARK_RUNS,
    TEMPLATE_CASE_SHEET,
    TEMPLATE_EXAMPLE_SHEET,
    TEMPLATE_RULE_SHEET,
    BenchmarkInputCase,
    BenchmarkReport,
    clear_benchmark_runs,
    estimate_minutes_saved_per_case,
    evaluate_poc_gate,
    generate_benchmark_template_xlsx,
    get_benchmark_run,
    load_golden_benchmark_cases,
    parse_benchmark_cases_xlsx,
    register_benchmark_run,
    run_benchmark_for_domain,
)
from src.workbench_poc_report import export_poc_report_docx, export_poc_report_pptx

_BLOB_URL = "https://stworkbenchtest.blob.core.windows.net"
_DB_NAME = "workbench_poc_test.db"
_MIB = 1024 * 1024
_UNTOUCHED_TEMPLATE_MESSAGE = "PoC_Cases シートに評価ケースが入力されていません。記入例_Reference を参考に自社データをご入力ください。"


@pytest.fixture(autouse=True)
def _isolated_store(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / _DB_NAME))
    monkeypatch.delenv("COSMOS_DB_ENDPOINT", raising=False)
    monkeypatch.delenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", raising=False)
    monkeypatch.delenv("WORKBENCH_DISABLE_BLOB", raising=False)
    monkeypatch.delenv("WORKBENCH_BLOB_CONTAINER", raising=False)
    workbench_store.reset_store_backend_cache()
    binary_store.reset_blob_client_cache()
    clear_benchmark_runs()
    yield
    workbench_store.reset_store_backend_cache()
    binary_store.reset_blob_client_cache()
    clear_benchmark_runs()


# ---------------------------------------------------------------------------
# テストデータ
# ---------------------------------------------------------------------------


def _travel_pack():
    pack = get_domain_pack("travel")
    assert pack is not None
    return pack


def _golden(case_id: str) -> BenchmarkInputCase:
    return next(c for c in load_golden_benchmark_cases("travel") if c.case_id == case_id)


def _xlsx(rows: list[list[object]], *, title: str = TEMPLATE_CASE_SHEET) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_HEADERS = [
    "案件ID",
    "タイトル",
    "審査対象原稿",
    "持ち込み規程",
    "期待ルールID(カンマ区切り・正常は空欄)",
    "正常対照(TRUE/FALSE)",
    "現行手作業時間(分)",
]


def _poc_report_with_misses() -> BenchmarkReport:
    violation = _golden("GOLD-TRV-01")
    clean = _golden("GOLD-TRV-05")
    cases = [
        violation.model_copy(update={"case_id": "PoC-01", "expected_rule_ids": ["TRV-001", "TRV-999"], "manual_review_minutes": 40}),
        _golden("GOLD-TRV-02").model_copy(update={"case_id": "PoC-02", "manual_review_minutes": 30}),
        clean.model_copy(update={"case_id": "PoC-03", "manual_review_minutes": 20}),
    ]
    return run_benchmark_for_domain("travel", cases)


def _acme_pack():
    return _travel_pack().model_copy(update={"id": "acme-travel-custom", "name": "ACME 旅行広告 Pack", "version": "0.3.0"})


def _passing_poc_report() -> BenchmarkReport:
    cases = [
        _golden("GOLD-TRV-01").model_copy(update={"case_id": "A-1", "manual_review_minutes": 40}),
        _golden("GOLD-TRV-05").model_copy(update={"case_id": "A-2", "manual_review_minutes": 20}),
    ]
    pack = _acme_pack()
    return run_benchmark_for_domain(pack.id, cases, pack_override=pack)


def _clean_only_report() -> BenchmarkReport:
    return run_benchmark_for_domain("travel", [_golden("GOLD-TRV-05").model_copy(update={"manual_review_minutes": 20})])


def _all_slide_text(slide) -> str:
    parts: list[str] = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            parts.append(shape.text_frame.text)
        if shape.has_table:
            parts.extend(cell.text for row in shape.table.rows for cell in row.cells)
    return "\n".join(parts)


def _docx_text(doc) -> str:
    texts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        texts.extend(cell.text for row in table.rows for cell in row.cells)
    return "\n".join(texts)


def _workbook_bytes(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _template_with_rows(pack, rows: list[list[object]]) -> bytes:
    """ダウンロードしたテンプレートの PoC_Cases シート（4 行目以降）へ顧客データを記入した .xlsx を返す。"""
    wb = load_workbook(io.BytesIO(generate_benchmark_template_xlsx(pack)))
    ws = wb[TEMPLATE_CASE_SHEET]
    for offset, values in enumerate(rows):
        for col, value in enumerate(values, 1):
            ws.cell(row=4 + offset, column=col, value=value)
    return _workbook_bytes(wb)


def _reference_example_rows(raw_template: bytes) -> list[list[object]]:
    ws = load_workbook(io.BytesIO(raw_template))[TEMPLATE_EXAMPLE_SHEET]
    return [list(row) for row in ws.iter_rows(min_row=4, max_col=len(_HEADERS), values_only=True) if row[0]]


def _all_pptx_text(prs) -> str:
    return "\n".join(_all_slide_text(slide) for slide in prs.slides)


# ---------------------------------------------------------------------------
# Excel テンプレート生成・安全な読み込み
# ---------------------------------------------------------------------------


class TestBenchmarkTemplateXlsx:
    def test_template_separates_blank_input_sheet_from_reference_sheets(self) -> None:
        pack = _travel_pack()
        wb = load_workbook(io.BytesIO(generate_benchmark_template_xlsx(pack)))

        assert wb.sheetnames == [TEMPLATE_CASE_SHEET, TEMPLATE_EXAMPLE_SHEET, TEMPLATE_RULE_SHEET]
        assert wb.active.title == TEMPLATE_CASE_SHEET
        input_ws = wb[TEMPLATE_CASE_SHEET]
        header_row = next(row for row in input_ws.iter_rows(values_only=True) if row and row[0] == "案件ID")
        assert list(header_row[: len(_HEADERS)]) == _HEADERS
        # 入力シートは見出しより下に記入例データを持たない（書式付きの空欄行のみ）
        data_values = [v for row in input_ws.iter_rows(min_row=4, values_only=True) for v in row if v not in (None, "")]
        assert data_values == []
        assert input_ws.cell(row=4, column=1).border.left.style == "thin"
        listed_ids = {row[0] for row in wb[TEMPLATE_RULE_SHEET].iter_rows(min_row=2, values_only=True)}
        assert {r.rule_id for r in pack.rules} | {r.rule_id for r in pack.required_items} <= listed_ids
        assert "BYOD-PRICE" in listed_ids

    def test_untouched_template_import_is_rejected_with_guidance(self) -> None:
        with pytest.raises(ValueError) as excinfo:
            parse_benchmark_cases_xlsx(generate_benchmark_template_xlsx(_travel_pack()))
        assert str(excinfo.value) == _UNTOUCHED_TEMPLATE_MESSAGE

    def test_reference_examples_are_never_imported_even_when_pasted_into_input_sheet(self) -> None:
        pack = _travel_pack()
        raw = generate_benchmark_template_xlsx(pack)
        examples = _reference_example_rows(raw)
        assert [row[0] for row in examples] == ["EX-01", "EX-02"]

        with pytest.raises(ValueError, match="評価ケースが入力されていません"):
            parse_benchmark_cases_xlsx(_template_with_rows(pack, examples))

        legacy = _xlsx([_HEADERS, *examples], title="PoC評価案件入力")
        with pytest.raises(ValueError, match="評価ケースが入力されていません"):
            parse_benchmark_cases_xlsx(legacy)

    def test_filled_template_round_trip_reads_only_customer_rows(self) -> None:
        pack = _travel_pack()
        violation, clean = _golden("GOLD-TRV-01"), _golden("GOLD-TRV-05")
        raw = _template_with_rows(
            pack,
            [
                ["A-01", "自社 違反原稿", violation.document, "", ", ".join(violation.expected_rule_ids), "FALSE", 30],
                ["A-02", "自社 正常原稿", clean.document, "", "", "TRUE", 15],
            ],
        )

        cases = parse_benchmark_cases_xlsx(raw)

        assert [c.case_id for c in cases] == ["A-01", "A-02"]
        assert (cases[0].manual_review_minutes, cases[1].manual_review_minutes) == (30.0, 15.0)
        report = run_benchmark_for_domain(pack.id, cases)
        assert report.poc_gate_status == "pass" and report.poc_gate_passed is True

    def test_reference_examples_for_custom_pack_without_golden_cases(self) -> None:
        custom = _travel_pack().model_copy(update={"id": "acme-travel-custom", "name": "ACME 旅行広告 Pack"})
        examples = _reference_example_rows(generate_benchmark_template_xlsx(custom))

        assert [row[0] for row in examples] == ["EX-01", "EX-02"]
        assert all(str(row[1]).startswith("【記入例】") for row in examples)
        assert str(examples[0][2]).strip() == custom.sample_document.strip()
        assert examples[1][5] is True and not examples[1][4]

    def test_example_rule_ids_are_capped_for_packs_with_51_mandatory_rules(self) -> None:
        travel = _travel_pack()
        required = [
            RequiredItemRule(
                rule_id=f"ACME-REQ-{i:03d}",
                category="必須記載",
                severity="medium",
                title=f"必須記載項目 {i:03d}",
                any_keywords=[f"未記載キーワード{i:03d}"],
                issue="必須記載が見当たりません。",
                citation="ACME 社内規程",
                suggested_addition="必須記載を追記してください。",
            )
            for i in range(51)
        ]
        custom = travel.model_copy(update={"id": "acme-51-required", "name": "ACME 51 必須", "required_items": required})
        findings, _ = evaluate_document_deterministic(custom, custom.sample_document, custom_regulations=custom.sample_custom_regulation)
        assert len({f.rule_id for f in findings}) > 50

        raw = generate_benchmark_template_xlsx(custom)
        example = _reference_example_rows(raw)[0]
        example_ids = [token.strip() for token in str(example[4]).split(",") if token.strip()]
        assert len(example_ids) == 50
        listed = {row[0] for row in load_workbook(io.BytesIO(raw))[TEMPLATE_RULE_SHEET].iter_rows(min_row=2, values_only=True)}
        assert set(example_ids) <= listed
        assert {f"ACME-REQ-{i:03d}" for i in range(51)} <= listed

        # 記入例の行をタイトルだけ自社案件に書き換えて入力しても、期待ルールID上限（50 件）内で取り込める
        copied = [example[0], "ACME 実案件", *example[2:]]
        cases = parse_benchmark_cases_xlsx(_template_with_rows(custom, [copied]))
        assert len(cases) == 1 and len(cases[0].expected_rule_ids) == 50

    def test_real_estate_rule_reference_lists_calculator_rule_ids(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        ws = load_workbook(io.BytesIO(generate_benchmark_template_xlsx(pack)))[TEMPLATE_RULE_SHEET]
        rows = {row[0]: row for row in ws.iter_rows(min_row=2, values_only=True)}

        assert {"RE-CALC-WALK", "RE-CALC-AREA", "RE-CALC-WALK-BASIS"} <= set(rows)
        assert rows["RE-CALC-WALK"][4] == "計算チェック（自動検算）"
        travel_ws = load_workbook(io.BytesIO(generate_benchmark_template_xlsx(_travel_pack())))[TEMPLATE_RULE_SHEET]
        assert not any(str(row[0]).startswith("RE-CALC") for row in travel_ws.iter_rows(min_row=2, values_only=True))

    def test_parser_normalizes_separators_booleans_minutes_and_column_order(self) -> None:
        reordered = ["正常対照(TRUE/FALSE)", "審査対象原稿", "案件ID", "期待ルールID", "現行手作業時間(分)", "タイトル"]
        raw = _xlsx(
            [
                ["PoC 評価案件（顧客記入）"],
                reordered,
                ["FALSE", "業界No.1 の\r\n最安値！", "C-01", "TRV-001、TRV-002", "45分", "最上級表現"],
                ["いいえ", "満足度98%", "C-02", "ＴＲＶ－００３，TRV-004 TRV-003", 12.5, None],
                [None, None, None, None, None, None],
                ["はい", "正常な原稿です。", "C-03", None, None, "正常"],
                [True, "正常原稿2", "C-04", "", 0, "正常2"],
                [1, "正常原稿3", None, "", "", "正常3"],
                ["FALSE", None, None, None, None, None],
            ]
        )

        cases = parse_benchmark_cases_xlsx(raw)

        assert [c.case_id for c in cases] == ["C-01", "C-02", "C-03", "C-04", "CASE-005"]
        assert cases[0].expected_rule_ids == ["TRV-001", "TRV-002"]
        assert cases[0].document == "業界No.1 の\n最安値！"
        assert cases[0].manual_review_minutes == 45.0 and cases[0].is_clean_control is False
        assert cases[1].expected_rule_ids == ["TRV-003", "TRV-004"]
        assert cases[1].title == "C-02" and cases[1].manual_review_minutes == 12.5
        assert [c.is_clean_control for c in cases[2:]] == [True, True, True]
        assert cases[2].manual_review_minutes is None and cases[3].manual_review_minutes == 0.0

    def test_parser_rejects_zip_bomb_before_loading_workbook(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")
            archive.writestr("xl/worksheets/sheet1.xml", b"\0" * (50 * 1024 * 1024 + 1))
        assert len(buf.getvalue()) < 1024 * 1024

        with pytest.raises(ValueError, match="ZIP 爆弾"):
            parse_benchmark_cases_xlsx(buf.getvalue())

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            (b"", "空"),
            (b"this is not an excel file", "読み込めません"),
            (_xlsx([["見出しなし"], ["データ"]]), "ヘッダー行"),
            (_xlsx([_HEADERS]), "評価ケースが入力されていません"),
            (_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "", "多分", ""]]), "正常対照"),
            (_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "", "FALSE", 700]]), "0〜600"),
            (_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "", "FALSE", "長め"]]), "数値"),
            (_xlsx([_HEADERS, ["C-01", "t", "", "", "TRV-001", "FALSE", ""]]), "審査対象原稿が空"),
            (_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "", "", ""], ["C-01", "t", "原稿2", "", "", "", ""]]), "重複"),
            (_xlsx([_HEADERS, ["x" * 65, "t", "原稿", "", "", "", ""]]), "案件ID"),
            (_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "TRV-001", "TRUE", ""]]), "2 行目: 矛盾した評価ケース"),
        ],
        ids=[
            "empty",
            "not-zip",
            "no-header",
            "no-rows",
            "bad-bool",
            "minutes-range",
            "minutes-text",
            "no-doc",
            "dup",
            "long-id",
            "contradictory-clean",
        ],
    )
    def test_parser_rejects_empty_or_malformed_sheets(self, raw: bytes, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            parse_benchmark_cases_xlsx(raw)

    def test_parser_enforces_max_case_count(self) -> None:
        rows = [_HEADERS] + [[f"C-{i:03d}", "t", "原稿", "", "", "", ""] for i in range(MAX_BENCHMARK_CASES + 1)]
        with pytest.raises(ValueError, match=f"最大 {MAX_BENCHMARK_CASES} 件"):
            parse_benchmark_cases_xlsx(_xlsx(rows))

    def test_parser_falls_back_to_first_non_reference_sheet(self) -> None:
        cases = parse_benchmark_cases_xlsx(_xlsx([_HEADERS, ["C-01", "t", "原稿", "", "", "", ""]], title="Sheet1"))
        assert [c.case_id for c in cases] == ["C-01"]

        wb = Workbook()
        wb.active.title = TEMPLATE_EXAMPLE_SHEET
        wb.active.append(_HEADERS)
        wb.active.append(["EX-99", "参考", "参考原稿", "", "", "", ""])
        customer = wb.create_sheet("顧客データ")
        customer.append(_HEADERS)
        customer.append(["C-02", "t", "原稿", "", "", "", ""])
        assert [c.case_id for c in parse_benchmark_cases_xlsx(_workbook_bytes(wb))] == ["C-02"]


# ---------------------------------------------------------------------------
# ベンチマーク拡張（customer_poc・実測時間・工数短縮・PoC 合否目安・pack_override）
# ---------------------------------------------------------------------------


class TestBenchmarkPocMetrics:
    def test_custom_pack_override_measures_time_savings_without_registry_pollution(self) -> None:
        custom = _travel_pack().model_copy(update={"id": "acme-travel-custom", "name": "ACME 旅行広告 Pack", "version": "0.3.0"})
        cases = [
            _golden("GOLD-TRV-01").model_copy(update={"case_id": "A-1", "manual_review_minutes": 40}),
            _golden("GOLD-TRV-05").model_copy(update={"case_id": "A-2", "manual_review_minutes": 20}),
        ]

        report = run_benchmark_for_domain(custom.id, cases, pack_override=custom)

        assert get_domain_pack(custom.id) is None
        assert (report.domain_id, report.pack_name, report.pack_version) == (custom.id, custom.name, "0.3.0")
        assert report.evaluation_mode == "customer_poc"
        assert report.avg_elapsed_ms > 0 and report.total_elapsed_ms >= 0
        assert report.avg_manual_minutes == 30.0
        # AI 支援後も max(処理時間 + 3 分, 現行の 35% = 10.5 分) は人の最終確認時間として残す
        assert report.estimated_minutes_saved_per_case == 19.5
        assert report.estimated_minutes_saved_per_case == estimate_minutes_saved_per_case(30.0, report.avg_elapsed_ms)
        assert report.recall == 1.0 and report.clean_control_pass_rate == 1.0
        assert (report.poc_gate_status, report.poc_gate_passed, report.total_expected_findings) == ("pass", True, report.true_positives)
        assert "人による最終判断時間を含みます" in report.disclaimer
        with pytest.raises(ValueError, match="未登録"):
            run_benchmark_for_domain(custom.id, cases)

    def test_time_savings_formula_is_conservative_for_short_reviews(self) -> None:
        assert estimate_minutes_saved_per_case(2.0, 50.0) == 0.0
        assert estimate_minutes_saved_per_case(5.0, 60_000.0) == 1.0

    def test_poc_gate_fails_on_missed_rules_or_clean_control_false_positives(self) -> None:
        clean = _golden("GOLD-TRV-05")
        missed = run_benchmark_for_domain(
            "travel",
            [_golden("GOLD-TRV-01").model_copy(update={"expected_rule_ids": ["TRV-001", "TRV-002", "TRV-999"]}), clean],
        )
        assert missed.recall < missed.poc_pass_threshold_recall
        assert (missed.poc_gate_status, missed.poc_gate_passed) == ("fail", False)
        assert missed.avg_manual_minutes is None and missed.estimated_minutes_saved_per_case is None

        noisy_clean = run_benchmark_for_domain(
            "travel",
            [_golden("GOLD-TRV-01"), _golden("GOLD-TRV-01").model_copy(update={"case_id": "N-1", "is_clean_control": True, "expected_rule_ids": []})],
        )
        assert noisy_clean.recall == 1.0 and noisy_clean.clean_control_pass_rate == 0.0
        assert (noisy_clean.poc_gate_status, noisy_clean.poc_gate_passed) == ("fail", False)

    @pytest.mark.parametrize(
        "case_ids",
        [["GOLD-TRV-05"], ["GOLD-TRV-01", "GOLD-TRV-02"]],
        ids=["clean-only", "violation-only"],
    )
    def test_poc_gate_requires_both_violation_and_clean_control_evidence(self, case_ids: list[str]) -> None:
        report = run_benchmark_for_domain("travel", [_golden(case_id) for case_id in case_ids])

        assert report.evaluation_mode == "customer_poc"
        assert (report.poc_gate_status, report.poc_gate_passed) == ("insufficient_evidence", False)
        if case_ids == ["GOLD-TRV-05"]:
            # 期待指摘 0 件で再現率を 100% と誤表示しない
            assert report.total_expected_findings == 0 and report.recall == 0.0
        else:
            assert report.clean_control_cases == 0 and report.recall == 1.0

    def test_zero_expected_findings_with_false_positives_is_not_a_pass(self) -> None:
        noisy = [
            _golden("GOLD-TRV-01").model_copy(update={"case_id": f"FP-{i}", "expected_rule_ids": []}) for i in range(2)
        ]
        report = run_benchmark_for_domain("travel", [*noisy, _golden("GOLD-TRV-05")])

        assert report.total_expected_findings == 0 and report.false_positives >= 2
        assert report.recall == 0.0 and report.clean_control_pass_rate == 1.0
        assert (report.poc_gate_status, report.poc_gate_passed) == ("insufficient_evidence", False)

    def test_contradictory_clean_control_case_is_rejected(self) -> None:
        contradictory = _golden("GOLD-TRV-05").model_copy(update={"expected_rule_ids": ["TRV-001"]})
        with pytest.raises(ValueError, match="矛盾した評価ケース: expected_clean=true なのに expected_rule_ids が指定されています"):
            run_benchmark_for_domain("travel", [_golden("GOLD-TRV-01"), contradictory])

    def test_poc_gate_uses_unrounded_recall_and_clean_control_false_positive_rate(self) -> None:
        # 4499 / 4999 = 0.89998 は 4 桁丸めで 0.9 になるが、丸める前の値で判定するため不合格
        assert round(4499 / 4999, 4) == 0.9
        gate = dict(true_positives=4499, false_negatives=500, clean_control_cases=1, clean_control_failures=0)
        assert evaluate_poc_gate("customer_poc", **gate) == "fail"
        assert evaluate_poc_gate("customer_poc", **{**gate, "true_positives": 4500}) == "pass"
        assert evaluate_poc_gate("customer_poc", true_positives=9, false_negatives=0, clean_control_cases=100, clean_control_failures=1) == "fail"
        assert evaluate_poc_gate("golden_regression", **gate) == "not_applicable"

    def test_gate_status_is_recomputed_instead_of_trusting_payload(self) -> None:
        failing = _poc_report_with_misses()
        assert failing.poc_gate_status == "fail"

        forged = BenchmarkReport.model_validate({**failing.model_dump(), "poc_gate_status": "pass", "poc_gate_passed": True})
        assert (forged.poc_gate_status, forged.poc_gate_passed) == ("fail", False)

    def test_golden_regression_defaults_stay_backward_compatible(self) -> None:
        report = run_benchmark_for_domain("travel")

        assert report.evaluation_mode == "golden_regression"
        assert report.pack_name == _travel_pack().name
        assert report.avg_manual_minutes is None and report.estimated_minutes_saved_per_case is None
        assert report.disclaimer.startswith("内蔵ゴールデンケースに対する回帰ベンチマーク計測値")
        assert (report.poc_gate_status, report.poc_gate_passed) == ("not_applicable", False)
        legacy_payload = report.model_dump(
            exclude={
                "pack_name",
                "evaluation_mode",
                "total_elapsed_ms",
                "avg_elapsed_ms",
                "avg_manual_minutes",
                "estimated_minutes_saved_per_case",
                "poc_pass_threshold_recall",
                "total_expected_findings",
                "poc_gate_status",
                "poc_gate_passed",
                "evaluation_run_id",
            }
        )
        legacy = BenchmarkReport.model_validate(legacy_payload)
        # 合否フィールドを持たない旧形式のレポートを合格扱いにしない
        assert legacy.evaluation_mode == "golden_regression"
        assert (legacy.poc_gate_status, legacy.poc_gate_passed, legacy.evaluation_run_id) == ("not_applicable", False, "")
        assert legacy.total_expected_findings == report.true_positives + report.false_negatives

    def test_manual_review_minutes_is_bounded(self) -> None:
        with pytest.raises(ValueError):
            BenchmarkInputCase(case_id="x", title="t", document="d", manual_review_minutes=601)


# ---------------------------------------------------------------------------
# PoC レポート（PowerPoint / Word）
# ---------------------------------------------------------------------------


def _shape_box(shape) -> tuple[int, int, int, int]:
    return shape.left, shape.top, shape.left + shape.width, shape.top + shape.height


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class TestPocReportPptx:
    def test_pptx_has_five_executive_slides_with_customer_kpis_and_missed_summary(self) -> None:
        report = _poc_report_with_misses()
        raw = export_poc_report_pptx(report, customer_name="ACME トラベル\x07株式会社", notes="対象: 広告審査課\x0bPoC 期間 2 か月")
        prs = Presentation(io.BytesIO(raw))

        assert len(prs.slides) == 5
        cover, kpi, table, findings, roadmap = (_all_slide_text(s) for s in prs.slides)
        assert "PoC 精度・効果検証レポート" in cover and "ACME トラベル株式会社 御中" in cover
        assert "PoC 基準未達 (要チューニング)" in cover and f"travel v{report.pack_version}" in cover and "PASS" not in cover
        for label in ("対象案件数", "再現率 Recall", "誤指摘率 FDR", "正常原稿 誤報ゼロ率", "実測処理時間", "想定工数短縮"):
            assert label in kpi
        assert f"{report.recall * 100:.1f}%" in kpi
        # 基準未達の PoC では工数短縮の試算を提示しない
        assert report.estimated_minutes_saved_per_case is not None
        assert f"約 {report.estimated_minutes_saved_per_case:.1f} 分 / 件" not in kpi and "判定保留" in kpi
        assert "PoC-01" in table and "TRV-999" in table and "要調整" in table and "合格" in table
        assert "見逃し 1 件" in findings and "TRV-999" in findings and "推奨チューニング" in findings
        assert "Japan East" in roadmap and "50MB" in roadmap and "OBO" in roadmap and "$150" in roadmap and "$74" in roadmap
        assert "PoC 期間 2 か月" in prs.slides[0].notes_slide.notes_text_frame.text

        xml_parts = b"".join(
            part.blob for part in prs.part.package.iter_parts() if part.partname.endswith(".xml")
        )
        assert b"\x07" not in xml_parts and b"\x0b" not in xml_parts
        assert b'<a:ea typeface="Yu Gothic UI"/>' in xml_parts

    def test_pptx_layout_keeps_text_shapes_inside_slide_without_overlap(self) -> None:
        reports = [_poc_report_with_misses(), _passing_poc_report(), run_benchmark_for_domain("travel"), _clean_only_report()]
        for report in reports:
            prs = Presentation(io.BytesIO(export_poc_report_pptx(report, customer_name="ACME", notes="メモ")))
            for slide in prs.slides:
                boxes = []
                for shape in slide.shapes:
                    left, top, right, bottom = _shape_box(shape)
                    assert left >= 0 and top >= 0 and right <= prs.slide_width and bottom <= prs.slide_height
                    if shape.has_table or (shape.has_text_frame and shape.text_frame.text.strip()):
                        boxes.append(_shape_box(shape))
                for i, a in enumerate(boxes):
                    for b in boxes[i + 1 :]:
                        assert not _overlaps(a, b)

    def test_pptx_paginates_case_table_beyond_ten_cases(self) -> None:
        base = _golden("GOLD-TRV-02")
        cases = [base.model_copy(update={"case_id": f"C-{i:02d}"}) for i in range(23)]
        prs = Presentation(io.BytesIO(export_poc_report_pptx(run_benchmark_for_domain("travel", cases))))

        assert len(prs.slides) == 7
        table_slides = [s for s in prs.slides if any(shape.has_table for shape in s.shapes)]
        assert [len(next(sh for sh in s.shapes if sh.has_table).table.rows) for s in table_slides] == [11, 11, 4]
        assert "案件別評価結果（3/3）" in _all_slide_text(table_slides[-1])
        assert "7 / 7" in _all_slide_text(prs.slides[-1])

    def test_builtin_golden_pptx_is_labeled_internal_regression_without_customer_verdict(self) -> None:
        prs = Presentation(io.BytesIO(export_poc_report_pptx(run_benchmark_for_domain("travel"))))
        cover, kpi, findings = (_all_slide_text(prs.slides[i]) for i in (0, 1, 3))

        assert "見逃し 0 件" in findings and "誤指摘 0 件" in findings and "20〜50 件" in findings
        assert "社内回帰ベンチマーク（デモ参考値・顧客PoC判定対象外）" in cover
        assert "PASS" not in _all_pptx_text(prs) and "合格基準達成" not in _all_pptx_text(prs)
        assert "対象外" in kpi and "時間 / 月" not in kpi

    def test_passing_customer_poc_shows_pass_badge_and_labor_savings(self) -> None:
        report = _passing_poc_report()
        prs = Presentation(io.BytesIO(export_poc_report_pptx(report, customer_name="ACME")))
        cover, kpi = _all_slide_text(prs.slides[0]), _all_slide_text(prs.slides[1])

        assert report.poc_gate_status == "pass"
        assert "PoC 合格基準達成 (PASS)" in cover
        assert f"約 {report.estimated_minutes_saved_per_case:.1f} 分 / 件" in kpi

    def test_insufficient_evidence_report_withholds_verdict(self) -> None:
        report = _clean_only_report()
        prs = Presentation(io.BytesIO(export_poc_report_pptx(report)))
        text = _all_pptx_text(prs)

        assert "データ不足（判定保留：違反ケース・正常ケース両方が必要）" in text
        assert "PASS" not in text and "評価不可（期待指摘 0 件）" in text and "算出不可" in text


class TestPocReportDocx:
    def test_docx_contains_summary_case_tables_action_plan_and_checklist(self) -> None:
        report = _poc_report_with_misses()
        doc = DocxDocument(io.BytesIO(export_poc_report_docx(report, customer_name="ACME トラベル株式会社", notes="PoC 期間\x01 2 か月")))
        text = _docx_text(doc)

        for heading in ("エグゼクティブサマリ", "案件別評価結果", "アクションプラン", "本番導入準備チェックリスト", "免責事項", "備考"):
            assert heading in text
        assert "ACME トラベル株式会社 御中" in text and "PoC 基準未達 (要チューニング)" in text
        assert "PoC 期間 2 か月" in text and "\x01" not in text
        case_table = next(t for t in doc.tables if t.rows[0].cells[0].text == "案件ID" and len(t.columns) == 7)
        assert len(case_table.rows) == report.total_cases + 1
        missed_table = next(t for t in doc.tables if len(t.columns) == 4 and t.rows[0].cells[2].text == "見逃しルールID")
        assert missed_table.rows[1].cells[2].text == "TRV-999"
        checklist = next(t for t in doc.tables if t.rows[0].cells[0].text == "観点")
        areas = {row.cells[0].text for row in checklist.rows[1:]}
        assert {"法務", "業務部門", "IT（情報システム）", "内部監査"} <= areas
        assert report.disclaimer in text

    def test_docx_for_builtin_golden_reports_clean_result_without_customer_verdict(self) -> None:
        doc = DocxDocument(io.BytesIO(export_poc_report_docx(run_benchmark_for_domain("travel"))))
        text = _docx_text(doc)

        assert "見逃しはありません" in text and "誤指摘）はありません" in text and "備考" not in text
        assert "社内回帰ベンチマーク（デモ参考値・顧客PoC判定対象外）" in text
        assert "PASS" not in text and "合格基準達成" not in text
        labor_row = next(row for t in doc.tables for row in t.rows if row.cells[0].text == "想定工数短縮")
        assert labor_row.cells[1].text == "対象外"


# ---------------------------------------------------------------------------
# 評価 Run の正本スナップショット（B8）
# ---------------------------------------------------------------------------


class TestBenchmarkRunSnapshots:
    def test_register_and_get_enforce_owner_isolation_and_preserve_snapshot(self) -> None:
        report = _passing_poc_report()

        run_id = register_benchmark_run("owner-a", report, cases_count=2)

        assert report.evaluation_run_id == run_id and len(run_id) >= 16
        report.pack_version = "9.9.9"
        report.case_results.clear()
        snapshot = get_benchmark_run("owner-a", run_id)
        assert snapshot is not None
        assert (snapshot.pack_version, snapshot.evaluation_run_id, snapshot.total_cases) == ("0.3.0", run_id, 2)
        assert len(snapshot.case_results) == 2 and snapshot.poc_gate_status == "pass"
        assert get_benchmark_run("owner-b", run_id) is None
        assert get_benchmark_run("owner-a", "unknown-run") is None
        assert get_benchmark_run("", run_id) is None

        snapshot.pack_version = "tampered"
        again = get_benchmark_run("owner-a", run_id)
        assert again is not None and again.pack_version == "0.3.0"
        assert register_benchmark_run("owner-a", _passing_poc_report(), 2) != run_id

    def test_runs_expire_after_ttl_and_store_is_bounded(self, monkeypatch) -> None:
        now = [1_000.0]
        monkeypatch.setattr(workbench_benchmark, "_run_store_now", lambda: now[0])
        report = _passing_poc_report()

        expiring = register_benchmark_run("owner-a", report, 2)
        now[0] += BENCHMARK_RUN_TTL_SECONDS - 1
        assert get_benchmark_run("owner-a", expiring) is not None
        now[0] += 2
        assert get_benchmark_run("owner-a", expiring) is None

        run_ids = [register_benchmark_run("owner-a", report, 2) for _ in range(MAX_BENCHMARK_RUNS + 3)]
        assert len(workbench_benchmark._benchmark_runs) == MAX_BENCHMARK_RUNS
        assert all(get_benchmark_run("owner-a", rid) is None for rid in run_ids[:3])
        assert get_benchmark_run("owner-a", run_ids[-1]) is not None

        clear_benchmark_runs()
        assert get_benchmark_run("owner-a", run_ids[-1]) is None
        with pytest.raises(ValueError):
            register_benchmark_run("", report, 2)

    def test_exports_show_snapshot_pack_version_and_run_id(self) -> None:
        run_id = register_benchmark_run("owner-a", _passing_poc_report(), 2)
        snapshot = get_benchmark_run("owner-a", run_id)
        assert snapshot is not None

        prs = Presentation(io.BytesIO(export_poc_report_pptx(snapshot, customer_name="ACME")))
        cover = _all_slide_text(prs.slides[0])
        assert f"評価 Run ID: {run_id}" in cover and "acme-travel-custom v0.3.0" in cover
        assert all(f"評価 Run ID: {run_id}" in _all_slide_text(slide) for slide in prs.slides)

        doc = DocxDocument(io.BytesIO(export_poc_report_docx(snapshot, customer_name="ACME")))
        meta = {row.cells[0].text: row.cells[1].text for row in doc.tables[0].rows}
        assert (meta["評価 Run ID"], meta["Pack バージョン"]) == (run_id, "v0.3.0")
        assert meta["PoC 合否判定"] == "PoC 合格基準達成 (PASS)"
        footer_text = "\n".join(p.text for p in doc.sections[0].footer.paragraphs)
        assert run_id in footer_text and "acme-travel-custom v0.3.0" in footer_text

    def test_unregistered_report_is_marked_in_audit_footer(self) -> None:
        prs = Presentation(io.BytesIO(export_poc_report_pptx(_poc_report_with_misses())))
        assert "評価 Run ID: 未登録" in _all_slide_text(prs.slides[0])


# ---------------------------------------------------------------------------
# 50MB Azure Blob Storage 原本ストア（BlobServiceClient をモック）
# ---------------------------------------------------------------------------


class _FakeBlobError(Exception):
    def __init__(self, status_code: int, error_code: str = "") -> None:
        super().__init__(f"({status_code}) fake blob error")
        self.status_code = status_code
        self.error_code = error_code


class _FakeDownloader:
    def __init__(self, data: bytes, metadata: dict[str, str]) -> None:
        self._data = data
        self.size = len(data)
        self.properties = SimpleNamespace(metadata=dict(metadata))

    def readall(self) -> bytes:
        return self._data


class _FakeBlobContainer:
    """overwrite=False の新規作成・メタデータ・一覧・削除・障害注入を再現する Blob コンテナの代替。"""

    def __init__(self) -> None:
        self.blobs: dict[str, dict[str, object]] = {}
        self.deleted: list[str] = []
        self.uploads: list[dict[str, object]] = []
        self.outage = False

    def _check(self) -> None:
        if self.outage:
            raise _FakeBlobError(503, "ServerBusy")

    def list_blobs(self, name_starts_with: str = ""):
        self._check()
        return [SimpleNamespace(name=name) for name in sorted(self.blobs) if name.startswith(name_starts_with)]

    def upload_blob(self, name, data, overwrite=False, metadata=None, content_settings=None, **kwargs):
        self._check()
        self.uploads.append({"name": name, "overwrite": overwrite, "content_type": content_settings.content_type})
        if name in self.blobs and not overwrite:
            raise _FakeBlobError(409, "BlobAlreadyExists")
        self.blobs[name] = {"data": bytes(data), "metadata": dict(metadata or {})}

    def get_blob_client(self, name):
        container = self

        class _Client:
            def download_blob(self, **kwargs):
                container._check()
                if name not in container.blobs:
                    raise _FakeBlobError(404, "BlobNotFound")
                blob = container.blobs[name]
                return _FakeDownloader(blob["data"], blob["metadata"])

        return _Client()

    def delete_blob(self, name, delete_snapshots=None, **kwargs):
        self._check()
        self.deleted.append(name)
        if self.blobs.pop(name, None) is None:
            raise _FakeBlobError(404, "BlobNotFound")


@pytest.fixture
def fake_blob(monkeypatch) -> _FakeBlobContainer:
    import azure.identity
    import azure.storage.blob

    container = _FakeBlobContainer()
    created: list[tuple[str, object]] = []

    class _FakeBlobServiceClient:
        def __init__(self, account_url: str, credential: object = None) -> None:
            created.append((account_url, credential))

        def get_container_client(self, name: str) -> _FakeBlobContainer:
            container.container_name = name
            return container

    monkeypatch.setattr(azure.storage.blob, "BlobServiceClient", _FakeBlobServiceClient)
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: "managed-identity")
    monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
    container.created = created
    return container


def _bare_case(case_id: str, owner_id: str):
    from src.workbench import ReviewCase

    return ReviewCase(
        case_id=case_id,
        owner_id=owner_id,
        domain_id="proposal_review",
        pack_version="1.0.0",
        title="Blob 原本テスト",
        original_document="本文",
        revised_document="本文",
        created_at="2026-12-16T00:00:00+00:00",
        updated_at="2026-12-16T00:00:00+00:00",
    )


def _blob_name(owner_id: str, case_id: str, ext: str = ".docx") -> str:
    return f"{hashlib.sha256(owner_id.encode('utf-8')).hexdigest()[:32]}/{case_id}{ext}"


def _two_mb_docx() -> bytes:
    return b"PK\x03\x04" + bytes(range(256)) * (2 * 1024 * 1024 // 256)


def _save_case_with_binary(case_id: str, owner_id: str, payload: bytes, filename: str = "企画書.docx"):
    case = _bare_case(case_id, owner_id)
    prepared = binary_store.prepare_source_binary(case_id, owner_id, filename, payload)
    binary_store.apply_binary_result_to_case(case, prepared.result)
    result = binary_store.save_case_and_binary_sync(case, prepared)
    return case, result


def _sqlite_binary_rows(tmp_path) -> int:
    with sqlite3.connect(tmp_path / _DB_NAME) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS workbench_binaries (case_id TEXT PRIMARY KEY, owner_id TEXT, ext TEXT, "
            "filename TEXT, sha256 TEXT, size_bytes INTEGER, payload BLOB, created_at TEXT)"
        )
        return conn.execute("SELECT COUNT(*) FROM workbench_binaries").fetchone()[0]


class _MinimalCosmosContainer:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, object]] = {}

    def create_item(self, body: dict[str, object]) -> dict[str, object]:
        key = (str(body["id"]), str(body["user_id"]))
        if key in self.items:
            raise _FakeBlobError(409)
        self.items[key] = {**body, "_etag": '"etag-1"'}
        return dict(self.items[key])

    def read_item(self, item: str, partition_key: str) -> dict[str, object]:
        if (item, partition_key) not in self.items:
            raise _FakeBlobError(404)
        return dict(self.items[(item, partition_key)])

    def delete_item(self, item: str, partition_key: str, etag: str | None = None, match_condition: object = None) -> None:
        current = self.items.get((item, partition_key))
        if current is not None and etag is not None and current.get("_etag") != etag:
            raise _FakeBlobError(412)
        if self.items.pop((item, partition_key), None) is None:
            raise _FakeBlobError(404)


class TestBlobBinaryStore:
    def test_storage_info_reflects_configured_backend(self, monkeypatch) -> None:
        assert binary_store.get_active_binary_storage_info() == {
            "backend": "sqlite",
            "max_binary_bytes": binary_store.MAX_SQLITE_BINARY_BYTES,
        }
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        assert binary_store.get_active_binary_storage_info()["backend"] == "cosmos"
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        assert binary_store.is_blob_binary_store_configured() is True
        assert binary_store.get_active_binary_storage_info() == {"backend": "blob", "max_binary_bytes": 50 * 1024 * 1024}
        monkeypatch.setenv("WORKBENCH_DISABLE_BLOB", "true")
        assert binary_store.is_blob_binary_store_configured() is False
        assert binary_store.get_active_binary_storage_info()["backend"] == "cosmos"

    def test_saves_2mb_original_to_owner_namespaced_blob_and_loads_with_verification(self, fake_blob, tmp_path) -> None:
        payload = _two_mb_docx()
        assert len(payload) > binary_store.MAX_COSMOS_BINARY_BYTES

        case, result = _save_case_with_binary("case-blob-1", "owner-a@contoso.com", payload)

        assert result is not None and result.stored is True and result.backend == "blob"
        name = _blob_name("owner-a@contoso.com", "case-blob-1")
        assert set(fake_blob.blobs) == {name}
        metadata = fake_blob.blobs[name]["metadata"]
        assert metadata["owner_id_sha256"] == hashlib.sha256(b"owner-a@contoso.com").hexdigest()
        assert metadata["case_id"] == "case-blob-1" and metadata["sha256"] == hashlib.sha256(payload).hexdigest()
        assert fake_blob.uploads[0]["overwrite"] is False
        assert fake_blob.uploads[0]["content_type"].endswith("wordprocessingml.document")
        assert fake_blob.created == [(_BLOB_URL, "managed-identity")]
        assert fake_blob.container_name == "workbench-originals"

        loaded = binary_store.load_source_binary_sync("case-blob-1", "owner-a@contoso.com", expected_sha256=case.source_binary_sha256)
        assert loaded is not None and loaded.payload == payload
        assert loaded.filename == "企画書.docx" and loaded.ext == ".docx" and loaded.size_bytes == len(payload)
        assert binary_store.load_source_binary_sync("case-blob-1", "owner-b") is None
        assert _sqlite_binary_rows(tmp_path) == 0
        from src.workbench import ReviewCase

        stored_case = workbench_store.load_case_sync("case-blob-1", "owner-a@contoso.com", ReviewCase)
        assert stored_case is not None and stored_case.has_preserved_source_binary is True

    def test_blob_mode_with_cosmos_keeps_large_original_out_of_cosmos(self, fake_blob, monkeypatch) -> None:
        cosmos = _MinimalCosmosContainer()
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: cosmos)

        _save_case_with_binary("case-blob-2", "owner-a", _two_mb_docx())

        assert set(cosmos.items) == {("wb-case-blob-2", "owner-a")}
        assert _blob_name("owner-a", "case-blob-2") in fake_blob.blobs
        assert binary_store.delete_case_and_binary_sync("case-blob-2", "owner-b") == (False, False)
        assert binary_store.delete_case_and_binary_sync("case-blob-2", "owner-a") == (True, True)
        assert cosmos.items == {} and fake_blob.blobs == {}

    def test_rejects_tampered_payload_owner_metadata_and_expected_hash(self, fake_blob) -> None:
        payload = b"PK\x03\x04 original"
        case, _ = _save_case_with_binary("case-tamper", "owner-a", payload)
        blob = fake_blob.blobs[_blob_name("owner-a", "case-tamper")]

        with pytest.raises(ValueError, match="SHA-256"):
            binary_store.load_source_binary_sync("case-tamper", "owner-a", expected_sha256="0" * 64)
        blob["data"] = b"PK\x03\x04 tampered"
        with pytest.raises(ValueError, match="改ざん"):
            binary_store.load_source_binary_sync("case-tamper", "owner-a")
        blob["data"] = payload
        blob["metadata"] = {**blob["metadata"], "owner_id_sha256": hashlib.sha256(b"owner-b").hexdigest()}
        with pytest.raises(ValueError, match="所有者"):
            binary_store.load_source_binary_sync("case-tamper", "owner-a", expected_sha256=case.source_binary_sha256)

    def test_case_save_failure_compensates_by_deleting_uploaded_blob(self, fake_blob, monkeypatch) -> None:
        def _boom(_conn, _case) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(workbench_store, "insert_case_sqlite", _boom)
        with pytest.raises(workbench_store.StorageUnavailableError):
            _save_case_with_binary("case-comp", "owner-a", _two_mb_docx())
        assert fake_blob.blobs == {} and fake_blob.deleted == [_blob_name("owner-a", "case-comp")]

    def test_existing_case_conflict_does_not_leave_new_blob(self, fake_blob) -> None:
        workbench_store.save_case_sync(_bare_case("case-dup", "owner-a"))

        with pytest.raises(workbench_store.StoreConflictError):
            _save_case_with_binary("case-dup", "owner-a", b"PK\x03\x04 new")
        assert fake_blob.blobs == {}

        _save_case_with_binary("case-dup2", "owner-a", b"PK\x03\x04 first")
        with pytest.raises(workbench_store.StoreConflictError):
            binary_store.save_source_binary_sync("case-dup2", "owner-a", "other.pptx", b"PK\x03\x04 second")
        assert list(fake_blob.blobs) == [_blob_name("owner-a", "case-dup2")]

    def test_delete_removes_case_and_blob_only_for_owner(self, fake_blob) -> None:
        from src.workbench import ReviewCase

        _save_case_with_binary("case-del", "owner-a", b"PK\x03\x04 data")

        assert binary_store.delete_case_and_binary_sync("case-del", "owner-b") == (False, False)
        assert _blob_name("owner-a", "case-del") in fake_blob.blobs
        assert binary_store.delete_case_and_binary_sync("case-del", "owner-a") == (True, True)
        assert fake_blob.blobs == {}
        assert workbench_store.load_case_sync("case-del", "owner-a", ReviewCase) is None
        assert binary_store.delete_case_and_binary_sync("case-del", "owner-a") == (False, False)

        # 原本 Blob が既に無い（404）案件も、案件本体は正常に削除できる
        workbench_store.save_case_sync(_bare_case("case-nobin", "owner-a"))
        assert binary_store.delete_case_and_binary_sync("case-nobin", "owner-a") == (True, False)

    def test_blob_outage_fails_closed_without_falling_back(self, fake_blob, tmp_path) -> None:
        from src.workbench import ReviewCase

        _save_case_with_binary("case-ok", "owner-a", b"PK\x03\x04 data")
        fake_blob.outage = True

        with pytest.raises(workbench_store.StorageUnavailableError):
            _save_case_with_binary("case-down", "owner-a", _two_mb_docx())
        assert workbench_store.load_case_sync("case-down", "owner-a", ReviewCase) is None
        assert _sqlite_binary_rows(tmp_path) == 0
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.load_source_binary_sync("case-ok", "owner-a")
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.delete_case_and_binary_sync("case-ok", "owner-a")
        assert workbench_store.load_case_sync("case-ok", "owner-a", ReviewCase) is not None

    def test_worm_retention_blocks_delete_with_clear_error(self, fake_blob) -> None:
        _save_case_with_binary("case-worm", "owner-a", b"PK\x03\x04 data")

        def _immutable(name, delete_snapshots=None, **kwargs):
            raise _FakeBlobError(409, "BlobImmutableDueToPolicy")

        fake_blob.delete_blob = _immutable
        with pytest.raises(workbench_store.StorageUnavailableError, match="WORM"):
            binary_store.delete_case_and_binary_sync("case-worm", "owner-a")

    def test_client_init_failure_and_insecure_url_fail_closed(self, monkeypatch) -> None:
        import azure.storage.blob

        def _broken(*_args, **_kwargs):
            raise ValueError("invalid account url")

        monkeypatch.setattr(azure.storage.blob, "BlobServiceClient", _broken)
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.load_source_binary_sync("case-x", "owner-a")

        binary_store.reset_blob_client_cache()
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", "http://insecure.blob.core.windows.net")
        with pytest.raises(workbench_store.StorageUnavailableError, match="https"):
            binary_store.load_source_binary_sync("case-x", "owner-a")

    def test_blob_limits_allow_50mb_and_skip_larger_files(self, fake_blob) -> None:
        within = binary_store.prepare_source_binary("case-big", "owner-a", "deck.pptx", _two_mb_docx())
        assert within.result.stored is True and within.result.backend == "blob"

        oversized = b"PK" + bytes(binary_store.MAX_BLOB_BINARY_BYTES)
        skipped = binary_store.prepare_source_binary("case-huge", "owner-a", "deck.pptx", oversized)
        assert skipped.result.stored is False and "50MB" in skipped.result.note
        with pytest.raises(ValueError, match="案件 ID"):
            binary_store.prepare_source_binary("../escape", "owner-a", "deck.pptx", b"PK data")

    def test_unset_blob_url_keeps_existing_sqlite_behavior(self, tmp_path) -> None:
        payload = _two_mb_docx()
        result = binary_store.save_source_binary_sync("case-sql", "owner-a", "plan.docx", payload)

        assert result.stored is True and result.backend == "sqlite"
        assert _sqlite_binary_rows(tmp_path) == 1
        loaded = binary_store.load_source_binary_sync("case-sql", "owner-a", expected_sha256=result.sha256)
        assert loaded is not None and loaded.payload == payload


# ---------------------------------------------------------------------------
# B1: Blob 構成時の 50MB Office 原本（書式保持パッチ）と ZIP bomb 対策
# ---------------------------------------------------------------------------


def _padded_docx(text: str, padding_bytes: int, *, compressible: bool = False) -> bytes:
    """本文 1 段落の正規の .docx に、画像相当の大きなメディアパートを追加した Office 原本を返す。"""
    doc = DocxDocument()
    doc.add_paragraph(text)
    base = io.BytesIO()
    doc.save(base)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base.getvalue())) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info.filename))
        padding = bytes(padding_bytes) if compressible else random.Random(0).randbytes(padding_bytes)
        dst.writestr(
            "word/media/padding.bin",
            padding,
            compress_type=zipfile.ZIP_DEFLATED if compressible else zipfile.ZIP_STORED,
        )
    return out.getvalue()


def _accepted_finding(document: str, needle: str, replacement: str) -> ReviewFinding:
    start = document.index(needle)
    return ReviewFinding.model_validate(
        {
            "finding_id": "REV-001",
            "rule_id": "TRV-001",
            "category": "テスト",
            "severity": "high",
            "title": "テスト指摘",
            "location": "本文",
            "line_number": 1,
            "match_start": start,
            "match_end": start + len(needle),
            "original_excerpt": needle,
            "issue": "テスト用の指摘です。",
            "evidence_source": "pack",
            "evidence_citation": "テスト規程",
            "evidence_state": "deterministic",
            "suggested_replacement": replacement,
            "suggested_guidance": "表現を見直してください。",
            "decision": "accepted",
        }
    )


class TestLargeOfficeOriginals:
    def test_max_office_upload_bytes_follows_blob_backend(self, monkeypatch) -> None:
        assert binary_store.get_max_office_upload_bytes() == 10 * _MIB
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        assert binary_store.get_max_office_upload_bytes() == 50 * _MIB
        monkeypatch.setenv("WORKBENCH_DISABLE_BLOB", "true")
        assert binary_store.get_max_office_upload_bytes() == 10 * _MIB

    def test_11mib_docx_is_patched_only_when_blob_backend_is_configured(self, monkeypatch) -> None:
        text = "業界最安値の旅"
        raw = _padded_docx(text, 11 * _MIB)
        assert len(raw) > 11 * _MIB
        finding = _accepted_finding(text, "業界最安値", "お得な価格")

        with pytest.raises(ValueError, match="上限（10MB）"):
            office_patch.patch_office_binary(raw, ".docx", text, [finding])

        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        result = office_patch.patch_office_binary(raw, ".docx", text, [finding])
        assert result.patched_finding_ids == ["REV-001"] and result.unmapped_finding_ids == []
        assert DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs[0].text == "お得な価格の旅"
        with pytest.raises(ValueError, match="上限（50MB）"):
            office_patch.patch_office_binary(raw + bytes(40 * _MIB), ".docx", text, [finding])

    def test_zip_bomb_guards_still_apply_with_extended_limit(self, monkeypatch) -> None:
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        monkeypatch.setattr(office_patch, "MAX_UNCOMPRESSED_ZIP_BYTES", _MIB)
        bomb = _padded_docx("本文", 16 * _MIB, compressible=True)
        assert len(bomb) < 200 * 1024

        with pytest.raises(ValueError, match="圧縮率"):
            office_patch.patch_office_binary(bomb, ".docx", "本文", [])
        monkeypatch.setattr(office_patch, "MAX_UNCOMPRESSED_TO_INPUT_RATIO", 0)
        with pytest.raises(ValueError, match="展開後サイズ"):
            office_patch.patch_office_binary(bomb, ".docx", "本文", [])
        monkeypatch.setattr(office_patch, "MAX_OOXML_ZIP_ENTRIES", 3)
        with pytest.raises(ValueError, match="エントリ数"):
            office_patch.patch_office_binary(_padded_docx("本文", 16), ".docx", "本文", [])


# ---------------------------------------------------------------------------
# B2: 応答ロスト・未確定コミット時に原本 Blob を破壊しない作成 / 案件を先に消す削除
# ---------------------------------------------------------------------------


def _prepared_case(case_id: str, owner_id: str, payload: bytes, *, case_factory=None):
    case = (case_factory or _bare_case)(case_id, owner_id)
    prepared = binary_store.prepare_source_binary(case_id, owner_id, "企画書.docx", payload)
    binary_store.apply_binary_result_to_case(case, prepared.result)
    return case, prepared


class TestSafeBlobCommitAndDelete:
    def test_lost_response_after_commit_keeps_blob_and_case(self, fake_blob, monkeypatch) -> None:
        real_save = workbench_store.save_case_sync

        def _commit_then_lose_response(case, **kwargs):
            real_save(case, **kwargs)
            raise workbench_store.StorageUnavailableError("保存応答が失われました")

        monkeypatch.setattr(workbench_store, "save_case_sync", _commit_then_lose_response)
        payload = _two_mb_docx()

        _case, result = _save_case_with_binary("case-lost", "owner-a", payload)

        assert result is not None and result.stored is True and result.storage_backend == "blob"
        assert _blob_name("owner-a", "case-lost") in fake_blob.blobs and fake_blob.deleted == []
        stored = workbench_store.load_case_sync("case-lost", "owner-a", ReviewCase)
        assert stored is not None and stored.has_preserved_source_binary is True
        loaded = binary_store.load_source_binary_sync("case-lost", "owner-a", expected_sha256=stored.source_binary_sha256)
        assert loaded is not None and loaded.payload == payload

    def test_unverifiable_commit_keeps_blob_and_reraises(self, fake_blob, monkeypatch) -> None:
        def _no_response(case, **kwargs):
            raise workbench_store.StorageUnavailableError("保存応答なし")

        def _verify_down():
            raise workbench_store.StorageUnavailableError("確認不能")

        monkeypatch.setattr(workbench_store, "save_case_sync", _no_response)
        case, prepared = _prepared_case("case-unknown", "owner-a", _two_mb_docx())
        with pytest.raises(workbench_store.StorageUnavailableError, match="保存応答なし"):
            binary_store.save_case_and_binary_sync(case, prepared, verify_case_exists_fn=_verify_down)
        assert _blob_name("owner-a", "case-unknown") in fake_blob.blobs and fake_blob.deleted == []

        # 既定の確認（案件レコード読込）自体が障害の場合も原本を削除しない
        def _record_lookup_down(_case_id, _owner_id):
            raise workbench_store.StorageUnavailableError("確認不能")

        monkeypatch.setattr(workbench_store, "load_case_record_sync", _record_lookup_down)
        case2, prepared2 = _prepared_case("case-unknown2", "owner-a", b"PK\x03\x04 data")
        with pytest.raises(workbench_store.StorageUnavailableError, match="保存応答なし"):
            binary_store.save_case_and_binary_sync(case2, prepared2)
        assert _blob_name("owner-a", "case-unknown2") in fake_blob.blobs and fake_blob.deleted == []

    def test_definitive_pre_commit_failure_compensates_blob(self, fake_blob, monkeypatch) -> None:
        def _rejected(case, **kwargs):
            raise workbench_store.StorageUnavailableError("書込拒否")

        verify_calls: list[str] = []

        def _not_committed() -> bool:
            verify_calls.append("checked")
            return False

        monkeypatch.setattr(workbench_store, "save_case_sync", _rejected)
        case, prepared = _prepared_case("case-rejected", "owner-a", _two_mb_docx())

        with pytest.raises(workbench_store.StorageUnavailableError, match="書込拒否"):
            binary_store.save_case_and_binary_sync(case, prepared, verify_case_exists_fn=_not_committed)
        assert verify_calls == ["checked"]
        assert fake_blob.blobs == {} and fake_blob.deleted == [_blob_name("owner-a", "case-rejected")]

    def test_interrupted_case_deletion_leaves_blob_untouched(self, fake_blob, monkeypatch) -> None:
        payload = b"PK\x03\x04 keep me"
        _save_case_with_binary("case-int", "owner-a", payload)

        def _locked(_conn, _case_id, _owner_id, **_kwargs) -> bool:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(workbench_store, "delete_case_sqlite", _locked)
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.delete_case_and_binary_sync("case-int", "owner-a")

        assert _blob_name("owner-a", "case-int") in fake_blob.blobs and fake_blob.deleted == []
        assert workbench_store.load_case_sync("case-int", "owner-a", ReviewCase) is not None
        loaded = binary_store.load_source_binary_sync("case-int", "owner-a")
        assert loaded is not None and loaded.payload == payload

    def test_interrupted_cosmos_case_deletion_leaves_blob_untouched(self, fake_blob, monkeypatch) -> None:
        cosmos = _MinimalCosmosContainer()
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: cosmos)
        _save_case_with_binary("case-cint", "owner-a", _two_mb_docx())

        def _delete_down(item: str, partition_key: str, **_kwargs: object) -> None:
            raise _FakeBlobError(503)

        cosmos.delete_item = _delete_down
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.delete_case_and_binary_sync("case-cint", "owner-a")
        assert ("wb-case-cint", "owner-a") in cosmos.items
        assert _blob_name("owner-a", "case-cint") in fake_blob.blobs and fake_blob.deleted == []

    def test_blob_failure_after_case_deletion_is_reported_and_retry_cleans_orphan(self, fake_blob) -> None:
        _save_case_with_binary("case-orphan", "owner-a", b"PK\x03\x04 data")
        real_delete_blob = fake_blob.delete_blob

        def _busy(name, delete_snapshots=None, **kwargs):
            raise _FakeBlobError(503, "ServerBusy")

        fake_blob.delete_blob = _busy
        with pytest.raises(workbench_store.StorageUnavailableError, match="案件は削除しましたが"):
            binary_store.delete_case_and_binary_sync("case-orphan", "owner-a")
        assert workbench_store.load_case_sync("case-orphan", "owner-a", ReviewCase) is None
        assert _blob_name("owner-a", "case-orphan") in fake_blob.blobs

        fake_blob.delete_blob = real_delete_blob
        assert binary_store.delete_case_and_binary_sync("case-orphan", "owner-b") == (False, False)
        assert _blob_name("owner-a", "case-orphan") in fake_blob.blobs
        assert binary_store.delete_case_and_binary_sync("case-orphan", "owner-a") == (False, True)
        assert fake_blob.blobs == {}


# ---------------------------------------------------------------------------
# N1: 案件ごとの原本保管先（storage_backend）による読込・削除のルーティング
# ---------------------------------------------------------------------------


class _LocatorReviewCase(ReviewCase):
    """原本保管先フィールドを持つ ReviewCase（`source_binary_storage_backend` 追加後のモデルを再現）。"""

    source_binary_storage_backend: str | None = None


def _locator_case(case_id: str, owner_id: str) -> _LocatorReviewCase:
    return _LocatorReviewCase(**_bare_case(case_id, owner_id).model_dump())


def _record_backend_in_sqlite(tmp_path, case_id: str, backend: str) -> None:
    with sqlite3.connect(tmp_path / _DB_NAME) as conn:
        (raw,) = conn.execute("SELECT payload_json FROM workbench_cases WHERE case_id = ?", (case_id,)).fetchone()
        data = json.loads(raw)
        data[binary_store.CASE_STORAGE_BACKEND_FIELD] = backend
        conn.execute("UPDATE workbench_cases SET payload_json = ? WHERE case_id = ?", (json.dumps(data), case_id))


class TestPerCaseStorageBackend:
    def test_storage_backend_locator_normalization(self) -> None:
        assert binary_store.normalize_storage_backend(None) is None
        assert binary_store.normalize_storage_backend(" ") is None
        assert binary_store.normalize_storage_backend("cosmos") == "cosmos_inline"
        assert binary_store.normalize_storage_backend("BLOB") == "blob"
        with pytest.raises(ValueError, match="未知の原本保管先"):
            binary_store.normalize_storage_backend("ftp")
        with pytest.raises(workbench_store.StorageUnavailableError, match="Cosmos DB の接続先が未構成"):
            binary_store.load_source_binary_sync("case-x", "owner-a", storage_backend="cosmos_inline")

    def test_legacy_sqlite_original_stays_readable_and_deletable_after_blob_is_enabled(
        self, fake_blob, monkeypatch, tmp_path
    ) -> None:
        monkeypatch.delenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL")
        payload = _two_mb_docx()
        case, result = _save_case_with_binary("case-legacy", "owner-a", payload)
        _save_case_with_binary("case-legacy2", "owner-a", b"PK\x03\x04 second")
        assert result is not None and (result.storage_backend, result.backend) == ("sqlite", "sqlite")

        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)

        # 保管先が未記録の旧案件は Blob 未検出（404）のときだけ SQLite へフォールバックする
        loaded = binary_store.load_source_binary_sync("case-legacy", "owner-a", expected_sha256=case.source_binary_sha256)
        assert loaded is not None and loaded.payload == payload and loaded.storage_backend == "sqlite"
        assert binary_store.delete_case_and_binary_sync("case-legacy2", "owner-a") == (True, True)

        # 保管先が記録された案件は Blob 障害中でも Blob に触れずに読込・削除できる
        fake_blob.outage = True
        recorded = binary_store.load_source_binary_sync("case-legacy", "owner-a", storage_backend="sqlite")
        assert recorded is not None and recorded.payload == payload
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.load_source_binary_sync("case-legacy", "owner-a")
        _record_backend_in_sqlite(tmp_path, "case-legacy", "sqlite")
        assert binary_store.delete_case_and_binary_sync("case-legacy", "owner-a") == (True, True)
        assert _sqlite_binary_rows(tmp_path) == 0 and fake_blob.deleted == []

    def test_recorded_blob_original_survives_blob_rollback(self, fake_blob, monkeypatch) -> None:
        payload = _two_mb_docx()
        case, prepared = _prepared_case("case-rollback", "owner-a", payload, case_factory=_locator_case)
        assert case.source_binary_storage_backend == "blob"
        binary_store.save_case_and_binary_sync(case, prepared)
        record = workbench_store.load_case_record_sync("case-rollback", "owner-a")
        assert record is not None and record[binary_store.CASE_STORAGE_BACKEND_FIELD] == "blob"

        monkeypatch.setenv("WORKBENCH_DISABLE_BLOB", "true")
        assert binary_store.configured_storage_backend() == "sqlite"
        loaded = binary_store.load_source_binary_sync(
            "case-rollback",
            "owner-a",
            expected_sha256=case.source_binary_sha256,
            storage_backend=case.source_binary_storage_backend,
        )
        assert loaded is not None and loaded.payload == payload and loaded.storage_backend == "blob"
        assert binary_store.delete_case_and_binary_sync("case-rollback", "owner-a") == (True, True)
        assert fake_blob.blobs == {}

        monkeypatch.delenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL")
        binary_store.reset_blob_client_cache()
        with pytest.raises(workbench_store.StorageUnavailableError, match="未構成"):
            binary_store.load_source_binary_sync("case-rollback", "owner-a", storage_backend="blob")

    def test_skipped_original_records_no_storage_backend(self, fake_blob) -> None:
        case, prepared = _prepared_case("case-skip", "owner-a", b"", case_factory=_locator_case)
        assert prepared.result.stored is False and prepared.result.storage_backend is None
        assert case.source_binary_storage_backend is None

    def test_delete_source_binary_routes_to_recorded_backend_only(self, fake_blob, monkeypatch, tmp_path) -> None:
        monkeypatch.delenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL")
        _save_case_with_binary("case-bin", "owner-a", b"PK\x03\x04 data")
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", _BLOB_URL)
        fake_blob.outage = True

        assert binary_store.delete_source_binary_sync("case-bin", "owner-b", storage_backend="sqlite") is False
        assert binary_store.delete_source_binary_sync("case-bin", "owner-a", storage_backend="sqlite") is True
        assert _sqlite_binary_rows(tmp_path) == 0
        assert workbench_store.load_case_sync("case-bin", "owner-a", ReviewCase) is not None
