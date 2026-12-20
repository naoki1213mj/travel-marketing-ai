"""審査ワークベンチの 4IQ（Foundry IQ / Fabric IQ / Work IQ / Web IQ）積み上げと意思決定優先度バケット。

誠実性の原則（UI が「実際に使ったもの」だけを使ったと表示できるようにする）:

- Foundry IQ: `SEARCH_ENDPOINT`（Azure AI Search `regulations-index`）へ実際にクエリを送り、本文と出典（ファイル名・ID）を
  持ち指摘カテゴリ・キーワードと一致する社内規程・過去差し戻しチャンクを引用できた場合だけ `state="grounded"` とする。
  検索は決定的ルールで判定した後の補助根拠（参考引用）のため `used_in_verdict=False` とし、判定へ実際に反映した場合だけ
  True にする。未設定は `unused`、接続失敗・タイムアウトは `fallback`、ヒット 0 件・一致なし・本文や出典が空のチャンクだけの
  場合は `unused`（JSON ルールを Foundry IQ と偽装しない）。
- Fabric IQ: `FABRIC_SQL_ENDPOINT` に実接続して正本を取得できた場合だけ `source="fabric_iq"` / `state="grounded"`。
  停止中・未設定・接続不可は `source="master_data"` / `state="deterministic"`（添付正本 Excel で決定論的突合）と区別する。
  英語の物理列名は `src.fabric_master_columns` で単位付きの列見出しへ対応付け、主テーブル + 明細テーブルで突合する。
  正本の取得元は各指摘の `master_citation.source` へ伝播する。
- Work IQ: Entra サインイン済み（OBO トークンあり）のライブ取得は `source="work_iq"`、デモ検証用の添付会議メモは
  `source="work_iq_demo_note"` と明記し、4IQ ステータスでも件数を分けて数える。会議メモは物件ID・住戸番号・項目の組ごとの
  発言に分け、別物件の合意を原稿の物件へ帰属させない。会議合意が正本台帳へ未反映の指摘は自動置換案を出さず公開保留
  （要確認）にし、同じ正本セル、または同じ（物件ID・住戸番号・業務項目カテゴリ）への正本突合の自動置換案も無効化する
  （原稿の行番号・文字範囲の一致だけでは無効化しない）。
- Web IQ / e-Gov: 外部へ送信したクエリ（法令 ID・一般規制カテゴリ名のみ）を `sent_queries` として開示し、原稿本文を
  送信していないことを実行時にも検査する。送信 0 件なら `unused`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import struct
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from typing import Any, Literal

from azure.core.exceptions import ClientAuthenticationError

from src.workbench import EvidenceSourceRecord, MasterCellCitation, ReviewFinding, _MatchLine, sanitize_xml_text
from src.workbench_master_reconcile import (
    _AMOUNT_PATTERN,
    _AMOUNT_RE,
    _ID_DECLARATION_RE,
    MAX_MASTER_ROWS,
    DocumentTable,
    DocumentTableRow,
    MasterRow,
    ParsedMasterTable,
    _amount_from_match,
    _assemble_master_workbook,
    _build_master_table,
    _cell_text,
    _classify_header,
    _format_yen,
    _has_key_columns,
    _header_label,
    _key_matcher,
    _master_yen,
    _norm_table_key,
    _parse_document_tables,
    _price_column_label,
    _price_columns,
    _price_family,
    _PriceColumn,
    _record_key,
    _SheetEntry,
    _status_category,
    master_cell_kind,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 4IQ の積み上げモード
# ---------------------------------------------------------------------------

IqLayerMode = Literal["foundry_only", "foundry_fabric", "foundry_fabric_work", "full_4iq"]
IqLayer = Literal["foundry_iq", "fabric_iq", "work_iq", "web_iq"]
DEFAULT_IQ_LAYER_MODE: IqLayerMode = "full_4iq"
IQ_LAYER_ORDER: tuple[IqLayer, ...] = ("foundry_iq", "fabric_iq", "work_iq", "web_iq")
_LAYERS_BY_MODE: dict[str, tuple[IqLayer, ...]] = {
    "foundry_only": ("foundry_iq",),
    "foundry_fabric": ("foundry_iq", "fabric_iq"),
    "foundry_fabric_work": ("foundry_iq", "fabric_iq", "work_iq"),
    "full_4iq": IQ_LAYER_ORDER,
}
_IQ_LAYER_LABELS: dict[str, str] = {
    "foundry_iq": "Foundry IQ（社内規程・過去差し戻し）",
    "fabric_iq": "Fabric IQ（マスターデータ）",
    "work_iq": "Work IQ（会議・メールの合意）",
    "web_iq": "Web IQ / e-Gov（最新法令）",
}


def normalize_iq_layer_mode(value: object) -> IqLayerMode:
    """4IQ モードの入力値を正規化する（未知の値・未指定は既定の `full_4iq`）。"""
    text = str(value or "").strip().lower()
    return text if text in _LAYERS_BY_MODE else DEFAULT_IQ_LAYER_MODE  # type: ignore[return-value]


def enabled_iq_layers(mode: object = DEFAULT_IQ_LAYER_MODE) -> tuple[IqLayer, ...]:
    """モードで有効な IQ レイヤー（Foundry → Fabric → Work → Web の順に積み上げる）。"""
    return _LAYERS_BY_MODE[normalize_iq_layer_mode(mode)]


def is_iq_layer_enabled(mode: object, layer: IqLayer) -> bool:
    return layer in enabled_iq_layers(mode)


@dataclass(frozen=True, slots=True)
class IqLayerStatus:
    """IQ レイヤー 1 つの実行状態（UI の 4IQ ステータス表示用）。

    `details` は入力経路別の内訳（Work IQ はライブ Work IQ とデモ用の添付会議メモの矛盾件数を分けて数える）。
    """

    layer: IqLayer
    label: str
    enabled: bool
    state: str
    source: str
    used_in_verdict: bool
    note: str = ""
    sent_queries: tuple[str, ...] = ()
    details: tuple[tuple[str, int], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "layer": self.layer,
            "label": self.label,
            "enabled": self.enabled,
            "state": self.state,
            "source": self.source,
            "used_in_verdict": self.used_in_verdict,
            "note": self.note,
            "sent_queries": list(self.sent_queries),
            "details": dict(self.details),
        }


def _work_layer_status(layer: IqLayer, label: str, work: WorkIqConflictResult) -> IqLayerStatus:
    """Work IQ レイヤーの状態（ライブ Work IQ と添付会議メモを分離して集計する）。

    添付会議メモ（`work_iq_demo_note`）だけの評価はライブ Work IQ として grounded・判定に使用とは表示しない。
    `used_in_verdict` はライブ Work IQ 由来の矛盾が判定（公開保留）に使われた場合だけ True。ライブ Work IQ を正常に照会して
    該当する会議メモ・メールが 0 件だった場合は `state="no_match"`（未実行・取得失敗と区別する）。
    """
    live = sum(1 for conflict in work.conflicts if conflict.source == "work_iq")
    demo = sum(1 for conflict in work.conflicts if conflict.source == "work_iq_demo_note")
    details = (("live_conflicts", live), ("demo_note_conflicts", demo))
    note = work.note
    if work.source == "work_iq":
        if demo:
            note = f"{note} / 内訳: ライブ Work IQ {live} 件・添付会議メモ（ライブではない）{demo} 件"
        return IqLayerStatus(layer, label, True, "grounded", "work_iq", live > 0, note[:480], tuple(work.sent_queries), details)
    if work.source == "work_iq_demo_note":
        note = f"{note} / 添付会議メモ（ライブ Work IQ ではない）の矛盾 {demo} 件"
        return IqLayerStatus(
            layer, label, True, "demo_note", "work_iq_demo_note", False, note[:480], tuple(work.sent_queries), details
        )
    if work.live_outcome == "completed_empty":
        # 正常に照会して該当なし（0 件）は「未実行」とも「取得失敗」とも表示しない
        note = "Microsoft 365（会議メモ・メール・Teams）を照会しましたが、対象案件に該当する合意メモは見つかりませんでした"
        return IqLayerStatus(layer, label, True, "no_match", "work_iq", False, note, tuple(work.sent_queries), details)
    return IqLayerStatus(layer, label, True, work.state, work.source, False, note[:480], tuple(work.sent_queries), details)


def summarize_iq_layers(
    mode: object = DEFAULT_IQ_LAYER_MODE,
    *,
    foundry: FoundryIqSearchResult | None = None,
    fabric: FabricMasterResult | None = None,
    work: WorkIqConflictResult | None = None,
    web: ExternalQueryDisclosure | None = None,
) -> list[IqLayerStatus]:
    """4IQ の各レイヤーの実際の状態を積み上げ順に返す（モードで無効なレイヤーは `disabled`、未実行は `unused`）。

    Work IQ はライブ Work IQ と添付会議メモを分けて数え（`details`）、Web IQ / e-Gov は外部へ実際に送信したクエリが
    0 件なら `unused`（開示するものがないのに disclosed と表示しない）。
    """
    enabled = enabled_iq_layers(mode)
    statuses: list[IqLayerStatus] = []
    for layer in IQ_LAYER_ORDER:
        label = _IQ_LAYER_LABELS[layer]
        if layer not in enabled:
            statuses.append(IqLayerStatus(layer, label, False, "disabled", "none", False, "このモードでは使用しません"))
            continue
        if layer == "foundry_iq" and foundry is not None:
            statuses.append(
                IqLayerStatus(layer, label, True, foundry.state, "foundry_iq", foundry.used_in_verdict, foundry.note,
                              tuple(foundry.sent_queries))
            )
        elif layer == "fabric_iq" and fabric is not None:
            statuses.append(
                IqLayerStatus(layer, label, True, fabric.state, fabric.source, fabric.used_in_verdict, fabric.note,
                              tuple(fabric.sent_queries))
            )
        elif layer == "work_iq" and work is not None:
            statuses.append(_work_layer_status(layer, label, work))
        elif layer == "web_iq" and web is not None:
            if web.sent_queries:
                statuses.append(
                    IqLayerStatus(layer, label, True, "disclosed", "web_iq", False, web.note, tuple(web.sent_queries))
                )
            else:
                statuses.append(
                    IqLayerStatus(layer, label, True, "unused", "none", False, "外部（e-Gov・Web IQ）への照会は 0 件です（未実行）")
                )
        else:
            statuses.append(IqLayerStatus(layer, label, True, "unused", "none", False, "未実行"))
    return statuses


# ---------------------------------------------------------------------------
# 意思決定優先度バケット（公開阻止 / 要確認 / 参考）
# ---------------------------------------------------------------------------

DecisionBucket = Literal["block_publish", "needs_review", "reference"]
DECISION_BUCKET_ORDER: tuple[DecisionBucket, ...] = ("block_publish", "needs_review", "reference")
DECISION_BUCKET_LABELS: dict[str, str] = {"block_publish": "公開不可", "needs_review": "要確認", "reference": "参考"}
# 正本台帳との決定的な不一致（重大度 high なら公開阻止）
BLOCKING_MASTER_RULES = frozenset(
    {
        "MASTER-PRICE-MISMATCH",
        "MASTER-SOLD-OUT-BAIT",
        "MASTER-WALK-MISMATCH",
        "MASTER-AREA-MISMATCH",
        "MASTER-ATTR-MISMATCH",
        "MASTER-DATE-STALE",
    }
)
_LAYER1_TIERS = frozenset({"deterministic", "master_data"})
# 正本セル出典のある指摘の並び順（おとり広告 → 価格 → 徒歩・面積 → 属性・鮮度）
_MASTER_RULE_RANK = {
    "MASTER-SOLD-OUT-BAIT": 0,
    "MASTER-PRICE-MISMATCH": 1,
    "MASTER-WALK-MISMATCH": 2,
    "MASTER-AREA-MISMATCH": 2,
    "MASTER-ATTR-MISMATCH": 3,
    "MASTER-DATE-STALE": 3,
}


def _field(item: object, name: str, default: object = None) -> object:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _text_field(item: object, name: str) -> str:
    value = _field(item, name)
    return value if isinstance(value, str) else ""


def classify_decision_bucket(finding: Mapping[str, Any] | Any) -> DecisionBucket:
    """指摘を意思決定の優先度バケットへ分類する（`ReviewFinding` / dict のどちらも受け付ける）。

    - block_publish（公開阻止）: 正本台帳との決定的な不一致（価格・おとり広告・徒歩・面積・属性・鮮度）と、
      Layer 1（決定的ルール・正本突合）で確定した重大度 high の法令・規約違反
    - needs_review（要確認）: Work IQ の会議合意と正本の矛盾（公開保留）・AI 確認候補（LLM-*）・BYOD-MANUAL-CHECK・
      重大度 medium の指摘
    - reference（参考）: 重大度 low・情報補足、レビュアーが却下済み（確認済み）の指摘
    """
    rule_id = _text_field(finding, "rule_id")
    severity = _text_field(finding, "severity")
    tier = _text_field(finding, "detection_tier")
    if _text_field(finding, "decision") == "rejected":
        return "reference"
    if rule_id.startswith("WORKIQ-") or rule_id.startswith("LLM-") or tier == "llm_candidate":
        return "needs_review"
    if rule_id == "BYOD-MANUAL-CHECK":
        return "needs_review"
    if severity == "high" and (rule_id in BLOCKING_MASTER_RULES or tier in _LAYER1_TIERS):
        return "block_publish"
    if severity == "low":
        return "reference"
    return "needs_review"


def _source_rank(finding: object) -> int:
    """同じバケット内の並び順（正本セル出典 → 法令・規約 → Work IQ → AI 候補 → その他）。"""
    rule_id = _text_field(finding, "rule_id")
    tier = _text_field(finding, "detection_tier")
    if rule_id.startswith("MASTER-") or tier == "master_data":
        return _MASTER_RULE_RANK.get(rule_id, 3) if _field(finding, "master_citation") else 4
    if rule_id.startswith("WORKIQ-"):
        return 6
    if rule_id.startswith("LLM-") or tier == "llm_candidate":
        return 7
    if tier == "deterministic":
        return 5
    return 8


def _position(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 1_000_000_000


def sort_findings_by_decision_priority(findings: Iterable[Any]) -> list[Any]:
    """指摘を「公開阻止 → 要確認 → 参考」、同じバケット内は「正本セル出典（おとり広告 → 価格 → 徒歩/面積 → 属性）→
    法令・規約 → Work IQ → AI 候補 → 行番号の昇順」で安定ソートした新しいリストを返す（元のリストは変更しない）。"""
    indexed = list(enumerate(findings))
    indexed.sort(
        key=lambda pair: (
            DECISION_BUCKET_ORDER.index(classify_decision_bucket(pair[1])),
            _source_rank(pair[1]),
            _position(_field(pair[1], "line_number")),
            _position(_field(pair[1], "match_start")),
            pair[0],
        )
    )
    return [item for _, item in indexed]


def decision_bucket_counts(findings: Iterable[Any]) -> dict[str, int]:
    counts = dict.fromkeys(DECISION_BUCKET_ORDER, 0)
    for finding in findings:
        counts[classify_decision_bucket(finding)] += 1
    return counts


def with_decision_bucket(finding: Mapping[str, Any] | ReviewFinding) -> dict[str, Any]:
    """指摘を dict（`decision_bucket` / `decision_bucket_label` 付き）へ変換する（API 応答・UI 表示用）。"""
    payload = dict(finding) if isinstance(finding, Mapping) else finding.model_dump()
    bucket = classify_decision_bucket(finding)
    payload["decision_bucket"] = bucket
    payload["decision_bucket_label"] = DECISION_BUCKET_LABELS[bucket]
    return payload


# ---------------------------------------------------------------------------
# Foundry IQ: Azure AI Search（regulations-index）の実検索・実引用
# ---------------------------------------------------------------------------

FOUNDRY_IQ_INDEX_NAME = "regulations-index"
FOUNDRY_IQ_TIMEOUT_SECONDS = 8.0
FOUNDRY_IQ_MAX_QUERY_CHARS = 200
FOUNDRY_IQ_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_SEARCH_API_VERSION = "2024-07-01"
_SEARCH_TOKEN_SCOPE = "https://search.azure.com/.default"
_INDEX_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,126}$")
_EXCERPT_CHARS = 300
_RULE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "MASTER-SOLD-OUT-BAIT": ("おとり広告", "成約済"),
    "MASTER-PRICE-MISMATCH": ("価格表示", "販売価格"),
    "MASTER-WALK-MISMATCH": ("徒歩所要時間", "道路距離"),
    "MASTER-AREA-MISMATCH": ("専有面積",),
    "MASTER-ATTR-MISMATCH": ("取引態様", "免許番号"),
    "MASTER-DATE-STALE": ("次回更新予定日", "おとり広告"),
}
_QUERY_SOURCES = frozenset({"pack_rule", "master_data"})

FoundryIqState = Literal["grounded", "fallback", "unused"]
SearchTransport = Callable[[str, bytes, dict[str, str], float], dict[str, Any]]
TokenProvider = Callable[[], str | None]


@dataclass(frozen=True, slots=True)
class FoundryIqCitation:
    """Foundry IQ（Azure AI Search）でヒットし、指摘カテゴリ・キーワードと一致した社内規程・過去差し戻しのチャンク。"""

    title: str
    category: str
    source_file: str
    excerpt: str
    score: float | None
    matched_terms: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "category": self.category,
            "source_file": self.source_file,
            "excerpt": self.excerpt,
            "score": self.score,
            "matched_terms": list(self.matched_terms),
        }


@dataclass(slots=True)
class FoundryIqSearchResult:
    """Foundry IQ の検索結果（`state` は grounded / fallback / unused。grounded だけが判定に使われた根拠）。"""

    state: FoundryIqState
    used_in_verdict: bool
    query: str
    citations: list[FoundryIqCitation] = field(default_factory=list)
    hit_count: int = 0
    auth_mode: Literal["managed_identity", "api_key", "none"] = "none"
    note: str = ""
    sent_queries: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    blocked_count: int = 0

    def to_evidence_record(self) -> EvidenceSourceRecord:
        """根拠ソースの記録（grounded 以外は fallback として used_in_verdict=False で記録する）。

        grounded でも判定後の補助根拠（参考引用）の場合は `used_in_verdict=False` とし、タイトルで参考引用と明示する。
        """
        if self.state == "grounded":
            cited = " / ".join(f"{c.title}（{c.source_file or c.category}）" for c in self.citations[:3])
            kind = "の引用（判定に反映）" if self.used_in_verdict else "の参考引用（判定後の補助根拠・判定には未使用）"
            return EvidenceSourceRecord(
                source="foundry_iq",
                state="grounded",
                title=f"Foundry IQ 社内規程・過去差し戻し{kind} {len(self.citations)} 件（{self.elapsed_ms}ms）",
                excerpt=f"引用: {cited}"[:480],
                used_in_verdict=self.used_in_verdict,
            )
        return EvidenceSourceRecord(
            source="foundry_iq",
            state="fallback",
            title=f"Foundry IQ 未使用（{self.note[:80]}）",
            excerpt="Foundry IQ の根拠は判定に使っていません（Pack の決定的ルールのみで判定）。",
            used_in_verdict=False,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "used_in_verdict": self.used_in_verdict,
            "query": self.query,
            "citations": [citation.to_dict() for citation in self.citations],
            "hit_count": self.hit_count,
            "auth_mode": self.auth_mode,
            "note": self.note,
            "sent_queries": list(self.sent_queries),
            "elapsed_ms": self.elapsed_ms,
            "blocked_count": self.blocked_count,
        }


def _norm_term(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).casefold()


def _has_substantive_text(text: str) -> bool:
    """記号・空白を除いて 2 文字以上の実質的な文字があるか（空・記号だけのチャンクを引用しない）。"""
    return len(re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text or ""))) >= 2


def _dedupe_terms(values: Iterable[str], *, limit: int) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = sanitize_xml_text(str(value or "")).strip()
        key = _norm_term(text)
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        terms.append(text[:40])
        if len(terms) >= limit:
            break
    return terms


def foundry_iq_terms_for_findings(findings: Iterable[Any]) -> tuple[list[str], list[str]]:
    """指摘から Foundry IQ の検索語（カテゴリ名・ルール由来のキーワード）を作る（原稿本文・持ち込み規程は使わない）。

    カテゴリ名は Pack ルール・正本突合の指摘（`evidence_source` が pack_rule / master_data）のものだけを使う。
    """
    categories: list[str] = []
    keywords: list[str] = []
    for finding in findings:
        if _text_field(finding, "evidence_source") not in _QUERY_SOURCES:
            continue
        category = re.sub(r"[（(].*$", "", _text_field(finding, "category")).strip()
        if category:
            categories.append(category)
        keywords.extend(_RULE_KEYWORDS.get(_text_field(finding, "rule_id"), ()))
    return _dedupe_terms(categories, limit=5), _dedupe_terms(keywords, limit=8)


def build_foundry_iq_query(categories: Sequence[str] = (), keywords: Sequence[str] = ()) -> str:
    """カテゴリ名・キーワードだけから検索クエリを組み立てる（200 文字以内）。"""
    terms = _dedupe_terms([*categories, *keywords], limit=12)
    return " ".join(terms)[:FOUNDRY_IQ_MAX_QUERY_CHARS]


def _default_search_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL は設定値の https エンドポイントに限定
        raw = response.read(FOUNDRY_IQ_MAX_RESPONSE_BYTES + 1)
    if len(raw) > FOUNDRY_IQ_MAX_RESPONSE_BYTES:
        raise ValueError("Azure AI Search の応答が上限サイズを超えました")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Azure AI Search の応答形式が不正です")
    return payload


def _default_search_token() -> str | None:
    """Managed Identity（DefaultAzureCredential）で Azure AI Search のトークンを取得する（取得できなければ None）。"""
    try:
        from src.agent_client import get_shared_credential

        return get_shared_credential().get_token(_SEARCH_TOKEN_SCOPE).token
    except (ClientAuthenticationError, OSError, ValueError, ImportError) as exc:
        logger.info("Foundry IQ: Managed Identity トークンを取得できません（%s）", exc.__class__.__name__)
        return None
    except Exception as exc:  # noqa: BLE001 - 認証ライブラリの未知の例外でも api-key 経路へ進む
        logger.warning("Foundry IQ: Managed Identity トークン取得で予期しない例外（%s）", exc.__class__.__name__)
        return None


def _resolve_search_settings(endpoint: str | None, api_key: str | None) -> tuple[str, str]:
    if endpoint is not None and api_key is not None:
        return endpoint.strip(), api_key.strip()
    from src.config import get_settings

    settings = get_settings()
    resolved_endpoint = endpoint if endpoint is not None else str(settings.get("search_endpoint", "") or "")
    resolved_key = api_key if api_key is not None else str(settings.get("search_api_key", "") or "")
    return resolved_endpoint.strip(), resolved_key.strip()


async def _post_search(
    url: str,
    body: bytes,
    api_key: str,
    *,
    transport: SearchTransport,
    token_provider: TokenProvider,
    timeout_seconds: float,
) -> tuple[dict[str, Any], Literal["managed_identity", "api_key"]]:
    """Managed Identity を優先し、トークン取得失敗・401/403 の場合だけ api-key で 1 回再試行する。"""
    token = await asyncio.to_thread(token_provider)
    api_key_headers = {"Content-Type": "application/json", "api-key": api_key}
    if not token:
        if not api_key:
            raise PermissionError("Managed Identity トークンも SEARCH_API_KEY もありません")
        return await asyncio.to_thread(transport, url, body, api_key_headers, timeout_seconds), "api_key"
    try:
        data = await asyncio.to_thread(
            transport, url, body, {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, timeout_seconds
        )
        return data, "managed_identity"
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403) or not api_key:
            raise
        exc.close()
        logger.info("Foundry IQ: Managed Identity が HTTP %d のため api-key で再試行します", exc.code)
        return await asyncio.to_thread(transport, url, body, api_key_headers, timeout_seconds), "api_key"


async def search_foundry_iq_regulations(
    query: str,
    *,
    categories: Sequence[str] = (),
    keywords: Sequence[str] = (),
    endpoint: str | None = None,
    api_key: str | None = None,
    index_name: str = FOUNDRY_IQ_INDEX_NAME,
    top: int = 5,
    transport: SearchTransport | None = None,
    token_provider: TokenProvider | None = None,
    timeout_seconds: float = FOUNDRY_IQ_TIMEOUT_SECONDS,
) -> FoundryIqSearchResult:
    """Foundry IQ（Azure AI Search の社内規程・過去差し戻しインデックス）を実際に検索し、引用できたチャンクを返す。

    `endpoint` / `api_key` を省略すると設定（`SEARCH_ENDPOINT` / `SEARCH_API_KEY`）を使う。Managed Identity を優先し、
    使えない場合だけ api-key を使う（合計 8 秒でタイムアウト）。本文（実質的な文字）と出典（`source_file` 等または `id`）の
    両方を持つチャンクのうち、タイトル・カテゴリ・本文が `categories` / `keywords` のいずれかを含むものだけを引用し
    （タイトルだけ一致して本文・出典が空のチャンクは引用しない）、1 件以上引用できた場合だけ grounded とする。
    検索は決定的ルールで判定した後の補助根拠のため、grounded でも `used_in_verdict=False`（参考引用）で返す。
    外部応答は軽量ガード（指示上書きパターン）を通し、該当したチャンクは引用しない。
    """
    started = time.perf_counter()
    safe_query = re.sub(r"\s+", " ", sanitize_xml_text(query or "")).strip()[:FOUNDRY_IQ_MAX_QUERY_CHARS]

    def _elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    def _result(state: FoundryIqState, note: str, **kwargs: Any) -> FoundryIqSearchResult:
        return FoundryIqSearchResult(state=state, used_in_verdict=False, query=safe_query, note=note, elapsed_ms=_elapsed(), **kwargs)

    if not safe_query:
        return _result("unused", "検索語がないため Foundry IQ を照会していません")
    resolved_endpoint, resolved_key = _resolve_search_settings(endpoint, api_key)
    if not resolved_endpoint:
        return _result("unused", "SEARCH_ENDPOINT 未設定のため Foundry IQ を照会していません（Pack の決定的ルールのみで判定）")
    if not resolved_endpoint.lower().startswith("https://"):
        return _result("fallback", "SEARCH_ENDPOINT が https ではないため照会を中止しました")
    if not _INDEX_NAME_RE.fullmatch(index_name or ""):
        return _result("fallback", "インデックス名が不正なため照会を中止しました")
    url = f"{resolved_endpoint.rstrip('/')}/indexes/{index_name}/docs/search?api-version={_SEARCH_API_VERSION}"
    body = json.dumps({"search": safe_query, "top": max(1, min(int(top), 20)), "queryType": "simple"}, ensure_ascii=False).encode(
        "utf-8"
    )
    sent = [f"Azure AI Search（{index_name}）: {safe_query}"]
    try:
        data, auth_mode = await asyncio.wait_for(
            _post_search(
                url,
                body,
                resolved_key,
                transport=transport or _default_search_transport,
                token_provider=token_provider or _default_search_token,
                timeout_seconds=timeout_seconds,
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        return _result("fallback", f"Foundry IQ がタイムアウトしました（{timeout_seconds:g} 秒）", sent_queries=sent)
    except urllib.error.HTTPError as exc:
        exc.close()
        return _result("fallback", f"Foundry IQ への接続に失敗しました（HTTP {exc.code}）", sent_queries=sent)
    except PermissionError:
        return _result("fallback", "Managed Identity トークンも SEARCH_API_KEY もないため Foundry IQ を照会していません")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return _result("fallback", f"Foundry IQ への接続に失敗しました（{exc.__class__.__name__}）", sent_queries=sent)
    except Exception as exc:  # noqa: BLE001 - 未知の失敗でも審査は継続し、Foundry IQ 未使用を正直に記録する
        logger.warning("Foundry IQ 検索で予期しない例外: %s", exc.__class__.__name__)
        return _result("fallback", f"Foundry IQ の照会に失敗しました（{exc.__class__.__name__}）", sent_queries=sent)

    from src.middleware import check_tool_response

    hits = data.get("value") if isinstance(data, dict) else None
    documents = [item for item in hits if isinstance(item, dict)] if isinstance(hits, list) else []
    terms = _dedupe_terms([*categories, *keywords], limit=20)
    citations: list[FoundryIqCitation] = []
    blocked = 0
    incomplete = 0
    for document in documents:
        title = sanitize_xml_text(str(document.get("title") or "")).strip()[:120]
        category = sanitize_xml_text(str(document.get("category") or "")).strip()[:80]
        source_file = sanitize_xml_text(
            str(
                document.get("source_file")
                or document.get("source")
                or document.get("url")
                or document.get("source_url")
                or document.get("id")
                or document.get("chunk_id")
                or ""
            )
        ).strip()[:160]
        content = sanitize_xml_text(
            str(document.get("content") or document.get("chunk") or document.get("excerpt") or "")
        ).strip()
        # 本文（実質的な文字）と出典（ファイル名・ID）の両方がないチャンクは、タイトルが一致しても引用しない
        if not (_has_substantive_text(content) and source_file):
            incomplete += 1
            continue
        guard = await check_tool_response(f"{title}\n{category}\n{content}")
        if not guard.is_safe:
            blocked += 1
            continue
        haystack = _norm_term(f"{title} {category} {content}")
        matched = tuple(term for term in terms if _norm_term(term) in haystack)
        if not matched:
            continue
        score = document.get("@search.score")
        citations.append(
            FoundryIqCitation(
                title=title,
                category=category,
                source_file=source_file,
                excerpt=re.sub(r"\s+", " ", content)[:_EXCERPT_CHARS],
                score=float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                matched_terms=matched,
            )
        )
    common = {"hit_count": len(documents), "auth_mode": auth_mode, "sent_queries": sent, "blocked_count": blocked}
    if not documents:
        return _result("unused", "Foundry IQ のヒットが 0 件のため根拠として使っていません", **common)
    if not citations:
        note = "ヒットしたチャンクが指摘カテゴリ・キーワードと一致しないため根拠として使っていません"
        if incomplete:
            note += f"（本文または出典が空のチャンク {incomplete} 件を除外）"
        if blocked:
            note += f"（安全ガードで {blocked} 件を除外）"
        return _result("unused", note, **common)
    return FoundryIqSearchResult(
        state="grounded",
        used_in_verdict=False,
        query=safe_query,
        citations=citations,
        note=f"社内規程・過去差し戻し {len(citations)} 件を参考引用（判定後の補助根拠・判定には未使用）",
        elapsed_ms=_elapsed(),
        **common,
    )


# ---------------------------------------------------------------------------
# Fabric IQ: 正本台帳の誠実な帰属（Fabric 実接続 / 添付正本 Excel の決定論的突合）
# ---------------------------------------------------------------------------

FABRIC_MASTER_TIMEOUT_SECONDS = 15.0
_FABRIC_TABLE_RE = re.compile(r"^(?:(?P<schema>[A-Za-z_][A-Za-z0-9_]{0,63})\.)?(?P<table>[A-Za-z_][A-Za-z0-9_]{0,127})$")
_SQL_TOKEN_SCOPE = "https://database.windows.net/.default"
FabricMasterSource = Literal["fabric_iq", "master_data", "none"]
FabricMasterState = Literal["grounded", "deterministic", "fallback", "unused"]
FabricFetcher = Callable[[str, str, str], list[dict[str, Any]]]
_FABRIC_FALLBACK_NOTE = "Fabric F2 停止中／未接続のため添付マスター Excel とセル単位で照合"


@dataclass(slots=True)
class FabricMasterResult:
    """正本台帳の取得元（`fabric_iq` は Fabric へ実接続して取得、`master_data` は添付正本 Excel の決定論的突合）。"""

    source: FabricMasterSource
    state: FabricMasterState
    table: ParsedMasterTable | None
    used_in_verdict: bool
    note: str
    row_count: int = 0
    sent_queries: list[str] = field(default_factory=list)
    elapsed_ms: int = 0

    def to_evidence_record(self) -> EvidenceSourceRecord:
        if self.source == "fabric_iq" and self.state == "grounded":
            return EvidenceSourceRecord(
                source="fabric_iq",
                state="grounded",
                title=f"Fabric IQ マスターデータ（{self.row_count} 行・{self.elapsed_ms}ms）",
                excerpt=self.note[:480],
                used_in_verdict=self.used_in_verdict,
            )
        if self.source == "master_data":
            return EvidenceSourceRecord(
                source="master_data",
                state="deterministic",
                title=f"マスター照合: 添付マスター Excel（{self.row_count} 行）",
                excerpt=self.note[:480],
                used_in_verdict=self.used_in_verdict,
            )
        return EvidenceSourceRecord(
            source="fabric_iq", state="fallback", title="Fabric IQ 未使用", excerpt=self.note[:480], used_in_verdict=False
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "state": self.state,
            "used_in_verdict": self.used_in_verdict,
            "note": self.note,
            "row_count": self.row_count,
            "sheet_name": self.table.sheet_name if self.table is not None else "",
            "sent_queries": list(self.sent_queries),
            "elapsed_ms": self.elapsed_ms,
        }


def _default_fabric_fetcher(endpoint: str, database: str, query: str) -> list[dict[str, Any]]:
    """Fabric Lakehouse SQL endpoint へ Managed Identity トークンで接続してクエリを実行する（pyodbc）。"""
    try:
        import pyodbc  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OSError("pyodbc が利用できません") from exc
    from src.agent_client import get_shared_credential

    token = get_shared_credential().get_token(_SQL_TOKEN_SCOPE)
    token_bytes = token.token.encode("utf-16-le")
    token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)
    # SQL_COPT_SS_ACCESS_TOKEN = 1256
    conn = pyodbc.connect(
        f"Driver={{ODBC Driver 18 for SQL Server}};Server={endpoint};Database={database};Encrypt=yes;TrustServerCertificate=no",
        attrs_before={1256: token_struct},
        timeout=10,
    )
    try:
        conn.timeout = 25
        cursor = conn.cursor()
        cursor.execute(query)
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
        cursor.close()
        return rows
    finally:
        conn.close()


def _fabric_header(table_name: str, column: object) -> str | None:
    """Fabric の物理列名を正本突合の列見出しへ対応付ける（読み込まない列は None）。

    対応表（`src.fabric_master_columns`）にある列は単位付きの日本語の列見出し（`price_man` → `販売価格(万円)`）へ、
    日本語の列名はそのまま使う。対応表にない英語の物理列名は、列の種類を誤判定しうる名前（`company_id` 等）なら読み込まない。
    """
    from src.fabric_master_columns import fabric_column_mapping

    name = sanitize_xml_text(str(column)).strip()[:120]
    if not name:
        return None
    mapped, header = fabric_column_mapping(table_name, name)
    if mapped:
        return header
    if not name.isascii():
        return name
    return name if _classify_header(name) is None else None


def _fabric_table(rows: list[dict[str, Any]], table_name: str) -> ParsedMasterTable | None:
    """Fabric の 1 テーブルの行（列名 → 値）を正本表へ変換する（セル座標は `Row N / 物理列名`）。"""
    columns = [column for column in rows[0] if _fabric_header(table_name, column) is not None]
    if not columns:
        return None
    headers = [str(_fabric_header(table_name, column)) for column in columns]
    raw_rows: list[tuple[int, list[str]]] = [(1, headers)]
    for row_no, row in enumerate(rows, 2):
        raw_rows.append((row_no, [_cell_text(row.get(column)) for column in columns]))
    physical = [sanitize_xml_text(str(column)).strip()[:64] for column in columns]
    table = _build_master_table(
        f"Fabric:{table_name}", f"Fabric:{table_name}", raw_rows, lambda row_no, col: f"Row {row_no} / {physical[col - 1]}"
    )
    return dataclass_replace(table, source="fabric_iq") if table is not None else None


def _master_from_fabric_rows(
    rows: list[dict[str, Any]],
    table_name: str,
    *,
    detail_rows: Mapping[str, list[dict[str, Any]]] | None = None,
) -> ParsedMasterTable | None:
    """Fabric の正本テーブル（主テーブル + 住戸明細などの明細テーブル）を、添付正本 Excel と同じ構造の正本表にする。

    主テーブル（`re_property` 等）は指定どおり主テーブルにし、明細テーブル（`re_unit` 等）は `detail_tables` に置いて
    原稿の住戸表の行突合に使う（Excel の「物件マスタ」+「住戸価格」シートと同じ突合結果になる）。
    """
    primary = _fabric_table(rows, table_name) if rows else None
    if primary is None:
        return None
    entries = [_SheetEntry(0, primary.sheet_name, primary.sheet_name, primary, False)]
    for order, (detail_name, detail) in enumerate((detail_rows or {}).items(), 1):
        table = _fabric_table(detail, detail_name) if detail else None
        entries.append(
            _SheetEntry(order, f"Fabric:{detail_name}", f"Fabric:{detail_name}", table, False, "" if table else "0 行または列なし")
        )
    return _assemble_master_workbook(entries, primary.sheet_name)


async def fetch_fabric_master_table(
    *,
    table_name: str = "property_master",
    detail_table_names: Sequence[str] = (),
    endpoint: str | None = None,
    database: str | None = None,
    fallback_table: ParsedMasterTable | None = None,
    fetcher: FabricFetcher | None = None,
    timeout_seconds: float = FABRIC_MASTER_TIMEOUT_SECONDS,
) -> FabricMasterResult:
    """Fabric IQ から正本台帳を取得する（実接続できた場合だけ `fabric_iq` / grounded）。

    `table_name`（主テーブル: `re_property` 等）に加えて `detail_table_names`（明細テーブル: `re_unit` 等）を取得し、
    英語の物理列名を単位付きの列見出しへ対応付けて（`src.fabric_master_columns`）添付正本 Excel と同じ構造で突合する。
    `FABRIC_SQL_ENDPOINT` 未設定・接続不可・0 行・識別キー列なしの場合は、添付正本 Excel（`fallback_table`）があれば
    `master_data` / deterministic（Fabric F2 停止中／未接続のため添付正本 Excel で決定論的突合）として正直に区別する。
    テーブル名は英数字・`_`（任意の `schema.` 付き）だけを許可し、クエリは固定形式（`SELECT TOP (N) *`）で組み立てる。
    """
    started = time.perf_counter()

    def _elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    def _fallback(reason: str, sent: list[str] | None = None) -> FabricMasterResult:
        if fallback_table is not None:
            return FabricMasterResult(
                source="master_data",
                state="deterministic",
                table=fallback_table,
                used_in_verdict=True,
                note=f"{_FABRIC_FALLBACK_NOTE}（{reason}）",
                row_count=len(fallback_table.rows),
                sent_queries=sent or [],
                elapsed_ms=_elapsed(),
            )
        return FabricMasterResult(
            source="none",
            state="fallback" if sent else "unused",
            table=None,
            used_in_verdict=False,
            note=f"Fabric IQ 未使用・マスター未添付のためマスター照合なし（{reason}）",
            sent_queries=sent or [],
            elapsed_ms=_elapsed(),
        )

    matches = [_FABRIC_TABLE_RE.fullmatch(name or "") for name in (table_name, *detail_table_names)]
    if any(found is None for found in matches) or len(matches) > 6:
        return _fallback("テーブル名が不正")
    if endpoint is None or database is None:
        from src.config import get_settings

        settings = get_settings()
        endpoint = endpoint if endpoint is not None else str(settings.get("fabric_sql_endpoint", "") or "")
        database = database if database is not None else str(settings.get("fabric_lakehouse_database", "") or "")
    endpoint, database = endpoint.strip(), (database or "").strip()
    if not endpoint or not database:
        return _fallback("FABRIC_SQL_ENDPOINT 未設定")
    sent: list[str] = []
    fetched: list[tuple[str, list[dict[str, Any]]]] = []
    for found in matches:
        assert found is not None
        schema, name = found.group("schema") or "dbo", found.group("table")
        query = f"SELECT TOP ({MAX_MASTER_ROWS + 1}) * FROM [{schema}].[{name}]"
        sent.append(f"Fabric SQL endpoint: {query}")
        remaining = timeout_seconds - (time.perf_counter() - started)
        if remaining <= 0:
            return _fallback(f"Fabric 接続タイムアウト {timeout_seconds:g} 秒", sent)
        try:
            rows = await asyncio.wait_for(
                asyncio.to_thread(fetcher or _default_fabric_fetcher, endpoint, database, query), timeout=remaining
            )
        except TimeoutError:
            return _fallback(f"Fabric 接続タイムアウト {timeout_seconds:g} 秒", sent)
        except (ClientAuthenticationError, OSError, ValueError, RuntimeError) as exc:
            return _fallback(f"Fabric 接続不可: {exc.__class__.__name__}", sent)
        except Exception as exc:  # noqa: BLE001 - pyodbc.Error 等の未知の失敗でも添付正本で継続する
            logger.warning("Fabric IQ マスター取得で予期しない例外: %s", exc.__class__.__name__)
            return _fallback(f"Fabric 接続不可: {exc.__class__.__name__}", sent)
        if not rows:
            return _fallback(f"Fabric のマスターテーブル {name} が 0 行", sent)
        if len(rows) > MAX_MASTER_ROWS:
            return _fallback(f"Fabric のマスターテーブル {name} が上限 {MAX_MASTER_ROWS:,} 行を超過", sent)
        fetched.append((name, rows))
    primary_name, primary_rows = fetched[0]
    try:
        table = _master_from_fabric_rows(primary_rows, primary_name, detail_rows=dict(fetched[1:]))
    except ValueError as exc:
        return _fallback(f"Fabric のマスターテーブルを解析できません: {exc}"[:120], sent)
    if table is None or not _has_key_columns(table):
        return _fallback("Fabric のマスターテーブルに識別キー列がありません", sent)
    names = " + ".join(f"{found.group('schema') or 'dbo'}.{found.group('table')}" for found in matches if found is not None)
    return FabricMasterResult(
        source="fabric_iq",
        state="grounded",
        table=table,
        used_in_verdict=True,
        note=f"Fabric Lakehouse のマスターテーブル {names} を取得してセル単位で照合",
        row_count=len(table.rows),
        sent_queries=sent,
        elapsed_ms=_elapsed(),
    )


# ---------------------------------------------------------------------------
# Work IQ: 会議・メールの合意と正本台帳の矛盾（自動修正せず公開保留）
# ---------------------------------------------------------------------------

WORKIQ_CONFLICT_RULE_ID = "WORKIQ-MASTER-CONFLICT"
WORKIQ_CONFLICT_TITLE = "会議合意がマスターへ未反映のため公開保留（要確認）"
WORKIQ_MAX_INPUT_CHARS = 8_000
WORKIQ_SOURCE_SCOPE = ["meeting_notes", "emails", "teams_chats"]
WorkIqInputSource = Literal["work_iq", "work_iq_demo_note"]
WorkIqState = Literal["grounded", "demo_note", "unavailable", "unused"]
BriefFetcher = Callable[[str, list[str], str], Awaitable[Mapping[str, Any]]]
_WORKIQ_SOURCE_LABELS = {"work_iq": "Work IQ（会議・メール）", "work_iq_demo_note": "添付会議メモ（デモ検証用・ライブ Work IQ ではありません）"}
_WORKIQ_CHANGE_RE = re.compile(r"価格変更|値下げ|値上げ|改定|変更|改訂|見直|訂正|修正|合意|決定")
_WORKIQ_PENDING_RE = re.compile(r"反映待ち|未反映|反映予定|反映前|更新待ち|未更新|台帳(?:へ|に|は)?(?:未|まだ)")
_WORKIQ_UNIT_RE = re.compile(
    r"(?<![0-9A-Za-z\-])(?P<u1>[A-Za-z]?-?\d{2,5})\s*号室"
    r"|住戸\s*(?:番号)?\s*[:：]?\s*(?P<u2>[A-Za-z]?-?\d{2,5})(?!\d)"
    r"|(?<![0-9A-Za-z\-,.])(?P<u3>\d{3,4})\s*号(?![棟線館地])"
)
# 会議の発言で変更の対象として明記される項目ラベル（項目ラベル → 業務項目カテゴリ・価格の種類）
_WORKIQ_FIELD_LABELS: tuple[tuple[re.Pattern[str], str, frozenset[str]], ...] = (
    (re.compile(r"修繕積立金"), "修繕積立金", frozenset({"repair_reserve"})),
    (re.compile(r"管理費|共益費"), "管理費", frozenset({"mgmt_fee"})),
    (re.compile(r"賃料|家賃"), "賃料", frozenset({"rent"})),
    (re.compile(r"販売状況|販売ステータス|販売状態|販売区分|ステータス"), "販売状況", frozenset({"availability"})),
    (re.compile(r"販売価格|税込価格|税抜価格|分譲価格|売出価格|価格"), "販売価格", frozenset({"sale", "base"})),
    (re.compile(r"引き?渡し?(?:日|時期|予定日?)?|入居(?:日|時期|予定日?)?"), "引渡日", frozenset()),
)
_STATUS_FIELD = ("販売状況", frozenset({"availability"}))
_PRICE_FIELD = ("販売価格", frozenset({"sale", "base"}))
# 項目ラベルが変更の対象（目的語・主題）であることを示す直後の語（「販売状況を」「価格は」「管理費の改定」）
_FIELD_TARGET_RE = re.compile(r"\s*(?:を|は|が|も|について|に関して|の(?:変更|見直し|改定|更新|訂正|修正)|[:：])")
# 項目ラベルのない発言で販売価格の変更とみなす語
_WORKIQ_PRICE_HINT_RE = re.compile(r"値下げ|値上げ|値引き?|万円")
# 「販売再開」「再販（売）」が価格・費用・日付・条件の複合名詞の一部（再販価格・販売再開時期・再販予定日・販売再開時の管理費）
# でないこと。複合名詞の「再販」は販売状況の変更ではない（「再販売価格」を「再販」+「売価格」と読み替えない）
_RESUME_COMPOUND_TAIL = (
    r"(?!売?\s*(?:の\s*)?(?:価格|金額|額|単価|予定|時期|日程|日|時|後|前|条件|費|料|計画|方針|プラン|案|枠|分|対象|住戸))"
)
_RESUME_WORD = rf"(?:販売再開|再販売?){_RESUME_COMPOUND_TAIL}"
# 住戸の販売状況の値（合意後の状況の候補。「再販」「販売再開」は販売中系。「販売中止」「販売中断」は販売中と読まない）
_STATUS_VALUE_PATTERN = (
    rf"(?:成約済?|契約済|売約済?|売却済|販売終了|販売停止|販売中止|販売中断|募集終了|受付終了|掲載終了|完売|売止め?|{_RESUME_WORD}"
    r"|販売中|募集中|先着順|受付中|分譲中|申込済|商談中)"
)
_WORKIQ_STATUS_RE = re.compile(rf"未?{_STATUS_VALUE_PATTERN}")
_AVAILABLE_TRANSITIONS = frozenset({"販売再開", "再販", "再販売"})
# 販売状況の変更後の値を明示する構造（状況の値 + 変更の述語、販売再開・再販・キャンセル戻り）
_STATUS_TRANSITION_RE = re.compile(
    rf"{_RESUME_WORD}|キャンセル戻り"
    rf"|{_STATUS_VALUE_PATTERN}み?\s*(?:[（(][^）)]*[）)])?\s*(?:に|へ|と|として)\s*(?:変更|更新|切り?替|戻|移行|変わ|な[っりる]|する|し)"
)
# 変更せず現状を維持する語（表記揺れを含む: 変更なし・変更無し・変更ありません・変更はない・据置・据え置く・現行通り 等）
_NO_CHANGE_WORDS = (
    r"変更(?:は|も)?(?:なし|無し|ない|ありません|しない|しません|せず)|未変更|変わらず|変わりません|変化(?:なし|無し)"
    r"|影響(?:は|も)?(?:なし|無し|ない|ありません)|据え?置(?:き|く|いて)?|そのまま|現状(?:の)?まま|現状維持|維持"
    r"|現行(?:通り|どおり)|従来(?:通り|どおり)|従前(?:通り|どおり)"
)
# 変更を打ち消す・見送る・先送りする記載（「販売再開しない」「再販は見送り」「値下げは却下」「価格改定は未定」「案は否決」
# 「販売再開は認めない」）と、変更せず現状を維持する記載（「据え置き」「変更なし」「販売中を継続」）。発言にあれば、その発言は
# 台帳と矛盾する変更の合意ではない（公開保留・おとり広告の公開阻止の解除に使わない。現状維持の発言が金額を明記していれば、
# その金額だけを台帳と照合する）。「継続審議」「継続協議」は現状維持ではなく未決（打ち消し）
_CHANGE_KEEP_RE = re.compile(rf"継続(?!審議|協議|検討)|{_NO_CHANGE_WORDS}")
_CHANGE_REJECT_RE = re.compile(
    r"しない|しません|しなかった|せず|行わない|行いません|実施しない|ではない|ではなく|でない|(?<!間も)(?<!まも)(?<!ほど)(?<!程)なく"
    r"|見送|見合わせ|却下|(?<!販売)中止|取り?止め|取り?やめ|とりやめ|未定|不可|NG|保留|延期|白紙|撤回|対象外|除く|除外"
    r"|否決|不承認|非承認|未承認|不許可|認めない|認めず|認めません|認められない|認められず|承認されない|承認されず"
    r"|断念|取り?下げ|凍結|ペンディング|差し?戻|再協議|再検討|継続(?:審議|協議|検討)|持ち越|検討中|要検討|協議中|審議中"
    r"|承認待ち|決裁待ち|未決"
)
# 申込・契約の撤回・取り下げ・キャンセル（住戸の販売再開の理由。合意の打ち消しではない）
_APPLICATION_WITHDRAWAL_RE = re.compile(
    r"(?:購入)?(?:申込み?|申し込み|契約)(?:の|が|は|を)?\s*(?:取り?下げ|撤回|キャンセル|解除|取り?消し?|取消)"
)
# 打ち消しが発言の対象と別の範囲（その他・残りの住戸）を指すだけの記載（「…に変更、他はそのまま」）
_OTHER_SCOPE_RE = re.compile(r"^\s*(?:その他|それ以外|他の|他は|他も|ほか|残り|以外)")
# 括弧書きの補足の項目の区切り（「（台帳未反映、却下）」は「台帳未反映」と「却下」）
_NOTE_PART_SPLIT_RE = re.compile(r"[、，,;；]+")
# 括弧書きの補足の主題（「P-001は変更なし」「価格は据え置き」「P-001を除く」の前半）の後ろの助詞
_NOTE_TOPIC_RE = re.compile(r"については|に関しては|について|に関して|は|も|を")
# 台帳・システムへの反映作業や、合意の金額・時期等の詳細を主題とする補足（「台帳反映は延期」「金額は未決定」「時期未定」）は
# 合意そのものの打ち消しではない
_DETAIL_WORDS = r"台帳|システム|基幹|正本|反映|登録|入力|金額|時期|日程|日時|期日|詳細|開始日|適用日|実施日|スケジュール"
_DETAIL_SUBJECT_RE = re.compile(_DETAIL_WORDS)
_DETAIL_DECISION_RE = re.compile(rf"(?:{_DETAIL_WORDS})(?:の|が|は|も|を)?\s*(?:{_CHANGE_REJECT_RE.pattern})")
# 括弧書きの主題の物件ID らしき語（正本がない場面で、別の物件の補足かを見分ける）
_NOTE_ID_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,6}-?\d{1,6}(?![0-9])(?!\s*(?:号室|号|室))")
# この発言・提案そのものを指す主題（「（本件は否決）」「（本案は却下）」「（上記は見送り）」「（変更案は延期）」）。別の物件・住戸・
# 項目の補足ではなく、提案全体（読点・接続語で並べた全項目）の決議結果とする
_SELF_PROPOSAL_SUBJECT_RE = re.compile(
    r"(?:本|同|この|その|当該|上記の?|前記の?|今回の?)?"
    r"(?:変更案|改定案|改訂案|修正案|見直し案|変更|提案|議案|原案|案件|案|件|変更内容|提案内容)"
    r"|上記|前記|以上|全体|全件|全て|すべて|いずれ|両方|両案"
)
# 提案全体（読点・接続語で並べた複数項目の変更）を打ち消す・見送る記載。名詞化した提案（「…に変更する案は否決」「…とすることは
# 却下」「…に変更するのは見送り」「…する提案は不承認」）・この提案を指す主題（「本件は否決」）・変更後の値を明記した変更
# （「…7,680万円に変更は認めない」「…7,680万円の案は却下」）を主題として、打ち消し・見送りの語が続く記載
_PROPOSAL_REJECT_RE = re.compile(
    r"(?:"
    r"(?:する|した|とする|にする|させる|変更|改定|改訂|見直し|値下げ|値上げ|販売再開|再販)\s*(?:旨の|との|という|の)?\s*"
    r"(?:変更案|改定案|改訂案|修正案|見直し案|提案|議案|案|こと|の)"
    r"|(?:本|同|この|当該|上記の?|前記の?)(?:変更案|改定案|改訂案|修正案|見直し案|提案|議案|案|件)|上記|前記|変更案|改定案"
    rf"|(?:{_AMOUNT_PATTERN}|{_STATUS_VALUE_PATTERN})\s*"
    r"(?:(?:に|へ|と)\s*(?:変更|改定|改訂|見直し|値下げ|値上げ)|(?:の|とする|にする)\s*(?:変更案|提案|案))"
    r")\s*(?:については|に関しては|について|に関して|は|を|も|が)\s*"
    rf"(?:{_CHANGE_REJECT_RE.pattern})"
)
PropertyProbe = Callable[[str], frozenset[str]]
# 全角の数字・数字に挟まれた全角の桁区切り・小数点（８，６８０万円）を半角へそろえる（桁区切りを発言の区切りと誤認しない）
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_NUMERIC_COMMA_RE = re.compile(r"(?<=\d)\s*，\s*(?=\d{3}(?!\d))")
_NUMERIC_PERIOD_RE = re.compile(r"(?<=\d)．(?=\d)")
# 項目ラベルのない発言で販売状況の変更とみなす語（上記に加え、申込・契約の解除と成約・終了系の語）
_WORKIQ_STATUS_CHANGE_RE = re.compile(
    rf"{_STATUS_TRANSITION_RE.pattern}"
    r"|(?:申込|申し込み|契約)(?:の|が|は)?(?:キャンセル|解除|取り?消し?|撤回)|解約|成約|契約済|売約|完売|販売終了|販売停止|売止"
)
_UNIT_AHEAD = r"(?=\s*(?:[A-Za-z]?-?\d{2,5}\s*号室|住戸|部屋|区画|[A-Za-z]?-?\d{3,4}\s*号(?![棟線館地])))"
# 住戸を修飾する販売状況（「販売中の704号室」）。変更後の値ではないため項目・合意の判定から除く
_STATUS_MODIFIER_RE = re.compile(rf"{_STATUS_VALUE_PATTERN}み?(?:の|である|となっている|になっている){_UNIT_AHEAD}")
_UNCHANGED_FIELD_WORDS = (
    r"(?:修繕積立金|管理費|共益費|賃料|家賃|販売価格|税込価格|税抜価格|価格|引き?渡し?(?:日|時期)?|入居(?:日|時期)?"
    r"|販売状況|販売ステータス|ステータス)"
)
# 変更しない項目の記載（「価格は据え置き」「管理費は変更なし」「価格はそのまま」）。変更の対象から除く
_UNCHANGED_FIELD_RE = re.compile(
    rf"{_UNCHANGED_FIELD_WORDS}\s*(?:は|も|については|に関しては)?\s*(?:{_NO_CHANGE_WORDS}|同額)"
)
# 住戸の台帳と無関係な予定のキャンセル・変更（内覧・見学・会議・打合せ 等。住戸の販売キャンセル・販売再開ではない）
_NON_LEDGER_EVENT_RE = re.compile(
    r"(?:内覧|内見|見学|来場|来訪|案内|モデルルーム|会議|打ち?合わ?せ|ミーティング|MTG|面談|商談|説明会|撮影|取材|訪問|予約)"
    r"(?:会)?(?:の?(?:日|日時|時間|日程|枠|予定|予約))?\s*(?:は|を|が|も)?\s*"
    r"(?:キャンセル|中止|延期|取り?消し?|取消|リスケ(?:ジュール)?|変更|振替)"
)
# 会議合意の項目（発言の項目ラベル）と正本の列（価格の種類・列の種類）を同じ業務項目カテゴリへそろえる（公開保留の照合キー）
_LABEL_CATEGORIES = {
    "修繕積立金": "修繕積立金", "管理費": "管理費", "賃料": "賃料", "販売価格": "販売価格", "販売状況": "販売状況", "引渡日": "引渡日",
}
_PRICE_FAMILY_CATEGORIES = {
    "sale": "販売価格", "base": "販売価格", "list": "定価", "rent": "賃料", "mgmt_fee": "管理費", "repair_reserve": "修繕積立金",
}
_KIND_CATEGORIES = {"availability": "販売状況", "area": "専有面積", "road_distance": "徒歩", "walk_minutes": "徒歩"}


def _column_category(table: ParsedMasterTable | DocumentTable, col: int) -> str:
    """正本・原稿の表の列の業務項目カテゴリ（販売価格 / 管理費 / 修繕積立金 / 販売状況 等。税抜価格も販売価格として扱う）。"""
    kind = next((name for name, cols in table.columns.items() if col in cols), "")
    if kind == "price":
        return _PRICE_FAMILY_CATEGORIES.get(_price_family(_header_label(table.headers[col])), "販売価格")
    return _KIND_CATEGORIES.get(kind, kind)


@dataclass(frozen=True, slots=True)
class _ClauseSubject:
    """会議の 1 発言の変更対象（項目ラベル・価格の種類）と、判定に使う整形済みテキスト。

    `cleaned` は変更しない項目の記載（価格は据え置き）・台帳と無関係な予定のキャンセル（内覧をキャンセル）・住戸を修飾する
    販売状況（販売中の704号室）を除いたテキスト。`non_ledger_only` は台帳と無関係な予定だけの発言か。
    """

    field_label: str
    families: frozenset[str]
    cleaned: str
    non_ledger_only: bool = False


def _clean_clause_text(norm: str) -> tuple[str, bool]:
    """変更の対象ではない記載を除いたテキストと、台帳と無関係な予定（内覧のキャンセル等）を除いたかを返す。"""
    cleaned = _UNCHANGED_FIELD_RE.sub("", norm)
    without_events = _NON_LEDGER_EVENT_RE.sub("", cleaned)
    return _STATUS_MODIFIER_RE.sub("", without_events), without_events != cleaned


def _normalize_numeric_text(text: str) -> str:
    """全角の数字と、数字に挟まれた全角の桁区切り（，）・小数点（．）を半角へそろえる（８，６８０万円 → 8,680万円）。"""
    translated = text.translate(_FULLWIDTH_DIGITS)
    return _NUMERIC_PERIOD_RE.sub(".", _NUMERIC_COMMA_RE.sub(",", translated))


def _bracket_spans(text: str) -> list[tuple[int, int]]:
    """丸括弧（全角・半角）の最も外側の範囲（入れ子を含む）。"""
    spans: list[tuple[int, int]] = []
    depth = opened = 0
    for index, ch in enumerate(text):
        if ch in "（(":
            if depth == 0:
                opened = index
            depth += 1
        elif ch in "）)" and depth:
            depth -= 1
            if depth == 0:
                spans.append((opened, index + 1))
    return spans


def _without_spans(text: str, spans: Iterable[tuple[int, int]]) -> str:
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


ChangeMode = Literal["", "keep", "reject"]
_NoteScope = Literal["", "self", "other", "detail"]


def _word_mode(text: str) -> ChangeMode:
    """記載の語が変更の打ち消し・見送り（reject）か現状維持（keep）か（申込・契約の撤回・取り下げは打ち消しに数えない）。"""
    text = _APPLICATION_WITHDRAWAL_RE.sub("", text)
    if _CHANGE_REJECT_RE.search(_CHANGE_KEEP_RE.sub("", text)):
        return "reject"
    return "keep" if _CHANGE_KEEP_RE.search(text) else ""


def _mention_tokens(text: str, properties: PropertyProbe | None) -> frozenset[str]:
    """記載が明記する住戸番号と物件（正本があれば正本の物件キー、なければ物件ID らしき語）。"""
    tokens = {f"unit:{unit}" for unit in _unit_mentions(text)}
    if properties is not None:
        found = set(properties(text))
    else:
        found = {_norm_table_key("key_id", item.group(0)) for item in _NOTE_ID_TOKEN_RE.finditer(text)}
    return frozenset(tokens | {f"property:{value}" for value in found if value})


def _note_subject_scope(part: str, outside: str, properties: PropertyProbe | None) -> _NoteScope:
    """括弧書きの補足の 1 項目の主題が、この発言自身（self）・別の物件や住戸や項目（other）・台帳への反映作業や金額・時期等の
    詳細（detail）のどれか。

    主題（「…は」「…を除く」の前）のない補足（「却下」「次回会議へ延期」）と、この発言・提案そのものを指す主題（本件は・本案は・
    同案は・上記は・変更案は）の補足は空文字（提案全体の決議結果。別の物件・住戸・項目の主題とはみなさない）。主題が住戸番号・
    物件を明記し、発言（括弧の外）が明記するものに含まれなければ other、主題が項目ラベル（価格は・管理費は）で発言の変更の
    対象の項目と異なれば other。それ以外の主題（販売再開は・704号室は（発言と同じ住戸））は self。
    """
    found = _NOTE_TOPIC_RE.search(part)
    subject = part[: found.start()].strip() if found is not None else ""
    if not subject or _SELF_PROPOSAL_SUBJECT_RE.fullmatch(subject):
        # 主題のない補足（「却下」）と、この発言・提案そのものを指す主題（「本件は」「本案は」「上記は」）は提案全体の決議結果
        return ""
    if _OTHER_SCOPE_RE.match(subject):
        return "other"
    tokens = _mention_tokens(subject, properties)
    if tokens and not tokens <= _mention_tokens(outside, properties):
        return "other"
    if _DETAIL_SUBJECT_RE.search(subject):
        return "detail"
    if tokens:
        return "self"
    labels = {label for pattern, label, _families in _WORKIQ_FIELD_LABELS if pattern.search(subject)}
    if labels:
        clause_fields = set(_explicit_fields(outside)) | {_statement_field(outside)[0]}
        return "self" if labels <= clause_fields else "other"
    return "self"


@dataclass(frozen=True, slots=True)
class _NoteVerdict:
    """括弧書きの補足の判定。`mode` はこの発言自身の決議結果、`bare` は提案全体の打ち消し（主題のない「（却下）」・この提案を
    指す主題の「（本件は否決）」）を含むか、`scoped` は別の物件・住戸・項目を補足する変更なし・対象外の記載
    （「（P-001は変更無し）」）を含むか。"""

    mode: ChangeMode = ""
    bare: bool = False
    scoped: bool = False


def _note_verdict(content: str, outside: str, properties: PropertyProbe | None = None) -> _NoteVerdict:
    """括弧書きの補足（「（却下）」「（延期）」「（P-001は変更無し）」「（価格は据え置き）」）を、括弧を除く前に判定する。

    決議・状況の語（却下・延期・否決・見送り・不承認・中止・未定・保留・撤回・不可・NG・据え置き・変更なし 等）を含む項目のうち、
    主題のないもの（「却下」）と主題がこの発言自身のもの（「本件は否決」「704号室は延期」）はこの発言の決議結果（reject / keep。
    打ち消しを優先）。主題が別の物件・住戸・項目のもの（「P-001は変更なし」「価格は据え置き」）は合意の対象から除く補足。
    台帳への反映作業・金額や時期等の詳細を主題とするもの（「台帳反映は延期」「金額は未決定」）と決議の語のないもの
    （「台帳未反映」「システム未更新」）は判定に使わない。
    """
    mode: ChangeMode = ""
    bare = scoped = False
    for raw_part in _NOTE_PART_SPLIT_RE.split(content):
        part = _DETAIL_DECISION_RE.sub("", raw_part)
        word_mode = _word_mode(part) if part.strip() else ""
        if not word_mode:
            continue
        scope = _note_subject_scope(part, outside, properties)
        if scope == "detail":
            continue
        if scope == "other":
            scoped = True
        elif word_mode == "reject":
            mode = "reject"
            bare = bare or scope == ""
        elif mode != "reject":
            mode = "keep"
    return _NoteVerdict(mode, bare, scoped)


def _strip_excluded_notes(text: str, properties: PropertyProbe | None = None) -> str:
    """別の物件・住戸・項目を補足する変更なし・対象外の括弧書き（「（P-001は変更無し）」「（402号室は対象外）」）を除く。

    物件ID・物件名・住戸番号・金額・項目は、この括弧書きを除いた発言からだけ取り出す（変更しない物件を合意の対象に含めない）。
    この発言自身の決議結果の括弧書き（「（却下）」「（延期）」「（本件は否決）」）は除かず、`_change_mode` の判定に残す。
    `properties` は記載が明記する物件（正本の物件キー）を返す関数（物件名だけの補足も別の物件として見分ける）。
    """
    spans = _bracket_spans(text)
    if not spans:
        return text
    outside = _without_spans(text, spans)
    excluded = []
    for start, end in spans:
        verdict = _note_verdict(text[start + 1 : end - 1], outside, properties)
        if verdict.scoped and not verdict.mode:
            excluded.append((start, end))
    return _without_spans(text, excluded)


def _change_mode(norm: str, properties: PropertyProbe | None = None) -> ChangeMode:
    """発言が変更を打ち消す・見送る（reject）か、変更せず現状を維持する（keep）か（どちらでもなければ空文字）。

    括弧書きは除く前に判定し、この発言自身の決議結果（「（却下）」「（延期）」「（否決）」）なら、その決議結果を使う。
    変更しない項目の記載（価格は据え置き）は除き、括弧の外は読点で区切った部分ごとに判定する。別の範囲だけを指す部分
    （「…に変更、他はそのまま」の後半）は判定に使わない。現状維持の語（変更しない・変更せず）は打ち消しとして数えない。
    """
    cleaned = _clean_clause_text(_strip_excluded_notes(norm, properties))[0]
    spans = _bracket_spans(cleaned)
    outside = _without_spans(cleaned, spans)
    mode: ChangeMode = ""
    for start, end in spans:
        note_mode = _note_verdict(cleaned[start + 1 : end - 1], outside, properties).mode
        if note_mode == "reject":
            return "reject"
        if note_mode == "keep":
            mode = "keep"
    for part in re.split(r"[、，,]", outside):
        if _OTHER_SCOPE_RE.match(part):
            continue
        part_mode = _word_mode(part)
        if part_mode == "reject":
            return "reject"
        if part_mode == "keep":
            mode = "keep"
    return mode


def _trailing_bare_reject(text: str, properties: PropertyProbe | None = None) -> bool:
    """文末の括弧書きが提案全体の打ち消し・見送り（「…に変更、…に変更（却下）」「…に変更し…に変更（本件は否決）」）か
    （文の全発言の決議結果とみなす）。"""
    spans = _bracket_spans(text)
    if not spans or text[spans[-1][1] :].strip(" 　。．.!！?？"):
        return False
    start, end = spans[-1]
    verdict = _note_verdict(text[start + 1 : end - 1], _without_spans(text, spans), properties)
    return verdict.mode == "reject" and verdict.bare


def _proposal_rejected(norm: str, properties: PropertyProbe | None = None) -> bool:
    """発言が、読点・接続語で並べた提案全体（同じ住戸・物件の複数項目の変更）を打ち消す・見送る記載を含むか。

    名詞化した提案を主題とする打ち消し（「…に変更し…に変更する案は否決」「…とすることは却下」「…する提案は不承認」
    「…7,680万円に変更は認めない」）と、提案全体の決議結果の括弧書き（「（却下）」「（本件は否決）」「（上記は見送り）」）が対象。
    項目だけを主題とする打ち消し（「価格改定は認めない」「販売再開は見送り」）と、台帳への反映作業等の詳細だけを主題とする記載
    （「台帳を更新することは延期」）は、その発言だけの決議結果とする。
    """
    spans = _bracket_spans(norm)
    outside = _without_spans(norm, spans)
    for start, end in spans:
        verdict = _note_verdict(norm[start + 1 : end - 1], outside, properties)
        if verdict.mode == "reject" and verdict.bare:
            return True
    for found in _PROPOSAL_REJECT_RE.finditer(outside):
        head = outside[: found.start()]
        about_field = bool(
            _AMOUNT_RE.search(head + found.group(0))
            or _WORKIQ_STATUS_RE.search(head + found.group(0))
            or any(pattern.search(head) for pattern, _label, _families in _WORKIQ_FIELD_LABELS)
        )
        if _DETAIL_SUBJECT_RE.search(head) and not about_field:
            continue
        return True
    return False


def _explicit_fields(norm: str) -> frozenset[str]:
    """発言で変更の対象と明示された項目（「販売状況を」「販売価格は」等の項目ラベルと、販売状況の変更の構造）。"""
    cleaned = _clean_clause_text(norm)[0]
    labels = {
        label
        for pattern, label, _families in _WORKIQ_FIELD_LABELS
        for found in pattern.finditer(cleaned)
        if _FIELD_TARGET_RE.match(cleaned, found.end())
    }
    if _STATUS_TRANSITION_RE.search(cleaned):
        labels.add(_STATUS_FIELD[0])
    return frozenset(labels)


def _starts_with_field_label(norm: str) -> bool:
    """発言の先頭が項目ラベル（販売価格・管理費・販売状況 等）か（読点のない接続語の後ろが別項目の変更かの判定）。"""
    head = norm.lstrip(" 、，,")
    return any(pattern.match(head) for pattern, _label, _families in _WORKIQ_FIELD_LABELS)


def _clause_subject(norm: str) -> _ClauseSubject:
    """会議の 1 発言の変更対象を、項目ラベルと変更後の値の組から構造的に決める（キーワードの先勝ちにしない）。

    1. 項目ラベル（販売状況・販売価格・管理費・引渡日 等）が 1 種類ならその項目、複数なら「を・は・が・の変更」等が続く
       変更の対象のラベル（なければ最初のラベル）
    2. ラベルがなければ値から推定する（「販売中に変更」「販売再開」「申込キャンセルに伴い再販売」は販売状況、
       「値下げ」「9,480万円」は販売価格）
    変更しない項目（価格は据え置き）・住戸を修飾する販売状況（販売中の704号室）・内覧や会議のキャンセルは対象にしない。
    """
    cleaned, removed_event = _clean_clause_text(norm)
    # (開始, 終了, 変更の対象と明示されているか, 項目, 価格の種類)。販売状況の値 + 変更の述語は販売状況の変更の明示
    hits: list[tuple[int, int, bool, str, frozenset[str]]] = [
        (found.start(), found.end(), bool(_FIELD_TARGET_RE.match(cleaned, found.end())), label, families)
        for pattern, label, families in _WORKIQ_FIELD_LABELS
        for found in pattern.finditer(cleaned)
    ]
    if hits:
        hits.extend((found.start(), found.end(), True, *_STATUS_FIELD) for found in _STATUS_TRANSITION_RE.finditer(cleaned))
        hits.sort(key=lambda hit: (hit[0], hit[1]))
        chosen = hits[0]
        if len({hit[3] for hit in hits}) > 1:
            chosen = next((hit for hit in hits if hit[2]), hits[0])
        return _ClauseSubject(chosen[3], chosen[4], cleaned)
    if _WORKIQ_STATUS_CHANGE_RE.search(cleaned):
        return _ClauseSubject(*_STATUS_FIELD, cleaned)
    if _WORKIQ_PRICE_HINT_RE.search(cleaned):
        return _ClauseSubject(*_PRICE_FIELD, cleaned)
    return _ClauseSubject("条件", frozenset(), cleaned, non_ledger_only=removed_event and not _AMOUNT_RE.search(cleaned))


def _statement_field(norm: str) -> tuple[str, frozenset[str]]:
    subject = _clause_subject(norm)
    return subject.field_label, subject.families


def _agreed_status(norm: str) -> tuple[str, str] | None:
    """会議の発言で合意した販売状況（語, 分類）。分類は成約・終了系 sold / 販売中系 available / その他 other。

    住戸を修飾する販売状況（販売中の704号室）・内覧等のキャンセル・変更しない補足の括弧書きは除き、括弧の外の最後の状況の語
    （なければ括弧内の最後の語）を合意後の状況とする（「成約済から販売再開」は販売再開、「販売中（再販）に変更」は販売中）。
    変更を打ち消す・見送る発言（「販売再開しない」「販売中への変更は見送り」）と現状維持の発言（「販売中を継続」）は、
    合意した販売状況なし（None）とする。
    """
    text = _strip_excluded_notes(unicodedata.normalize("NFKC", norm))
    if _change_mode(text):
        return None
    cleaned = _clean_clause_text(text)[0]
    found = list(_WORKIQ_STATUS_RE.finditer(_without_spans(cleaned, _bracket_spans(cleaned)))) or list(
        _WORKIQ_STATUS_RE.finditer(cleaned)
    )
    if not found:
        return None
    word = found[-1].group(0)
    if word.startswith("未"):
        return word, "other"
    if word in _AVAILABLE_TRANSITIONS:
        return word, "available"
    return word, _status_category(word) or "other"


def _agreed_available(text: str) -> bool:
    """会議合意の販売状況が販売中系（販売中・販売再開・再販 等）と明確に読み取れるか（おとり広告の公開保留の条件）。"""
    agreed = _agreed_status(text or "")
    return agreed is not None and agreed[1] == "available"


def _last_yen(text: str) -> int | None:
    """記載の最後の金額（円）。「8,980万円から8,680万円へ」は変更後の 8,680万円。"""
    amounts = [parsed for found in _AMOUNT_RE.finditer(unicodedata.normalize("NFKC", text or "")) if (parsed := _amount_from_match(found))]
    return amounts[-1][0] if amounts else None


def _same_status(agreed: tuple[str, str], master_value: str) -> bool:
    master_category = _status_category(master_value)
    if agreed[1] != "other" and agreed[1] == master_category:
        return True
    return _norm_table_key("key_name", agreed[0]) == _norm_table_key("key_name", master_value)


@dataclass(frozen=True, slots=True)
class WorkIqConflict:
    """会議・メールの合意と正本台帳の矛盾（置換案は常に None・公開保留の要確認）。"""

    source: WorkIqInputSource
    statement: str
    record_key: str
    field_label: str
    agreed_value: str
    master_value: str
    master_filename: str
    master_sheet: str
    master_cell_ref: str
    reason: str
    line_number: int | None = None
    match_start: int | None = None
    match_end: int | None = None
    original_excerpt: str = ""
    rule_id: str = WORKIQ_CONFLICT_RULE_ID
    severity: str = "medium"
    decision_bucket: DecisionBucket = "needs_review"
    suggested_replacement: None = None
    title: str = WORKIQ_CONFLICT_TITLE
    # 正本セルの生値（`master_value` は「9,680万円」等の整形表示）と正本の取得元（master_data / fabric_iq）
    master_raw_value: str = ""
    master_source: str = ""
    # 公開保留の照合キー（正規化した物件ID 等・住戸番号・業務項目カテゴリ）と正本セルの種類（number / percent 等）
    property_keys: tuple[str, ...] = ()
    unit_no: str = ""
    field_kind: str = ""
    master_kind: str = ""
    # 指摘として表示しない照合キー（住戸明細へ反映済みの合意。親テーブルの代表価格の旧値へ戻す置換案だけを無効化する）
    hold_only: bool = False
    # 発言が 2 つ以上の物件（正本にない物件ID を含む）を明記し、合意の帰属先の物件を特定できない（どの指摘も保留しない）
    ambiguous_property: bool = False

    def to_review_finding(self, seq: int = 1) -> ReviewFinding:
        source_label = _WORKIQ_SOURCE_LABELS[self.source]
        cell = f"{self.master_sheet}!{self.master_cell_ref}" if self.master_cell_ref else self.master_sheet
        master_text = f"マスター（{self.master_filename} / {cell}）は「{self.master_value}」" if self.master_value else "マスターに該当する値がありません"
        citation = None
        if self.master_cell_ref:
            citation = MasterCellCitation(
                filename=self.master_filename,
                sheet_name=self.master_sheet,
                cell_ref=self.master_cell_ref,
                record_key=self.record_key[:120],
                field_name=self.field_label,
                expected_value=self.master_value[:200],
                observed_value=(self.agreed_value or self.statement)[:200],
                raw_cell_value=self.master_raw_value[:200],
                cell_kind=self.master_kind or master_cell_kind(self.master_raw_value),
                source=self.master_source,
            )
        return ReviewFinding(
            finding_id=f"WIQ-{seq:03d}",
            rule_id=self.rule_id,
            category="Work IQ 会議合意 × マスター（公開保留）",
            severity="medium",
            title=self.title,
            location=f"{source_label}・{self.record_key}"[:160] if self.record_key else source_label,
            line_number=self.line_number,
            match_start=self.match_start,
            match_end=self.match_end,
            original_excerpt=self.original_excerpt,
            issue=(
                f"{source_label}に「{self.statement}」の記載がありますが、{master_text}です（{self.reason}）。"
                "会議合意とマスターのどちらが最新か確認できるまで自動修正せず、公開を保留してください。"
            )[:480],
            evidence_source=self.source,
            evidence_citation=f"{source_label}「{self.statement[:80]}」／マスター {self.master_filename} / {cell}"[:240],
            evidence_state="grounded" if self.source == "work_iq" else "fallback",
            requires_evidence=True,
            suggested_replacement=None,
            suggested_guidance="会議合意がマスターへ反映されたかを担当者に確認し、マスターを更新してから再審査してください（自動置換はしません）。",
            detection_tier="deterministic",
            master_citation=citation,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "decision_bucket": self.decision_bucket,
            "title": self.title,
            "source": self.source,
            "statement": self.statement,
            "record_key": self.record_key,
            "field_label": self.field_label,
            "agreed_value": self.agreed_value,
            "master_value": self.master_value,
            "master_cell": f"{self.master_sheet}!{self.master_cell_ref}" if self.master_cell_ref else "",
            "reason": self.reason,
            "line_number": self.line_number,
            "suggested_replacement": None,
        }


@dataclass(slots=True)
class WorkIqConflictResult:
    """Work IQ 矛盾検知の結果（`source` は評価した入力経路。ライブとデモ用メモを区別する）。

    `implicit_holds` は指摘として表示しない公開保留の照合キー（住戸明細へ反映済みの会議合意で、親テーブルの代表価格の
    旧値へ戻す自動置換案だけを無効化する）。`live_outcome` はライブ Work IQ の照会結果（not_requested / completed /
    completed_empty: 正常に照会したが該当する会議・メールなし / failed: 認証・通信・タイムアウト等で取得できず）。
    """

    source: Literal["work_iq", "work_iq_demo_note", "none"]
    state: WorkIqState
    conflicts: list[WorkIqConflict] = field(default_factory=list)
    reflected_statements: list[str] = field(default_factory=list)
    sent_queries: list[str] = field(default_factory=list)
    note: str = ""
    implicit_holds: list[WorkIqConflict] = field(default_factory=list)
    live_outcome: Literal["not_requested", "completed", "completed_empty", "failed"] = "not_requested"

    def findings(self) -> list[ReviewFinding]:
        return [conflict.to_review_finding(seq) for seq, conflict in enumerate(self.conflicts, 1)]

    def hold_items(self) -> list[WorkIqConflict]:
        """公開保留の照合に使う全項目（表示する矛盾 + 表示しない反映済み合意の照合キー）。"""
        return [*self.conflicts, *self.implicit_holds]


WORKIQ_HOLD_TITLE_PREFIX = "【公開保留・会議合意と競合】"


@dataclass(frozen=True, slots=True)
class _HoldTarget:
    """公開保留・正本突合の指摘が対象とする業務項目（正本セル・物件・住戸・業務項目カテゴリ）。

    `properties` は主テーブルの物件キーへそろえた物件ID（物件ID 列のない正本は `name:` 付きの物件名）、`unit` は正規化した
    住戸番号（物件単位の項目は空文字）、`category` は業務項目カテゴリ（販売価格 / 管理費 / 修繕積立金 / 販売状況 / 引渡日 等）、
    `yen` は価格の正本セル値（円）、`rep_units` は親テーブルの行の代表住戸（代表住戸の列がない正本・代表住戸が空欄の行は None）、
    `agreed_yen` は会議合意の金額、`observed_yen` は正本突合の指摘の原稿の金額、`reflected` は住戸明細へ反映済みの合意
    （親テーブルの代表価格だけを連動して保留する）。
    """

    cell: tuple[str, str] | None
    properties: frozenset[str] = frozenset()
    unit: str = ""
    category: str = ""
    parent_level: bool = False
    yen: int | None = None
    rep_units: frozenset[str] | None = None
    agreed_yen: int | None = None
    observed_yen: int | None = None
    reflected: bool = False


def _representative_units(table: ParsedMasterTable, row: MasterRow) -> frozenset[str] | None:
    """親テーブルの行の代表住戸（代表住戸・代表住戸番号・代表号室の列）。

    列がない正本と、列はあるがその行の代表住戸が空欄の行は「代表住戸の指定なし」（None）とし、空集合にはしない
    （空欄の行を「どの住戸とも連動しない」と誤読して、親の代表価格の旧値へ戻す置換案の保留を外さない）。
    """
    cols = table.column_indexes("representative_unit")
    units = frozenset(value for col in cols if (value := _norm_table_key("key_unit", row.values[col])))
    return units or None


class _MasterCellIndex:
    """正本の (シート名, セル座標) → (表, 行, 列) の索引（指摘・公開保留が引用したセルだけを 1 回の走査で引く）。"""

    def __init__(self, master: ParsedMasterTable | None, cells: set[tuple[str, str]]) -> None:
        self.found: dict[tuple[str, str], tuple[ParsedMasterTable, MasterRow, int]] = {}
        self.resolver = _PropertyKeyResolver(master) if master is not None else None
        if master is None or not cells:
            return
        for table in (master, *master.detail_tables):
            refs = {ref for sheet, ref in cells if sheet == table.sheet_name}
            if not refs:
                continue
            for row in table.rows:
                for col, ref in enumerate(row.cell_refs):
                    if ref in refs:
                        self.found.setdefault((table.sheet_name, ref), (table, row, col))

    def target(self, sheet_name: str, cell_ref: str) -> _HoldTarget:
        hit = self.found.get((sheet_name, cell_ref))
        if hit is None or self.resolver is None:
            return _HoldTarget((sheet_name, cell_ref))
        table, row, col = hit
        unit = next(
            (value for unit_col in table.column_indexes("key_unit") if (value := _norm_table_key("key_unit", row.values[unit_col]))),
            "",
        )
        yen = _master_yen(row.values[col], table.headers[col]) if col in table.column_indexes("price") else None
        parent_level = not table.column_indexes("key_unit")
        return _HoldTarget(
            (sheet_name, cell_ref),
            frozenset(self.resolver.keys(table, [row])),
            unit,
            _column_category(table, col),
            parent_level=parent_level,
            yen=yen,
            rep_units=_representative_units(table, row) if parent_level else None,
        )


def _hold_target(item: ReviewFinding | WorkIqConflict, index: _MasterCellIndex) -> _HoldTarget | None:
    """公開保留（会議合意と正本の矛盾）の照合キー。正本セルを特定できない保留は物件・住戸・業務項目の組だけで照合する。

    販売状況の保留は、会議で販売中系（販売中・販売再開・再販 等）へ変更したと明確に読み取れる場合だけ照合キーにする
    （「販売状況を変更」だけ・成約や申込済への変更・帰属先が曖昧な合意では、おとり広告の公開阻止を解除しない）。
    帰属先の物件を 1 つに特定できない合意（発言が明記した物件が 2 つ以上。正本にない物件ID を含め、正本の物件キーへ絞り込む前の
    明記で数える）は、どの物件の指摘も保留しない（複数物件へ公開保留を広げない・正本にある物件だけへ誤って帰属させない）。
    """
    if isinstance(item, WorkIqConflict):
        if item.ambiguous_property or len(set(item.property_keys)) > 1:
            return None
        agreed = item.agreed_value
        if item.master_cell_ref and not item.hold_only:
            resolved = index.target(item.master_sheet, item.master_cell_ref)
            if resolved.category:
                if resolved.category == "販売状況" and not _agreed_available(agreed):
                    return None
                return dataclass_replace(resolved, agreed_yen=_last_yen(agreed))
        if not item.field_kind or (item.field_kind == "販売状況" and not _agreed_available(agreed)):
            return None
        cell = (item.master_sheet, item.master_cell_ref) if item.master_cell_ref and not item.hold_only else None
        return _HoldTarget(
            cell, frozenset(item.property_keys), item.unit_no, item.field_kind, parent_level=not item.unit_no,
            agreed_yen=_last_yen(agreed), reflected=item.hold_only,
        )
    citation = item.master_citation
    if citation is None or not citation.cell_ref:
        return None
    if _is_held_master_finding(item):
        # 前回の審査で公開保留にした正本突合の指摘（修正版の再検査）: 同じ正本セルの指摘だけを引き続き保留する
        return _HoldTarget((citation.sheet_name, citation.cell_ref))
    target = index.target(citation.sheet_name, citation.cell_ref)
    if target.category == "販売状況" and not _agreed_available(citation.observed_value):
        return None
    return dataclass_replace(target, agreed_yen=_last_yen(citation.observed_value))


def _is_held_master_finding(item: ReviewFinding) -> bool:
    """会議合意と同じ対象として公開保留にした（置換案を無効化した）正本突合の指摘か。"""
    return (
        not item.rule_id.startswith("WORKIQ-")
        and item.title.startswith(WORKIQ_HOLD_TITLE_PREFIX)
        and item.master_citation is not None
        and bool(item.master_citation.cell_ref)
    )


_HELD_ISSUE_STATEMENT_RE = re.compile(r"^会議合意（(?P<statement>.*?)）と同じ対象のため")


def _hold_statement(item: ReviewFinding | WorkIqConflict) -> str:
    if isinstance(item, WorkIqConflict):
        return item.statement[:80]
    if _is_held_master_finding(item):
        found = _HELD_ISSUE_STATEMENT_RE.match(item.issue)
        return (found.group("statement") if found else "前回の審査で公開保留とした会議合意")[:80]
    return re.sub(r"^.*?「(.*?)」.*$", r"\1", item.evidence_citation, count=1)[:80]


def _representative_link(hold: _HoldTarget, target: _HoldTarget) -> bool:
    """住戸の販売価格の合意と、同じ物件の親テーブルの代表価格が連動するか。

    親テーブルに代表住戸の列があれば、代表住戸が合意の住戸と一致する行だけを連動させる（金額の一致には依存しないため、
    住戸明細だけを先に更新して金額の一致が崩れても代表価格の旧値へ戻さない）。代表住戸の列がない正本は、親の代表価格が
    住戸の旧台帳の値と一致する場合か、親の代表価格の指摘が原稿の会議合意どおりの金額を旧値へ戻すものである場合に連動させる。
    """
    if hold.category != "販売価格" or hold.parent_level == target.parent_level or "" not in (hold.unit, target.unit):
        return False
    if not hold.properties & target.properties:
        return False
    parent, unit_side = (target, hold) if target.parent_level else (hold, target)
    if parent.rep_units is not None:
        return unit_side.unit in parent.rep_units
    if hold.yen is not None and hold.yen == target.yen:
        return True
    return target.parent_level and hold.agreed_yen is not None and target.observed_yen == hold.agreed_yen


def _same_business_item(hold: _HoldTarget, target: _HoldTarget) -> bool:
    """公開保留と正本突合の指摘が同じ業務項目か（同一正本セル、または物件・住戸番号・業務項目カテゴリの複合一致）。

    原稿の行番号・文字範囲だけの一致では決して同じ対象としない（同じ行の別項目・別物件の同じ住戸番号へ波及させない）。
    住戸の販売価格と、同じ物件の親テーブルの代表価格（代表住戸が一致するもの）は同じ業務項目として連動させる。
    住戸明細へ反映済みの合意（`reflected`）は、親テーブルの代表価格の旧値へ戻す指摘だけを保留する。
    """
    if hold.cell is not None and hold.cell == target.cell:
        return True
    if not hold.category or hold.category != target.category:
        return False
    if hold.properties or target.properties:
        if not hold.properties & target.properties:
            return False
    if hold.reflected:
        return target.parent_level and not hold.parent_level and _representative_link(hold, target)
    if hold.unit == target.unit:
        return True
    return _representative_link(hold, target)


def hold_master_replacements_for_work_iq(
    findings: list[ReviewFinding],
    holds: Iterable[ReviewFinding | WorkIqConflict] | None = None,
    *,
    master: ParsedMasterTable | None = None,
) -> list[str]:
    """Work IQ の公開保留（会議合意と正本台帳の矛盾）と同じ業務項目への正本突合の自動置換案を無効化する。

    会議で 502 号室を 9,480万円へ見直すと合意済み（台帳反映待ち）のとき、原稿を会議合意どおり 9,480万円にすると
    正本突合は旧台帳の 9,680万円へ戻す置換案（`MASTER-PRICE-MISMATCH`）を出してしまう。公開保留と同じ正本セル
    （シート・セル座標）、または同じ (物件ID・住戸番号・業務項目カテゴリ) の正本突合の指摘（原稿内の全掲載箇所）は、
    置換案を None・根拠確認必須・重大度 medium（意思決定バケットは要確認）へ格下げし、一括採用の対象から外す。
    原稿の行番号・文字範囲の一致だけでは格下げしない（704 号室の引渡日の合意でおとり広告の公開阻止を解除しない・
    P-004 の 502 号室の合意を P-001 の 502 号室へ波及させない）。

    `holds` には `WorkIqConflict`（物件・住戸・項目の照合キー付き。`WorkIqConflictResult.hold_items()`）または保存済みの
    `WORKIQ-MASTER-CONFLICT` 指摘を渡す（省略すると `findings` 内の `WORKIQ-MASTER-CONFLICT` を使う）。前回の審査で公開保留に
    した正本突合の指摘（修正版の再検査で渡す保存済みの指摘）は、同じ正本セルの指摘だけを引き続き保留する（指摘として表示しない
    照合キー（住戸明細へ反映済みの合意）で保留した親の代表価格も、修正版の再検査で旧値へ戻さない）。`master` を渡すと
    正本セルから物件・住戸・項目を引いて複合一致と親テーブルの代表価格（代表住戸）の連動を判定する（省略時は同一正本セル
    だけで照合する）。販売状況は会議で販売中系へ変更したと明確に読み取れる合意だけが保留の対象（おとり広告の公開阻止を
    曖昧な合意で解除しない）。戻り値は格下げした指摘の finding_id。
    """
    hold_items = [
        item
        for item in (findings if holds is None else holds)
        if isinstance(item, WorkIqConflict) or item.rule_id == WORKIQ_CONFLICT_RULE_ID or _is_held_master_finding(item)
    ]
    if not hold_items:
        return []
    candidates = [
        (finding, finding.master_citation)
        for finding in findings
        if not finding.rule_id.startswith("WORKIQ-")
        and (finding.rule_id.startswith("MASTER-") or finding.detection_tier == "master_data")
        and finding.master_citation is not None
        and finding.master_citation.cell_ref
        and not finding.title.startswith(WORKIQ_HOLD_TITLE_PREFIX)
    ]
    if not candidates:
        return []
    cells = {(citation.sheet_name, citation.cell_ref) for _finding, citation in candidates}
    for item in hold_items:
        if isinstance(item, WorkIqConflict) and item.master_cell_ref:
            cells.add((item.master_sheet, item.master_cell_ref))
        elif isinstance(item, ReviewFinding) and item.master_citation is not None and item.master_citation.cell_ref:
            cells.add((item.master_citation.sheet_name, item.master_citation.cell_ref))
    index = _MasterCellIndex(master, cells)
    targets = [(target, _hold_statement(item)) for item in hold_items if (target := _hold_target(item, index)) is not None]
    held: list[str] = []
    for finding, citation in candidates:
        target = dataclass_replace(
            index.target(citation.sheet_name, citation.cell_ref),
            observed_yen=_last_yen(finding.original_excerpt or citation.observed_value),
        )
        statement = next((text for hold, text in targets if _same_business_item(hold, target)), None)
        if statement is None:
            continue
        replacement = finding.suggested_replacement
        finding.suggested_replacement = None
        finding.requires_evidence = True
        if finding.severity == "high":
            finding.severity = "medium"
        finding.title = f"{WORKIQ_HOLD_TITLE_PREFIX}{finding.title}"[:160]
        finding.issue = (
            f"会議合意（{statement}）と同じ対象のため、マスターの値への自動置換案"
            f"{f'「{replacement}」' if replacement else ''}を無効化しました（同じ対象の Work IQ 公開保留と合わせて確認）。{finding.issue}"
        )[:480]
        finding.suggested_guidance = (
            "会議合意とマスターのどちらが最新かを確認し、マスターを更新してから再審査してください（反映前の旧値へ戻す自動置換はしません）。"
        )
        finding.decision_bucket = "needs_review"
        held.append(finding.finding_id)
    return held


_BULLET_CHARS = " \t・-*•●○■□◆◇▪▫"
_SENTENCE_END_CHARS = frozenset("。！？!?；;")
_CLAUSE_SEPARATOR_CHARS = frozenset("、，")
_OPEN_BRACKETS = "（(「『【［["
_CLOSE_BRACKETS = "）)」』】］]"
_FROM_TO_RE = re.compile(r"から|→|⇒|->|より")
_FROM_TO_TAIL_RE = re.compile(r"(?:から|より|→|⇒|->)\s*$")
_WORKIQ_NO_CHANGE_RE = re.compile(_NO_CHANGE_WORDS)


def _split_outside_brackets(text: str, separators: frozenset[str], *, ascii_comma: bool = False) -> list[str]:
    """括弧の外の区切り文字で分割する（`ascii_comma=True` は数字に挟まれない半角カンマも区切りにする）。"""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for index, ch in enumerate(text):
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
        is_separator = ch in separators or (
            ascii_comma
            and ch == ","
            and not (0 < index < len(text) - 1 and text[index - 1].isdigit() and text[index + 1].isdigit())
        )
        if is_separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    parts.append("".join(current))
    return [part for part in parts if part.strip()]


def _split_statements(text: str) -> list[str]:
    """会議メモを行・文（句点・感嘆符・セミコロン）単位に分割する（箇条書きの記号は除く）。"""
    sentences: list[str] = []
    for line in text.splitlines():
        for sentence in _split_outside_brackets(line, _SENTENCE_END_CHARS):
            cleaned = sentence.strip(_BULLET_CHARS)
            if cleaned:
                sentences.append(cleaned)
    return sentences[:200]


# 読点なしで 2 項目を並べる接続（「販売価格を9,480万円とし管理費を19,000円に変更」「販売状況を販売中とし販売価格を…」）と、
# 変更の述語の連用形（「販売状況を販売中に変更し販売価格を…」「…に改定して管理費を…」）。「変更しない」「変更した」「変更します」は
# 連用形の接続ではない。後ろが別項目の項目ラベルで始まる場合だけ分ける（`_split_item_conjunctions`）
_ITEM_CONJUNCTION_RE = re.compile(
    r"として|とし|および|及び|ならびに|並びに|かつ|また|さらに|更に|の上で?"
    r"|(?:変更|更新|改定|改訂|修正|訂正|再開|設定|値下げ|値上げ)し(?:て)?(?![なたまよ得])"
    r"|(?:見直し|引き?下げ|引き?上げ|戻し)(?:て)?(?![なたまよ得])|据え?置き"
)


def _split_item_conjunctions(text: str) -> list[str]:
    """読点のない 1 区切りを、項目の変更の後の接続語（とし・および・かつ・ならびに・の上・変更し・改定して 等）で項目ごとに分ける。

    接続語の前に金額があり後ろに項目と金額の両方がある場合、または接続語の前後でそれぞれ別の項目（販売状況・販売価格 等。前は
    明示した項目、なければ値から推定した項目）を変更し、後ろが項目ラベルで始まる場合に分ける（接続語は前の区切りに残す）。
    「販売再開しない」「変更しない」のような打ち消しは接続語にしない。
    """
    parts: list[str] = []
    start = 0
    for found in _ITEM_CONJUNCTION_RE.finditer(text):
        head = unicodedata.normalize("NFKC", text[start : found.end()])
        tail = unicodedata.normalize("NFKC", text[found.end() :])
        amount_pair = bool(_AMOUNT_RE.search(head) and _AMOUNT_RE.search(tail) and _statement_field(tail)[0] != "条件")
        # 前の区切りの項目は明示（販売状況を・販売中に変更し）か、なければ値から推定（7,680万円に値下げし → 販売価格）
        head_fields = _explicit_fields(head) or frozenset({_statement_field(head)[0]}) - {"条件"}
        field_pair = bool(
            head_fields and _starts_with_field_label(tail) and not _explicit_fields(tail) <= head_fields
        )
        if amount_pair or field_pair:
            parts.append(text[start : found.end()])
            start = found.end()
    parts.append(text[start:])
    return [part for part in parts if part.strip()]


def _unit_mentions(norm: str) -> list[str]:
    units: list[str] = []
    for found in _WORKIQ_UNIT_RE.finditer(norm):
        raw = found.group("u1") or found.group("u2") or found.group("u3") or ""
        value = _norm_table_key("key_unit", raw)
        if value and value not in units:
            units.append(value)
    return units


def _mentioned_rows(table: ParsedMasterTable, text: str) -> list[MasterRow]:
    """テキスト中に識別キー（物件ID・物件名 等）が出現する主テーブルの行。"""
    line = _MatchLine.of(text)
    rows: list[MasterRow] = []
    for row in table.rows:
        for kind in ("key_id", "key_name"):
            for col in table.column_indexes(kind):  # type: ignore[arg-type]
                matcher = _key_matcher(row.values[col], kind)  # type: ignore[arg-type]
                if matcher is not None and matcher.pattern.search(line.norm) and row not in rows:
                    rows.append(row)
    return rows


def _row_ids(table: ParsedMasterTable, rows: Iterable[MasterRow]) -> set[str]:
    return {_norm_table_key("key_id", row.values[col]) for row in rows for col in table.column_indexes("key_id")} - {""}


def _property_keys(table: ParsedMasterTable, rows: Iterable[MasterRow]) -> set[str]:
    """行の物件を表すキー（物件ID。物件ID 列のない正本は `name:` 付きの物件名）。"""
    keys: set[str] = set()
    for row in rows:
        ids = _row_ids(table, [row])
        if ids:
            keys |= ids
            continue
        keys |= {
            f"name:{_norm_table_key('key_name', row.values[col])}"
            for col in table.column_indexes("key_name")
            if row.values[col].strip()
        }
    return keys


class _PropertyKeyResolver:
    """正本の行の物件キーを主テーブル（物件マスタ）の物件キーへそろえる（明細シートの物件名 → 物件ID 等）。

    物件ID 列のない明細シート（物件名・住戸番号だけ）の行も、主テーブルの物件ID ⇔ 物件名の対応で同じ物件キーにする。
    会議の「P-004 の 502 号室」と明細の「パークタワー渋谷 / 502」を同じ物件として照合し、別物件の同じ住戸番号
    （グランドメゾン青山 / 502）へ公開保留を波及させない（正本突合の表の行の親キーの絞り込みと同じ基準）。
    """

    def __init__(self, master: ParsedMasterTable) -> None:
        self.master = master
        self._by_kind: dict[str, dict[str, set[str]]] = {"key_id": {}, "key_name": {}}
        for row in master.rows:
            keys = _property_keys(master, [row])
            for kind, index in self._by_kind.items():
                for col in master.column_indexes(kind):  # type: ignore[arg-type]
                    value = _norm_table_key(kind, row.values[col])
                    if value:
                        index.setdefault(value, set()).update(keys)

    def keys(self, table: ParsedMasterTable, rows: Iterable[MasterRow]) -> set[str]:
        if table is self.master:
            return _property_keys(table, rows)
        resolved: set[str] = set()
        for row in rows:
            parent: set[str] = set()
            for kind in ("key_id", "key_name"):
                for col in table.column_indexes(kind):  # type: ignore[arg-type]
                    parent |= self._by_kind[kind].get(_norm_table_key(kind, row.values[col]), set())
                if parent:
                    break
            resolved |= parent or _property_keys(table, [row])
        return resolved

    def has_property_columns(self, table: ParsedMasterTable) -> bool:
        return bool(table.column_indexes("key_id") or table.column_indexes("key_name"))


def _id_shape_pattern(master: ParsedMasterTable) -> re.Pattern[str] | None:
    """正本の物件ID の書式（`P-001` → 英字-数字 3 桁）に一致する語の正規表現（正本にない物件ID の明記を検出する）。"""
    shapes: list[str] = []
    for table in (master, *master.detail_tables):
        for col in table.column_indexes("key_id"):
            for row in table.rows:
                value = unicodedata.normalize("NFKC", row.values[col]).strip()
                if not (3 <= len(value) <= 20 and value.isascii() and re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
                    continue
                shape = "".join(
                    "[A-Za-z]" if ch.isalpha() else (r"\d" if ch.isdigit() else re.escape(ch)) for ch in value
                )
                if shape not in shapes:
                    shapes.append(shape)
                if len(shapes) >= 10:
                    break
    if not shapes:
        return None
    return re.compile(
        rf"(?<![A-Za-z0-9_\-])(?:{'|'.join(shapes)})(?![A-Za-z0-9_\-])(?!\s*(?:号室|号|室))", re.IGNORECASE
    )


@dataclass(frozen=True, slots=True)
class _PropertyMention:
    """発言で明記された物件（正本の物件ID と、正本にない物件ID の明記の有無）。"""

    ids: frozenset[str] = frozenset()
    unknown: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.ids or self.unknown)


def _property_matchers(master: ParsedMasterTable) -> list[tuple[MasterRow, re.Pattern[str]]]:
    """主テーブルの各行の識別キー（物件ID・物件名）の照合パターン（会議メモの発言ごとに作り直さない）。"""
    matchers: list[tuple[MasterRow, re.Pattern[str]]] = []
    for row in master.rows:
        for kind in ("key_id", "key_name"):
            for col in master.column_indexes(kind):  # type: ignore[arg-type]
                matcher = _key_matcher(row.values[col], kind)  # type: ignore[arg-type]
                if matcher is not None:
                    matchers.append((row, matcher.pattern))
    return matchers


def _property_mention(
    master: ParsedMasterTable,
    norm: str,
    shape: re.Pattern[str] | None,
    known_ids: set[str],
    matchers: list[tuple[MasterRow, re.Pattern[str]]],
) -> _PropertyMention:
    line_norm = _MatchLine.of(norm).norm
    rows: list[MasterRow] = []
    for row, pattern in matchers:
        if row not in rows and pattern.search(line_norm):
            rows.append(row)
    ids = _property_keys(master, rows)
    unknown: set[str] = set()
    for found in _ID_DECLARATION_RE.finditer(norm):
        value = _norm_table_key("key_id", found.group("val"))
        if value and value not in known_ids:
            unknown.add(value)
    if shape is not None:
        for found in shape.finditer(norm):
            value = _norm_table_key("key_id", found.group(0))
            if value and value not in known_ids:
                unknown.add(value)
    return _PropertyMention(frozenset(ids), frozenset(unknown))


@dataclass(frozen=True, slots=True)
class _Clause:
    """会議メモの 1 発言（物件・住戸・項目の組）。`change` / `pending` は文全体の変更・未反映の語。

    `cleaned` は変更の対象ではない記載（価格は据え置き・販売中の704号室・内覧のキャンセル）を除いた発言、
    `non_ledger_only` は台帳と無関係な予定（内覧・見学・会議のキャンセル等）だけの発言か。`subject_norm` は変更しない・
    対象外の括弧書き（P-001は変更なし）を除いた NFKC 正規化済みの発言（金額・住戸・物件の抽出に使う）、`change_mode` は
    変更を打ち消す・見送る発言（reject: 販売再開しない・値下げは見送り）か現状を維持する発言（keep: 据え置き・変更なし）か。
    """

    text: str
    units: tuple[str, ...]
    prop: _PropertyMention
    field_label: str
    families: frozenset[str]
    change: bool
    pending: bool
    cleaned: str = ""
    non_ledger_only: bool = False
    subject_norm: str = ""
    change_mode: ChangeMode = ""


@dataclass(slots=True)
class _Segment:
    """読点・接続語で区切った発言の一部。`norm` は変更しない・対象外の括弧書きを除いた NFKC 正規化済みのテキスト。

    `explicit_fields` は変更の対象と明示された項目（販売状況を・販売価格を 等）、`fields` は明示がなければ値から推定した項目。
    """

    text: str
    norm: str
    units: list[str]
    prop: _PropertyMention
    has_amount: bool
    own_field: bool
    explicit_fields: frozenset[str] = frozenset()
    fields: frozenset[str] = frozenset()

    @property
    def has_subject(self) -> bool:
        return bool(self.units or self.prop)


def _segment(
    master: ParsedMasterTable,
    text: str,
    shape: re.Pattern[str] | None,
    known_ids: set[str],
    matchers: list[tuple[MasterRow, re.Pattern[str]]],
    probe: PropertyProbe | None = None,
) -> _Segment:
    norm = _strip_excluded_notes(unicodedata.normalize("NFKC", text), probe)
    field_label = _statement_field(norm)[0]
    explicit = _explicit_fields(norm)
    return _Segment(
        text=text,
        norm=norm,
        units=_unit_mentions(norm),
        prop=_property_mention(master, norm, shape, known_ids, matchers),
        has_amount=bool(_AMOUNT_RE.search(norm)),
        own_field=field_label != "条件",
        explicit_fields=explicit,
        fields=explicit or (frozenset({field_label}) if field_label != "条件" else frozenset()),
    )


def _note_clauses(master: ParsedMasterTable, text: str) -> list[_Clause]:
    """会議メモを物件ID・住戸番号・項目の組ごとの発言へ分割する。

    - 行・文（句点等）で区切り、文の中は括弧の外の読点・カンマで区切る（「502号室を9,480万円、301号室を9,680万円に変更」は
      2 発言。数字の桁区切りのカンマ（全角の「８，６８０万円」も半角へそろえて同じ扱い）では区切らない）。読点のない
      「…9,480万円とし管理費を19,000円に変更」のような接続語（とし・および・かつ・ならびに 等）で項目を並べた区切りも項目ごとに分ける
    - 主語（住戸番号・物件）のない区切りは直前の発言の続き（「502号室の販売価格を、9,480万円へ見直す」）。ただし直前の発言に
      金額があり、区切り自身に項目と金額がある場合と、区切り自身が直前と別の項目の変更を明示する場合（「704号室の販売状況を
      販売中に変更、販売価格を7,680万円に変更」の後半。順序は問わない）は同じ住戸の別項目の発言
    - 金額・項目のない主語だけの区切りは次の発言と合わせる（「502号室、503号室を値下げ」）
    - 物件は発言自身の明記 → 同じ文の直前の発言 → 前の行・文で明記した物件（見出し等）の順に引き継ぐ。別の物件・住戸・項目を
      補足する変更なし・対象外の括弧書き（P-001は変更無し）と、変更しない・見送る発言の物件は合意の対象・引き継ぐ物件にしない
    - 発言自身の決議結果の括弧書き（「（却下）」「（延期）」「（否決）」）は括弧を除く前に判定し、打ち消し・見送りの発言にする。
      文末の提案全体の打ち消し（「…に変更、…に変更（却下）」「…（本件は否決）」）は文の全発言の決議結果とし、名詞化した提案を
      主題とする打ち消し（「…に変更し…に変更する案は否決」）は、項目ごとに分ける前の提案（主語を明記した発言から打ち消しの
      発言まで）の全項目の決議結果とする
    - 変更・合意・台帳未反映の語は文全体から判定し、項目は発言自身になければ同じ文の直前の発言から引き継ぐ
    """
    shape = _id_shape_pattern(master)
    matchers = _property_matchers(master)
    known_ids = {
        _norm_table_key("key_id", row.values[col])
        for table in (master, *master.detail_tables)
        for row in table.rows
        for col in table.column_indexes("key_id")
    } - {""}

    def _probe(value: str) -> frozenset[str]:
        mention = _property_mention(master, value, shape, known_ids, matchers)
        return mention.ids | frozenset(f"unknown:{item}" for item in mention.unknown)

    clauses: list[_Clause] = []
    context = _PropertyMention()
    for sentence in _split_statements(_normalize_numeric_text(text)):
        sentence_norm = unicodedata.normalize("NFKC", sentence)
        change = bool(_WORKIQ_CHANGE_RE.search(sentence_norm))
        pending = bool(_WORKIQ_PENDING_RE.search(sentence_norm))
        sentence_rejected = _trailing_bare_reject(_strip_excluded_notes(sentence_norm, _probe), _probe)
        groups: list[list[_Segment]] = []
        raw_parts = [
            item
            for part in _split_outside_brackets(sentence, _CLAUSE_SEPARATOR_CHARS, ascii_comma=True)
            for item in _split_item_conjunctions(part)
        ]
        for raw in raw_parts:
            segment = _segment(master, raw.strip(_BULLET_CHARS + " "), shape, known_ids, matchers, _probe)
            if not groups:
                groups.append([segment])
                continue
            current = groups[-1]
            current_subject = any(item.has_subject for item in current)
            current_amount = any(item.has_amount for item in current)
            current_field = any(item.own_field for item in current)
            current_fields = frozenset().union(*(item.fields for item in current))
            if segment.has_subject:
                # 変更しない・見送る主語（「402号室は据え置き」「402号室（対象外）」）は次の主語と合わせて列挙しない
                enumerating = (
                    current_subject
                    and not current_amount
                    and not current_field
                    and not any(_WORKIQ_NO_CHANGE_RE.search(item.norm) or _change_mode(item.norm, _probe) for item in current)
                )
                if enumerating:
                    current.append(segment)
                else:
                    groups.append([segment])
            elif (
                segment.explicit_fields
                and current_fields
                and not segment.explicit_fields <= current_fields
                and not _FROM_TO_TAIL_RE.search(current[-1].norm)
            ):
                # 同じ住戸の別項目の変更（販売状況の変更 + 販売価格の変更）は、順序によらず別の発言にする
                groups.append([segment])
            elif (
                current_amount
                and segment.has_amount
                and segment.own_field
                and not _FROM_TO_TAIL_RE.search(current[-1].norm)
            ):
                groups.append([segment])
            else:
                current.append(segment)
        sentence_prop = _PropertyMention()
        previous_units: tuple[str, ...] = ()
        previous_field: tuple[str, frozenset[str]] = ("条件", frozenset())
        # 提案全体の打ち消し（「…に変更し…に変更する案は否決」「…に変更し…に変更（本件は否決）」）は、項目ごとに分けた発言の
        # うち、その提案の主語（住戸・物件）を明記した発言から打ち消しの発言までの全項目に適用する（別の住戸・物件を主語とする
        # 前の発言（「402号室（対象外）、502号室を…」）には波及させない）
        rejected_groups: set[int] = set()
        for position, group in enumerate(groups):
            group_norm = _strip_excluded_notes(unicodedata.normalize("NFKC", "、".join(item.text for item in group)), _probe)
            if not _proposal_rejected(group_norm, _probe):
                continue
            first = position
            while first > 0 and not any(item.has_subject for item in groups[first]):
                first -= 1
            rejected_groups.update(range(first, position + 1))
        for position, group in enumerate(groups):
            joined = "、".join(item.text for item in group)
            norm = _strip_excluded_notes(unicodedata.normalize("NFKC", joined), _probe)
            change_mode: ChangeMode = (
                "reject" if sentence_rejected or position in rejected_groups else _change_mode(norm, _probe)
            )
            own_units = tuple(dict.fromkeys(unit for item in group for unit in item.units))
            own_prop = _PropertyMention(
                frozenset().union(*(item.prop.ids for item in group)),
                frozenset().union(*(item.prop.unknown for item in group)),
            )
            # 主語（住戸・物件）のない発言だけが直前の発言の住戸を引き継ぐ（物件だけの発言は住戸を引き継がない）
            units = own_units or (() if own_prop else previous_units)
            if own_prop and not change_mode:
                # 変更しない・見送る発言の物件（「P-001は変更なし」）は、後続の発言へ引き継ぐ物件にしない
                sentence_prop = own_prop
            prop = own_prop or sentence_prop or context
            subject = _clause_subject(norm)
            label, families = subject.field_label, subject.families
            if label == "条件":
                label, families = previous_field
            clauses.append(
                _Clause(
                    joined, units, prop, label, families, change, pending, subject.cleaned, subject.non_ledger_only,
                    subject_norm=norm, change_mode=change_mode,
                )
            )
            previous_units = units
            previous_field = (label, families)
        if sentence_prop:
            context = sentence_prop
    return clauses[:400]


def _unit_rows(
    master: ParsedMasterTable, unit: str, property_keys: set[str], resolver: _PropertyKeyResolver
) -> tuple[ParsedMasterTable | None, list[MasterRow]]:
    """住戸番号に一致する明細行を主テーブル・明細シートから探す（物件が分かれば、その物件の明細行だけに絞り込む）。

    物件の絞り込みは主テーブルの物件ID ⇔ 物件名の対応を使うため、物件ID 列のない明細シート（物件名・住戸番号）でも
    「P-004 の 502 号室」を P-004 の物件名の行だけに絞り込む（別物件の同じ住戸番号を候補に含めない）。
    """
    best: tuple[ParsedMasterTable | None, list[MasterRow]] = (None, [])
    for table in (master, *master.detail_tables):
        cols = table.column_indexes("key_unit")
        if not cols:
            continue
        rows = [row for row in table.rows if any(_norm_table_key("key_unit", row.values[col]) == unit for col in cols)]
        if property_keys and resolver.has_property_columns(table):
            rows = [row for row in rows if resolver.keys(table, [row]) & property_keys]
        if rows and (best[0] is None or len(rows) < len(best[1])):
            best = (table, rows)
    return best


class _DocPropertyContext:
    """原稿の行・表の行が明記する物件（正本の物件ID 等へ正規化）と、表・記載が属するブロックの物件を引く文脈。

    明記した物件は正本の物件ID（物件ID 列のない正本は `name:` 付きの物件名）、正本にない識別子は `unknown:` 付きで返す。
    """

    def __init__(self, master: ParsedMasterTable, doc_lines: list[str]) -> None:
        self.master = master
        self.doc_lines = doc_lines
        self.tables = _parse_document_tables(doc_lines)
        self.table_lines: frozenset[int] = frozenset().union(*(table.line_indexes for table in self.tables))
        self._shape = _id_shape_pattern(master)
        self._matchers = _property_matchers(master)
        self._known_ids = {
            _norm_table_key("key_id", row.values[col])
            for table in (master, *master.detail_tables)
            for row in table.rows
            for col in table.column_indexes("key_id")
        } - {""}
        self._line_cache: dict[int, frozenset[str]] = {}

    def text_properties(self, text: str) -> frozenset[str]:
        mention = _property_mention(
            self.master, unicodedata.normalize("NFKC", text), self._shape, self._known_ids, self._matchers
        )
        return frozenset(mention.ids) | frozenset(f"unknown:{value}" for value in mention.unknown)

    def line_properties(self, idx: int) -> frozenset[str]:
        if idx not in self._line_cache:
            self._line_cache[idx] = self.text_properties(self.doc_lines[idx])
        return self._line_cache[idx]

    def block_properties(self, idx: int) -> frozenset[str]:
        """行 `idx` より前（表の行を除く）で最後に物件を明記した行の物件（ブロックの物件。明記がなければ空）。"""
        for line_idx in range(idx - 1, -1, -1):
            if line_idx in self.table_lines:
                continue
            found = self.line_properties(line_idx)
            if found:
                return found
        return frozenset()

    def row_properties(self, table: DocumentTable, row: DocumentTableRow) -> frozenset[str]:
        """表の行自身の物件ID・物件名のセルが示す物件（正本にない値は `unknown:` 付き）。"""
        tokens: set[str] = set()
        for kind in ("key_id", "key_name"):
            for col in table.column_indexes(kind):  # type: ignore[arg-type]
                cell = row.cell(col)
                if cell is None or not cell.text.strip():
                    continue
                found = self.text_properties(cell.text)
                tokens |= found or {f"unknown:{_norm_table_key(kind, cell.text)}"}
        return frozenset(tokens)

    def table_block_properties(self, table: DocumentTable) -> frozenset[str]:
        start = min(table.line_indexes | table.title_line_indexes)
        for line_idx in sorted(table.title_line_indexes):
            found = self.line_properties(line_idx)
            if found:
                return found
        return self.block_properties(start)


def _properties_allowed(found: frozenset[str], wanted: frozenset[str]) -> bool | None:
    """明記した物件が対象の物件か（明記がなければ None。対象の物件が不明なら常に許可）。"""
    if not wanted:
        return True
    if not found:
        return None
    return bool(found & wanted)


def _anchor_in_document(
    ctx: _DocPropertyContext, unit: str | None, field_label: str, property_keys: frozenset[str] = frozenset()
) -> tuple[int | None, int | None, int | None, str]:
    """原稿で矛盾の対象（住戸の表のセル・住戸番号の記載・項目の金額）の位置を探す（見つからなければ文書全体）。

    対象の物件（`property_keys`）が分かる場合は、表の行自身（物件ID・物件名の列）または記載が属するブロック（表のタイトル行・
    直前に物件を明記した行）がその物件の行だけを選び、別の物件ID を明記した行（P-004 の合意に対する P-001 の 502 号室）は
    決して選ばない。
    """
    doc_lines = ctx.doc_lines
    category = _LABEL_CATEGORIES.get(field_label, "")
    if unit:
        for table in ctx.tables:
            key_cols = table.column_indexes("key_unit")
            if not key_cols:
                continue
            table_props: frozenset[str] | None = None
            for row in table.rows:
                if not any((cell := row.cell(col)) is not None and _norm_table_key("key_unit", cell.text) == unit for col in key_cols):
                    continue
                allowed = _properties_allowed(ctx.row_properties(table, row), property_keys)
                if allowed is None:
                    if table_props is None:
                        table_props = ctx.table_block_properties(table)
                    allowed = _properties_allowed(table_props, property_keys) is not False
                if not allowed:
                    continue
                target = next(
                    (
                        row.cell(col)
                        for kind in ("price", "availability")
                        for col in table.column_indexes(kind)  # type: ignore[arg-type]
                        if category and _column_category(table, col) == category
                    ),
                    None,
                ) or row.cell(key_cols[0])
                if target is not None:
                    return target.line_idx + 1, target.start_char, target.end_char, target.text
        for idx, line in enumerate(doc_lines):
            match_line = _MatchLine.of(line)
            for found in _WORKIQ_UNIT_RE.finditer(match_line.norm):
                raw = found.group("u1") or found.group("u2") or found.group("u3") or ""
                if _norm_table_key("key_unit", raw) != unit or not _line_in_property(ctx, idx, property_keys):
                    continue
                start, end = match_line.span(*found.span())
                return idx + 1, start, end, line[start:end]
    elif field_label != "条件":
        label_re = re.compile(re.escape(field_label) + r"\s*[:：]?\s*(?:月額)?\s*")
        for idx, line in enumerate(doc_lines):
            match_line = _MatchLine.of(line)
            for found in label_re.finditer(match_line.norm):
                amount = _AMOUNT_RE.match(match_line.norm, found.end())
                if amount is not None and _line_in_property(ctx, idx, property_keys):
                    start, end = match_line.span(*amount.span())
                    return idx + 1, start, end, line[start:end]
    return None, None, None, ""


def _line_in_property(ctx: _DocPropertyContext, idx: int, property_keys: frozenset[str]) -> bool:
    """散文の行が対象の物件の記載か（行自身の明記 → 属するブロックの明記の順に判定。明記がなければ対象とみなす）。"""
    allowed = _properties_allowed(ctx.line_properties(idx), property_keys)
    if allowed is None:
        allowed = _properties_allowed(ctx.block_properties(idx), property_keys) is not False
    return allowed


def _unit_amounts(norm: str, units: tuple[str, ...], families: frozenset[str]) -> list[tuple[str | None, tuple[int, str] | None, str]]:
    """発言の住戸と合意金額の組（住戸, 金額, 対応付けできない理由）。

    住戸が 1 つなら最後の金額（「9,680万円から9,480万円へ」は変更後）、複数の住戸に金額が 1 つ以下なら各住戸に同じ金額、
    住戸と金額が同数で「から」「→」がなければ順に対応付け、それ以外は対応付けできないため金額なし（確認専用）にする。
    """
    amounts = [parsed for found in _AMOUNT_RE.finditer(norm) if (parsed := _amount_from_match(found))] if families else []
    if len(units) <= 1:
        return [(units[0] if units else None, amounts[-1] if amounts else None, "")]
    if len(amounts) <= 1:
        return [(unit, amounts[0] if amounts else None, "") for unit in units]
    if len(amounts) == len(units) and not _FROM_TO_RE.search(norm):
        return list(zip(units, amounts, [""] * len(units), strict=True))
    return [(unit, None, "会議で言及された複数の住戸と金額の対応を特定できません") for unit in units]


def _representative_parent_price(
    master: ParsedMasterTable,
    table: ParsedMasterTable,
    row: MasterRow,
    unit: str,
    family: str,
    resolver: _PropertyKeyResolver,
) -> tuple[MasterRow, _PriceColumn] | None:
    """住戸明細の行（`unit`）を代表住戸とする親テーブル（物件マスタ）の行と、同じ種類の価格列（代表住戸の列がなければ None）。"""
    if table is master or not master.column_indexes("representative_unit"):
        return None
    keys = resolver.keys(table, [row])
    for parent_row in master.rows:
        if not _property_keys(master, [parent_row]) & keys or unit not in (_representative_units(master, parent_row) or ()):
            continue
        columns = [column for column in _price_columns(master, parent_row) if column.family == family]
        if columns:
            return parent_row, columns[0]
    return None


def _evaluate_clause(
    master: ParsedMasterTable,
    clause: _Clause,
    source: WorkIqInputSource,
    doc_ctx: _DocPropertyContext,
    document_parent_ids: set[str],
    resolver: _PropertyKeyResolver,
) -> list[WorkIqConflict | str]:
    """会議・メールの 1 発言を正本台帳と照合する（矛盾は WorkIqConflict、反映済みは発言、対象外は空リスト）。

    発言の物件（明記・引き継ぎ）が原稿の対象物件と異なる場合（`P-004` の 502 号室の合意を `P-001` の原稿で評価する等）・
    正本にない物件ID だけを明記した場合は対象外とし、原稿の物件の同じ住戸番号へ決して帰属させない。原稿の物件と別の物件を
    併記していて帰属先を特定できない場合は、置換案も正本セルもない確認専用の矛盾にする。矛盾には公開保留の照合キー
    （物件ID・住戸番号・業務項目カテゴリ）を付け、原稿の位置は対象の物件の行（表の行・ブロック）だけから選ぶ。
    台帳と無関係な予定（内覧・会議のキャンセル等）だけの発言と、変更を打ち消す・見送る発言（販売再開しない・値下げは見送り）は
    対象外。現状維持の発言（据え置き・変更なし）は金額を明記した価格だけを照合する。発言の物件が複数あり帰属先を 1 つに
    特定できない場合（正本にない物件ID の併記「P-004とP-999」を含め、正本の物件キーへ絞り込む前の明記で数える）は、原稿の
    対象物件の有無によらず置換案も正本セルもない確認専用の矛盾（`ambiguous_property`）にする（どの指摘も公開保留しない）。
    住戸明細へ反映済みの価格の合意でも、その住戸を代表住戸とする親テーブルの代表価格が未反映なら代表価格のセルの
    矛盾にする（反映済みの住戸には表示しない照合キーを残す）。
    """
    if not (clause.pending or clause.change) or clause.non_ledger_only or clause.change_mode == "reject":
        return []
    norm = clause.subject_norm or unicodedata.normalize("NFKC", clause.text)
    cleaned = clause.cleaned or norm
    if clause.change_mode == "keep" and ("availability" in clause.families or not _AMOUNT_RE.search(cleaned)):
        # 現状維持の発言（据え置き・変更なし・販売中を継続）: 金額を明記した価格だけを台帳と照合し、販売状況の維持は
        # 変更の合意として扱わない（おとり広告の公開阻止を解除しない）
        return []
    if _WORKIQ_NO_CHANGE_RE.search(cleaned) and not _AMOUNT_RE.search(cleaned) and not _WORKIQ_PENDING_RE.search(cleaned):
        # 「502号室は据え置き、301号室を…に変更」の前半: 金額のない据え置きの発言は台帳と矛盾しない
        return []
    prop = clause.prop
    units = clause.units
    if not units and not prop.ids:
        return []
    statement = sanitize_xml_text(clause.text)[:200]
    ambiguous_reason = ""
    if prop.ids or prop.unknown:
        if prop.unknown and not prop.ids:
            return []
        if document_parent_ids and not (prop.ids & document_parent_ids):
            return []
        if len(prop.ids) > 1 or prop.unknown:
            ambiguous_reason = "会議で言及された物件が複数あり、合意の帰属先の物件を特定できません"
        property_keys = set(prop.ids & document_parent_ids) if document_parent_ids else set(prop.ids)
    else:
        property_keys = set(document_parent_ids)
    record_rows = [row for row in master.rows if _property_keys(master, [row]) & property_keys] if prop.ids else []
    clause_category = _LABEL_CATEGORIES.get(clause.field_label, "")
    outcomes: list[WorkIqConflict | str] = []
    for unit, parsed_amount, pairing_reason in _unit_amounts(norm, units, clause.families):
        agreed_value = _format_yen(*parsed_amount) if parsed_amount else ""
        table: ParsedMasterTable | None
        if unit is not None:
            table, rows = _unit_rows(master, unit, property_keys, resolver)
        else:
            table, rows = master, record_rows
        # 合意の対象の物件（一致した正本の行の物件を主テーブルの物件キーへそろえる。複数行に一致する場合はその全候補）。
        # 原稿の位置と公開保留の照合に使う
        if ambiguous_reason:
            target_keys = frozenset(prop.ids)
        else:
            target_keys = frozenset(resolver.keys(table, rows) if table is not None and rows else ()) or frozenset(property_keys)
        line_number, match_start, match_end, excerpt = _anchor_in_document(doc_ctx, unit, clause.field_label, target_keys)
        record_label = f"住戸 {unit}" if unit else ""

        def _conflict(
            reason: str,
            *,
            row: MasterRow | None = None,
            column_label: str = "",
            master_value: str = "",
            cell_ref: str = "",
            raw_value: str = "",
            raw_kind: str = "",
            category: str = clause_category,
            table: ParsedMasterTable | None = table,
            record_label: str = record_label,
            agreed_value: str = agreed_value,
            target_keys: frozenset[str] = target_keys,
            unit_no: str = unit or "",
            anchor: tuple[int | None, int | None, int | None, str] = (line_number, match_start, match_end, excerpt),
        ) -> WorkIqConflict:
            key = _record_key(table, row) if table is not None and row is not None else record_label
            return WorkIqConflict(
                source=source,
                statement=statement,
                record_key=key or record_label,
                field_label=column_label or clause.field_label,
                agreed_value=agreed_value,
                master_value=master_value,
                # 正本セルを引用する場合は、セルを持つ表（明細テーブル Fabric:re_unit 等）のファイル名を引用する
                master_filename=table.filename if table is not None and cell_ref else master.filename,
                master_sheet=table.sheet_name if table is not None else master.sheet_name,
                master_cell_ref=cell_ref,
                reason=reason,
                line_number=anchor[0],
                match_start=anchor[1],
                match_end=anchor[2],
                original_excerpt=anchor[3],
                master_raw_value=raw_value,
                master_source=(table.source if table is not None else master.source) if cell_ref else "",
                property_keys=tuple(sorted(target_keys)),
                unit_no=unit_no,
                field_kind=category,
                master_kind=raw_kind,
                ambiguous_property=bool(ambiguous_reason),
            )

        if ambiguous_reason:
            outcomes.append(_conflict(ambiguous_reason, table=None))
            continue
        if table is None or not rows:
            outcomes.append(_conflict("会議で言及された住戸がマスターに見つかりません"))
            continue
        if len(rows) > 1:
            outcomes.append(_conflict(f"会議で言及された住戸に一致するマスターの行が {len(rows)} 件あり特定できません"))
            continue
        row = rows[0]
        if "availability" in clause.families:
            outcomes.append(_status_outcome(clause, cleaned, statement, table, row, _conflict))
            continue
        columns = [column for column in _price_columns(table, row) if column.family in clause.families] if clause.families else []
        if not columns:
            outcomes.append(_conflict("会議で合意した条件をマスターの値と照合できません（マスターへの反映待ちの可能性）", row=row))
            continue
        column = next((item for item in columns if item.label == clause.field_label), columns[0])
        master_display = _format_yen(column.expected, "man")
        cell_ref = row.cell_refs[column.col]
        label = _price_column_label(column)
        cell_details = {
            "row": row, "column_label": label, "master_value": master_display, "cell_ref": cell_ref,
            "raw_value": row.raw_value(column.col), "raw_kind": row.raw_kind(column.col),
            "category": _column_category(table, column.col),
        }
        if parsed_amount is None:
            reason = pairing_reason or ("マスターへの反映待ち・未反映と記載されています" if clause.pending else "合意内容の金額を確認できません")
            outcomes.append(_conflict(reason, **cell_details))
            continue
        if parsed_amount[0] != column.expected:
            outcomes.append(_conflict(f"会議合意 {agreed_value} がマスター {master_display} へ未反映", **cell_details))
            continue
        if unit is None or table is master:
            outcomes.append(statement)
            continue
        # 住戸明細へ反映済み: 親テーブルの代表価格の旧値へ戻す置換案を無効化する照合キー（指摘としては表示しない）
        outcomes.append(
            dataclass_replace(_conflict("住戸明細へ反映済みの会議合意", category=cell_details["category"]), hold_only=True)
        )
        parent = _representative_parent_price(master, table, row, unit, column.family, resolver)
        if parent is None or parent[1].expected == parsed_amount[0]:
            outcomes.append(statement)
            continue
        parent_row, parent_column = parent
        parent_display = _format_yen(parent_column.expected, "man")
        prose_anchor = _anchor_in_document(doc_ctx, None, clause.field_label, target_keys)
        outcomes.append(
            _conflict(
                f"会議合意 {agreed_value} は住戸明細（{table.sheet_name}）へ反映済みですが、{master.sheet_name} の代表価格"
                f"（代表住戸 {unit}）{parent_display} が未反映",
                table=master,
                row=parent_row,
                column_label=_price_column_label(parent_column),
                master_value=parent_display,
                cell_ref=parent_row.cell_refs[parent_column.col],
                raw_value=parent_row.raw_value(parent_column.col),
                raw_kind=parent_row.raw_kind(parent_column.col),
                category=_column_category(master, parent_column.col),
                unit_no="",
                anchor=prose_anchor if prose_anchor[0] is not None else (line_number, match_start, match_end, excerpt),
            )
        )
    return outcomes


def _status_outcome(
    clause: _Clause,
    norm: str,
    statement: str,
    table: ParsedMasterTable,
    row: MasterRow,
    conflict: Callable[..., WorkIqConflict],
) -> WorkIqConflict | str:
    """販売状況（成約・販売中 等）の合意を正本の販売状況セルと照合する（一致は反映済み、それ以外は販売状況セルの矛盾）。"""
    cols = table.column_indexes("availability")
    if not cols:
        return conflict("会議で合意した販売状況をマスターの値と照合できません（マスターへの反映待ちの可能性）", row=row)
    col = cols[0]
    master_value = row.values[col].strip()
    details = {
        "row": row, "column_label": _header_label(table.headers[col]) or "販売状況", "master_value": master_value,
        "cell_ref": row.cell_refs[col], "raw_value": row.raw_value(col), "raw_kind": row.raw_kind(col), "category": "販売状況",
    }
    agreed = _agreed_status(norm)
    if agreed is None:
        reason = "マスターへの反映待ち・未反映と記載されています" if clause.pending else "合意内容の販売状況を確認できません"
        return conflict(reason, agreed_value="", **details)
    if _same_status(agreed, master_value):
        return statement
    return conflict(
        f"会議合意の販売状況「{agreed[0]}」がマスター「{master_value}」へ未反映", agreed_value=agreed[0], **details
    )


def _document_parent_ids(master: ParsedMasterTable, document: str) -> set[str]:
    rows = _mentioned_rows(master, document) if document else []
    ids = {_norm_table_key("key_id", row.values[col]) for row in rows for col in master.column_indexes("key_id")} - {""}
    return ids if len(ids) == 1 else set()


def _work_iq_query(master: ParsedMasterTable | None, document: str) -> str:
    """ライブ Work IQ へ送る質問（正本の物件 ID・物件名だけを使い、原稿本文は含めない）。"""
    keys: list[str] = []
    if master is not None:
        rows = _mentioned_rows(master, document) if document else []
        for row in (rows or list(master.rows))[:5]:
            key = _record_key(master, row)
            if key and key not in keys:
                keys.append(key)
    subject = "・".join(keys) if keys else "対象物件"
    return (
        f"物件 {subject} について、直近の会議・メール・Teams で合意した販売価格の変更・管理費や修繕積立金の改定・条件変更のうち、"
        "物件台帳へ未反映（反映待ち）のものを、住戸番号・項目・変更後の金額つきで箇条書きにしてください。"
    )[:500]


async def evaluate_work_iq_conflicts(
    master: ParsedMasterTable | None,
    *,
    document: str = "",
    work_iq_brief: str | None = None,
    meeting_context_text: str | None = None,
    access_token: str | None = None,
    brief_fetcher: BriefFetcher | None = None,
) -> WorkIqConflictResult:
    """会議・メールの合意と正本台帳の矛盾を検知する（矛盾は自動修正せず公開保留の要確認にする）。

    入力経路を正直に区別する。
    1. ライブ Work IQ（`work_iq_brief`、または `access_token`（Entra サインイン済み・OBO）で取得した brief）→ `source="work_iq"`
    2. デモ検証用の添付会議メモ（`meeting_context_text`）→ `source="work_iq_demo_note"`（ライブ Work IQ と偽装しない）
    会議録・メールに住戸番号（502 号室 等）・物件（P-001 等）の価格変更・管理費改定・条件変更（台帳反映待ち／未反映）が
    あり、正本台帳の値と食い違う・照合できない場合は `WORKIQ-MASTER-CONFLICT`（置換案 None・decision_bucket=needs_review）。
    """
    from src.middleware import check_tool_response

    if master is None:
        return WorkIqConflictResult(source="none", state="unused", note="マスターが未添付のため Work IQ の矛盾検知は行っていません")
    sent: list[str] = []
    notes: list[str] = []
    inputs: list[tuple[WorkIqInputSource, str]] = []
    live_failed = False
    live_outcome: Literal["not_requested", "completed", "completed_empty", "failed"] = "not_requested"
    live_text = work_iq_brief
    if live_text is not None:
        live_outcome = "completed" if live_text.strip() else "completed_empty"
    if live_text is None and access_token:
        query = _work_iq_query(master, document)
        sent.append(f"Work IQ（Microsoft Graph Copilot Chat）: {query}")
        if brief_fetcher is None:
            from src.work_iq_context import generate_workplace_context_brief

            brief_fetcher = generate_workplace_context_brief  # type: ignore[assignment]
        try:
            response = await brief_fetcher(query, list(WORKIQ_SOURCE_SCOPE), access_token)  # type: ignore[misc]
        except (OSError, ValueError, RuntimeError) as exc:
            response = {"status": f"error:{exc.__class__.__name__}"}
        status = str(response.get("status") or "unavailable")
        brief = str(response.get("brief_summary") or "").strip()
        if status == "completed" and brief:
            live_text = brief
            live_outcome = "completed"
        elif status == "completed":
            # 空の構造化応答（関連する会議・メールなし）は根拠として扱わない（grounded にも取得失敗にもしない）
            live_outcome = "completed_empty"
            notes.append("ライブ Work IQ に該当する会議・メールの合意はありませんでした（空の応答）")
        else:
            live_failed = True
            live_outcome = "failed"
            notes.append(f"ライブ Work IQ を取得できませんでした（{status[:40]}）")
    if live_text is not None and live_text.strip():
        inputs.append(("work_iq", live_text))
    if meeting_context_text is not None and meeting_context_text.strip():
        inputs.append(("work_iq_demo_note", meeting_context_text))

    doc_lines = document.splitlines()
    doc_ctx = _DocPropertyContext(master, doc_lines)
    parent_ids = _document_parent_ids(master, document)
    resolver = _PropertyKeyResolver(master)
    conflicts: list[WorkIqConflict] = []
    implicit_holds: list[WorkIqConflict] = []
    reflected: list[str] = []
    evaluated: list[WorkIqInputSource] = []
    for source, raw_text in inputs:
        text = sanitize_xml_text(raw_text)[:WORKIQ_MAX_INPUT_CHARS]
        guard = await check_tool_response(text)
        if not guard.is_safe:
            notes.append(f"{_WORKIQ_SOURCE_LABELS[source]}に指示上書きの疑いがあるため評価を中止しました")
            continue
        evaluated.append(source)
        for clause in _note_clauses(master, text):
            for outcome in _evaluate_clause(master, clause, source, doc_ctx, parent_ids, resolver):
                if isinstance(outcome, WorkIqConflict):
                    (implicit_holds if outcome.hold_only else conflicts).append(outcome)
                else:
                    reflected.append(outcome)

    if "work_iq" in evaluated:
        source_value: Literal["work_iq", "work_iq_demo_note", "none"] = "work_iq"
        state: WorkIqState = "grounded"
    elif "work_iq_demo_note" in evaluated:
        source_value, state = "work_iq_demo_note", "demo_note"
        notes.append("デモ検証用の添付会議メモで評価しました（ライブ Work IQ ではありません）")
    else:
        source_value, state = "none", "unavailable" if live_failed else "unused"
        if not notes:
            notes.append("会議・メールの入力がないため Work IQ の矛盾検知は行っていません")
    if evaluated:
        notes.insert(0, f"会議合意とマスターの矛盾 {len(conflicts)} 件（自動修正せず公開保留）")
    return WorkIqConflictResult(
        source=source_value,
        state=state,
        conflicts=conflicts,
        reflected_statements=reflected,
        sent_queries=sent,
        note=" / ".join(notes)[:400],
        implicit_holds=implicit_holds,
        live_outcome=live_outcome,
    )


# ---------------------------------------------------------------------------
# Web IQ / e-Gov: 外部へ送信したクエリの開示（原稿本文は送信しない）
# ---------------------------------------------------------------------------

_DOCUMENT_LEAK_MIN_CHARS = 12


@dataclass(slots=True)
class ExternalQueryDisclosure:
    """外部（e-Gov 法令 API・Web IQ）へ送信する／したクエリの開示（法令 ID と一般規制カテゴリ名のみ）。"""

    sent_queries: list[str] = field(default_factory=list)
    egov_law_ids: list[str] = field(default_factory=list)
    web_iq_topics: list[str] = field(default_factory=list)
    document_text_sent: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "sent_queries": list(self.sent_queries),
            "egov_law_ids": list(self.egov_law_ids),
            "web_iq_topics": list(self.web_iq_topics),
            "document_text_sent": self.document_text_sent,
            "note": self.note,
        }


def _contains_document_text(queries: Iterable[str], document: str) -> bool:
    """送信クエリに原稿の行（12 文字以上）がそのまま含まれていないかを検査する。"""
    haystacks = [_norm_term(query) for query in queries]
    for line in (document or "").splitlines():
        needle = _norm_term(line)
        if len(needle) >= _DOCUMENT_LEAK_MIN_CHARS and any(needle in haystack for haystack in haystacks):
            return True
    return False


def build_external_query_disclosure(
    findings: Iterable[Any],
    *,
    pack: Any = None,
    pack_name: str = "",
    allowed_categories: Collection[str] | None = None,
    document: str = "",
    include_egov: bool = True,
    include_web_iq: bool = True,
) -> ExternalQueryDisclosure:
    """外部へ送信するクエリ（e-Gov は Pack ルール由来の引用から抽出した許可リスト内の法令 ID、Web IQ は Pack 定義の
    一般規制カテゴリ名）を構造化して返す。原稿本文・持ち込み規程・AI 生成の引用は使わない。

    `document` を渡すと、送信クエリに原稿の行が含まれていないかを実行時に検査し `document_text_sent` に記録する。
    """
    from src.egov_law_client import (
        ALLOWED_LAW_IDS,
        EGOV_API_BASE_URL,
        EGOV_ELIGIBLE_EVIDENCE_SOURCES,
        MAX_LAWS_PER_REVIEW,
        extract_statutory_citation_targets,
    )

    items = list(findings)
    queries: list[str] = []
    law_ids: list[str] = []
    if include_egov:
        primary: list[str] = []
        secondary: list[str] = []
        for finding in items:
            if _text_field(finding, "evidence_source") not in EGOV_ELIGIBLE_EVIDENCE_SOURCES:
                continue
            targets = extract_statutory_citation_targets(_text_field(finding, "evidence_citation"))
            if targets:
                primary.append(targets[0][0])
                secondary.extend(law_id for law_id, _ in targets[1:])
        for law_id in (*primary, *secondary):
            if law_id not in law_ids and len(law_ids) < MAX_LAWS_PER_REVIEW:
                law_ids.append(law_id)
        queries.extend(
            f"e-Gov 法令 API v2: GET {EGOV_API_BASE_URL}{law_id}（{ALLOWED_LAW_IDS[law_id].short_name}）" for law_id in law_ids
        )
    topics: list[str] = []
    if include_web_iq:
        allowed = set(allowed_categories or ())
        if pack is not None:
            allowed |= {rule.category for rule in getattr(pack, "rules", ())}
            allowed |= {item.category for item in getattr(pack, "required_items", ())}
        for finding in items:
            category = _text_field(finding, "category")
            if category in allowed and category not in topics:
                topics.append(category)
            if len(topics) >= 3:
                break
        domain = pack_name or (str(getattr(pack, "name", "") or "") if pack is not None else "")
        if not topics and pack is not None:
            topics = [str(getattr(pack, "short_name", "") or domain)]
        if domain or topics:
            queries.append(f"Web IQ（Foundry Web Search）: 対象領域={domain} / 確認トピック={' / '.join(topics)}")
    leaked = _contains_document_text(queries, document)
    note = (
        "【要確認】送信クエリに原稿の記載が含まれています"
        if leaked
        else "原稿本文は 1 文字も送信していません（送信したのは法令 ID と一般規制カテゴリ名のみ）"
    )
    return ExternalQueryDisclosure(
        sent_queries=queries, egov_law_ids=law_ids, web_iq_topics=topics, document_text_sent=leaked, note=note
    )


__all__ = [
    "BLOCKING_MASTER_RULES",
    "DECISION_BUCKET_LABELS",
    "DECISION_BUCKET_ORDER",
    "DEFAULT_IQ_LAYER_MODE",
    "FOUNDRY_IQ_INDEX_NAME",
    "IQ_LAYER_ORDER",
    "WORKIQ_CONFLICT_RULE_ID",
    "WORKIQ_CONFLICT_TITLE",
    "WORKIQ_HOLD_TITLE_PREFIX",
    "DecisionBucket",
    "ExternalQueryDisclosure",
    "FabricMasterResult",
    "FoundryIqCitation",
    "FoundryIqSearchResult",
    "IqLayerMode",
    "IqLayerStatus",
    "WorkIqConflict",
    "WorkIqConflictResult",
    "build_external_query_disclosure",
    "build_foundry_iq_query",
    "classify_decision_bucket",
    "decision_bucket_counts",
    "enabled_iq_layers",
    "evaluate_work_iq_conflicts",
    "fetch_fabric_master_table",
    "foundry_iq_terms_for_findings",
    "hold_master_replacements_for_work_iq",
    "is_iq_layer_enabled",
    "normalize_iq_layer_mode",
    "search_foundry_iq_regulations",
    "sort_findings_by_decision_priority",
    "summarize_iq_layers",
    "with_decision_bucket",
]
