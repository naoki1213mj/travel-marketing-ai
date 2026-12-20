"""Office 原本への書式保持パッチ（workbench_office_patch）と原本バイナリストアのテスト。"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import sqlite3
import zipfile
from typing import Any

import pytest
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor
from lxml import etree
from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pptx import Presentation
from pptx.dml.color import RGBColor as PptxRGBColor
from pptx.oxml.ns import qn as pptx_qn
from pptx.util import Inches
from pptx.util import Pt as PptxPt

from src import workbench_binary_store as binary_store
from src import workbench_office_patch as office_patch
from src import workbench_store
from src.workbench import (
    ReviewFinding,
    apply_accepted_findings_to_document,
    extract_text_from_bytes,
    sanitize_xml_text,
)


@pytest.fixture(autouse=True)
def _isolated_store(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "workbench_binary_test.db"))
    monkeypatch.delenv("COSMOS_DB_ENDPOINT", raising=False)
    workbench_store.reset_store_backend_cache()
    yield
    workbench_store.reset_store_backend_cache()


# ---------------------------------------------------------------------------
# ヘルパー
# ---------------------------------------------------------------------------


def _case_document(filename: str, raw: bytes) -> str:
    """アップロード → 案件作成と同じ正規化で original_document を得る。"""
    return sanitize_xml_text(extract_text_from_bytes(filename, raw)).strip()


def _make_finding(finding_id: str, **overrides: object) -> ReviewFinding:
    data: dict[str, object] = {
        "finding_id": finding_id,
        "rule_id": "TEST-RULE",
        "category": "テスト",
        "severity": "high",
        "title": "テスト指摘",
        "location": "本文",
        "issue": "テスト用の指摘です。",
        "evidence_source": "pack",
        "evidence_citation": "テスト規程",
        "evidence_state": "deterministic",
        "suggested_guidance": "表現を見直してください。",
        "decision": "accepted",
    }
    data.update(overrides)
    return ReviewFinding.model_validate(data)


def _finding_for(
    document: str,
    needle: str,
    finding_id: str,
    *,
    line_contains: str | None = None,
    occurrence: int = 1,
    **overrides: object,
) -> ReviewFinding:
    """原文の行・文字位置に正確に一致する指摘を作る（n 番目の出現を指定可能）。"""
    seen = 0
    for idx, line in enumerate(document.splitlines()):
        if line_contains is not None and line_contains not in line:
            continue
        pos = line.find(needle)
        while pos != -1:
            seen += 1
            if seen == occurrence:
                return _make_finding(
                    finding_id,
                    line_number=idx + 1,
                    match_start=pos,
                    match_end=pos + len(needle),
                    original_excerpt=needle,
                    **overrides,
                )
            pos = line.find(needle, pos + 1)
    raise AssertionError(f"原文に {needle!r} が見つかりません")


def _docx_bytes(doc) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _pptx_bytes(prs) -> bytes:
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes(wb) -> bytes:
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _assert_matches_text_revision(filename: str, result, original: str, findings: list[ReviewFinding]) -> None:
    """書式保持パッチ後の原本を再抽出した結果が、テキスト版の局所修正と完全一致することを確認する。"""
    revised, _, _ = apply_accepted_findings_to_document(original, findings)
    assert _case_document(filename, result.patched_bytes) == revised


def _inject_cached_formula_value(raw: bytes, cell_ref: str, cached: str, *, is_string: bool) -> bytes:
    """Excel 保存済みファイルと同様に、数式セルへキャッシュ値 <v> を埋め込む。"""
    source = io.BytesIO(raw)
    target = io.BytesIO()
    pattern = re.compile(rf'<c r="{cell_ref}"([^>]*)>(<f>.*?</f>)(?:<v\s*/>|<v>.*?</v>)?</c>', re.DOTALL)
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                xml = data.decode("utf-8")

                def _replace(match: re.Match[str]) -> str:
                    attrs = re.sub(r'\s+t="[^"]*"', "", match.group(1))
                    type_attr = ' t="str"' if is_string else ""
                    return f'<c r="{cell_ref}"{attrs}{type_attr}>{match.group(2)}<v>{cached}</v></c>'

                xml, count = pattern.subn(_replace, xml)
                assert count == 1, f"{cell_ref} の数式セルが見つかりません"
                data = xml.encode("utf-8")
            zout.writestr(item, data)
    return target.getvalue()


def _convert_to_shared_strings(raw: bytes) -> bytes:
    """Excel 保存ファイルと同様に、openpyxl のインライン文字列を共有文字列テーブル参照へ変換する。"""
    pattern = re.compile(r'<c ([^>]*?)\s*t="inlineStr"([^>]*)><is><t(?:\s[^>]*)?>(.*?)</t></is></c>', re.DOTALL)
    strings: list[str] = []
    references = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal references
        text = match.group(3)
        if text not in strings:
            strings.append(text)
        references += 1
        attrs = f"{match.group(1)}{match.group(2)}".strip()
        return f'<c {attrs} t="s"><v>{strings.index(text)}</v></c>'

    source = io.BytesIO(raw)
    target = io.BytesIO()
    with zipfile.ZipFile(source) as zin:
        parts = {item.filename: zin.read(item.filename) for item in zin.infolist()}
        order = [item.filename for item in zin.infolist()]
    for name in order:
        if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
            parts[name] = pattern.sub(_replace, parts[name].decode("utf-8")).encode("utf-8")
    sst_items = "".join(f"<si><t>{text}</t></si>" for text in strings)
    parts["xl/sharedStrings.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{references}" '
        f'uniqueCount="{len(strings)}">{sst_items}</sst>'
    ).encode("utf-8")
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        b"</Types>",
        b'<Override PartName="/xl/sharedStrings.xml" '
        b'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>',
    )
    parts["xl/_rels/workbook.xml.rels"] = parts["xl/_rels/workbook.xml.rels"].replace(
        b"</Relationships>",
        b'<Relationship Id="rIdSharedStrings" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
        b'Target="sharedStrings.xml"/></Relationships>',
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in [*order, "xl/sharedStrings.xml"]:
            zout.writestr(name, parts[name])
    return target.getvalue()


# ---------------------------------------------------------------------------
# provenance 再現の正確性
# ---------------------------------------------------------------------------


class TestExtractionMirror:
    def test_provenance_pipeline_matches_workbench_sanitize_strip_and_splitlines(self) -> None:
        tricky = " \x0b先頭\r\n二行目\r三行目\x07末尾\u2028四\x85五\x0c\x1c六\t \n\x0b"
        chars = office_patch._pchars(tricky, 0)
        rebuilt = [
            office_patch._ptext(line) for line in office_patch._psplitlines(office_patch._normalize_like_case(chars))
        ]
        expected = sanitize_xml_text(sanitize_xml_text(tricky).strip()).strip().splitlines()
        assert rebuilt == expected

    def test_document_mismatch_leaves_all_line_findings_unmapped(self) -> None:
        doc = DocxDocument()
        doc.add_paragraph("業界最安値の旅")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)
        finding = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得")

        # 原本と案件原文の行構成が食い違う場合、行 1 の文字が一致していても位置ずれを疑って適用しない
        result = office_patch.patch_office_binary(raw, ".docx", original + "\n原本に無い行", [finding])

        assert result.patched_finding_ids == []
        assert result.unmapped_finding_ids == ["REV-001"]
        assert DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs[0].text == "業界最安値の旅"


# ---------------------------------------------------------------------------
# Word (.docx)
# ---------------------------------------------------------------------------


class TestDocxPatch:
    def test_patches_single_occurrence_preserving_bold_color_and_leaves_rejected_untouched(self) -> None:
        doc = DocxDocument()
        heading = doc.add_paragraph("春の沖縄キャンペーン")
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para = doc.add_paragraph()
        para.add_run("今だけ")
        highlighted = para.add_run("業界最安値")
        highlighted.bold = True
        highlighted.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
        highlighted.font.size = Pt(18)
        para.add_run("！他社より業界最安値を保証します。")
        doc.add_paragraph("絶対に満足できる旅です。")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)

        accepted = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="当社比お得な価格")
        rejected = _finding_for(original, "絶対に", "REV-002", decision="rejected", suggested_replacement="")
        result = office_patch.patch_office_binary(raw, ".docx", original, [accepted, rejected])

        assert result.patched_finding_ids == ["REV-001"]
        assert result.conflicted_finding_ids == []
        assert result.unmapped_finding_ids == []
        assert result.media_type.endswith("wordprocessingml.document")
        reloaded = DocxDocument(io.BytesIO(result.patched_bytes))
        runs = reloaded.paragraphs[1].runs
        assert [run.text for run in runs] == ["今だけ", "当社比お得な価格", "！他社より業界最安値を保証します。"]
        assert runs[1].bold is True
        assert runs[1].font.color.rgb == RGBColor(0xC0, 0x00, 0x00)
        assert runs[1].font.size == Pt(18)
        assert runs[0].bold is None and runs[2].bold is None
        assert reloaded.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
        assert reloaded.paragraphs[2].text == "絶対に満足できる旅です。"
        _assert_matches_text_revision("plan.docx", result, original, [accepted, rejected])

    def test_cross_run_span_uses_first_run_format_and_trims_end_run(self) -> None:
        doc = DocxDocument()
        para = doc.add_paragraph()
        first = para.add_run("業界最")
        first.bold = True
        last = para.add_run("安値保証つき")
        last.italic = True
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)

        finding = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得な価格")
        result = office_patch.patch_office_binary(raw, ".docx", original, [finding])

        runs = DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs[0].runs
        assert [run.text for run in runs] == ["お得な価格", "保証つき"]
        assert runs[0].bold is True and runs[0].italic is None
        assert runs[1].italic is True
        _assert_matches_text_revision("plan.docx", result, original, [finding])

    def test_soft_break_lines_and_table_cells_are_patched_in_place(self) -> None:
        doc = DocxDocument()
        para = doc.add_paragraph()
        para.add_run("前半の説明")
        para.add_run().add_break()
        para.add_run("後半は最高級ホテル")
        table = doc.add_table(rows=2, cols=3)
        for col, text in enumerate(["プラン", "価格", "備考"]):
            table.cell(0, col).text = text
        table.cell(1, 0).text = "沖縄3日間"
        table.cell(1, 1).text = "29,800円"
        note_cell = table.cell(1, 2)
        note_run = note_cell.paragraphs[0].add_run("最安値保証")
        note_run.bold = True
        note_run.font.color.rgb = RGBColor(0x00, 0x33, 0x99)
        doc.add_paragraph("末尾の段落")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)
        lines = original.splitlines()
        assert lines[:2] == ["前半の説明", "後半は最高級ホテル"]
        assert "沖縄3日間 | 29,800円 | 最安値保証" in lines

        soft = _finding_for(original, "最高級", "REV-001", suggested_replacement="上質な")
        cell_finding = _finding_for(original, "最安値保証", "REV-002", suggested_replacement="価格保証")
        result = office_patch.patch_office_binary(raw, ".docx", original, [soft, cell_finding])

        assert result.patched_finding_ids == ["REV-001", "REV-002"]
        reloaded = DocxDocument(io.BytesIO(result.patched_bytes))
        first = reloaded.paragraphs[0]
        assert first.text == "前半の説明\n後半は上質なホテル"
        assert len(first._p.xpath(".//w:br")) == 1
        patched_table = reloaded.tables[0]
        assert len(patched_table.rows) == 2 and len(patched_table.columns) == 3
        assert [cell.text for cell in patched_table.rows[1].cells] == ["沖縄3日間", "29,800円", "価格保証"]
        patched_run = next(run for run in patched_table.cell(1, 2).paragraphs[0].runs if run.text)
        assert patched_run.text == "価格保証"
        assert patched_run.bold is True
        assert patched_run.font.color.rgb == RGBColor(0x00, 0x33, 0x99)
        assert [cell.text for cell in patched_table.rows[0].cells] == ["プラン", "価格", "備考"]
        _assert_matches_text_revision("plan.docx", result, original, [soft, cell_finding])

    def test_delete_marker_and_overlapping_conflict_match_text_semantics(self) -> None:
        doc = DocxDocument()
        doc.add_paragraph("今だけ業界最安値！")
        doc.add_paragraph("絶対に損しない旅。")
        doc.add_paragraph("満足度98%の実績")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)

        broad = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得")
        narrow = _finding_for(original, "最安値", "REV-002", suggested_replacement="低価格")
        deletion = _finding_for(original, "絶対に", "REV-003", delete_match=True)
        marker = _finding_for(original, "満足度98%", "REV-004", reviewer_comment="調査資料待ち")
        findings = [broad, narrow, deletion, marker]
        result = office_patch.patch_office_binary(raw, ".docx", original, findings)

        assert result.patched_finding_ids == ["REV-002", "REV-003", "REV-004"]
        assert result.conflicted_finding_ids == ["REV-001"]
        texts = [p.text for p in DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs]
        assert texts == ["今だけ業界低価格！", "損しない旅。", "満足度98%【要根拠確認 REV-004: 調査資料待ち】の実績"]
        _assert_matches_text_revision("plan.docx", result, original, findings)

    def test_doc_level_notes_are_appended_as_heading_and_bullets(self) -> None:
        doc = DocxDocument()
        doc.add_paragraph("本文")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)
        note = _make_finding("REV-009", suggested_guidance="取消料規定を明記してください。")
        skipped = _make_finding("REV-010", decision="pending")

        result = office_patch.patch_office_binary(raw, ".docx", original, [note, skipped])

        assert result.appended_notes == 1
        assert result.patched_finding_ids == ["REV-009"]
        paragraphs = DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs
        assert paragraphs[0].text == "本文"
        assert paragraphs[-2].text == "審査追記・確認済み事項"
        assert paragraphs[-2].style.name == "Heading 2"
        assert paragraphs[-1].text == "[REV-009] 取消料規定を明記してください。"
        assert paragraphs[-1].style.name == "List Bullet"


# ---------------------------------------------------------------------------
# PowerPoint (.pptx)
# ---------------------------------------------------------------------------


def _blank_layout(prs):
    return next(layout for layout in prs.slide_layouts if layout.name == "Blank")


class TestPptxPatch:
    def test_multi_run_format_preserved_and_rejected_slide_untouched(self) -> None:
        prs = Presentation()
        layout = prs.slide_layouts[1]
        slide1 = prs.slides.add_slide(layout)
        slide1.shapes.title.text = "沖縄キャンペーン"
        paragraph = slide1.placeholders[1].text_frame.paragraphs[0]
        paragraph.add_run().text = "今なら"
        highlighted = paragraph.add_run()
        highlighted.text = "業界最安値"
        highlighted.font.bold = True
        highlighted.font.color.rgb = PptxRGBColor(0xC0, 0x00, 0x00)
        highlighted.font.size = PptxPt(28)
        paragraph.add_run().text = "で予約できます"
        slide2 = prs.slides.add_slide(layout)
        slide2.shapes.title.text = "注意事項"
        slide2.placeholders[1].text_frame.text = "絶対に後悔しない旅"
        raw = _pptx_bytes(prs)
        original = _case_document("deck.pptx", raw)

        accepted = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得な価格")
        rejected = _finding_for(original, "絶対に", "REV-002", decision="rejected", suggested_replacement="")
        result = office_patch.patch_office_binary(raw, ".pptx", original, [accepted, rejected])

        assert result.patched_finding_ids == ["REV-001"]
        patched = Presentation(io.BytesIO(result.patched_bytes))
        assert len(patched.slides) == 2
        assert len(patched.slide_masters) == len(prs.slide_masters)
        first = patched.slides[0]
        assert first.slide_layout.name == layout.name
        runs = first.placeholders[1].text_frame.paragraphs[0].runs
        assert [run.text for run in runs] == ["今なら", "お得な価格", "で予約できます"]
        assert runs[1].font.bold is True
        assert runs[1].font.color.rgb == PptxRGBColor(0xC0, 0x00, 0x00)
        assert runs[1].font.size == PptxPt(28)
        assert runs[0].font.bold is None
        assert patched.slides[1].placeholders[1].text_frame.text == "絶対に後悔しない旅"
        _assert_matches_text_revision("deck.pptx", result, original, [accepted, rejected])

    def test_soft_break_x0b_does_not_drift_line_numbers(self) -> None:
        prs = Presentation()
        slide = prs.slides.add_slide(_blank_layout(prs))
        frame = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(3)).text_frame
        paragraph = frame.paragraphs[0]
        paragraph.add_run().text = "1行目の案内"
        paragraph.add_line_break()
        bold_run = paragraph.add_run()
        bold_run.text = "2行目は業界最安値"
        bold_run.font.bold = True
        paragraph.add_line_break()
        paragraph.add_run().text = "3行目も最安値です"
        frame.add_paragraph().text = "次の段落に最安値"
        raw = _pptx_bytes(prs)
        original = _case_document("deck.pptx", raw)
        lines = original.splitlines()
        # 1 つの PPTX 段落が \x0b で 3 行に分かれる（段落数 2 に対し本文 4 行）
        assert lines == ["## [スライド 1]", "1行目の案内", "2行目は業界最安値", "3行目も最安値です", "次の段落に最安値"]

        line3 = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得")
        line4 = _finding_for(original, "最安値", "REV-002", line_contains="3行目", suggested_replacement="低価格")
        line5 = _finding_for(
            original, "最安値", "REV-003", line_contains="次の段落", suggested_replacement="手頃な価格"
        )
        assert (line3.line_number, line4.line_number, line5.line_number) == (3, 4, 5)
        result = office_patch.patch_office_binary(raw, ".pptx", original, [line3, line4, line5])

        assert result.patched_finding_ids == ["REV-001", "REV-002", "REV-003"]
        assert result.unmapped_finding_ids == []
        patched_frame = Presentation(io.BytesIO(result.patched_bytes)).slides[0].shapes[0].text_frame
        first, second = patched_frame.paragraphs
        assert first.text == "1行目の案内\v2行目はお得\v3行目も低価格です"
        assert len(first._p.findall(pptx_qn("a:br"))) == 2
        assert first.runs[1].text == "2行目はお得" and first.runs[1].font.bold is True
        assert second.text == "次の段落に手頃な価格"
        _assert_matches_text_revision("deck.pptx", result, original, [line3, line4, line5])

    def test_group_shape_and_table_cell_are_patched_in_place(self) -> None:
        prs = Presentation()
        slide = prs.slides.add_slide(_blank_layout(prs))
        group = slide.shapes.add_group_shape()
        inner = group.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        inner_run = inner.text_frame.paragraphs[0].add_run()
        inner_run.text = "グループ内の最高級ホテル"
        inner_run.font.italic = True
        table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(6), Inches(1.5)).table
        table.cell(0, 0).text = "プラン"
        table.cell(0, 1).text = "特典"
        table.cell(1, 0).text = "沖縄"
        cell_run = table.cell(1, 1).text_frame.paragraphs[0].add_run()
        cell_run.text = "最安値保証"
        cell_run.font.bold = True
        cell_run.font.color.rgb = PptxRGBColor(0x00, 0x66, 0x33)
        raw = _pptx_bytes(prs)
        original = _case_document("deck.pptx", raw)
        assert "沖縄 | 最安値保証" in original.splitlines()

        grouped = _finding_for(original, "最高級", "REV-001", suggested_replacement="上質な")
        in_table = _finding_for(original, "最安値保証", "REV-002", suggested_replacement="価格保証")
        result = office_patch.patch_office_binary(raw, ".pptx", original, [grouped, in_table])

        assert result.patched_finding_ids == ["REV-001", "REV-002"]
        patched_slide = Presentation(io.BytesIO(result.patched_bytes)).slides[0]
        patched_group = next(shape for shape in patched_slide.shapes if shape.shape_type == group.shape_type)
        group_run = patched_group.shapes[0].text_frame.paragraphs[0].runs[0]
        assert group_run.text == "グループ内の上質なホテル" and group_run.font.italic is True
        patched_table = next(shape for shape in patched_slide.shapes if shape.has_table).table
        assert len(patched_table.rows) == 2 and len(patched_table.columns) == 2
        patched_cell_run = patched_table.cell(1, 1).text_frame.paragraphs[0].runs[0]
        assert patched_cell_run.text == "価格保証"
        assert patched_cell_run.font.bold is True
        assert patched_cell_run.font.color.rgb == PptxRGBColor(0x00, 0x66, 0x33)
        assert patched_table.cell(1, 0).text == "沖縄"
        _assert_matches_text_revision("deck.pptx", result, original, [grouped, in_table])

    def test_doc_level_notes_add_summary_slide(self) -> None:
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "表紙"
        slide.placeholders[1].text_frame.text = "本文"
        raw = _pptx_bytes(prs)
        original = _case_document("deck.pptx", raw)
        notes = [
            _make_finding("REV-010", suggested_guidance="旅行業登録番号を明記してください。"),
            _make_finding("REV-011", suggested_replacement="取消料規定は別紙参照"),
        ]

        result = office_patch.patch_office_binary(raw, ".pptx", original, notes)

        assert result.appended_notes == 2
        patched = Presentation(io.BytesIO(result.patched_bytes))
        assert len(patched.slides) == 2
        summary = patched.slides[1]
        assert summary.slide_layout.name == "Title and Content"
        assert summary.shapes.title.text == "審査追記・確認済み事項"
        body_text = "\n".join(
            shape.text_frame.text for shape in summary.shapes if shape.has_text_frame and shape != summary.shapes.title
        )
        assert "[REV-010] 旅行業登録番号を明記してください。" in body_text
        assert "[REV-011] 取消料規定は別紙参照" in body_text
        assert patched.slides[0].placeholders[1].text_frame.text == "本文"


# ---------------------------------------------------------------------------
# Excel (.xlsx)
# ---------------------------------------------------------------------------


def _styled_workbook_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "企画"
    ws["A1"] = "項目"
    ws["B1"] = "内容"
    ws["A2"] = "キャッチ"
    ws["B2"] = "業界最安値で沖縄へ"
    ws["B2"].font = Font(bold=True, color="FFC00000", size=14)
    ws["B2"].fill = PatternFill(fill_type="solid", fgColor="FFFFFF00")
    ws["B2"].border = Border(left=Side(style="thin"), bottom=Side(style="double"))
    ws["B2"].alignment = Alignment(wrap_text=True, horizontal="center")
    ws["B2"].number_format = "@"
    ws["C2"] = '="最安値"&"保証"'
    ws["A3"] = "大人"
    ws["B3"] = 100
    ws["A4"] = "子供"
    ws["B4"] = 200
    ws["A5"] = "合計"
    ws["B5"] = "=SUM(B3:B4)"
    ws["D1"] = "結合見出し"
    ws.merge_cells("D1:E1")
    ws.column_dimensions["B"].width = 40
    raw = _convert_to_shared_strings(_xlsx_bytes(wb))
    raw = _inject_cached_formula_value(raw, "C2", "最安値保証", is_string=True)
    return _inject_cached_formula_value(raw, "B5", "300", is_string=False)


class TestXlsxPatch:
    def test_cell_style_preserved_and_formula_cells_never_overwritten(self) -> None:
        raw = _styled_workbook_bytes()
        original = _case_document("plan.xlsx", raw)
        # 表のブロック（A1:D5）の行は空セルも含めて全列を抽出する（列ずれ防止。最終行の末尾の空白は案件の正規化で落ちる）
        assert "キャッチ | 業界最安値で沖縄へ | 最安値保証 | " in original.splitlines()
        assert "合計 | 300 |  |" in original.splitlines()

        text_cell = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="当社比お得な価格")
        formula_text = _finding_for(original, "最安値保証", "REV-002", suggested_replacement="価格保証")
        formula_number = _finding_for(original, "300", "REV-003", suggested_replacement="350")
        result = office_patch.patch_office_binary(raw, ".xlsx", original, [text_cell, formula_text, formula_number])

        assert result.patched_finding_ids == ["REV-001"]
        assert result.skipped_formula_finding_ids == ["REV-002", "REV-003"]
        assert result.media_type.endswith("spreadsheetml.sheet")
        ws = load_workbook(io.BytesIO(result.patched_bytes), data_only=False)["企画"]
        cell = ws["B2"]
        assert cell.value == "当社比お得な価格で沖縄へ"
        assert cell.font.bold is True and cell.font.size == 14 and cell.font.color.rgb == "FFC00000"
        assert cell.fill.fill_type == "solid" and cell.fill.fgColor.rgb == "FFFFFF00"
        assert cell.border.left.style == "thin" and cell.border.bottom.style == "double"
        assert cell.alignment.wrap_text is True and cell.alignment.horizontal == "center"
        assert cell.number_format == "@"
        assert ws["C2"].value == '="最安値"&"保証"'
        assert ws["B5"].value == "=SUM(B3:B4)"
        assert "D1:E1" in {str(rng) for rng in ws.merged_cells.ranges}
        assert ws.column_dimensions["B"].width == 40
        # 数式のキャッシュ値（openpyxl 保存では消える）も保持されている
        cached = load_workbook(io.BytesIO(result.patched_bytes), data_only=True)["企画"]
        assert cached["B5"].value == 300 and cached["C2"].value == "最安値保証"

    def test_untouched_parts_and_sparkline_ext_lst_survive_byte_for_byte(self) -> None:
        sparkline_ext = (
            '<extLst><ext uri="{05C60535-1F16-4fd2-B633-F4F36F0B64E0}" '
            'xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
            '<x14:sparklineGroups xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
            '<x14:sparklineGroup displayEmptyCellsAs="gap"><x14:colorSeries rgb="FF376092"/>'
            "<x14:sparklines><x14:sparkline><xm:f>企画!B3:B4</xm:f><xm:sqref>F3</xm:sqref></x14:sparkline>"
            "</x14:sparklines></x14:sparklineGroup></x14:sparklineGroups></ext></extLst>"
        )
        source = io.BytesIO(_styled_workbook_bytes())
        rebuilt = io.BytesIO()
        with zipfile.ZipFile(source) as zin, zipfile.ZipFile(rebuilt, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "xl/worksheets/sheet1.xml":
                    data = data.replace(b"</worksheet>", sparkline_ext.encode("utf-8") + b"</worksheet>")
                zout.writestr(item, data)
        raw = rebuilt.getvalue()
        original = _case_document("plan.xlsx", raw)
        finding = _finding_for(original, "業界最安値", "REV-001", suggested_replacement="お得")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [finding])

        assert result.patched_finding_ids == ["REV-001"]
        with zipfile.ZipFile(io.BytesIO(raw)) as before, zipfile.ZipFile(io.BytesIO(result.patched_bytes)) as after:
            assert before.namelist() == after.namelist()
            changed = {name for name in before.namelist() if before.read(name) != after.read(name)}
            sheet_xml = after.read("xl/worksheets/sheet1.xml").decode("utf-8")
            workbook_xml = after.read("xl/workbook.xml").decode("utf-8")
        assert changed <= {"xl/worksheets/sheet1.xml", "xl/sharedStrings.xml", "xl/workbook.xml"}
        assert "x14:sparklineGroup" in sheet_xml and "企画!B3:B4" in sheet_xml
        assert 'fullCalcOnLoad="1"' in workbook_xml
        _assert_matches_text_revision("plan.xlsx", result, original, [finding])

    def test_shared_string_reused_elsewhere_and_table_header_are_not_rewritten(self) -> None:
        from openpyxl.worksheet.table import Table

        wb = Workbook()
        ws = wb.active
        ws.title = "一覧"
        ws["A1"] = "最安値プラン"
        ws["B1"] = "備考"
        ws["A2"] = "沖縄"
        ws["B2"] = "最安値プラン"
        ws.add_table(Table(displayName="T1", ref="A1:B2"))
        ws["D5"] = "最安値プラン"
        raw = _convert_to_shared_strings(_xlsx_bytes(wb))
        original = _case_document("plan.xlsx", raw)
        header = _finding_for(original, "最安値", "REV-001", line_contains="備考", suggested_replacement="お得")
        body = _finding_for(original, "最安値", "REV-002", line_contains="沖縄", suggested_replacement="お得")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [header, body])

        assert result.patched_finding_ids == ["REV-002"]
        assert result.unmapped_finding_ids == ["REV-001"]
        patched = load_workbook(io.BytesIO(result.patched_bytes))["一覧"]
        assert patched["A1"].value == "最安値プラン"
        assert patched["B2"].value == "お得プラン"
        assert patched["D5"].value == "最安値プラン"
        assert patched.tables["T1"].ref == "A1:B2"

    @pytest.mark.parametrize("shared_strings", [True, False], ids=["shared-strings", "inline-strings"])
    def test_formula_injection_replacement_is_stored_as_quoted_text(self, shared_strings: bool) -> None:
        wb = Workbook()
        ws = wb.active
        ws["A1"] = "危険な表現"
        ws["A2"] = "危険な表現"
        raw = _xlsx_bytes(wb)
        if shared_strings:
            raw = _convert_to_shared_strings(raw)
        original = _case_document("plan.xlsx", raw)
        finding = _finding_for(original, "危険な表現", "REV-001", custom_replacement="=CMD()")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [finding])

        assert result.patched_finding_ids == ["REV-001"]
        with zipfile.ZipFile(io.BytesIO(result.patched_bytes)) as zf:
            sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        cell_xml = re.search(r'<c r="A1"[^>]*>.*?</c>', sheet_xml, re.DOTALL).group(0)
        assert "<f>" not in cell_xml
        assert ('t="s"' if shared_strings else 't="inlineStr"') in cell_xml
        reloaded = load_workbook(io.BytesIO(result.patched_bytes), data_only=False).active
        assert reloaded["A1"].value == "=CMD()"
        assert reloaded["A1"].data_type == "s"
        assert reloaded["A1"].quotePrefix is True
        # 同じ共有文字列を参照する別セルは変更されない
        assert reloaded["A2"].value == "危険な表現" and reloaded["A2"].quotePrefix is False

    def test_rich_text_cell_keeps_block_formatting(self) -> None:
        wb = Workbook()
        ws = wb.active
        ws["A1"] = CellRichText([TextBlock(InlineFont(b=True, color="FFFF0000"), "最安値"), "の旅"])
        raw = _xlsx_bytes(wb)
        original = _case_document("plan.xlsx", raw)
        finding = _finding_for(original, "最安値", "REV-001", suggested_replacement="お得")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [finding])

        assert result.patched_finding_ids == ["REV-001"]
        value = load_workbook(io.BytesIO(result.patched_bytes), rich_text=True).active["A1"].value
        assert isinstance(value, CellRichText)
        assert str(value) == "お得の旅"
        assert value[0].text == "お得" and value[0].font.b is True

    def test_rich_text_run_deletion_leaves_no_empty_runs(self) -> None:
        wb = Workbook()
        ws = wb.active
        ws["A1"] = CellRichText(["今だけ", TextBlock(InlineFont(b=True, color="FFFF0000"), "最安値"), "の旅"])
        ws["A2"] = CellRichText(["赤字", TextBlock(InlineFont(color="FF0000FF"), "青字"), "黒字"])
        ws["A3"] = CellRichText([TextBlock(InlineFont(b=True), "全部"), "削除"])
        raw = _xlsx_bytes(wb)
        original = _case_document("plan.xlsx", raw)
        findings = [
            _finding_for(original, "最安値", "REV-001", delete_match=True),
            _finding_for(original, "字青字黒", "REV-002", suggested_replacement="X"),
            _finding_for(original, "全部削除", "REV-003", delete_match=True),
        ]

        result = office_patch.patch_office_binary(raw, ".xlsx", original, findings)

        assert result.patched_finding_ids == ["REV-001", "REV-002", "REV-003"]
        with zipfile.ZipFile(io.BytesIO(result.patched_bytes)) as zf:
            sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert re.search(r"<r>(?:(?!</r>).)*<t(?:\s[^>]*)?(?:/>|></t>)", sheet_xml, re.DOTALL) is None
        patched = load_workbook(io.BytesIO(result.patched_bytes), rich_text=True).active
        assert str(patched["A1"].value) == "今だけの旅"
        assert str(patched["A2"].value) == "赤X字"
        assert patched["A3"].value in (None, "")

    def test_ooxml_escape_lookalikes_in_replacement_are_neutralized(self) -> None:
        wb = Workbook()
        wb.active["A1"] = "置換対象"
        raw = _convert_to_shared_strings(_xlsx_bytes(wb))
        original = _case_document("plan.xlsx", raw)
        finding = _finding_for(original, "置換対象", "REV-001", custom_replacement="_x0041_x0042_")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [finding])

        with zipfile.ZipFile(io.BytesIO(result.patched_bytes)) as zf:
            sst_xml = zf.read("xl/sharedStrings.xml").decode("utf-8")
        assert "<si><t>_x005F_x0041_x005F_x0042_</t></si>" in sst_xml
        assert load_workbook(io.BytesIO(result.patched_bytes)).active["A1"].value == "_x0041_x0042_"

    def test_doc_level_notes_sheet_avoids_name_collision_and_injection(self) -> None:
        wb = Workbook()
        wb.active.title = "企画"
        wb.active["A1"] = "本文"
        wb.create_sheet("審査追記メモ")["A1"] = "既存メモ"
        raw = _xlsx_bytes(wb)
        original = _case_document("plan.xlsx", raw)
        note = _make_finding("REV-020", custom_replacement='=HYPERLINK("http://evil")')

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [note])

        assert result.appended_notes == 1
        patched = load_workbook(io.BytesIO(result.patched_bytes), data_only=False)
        assert patched.sheetnames == ["企画", "審査追記メモ", "審査追記メモ (2)"]
        assert patched["審査追記メモ"]["A1"].value == "既存メモ"
        notes_ws = patched["審査追記メモ (2)"]
        assert notes_ws["A1"].font.b is True
        assert notes_ws["A2"].value == "REV-020"
        assert notes_ws["B2"].value == '=HYPERLINK("http://evil")'
        assert notes_ws["B2"].data_type == "s" and notes_ws["B2"].quotePrefix is True
        assert notes_ws["B2"].alignment.wrap_text is True


# ---------------------------------------------------------------------------
# 入力安全性
# ---------------------------------------------------------------------------


class TestInputSafety:
    def test_corrupt_file_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="破損"):
            office_patch.patch_office_binary(b"not-a-zip-file", ".docx", "本文", [])

    def test_zip_bomb_is_rejected(self, monkeypatch) -> None:
        doc = DocxDocument()
        doc.add_paragraph("本文")
        monkeypatch.setattr(office_patch, "MAX_UNCOMPRESSED_ZIP_BYTES", 1024)
        with pytest.raises(ValueError, match="展開後サイズ"):
            office_patch.patch_office_binary(_docx_bytes(doc), ".docx", "本文", [])

    def test_unsupported_extension_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="対象外形式"):
            office_patch.patch_office_binary(b"PK", ".pdf", "本文", [])

    def test_replacement_control_characters_are_sanitized(self) -> None:
        doc = DocxDocument()
        doc.add_paragraph("業界最安値の旅")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)
        finding = _finding_for(original, "業界最安値", "REV-001", custom_replacement="お得\x07な\ud800価格訴求")

        result = office_patch.patch_office_binary(raw, ".docx", original, [finding])

        assert DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs[0].text == "お得な価格訴求の旅"

    def test_multiline_inline_replacement_is_flagged_unmapped_instead_of_flattened(self) -> None:
        """B1 Round 2 回帰: Word run 内で改行を含む置換文を黙って空白へ平坦化せず unmapped として報告する。"""
        doc = DocxDocument()
        doc.add_paragraph("業界最安値の旅")
        raw = _docx_bytes(doc)
        original = _case_document("plan.docx", raw)
        finding = _finding_for(original, "業界最安値", "REV-001", custom_replacement="First line\nSecond line")

        result = office_patch.patch_office_binary(raw, ".docx", original, [finding])

        assert result.patched_finding_ids == []
        assert result.unmapped_finding_ids == ["REV-001"]
        assert DocxDocument(io.BytesIO(result.patched_bytes)).paragraphs[0].text == "業界最安値の旅"


# ---------------------------------------------------------------------------
# 原本バイナリストア
# ---------------------------------------------------------------------------


class _FakeCosmosError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"({status_code}) fake cosmos error")
        self.status_code = status_code


class _FakeCosmosContainer:
    """create-only 書込・補償削除・TTL 確定・Transactional Batch を再現する Cosmos コンテナの代替。"""

    def __init__(self, *, batch: bool = False, fail_case_create: bool = False, fail_promote: bool = False) -> None:
        self.items: dict[tuple[str, str], dict[str, object]] = {}
        self.deleted: list[str] = []
        self.batch_calls = 0
        self._fail_case_create = fail_case_create
        self._fail_promote = fail_promote
        if batch:
            self.execute_item_batch = self._execute_item_batch

    def create_item(self, body: dict[str, object]) -> dict[str, object]:
        key = (str(body["id"]), str(body["user_id"]))
        if self._fail_case_create and body.get("doc_type") == "workbench_case":
            raise _FakeCosmosError(503)
        if key in self.items:
            raise _FakeCosmosError(409)
        self.items[key] = {**body, "_etag": '"etag-1"'}
        return dict(self.items[key])

    def read_item(self, item: str, partition_key: str) -> dict[str, object]:
        try:
            return dict(self.items[(item, partition_key)])
        except KeyError as exc:
            raise _FakeCosmosError(404) from exc

    def delete_item(self, item: str, partition_key: str, etag: str | None = None, match_condition: object = None) -> None:
        self.deleted.append(item)
        current = self.items.get((item, partition_key))
        if current is not None and etag is not None and current.get("_etag") != etag:
            raise _FakeCosmosError(412)
        if self.items.pop((item, partition_key), None) is None:
            raise _FakeCosmosError(404)

    def patch_item(self, item: str, partition_key: str, patch_operations: list[dict[str, object]]) -> dict[str, object]:
        if self._fail_promote:
            raise _FakeCosmosError(503)
        doc = self.items[(item, partition_key)]
        for op in patch_operations:
            doc[str(op["path"]).lstrip("/")] = op["value"]
        return dict(doc)

    def _execute_item_batch(self, batch_operations, partition_key):
        self.batch_calls += 1
        staged: dict[tuple[str, str], dict[str, object]] = {}
        for operation, (body,) in batch_operations:
            assert operation == "create"
            key = (str(body["id"]), str(body["user_id"]))
            assert key[1] == partition_key
            if self._fail_case_create and body.get("doc_type") == "workbench_case":
                raise _FakeCosmosError(503)
            if key in self.items or key in staged:
                raise _FakeCosmosError(409)
            staged[key] = {**body, "_etag": '"etag-1"'}
        self.items.update(staged)
        return [dict(doc) for doc in staged.values()]


class TestBinaryStore:
    def test_sqlite_roundtrip_owner_isolation_and_tamper_detection(self, tmp_path) -> None:
        payload = b"PK\x03\x04 office-binary"
        result = binary_store.save_source_binary_sync("case-1", "owner-a", "C:\\docs\\企画書.docx", payload)

        assert result.stored is True
        assert result.sha256 == hashlib.sha256(payload).hexdigest()
        assert result.ext == ".docx" and result.backend == "sqlite"
        loaded = binary_store.load_source_binary_sync("case-1", "owner-a", expected_sha256=result.sha256)
        assert loaded is not None
        assert loaded.payload == payload and loaded.filename == "企画書.docx" and loaded.size_bytes == len(payload)
        assert binary_store.load_source_binary_sync("case-1", "owner-b") is None
        with pytest.raises(PermissionError):
            binary_store.save_source_binary_sync("case-1", "owner-b", "x.docx", b"PK other")
        with pytest.raises(ValueError, match="SHA-256"):
            binary_store.load_source_binary_sync("case-1", "owner-a", expected_sha256="0" * 64)

        with sqlite3.connect(tmp_path / "workbench_binary_test.db") as conn:
            conn.execute("UPDATE workbench_binaries SET payload = ? WHERE case_id = ?", (b"PK tampered", "case-1"))
        with pytest.raises(ValueError, match="改ざん"):
            binary_store.load_source_binary_sync("case-1", "owner-a")

        binary_store.clear_sqlite_binaries_sync()
        assert binary_store.load_source_binary_sync("case-1", "owner-a") is None

    def test_non_office_extension_is_skipped_without_error(self) -> None:
        result = binary_store.save_source_binary_sync("case-2", "owner-a", "notes.pdf", b"%PDF-1.7")
        assert result.stored is False and "対象外" in result.note
        assert binary_store.load_source_binary_sync("case-2", "owner-a") is None

    def test_long_filename_keeps_extension(self) -> None:
        result = binary_store.save_source_binary_sync("case-6", "owner-a", "あ" * 200 + ".pptx", b"PK long")
        assert result.stored is True and result.ext == ".pptx"
        loaded = binary_store.load_source_binary_sync("case-6", "owner-a")
        assert loaded is not None and loaded.filename.endswith(".pptx") and len(loaded.filename) == 120

    def test_cosmos_companion_item_roundtrip_and_large_file_graceful_skip(self, monkeypatch) -> None:
        fake = _FakeCosmosContainer()
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: fake)
        payload = b"PK\x03\x04" + b"x" * 1024

        result = binary_store.save_source_binary_sync("case-3", "owner-a", "deck.pptx", payload)

        assert result.stored is True and result.backend == "cosmos"
        item = fake.items[("wb-bin-case-3", "owner-a")]
        assert item["doc_type"] == "workbench_source_binary"
        assert item["user_id"] == "owner-a" and item["case_id"] == "case-3"
        assert item["ext"] == ".pptx" and item["ttl"] == -1
        assert base64.b64decode(str(item["payload_b64"])) == payload
        loaded = binary_store.load_source_binary_sync("case-3", "owner-a", expected_sha256=result.sha256)
        assert loaded is not None and loaded.payload == payload
        assert binary_store.load_source_binary_sync("case-3", "owner-b") is None

        item["payload_b64"] = base64.b64encode(b"PK tampered").decode("ascii")
        with pytest.raises(ValueError, match="改ざん"):
            binary_store.load_source_binary_sync("case-3", "owner-a")

        large = b"PK" + b"y" * binary_store.MAX_COSMOS_BINARY_BYTES
        skipped = binary_store.save_source_binary_sync("case-4", "owner-a", "big.xlsx", large)
        assert skipped.stored is False
        assert skipped.size_bytes == len(large)
        assert skipped.sha256 == hashlib.sha256(large).hexdigest()
        assert "1.2MB" in skipped.note
        assert ("wb-bin-case-4", "owner-a") not in fake.items

    def test_cosmos_failure_raises_storage_unavailable(self, monkeypatch) -> None:
        class _BrokenContainer:
            def create_item(self, body: dict[str, object]) -> None:
                raise _FakeCosmosError(503)

            def read_item(self, item: str, partition_key: str) -> None:
                raise _FakeCosmosError(503)

        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: _BrokenContainer())

        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.save_source_binary_sync("case-5", "owner-a", "a.docx", b"PK data")
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.load_source_binary_sync("case-5", "owner-a")

    def test_cosmos_delete_removes_case_and_binary_only_within_owner_partition(self, monkeypatch) -> None:
        fake = _FakeCosmosContainer()
        _use_fake_cosmos(monkeypatch, fake)
        case = _bare_case("case-del", "owner-a")
        prepared = binary_store.prepare_source_binary("case-del", "owner-a", "plan.docx", b"PK data")
        binary_store.apply_binary_result_to_case(case, prepared.result)
        binary_store.save_case_and_binary_sync(case, prepared)
        assert set(fake.items) == {("wb-case-del", "owner-a"), ("wb-bin-case-del", "owner-a")}

        # 別所有者のパーティション・原本項目を指す ID では何も削除しない
        assert binary_store.delete_case_and_binary_sync("case-del", "owner-b") == (False, False)
        assert binary_store.delete_case_and_binary_sync("bin-case-del", "owner-a") == (False, False)
        assert len(fake.items) == 2

        assert binary_store.delete_case_and_binary_sync("case-del", "owner-a") == (True, True)
        assert fake.items == {}
        assert binary_store.delete_case_and_binary_sync("case-del", "owner-a") == (False, False)

    def test_cosmos_delete_failure_fails_closed_with_storage_unavailable(self, monkeypatch) -> None:
        class _DeleteFailingContainer(_FakeCosmosContainer):
            def delete_item(self, item: str, partition_key: str, **_kwargs: object) -> None:
                raise _FakeCosmosError(503)

        fake = _DeleteFailingContainer()
        _use_fake_cosmos(monkeypatch, fake)
        workbench_store.save_case_sync(_bare_case("case-503", "owner-a"))
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.delete_case_and_binary_sync("case-503", "owner-a")
        assert ("wb-case-503", "owner-a") in fake.items

    def test_cosmos_delete_is_conditional_on_etag_and_pending_review_lock(self, monkeypatch) -> None:
        fake = _FakeCosmosContainer()
        _use_fake_cosmos(monkeypatch, fake)
        case = _bare_case("case-cas", "owner-a")
        prepared = binary_store.prepare_source_binary("case-cas", "owner-a", "plan.docx", b"PK data")
        binary_store.apply_binary_result_to_case(case, prepared.result)
        binary_store.save_case_and_binary_sync(case, prepared)
        case_key = ("wb-case-cas", "owner-a")
        both = {case_key, ("wb-bin-case-cas", "owner-a")}

        with pytest.raises(workbench_store.StoreConflictError):
            binary_store.delete_case_and_binary_sync("case-cas", "owner-a", expected_etag='"stale-etag"')
        fake.items[case_key]["status"] = "pending_review"
        with pytest.raises(workbench_store.CaseDeleteLockedError):
            binary_store.delete_case_and_binary_sync("case-cas", "owner-a")
        assert set(fake.items) == both

        # 削除直前の読込の後に別要求が案件を更新した（ETag 変化）場合、If-Match 条件付き削除が 412 で失敗する
        fake.items[case_key]["status"] = "applied"
        real_read = fake.read_item
        case_reads = {"count": 0}

        def _read_then_concurrent_update(item: str, partition_key: str) -> dict[str, object]:
            doc = real_read(item, partition_key)
            if (item, partition_key) == case_key:
                case_reads["count"] += 1
                if case_reads["count"] == 2:
                    fake.items[case_key]["_etag"] = '"etag-2"'
            return doc

        fake.read_item = _read_then_concurrent_update
        with pytest.raises(workbench_store.StoreConflictError):
            binary_store.delete_case_and_binary_sync("case-cas", "owner-a")
        assert set(fake.items) == both


# ---------------------------------------------------------------------------
# rubber-duck 回帰: Word 結合セル（B2）・Excel 共有文字列/文字数上限（N4/N5）
# ---------------------------------------------------------------------------


def _merged_table_docx() -> bytes:
    """横結合（1 行目 A:B）と縦結合（A 列 2〜3 行目）を含む表の Word 文書。"""
    doc = DocxDocument()
    doc.add_paragraph("料金表")
    table = doc.add_table(rows=3, cols=3)
    merged_h = table.cell(0, 0).merge(table.cell(0, 1))
    merged_h.text = "最安値保証"
    table.cell(0, 2).text = "備考"
    merged_v = table.cell(1, 0).merge(table.cell(2, 0))
    merged_v.text = "沖縄"
    table.cell(1, 1).text = "3日間"
    table.cell(1, 2).text = "29,800円"
    table.cell(2, 1).text = "4日間"
    table.cell(2, 2).text = "39,800円"
    return _docx_bytes(doc)


def _legacy_docx_document(raw: bytes) -> str:
    """結合セルを論理グリッド位置ごとに重複出力していた旧抽出器の案件原文を再現する。"""
    session = office_patch._DocxSession(raw, dedupe_merged_cells=False)
    return "\n".join(office_patch._ptext(line) for line in session.lines)


def _physical_docx_document(raw: bytes) -> str:
    """論理グリッド導入前（物理セル単位で 1 回だけ出力・列を詰める）の抽出器の案件原文を再現する。"""
    session = office_patch._DocxSession(raw, cell_mode="physical")
    return "\n".join(office_patch._ptext(line) for line in session.lines)


class TestDocxMergedCells:
    def test_merged_cells_keep_their_logical_columns_and_each_physical_cell_is_mapped_once(self) -> None:
        raw = _merged_table_docx()

        # 横結合の 2 列目は空セル、縦結合の継続セルは起点セルのテキストを継承して列位置をそろえる
        assert _case_document("plan.docx", raw).splitlines() == [
            "料金表",
            "[表 1]",
            "最安値保証 |  | 備考",
            "沖縄 | 3日間 | 29,800円",
            "沖縄 | 4日間 | 39,800円",
        ]
        assert _physical_docx_document(raw).splitlines()[2:] == [
            "最安値保証 | 備考",
            "沖縄 | 3日間 | 29,800円",
            "4日間 | 39,800円",
        ]
        assert _legacy_docx_document(raw).splitlines()[2:] == [
            "最安値保証 | 最安値保証 | 備考",
            "沖縄 | 3日間 | 29,800円",
            "沖縄 | 4日間 | 39,800円",
        ]
        session = office_patch._DocxSession(raw)
        mapped = [src[0] for line in session.lines for _ch, src in line if src is not None]
        okinawa = [src for line in session.lines for ch, src in line if ch == "沖"]
        # 継承した縦結合の「沖縄」も同じ物理セル（w:tc）の段落を指し、2 つの論理行が共有するセルとして記録する
        assert okinawa[0] is not None and okinawa[1] == okinawa[0]
        assert session.shared_targets == {okinawa[0][0]: 2}
        assert len(set(mapped)) == len(session.targets)

    def test_cases_extracted_before_the_logical_grid_still_align(self) -> None:
        raw = _merged_table_docx()
        physical = _physical_docx_document(raw)
        accepted = _finding_for(physical, "最安値保証", "REV-001", suggested_replacement="価格保証")

        result = office_patch.patch_office_binary(raw, ".docx", physical, [accepted])

        assert result.patched_finding_ids == ["REV-001"] and result.unmapped_finding_ids == []
        assert DocxDocument(io.BytesIO(result.patched_bytes)).tables[0].cell(0, 0).text == "価格保証"

    def test_inherited_vertical_merge_text_is_never_written_twice(self) -> None:
        raw = _merged_table_docx()
        original = _case_document("plan.docx", raw)
        inherited = _finding_for(original, "沖縄", "REV-001", occurrence=2, suggested_replacement="本島")

        result = office_patch.patch_office_binary(raw, ".docx", original, [inherited])

        # 縦結合の物理セルは 2 つの論理行が共有するため、1 行だけの修正は共有セルの衝突として書き込まない
        assert result.patched_finding_ids == [] and result.conflicted_finding_ids == ["REV-001"]
        assert result.unmapped_finding_ids == []
        assert DocxDocument(io.BytesIO(result.patched_bytes)).tables[0].cell(1, 0).text == "沖縄"

    def test_identical_fix_on_every_row_sharing_a_vertical_merge_is_written_once(self) -> None:
        raw = _merged_table_docx()
        original = _case_document("plan.docx", raw)
        first = _finding_for(original, "沖縄", "REV-001", occurrence=1, suggested_replacement="本島")
        second = _finding_for(original, "沖縄", "REV-002", occurrence=2, suggested_replacement="本島")
        differing = _finding_for(original, "沖縄", "REV-002", occurrence=2, suggested_replacement="離島")

        result = office_patch.patch_office_binary(raw, ".docx", original, [first, second])
        assert result.patched_finding_ids == ["REV-001", "REV-002"] and result.conflicted_finding_ids == []
        table = DocxDocument(io.BytesIO(result.patched_bytes)).tables[0]
        assert table.cell(1, 0).text == table.cell(2, 0).text == "本島"

        conflicted = office_patch.patch_office_binary(raw, ".docx", original, [first, differing])
        assert conflicted.patched_finding_ids == [] and conflicted.conflicted_finding_ids == ["REV-001", "REV-002"]
        assert DocxDocument(io.BytesIO(conflicted.patched_bytes)).tables[0].cell(1, 0).text == "沖縄"

    def test_merged_cell_fix_is_written_once_and_matches_text_revision(self) -> None:
        raw = _merged_table_docx()
        original = _case_document("plan.docx", raw)
        accepted = _finding_for(original, "最安値保証", "REV-001", suggested_replacement="価格保証")
        rejected = _finding_for(original, "沖縄", "REV-002", decision="rejected", suggested_replacement="本島")

        result = office_patch.patch_office_binary(raw, ".docx", original, [accepted, rejected])

        assert result.patched_finding_ids == ["REV-001"]
        assert result.conflicted_finding_ids == []
        table = DocxDocument(io.BytesIO(result.patched_bytes)).tables[0]
        assert table.cell(0, 0).text == table.cell(0, 1).text == "価格保証"
        assert table.cell(1, 0).text == table.cell(2, 0).text == "沖縄"
        _assert_matches_text_revision("plan.docx", result, original, [accepted, rejected])

    def test_legacy_duplicate_rendering_never_mutates_rejected_or_pending_alias(self) -> None:
        raw = _merged_table_docx()
        legacy = _legacy_docx_document(raw)
        accepted_first = _finding_for(legacy, "最安値保証", "REV-001", occurrence=1, suggested_replacement="価格保証")
        rejected_second = _finding_for(legacy, "最安値保証", "REV-002", occurrence=2, decision="rejected")
        accepted_vertical = _finding_for(legacy, "沖縄", "REV-003", occurrence=1, suggested_replacement="本島")
        pending_vertical = _finding_for(legacy, "沖縄", "REV-004", occurrence=2, decision="pending")
        unaliased = _finding_for(legacy, "29,800円", "REV-005", suggested_replacement="31,800円")
        findings = [accepted_first, rejected_second, accepted_vertical, pending_vertical, unaliased]

        result = office_patch.patch_office_binary(raw, ".docx", legacy, findings)

        assert result.conflicted_finding_ids == ["REV-001", "REV-003"]
        assert result.patched_finding_ids == ["REV-005"]
        assert result.unmapped_finding_ids == []
        table = DocxDocument(io.BytesIO(result.patched_bytes)).tables[0]
        assert table.cell(0, 0).text == "最安値保証"
        assert table.cell(1, 0).text == "沖縄"
        assert table.cell(1, 2).text == "31,800円"

    def test_legacy_alias_without_other_finding_is_still_conflicted(self) -> None:
        raw = _merged_table_docx()
        legacy = _legacy_docx_document(raw)
        only_second = _finding_for(legacy, "最安値保証", "REV-001", occurrence=2, suggested_replacement="価格保証")

        result = office_patch.patch_office_binary(raw, ".docx", legacy, [only_second])

        # テキスト版は 2 か所目だけを変えるが、物理セルは 1 つなので原本へは書き込まず衝突として報告する
        assert result.conflicted_finding_ids == ["REV-001"]
        assert result.patched_finding_ids == []
        assert DocxDocument(io.BytesIO(result.patched_bytes)).tables[0].cell(0, 0).text == "最安値保証"


class TestXlsxSharedStringsAndCellLimit:
    def test_shared_string_count_and_unique_count_stay_consistent_without_orphans(self) -> None:
        wb = Workbook()
        ws = wb.active
        ws["A1"] = "単独の最安値表現"
        ws["A2"] = "共有の最安値表現"
        ws["A3"] = "共有の最安値表現"
        raw = _convert_to_shared_strings(_xlsx_bytes(wb))
        original = _case_document("plan.xlsx", raw)
        single = _finding_for(original, "最安値", "REV-001", line_contains="単独", suggested_replacement="お得な")
        shared = _finding_for(original, "最安値", "REV-002", line_contains="共有", suggested_replacement="お得な")

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [single, shared])

        assert result.patched_finding_ids == ["REV-001", "REV-002"]
        with zipfile.ZipFile(io.BytesIO(result.patched_bytes)) as zf:
            sst_xml = zf.read("xl/sharedStrings.xml").decode("utf-8")
            sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        refs = [int(v) for v in re.findall(r'<c [^>]*t="s"[^>]*><v>(\d+)</v></c>', sheet_xml)]
        si_count = len(re.findall(r"<si>", sst_xml))
        count = int(re.search(r'\scount="(\d+)"', sst_xml).group(1))
        unique_count = int(re.search(r'uniqueCount="(\d+)"', sst_xml).group(1))
        assert count == len(refs) == 3
        assert unique_count == si_count == 3
        assert set(refs) == set(range(si_count)), "参照されない孤立 <si> を作らない"
        patched = load_workbook(io.BytesIO(result.patched_bytes)).active
        assert [patched["A1"].value, patched["A2"].value, patched["A3"].value] == [
            "単独のお得な表現",
            "共有のお得な表現",
            "共有の最安値表現",
        ]

    @pytest.mark.parametrize(
        ("replacement", "within_limit"),
        [("お得", True), ("お得な価格保証です", False)],
        ids=["fits-32767", "exceeds-32767"],
    )
    def test_cell_text_over_excel_limit_is_reported_unmapped_and_left_intact(
        self, replacement: str, within_limit: bool
    ) -> None:
        cell_text = "最安値" + "あ" * 32_760
        wb = Workbook()
        wb.active["A1"] = cell_text
        raw = _xlsx_bytes(wb)
        original = _case_document("plan.xlsx", raw)
        finding = _finding_for(original, "最安値", "REV-001", custom_replacement=replacement)

        result = office_patch.patch_office_binary(raw, ".xlsx", original, [finding])

        value = load_workbook(io.BytesIO(result.patched_bytes)).active["A1"].value
        if within_limit:
            assert result.patched_finding_ids == ["REV-001"]
            assert value == replacement + "あ" * 32_760
            assert len(value) <= office_patch.EXCEL_MAX_CELL_CHARS
        else:
            assert result.patched_finding_ids == []
            assert result.unmapped_finding_ids == ["REV-001"]
            assert value == cell_text


# ---------------------------------------------------------------------------
# rubber-duck 回帰: 案件＋原本の原子的作成（B3）
# ---------------------------------------------------------------------------


def _bare_case(case_id: str, owner_id: str):
    from src.workbench import ReviewCase

    return ReviewCase(
        case_id=case_id,
        owner_id=owner_id,
        domain_id="proposal_review",
        pack_version="1.0.0",
        title="原子的作成テスト",
        original_document="本文",
        revised_document="本文",
        created_at="2026-12-16T00:00:00+00:00",
        updated_at="2026-12-16T00:00:00+00:00",
    )


def _binary_row_count(db_path) -> int:
    with sqlite3.connect(db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM workbench_binaries").fetchone()[0]


def _simple_docx() -> bytes:
    doc = DocxDocument()
    doc.add_paragraph("Azure AI Foundry の導入提案です。")
    return _docx_bytes(doc)


def _use_fake_cosmos(monkeypatch, fake) -> None:
    monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
    monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: fake)


class TestAtomicCaseAndBinaryCreate:
    def test_sqlite_case_and_binary_commit_or_roll_back_together(self, monkeypatch, tmp_path) -> None:
        from src.workbench import ReviewCase

        prepared = binary_store.prepare_source_binary("case-a1", "owner-a", "plan.docx", b"PK data")
        case = _bare_case("case-a1", "owner-a")
        binary_store.apply_binary_result_to_case(case, prepared.result)
        real_insert = workbench_store.insert_case_sqlite

        def _boom(_conn, _case) -> None:
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(workbench_store, "insert_case_sqlite", _boom)
        # SQLite の障害は案件・原本とも作成せず 503（StorageUnavailableError）へ変換される
        with pytest.raises(workbench_store.StorageUnavailableError):
            binary_store.save_case_and_binary_sync(case, prepared)
        assert binary_store.load_source_binary_sync("case-a1", "owner-a") is None
        assert _binary_row_count(tmp_path / "workbench_binary_test.db") == 0

        monkeypatch.setattr(workbench_store, "insert_case_sqlite", real_insert)
        result = binary_store.save_case_and_binary_sync(case, prepared)
        assert result is not None and result.stored is True
        stored_case = workbench_store.load_case_sync("case-a1", "owner-a", ReviewCase)
        assert stored_case is not None and stored_case.has_preserved_source_binary is True
        loaded = binary_store.load_source_binary_sync("case-a1", "owner-a", expected_sha256=stored_case.source_binary_sha256)
        assert loaded is not None and loaded.payload == b"PK data"

        # create-only: 同じ case_id への再作成は既存案件・原本を上書きしない
        other = binary_store.prepare_source_binary("case-a1", "owner-b", "evil.docx", b"PK evil")
        with pytest.raises(workbench_store.StoreConflictError):
            binary_store.save_case_and_binary_sync(_bare_case("case-a1", "owner-b"), other)
        assert binary_store.load_source_binary_sync("case-a1", "owner-a").payload == b"PK data"
        assert binary_store.load_source_binary_sync("case-a1", "owner-b") is None

    @pytest.mark.asyncio
    async def test_failed_create_review_case_leaves_no_orphan_binary(self, monkeypatch, tmp_path) -> None:
        from src.workbench import create_review_case

        def _boom(_conn, _case) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(workbench_store, "insert_case_sqlite", _boom)
        raw = _simple_docx()
        with pytest.raises(workbench_store.StorageUnavailableError):
            await create_review_case(
                owner_id="owner-a",
                domain_id="proposal_review",
                title="孤児防止",
                document=_case_document("plan.docx", raw),
                source_filename="plan.docx",
                source_binary=raw,
            )
        assert _binary_row_count(tmp_path / "workbench_binary_test.db") == 0

    @pytest.mark.asyncio
    async def test_cosmos_transactional_batch_creates_both_items_atomically(self, monkeypatch) -> None:
        from src.workbench import create_review_case

        fake = _FakeCosmosContainer(batch=True)
        _use_fake_cosmos(monkeypatch, fake)
        raw = _simple_docx()
        case = await create_review_case(
            owner_id="owner-a",
            domain_id="proposal_review",
            title="Cosmos batch",
            document=_case_document("plan.docx", raw),
            source_filename="plan.docx",
            source_binary=raw,
        )

        assert fake.batch_calls == 1
        case_item = fake.items[(f"wb-{case.case_id}", "owner-a")]
        binary_item = fake.items[(f"wb-bin-{case.case_id}", "owner-a")]
        assert case_item["ttl"] == -1 and binary_item["ttl"] == -1
        assert case_item["has_preserved_source_binary"] is True
        assert base64.b64decode(str(binary_item["payload_b64"])) == raw

    @pytest.mark.asyncio
    @pytest.mark.parametrize("batch", [True, False], ids=["batch", "staged"])
    async def test_cosmos_case_create_failure_leaves_no_items(self, monkeypatch, batch: bool) -> None:
        from src.workbench import create_review_case

        fake = _FakeCosmosContainer(batch=batch, fail_case_create=True)
        _use_fake_cosmos(monkeypatch, fake)
        raw = _simple_docx()
        with pytest.raises(workbench_store.StorageUnavailableError):
            await create_review_case(
                owner_id="owner-a",
                domain_id="proposal_review",
                title="Cosmos failure",
                document=_case_document("plan.docx", raw),
                source_filename="plan.docx",
                source_binary=raw,
            )
        assert fake.items == {}
        if not batch:
            assert any(item_id.startswith("wb-bin-") for item_id in fake.deleted)

    @pytest.mark.asyncio
    async def test_cosmos_staged_create_uses_staging_ttl_then_promotes(self, monkeypatch) -> None:
        from src.workbench import create_review_case

        fake = _FakeCosmosContainer(batch=True)
        _use_fake_cosmos(monkeypatch, fake)
        monkeypatch.setattr(binary_store, "MAX_COSMOS_BATCH_BYTES", 10)
        staged_ttls: list[object] = []
        original_create = fake.create_item

        def _recording_create(body: dict[str, object]) -> dict[str, object]:
            if body.get("doc_type") == "workbench_source_binary":
                staged_ttls.append(body["ttl"])
            return original_create(body)

        fake.create_item = _recording_create
        raw = _simple_docx()
        case = await create_review_case(
            owner_id="owner-a",
            domain_id="proposal_review",
            title="Cosmos staged",
            document=_case_document("plan.docx", raw),
            source_filename="plan.docx",
            source_binary=raw,
        )

        assert fake.batch_calls == 0
        assert staged_ttls == [binary_store.COSMOS_STAGING_TTL_SECONDS]
        assert fake.items[(f"wb-bin-{case.case_id}", "owner-a")]["ttl"] == -1
        assert fake.items[(f"wb-{case.case_id}", "owner-a")]["ttl"] == -1

    @pytest.mark.asyncio
    async def test_cosmos_promotion_failure_compensates_both_items(self, monkeypatch) -> None:
        from src.workbench import create_review_case

        fake = _FakeCosmosContainer(fail_promote=True)
        _use_fake_cosmos(monkeypatch, fake)
        raw = _simple_docx()
        with pytest.raises(workbench_store.StorageUnavailableError):
            await create_review_case(
                owner_id="owner-a",
                domain_id="proposal_review",
                title="Cosmos promote failure",
                document=_case_document("plan.docx", raw),
                source_filename="plan.docx",
                source_binary=raw,
            )
        assert fake.items == {}


# ---------------------------------------------------------------------------
# rubber-duck 回帰: 承認テキストと原本 Office 成果物の一致（B1）
# ---------------------------------------------------------------------------


def _formula_and_text_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "企画"
    ws["A1"] = '="Azure AI Foundry 提案"'
    ws["B1"] = "Azure AI Foundry 構成"
    return _inject_cached_formula_value(_xlsx_bytes(wb), "A1", "Azure AI Foundry 提案", is_string=True)


class TestOfficeApprovalGate:
    OWNER = "owner-b1"

    async def _applied_case(self, raw: bytes, filename: str):
        from src.workbench import apply_case_findings, create_review_case, run_review_for_case, update_finding_decision

        case = await create_review_case(
            owner_id=self.OWNER,
            domain_id="proposal_review",
            title="B1",
            document=_case_document(filename, raw),
            source_filename=filename,
            source_binary=raw,
        )
        assert case.has_preserved_source_binary is True
        case = await run_review_for_case(case.case_id, self.OWNER)
        for finding in [f for f in case.findings if f.rule_id == "PROP-001"]:
            case = await update_finding_decision(
                case_id=case.case_id,
                owner_id=self.OWNER,
                finding_id=finding.finding_id,
                decision="accepted",
                expected_revision=case.revision,
            )
        return await apply_case_findings(case.case_id, self.OWNER, expected_revision=case.revision)

    async def _approve(self, case, **kwargs):
        from src.workbench import approve_review_case

        return await approve_review_case(
            case_id=case.case_id,
            owner_id=self.OWNER,
            approver_id="approver-1",
            approver_name="審査責任者",
            approver_auth_mode="local_demo",
            approval_comment="確認済み",
            acknowledge_open_high=True,
            expected_revision=case.revision,
            **kwargs,
        )

    @pytest.mark.asyncio
    async def test_approval_requires_ack_when_accepted_fix_is_missing_from_original(self) -> None:
        from src.workbench import CURRENT_APPROVAL_HASH_VERSION, export_case_original_office, verify_approval_chain

        case = await self._applied_case(_formula_and_text_workbook(), "plan.xlsx")
        prop = sorted((f for f in case.findings if f.rule_id == "PROP-001"), key=lambda f: f.match_start or 0)
        formula_id, text_id = prop[0].finding_id, prop[1].finding_id
        audit = case.office_patch_audit
        assert audit is not None
        assert audit.skipped_formula_finding_ids == [formula_id]
        assert audit.patched_finding_ids == [text_id]
        assert audit.source_binary_sha256 == case.source_binary_sha256 and audit.checked_at
        # テキスト版は両方を修正済み（原本 Office では数式セル側が未反映）
        assert "Azure AI Foundry" not in case.revised_document

        with pytest.raises(ValueError, match="数式セルのため未反映"):
            await self._approve(case)

        approved = await self._approve(case, acknowledge_office_exceptions=True)
        record = approved.approval_history[-1]
        assert record.hash_version == CURRENT_APPROVAL_HASH_VERSION == 4
        assert record.approved_artifact_sha256 == approved.approved_artifact_sha256 != ""
        assert record.source_binary_sha256 == approved.source_binary_sha256
        assert verify_approval_chain(approved)[0] is True

        tampered_audit = approved.model_copy(deep=True)
        tampered_audit.office_patch_audit.skipped_formula_finding_ids = []
        assert verify_approval_chain(tampered_audit)[0] is False
        tampered_binary = approved.model_copy(deep=True)
        tampered_binary.source_binary_sha256 = "0" * 64
        assert verify_approval_chain(tampered_binary)[0] is False
        downgraded = approved.model_copy(deep=True)
        downgraded.approval_history[-1].hash_version = 2
        assert verify_approval_chain(downgraded)[0] is False

        exported = await export_case_original_office(approved, self.OWNER)
        assert exported.skipped_formula_finding_ids == [formula_id]
        assert exported.patched_finding_ids == [text_id]

    @pytest.mark.asyncio
    async def test_fully_written_original_approves_without_ack(self) -> None:
        from src.workbench import verify_approval_chain

        case = await self._applied_case(_simple_docx(), "plan.docx")
        assert case.office_patch_audit is not None
        assert case.office_patch_audit.exception_finding_ids == []
        approved = await self._approve(case)
        assert approved.status == "approved"
        assert verify_approval_chain(approved)[0] is True

    @pytest.mark.asyncio
    async def test_decision_change_rereview_and_missing_audit_block_stale_approval(self) -> None:
        from src.workbench import ReviewCase, run_review_for_case, update_finding_decision

        case = await self._applied_case(_formula_and_text_workbook(), "plan.xlsx")
        assert case.office_patch_audit is not None

        reverted = await update_finding_decision(
            case_id=case.case_id,
            owner_id=self.OWNER,
            finding_id=case.findings[0].finding_id,
            decision="rejected",
            expected_revision=case.revision,
        )
        assert reverted.office_patch_audit is None

        reapplied = await self._applied_case(_formula_and_text_workbook(), "plan.xlsx")
        rereviewed = await run_review_for_case(reapplied.case_id, self.OWNER, expected_revision=reapplied.revision)
        assert rereviewed.office_patch_audit is None

        # 反映検証のない旧形式の適用済み案件は、原本 Office への反映を確認するまで承認できない
        legacy = await self._applied_case(_formula_and_text_workbook(), "plan.xlsx")
        stored = workbench_store.load_case_sync(legacy.case_id, self.OWNER, ReviewCase)
        stored.office_patch_audit = None
        stored.revision += 1
        workbench_store.save_case_sync(stored, expected_revision=legacy.revision)
        with pytest.raises(ValueError, match="反映検証が未実行"):
            await self._approve(stored, acknowledge_office_exceptions=True)

    @pytest.mark.asyncio
    async def test_legacy_v2_approval_records_still_verify(self) -> None:
        from src.workbench import (
            ApprovalRecord,
            _compute_approval_chain_hash,
            _compute_findings_sha256,
            _effective_document,
            _sha256_text,
            verify_approval_chain,
        )

        case = await self._applied_case(_simple_docx(), "plan.docx")
        fields = {
            "previous_chain_hash": "GENESIS",
            "case_id": case.case_id,
            "approved_revision": case.revision,
            "pack_version": case.pack_version,
            "approver_id": "approver-1",
            "approver_name": "旧承認者",
            "approver_auth_mode": "local_demo",
            "approval_comment": "v2",
            "original_doc_sha256": _sha256_text(case.original_document),
            "revised_doc_sha256": _sha256_text(_effective_document(case)),
            "custom_regulations_sha256": _sha256_text(case.custom_regulations),
            "findings_sha256": _compute_findings_sha256(case.findings, hash_version=2),
            "approved_at": "2026-12-16T00:00:00+00:00",
        }
        case.approval_history = [
            ApprovalRecord(approval_id="APR-V2", hash_version=2, chain_hash=_compute_approval_chain_hash(**fields), **fields)
        ]
        case.status = "approved"
        assert verify_approval_chain(case)[0] is True
        # v2 レコードは原本 Office 系フィールドを持たないため、反映検証結果の変化は v2 検証に影響しない
        case.office_patch_audit = None
        assert verify_approval_chain(case)[0] is True


# ---------------------------------------------------------------------------
# Phase 3.5: Word 変更履歴（w:del / w:ins）+ 根拠コメント出力
# ---------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _redline_parts(docx_bytes: bytes) -> tuple[Any, Any | None]:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        document = etree.fromstring(zf.read("word/document.xml"))
        comments = etree.fromstring(zf.read("word/comments.xml")) if "word/comments.xml" in zf.namelist() else None
    return document, comments


def _redline_views(docx_bytes: bytes) -> tuple[list[str], list[str]]:
    """変更履歴をすべて承諾した場合 / すべて元に戻した場合の本文段落テキスト（空段落は除く）を返す。"""
    document, _ = _redline_parts(docx_bytes)
    accepted: list[str] = []
    rejected: list[str] = []
    for paragraph in document.iter(f"{_W}p"):
        accept_parts: list[str] = []
        reject_parts: list[str] = []
        for element in paragraph.iter(f"{_W}t", f"{_W}delText", f"{_W}tab"):
            ancestors = {ancestor.tag for ancestor in element.iterancestors()}
            if f"{_W}pPr" in ancestors:
                continue
            text = "\t" if element.tag == f"{_W}tab" else (element.text or "")
            if f"{_W}del" not in ancestors:
                accept_parts.append(text)
            if f"{_W}ins" not in ancestors:
                reject_parts.append(text)
        inserted_paragraph = paragraph.find(f"{_W}pPr/{_W}rPr/{_W}ins") is not None
        if "".join(accept_parts):
            accepted.append("".join(accept_parts))
        if "".join(reject_parts) and not inserted_paragraph:
            rejected.append("".join(reject_parts))
    return accepted, rejected


def _formatted_docx_with_existing_comment() -> bytes:
    doc = DocxDocument()
    doc.add_heading("提案書", level=1)
    paragraph = doc.add_paragraph()
    paragraph.add_run("Azure AI ").bold = True
    paragraph.add_run("Foundry").font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    paragraph.add_run(" と Azure AI Foundry を比較し、推論費を必ず40%削減します。")
    noted = doc.add_paragraph("法務確認済みの段落")
    doc.add_comment(runs=[noted.runs[0]], text="法務の既存コメント", author="Legal", initials="LG")
    return _docx_bytes(doc)


class TestDocxRedline:
    def test_preserved_docx_redline_tracks_changes_with_comments_and_keeps_formatting(self) -> None:
        raw = _formatted_docx_with_existing_comment()
        original = _case_document("plan.docx", raw)
        findings = [
            _finding_for(
                original,
                "Azure AI Foundry",
                "REV-001",
                occurrence=1,
                title="旧製品名",
                evidence_citation="提案レビュー基準 §1.1",
                suggested_replacement="Microsoft Foundry",
                reviewer_comment="正式名称へ統一",
            ),
            _finding_for(original, "Azure AI Foundry", "REV-002", occurrence=2, delete_match=True),
            _finding_for(original, "推論費を必ず40%削減します", "REV-003"),
            _finding_for(original, "法務確認済み", "REV-004", decision="rejected", suggested_replacement="X"),
            _make_finding("REV-005", suggested_replacement="■ 配備リージョン: Japan East"),
        ]

        result = office_patch.patch_docx_redline(
            raw, original, findings, author="審査責任者 佐藤", timestamp_iso="2026-12-16T21:00:00+09:00"
        )

        assert result.patched_finding_ids == ["REV-001", "REV-002", "REV-003", "REV-005"]
        assert result.conflicted_finding_ids == result.unmapped_finding_ids == []
        assert result.appended_notes == 1
        revised, _, _ = apply_accepted_findings_to_document(original, findings)
        accepted, rejected = _redline_views(result.patched_bytes)
        assert accepted[:3] == revised.splitlines()[:3]
        assert accepted[3:] == ["審査追記・確認済み事項", "[REV-005] ■ 配備リージョン: Japan East"]
        assert rejected == original.splitlines()

        document, comments = _redline_parts(result.patched_bytes)
        revisions = [el for el in document.iter() if el.tag in {f"{_W}del", f"{_W}ins"}]
        assert {(el.get(f"{_W}author"), el.get(f"{_W}date")) for el in revisions} == {("審査責任者 佐藤", "2026-12-16T12:00:00Z")}
        deleted_runs = [el.getparent() for el in document.iter(f"{_W}delText")]
        assert ["".join(t.text for t in run.iter(f"{_W}delText")) for run in deleted_runs] == [
            "Azure AI ",
            "Foundry",
            "Azure AI Foundry",
        ]
        assert deleted_runs[0].find(f"{_W}rPr/{_W}b") is not None
        assert deleted_runs[1].find(f"{_W}rPr/{_W}color").get(f"{_W}val") == "C00000"
        replacement_run = next(t.getparent() for t in document.iter(f"{_W}t") if t.text == "Microsoft Foundry")
        assert replacement_run.getparent().tag == f"{_W}ins"
        assert replacement_run.find(f"{_W}rPr/{_W}b") is not None

        # 既存コメントは保持し、新規コメントは重複しない ID で追記する（変更履歴 ID とも衝突しない）
        assert comments is not None
        by_id = {c.get(f"{_W}id"): "".join(t.text or "" for t in c.iter(f"{_W}t")) for c in comments.iter(f"{_W}comment")}
        assert by_id["0"] == "法務の既存コメント"
        assert len(by_id) == 5
        assert "[REV-001] 旧製品名 / 根拠: 提案レビュー基準 §1.1 / コメント: 正式名称へ統一" in by_id.values()
        assert not any("REV-004" in text for text in by_id.values())
        revision_ids = [el.get(f"{_W}id") for el in revisions]
        assert len(revision_ids) == len(set(revision_ids))
        assert not set(revision_ids) & set(by_id)
        for comment_id in set(by_id) - {"0"}:
            for marker in ("commentRangeStart", "commentRangeEnd", "commentReference"):
                assert document.find(f".//{_W}{marker}[@{_W}id='{comment_id}']") is not None, (comment_id, marker)

        reopened = DocxDocument(io.BytesIO(result.patched_bytes))
        assert reopened.paragraphs[0].style.name == "Heading 1"

    def test_non_text_element_inside_span_is_reported_unmapped_instead_of_deleted(self) -> None:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        doc = DocxDocument()
        paragraph = doc.add_paragraph()
        paragraph.add_run("Azure AI ")
        symbol_run = paragraph.add_run()
        symbol_run._r.append(OxmlElement("w:sym", attrs={qn("w:font"): "Wingdings", qn("w:char"): "F04A"}))
        paragraph.add_run("Foundry の構成")
        raw = _docx_bytes(doc)
        original = _case_document("symbol.docx", raw)
        assert original == "Azure AI Foundry の構成"

        finding = _finding_for(original, "Azure AI Foundry", "REV-001", suggested_replacement="Microsoft Foundry")
        result = office_patch.patch_docx_redline(raw, original, [finding])

        assert result.unmapped_finding_ids == ["REV-001"]
        assert result.patched_finding_ids == []
        document, comments = _redline_parts(result.patched_bytes)
        assert document.find(f".//{_W}sym") is not None
        assert document.find(f".//{_W}del") is None and comments is None

    def test_generated_text_redline_for_case_without_original_docx(self) -> None:
        from src.workbench import ReviewCase

        original = "# 企画書\n\n\t旧名称 Azure AI Foundry を採用\n価格は 1,000円（税別）"
        findings = [
            _finding_for(original, "Azure AI Foundry", "REV-001", suggested_replacement="Microsoft Foundry", evidence_citation="提案レビュー基準 §1.1"),
            _finding_for(original, "1,000円（税別）", "REV-002", custom_replacement="1,100円（税込）"),
            _finding_for(original, "企画書", "REV-003", decision="pending", suggested_replacement="企画"),
        ]
        case = ReviewCase(
            case_id="case-redline",
            owner_id="owner-r",
            domain_id="proposal_review",
            pack_version="1.0.0",
            title="テキスト案件",
            original_document=original,
            revised_document=original,
            findings=findings,
            created_at="2026-12-16T00:00:00+00:00",
            updated_at="2026-12-16T00:00:00+00:00",
        )

        payload = office_patch.build_text_docx_redline(case, timestamp_iso="2026-12-16T00:00:00+00:00")

        revised, _, _ = apply_accepted_findings_to_document(original, findings)
        accepted, rejected = _redline_views(payload)
        assert accepted[0] == "テキスト案件（Word 変更履歴付き修正案）"
        assert accepted[2:] == [line for line in revised.splitlines() if line]
        assert rejected[2:] == [line for line in original.splitlines() if line]
        document, comments = _redline_parts(payload)
        assert {el.get(f"{_W}author") for el in document.iter(f"{_W}ins")} == {office_patch.DEFAULT_REDLINE_AUTHOR}
        comment_texts = ["".join(t.text or "" for t in c.iter(f"{_W}t")) for c in comments.iter(f"{_W}comment")]
        assert len(comment_texts) == 2
        assert any("[REV-001]" in text and "提案レビュー基準 §1.1" in text for text in comment_texts)
