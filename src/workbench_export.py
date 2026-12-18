"""ワークベンチ案件の Office / Markdown エクスポート（.xlsx / .docx / .pptx / .md）。

- Excel (.xlsx): 審査サマリ / 指摘対応表 / 修正後原稿（行分割）/ 差分（行分割）/ 承認監査ハッシュ
- Word  (.docx): 修正版原稿 / 指摘・採否監査記録 / 参照根拠 / 承認ハッシュ検証記録
- PowerPoint (.pptx): 審査会議・稟議提出用の 4〜5 枚サマリスライド
- Markdown (.md): プレーンテキスト審査レポート
"""

from __future__ import annotations

import io
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.domain_packs import DomainPack
    from src.workbench import ReviewCase

MAX_EXCEL_CELL_CHARS = 30_000
_PPTX_EVIDENCE_INLINE_MAX = 6
_PPTX_EVIDENCE_PER_PAGE = 12
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0c\x0e-\x1f\x7f\ufffe\uffff]")

_DECISION_LABELS = {"pending": "未対応", "accepted": "採用", "rejected": "却下"}
_SEVERITY_LABELS = {"high": "高 (High)", "medium": "中 (Medium)", "low": "低 (Low)"}
_STATE_LABELS = {
    "grounded": "外部根拠参照済",
    "custom_regulation": "顧客持ち込み規程",
    "deterministic": "Pack 決定的ルール",
    "llm_contextual": "Foundry AI 文脈補助（要人確認）",
    "fallback": "ローカル規程フォールバック",
}


def _clean_xml(value: str) -> str:
    """XML/OOXML 非互換制御文字（PPTX の \\x0b 含む）を出力時にも二重防御で除去する。"""
    if not value:
        return value
    return _XML_ILLEGAL_RE.sub("", value.replace("\x0b", "\n").replace("\r\n", "\n").replace("\r", "\n"))


def _safe_excel_text(value: object) -> object:
    """XML 制御文字除去 + Excel 数式インジェクション防御（先頭 =/+/-/@/TAB を安全化）。"""
    if not isinstance(value, str):
        return value
    cleaned = _clean_xml(value)
    if not cleaned:
        return cleaned
    if cleaned[0] in ("=", "+", "-", "@", "\t"):
        return "'" + cleaned
    return cleaned


def _write_excel_literal_cell(ws, row: int, col: int, value: object, *, preserve_diff_prefix: bool = False):
    """セル値を安全に書き込む。diff 行は quotePrefix + data_type='s' で見た目の余分な ' を避けつつ数式化を禁止。"""
    if isinstance(value, str):
        cleaned = _clean_xml(value)
        if preserve_diff_prefix and cleaned and cleaned[0] in ("+", "-"):
            cell = ws.cell(row=row, column=col, value=cleaned)
            cell.data_type = "s"
            cell.quotePrefix = True
            return cell
        return ws.cell(row=row, column=col, value=_safe_excel_text(cleaned))
    return ws.cell(row=row, column=col, value=value)


def _escape_md_cell(value: str) -> str:
    """Markdown テーブルのセルを崩すパイプ・改行をエスケープする。"""
    return _clean_xml(value).replace("|", "\\|").replace("\n", " ")


def _chunk_text_lines(text: str, max_chars: int = MAX_EXCEL_CELL_CHARS) -> list[str]:
    """Excel 1セル上限 (32,767文字) を超えないよう行単位・チャンク単位へ安全分割する。"""
    if not text:
        return [""]
    chunks: list[str] = []
    for line in text.splitlines():
        if len(line) <= max_chars:
            chunks.append(line)
        else:
            for i in range(0, len(line), max_chars):
                chunks.append(line[i : i + max_chars])
    return chunks or [""]


def _office_patch_audit_text(case: ReviewCase) -> str | None:
    """原本 Office への反映検証結果の 1 行要約（原本を保管していない案件は None）。"""
    if not case.has_preserved_source_binary:
        return None
    audit = case.office_patch_audit
    if audit is None:
        return "未検証（局所適用の実行時に原本 Office への反映可否を検証します）"
    exceptions = audit.exception_finding_ids
    summary = (
        f"反映 {len(audit.patched_finding_ids)} 件 / 数式セル未反映 {len(audit.skipped_formula_finding_ids)} 件 / "
        f"対応付け不能 {len(audit.unmapped_finding_ids)} 件 / 衝突 {len(audit.conflicted_finding_ids)} 件"
    )
    if exceptions:
        summary += f"（原本未反映: {', '.join(exceptions[:8])}{' ほか' if len(exceptions) > 8 else ''}）"
    if audit.note:
        summary += f" / {audit.note}"
    return summary


