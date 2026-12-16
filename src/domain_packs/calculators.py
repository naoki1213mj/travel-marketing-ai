"""Domain Pack 固有の決定的計算チェック（徒歩所要時間・坪換算など）。

正規表現ルールでは表現できない「数値同士の整合性」を純粋関数で検算する。
戻り値の CalculatedFindingSpec は `src/workbench.py` 側で ReviewFinding へ変換される。
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field


class CalculatedFindingSpec(BaseModel):
    """計算チェックで検出した 1 件の指摘（行番号・文字範囲は原稿行に対して厳密）。"""

    rule_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=64)
    severity: Literal["high", "medium", "low"]
    title: str = Field(..., min_length=1, max_length=160)
    line_number: int = Field(..., ge=1)
    match_start: int = Field(..., ge=0)
    match_end: int = Field(..., ge=0)
    original_excerpt: str
    issue: str
    citation: str
    suggested_replacement: str | None = None
    suggested_guidance: str
    requires_evidence: bool = True


# ---------------------------------------------------------------------------
# 不動産: 徒歩所要時間（道路距離 80m = 1 分、1 分未満切り上げ）
# ---------------------------------------------------------------------------

_WALK_METERS_PER_MINUTE = 80
_MIN_WALK_DISTANCE_M = 10
_MAX_WALK_DISTANCE_M = 20_000
_MAX_EXPLICIT_DISTANCE_GAP = 40
_MAX_ADJACENT_GAP = 4

_WALK_RE = re.compile(r"徒歩\s*(?:約\s*)?(\d{1,3})\s*分")
# m2 / m² / mm / km 等を道路距離と誤読しないよう、数値の直前と単位の直後を厳密に制限する。
# 「直線距離」は道路距離ではないため別ラベルとして捕捉し（「距離」への部分一致を防ぐ）、
# 「道路距離：640m」「道路距離 約640m」のようなコロン・概数表記も同じ距離表記として扱う。
_DISTANCE_RE = re.compile(
    r"(?:(?P<prefix>道路距離|直線距離|距離)\s*[:：]?\s*)?(?P<approx>(?:約|およそ)\s*)?(?<![\d.,．，])"
    r"(?P<num>\d{1,3}(?:[,，]\d{3})+|\d{2,5})(?![\d.,．，])\s*"
    r"(?:m|ｍ|メートル)(?![2²２A-Za-zＡ-Ｚａ-ｚ])"
)
_ROAD_DISTANCE_PREFIXES = frozenset({"道路距離", "距離"})
_STRAIGHT_DISTANCE_PREFIX = "直線距離"
_ADJACENT_SEPARATOR_RE = re.compile(r"^[\s　（）()［］\[\]・、,，／/:：\-－–—~〜]*$")
_CLOSING_BRACKETS = ("）", ")", "］", "]", "」", "』")
# 文・条項の強い区切り（これを跨ぐ徒歩表記と距離表記は別の記載とみなす）
_STRONG_CLAUSE_SEPARATOR_RE = re.compile(r"[。；;]")
# 「駅出入口まで道路距離640m」のように無名の着点語のみ同一経路として許容する（B駅まで等の別駅名は除外）
_ROUTE_DESTINATION_RE = re.compile(
    r"(?<![A-Za-z0-9Ａ-Ｚａ-ｚ０-９\u3040-\u30ff\u4e00-\u9fff])"
    r"(?:駅|停留所|バス停|乗り場)[^\s、，,／/。；;]{0,4}?(?:まで|迄|から|より|への)"
)
# 別の駅・路線・停留所（徒歩表記と距離表記の間に挟まれば別経路の距離とみなす）
_ROUTE_TOKEN_RE = re.compile(r"駅|停留所|バス停|乗り場|(?<!直)線")

_WALK_CITATION = "不動産の表示に関する公正競争規約施行規則 第9条第9号（徒歩所要時間は道路距離80mにつき1分・1分未満の端数は1分に切り上げ）"
_WALK_BASIS_CITATION = "不動産の表示に関する公正競争規約施行規則 第9条第9号（徒歩所要時間は直線距離ではなく道路距離により算出）"

# ---------------------------------------------------------------------------
# 不動産: 坪換算（1 坪 = 400/121 ㎡ ≒ 3.305785 ㎡）
# ---------------------------------------------------------------------------

_SQM_PER_TSUBO = 3.305785
_AREA_RELATIVE_TOLERANCE = 0.03
_AREA_ABSOLUTE_TOLERANCE = 0.3
_MAX_AREA_GAP = 12

_SQM_RE = re.compile(
    r"(?<![\d.,．，])(?P<num>\d{1,3}(?:[,，]\d{3})+(?:[.．]\d+)?|\d+(?:[.．]\d+)?)\s*"
    r"(?:㎡|m2|m²|ｍ２|ｍ2|ｍ²|平米|平方メートル)"
)
_TSUBO_RE = re.compile(r"(?P<approx>約\s*)?(?<![\d.,．，])(?P<num>\d+(?:[.．]\d+)?)\s*坪")
# 同一面積の併記とみなせる区切り（括弧・スラッシュ・空白・換算記号のみ）。
# 「土地面積100㎡／建物面積20坪」のように別の面積ラベル等の語を挟む組は別項目として扱う。
_AREA_SAME_CLAUSE_GAP_RE = re.compile(
    r"^(?:[\s　（）()［］\[\]・,，／/:：=＝≒~〜\-－–—]|坪換算|換算|約|およそ)*$"
)

_AREA_CITATION = "不動産の表示に関する公正競争規約施行規則 第9条（面積はメートル法により表示）/ 1坪 = 400/121㎡ ≒ 3.305785㎡（参考換算）"


def _parse_number(raw: str) -> float:
    """カンマ区切り・全角数字/記号を含む数値文字列を float へ変換する。"""
    return float(raw.replace(",", "").replace("，", "").replace("．", "."))


def _format_ratio(value: float) -> str:
    """計算過程表示用に小数点以下最大 3 桁で整形する（8.0 / 8.125 など）。"""
    text = f"{value:.3f}".rstrip("0")
    return f"{text}0" if text.endswith(".") else text


def _gap_text(line: str, first: tuple[int, int], second: tuple[int, int]) -> str:
    """2 つの文字範囲の間にあるテキストを返す（重なる場合は空文字）。"""
    if first[1] <= second[0]:
        return line[first[1] : second[0]]
    if second[1] <= first[0]:
        return line[second[1] : first[0]]
    return ""


def _pair_nearest(
    line: str,
    anchors: list[re.Match[str]],
    candidates: list[re.Match[str]],
    accept: Callable[[re.Match[str], re.Match[str], str], bool],
    *,
    max_gap: int,
    prefer_candidate_after: bool,
) -> list[tuple[re.Match[str], re.Match[str]]]:
    """同一行内で anchor と candidate を近い順に 1 対 1 で貪欲ペアリングする。

    - 間に閉じ括弧を挟む組（「…坪）66.0㎡」等、別項目の併記）は優先度を下げる
    - finditer の結果は出現順に並ぶため、bisect で max_gap 文字以内の候補だけを走査し長大行での計算量爆発を防ぐ
    """
    candidate_starts = [c.start() for c in candidates]
    candidate_ends = [c.end() for c in candidates]
    scored: list[tuple[int, int, int, int, int]] = []
    for a_idx, anchor in enumerate(anchors):
        lo = bisect_left(candidate_ends, anchor.start() - max_gap)
        hi = bisect_right(candidate_starts, anchor.end() + max_gap)
        for c_idx in range(lo, hi):
            candidate = candidates[c_idx]
            gap = _gap_text(line, anchor.span(), candidate.span())
            if not accept(anchor, candidate, gap):
                continue
            crosses_close = 1 if gap.lstrip().startswith(_CLOSING_BRACKETS) else 0
            is_after = candidate.start() >= anchor.end()
            direction_rank = 0 if is_after == prefer_candidate_after else 1
            scored.append((crosses_close, len(gap), direction_rank, a_idx, c_idx))

    scored.sort()
    used_anchors: set[int] = set()
    used_candidates: set[int] = set()
    pairs: list[tuple[re.Match[str], re.Match[str]]] = []
    for *_, a_idx, c_idx in scored:
        if a_idx in used_anchors or c_idx in used_candidates:
            continue
        used_anchors.add(a_idx)
        used_candidates.add(c_idx)
        pairs.append((anchors[a_idx], candidates[c_idx]))
    pairs.sort(key=lambda pair: pair[0].start())
    return pairs


def _accept_walk_distance(_walk: re.Match[str], distance: re.Match[str], gap: str) -> bool:
    """徒歩表記と距離表記の組み合わせが同じ経路を指すとみなせるかを判定する。

    - 間に数値・文の区切り（。；;）を挟む組は別の記載とみなす
    - 間に別の駅・路線・停留所（「、B駅 距離400m」等）を挟む組は別経路の距離とみなす
    """
    if re.search(r"\d", gap) or _STRONG_CLAUSE_SEPARATOR_RE.search(gap):
        return False
    if _ROUTE_TOKEN_RE.search(_ROUTE_DESTINATION_RE.sub("", gap)):
        return False
    prefix = distance.group("prefix")
    if prefix in _ROAD_DISTANCE_PREFIXES or prefix == _STRAIGHT_DISTANCE_PREFIX:
        return len(gap) <= _MAX_EXPLICIT_DISTANCE_GAP
    # 「約」付き・単位のみの距離は、括弧や区切り記号だけを挟んで隣接する場合に限定する（全長120mの並木等を除外）
    return len(gap) <= _MAX_ADJACENT_GAP and bool(_ADJACENT_SEPARATOR_RE.match(gap))


def _walk_distance_candidates(line: str) -> tuple[list[re.Match[str]], list[re.Match[str]]]:
    """行内の距離表記を (道路距離として扱える表記, 直線距離表記) に分ける。"""
    road: list[re.Match[str]] = []
    straight: list[re.Match[str]] = []
    for match in _DISTANCE_RE.finditer(line):
        if not _MIN_WALK_DISTANCE_M <= _parse_number(match.group("num")) <= _MAX_WALK_DISTANCE_M:
            continue
        (straight if match.group("prefix") == _STRAIGHT_DISTANCE_PREFIX else road).append(match)
    return road, straight


def _straight_distance_finding(line: str, line_number: int, walk: re.Match[str], distance: re.Match[str]) -> CalculatedFindingSpec:
    """直線距離を根拠とした徒歩表記に、置換案なしの確認専用指摘を作る（道路距離での再算定が必要）。"""
    excerpt = line[walk.start() : walk.end()]
    distance_text = line[distance.start() : distance.end()]
    return CalculatedFindingSpec(
        rule_id="RE-CALC-WALK-BASIS",
        category="計算チェック（徒歩所要時間）",
        severity="medium",
        title=f"徒歩所要時間の算定根拠が直線距離（{excerpt} / {distance_text}）",
        line_number=line_number,
        match_start=walk.start(),
        match_end=walk.end(),
        original_excerpt=excerpt,
        issue=(
            f"「{excerpt}」は「{distance_text}」と併記されていますが、不動産公正競争規約では徒歩所要時間を"
            "直線距離ではなく道路距離（80m=1分・端数切り上げ）で算出する必要があります。"
            "直線距離から所要時間を自動算出すると実際より短く表示されるおそれがあるため、置換案は提示しません。"
        ),
        citation=_WALK_BASIS_CITATION,
        suggested_replacement=None,
        suggested_guidance=(
            "物件の出入口から駅出入口までの道路距離を現地実測・地図で確認し、道路距離に基づく所要時間と"
            "「道路距離◯m」表記へ修正してください（直線距離は根拠として使用できません）。"
        ),
        requires_evidence=True,
    )


def _check_walking_time(document: str) -> list[CalculatedFindingSpec]:
    """「徒歩N分」と同一行の道路距離から、80m=1分（切り上げ）規定との不一致を検出する。"""
    findings: list[CalculatedFindingSpec] = []
    for idx, line in enumerate(document.splitlines()):
        if "徒歩" not in line:
            continue
        walks = list(_WALK_RE.finditer(line))
        if not walks:
            continue
        distances, straight_distances = _walk_distance_candidates(line)
        if not distances and not straight_distances:
            continue

        pairs = _pair_nearest(
            line,
            walks,
            distances,
            _accept_walk_distance,
            max_gap=_MAX_EXPLICIT_DISTANCE_GAP,
            prefer_candidate_after=True,
        )
        paired_walk_starts = {walk.start() for walk, _ in pairs}
        unpaired_walks = [walk for walk in walks if walk.start() not in paired_walk_starts]
        for walk, distance in _pair_nearest(
            line,
            unpaired_walks,
            straight_distances,
            _accept_walk_distance,
            max_gap=_MAX_EXPLICIT_DISTANCE_GAP,
            prefer_candidate_after=True,
        ):
            findings.append(_straight_distance_finding(line, idx + 1, walk, distance))

        for walk, distance in pairs:
            stated_minutes = int(walk.group(1))
            distance_m = int(_parse_number(distance.group("num")))
            ratio = distance_m / _WALK_METERS_PER_MINUTE
            expected_minutes = math.ceil(ratio)
            if stated_minutes == expected_minutes:
                continue

            excerpt = line[walk.start() : walk.end()]
            calc_text = f"{distance_m:,}m ÷ {_WALK_METERS_PER_MINUTE}m/分 = {_format_ratio(ratio)} → 切り上げ {expected_minutes}分"
            if stated_minutes < expected_minutes:
                severity: Literal["high", "medium"] = "high"
                title = f"徒歩所要時間の過少表示（{excerpt} → 規定算出値 徒歩{expected_minutes}分）"
                risk_text = (
                    "実際より短い所要時間の表示は、交通の利便について実際より著しく有利と誤認させる不当表示"
                    "（公正競争規約・宅地建物取引業法第32条）となるおそれがあります。"
                )
            else:
                severity = "medium"
                title = f"徒歩所要時間が規定算出値と不一致（{excerpt} → 規定算出値 徒歩{expected_minutes}分）"
                risk_text = "規定の算出方法と異なる表示は根拠の説明ができないため、算定根拠を確認して統一してください。"

            findings.append(
                CalculatedFindingSpec(
                    rule_id="RE-CALC-WALK",
                    category="計算チェック（徒歩所要時間）",
                    severity=severity,
                    title=title,
                    line_number=idx + 1,
                    match_start=walk.start(),
                    match_end=walk.end(),
                    original_excerpt=excerpt,
                    issue=(
                        f"「{excerpt}」は同じ行の道路距離 {distance_m:,}m から規定どおり算出した所要時間"
                        f"（{calc_text}）と一致しません。{risk_text}"
                    ),
                    citation=_WALK_CITATION,
                    suggested_replacement=f"徒歩{expected_minutes}分",
                    suggested_guidance=(
                        f"道路距離 {distance_m:,}m が現地実測値・最新の測量図と一致することを確認のうえ"
                        f"「徒歩{expected_minutes}分」へ修正してください（起点は物件の出入口、着点は駅出入口）。"
                    ),
                    requires_evidence=True,
                )
            )
    return findings


def _accept_area_pair(_tsubo: re.Match[str], _sqm: re.Match[str], gap: str) -> bool:
    """坪表記と㎡表記が同じ面積の併記とみなせるかを判定する。

    間に数値や別の面積ラベル（「／建物面積」「・バルコニー」等）を挟まず、括弧・スラッシュ・空白・
    換算記号だけで隣接する同一計測句の組だけを照合する。
    """
    return len(gap) <= _MAX_AREA_GAP and bool(_AREA_SAME_CLAUSE_GAP_RE.match(gap))


def _check_area_conversion(document: str) -> list[CalculatedFindingSpec]:
    """同一行の㎡表記と坪表記を照合し、通常の端数処理を超える換算誤りを検出する。"""
    findings: list[CalculatedFindingSpec] = []
    for idx, line in enumerate(document.splitlines()):
        if "坪" not in line:
            continue
        tsubos = list(_TSUBO_RE.finditer(line))
        sqms = list(_SQM_RE.finditer(line))
        if not tsubos or not sqms:
            continue

        pairs = _pair_nearest(
            line,
            tsubos,
            sqms,
            _accept_area_pair,
            max_gap=_MAX_AREA_GAP,
            prefer_candidate_after=False,
        )
        for tsubo, sqm in pairs:
            sqm_value = _parse_number(sqm.group("num"))
            stated_tsubo = _parse_number(tsubo.group("num"))
            if sqm_value <= 0:
                continue
            expected_tsubo = sqm_value / _SQM_PER_TSUBO
            abs_error = abs(stated_tsubo - expected_tsubo)
            rel_error = abs_error / max(expected_tsubo, 0.01)
            if rel_error <= _AREA_RELATIVE_TOLERANCE or abs_error < _AREA_ABSOLUTE_TOLERANCE:
                continue

            start = tsubo.start("num")
            end = tsubo.end()
            excerpt = line[start:end]
            sqm_text = line[sqm.start() : sqm.end()]
            expected_text = f"{expected_tsubo:.2f}坪"
            findings.append(
                CalculatedFindingSpec(
                    rule_id="RE-CALC-AREA",
                    category="計算チェック（面積・坪換算）",
                    severity="medium",
                    title=f"坪換算の不一致（{sqm_text} ≒ {expected_text}、原稿は {excerpt}）",
                    line_number=idx + 1,
                    match_start=start,
                    match_end=end,
                    original_excerpt=excerpt,
                    issue=(
                        f"「{sqm_text}」を坪換算すると {sqm.group('num')}㎡ ÷ {_SQM_PER_TSUBO}㎡/坪 = {expected_text} ですが、"
                        f"原稿では「{excerpt}」と表示されています（差 {stated_tsubo - expected_tsubo:+.2f}坪 / {rel_error:.1%}）。"
                        "面積の過大・過少表示は物件の内容について誤認させる不当表示となるおそれがあります。"
                    ),
                    citation=_AREA_CITATION,
                    suggested_replacement=expected_text,
                    suggested_guidance=(
                        f"㎡表記（{sqm_text}）が登記簿・販売図面の正式値であることを確認のうえ、坪換算を「{expected_text}」へ"
                        "修正するか坪表記を削除してください（面積はメートル法表示が原則で、坪は参考併記に留めます）。"
                    ),
                    requires_evidence=True,
                )
            )
    return findings


def _evaluate_real_estate(document: str) -> list[CalculatedFindingSpec]:
    return [*_check_walking_time(document), *_check_area_conversion(document)]


_CALCULATORS: dict[str, Callable[[str], list[CalculatedFindingSpec]]] = {
    "real_estate": _evaluate_real_estate,
}


def evaluate_domain_calculators(domain_id: str, document: str) -> list[CalculatedFindingSpec]:
    """Domain Pack ID に対応する決定的計算チェックを実行する（未対応ドメインは空リスト）。"""
    calculator = _CALCULATORS.get((domain_id or "").strip().lower())
    if calculator is None or not document:
        return []
    findings = calculator(document)
    findings.sort(key=lambda f: (f.line_number, f.match_start, f.rule_id))
    return findings
