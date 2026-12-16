"""Rule Pack Studio（ReDoS 検証・社内規程抽出・AI 候補補完・プレビュー・公開・永続ストア）のテスト。"""

from __future__ import annotations

import json
import re

import pytest
from pydantic import ValidationError

import src.pack_studio as pack_studio
from src import pack_studio_store, workbench_store
from src.domain_packs import DomainPack, DomainRule, get_domain_pack, list_domain_packs, reset_domain_pack_cache
from src.middleware import ShieldResult
from src.model_deployments import ModelDeploymentUnavailableError
from src.pack_studio import (
    DraftRequiredItemCandidate,
    DraftRuleCandidate,
    PackStudioDraft,
    UnsafeRegexError,
    bump_minor_version,
    draft_to_domain_pack,
    export_pack_json,
    finalize_custom_pack,
    generate_pack_draft,
    pack_to_draft,
    preview_pack_draft,
    validate_safe_regex,
)
from src.pack_studio_store import (
    MAX_CUSTOM_PACKS_PER_OWNER,
    CustomPackLimitError,
    PackVersionConflictError,
    clear_sqlite_custom_packs_sync,
    delete_custom_pack_sync,
    get_custom_pack_sync,
    list_custom_packs_sync,
    save_custom_pack_sync,
)
from src.workbench import (
    apply_case_findings,
    approve_review_case,
    create_review_case,
    get_review_case,
    recheck_review_case,
    run_review_for_case,
    update_finding_decision,
)
from src.workbench_store import StorageUnavailableError, StoreConflictError

POLICY_TEXT = """# 株式会社サンプルトラベル 広告表現ガイドライン（2026年版）
1. 「業界No.1」「最安値」「絶対」の使用を禁止する。
2. 旧社名「サンプル旅行」→「サンプルトラベル」へ統一すること。
3. 「Azure AI Foundry」ではなく「Microsoft Foundry」と記載する。
4. 割引は 20% まで。
5. 価格は税込で表示すること。
6. 必須項目: 問い合わせ先、旅行業登録番号、取消料
7. NGワード：激安、爆安
8. お客様に誤解を与えない丁寧なトーンで記載すること。
9. ブランドイメージを損なう表現は避ける。
10. 誇大表現は禁止。
"""
SUBJECTIVE_CLAUSES = (
    "お客様に誤解を与えない丁寧なトーンで記載すること",
    "ブランドイメージを損なう表現は避ける",
    "誇大表現は禁止",
)
VIOLATING_DOCUMENT = """# サンプル旅行 春の京都ツアー
業界No.1の満足度！今なら最大30%OFF。
Azure AI Foundry で旅程を提案します。
旅行代金: 9,800円（税別）
"""
CLEAN_DOCUMENT = """# サンプルトラベル 春の京都ツアー
Microsoft Foundry を活用した旅程提案で、春の京都をご案内します。
旅行代金: 49,800円（税込）。早期予約で10%OFF。
取消料: 出発日の20日前から発生します。
問い合わせ先: サンプルトラベル カスタマーデスク
旅行業登録番号: 観光庁長官登録旅行業第0000号
"""
FOUNDRY_ENDPOINT = "https://fake.services.ai.azure.com/api/projects/p"


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "pack_studio.db"))
    monkeypatch.delenv("DOMAIN_PACKS_PATH", raising=False)
    monkeypatch.delenv("WORKBENCH_REVIEW_MODEL", raising=False)
    monkeypatch.delenv("SEARCH_ENDPOINT", raising=False)
    monkeypatch.delenv("AZURE_SEARCH_ENDPOINT", raising=False)
    workbench_store.reset_store_backend_cache()
    reset_domain_pack_cache()
    yield
    workbench_store.reset_store_backend_cache()
    reset_domain_pack_cache()


def _rule(draft: PackStudioDraft, category: str, *, contains: str = "") -> DraftRuleCandidate:
    matches = [r for r in draft.rules if r.category == category and contains in r.citation]
    assert len(matches) == 1, [r.model_dump() for r in draft.rules]
    return matches[0]


async def _policy_draft() -> PackStudioDraft:
    return await generate_pack_draft(POLICY_TEXT, pack_name="Sample Travel Ad Policy", audience="宣伝部")


class TestSafeRegexValidator:
    """ReDoS 安全な正規表現検証。"""

    @pytest.mark.parametrize(
        "pattern",
        [
            r"(a+)+",
            r"([a-z]*)*",
            r"(.*)+",
            r"(.+){2,}",
            r"(?:\w+\s?)+",
            r"(a|ab)+",
            r"(a|a)*",
            r"(a)\1",
            r"(?P<x>a)(?P=x)",
            r"a*",
            r"(?=x)",
            r"a|",
            r"a{51}",
            "あ" * 301,
            "",
            r"(unclosed",
        ],
    )
    def test_rejects_unsafe_patterns(self, pattern: str) -> None:
        with pytest.raises(UnsafeRegexError):
            validate_safe_regex(pattern)

    @pytest.mark.parametrize(
        "pattern",
        [r"完全(?!予約|分煙)", r"最安値|業界No\.?1", r"\d+(?:[〜~\-]\d+)?%", r"税別|税抜き?|\+税", r"(?:ab|cd)+", r"(?<!Microsoft )Foundry"],
    )
    def test_accepts_safe_patterns(self, pattern: str) -> None:
        assert validate_safe_regex(pattern) == pattern

    def test_all_builtin_pack_patterns_pass(self) -> None:
        for pack in list_domain_packs():
            for rule in pack.rules:
                validate_safe_regex(rule.pattern)
            for item in pack.required_items:
                for pattern in item.required_group_patterns.values():
                    validate_safe_regex(pattern)

    def test_token_scanner_fallback_when_internal_parser_unavailable(self, monkeypatch) -> None:
        monkeypatch.setattr(pack_studio, "_sre_parser", None)
        for unsafe in (r"(a+)+", r"([a-z]*)*", r"(?:a|ab)+", r"(a)\1", r"a{60}", r"a*"):
            with pytest.raises(UnsafeRegexError):
                validate_safe_regex(unsafe)
        for safe in (r"完全(?!予約)", r"(?:\.\d{1,2})?円", r"(?P<n>ab)+", r"[(+*]+x"):
            assert validate_safe_regex(safe) == safe

    def test_candidate_models_enforce_safe_regex(self) -> None:
        base = {
            "rule_id": "X-1",
            "category": "c",
            "severity": "high",
            "title": "t",
            "issue_template": "{match}",
            "citation": "c",
            "suggested_guidance": "g",
        }
        with pytest.raises(ValidationError):
            DraftRuleCandidate(**base, pattern="(a+)+")
        with pytest.raises(ValidationError):
            DraftRequiredItemCandidate(
                rule_id="Q-1",
                category="c",
                severity="medium",
                title="t",
                any_keywords=["a"],
                required_group_patterns={"項目": "([a-z]*)*"},
                issue="i",
                citation="c",
                suggested_addition="s",
            )


