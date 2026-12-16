"""過去審査案件（ゴールデンデータ / カスタム案件）に対する再現率・適合率・誤指摘率ベンチマーク。

法務・審査部門が PoC 導入可否を判断するために必要な定量指標（Recall / Precision / False Positive Rate /
見逃し一覧 / カテゴリ別精度）を隠さず算出する。

- 顧客の実過去案件（Excel テンプレート経由）を投入する customer_poc モードでは、実測処理時間と
  現行手作業時間から保守的な想定工数短縮を算出し、PoC 合否（`poc_gate_status`）を返す。合否は丸める前の
  再現率・正常原稿の誤報率で判定し、違反ケース（期待指摘あり）と正常対照ケースの両方が揃わない場合は
  「データ不足（insufficient_evidence）」として合格扱いにしない。内蔵ゴールデン回帰は PoC 判定の対象外。
- Pack Studio の利用者所有 Pack は `pack_override` で直接渡し、グローバル Pack レジストリを汚染しない。
- 計測結果はサーバー側の所有者別スナップショット（`register_benchmark_run` / `get_benchmark_run`）に保存し、
  レポート出力はクライアントが送り返した値ではなく `evaluation_run_id` で引いた正本を使う。
"""

from __future__ import annotations

import io
import json
import math
import re
import secrets
import threading
import time
import unicodedata
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from src.domain_packs import get_domain_pack
from src.workbench import evaluate_document_deterministic

if TYPE_CHECKING:
    from src.domain_packs import DomainPack

_GOLDEN_CASES_PATH = Path(__file__).resolve().parent / "domain_packs" / "benchmarks" / "golden_cases.json"
MAX_BENCHMARK_TOTAL_CHARS = 200_000
MAX_BENCHMARK_CASES = 100
MAX_BENCHMARK_XLSX_BYTES = 10 * 1024 * 1024
MAX_BENCHMARK_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_MAX_BENCHMARK_XLSX_ZIP_ENTRIES = 2_000
_MAX_XLSX_SCAN_ROWS = 2_000
_MAX_XLSX_SCAN_COLS = 30
_MAX_HEADER_SCAN_ROWS = 10
_MAX_EXPECTED_RULE_IDS = 50
POC_PASS_THRESHOLD_RECALL = 0.90
POC_PASS_MAX_CLEAN_CONTROL_FPR = 0.0  # 正常対照のうち誤報が出た案件の比率の上限（0 = 誤報ゼロ必須）
POC_PASS_THRESHOLD_CLEAN_CONTROL = 1.0 - POC_PASS_MAX_CLEAN_CONTROL_FPR  # 正常原稿 誤報ゼロ率の合格基準
_AI_ASSISTED_MIN_HUMAN_MINUTES = 3.0  # AI 支援後も担当者が最終確認・判断に要する最低時間（分）
_AI_ASSISTED_MIN_HUMAN_RATIO = 0.35  # AI 支援後も残る現行手作業時間の最低比率
CONTRADICTORY_CASE_MESSAGE = "矛盾した評価ケース: expected_clean=true なのに expected_rule_ids が指定されています"

PocGateStatus = Literal["pass", "fail", "insufficient_evidence", "not_applicable"]

TEMPLATE_CASE_SHEET = "PoC_Cases"
TEMPLATE_EXAMPLE_SHEET = "記入例_Reference"
TEMPLATE_RULE_SHEET = "Rule_Reference"
TEMPLATE_EXAMPLE_TITLE_PREFIX = "【記入例】"
# 旧テンプレート（記入例を入力シートに同梱していた版）の入力シート名・参照シート名
_LEGACY_TEMPLATE_CASE_SHEETS = ("PoC評価案件入力",)
_REFERENCE_SHEET_NAMES = frozenset({TEMPLATE_EXAMPLE_SHEET, TEMPLATE_RULE_SHEET, "ルールID一覧"})
_TEMPLATE_HEADERS: tuple[tuple[str, int], ...] = (
    ("案件ID", 14),
    ("タイトル", 28),
    ("審査対象原稿", 64),
    ("持ち込み規程", 36),
    ("期待ルールID(カンマ区切り・正常は空欄)", 30),
    ("正常対照(TRUE/FALSE)", 16),
    ("現行手作業時間(分)", 16),
)
# ヘッダー名の前方一致（NFKC・空白除去・小文字化後）→ BenchmarkInputCase のフィールド
_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "case_id": ("案件id", "case_id", "caseid"),
    "title": ("タイトル", "件名", "title"),
    "document": ("審査対象原稿", "原稿", "document"),
    "custom_regulations": ("持ち込み規程", "持込規程", "custom_regulations"),
    "expected_rule_ids": ("期待ルールid", "期待ルール", "expected_rule_ids"),
    "is_clean_control": ("正常対照", "is_clean_control"),
    "manual_review_minutes": ("現行手作業時間", "手作業時間", "manual_review_minutes"),
}
_RULE_ID_SPLIT_RE = re.compile(r"[,、;\s]+")
_TRUE_VALUES = frozenset({"true", "t", "1", "yes", "y", "はい", "正常", "正常対照", "○", "〇", "✓"})
_FALSE_VALUES = frozenset({"false", "f", "0", "no", "n", "いいえ", "異常", "違反", "×", ""})
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")
_EXCEL_FORMULA_PREFIXES = ("=", "+", "-", "@")
CUSTOM_REGULATION_RULE_IDS: tuple[tuple[str, str, str], ...] = (
    ("BYOD-DISCOUNT", "高", "割引率が持ち込み規程の上限を超過"),
    ("BYOD-PRICE", "高", "記載価格が持ち込み改定メモの最新価格と不一致"),
    ("BYOD-TAX-INCL", "高", "税込表示ルールに対する税抜・税別表記"),
    ("BYOD-TAX-MISSING", "中", "持ち込み規程で必須の税込表示が見当たらない"),
    ("BYOD-PROHIBITED", "高", "持ち込み規程の禁止項目に該当する記載"),
    ("BYOD-REQUIRED-TERM", "中", "持ち込み規程の必須記載が未検出"),
    ("BYOD-MANUAL-CHECK", "低", "自動判定外の持ち込み規程（手動確認チェックリスト）"),
)
# Domain Pack 固有の決定的計算チェック（src/domain_packs/calculators.py）が出力するルール ID
CALCULATOR_RULE_IDS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "real_estate": (
        ("RE-CALC-WALK", "高/中", "計算チェック（徒歩所要時間）", "徒歩所要時間が道路距離 80m=1分（切り上げ）の規定算出値と不一致"),
        ("RE-CALC-WALK-BASIS", "中", "計算チェック（徒歩所要時間）", "徒歩所要時間の算定根拠が直線距離"),
        ("RE-CALC-AREA", "中", "計算チェック（面積・坪換算）", "㎡表記と坪表記の換算不一致"),
    ),
}
_SEVERITY_JA = {"high": "高", "medium": "中", "low": "低"}


