"""PoC 精度・効果検証レポート（経営会議・稟議提出用）の PowerPoint / Word 生成。

`BenchmarkReport`（内蔵ゴールデン回帰 / 顧客実案件 PoC）から、合否判定・KPI・案件別結果・見逃しと
ルール調整提案・本番アーキテクチャとロードマップを含むレポートを生成する。

- 合否バッジは `report.poc_gate_status`（pass / fail / insufficient_evidence / not_applicable）だけで決め、
  不明な値を合格扱いにしない。内蔵ゴールデン回帰（not_applicable）は顧客 PoC の合否・工数短縮の試算を表示しない。
- 表紙・フッター（Word はページフッター）に Domain Pack バージョンと評価 Run ID を監査情報として記載する。
- PowerPoint (.pptx): 16:9・5 枚構成（案件が 10 件を超える場合は案件別結果スライドを改ページ）
- Word (.docx): エグゼクティブサマリ・案件別結果・アクションプラン・本番導入準備チェックリスト・免責事項
- すべての文字列は XML 非互換の制御文字を除去してから書き込む
"""

from __future__ import annotations

import io
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from src.domain_packs import get_domain_pack
from src.workbench_benchmark import (
    CUSTOM_REGULATION_RULE_IDS,
    POC_PASS_THRESHOLD_RECALL,
    calculator_rule_ids,
)
from src.workbench_export import _clean_xml

if TYPE_CHECKING:
    from src.domain_packs import DomainPack
    from src.workbench_benchmark import BenchmarkCaseResult, BenchmarkReport

FONT_NAME = "Yu Gothic UI"
CASES_PER_TABLE_SLIDE = 10
_MAX_CUSTOMER_NAME_CHARS = 80
_MAX_NOTES_CHARS = 4_000
_COVER_NOTES_CHARS = 300
_MAX_GROUP_LINES = 4
_JST = timezone(timedelta(hours=9))

NAVY = "1F4E78"
TEAL = "0E7490"
INK = "1E293B"
MUTED = "475569"
SURFACE = "F8FAFC"
ZEBRA = "F1F5F9"
BORDER = "CBD5E1"
EMERALD = "047857"
AMBER = "B45309"
ROSE = "BE123C"
SLATE = "475569"
WHITE = "FFFFFF"

_MODE_LABELS = {
    "customer_poc": "顧客実案件 PoC 評価",
    "golden_regression": "内蔵ゴールデンケース回帰評価",
}
# poc_gate_status → (バッジ文言, バッジ色)。未知の値は not_applicable と同じ中立表示にする（合格扱いにしない）
_GATE_BADGES: dict[str, tuple[str, str]] = {
    "pass": ("PoC 合格基準達成 (PASS)", EMERALD),
    "fail": ("PoC 基準未達 (要チューニング)", ROSE),
    "insufficient_evidence": ("データ不足（判定保留：違反ケース・正常ケース両方が必要）", AMBER),
    "not_applicable": ("社内回帰ベンチマーク（デモ参考値・顧客PoC判定対象外）", SLATE),
}
_UNREGISTERED_RUN_ID = "未登録（サーバー保存の評価 Run ではありません）"
_TABLE_HEADERS = ("案件ID", "タイトル", "期待", "検出", "見逃し", "誤指摘", "判定")

_MISS_ACTIONS = (
    "見逃し箇所の実際の表現を収集し、該当ルールのパターンへ表記揺れ・同義語を追加する",
    "必須記載ルールはキーワード群・正規表現を顧客の記載様式（帳票・定型文）に合わせて拡張する",
    "調整後は同じテンプレートで再ベンチマークし、正常原稿で誤報が増えていないことを確認する",
)
_FALSE_POSITIVE_ACTIONS = (
    "誤指摘が多いルールに除外条件（注記付き・否定文脈・固有名詞）を追加し、誤報を抑制する",
    "期待ルール ID の記入漏れ（実際は差し戻し対象だった）でないかを審査担当者と確認する",
)
_ZERO_MISS_NEXT_STEPS = (
    "部署・媒体・季節・差し戻し理由の異なる実案件へ広げ、20〜50 件規模で再計測する",
    "差し戻しにならなかった正常原稿を 2 割以上含め、誤報傾向を継続的に確認する",
    "新しい差し戻し事例を月次でテンプレートへ追加し、回帰ベンチマークを運用に組み込む",
)
_ROADMAP_PHASES = (
    (
        "Phase 1｜1 部署での本番運用（目安 1〜3 か月）",
        (
            "対象: PoC 部署の 1 業務（Domain Pack 1 種）・利用者 10〜30 名",
            "ゲート: 再現率 90% 以上・正常原稿の誤報 0 件を月次で維持",
            "運用: 差し戻し事例を月次でテンプレートへ追加し回帰ベンチマーク",
            "体制: 業務部門・法務・IT の 3 者で月次レビュー",
        ),
    ),
    (
        "Phase 2｜全社展開（目安 3〜12 か月）",
        (
            "複数部署・業種別 Domain Pack を Pack Studio で追加（所有者分離）",
            "Teams / SharePoint 連携と承認ハッシュ監査ログの内部監査連携",
            "利用量に応じて Regional Standard から Provisioned への移行を判断",
            "ガバナンス: 内部監査による承認ログ・ルール改定履歴の定期点検",
        ),
    ),
)
_ARCHITECTURE_ITEMS = (
    "推論: Microsoft Foundry（Japan East・Regional Standard → Provisioned）",
    "原本保管: Blob Storage（最大 50MB・WORM 不変ポリシー・共有キー無効）",
    "認証: Entra ID + OBO（利用者本人の権限で根拠検索・承認記録）",
    "ネットワーク: Container Apps VNet 統合・Private Endpoint・公開アクセス無効",
    "案件・監査: Cosmos DB（Serverless）+ 承認 SHA-256 ハッシュチェーン",
    "AI Gateway: API Management（Basic v2）でレート制御・利用量を可視化",
)
_COST_ITEMS = (
    "固定費目安: APIM Basic v2 約 $150 + AI Search Basic 約 $74（≒ 約 $224 / 月）",
    "従量課金: Foundry トークン・Blob Storage・Cosmos DB Serverless・Container Apps",
    "※ 参考値。リージョン・契約・利用量で変動するため Azure 料金計算ツールで要確認",
)
_CHECKLIST = (
    ("法務", "判定ルール・持ち込み規程の最新版を法務部門が承認し、改定時の更新責任者を定めた"),
    ("法務", "AI 指摘は判断支援であり、最終判断と責任は審査担当者にあることを社内規程に明記した"),
    ("法務", "本レポートの見逃し事例に対するルール調整内容を確認した"),
    ("業務部門", "対象業務・利用部署・月間審査件数と KPI（再現率・誤報ゼロ率・処理時間）を合意した"),
    ("業務部門", "差し戻し事例を月次で追加し再ベンチマークする運用担当者を決めた"),
    ("IT（情報システム）", "Entra ID サインイン・OBO 権限委任と利用者ロール（RBAC）を設定した"),
    ("IT（情報システム）", "Blob Storage（共有キー無効・Private Endpoint・WORM / バージョニング）と保持期間を設定した"),
    ("IT（情報システム）", "Japan East の Foundry モデル配備（Regional Standard / Provisioned）と容量を確保した"),
    ("内部監査", "承認 SHA-256 ハッシュチェーンと監査ログのエクスポート・検証手順を確認した"),
    ("内部監査", "原本・監査記録の保存期間と削除申請フローを定めた"),
)
_STANDARD_DISCLAIMERS = (
    "本レポートは PoC 期間中の計測結果を示すものであり、本番環境での精度・業務効果を保証するものではありません。",
    "AI による指摘は審査担当者の判断を支援するものであり、法的判断や最終承認を代替しません。",
    "記載の構成・コストは参考値です。最新の価格・リージョン提供状況は Microsoft 公式情報で確認してください。",
)


