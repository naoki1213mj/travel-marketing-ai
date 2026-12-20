"""ワークベンチ「サンプルで体験」用の Office / 画像 PDF サンプルを決定的に生成する。

生成物（すべて架空の会社・物件・連絡先のみ。実在の個人・顧客・本番ホスト名は含めない。データ世界の正本は
`scripts/real_estate_sample_world.py`）:
- data/workbench_samples/real_estate/sample_brochure_draft.docx   : パークテラス中原（第2期）の A4 4 ページ販売図面
  Word 原本（段落・見出し・表・埋め込み画像のみで組版し、テキストボックスは使わない）
- data/workbench_samples/real_estate/sample_property_master.xlsx  : 5 シートの物件台帳ブック（物件マスタ・住戸価格 50 住戸・
  価格改定履歴 15 件・関与会社免許 8 社・過去差し戻し履歴 20 件）
- data/workbench_samples/real_estate/sample_maisoku_image.pdf     : 文字レイヤーのない A4 2 ページの画像マイソク PDF（200dpi）
- data/workbench_samples/legal_regulatory/sample_terms_draft.docx : 会員サービス利用規約・プライバシーポリシー改定ドラフト

Office ファイルは ZIP エントリの日時・文書プロパティの日時を固定し、同じライブラリ版なら何度実行してもバイト単位で
同一のファイルを出力する。埋め込み画像は文字を描かない図形と Pillow 同梱のビットマップフォントだけで描くため、
OS・フォント環境に依存しない。画像マイソク PDF は日本語の描画に Yu Gothic（Windows 同梱）を使い、フォントが
見つからない環境では生成・検証をスキップする（`WORKBENCH_SAMPLE_FONT_DIR` でフォントの場所を指定できる）。

`--check` は書き込まずに再生成結果と同梱ファイルを比較する。Office は ZIP エントリ名と展開後の内容（PNG は復号後の
画素）、PDF は復号後のストリームを比較し、zlib の実装差による圧縮バイト列の違いは無視する。PDF は生成時と同じ
フォント・描画ライブラリ版の環境でだけ画素まで比較する。

使い方:
    uv run python scripts/generate_workbench_samples.py
    uv run python scripts/generate_workbench_samples.py --check
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import sys
import zipfile
import zlib
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from PIL import Image, ImageDraw, ImageFont, features
from PIL import __version__ as PILLOW_VERSION

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.real_estate_sample_world import (  # noqa: E402
    BROCHURE_PROPERTY_ID,
    COMPANY_LICENSES,
    CONTACT_PHONE,
    PAST_REJECTIONS,
    PRICE_REVISIONS,
    PROPERTIES,
    PROPERTY_BY_ID,
    SELLER_HQ,
    SELLER_NAME,
    UNITS,
    brochure_units,
    validate_sample_world,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = REPO_ROOT / "data" / "workbench_samples"
_FIXED_DATETIME = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
_FIXED_ZIP_TIME = (2026, 12, 1, 0, 0, 0)
_FIXED_W3CDTF = b"2026-12-01T00:00:00Z"
_SAMPLE_AUTHOR = "Travel Marketing AI サンプル"
_FONT_EAST_ASIA = "Yu Gothic"
_BRAND_GREEN = "047857"
_INK = "1E293B"

PROPERTY_MASTER_SHEET = "物件マスタ"
# 先頭 10 列（A〜J）は正本突合のセル座標（販売価格 C 列・道路距離 F 列・免許番号 H 列）を固定するため並びを変えない
PROPERTY_MASTER_HEADERS = (
    "物件ID",
    "物件名",
    "販売価格(万円)",
    "専有面積(㎡)",
    "最寄駅",
    "道路距離(m)",
    "取引態様",
    "免許番号",
    "情報公開日",
    "次回更新予定日",
    "代表住戸",
    "所在地",
    "物件種別",
    "構造・規模",
    "総戸数",
    "引渡予定",
    "売主",
    "管理会社",
)
UNIT_PRICE_HEADERS = (
    "物件ID",
    "住戸番号",
    "タイプ",
    "間取り",
    "専有面積(㎡)",
    "販売価格(万円)",
    "税抜価格(万円)",
    "管理費(円)",
    "修繕積立金(円)",
    "販売期",
    "販売状況",
)
PRICE_REVISION_HEADERS = (
    "改定ID", "物件ID", "住戸番号", "旧価格(万円)", "新価格(万円)", "改定日", "改定理由", "稟議番号", "承認者", "台帳反映",
)
COMPANY_LICENSE_HEADERS = (
    "会社ID", "会社名", "役割", "対象物件ID", "免許・登録種別", "免許番号", "有効期限", "本店所在地", "電話番号",
)
PAST_REJECTION_HEADERS = (
    "差戻ID", "差戻日", "物件ID", "住戸番号", "媒体", "条項", "指摘内容", "是正前", "是正後", "起案者", "審査者",
)


def _normalize_ooxml(raw: bytes) -> bytes:
    """OOXML の ZIP エントリ日時と文書プロパティの日時を固定し、再生成してもバイト単位で同一にする。"""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:(created|modified)[^>]*>)[^<]*(</dcterms:\2>)",
                    rb"\g<1>" + _FIXED_W3CDTF + rb"\g<3>",
                    data,
                )
            entry = zipfile.ZipInfo(info.filename, date_time=_FIXED_ZIP_TIME)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            target.writestr(entry, data, compresslevel=9)
    return out.getvalue()


def _new_document(title: str) -> Document:
    doc = Document()
    props = doc.core_properties
    props.author = _SAMPLE_AUTHOR
    props.last_modified_by = _SAMPLE_AUTHOR
    props.title = title
    props.comments = "架空の会社・物件・連絡先のみを含むワークベンチ体験用サンプルです。"
    props.revision = 1
    props.created = _FIXED_DATETIME.replace(tzinfo=None)
    props.modified = _FIXED_DATETIME.replace(tzinfo=None)
    normal = doc.styles["Normal"]
    normal.font.size = Pt(10.5)
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), _FONT_EAST_ASIA)
    return doc


def _shade(paragraph, fill: str) -> None:
    """段落に背景色（強調ボックス）を付ける。"""
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    paragraph._p.get_or_add_pPr().append(shading)


def _add_table(doc, rows: list[tuple[str, str]], header: tuple[str, str]) -> None:
    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, header, strict=True):
        cell.text = text
        cell.paragraphs[0].runs[0].bold = True
    for label, value in rows:
        cells = table.add_row().cells
        cells[0].text = label
        cells[1].text = value


def _set_footer(doc, text: str) -> None:
    footer = doc.sections[0].footer.paragraphs[0]
    footer.text = text
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.runs[0].font.size = Pt(8)


def _save_docx(doc) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return _normalize_ooxml(buf.getvalue())


# ---------------------------------------------------------------------------
# 図版（外観完成予想図風・間取り図風）: 文字は Pillow 同梱のビットマップフォントだけで描き、OS のフォントに依存しない
# ---------------------------------------------------------------------------

_BITMAP_FONT = ImageFont.load_default_imagefont()
Point = tuple[float, float]


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return (int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16))


def _lerp(a: Point, b: Point, t: float) -> Point:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _face_point(face: tuple[Point, Point, Point, Point], u: float, v: float) -> Point:
    """四角形の面（左下・右下・右上・左上）上の点を双線形補間で返す（u: 左→右、v: 下→上）。"""
    return _lerp(_lerp(face[0], face[1], u), _lerp(face[3], face[2], u), v)


def _bitmap_label(image: Image.Image, center: Point, text: str, *, scale: int, color: str) -> None:
    """Pillow 同梱のビットマップフォントで描いた英数字ラベルを整数倍に拡大して中央揃えで貼る。"""
    left, top, right, bottom = _BITMAP_FONT.getbbox(text)
    mask = Image.new("L", (right - left, bottom - top), 0)
    ImageDraw.Draw(mask).text((-left, -top), text, font=_BITMAP_FONT, fill=255)
    mask = mask.resize((mask.width * scale, mask.height * scale), Image.Resampling.NEAREST)
    position = (round(center[0] - mask.width / 2), round(center[1] - mask.height / 2))
    image.paste(Image.new("RGB", mask.size, _rgb(color)), position, mask)


def _draw_tower_perspective(width: int, height: int) -> Image.Image:
    """地上15階建てマンションの外観完成予想図風イラスト（2 点透視の簡易パース）を描く。"""
    image = Image.new("RGB", (width, height), _rgb("EFF6FF"))
    draw = ImageDraw.Draw(image)
    sx, sy = width / 1200, height / 700

    def p(x: float, y: float) -> Point:
        return (x * sx, y * sy)

    horizon = 560
    sky_top, sky_bottom = _rgb("93C5FD"), _rgb("F0F9FF")
    for band in range(14):
        t = band / 13
        color = tuple(round(sky_top[i] + (sky_bottom[i] - sky_top[i]) * t) for i in range(3))
        draw.rectangle([p(0, horizon * band / 14), p(1200, horizon * (band + 1) / 14)], fill=color)
    for cx, cy, rx, ry in ((170, 120, 90, 24), (250, 102, 64, 28), (940, 86, 104, 26), (1030, 114, 76, 20)):
        draw.ellipse([p(cx - rx, cy - ry), p(cx + rx, cy + ry)], fill=_rgb("FFFFFF"))
    for x0, top, shade in ((30, 380, "CBD5E1"), (110, 320, "B6C2D1"), (200, 410, "CBD5E1"),
                           (960, 340, "B6C2D1"), (1040, 290, "CBD5E1"), (1120, 395, "B6C2D1")):
        draw.rectangle([p(x0, top), p(x0 + 72, horizon)], fill=_rgb(shade))
        for row in range(top + 18, horizon - 10, 26):
            draw.line([p(x0 + 10, row), p(x0 + 62, row)], fill=_rgb("E2E8F0"), width=max(1, round(2 * sy)))
    draw.rectangle([p(0, horizon), p(1200, 700)], fill=_rgb("BBF7D0"))
    draw.polygon([p(0, 650), p(1200, 612), p(1200, 700), p(0, 700)], fill=_rgb("94A3B8"))
    draw.line([p(0, 676), p(1200, 652)], fill=_rgb("F8FAFC"), width=max(1, round(4 * sy)))

    left_face = (p(330, 600), p(640, 640), p(640, 70), p(352, 112))
    right_face = (p(640, 640), p(900, 592), p(880, 118), p(640, 70))
    draw.polygon(left_face, fill=_rgb("F8FAFC"))
    draw.polygon(right_face, fill=_rgb("D5DEE9"))
    floors = 15
    for face, columns, glass, frame in ((left_face, 6, "60A5FA", "FFFFFF"), (right_face, 4, "2563EB", "EEF2F7")):
        for floor in range(floors):
            v0 = 0.05 + floor * (0.9 / floors)
            v1 = v0 + 0.9 / floors * 0.6
            for column in range(columns):
                u0 = 0.05 + column * (0.9 / columns)
                u1 = u0 + 0.9 / columns * 0.74
                corners = [_face_point(face, u0, v0), _face_point(face, u1, v0), _face_point(face, u1, v1), _face_point(face, u0, v1)]
                draw.polygon(corners, fill=_rgb(glass))
            slab = [_face_point(face, 0.0, v0 - 0.012), _face_point(face, 1.0, v0 - 0.012)]
            draw.line(slab, fill=_rgb(frame), width=max(1, round(4 * sy)))
    draw.polygon([left_face[3], left_face[2], right_face[2], p(880, 104), p(640, 56), p(352, 98)], fill=_rgb("475569"))
    draw.line([left_face[1], left_face[2]], fill=_rgb("94A3B8"), width=max(1, round(3 * sx)))
    draw.polygon([p(560, 640), p(700, 632), p(700, 600), p(560, 606)], fill=_rgb("1E293B"))
    draw.polygon([p(540, 606), p(720, 598), p(724, 588), p(536, 596)], fill=_rgb("B45309"))
    tree_greens = ("15803D", "16A34A", "22C55E")
    for index, (tx, ty, radius) in enumerate(((250, 600, 46), (330, 622, 40), (430, 640, 34), (760, 636, 36),
                                              (860, 612, 44), (960, 596, 50), (1080, 590, 42), (150, 590, 38))):
        draw.rectangle([p(tx - 5, ty), p(tx + 5, ty + 44)], fill=_rgb("7C2D12"))
        draw.ellipse([p(tx - radius, ty - radius * 1.5), p(tx + radius, ty + radius * 0.4)],
                     fill=_rgb(tree_greens[index % len(tree_greens)]))
    return image


def _draw_floor_plan(
    width: int, height: int, *, font: Callable[[int], ImageFont.FreeTypeFont] | None = None
) -> Image.Image:
    """A タイプ 3LDK（専有面積 66.0㎡）の間取り図風イラストを描く。

    `font`（ピクセル数 → FreeType フォント）を渡すと室名を日本語で描く。省略時は Pillow 同梱のビットマップフォントで
    英数字の略記（J = 帖）を描くため、OS のフォント環境に依存しない。
    """
    image = Image.new("RGB", (width, height), _rgb("FFFFFF"))
    draw = ImageDraw.Draw(image)
    sx, sy = width / 1000, height / 760
    scale = max(1, round(min(sx, sy) * 2))

    def box(x0: float, y0: float, x1: float, y1: float) -> list[Point]:
        return [(x0 * sx, y0 * sy), (x1 * sx, y1 * sy)]

    def label(x: float, y: float, ascii_text: str, japanese_text: str, *, size: int, color: str = _INK) -> None:
        if font is None:
            _bitmap_label(image, (x * sx, y * sy), ascii_text, scale=scale + (1 if size > 30 else 0), color=color)
        else:
            draw.text((x * sx, y * sy), japanese_text, font=font(round(size * min(sx, sy))), fill=_rgb(color), anchor="mm")

    rooms = (
        (60, 60, 300, 300, "E0F2FE", "R1 6.0J", "洋室1 6.0帖"),
        (60, 300, 300, 380, "E2E8F0", "WIC", "WIC"),
        (60, 380, 300, 640, "E0F2FE", "R3 5.0J", "洋室3 5.0帖"),
        (300, 60, 420, 170, "E2E8F0", "ENT", "玄関"),
        (300, 170, 420, 280, "E2E8F0", "SIC", "SIC"),
        (420, 60, 500, 400, "FFFFFF", "", ""),
        (500, 60, 650, 190, "F1F5F9", "UB", "浴室"),
        (500, 190, 650, 290, "F1F5F9", "WASH", "洗面"),
        (650, 60, 740, 160, "F1F5F9", "WC", "WC"),
        (740, 60, 940, 330, "E0F2FE", "R2 5.5J", "洋室2 5.5帖"),
        (500, 290, 740, 400, "FEF3C7", "K", "K"),
        (300, 400, 940, 640, "FEF3C7", "LDK 15.2J", "LDK 15.2帖"),
        (650, 160, 740, 290, "F1F5F9", "", ""),
        (740, 330, 940, 400, "FEF3C7", "", ""),
    )
    for x0, y0, x1, y1, fill, _ascii, _japanese in rooms:
        draw.rectangle(box(x0, y0, x1, y1), fill=_rgb(fill))
    draw.rectangle(box(60, 640, 940, 712), fill=_rgb("F1F5F9"))
    for offset in range(60, 940, 22):
        draw.line(box(offset, 712, offset + 22, 640), fill=_rgb("CBD5E1"), width=max(1, round(sx)))
    wall = _rgb("1E293B")
    for x0, y0, x1, y1, _fill, _ascii, _japanese in rooms[:12]:
        draw.rectangle(box(x0, y0, x1, y1), outline=wall, width=max(2, round(5 * sx)))
    draw.rectangle(box(60, 60, 940, 640), outline=wall, width=max(3, round(12 * sx)))
    draw.rectangle(box(60, 640, 940, 712), outline=_rgb("64748B"), width=max(1, round(3 * sx)))
    for x0, x1 in ((90, 270), (340, 600), (660, 910)):
        draw.rectangle(box(x0, 634, x1, 646), fill=_rgb("BAE6FD"), outline=_rgb("0284C7"), width=max(1, round(2 * sx)))
    # 扉の開き勝手（丁番位置を中心とする 1/4 円弧）
    for hinge_x, hinge_y, radius, start, end in ((306, 66, 34, 0, 90), (430, 400, 54, 0, 90), (300, 412, 50, 90, 180),
                                                 (752, 330, 50, 270, 360), (662, 160, 40, 0, 90)):
        draw.arc(box(hinge_x - radius, hinge_y - radius, hinge_x + radius, hinge_y + radius), start, end,
                 fill=_rgb("64748B"), width=max(1, round(2 * sx)))
    for x0, y0, x1, y1, _fill, ascii_text, japanese_text in rooms:
        if ascii_text:
            label((x0 + x1) / 2, (y0 + y1) / 2, ascii_text, japanese_text, size=40 if ascii_text.startswith("LDK") else 24)
    label(500, 676, "BALCONY 10.2m2", "バルコニー 10.2㎡", size=24, color="475569")
    draw.polygon([(968 * sx, 18 * sy), (984 * sx, 52 * sy), (952 * sx, 52 * sy)], fill=_rgb("B91C1C"))
    label(968, 68, "N", "N", size=22, color="B91C1C")
    label(200, 32, "TYPE A  3LDK  66.0m2", "Aタイプ 3LDK 66.0㎡", size=26, color=_BRAND_GREEN)
    return image


def _png_bytes(image: Image.Image) -> bytes:
    """図版を最大 64 色のパレット PNG（減色はディザなしの決定的な処理）にする。"""
    buf = io.BytesIO()
    image.quantize(colors=64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 販売図面 Word 原本（A4 4 ページ・テキストボックスなし）
# ---------------------------------------------------------------------------


def _shade_cell(cell, fill: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(shading)


def _add_callout(doc, text: str) -> None:
    callout = doc.add_paragraph()
    run = callout.add_run(text)
    run.bold = True
    run.font.color.rgb = RGBColor(0x04, 0x78, 0x57)
    _shade(callout, "E8F5EF")


def _add_note(doc, text: str, *, size: float = 8, center: bool = False) -> None:
    note = doc.add_paragraph(text)
    note.runs[0].font.size = Pt(size)
    note.runs[0].font.color.rgb = RGBColor(0x47, 0x55, 0x69)
    if center:
        note.alignment = WD_ALIGN_PARAGRAPH.CENTER


def _add_grid_table(doc, header: tuple[str, ...], rows: list[tuple[str, ...]], widths_mm: tuple[float, ...]) -> None:
    """見出し行を塗りつぶした格子状の表（偶数行は薄い網掛け）を追加する。"""
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for cell, text in zip(table.rows[0].cells, header, strict=True):
        cell.text = text
        run = cell.paragraphs[0].runs[0]
        run.bold = True
        run.font.size = Pt(9.5)
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        _shade_cell(cell, _BRAND_GREEN)
    for index, values in enumerate(rows):
        cells = table.add_row().cells
        for cell, text in zip(cells, values, strict=True):
            cell.text = text
            cell.paragraphs[0].runs[0].font.size = Pt(9.5)
            if len(header) > 2:
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            if index % 2 == 1:
                _shade_cell(cell, "F1F5F9")
    for row in table.rows:
        for cell, width in zip(row.cells, widths_mm, strict=True):
            cell.width = Mm(width)


def build_real_estate_brochure_docx() -> bytes:
    """P-001 パークテラス中原（第2期）の A4 4 ページ販売図面 Word 原本（営業ドラフト）。

    特定用語「特選」・将来の資産形成の訴求・徒歩分数と坪換算の誤り・改定前の旧価格（301号室）・成約済み住戸の
    掲載（704号室）・修繕積立金の月額未記載・免許番号の仮表記を、自然な原稿の中に含む。
    """
    item = PROPERTY_BY_ID[BROCHURE_PROPERTY_ID]
    units = brochure_units()
    doc = _new_document(f"{item.name}（第2期販売）販売図面（営業ドラフト）")
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(18)
    section.top_margin = section.bottom_margin = Mm(16)
    for style_name, size in (("Title", 22), ("Heading 1", 14)):
        style = doc.styles[style_name]
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0x04, 0x78, 0x57)
        style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), _FONT_EAST_ASIA)

    doc.add_heading(f"新築分譲マンション「{item.name}」（第2期販売）販売図面（営業ドラフト）", level=0)
    doc.add_paragraph(f"物件ID: {item.property_id} ／ 物件名: {item.name}")
    doc.add_picture(io.BytesIO(_png_bytes(_draw_tower_perspective(1200, 680))), width=Mm(174))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    _add_note(doc, "外観完成予想図（計画段階の図面を基に描き起こしたもので、実際とは異なります。植栽は竣工時には成長しておりません）", center=True)
    doc.add_heading("物件コンセプト", level=1)
    concept = doc.add_paragraph()
    concept_run = concept.add_run("駅近の特選住戸。将来も損をしない安心の資産形成を、この街で。")
    concept_run.bold = True
    concept_run.font.size = Pt(13)
    doc.add_paragraph(
        f"武蔵小杉の利便性と緑豊かな住環境を両立した、全{item.total_units}邸の{item.property_type}。"
        f"第2期では南向き・角住戸を中心に{len(units)}住戸を販売します。"
    )
    doc.add_paragraph(
        "東急東横線・JR南武線・JR横須賀線が利用できる「武蔵小杉」駅を最寄りとし、駅前の商業施設や図書館、"
        "緑豊かな公園など、毎日の暮らしを支える施設が身近にそろいます。"
    )
    doc.add_paragraph("内廊下設計・ディスポーザー・床暖房（LD）を全住戸に標準装備し、子育て世帯から DINKS まで幅広いご家族に応えます。")

    doc.add_page_break()
    doc.add_heading("交通アクセス", level=1)
    doc.add_paragraph("東急東横線「武蔵小杉」駅まで、現地から歩いて通える距離です。")
    _add_callout(doc, "交通: 東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）")
    doc.add_paragraph("「渋谷」駅へ東急東横線直通 約13分、「横浜」駅へ約15分（いずれも日中平常時。通勤時は異なります）。")
    doc.add_heading("モデルルーム（代表住戸 301号室・Aタイプ）", level=1)
    doc.add_paragraph("代表住戸 301号室（Aタイプ・3LDK）の販売価格と専有面積です。モデルルームは予約制でご案内しています。")
    _add_callout(doc, "販売価格: 8,780万円（税込）")
    _add_callout(doc, "専有面積: 66.0㎡（約25.0坪）／バルコニー面積: 10.2㎡")
    doc.add_picture(io.BytesIO(_png_bytes(_draw_floor_plan(1000, 760))), width=Mm(120))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    _add_note(doc, "Aタイプ 間取り図（3LDK）※図面と実際とは多少異なる場合があります。家具・家電等は販売価格に含まれません。", center=True)
    doc.add_paragraph("LDK 約15.2帖／洋室1 約6.0帖／洋室2 約5.5帖／洋室3 約5.0帖／ウォークインクローゼット・シューズインクローゼット付き")

    doc.add_page_break()
    doc.add_heading(f"第2期 販売住戸一覧（{len(units)}住戸）", level=1)
    doc.add_paragraph("第2期販売住戸の販売価格・管理費・販売状況は次のとおりです（2026年12月1日現在）。")
    _add_grid_table(
        doc,
        ("住戸番号", "間取り", "専有面積", "販売価格(税込)", "管理費", "販売状況"),
        [
            (unit.unit_no, unit.layout, f"{unit.area_sqm:.1f}㎡", f"{unit.price_man:,}万円", f"{unit.management_fee_yen:,}円", unit.status)
            for unit in units
        ],
        (24, 24, 28, 36, 30, 32),
    )
    fees = [unit.management_fee_yen for unit in units]
    _add_note(doc, "※販売価格は消費税（建物部分）を含む総額表示です。")
    doc.add_paragraph(f"管理費: 月額{min(fees):,}円〜{max(fees):,}円（住戸により異なります）")
    doc.add_paragraph("修繕積立金: 住戸タイプにより異なります（月額は販売事務所でご案内します）")
    _add_note(doc, "※表示の金額は2026年12月1日現在のものです。販売状況は日々変動します。")
    doc.add_heading("販売スケジュール・お問い合わせ", level=1)
    doc.add_paragraph("登録申込受付: 2026年12月5日〜12月13日／抽選日: 2026年12月14日（先着順住戸を除く）")
    doc.add_paragraph(f"お問い合わせ: {item.name} 販売事務所（TEL {CONTACT_PHONE}／受付 10:00〜18:00・水・木曜定休）")

    doc.add_page_break()
    doc.add_heading("物件概要", level=1)
    _add_table(
        doc,
        [
            ("所在地", f"{item.address}（地番）"),
            ("交通", "東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）"),
            ("構造・規模", item.structure),
            ("総戸数", f"{item.total_units}戸（第2期販売戸数 {len(units)}戸）"),
            ("間取り", "2LDK〜4LDK"),
            ("販売価格・管理費", "3ページ「第2期 販売住戸一覧」参照"),
            ("敷地の権利形態", "所有権の共有（敷地権）"),
            ("建築確認番号", "第KBC-2026-00123号（2026年5月15日）"),
            ("竣工予定", "2027年2月下旬"),
            ("引渡予定", item.delivery),
            ("管理会社・管理形態", f"{item.management_company}（全部委託・日勤）"),
        ],
        ("項目", "内容"),
    )
    doc.add_heading("取引条件", level=1)
    doc.add_paragraph(f"取引態様: {item.transaction_type}")
    doc.add_paragraph("情報公開日: 2026年12月1日／次回更新予定日: 2027年1月31日")
    doc.add_paragraph(f"売主: {SELLER_NAME}（本社: {SELLER_HQ}／TEL {CONTACT_PHONE}）")
    _add_note(doc, "※掲載の外観完成予想図は計画段階の図面を基に描き起こしたもので、実際とは異なります。")
    _add_note(doc, "※本資料は第2期販売の営業ドラフトです。掲載前に販売推進部 広告審査担当の事前審査を受けてください。")
    _set_footer(doc, "宅地建物取引業 免許番号: TBD ／ 本資料は架空の物件によるサンプルです")
    return _save_docx(doc)


# ---------------------------------------------------------------------------
# 物件台帳ブック（5 シート）
# ---------------------------------------------------------------------------


def _write_sheet(
    sheet,
    headers: tuple[str, ...],
    rows: list[tuple[object, ...]],
    *,
    widths: tuple[int, ...],
    number_formats: dict[str, str],
    status_header: str | None = None,
) -> None:
    """見出し行・罫線・列幅・表示形式・オートフィルター・ウィンドウ枠の固定をそろえてシートへ書き込む。"""
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    header_fill = PatternFill(start_color=_BRAND_GREEN, end_color=_BRAND_GREEN, fill_type="solid")
    closed_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[sheet.cell(row=1, column=col).column_letter].width = width
    status_col = headers.index(status_header) + 1 if status_header else None
    for row in sheet.iter_rows(min_row=1, max_row=len(rows) + 1):
        closed = status_col is not None and row[0].row > 1 and row[status_col - 1].value == "成約済"
        for cell in row:
            cell.border = border
            is_header = cell.row == 1
            cell.font = Font(name=_FONT_EAST_ASIA, size=10, bold=is_header, color="FFFFFF" if is_header else _INK)
            if is_header:
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                continue
            if closed:
                cell.fill = closed_fill
            if isinstance(cell.value, date):
                cell.number_format = "yyyy-mm-dd"
            elif headers[cell.column - 1] in number_formats:
                cell.number_format = number_formats[headers[cell.column - 1]]
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def build_property_master_xlsx() -> bytes:
    """5 シートの物件台帳ブック（1 シート目「物件マスタ」の P-001 行が販売図面の正本。セル単位の突合と引用に使う）。"""
    workbook = Workbook()
    props = workbook.properties
    props.creator = _SAMPLE_AUTHOR
    props.lastModifiedBy = _SAMPLE_AUTHOR
    props.title = "物件台帳ブック（サンプル）"
    props.created = _FIXED_DATETIME.replace(tzinfo=None)
    props.modified = _FIXED_DATETIME.replace(tzinfo=None)
    money = {"販売価格(万円)": "#,##0", "税抜価格(万円)": "#,##0", "旧価格(万円)": "#,##0", "新価格(万円)": "#,##0",
             "管理費(円)": "#,##0", "修繕積立金(円)": "#,##0", "道路距離(m)": "#,##0", "専有面積(㎡)": "0.0"}

    master = workbook.active
    master.title = PROPERTY_MASTER_SHEET
    _write_sheet(
        master,
        PROPERTY_MASTER_HEADERS,
        [
            (item.property_id, item.name, item.price_man, item.area_sqm, item.station, item.road_distance_m,
             item.transaction_type, item.license_number, item.published_on, item.next_update_on, item.representative_unit,
             item.address, item.property_type, item.structure, item.total_units, item.delivery, item.seller,
             item.management_company)
            for item in PROPERTIES
        ],
        widths=(10, 26, 14, 13, 13, 12, 10, 26, 13, 15, 10, 34, 18, 28, 9, 15, 30, 36),
        number_formats=money,
    )
    _write_sheet(
        workbook.create_sheet("住戸価格"),
        UNIT_PRICE_HEADERS,
        [
            (unit.property_id, unit.unit_no, unit.unit_type, unit.layout, unit.area_sqm, unit.price_man,
             unit.price_excl_tax_man, unit.management_fee_yen, unit.repair_reserve_yen, unit.sales_period, unit.status)
            for unit in UNITS
        ],
        widths=(10, 10, 8, 9, 13, 14, 14, 12, 14, 9, 11),
        number_formats=money,
        status_header="販売状況",
    )
    _write_sheet(
        workbook.create_sheet("価格改定履歴"),
        PRICE_REVISION_HEADERS,
        [
            (rev.revision_id, rev.property_id, rev.unit_no, rev.old_price_man, rev.new_price_man, rev.revised_on, rev.reason,
             rev.ringi_no, rev.approver, rev.ledger_status)
            for rev in PRICE_REVISIONS
        ],
        widths=(9, 10, 10, 13, 13, 12, 36, 15, 28, 10),
        number_formats=money,
    )
    _write_sheet(
        workbook.create_sheet("関与会社免許"),
        COMPANY_LICENSE_HEADERS,
        [
            (company.company_id, company.name, company.role, company.property_ids, company.license_kind, company.license_number,
             company.expires_on, company.head_office, company.phone)
            for company in COMPANY_LICENSES
        ],
        widths=(9, 34, 11, 14, 17, 28, 12, 22, 14),
        number_formats={},
    )
    _write_sheet(
        workbook.create_sheet("過去差し戻し履歴"),
        PAST_REJECTION_HEADERS,
        [
            (case.rejection_id, case.rejected_on, case.property_id, case.unit_no, case.medium, case.article, case.finding,
             case.before, case.after, case.drafter, case.reviewer)
            for case in PAST_REJECTIONS
        ],
        widths=(9, 12, 9, 9, 18, 8, 44, 40, 56, 24, 24),
        number_formats={},
    )
    buf = io.BytesIO()
    workbook.save(buf)
    return _normalize_ooxml(buf.getvalue())


def build_legal_terms_docx() -> bytes:
    """利用規約・プライバシーポリシー改定ドラフト（免責・キャンセル料・自動更新・越境保存・一方的変更・専属管轄等を含む）。"""
    doc = _new_document("サンプル会員サービス 利用規約・プライバシーポリシー 改定ドラフト")
    doc.add_heading("「サンプル会員サービス」利用規約・プライバシーポリシー 改定ドラフト（法務確認前）", level=0)
    doc.add_paragraph(
        "本規約は、サンプル株式会社（以下「当社」）が提供する会員制オンラインサービス（以下「本サービス」）の利用条件を定めるものです。"
    )

    doc.add_heading("第5条（免責）", level=1)
    doc.add_paragraph("当社は、本サービスの利用により会員に生じたいかなる損害についても、一切の責任を負いません。")
    doc.add_paragraph("会員の皆さまには、当社の判断にご理解いただけない場合でもご容赦いただくものとします。")

    doc.add_heading("第6条（会費・キャンセル料）", level=1)
    _add_table(
        doc,
        [("受講開始日の8日前まで", "無料"), ("受講開始日の7日前から前日まで", "会費の30%")],
        ("キャンセルの時期", "キャンセル料"),
    )
    doc.add_paragraph("ただし、キャンセル料は一律、会費の全額を申し受けます。")

    doc.add_heading("第8条（解約・自動更新）", level=1)
    doc.add_paragraph("本サービスは1年ごとに自動更新されます。")
    doc.add_paragraph("解約は電話のみで受け付けます（解約受付は平日10時〜11時）。")

    doc.add_heading("第12条（個人情報の取扱い）", level=1)
    doc.add_paragraph("取得した個人情報は、会員サービスの提供、本人確認、その他当社が必要と認める目的のために利用します。")
    doc.add_paragraph("当社は、取得した個人情報を海外のクラウド事業者のサーバーに保存することがあります。")
    doc.add_paragraph("個人情報に関するお問い合わせ窓口: サンプル株式会社 個人情報相談室（privacy@example.com）")

    doc.add_heading("第15条（健康関連商品の表示）", level=1)
    doc.add_paragraph("当社が販売する健康関連商品の広告表示は、薬事法および当社表示基準に従います。")

    doc.add_heading("第20条（規約の変更・準拠法・管轄）", level=1)
    doc.add_paragraph("当社は、事前の通知なく本規約を変更できるものとします。")
    doc.add_paragraph("本規約に関する紛争は、当社の本店所在地を管轄する地方裁判所を第一審の専属的合意管轄裁判所とします。")
    doc.add_paragraph("本規約の準拠法は日本法とします。")

    doc.add_heading("附則", level=1)
    doc.add_paragraph("本規約は2027年4月1日から施行します。")
    _set_footer(doc, "サンプル株式会社 法務部 改定ドラフト（架空の事業者によるサンプル・社外秘扱いの例）")
    return _save_docx(doc)


# ---------------------------------------------------------------------------
# 画像マイソク PDF（文字レイヤーなし・A4 2 ページ・200dpi）
# ---------------------------------------------------------------------------

_PDF_DPI = 200
_A4_POINTS = (595.28, 841.89)
_FONT_DIR_ENV = "WORKBENCH_SAMPLE_FONT_DIR"
_MAISOKU_FONT_FILES = {"regular": "YuGothM.ttc", "bold": "YuGothB.ttc"}
_PDF_OBJECT_RE = re.compile(rb"(\d+) 0 obj\n(<<.*?>>)\n(stream\n|endobj\n)", re.DOTALL)
_PDF_RENDERER_RE = re.compile(rb"/WorkbenchSampleRenderer \(([0-9a-f]+)\)")


class SampleFontUnavailableError(RuntimeError):
    """画像マイソクの描画に必要な日本語フォント（Yu Gothic）が見つからない。"""


def _maisoku_font_paths() -> dict[str, Path]:
    directories: list[Path] = []
    if os.environ.get(_FONT_DIR_ENV):
        directories.append(Path(os.environ[_FONT_DIR_ENV]))
    windows_dir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windows_dir:
        directories.append(Path(windows_dir) / "Fonts")
    for directory in directories:
        paths = {weight: directory / filename for weight, filename in _MAISOKU_FONT_FILES.items()}
        if all(path.is_file() for path in paths.values()):
            return paths
    raise SampleFontUnavailableError(
        f"Yu Gothic（{', '.join(_MAISOKU_FONT_FILES.values())}）が見つかりません（{_FONT_DIR_ENV} でフォントの場所を指定できます）"
    )


def _renderer_fingerprint(paths: dict[str, Path]) -> str:
    """描画結果を左右するフォント・Pillow・FreeType の版を表す指紋（画素比較を行うかの判定に使う）。"""
    digest = hashlib.sha256()
    for weight in sorted(paths):
        digest.update(paths[weight].read_bytes())
    digest.update(f"pillow={PILLOW_VERSION};freetype={features.version('freetype2')}".encode())
    return digest.hexdigest()[:16]


class _MaisokuPage:
    """mm 座標で図形・日本語テキストを描く A4 キャンバス（200dpi）。"""

    def __init__(self, font_paths: dict[str, Path]) -> None:
        self.width, self.height = self.px(210), self.px(297)
        self.image = Image.new("RGB", (self.width, self.height), _rgb("FFFFFF"))
        self.draw = ImageDraw.Draw(self.image)
        self._font_paths = font_paths
        self._fonts: dict[tuple[bool, int], ImageFont.FreeTypeFont] = {}

    @staticmethod
    def px(mm: float) -> int:
        return round(mm * _PDF_DPI / 25.4)

    def font(self, pt: float, *, bold: bool = False) -> ImageFont.FreeTypeFont:
        return self.font_px(round(pt * _PDF_DPI / 72), bold=bold)

    def font_px(self, size_px: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
        key = (bold, size_px)
        if key not in self._fonts:
            path = self._font_paths["bold" if bold else "regular"]
            self._fonts[key] = ImageFont.truetype(str(path), size=size_px, index=0, layout_engine=ImageFont.Layout.BASIC)
        return self._fonts[key]

    def rect(self, x0: float, y0: float, x1: float, y1: float, *, fill: str | None = None,
             outline: str | None = None, line_mm: float = 0.3, radius_mm: float = 0) -> None:
        box = [self.px(x0), self.px(y0), self.px(x1), self.px(y1)]
        kwargs = {"fill": _rgb(fill) if fill else None, "outline": _rgb(outline) if outline else None,
                  "width": max(1, self.px(line_mm)) if outline else 0}
        if radius_mm:
            self.draw.rounded_rectangle(box, radius=self.px(radius_mm), **kwargs)
        else:
            self.draw.rectangle(box, **kwargs)

    def line(self, points: list[Point], *, color: str, width_mm: float) -> None:
        self.draw.line([(self.px(x), self.px(y)) for x, y in points], fill=_rgb(color), width=max(1, self.px(width_mm)))

    def text(self, x: float, y: float, value: str, *, pt: float, bold: bool = False, color: str = _INK,
             anchor: str = "lt") -> None:
        self.draw.text((self.px(x), self.px(y)), value, font=self.font(pt, bold=bold), fill=_rgb(color), anchor=anchor)

    def paste(self, image: Image.Image, x: float, y: float) -> None:
        self.image.paste(image, (self.px(x), self.px(y)))


_MAISOKU_FOOTER_LICENSE = (
    f"宅地建物取引業 免許番号: TBD ／ 取引態様: 売主 ／ 売主: {SELLER_NAME}（本社: {SELLER_HQ}／TEL {CONTACT_PHONE}）"
)


def _draw_feature_icon(page: _MaisokuPage, icon: str, cx: float, cy: float) -> None:
    """特徴ボックスの白抜きピクトグラム（建物・間取り・カレンダー）を中心座標（mm）に描く。"""
    if icon == "building":
        page.rect(cx - 3, cy - 4.5, cx + 3, cy + 4.5, fill="FFFFFF")
        for row in range(4):
            for col in range(2):
                x, y = cx - 2 + col * 2.4, cy - 3.6 + row * 2
                page.rect(x, y, x + 1.4, y + 1.1, fill=_BRAND_GREEN)
    elif icon == "plan":
        page.rect(cx - 4.5, cy - 3.5, cx + 4.5, cy + 3.5, outline="FFFFFF", line_mm=0.6)
        page.line([(cx - 0.5, cy - 3.5), (cx - 0.5, cy + 3.5)], color="FFFFFF", width_mm=0.5)
        page.line([(cx - 0.5, cy), (cx + 4.5, cy)], color="FFFFFF", width_mm=0.5)
    else:
        page.rect(cx - 4, cy - 3, cx + 4, cy + 4, fill="FFFFFF")
        page.rect(cx - 4, cy - 3, cx + 4, cy - 1, fill="B45309")
        for row in range(2):
            for col in range(3):
                x, y = cx - 3 + col * 2.4, cy + 0.2 + row * 1.8
                page.rect(x, y, x + 1.2, y + 1, fill=_BRAND_GREEN)


def _draw_maisoku_front(page: _MaisokuPage) -> None:
    item = PROPERTY_BY_ID[BROCHURE_PROPERTY_ID]
    page.rect(0, 0, 210, 30, fill=_BRAND_GREEN)
    page.text(12, 5.5, "新築分譲マンション　第2期販売", pt=13, bold=True, color="FFFFFF")
    page.text(12, 12.5, item.name, pt=32, bold=True, color="FFFFFF")
    page.text(198, 7, f"物件ID {item.property_id}", pt=10, bold=True, color="FFFFFF", anchor="rt")
    page.text(198, 14, "情報公開日 2026年12月1日", pt=8.5, color="FFFFFF", anchor="rt")
    page.text(198, 20, "次回更新予定日 2027年1月31日", pt=8.5, color="FFFFFF", anchor="rt")
    page.rect(0, 30, 210, 31.5, fill="B45309")

    page.paste(_draw_tower_perspective(page.px(186), page.px(95)), 12, 35)
    page.text(12, 131.2, "外観完成予想図（計画段階の図面を基に描き起こしたもので、実際とは異なります）", pt=7, color="475569")

    page.text(105, 139, "駅近の特選住戸。", pt=20, bold=True, anchor="mt")
    page.text(105, 148, "将来も損をしない安心の資産形成を、この街で。", pt=15, bold=True, color=_BRAND_GREEN, anchor="mt")
    page.text(105, 157, f"武蔵小杉の利便性と緑豊かな住環境を両立した、全{item.total_units}邸の新築分譲マンション。第2期は8住戸を販売します。",
              pt=9, anchor="mt")

    facts = (
        ("交通", "東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）"),
        ("代表住戸", "301号室（Aタイプ）3LDK 専有面積66.0㎡（約25.0坪）"),
        ("販売価格", "8,780万円（税込）"),
        ("所在地", f"{item.address}（地番）"),
    )
    for index, (label, value) in enumerate(facts):
        top = 165 + index * 10
        page.rect(12, top, 44, top + 9.4, fill=_BRAND_GREEN)
        page.rect(44, top, 198, top + 9.4, fill="F1F5F9" if index % 2 == 0 else "FFFFFF", outline="CBD5E1", line_mm=0.2)
        page.text(28, top + 4.7, label, pt=10, bold=True, color="FFFFFF", anchor="mm")
        page.text(47, top + 4.7, value, pt=10.5, bold=label == "販売価格", anchor="lm")

    features_ = (
        ("building", "全86邸・地上15階建", "鉄筋コンクリート造"),
        ("plan", "2LDK〜4LDK", "専有面積 58.2㎡〜85.0㎡"),
        ("calendar", "引渡予定", item.delivery),
    )
    for index, (icon, title, body) in enumerate(features_):
        left = 12 + index * 64
        page.rect(left, 210, left + 58, 232, fill="E8F5EF", outline=_BRAND_GREEN, line_mm=0.3, radius_mm=2)
        page.draw.ellipse([page.px(left + 3), page.px(214), page.px(left + 17), page.px(228)], fill=_rgb(_BRAND_GREEN))
        _draw_feature_icon(page, icon, left + 10, 221)
        page.text(left + 20, 214.5, title, pt=10, bold=True)
        page.text(left + 20, 222.5, body, pt=8.5)

    page.rect(12, 237, 104, 275, fill="F8FAFC", outline="CBD5E1", line_mm=0.3)
    for road in (((13, 262), (103, 268)), ((30, 238), (30, 274)), ((78, 238), (88, 274)), ((13, 245.5), (103, 242.5))):
        page.line(list(road), color="CBD5E1", width_mm=0.8)
    station = (55.0, 249.5)
    page.line([(13, 252.1), (103, 246.5)], color="475569", width_mm=1.6)
    page.line([(station[0] - 3.7, 238), (station[0] + 8.6, 274)], color=_BRAND_GREEN, width_mm=1.6)
    page.rect(station[0] - 3, station[1] - 2, station[0] + 3, station[1] + 2, fill="FFFFFF", outline=_INK, line_mm=0.4)
    page.text(station[0] - 4, station[1] - 2.5, "武蔵小杉駅", pt=7.5, bold=True, anchor="rb")
    page.text(102, 251, "JR南武線", pt=6.5, color="475569", anchor="rt")
    page.text(66, 273.5, "東急東横線", pt=6.5, color=_BRAND_GREEN, anchor="lb")
    page.rect(80, 260, 87, 267, fill="B91C1C", radius_mm=1)
    page.text(88.5, 263.5, "現地", pt=8, bold=True, color="B91C1C", anchor="lm")
    page.draw.polygon([(page.px(17), page.px(239)), (page.px(19), page.px(244)), (page.px(15), page.px(244))], fill=_rgb(_INK))
    page.text(17, 244.5, "N", pt=6, bold=True, anchor="mt")
    page.text(12, 276.5, "現地案内図（概略図）※省略している道路があります", pt=6, color="475569")

    page.rect(108, 237, 198, 280, fill="E8F5EF", outline=_BRAND_GREEN, line_mm=0.4)
    page.text(112, 241, "モデルルーム公開中（予約制）", pt=12, bold=True, color=_BRAND_GREEN)
    page.text(112, 250, "ご来場の際は事前にご予約ください。", pt=8.5)
    page.text(112, 256, f"TEL {CONTACT_PHONE}", pt=16, bold=True)
    page.text(112, 266, "受付 10:00〜18:00（水・木曜定休）", pt=8.5)
    page.text(112, 272, f"売主: {SELLER_NAME}", pt=8.5)

    page.rect(0, 284, 210, 297, fill="F1F5F9")
    page.text(12, 286.5, _MAISOKU_FOOTER_LICENSE, pt=6)
    page.text(12, 291, "情報公開日: 2026年12月1日 ／ 次回更新予定日: 2027年1月31日 ／ 本チラシは架空の物件によるサンプルです", pt=6)


def _draw_maisoku_back(page: _MaisokuPage) -> None:
    item = PROPERTY_BY_ID[BROCHURE_PROPERTY_ID]
    units = brochure_units()
    page.rect(0, 0, 210, 18, fill=_BRAND_GREEN)
    page.text(12, 4.5, f"{item.name}　第2期 販売住戸一覧", pt=17, bold=True, color="FFFFFF")
    page.text(198, 7, f"物件ID {item.property_id}", pt=9, bold=True, color="FFFFFF", anchor="rt")
    page.text(12, 23, "第2期販売住戸の販売価格（税込）と販売状況です（2026年12月1日現在）。", pt=9)

    columns = (("住戸番号", 28), ("間取り", 26), ("専有面積", 34), ("販売価格(税込)", 52), ("販売状況", 46))
    rows = [(unit.unit_no, unit.layout, f"{unit.area_sqm:.1f}㎡", f"{unit.price_man:,}万円", unit.status) for unit in units]
    top = 30.0
    for row_index, values in enumerate([tuple(name for name, _width in columns), *rows]):
        left = 12.0
        is_header = row_index == 0
        for (_name, width), value in zip(columns, values, strict=True):
            fill = _BRAND_GREEN if is_header else ("F1F5F9" if row_index % 2 == 0 else "FFFFFF")
            page.rect(left, top, left + width, top + 10, fill=fill, outline="94A3B8", line_mm=0.25)
            color = "FFFFFF" if is_header else (_BRAND_GREEN if value == "販売中" else _INK)
            page.text(left + width / 2, top + 5, value, pt=10.5 if is_header else 11, bold=is_header or value.endswith("万円"),
                      color=color, anchor="mm")
            left += width
        top += 10
    fees = [unit.management_fee_yen for unit in units]
    page.text(12, top + 3, "※販売価格は消費税（建物部分）を含む総額表示です。", pt=7.5)
    page.text(12, top + 7.5, f"管理費: 月額{min(fees):,}円〜{max(fees):,}円／修繕積立金: 住戸タイプにより異なります（月額は販売事務所でご案内します）", pt=7.5)
    page.text(12, top + 12, "※表示の金額は2026年12月1日現在のものです。販売状況は日々変動します。", pt=7.5)

    page.rect(12, 142, 112, 222, fill="FFFFFF", outline="CBD5E1", line_mm=0.3)
    page.paste(_draw_floor_plan(page.px(96), page.px(76), font=page.font_px), 14, 144)
    page.text(118, 144, "Aタイプ（代表住戸 301号室）", pt=12, bold=True, color=_BRAND_GREEN)
    page.text(118, 152, "3LDK", pt=24, bold=True)
    for index, line in enumerate((
        "専有面積 66.0㎡（約25.0坪）",
        "バルコニー面積 10.2㎡",
        "LDK 約15.2帖／洋室1 約6.0帖",
        "洋室2 約5.5帖／洋室3 約5.0帖",
        "収納: ウォークイン・シューズイン",
    )):
        page.text(118, 166 + index * 6.5, line, pt=9.5)
    page.text(118, 201, "※図面と実際とは多少異なる場合があります。", pt=6.5, color="475569")
    page.text(118, 205, "※家具・家電等は販売価格に含まれません。", pt=6.5, color="475569")

    page.rect(12, 226, 198, 232, fill=_BRAND_GREEN)
    page.text(15, 229, "物件概要", pt=9, bold=True, color="FFFFFF", anchor="lm")
    page.rect(12, 232, 198, 279, fill="F8FAFC", outline="CBD5E1", line_mm=0.3)
    left_lines = (
        f"所在地: {item.address}（地番）",
        "交通: 東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）",
        f"構造・規模: {item.structure}",
        f"総戸数: {item.total_units}戸（第2期販売戸数 {len(units)}戸）",
        "間取り: 2LDK〜4LDK",
        f"引渡予定: {item.delivery}",
    )
    right_lines = (
        f"管理会社: {item.management_company}（全部委託）",
        "建築確認番号: 第KBC-2026-00123号（2026年5月15日）",
        f"取引態様: {item.transaction_type}",
        "情報公開日: 2026年12月1日",
        "次回更新予定日: 2027年1月31日",
        f"売主: {SELLER_NAME}",
    )
    for index, (left_line, right_line) in enumerate(zip(left_lines, right_lines, strict=True)):
        page.text(15, 235 + index * 7, left_line, pt=7.5)
        page.text(108, 235 + index * 7, right_line, pt=7.5)

    page.rect(0, 284, 210, 297, fill="F1F5F9")
    page.text(12, 286.5, "※掲載の外観完成予想図は計画段階の図面を基に描き起こしたもので、実際とは異なります。", pt=6)
    page.text(12, 291, f"宅地建物取引業 免許番号: TBD ／ 売主: {SELLER_NAME} TEL {CONTACT_PHONE} ／ 本チラシは架空の物件によるサンプルです", pt=6)


def _pdf_text_string(value: str) -> bytes:
    return b"<FEFF" + value.encode("utf-16-be").hex().upper().encode("ascii") + b">"


def _write_image_pdf(pages: list[Image.Image], *, title: str, fingerprint: str) -> bytes:
    """各ページを 1 枚のパレット画像（FlateDecode）として貼っただけの、文字レイヤーのない PDF を書き出す。"""
    width_pt, height_pt = _A4_POINTS
    kids = " ".join(f"{4 + index * 3} 0 R" for index in range(len(pages)))
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"),
        b"<< /Title " + _pdf_text_string(title) + b" /Author " + _pdf_text_string(_SAMPLE_AUTHOR)
        + b" /Creator (scripts/generate_workbench_samples.py) /Producer (Travel Marketing AI workbench sample generator)"
        + b" /CreationDate (D:20261201000000Z) /ModDate (D:20261201000000Z) /WorkbenchSampleRenderer ("
        + fingerprint.encode("ascii") + b") >>",
    ]
    for index, page in enumerate(pages):
        image_number, content_number = 5 + index * 3, 6 + index * 3
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt} {height_pt}] /Resources << /XObject << /Im{index} "
            f"{image_number} 0 R >> >> /Contents {content_number} 0 R >>".encode("ascii")
        )
        indexed = page.quantize(colors=48, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        highest = indexed.getextrema()[1]
        palette = bytes(indexed.getpalette()[: (highest + 1) * 3])
        data = zlib.compress(indexed.tobytes(), 9)
        objects.append(
            f"<< /Type /XObject /Subtype /Image /Width {indexed.width} /Height {indexed.height} /ColorSpace [/Indexed "
            f"/DeviceRGB {highest} <{palette.hex().upper()}>] /BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>"
            .encode("ascii") + b"\nstream\n" + data + b"\nendstream"
        )
        content = f"q {width_pt} 0 0 {height_pt} 0 0 cm /Im{index} Do Q".encode("ascii")
        objects.append(f"<< /Length {len(content)} >>".encode("ascii") + b"\nstream\n" + content + b"\nendstream")

    out = io.BytesIO()
    out.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_offset = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 3 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii"))
    return out.getvalue()


def build_maisoku_image_pdf() -> bytes:
    """P-001 第2期の画像マイソク（表: 外観・交通・代表住戸、裏: 8 住戸の価格表・間取り・物件概要）を画像 PDF にする。

    文字はすべて画素として描き、文字レイヤーを持たない（Content Understanding の OCR・表抽出の検証用）。
    Yu Gothic が見つからない環境では `SampleFontUnavailableError` を送出する。
    """
    font_paths = _maisoku_font_paths()
    front, back = _MaisokuPage(font_paths), _MaisokuPage(font_paths)
    _draw_maisoku_front(front)
    _draw_maisoku_back(back)
    return _write_image_pdf(
        [front.image, back.image],
        title=f"{PROPERTY_BY_ID[BROCHURE_PROPERTY_ID].name} 第2期 マイソク（画像 PDF サンプル）",
        fingerprint=_renderer_fingerprint(font_paths),
    )


SAMPLE_BUILDERS: dict[Path, Callable[[], bytes]] = {
    Path("real_estate") / "sample_brochure_draft.docx": build_real_estate_brochure_docx,
    Path("real_estate") / "sample_property_master.xlsx": build_property_master_xlsx,
    Path("legal_regulatory") / "sample_terms_draft.docx": build_legal_terms_docx,
}
# 日本語フォントで描画するため OS のフォント環境に依存するサンプル（フォントがない環境では生成・検証を省略する）
RASTER_SAMPLE_BUILDERS: dict[Path, Callable[[], bytes]] = {
    Path("real_estate") / "sample_maisoku_image.pdf": build_maisoku_image_pdf,
}


def _png_pixels(raw: bytes) -> bytes:
    with Image.open(io.BytesIO(raw)) as image:
        rgba = image.convert("RGBA")
        return f"{rgba.width}x{rgba.height}:".encode("ascii") + rgba.tobytes()


def _ooxml_entries(raw: bytes) -> list[tuple[str, bytes]]:
    """OOXML の ZIP エントリ名と展開後の内容（PNG は復号後の画素。zlib の実装差に左右されない比較用）を返す。"""
    entries: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            data = archive.read(info.filename)
            entries.append((info.filename, _png_pixels(data) if info.filename.lower().endswith(".png") else data))
    return entries


def _pdf_objects(raw: bytes) -> list[tuple[bytes, bytes]]:
    """生成した PDF のオブジェクト辞書（ストリーム長を伏せる）と復号後のストリームを返す（zlib の実装差に左右されない比較用）。"""
    objects: list[tuple[bytes, bytes]] = []
    position = 0
    while match := _PDF_OBJECT_RE.search(raw, position):
        header = match.group(2)
        if match.group(3) == b"stream\n":
            length_match = re.search(rb"/Length (\d+) >>$", header)
            if length_match is None:
                raise ValueError("PDF ストリームの長さを読み取れません")
            start = match.end()
            data = raw[start : start + int(length_match.group(1))]
            objects.append((re.sub(rb"/Length \d+", b"/Length *", header), zlib.decompress(data) if b"/FlateDecode" in header else data))
            position = start + len(data)
        else:
            objects.append((header, b""))
            position = match.end()
    return objects


def _pdf_renderer(raw: bytes) -> bytes | None:
    match = _PDF_RENDERER_RE.search(raw)
    return match.group(1) if match else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="同梱ファイルが再生成結果と一致するかだけを確認する")
    args = parser.parse_args(argv)
    validate_sample_world()
    mismatched: list[str] = []
    for relative, builder in SAMPLE_BUILDERS.items():
        payload = builder()
        target = SAMPLES_DIR / relative
        if args.check:
            if not target.is_file() or _ooxml_entries(target.read_bytes()) != _ooxml_entries(payload):
                mismatched.append(str(relative))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        print(f"wrote {target.relative_to(REPO_ROOT)} ({len(payload):,} bytes)")
    for relative, builder in RASTER_SAMPLE_BUILDERS.items():
        target = SAMPLES_DIR / relative
        if args.check and not target.is_file():
            mismatched.append(str(relative))
            continue
        try:
            payload = builder()
        except SampleFontUnavailableError as exc:
            print(f"skip {relative.as_posix()}: {exc}")
            continue
        if args.check:
            committed = target.read_bytes()
            if _pdf_renderer(committed) != _pdf_renderer(payload):
                print(f"skip {relative.as_posix()}: 生成時とフォント・描画ライブラリの版が異なるため画素の比較を省略しました")
            elif _pdf_objects(committed) != _pdf_objects(payload):
                mismatched.append(str(relative))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        print(f"wrote {target.relative_to(REPO_ROOT)} ({len(payload):,} bytes)")
    if mismatched:
        print("再生成結果と一致しないサンプル: " + ", ".join(mismatched), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