def calculator_rule_ids(domain_id: str) -> tuple[tuple[str, str, str, str], ...]:
    """Domain Pack ID に対応する計算チェックのルール ID 一覧（ルールID・重大度・カテゴリ・タイトル）を返す。"""
    return CALCULATOR_RULE_IDS.get((domain_id or "").strip().lower(), ())


class BenchmarkInputCase(BaseModel):
    """評価対象の 1 審査案件（正解ルール ID 付き）。"""

    case_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=160)
    document: str = Field(..., min_length=1, max_length=100_000)
    custom_regulations: str = Field(default="", max_length=30_000)
    expected_rule_ids: list[str] = Field(default_factory=list)
    is_clean_control: bool = Field(default=False)
    manual_review_minutes: float | None = Field(default=None, ge=0, le=600)


class BenchmarkCaseResult(BaseModel):
    """1 案件の評価結果（検出・見逃し・誤指摘を明示）。"""

    case_id: str
    title: str
    is_clean_control: bool
    expected_rule_ids: list[str]
    detected_rule_ids: list[str]
    matched_rule_ids: list[str]
    missed_rule_ids: list[str]
    false_positive_rule_ids: list[str]
    passed: bool


class BenchmarkReport(BaseModel):
    """Domain Pack 全体の定量精度レポート。

    `poc_gate_status` / `poc_gate_passed` / `total_expected_findings` は入力値を信用せず、常にレポート自身の
    件数（TP / FN・正常対照の案件別結果）から再計算する（旧形式・改ざんされた値で合格扱いにしない）。
    """

    domain_id: str
    pack_version: str
    total_cases: int
    clean_control_cases: int
    true_positives: int
    false_negatives: int
    false_positives: int
    recall: float
    precision: float
    false_discovery_rate: float
    false_positive_rate: float
    clean_control_pass_rate: float
    case_results: list[BenchmarkCaseResult]
    missed_summary: list[dict[str, str]]
    disclaimer: str
    pack_name: str = ""
    evaluation_mode: Literal["golden_regression", "customer_poc"] = "golden_regression"
    total_elapsed_ms: int = 0
    avg_elapsed_ms: float = 0.0
    avg_manual_minutes: float | None = None
    estimated_minutes_saved_per_case: float | None = None
    poc_pass_threshold_recall: float = POC_PASS_THRESHOLD_RECALL
    total_expected_findings: int = 0
    poc_gate_status: PocGateStatus = "not_applicable"
    poc_gate_passed: bool = False
    evaluation_run_id: str = ""

    @model_validator(mode="after")
    def _derive_poc_gate(self) -> BenchmarkReport:
        clean_results = [r for r in self.case_results if r.is_clean_control]
        self.total_expected_findings = max(self.true_positives, 0) + max(self.false_negatives, 0)
        self.poc_pass_threshold_recall = POC_PASS_THRESHOLD_RECALL
        self.poc_gate_status = evaluate_poc_gate(
            self.evaluation_mode,
            true_positives=self.true_positives,
            false_negatives=self.false_negatives,
            clean_control_cases=len(clean_results),
            clean_control_failures=sum(1 for r in clean_results if r.false_positive_rule_ids),
        )
        self.poc_gate_passed = self.poc_gate_status == "pass"
        return self


def evaluate_poc_gate(
    evaluation_mode: str,
    *,
    true_positives: int,
    false_negatives: int,
    clean_control_cases: int,
    clean_control_failures: int,
) -> PocGateStatus:
    """丸める前の再現率・正常対照の誤報率で PoC 合否を判定する。

    - customer_poc 以外（内蔵ゴールデン回帰）: not_applicable（顧客 PoC 判定の対象外）
    - 期待指摘 0 件または正常対照 0 件: insufficient_evidence（違反・正常の両方が揃うまで判定保留）
    - 再現率 >= 90% かつ 正常対照の誤報率 = 0: pass、それ以外: fail
    """
    if evaluation_mode != "customer_poc":
        return "not_applicable"
    total_expected = true_positives + false_negatives
    if total_expected <= 0 or clean_control_cases <= 0:
        return "insufficient_evidence"
    raw_recall = true_positives / total_expected
    raw_fpr = clean_control_failures / clean_control_cases
    if raw_recall >= POC_PASS_THRESHOLD_RECALL and raw_fpr <= POC_PASS_MAX_CLEAN_CONTROL_FPR:
        return "pass"
    return "fail"