class TestDeterministicExtraction:
    """LLM なしの社内規程 → ルール候補抽出。"""

    async def test_extracts_realistic_multi_clause_policy(self) -> None:
        draft = await _policy_draft()

        assert re.fullmatch(r"custom_sample_travel_ad_policy_[0-9a-f]{8}", draft.id)
        assert draft.audience == "宣伝部"
        assert draft.ai_used is False
        assert {r.extraction_method for r in draft.rules} == {"deterministic"}

        prohibited = _rule(draft, "禁止表現", contains="業界No.1")
        assert prohibited.pattern == r"業界No\.1|最安値|絶対"
        assert (prohibited.severity, prohibited.requires_evidence) == ("high", True)
        assert prohibited.citation == "「業界No.1」「最安値」「絶対」の使用を禁止する"
        assert prohibited.source_clause == prohibited.citation
        assert _rule(draft, "禁止表現", contains="NGワード").pattern == "激安|爆安"

        foundry = _rule(draft, "表記統一", contains="Azure AI Foundry")
        assert foundry.pattern == re.escape("Azure AI Foundry")
        assert (foundry.suggested_replacement, foundry.severity, foundry.requires_evidence) == (
            "Microsoft Foundry",
            "medium",
            False,
        )
        renamed = _rule(draft, "表記統一", contains="旧社名")
        assert (renamed.pattern, renamed.suggested_replacement) == ("サンプル旅行", "サンプルトラベル")

        discount = re.compile(_rule(draft, "割引表示").pattern)
        assert _rule(draft, "割引表示").severity == "high"
        assert [s for s in ("30%OFF", "20.5%OFF", "21% オフ", "100%OFF", "20%OFF", "15%割引", "120円") if discount.search(s)] == [
            "30%OFF",
            "20.5%OFF",
            "21% オフ",
            "100%OFF",
        ]

        tax = _rule(draft, "価格表示")
        assert re.search(tax.pattern, "9,800円（税別）") and re.search(tax.pattern, "税抜価格")
        assert (tax.severity, tax.requires_evidence, tax.suggested_replacement) == ("high", True, None)
        required_keywords = [item.any_keywords for item in draft.required_items]
        assert ["税込", "総額"] in required_keywords
        assert {"問い合わせ先", "旅行業登録番号", "取消料"} <= {kw for kws in required_keywords for kw in kws}

        for clause in SUBJECTIVE_CLAUSES:
            assert clause in draft.unextracted_clauses
        assert len(draft.unextracted_clauses) == len(SUBJECTIVE_CLAUSES)
        assert "業界No.1" in draft.sample_document and "税別" in draft.sample_document

    async def test_unquoted_forms_and_contained_replacement(self) -> None:
        draft = await generate_pack_draft(
            "「Foundry」は「Microsoft Foundry」に統一する\n"
            "旅行業登録番号を必ず記載すること\n"
            "対象店舗と実施期間を明記すること\n"
            "旧仕様の最安値表現は禁止\n"
            "「お得」は禁止ではない\n"
            "値引き上限 30%\n"
        )
        foundry = re.compile(_rule(draft, "表記統一").pattern)
        assert foundry.search("Foundry IQ") and not foundry.search("Microsoft Foundry")
        assert _rule(draft, "禁止表現").pattern == "最安値"
        assert re.search(_rule(draft, "割引表示").pattern, "35%OFF")
        assert [item.any_keywords for item in draft.required_items] == [["旅行業登録番号"], ["対象店舗"], ["実施期間"]]
        assert draft.unextracted_clauses == ["「お得」は禁止ではない"]

    async def test_pack_id_never_collides_with_builtin_ids(self) -> None:
        explicit = await generate_pack_draft("「激安」は禁止", pack_id="real_estate")
        assert re.fullmatch(r"custom_real_estate_[0-9a-f]{8}", explicit.id)
        japanese_only = await generate_pack_draft("「激安」は禁止", pack_name="社内規程")
        assert re.fullmatch(r"custom_pack_[0-9a-f]{8}", japanese_only.id)
        assert (await generate_pack_draft("「激安」は禁止", pack_id="My Pack!")).id == "my_pack"

    async def test_generated_pack_ids_are_collision_resistant(self) -> None:
        unnamed = [(await generate_pack_draft("「激安」は禁止")).id for _ in range(2)]
        assert unnamed[0] != unnamed[1]
        assert all(re.fullmatch(r"custom_pack_[0-9a-f]{8}", pack_id) for pack_id in unnamed)

        legal = await generate_pack_draft("「激安」は禁止", pack_name="ACME 法務")
        sales = await generate_pack_draft("「激安」は禁止", pack_name="ACME 営業")
        assert legal.id != sales.id
        assert re.fullmatch(r"custom_acme_[0-9a-f]{8}", legal.id) and re.fullmatch(r"custom_acme_[0-9a-f]{8}", sales.id)
        save_custom_pack_sync("owner-acme", finalize_custom_pack(legal))
        save_custom_pack_sync("owner-acme", finalize_custom_pack(sales))
        assert {p.name for p in list_custom_packs_sync("owner-acme")} == {"ACME 法務", "ACME 営業"}

        long_name = await generate_pack_draft("「激安」は禁止", pack_name="x" * 80)
        assert len(long_name.id) <= 40 and re.fullmatch(r"custom_x{24}_[0-9a-f]{8}", long_name.id)

    async def test_mandatory_suggestion_uses_unfilled_placeholder(self) -> None:
        draft = await generate_pack_draft("問い合わせ先として「電話番号」を記載すること。\n価格は税込で表示すること。")
        phone = next(item for item in draft.required_items if item.any_keywords == ["電話番号"])
        assert phone.suggested_addition == "【要記入: 電話番号】"
        tax = next(item for item in draft.required_items if item.any_keywords == ["税込", "総額"])
        assert tax.suggested_addition.startswith("【要記入") and tax.suggested_addition.endswith("】")

    async def test_alternative_terms_produce_single_any_keyword_rule(self) -> None:
        quoted = await generate_pack_draft("「電話番号」または「メールアドレス」を記載すること。")
        assert [item.any_keywords for item in quoted.required_items] == [["電話番号", "メールアドレス"]]
        assert "電話番号" in quoted.required_items[0].title and "メールアドレス" in quoted.required_items[0].title
        assert quoted.unextracted_clauses == []

        unquoted = await generate_pack_draft("電話番号もしくはメールアドレスを明記すること。")
        assert [item.any_keywords for item in unquoted.required_items] == [["電話番号", "メールアドレス"]]
        listed = await generate_pack_draft("必須項目: 電話番号又はメールアドレス、住所")
        assert [item.any_keywords for item in listed.required_items] == [["電話番号", "メールアドレス"], ["住所"]]

        pack = finalize_custom_pack(quoted)
        rule_id = pack.required_items[0].rule_id
        assert rule_id not in preview_pack_draft(pack, "お問い合わせ: メールアドレス info@example.com").matched_rule_ids
        assert rule_id in preview_pack_draft(pack, "春の京都ツアーのご案内").matched_rule_ids

    async def test_negated_obligations_do_not_emit_mandatory_rules(self) -> None:
        tax = await generate_pack_draft("税込表示を必須としない。")
        assert (tax.rules, tax.required_items) == ([], [])
        assert tax.unextracted_clauses == ["税込表示を必須としない"]

        mixed = await generate_pack_draft(
            "「FAX番号」の記載は不要。\n「担当者名」は記載しなくてよい。\n「電話番号」は必須、「URL」は必須ではない。"
        )
        assert [item.any_keywords for item in mixed.required_items] == [["電話番号"]]
        assert "「FAX番号」の記載は不要" in mixed.unextracted_clauses

    async def test_base_pack_rules_are_inherited_as_candidates(self) -> None:
        draft = await generate_pack_draft("「激安」は禁止", base_domain_id="retail_cpg")
        inherited = [r for r in draft.rules if r.rule_id.startswith("RET-")]
        assert len(inherited) == len(get_domain_pack("retail_cpg").rules)
        assert inherited[0].source_clause.startswith("ベース Pack")
        assert draft.base_domain_id == "retail_cpg"
        assert draft_to_domain_pack(draft).knowledge_base_name == get_domain_pack("retail_cpg").knowledge_base_name

    async def test_rejects_empty_oversized_and_unknown_base(self) -> None:
        with pytest.raises(ValueError):
            await generate_pack_draft("   ")
        with pytest.raises(ValueError):
            await generate_pack_draft("あ" * 30_001)
        with pytest.raises(ValueError):
            await generate_pack_draft("「激安」は禁止", base_domain_id="no_such_pack")


