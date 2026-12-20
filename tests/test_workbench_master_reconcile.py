"""Phase 7B Task 2: 構造化正本（物件台帳・価格表・商品マスター）突合エンジンと正本添付 API のテスト。"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from src import workbench_binary_store as binary_store
from src import workbench_store
from src.domain_packs import get_domain_pack, reset_domain_pack_cache
from src.main import app
from src.workbench import clear_workbench_store, evaluate_case_document_sync
from src.workbench_master_reconcile import (
    MAX_MASTER_ROWS,
    parse_master_table,
    reconcile_document_with_master,
)
from src.workbench_store import reset_store_backend_cache

_TODAY = date(2026, 12, 18)
_HEADERS = ["物件ID", "物件名", "販売価格(万円)", "専有面積(㎡)", "道路距離(m)", "取引態様", "免許番号", "次回更新予定日"]
_ROWS = [
    ["P-001", "パークタワー品川", 8500, 70.12, 400, "媒介", "東京都知事(3)第99999号", date(2027, 1, 31)],
    ["P-002", "グランドメゾン大崎", 6200, 55.0, 720, "売主", "国土交通大臣(1)第0001号", date(2027, 1, 31)],
]
_SINGLE_DOC = (
    "# パークタワー品川 販売図面\n"
    "交通: JR品川駅 徒歩8分（道路距離640m）\n"
    "専有面積: 66.0㎡（約25.0坪）\n"
    "価格: 8,400万円（税込）\n"
    "取引態様: 媒介 / 免許番号: TBD\n"
    "次回更新予定日: 2026-12-01"
)


@pytest.fixture(autouse=True)
def _reset_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "workbench_master.db"))
    monkeypatch.delenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", raising=False)
    reset_store_backend_cache()
    clear_workbench_store()
    reset_domain_pack_cache()
    limiter = app.state.limiter
    was_enabled = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = was_enabled
    clear_workbench_store()
    reset_domain_pack_cache()
    reset_store_backend_cache()


def _master_xlsx(rows: list[list[object]] | None = None, headers: list[str] | None = None, sheet: str = "物件台帳") -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet
    worksheet.append(headers or _HEADERS)
    for row in rows if rows is not None else _ROWS:
        worksheet.append(row)
    buf = io.BytesIO()
    workbook.save(buf)
    return buf.getvalue()


def _by_rule(findings, rule_id: str):
    return [f for f in findings if f.rule_id == rule_id]


_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TestParseMasterTable:
    def test_xlsx_cell_refs_sheet_name_and_column_aliases(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        assert table.sheet_name == "物件台帳"
        assert table.headers[:3] == ("物件ID", "物件名", "販売価格(万円)")
        assert table.rows[0].values[:5] == ("P-001", "パークタワー品川", "8500", "70.12", "400")
        assert table.rows[0].values[7] == "2027-01-31"
        assert table.rows[1].cell_refs[2] == "C3"
        assert table.column_indexes("key_id") == (0,) and table.column_indexes("key_name") == (1,)
        for kind, col in (("price", 2), ("area", 3), ("road_distance", 4), ("transaction_type", 5), ("license_number", 6), ("next_update_date", 7)):
            assert table.column_indexes(kind) == (col,), kind

    def test_csv_shift_jis_with_row_col_refs(self) -> None:
        raw = "SKU,商品名,単価,型番,割引上限(%)\nSKU-100,エッジコアX500,128000,EC-X500,30\n".encode("cp932")
        table = parse_master_table(raw, "商品マスター.csv")
        assert table.sheet_name == "CSV"
        assert table.rows[0].cell_refs[2] == "Row 2 / Col 3"
        assert table.column_indexes("model_number") == (3,) and table.column_indexes("discount_cap") == (4,)

    @pytest.mark.parametrize(
        ("raw", "filename", "message"),
        [
            (b"a,b\n1,2\n", "master.txt", ".xlsx または .csv"),
            ("金額,備考\n100,テスト\n".encode(), "master.csv", "識別キー列"),
            (b"PK\x03\x04broken", "master.xlsx", "破損"),
            (b"x" * (5 * 1024 * 1024 + 1), "master.csv", "上限"),
            ("物件名,価格\n".encode(), "master.csv", "データ行"),
        ],
    )
    def test_rejects_unsupported_or_unsafe_master_files(self, raw: bytes, filename: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            parse_master_table(raw, filename)

    def test_rejects_more_than_two_thousand_rows(self) -> None:
        rows = "\n".join(f"P-{i:05d},物件{i:05d},{1000 + i}" for i in range(MAX_MASTER_ROWS + 1))
        with pytest.raises(ValueError, match="2,000"):
            parse_master_table(f"物件ID,物件名,価格\n{rows}\n".encode(), "big.csv")


class TestReconcileDocumentWithMaster:
    def test_unique_match_detects_price_area_tsubo_walk_distance_attr_and_stale_with_cell_refs(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        result = reconcile_document_with_master(_SINGLE_DOC, table, today=_TODAY)
        summary = result.summary
        assert (summary.match_status, summary.matched_row_index, summary.matched_record_key) == ("matched", 1, "P-001 パークタワー品川")
        assert summary.matched_row_values["販売価格(万円)"] == "8500"
        lines = _SINGLE_DOC.splitlines()

        def _one(rule_id: str, excerpt: str):
            matches = [f for f in result.findings if f.rule_id == rule_id and f.original_excerpt == excerpt]
            assert len(matches) == 1, (rule_id, excerpt, [(f.rule_id, f.original_excerpt) for f in result.findings])
            finding = matches[0]
            assert lines[finding.line_number - 1][finding.match_start : finding.match_end] == excerpt
            assert (finding.detection_tier, finding.evidence_source, finding.evidence_state) == ("master_data", "master_data", "deterministic")
            return finding

        price = _one("MASTER-PRICE-MISMATCH", "8,400万円")
        assert (price.severity, price.suggested_replacement, price.requires_evidence) == ("high", "8,500万円", False)
        assert price.master_citation is not None
        assert (price.master_citation.cell_ref, price.master_citation.sheet_name) == ("C2", "物件台帳")
        assert (price.master_citation.record_key, price.master_citation.field_name) == ("P-001 パークタワー品川", "販売価格(万円)")
        assert (price.master_citation.expected_value, price.master_citation.observed_value) == ("8,500万円", "8,400万円")
        assert "物件台帳.xlsx / 物件台帳!C2" in price.evidence_citation

        assert _one("MASTER-AREA-MISMATCH", "66.0㎡").suggested_replacement == "70.12㎡"
        assert _one("MASTER-AREA-MISMATCH", "25.0坪").suggested_replacement == "21.21坪"
        walk = _one("MASTER-WALK-MISMATCH", "徒歩8分")
        assert walk.suggested_replacement == "徒歩5分" and walk.master_citation.cell_ref == "E2"
        assert _one("MASTER-WALK-MISMATCH", "640m").suggested_replacement == "400m"
        license_finding = _one("MASTER-ATTR-MISMATCH", "TBD")
        assert license_finding.suggested_replacement == "東京都知事(3)第99999号" and license_finding.severity == "high"
        assert _one("MASTER-ATTR-MISMATCH", "2026-12-01").suggested_replacement == "2027-01-31"
        stale = _one("MASTER-DATE-STALE", "2026-12-01")
        assert stale.severity == "high" and stale.suggested_replacement is None and stale.requires_evidence is True
        assert result.walk_checked_lines == {2} and result.area_checked_lines == {3}

    def test_master_tbd_transaction_and_synonym_and_master_stale_date(self) -> None:
        rows = [["P-001", "パークタワー品川", 8500, 70.12, 400, "媒介", "東京都知事(3)第99999号", date(2026, 11, 30)]]
        table = parse_master_table(_master_xlsx(rows), "台帳.xlsx")
        doc = "パークタワー品川\n取引態様: 仲介 / 免許番号: 東京都知事(3)第99999号\n価格: 8,500万円"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert [f.rule_id for f in result.findings] == ["MASTER-DATE-STALE"]
        stale = result.findings[0]
        assert stale.line_number is None and "2026-11-30" in stale.title and stale.master_citation.cell_ref == "H2"

    def test_ambiguous_match_never_guesses_and_lists_candidates_then_manual_selection(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = "パークタワー品川 と グランドメゾン大崎 の比較\n価格: 6,000万円"
        ambiguous = reconcile_document_with_master(doc, table, today=_TODAY)
        assert ambiguous.summary.match_status == "ambiguous"
        assert [c["row_index"] for c in ambiguous.summary.candidate_rows] == [1, 2]
        assert ambiguous.summary.candidate_rows[0]["key"] == "P-001 パークタワー品川"
        assert [f.rule_id for f in ambiguous.findings] == ["MASTER-KEY-AMBIGUOUS"]
        assert ambiguous.findings[0].severity == "medium" and ambiguous.findings[0].suggested_replacement is None
        assert ambiguous.findings[0].requires_evidence is True

        manual = reconcile_document_with_master(doc, table, selected_row_index=2, today=_TODAY)
        assert manual.summary.match_status == "manual" and manual.summary.matched_row_index == 2
        with pytest.raises(ValueError, match="範囲外"):
            reconcile_document_with_master(doc, table, selected_row_index=3, today=_TODAY)

    def test_not_found_emits_confirmation_without_replacement(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        result = reconcile_document_with_master("ザ・タワー横浜 価格: 9,000万円", table, today=_TODAY)
        assert result.summary.match_status == "not_found"
        assert len(result.summary.candidate_rows) == 2
        assert [(f.rule_id, f.suggested_replacement, f.requires_evidence) for f in result.findings] == [
            ("MASTER-KEY-NOT-FOUND", None, True)
        ]

    def test_longer_key_wins_and_short_numeric_ids_are_ignored(self) -> None:
        rows = [["101", "パークタワー", 7000, 60, 300], ["P-009", "パークタワー品川", 8500, 70.12, 400]]
        table = parse_master_table(_master_xlsx(rows, _HEADERS[:5]), "台帳.xlsx")
        result = reconcile_document_with_master("パークタワー品川 101号室\n価格: 8,500万円", table, today=_TODAY)
        assert (result.summary.match_status, result.summary.matched_row_index) == ("matched", 2)

    def test_multi_property_document_scopes_to_selected_section(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = (
            "# パークタワー品川\n価格: 8,400万円\nJR品川駅 徒歩7分\n"
            "# グランドメゾン大崎\n価格: 5,900万円\n大崎駅 徒歩12分"
        )
        first = reconcile_document_with_master(doc, table, selected_row_index=1, today=_TODAY)
        assert {(f.rule_id, f.line_number, f.suggested_replacement) for f in first.findings} == {
            ("MASTER-PRICE-MISMATCH", 2, "8,500万円"),
            ("MASTER-WALK-MISMATCH", 3, "徒歩5分"),
        }
        second = reconcile_document_with_master(doc, table, selected_row_index=2, today=_TODAY)
        assert {(f.rule_id, f.line_number, f.suggested_replacement) for f in second.findings} == {
            ("MASTER-PRICE-MISMATCH", 5, "6,200万円"),
            ("MASTER-WALK-MISMATCH", 6, "徒歩9分"),
        }

    def test_multi_property_without_headings_uses_key_blocks(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = "物件A: パークタワー品川\n価格: 8,400万円\n\n物件B: グランドメゾン大崎\n価格: 5,900万円"
        result = reconcile_document_with_master(doc, table, selected_row_index=1, today=_TODAY)
        assert [(f.rule_id, f.line_number) for f in result.findings] == [("MASTER-PRICE-MISMATCH", 2)]

    def test_other_property_absent_from_master_is_never_given_replacement(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = (
            "# パークタワー品川\n価格: 8,400万円\nJR品川駅 徒歩7分\n"
            "# 別物件 サンプルヒルズ目黒\n価格: 5,900万円\n目黒駅 徒歩12分"
        )
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert result.summary.match_status == "matched"
        replacements = {(f.rule_id, f.line_number): f.suggested_replacement for f in result.findings}
        assert replacements[("MASTER-PRICE-MISMATCH", 2)] == "8,500万円"
        assert replacements[("MASTER-WALK-MISMATCH", 3)] == "徒歩5分"
        foreign = [f for f in result.findings if f.line_number in {5, 6}]
        assert {f.rule_id for f in foreign} == {"MASTER-SCOPE-AMBIGUOUS"}
        assert all(f.suggested_replacement is None and f.requires_evidence for f in foreign)

    def test_mixed_values_inside_scope_require_evidence_without_auto_replacement(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = "パークタワー品川\n価格: 8,500万円\n※参考価格: 8,200万円"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert [(f.rule_id, f.severity, f.suggested_replacement, f.requires_evidence) for f in result.findings] == [
            ("MASTER-PRICE-MISMATCH", "medium", None, True)
        ]

    def test_csv_product_master_model_number_and_discount_cap(self) -> None:
        raw = "SKU,商品名,単価,型番,割引上限(%)\nSKU-100,エッジコアX500,128000,EC-X500,30\n".encode("cp932")
        table = parse_master_table(raw, "商品マスター.csv")
        result = reconcile_document_with_master("エッジコアX500 のご案内\n単価: 138,000円 / 型番: TBD\n今なら50%OFF", table, today=_TODAY)
        got = {(f.rule_id, f.original_excerpt, f.suggested_replacement, f.master_citation.cell_ref) for f in result.findings}
        assert got == {
            ("MASTER-PRICE-MISMATCH", "138,000円", "128,000円", "Row 2 / Col 3"),
            ("MASTER-ATTR-MISMATCH", "TBD", "EC-X500", "Row 2 / Col 4"),
            ("MASTER-ATTR-MISMATCH", "50%", "30%", "Row 2 / Col 5"),
        }

    def test_summary_stays_small_for_two_thousand_row_master(self) -> None:
        rows = [[f"P-{i:05d}", f"物件{i:05d}号棟", 5000 + i, 60.5, 400, "媒介", "東京都知事(3)第99999号", "2027-01-31"] for i in range(2000)]
        table = parse_master_table(_master_xlsx(rows), "台帳.xlsx")
        result = reconcile_document_with_master("物件00042号棟 価格: 5,042万円", table, today=_TODAY)
        assert result.summary.match_status == "matched" and result.summary.matched_row_index == 43
        assert len(result.summary.candidate_rows) == 25
        assert len(result.summary.model_dump_json().encode("utf-8")) < 50_000


def _xlsx_with_formats(headers: list[str], rows: list[list[object]], formats: dict[str, str] | None = None) -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "正本"
    worksheet.append(headers)
    for row in rows:
        worksheet.append(row)
    for cell_ref, number_format in (formats or {}).items():
        worksheet[cell_ref].number_format = number_format
    buf = io.BytesIO()
    workbook.save(buf)
    return buf.getvalue()


class TestReconcileHardening:
    """rubber-duck Phase 7B: 正本突合の誤同定・誤置換防止（B6 / B7 / B8 / N1 / N9 / N10）。"""

    def test_alphanumeric_key_needs_full_token_and_numeric_id_ignores_amounts(self) -> None:
        rows = [["A01", "物件エー", 5000], ["123456", "物件ビー", 6000]]
        table = parse_master_table(_master_xlsx(rows, _HEADERS[:3]), "台帳.xlsx")
        prefixed = reconcile_document_with_master("物件ID: A01-2 / A010 のご案内\n価格: 4,000万円", table, today=_TODAY)
        assert prefixed.summary.match_status == "not_found"
        amounts = reconcile_document_with_master("手付金 123456円 / 敷地 123456㎡\n価格: 4,000万円", table, today=_TODAY)
        assert amounts.summary.match_status == "not_found"
        labelled = reconcile_document_with_master("管理番号: 123456\n価格: 6,100万円", table, today=_TODAY)
        assert (labelled.summary.match_status, labelled.summary.matched_row_index) == ("matched", 2)
        exact = reconcile_document_with_master("物件ID A01 のご案内\n価格: 4,000万円", table, today=_TODAY)
        assert (exact.summary.match_status, exact.summary.matched_row_index) == ("matched", 1)

    def test_field_only_outside_target_section_is_never_auto_replaced(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        headed = "# パークタワー品川\n南向きの角住戸です。\n# サンプルヒルズ目黒\n価格: 5,900万円\n目黒駅 徒歩12分"
        result = reconcile_document_with_master(headed, table, today=_TODAY)
        assert result.summary.match_status == "matched"
        assert {(f.rule_id, f.line_number) for f in result.findings} == {
            ("MASTER-SCOPE-AMBIGUOUS", 4),
            ("MASTER-SCOPE-AMBIGUOUS", 5),
        }
        assert all(f.suggested_replacement is None and f.requires_evidence for f in result.findings)

        blocks = "物件A: パークタワー品川\n南向きの角住戸です。\n\n物件B: サンプルヒルズ目黒\n価格: 5,900万円"
        block_result = reconcile_document_with_master(blocks, table, today=_TODAY)
        assert [(f.rule_id, f.line_number, f.suggested_replacement) for f in block_result.findings] == [
            ("MASTER-SCOPE-AMBIGUOUS", 5, None)
        ]

        # 単一物件の原稿の話題別見出し（物件概要・価格）は同じ物件の記載として自動置換案を出す
        topical = "# 物件概要\n物件名: パークタワー品川\n# 価格\n価格: 8,400万円"
        topical_result = reconcile_document_with_master(topical, table, today=_TODAY)
        assert [(f.rule_id, f.line_number, f.suggested_replacement) for f in topical_result.findings] == [
            ("MASTER-PRICE-MISMATCH", 4, "8,500万円")
        ]

    def test_manual_selection_absent_from_document_never_replaces_other_records_values(self) -> None:
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = "パークタワー品川 販売図面\n価格: 8,500万円\n専有面積: 70.12㎡"
        result = reconcile_document_with_master(doc, table, selected_row_index=2, today=_TODAY)
        assert result.summary.match_status == "manual" and result.summary.matched_row_index == 2
        assert result.findings and {f.rule_id for f in result.findings} == {"MASTER-SCOPE-AMBIGUOUS"}
        assert all(f.suggested_replacement is None and f.requires_evidence for f in result.findings)

    def test_unparenthesized_units_percent_number_format_and_price_families(self) -> None:
        raw = _xlsx_with_formats(
            ["SKU", "商品名", "価格万円", "定価(万円)", "割引上限"],
            [["SKU-1", "エッジコアX500", 12.8, 15, 0.2]],
            {"E2": "0%"},
        )
        table = parse_master_table(raw, "商品.xlsx")
        assert table.rows[0].values[4] == "20%"
        doc = "エッジコアX500 のご案内\n価格: 128,000円\n定価: 150,000円\n今なら25%OFF"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert result.price_evaluated is True
        assert [(f.rule_id, f.original_excerpt, f.suggested_replacement) for f in result.findings] == [
            ("MASTER-ATTR-MISMATCH", "25%", "20%")
        ]

        rent = _master_xlsx([["P-001", "パークタワー品川", 12]], ["物件ID", "物件名", "賃料万円"])
        rent_table = parse_master_table(rent, "賃料.xlsx")
        rent_doc = "パークタワー品川\n賃料: 15万円 / 管理費: 12万円\n通常価格: 9万円"
        rent_result = reconcile_document_with_master(rent_doc, rent_table, today=_TODAY)
        assert [(f.original_excerpt, f.suggested_replacement) for f in rent_result.findings] == [("15万円", "12万円")]

    def test_station_aware_walk_check_evaluates_every_statement(self) -> None:
        rows = [["P-001", "パークタワー品川", "JR品川駅", 5]]
        table = parse_master_table(_master_xlsx(rows, ["物件ID", "物件名", "最寄駅", "徒歩分数"]), "台帳.xlsx")
        doc = "パークタワー品川\n交通: JR品川駅 徒歩5分、新宿駅 徒歩3分\nアクセス: 品川駅 徒歩7分"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        walks = [(f.line_number, f.original_excerpt, f.suggested_replacement, f.severity) for f in result.findings]
        assert walks == [(3, "徒歩7分", "徒歩5分", "high")]

    def test_calculator_dedupe_is_span_precise_and_never_hides_straight_line_basis(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        doc = (
            "# パークタワー品川 販売図面\n"
            "交通: JR品川駅 徒歩5分（道路距離400m）、大崎駅 徒歩3分（道路距離640m）\n"
            "品川駅 徒歩5分（直線距離400m）"
        )
        evaluation = evaluate_case_document_sync(pack, doc, master_table=table, today=_TODAY)
        found = {(f.rule_id, f.line_number, f.original_excerpt) for f in evaluation.result.findings}
        assert ("RE-CALC-WALK", 2, "徒歩3分") in found
        assert ("RE-CALC-WALK-BASIS", 3, "徒歩5分") in found
        assert not [f for f in evaluation.result.findings if f.rule_id == "RE-CALC-WALK" and f.original_excerpt == "徒歩5分"]

    def test_byod_price_is_kept_when_master_has_no_price_column(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        regs = "最新基準価格（改定後）: 16,000円"
        no_price = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 70.12]], ["物件ID", "物件名", "専有面積(㎡)"]), "台帳.xlsx")
        kept = evaluate_case_document_sync(pack, _CALC_DOC, regs, master_table=no_price, today=_TODAY)
        assert "BYOD-PRICE" in {f.rule_id for f in kept.result.findings}
        ambiguous_doc = _CALC_DOC + "\nグランドメゾン大崎 との比較"
        ambiguous = evaluate_case_document_sync(pack, ambiguous_doc, regs, master_table=parse_master_table(_master_xlsx(), "台帳.xlsx"), today=_TODAY)
        assert "BYOD-PRICE" in {f.rule_id for f in ambiguous.result.findings}

    def test_japanese_era_dates_are_parsed_for_staleness_and_replacement(self) -> None:
        rows = [["P-001", "パークタワー品川", 8500, 70.12, 400, "媒介", "東京都知事(3)第99999号", "令和9年1月31日"]]
        table = parse_master_table(_master_xlsx(rows), "台帳.xlsx")
        doc = "パークタワー品川\n次回更新予定日: 令和8年12月1日"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        by_rule = {f.rule_id: f for f in result.findings}
        assert by_rule["MASTER-ATTR-MISMATCH"].suggested_replacement == "令和9年1月31日"
        stale = by_rule["MASTER-DATE-STALE"]
        assert stale.original_excerpt == "令和8年12月1日" and "2026-12-01" not in stale.title

    def test_wide_japanese_master_summary_fits_cosmos_wire_budget(self) -> None:
        from src.workbench_master_reconcile import MAX_MASTER_SUMMARY_WIRE_BYTES
        from src.workbench_store import cosmos_wire_size

        headers = ["物件ID", "物件名"] + [f"日本語の長い列名その{i:03d}" + "あ" * 100 for i in range(98)]
        rows = [[f"P-{r:03d}", f"日本語物件名{r:03d}" + "い" * 80] + ["う" * 200 for _ in range(98)] for r in range(30)]
        table = parse_master_table(_master_xlsx(rows, headers), "wide.xlsx")
        for doc, selected in (("日本語物件名007" + "い" * 80 + " 価格: 1万円", None), ("比較資料", None), ("比較資料", 3)):
            result = reconcile_document_with_master(doc, table, selected_row_index=selected, today=_TODAY)
            assert cosmos_wire_size(result.summary.model_dump()) <= MAX_MASTER_SUMMARY_WIRE_BYTES


class TestReconcileRound2Hardening:
    """rubber-duck Round 2: 識別子の境界・正本にない別識別子・列名の単位/税区分・駅名の完全一致・BYOD-PRICE の範囲限定。"""

    def test_identifier_boundaries_reject_branch_and_version_suffixes(self) -> None:
        rows = [["A01", "物件エー", 5000], ["123456", "物件ビー", 6000]]
        table = parse_master_table(_master_xlsx(rows, _HEADERS[:3]), "台帳.xlsx")
        for doc in (
            "管理番号: 123456-2\n価格: 6,100万円",
            "管理番号: 123456.2\n価格: 6,100万円",
            "物件ID: A01.2\n価格: 4,000万円",
            "物件ID: A01-2\n価格: 4,000万円",
            "物件ID: X.A01\n価格: 4,000万円",
        ):
            assert reconcile_document_with_master(doc, table, today=_TODAY).summary.match_status == "not_found", doc
        # 文末の句点（後ろに識別子の文字が続かない「.」）は識別子の一部とみなさない
        sentence = reconcile_document_with_master("Property ID A01.\n価格: 4,000万円", table, today=_TODAY)
        assert (sentence.summary.match_status, sentence.summary.matched_row_index) == ("matched", 1)

    @pytest.mark.parametrize(
        ("doc", "own_line", "foreign_line"),
        [
            ("# 販売中の住戸\n物件ID: A01\n価格: 8,400万円\n# 新着の住戸\n物件ID: B02\n価格: 5,900万円", 3, 6),
            ("物件ID: A01\n価格: 8,400万円\n物件ID: B02\n価格: 5,900万円", 2, 4),
            ("パークタワー品川 物件ID: A01\n# 概要\n価格: 8,400万円\n# 別の住戸\n物件ID: B02\n価格: 5,900万円", 3, 6),
        ],
    )
    def test_unlisted_identifier_section_never_receives_selected_records_replacement(
        self, doc: str, own_line: int, foreign_line: int
    ) -> None:
        table = parse_master_table(_master_xlsx([["A01", "パークタワー品川", 8500]], _HEADERS[:3]), "台帳.xlsx")
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert result.summary.match_status == "matched"
        assert [(f.rule_id, f.line_number, f.suggested_replacement, f.requires_evidence) for f in result.findings] == [
            ("MASTER-PRICE-MISMATCH", own_line, "8,500万円", False),
            ("MASTER-SCOPE-AMBIGUOUS", foreign_line, None, True),
        ]

    def test_manual_selection_on_document_declaring_other_identifier_is_confirmation_only(self) -> None:
        rows = [["A01", "パークタワー品川", 8500, 70.12], ["C03", "グランドメゾン大崎", 6200, 55.0]]
        table = parse_master_table(_master_xlsx(rows, _HEADERS[:4]), "台帳.xlsx")
        doc = "物件ID: B02 のご案内\n価格: 5,900万円\n専有面積: 50.0㎡"
        result = reconcile_document_with_master(doc, table, selected_row_index=1, today=_TODAY)
        assert result.summary.match_status == "manual" and result.summary.matched_row_index == 1
        assert {f.rule_id for f in result.findings} == {"MASTER-PRICE-MISMATCH", "MASTER-AREA-MISMATCH", "MASTER-SCOPE-AMBIGUOUS"}
        assert all(f.suggested_replacement is None and f.requires_evidence for f in result.findings)
        assert all("識別子の不一致" in f.issue and "B02" in f.issue for f in result.findings)
        assert result.price_checked_spans == {} and result.area_checked_spans == {}

    def test_unit_suffixed_area_headers_keep_unit_metadata(self) -> None:
        sqm = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 70.12, 400]], ["物件ID", "物件名", "専有面積㎡", "道路距離m"]), "台帳.xlsx")
        assert sqm.column_indexes("area") == (2,) and sqm.column_indexes("road_distance") == (3,)
        result = reconcile_document_with_master("パークタワー品川\n専有面積: 66.0㎡\n徒歩5分（道路距離640m）", sqm, today=_TODAY)
        assert [(f.rule_id, f.original_excerpt, f.suggested_replacement) for f in result.findings] == [
            ("MASTER-AREA-MISMATCH", "66.0㎡", "70.12㎡"),
            ("MASTER-WALK-MISMATCH", "640m", "400m"),
        ]

        tsubo = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 21.21]], ["物件ID", "物件名", "専有面積坪"]), "台帳.xlsx")
        assert tsubo.column_indexes("area") == (2,)
        # 正本 21.21坪（≒70.12㎡）: 坪数の表示精度（±0.005坪）の範囲の㎡表記は一致とする
        assert reconcile_document_with_master("パークタワー品川\n専有面積: 70.11㎡", tsubo, today=_TODAY).findings == []
        mismatch = reconcile_document_with_master("パークタワー品川\n専有面積: 66.0㎡", tsubo, today=_TODAY)
        assert [(f.rule_id, f.original_excerpt, f.suggested_replacement) for f in mismatch.findings] == [
            ("MASTER-AREA-MISMATCH", "66.0㎡", "70.12㎡")
        ]

    def test_tax_inclusive_and_exclusive_price_columns_are_distinct_roles(self) -> None:
        paren = parse_master_table(
            _master_xlsx([["SKU-100", "エッジコアX500", 13200, 12000]], ["SKU", "商品名", "価格(税込)", "価格(税抜)"]), "商品.xlsx"
        )
        doc = "エッジコアX500 のご案内\n価格（税込）: 14,300円\n価格（税抜）: 13,000円\n価格: 12,500円"
        result = reconcile_document_with_master(doc, paren, today=_TODAY)
        got = {(f.line_number, f.original_excerpt, f.suggested_replacement) for f in result.findings}
        # 税込列は税込の記載、税抜列は税抜の記載とだけ突合し、区分のない「価格」は確認専用にする
        assert got == {
            (2, "14,300円", "13,200円"),
            (3, "13,000円", "12,000円"),
            (4, "12,500円", None),
        }

        prefixed = parse_master_table(
            _master_xlsx([["SKU-100", "エッジコアX500", 13200, 12000]], ["SKU", "商品名", "税込価格", "税別価格"]), "商品.xlsx"
        )
        prefixed_doc = "エッジコアX500 のご案内\n税込価格: 14,300円\n税抜価格: 13,000円"
        prefixed_result = reconcile_document_with_master(prefixed_doc, prefixed, today=_TODAY)
        assert [(f.original_excerpt, f.suggested_replacement) for f in prefixed_result.findings] == [
            ("14,300円", "13,200円"),
            ("13,000円", "12,000円"),
        ]

        # 税区分のない価格列は、税抜・税別と明記した記載（金額の後置表記を含む）を税込相当の値として突合しない
        untaxed = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 5500]], ["物件ID", "物件名", "販売価格(円)"]), "台帳.xlsx")
        untaxed_doc = "パークタワー品川\n販売価格: 5,000円（税抜）\n販売価格: 5,400円"
        untaxed_result = reconcile_document_with_master(untaxed_doc, untaxed, today=_TODAY)
        assert [(f.original_excerpt, f.suggested_replacement) for f in untaxed_result.findings] == [("5,400円", "5,500円")]

    def test_station_ownership_is_exact_for_walk_and_road_distance(self) -> None:
        walk_table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", "新宿駅", 5]], ["物件ID", "物件名", "最寄駅", "徒歩分数"]), "台帳.xlsx"
        )
        doc = "パークタワー品川\n交通: 西新宿駅 徒歩3分、新宿駅 徒歩7分"
        result = reconcile_document_with_master(doc, walk_table, today=_TODAY)
        assert [(f.line_number, f.original_excerpt, f.suggested_replacement) for f in result.findings] == [(2, "徒歩7分", "徒歩5分")]
        west_table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", "西新宿駅", 5]], ["物件ID", "物件名", "最寄駅", "徒歩分数"]), "台帳.xlsx"
        )
        west = reconcile_document_with_master("パークタワー品川\n交通: 新宿駅 徒歩7分", west_table, today=_TODAY)
        assert west.findings == []

        distance_table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", "JR品川駅", 400]], ["物件ID", "物件名", "最寄駅", "道路距離(m)"]), "台帳.xlsx"
        )
        distance_doc = "パークタワー品川\n交通: JR品川駅 徒歩5分（道路距離400m）、大崎駅 徒歩8分（道路距離640m）"
        distance = reconcile_document_with_master(distance_doc, distance_table, today=_TODAY)
        assert distance.findings == []
        assert distance.walk_checked_spans == {2: [(distance_doc.splitlines()[1].index("徒歩5分"), distance_doc.splitlines()[1].index("徒歩5分") + 4)]}

    def test_byod_price_is_suppressed_only_for_amounts_checked_by_master(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        table = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 16000]], ["物件ID", "物件名", "販売価格(円)"]), "台帳.xlsx")
        regs = "最新基準価格（改定後）: 16,000円"
        doc = "パークタワー品川\n販売価格: 14,000円\n特別オファー 14,000円"
        evaluation = evaluate_case_document_sync(pack, doc, regs, master_table=table, today=_TODAY)
        findings = evaluation.result.findings
        assert [(f.line_number, f.original_excerpt, f.suggested_replacement) for f in findings if f.rule_id == "MASTER-PRICE-MISMATCH"] == [
            (2, "14,000円", "16,000円")
        ]
        assert [(f.line_number, f.original_excerpt) for f in findings if f.rule_id == "BYOD-PRICE"] == [(3, "14,000円")]


class TestReconcileRound3Hardening:
    """rubber-duck Round 3: 別識別子の所有の持続・記載ごとの税区分・駅名の事業者名と行をまたぐ駅・BYOD-PRICE の省略条件。"""

    @pytest.mark.parametrize(
        ("doc", "expected"),
        [
            # 別の識別子の所有は下位見出し（# 概要）を越えて続く
            (
                "物件ID: A01\n価格: 8,400万円\n物件ID: B02\n# 概要\n価格: 5,900万円",
                [("MASTER-PRICE-MISMATCH", 2, "8,500万円"), ("MASTER-SCOPE-AMBIGUOUS", 5, None)],
            ),
            # 固定の行数（15 行）を越えても続く
            (
                "物件ID: A01\n価格: 8,400万円\n物件ID: B02\n" + "物件の説明です。\n" * 20 + "価格: 5,900万円",
                [("MASTER-PRICE-MISMATCH", 2, "8,500万円"), ("MASTER-SCOPE-AMBIGUOUS", 24, None)],
            ),
            # 対象の識別子を改めて明記した行以降は対象レコードの範囲に戻る
            (
                "物件ID: B02\n価格: 5,900万円\n# 概要\n物件ID: A01\n価格: 8,400万円",
                [("MASTER-PRICE-MISMATCH", 5, "8,500万円"), ("MASTER-SCOPE-AMBIGUOUS", 2, None)],
            ),
            # 対象と別の識別子を本文を挟まずに併記した原稿は、順序にかかわらず帰属が曖昧
            ("物件ID: A01\n物件ID: B02\n# 概要\n価格: 5,900万円", [("MASTER-SCOPE-AMBIGUOUS", 4, None)]),
            ("物件ID: B02\n物件ID: A01\n# 概要\n価格: 5,900万円", [("MASTER-SCOPE-AMBIGUOUS", 4, None)]),
            ("# 物件ID: A01\n# 物件ID: B02\n価格: 5,900万円", [("MASTER-SCOPE-AMBIGUOUS", 3, None)]),
        ],
    )
    def test_foreign_identifier_ownership_persists_until_target_is_redeclared(self, doc: str, expected: list) -> None:
        table = parse_master_table(_master_xlsx([["A01", "パークタワー品川", 8500]], _HEADERS[:3]), "台帳.xlsx")
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert result.summary.match_status == "matched"
        assert [(f.rule_id, f.line_number, f.suggested_replacement) for f in result.findings] == expected
        assert all(f.requires_evidence for f in result.findings if f.suggested_replacement is None)

    def test_manual_selection_on_document_declaring_standalone_id_is_confirmation_only(self) -> None:
        rows = [["A01", "パークタワー品川", 8500, 70.12], ["C03", "グランドメゾン大崎", 6200, 55.0]]
        table = parse_master_table(_master_xlsx(rows, _HEADERS[:4]), "台帳.xlsx")
        result = reconcile_document_with_master("ID: B02 のご案内\n価格: 5,900万円\n専有面積: 50.0㎡", table, selected_row_index=1, today=_TODAY)
        assert {f.rule_id for f in result.findings} == {"MASTER-PRICE-MISMATCH", "MASTER-AREA-MISMATCH", "MASTER-SCOPE-AMBIGUOUS"}
        assert all(f.suggested_replacement is None and f.requires_evidence for f in result.findings)
        assert all("B02" in f.issue for f in result.findings)
        # 英字の語・利用者の識別子に続く「ID:」は物件の識別子として扱わない
        member = reconcile_document_with_master("LINE ID: B02 / 会員ID: C04\n価格: 5,900万円", table, selected_row_index=1, today=_TODAY)
        assert [(f.rule_id, f.suggested_replacement) for f in member.findings] == [("MASTER-PRICE-MISMATCH", "8,500万円")]

    def test_price_tax_class_is_read_from_each_statement_and_ambiguous_tax_is_confirmation_only(self) -> None:
        table = parse_master_table(
            _master_xlsx([["SKU-100", "エッジコアX500", 13200, 12000]], ["SKU", "商品名", "税込価格", "税別価格"]), "商品.xlsx"
        )

        def _run(line: str):
            return reconcile_document_with_master(f"エッジコアX500 のご案内\n{line}", table, today=_TODAY)

        # 汎用ラベルでも記載の税区分（税別）で税別列と突合し、税込価格の値と一致扱いにしない
        excl = _run("価格: 13,200円（税別）")
        assert [(f.original_excerpt, f.suggested_replacement, f.requires_evidence) for f in excl.findings] == [("13,200円", "12,000円", False)]
        assert excl.findings[0].master_citation.field_name == "税別価格"
        clause = _run("販売価格: 13,000円（税別・送料込）")
        assert [(f.original_excerpt, f.suggested_replacement) for f in clause.findings] == [("13,000円", "12,000円")]
        # 税区分の明記がない記載は、税込列・税別列の両方がある正本では税込価格へ一括置換しない
        for line in ("価格: 12,000円", "販売価格: 12,500円"):
            unspecified = _run(line)
            assert unspecified.findings and all(f.suggested_replacement is None and f.requires_evidence for f in unspecified.findings)
            assert "13,200円" in unspecified.findings[0].issue and "12,000円" in unspecified.findings[0].issue
            assert unspecified.price_checked_spans == {}
        # 「13,200円（税抜12,000円）」の「税抜」は後ろの金額のもので、税込価格の値と一致する記載は指摘しない
        assert _run("価格: 13,200円（税抜12,000円）").findings == []

    def test_station_prefix_is_kept_and_station_context_carries_to_following_line(self) -> None:
        table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", "新宿駅", 400]], ["物件ID", "物件名", "最寄駅", "道路距離(m)"]), "台帳.xlsx"
        )
        for other in (
            "最寄駅: 西新宿駅\n徒歩3分（道路距離240m）",
            "交通: 西武新宿駅\n徒歩3分（道路距離240m）",
            "西武新宿駅 徒歩3分（道路距離240m）",
            "京王新宿駅 徒歩3分（道路距離240m）",
        ):
            result = reconcile_document_with_master(f"パークタワー品川\n{other}", table, today=_TODAY)
            assert result.findings == [], other
        # 路線名・事業者名が空白・記号で区切られている場合は駅名（新宿）として突合する
        for same in ("JR山手線 新宿駅 徒歩7分（道路距離560m）", "最寄駅: 新宿駅\n徒歩7分（道路距離560m）"):
            result = reconcile_document_with_master(f"パークタワー品川\n{same}", table, today=_TODAY)
            assert [(f.original_excerpt, f.suggested_replacement) for f in result.findings] == [("徒歩7分", "徒歩5分"), ("560m", "400m")]
        kosugi = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", "東急東横線「武蔵小杉」駅", 5]], ["物件ID", "物件名", "最寄駅", "徒歩分数"]),
            "台帳.xlsx",
        )
        quoted = reconcile_document_with_master("パークタワー品川\n武蔵小杉駅 徒歩7分", kosugi, today=_TODAY)
        assert [(f.original_excerpt, f.suggested_replacement) for f in quoted.findings] == [("徒歩7分", "徒歩5分")]

    def test_byod_price_is_kept_for_generic_price_without_compatible_master_column(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", 17000, 15500]], ["物件ID", "物件名", "管理費", "共益費"]), "台帳.xlsx"
        )
        doc = "パークタワー品川\n価格: 17,000円\n管理費: 16,000円"
        reconciled = reconcile_document_with_master(doc, table, today=_TODAY)
        assert [(f.line_number, f.original_excerpt, f.suggested_replacement) for f in reconciled.findings] == [
            (3, "16,000円", "17,000円")
        ]
        assert set(reconciled.price_checked_spans) == {3}
        evaluation = evaluate_case_document_sync(pack, doc, "最新基準価格（改定後）: 18,000円", master_table=table, today=_TODAY)
        assert [(f.line_number, f.original_excerpt) for f in evaluation.result.findings if f.rule_id == "BYOD-PRICE"] == [(2, "17,000円")]

    def test_incidental_target_id_mention_does_not_reset_foreign_ownership(self) -> None:
        """Round 4 R2-B5: 比較対象などの非宣言キー出現で別物件所有権を解除しない。"""
        table = parse_master_table(_master_xlsx([["A01", "物件A", 8500]], ["物件ID", "物件名", "販売価格(万円)"]), "台帳.xlsx")
        doc = "ID: B02\n南向きの角住戸です。\n比較対象: A01\n価格: 5,900万円"
        result = reconcile_document_with_master(doc, table, selected_row_index=1, today=_TODAY)
        assert not [f for f in result.findings if f.suggested_replacement is not None and not f.requires_evidence]
        assert all(f.requires_evidence for f in result.findings)

    def test_previous_amount_tax_qualifier_does_not_leak_into_unspecified_price(self) -> None:
        """Round 4 R2-B6: 同一行の前の金額の（税込）が次の税区分未記載価格へ漏れない。"""
        table = parse_master_table(
            _master_xlsx([["P-001", "サンプル商品", 13200, 12000]], ["商品コード", "商品名", "税込価格(円)", "税別価格(円)"]),
            "価格表.xlsx",
        )
        doc = "商品コード: P-001\n定価: 15,400円（税込） 価格: 12,000円"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert not [f for f in result.findings if f.suggested_replacement is not None and not f.requires_evidence]
        assert any(f.original_excerpt == "12,000円" and f.suggested_replacement is None and f.requires_evidence for f in result.findings)

    def test_station_declared_in_heading_blocks_wrong_station_walk_replacement(self) -> None:
        """Round 4 R2-B7: 見出し行で別駅（## 最寄駅: 西新宿駅）を宣言した直後の徒歩・距離を新宿駅で上書きしない。"""
        table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー新宿", "新宿駅", 400]], ["物件ID", "物件名", "最寄駅", "道路距離(m)"]),
            "台帳.xlsx",
        )
        doc = "物件ID: P-001\n## 最寄駅: 西新宿駅\n徒歩3分（道路距離240m）"
        result = reconcile_document_with_master(doc, table, today=_TODAY)
        assert not [f for f in result.findings if f.suggested_replacement is not None]

    def test_mgmt_fee_master_does_not_replace_repair_reserve_or_suppress_byod_price(self) -> None:
        """Round 4 R2-B8: 管理費列のみの正本は修繕積立金を置換せず、BYOD-PRICE も抑止しない。"""
        pack = get_domain_pack("real_estate")
        assert pack is not None
        table = parse_master_table(
            _master_xlsx([["P-001", "パークタワー品川", 18000]], ["物件ID", "物件名", "管理費"]),
            "台帳.xlsx",
        )
        doc = "パークタワー品川\n修繕積立金: 17,000円"
        reconciled = reconcile_document_with_master(doc, table, today=_TODAY)
        assert reconciled.findings == []
        assert reconciled.price_checked_spans == {}
        evaluation = evaluate_case_document_sync(pack, doc, "最新基準価格（改定後）: 18,000円", master_table=table, today=_TODAY)
        assert [(f.line_number, f.original_excerpt) for f in evaluation.result.findings if f.rule_id == "BYOD-PRICE"] == [(2, "17,000円")]