def _reject_contradictory_case(case: BenchmarkInputCase, *, location: str) -> None:
    if case.is_clean_control and case.expected_rule_ids:
        raise ValueError(f"{location}{CONTRADICTORY_CASE_MESSAGE}（正常対照は期待ルールIDを空欄にしてください）。")


def load_golden_benchmark_cases(domain_id: str) -> list[BenchmarkInputCase]:
    """内蔵のゴールデン過去審査ケースを返す。"""
    if not _GOLDEN_CASES_PATH.is_file():
        return []
    raw = json.loads(_GOLDEN_CASES_PATH.read_text(encoding="utf-8"))
    items = raw.get(domain_id, [])
    return [BenchmarkInputCase.model_validate(item) for item in items]


def estimate_minutes_saved_per_case(avg_manual_minutes: float, avg_elapsed_ms: float) -> float:
    """現行手作業時間から、AI 支援後も残る人の最終確認・判断時間を差し引いた保守的な短縮時間（分/件）を返す。

    AI 支援後の所要時間 = max(実測処理時間 + 最低 3 分の人による最終確認, 現行手作業時間 × 35%)
    """
    ai_assisted_minutes = max(
        avg_elapsed_ms / 60_000.0 + _AI_ASSISTED_MIN_HUMAN_MINUTES,
        avg_manual_minutes * _AI_ASSISTED_MIN_HUMAN_RATIO,
    )
    return round(max(0.0, avg_manual_minutes - ai_assisted_minutes), 1)


def _benchmark_disclaimer(
    evaluation_mode: str,
    total_cases: int,
    avg_manual_minutes: float | None,
) -> str:
    if evaluation_mode == "customer_poc":
        text = (
            f"顧客提供の過去審査案件 {total_cases} 件に対する決定的ルール照合の計測値（ルールID集合照合・FDR = 1 - Precision）です。"
            "LLM 文脈補助・Foundry IQ 根拠検索による追加指摘は計測対象外で、処理時間は本サーバー上の実測値です。"
            "件数が少ない場合は統計的なばらつきが大きいため、部署・媒体・差し戻し理由の異なる 20〜50 件での再計測を推奨します。"
            f"PoC 合否は再現率 {POC_PASS_THRESHOLD_RECALL * 100:.0f}% 以上かつ正常原稿の誤報 0 件で判定し、"
            "違反ケース（期待ルールIDあり）と正常対照ケースの両方が揃わない場合はデータ不足として判定を保留します。"
        )
    else:
        text = (
            "内蔵ゴールデンケースに対する回帰ベンチマーク計測値（ルールID集合照合・FDR = 1 - Precision）です。"
            "社内回帰・デモ用の参考値であり、顧客 PoC の合否判定には使用しません。"
            "本番導入判断では、顧客の実過去差し戻し案件（20〜50件）を投入して再現率・誤指摘率・見逃しを再計測してください。"
        )
    if avg_manual_minutes is not None:
        text += (
            "想定工数短縮は、AI 支援後も担当者が最終確認・判断を行う時間（最低 3 分または現行手作業時間の 35% の大きい方）を"
            "差し引いた保守的な推計値であり、人による最終判断時間を含みます（効果を保証するものではありません）。"
        )
    return text