# ---------------------------------------------------------------------------
# 共通の集計・表示ヘルパー
# ---------------------------------------------------------------------------


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _ms(value: float) -> str:
    return f"{value:,.1f}" if value >= 1 else f"{value:.2f}"


def _safe(value: object, max_chars: int | None = None) -> str:
    text = _clean_xml(str(value or ""))
    if max_chars is not None and len(text) > max_chars:
        return text[: max_chars - 1] + "…"
    return text


def _gate_status(report: BenchmarkReport) -> str:
    status = str(getattr(report, "poc_gate_status", "") or "")
    return status if status in _GATE_BADGES else "not_applicable"


def _gate_label(report: BenchmarkReport) -> str:
    return _GATE_BADGES[_gate_status(report)][0]


def _gate_color(report: BenchmarkReport) -> str:
    return _GATE_BADGES[_gate_status(report)][1]


def _gate_criteria(report: BenchmarkReport) -> str:
    status = _gate_status(report)
    if status == "not_applicable":
        return "内蔵ゴールデンケースによる社内回帰の参考値です。顧客 PoC の合否は顧客の実案件（違反ケース・正常ケースの両方）で判定します"
    criteria = f"判定基準: 再現率 {POC_PASS_THRESHOLD_RECALL * 100:.0f}% 以上 かつ 正常原稿の誤報 0 件"
    if status == "insufficient_evidence":
        return (
            f"{criteria}（判定には違反ケースと正常対照ケースの両方が必要。現在: 期待指摘 {_expected_total(report)} 件・"
            f"正常対照 {report.clean_control_cases} 件）"
        )
    return criteria


def _expected_total(report: BenchmarkReport) -> int:
    return report.true_positives + report.false_negatives


def _run_id_text(report: BenchmarkReport) -> str:
    return _safe(report.evaluation_run_id, 64) or _UNREGISTERED_RUN_ID


def _audit_line(report: BenchmarkReport) -> str:
    return f"Domain Pack {report.domain_id} v{report.pack_version}｜評価 Run ID: {_run_id_text(report)}"


def _pack_label(report: BenchmarkReport, pack: DomainPack | None) -> str:
    name = report.pack_name or (pack.name if pack is not None else "")
    suffix = f"{report.domain_id} v{report.pack_version}"
    return f"{name}（{suffix}）" if name else suffix


def _clean_passed_count(report: BenchmarkReport) -> int:
    return sum(1 for r in report.case_results if r.is_clean_control and not r.false_positive_rule_ids)


def _clean_failed_count(report: BenchmarkReport) -> int:
    return sum(1 for r in report.case_results if r.is_clean_control and r.false_positive_rule_ids)


def _clean_rate_text(report: BenchmarkReport) -> str:
    return _pct(report.clean_control_pass_rate) if report.clean_control_cases else "対象なし"


def _recall_text(report: BenchmarkReport) -> str:
    return _pct(report.recall) if _expected_total(report) else "算出不可（期待指摘 0 件）"


def _report_date() -> str:
    return datetime.now(_JST).strftime("%Y年%m月%d日")