def _manual_check_rule_count(case: ReviewCase) -> int:
    """手動確認が必要な持ち込み規程の条項数（チェックリストの記録上限で省略した条項も含める）。"""
    if case.coverage is not None and case.coverage.custom_rule_manual_count:
        return case.coverage.custom_rule_manual_count
    return len(case.unverified_custom_rules)


def _evidence_line(src: object) -> str:
    """根拠ソース 1 件の要約（判定反映の有無を必ず明示する）。"""
    state = getattr(src, "state", "")
    used = "判定に反映" if getattr(src, "used_in_verdict", False) else "参考のみ（判定に未反映）"
    return f"• [{_STATE_LABELS.get(state, state)}] {str(getattr(src, 'title', ''))[:64]} — {used}"


def export_case_xlsx(case: ReviewCase, pack: DomainPack | None) -> bytes:
    """指摘対応表・修正原稿・承認監査ハッシュを含む Excel (.xlsx) を生成する。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from src.workbench import verify_approval_chain

    wb = Workbook()
    chain_ok, chain_msg = verify_approval_chain(case)

    # Sheet 1: 審査サマリ
    ws_sum = wb.active
    ws_sum.title = "審査サマリ"
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    bold_font = Font(bold=True)

    high_cnt = sum(1 for f in case.findings if f.severity == "high")
    med_cnt = sum(1 for f in case.findings if f.severity == "medium")
    low_cnt = sum(1 for f in case.findings if f.severity == "low")
    acc_cnt = sum(1 for f in case.findings if f.decision == "accepted")
    rej_cnt = sum(1 for f in case.findings if f.decision == "rejected")
    pen_cnt = sum(1 for f in case.findings if f.decision == "pending")
    active_approval = next((a for a in reversed(case.approval_history) if a.valid), None)

    summary_rows: list[tuple[str, object]] = [
        ("項目", "値"),
        ("案件ID", case.case_id),
        ("案件リビジョン", case.revision),
        ("案件タイトル", case.title),
        ("Domain Pack", f"{pack.name} ({case.domain_id} v{case.pack_version})" if pack else case.domain_id),
        ("元ファイル名", case.source_filename or "テキスト入力"),
        ("ステータス", case.status),
        ("作成日時 (UTC)", case.created_at),
        ("更新日時 (UTC)", case.updated_at),
        ("指摘総数", len(case.findings)),
        ("重大度内訳", f"高: {high_cnt} / 中: {med_cnt} / 低: {low_cnt}"),
        ("採否内訳", f"採用: {acc_cnt} / 却下: {rej_cnt} / 未対応: {pen_cnt}"),
        ("未自動判定の持ち込み規程数", _manual_check_rule_count(case)),
        (
            "最新承認状態",
            f"承認済 ({active_approval.approver_name} / rev.{active_approval.approved_revision} / {active_approval.approved_at})"
            if active_approval
            else ("承認失効済（変更により再承認が必要）" if case.approval_history else "未承認"),
        ),
        ("監査ハッシュチェーン検証", f"{'OK' if chain_ok else 'NG'} ({chain_msg})"),
    ]
    if case.apply_audit:
        summary_rows.append(
            (
                "局所パッチ監査",
                f"元行数 {case.apply_audit.total_original_lines} / 変更行 {case.apply_audit.changed_lines} / "
                f"無改変保持行 {case.apply_audit.unchanged_lines} / 衝突未適用 {len(case.apply_audit.conflicted_finding_ids)} / "
                f"追記 {case.apply_audit.appended_notes}",
            )
        )
    office_audit_text = _office_patch_audit_text(case)
    if office_audit_text:
        summary_rows.append(("原本 Office 反映検証", office_audit_text))

    for r_idx, (k, v) in enumerate(summary_rows, 1):
        ws_sum.cell(row=r_idx, column=1, value=_safe_excel_text(k))
        ws_sum.cell(row=r_idx, column=2, value=_safe_excel_text(v))
        if r_idx == 1:
            ws_sum.cell(row=r_idx, column=1).fill = header_fill
            ws_sum.cell(row=r_idx, column=1).font = header_font
            ws_sum.cell(row=r_idx, column=2).fill = header_fill
            ws_sum.cell(row=r_idx, column=2).font = header_font
        else:
            ws_sum.cell(row=r_idx, column=1).font = bold_font

    ws_sum.column_dimensions["A"].width = 28
    ws_sum.column_dimensions["B"].width = 78

    # Sheet 2: 指摘対応表
    ws_find = wb.create_sheet(title="指摘対応表")
    columns = [
        ("指摘ID", 12),
        ("重大度", 14),
        ("カテゴリ", 24),
        ("対象箇所", 24),
        ("該当抜粋", 28),
        ("指摘内容", 44),
        ("根拠・条項", 34),
        ("参照状態", 24),
        ("根拠確認要否", 14),
        ("修正案・ガイド", 40),
        ("採否", 12),
        ("担当者コメント", 28),
        ("採用テキスト", 32),
    ]
    for c_idx, (col_name, width) in enumerate(columns, 1):
        cell = ws_find.cell(row=1, column=c_idx, value=col_name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws_find.column_dimensions[cell.column_letter].width = width

    sev_fills = {
        "high": PatternFill(start_color="FDE8E8", end_color="FDE8E8", fill_type="solid"),
        "medium": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
        "low": PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid"),
    }

    for r_idx, f in enumerate(case.findings, 2):
        chosen_text = (f.custom_replacement or f.suggested_replacement or "") if f.decision == "accepted" else ""
        values = [
            f.finding_id,
            _SEVERITY_LABELS.get(f.severity, f.severity),
            f.category,
            f.location,
            f.original_excerpt,
            f.issue,
            f.evidence_citation,
            _STATE_LABELS.get(f.evidence_state, f.evidence_state),
            "要確認" if f.requires_evidence else "不要",
            f.suggested_replacement or f.suggested_guidance,
            _DECISION_LABELS.get(f.decision, f.decision),
            f.reviewer_comment,
            chosen_text,
        ]
        for c_idx, val in enumerate(values, 1):
            cell = ws_find.cell(row=r_idx, column=c_idx, value=_safe_excel_text(val))
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if c_idx == 2 and f.severity in sev_fills:
                cell.fill = sev_fills[f.severity]

    ws_find.auto_filter.ref = f"A1:M{max(len(case.findings) + 1, 2)}"
    ws_find.freeze_panes = "A2"

    # Sheet 3: 修正後原稿（行分割で 32,767 文字上限欠落を完全回避・全削除後の空文字も正確に反映）
    ws_doc = wb.create_sheet(title="修正後原稿")
    ws_doc.cell(row=1, column=1, value="行").font = header_font
    ws_doc.cell(row=1, column=1).fill = header_fill
    ws_doc.cell(row=1, column=2, value="修正後テキスト").font = header_font
    ws_doc.cell(row=1, column=2).fill = header_fill
    from src.workbench import _effective_document

    for idx, chunk in enumerate(_chunk_text_lines(_effective_document(case)), 2):
        ws_doc.cell(row=idx, column=1, value=idx - 1)
        ws_doc.cell(row=idx, column=2, value=_safe_excel_text(chunk)).alignment = Alignment(
            vertical="top", wrap_text=True
        )
    ws_doc.column_dimensions["A"].width = 8
    ws_doc.column_dimensions["B"].width = 100

    # Sheet 4: ユニファイド差分
    ws_diff = wb.create_sheet(title="差分")
    ws_diff.cell(row=1, column=1, value="行").font = header_font
    ws_diff.cell(row=1, column=1).fill = header_fill
    ws_diff.cell(row=1, column=2, value="ユニファイド差分").font = header_font
    ws_diff.cell(row=1, column=2).fill = header_fill
    for idx, chunk in enumerate(_chunk_text_lines(case.last_diff or "（未適用）"), 2):
        ws_diff.cell(row=idx, column=1, value=idx - 1)
        _write_excel_literal_cell(ws_diff, idx, 2, chunk, preserve_diff_prefix=True).alignment = Alignment(
            vertical="top", wrap_text=True
        )
    ws_diff.column_dimensions["A"].width = 8
    ws_diff.column_dimensions["B"].width = 100

    # Sheet 5: 承認監査ハッシュログ（外部検証できるよう全ハッシュ入力フィールドを省略せず出力）
    ws_appr = wb.create_sheet(title="承認監査ログ")
    appr_cols = [
        ("承認ID", 16),
        ("対象Rev", 10),
        ("Pack版", 12),
        ("有効状態", 12),
        ("承認者ID", 28),
        ("承認者", 24),
        ("認証方式", 14),
        ("承認日時 (UTC)", 22),
        ("承認コメント", 30),
        ("失効理由", 30),
        ("原文 SHA-256", 66),
        ("修正版 SHA-256", 66),
        ("持ち込み規程 SHA-256", 66),
        ("指摘・採否 SHA-256", 66),
        ("前段チェーン SHA-256", 66),
        ("チェーン SHA-256", 66),
    ]
    for c_idx, (col_name, width) in enumerate(appr_cols, 1):
        cell = ws_appr.cell(row=1, column=c_idx, value=col_name)
        cell.fill = header_fill
        cell.font = header_font
        ws_appr.column_dimensions[cell.column_letter].width = width
    for r_idx, rec in enumerate(case.approval_history, 2):
        row_vals = [
            rec.approval_id,
            rec.approved_revision,
            rec.pack_version or case.pack_version,
            "有効" if rec.valid else "失効済",
            rec.approver_id,
            rec.approver_name,
            rec.approver_auth_mode,
            rec.approved_at,
            rec.approval_comment or "-",
            rec.invalidated_reason or "-",
            rec.original_doc_sha256,
            rec.revised_doc_sha256,
            rec.custom_regulations_sha256,
            rec.findings_sha256,
            rec.previous_chain_hash,
            rec.chain_hash,
        ]
        for c_idx, val in enumerate(row_vals, 1):
            ws_appr.cell(row=r_idx, column=c_idx, value=_safe_excel_text(val)).alignment = Alignment(
                vertical="top", wrap_text=True
            )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_case_docx(case: ReviewCase, pack: DomainPack | None) -> bytes:
    """修正版原稿＋審査記録＋承認ハッシュ記録 Word (.docx) を生成する。"""
    from docx import Document

    from src.workbench import verify_approval_chain

    doc = Document()
    doc.add_heading(_clean_xml(f"審査記録・修正版原稿: {case.title}"), level=0)

    chain_ok, chain_msg = verify_approval_chain(case)
    meta_rows = [
        ("案件ID / リビジョン", f"{case.case_id} (rev.{case.revision})"),
        ("Domain Pack", f"{pack.name} ({case.domain_id} v{case.pack_version})" if pack else case.domain_id),
        ("ステータス", case.status),
        ("更新日時 (UTC)", case.updated_at),
        ("指摘件数 / 採用件数", f"{len(case.findings)} 件 / {sum(1 for f in case.findings if f.decision == 'accepted')} 件"),
        ("整合性ハッシュ検証", f"{'OK' if chain_ok else 'NG'} ({chain_msg})"),
    ]
    office_audit_text = _office_patch_audit_text(case)
    if office_audit_text:
        meta_rows.append(("原本 Office 反映検証", office_audit_text))
    meta_table = doc.add_table(rows=len(meta_rows), cols=2)
    meta_table.style = "Table Grid"
    for i, (k, v) in enumerate(meta_rows):
        meta_table.rows[i].cells[0].text = _clean_xml(k)
        meta_table.rows[i].cells[1].text = _clean_xml(v)

    doc.add_heading("1. 修正後原稿", level=1)
    from src.workbench import _effective_document

    body_text = _clean_xml(_effective_document(case))
    for line in body_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:], level=3)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:], level=2)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:], level=2)
        elif stripped.startswith("- "):
            doc.add_paragraph(stripped[2:], style="List Bullet")
        else:
            doc.add_paragraph(stripped)

    doc.add_heading("2. 審査指摘・採否監査記録", level=1)
    if case.findings:
        table = doc.add_table(rows=len(case.findings) + 1, cols=6)
        table.style = "Table Grid"
        headers = ["ID", "重大度", "対象箇所", "指摘・根拠", "採否", "担当者コメント / 反映内容"]
        for c_idx, h in enumerate(headers):
            table.rows[0].cells[c_idx].text = h
        for r_idx, f in enumerate(case.findings, 1):
            row_cells = table.rows[r_idx].cells
            row_cells[0].text = _clean_xml(f.finding_id)
            row_cells[1].text = _clean_xml(_SEVERITY_LABELS.get(f.severity, f.severity))
            row_cells[2].text = _clean_xml(f.location)
            row_cells[3].text = _clean_xml(f"{f.title}\n{f.issue}\n[根拠] {f.evidence_citation}")
            row_cells[4].text = _clean_xml(_DECISION_LABELS.get(f.decision, f.decision))
            applied_str = (f.custom_replacement or f.suggested_replacement or "") if f.decision == "accepted" else ""
            row_cells[5].text = _clean_xml("\n".join(p for p in [f.reviewer_comment, applied_str] if p) or "-")
    else:
        doc.add_paragraph("指摘事項はありません。")

    doc.add_heading("3. 判定前に参照した根拠ソース", level=1)
    from src.workbench import visible_evidence_sources

    for src in visible_evidence_sources(case.evidence_sources):
        used = "判定に反映" if src.used_in_verdict else "参考のみ（判定に未反映）"
        doc.add_paragraph(
            _clean_xml(f"[{_STATE_LABELS.get(src.state, src.state)}・{used}] {src.title}: {src.excerpt[:200]}"),
            style="List Bullet",
        )

    doc.add_heading("4. 本人確認付き承認・整合性ハッシュ記録", level=1)
    if case.approval_history:
        for rec in case.approval_history:
            state_txt = "有効" if rec.valid else f"失効済（{rec.invalidated_reason or '後続変更により失効'}）"
            comment_part = f" | コメント: {rec.approval_comment}" if rec.approval_comment else ""
            doc.add_paragraph(
                _clean_xml(
                    f"[{rec.approval_id}] rev.{rec.approved_revision} | {state_txt} | 承認者: {rec.approver_name} "
                    f"({rec.approver_auth_mode}) | {rec.approved_at}{comment_part} | chain_sha256: {rec.chain_hash}"
                ),
                style="List Bullet",
            )
    else:
        doc.add_paragraph("承認記録はまだありません（審査担当者の最終承認後に記録されます）。")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_case_pptx(case: ReviewCase, pack: DomainPack | None) -> bytes:
    """稟議・審査報告用の PowerPoint (.pptx) スライドデッキ（4枚 + 根拠ソース超過時の続きスライド）を生成する。"""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    from src.workbench import verify_approval_chain

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    navy = RGBColor(0x0F, 0x2C, 0x59)
    teal = RGBColor(0x0E, 0x74, 0x90)
    ink = RGBColor(0x1E, 0x29, 0x3B)
    muted = RGBColor(0x47, 0x55, 0x69)
    surface = RGBColor(0xF8, 0xFA, 0xFC)
    white = RGBColor(0xFF, 0xFF, 0xFF)
    rose = RGBColor(0xBE, 0x12, 0x3C)
    emerald = RGBColor(0x04, 0x78, 0x57)

    pack_label = f"{pack.name} ({case.domain_id} v{case.pack_version})" if pack else case.domain_id
    high_cnt = sum(1 for f in case.findings if f.severity == "high")
    acc_cnt = sum(1 for f in case.findings if f.decision == "accepted")
    rej_cnt = sum(1 for f in case.findings if f.decision == "rejected")
    pen_cnt = sum(1 for f in case.findings if f.decision == "pending")
    chain_ok, chain_msg = verify_approval_chain(case)

    def _add_header(slide, title_text: str, sub_text: str) -> None:
        bar = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(13.333), Inches(0.12))
        bar.fill.solid()
        bar.fill.fore_color.rgb = teal
        bar.line.fill.background()

        tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.28), Inches(12.1), Inches(0.95))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title_text
        p.font.size = Pt(24)
        p.font.bold = True
        p.font.color.rgb = navy
        p2 = tf.add_paragraph()
        p2.text = sub_text
        p2.font.size = Pt(14)
        p2.font.color.rgb = muted

    # --- Slide 1: 表紙 & エグゼクティブサマリ ---
    s1 = prs.slides.add_slide(blank)
    _add_header(s1, f"事前審査・修正結果レポート：{case.title[:48]}", f"Domain Pack: {pack_label} | 案件ID: {case.case_id} (rev.{case.revision})")

    kpi_items = [
        ("検出指摘総数", f"{len(case.findings)} 件", navy, 22),
        ("重大指摘 (High)", f"{high_cnt} 件", rose if high_cnt > 0 else emerald, 22),
        ("採用 / 却下 / 未対応", f"{acc_cnt} / {rej_cnt} / {pen_cnt}", teal, 20),
        (
            "局所パッチ保持",
            f"無改変 {case.apply_audit.unchanged_lines}行 / 変更 {case.apply_audit.changed_lines}行"
            if case.apply_audit
            else "未適用",
            emerald,
            16,
        ),
    ]
    for idx, (label, val, color, val_pt) in enumerate(kpi_items):
        left = Inches(0.6 + idx * 3.08)
        card = s1.shapes.add_shape(1, left, Inches(1.55), Inches(2.88), Inches(1.65))
        card.fill.solid()
        card.fill.fore_color.rgb = surface
        card.line.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
        tf = card.text_frame
        tf.word_wrap = True
        p1 = tf.paragraphs[0]
        p1.text = _clean_xml(label)
        p1.font.size = Pt(14)
        p1.font.color.rgb = muted
        p2 = tf.add_paragraph()
        p2.text = _clean_xml(val)
        p2.font.size = Pt(val_pt)
        p2.font.bold = True
        p2.font.color.rgb = color

    # 根拠ソース & 承認サマリ
    box = s1.shapes.add_textbox(Inches(0.6), Inches(3.55), Inches(12.1), Inches(3.4))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "参照した根拠ソースおよび監査ステータス"
    p.font.size = Pt(16)
    p.font.bold = True
    p.font.color.rgb = navy
    # 根拠ソースは 6 件まで本スライドへ全件記載し、超過分は黙って省略せず続きスライドへ送る
    from src.workbench import visible_evidence_sources

    evidence = visible_evidence_sources(case.evidence_sources)
    inline_evidence = evidence if len(evidence) <= _PPTX_EVIDENCE_INLINE_MAX else evidence[: _PPTX_EVIDENCE_INLINE_MAX - 1]
    overflow_evidence = evidence[len(inline_evidence) :]
    for src in inline_evidence:
        sp = tf.add_paragraph()
        sp.text = _clean_xml(_evidence_line(src))
        sp.font.size = Pt(12)
        sp.font.color.rgb = ink
    if overflow_evidence:
        op = tf.add_paragraph()
        op.text = f"• ほか {len(overflow_evidence)} 件の根拠ソースは「参照根拠ソース一覧（続き）」スライドに記載"
        op.font.size = Pt(12)
        op.font.color.rgb = muted
    office_audit_text = _office_patch_audit_text(case)
    if office_audit_text:
        op2 = tf.add_paragraph()
        op2.text = _clean_xml(f"• 原本 Office 反映検証: {office_audit_text}")[:180]
        op2.font.size = Pt(12)
        op2.font.color.rgb = rose if case.office_patch_audit and case.office_patch_audit.exception_finding_ids else ink
    ap = tf.add_paragraph()
    active_appr = next((a for a in reversed(case.approval_history) if a.valid), None)
    ap.text = _clean_xml(
        f"• 承認記録: 承認済 ({active_appr.approver_name} / rev.{active_appr.approved_revision} / {active_appr.approved_at}) | 整合性検証: {'OK' if chain_ok else 'NG'}"
        if active_appr
        else f"• 承認記録: 未承認または失効中（ステータス: {case.status} / 整合性検証: {chain_msg}）"
    )
    ap.font.size = Pt(14)
    ap.font.bold = True
    ap.font.color.rgb = emerald if active_appr and chain_ok else rose

    # --- Slide 2: 主要指摘・根拠一覧（上位 6 件に絞り枠はみ出しを防止） ---
    s2 = prs.slides.add_slide(blank)
    _add_header(s2, "根拠付き指摘事項と採否結果（上位項目）", f"全 {len(case.findings)} 件のうち重大度順に最大 6 件を記載（全件は同封の Excel 指摘対応表を参照）")
    shown = case.findings[:6]
    rows_cnt = max(len(shown) + 1, 2)
    table_shape = s2.shapes.add_table(rows_cnt, 5, Inches(0.6), Inches(1.45), Inches(12.1), Inches(5.3))
    tbl = table_shape.table
    col_widths = [Inches(1.1), Inches(1.1), Inches(3.6), Inches(4.9), Inches(1.4)]
    for i, w in enumerate(col_widths):
        tbl.columns[i].width = w
    headers = ["ID", "重大度", "指摘タイトル / 箇所", "根拠・ガイド", "採否"]
    for i, h in enumerate(headers):
        cell = tbl.cell(0, i)
        cell.fill.solid()
        cell.fill.fore_color.rgb = navy
        p = cell.text_frame.paragraphs[0]
        p.text = h
        p.font.size = Pt(12)
        p.font.bold = True
        p.font.color.rgb = white

    for r_idx, f in enumerate(shown, 1):
        vals = [
            f.finding_id,
            f.severity.upper(),
            f"{f.title[:28]}\n({f.location[:24]})",
            f"{f.evidence_citation[:38]}\n{f.suggested_guidance[:44]}",
            _DECISION_LABELS.get(f.decision, f.decision),
        ]
        for c_idx, val in enumerate(vals):
            cell = tbl.cell(r_idx, c_idx)
            p = cell.text_frame.paragraphs[0]
            p.text = _clean_xml(val)
            p.font.size = Pt(12)
            p.font.color.rgb = ink

    # --- Slide 3: 局所差分ハイライト（16行・84字上限で確実収容） ---
    s3 = prs.slides.add_slide(blank)
    _add_header(s3, "局所パッチ差分（非対象箇所の無改変保持）", "全文再生成を行わず、担当者が採用した箇所のみを文字範囲指定で反映")
    diff_box = s3.shapes.add_shape(1, Inches(0.6), Inches(1.45), Inches(12.1), Inches(5.4))
    diff_box.fill.solid()
    diff_box.fill.fore_color.rgb = surface
    diff_box.line.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
    dtf = diff_box.text_frame
    dtf.word_wrap = True
    diff_lines = _clean_xml(case.last_diff or "（まだ採用項目の局所反映が実行されていません）").splitlines()[:16]
    for i, line in enumerate(diff_lines):
        dp = dtf.paragraphs[0] if i == 0 else dtf.add_paragraph()
        dp.text = line[:84] + ("…" if len(line) > 84 else "")
        dp.font.size = Pt(12)
        if line.startswith("+") and not line.startswith("+++"):
            dp.font.color.rgb = emerald
        elif line.startswith("-") and not line.startswith("---"):
            dp.font.color.rgb = rose
        else:
            dp.font.color.rgb = ink

    # --- Slide 4: 承認監査ログ・次アクション ---
    s4 = prs.slides.add_slide(blank)
    _add_header(s4, "承認監査ハッシュ記録と今後のアクション", "変更発生時は既存承認が自動失効し、再承認を要求する責任分界設計")
    abox = s4.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(12.1), Inches(5.3))
    atf = abox.text_frame
    atf.word_wrap = True
    ap0 = atf.paragraphs[0]
    ap0.text = _clean_xml(f"整合性ハッシュ検証結果: {'正常 (SHA-256 整合性 OK)' if chain_ok else '不整合検出'} — {chain_msg}")
    ap0.font.size = Pt(16)
    ap0.font.bold = True
    ap0.font.color.rgb = emerald if chain_ok else rose

    if case.approval_history:
        for rec in case.approval_history[-5:]:
            rp = atf.add_paragraph()
            st = "有効" if rec.valid else f"失効 ({rec.invalidated_reason or '変更により失効'})"
            rp.text = _clean_xml(
                f"• [{rec.approval_id}] rev.{rec.approved_revision} | {st} | 承認者: {rec.approver_name} "
                f"({rec.approver_auth_mode}) | {rec.approved_at} | hash: {rec.chain_hash[:20]}..."
            )
            rp.font.size = Pt(14)
            rp.font.color.rgb = ink
    else:
        rp = atf.add_paragraph()
        rp.text = "• 承認履歴はまだ登録されていません。未対応の重大指摘を確認後、責任者による承認を実行してください。"
        rp.font.size = Pt(14)
        rp.font.color.rgb = muted

    if case.unverified_custom_rules:
        up = atf.add_paragraph()
        up.text = f"• 自動判定対象外の持ち込み規程（手動確認必須）: {_manual_check_rule_count(case)} 件"
        up.font.size = Pt(14)
        up.font.bold = True
        up.font.color.rgb = rose

    # --- 続きスライド: 本スライドに収まらなかった根拠ソース（1 枚 12 件で改ページ） ---
    for page_start in range(0, len(overflow_evidence), _PPTX_EVIDENCE_PER_PAGE):
        page = overflow_evidence[page_start : page_start + _PPTX_EVIDENCE_PER_PAGE]
        sx = prs.slides.add_slide(blank)
        _add_header(
            sx,
            "参照根拠ソース一覧（続き）",
            f"全 {len(evidence)} 件中 {len(inline_evidence) + page_start + 1}〜{len(inline_evidence) + page_start + len(page)} 件目（判定反映の有無を併記）",
        )
        ebox = sx.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(12.1), Inches(5.3))
        etf = ebox.text_frame
        etf.word_wrap = True
        for i, src in enumerate(page):
            ep = etf.paragraphs[0] if i == 0 else etf.add_paragraph()
            ep.text = _clean_xml(_evidence_line(src))
            ep.font.size = Pt(13)
            ep.font.color.rgb = ink

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def export_case_markdown(case: ReviewCase, pack: DomainPack | None) -> str:
    """Markdown 形式の審査レポートを返す（テーブルのパイプ・改行を安全エスケープ）。"""
    from src.workbench import verify_approval_chain

    pack_label = f"{pack.name} ({case.domain_id} v{case.pack_version})" if pack else case.domain_id
    chain_ok, chain_msg = verify_approval_chain(case)
    lines = [
        f"# 審査記録・修正版原稿: {_clean_xml(case.title)}",
        "",
        f"- **案件ID / リビジョン**: `{case.case_id}` (rev.{case.revision})",
        f"- **Domain Pack**: {_clean_xml(pack_label)}",
        f"- **ステータス**: {case.status}",
        f"- **整合性ハッシュ検証**: {'OK' if chain_ok else 'NG'} ({_clean_xml(chain_msg)})",
        f"- **更新日時 (UTC)**: {case.updated_at}",
    ]
    office_audit_text = _office_patch_audit_text(case)
    if office_audit_text:
        lines.append(f"- **原本 Office 反映検証**: {_clean_xml(office_audit_text)}")
    lines.extend(
        [
            "",
            "## 1. 審査指摘・採否一覧",
            "",
            "| ID | 重大度 | 対象箇所 | 指摘タイトル | 根拠・条項 | 参照状態 | 採否 | コメント |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for f in case.findings:
        lines.append(
            f"| {_escape_md_cell(f.finding_id)} | {_escape_md_cell(_SEVERITY_LABELS.get(f.severity, f.severity))} | "
            f"{_escape_md_cell(f.location)} | {_escape_md_cell(f.title)} | {_escape_md_cell(f.evidence_citation)} | "
            f"{_escape_md_cell(_STATE_LABELS.get(f.evidence_state, f.evidence_state))} | "
            f"{_escape_md_cell(_DECISION_LABELS.get(f.decision, f.decision))} | "
            f"{_escape_md_cell(f.reviewer_comment or '-')} |"
        )
    from src.workbench import _effective_document

    lines.extend(["", "## 2. 修正後原稿", "", _clean_xml(_effective_document(case))])
    if case.last_diff:
        lines.extend(["", "## 3. ユニファイド差分", "", "```diff", _clean_xml(case.last_diff), "```"])
    if case.approval_history:
        lines.extend(["", "## 4. 承認監査ハッシュ履歴", ""])
        for rec in case.approval_history:
            st = "有効" if rec.valid else f"失効済 ({rec.invalidated_reason or '変更により失効'})"
            comment_part = f" | コメント: {_clean_xml(rec.approval_comment)}" if rec.approval_comment else ""
            lines.append(
                f"- `{rec.approval_id}` rev.{rec.approved_revision} | {_clean_xml(st)} | "
                f"{_clean_xml(rec.approver_name)} ({rec.approver_auth_mode}) | {rec.approved_at}"
                f"{comment_part} | `sha256:{rec.chain_hash}`"
            )
    return "\n".join(lines) + "\n"