def run_benchmark_for_domain(
    domain_id: str,
    custom_cases: list[BenchmarkInputCase] | None = None,
    *,
    pack_override: DomainPack | None = None,
) -> BenchmarkReport:
    """指定 Domain Pack に対して過去案件ベンチマークを実行し、Recall/Precision/誤指摘率を返す。

    `pack_override` を渡すと Pack Studio の利用者所有 Pack をレジストリへ登録せずに直接評価する。
    """
    pack = pack_override if pack_override is not None else get_domain_pack(domain_id)
    if pack is None:
        raise ValueError(f"未登録の Domain Pack です: {domain_id}")

    cases = custom_cases if custom_cases else load_golden_benchmark_cases(pack.id)
    if not cases:
        raise ValueError(f"Domain Pack '{pack.id}' のベンチマークケースがありません。")
    for case in cases:
        _reject_contradictory_case(case, location=f"案件ID「{case.case_id}」: ")
    evaluation_mode: Literal["golden_regression", "customer_poc"] = "customer_poc" if custom_cases else "golden_regression"

    total_chars = sum(len(c.document) + len(c.custom_regulations) for c in cases)
    if total_chars > MAX_BENCHMARK_TOTAL_CHARS:
        raise ValueError(
            f"ベンチマーク総文字数が上限（{MAX_BENCHMARK_TOTAL_CHARS:,}文字）を超えています（{total_chars:,}文字）。"
            "ケース数を分割して計測してください。"
        )

    tp = 0
    fn = 0
    fp = 0
    clean_total = 0
    clean_passed = 0
    elapsed_seconds = 0.0
    case_results: list[BenchmarkCaseResult] = []
    missed_summary: list[dict[str, str]] = []

    for case in cases:
        started = time.perf_counter()
        findings, _ = evaluate_document_deterministic(
            pack,
            case.document,
            custom_regulations=case.custom_regulations,
        )
        elapsed_seconds += time.perf_counter() - started
        expected_set = set(case.expected_rule_ids)
        detected_set = {f.rule_id for f in findings}

        matched = sorted(expected_set & detected_set)
        missed = sorted(expected_set - detected_set)
        false_pos = sorted(detected_set - expected_set)

        tp += len(matched)
        fn += len(missed)
        fp += len(false_pos)

        passed = not missed and not false_pos
        if case.is_clean_control:
            clean_total += 1
            if not false_pos:
                clean_passed += 1

        for rule_id in missed:
            missed_summary.append({"case_id": case.case_id, "title": case.title, "missed_rule_id": rule_id})

        case_results.append(
            BenchmarkCaseResult(
                case_id=case.case_id,
                title=case.title,
                is_clean_control=case.is_clean_control,
                expected_rule_ids=sorted(expected_set),
                detected_rule_ids=sorted(detected_set),
                matched_rule_ids=matched,
                missed_rule_ids=missed,
                false_positive_rule_ids=false_pos,
                passed=passed,
            )
        )

    # 期待指摘が 0 件のときに再現率を 100% と誤表示しない（PoC 判定は poc_gate_status でデータ不足として扱う）
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
    fdr = round(fp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    clean_pass_rate = round(clean_passed / clean_total, 4) if clean_total > 0 else 1.0

    total_elapsed_ms = elapsed_seconds * 1000.0
    avg_elapsed_ms = round(total_elapsed_ms / len(cases), 3)
    manual_minutes = [c.manual_review_minutes for c in cases if c.manual_review_minutes is not None]
    avg_manual_minutes = round(sum(manual_minutes) / len(manual_minutes), 2) if manual_minutes else None
    minutes_saved = (
        estimate_minutes_saved_per_case(avg_manual_minutes, avg_elapsed_ms) if avg_manual_minutes is not None else None
    )

    return BenchmarkReport(
        domain_id=pack.id,
        pack_version=pack.version,
        total_cases=len(cases),
        clean_control_cases=clean_total,
        true_positives=tp,
        false_negatives=fn,
        false_positives=fp,
        recall=recall,
        precision=precision,
        false_discovery_rate=fdr,
        false_positive_rate=fdr,
        clean_control_pass_rate=clean_pass_rate,
        case_results=case_results,
        missed_summary=missed_summary,
        disclaimer=_benchmark_disclaimer(evaluation_mode, len(cases), avg_manual_minutes),
        pack_name=pack.name,
        evaluation_mode=evaluation_mode,
        total_elapsed_ms=int(round(total_elapsed_ms)),
        avg_elapsed_ms=avg_elapsed_ms,
        avg_manual_minutes=avg_manual_minutes,
        estimated_minutes_saved_per_case=minutes_saved,
        poc_pass_threshold_recall=POC_PASS_THRESHOLD_RECALL,
    )


# ---------------------------------------------------------------------------
# PoC 評価用 Excel テンプレートの生成・安全な読み込み
# ---------------------------------------------------------------------------


def _clean_text(value: str) -> str:
    """XML/OOXML 非互換の制御文字を除去し、改行を LF へ正規化する。"""
    return _XML_ILLEGAL_RE.sub("", value.replace("\x0b", "\n").replace("\r\n", "\n").replace("\r", "\n"))


def _write_literal(ws, row: int, col: int, value: object):
    """文字列は数式として解釈させず（=,+,-,@ 始まりは quotePrefix の文字列セル）値を変えずに書き込む。"""
    if not isinstance(value, str):
        return ws.cell(row=row, column=col, value=value)
    cleaned = _clean_text(value)
    cell = ws.cell(row=row, column=col, value=cleaned)
    if cleaned.startswith(_EXCEL_FORMULA_PREFIXES):
        cell.data_type = "s"
        cell.quotePrefix = True
    return cell


def _template_example_cases(pack: DomainPack) -> list[BenchmarkInputCase]:
    """記入例 2 行（違反あり 1 件 + 正常対照 1 件）を Pack から導出する（期待ルール ID は取込上限の 50 件まで）。"""
    golden = load_golden_benchmark_cases(pack.id)
    violation = next((c for c in golden if not c.is_clean_control and c.expected_rule_ids), None)
    clean = next((c for c in golden if c.is_clean_control), None)
    if violation is None:
        findings, _ = evaluate_document_deterministic(
            pack,
            pack.sample_document,
            custom_regulations=pack.sample_custom_regulation,
        )
        violation = BenchmarkInputCase(
            case_id="EX-01",
            title=pack.sample_title,
            document=pack.sample_document,
            custom_regulations=pack.sample_custom_regulation,
            expected_rule_ids=sorted({f.rule_id for f in findings}),
        )
    if clean is None:
        clean = BenchmarkInputCase(
            case_id="EX-02",
            title="正常原稿（誤報確認用の対照）",
            document="（記入例）差し戻しにならなかった正常な原稿本文をここに貼り付けてください。",
            is_clean_control=True,
        )
    return [
        violation.model_copy(
            update={
                "case_id": "EX-01",
                "title": f"{TEMPLATE_EXAMPLE_TITLE_PREFIX}{violation.title}"[:160],
                "expected_rule_ids": violation.expected_rule_ids[:_MAX_EXPECTED_RULE_IDS],
                "manual_review_minutes": 30.0,
            }
        ),
        clean.model_copy(
            update={
                "case_id": "EX-02",
                "title": f"{TEMPLATE_EXAMPLE_TITLE_PREFIX}{clean.title}"[:160],
                "manual_review_minutes": 15.0,
            }
        ),
    ]


def _template_rule_rows(pack: DomainPack) -> list[tuple[str, str, str, str, str]]:
    """Rule_Reference シートに載せる全ルール ID（表現ルール・必須記載・計算チェック・持ち込み規程）。"""
    rows: list[tuple[str, str, str, str, str]] = [
        (rule.rule_id, _SEVERITY_JA.get(rule.severity, rule.severity), rule.category, rule.title, "表現ルール")
        for rule in pack.rules
    ]
    rows.extend(
        (item.rule_id, _SEVERITY_JA.get(item.severity, item.severity), item.category, item.title, "必須記載チェック")
        for item in pack.required_items
    )
    rows.extend(
        (rule_id, severity, category, title, "計算チェック（自動検算）")
        for rule_id, severity, category, title in calculator_rule_ids(pack.id)
    )
    rows.extend(
        (rule_id, severity, "顧客独自規程", title, "持ち込み規程（自動判定）")
        for rule_id, severity, title in CUSTOM_REGULATION_RULE_IDS
    )
    return rows


def generate_benchmark_template_xlsx(pack: DomainPack) -> bytes:
    """顧客の過去審査案件を入力する PoC 評価 Excel テンプレートを生成する。

    - `PoC_Cases`: 取り込み対象の入力シート（見出し + 書式付きの空欄行のみ。記入例データは入れない）
    - `記入例_Reference`: 参考用の記入例（取り込み対象外。タイトル先頭の「【記入例】」でも除外される）
    - `Rule_Reference`: 表現ルール・必須記載・計算チェック・持ち込み規程の全ルール ID 一覧
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    navy = "1F4E78"
    teal = "0E7490"
    slate = "64748B"
    header_fill = PatternFill(start_color=navy, end_color=navy, fill_type="solid")
    example_header_fill = PatternFill(start_color=slate, end_color=slate, fill_type="solid")
    example_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    header_font = Font(name="Yu Gothic UI", color="FFFFFF", bold=True, size=11)
    title_font = Font(name="Yu Gothic UI", color=navy, bold=True, size=16)
    reference_title_font = Font(name="Yu Gothic UI", color=slate, bold=True, size=16)
    guide_font = Font(name="Yu Gothic UI", color="475569", size=10)
    body_font = Font(name="Yu Gothic UI", color="1E293B", size=10)
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap_top = Alignment(vertical="top", wrap_text=True)
    last_col = len(_TEMPLATE_HEADERS)
    last_letter = chr(ord("A") + last_col - 1)
    header_row = 3
    data_first = header_row + 1

    def _write_title_and_guide(ws, title: str, guide_text: str, font: Font) -> None:
        ws.merge_cells(f"A1:{last_letter}1")
        _write_literal(ws, 1, 1, title).font = font
        ws.row_dimensions[1].height = 30
        ws.merge_cells(f"A2:{last_letter}2")
        guide = _write_literal(ws, 2, 1, guide_text)
        guide.font = guide_font
        guide.alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[2].height = 48

    def _write_case_headers(ws, fill: PatternFill) -> None:
        for col, (label, width) in enumerate(_TEMPLATE_HEADERS, 1):
            cell = _write_literal(ws, header_row, col, label)
            cell.fill = fill
            cell.font = header_font
            cell.border = border
            cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
            ws.column_dimensions[cell.column_letter].width = width
        ws.row_dimensions[header_row].height = 36

    wb = Workbook()
    ws = wb.active
    ws.title = TEMPLATE_CASE_SHEET
    _write_title_and_guide(
        ws,
        f"PoC 評価案件入力シート — {pack.name}（{pack.id} v{pack.version}）",
        f"このシートだけが取り込み対象です。1 行 = 1 審査案件（最大 {MAX_BENCHMARK_CASES} 件）で、自社の過去審査案件を入力してください。"
        f"差し戻し理由に対応するルール ID を「{TEMPLATE_RULE_SHEET}」シートからカンマ・読点区切りで入力し、"
        "指摘ゼロが正解の正常原稿は期待ルール ID を空欄・正常対照を TRUE にしてください。"
        f"PoC 合否の判定には違反ケースと正常対照ケースの両方が必要です。記入方法は「{TEMPLATE_EXAMPLE_SHEET}」シートを参照してください。",
        title_font,
    )
    _write_case_headers(ws, header_fill)
    data_last = header_row + MAX_BENCHMARK_CASES
    for row in range(data_first, data_last + 1):
        for col in range(1, last_col + 1):
            cell = ws.cell(row=row, column=col)
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap_top
    bool_validation = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=True)
    bool_validation.error = "TRUE（正常対照）または FALSE を選択してください。"
    bool_validation.errorTitle = "正常対照"
    minutes_validation = DataValidation(type="decimal", operator="between", formula1="0", formula2="600", allow_blank=True)
    minutes_validation.error = "現行手作業時間は 0〜600 分の数値で入力してください。"
    minutes_validation.errorTitle = "現行手作業時間(分)"
    ws.add_data_validation(bool_validation)
    ws.add_data_validation(minutes_validation)
    bool_validation.add(f"F{data_first}:F{data_last}")
    minutes_validation.add(f"G{data_first}:G{data_last}")
    ws.freeze_panes = f"B{data_first}"
    ws.auto_filter.ref = f"A{header_row}:{last_letter}{data_last}"
    ws.sheet_properties.tabColor = navy

    ws_examples = wb.create_sheet(title=TEMPLATE_EXAMPLE_SHEET)
    _write_title_and_guide(
        ws_examples,
        "【参考】記入例 — このシートは取り込まれません",
        f"記入方法の参考例です（評価には使用しません）。自社の案件は「{TEMPLATE_CASE_SHEET}」シートへ入力してください。"
        f"タイトルが「{TEMPLATE_EXAMPLE_TITLE_PREFIX}」で始まる行は入力シートへ貼り付けても取り込み対象外になります。",
        reference_title_font,
    )
    _write_case_headers(ws_examples, example_header_fill)
    for offset, example in enumerate(_template_example_cases(pack)):
        row = data_first + offset
        values: list[object] = [
            example.case_id,
            example.title,
            example.document,
            example.custom_regulations,
            ", ".join(example.expected_rule_ids),
            example.is_clean_control,
            example.manual_review_minutes,
        ]
        for col, value in enumerate(values, 1):
            cell = _write_literal(ws_examples, row, col, value)
            cell.font = body_font
            cell.fill = example_fill
            cell.border = border
            cell.alignment = wrap_top
        ws_examples.row_dimensions[row].height = 96
    ws_examples.sheet_properties.tabColor = slate

    ws_rules = wb.create_sheet(title=TEMPLATE_RULE_SHEET)
    rule_headers = (("ルールID", 22), ("重大度", 10), ("カテゴリ", 30), ("タイトル", 56), ("種別", 24))
    for col, (label, width) in enumerate(rule_headers, 1):
        cell = _write_literal(ws_rules, 1, col, label)
        cell.fill = PatternFill(start_color=teal, end_color=teal, fill_type="solid")
        cell.font = header_font
        cell.border = border
        cell.alignment = Alignment(vertical="center", horizontal="center")
        ws_rules.column_dimensions[cell.column_letter].width = width
    rule_rows = _template_rule_rows(pack)
    for r_idx, values in enumerate(rule_rows, 2):
        for c_idx, value in enumerate(values, 1):
            cell = _write_literal(ws_rules, r_idx, c_idx, value)
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap_top
    ws_rules.freeze_panes = "A2"
    ws_rules.auto_filter.ref = f"A1:E{max(len(rule_rows) + 1, 2)}"
    ws_rules.sheet_properties.tabColor = teal

    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _normalize_header(value: object) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    return re.sub(r"\s+", "", text).lower()


def _map_header_row(row: tuple[object, ...]) -> dict[str, int]:
    """ヘッダー行のセル位置を BenchmarkInputCase のフィールドへ対応付ける（列順の入れ替えに対応）。"""
    mapping: dict[str, int] = {}
    for idx, raw in enumerate(row):
        header = _normalize_header(raw)
        if not header:
            continue
        for field, aliases in _HEADER_ALIASES.items():
            if field not in mapping and header.startswith(aliases):
                mapping[field] = idx
                break
    return mapping


def _cell_text(value: object) -> str:
    """セル値を文字列化する（整数値の float は「1.0」ではなく「1」にする）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _clean_text(str(value)).strip()


def _parse_rule_ids(value: object, row_no: int) -> list[str]:
    text = unicodedata.normalize("NFKC", _cell_text(value))
    ids: list[str] = []
    for token in _RULE_ID_SPLIT_RE.split(text):
        token = token.strip()
        if not token or token in ids:
            continue
        if len(token) > 64:
            raise ValueError(f"{row_no} 行目: 期待ルールID「{token[:20]}…」が長すぎます（64 文字以内）。")
        ids.append(token)
    if len(ids) > _MAX_EXPECTED_RULE_IDS:
        raise ValueError(f"{row_no} 行目: 期待ルールIDは 1 案件あたり {_MAX_EXPECTED_RULE_IDS} 件までです。")
    return ids


def _parse_bool(value: object, row_no: int) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value in (0, 1):
            return bool(value)
    text = unicodedata.normalize("NFKC", _cell_text(value)).strip().lower()
    if text in _TRUE_VALUES:
        return True
    if text in _FALSE_VALUES:
        return False
    raise ValueError(f"{row_no} 行目: 正常対照には TRUE / FALSE（はい / いいえ）を入力してください（入力値: {text[:20]}）。")


def _parse_minutes(value: object, row_no: int) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{row_no} 行目: 現行手作業時間(分)は数値で入力してください。")
    if isinstance(value, (int, float)):
        minutes = float(value)
    else:
        text = unicodedata.normalize("NFKC", _cell_text(value)).strip().lower()
        text = re.sub(r"(分|min|minutes?)$", "", text).strip()
        try:
            minutes = float(text)
        except ValueError:
            raise ValueError(f"{row_no} 行目: 現行手作業時間(分)は数値で入力してください（入力値: {text[:20]}）。") from None
    if not math.isfinite(minutes) or minutes < 0 or minutes > 600:
        raise ValueError(f"{row_no} 行目: 現行手作業時間(分)は 0〜600 の範囲で入力してください。")
    return round(minutes, 2)


def _bounded_text(value: object, *, row_no: int, label: str, max_chars: int) -> str:
    text = _cell_text(value)
    if len(text) > max_chars:
        raise ValueError(f"{row_no} 行目: {label}が上限（{max_chars:,} 文字）を超えています（{len(text):,} 文字）。")
    return text


def _validate_xlsx_archive(raw_bytes: bytes) -> None:
    """ZIP 爆弾・巨大展開を防ぐため、読み込み前に圧縮・展開後サイズとエントリ数を検証する。"""
    if not raw_bytes:
        raise ValueError("Excel ファイルが空です。")
    if len(raw_bytes) > MAX_BENCHMARK_XLSX_BYTES:
        raise ValueError(f"Excel ファイルが上限（{MAX_BENCHMARK_XLSX_BYTES // (1024 * 1024)}MB）を超えています。")
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise ValueError("Excel (.xlsx) ファイルとして読み込めません。テンプレートを保存し直してください。") from exc
    if len(entries) > _MAX_BENCHMARK_XLSX_ZIP_ENTRIES:
        raise ValueError("Excel ファイルの内部構造が不正です（エントリ数が多すぎます）。")
    uncompressed = sum(max(info.file_size, 0) for info in entries)
    if uncompressed > MAX_BENCHMARK_XLSX_UNCOMPRESSED_BYTES:
        raise ValueError(
            f"Excel ファイルの展開後サイズが上限（{MAX_BENCHMARK_XLSX_UNCOMPRESSED_BYTES // (1024 * 1024)}MB）を超えています"
            "（ZIP 爆弾の可能性があるため読み込みを中止しました）。"
        )
    if not any(info.filename == "xl/workbook.xml" for info in entries):
        raise ValueError("Excel (.xlsx) ファイルとして読み込めません（ワークブック定義がありません）。")


_CONTENT_FIELDS = ("case_id", "title", "document", "custom_regulations", "expected_rule_ids")


def _read_cases_from_sheet(ws) -> list[BenchmarkInputCase]:
    rows = ws.iter_rows(max_row=_MAX_XLSX_SCAN_ROWS, max_col=_MAX_XLSX_SCAN_COLS, values_only=True)
    header_map: dict[str, int] = {}
    header_row_no = 0
    for row_no, row in enumerate(rows, 1):
        if row_no > _MAX_HEADER_SCAN_ROWS:
            break
        mapping = _map_header_row(tuple(row))
        if "case_id" in mapping and "document" in mapping:
            header_map = mapping
            header_row_no = row_no
            break
    if not header_map:
        raise ValueError(
            f"「{TEMPLATE_CASE_SHEET}」シートにヘッダー行（案件ID・審査対象原稿）が見つかりません。"
            "PoC 評価テンプレートをダウンロードして記入してください。"
        )

    def _get(row: tuple[object, ...], field: str) -> object:
        idx = header_map.get(field)
        return row[idx] if idx is not None and idx < len(row) else None

    cases: list[BenchmarkInputCase] = []
    seen_ids: set[str] = set()
    total_chars = 0
    for row_no, row in enumerate(rows, header_row_no + 1):
        values = tuple(row)
        # 正常対照列だけ FALSE を事前入力した行などは空行として読み飛ばす
        if all(_cell_text(_get(values, field)) == "" for field in _CONTENT_FIELDS):
            continue
        # 記入例（旧テンプレートの同梱行・記入例シートからの貼り付け）は顧客データとして取り込まない
        if unicodedata.normalize("NFKC", _cell_text(_get(values, "title"))).startswith(
            unicodedata.normalize("NFKC", TEMPLATE_EXAMPLE_TITLE_PREFIX)
        ):
            continue
        if len(cases) >= MAX_BENCHMARK_CASES:
            raise ValueError(f"PoC 評価案件は最大 {MAX_BENCHMARK_CASES} 件までです。ファイルを分割してください。")
        document = _bounded_text(_get(values, "document"), row_no=row_no, label="審査対象原稿", max_chars=100_000)
        if not document:
            raise ValueError(f"{row_no} 行目: 審査対象原稿が空です。")
        case_id = _bounded_text(_get(values, "case_id"), row_no=row_no, label="案件ID", max_chars=64)
        case_id = case_id or f"CASE-{len(cases) + 1:03d}"
        if case_id in seen_ids:
            raise ValueError(f"{row_no} 行目: 案件ID「{case_id}」が重複しています。")
        seen_ids.add(case_id)
        custom_regulations = _bounded_text(
            _get(values, "custom_regulations"), row_no=row_no, label="持ち込み規程", max_chars=30_000
        )
        title = (_cell_text(_get(values, "title")) or case_id)[:160]
        total_chars += len(document) + len(custom_regulations)
        if total_chars > MAX_BENCHMARK_TOTAL_CHARS:
            raise ValueError(
                f"PoC 評価案件の総文字数が上限（{MAX_BENCHMARK_TOTAL_CHARS:,}文字）を超えています。ファイルを分割してください。"
            )
        try:
            case = BenchmarkInputCase(
                case_id=case_id,
                title=title,
                document=document,
                custom_regulations=custom_regulations,
                expected_rule_ids=_parse_rule_ids(_get(values, "expected_rule_ids"), row_no),
                is_clean_control=_parse_bool(_get(values, "is_clean_control"), row_no),
                manual_review_minutes=_parse_minutes(_get(values, "manual_review_minutes"), row_no),
            )
        except ValidationError as exc:
            raise ValueError(f"{row_no} 行目: 入力値が不正です（{exc.errors()[0].get('msg', '')}）。") from None
        _reject_contradictory_case(case, location=f"{row_no} 行目: ")
        cases.append(case)
    return cases


def _select_case_sheet(wb):
    """取り込み対象の入力シート（PoC_Cases → 旧テンプレート名 → 参照シート以外の先頭シート）を返す。"""
    for name in (TEMPLATE_CASE_SHEET, *_LEGACY_TEMPLATE_CASE_SHEETS):
        if name in wb.sheetnames:
            return wb[name]
    for name in wb.sheetnames:
        if name not in _REFERENCE_SHEET_NAMES:
            return wb[name]
    return None


def parse_benchmark_cases_xlsx(raw_bytes: bytes) -> list[BenchmarkInputCase]:
    """PoC 評価テンプレート（.xlsx）から審査案件を安全に読み込む（最大 100 件・文字数上限・制御文字除去）。

    ZIP 爆弾対策として展開後 50MB 以内を事前検証し、「PoC_Cases」シート（無ければ記入例・ルール参照以外の
    先頭シート）のヘッダー行を列名で対応付ける。記入例シート・ルール ID 一覧シートと「【記入例】」行は取り込まない。
    空・不正なシート、未記入のテンプレート、矛盾したケース（正常対照なのに期待ルール ID あり）は ValueError で拒否する。
    """
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    _validate_xlsx_archive(raw_bytes)
    unreadable = "Excel (.xlsx) ファイルとして読み込めません。テンプレートを保存し直してください。"
    try:
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError, SyntaxError, TypeError, ValueError) as exc:
        raise ValueError(unreadable) from exc

    try:
        ws = _select_case_sheet(wb)
        if ws is None or not hasattr(ws, "iter_rows"):
            raise ValueError("Excel ファイルに読み込めるワークシートがありません。")
        # read-only モードはシート XML を行の走査時に解析するため、破損 XML もここで ValueError へ変換する
        try:
            cases = _read_cases_from_sheet(ws)
        except (zipfile.BadZipFile, KeyError, OSError, SyntaxError, TypeError) as exc:
            raise ValueError(unreadable) from exc
    finally:
        wb.close()

    if not cases:
        raise ValueError(
            f"{TEMPLATE_CASE_SHEET} シートに評価ケースが入力されていません。{TEMPLATE_EXAMPLE_SHEET} を参考に自社データをご入力ください。"
        )
    return cases