class _FakeAgent:
    def __init__(self, text: str, prompts: list[str]) -> None:
        self._text = text
        self._prompts = prompts

    async def run(self, prompt: str):
        self._prompts.append(prompt)
        return type("_Resp", (), {"text": self._text})()


class _FakeClient:
    def __init__(self, text: str, prompts: list[str]) -> None:
        self._text = text
        self._prompts = prompts

    def as_agent(self, **_kwargs):
        return _FakeAgent(self._text, self._prompts)


class TestAiEnrichment:
    """Foundry AI 候補補完（モック）。"""

    @pytest.fixture
    def foundry(self, monkeypatch):
        import src.agent_client as agent_client_mod
        import src.config as config_mod
        import src.middleware as middleware_mod

        state: dict[str, object] = {"shield_inputs": [], "prompts": [], "models": [], "response": "[]", "safe": True}

        async def _shield(text: str) -> ShieldResult:
            state["shield_inputs"].append(text)
            return ShieldResult(is_safe=bool(state["safe"]), details=None if state["safe"] else {"reason": "x"})

        def _client(model=None):
            state["models"].append(model)
            if isinstance(state["response"], Exception):
                raise state["response"]
            return _FakeClient(str(state["response"]), state["prompts"])

        monkeypatch.setattr(config_mod, "get_settings", lambda: {"project_endpoint": FOUNDRY_ENDPOINT})
        monkeypatch.setattr(middleware_mod, "check_prompt_shield", _shield)
        monkeypatch.setattr(agent_client_mod, "get_responses_client", _client)
        return state

    async def test_ai_candidates_are_validated_and_tagged(self, foundry) -> None:
        foundry["response"] = "候補は以下です:\n```json\n" + json.dumps(
            [
                {
                    "source_clause": SUBJECTIVE_CLAUSES[0],
                    "category": "断定表現",
                    "severity": "high",
                    "title": "利益の断定",
                    "pattern": "絶対に損しない|必ず儲かる",
                    "issue": "断定表現「{match}」があります。",
                    "guidance": "断定を避けてください。",
                    "suggested_replacement": None,
                },
                {"source_clause": SUBJECTIVE_CLAUSES[1], "pattern": "(a+)+", "title": "unsafe"},
                {"source_clause": SUBJECTIVE_CLAUSES[2], "pattern": "x*", "title": "empty"},
                {"source_clause": "規程に存在しない条項", "pattern": "架空", "title": "hallucinated"},
                42,
            ],
            ensure_ascii=False,
        ) + "\n```"

        draft = await generate_pack_draft(POLICY_TEXT, enable_ai=True)

        assert foundry["shield_inputs"] == [POLICY_TEXT.strip()]
        assert foundry["models"] == ["gpt-5-4-mini"]
        assert SUBJECTIVE_CLAUSES[0] in foundry["prompts"][0]
        ai_rules = [r for r in draft.rules if r.extraction_method == "ai_candidate"]
        assert len(ai_rules) == 1
        candidate = ai_rules[0]
        assert (candidate.rule_id, candidate.pattern, candidate.requires_evidence) == (
            "PS-AI-001",
            "絶対に損しない|必ず儲かる",
            True,
        )
        assert candidate.citation.startswith("AI推定:")
        assert candidate.source_clause == SUBJECTIVE_CLAUSES[0]
        assert (draft.ai_used, draft.ai_model) == (True, "gpt-5-4-mini")
        assert "不採用 4 件" in draft.ai_note
        assert len([r for r in draft.rules if r.extraction_method == "deterministic"]) >= 6

    async def test_prompt_shield_blocks_ai_but_keeps_deterministic_draft(self, foundry) -> None:
        foundry["safe"] = False
        draft = await generate_pack_draft(POLICY_TEXT, enable_ai=True)
        assert foundry["models"] == []
        assert draft.ai_used is False and "プロンプト注入" in draft.ai_note
        assert draft.rules and all(r.extraction_method == "deterministic" for r in draft.rules)

    async def test_falls_back_when_foundry_unconfigured_or_failing(self, foundry, monkeypatch) -> None:
        import src.config as config_mod

        foundry["response"] = RuntimeError("boom")
        failing = await generate_pack_draft(POLICY_TEXT, enable_ai=True)
        assert failing.ai_used is False and "RuntimeError" in failing.ai_note

        monkeypatch.setattr(config_mod, "get_settings", lambda: {})
        unconfigured = await generate_pack_draft(POLICY_TEXT, enable_ai=True)
        assert unconfigured.ai_used is False and "未接続" in unconfigured.ai_note
        assert len(unconfigured.rules) == len((await _policy_draft()).rules)

    async def test_disallowed_model_is_rejected(self, foundry) -> None:
        with pytest.raises(ModelDeploymentUnavailableError):
            await generate_pack_draft(POLICY_TEXT, enable_ai=True, review_model="not-allowed-model")


