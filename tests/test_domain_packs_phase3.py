"""Phase 3 Domain Pack（保険・金融 / 不動産）と決定的計算チェックのテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.domain_packs import (
    CalculatedFindingSpec,
    DomainPack,
    evaluate_domain_calculators,
    get_domain_pack,
    list_domain_packs,
    reset_domain_pack_cache,
)
from src.workbench import evaluate_document_deterministic

_PACKS_DIR = Path(__file__).resolve().parents[1] / "src" / "domain_packs" / "packs"
_GOLDEN_PATH = Path(__file__).resolve().parents[1] / "src" / "domain_packs" / "benchmarks" / "golden_cases.json"
_EXPECTED_ORDER = ["proposal_review", "retail_cpg", "manufacturing", "travel", "insurance_fin", "real_estate"]


@pytest.fixture(autouse=True)
def _reset_registry(monkeypatch) -> None:
    monkeypatch.delenv("DOMAIN_PACKS_PATH", raising=False)
    reset_domain_pack_cache()
    yield
    reset_domain_pack_cache()


def _detected_rule_ids(domain_id: str, document: str, custom_regulations: str = "") -> set[str]:
    """本番の審査経路（evaluate_document_deterministic）だけが返す指摘ルール ID を返す。"""
    pack = get_domain_pack(domain_id)
    assert pack is not None
    findings, _ = evaluate_document_deterministic(pack, document, custom_regulations=custom_regulations)
    return {f.rule_id for f in findings}


def _calc(document: str, rule_id: str) -> list[CalculatedFindingSpec]:
    return [f for f in evaluate_domain_calculators("real_estate", document) if f.rule_id == rule_id]


class TestPhase3PackRegistry:
    def test_all_builtin_pack_files_validate_against_schema(self) -> None:
        ids = set()
        for path in sorted(_PACKS_DIR.glob("*.json")):
            pack = DomainPack.model_validate(json.loads(path.read_text(encoding="utf-8")))
            assert pack.id == path.stem
            ids.add(pack.id)
        assert ids == set(_EXPECTED_ORDER)

    def test_six_packs_listed_in_preferred_order(self) -> None:
        assert [p.id for p in list_domain_packs()] == _EXPECTED_ORDER

    @pytest.mark.parametrize(
        ("domain_id", "rule_ids", "required_ids", "accent"),
        [
            (
                "insurance_fin",
                ["INS-001", "INS-002", "INS-003", "INS-004", "INS-005"],
                ["INS-REQ-001", "INS-REQ-002", "INS-REQ-003"],
                "#7c3aed",
            ),
            (
                "real_estate",
                ["RE-001", "RE-002", "RE-003", "RE-004"],
                ["RE-REQ-001", "RE-REQ-002", "RE-REQ-003"],
                "#047857",
            ),
        ],
    )
    def test_new_pack_rule_catalog(
        self, domain_id: str, rule_ids: list[str], required_ids: list[str], accent: str
    ) -> None:
        pack = get_domain_pack(domain_id)
        assert pack is not None
        assert pack.version == "1.0.0"
        assert pack.accent_color == accent
        assert pack.knowledge_base_name == "regulations-kb"
        assert [r.rule_id for r in pack.rules] == rule_ids
        assert [r.rule_id for r in pack.required_items] == required_ids

    def test_insurance_sample_document_triggers_expected_rules(self) -> None:
        pack = get_domain_pack("insurance_fin")
        assert pack is not None
        assert _detected_rule_ids(pack.id, pack.sample_document) == {
            "INS-001",
            "INS-002",
            "INS-003",
            "INS-004",
            "INS-005",
            "INS-REQ-002",
            "INS-REQ-003",
        }
        with_byod = _detected_rule_ids(pack.id, pack.sample_document, pack.sample_custom_regulation)
        assert {"BYOD-PROHIBITED", "BYOD-REQUIRED-TERM"} <= with_byod

    def test_real_estate_sample_document_triggers_rules_and_calculations(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        assert _detected_rule_ids(pack.id, pack.sample_document) == {
            "RE-001",
            "RE-002",
            "RE-004",
            "RE-REQ-003",
            "RE-CALC-WALK",
            "RE-CALC-AREA",
        }
        walk = _calc(pack.sample_document, "RE-CALC-WALK")
        assert len(walk) == 1
        assert walk[0].severity == "high"
        assert walk[0].suggested_replacement == "徒歩8分"


class TestWalkingTimeCalculator:
    def test_understated_walk_time_is_high_with_exact_span(self) -> None:
        line = "交通: 武蔵小杉駅 徒歩5分（道路距離640m）"
        [finding] = _calc(line, "RE-CALC-WALK")
        assert finding.severity == "high"
        assert finding.line_number == 1
        assert line[finding.match_start : finding.match_end] == "徒歩5分" == finding.original_excerpt
        assert finding.suggested_replacement == "徒歩8分"
        assert "640m ÷ 80m/分 = 8.0 → 切り上げ 8分" in finding.issue
        assert finding.requires_evidence is True

    def test_overstated_walk_time_is_medium_and_distance_before_walk(self) -> None:
        document = "物件概要\n道路距離640m・徒歩10分"
        [finding] = _calc(document, "RE-CALC-WALK")
        assert finding.severity == "medium"
        assert finding.line_number == 2
        assert document.splitlines()[1][finding.match_start : finding.match_end] == "徒歩10分"
        assert finding.suggested_replacement == "徒歩8分"

    @pytest.mark.parametrize(
        "line",
        [
            "駅 徒歩9分（道路距離641m）",
            "駅 徒歩8分（道路距離640m）",
            "駅 徒歩5分（約400m）",
            "駅 徒歩15分（道路距離1,200m）",
        ],
    )
    def test_correct_ceiling_rounding_produces_no_finding(self, line: str) -> None:
        assert _calc(line, "RE-CALC-WALK") == []

    def test_641m_requires_nine_minutes(self) -> None:
        [finding] = _calc("駅 徒歩8分（道路距離641m）", "RE-CALC-WALK")
        assert finding.suggested_replacement == "徒歩9分"
        assert "641m ÷ 80m/分" in finding.issue
        assert "切り上げ 9分" in finding.issue

    @pytest.mark.parametrize(
        "line",
        [
            "駅 徒歩3分・専有面積80m2",
            "駅 徒歩3分・専有面積80㎡",
            "駅 徒歩3分・専有面積80m²",
            "駅 徒歩3分・天井高2.5m",
            "駅 徒歩3分・天井高2,500mm",
            "駅 徒歩3分、全長120mの桜並木",
            "駅 徒歩3分（道路距離5m）",
        ],
    )
    def test_non_walking_measurements_are_ignored(self, line: str) -> None:
        assert _calc(line, "RE-CALC-WALK") == []

    def test_multiple_stations_on_one_line_pair_with_nearest_distance(self) -> None:
        line = "A駅 徒歩5分（道路距離400m）、B駅 徒歩10分（道路距離950m）"
        [finding] = _calc(line, "RE-CALC-WALK")
        assert line[finding.match_start : finding.match_end] == "徒歩10分"
        assert finding.suggested_replacement == "徒歩12分"


class TestAreaConversionCalculator:
    def test_area_mismatch_points_to_tsubo_expression(self) -> None:
        line = "専有面積: 66.0㎡（約25.0坪）／バルコニー面積: 10.2㎡"
        [finding] = _calc(line, "RE-CALC-AREA")
        assert finding.severity == "medium"
        assert finding.requires_evidence is True
        assert line[finding.match_start : finding.match_end] == "25.0坪" == finding.original_excerpt
        assert finding.suggested_replacement == "19.97坪"
        assert "66.0㎡ ÷ 3.305785㎡/坪 = 19.97坪" in finding.issue

    def test_slash_separated_land_area_mismatch(self) -> None:
        [finding] = _calc("土地面積 100㎡ / 35坪", "RE-CALC-AREA")
        assert finding.original_excerpt == "35坪"
        assert finding.suggested_replacement == "30.25坪"

    def test_land_and_building_areas_on_one_line_pair_with_own_sqm(self) -> None:
        line = "土地 165.28㎡（50.0坪）・建物 99.17㎡（35.0坪）"
        [finding] = _calc(line, "RE-CALC-AREA")
        assert line[finding.match_start : finding.match_end] == "35.0坪"
        assert finding.suggested_replacement == "30.00坪"

    @pytest.mark.parametrize(
        "line",
        [
            "専有面積 66.1㎡（約20.0坪）",
            "専有面積 66.0㎡（約20坪）",
            "土地面積 100.0㎡（約30.2坪）",
            "3.3㎡（1坪）あたり 120万円",
        ],
    )
    def test_normal_rounding_produces_no_finding(self, line: str) -> None:
        assert _calc(line, "RE-CALC-AREA") == []


class TestCalculatorDispatch:
    def test_fullwidth_digits_are_checked_with_exact_spans(self) -> None:
        line = "駅　徒歩５分（道路距離６４０ｍ）・６６．０㎡（約２５．０坪）"
        findings = evaluate_domain_calculators("real_estate", line)
        assert [(f.rule_id, f.original_excerpt, f.suggested_replacement) for f in findings] == [
            ("RE-CALC-WALK", "徒歩５分", "徒歩8分"),
            ("RE-CALC-AREA", "２５．０坪", "19.97坪"),
        ]
        assert all(line[f.match_start : f.match_end] == f.original_excerpt for f in findings)

    def test_other_domains_have_no_calculators(self) -> None:
        document = "駅 徒歩5分（道路距離640m）・66.0㎡（約25.0坪）"
        assert evaluate_domain_calculators("travel", document) == []
        assert evaluate_domain_calculators("insurance_fin", document) == []
        assert len(evaluate_domain_calculators(" Real_Estate ", document)) == 2


class TestGoldenCases:
    def test_golden_cases_cover_six_domains_with_five_cases_each(self) -> None:
        raw = json.loads(_GOLDEN_PATH.read_text(encoding="utf-8"))
        assert set(raw) == set(_EXPECTED_ORDER)
        assert sum(len(cases) for cases in raw.values()) == 30
        for domain_id, cases in raw.items():
            assert len(cases) == 5, domain_id
            assert sum(1 for c in cases if c["is_clean_control"]) == 1, domain_id
            assert all(c["expected_rule_ids"] == [] for c in cases if c["is_clean_control"])

    @pytest.mark.parametrize("domain_id", ["insurance_fin", "real_estate"])
    def test_new_golden_cases_match_deterministic_and_calculated_findings(self, domain_id: str) -> None:
        raw = json.loads(_GOLDEN_PATH.read_text(encoding="utf-8"))
        for case in raw[domain_id]:
            detected = _detected_rule_ids(domain_id, case["document"], case["custom_regulations"])
            assert detected == set(case["expected_rule_ids"]), case["case_id"]


class TestCalculatorSemanticContext:
    """rubber-duck B6 回帰: 別ラベル・別駅・直線距離を跨いだ誤ペアリングの防止とコロン/概数表記の検出。"""

    @pytest.mark.parametrize(
        "line",
        [
            "土地面積100㎡／建物面積20坪",
            "専有面積 66㎡／バルコニー面積 10坪",
            "土地 165.28㎡・建物 30坪",
            "専有面積66.0㎡（バルコニー面積約25.0坪）",
        ],
    )
    def test_area_values_under_different_labels_are_not_paired(self, line: str) -> None:
        assert _calc(line, "RE-CALC-AREA") == []

    @pytest.mark.parametrize(
        "line",
        ["66.0㎡（約25.0坪）", "66.0㎡ / 25.0坪", "66.0㎡（坪換算: 約25.0坪）", "66.0平方メートル（25.0坪）"],
    )
    def test_same_measurement_clause_is_still_checked(self, line: str) -> None:
        [finding] = _calc(line, "RE-CALC-AREA")
        assert finding.suggested_replacement == "19.97坪"

    @pytest.mark.parametrize(
        "line",
        [
            "A駅 徒歩8分、B駅 距離400m",
            "A駅 徒歩8分、B駅まで道路距離400m",
            "A駅 徒歩8分／B駅 道路距離400m",
            "A駅 徒歩8分。B駅からは道路距離400m",
            "A駅 徒歩8分；道路距離400m",
            "A駅 徒歩8分 東西線 道路距離400m",
        ],
    )
    def test_walk_and_distance_across_stations_or_clauses_are_not_paired(self, line: str) -> None:
        assert evaluate_domain_calculators("real_estate", line) == []

    def test_destination_phrase_for_same_route_is_still_paired(self) -> None:
        [finding] = _calc("徒歩5分（駅出入口まで道路距離640m）", "RE-CALC-WALK")
        assert finding.suggested_replacement == "徒歩8分"

    def test_straight_line_distance_yields_verification_only_guidance(self) -> None:
        line = "駅徒歩5分（直線距離640m）"
        findings = evaluate_domain_calculators("real_estate", line)
        assert [f.rule_id for f in findings] == ["RE-CALC-WALK-BASIS"]
        [basis] = findings
        assert basis.suggested_replacement is None
        assert basis.requires_evidence is True
        assert line[basis.match_start : basis.match_end] == "徒歩5分"
        assert "道路距離" in basis.issue and "直線距離" in basis.issue

    @pytest.mark.parametrize(
        "line",
        [
            "徒歩5分（道路距離：640m）",
            "徒歩5分（道路距離: 640m）",
            "徒歩5分（道路距離約640m）",
            "徒歩5分（道路距離 約640m）",
        ],
    )
    def test_colon_and_approximate_distance_syntax_is_detected(self, line: str) -> None:
        [finding] = _calc(line, "RE-CALC-WALK")
        assert finding.suggested_replacement == "徒歩8分"
        assert line[finding.match_start : finding.match_end] == "徒歩5分"

    def test_calculator_findings_flow_through_deterministic_review(self) -> None:
        detected = _detected_rule_ids("real_estate", "駅徒歩5分（直線距離640m）／専有面積66.0㎡（約25.0坪）")
        assert {"RE-CALC-WALK-BASIS", "RE-CALC-AREA"} <= detected
        assert "RE-CALC-WALK" not in detected


_RE_COMPLETE = (
    "所在地: 神奈川県川崎市中原区／交通: 武蔵小杉駅 徒歩8分（道路距離640m）／専有面積 66.1㎡（約20.0坪）／"
    "販売価格 8,980万円\n取引態様: 売主／宅地建物取引業 免許番号: 国土交通大臣(3)第9999号／情報公開日: 2026年12月1日"
)
_INS_COMPLETE = (
    "月額保険料はモデル例（契約年齢40歳・女性）です。契約概要・注意喚起情報をご確認ください。\n"
    "引受保険会社: サンプル生命保険株式会社／募文番号: SL-2026-0101（2026年12月作成）"
)


def _required_issue(domain_id: str, document: str, rule_id: str) -> str | None:
    pack = get_domain_pack(domain_id)
    assert pack is not None
    findings, _ = evaluate_document_deterministic(pack, document)
    return next((f.issue for f in findings if f.rule_id == rule_id), None)


class TestContextualRequiredFields:
    """rubber-duck B7 回帰: 単語の偶然一致で必須項目を通過させない正規表現ベースの必須確認。"""

    def test_complete_documents_pass_required_checks(self) -> None:
        assert _required_issue("real_estate", _RE_COMPLETE, "RE-REQ-002") is None
        assert _required_issue("insurance_fin", _INS_COMPLETE, "INS-REQ-001") is None

    def test_road_distance_never_satisfies_address(self) -> None:
        document = _RE_COMPLETE.replace("所在地: 神奈川県川崎市中原区／", "")
        assert "道路距離" in document
        issue = _required_issue("real_estate", document, "RE-REQ-002")
        assert issue is not None and "未確認項目: 所在地" in issue

    @pytest.mark.parametrize("address", ["東京都港区", "北海道札幌市", "大阪府大阪市", "京都府京都市", "神奈川県", "横浜市"])
    def test_real_address_indicators_satisfy_address(self, address: str) -> None:
        document = _RE_COMPLETE.replace("所在地: 神奈川県川崎市中原区", f"物件: {address}")
        assert _required_issue("real_estate", document, "RE-REQ-002") is None

    @pytest.mark.parametrize("unit", ["㎡", "m²", "m2", "ｍ²", "ｍ2", "平米", "平方メートル"])
    def test_area_units_consistent_with_calculators(self, unit: str) -> None:
        document = _RE_COMPLETE.replace("66.1㎡（約20.0坪）", f"66.1{unit}")
        assert _required_issue("real_estate", document, "RE-REQ-002") is None

    def test_missing_area_is_reported_alone(self) -> None:
        document = _RE_COMPLETE.replace("／専有面積 66.1㎡（約20.0坪）", "")
        issue = _required_issue("real_estate", document, "RE-REQ-002")
        assert issue is not None and issue.endswith("（未確認項目: 面積）")

    def test_document_number_and_contract_age_never_satisfy_creation_date(self) -> None:
        document = _INS_COMPLETE.replace("SL-2026-0101（2026年12月作成）", "2026-001") + "\n契約開始は2027年4月です。"
        assert "募文番号: 2026-001" in document and "契約年齢" in document
        issue = _required_issue("insurance_fin", document, "INS-REQ-001")
        assert issue is not None and issue.endswith("（未確認項目: 作成年月）")

    def test_bathroom_and_management_fee_never_satisfy_transit_or_price(self) -> None:
        document = (
            "所在地: 東京都港区／設備: バスルーム完備／専有面積: 66.1㎡／管理費: 月額12,000円\n"
            "取引態様: 売主／宅地建物取引業 免許番号: 国土交通大臣(3)第9999号／情報公開日: 2026年12月1日"
        )
        issue = _required_issue("real_estate", document, "RE-REQ-002")
        assert issue is not None and "交通・アクセス" in issue and "価格" in issue

    @pytest.mark.parametrize("date_text", ["2026年12月作成", "作成年月: 2026年12月", "作成日 2026/12/01", "2026/12 現在", "2026-12作成"])
    def test_creation_date_structures_are_recognized(self, date_text: str) -> None:
        document = _INS_COMPLETE.replace("（2026年12月作成）", f"（{date_text}）")
        assert _required_issue("insurance_fin", document, "INS-REQ-001") is None

    def test_invalid_group_pattern_is_rejected_at_load_time(self) -> None:
        from pydantic import ValidationError

        from src.domain_packs import RequiredItemRule

        base = {
            "rule_id": "X-REQ",
            "category": "c",
            "severity": "low",
            "title": "t",
            "any_keywords": ["k"],
            "issue": "i",
            "citation": "c",
            "suggested_addition": "a",
        }
        with pytest.raises(ValidationError):
            RequiredItemRule.model_validate({**base, "required_group_patterns": {"日付": "(unclosed"}})
        rule = RequiredItemRule.model_validate(
            {**base, "required_groups": {"語": ["キーワード"]}, "required_group_patterns": {"日付": r"\d{4}年"}}
        )
        assert rule.missing_group_labels("キーワード 2026年") == []
        assert rule.missing_group_labels("キーワードのみ") == ["日付"]


@pytest.mark.parametrize("domain_id", _EXPECTED_ORDER)
def test_golden_benchmark_is_perfect_for_every_pack(domain_id: str) -> None:
    from src.workbench_benchmark import run_benchmark_for_domain

    report = run_benchmark_for_domain(domain_id)
    assert report.total_cases == 5
    assert report.recall == 1.0
    assert report.precision == 1.0
    assert report.false_positive_rate == 0.0


class TestPhase35FalsePositivesAndNormalization:
    """不動産 RE-001 の施設用語誤検出防止と、全角・互換文字の正規化照合。"""

    @pytest.mark.parametrize(
        "document",
        ["モデルルームは完全予約制です。", "共用部は完全分煙・完全禁煙のラウンジ、完全バリアフリー設計。", "完全週休2日制の管理体制"],
    )
    def test_re001_ignores_ordinary_facility_terms(self, document: str) -> None:
        assert "RE-001" not in _detected_rule_ids("real_estate", document)

    def test_re001_still_flags_unsupported_superlatives(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        findings, _ = evaluate_document_deterministic(pack, "駅近の完全な住環境、完全保証付き。完全予約制の見学会。")
        assert [f.original_excerpt for f in findings if f.rule_id == "RE-001"] == ["完全", "完全"]

    def test_expanded_compatibility_characters_map_back_to_exact_original_span(self) -> None:
        pack = get_domain_pack("real_estate")
        assert pack is not None
        line = "地域で業界№1・業界Ｎｏ．１の特選住戸"
        findings, _ = evaluate_document_deterministic(pack, line)
        re001 = [f for f in findings if f.rule_id == "RE-001"]
        assert [f.original_excerpt for f in re001] == ["業界№1", "業界Ｎｏ．１", "特選"]
        assert all(line[f.match_start : f.match_end] == f.original_excerpt for f in re001)

    def test_halfwidth_voiced_kana_maps_composed_char_to_both_original_chars(self) -> None:
        from src.workbench import map_normalized_span, normalize_for_match_with_map

        norm, starts, ends = normalize_for_match_with_map("ｶﾞｲﾄﾞ")
        assert norm == "ガイド"
        assert map_normalized_span(starts, ends, 0, 1) == (0, 2)
        assert map_normalized_span(starts, ends, 2, 3) == (3, 5)

    def test_fullwidth_creation_date_satisfies_required_item(self) -> None:
        document = _INS_COMPLETE.replace("（2026年12月作成）", "（作成日：２０２６／１２／０１）")
        assert _required_issue("insurance_fin", document, "INS-REQ-001") is None