# ---------------------------------------------------------------------------
# 評価結果の正本スナップショット（所有者別・スレッドセーフ・件数上限 + TTL 付きインメモリ）
# ---------------------------------------------------------------------------

BENCHMARK_RUN_TTL_SECONDS = 6 * 60 * 60
MAX_BENCHMARK_RUNS = 100


@dataclass(frozen=True, slots=True)
class _BenchmarkRunEntry:
    expires_at: float
    report: BenchmarkReport
    cases_count: int
    pack: DomainPack | None = None


_benchmark_runs: OrderedDict[tuple[str, str], _BenchmarkRunEntry] = OrderedDict()
_benchmark_runs_lock = threading.Lock()


def _run_store_now() -> float:
    return time.monotonic()


def _prune_expired_runs(now: float) -> None:
    expired = [key for key, entry in _benchmark_runs.items() if entry.expires_at <= now]
    for key in expired:
        del _benchmark_runs[key]


def register_benchmark_run(
    owner_id: str,
    report: BenchmarkReport,
    cases_count: int,
    *,
    pack: DomainPack | None = None,
) -> str:
    """計測結果の正本（および評価時点の Pack スナップショット）を所有者別に保存し、`evaluation_run_id` を返す。

    保存するのは深いコピーのため、呼び出し後に `report` や Pack が変更・削除されても正本から正確に出力できる。
    最大 100 件・6 時間で失効し、上限超過時は最も古い Run から破棄する。
    """
    if not owner_id:
        raise ValueError("評価結果の保存には所有者 ID が必要です。")
    if cases_count < 0:
        raise ValueError("評価ケース数が不正です。")
    run_id = secrets.token_urlsafe(16)
    report.evaluation_run_id = run_id
    snapshot = report.model_copy(deep=True)
    pack_snapshot = pack.model_copy(deep=True) if pack is not None else None
    now = _run_store_now()
    with _benchmark_runs_lock:
        _prune_expired_runs(now)
        _benchmark_runs[(owner_id, run_id)] = _BenchmarkRunEntry(
            expires_at=now + BENCHMARK_RUN_TTL_SECONDS,
            report=snapshot,
            cases_count=cases_count,
            pack=pack_snapshot,
        )
        while len(_benchmark_runs) > MAX_BENCHMARK_RUNS:
            _benchmark_runs.popitem(last=False)
    return run_id


def get_benchmark_run_with_pack(owner_id: str, run_id: str) -> tuple[BenchmarkReport, DomainPack | None] | None:
    """所有者一致かつ未失効の評価 Run 正本と評価時点の Pack スナップショット（深いコピー）を返す。"""
    if not owner_id or not run_id:
        return None
    key = (owner_id, run_id)
    with _benchmark_runs_lock:
        entry = _benchmark_runs.get(key)
        if entry is None:
            return None
        if entry.expires_at <= _run_store_now():
            del _benchmark_runs[key]
            return None
        return (
            entry.report.model_copy(deep=True),
            entry.pack.model_copy(deep=True) if entry.pack is not None else None,
        )


def get_benchmark_run(owner_id: str, run_id: str) -> BenchmarkReport | None:
    """所有者一致かつ未失効の評価 Run の正本（深いコピー）を返す（別所有者・失効・不明な ID は None）。"""
    found = get_benchmark_run_with_pack(owner_id, run_id)
    return found[0] if found is not None else None


def clear_benchmark_runs() -> None:
    """テスト用: 評価 Run の正本スナップショットをすべて破棄する。"""
    with _benchmark_runs_lock:
        _benchmark_runs.clear()
