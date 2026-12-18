"""e-Gov 法令 API v2 クライアント（引用条文の公式照合）と審査パイプライン統合のテスト。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest

from src import egov_law_client as egov
from src.egov_law_client import (
    ALLOWED_LAW_IDS,
    StatutoryReference,
    clear_egov_law_cache,
    enrich_findings_with_egov_laws,
    extract_statutory_citation_targets,
    fetch_egov_law_snapshot,
    parse_egov_law_payload,
)

_KEIHYO = "337AC0000000134"
_SHOHISHA = "412AC0000000061"
_KOJIN = "415AC0000000057"


def _article(num: str, title: str, caption: str, sentence: str, *items: str) -> dict:
    paragraph_children: list[dict] = [
        {"tag": "ParagraphNum", "attr": {}, "children": []},
        {"tag": "ParagraphSentence", "attr": {}, "children": [{"tag": "Sentence", "attr": {"Num": "1"}, "children": [sentence]}]},
    ]
    kanji = "一二三四五"
    for idx, item in enumerate(items):
        paragraph_children.append(
            {
                "tag": "Item",
                "attr": {"Num": str(idx + 1)},
                "children": [
                    {"tag": "ItemTitle", "attr": {}, "children": [kanji[idx]]},
                    {"tag": "ItemSentence", "attr": {}, "children": [{"tag": "Sentence", "attr": {}, "children": [item]}]},
                ],
            }
        )
    return {
        "tag": "Article",
        "attr": {"Num": num},
        "children": [
            {"tag": "ArticleCaption", "attr": {}, "children": [caption]},
            {"tag": "ArticleTitle", "attr": {}, "children": [title]},
            {"tag": "Paragraph", "attr": {"Num": "1"}, "children": paragraph_children},
        ],
    }


def _payload(
    law_id: str,
    title: str,
    law_num: str,
    main_articles: list[dict],
    suppl_articles: list[dict] | None = None,
    *,
    suppl_first: bool = False,
) -> dict:
    main = {"tag": "MainProvision", "attr": {}, "children": [{"tag": "Chapter", "attr": {"Num": "1"}, "children": main_articles}]}
    suppl = {"tag": "SupplProvision", "attr": {"AmendLawNum": "平成一五年五月二三日法律第四五号"}, "children": suppl_articles or []}
    provisions = [suppl, main] if suppl_first else [main, suppl]
    return {
        "attached_files_info": None,
        "law_info": {"law_id": law_id, "law_num": law_num, "promulgation_date": "1962-05-15"},
        "revision_info": {"law_title": title, "amendment_enforcement_date": "2026-05-21"},
        "law_full_text": {
            "tag": "Law",
            "attr": {},
            "children": [
                {"tag": "LawNum", "attr": {}, "children": [law_num]},
                {"tag": "LawBody", "attr": {}, "children": [{"tag": "LawTitle", "attr": {}, "children": [title]}, *provisions]},
            ],
        },
    }


def _keihyo_payload(*, suppl_first: bool = False) -> dict:
    return _payload(
        _KEIHYO,
        "不当景品類及び不当表示防止法",
        "昭和三十七年法律第百三十四号",
        [
            _article("1", "第一条", "（目的）", "この法律は、商品及び役務の取引に関連する不当な景品類及び表示による顧客の誘引を防止する。"),
            _article(
                "5",
                "第五条",
                "（不当な表示の禁止）",
                "事業者は、自己の供給する商品又は役務の取引について、次の各号のいずれかに該当する表示をしてはならない。",
                "商品又は役務の品質、規格その他の内容について著しく優良であると示す表示",
            ),
        ],
        [_article("5", "第五条", "（検討）", "政府は、この法律の施行後五年を経過した場合において、検討を加えるものとする。")],
        suppl_first=suppl_first,
    )


def _shohisha_payload() -> dict:
    return _payload(
        _SHOHISHA,
        "消費者契約法",
        "平成十二年法律第六十一号",
        [
            _article(
                "8",
                "第八条",
                "（事業者の損害賠償の責任を免除する条項等の無効）",
                "次に掲げる消費者契約の条項は、無効とする。",
                "事業者の債務不履行により消費者に生じた損害を賠償する責任の全部を免除する条項",
            ),
            _article("8_2", "第八条の二", "（消費者の解除権を放棄させる条項等の無効）", "消費者の解除権を放棄させる条項は、無効とする。"),
        ],
        [_article("8", "第八条", "（経過措置）", "附則の経過措置。")],
    )


class _FakeEgov:
    """e-Gov 法令 API v2 の応答を模した httpx.MockTransport ハンドラ（受信リクエストを記録）。"""

    def __init__(self, payloads: dict[str, dict] | None = None, *, error: Exception | None = None) -> None:
        self.payloads = payloads or {}
        self.error = error
        self.requests: list[httpx.Request] = []
        self.override: Callable[[httpx.Request], httpx.Response] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if self.override is not None:
            return self.override(request)
        payload = self.payloads.get(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(404) if payload is None else httpx.Response(200, json=payload)


@pytest.fixture(autouse=True)
def _isolate_egov(monkeypatch) -> None:
    monkeypatch.delenv("WORKBENCH_DISABLE_EGOV_API", raising=False)
    monkeypatch.delenv("WORKBENCH_ENABLE_EGOV_API_IN_TESTS", raising=False)
    clear_egov_law_cache()
    yield
    clear_egov_law_cache()


@pytest.fixture
def fake_egov(monkeypatch) -> _FakeEgov:
    """e-Gov 照会を明示的に有効化し、外部通信の代わりにモック応答を返す。"""
    fake = _FakeEgov({_KEIHYO: _keihyo_payload(), _SHOHISHA: _shohisha_payload()})
    monkeypatch.setenv("WORKBENCH_ENABLE_EGOV_API_IN_TESTS", "1")
    monkeypatch.setattr(
        egov,
        "_new_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(fake.handler), follow_redirects=False),
    )
    return fake


def _finding(citation: str, **extra: object) -> SimpleNamespace:
    extra.setdefault("evidence_source", "pack_rule")
    return SimpleNamespace(evidence_citation=citation, statutory_reference=None, **extra)


class TestCitationExtraction:
    def test_every_allowlisted_alias_resolves_to_its_statute(self) -> None:
        assert len(ALLOWED_LAW_IDS) == 12
        for law_id, statute in ALLOWED_LAW_IDS.items():
            for alias in statute.aliases:
                assert extract_statutory_citation_targets(f"{alias}第5条（参照）") == [(law_id, "5")], alias

    @pytest.mark.parametrize(
        ("citation", "expected"),
        [
            ("景品表示法第5条第1号", [(_KEIHYO, "5")]),
            ("景表法第５条", [(_KEIHYO, "5")]),
            ("消費者契約法第8条の2（解除権放棄条項の無効）", [(_SHOHISHA, "8_2")]),
            ("宅地建物取引業法第47条の2", [("327AC1000000176", "47_2")]),
            ("特定商取引法第12条の6（最終確認画面）", [("351AC0000000057", "12_6")]),
            ("保険業法第300条第1項第7号", [("407AC0000000105", "300")]),
            ("保険業法第三百条第一項", [("407AC0000000105", "300")]),
            ("宅建業法第四十七条の二", [("327AC1000000176", "47_2")]),
            ("旅行業法第１２条の８", [("327AC0100000239", "12_8")]),
            ("個人情報保護法ガイドライン", [(_KOJIN, None)]),
            ("消費者契約法第8条の一部を準用", [(_SHOHISHA, "8")]),
        ],
    )
    def test_article_numbers_are_normalized_to_egov_num(self, citation: str, expected: list) -> None:
        assert extract_statutory_citation_targets(citation) == expected

    def test_multiple_statutes_keep_order_and_deduplicate(self) -> None:
        citation = "保険業法第300条第1項第7号 / 金融商品取引法第38条第2号 / 保険業法第300条"
        assert extract_statutory_citation_targets(citation) == [("407AC0000000105", "300"), ("323AC0000000025", "38")]

    @pytest.mark.parametrize(
        "citation",
        ["保険業法施行規則第234条", "旅行業法施行令第1条", "社内募集文書審査基準 §1.2", "民法第548条の4", "", "薬事法第66条"],
    )
    def test_non_allowlisted_or_subordinate_regulations_are_ignored(self, citation: str) -> None:
        assert extract_statutory_citation_targets(citation) == []


class TestMainProvisionParsing:
    @pytest.mark.parametrize("suppl_first", [False, True])
    def test_suppl_provision_article_never_overwrites_main_article(self, suppl_first: bool) -> None:
        snapshot = parse_egov_law_payload(_KEIHYO, _keihyo_payload(suppl_first=suppl_first))
        assert snapshot is not None
        article = snapshot.articles["5"]
        assert article.label == "第五条（不当な表示の禁止）"
        assert article.excerpt.startswith("事業者は、自己の供給する商品又は役務の取引について")
        assert "一 商品又は役務の品質" in article.excerpt
        assert "検討" not in article.excerpt and "施行後五年" not in article.excerpt
        assert sorted(snapshot.articles) == ["1", "5"]
        assert (snapshot.law_title, snapshot.law_num, snapshot.enforcement_date) == (
            "不当景品類及び不当表示防止法",
            "昭和三十七年法律第百三十四号",
            "2026-05-21",
        )

    def test_long_article_excerpt_is_truncated_with_ellipsis(self) -> None:
        payload = _payload(_SHOHISHA, "消費者契約法", "平成十二年法律第六十一号", [_article("10", "第十条", "（無効）", "長" * 400)])
        snapshot = parse_egov_law_payload(_SHOHISHA, payload)
        assert snapshot is not None
        excerpt = snapshot.articles["10"].excerpt
        assert len(excerpt) == egov.MAX_EXCERPT_CHARS and excerpt.endswith("…")

    def test_payload_for_another_law_is_rejected(self) -> None:
        assert parse_egov_law_payload(_SHOHISHA, _keihyo_payload()) is None

    @pytest.mark.parametrize("revision_info", [{"law_title": "消費者契約法"}, {"law_title": "消費者契約法", "amendment_enforcement_date": ""}, None])
    def test_missing_amendment_enforcement_date_is_never_replaced_by_promulgation_date(self, revision_info) -> None:
        payload = _shohisha_payload()
        payload["law_info"]["promulgation_date"] = "2000-05-12"
        payload["revision_info"] = revision_info
        snapshot = parse_egov_law_payload(_SHOHISHA, payload)
        assert snapshot is not None
        assert snapshot.enforcement_date == ""
        reference = egov.build_statutory_reference(snapshot, "8")
        assert reference.enforcement_date == "" and "2000-05-12" not in reference.model_dump_json()


class TestFetchSecurityAndCache:
    def test_fetch_uses_fixed_official_url_without_redirects(self, fake_egov: _FakeEgov) -> None:
        snapshot = fetch_egov_law_snapshot(_KEIHYO)
        assert snapshot is not None and snapshot.articles["5"].label == "第五条（不当な表示の禁止）"
        [request] = fake_egov.requests
        assert str(request.url) == f"https://laws.e-gov.go.jp/api/2/law_data/{_KEIHYO}?response_format=json&law_full_text_format=json"
        assert request.method == "GET" and request.content == b""

    @pytest.mark.parametrize(
        "law_id",
        ["../../etc/passwd", "evil.example.com/337AC0000000134", "337AC0000000134?x=1", "999AC0000000999", "", "337ac0000000134"],
    )
    def test_ssrf_guard_rejects_non_allowlisted_ids_without_network(self, fake_egov: _FakeEgov, law_id: str) -> None:
        assert fetch_egov_law_snapshot(law_id) is None
        assert fake_egov.requests == []

    def test_redirect_to_foreign_host_is_not_followed(self, fake_egov: _FakeEgov) -> None:
        fake_egov.override = lambda _req: httpx.Response(302, headers={"Location": "https://evil.example.com/law"})
        assert fetch_egov_law_snapshot(_KEIHYO) is None
        assert [r.url.host for r in fake_egov.requests] == ["laws.e-gov.go.jp"]

    def test_24h_cache_serves_second_call_without_http(self, fake_egov: _FakeEgov, monkeypatch) -> None:
        now = [1000.0]
        monkeypatch.setattr(egov, "_clock", lambda: now[0])
        first = fetch_egov_law_snapshot(_KEIHYO)
        assert fetch_egov_law_snapshot(_KEIHYO) is first
        assert len(fake_egov.requests) == 1
        now[0] += egov.CACHE_TTL_SECONDS - 1
        assert fetch_egov_law_snapshot(_KEIHYO) is first
        assert len(fake_egov.requests) == 1
        now[0] += 2
        assert fetch_egov_law_snapshot(_KEIHYO) is not None
        assert len(fake_egov.requests) == 2

    def test_network_error_falls_back_to_unavailable_and_is_briefly_cached(self, fake_egov: _FakeEgov) -> None:
        fake_egov.error = httpx.ConnectError("e-Gov unreachable")
        findings = [_finding("消費者契約法第8条・第10条")]
        assert enrich_findings_with_egov_laws(findings) == (1, 0, 0, [], [], "unavailable")
        assert findings[0].statutory_reference is None
        assert enrich_findings_with_egov_laws(findings) == (1, 0, 0, [], [], "unavailable")
        assert len(fake_egov.requests) == 1

    def test_kill_switch_disables_network(self, fake_egov: _FakeEgov, monkeypatch) -> None:
        monkeypatch.setenv("WORKBENCH_DISABLE_EGOV_API", "true")
        assert enrich_findings_with_egov_laws([_finding("景品表示法第5条")]) == (1, 0, 0, [], [], "unconfigured")
        assert fetch_egov_law_snapshot(_KEIHYO) is None
        assert fake_egov.requests == []

    def test_pytest_runs_never_call_egov_without_explicit_opt_in(self, monkeypatch) -> None:
        monkeypatch.setattr(egov, "_new_http_client", lambda: pytest.fail("e-Gov へ外部通信してはならない"))
        assert egov._is_egov_api_enabled() is False
        assert enrich_findings_with_egov_laws([_finding("景品表示法第5条")]) == (1, 0, 0, [], [], "unconfigured")


class TestEnrichment:
    def test_attaches_main_provision_article_and_law_level_reference(self, fake_egov: _FakeEgov) -> None:
        findings = [
            _finding("消費者契約法第8条・第10条（全部免責条項の無効）"),
            _finding("景品表示法（不当表示の一般規制）"),
            _finding("社内規程管理基準 §2.1"),
            _finding("消費者契約法第99条"),
        ]
        result = enrich_findings_with_egov_laws(findings)
        assert result == (3, 2, 1, ["消費者契約法 第8条", "景品表示法"], ["消費者契約法 第99条"], "grounded")

        article_ref = findings[0].statutory_reference
        assert isinstance(article_ref, StatutoryReference)
        assert article_ref.law_id == _SHOHISHA and article_ref.source == "egov_api_v2"
        assert (article_ref.verification_status, article_ref.article_verified) == ("article_verified", True)
        assert article_ref.article_label == "第八条（事業者の損害賠償の責任を免除する条項等の無効）"
        assert "全部を免除する条項" in article_ref.excerpt and "経過措置" not in article_ref.excerpt
        assert article_ref.egov_url == f"https://laws.e-gov.go.jp/law/{_SHOHISHA}"
        assert article_ref.enforcement_date == "2026-05-21"

        law_ref = findings[1].statutory_reference
        assert (law_ref.verification_status, law_ref.article_verified) == ("law_only", False)
        assert law_ref.article_label == "" and law_ref.excerpt == ""
        assert law_ref.law_title == "不当景品類及び不当表示防止法"
        assert findings[2].statutory_reference is None
        assert len(fake_egov.requests) == 2

    def test_nonexistent_article_is_not_found_and_never_counted_as_grounded(self, fake_egov: _FakeEgov) -> None:
        findings = [_finding("消費者契約法第99条（存在しない条番号）")]
        result = enrich_findings_with_egov_laws(findings)
        assert result == (1, 0, 1, [], ["消費者契約法 第99条"], "fallback")
        assert result.status != "grounded"
        reference = findings[0].statutory_reference
        assert reference.verification_status == "article_not_found"
        assert reference.article_verified is False
        assert reference.excerpt == ""
        assert reference.article_label == "第99条（現行本則で未確認）"

    def test_verified_secondary_citation_is_preferred_over_unverified_primary(self, fake_egov: _FakeEgov) -> None:
        findings = [_finding("消費者契約法第99条 / 景品表示法第5条")]
        assert enrich_findings_with_egov_laws(findings) == (1, 1, 0, ["景品表示法 第5条"], [], "grounded")
        assert findings[0].statutory_reference.verification_status == "article_verified"

    def test_falls_back_to_secondary_statute_when_primary_is_unavailable(self, fake_egov: _FakeEgov) -> None:
        findings = [_finding("個人情報保護法第27条 / 景品表示法第5条")]
        assert enrich_findings_with_egov_laws(findings) == (1, 1, 0, ["景品表示法 第5条"], [], "grounded")
        assert findings[0].statutory_reference.law_id == _KEIHYO

    @pytest.mark.parametrize("evidence_source", ["custom_regulation", "foundry_llm", "pack_calculator", None])
    def test_only_pack_rule_citations_trigger_egov_lookup(self, fake_egov: _FakeEgov, evidence_source) -> None:
        findings = [
            _finding("持ち込み規程: 個人情報保護法第17条に従い利用目的を特定", evidence_source=evidence_source),
            _finding("景品表示法第5条（AI 推定の引用）", evidence_source=evidence_source),
        ]
        assert enrich_findings_with_egov_laws(findings) == (0, 0, 0, [], [], "none")
        assert all(f.statutory_reference is None for f in findings)
        assert fake_egov.requests == []

    def test_mixed_sources_query_only_pack_rule_statutes(self, fake_egov: _FakeEgov) -> None:
        pack_finding = _finding("消費者契約法第8条第1項")
        byod_finding = _finding("持ち込み規程: 景品表示法第5条", evidence_source="custom_regulation")
        llm_finding = _finding("個人情報保護法第17条", evidence_source="foundry_llm")
        result = enrich_findings_with_egov_laws([pack_finding, byod_finding, llm_finding])
        assert result == (1, 1, 0, ["消費者契約法 第8条"], [], "grounded")
        assert [r.url.path.rsplit("/", 1)[-1] for r in fake_egov.requests] == [_SHOHISHA]
        assert byod_finding.statutory_reference is None and llm_finding.statutory_reference is None

    def test_unique_law_fetches_are_capped_per_review(self, fake_egov: _FakeEgov) -> None:
        findings = [_finding(f"{statute.short_name}第1条") for statute in ALLOWED_LAW_IDS.values()]
        result = enrich_findings_with_egov_laws(findings)
        assert result.cited_count == 12
        assert len(fake_egov.requests) == egov.MAX_LAWS_PER_REVIEW

    def test_draft_text_is_never_sent_to_egov(self, fake_egov: _FakeEgov) -> None:
        secret = "顧客機密ドラフト本文：当社は一切の責任を負いません"
        findings = [
            _finding("消費者契約法第8条", original_excerpt=secret, issue=secret, location=secret),
            _finding(f"景品表示法第5条 {secret}"),
        ]
        enrich_findings_with_egov_laws(findings)
        assert fake_egov.requests
        allowed_urls = {egov._build_law_data_url(law_id) for law_id in ALLOWED_LAW_IDS}
        for request in fake_egov.requests:
            assert str(request.url) in allowed_urls
            assert request.content == b""
            assert "顧客" not in str(request.url) and "%E9%A1%A7" not in str(request.url)
            assert all("顧客" not in value for value in request.headers.values())

    def test_no_citations_returns_none_status_without_network(self, fake_egov: _FakeEgov) -> None:
        assert enrich_findings_with_egov_laws([_finding("社内規程 §1"), _finding("")]) == (0, 0, 0, [], [], "none")
        assert fake_egov.requests == []


@pytest.fixture
def workbench_store(tmp_path, monkeypatch):
    from src.domain_packs import reset_domain_pack_cache
    from src.workbench import clear_workbench_store
    from src.workbench_store import reset_store_backend_cache

    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "workbench_egov.db"))
    monkeypatch.delenv("SEARCH_ENDPOINT", raising=False)
    monkeypatch.delenv("AZURE_SEARCH_ENDPOINT", raising=False)
    reset_store_backend_cache()
    clear_workbench_store()
    reset_domain_pack_cache()
    yield
    clear_workbench_store()
    reset_domain_pack_cache()
    reset_store_backend_cache()


_LEGAL_DRAFT = (
    "# 会員規約 改定案\n当社は、本サービスに関して会員に生じた損害について一切の責任を負いません。\n"
    "施行日: 2027年4月1日／個人情報取扱事業者: サンプル株式会社／準拠法: 日本法"
)


class TestReviewPipelineIntegration:
    @pytest.mark.asyncio
    async def test_review_attaches_statutory_reference_and_egov_evidence(self, workbench_store, fake_egov) -> None:
        from src.workbench import create_review_case, run_review_for_case

        case = await create_review_case(owner_id="owner-egov", domain_id="legal_regulatory", title="規約", document=_LEGAL_DRAFT)
        reviewed = await run_review_for_case(case.case_id, "owner-egov")

        [leg001] = [f for f in reviewed.findings if f.rule_id == "LEG-001"]
        assert leg001.statutory_reference is not None
        assert leg001.statutory_reference.law_id == _SHOHISHA
        assert leg001.statutory_reference.article_label.startswith("第八条")
        assert leg001.statutory_reference.verification_status == "article_verified"
        assert leg001.statutory_reference.article_verified is True

        [egov_source] = [s for s in reviewed.evidence_sources if s.source == "egov_law"]
        assert egov_source.state == "grounded"
        assert egov_source.used_in_verdict is False
        assert "消費者契約法 第8条" in egov_source.excerpt

        public = reviewed.public_dict()
        [public_leg001] = [f for f in public["findings"] if f["rule_id"] == "LEG-001"]
        assert public_leg001["statutory_reference"]["egov_url"] == f"https://laws.e-gov.go.jp/law/{_SHOHISHA}"
        assert public_leg001["statutory_reference"]["source"] == "egov_api_v2"
        assert public_leg001["statutory_reference"]["verification_status"] == "article_verified"
        json.dumps(public, ensure_ascii=False)
        assert all("一切の責任" not in str(r.url) for r in fake_egov.requests)

    @pytest.mark.asyncio
    async def test_review_with_only_unverified_articles_is_fallback_not_grounded(self, workbench_store, fake_egov) -> None:
        from src.workbench import create_review_case, run_review_for_case

        fake_egov.payloads[_SHOHISHA] = _payload(
            _SHOHISHA, "消費者契約法", "平成十二年法律第六十一号", [_article("1", "第一条", "（目的）", "この法律は、消費者の利益の擁護を図る。")]
        )
        case = await create_review_case(owner_id="owner-egov", domain_id="legal_regulatory", title="規約", document=_LEGAL_DRAFT)
        reviewed = await run_review_for_case(case.case_id, "owner-egov")

        [leg001] = [f for f in reviewed.findings if f.rule_id == "LEG-001"]
        reference = leg001.statutory_reference
        assert reference is not None
        assert (reference.verification_status, reference.article_verified, reference.excerpt) == ("article_not_found", False, "")

        [egov_source] = [s for s in reviewed.evidence_sources if s.source == "egov_law"]
        assert egov_source.state == "fallback"
        assert "確認できず" in egov_source.title and "未照合 1/" in egov_source.title
        assert "MainProvision" in egov_source.excerpt and "消費者契約法 第8条" in egov_source.excerpt
        assert egov_source.used_in_verdict is False

    @pytest.mark.asyncio
    async def test_custom_regulation_citations_never_reach_egov(self, workbench_store, fake_egov) -> None:
        from src.workbench import create_review_case, run_review_for_case

        case = await create_review_case(
            owner_id="owner-egov",
            domain_id="legal_regulatory",
            title="規約",
            document=_LEGAL_DRAFT,
            custom_regulations="外部公開文書では「一切の責任を負いません」表現を禁止（景品表示法第5条）",
        )
        reviewed = await run_review_for_case(case.case_id, "owner-egov")

        byod = [f for f in reviewed.findings if f.evidence_source == "custom_regulation"]
        assert byod and any("景品表示法第5条" in f.evidence_citation for f in byod)
        assert all(f.statutory_reference is None for f in byod)
        requested_ids = {r.url.path.rsplit("/", 1)[-1] for r in fake_egov.requests}
        assert _KEIHYO not in requested_ids and _SHOHISHA in requested_ids

    @pytest.mark.asyncio
    async def test_review_records_unconfigured_egov_when_disabled(self, workbench_store) -> None:
        from src.workbench import create_review_case, run_review_for_case

        case = await create_review_case(owner_id="owner-egov", domain_id="legal_regulatory", title="規約", document=_LEGAL_DRAFT)
        reviewed = await run_review_for_case(case.case_id, "owner-egov")
        [egov_source] = [s for s in reviewed.evidence_sources if s.source == "egov_law"]
        assert egov_source.state == "fallback" and "無効化" in egov_source.title
        assert egov_source.used_in_verdict is False
        assert all(f.statutory_reference is None for f in reviewed.findings)

    def test_findings_hash_is_unchanged_for_findings_without_statutory_reference(self) -> None:
        from src.domain_packs import get_domain_pack
        from src.workbench import _compute_findings_sha256, evaluate_document_deterministic

        pack = get_domain_pack("legal_regulatory")
        assert pack is not None
        findings, _ = evaluate_document_deterministic(pack, _LEGAL_DRAFT)
        # Phase 7B 以前の指摘ペイロード（e-Gov 参照・検出層・信頼度・正本引用フィールドを持たない形式）
        pre_7b_fields = {"statutory_reference", "detection_tier", "confidence", "master_citation"}
        legacy_payload = [
            {k: v for k, v in f.model_dump(mode="json").items() if k not in pre_7b_fields} for f in findings
        ]
        legacy_hash = hashlib.sha256(
            json.dumps(legacy_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        assert _compute_findings_sha256(findings, hash_version=3) == legacy_hash

        findings[0].statutory_reference = StatutoryReference(law_id=_SHOHISHA, law_title="消費者契約法", law_num="平成十二年法律第六十一号")
        assert _compute_findings_sha256(findings, hash_version=3) != legacy_hash

    def test_deleted_article_placeholder_is_treated_as_article_not_found(self, fake_egov: _FakeEgov) -> None:
        """e-Gov 本則の「削除」条文（例: 薬機法第22条）は有効条文として誤認せず article_not_found とする。"""
        yakki_id = "335AC0000000145"
        deleted_with_attr = {
            "tag": "Article",
            "attr": {"Num": "22", "Delete": "true"},
            "children": [
                {"tag": "ArticleTitle", "children": ["第二十二条"]},
                {"tag": "Paragraph", "children": [{"tag": "ParagraphSentence", "children": ["削除"]}]},
            ],
        }
        deleted_by_text = {
            "tag": "Article",
            "attr": {"Num": "23"},
            "children": [
                {"tag": "ArticleTitle", "children": ["第二十三条"]},
                {"tag": "Paragraph", "children": [{"tag": "ParagraphSentence", "children": ["削除"]}]},
            ],
        }
        fake_egov.payloads[yakki_id] = _payload(
            yakki_id,
            "医薬品、医療機器等の品質、有効性及び安全性の確保等に関する法律",
            "昭和三十五年法律第百四十五号",
            [deleted_with_attr, deleted_by_text],
        )
        f22 = _finding("薬機法第22条")
        f23 = _finding("薬機法第23条")
        res = enrich_findings_with_egov_laws([f22, f23])
        assert res.verified_count == 0
        assert res.not_found_count == 2
        assert res.status == "fallback"
        assert f22.statutory_reference is not None and f22.statutory_reference.verification_status == "article_not_found"
        assert f23.statutory_reference is not None and f23.statutory_reference.verification_status == "article_not_found"
        assert f22.statutory_reference.article_verified is False and f23.statutory_reference.excerpt == ""