class TestPreview:
    """決定的審査エンジンによるリアルタイムプレビュー。"""

    async def test_preview_reports_matched_and_unmatched_rules(self) -> None:
        draft = await _policy_draft()
        pack = draft_to_domain_pack(draft)
        all_ids = [r.rule_id for r in pack.rules] + [r.rule_id for r in pack.required_items]

        violating = preview_pack_draft(pack, VIOLATING_DOCUMENT)
        expected = {
            _rule(draft, "禁止表現", contains="業界No.1").rule_id,
            _rule(draft, "表記統一", contains="Azure AI Foundry").rule_id,
            _rule(draft, "表記統一", contains="旧社名").rule_id,
            _rule(draft, "割引表示").rule_id,
            _rule(draft, "価格表示").rule_id,
            *(item.rule_id for item in draft.required_items),
        }
        assert set(violating.matched_rule_ids) == expected
        assert violating.unmatched_rule_ids == [_rule(draft, "禁止表現", contains="NGワード").rule_id]
        assert violating.finding_count == len(violating.findings) >= len(expected)
        assert violating.high_count + violating.medium_count + violating.low_count == violating.finding_count
        assert any(f["original_excerpt"] == "30%OFF" and f["severity"] == "high" for f in violating.findings)

        clean = preview_pack_draft(pack, CLEAN_DOCUMENT)
        assert (clean.finding_count, clean.matched_rule_ids) == (0, [])
        assert clean.unmatched_rule_ids == all_ids

    def test_preview_rejects_unsafe_regex_and_empty_document(self) -> None:
        unsafe_pack = get_domain_pack("travel").model_copy(
            update={
                "rules": [
                    DomainRule(
                        rule_id="BAD-1",
                        category="c",
                        severity="high",
                        title="t",
                        pattern="(a+)+$",
                        issue_template="{match}",
                        citation="c",
                        suggested_guidance="g",
                    )
                ]
            }
        )
        with pytest.raises(UnsafeRegexError):
            preview_pack_draft(unsafe_pack, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa!")
        with pytest.raises(ValueError):
            preview_pack_draft(get_domain_pack("travel"), "  ")

    def test_preview_runs_builtin_pack(self) -> None:
        pack = get_domain_pack("real_estate")
        result = preview_pack_draft(pack, pack.sample_document)
        assert result.finding_count > 0 and result.matched_rule_ids


class TestFinalizeAndExport:
    """公開前検証と DOMAIN_PACKS_PATH 互換 JSON 出力。"""

    async def test_rejects_builtin_pack_id_collision(self) -> None:
        draft = (await _policy_draft()).model_copy(update={"id": "real_estate"})
        with pytest.raises(ValueError, match="内蔵"):
            finalize_custom_pack(draft)

    async def test_excludes_disabled_candidates_and_bumps_version(self) -> None:
        draft = await _policy_draft()
        disabled_rule = draft.rules[0].model_copy(update={"enabled": False})
        disabled_item = draft.required_items[0].model_copy(update={"enabled": False})
        draft = draft.model_copy(
            update={"rules": [disabled_rule, *draft.rules[1:]], "required_items": [disabled_item, *draft.required_items[1:]]}
        )

        pack = finalize_custom_pack(draft, existing_pack=finalize_custom_pack(draft), expected_version="1.0.0")

        assert pack.version == "1.1.0"
        assert finalize_custom_pack(draft).version == "1.0.0"
        rule_ids = {r.rule_id for r in pack.rules} | {r.rule_id for r in pack.required_items}
        assert disabled_rule.rule_id not in rule_ids and disabled_item.rule_id not in rule_ids
        assert len(pack.rules) == len(draft.rules) - 1
        assert all(type(rule) is DomainRule for rule in pack.rules)
        assert "enabled" not in pack.model_dump()["rules"][0]

    async def test_finalize_distinguishes_create_and_update_versions(self) -> None:
        draft = await _policy_draft()
        created = finalize_custom_pack(draft)
        assert created.version == "1.0.0"

        with pytest.raises(PackVersionConflictError, match="version conflict"):
            finalize_custom_pack(draft, expected_version="1.0.0")
        with pytest.raises(PackVersionConflictError, match="expected=None, actual='1.0.0'"):
            finalize_custom_pack(draft, existing_pack=created)
        newer = created.model_copy(update={"version": "1.1.0"})
        with pytest.raises(PackVersionConflictError, match="expected='1.0.0', actual='1.1.0'"):
            finalize_custom_pack(draft, existing_pack=newer, expected_version="1.0.0")
        assert finalize_custom_pack(draft, existing_pack=newer, expected_version="1.1.0").version == "1.2.0"

    async def test_regulations_summary_only_includes_enabled_rules(self) -> None:
        draft = await _policy_draft()
        ng_rule = _rule(draft, "禁止表現", contains="NGワード")
        req_item = next(item for item in draft.required_items if item.any_keywords == ["取消料"])
        draft = draft.model_copy(
            update={
                "rules": [r.model_copy(update={"enabled": r.rule_id != ng_rule.rule_id}) for r in draft.rules],
                "required_items": [
                    item.model_copy(update={"enabled": item.rule_id != req_item.rule_id}) for item in draft.required_items
                ],
            }
        )
        assert "激安" in draft.regulations_summary

        pack = finalize_custom_pack(draft)

        assert "激安" not in pack.regulations_summary and "NGワード" not in pack.regulations_summary
        assert _rule(draft, "禁止表現", contains="業界No.1").title in pack.regulations_summary
        assert "旅行業登録番号" in pack.regulations_summary
        for clause in SUBJECTIVE_CLAUSES:
            assert clause not in pack.regulations_summary
        assert draft_to_domain_pack(draft).regulations_summary == pack.regulations_summary

    async def test_requires_enabled_rule_and_unique_rule_ids(self) -> None:
        draft = await _policy_draft()
        all_disabled = draft.model_copy(
            update={
                "rules": [r.model_copy(update={"enabled": False}) for r in draft.rules],
                "required_items": [r.model_copy(update={"enabled": False}) for r in draft.required_items],
            }
        )
        with pytest.raises(ValueError, match="1 件も"):
            finalize_custom_pack(all_disabled)
        duplicated = draft.model_copy(update={"rules": [draft.rules[0], draft.rules[0]]})
        with pytest.raises(ValueError, match="重複"):
            finalize_custom_pack(duplicated)

    def test_bump_minor_version(self) -> None:
        assert bump_minor_version("2.3.4") == "2.4.0"
        with pytest.raises(ValueError):
            bump_minor_version("v1")

    async def test_export_round_trips_and_loads_as_overlay(self, tmp_path, monkeypatch) -> None:
        pack = finalize_custom_pack(await _policy_draft())
        raw = export_pack_json(pack)

        assert raw.decode("utf-8").count("禁止表現") >= 1 and "\\u" not in raw.decode("utf-8")
        assert DomainPack.model_validate_json(raw) == pack
        overlay_dir = tmp_path / "overlay"
        overlay_dir.mkdir()
        (overlay_dir / f"{pack.id}.json").write_bytes(raw)
        monkeypatch.setenv("DOMAIN_PACKS_PATH", str(overlay_dir))
        reset_domain_pack_cache()
        assert get_domain_pack(pack.id) == pack
        with pytest.raises(ValueError, match="サーバー管理"):
            finalize_custom_pack(pack_to_draft(pack))

    async def test_pack_to_draft_round_trip(self) -> None:
        pack = finalize_custom_pack(await _policy_draft())
        assert draft_to_domain_pack(pack_to_draft(pack)) == pack


def _custom_pack(pack_id: str, name: str = "カスタム Pack") -> DomainPack:
    draft = PackStudioDraft(
        id=pack_id,
        name=name,
        short_name=name[:16],
        audience="宣伝部",
        description="テスト用カスタム Pack",
        regulations_summary="「激安」は禁止",
        rules=[
            DraftRuleCandidate(
                rule_id="PS-NG-001",
                category="禁止表現",
                severity="high",
                title="禁止表現「激安」",
                pattern="激安",
                issue_template="禁止表現「{match}」",
                citation="「激安」は禁止",
                suggested_guidance="削除してください。",
                requires_evidence=True,
            )
        ],
        sample_document="激安ツアー",
    )
    return finalize_custom_pack(draft)


class _FakeCosmosContainer:
    """パーティションキー（user_id）単位で項目を分離し、create(409) / ETag 条件付き replace(412) を再現する Cosmos モック。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, object]] = {}
        self._etag_seq = 0

    @staticmethod
    def _error(code: int) -> Exception:
        err = Exception(f"({code}) cosmos error")
        err.status_code = code  # type: ignore[attr-defined]
        return err

    def _store(self, body) -> dict[str, object]:
        self._etag_seq += 1
        doc = {**json.loads(json.dumps(body)), "_etag": f'"etag-{self._etag_seq}"'}
        self.items[(body["user_id"], body["id"])] = doc
        return doc

    def read_item(self, item, partition_key):
        doc = self.items.get((partition_key, item))
        if doc is None:
            raise self._error(404)
        return json.loads(json.dumps(doc))

    def create_item(self, body):
        if (body["user_id"], body["id"]) in self.items:
            raise self._error(409)
        return self._store(body)

    def replace_item(self, item, body, etag=None, match_condition=None):
        current = self.items.get((body["user_id"], item))
        if current is None:
            raise self._error(404)
        if match_condition is not None and current["_etag"] != etag:
            raise self._error(412)
        return self._store(body)

    def delete_item(self, item, partition_key):
        if self.items.pop((partition_key, item), None) is None:
            raise self._error(404)

    def query_items(self, query, parameters, partition_key):
        params = {p["name"]: p["value"] for p in parameters}
        docs = [
            doc
            for (pk, _), doc in self.items.items()
            if pk == partition_key and doc["user_id"] == params["@owner"] and doc["doc_type"] == params["@dtype"]
        ]
        if "COUNT(1)" in query:
            return [len(docs)]
        return sorted(docs, key=lambda doc: str(doc["updated_at"]), reverse=True)


class _RacingCosmosContainer(_FakeCosmosContainer):
    """読み取り直後に別操作が同じ Pack を作成・更新した状況（409 / 412）を再現するモック。"""

    def __init__(self, racing_body: dict[str, object]) -> None:
        super().__init__()
        self._racing_body = racing_body

    def create_item(self, body):
        self._store(self._racing_body)
        return super().create_item(body)

    def replace_item(self, item, body, etag=None, match_condition=None):
        self._store(self._racing_body)
        return super().replace_item(item, body, etag=etag, match_condition=match_condition)


class _UnavailableCosmosContainer:
    def _fail(self, *_args, **_kwargs):
        err = Exception("(503) Service Unavailable")
        err.status_code = 503  # type: ignore[attr-defined]
        raise err

    read_item = create_item = replace_item = delete_item = query_items = _fail


def _use_cosmos(monkeypatch, container) -> None:
    monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
    monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: container)


def _assert_owner_isolation() -> None:
    pack_a = save_custom_pack_sync("owner-a", _custom_pack("custom_shared", "A の Pack"))
    assert get_custom_pack_sync("owner-a", "custom_shared") == pack_a
    assert get_custom_pack_sync("owner-b", "custom_shared") is None
    assert list_custom_packs_sync("owner-b") == []
    assert delete_custom_pack_sync("owner-b", "custom_shared") is False

    save_custom_pack_sync("owner-b", _custom_pack("custom_shared", "B の Pack"))
    assert get_custom_pack_sync("owner-a", "custom_shared").name == "A の Pack"
    assert get_custom_pack_sync("owner-b", "custom_shared").name == "B の Pack"

    updated = _custom_pack("custom_shared", "A の Pack v2").model_copy(update={"version": "1.1.0"})
    save_custom_pack_sync("owner-a", updated, expected_version="1.0.0")
    assert [p.version for p in list_custom_packs_sync("owner-a")] == ["1.1.0"]
    assert get_custom_pack_sync("owner-b", "custom_shared").name == "B の Pack"

    assert delete_custom_pack_sync("owner-a", "custom_shared") is True
    assert get_custom_pack_sync("owner-a", "custom_shared") is None
    assert get_custom_pack_sync("owner-b", "custom_shared") is not None
    assert get_custom_pack_sync("owner-a", "../etc/passwd") is None


def _assert_pack_cap() -> None:
    for index in range(MAX_CUSTOM_PACKS_PER_OWNER):
        save_custom_pack_sync("owner-cap", _custom_pack(f"custom_cap_{index:02d}"))
    with pytest.raises(CustomPackLimitError):
        save_custom_pack_sync("owner-cap", _custom_pack("custom_cap_overflow"))
    save_custom_pack_sync("owner-cap", _custom_pack("custom_cap_00", "上書きは上限対象外"), expected_version="1.0.0")
    save_custom_pack_sync("owner-other", _custom_pack("custom_cap_overflow"))
    assert len(list_custom_packs_sync("owner-cap")) == MAX_CUSTOM_PACKS_PER_OWNER


def _assert_version_cas() -> None:
    save_custom_pack_sync("owner-cas", _custom_pack("custom_cas", "v1"))
    with pytest.raises(PackVersionConflictError, match="expected=None, actual='1.0.0'"):
        save_custom_pack_sync("owner-cas", _custom_pack("custom_cas", "別タブで同 ID を新規作成"))
    with pytest.raises(PackVersionConflictError):
        save_custom_pack_sync("owner-cas", _custom_pack("custom_missing"), expected_version="1.0.0")

    v2 = _custom_pack("custom_cas", "v2").model_copy(update={"version": "1.1.0"})
    with pytest.raises(PackVersionConflictError, match="expected='0.9.0', actual='1.0.0'"):
        save_custom_pack_sync("owner-cas", v2, expected_version="0.9.0")
    assert save_custom_pack_sync("owner-cas", v2, expected_version="1.0.0").version == "1.1.0"
    with pytest.raises(PackVersionConflictError):
        save_custom_pack_sync("owner-cas", v2.model_copy(update={"name": "stale", "version": "1.2.0"}), expected_version="1.0.0")

    stored = get_custom_pack_sync("owner-cas", "custom_cas")
    assert (stored.version, stored.name) == ("1.1.0", "v2")
    assert get_custom_pack_sync("owner-cas", "custom_missing") is None


class TestPackStudioStore:
    """所有者分離された Custom Pack 永続ストア。"""

    def test_sqlite_crud_owner_isolation_and_cap(self) -> None:
        _assert_owner_isolation()
        _assert_pack_cap()
        clear_sqlite_custom_packs_sync()
        assert list_custom_packs_sync("owner-cap") == []

    def test_sqlite_version_compare_and_swap(self) -> None:
        _assert_version_cas()

    def test_cosmos_version_compare_and_swap(self, monkeypatch) -> None:
        container = _FakeCosmosContainer()
        _use_cosmos(monkeypatch, container)
        _assert_version_cas()
        assert container.items[("owner-cas", "wb-pack-custom_cas")]["version"] == "1.1.0"

    def test_cosmos_concurrent_create_and_update_raise_conflict(self, monkeypatch) -> None:
        racing_pack = _custom_pack("custom_race", "別操作で保存")
        racing_body: dict[str, object] = {
            "id": "wb-pack-custom_race",
            "user_id": "owner-a",
            "doc_type": "workbench_custom_pack",
            "pack_id": "custom_race",
            "version": racing_pack.version,
            "pack_json": racing_pack.model_dump_json(),
            "updated_at": "2026-12-17T00:00:00+00:00",
        }
        create_race = _RacingCosmosContainer(racing_body)
        _use_cosmos(monkeypatch, create_race)
        with pytest.raises(PackVersionConflictError):
            save_custom_pack_sync("owner-a", _custom_pack("custom_race", "自分の新規作成"))
        assert get_custom_pack_sync("owner-a", "custom_race").name == "別操作で保存"

        update_race = _RacingCosmosContainer(racing_body)
        update_race._store(racing_body)
        _use_cosmos(monkeypatch, update_race)
        mine = _custom_pack("custom_race", "自分の更新").model_copy(update={"version": "1.1.0"})
        with pytest.raises(PackVersionConflictError):
            save_custom_pack_sync("owner-a", mine, expected_version="1.0.0")
        assert get_custom_pack_sync("owner-a", "custom_race").name == "別操作で保存"

    def test_store_rejects_builtin_ids_and_empty_owner(self) -> None:
        with pytest.raises(ValueError):
            save_custom_pack_sync("owner-a", get_domain_pack("travel"))
        with pytest.raises(ValueError):
            save_custom_pack_sync(" ", _custom_pack("custom_x"))

    def test_cosmos_crud_owner_isolation_and_cap(self, monkeypatch) -> None:
        container = _FakeCosmosContainer()
        _use_cosmos(monkeypatch, container)
        _assert_owner_isolation()
        doc = container.items[("owner-b", "wb-pack-custom_shared")]
        assert (doc["doc_type"], doc["pack_id"], doc["ttl"]) == ("workbench_custom_pack", "custom_shared", -1)
        _assert_pack_cap()

    def test_cosmos_ignores_foreign_doc_types(self, monkeypatch) -> None:
        container = _FakeCosmosContainer()
        container.items[("owner-a", "wb-pack-custom_case")] = {
            "id": "wb-pack-custom_case",
            "user_id": "owner-a",
            "doc_type": "workbench_case",
        }
        _use_cosmos(monkeypatch, container)
        assert get_custom_pack_sync("owner-a", "custom_case") is None
        assert delete_custom_pack_sync("owner-a", "custom_case") is False
        with pytest.raises(StoreConflictError):
            save_custom_pack_sync("owner-a", _custom_pack("custom_case"))

    def test_cosmos_outage_fails_closed_without_sqlite_fallback(self, monkeypatch) -> None:
        _use_cosmos(monkeypatch, _UnavailableCosmosContainer())
        with pytest.raises(StorageUnavailableError):
            save_custom_pack_sync("owner-a", _custom_pack("custom_outage"))
        with pytest.raises(StorageUnavailableError):
            list_custom_packs_sync("owner-a")
        with pytest.raises(StorageUnavailableError):
            get_custom_pack_sync("owner-a", "custom_outage")
        with pytest.raises(StorageUnavailableError):
            delete_custom_pack_sync("owner-a", "custom_outage")

        def _init_failure():
            raise StorageUnavailableError("init failed")

        monkeypatch.setattr(workbench_store, "_get_cosmos_container", _init_failure)
        with pytest.raises(StorageUnavailableError):
            save_custom_pack_sync("owner-a", _custom_pack("custom_outage"))

        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
        assert list_custom_packs_sync("owner-a") == []
        assert pack_studio_store.get_custom_pack_sync("owner-a", "custom_outage") is None


def _rule_ids(findings) -> set[str]:
    return {finding.rule_id for finding in findings}


class TestCustomPackReviewLifecycle:
    """カスタム Pack を使った審査案件の必須記載プレースホルダーと Pack 版固定（スナップショット）。"""

    async def test_accepted_mandatory_placeholder_does_not_resolve_missing_item(self) -> None:
        owner = "owner-b4"
        draft = await generate_pack_draft("問い合わせ先として「電話番号」を記載すること。", pack_name="連絡先規程")
        pack = save_custom_pack_sync(owner, finalize_custom_pack(draft))
        phone_rule = pack.required_items[0].rule_id
        case = await create_review_case(owner_id=owner, domain_id=pack.id, title="春の京都", document="春の京都ツアーのご案内です。")
        case = await run_review_for_case(case.case_id, owner)
        finding = next(f for f in case.findings if f.rule_id == phone_rule)
        assert finding.suggested_replacement == "【要記入: 電話番号】"

        async def _accept_apply_recheck(custom_replacement: str | None):
            current = await get_review_case(case.case_id, owner)
            current = await update_finding_decision(
                case_id=case.case_id,
                owner_id=owner,
                finding_id=finding.finding_id,
                decision="accepted",
                custom_replacement=custom_replacement,
                expected_revision=current.revision,
            )
            current = await apply_case_findings(case.case_id, owner, expected_revision=current.revision)
            return await recheck_review_case(case.case_id, owner, expected_revision=current.revision)

        placeholder = await _accept_apply_recheck(None)
        assert "【要記入: 電話番号】" in placeholder.revised_document
        assert phone_rule in _rule_ids(placeholder.revised_recheck_findings)
        assert placeholder.recheck_summary.remaining_finding_ids == [finding.finding_id]
        with pytest.raises(ValueError, match="未記入プレースホルダー"):
            await approve_review_case(
                case_id=case.case_id,
                owner_id=owner,
                approver_id="reviewer",
                approver_name="Reviewer",
                approver_auth_mode="local_demo",
                expected_revision=placeholder.revision,
            )

        instruction_only = await _accept_apply_recheck("「電話番号」を明記してください。")
        assert phone_rule in _rule_ids(instruction_only.revised_recheck_findings)

        filled = await _accept_apply_recheck("お問い合わせ電話番号: 03-1234-5678")
        assert phone_rule not in _rule_ids(filled.revised_recheck_findings)
        assert filled.recheck_summary.resolved_finding_ids == [finding.finding_id]

    async def test_case_rechecks_against_recorded_pack_snapshot(self) -> None:
        owner = "owner-b5"
        v1 = save_custom_pack_sync(
            owner, finalize_custom_pack(await generate_pack_draft("「激安」は禁止。\n「爆安」は禁止。", pack_name="価格表現"))
        )
        removed_rule = next(rule.rule_id for rule in v1.rules if rule.pattern == "激安")

        async def _applied_case(title: str):
            created = await create_review_case(owner_id=owner, domain_id=v1.id, title=title, document="激安ツアーのご案内")
            assert (created.pack_version, created.pack_snapshot["version"]) == ("1.0.0", "1.0.0")
            reviewed = await run_review_for_case(created.case_id, owner)
            assert removed_rule in _rule_ids(reviewed.findings)
            return await apply_case_findings(created.case_id, owner, expected_revision=reviewed.revision)

        kept = await _applied_case("版固定")
        migrated = await _applied_case("最新版へ移行")
        legacy = await _applied_case("スナップショット未記録の旧案件")
        legacy.pack_snapshot = None
        workbench_store.save_case_sync(legacy, expected_revision=legacy.revision)

        v2_draft = pack_to_draft(v1)
        v2_draft = v2_draft.model_copy(
            update={"rules": [rule.model_copy(update={"enabled": rule.rule_id != removed_rule}) for rule in v2_draft.rules]}
        )
        v2 = save_custom_pack_sync(
            owner, finalize_custom_pack(v2_draft, existing_pack=v1, expected_version="1.0.0"), expected_version="1.0.0"
        )
        assert v2.version == "1.1.0" and removed_rule not in _rule_ids(v2.rules)

        kept_recheck = await recheck_review_case(kept.case_id, owner)
        assert removed_rule in _rule_ids(kept_recheck.revised_recheck_findings)
        assert (kept_recheck.pack_version, kept_recheck.recheck_summary.pack_version) == ("1.0.0", "1.0.0")
        assert kept_recheck.recheck_summary.pack_warning == ""

        legacy_recheck = await recheck_review_case(legacy.case_id, owner)
        assert legacy_recheck.recheck_summary.pack_version == "1.1.0"
        assert "v1.0.0" in legacy_recheck.recheck_summary.pack_warning
        assert removed_rule not in _rule_ids(legacy_recheck.revised_recheck_findings)

        migrated_recheck = await recheck_review_case(migrated.case_id, owner, migrate_to_latest_pack=True)
        assert (migrated_recheck.pack_version, migrated_recheck.pack_snapshot["version"]) == ("1.1.0", "1.1.0")
        assert removed_rule not in _rule_ids(migrated_recheck.revised_recheck_findings)
        assert migrated_recheck.recheck_summary.resolved_count == 1

        assert delete_custom_pack_sync(owner, v1.id) is True
        after_delete = await recheck_review_case(kept.case_id, owner)
        assert removed_rule in _rule_ids(after_delete.revised_recheck_findings)
        assert after_delete.recheck_summary.pack_version == "1.0.0"
        rereviewed = await run_review_for_case(kept.case_id, owner)
        assert rereviewed.pack_version == "1.0.0" and removed_rule in _rule_ids(rereviewed.findings)
        assert (await recheck_review_case(migrated.case_id, owner)).recheck_summary.pack_version == "1.1.0"
        with pytest.raises(ValueError, match="見つかりません"):
            await recheck_review_case(migrated.case_id, owner, migrate_to_latest_pack=True)

        public = rereviewed.public_dict()
        assert "pack_snapshot" not in public and public["pack_snapshot_recorded"] is True