def _rule_titles(report: BenchmarkReport, pack: DomainPack | None) -> dict[str, str]:
    """ルール ID → タイトル（引数 Pack 優先。未指定時は同一バージョンの登録済み Pack のみ参照）。"""
    resolved = pack
    if resolved is None:
        candidate = get_domain_pack(report.domain_id)
        if candidate is not None and candidate.version == report.pack_version:
            resolved = candidate
    titles = {rule_id: title for rule_id, _severity, title in CUSTOM_REGULATION_RULE_IDS}
    titles.update({rule_id: title for rule_id, _severity, _category, title in calculator_rule_ids(report.domain_id)})
    if resolved is not None:
        titles.update({rule.rule_id: rule.title for rule in resolved.rules})
        titles.update({item.rule_id: item.title for item in resolved.required_items})
    return titles


def _grouped(rule_ids: list[tuple[str, str]]) -> list[tuple[str, int, list[str]]]:
    """(rule_id, case_id) の組をルール単位に集計し、件数の多い順に返す。"""
    counts = Counter(rule_id for rule_id, _ in rule_ids)
    cases: dict[str, list[str]] = {}
    for rule_id, case_id in rule_ids:
        bucket = cases.setdefault(rule_id, [])
        if case_id not in bucket:
            bucket.append(case_id)
    return [(rule_id, count, cases[rule_id]) for rule_id, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def _missed_pairs(report: BenchmarkReport) -> list[tuple[str, str]]:
    return [(str(item.get("missed_rule_id", "")), str(item.get("case_id", ""))) for item in report.missed_summary]


def _false_positive_pairs(report: BenchmarkReport) -> list[tuple[str, str]]:
    return [(rule_id, r.case_id) for r in report.case_results for rule_id in r.false_positive_rule_ids]


def _id_list(ids: list[str], *, limit: int | None = None, each_chars: int | None = None) -> str:
    if not ids:
        return "—"
    shown = ids if limit is None else ids[:limit]
    text = ", ".join(_safe(i, each_chars) for i in shown)
    if limit is not None and len(ids) > limit:
        text += f" 他{len(ids) - limit}"
    return text


def _expected_text(result: BenchmarkCaseResult, *, limit: int | None = None, each_chars: int | None = None) -> str:
    if result.is_clean_control and not result.expected_rule_ids:
        return "（正常対照）"
    return _id_list(result.expected_rule_ids, limit=limit, each_chars=each_chars)


def _verdict(result: BenchmarkCaseResult) -> str:
    return "合格" if result.passed else "要調整"


def _labor_lines(report: BenchmarkReport) -> tuple[str, str]:
    """想定工数短縮（顧客が現行手作業時間を入力し、PoC 合格基準を達成した場合だけ試算を提示する）。"""
    status = _gate_status(report)
    if status == "not_applicable":
        return "対象外", "社内回帰ベンチマークのため、顧客業務の工数短縮は試算しません"
    if report.estimated_minutes_saved_per_case is None or report.avg_manual_minutes is None:
        return "未算出", "テンプレートの「現行手作業時間(分)」を入力すると算出します"
    if status == "insufficient_evidence":
        return "判定保留", "違反ケースと正常ケースの両方で PoC 合格基準を満たした後に試算を提示します"
    if status != "pass":
        return "判定保留", "PoC 基準未達のため試算を提示しません（ルール調整・再計測で基準達成後に提示）"
    saved = report.estimated_minutes_saved_per_case
    after = max(report.avg_manual_minutes - saved, 0.0)
    return (
        f"約 {saved:.1f} 分 / 件",
        f"現行 平均 {report.avg_manual_minutes:.1f} 分 → AI 支援後 約 {after:.1f} 分（人の最終確認を含む）"
        f"・月 100 件なら約 {saved * 100 / 60:.0f} 時間 / 月（試算）",
    )


def _scope_caveats(report: BenchmarkReport) -> list[str]:
    return [
        "本値は Domain Pack の決定的ルール照合（表現ルール・必須記載・持ち込み規程）の計測値で、"
        "LLM 文脈補助・Foundry IQ 根拠検索による追加指摘は含みません。",
        f"対象 {report.total_cases} 件の結果です。件数が少ないほど誤差が大きいため、20〜50 件規模での再計測を推奨します。",
        "処理時間はサーバー上の決定的照合の実測値で、通信・LLM 呼び出し・人の確認時間は含みません。",
        "最終的な採否・承認判断は審査担当者が行います（AI は判断支援であり、法的判断を代替しません）。",
    ]


# ---------------------------------------------------------------------------
# PowerPoint
# ---------------------------------------------------------------------------


def _rgb(hex_color: str):
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(hex_color)


def _style_run(run, *, size: float, bold: bool = False, color: str = INK) -> None:
    """日本語（East Asian）フォントも含めて Yu Gothic UI を明示指定する。"""
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    font = run.font
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = _rgb(color)
    font.name = FONT_NAME
    r_pr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        element = r_pr.find(qn(tag))
        if element is None:
            element = r_pr.makeelement(qn(tag), {})
            r_pr.append(element)
        element.set("typeface", FONT_NAME)


def _fill_text_frame(
    text_frame,
    lines: list[tuple[str, float, bool, str]],
    *,
    align=None,
    space_after: float = 4,
) -> None:
    from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN
    from pptx.util import Pt

    text_frame.word_wrap = True
    text_frame.auto_size = MSO_AUTO_SIZE.NONE
    for idx, (text, size, bold, color) in enumerate(lines):
        paragraph = text_frame.paragraphs[0] if idx == 0 else text_frame.add_paragraph()
        run = paragraph.add_run()
        run.text = _safe(text)
        _style_run(run, size=size, bold=bold, color=color)
        paragraph.space_after = Pt(space_after)
        # オートシェイプ既定の中央揃えを引き継がず、明示しない限り左揃えにする
        paragraph.alignment = align if align is not None else PP_ALIGN.LEFT


def _add_textbox(slide, left: float, top: float, width: float, height: float, lines, *, align=None, anchor=None):
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches

    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.margin_left = tf.margin_right = Inches(0.04)
    tf.margin_top = tf.margin_bottom = Inches(0.02)
    tf.vertical_anchor = anchor if anchor is not None else MSO_ANCHOR.TOP
    _fill_text_frame(tf, lines, align=align)
    return box


def _add_rect(slide, left: float, top: float, width: float, height: float, fill: str):
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(fill)
    shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def _add_card(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    lines,
    *,
    fill: str = SURFACE,
    line: str | None = BORDER,
    align=None,
    anchor=None,
    padding: float = 0.18,
):
    """角丸カード（テキストはカード自身のテキスト枠に入れ、重なりのないレイアウトにする）。"""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches, Pt

    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    shape.adjustments[0] = 0.06
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(fill)
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = _rgb(line)
        shape.line.width = Pt(0.75)
    shape.shadow.inherit = False
    tf = shape.text_frame
    tf.margin_left = tf.margin_right = Inches(padding)
    tf.margin_top = tf.margin_bottom = Inches(padding * 0.8)
    tf.vertical_anchor = anchor if anchor is not None else MSO_ANCHOR.TOP
    _fill_text_frame(tf, lines, align=align)
    return shape


def _add_header(slide, title: str, subtitle: str) -> None:
    _add_rect(slide, 0, 0, 13.333, 0.12, TEAL)
    _add_textbox(slide, 0.6, 0.32, 12.13, 0.62, [(title, 24, True, NAVY)])
    _add_textbox(slide, 0.6, 0.94, 12.13, 0.42, [(subtitle, 13, False, MUTED)])


def _add_footer(slide, label: str, page_no: int, total_pages: int) -> None:
    from pptx.enum.text import PP_ALIGN

    _add_textbox(slide, 0.6, 7.04, 9.4, 0.3, [(label, 9.5, False, MUTED)])
    _add_textbox(slide, 10.73, 7.04, 2.0, 0.3, [(f"{page_no} / {total_pages}", 9.5, False, MUTED)], align=PP_ALIGN.RIGHT)


def _style_table_cell(cell, text: str, *, size: float, bold: bool, color: str, fill: str) -> None:
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches

    cell.fill.solid()
    cell.fill.fore_color.rgb = _rgb(fill)
    cell.margin_left = cell.margin_right = Inches(0.06)
    cell.margin_top = cell.margin_bottom = Inches(0.03)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf = cell.text_frame
    tf.word_wrap = True
    paragraph = tf.paragraphs[0]
    run = paragraph.add_run()
    run.text = _safe(text)
    _style_run(run, size=size, bold=bold, color=color)


def _cover_slide(prs, report: BenchmarkReport, pack: DomainPack | None, customer_name: str, notes: str, total: int):
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN

    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _add_rect(slide, 0, 0, 0.32, 7.5, NAVY)
    _add_rect(slide, 0.32, 0, 0.08, 7.5, TEAL)
    _add_textbox(slide, 0.9, 0.85, 11.8, 0.42, [("EXECUTIVE POC EVALUATION REPORT", 12, True, TEAL)])
    _add_textbox(slide, 0.9, 1.3, 11.8, 0.9, [("PoC 精度・効果検証レポート", 36, True, NAVY)])
    headline = f"{customer_name} 御中" if customer_name else "審査業務 AI 支援 PoC 評価結果"
    _add_textbox(slide, 0.9, 2.25, 11.8, 0.6, [(headline, 22, False, INK)])
    _add_rect(slide, 0.9, 3.02, 6.3, 0.02, BORDER)
    meta = [
        (f"Domain Pack: {_pack_label(report, pack)}", 13, False, INK),
        (f"評価モード: {_MODE_LABELS.get(report.evaluation_mode, report.evaluation_mode)}", 13, False, INK),
        (f"対象案件: {report.total_cases} 件（うち正常対照 {report.clean_control_cases} 件）", 13, False, INK),
        (f"評価 Run ID: {_run_id_text(report)}", 13, False, INK),
        (f"作成日: {_report_date()}", 13, False, INK),
    ]
    _add_textbox(slide, 0.9, 3.18, 6.3, 1.85, meta)
    gate_label = _gate_label(report)
    _add_card(
        slide,
        0.9,
        5.15,
        6.3,
        0.78,
        [(gate_label, 20 if len(gate_label) <= 20 else 14, True, WHITE)],
        fill=_gate_color(report),
        line=None,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
        padding=0.1,
    )
    _add_textbox(
        slide,
        0.9,
        6.03,
        6.3,
        0.85,
        [
            (_gate_criteria(report), 10.5, False, MUTED),
            (f"実績: 再現率 {_recall_text(report)}・正常原稿 誤報ゼロ率 {_clean_rate_text(report)}", 10.5, False, MUTED),
        ],
    )
    if notes:
        side = [("備考", 14, True, NAVY), (_safe(notes, _COVER_NOTES_CHARS), 11.5, False, INK)]
    else:
        side = [
            ("評価ハイライト", 14, True, NAVY),
            (f"再現率 Recall: {_recall_text(report)}", 13, False, INK),
            (f"誤指摘率 FDR: {_pct(report.false_discovery_rate)}", 13, False, INK),
            (f"正常原稿 誤報ゼロ率: {_clean_rate_text(report)}", 13, False, INK),
            (f"平均処理時間: {_ms(report.avg_elapsed_ms)} ms / 件", 13, False, INK),
        ]
    _add_card(slide, 7.6, 3.18, 5.13, 3.47, side)
    _add_footer(slide, _footer_label(report, ""), 1, total)
    if notes:
        slide.notes_slide.notes_text_frame.text = _safe(notes, _MAX_NOTES_CHARS)


def _footer_label(report: BenchmarkReport, subject: str) -> str:
    """全スライド共通の監査フッター（Pack バージョン・評価 Run ID を必ず先頭に置き、切り詰めで欠落させない）。"""
    label = f"PoC レポート｜{_audit_line(report)}"
    return f"{label}｜{_safe(subject, 40)}" if subject else label


def _kpi_slide(prs, report: BenchmarkReport, footer: str, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _add_header(
        slide,
        "エグゼクティブ KPI サマリ",
        f"{_MODE_LABELS.get(report.evaluation_mode, report.evaluation_mode)}・{_gate_label(report)}",
    )
    tp, fn, fp = report.true_positives, report.false_negatives, report.false_positives
    if tp + fn:
        recall_color = EMERALD if tp / (tp + fn) >= POC_PASS_THRESHOLD_RECALL else ROSE
    else:
        recall_color = MUTED
    clean_ok = _clean_failed_count(report) == 0
    kpis = [
        ("対象案件数", f"{report.total_cases} 件", f"うち正常対照 {report.clean_control_cases} 件", NAVY),
        ("再現率 Recall", _pct(report.recall) if tp + fn else "算出不可", f"検出 {tp} / 期待 {tp + fn}", recall_color),
        ("誤指摘率 FDR", _pct(report.false_discovery_rate), f"誤指摘 {fp} / 検出 {tp + fp}", ROSE if fp else EMERALD),
        (
            "正常原稿 誤報ゼロ率",
            _clean_rate_text(report),
            f"誤報なし {_clean_passed_count(report)} / {report.clean_control_cases} 件"
            if report.clean_control_cases
            else "正常原稿を含めると誤報傾向を測定できます",
            (EMERALD if clean_ok else ROSE) if report.clean_control_cases else MUTED,
        ),
    ]
    card_w = (12.13 - 3 * 0.25) / 4
    for idx, (label, value, detail, color) in enumerate(kpis):
        _add_card(
            slide,
            0.6 + idx * (card_w + 0.25),
            1.6,
            card_w,
            1.6,
            [(label, 12.5, False, MUTED), (value, 26, True, color), (detail, 10.5, False, MUTED)],
        )

    wide_w = (12.13 - 0.25) / 2
    labor_value, labor_detail = _labor_lines(report)
    _add_card(
        slide,
        0.6,
        3.42,
        wide_w,
        1.45,
        [
            ("実測処理時間", 12.5, False, MUTED),
            (f"平均 {_ms(report.avg_elapsed_ms)} ms / 件", 20, True, TEAL),
            (f"合計 {report.total_elapsed_ms:,} ms（{report.total_cases} 件・サーバー上の決定的照合の実測値）", 10.5, False, MUTED),
        ],
    )
    _add_card(
        slide,
        0.6 + wide_w + 0.25,
        3.42,
        wide_w,
        1.45,
        [
            ("想定工数短縮", 12.5, False, MUTED),
            (labor_value, 20, True, EMERALD if labor_value.startswith("約") else MUTED),
            (labor_detail, 10, False, MUTED),
        ],
    )
    caveats = [("計測範囲と留意事項", 12.5, True, NAVY)] + [(f"• {line}", 10.5, False, INK) for line in _scope_caveats(report)]
    _add_card(slide, 0.6, 5.08, 12.13, 1.74, caveats, fill=WHITE)
    _add_footer(slide, footer, 2, total)


def _case_table_slides(prs, report: BenchmarkReport, footer: str, total: int) -> None:
    from pptx.util import Inches

    results = list(report.case_results)
    pages = max(1, (len(results) + CASES_PER_TABLE_SLIDE - 1) // CASES_PER_TABLE_SLIDE)
    passed = sum(1 for r in results if r.passed)
    col_widths = (1.4, 3.3, 1.9, 1.9, 1.35, 1.35, 0.93)
    for page in range(pages):
        chunk = results[page * CASES_PER_TABLE_SLIDE : (page + 1) * CASES_PER_TABLE_SLIDE]
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        page_label = f"（{page + 1}/{pages}）" if pages > 1 else ""
        _add_header(
            slide,
            f"案件別評価結果{page_label}",
            f"全 {len(results)} 件中 合格 {passed} 件・要調整 {len(results) - passed} 件（判定: 見逃しと誤指摘がともに 0 件で合格）",
        )
        rows = len(chunk) + 1
        frame = slide.shapes.add_table(rows, len(_TABLE_HEADERS), Inches(0.6), Inches(1.55), Inches(12.13), Inches(0.44 * rows))
        table = frame.table
        for idx, width in enumerate(col_widths):
            table.columns[idx].width = Inches(width)
        for row_idx in range(rows):
            table.rows[row_idx].height = Inches(0.44)
        for col_idx, header in enumerate(_TABLE_HEADERS):
            _style_table_cell(table.cell(0, col_idx), header, size=11, bold=True, color=WHITE, fill=NAVY)
        for row_idx, result in enumerate(chunk, 1):
            fill = WHITE if row_idx % 2 else ZEBRA
            values = (
                (_safe(result.case_id, 16), INK, False),
                (_safe(result.title, 20), INK, False),
                (_expected_text(result, limit=2, each_chars=14), INK, False),
                (_id_list(result.detected_rule_ids, limit=2, each_chars=14), INK, False),
                (_id_list(result.missed_rule_ids, limit=1, each_chars=14), ROSE if result.missed_rule_ids else MUTED, False),
                (
                    _id_list(result.false_positive_rule_ids, limit=1, each_chars=14),
                    AMBER if result.false_positive_rule_ids else MUTED,
                    False,
                ),
                (_verdict(result), EMERALD if result.passed else ROSE, True),
            )
            for col_idx, (text, color, bold) in enumerate(values):
                _style_table_cell(table.cell(row_idx, col_idx), text, size=10.5, bold=bold, color=color, fill=fill)
        _add_footer(slide, footer, 3 + page, total)


def _group_lines(groups: list[tuple[str, int, list[str]]], titles: dict[str, str]) -> list[tuple[str, float, bool, str]]:
    lines: list[tuple[str, float, bool, str]] = []
    for rule_id, count, case_ids in groups[:_MAX_GROUP_LINES]:
        title = titles.get(rule_id, "")
        label = f"{_safe(rule_id, 20)}（{_safe(title, 18)}）" if title else _safe(rule_id, 20)
        lines.append((f"• {label}: {count} 件 — 例: {_id_list(case_ids, limit=2, each_chars=14)}", 11, False, INK))
    if len(groups) > _MAX_GROUP_LINES:
        lines.append((f"ほか {len(groups) - _MAX_GROUP_LINES} ルールは Word レポートを参照", 10.5, False, MUTED))
    return lines


def _findings_slide(prs, report: BenchmarkReport, titles: dict[str, str], footer: str, page_no: int, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _add_header(slide, "見逃し・誤指摘とルール調整の提案", "再現率・誤指摘率を左右したルールと、次回計測までのチューニング方針")
    missed_groups = _grouped(_missed_pairs(report))
    fp_groups = _grouped(_false_positive_pairs(report))
    col_w = (12.13 - 0.25) / 2

    left: list[tuple[str, float, bool, str]] = [("見逃し（再現率を下げる要因）", 14, True, NAVY)]
    if missed_groups:
        left.append((f"見逃し {report.false_negatives} 件（{len(missed_groups)} ルール）", 18, True, ROSE))
        left.extend(_group_lines(missed_groups, titles))
    elif not _expected_total(report):
        left.append(("評価不可（期待指摘 0 件）", 18, True, AMBER))
        left.append(("違反ケース（期待ルールIDあり）が含まれていないため、見逃しを評価できません。", 12, False, INK))
    else:
        left.append(("見逃し 0 件", 20, True, EMERALD))
        left.append(
            (f"対象 {report.total_cases} 件・期待 {report.true_positives} 件のルール指摘をすべて検出しました。", 12, False, INK)
        )
    _add_card(slide, 0.6, 1.55, col_w, 2.8, left)

    right: list[tuple[str, float, bool, str]] = [("誤指摘（誤指摘率 FDR を上げる要因）", 14, True, NAVY)]
    has_expected = _expected_total(report) > 0
    has_clean_controls = report.clean_control_cases > 0
    insufficient = _gate_status(report) == "insufficient_evidence"
    if fp_groups:
        right.append((f"誤指摘 {report.false_positives} 件（{len(fp_groups)} ルール）", 18, True, AMBER))
        right.extend(_group_lines(fp_groups, titles))
    elif not has_clean_controls:
        right.append(("評価不可（正常対照 0 件）", 18, True, AMBER))
        right.append(("正常対照ケースが未入力のため、誤指摘率（FPR）を十分に評価できません。", 12, False, INK))
    elif not has_expected:
        right.append(("正常対照での誤指摘 0 件", 18, True, EMERALD))
        right.append(("正常対照ケースでは誤指摘 0 件でしたが、違反ケースが未入力です。", 12, False, INK))
    else:
        right.append(("誤指摘 0 件", 20, True, EMERALD))
        right.append(("正常原稿・違反原稿とも、期待外のルール指摘はありませんでした。", 12, False, INK))
    _add_card(slide, 0.6 + col_w + 0.25, 1.55, col_w, 2.8, right)

    actions: list[str] = []
    if insufficient:
        if not has_expected:
            actions.append("違反ケース（期待ルールIDあり）を追加し、再現率と見逃し件数を計測してください。")
        if not has_clean_controls:
            actions.append("正常対照ケース（指摘ゼロが正解の原稿）を追加し、誤指摘率（FPR）を計測してください。")
    if missed_groups:
        actions.extend(_MISS_ACTIONS)
    if fp_groups:
        actions.extend(_FALSE_POSITIVE_ACTIONS)
    if insufficient:
        heading = "次のステップ（評価データの追加が必要）"
    elif actions:
        heading = "推奨チューニングと再計測"
    else:
        heading = "次のステップ（見逃し・誤指摘 0 件）"
        actions.extend(_ZERO_MISS_NEXT_STEPS)
    _add_card(
        slide,
        0.6,
        4.55,
        12.13,
        2.25,
        [(heading, 14, True, TEAL), *[(f"• {action}", 12, False, INK) for action in actions]],
        fill=WHITE,
    )
    _add_footer(slide, footer, page_no, total)


def _roadmap_slide(prs, footer: str, page_no: int, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _add_header(slide, "本番アーキテクチャと導入ロードマップ", "1 部署での本番運用から全社展開へ、ガバナンスとコストを段階的に拡張")
    col_w = (12.13 - 0.25) / 2
    for idx, (title, items) in enumerate(_ROADMAP_PHASES):
        _add_card(
            slide,
            0.6,
            1.55 + idx * 2.7,
            col_w,
            2.5,
            [(title, 14, True, NAVY if idx == 0 else TEAL), *[(f"• {item}", 12, False, INK) for item in items]],
        )
    right_x = 0.6 + col_w + 0.25
    _add_card(
        slide,
        right_x,
        1.55,
        col_w,
        3.2,
        [("本番アーキテクチャ（推奨構成）", 14, True, NAVY), *[(f"• {item}", 11.5, False, INK) for item in _ARCHITECTURE_ITEMS]],
    )
    _add_card(
        slide,
        right_x,
        4.95,
        col_w,
        1.8,
        [("月額参考コスト", 14, True, NAVY), *[(item, 11, False, INK if i < 2 else MUTED) for i, item in enumerate(_COST_ITEMS)]],
        fill=WHITE,
    )
    _add_footer(slide, footer, page_no, total)

def export_poc_report_pptx(
    report: BenchmarkReport,
    *,
    customer_name: str = "",
    notes: str = "",
    pack: DomainPack | None = None,
) -> bytes:
    """経営会議・稟議提出用の PoC 精度・効果検証レポート（16:9・5 枚 + 案件別結果の改ページ）を生成する。"""
    from pptx import Presentation
    from pptx.util import Inches

    customer = _safe(customer_name.strip(), _MAX_CUSTOMER_NAME_CHARS)
    note_text = _safe(notes.strip(), _MAX_NOTES_CHARS)
    titles = _rule_titles(report, pack)
    table_pages = max(1, (len(report.case_results) + CASES_PER_TABLE_SLIDE - 1) // CASES_PER_TABLE_SLIDE)
    total = 4 + table_pages
    footer = _footer_label(report, customer or report.pack_name or (pack.name if pack is not None else ""))

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    _cover_slide(prs, report, pack, customer, note_text, total)
    _kpi_slide(prs, report, footer, total)
    _case_table_slides(prs, report, footer, total)
    _findings_slide(prs, report, titles, footer, 3 + table_pages, total)
    _roadmap_slide(prs, footer, 4 + table_pages, total)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _docx_style_fonts(doc) -> None:
    """本文・見出しの欧文 / 和文フォントを Yu Gothic UI に統一し、見出しを Navy にする。"""
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    for style_name, size, color in (
        ("Normal", 10.5, INK),
        ("Title", 24, NAVY),
        ("Heading 1", 15, NAVY),
        ("Heading 2", 12.5, TEAL),
    ):
        style = doc.styles[style_name]
        style.font.name = FONT_NAME
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        r_fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            r_fonts.attrib.pop(qn(attr), None)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            r_fonts.set(qn(attr), FONT_NAME)


def _docx_shade(cell, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    tc_pr.append(shading)


def _docx_set_cell(cell, text: str, *, bold: bool = False, color: str = INK, size: float = 9, fill: str | None = None):
    from docx.shared import Pt, RGBColor

    cell.text = ""
    run = cell.paragraphs[0].add_run(_safe(text))
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    if fill:
        _docx_shade(cell, fill)


def _docx_table(doc, headers: tuple[str, ...], rows: list[tuple[str, ...]], widths_cm: tuple[float, ...]):
    """Navy ヘッダー（改ページ時に繰り返し）・縞模様・固定列幅の表を追加する。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm

    table = doc.add_table(rows=len(rows) + 1, cols=len(headers))
    table.style = "Table Grid"
    table.autofit = False
    for row in table.rows:
        cant_split = OxmlElement("w:cantSplit")
        cant_split.set(qn("w:val"), "true")
        row._tr.get_or_add_trPr().append(cant_split)
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    tr_pr.append(repeat)
    for col_idx, header in enumerate(headers):
        _docx_set_cell(table.rows[0].cells[col_idx], header, bold=True, color=WHITE, fill=NAVY)
    for row_idx, values in enumerate(rows, 1):
        fill = ZEBRA if row_idx % 2 == 0 else None
        for col_idx, value in enumerate(values):
            _docx_set_cell(table.rows[row_idx].cells[col_idx], value, fill=fill)
    for row in table.rows:
        for col_idx, width in enumerate(widths_cm):
            row.cells[col_idx].width = Cm(width)
    return table


def _docx_bullets(doc, items) -> None:
    for item in items:
        doc.add_paragraph(_safe(item), style="List Bullet")


def export_poc_report_docx(
    report: BenchmarkReport,
    *,
    customer_name: str = "",
    notes: str = "",
    pack: DomainPack | None = None,
) -> bytes:
    """稟議・導入判断用の正式な PoC 精度・効果検証レポート（Word）を生成する。"""
    from docx import Document
    from docx.shared import Cm, Pt, RGBColor

    customer = _safe(customer_name.strip(), _MAX_CUSTOMER_NAME_CHARS)
    note_text = _safe(notes.strip(), _MAX_NOTES_CHARS)
    titles = _rule_titles(report, pack)
    mode_label = _MODE_LABELS.get(report.evaluation_mode, report.evaluation_mode)

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.0)
    section.top_margin = section.bottom_margin = Cm(2.0)
    _docx_style_fonts(doc)

    doc.add_heading("PoC 精度・効果検証レポート", level=0)
    if customer:
        doc.add_paragraph(f"{customer} 御中")
    _docx_table(
        doc,
        ("項目", "内容"),
        [
            ("顧客名", customer or "（未記入）"),
            ("Domain Pack", _pack_label(report, pack)),
            ("Pack バージョン", f"v{report.pack_version}"),
            ("評価モード", mode_label),
            ("評価 Run ID", _run_id_text(report)),
            ("作成日", _report_date()),
            ("PoC 合否判定", _gate_label(report)),
        ],
        (4.0, 13.0),
    )
    footer_paragraph = section.footer.paragraphs[0]
    footer_paragraph.text = ""
    footer_run = footer_paragraph.add_run(_safe(f"PoC 精度・効果検証レポート｜{_audit_line(report)}｜作成日 {_report_date()}"))
    footer_run.font.size = Pt(8)
    footer_run.font.color.rgb = RGBColor.from_string(MUTED)

    doc.add_heading("1. エグゼクティブサマリ", level=1)
    gate_paragraph = doc.add_paragraph()
    gate_run = gate_paragraph.add_run(_gate_label(report))
    gate_run.font.bold = True
    gate_run.font.size = Pt(13)
    gate_run.font.color.rgb = RGBColor.from_string(_gate_color(report))
    doc.add_paragraph(
        _safe(
            f"対象 {report.total_cases} 件（うち正常対照 {report.clean_control_cases} 件）の審査案件で、再現率 {_recall_text(report)}・"
            f"誤指摘率 FDR {_pct(report.false_discovery_rate)}・正常原稿 誤報ゼロ率 {_clean_rate_text(report)} を計測しました。"
            f"{_gate_criteria(report)}。"
        )
    )
    labor_value, labor_detail = _labor_lines(report)
    tp, fn, fp = report.true_positives, report.false_negatives, report.false_positives
    _docx_table(
        doc,
        ("指標", "計測値", "判定基準・補足"),
        [
            ("対象案件数", f"{report.total_cases} 件", f"うち正常対照 {report.clean_control_cases} 件"),
            ("再現率 Recall", _recall_text(report), f"検出 {tp} / 期待 {tp + fn}（基準 {POC_PASS_THRESHOLD_RECALL * 100:.0f}% 以上）"),
            ("適合率 Precision", _pct(report.precision), f"正しい指摘 {tp} / 全指摘 {tp + fp}"),
            ("誤指摘率 FDR", _pct(report.false_discovery_rate), "FDR = 1 - Precision"),
            (
                "正常原稿 誤報ゼロ率",
                _clean_rate_text(report),
                f"基準: 正常原稿の誤報 0 件（誤報なし {_clean_passed_count(report)} / {report.clean_control_cases} 件）",
            ),
            ("平均処理時間", f"{_ms(report.avg_elapsed_ms)} ms / 件", f"合計 {report.total_elapsed_ms:,} ms（サーバー上の決定的照合の実測値）"),
            (
                "現行手作業時間（平均）",
                f"{report.avg_manual_minutes:.1f} 分 / 件" if report.avg_manual_minutes is not None else "未入力",
                "PoC テンプレートの入力値",
            ),
            ("想定工数短縮", labor_value, labor_detail),
        ],
        (4.5, 4.0, 8.5),
    )
    doc.add_heading("計測範囲と留意事項", level=2)
    _docx_bullets(doc, _scope_caveats(report))

    doc.add_heading("2. 案件別評価結果", level=1)
    _docx_table(
        doc,
        _TABLE_HEADERS,
        [
            (
                r.case_id,
                r.title,
                _expected_text(r),
                _id_list(r.detected_rule_ids),
                _id_list(r.missed_rule_ids),
                _id_list(r.false_positive_rule_ids),
                _verdict(r),
            )
            for r in report.case_results
        ],
        (2.8, 3.5, 2.4, 2.4, 2.0, 2.0, 1.9),
    )

    doc.add_heading("3. 見逃し・誤指摘とアクションプラン", level=1)
    doc.add_heading("3.1 見逃し（再現率を下げる要因）", level=2)
    if report.missed_summary:
        _docx_table(
            doc,
            ("案件ID", "タイトル", "見逃しルールID", "ルール名"),
            [
                (
                    str(item.get("case_id", "")),
                    str(item.get("title", "")),
                    str(item.get("missed_rule_id", "")),
                    titles.get(str(item.get("missed_rule_id", "")), "—"),
                )
                for item in report.missed_summary
            ],
            (2.6, 5.4, 3.0, 6.0),
        )
    else:
        doc.add_paragraph(
            "違反ケース（期待ルールIDあり）が含まれていないため、見逃しは評価できません。"
            if not _expected_total(report)
            else f"見逃しはありません。対象 {report.total_cases} 件・期待 {report.true_positives} 件のルール指摘をすべて検出しました。"
        )
    doc.add_heading("3.2 誤指摘（誤指摘率 FDR を上げる要因）", level=2)
    fp_pairs = _false_positive_pairs(report)
    if fp_pairs:
        case_titles = {r.case_id: r.title for r in report.case_results}
        _docx_table(
            doc,
            ("案件ID", "タイトル", "誤指摘ルールID", "ルール名"),
            [(case_id, case_titles.get(case_id, ""), rule_id, titles.get(rule_id, "—")) for rule_id, case_id in fp_pairs],
            (2.6, 5.4, 3.0, 6.0),
        )
    else:
        doc.add_paragraph("期待外のルール指摘（誤指摘）はありません。")
    doc.add_heading("3.3 アクションプラン", level=2)
    actions: list[str] = []
    if report.missed_summary:
        actions.extend(_MISS_ACTIONS)
    if fp_pairs:
        actions.extend(_FALSE_POSITIVE_ACTIONS)
    if not actions:
        actions.extend(_ZERO_MISS_NEXT_STEPS)
    _docx_bullets(doc, actions)

    doc.add_heading("4. 本番導入準備チェックリスト", level=1)
    _docx_table(
        doc,
        ("観点", "確認項目", "担当（記入）", "状態"),
        [(area, item, "", "□ 未確認") for area, item in _CHECKLIST],
        (3.0, 9.4, 2.6, 2.0),
    )
    doc.add_heading("推奨本番アーキテクチャと参考コスト", level=2)
    _docx_bullets(doc, (*_ARCHITECTURE_ITEMS, *_COST_ITEMS))

    if note_text:
        doc.add_heading("5. 備考", level=1)
        for line in note_text.splitlines():
            if line.strip():
                doc.add_paragraph(line.strip())

    doc.add_heading("6. 免責事項" if note_text else "5. 免責事項", level=1)
    for text in (report.disclaimer, *_STANDARD_DISCLAIMERS):
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(_safe(text))
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor.from_string(MUTED)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
