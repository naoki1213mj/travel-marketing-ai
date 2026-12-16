"""過去審査案件（ゴールデンデータ / カスタム案件）に対する再現率・適合率・誤指摘率ベンチマーク。

法務・審査部門が PoC 導入可否を判断するために必要な定量指標（Recall / Precision / False Positive Rate /
見逃し一覧 / カテゴリ別精度）を隠さず算出する。
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from src.domain_packs import get_domain_pack
from src.workbench import evaluate_document_deterministic

_GOLDEN_CASES_PATH = Path(__file__).resolve().parent / "domain_packs" / "benchmarks" / "golden_cases.json"
MAX_BENCHMARK_TOTAL_CHARS = 200_000


class BenchmarkInputCase(BaseModel):
    """評価対象の 1 審査案件（正解ルール ID 付き）。"""

    case_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=160)
    document: str = Field(..., min_length=1, max_length=100_000)
    custom_regulations: str = Field(default="", max_length=30_000)
    expected_rule_ids: list[str] = Field(default_factory=list)
    is_clean_control: bool = Field(default=False)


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
    """Domain Pack 全体の定量精度レポート。"""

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


def load_golden_benchmark_cases(domain_id: str) -> list[BenchmarkInputCase]:
    """内蔵のゴールデン過去審査ケースを返す。"""
    if not _GOLDEN_CASES_PATH.is_file():
        return []
    raw = json.loads(_GOLDEN_CASES_PATH.read_text(encoding="utf-8"))
    items = raw.get(domain_id, [])
    return [BenchmarkInputCase.model_validate(item) for item in items]


def run_benchmark_for_domain(
    domain_id: str,
    custom_cases: list[BenchmarkInputCase] | None = None,
) -> BenchmarkReport:
    """指定 Domain Pack に対して過去案件ベンチマークを実行し、Recall/Precision/誤指摘率を返す。"""
    pack = get_domain_pack(domain_id)
    if pack is None:
        raise ValueError(f"未登録の Domain Pack です: {domain_id}")

    cases = custom_cases if custom_cases else load_golden_benchmark_cases(pack.id)
    if not cases:
        raise ValueError(f"Domain Pack '{pack.id}' のベンチマークケースがありません。")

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
    case_results: list[BenchmarkCaseResult] = []
    missed_summary: list[dict[str, str]] = []

    for case in cases:
        findings, _ = evaluate_document_deterministic(
            pack,
            case.document,
            custom_regulations=case.custom_regulations,
        )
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

    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
    fdr = round(fp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    clean_pass_rate = round(clean_passed / clean_total, 4) if clean_total > 0 else 1.0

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
        disclaimer=(
            "内蔵ゴールデンケースに対する回帰ベンチマーク計測値（ルールID集合照合・FDR = 1 - Precision）です。"
            "本番導入判断では、顧客の実過去差し戻し案件（20〜50件）を投入して再現率・誤指摘率・見逃しを再計測してください。"
        ),
    )
