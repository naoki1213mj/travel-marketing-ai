"""ワークベンチ「サンプルで体験」用の Office サンプル（Word 原本・物件台帳 Excel）を決定的に生成する。

生成物（すべて架空の会社・物件・連絡先のみ。実在の個人・顧客・本番ホスト名は含めない）:
- data/workbench_samples/real_estate/sample_brochure_draft.docx   : 新築分譲マンションの販売図面 Word 原本（営業ドラフト）
- data/workbench_samples/real_estate/sample_property_master.xlsx  : 5 物件の物件台帳（正本突合用）
- data/workbench_samples/legal_regulatory/sample_terms_draft.docx : 会員サービス利用規約・プライバシーポリシー改定ドラフト

ZIP エントリの日時・文書プロパティの作成/更新日時を固定し、同じライブラリ版なら何度実行してもバイト単位で同一の
ファイルを出力する。`--check` は再生成結果と同梱ファイルの ZIP エントリ名・展開後の内容の一致だけを確認する
（書き込まない。zlib の実装差による圧縮バイト列の違いは無視する）。

使い方:
    uv run python scripts/generate_workbench_samples.py
    uv run python scripts/generate_workbench_samples.py --check
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = REPO_ROOT / "data" / "workbench_samples"
_FIXED_DATETIME = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
_FIXED_ZIP_TIME = (2026, 12, 1, 0, 0, 0)
_FIXED_W3CDTF = b"2026-12-01T00:00:00Z"
_SAMPLE_AUTHOR = "Travel Marketing AI サンプル"
_FONT_EAST_ASIA = "Yu Gothic"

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
)
PROPERTY_MASTER_ROWS: tuple[tuple[object, ...], ...] = (
    ("P-001", "パークテラス中原", 8980, 66.0, "武蔵小杉駅", 640, "売主", "国土交通大臣(3)第12345号", date(2026, 12, 1), date(2027, 1, 31)),
    ("P-002", "サンプルフォレスト元住吉", 7480, 70.5, "元住吉駅", 480, "媒介", "神奈川県知事(2)第23456号", date(2026, 11, 15), date(2027, 1, 15)),
    ("P-003", "サンプルコート新丸子", 6280, 58.2, "新丸子駅", 320, "代理", "国土交通大臣(1)第34567号", date(2026, 12, 5), date(2027, 2, 5)),
    ("P-004", "サンプルヒルズ日吉", 9480, 78.3, "日吉駅", 1040, "売主", "国土交通大臣(3)第12345号", date(2026, 12, 10), date(2027, 2, 10)),
    ("P-005", "サンプルテラス向河原", 5980, 55.0, "向河原駅", 560, "媒介", "神奈川県知事(4)第45678号", date(2026, 11, 20), date(2027, 1, 20)),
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


def build_real_estate_brochure_docx() -> bytes:
    """不動産広告の販売図面 Word 原本（特定用語・徒歩分数・坪換算・正本と異なる価格・免許番号の仮表記を含む営業ドラフト）。"""
    doc = _new_document("パークテラス中原 販売図面（営業ドラフト）")
    doc.add_heading("新築分譲マンション「パークテラス中原」販売図面（営業ドラフト）", level=0)
    doc.add_paragraph("物件ID: P-001 ／ 物件名: パークテラス中原")

    doc.add_heading("キャッチコピー", level=1)
    doc.add_paragraph("駅近の特選住戸。将来も損をしない安心の資産形成を、この街で。")
    doc.add_paragraph("武蔵小杉の利便性と緑豊かな住環境を両立した、全86邸の新築分譲マンション。")

    doc.add_heading("物件概要", level=1)
    for line in (
        "販売価格: 8,780万円（税込）",
        "交通: 東急東横線「武蔵小杉」駅 徒歩5分（道路距離640m）",
        "専有面積: 66.0㎡（約25.0坪）／バルコニー面積: 10.2㎡",
    ):
        callout = doc.add_paragraph()
        run = callout.add_run(line)
        run.bold = True
        run.font.color.rgb = RGBColor(0x04, 0x78, 0x57)
        _shade(callout, "E8F5EF")
    _add_table(
        doc,
        [
            ("所在地", "神奈川県川崎市中原区小杉町3丁目（地番）"),
            ("間取り", "3LDK"),
            ("構造・規模", "鉄筋コンクリート造 地上15階建"),
            ("総戸数", "86戸"),
            ("管理費", "月額18,500円"),
            ("引渡予定", "2027年3月下旬"),
        ],
        ("項目", "内容"),
    )

    doc.add_heading("取引条件", level=1)
    doc.add_paragraph("取引態様: 売主")
    doc.add_paragraph("情報公開日: 2026年12月1日／次回更新予定日: 2027年1月31日")
    doc.add_paragraph("売主: サンプル不動産株式会社（本社: 東京都千代田区／TEL 03-0000-0000）")
    note = doc.add_paragraph("※掲載の外観完成予想図は計画段階の図面を基に描き起こしたもので、実際とは異なります。")
    note.runs[0].font.size = Pt(8)
    _set_footer(doc, "宅地建物取引業 免許番号: TBD ／ 本資料は架空の物件によるサンプルです")
    return _save_docx(doc)


def build_property_master_xlsx() -> bytes:
    """5 物件の物件台帳（P-001 パークテラス中原が販売図面の正本。セル単位の突合と引用に使う）。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物件台帳"
    props = workbook.properties
    props.creator = _SAMPLE_AUTHOR
    props.lastModifiedBy = _SAMPLE_AUTHOR
    props.title = "物件台帳（サンプル）"
    props.created = _FIXED_DATETIME.replace(tzinfo=None)
    props.modified = _FIXED_DATETIME.replace(tzinfo=None)
    sheet.append(list(PROPERTY_MASTER_HEADERS))
    for row in PROPERTY_MASTER_ROWS:
        sheet.append(list(row))

    header_fill = PatternFill(start_color="047857", end_color="047857", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = (10, 26, 14, 13, 13, 12, 10, 26, 13, 15)
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[sheet.cell(row=1, column=col).column_letter].width = width
    for row in sheet.iter_rows(min_row=1, max_row=len(PROPERTY_MASTER_ROWS) + 1):
        for cell in row:
            cell.border = border
            cell.font = Font(name=_FONT_EAST_ASIA, size=10, bold=cell.row == 1, color="FFFFFF" if cell.row == 1 else "1E293B")
            if cell.row == 1:
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif isinstance(cell.value, date):
                cell.number_format = "yyyy-mm-dd"
            elif cell.column == 3:
                cell.number_format = "#,##0"
            elif cell.column == 4:
                cell.number_format = "0.0"
    sheet.freeze_panes = "A2"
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


SAMPLE_BUILDERS = {
    Path("real_estate") / "sample_brochure_draft.docx": build_real_estate_brochure_docx,
    Path("real_estate") / "sample_property_master.xlsx": build_property_master_xlsx,
    Path("legal_regulatory") / "sample_terms_draft.docx": build_legal_terms_docx,
}


def _ooxml_entries(raw: bytes) -> list[tuple[str, bytes]]:
    """OOXML の ZIP エントリ名と展開後の内容（zlib の実装差に左右されない比較用）を返す。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return [(info.filename, archive.read(info.filename)) for info in archive.infolist()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="同梱ファイルが再生成結果と一致するかだけを確認する")
    args = parser.parse_args(argv)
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
    if mismatched:
        print("再生成結果と一致しないサンプル: " + ", ".join(mismatched), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