_CALC_DOC = (
    "# パークタワー品川 販売図面\n"
    "交通: JR品川駅 徒歩5分（道路距離640m）\n"
    "専有面積: 66.0㎡（約25.0坪）\n"
    "価格: 8,400万円（税込） / 管理費 15,000円"
)


class TestMasterIntegrationWithLayer1:
    def test_master_supersedes_recalc_walk_and_area_on_checked_lines_and_keeps_byod_price_for_unchecked_amounts(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        regs = "最新基準価格（改定後）: 16,000円"
        plain = evaluate_case_document_sync(pack, _CALC_DOC, regs)
        plain_rules = {f.rule_id for f in plain.result.findings}
        assert {"RE-CALC-WALK", "RE-CALC-AREA", "BYOD-PRICE"} <= plain_rules

        table = parse_master_table(_master_xlsx(), "物件台帳.xlsx")
        with_master = evaluate_case_document_sync(pack, _CALC_DOC, regs, master_table=table, today=_TODAY)
        rules = [f.rule_id for f in with_master.result.findings]
        assert "RE-CALC-WALK" not in rules and "RE-CALC-AREA" not in rules
        # 正本の価格列（販売価格）が突合していない管理費の金額には、自由記述規程の BYOD-PRICE を残す
        assert [f.original_excerpt for f in with_master.result.findings if f.rule_id == "BYOD-PRICE"] == ["15,000円"]
        assert {"MASTER-PRICE-MISMATCH", "MASTER-WALK-MISMATCH", "MASTER-AREA-MISMATCH"} <= set(rules)
        walk = [f for f in with_master.result.findings if f.rule_id == "MASTER-WALK-MISMATCH"]
        assert [(f.original_excerpt, f.suggested_replacement) for f in walk] == [("640m", "400m")]
        assert [f.finding_id for f in with_master.result.findings] == [f"REV-{i:03d}" for i in range(1, len(rules) + 1)]
        assert with_master.master_record is not None and with_master.master_record.source == "master_data"
        assert "P-001 パークタワー品川" in with_master.master_record.title

    def test_recalc_remains_when_master_lacks_distance_and_area(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        table = parse_master_table(_master_xlsx([["P-001", "パークタワー品川", 8500]], _HEADERS[:3]), "台帳.xlsx")
        evaluation = evaluate_case_document_sync(pack, _CALC_DOC, master_table=table, today=_TODAY)
        rules = {f.rule_id for f in evaluation.result.findings}
        assert {"RE-CALC-WALK", "RE-CALC-AREA", "MASTER-PRICE-MISMATCH"} <= rules


class TestMasterApi:
    def _upload(self, client: TestClient, *, master: bytes | None = None, **form: str):
        files = {"file": ("図面.txt", _SINGLE_DOC.encode(), "text/plain")}
        if master is not None:
            files["master_file"] = ("物件台帳.xlsx", master, _XLSX_MIME)
        return client.post("/api/workbench/cases/upload", data={"domain_id": "real_estate", **form}, files=files)

    def test_upload_with_master_reviews_with_cell_citations_and_stores_master_in_slot(self, tmp_path) -> None:
        client = TestClient(app)
        master_bytes = _master_xlsx()
        resp = self._upload(client, master=master_bytes)
        assert resp.status_code == 201, resp.text
        case = resp.json()["case"]
        dataset = case["master_dataset"]
        assert (dataset["filename"], dataset["sheet_name"], dataset["row_count"], dataset["match_status"]) == (
            "物件台帳.xlsx", "物件台帳", 2, "matched"
        )
        assert dataset["matched_row_index"] == 1 and dataset["candidate_rows"][0]["key"] == "P-001 パークタワー品川"
        assert "master_binary_sha256" not in case
        master_findings = [f for f in case["findings"] if f["detection_tier"] == "master_data"]
        assert master_findings and all(f["master_citation"]["filename"] == "物件台帳.xlsx" for f in master_findings)
        assert any(s["source"] == "master_data" for s in case["evidence_sources"])
        assert not [f for f in case["findings"] if f["rule_id"] in {"RE-CALC-WALK", "RE-CALC-AREA"}]
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            slots = conn.execute("SELECT slot, ext FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)).fetchall()
        assert len(slots) == 1 and slots[0][1] == ".xlsx"
        assert re.fullmatch(rf"master:{hashlib.sha256(master_bytes).hexdigest()[:16]}:[0-9a-f]{{12}}", slots[0][0])

    def test_invalid_master_rejects_upload_without_creating_case(self) -> None:
        client = TestClient(app)
        resp = self._upload(client, master=b"not-a-zip")
        assert resp.status_code == 400 and "マスターファイルの読込に失敗" in resp.json()["error"]
        assert client.get("/api/workbench/cases").json()["cases"] == []
        bad_row = self._upload(client, master=_master_xlsx(), selected_master_row_index="9")
        assert bad_row.status_code == 400 and "範囲外" in bad_row.json()["error"]

    def test_attach_replace_master_and_manual_row_selection_via_review(self) -> None:
        client = TestClient(app)
        case = client.post(
            "/api/workbench/cases",
            json={"domain_id": "real_estate", "title": "比較", "document": "パークタワー品川 と グランドメゾン大崎\n価格: 6,000万円"},
        ).json()["case"]
        assert case["master_dataset"] is None
        no_master = client.post(f"/api/workbench/cases/{case['case_id']}/review", json={"selected_master_row_index": 1})
        assert no_master.status_code == 400

        attached = client.post(
            f"/api/workbench/cases/{case['case_id']}/master-data",
            files={"master_file": ("物件台帳.xlsx", _master_xlsx(), _XLSX_MIME)},
            data={"expected_revision": str(case["revision"])},
        )
        assert attached.status_code == 200, attached.text
        attached_case = attached.json()["case"]
        assert attached_case["master_dataset"]["match_status"] == "ambiguous"
        assert [f["rule_id"] for f in attached_case["findings"] if f["detection_tier"] == "master_data"] == ["MASTER-KEY-AMBIGUOUS"]

        picked = client.post(
            f"/api/workbench/cases/{case['case_id']}/review",
            json={"expected_revision": attached_case["revision"], "selected_master_row_index": 2},
        ).json()["case"]
        assert picked["selected_master_row_index"] == 2 and picked["master_dataset"]["match_status"] == "manual"
        price = next(f for f in picked["findings"] if f["rule_id"] == "MASTER-PRICE-MISMATCH")
        assert price["suggested_replacement"] == "6,200万円" and price["master_citation"]["cell_ref"] == "C3"

        persisted = client.post(f"/api/workbench/cases/{case['case_id']}/review", json={"expected_revision": picked["revision"]}).json()["case"]
        assert persisted["master_dataset"]["match_status"] == "manual"
        cleared = client.post(
            f"/api/workbench/cases/{case['case_id']}/review",
            json={"expected_revision": persisted["revision"], "selected_master_row_index": 0},
        ).json()["case"]
        assert cleared["selected_master_row_index"] is None and cleared["master_dataset"]["match_status"] == "ambiguous"

        csv_master = "物件ID,物件名,販売価格(万円)\nP-002,グランドメゾン大崎,6000\n".encode()
        replaced = client.post(
            f"/api/workbench/cases/{case['case_id']}/master-data",
            files={"file": ("新台帳.csv", csv_master, "text/csv")},
        ).json()["case"]
        assert replaced["master_dataset"]["filename"] == "新台帳.csv" and replaced["master_dataset"]["match_status"] == "matched"
        assert not [f for f in replaced["findings"] if f["detection_tier"] == "master_data"]

    def test_master_binary_failure_or_cas_conflict_leaves_case_and_active_master_untouched(self, tmp_path, monkeypatch) -> None:
        import src.workbench as wb

        client = TestClient(app)
        original_master = _master_xlsx()
        case = self._upload(client, master=original_master).json()["case"]
        replacement = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,9000\n".encode()

        def _store_down(*_args, **_kwargs):
            raise workbench_store.StorageUnavailableError("binary store down")

        real_store = wb.save_case_slot_binary_sync
        monkeypatch.setattr(wb, "save_case_slot_binary_sync", _store_down)
        failed = client.post(
            f"/api/workbench/cases/{case['case_id']}/master-data",
            files={"master_file": ("新台帳.csv", replacement, "text/csv")},
            data={"expected_revision": str(case["revision"])},
        )
        assert failed.status_code == 503
        monkeypatch.setattr(wb, "save_case_slot_binary_sync", real_store)
        unchanged = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert (unchanged["revision"], unchanged["master_dataset"], unchanged["findings"]) == (
            case["revision"], case["master_dataset"], case["findings"]
        )

        def _conflict(*_args, **_kwargs):
            raise wb.RevisionConflictError("concurrent update")

        real_save = wb._save_case_atomic
        monkeypatch.setattr(wb, "_save_case_atomic", _conflict)
        lost = client.post(
            f"/api/workbench/cases/{case['case_id']}/master-data",
            files={"master_file": ("新台帳.csv", replacement, "text/csv")},
            data={"expected_revision": str(case["revision"])},
        )
        assert lost.status_code == 409
        monkeypatch.setattr(wb, "_save_case_atomic", real_save)
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            slots = [row[0] for row in conn.execute("SELECT slot FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],))]
        assert len(slots) == 1
        assert re.fullmatch(rf"master:{hashlib.sha256(original_master).hexdigest()[:16]}:[0-9a-f]{{12}}", slots[0])
        rerun = client.post(f"/api/workbench/cases/{case['case_id']}/review", json={"expected_revision": case["revision"]})
        assert rerun.status_code == 200 and rerun.json()["case"]["master_dataset"]["filename"] == "物件台帳.xlsx"

    @pytest.mark.asyncio
    async def test_interleaved_master_attach_cannot_mismatch_metadata_and_slot(self, tmp_path, monkeypatch) -> None:
        import asyncio as _asyncio

        import src.workbench as wb

        owner = "owner-race"
        case = await wb.create_review_case(owner_id=owner, domain_id="real_estate", title="並行添付", document=_SINGLE_DOC)
        master_a = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,8400\n".encode()
        master_b = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,8600\n".encode()
        real_save = wb._save_case_atomic
        raced = {"done": False}

        def _save_after_competing_attach(case_obj, **kwargs):
            if not raced["done"]:
                raced["done"] = True
                # A の段階保存後・CAS 前に、B の添付が先に確定する（応答順序の逆転）
                _asyncio.run(
                    wb.attach_case_master_data(
                        case_id=case.case_id, owner_id=owner, raw=master_b, filename="B.csv", enable_llm_review=False
                    )
                )
            return real_save(case_obj, **kwargs)

        monkeypatch.setattr(wb, "_save_case_atomic", _save_after_competing_attach)
        with pytest.raises(wb.RevisionConflictError):
            await wb.attach_case_master_data(
                case_id=case.case_id, owner_id=owner, raw=master_a, filename="A.csv",
                expected_revision=case.revision, enable_llm_review=False,
            )
        latest = await wb.get_review_case(case.case_id, owner)
        assert latest is not None and latest.master_dataset is not None
        sha_b = hashlib.sha256(master_b).hexdigest()
        assert (latest.master_dataset.filename, latest.master_binary_sha256) == ("B.csv", sha_b)
        assert re.fullmatch(rf"master:{sha_b[:16]}:[0-9a-f]{{12}}", latest.master_binary_slot)
        assert wb._load_master_table_for_case_sync(latest, owner).filename == "B.csv"
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            slots = [row[0] for row in conn.execute("SELECT slot FROM workbench_slot_binaries WHERE case_id = ?", (case.case_id,))]
        # CAS に敗れた A の段階保存スロットは補償削除され、確定した B のスロットだけが残る
        assert slots == [latest.master_binary_slot]

    @pytest.mark.asyncio
    async def test_master_a_b_a_with_delayed_cleanup_keeps_latest_master_readable(self, tmp_path, monkeypatch) -> None:
        """R2-B1: A → B → A と差し替え、遅延した旧スロット削除（A の 1 回目）が最新の A を消さない。"""
        import src.workbench as wb

        owner = "owner-aba"
        case = await wb.create_review_case(owner_id=owner, domain_id="real_estate", title="ABA", document=_SINGLE_DOC)
        master_a = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,8400\n".encode()
        master_b = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,8600\n".encode()
        delayed: list[tuple[str, str, str]] = []
        real_delete = wb._delete_superseded_slot_sync
        monkeypatch.setattr(wb, "_delete_superseded_slot_sync", lambda *args: delayed.append(args))

        first_a = await wb.attach_case_master_data(
            case_id=case.case_id, owner_id=owner, raw=master_a, filename="A.csv", enable_llm_review=False
        )
        await wb.attach_case_master_data(case_id=case.case_id, owner_id=owner, raw=master_b, filename="B.csv", enable_llm_review=False)
        latest_a = await wb.attach_case_master_data(
            case_id=case.case_id, owner_id=owner, raw=master_a, filename="A.csv", enable_llm_review=False
        )
        assert latest_a.master_binary_sha256 == first_a.master_binary_sha256
        # 同じ内容の正本でも添付操作ごとに別の物理スロットへ保存する
        assert latest_a.master_binary_slot != first_a.master_binary_slot
        # 差し替えで不要になった旧スロット（1 回目の A・B）の削除が、最新の A の確定後に遅れて実行される
        assert [args[2] for args in delayed][0] == first_a.master_binary_slot
        for args in delayed:
            real_delete(*args)
        stored = binary_store.load_case_slot_binary_sync(
            case.case_id, owner, latest_a.master_binary_slot, expected_sha256=latest_a.master_binary_sha256
        )
        assert stored is not None and stored.payload == master_a
        latest = await wb.get_review_case(case.case_id, owner)
        assert latest is not None and wb._load_master_table_for_case_sync(latest, owner).filename == "A.csv"
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            slots = [row[0] for row in conn.execute("SELECT slot FROM workbench_slot_binaries WHERE case_id = ?", (case.case_id,))]
        assert slots == [latest_a.master_binary_slot]

    def test_combined_upload_rollback_never_deletes_case_advanced_by_concurrent_review(self, monkeypatch) -> None:
        """R2-B2: 正本添付の失敗時の下書き巻き戻しは作成直後の revision に限り、並行審査で進んだ案件を削除しない。"""
        import src.api.workbench as api_workbench
        from src.workbench import RevisionConflictError, run_review_for_case

        advanced: dict[str, int] = {}

        async def _attach_after_concurrent_review(*, case_id: str, owner_id: str, expected_revision: int, **_kwargs):
            # 下書きの作成後・正本添付の確定前に、並行する審査要求が案件を revision 2 へ進める
            reviewed = await run_review_for_case(case_id, owner_id, expected_revision=expected_revision, enable_llm_review=False)
            advanced["revision"] = reviewed.revision
            raise RevisionConflictError("他の操作により案件が更新されました。")

        monkeypatch.setattr(api_workbench, "attach_case_master_data", _attach_after_concurrent_review)
        client = TestClient(app)
        resp = self._upload(client, master=_master_xlsx())
        assert resp.status_code == 409
        cases = client.get("/api/workbench/cases").json()["cases"]
        assert len(cases) == 1 and cases[0]["revision"] == advanced["revision"] == 2
        detail = client.get(f"/api/workbench/cases/{cases[0]['case_id']}")
        assert detail.status_code == 200 and detail.json()["case"]["revision"] == 2

    def test_accepting_master_fix_resolves_it_on_revised_recheck(self) -> None:
        client = TestClient(app)
        case = self._upload(client, master=_master_xlsx()).json()["case"]
        price = next(f for f in case["findings"] if f["rule_id"] == "MASTER-PRICE-MISMATCH")
        decided = client.patch(
            f"/api/workbench/cases/{case['case_id']}/findings/{price['finding_id']}",
            json={"decision": "accepted", "expected_revision": case["revision"]},
        ).json()["case"]
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": decided["revision"]}).json()["case"]
        assert "価格: 8,500万円（税込）" in applied["revised_document"]
        rechecked = client.post(
            f"/api/workbench/cases/{case['case_id']}/review",
            json={"expected_revision": applied["revision"], "target_source": "revised"},
        ).json()["case"]
        assert price["finding_id"] in rechecked["recheck_summary"]["resolved_finding_ids"]
        assert "MASTER-PRICE-MISMATCH" not in {f["rule_id"] for f in rechecked["revised_recheck_findings"]}
        assert "MASTER-WALK-MISMATCH" in {f["rule_id"] for f in rechecked["revised_recheck_findings"]}

    def test_master_bulk_accept_applies_cell_values_but_not_stale_warning(self) -> None:
        client = TestClient(app)
        case = self._upload(client, master=_master_xlsx()).json()["case"]
        master_ids = [f["finding_id"] for f in case["findings"] if f["detection_tier"] == "master_data"]
        bulk = client.post(
            f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
            json={"finding_ids": master_ids, "decision": "accepted", "expected_revision": case["revision"]},
        ).json()["case"]
        decisions = {f["rule_id"] + ":" + f["original_excerpt"]: f["decision"] for f in bulk["findings"] if f["detection_tier"] == "master_data"}
        assert decisions["MASTER-PRICE-MISMATCH:8,400万円"] == "accepted"
        assert decisions["MASTER-DATE-STALE:2026-12-01"] == "pending"


class TestCaseSlotBinaryStore:
    def test_sqlite_slot_roundtrip_replace_owner_isolation_and_tamper_detection(self, tmp_path) -> None:
        payload = b"PK\x03\x04 master"
        sha = hashlib.sha256(payload).hexdigest()
        result = binary_store.save_case_slot_binary_sync("case-1", "owner-a", "master", payload, ".xlsx", sha, filename="台帳.xlsx")
        assert result.stored and result.storage_backend == "sqlite"
        loaded = binary_store.load_case_slot_binary_sync("case-1", "owner-a", "master", expected_sha256=sha)
        assert loaded is not None and loaded.payload == payload and loaded.filename == "台帳.xlsx"
        assert binary_store.load_case_slot_binary_sync("case-1", "owner-b", "master") is None
        with pytest.raises(ValueError, match="SHA-256"):
            binary_store.save_case_slot_binary_sync("case-1", "owner-a", "master", payload, ".xlsx", "0" * 64)
        with pytest.raises(ValueError, match="スロット"):
            binary_store.save_case_slot_binary_sync("case-1", "owner-a", "../etc", payload, ".xlsx", sha)
        with pytest.raises(ValueError, match="案件記録"):
            binary_store.load_case_slot_binary_sync("case-1", "owner-a", "master", expected_sha256="0" * 64)

        replacement = b"id,name\n"
        binary_store.save_case_slot_binary_sync(
            "case-1", "owner-a", "master", replacement, ".csv", hashlib.sha256(replacement).hexdigest()
        )
        assert binary_store.load_case_slot_binary_sync("case-1", "owner-a", "master").ext == ".csv"
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            conn.execute("UPDATE workbench_slot_binaries SET payload = ? WHERE case_id = ?", (b"tampered", "case-1"))
        with pytest.raises(ValueError, match="改ざん"):
            binary_store.load_case_slot_binary_sync("case-1", "owner-a", "master")
        assert binary_store.delete_case_slot_binary_sync("case-1", "owner-a", "master") is True
        assert binary_store.load_case_slot_binary_sync("case-1", "owner-a", "master") is None

    def test_case_delete_removes_original_master_artifact_and_revision_slots(self, tmp_path) -> None:
        client = TestClient(app)
        case = TestMasterApi()._upload(client, master=_master_xlsx()).json()["case"]
        owner = sqlite3.connect(tmp_path / "workbench_master.db").execute(
            "SELECT owner_id FROM workbench_cases WHERE case_id = ?", (case["case_id"],)
        ).fetchone()[0]
        for slot in ("approved_artifact", "rev-2"):
            binary_store.save_case_slot_binary_sync(case["case_id"], owner, slot, b"x", ".txt", hashlib.sha256(b"x").hexdigest())
        resp = client.delete(f"/api/workbench/cases/{case['case_id']}")
        assert resp.status_code == 200 and resp.json()["binary_deleted"] is True
        with sqlite3.connect(tmp_path / "workbench_master.db") as conn:
            remaining = conn.execute("SELECT COUNT(*) FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)).fetchone()[0]
        assert remaining == 0

    def test_cosmos_slot_roundtrip_and_case_delete_cleanup(self, monkeypatch) -> None:
        class _CosmosError(Exception):
            def __init__(self, status_code: int) -> None:
                super().__init__(f"({status_code})")
                self.status_code = status_code

        class _Container:
            def __init__(self) -> None:
                self.items: dict[tuple[str, str], dict[str, object]] = {}

            def upsert_item(self, body):
                self.items[(str(body["id"]), str(body["user_id"]))] = dict(body)
                return body

            def create_item(self, body):
                key = (str(body["id"]), str(body["user_id"]))
                if key in self.items:
                    raise _CosmosError(409)
                self.items[key] = dict(body)
                return body

            def read_item(self, item, partition_key):
                try:
                    return dict(self.items[(item, partition_key)])
                except KeyError as exc:
                    raise _CosmosError(404) from exc

            def delete_item(self, item, partition_key):
                if self.items.pop((item, partition_key), None) is None:
                    raise _CosmosError(404)

        container = _Container()
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: container)
        payload = b"approved artifact"
        sha = hashlib.sha256(payload).hexdigest()
        binary_store.save_case_slot_binary_sync("case-9", "owner-a", "approved_artifact", payload, ".txt", sha)
        item = container.items[("wb-slot-case-9-approved_artifact", "owner-a")]
        assert item["doc_type"] == "workbench_slot_binary" and base64.b64decode(str(item["payload_b64"])) == payload
        assert binary_store.load_case_slot_binary_sync("case-9", "owner-a", "approved_artifact", expected_sha256=sha).payload == payload
        assert binary_store.load_case_slot_binary_sync("case-9", "owner-b", "approved_artifact") is None
        with pytest.raises(workbench_store.ItemTooLargeError):
            big = b"x" * (binary_store.MAX_COSMOS_BINARY_BYTES + 1)
            binary_store.save_case_slot_binary_sync("case-9", "owner-a", "master", big, ".csv", hashlib.sha256(big).hexdigest())

        master_slot = binary_store.master_slot_name(hashlib.sha256(b"m").hexdigest())
        container.items[("wb-case-9", "owner-a")] = {
            "id": "wb-case-9", "user_id": "owner-a", "doc_type": "workbench_case",
            "source_revision_history": [{"slot": "rev-3"}], "master_binary_slot": master_slot,
        }
        binary_store.save_case_slot_binary_sync("case-9", "owner-a", "rev-3", b"r3", ".docx", hashlib.sha256(b"r3").hexdigest())
        binary_store.save_case_slot_binary_sync("case-9", "owner-a", master_slot, b"m", ".csv", hashlib.sha256(b"m").hexdigest())
        assert binary_store.delete_case_and_binary_sync("case-9", "owner-a") == (True, True)
        assert container.items == {}

    def test_blob_slot_roundtrip_is_owner_namespaced_and_separate_from_original(self, monkeypatch) -> None:
        import azure.identity
        import azure.storage.blob

        class _Blob:
            def __init__(self) -> None:
                self.blobs: dict[str, dict[str, object]] = {}

            def list_blobs(self, name_starts_with: str = ""):
                return [type("B", (), {"name": name})() for name in sorted(self.blobs) if name.startswith(name_starts_with)]

            def upload_blob(self, name, data, overwrite=False, metadata=None, content_settings=None, **_kwargs):
                if name in self.blobs and not overwrite:
                    raise RuntimeError("exists")
                self.blobs[name] = {"data": bytes(data), "metadata": dict(metadata or {})}

            def get_blob_client(self, name):
                blob = self.blobs[name]

                class _Downloader:
                    size = len(blob["data"])
                    properties = type("P", (), {"metadata": blob["metadata"]})()

                    def readall(self_inner):
                        return blob["data"]

                return type("C", (), {"download_blob": lambda self_c, **_k: _Downloader()})()

            def delete_blob(self, name, **_kwargs):
                self.blobs.pop(name)

        container = _Blob()

        class _Service:
            def __init__(self, *_args, **_kwargs) -> None:
                pass

            def get_container_client(self, _name):
                return container

        monkeypatch.setattr(azure.storage.blob, "BlobServiceClient", _Service)
        monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: "mi")
        monkeypatch.setenv("WORKBENCH_BLOB_STORAGE_ACCOUNT_URL", "https://example.blob.core.windows.net")
        binary_store.reset_blob_client_cache()
        try:
            payload = b"id,name\n"
            sha = hashlib.sha256(payload).hexdigest()
            binary_store.save_case_slot_binary_sync("case-b", "owner-a", "master", payload, ".csv", sha, filename="台帳.csv")
            owner_hash = hashlib.sha256(b"owner-a").hexdigest()[:32]
            assert list(container.blobs) == [f"{owner_hash}/case-b/slots/master.csv"]
            loaded = binary_store.load_case_slot_binary_sync("case-b", "owner-a", "master", expected_sha256=sha)
            assert loaded is not None and loaded.payload == payload and loaded.filename == "台帳.csv"
            assert binary_store.load_case_slot_binary_sync("case-b", "owner-b", "master") is None
            xlsx = _master_xlsx()
            binary_store.save_case_slot_binary_sync("case-b", "owner-a", "master", xlsx, ".xlsx", hashlib.sha256(xlsx).hexdigest())
            assert list(container.blobs) == [f"{owner_hash}/case-b/slots/master.xlsx"]
            assert binary_store.delete_all_case_slot_binaries_sync("case-b", "owner-a") is True
            assert container.blobs == {}
        finally:
            binary_store.reset_blob_client_cache()
