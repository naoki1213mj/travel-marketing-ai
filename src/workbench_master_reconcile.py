"""構造化正本（物件台帳・価格表・商品マスター）と原稿の決定的突合エンジン。

- 正本ファイル（`.xlsx` / `.csv`、上限 5MB・最大 2,000 データ行）を解析し、セル座標（Excel は `E4`、CSV は
  `Row N / Col M`）付きの表として保持する。文字列はすべて `sanitize_xml_text` で XML 制御文字を除去する。
  Excel はセルの表示形式も参照し、パーセント表示の 0.2 は「20%」として扱う。
- 列名のエイリアス辞書（日本語・英語）で識別キー列（物件ID / 物件名 / SKU / 商品名 / プランID 等）と
  突合対象列（価格・面積・道路距離・徒歩分数・最寄駅・取引態様・免許番号・公開日・次回更新予定日・割引上限・型番・
  仕様書Rev）を認識する。列名の単位は括弧書き（`販売価格(万円)`）と末尾表記（`価格万円` / `専有面積㎡` / `専有面積坪` /
  `道路距離m`）の両方を解釈し、単位を除いた名前で列の種類を判定したうえで単位（坪 → ㎡ 換算等）を保持する。
- レコード同定は「原稿中に識別キーが一意に一致する 1 行」だけを対象にし、複数行一致（曖昧）・0 行一致の場合は
  確認専用の指摘（置換案なし）を出して手動選択（`selected_row_index`）を求める。金額が近いだけの推測突合は行わない。
  Pack の正本列突合ルール（`MasterColumnRule`）のキー列も識別キー列（ID）として同定に使う。
  英数字 ID・数字のみの ID とも前後に英数字・`_`・`.`・`-` が隣接する出現には一致させず（`A01` は `A01-2` / `A01.2` /
  `A010` に、`123456` は `123456-2` に一致しない）、数字のみの ID は金額・面積等の単位が続く数値には一致させない。
- 突合範囲（対象セクション）は厳格に決め、対象外の記載・別物件の見出し区間にしかない記載・手動選択した行のキーが
  原稿にない場合の記載は、自動置換せず `MASTER-SCOPE-AMBIGUOUS`（置換案なし）として確認を求める。原稿が正本にない
  別の識別子（`物件ID: B02` / `管理番号: …` / `ID: B02` 等・見出しの「物件名: …」）を明記した行以降は、下位見出しや
  行数にかかわらず対象レコードの識別子を改めて明記するまで対象レコードの自動置換範囲から除く。対象レコードと別の識別子を
  本文を挟まずに併記した原稿は以降の記載の帰属が曖昧なため同じく確認専用にし、手動選択した行のキーが原稿になく別の
  識別子だけが明記されている場合は全指摘を確認専用（置換案なし）へ格下げする。
- 価格の記載は 1 件ずつ、ラベルの種類（汎用の「価格」・販売価格系は販売価格と税抜の本体価格の列、定価・賃料・管理費・
  共益費 等は同じ種類の列だけ）と、記載そのものの句から判定した税区分（税込 / 税抜・税別 / 明記なし）が両立する正本の
  価格列とだけ突合する。税区分の明記がない記載は、正本に税込列と税抜（税別）列の両方があれば確認専用にする。
  徒歩所要時間・道路距離は駅名の核の完全一致（「新宿」と「西新宿」「西武新宿」は別の駅）で正本の最寄駅と異なる駅の
  記載を突合せず（駅名のない行は同じブロックで直前に明記した駅を引き継ぐ）、範囲内の記載を 1 件ずつ独立に評価する。
  和暦（令和・平成・昭和）の日付も解釈する。
- 計算チェック（`RE-CALC-WALK` / `RE-CALC-AREA`）は、正本の値と一致を確認した記載・正本セル値への置換案を出した記載と
  同一の文字範囲だけを正本突合で置き換える（`walk_checked_spans` / `area_checked_spans`）。自由記述規程の金額近似突合
  （`BYOD-PRICE`）は、正本の価格列を 1 つに特定して実際に突合した価格の記載範囲（`price_checked_spans`）だけを省略する。
- 案件へ保存するサマリ（`master_dataset`）は Cosmos 送信形式で 48,000 バイト以内に切り詰める（全行は binary store に保管）。
"""

from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import PurePath
from typing import Literal

from src.domain_packs import MasterColumnRule
from src.workbench import (
    MasterCellCitation,
    MasterDatasetSummary,
    ReviewFinding,
    _check_ooxml_zip_safety,
    _extract_section_context,
    _MatchLine,
    _splits_normalized_expansion,
    sanitize_xml_text,
)

MAX_MASTER_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_MASTER_ROWS = 2_000
MAX_MASTER_COLS = 100
MAX_MASTER_SCAN_ROWS = 10_000
MAX_MASTER_CELL_CHARS = 500
MAX_MASTER_CANDIDATE_ROWS = 25
# 案件項目へ保存する正本サマリ（master_dataset）の Cosmos 送信形式（ensure_ascii・日本語 1 文字 = 6 バイト）での上限
MAX_MASTER_SUMMARY_WIRE_BYTES = 48_000
MASTER_SCOPE_WINDOW_LINES = 15
SUPPORTED_MASTER_EXTENSIONS = frozenset({".xlsx", ".csv"})
_HEADER_SCAN_ROWS = 20
_SUMMARY_VALUE_CHARS = 200
_PREVIEW_CHARS = 160
_SQM_PER_TSUBO = 3.305785
_TSUBO_TOLERANCE = 0.03
_WALK_METERS_PER_MINUTE = 80
_JST = timezone(timedelta(hours=9))
# 正本サマリを送信サイズ上限へ収めるための段階的な切り詰め
# （列名の文字数, 行の値の文字数, 候補プレビューの文字数, 候補キーの文字数, 候補の件数, 列・値の件数）
_SUMMARY_TRIM_LEVELS: tuple[tuple[int, int, int, int, int, int], ...] = (
    (120, _SUMMARY_VALUE_CHARS, _PREVIEW_CHARS, 120, MAX_MASTER_CANDIDATE_ROWS, MAX_MASTER_COLS),
    (60, 120, 100, 80, MAX_MASTER_CANDIDATE_ROWS, MAX_MASTER_COLS),
    (40, 60, 60, 60, 15, MAX_MASTER_COLS),
    (24, 32, 32, 40, 10, MAX_MASTER_COLS),
    (16, 16, 0, 24, 5, 60),
    (12, 12, 0, 16, 3, 40),
    (8, 8, 0, 12, 0, 20),
    (0, 0, 0, 0, 0, 0),
)

FieldKind = Literal[
    "key_id",
    "key_name",
    "price",
    "area",
    "road_distance",
    "walk_minutes",
    "station",
    "transaction_type",
    "license_number",
    "publication_date",
    "next_update_date",
    "expiry_date",
    "discount_cap",
    "model_number",
    "spec_rev",
]

# 正規化済み列名（NFKC・小文字・空白と括弧書きの単位を除去）→ 列の種類
_FIELD_ALIASES: dict[FieldKind, tuple[str, ...]] = {
    "key_id": ("物件id", "物件コード", "物件番号", "商品コード", "sku", "プランid", "プランコード", "id", "コード", "code", "productid"),
    "key_name": ("物件名", "マンション名", "建物名", "商品名", "プラン名", "ツアー名", "productname", "propertyname"),
    "price": (
        "販売価格", "税込価格", "本体価格", "税抜価格", "分譲価格", "売出価格", "価格", "売価", "賃料", "家賃", "定価",
        "希望小売価格", "通常価格", "管理費", "共益費", "単価", "販売額", "price",
    ),
    "area": ("専有面積", "土地面積", "建物面積", "延床面積", "面積", "area"),
    "road_distance": ("道路距離", "駅距離", "駅からの距離", "最寄駅距離", "distance"),
    "walk_minutes": ("徒歩分数", "駅徒歩", "徒歩", "徒歩分", "walkminutes"),
    "station": ("最寄駅", "最寄り駅", "駅名", "station"),
    "transaction_type": ("取引態様",),
    "license_number": ("免許番号", "宅建業免許番号", "宅地建物取引業免許番号", "license"),
    "publication_date": ("情報公開日", "公開日", "掲載開始日"),
    "next_update_date": ("次回更新予定日", "次回更新日", "次回更新"),
    "expiry_date": ("有効期限", "掲載期限", "掲載終了日"),
    "discount_cap": ("割引上限", "割引率上限", "最大割引率", "割引上限率"),
    "model_number": ("型番", "モデル番号", "modelnumber", "model"),
    "spec_rev": ("仕様書rev", "仕様rev", "仕様書版", "specrev", "仕様書revision"),
}
_KEY_KINDS: tuple[FieldKind, ...] = ("key_id", "key_name")
_UNIT_PAREN_RE = re.compile(r"[(（\[［]([^)）\]］]*)[)）\]］]")
_ASCII_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_./]*$")

_AMOUNT_PATTERN = (
    r"(?:(?P<oku>\d{1,4}(?:\.\d+)?)億(?:(?P<oku_man>\d{1,3}(?:,\d{3})*|\d{1,4})万)?円"
    r"|(?P<man>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)万円"
    r"|¥\s*(?P<yen_symbol>\d{1,3}(?:,\d{3})+|\d+)"
    r"|(?P<yen>\d{1,3}(?:,\d{3})+|\d+)円)"
)
_AMOUNT_RE = re.compile(_AMOUNT_PATTERN)
# 価格系の列を種類（商業上の別項目）ごとに分け、別種類のラベル（定価・希望小売価格・通常価格・賃料・管理費 等）の
# 記載と販売価格を相互に突合しない。判定は具体的な種類（list/base/rent/fee）を先に、該当しなければ販売価格（sale）とする
_PRICE_FAMILY_LABELS: dict[str, tuple[str, ...]] = {
    "list": ("メーカー希望小売価格", "希望小売価格", "通常価格", "定価"),
    "base": ("本体価格", "税抜価格", "税別価格"),
    "rent": ("月額賃料", "賃料", "家賃"),
    "mgmt_fee": ("管理費", "共益費"),
    "repair_reserve": ("修繕積立金",),
    "sale": ("販売価格", "税込価格", "分譲価格", "売出価格", "売価", "販売額", "単価", "価格", "価額"),
}
_PRICE_SPECIFIC_FAMILIES = ("list", "base", "rent", "mgmt_fee", "repair_reserve")
_GENERIC_PRICE_LABELS = ("価格", "価額")
# 価格の税区分（税込 / 税抜・税別・+税）の表記。ラベル直後・金額の前後の括弧書き・後置表記の区分を記載ごとに判定する
_TAX_WORD = r"(?:税込み?|税抜き?|税別|\+税)"
_PRICE_TAX_GROUPS = ("tax_a", "tax_b", "tax_c", "tax_d", "tax_e")
_PRICE_TAIL = (
    r"\s*(?:\((?P<tax_a>" + _TAX_WORD + r")\))?\s*[:：]?\s*"
    r"(?:\((?P<tax_b>" + _TAX_WORD + r")\)|(?P<tax_c>税込み?|税抜き?|税別))?"
    r"\s*(?:約\s*)?(?P<val>" + _AMOUNT_PATTERN + ")"
    r"(?:\s*\(\s*(?P<tax_d>" + _TAX_WORD + r")\s*\)|\s*(?P<tax_e>" + _TAX_WORD + r")(?![価額]|金額))?"
)
_TAX_EXCL_RE = re.compile(r"税抜|税別|本体|\+税")
# 価格の記載と同じ句（区切り記号・次の金額の手前まで）にある税区分の表記。次の金額の直前に付いた税区分
# （「13,200円（税抜12,000円）」の「税抜」）はその金額のものとして除く
_PRICE_CLAUSE_SEPARATORS = "/|、。;"
_CLAUSE_TAX_INCL_RE = re.compile(r"税込")
_CLAUSE_TAX_EXCL_RE = re.compile(r"税抜|税別|\+税|本体価格")
_TAX_WORD_BEFORE_AMOUNT_RE = re.compile(r"(?:税込み?|税抜き?|税別|本体|\+税)(?:価格|金額)?\s*[:：]?\s*(?:約\s*)?$")
_TAX_WORD_AFTER_PREV_AMOUNT_RE = re.compile(
    r"^\s*(?:\(\s*(?:税込み?|税抜き?|税別|\+税)\s*\)|(?:税込み?|税抜き?|税別|\+税)(?![価額]|金額))"
)
# 列名末尾の単位（専有面積㎡ → NFKC「m2」・専有面積坪・道路距離m・価格万円・割引上限% 等）。英字の m / km は英単語の
# 末尾（item 等）と区別するため直前が英字でない場合だけ単位とみなす
_HEADER_UNIT_SUFFIX_RE = re.compile(
    r"(?P<unit>億円|万円|千円|円|平方メートル|平方m|平米|坪|メートル|分|%|m2|(?<![a-z])km|(?<![a-z])m)$", re.IGNORECASE
)
_AREA_DEFAULT_LABELS = ("専有面積", "土地面積", "建物面積", "延床面積", "面積")
_SQM_TAIL = r"\s*(?:m2(?!\d)|平米|平方メートル)"
_NUMBER = r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_TSUBO_AFTER_RE = re.compile(r"^\s*[(（]?\s*(?:約\s*)?(?P<tsubo>\d+(?:\.\d+)?)\s*坪")
_WALK_RE = re.compile(r"徒歩\s*(?:約\s*)?(?P<num>\d{1,3})\s*分")
_DISTANCE_RE = re.compile(
    r"(?:道路距離|駅距離|(?<!直線)距離)\s*[:：]?\s*(?:約\s*)?(?P<num>\d{1,3}(?:,\d{3})+|\d{2,5})\s*(?:m(?![a-z0-9])|メートル)",
    re.IGNORECASE,
)
_TRANSACTION_RE = re.compile(r"取引態様\s*[:：]?\s*(?P<val>[^\s/|,、。:：]+)")
_LICENSE_VALUE = (
    r"(?:国土交通大臣|[^\s/|、。:：()]{1,6}知事)\s*\(\s*\d+\s*\)\s*第\s*\d+\s*号"
    r"|TBD|未定|未記入|要確認|【要記入[^】]*】|[X×＊*]{2,}"
)
_LICENSE_RE = re.compile(r"(?:免許番号|免許)\s*[:：]?\s*(?P<val>" + _LICENSE_VALUE + ")", re.IGNORECASE)
_MODEL_RE = re.compile(
    r"型番\s*[:：]?\s*(?P<val>TBD|未定|未記入|【要記入[^】]*】|[A-Za-z0-9][A-Za-z0-9\-_./]*)",
    re.IGNORECASE,
)
_SPEC_REV_RE = re.compile(r"(?:仕様書\s*)?Rev\.?\s*(?P<val>\d+(?:\.\d+)*)", re.IGNORECASE)
_DISCOUNT_RE = re.compile(r"(?<![\d.])(?P<val>\d{1,3}(?:\.\d{1,2})?)\s*%\s*(?:OFF|オフ|割引|引き)", re.IGNORECASE)
_WESTERN_DATE_VALUE = r"\d{4}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?"
_ERA_DATE_VALUE = r"(?:令和|平成|昭和)\s*(?:元|\d{1,2})\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
_DATE_VALUE = rf"(?:{_ERA_DATE_VALUE}|{_WESTERN_DATE_VALUE})"
_DATE_RE = re.compile(r"(?P<y>\d{4})\s*[-/年.]\s*(?P<m>\d{1,2})\s*[-/月.]\s*(?P<d>\d{1,2})\s*日?")
_ERA_DATE_RE = re.compile(r"(?P<era>令和|平成|昭和)\s*(?P<ey>元|\d{1,2})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日")
# 和暦の元年の前年（西暦 = オフセット + 和暦年）と各元号の開始日（新しい順）
_ERA_OFFSETS = {"令和": 2018, "平成": 1988, "昭和": 1925}
_ERA_STARTS = (("令和", date(2019, 5, 1)), ("平成", date(1989, 1, 8)), ("昭和", date(1926, 12, 25)))
_PUBLICATION_RE = re.compile(r"(?:情報公開日|公開日)\s*[:：]?\s*(?P<val>" + _DATE_VALUE + ")")
_NEXT_UPDATE_RE = re.compile(r"(?:次回更新予定日|次回更新日|次回更新)\s*[:：]?\s*(?P<val>" + _DATE_VALUE + ")")
_EXPIRY_RE = re.compile(r"(?:有効期限|掲載期限|掲載終了日)\s*[:：]?\s*(?P<val>" + _DATE_VALUE + ")")
_PLACEHOLDER_RE = re.compile(r"^(?:TBD|未定|未記入|要確認|【要記入[^】]*】|[X×＊*]{2,})$", re.IGNORECASE)
_TRANSACTION_SYNONYMS = ({"媒介", "仲介"}, {"代理", "販売代理"})
# 数字のみの識別キーを ID として扱える直前ラベルと、金額・計測値とみなす直後の単位（NFKC 正規化後のテキストで判定）
_NUMERIC_KEY_LABEL_BEFORE_RE = re.compile(r"(?:ID|id|Id|コード|No\.?|NO\.?|番号|管理番号|物件番号)\s*[:：.#＃]?\s*$")
_NUMERIC_KEY_UNIT_AFTER_RE = re.compile(
    r"^\s*(?:億円|万円|千円|円|m2|平米|平方メートル|坪|km|メートル|m|分|%|ヶ月|か月|年|歳|階|戸|台|件|名)"
)
_CURRENCY_BEFORE_RE = re.compile(r"[¥$]\s*$")
# 複数の物件・商品を並べた原稿の見出し（物件A / 別物件 / プラン2 / タイプB / 101号室 等）と、ブロック先頭の識別ラベル行
_ITEM_HEADING_RE = re.compile(
    r"別物件|(?:物件|商品|プラン|住戸|区画)\s*[A-Za-z0-9一二三四五六七八九十]|(?:タイプ|type)\s*[A-Za-z0-9]|\d+\s*号(?:棟|室|地)",
    re.IGNORECASE,
)
_ITEM_LABEL_LINE_RE = re.compile(
    r"^\s*(?:物件名|商品名|プラン名|マンション名|建物名|ツアー名|(?:物件|商品|プラン)\s*[A-Za-z0-9一二三四五六七八九十]?\s*[:：])"
)
# 「最寄駅」「各駅」のように駅名ではない語（徒歩表示の駅の特定に使わない）。「東急東横線「武蔵小杉」駅」のように
# かぎ括弧で囲んだ駅名も拾う
_STATION_MENTION_RE = re.compile(r"([^\s、,。・/|:：()「」『』\[\]【】]{1,16}?)[」』]?駅")
_STATION_STOPWORDS = frozenset({"最寄", "最寄り", "各", "同", "当", "始発", "主要", "隣", "近く", "近隣", "の"})
# 駅名と路線名・事業者名を区切る空白・記号（「JR山手線 新宿駅」「東急東横線「武蔵小杉」駅」）。区切りがあれば最後の部分を駅名とする
_STATION_NAME_SEPARATOR_RE = re.compile(r"[\s「」『』()\[\]【】・/|:：、,]+")
# 駅名の核から除く英字の事業者名（「JR品川駅」の「JR」）。漢字の事業者名（西武・京王 等）は「西武新宿」「京王新宿」のように
# 駅名の一部になるため、区切りなしで続く場合は除かない
_STATION_ASCII_OPERATOR_RE = re.compile(r"^jr")
# 駅名の前置き（「最寄りは新宿駅」の「最寄りは」）と路線名（「山手線品川駅」の「山手線」）
_STATION_LEAD_RE = re.compile(r"^最寄り?駅?(?:は|が|の)")
_STATION_LINE_PREFIX_RE = re.compile(r"^.*線")
# 原稿が明記する物件・商品の識別子（物件ID: B02 / 管理番号: 123456 / ID: B02 / SKU: X-1 等）と、見出しで明記した物件名・商品名。
# 単独の「ID:」は英字の語（LINE ID 等）・会員 ID 等の利用者の識別子に続くものを除く
_ID_DECLARATION_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:物件ID|物件コード|物件番号|管理番号|商品ID|商品コード|商品番号|プランID|プランコード|SKU"
    r"|property\s*id|product\s*id"
    r"|(?<![A-Za-z]\s)(?<!会員)(?<!ユーザー)(?<!ログイン)(?<!予約)(?<!顧客)(?<!お客様)(?-i:ID)(?=\s*[:：]))"
    r"(?:\s*[:：#＃=]\s*|\s+)(?P<val>[A-Za-z0-9][A-Za-z0-9_.\-]{1,30})",
    re.IGNORECASE,
)
_NAME_DECLARATION_RE = re.compile(
    r"(?:物件名|商品名|プラン名|マンション名|建物名|ツアー名)\s*[:：]\s*(?P<val>[^\s/|,、。()「」【】\[\]]{2,40})"
)

MasterMatchStatus = Literal["matched", "ambiguous", "not_found", "manual"]


# ---------------------------------------------------------------------------
# 正本ファイルの解析（.xlsx / .csv）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MasterRow:
    """正本のデータ行（`row_index` は 1 始まりのデータ行番号、`cell_refs` はセル座標）。"""

    row_index: int
    values: tuple[str, ...]
    cell_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParsedMasterTable:
    """解析済みの正本表（ヘッダー・データ行・セル座標・認識した列の種類）。"""

    filename: str
    sheet_name: str
    headers: tuple[str, ...]
    rows: tuple[MasterRow, ...]
    columns: dict[str, tuple[int, ...]] = field(default_factory=dict)

    def column_indexes(self, kind: FieldKind) -> tuple[int, ...]:
        return self.columns.get(kind, ())

    def citation_ref(self, cell_ref: str) -> str:
        return f"{self.sheet_name}!{cell_ref}" if self.sheet_name and self.sheet_name != "CSV" else cell_ref


def _normalize_header(header: str) -> tuple[str, str]:
    """列名を (照合用の正規化名, 括弧書きの単位) へ分解する。"""
    norm = unicodedata.normalize("NFKC", header or "").strip().lower()
    units = " ".join(m.group(1) for m in _UNIT_PAREN_RE.finditer(norm))
    name = _UNIT_PAREN_RE.sub("", norm)
    name = re.sub(r"[\s_\-:：・/]+", "", name)
    return name, units


def _strip_header_unit(name: str) -> tuple[str, str]:
    """列名の末尾に付いた単位（専有面積㎡・専有面積坪・道路距離m・価格万円 等）を除いた名前と単位を返す。

    列名全体が単位（「円」だけ等）の場合は除去しない。
    """
    match = _HEADER_UNIT_SUFFIX_RE.search(name)
    if match is None or match.start() == 0:
        return name, ""
    return name[: match.start()], match.group("unit").lower()


def _classify_header(header: str) -> FieldKind | None:
    name, _ = _normalize_header(header)
    if not name:
        return None
    stripped, _ = _strip_header_unit(name)
    for candidate in dict.fromkeys((name, stripped)):
        for kind, aliases in _FIELD_ALIASES.items():
            if candidate in aliases:
                return kind
    best: tuple[int, FieldKind] | None = None
    for kind, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if len(alias) >= 2 and alias in name and (best is None or len(alias) > best[0]):
                best = (len(alias), kind)
    return best[1] if best else None


def _classify_headers(headers: tuple[str, ...]) -> dict[str, tuple[int, ...]]:
    columns: dict[str, list[int]] = {}
    for index, header in enumerate(headers):
        kind = _classify_header(header)
        if kind is not None:
            columns.setdefault(kind, []).append(index)
    return {kind: tuple(indexes) for kind, indexes in columns.items()}


def _cell_text(value: object) -> str:
    """セル値を表示用文字列へ変換する（整数値の浮動小数は整数表記、日付は ISO 形式）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.date().isoformat() if not (value.hour or value.minute or value.second) else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return str(int(value))
        return f"{value:.10f}".rstrip("0").rstrip(".")
    text = sanitize_xml_text(str(value)).replace("\n", " ").strip()
    return text[:MAX_MASTER_CELL_CHARS]


def _build_master_table(
    filename: str,
    sheet_name: str,
    raw_rows: list[tuple[int, list[str]]],
    ref_fn,
    extra_key_columns: tuple[str, ...] = (),
) -> ParsedMasterTable | None:
    """生の行（行番号, セル文字列）からヘッダー行を特定して正本表を組み立てる（データ行がなければ None）。

    `extra_key_columns`（Pack の正本列突合ルールのキー列名）と一致する列名もヘッダー行の判定・識別キー列（ID）に使う。
    """
    nonempty = [(row_no, cells) for row_no, cells in raw_rows if any(cell for cell in cells)]
    if not nonempty:
        return None
    extra_keys = {key for key in (_header_lookup_key(name) for name in extra_key_columns) if key}
    header_pos = 0
    for pos, (_, cells) in enumerate(nonempty[:_HEADER_SCAN_ROWS]):
        if any(_classify_header(cell) in _KEY_KINDS or _header_lookup_key(cell) in extra_keys for cell in cells if cell):
            header_pos = pos
            break
    header_row_no, header_cells = nonempty[header_pos]
    width = max(len(cells) for _, cells in nonempty[header_pos:])
    headers = tuple(
        (header_cells[col] if col < len(header_cells) and header_cells[col] else f"列{col + 1}")[:120] for col in range(width)
    )
    rows: list[MasterRow] = []
    for row_no, cells in nonempty[header_pos + 1 :]:
        if len(rows) >= MAX_MASTER_ROWS:
            raise ValueError(
                f"正本のデータ行数が上限（{MAX_MASTER_ROWS:,} 行）を超えています。対象物件・商品の行だけに絞ってアップロードしてください。"
            )
        padded = [cells[col] if col < len(cells) else "" for col in range(width)]
        rows.append(
            MasterRow(
                row_index=len(rows) + 1,
                values=tuple(padded),
                cell_refs=tuple(ref_fn(row_no, col + 1) for col in range(width)),
            )
        )
    if not rows or header_row_no < 1:
        return None
    table = ParsedMasterTable(
        filename=filename,
        sheet_name=sheet_name,
        headers=headers,
        rows=tuple(rows),
        columns=_classify_headers(headers),
    )
    return with_extra_key_columns(table, extra_key_columns)


def _excel_percent_format(number_format: str) -> bool:
    """セルの表示形式がパーセント表示（値 × 100 を % で表示）かを返す（引用符・エスケープ付きの % 文字は除外）。"""
    stripped = re.sub(r'"[^"]*"|\\.', "", number_format or "")
    return "%" in stripped


def _xlsx_cell_text(cell: object) -> str:
    """Excel セルを表示用文字列へ変換する（パーセント表示形式の 0.2 は Excel の表示どおり「20%」とする）。"""
    value = getattr(cell, "value", None)
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and abs(value) <= 1.0
        and _excel_percent_format(str(getattr(cell, "number_format", "") or ""))
    ):
        return f"{_format_number(Decimal(str(value)) * 100)}%"
    return _cell_text(value)


def _parse_master_xlsx(raw: bytes, filename: str, extra_key_columns: tuple[str, ...] = ()) -> ParsedMasterTable:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    _check_ooxml_zip_safety(raw)
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    fallback: ParsedMasterTable | None = None
    try:
        for sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
            declared_rows = worksheet.max_row or 0
            declared_cols = worksheet.max_column or 0
            if declared_rows > MAX_MASTER_SCAN_ROWS or declared_cols > MAX_MASTER_COLS:
                raise ValueError(
                    f"正本シート「{sheet_name}」の宣言範囲（{declared_rows}行×{declared_cols}列）が安全上限"
                    f"（{MAX_MASTER_SCAN_ROWS:,}行×{MAX_MASTER_COLS}列）を超えています。不要な行列を削除してアップロードしてください。"
                )
            raw_rows: list[tuple[int, list[str]]] = []
            # 表示形式（パーセント等）を参照するため values_only=False でセルを走査する
            for row_no, row in enumerate(worksheet.iter_rows(min_row=1, min_col=1, values_only=False), 1):
                if row_no > MAX_MASTER_SCAN_ROWS:
                    raise ValueError(f"正本シート「{sheet_name}」の走査行数が安全上限（{MAX_MASTER_SCAN_ROWS:,} 行）を超えています。")
                cells = [_xlsx_cell_text(cell) for cell in row]
                if len(cells) > MAX_MASTER_COLS:
                    if any(cells[MAX_MASTER_COLS:]):
                        raise ValueError(f"正本シート「{sheet_name}」の列数が上限（{MAX_MASTER_COLS} 列）を超えています。")
                    cells = cells[:MAX_MASTER_COLS]
                raw_rows.append((row_no, cells))
            table = _build_master_table(
                filename,
                sanitize_xml_text(sheet_name)[:60],
                raw_rows,
                lambda row_no, col: f"{get_column_letter(col)}{row_no}",
                extra_key_columns,
            )
            if table is None:
                continue
            if any(table.column_indexes(kind) for kind in _KEY_KINDS):
                return table
            fallback = fallback or table
    finally:
        workbook.close()
    if fallback is None:
        raise ValueError("正本ファイルにデータ行が見つかりません（1 行目に列名、2 行目以降にデータを入力してください）。")
    return fallback


def _decode_master_csv(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("正本 CSV の文字コードを判別できません（UTF-8 または Shift_JIS で保存してください）。")


def _parse_master_csv(raw: bytes, filename: str, extra_key_columns: tuple[str, ...] = ()) -> ParsedMasterTable:
    text = _decode_master_csv(raw)
    raw_rows: list[tuple[int, list[str]]] = []
    try:
        for row_no, row in enumerate(csv.reader(io.StringIO(text, newline="")), 1):
            if row_no > MAX_MASTER_SCAN_ROWS:
                raise ValueError(f"正本 CSV の行数が安全上限（{MAX_MASTER_SCAN_ROWS:,} 行）を超えています。")
            if len(row) > MAX_MASTER_COLS:
                if any(cell.strip() for cell in row[MAX_MASTER_COLS:]):
                    raise ValueError(f"正本 CSV の列数が上限（{MAX_MASTER_COLS} 列）を超えています。")
                row = row[:MAX_MASTER_COLS]
            raw_rows.append((row_no, [_cell_text(cell) for cell in row]))
    except csv.Error as exc:
        raise ValueError(f"正本 CSV を解析できません: {exc}") from exc
    table = _build_master_table(
        filename, "CSV", raw_rows, lambda row_no, col: f"Row {row_no} / Col {col}", extra_key_columns
    )
    if table is None:
        raise ValueError("正本ファイルにデータ行が見つかりません（1 行目に列名、2 行目以降にデータを入力してください）。")
    return table


def parse_master_table(
    raw: bytes,
    filename: str,
    *,
    extra_key_columns: Collection[str] | None = None,
) -> ParsedMasterTable:
    """正本ファイル（.xlsx / .csv）を解析する（5MB・2,000 データ行上限、識別キー列が必須）。

    `extra_key_columns`（案件の Pack の正本列突合ルールのキー列名）と列名が一致する列（大文字小文字・空白・全角半角を
    区別しない完全一致）は、エイリアス辞書にない列名（「管理No」等）でも識別キー列（ID）として扱う。キー列が
    これらの列だけの正本（`管理No,販売価格(万円)`）も受け付ける。審査時も `reconcile_document_with_master` が
    `with_extra_key_columns` で同じ列を識別キー列へ加えて対象レコードの同定に使う。
    ブロッキング処理のため、非同期コンテキストからは asyncio.to_thread で呼び出すこと。
    """
    safe_name = sanitize_xml_text(re.split(r"[\\/]", filename or "")[-1]).strip()[:120] or "master"
    ext = PurePath(safe_name).suffix.lower()
    if ext not in SUPPORTED_MASTER_EXTENSIONS:
        raise ValueError(f"正本ファイルは .xlsx または .csv を指定してください（{ext or '拡張子なし'}）。")
    if not raw:
        raise ValueError("正本ファイルが空です。")
    if len(raw) > MAX_MASTER_UPLOAD_BYTES:
        raise ValueError(f"正本ファイルが上限（{MAX_MASTER_UPLOAD_BYTES // (1024 * 1024)}MB）を超えています。")
    extra = tuple(dict.fromkeys(name for name in (extra_key_columns or ()) if isinstance(name, str) and name.strip()))
    try:
        table = (
            _parse_master_xlsx(raw, safe_name, extra) if ext == ".xlsx" else _parse_master_csv(raw, safe_name, extra)
        )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"正本ファイルの読み込みに失敗しました（{ext}）: {exc.__class__.__name__}") from exc
    if not any(table.column_indexes(kind) for kind in _KEY_KINDS):
        raise ValueError(
            "正本に識別キー列（物件ID・物件名・マンション名・商品コード・SKU・商品名・プランID・プラン名 等）が見つかりません。"
            "列名を確認してアップロードしてください。"
        )
    return table


def with_extra_key_columns(table: ParsedMasterTable, column_names: tuple[str, ...] | list[str]) -> ParsedMasterTable:
    """列名が一致する列（大文字小文字・空白・全角半角を区別しない完全一致）を識別キー列（ID）に加えた表を返す。

    カスタム列ルールの `key_column` を対象レコードの同定に実際に使うため、エイリアス辞書で識別キー列と認識しない列名
    （「管理No」「社内コード」等）も ID 列として扱う。ID 列の一致は名称列の一致より優先される。
    """
    extra: list[int] = []
    key_cols = {col for kind in _KEY_KINDS for col in table.column_indexes(kind)}
    for name in column_names:
        index = _find_header_index(table, name)
        if index is not None and index not in key_cols and index not in extra:
            extra.append(index)
    if not extra:
        return table
    columns = dict(table.columns)
    columns["key_id"] = tuple(sorted({*columns.get("key_id", ()), *extra}))
    return dataclass_replace(table, columns=columns)


def _without_builtin_columns(table: ParsedMasterTable, cols: set[int]) -> ParsedMasterTable:
    """組み込みの突合（価格・面積・徒歩・属性・鮮度）の対象から指定列を除いた表を返す（識別キー列は除かない）。"""
    if not cols:
        return table
    columns = {
        kind: indexes if kind in _KEY_KINDS else tuple(index for index in indexes if index not in cols)
        for kind, indexes in table.columns.items()
    }
    return dataclass_replace(table, columns=columns)


def validate_selected_row_index(table: ParsedMasterTable, selected_row_index: int | None) -> None:
    """手動選択の行番号（1 始まりのデータ行番号）が正本の範囲内かを検証する。"""
    if selected_row_index is None:
        return
    if not 1 <= selected_row_index <= len(table.rows):
        raise ValueError(f"選択した正本の行番号（{selected_row_index}）が範囲外です（1〜{len(table.rows)}）。")


# ---------------------------------------------------------------------------
# 値の解析・整形
# ---------------------------------------------------------------------------


def _to_int(text: str) -> int:
    return int(text.replace(",", ""))


def _to_decimal(text: str) -> Decimal | None:
    try:
        return Decimal(unicodedata.normalize("NFKC", text or "").replace(",", "").strip())
    except InvalidOperation:
        return None


def _amount_from_match(match: re.Match[str]) -> tuple[int, str] | None:
    """金額表記の一致から (円単位の金額, 表記スタイル) を返す。"""
    if match.group("oku"):
        oku_value = _to_decimal(match.group("oku"))
        if oku_value is None:
            return None
        man = _to_int(match.group("oku_man")) if match.group("oku_man") else 0
        return int((oku_value * Decimal("100000000")).quantize(Decimal("1"))) + man * 10_000, "oku"
    if match.group("man"):
        value = _to_decimal(match.group("man"))
        return (int(value * 10_000), "man") if value is not None else None
    if match.group("yen_symbol"):
        return _to_int(match.group("yen_symbol")), "yen_symbol"
    if match.group("yen"):
        return _to_int(match.group("yen")), "yen"
    return None


def _format_yen(amount: int, style: str) -> str:
    if style == "oku" and amount >= 100_000_000 and amount % 10_000 == 0:
        oku, rest = divmod(amount, 100_000_000)
        return f"{oku}億{rest // 10_000:,}万円" if rest else f"{oku}億円"
    if style in {"oku", "man"} and amount % 10_000 == 0:
        return f"{amount // 10_000:,}万円"
    if style == "yen_symbol":
        return f"¥{amount:,}"
    return f"{amount:,}円"


def _header_units(header: str) -> str:
    """列名の単位（括弧書き「販売価格(万円)」と末尾の単位「価格万円」「専有面積坪」の両方）を返す。"""
    name, units = _normalize_header(header)
    _, suffix = _strip_header_unit(name)
    return f"{units} {suffix}".strip() if suffix else units


def _header_multiplier(header: str) -> int:
    units = _header_units(header)
    if "億円" in units:
        return 100_000_000
    if "万円" in units or units.strip() == "万":
        return 10_000
    if "千円" in units:
        return 1_000
    return 1


def _master_yen(value: str, header: str) -> int | None:
    norm = unicodedata.normalize("NFKC", value or "").replace(" ", "")
    match = _AMOUNT_RE.fullmatch(norm)
    if match:
        parsed = _amount_from_match(match)
        return parsed[0] if parsed else None
    number = _to_decimal(norm.rstrip("円"))
    if number is None:
        return None
    return int(number * _header_multiplier(header))


def _master_number(value: str, header: str, *, kind: str) -> Decimal | None:
    norm = unicodedata.normalize("NFKC", value or "").replace(",", "").strip()
    number_match = re.search(r"\d+(?:\.\d+)?", norm)
    if number_match is None:
        return None
    number = Decimal(number_match.group(0))
    units = _header_units(header)
    if kind == "area" and ("坪" in units or norm.endswith("坪")):
        return (number * Decimal(str(_SQM_PER_TSUBO))).quantize(Decimal("0.01"))
    if kind == "road_distance" and ("km" in units or norm.endswith("km")):
        return number * 1000
    return number


def _parse_date(value: str) -> date | None:
    """西暦（2026-12-01 / 2026年12月1日）と和暦（令和6年12月1日・令和元年…・平成・昭和）の日付を解析する。"""
    norm = unicodedata.normalize("NFKC", value or "")
    western = _DATE_RE.search(norm)
    era = _ERA_DATE_RE.search(norm)
    try:
        if era is not None and (western is None or era.start() <= western.start()):
            era_year = 1 if era.group("ey") == "元" else int(era.group("ey"))
            return date(_ERA_OFFSETS[era.group("era")] + era_year, int(era.group("m")), int(era.group("d")))
        if western is not None:
            return date(int(western.group("y")), int(western.group("m")), int(western.group("d")))
    except ValueError:
        return None
    return None


def _format_era_date(value: date, pad: bool) -> str:
    era = next((name for name, begin in _ERA_STARTS if value >= begin), None)
    if era is None:
        return value.isoformat()
    era_year = value.year - _ERA_OFFSETS[era]
    year_text = "元" if era_year == 1 else str(era_year)
    month = f"{value.month:02d}" if pad else str(value.month)
    day = f"{value.day:02d}" if pad else str(value.day)
    return f"{era}{year_text}年{month}月{day}日"


def _zero_padded(match: re.Match[str]) -> bool:
    """原稿の日付表記が月・日をゼロ埋め（01 等）しているか。"""
    return any(part.startswith("0") and len(part) == 2 for part in (match.group("m"), match.group("d")))


def _format_date_like(value: date, observed: str) -> str:
    norm = unicodedata.normalize("NFKC", observed or "")
    era = _ERA_DATE_RE.search(norm)
    if era is not None:
        return _format_era_date(value, pad=_zero_padded(era))
    match = _DATE_RE.search(norm)
    if match is None:
        return value.isoformat()
    pad = _zero_padded(match)
    month = f"{value.month:02d}" if pad else str(value.month)
    day = f"{value.day:02d}" if pad else str(value.day)
    if "年" in match.group(0):
        return f"{value.year}年{month}月{day}日"
    separator = "/" if "/" in match.group(0) else ("." if "." in match.group(0) else "-")
    return f"{value.year}{separator}{month}{separator}{day}"


def _format_number(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _norm_compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).lower()


def _same_transaction_type(observed: str, expected: str) -> bool:
    obs = re.sub(r"[()（）]", "", _norm_compact(observed))
    exp = re.sub(r"[()（）]", "", _norm_compact(expected))
    if obs == exp:
        return True
    return any(obs in group and exp in group for group in _TRANSACTION_SYNONYMS)


# ---------------------------------------------------------------------------
# レコード同定・適用範囲
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _KeyOccurrence:
    line_idx: int
    start: int
    end: int
    row_index: int
    kind: FieldKind


@dataclass(slots=True)
class MasterReconcileResult:
    """正本突合の結果（案件へ保存するサマリ・指摘・正本の値と一致を確認した計算チェック対象の行と文字範囲）。

    `walk_checked_spans` / `area_checked_spans` は正本の値と一致を確認した徒歩分数・坪換算の記載の範囲（1 始まり行番号 → 文字範囲）。
    呼び出し側は、これらと正本セル値への置換案を出した正本突合指摘と同一範囲の計算チェック（RE-CALC-WALK / RE-CALC-AREA）だけを置き換える。
    `price_checked_spans` は正本の価格列を 1 つに特定して実際に突合した（一致・不一致を判定した）価格の記載範囲で、呼び出し側は
    この範囲と重なる金額だけ自由記述規程の金額近似突合（BYOD-PRICE）を省略する（正本が突合していない金額・突合する列を
    特定できない金額の BYOD-PRICE は残す）。
    `price_evaluated` は正本の価格列で対象レコードを突合したか（価格列のある正本で対象レコードを特定できたか）。
    """

    summary: MasterDatasetSummary
    findings: list[ReviewFinding] = field(default_factory=list)
    walk_checked_lines: set[int] = field(default_factory=set)
    area_checked_lines: set[int] = field(default_factory=set)
    walk_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    area_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_evaluated: bool = False


@dataclass(frozen=True, slots=True)
class _KeyMatcher:
    pattern: re.Pattern[str]
    needle: str
    numeric: bool


def _key_matcher(value: str, kind: FieldKind) -> _KeyMatcher | None:
    """識別キー値の照合条件。

    3 文字以上の値、または数字を含む 2 文字以上の英数字 ID コードだけを照合する。英数字 ID・数字のみの ID とも、
    前後に英数字・`_`・`.`・`-` が隣接する出現（枝番・版数・拡張子: `A01-2` / `A01.2` / `A010` / `123456-2`）には一致させない
    （文末の句点として `.` の後に識別子の文字が続かない場合だけは許容する）。数字のみの ID は 6 桁以上に限り、
    桁区切り（`,` + 数字）が続く出現も除外する（金額・面積との区別は `_numeric_key_context_ok` で行う）。
    """
    norm = unicodedata.normalize("NFKC", value or "").strip()
    if not norm:
        return None
    is_code = bool(_ASCII_TOKEN_RE.fullmatch(norm))
    if norm.isdigit() and len(norm) < 6:
        return None
    if len(norm) < 3 and not (kind == "key_id" and is_code and len(norm) >= 2 and any(ch.isdigit() for ch in norm)):
        return None
    escaped = re.escape(norm)
    if norm.isdigit():
        pattern = re.compile(rf"(?<![A-Za-z0-9_.,\-]){escaped}(?![A-Za-z0-9_\-]|[.,][A-Za-z0-9_])")
        return _KeyMatcher(pattern, norm, numeric=True)
    if is_code:
        pattern = re.compile(rf"(?<![A-Za-z0-9_.\-]){escaped}(?![A-Za-z0-9_\-]|\.[A-Za-z0-9_])", re.IGNORECASE)
        return _KeyMatcher(pattern, norm, numeric=False)
    return _KeyMatcher(re.compile(escaped), norm, numeric=False)


def _numeric_key_context_ok(line_norm: str, start: int, end: int) -> bool:
    """数字のみの識別キーの出現が ID として書かれているか（直前に ID ラベルがあれば可、金額・計測値の単位が続けば不可）。"""
    before = line_norm[max(0, start - 12) : start]
    if _NUMERIC_KEY_LABEL_BEFORE_RE.search(before):
        return True
    if _CURRENCY_BEFORE_RE.search(before):
        return False
    return _NUMERIC_KEY_UNIT_AFTER_RE.match(line_norm[end : end + 8]) is None


def _drop_contained_occurrences(occurrences: list[_KeyOccurrence]) -> list[_KeyOccurrence]:
    """他レコードのより長いキーに完全に含まれる出現（「パークタワー」⊂「パークタワー品川」）を除外する。

    行ごとに (開始位置昇順, 終了位置降順) で走査し、それまでの出現のうち終了位置が最大のもの（レコード別に上位 2 件）
    だけを保持して包含を判定するため、出現数 N に対して O(N log N) で済む。
    """
    by_line: dict[int, list[_KeyOccurrence]] = {}
    for occ in occurrences:
        by_line.setdefault(occ.line_idx, []).append(occ)
    kept: list[_KeyOccurrence] = []
    for line_occs in by_line.values():
        line_occs.sort(key=lambda o: (o.start, -o.end))
        # (end, -start, row_index): 終了位置が大きく、同じなら開始位置が小さい（長い）ものを優先
        best: tuple[int, int, int] | None = None
        second: tuple[int, int, int] | None = None
        for occ in line_occs:
            container = best if best is not None and best[2] != occ.row_index else second
            contained = (
                container is not None
                and container[0] >= occ.end
                and container[0] + container[1] > occ.end - occ.start
            )
            if not contained:
                kept.append(occ)
            candidate = (occ.end, -occ.start, occ.row_index)
            if best is None:
                best = candidate
            elif candidate[2] == best[2]:
                best = max(best, candidate)
            elif candidate[:2] > best[:2]:
                second, best = best, candidate
            elif second is None or candidate[:2] > second[:2]:
                second = candidate
    kept.sort(key=lambda o: (o.line_idx, o.start, o.row_index))
    return kept


def _find_key_occurrences(table: ParsedMasterTable, match_lines: list[_MatchLine]) -> list[_KeyOccurrence]:
    norm_document = "\n".join(line.norm for line in match_lines)
    lowered_document = norm_document.lower()
    occurrences: list[_KeyOccurrence] = []
    for row in table.rows:
        for kind in _KEY_KINDS:
            for col in table.column_indexes(kind):
                matcher = _key_matcher(row.values[col], kind)
                if matcher is None:
                    continue
                # 文書全体での部分一致を先に確認し、出現しないキーは行ごとの正規表現走査を省く（2,000 行 × 長文対策）
                if matcher.needle.lower() not in lowered_document:
                    continue
                for line_idx, line in enumerate(match_lines):
                    for found in matcher.pattern.finditer(line.norm):
                        if _splits_normalized_expansion(line.starts, line.ends, found.start(), found.end()):
                            continue
                        if matcher.numeric and not _numeric_key_context_ok(line.norm, found.start(), found.end()):
                            continue
                        occurrences.append(_KeyOccurrence(line_idx, found.start(), found.end(), row.row_index, kind))
    return _drop_contained_occurrences(occurrences)


def _record_key(table: ParsedMasterTable, row: MasterRow) -> str:
    parts: list[str] = []
    for kind in _KEY_KINDS:
        for col in table.column_indexes(kind):
            value = row.values[col].strip()
            if value and value not in parts:
                parts.append(value)
    return " ".join(parts)[:120]


def _row_preview(table: ParsedMasterTable, row: MasterRow) -> str:
    key_cols = {col for kind in _KEY_KINDS for col in table.column_indexes(kind)}
    extras = [
        f"{table.headers[col]}: {value}"
        for col, value in enumerate(row.values)
        if value and col not in key_cols
    ]
    return " / ".join(extras)[:_PREVIEW_CHARS]


def _candidate_entry(table: ParsedMasterTable, row: MasterRow) -> dict[str, object]:
    return {"row_index": row.row_index, "key": _record_key(table, row), "preview": _row_preview(table, row)}


def _heading_level(line: str) -> int:
    stripped = line.strip()
    if not stripped.startswith("#"):
        return 0
    return len(stripped) - len(stripped.lstrip("#"))


def _block_lines(
    anchor: int,
    total: int,
    boundaries: set[int],
    headings: dict[int, int],
    blank: set[int],
) -> set[int]:
    """キー行から下方向は他レコードのキー行・見出しの手前まで、上方向は空行・見出し・他キー行の手前まで（各 ±15 行）。"""
    lines = {anchor}
    for idx in range(anchor + 1, min(total, anchor + MASTER_SCOPE_WINDOW_LINES + 1)):
        if idx in boundaries or idx in headings:
            break
        lines.add(idx)
    for idx in range(anchor - 1, max(-1, anchor - MASTER_SCOPE_WINDOW_LINES - 1), -1):
        if idx in boundaries or idx in headings or idx in blank:
            break
        lines.add(idx)
    return lines


def _anchor_sections(anchor_lines: set[int], total: int, headings: dict[int, int]) -> set[int]:
    """キー出現行が属する見出し区間（下位見出しを含む）、見出しがなければキー行の前後 ±15 行を返す。"""
    section: set[int] = set()
    for anchor in anchor_lines:
        heading_idx = max((idx for idx in headings if idx <= anchor), default=None)
        if heading_idx is None:
            section |= set(range(max(0, anchor - MASTER_SCOPE_WINDOW_LINES), min(total, anchor + MASTER_SCOPE_WINDOW_LINES + 1)))
            continue
        level = headings[heading_idx]
        section_end = next((idx for idx in sorted(headings) if idx > heading_idx and headings[idx] <= level), total)
        section |= set(range(heading_idx, section_end))
    return section


def _record_scope(
    anchor_lines: set[int],
    other_key_lines: set[int],
    total: int,
    headings: dict[int, int],
    blank: set[int],
) -> set[int]:
    """レコードのキー出現行から突合範囲を求める（見出し区間が他レコードを含まなければ区間全体、含めばキー周辺ブロック）。"""
    scope: set[int] = set()
    for anchor in sorted(anchor_lines):
        heading_idx = max((idx for idx in headings if idx <= anchor), default=None)
        if heading_idx is not None:
            level = headings[heading_idx]
            section_end = next(
                (idx for idx in sorted(headings) if idx > heading_idx and headings[idx] <= level),
                total,
            )
            section = set(range(heading_idx, section_end))
            if not (section & (other_key_lines - anchor_lines)):
                scope |= section
                continue
        scope |= _block_lines(anchor, total, other_key_lines - {anchor}, headings, blank)
    return scope


def _item_blocks(doc_lines: list[str], blank: set[int]) -> list[tuple[int, int]]:
    """見出しのない原稿を空行で区切ったブロック [開始, 終了) を返す（識別ラベル行で始まるブロックが 2 つ以上ある場合だけ）。"""
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    for idx in range(len(doc_lines) + 1):
        if idx == len(doc_lines) or idx in blank:
            if start is not None:
                blocks.append((start, idx))
                start = None
        elif start is None:
            start = idx
    labelled = sum(
        1 for block_start, _ in blocks if _ITEM_LABEL_LINE_RE.match(unicodedata.normalize("NFKC", doc_lines[block_start]))
    )
    return blocks if labelled >= 2 else []


def _is_item_heading(line: str) -> bool:
    return bool(_ITEM_HEADING_RE.search(unicodedata.normalize("NFKC", line)))


def _document_has_multiple_items(doc_lines: list[str], headings: dict[int, int], blank: set[int]) -> bool:
    """複数の物件・商品を並べた原稿か（物件A / 別物件 等の見出しが 2 つ以上、または識別ラベルで始まるブロックが 2 つ以上）。"""
    if sum(1 for idx in headings if _is_item_heading(doc_lines[idx])) >= 2:
        return True
    return not headings and len(_item_blocks(doc_lines, blank)) >= 2


def _single_record_scope(
    anchor_lines: set[int],
    doc_lines: list[str],
    headings: dict[int, int],
    blank: set[int],
) -> set[int]:
    """原稿に対象レコードのキーだけが出現する場合の突合範囲（対象セクション）を返す。

    - キーが見出し区間内にあり、キーが見出しそのものに含まれる（物件名の見出し）か、対象外の見出しに別の物件・商品を
      表す見出し（物件B / 別物件 / プラン2 等）がある場合は、キーが属する見出し区間（下位見出しを含む）だけを対象にする
    - キーが最初の見出しより前（冒頭）にだけあり、別の物件・商品を表す見出しが複数並ぶ原稿は冒頭部分だけを対象にする
    - 見出しのない原稿で、識別ラベル行（物件名: / 物件A: 等）で始まるブロックが複数ある場合はキーを含むブロックだけを対象にする
    - それ以外（単一の物件・商品の原稿、冒頭のタイトルにだけキーがある原稿）は原稿全体を対象にする
    対象外の行の記載は、正本にない別物件・別商品の可能性があるため自動置換しない（`MASTER-SCOPE-AMBIGUOUS`）。
    """
    total = len(doc_lines)
    everything = set(range(total))
    headed = {anchor for anchor in anchor_lines if any(idx <= anchor for idx in headings)}
    if headed:
        sections = _anchor_sections(headed, total, headings)
        named_by_heading = any(anchor in headings for anchor in headed)
        other_items = any(_is_item_heading(doc_lines[idx]) for idx in headings if idx not in sections)
        return sections if named_by_heading or other_items else everything
    if headings:
        # キーが冒頭（最初の見出しより前）にだけある: 物件A / 物件B 等の見出しが並ぶ原稿なら冒頭部分だけを対象にする
        return set(range(min(headings))) if _document_has_multiple_items(doc_lines, headings, blank) else everything
    blocks = _item_blocks(doc_lines, blank)
    if blocks:
        return {
            idx
            for block_start, block_end in blocks
            if any(block_start <= anchor < block_end for anchor in anchor_lines)
            for idx in range(block_start, block_end)
        }
    return everything


def _norm_identifier(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip().rstrip("._-").casefold()


def _identifier_declarations(
    match_lines: list[_MatchLine],
    headings: dict[int, int],
    table: ParsedMasterTable,
    row: MasterRow,
) -> tuple[set[int], dict[str, set[int]]]:
    """原稿が明記する物件・商品の識別子（物件ID: B02 / SKU: X-1 等・見出しの「物件名: …」）を対象レコードと照合する。

    戻り値は (対象レコードと同じ識別子を明記した行, 対象レコードと異なる識別子（原稿の表記）→ 明記した行)。
    対象レコードに比較できる識別キーの値がない種類（ID 列のない正本での ID 表記等）は判定しない。物件名・商品名は
    見出し行の明記だけを対象にし、正本の名称と包含関係にあれば同じレコードとみなす。
    """
    own_ids = {_norm_identifier(row.values[col]) for col in table.column_indexes("key_id")} - {""}
    own_names = {_norm_compact(row.values[col]) for col in table.column_indexes("key_name")} - {""}
    same: set[int] = set()
    foreign: dict[str, set[int]] = {}
    display: dict[str, str] = {}

    def _foreign(key: str, text: str, idx: int) -> None:
        label = display.setdefault(key, text)
        foreign.setdefault(label, set()).add(idx)

    for idx, line in enumerate(match_lines):
        if own_ids:
            for found in _ID_DECLARATION_RE.finditer(line.norm):
                text = found.group("val").rstrip("._-")
                value = _norm_identifier(text)
                if not value:
                    continue
                if value in own_ids:
                    same.add(idx)
                else:
                    _foreign(value, text, idx)
        if own_names and idx in headings:
            for found in _NAME_DECLARATION_RE.finditer(line.norm):
                value = _norm_compact(found.group("val"))
                if len(value) < 2:
                    continue
                if any(value in name or name in value for name in own_names):
                    same.add(idx)
                else:
                    _foreign(value, found.group("val"), idx)
    return same, foreign


def _unlisted_record_scope(
    declared: dict[str, set[int]],
    anchor_lines: set[int],
    boundaries: set[int],
    total: int,
    headings: dict[int, int],
    blank: set[int],
) -> set[int]:
    """正本にない別の識別子を明記した区間（見出し区間・識別子周辺ブロック）を返す（対象レコードの自動置換範囲から除く）。"""
    lines: set[int] = set()
    for declared_lines in declared.values():
        own = declared_lines - anchor_lines
        if own:
            lines |= _record_scope(own, anchor_lines | (boundaries - own), total, headings, blank)
    return lines


def _declared_elsewhere_lines(
    total: int,
    target_lines: set[int],
    foreign_lines: set[int],
    content_lines: set[int],
) -> set[int]:
    """原稿の上から順に直近で明記された識別子を追跡し、対象レコード以外が所有する行・帰属が曖昧な行を返す。

    別の識別子（物件ID: B02 等）を明記した行以降は、下位見出し（# 概要 等）や行数にかかわらず、対象レコードの識別子を
    改めて明記するまで別の識別子の記載とする。対象レコードと別の識別子が本文を挟まずに併記されている（同じ行・連続する
    見出し・どちらも「# 概要」より前に並ぶ 等）場合は、以降の記載の帰属が曖昧なため同じく対象レコードの範囲から除く。
    """
    elsewhere: set[int] = set()
    owner: str | None = None
    group: set[str] = set()
    group_open = False
    for idx in range(total):
        kinds = ({"target"} if idx in target_lines else set()) | ({"foreign"} if idx in foreign_lines else set())
        if kinds:
            group = (group if group_open else set()) | kinds
            group_open = True
            owner = "ambiguous" if len(group) > 1 else next(iter(group))
        elif idx in content_lines:
            group_open = False
        if owner in {"foreign", "ambiguous"}:
            elsewhere.add(idx)
    return elsewhere


def _downgrade_for_identifier_mismatch(builder: _FindingBuilder, declared: dict[str, set[int]]) -> None:
    """手動選択した行のキーが原稿になく、原稿が別の識別子を明記している場合に全指摘を確認専用（置換案なし）へ格下げする。"""
    declared_text = " / ".join(sorted(declared))[:80]
    note = (
        f"【識別子の不一致】手動選択した正本レコード「{builder.record_key}」の識別子が原稿になく、原稿には別の識別子"
        f"（{declared_text}）が明記されています。別物件・別商品の記載の可能性があるため自動置換案は提示しません。"
    )
    builder.findings = [
        finding.model_copy(
            update={
                "suggested_replacement": None,
                "requires_evidence": True,
                "issue": f"{note}{finding.issue}"[:480],
            }
        )
        for finding in builder.findings
    ]
    builder.add(
        rule_id="MASTER-SCOPE-AMBIGUOUS",
        category="正本突合（対象レコードの特定）",
        severity="medium",
        title=f"手動選択した正本レコードと原稿の識別子が一致しません（原稿: {declared_text[:40]}）",
        issue=note,
        guidance="正本の行選択が正しいかを確認してください。原稿の物件・商品が正本にない場合は正本を更新してから再審査してください。",
    )


# ---------------------------------------------------------------------------
# フィールド別の決定的突合
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Candidate:
    """原稿中のラベル付き記載 1 件（原文の行・文字範囲と比較用の値）。"""

    line_idx: int
    start: int
    end: int
    observed: str
    value: object
    style: str = ""


@dataclass(frozen=True, slots=True)
class _FieldSpec:
    rule_id: str
    category: str
    field_label: str
    header: str
    expected_display: str
    cell_ref: str
    severity: Literal["high", "medium", "low"]


class _FindingBuilder:
    """正本突合指摘（セル座標付き）を組み立てる。"""

    def __init__(self, table: ParsedMasterTable, row: MasterRow | None, doc_lines: list[str]) -> None:
        self.table = table
        self.row = row
        self.doc_lines = doc_lines
        self.record_key = _record_key(table, row) if row is not None else ""
        self.findings: list[ReviewFinding] = []

    def _citation_text(self, spec: _FieldSpec | None) -> str:
        if spec is None:
            return f"正本 {self.table.filename}（{self.table.sheet_name}）"
        return f"正本 {self.table.filename} / {self.table.citation_ref(spec.cell_ref)}（{spec.header}: {spec.expected_display}）"

    def add(
        self,
        *,
        rule_id: str,
        category: str,
        severity: Literal["high", "medium", "low"],
        title: str,
        issue: str,
        guidance: str,
        spec: _FieldSpec | None = None,
        candidate: _Candidate | None = None,
        replacement: str | None = None,
        requires_evidence: bool = True,
    ) -> None:
        citation = None
        if spec is not None:
            citation = MasterCellCitation(
                filename=self.table.filename,
                sheet_name=self.table.sheet_name,
                cell_ref=spec.cell_ref,
                record_key=self.record_key,
                field_name=spec.header,
                expected_value=spec.expected_display[:200],
                observed_value=(candidate.observed if candidate is not None else "")[:200],
            )
        if candidate is not None:
            line_text = self.doc_lines[candidate.line_idx]
            location = _extract_section_context(self.doc_lines, candidate.line_idx)
            anchor = {
                "line_number": candidate.line_idx + 1,
                "match_start": candidate.start,
                "match_end": candidate.end,
                "original_excerpt": line_text[candidate.start : candidate.end],
            }
        else:
            location = "文書全体（正本突合）"
            anchor = {"line_number": None, "match_start": None, "match_end": None, "original_excerpt": ""}
        self.findings.append(
            ReviewFinding(
                finding_id=f"MST-{len(self.findings) + 1:03d}",
                rule_id=rule_id,
                category=category,
                severity=severity,
                title=title[:160],
                location=location,
                issue=issue[:480],
                evidence_source="master_data",
                evidence_citation=self._citation_text(spec)[:240],
                evidence_state="deterministic",
                requires_evidence=requires_evidence or replacement is None,
                suggested_replacement=sanitize_xml_text(replacement)[:200] if replacement else None,
                suggested_guidance=guidance[:380],
                detection_tier="master_data",
                master_citation=citation,
                **anchor,
            )
        )


def _emit_field_findings(
    builder: _FindingBuilder,
    spec: _FieldSpec,
    in_scope: list[_Candidate],
    unassigned: list[_Candidate],
    is_match,
    replacement_for,
    *,
    issue_suffix: str = "",
    other_match_in_scope: bool = False,
) -> None:
    """候補の一致状況に応じて不一致指摘・確認指摘を出す（誤置換防止のため値が揃わない場合は根拠確認必須）。

    範囲内の記載は一致しているものがあっても 1 件ずつ独立に評価し、不一致の記載を見逃さない。

    - 範囲内の記載がすべて正本と不一致で同一値 → 正本セル値への置換案付き（根拠確認不要）
    - 範囲内に複数の異なる値があり、いずれも正本と不一致 → 置換案付きだが根拠確認必須
    - 範囲内に正本と一致する記載もある（`other_match_in_scope` を含む）→ 別項目の可能性があるため置換案なし・
      重大度 medium の確認指摘
    - どのレコードにも帰属できない範囲外の不一致記載 → `MASTER-SCOPE-AMBIGUOUS`（置換案なし）
    """
    mismatching = [c for c in in_scope if not is_match(c)]
    if mismatching:
        any_match = other_match_in_scope or len(mismatching) < len(in_scope)
        distinct = {_norm_compact(c.observed) for c in mismatching}
        for candidate in mismatching:
            if any_match:
                builder.add(
                    rule_id=spec.rule_id,
                    category=spec.category,
                    severity="medium",
                    title=f"{spec.field_label}「{candidate.observed}」が正本（{spec.expected_display}）と不一致（別項目の可能性）",
                    issue=(
                        f"対象レコード「{builder.record_key}」の範囲内に正本と一致する{spec.field_label}の記載もありますが、"
                        f"「{candidate.observed}」は正本セル値「{spec.expected_display}」と異なります。別の項目・別住戸の記載か確認してください。"
                        f"{issue_suffix}"
                    ),
                    guidance="別項目の記載であれば却下し、対象レコードの記載であれば正本セル値へ修正してください。",
                    spec=spec,
                    candidate=candidate,
                    replacement=None,
                )
                continue
            builder.add(
                rule_id=spec.rule_id,
                category=spec.category,
                severity=spec.severity,
                title=f"{spec.field_label}が正本と不一致（原稿「{candidate.observed}」→ 正本「{spec.expected_display}」）",
                issue=(
                    f"原稿の{spec.field_label}「{candidate.observed}」が、正本（{builder.table.filename} / "
                    f"{builder.table.citation_ref(spec.cell_ref)}）の「{spec.expected_display}」と一致しません。{issue_suffix}"
                ),
                guidance=f"正本セル値に合わせて「{replacement_for(candidate)}」へ修正してください（正本が最新であることを確認のうえ採用）。",
                spec=spec,
                candidate=candidate,
                replacement=replacement_for(candidate),
                requires_evidence=len(distinct) > 1,
            )
    unassigned_mismatch = [c for c in unassigned if not is_match(c)]
    if unassigned_mismatch:
        first = unassigned_mismatch[0]
        observed_list = " / ".join(dict.fromkeys(c.observed for c in unassigned_mismatch))
        builder.add(
            rule_id="MASTER-SCOPE-AMBIGUOUS",
            category="正本突合（適用範囲の確認）",
            severity="medium",
            title=f"どの物件・商品の記載か特定できない{spec.field_label}（{observed_list[:60]}）",
            issue=(
                f"複数の物件・商品を含む原稿で、対象レコード「{builder.record_key}」の範囲外にある{spec.field_label}"
                f"「{observed_list[:120]}」がどのレコードの記載か特定できません（正本値: {spec.expected_display}）。"
                "誤置換を防ぐため自動置換案は提示しません。"
            ),
            guidance="記載がどの物件・商品のものかを確認し、必要であれば該当レコードの正本値へ手動で修正してください。",
            spec=spec,
            candidate=first,
            replacement=None,
        )


def _field_spec(
    table: ParsedMasterTable,
    row: MasterRow,
    col: int,
    *,
    rule_id: str,
    category: str,
    label: str,
    severity: Literal["high", "medium", "low"],
    expected_display: str | None = None,
) -> _FieldSpec:
    return _FieldSpec(
        rule_id=rule_id,
        category=category,
        field_label=label,
        header=table.headers[col],
        expected_display=expected_display if expected_display is not None else row.values[col],
        cell_ref=row.cell_refs[col],
        severity=severity,
    )


def _label_alternation(labels: list[str]) -> str:
    unique = sorted({label for label in labels if label}, key=len, reverse=True)
    return "(?:" + "|".join(re.escape(label) for label in unique) + ")"


def _header_label(header: str) -> str:
    """原稿の記載と照合する列のラベル（括弧書き・末尾の単位を除去: 専有面積㎡ → 専有面積・価格万円 → 価格）を返す。"""
    norm = unicodedata.normalize("NFKC", header or "")
    label = re.sub(r"\s+", "", _UNIT_PAREN_RE.sub("", norm)).strip()
    return _strip_header_unit(label)[0] or label


def _price_family(label: str) -> str:
    """価格列の種類（list=定価・希望小売価格 / base=税抜 / rent=賃料 / fee=管理費 / sale=販売価格）を返す。"""
    for family in _PRICE_SPECIFIC_FAMILIES:
        if any(alias in label for alias in _PRICE_FAMILY_LABELS[family]):
            return family
    return "sale"


def _label_span_accepted(foreign_re: re.Pattern[str] | None):
    """記載のラベルが別種類のより長いラベルの一部（「通常価格」の「価格」等）でない場合だけ受け付ける判定関数を返す。"""

    def _accept(line: _MatchLine, found: re.Match[str]) -> bool:
        if foreign_re is None:
            return True
        label_start, label_end = found.span("label")
        return not any(
            start <= label_start and label_end <= end and (end - start) > (label_end - label_start)
            for start, end in (m.span() for m in foreign_re.finditer(line.norm))
        )

    return _accept


@dataclass(frozen=True, slots=True)
class _PriceColumn:
    col: int
    expected: int
    label: str
    family: str
    tax: str  # "incl"（税込）/ "excl"（税抜・税別・本体価格）/ ""（区分の明記なし）


def _tax_kind(text: str) -> str:
    """税区分の表記（税込 → "incl" / 税抜・税別・本体・+税 → "excl" / なし → ""）を返す。"""
    if "税込" in text:
        return "incl"
    return "excl" if _TAX_EXCL_RE.search(text) else ""


@dataclass(frozen=True, slots=True)
class _PriceObservation:
    """原稿の価格記載 1 件の金額（円）・ラベル・税区分（"incl" / "excl" / ""＝区分の明記なし）。"""

    amount: int
    label: str
    tax: str


def _clause_tax_kind(text: str) -> str:
    incl = bool(_CLAUSE_TAX_INCL_RE.search(text))
    excl = bool(_CLAUSE_TAX_EXCL_RE.search(text))
    if incl == excl:
        return ""
    return "incl" if incl else "excl"


def _price_clause_tax(text: str, start: int, end: int) -> str:
    """価格記載と同じ句（直前の区切り記号・金額の後ろから、次の区切り記号・金額の手前まで）にある税区分の表記を返す。

    直前の金額の直後に付く後置・括弧書きの税区分（「定価: 15,400円（税込） 価格: 12,000円」の「（税込）」）は
    前の金額のものとして除き、句の中に税込と税抜（税別）の両方の表記がある場合は区分不明（""）とする。
    """
    head = text[:start]
    sep_start = max((head.rfind(sep) for sep in _PRICE_CLAUSE_SEPARATORS), default=-1) + 1
    prev_amount_end = max((m.end() for m in _AMOUNT_RE.finditer(head)), default=0)
    clause_start = max(sep_start, prev_amount_end)
    before = head[clause_start:]
    if prev_amount_end >= sep_start and prev_amount_end > 0:
        before = _TAX_WORD_AFTER_PREV_AMOUNT_RE.sub("", before)
    tail = text[end:]
    cut = min((pos for sep in _PRICE_CLAUSE_SEPARATORS if (pos := tail.find(sep)) != -1), default=len(tail))
    next_amount = _AMOUNT_RE.search(tail)
    after = tail[:cut]
    if next_amount is not None and next_amount.start() < cut:
        after = _TAX_WORD_BEFORE_AMOUNT_RE.sub("", tail[: next_amount.start()])
    kinds = {_clause_tax_kind(before), _clause_tax_kind(after)} - {""}
    return kinds.pop() if len(kinds) == 1 else ""


def _candidate_tax(found: re.Match[str]) -> str:
    """原稿の価格記載の税区分を、ラベルが汎用（価格）か種類別（販売価格）かにかかわらず記載そのものの句から判定する。

    金額前後の括弧書き・前置・後置の明記、ラベル（税込価格・本体価格 等）、同じ句にある税区分の表記の順に判定し、
    いずれにも明記がなければ区分不明（""）を返す。
    """
    explicit = "".join(found.group(name) or "" for name in _PRICE_TAX_GROUPS)
    kind = _tax_kind(explicit) or _tax_kind(found.group("label"))
    if kind:
        return kind
    return _price_clause_tax(found.string, found.start(), found.end())


def _price_observation(found: re.Match[str]) -> tuple[_PriceObservation, str] | None:
    parsed = _amount_from_match(found)
    if parsed is None:
        return None
    amount, style = parsed
    return _PriceObservation(amount, found.group("label"), _candidate_tax(found)), style


def _label_price_families(label: str) -> set[str]:
    """原稿の価格ラベルが表しうる価格列の種類（汎用の価格・販売価格は販売価格と税抜の本体価格、その他は同じ種類だけ）。

    定価・賃料・管理費・共益費などの種類別の価格列は、その種類のラベルが付いた記載とだけ突合する。
    """
    if label in _GENERIC_PRICE_LABELS:
        return {"sale", "base"}
    family = _price_family(label)
    return {"sale", "base"} if family == "sale" else {family}


def _pick_tax_columns(columns: list[_PriceColumn], tax: str) -> list[_PriceColumn]:
    """記載の税区分と両立する価格列（税抜の記載は税抜列、税込・区分不明の記載は税込列、なければ区分の明記がない列）。"""
    if tax == "excl":
        return [c for c in columns if c.tax == "excl"]
    return [c for c in columns if c.tax == "incl"] or [c for c in columns if c.tax == ""]


def _price_column_label(column: _PriceColumn) -> str:
    label = column.label or "価格"
    if column.tax == "incl" and "税込" not in label:
        return f"{label}（税込）"
    if column.tax == "excl" and not _TAX_EXCL_RE.search(label):
        return f"{label}（税抜）"
    return label


def _price_columns(table: ParsedMasterTable, row: MasterRow) -> list[_PriceColumn]:
    """対象レコードの価格列（正の金額を持つ列）を種類・税区分付きで返す（税抜の販売価格は本体価格の種類とする）。"""
    columns: list[_PriceColumn] = []
    for col in table.column_indexes("price"):
        header = table.headers[col]
        expected = _master_yen(row.values[col], header)
        if expected is None or expected <= 0:
            continue
        label = _header_label(header)
        tax = _tax_kind(unicodedata.normalize("NFKC", header or ""))
        family = _price_family(label)
        if tax == "excl" and family == "sale":
            family = "base"
        columns.append(_PriceColumn(col, expected, label, family, tax))
    return columns


def _check_price(ctx: _CheckContext, row: MasterRow) -> None:
    """原稿の価格記載を 1 件ずつ、ラベルの種類と記載そのものの税区分が両立する正本の価格列へ割り当てて突合する。

    - 汎用ラベル（価格・価額）と販売価格系のラベルは販売価格・税抜（本体）価格の列とだけ、定価・賃料・管理費・共益費 等は
      同じ種類の列とだけ突合する（管理費・共益費の列しかない正本は「価格: …」の記載を突合しない）
    - 税抜・税別と明記した記載は税抜列、税込と明記した記載は税込列（なければ区分の明記がない列）とだけ突合する
      （「価格: 13,200円（税別）」を税込価格 13,200円と一致扱いにしない）。正本に税抜列がなければ税抜の記載は突合しない
    - 区分の明記がない記載は、正本に税込列と税抜（税別）列の両方があれば税区分を特定できないため確認専用にする
      （税込列の値と一致する記載は総額表示として指摘しない）
    - 候補の列が複数あり特定できない記載は、いずれの正本値とも一致しない場合に確認専用の指摘を出す
    突合する列を 1 つに特定して比較した記載の範囲だけを `ctx.price_spans` に記録する（自由記述規程の BYOD-PRICE の重複排除用）。
    カスタム列ルールが比較列にした価格列は、ルールが突合した記載をルールの指摘に任せ、ルールのラベルで拾えない記載
    （「価格: …」「税込価格: …」等）だけをルールの許容誤差（Decimal・円単位）で突合する。
    """
    columns = _price_columns(ctx.table, row)
    if not columns:
        return
    ctx.price_evaluated = True

    def _price_match(col: int, amount: int, expected: int) -> bool:
        return ctx.within_column_tolerance(col, Decimal(amount), Decimal(expected))

    all_labels = {label for labels in _PRICE_FAMILY_LABELS.values() for label in labels} | {c.label for c in columns if c.label}
    labels_re = _label_alternation(sorted(all_labels))
    pattern = re.compile(rf"(?P<label>{labels_re}){_PRICE_TAIL}")
    in_scope, unassigned = ctx.collect(pattern, _price_observation, accept=_label_span_accepted(re.compile(labels_re)))

    resolved: dict[int, tuple[list[_Candidate], list[_Candidate]]] = {}
    unresolved: list[tuple[_Candidate, list[_PriceColumn], bool]] = []
    for candidates, scoped in ((in_scope, True), (unassigned, False)):
        for candidate in candidates:
            observation: _PriceObservation = candidate.value
            families = _label_price_families(observation.label)
            family_cols = [c for c in columns if c.family in families or c.label == observation.label]
            if not family_cols:
                continue
            tax_ambiguous = (
                observation.tax == ""
                and any(c.tax == "incl" for c in family_cols)
                and any(c.tax == "excl" for c in family_cols)
            )
            targets: list[_PriceColumn] = []
            if not tax_ambiguous:
                exact = [c for c in family_cols if c.label == observation.label]
                targets = _pick_tax_columns(exact, observation.tax) or _pick_tax_columns(family_cols, observation.tax)
            if len(targets) == 1:
                resolved.setdefault(targets[0].col, ([], []))[0 if scoped else 1].append(candidate)
            elif scoped and (tax_ambiguous or targets or observation.tax != "excl"):
                unresolved.append((candidate, targets or family_cols, tax_ambiguous))

    for column in columns:
        if column.col not in resolved:
            continue
        scoped_candidates, unassigned_candidates = resolved[column.col]
        spec = _field_spec(
            ctx.table, row, column.col, rule_id="MASTER-PRICE-MISMATCH", category="正本突合（価格）",
            label=_price_column_label(column), severity="high", expected_display=_format_yen(column.expected, "man"),
        )
        ctx.record_price_spans(scoped_candidates)
        other_match = False
        if column.col in ctx.custom_tolerances:
            covered = [c for c in scoped_candidates if ctx.covered_by_custom_rule(column.col, c)]
            other_match = any(_price_match(column.col, c.value.amount, column.expected) for c in covered)
            scoped_candidates = [c for c in scoped_candidates if not ctx.covered_by_custom_rule(column.col, c)]
            unassigned_candidates = [c for c in unassigned_candidates if not ctx.covered_by_custom_rule(column.col, c)]
        _emit_field_findings(
            ctx.builder,
            spec,
            scoped_candidates,
            unassigned_candidates,
            lambda c, col=column.col, exp=column.expected: _price_match(col, c.value.amount, exp),
            lambda c, exp=column.expected: _format_yen(exp, c.style),
            issue_suffix="価格の誤表示は不当表示（おとり広告・二重価格表示）のおそれがあります。",
            other_match_in_scope=other_match,
        )

    for candidate, pool, tax_ambiguous in unresolved:
        observation = candidate.value
        if any(c.col in ctx.custom_tolerances and ctx.covered_by_custom_rule(c.col, candidate) for c in pool):
            continue
        listing = " / ".join(f"{_price_column_label(c)}: {_format_yen(c.expected, 'man')}" for c in pool)[:160]
        if tax_ambiguous:
            if any(c.tax == "incl" and _price_match(c.col, observation.amount, c.expected) for c in pool):
                continue
            ctx.builder.add(
                rule_id="MASTER-PRICE-MISMATCH",
                category="正本突合（価格・税区分）",
                severity="medium",
                title=f"税区分の明記がない価格「{candidate.observed}」が税込・税抜のどちらか特定できません（正本: {listing[:60]}）",
                issue=(
                    f"原稿の「{observation.label}」の記載「{candidate.observed}」には税込・税抜（税別）の区分が明記されておらず、"
                    f"正本の税込価格と税抜価格（{listing}）のどちらと突合すべきか特定できません。誤置換を防ぐため自動置換案は提示しません。"
                ),
                guidance="記載が税込・税抜のどちらの価格かを確認し、税区分（総額表示では税込価格）を明記したうえで正本の値へ修正してください。",
                candidate=candidate,
                replacement=None,
            )
            continue
        if any(_price_match(c.col, observation.amount, c.expected) for c in pool):
            continue
        ctx.builder.add(
            rule_id="MASTER-PRICE-MISMATCH",
            category="正本突合（価格）",
            severity="medium",
            title=f"価格「{candidate.observed}」がどの価格項目の記載か特定できません（正本: {listing[:60]}）",
            issue=(
                f"「{observation.label}」の記載「{candidate.observed}」が、正本の価格項目（{listing}）のどの項目・税区分の値か"
                "特定できません。誤置換を防ぐため自動置換案は提示しません。"
            ),
            guidance="記載がどの価格項目（販売価格・定価・賃料・税込/税抜 等）の値かを確認し、ラベルを明記したうえで正本の値へ修正してください。",
            candidate=candidate,
            replacement=None,
        )

def _master_area_tsubo(value: str, header: str) -> Decimal | None:
    """坪単位の面積列（専有面積坪・専有面積(坪)・値が「21.21坪」）なら正本の坪数そのものを返す（㎡単位の列は None）。"""
    norm = unicodedata.normalize("NFKC", value or "").replace(",", "").strip()
    if "坪" not in _header_units(header) and not norm.endswith("坪"):
        return None
    number_match = re.search(r"\d+(?:\.\d+)?", norm)
    return Decimal(number_match.group(0)) if number_match else None


def _check_area(ctx: _CheckContext, row: MasterRow) -> None:
    """面積列ごとに同じラベルの記載（㎡）を突合する（坪単位の列は正本の坪数の表示精度で比較する）。

    ㎡ 列と坪列が同じラベル（専有面積㎡ / 専有面積坪）で並ぶ場合は、同じ記載を二重に指摘しないよう ㎡ 列を優先する。
    """
    area_cols = sorted(
        ctx.table.column_indexes("area"),
        key=lambda col: _master_area_tsubo(row.values[col], ctx.table.headers[col]) is not None,
    )
    checked_labels: set[tuple[str, ...]] = set()
    for col in area_cols:
        expected = _master_number(row.values[col], ctx.table.headers[col], kind="area")
        if expected is None or expected <= 0:
            continue
        header_label = _header_label(ctx.table.headers[col])
        labels = list(_AREA_DEFAULT_LABELS) if header_label in {"面積", "area"} else [header_label]
        label_key = tuple(sorted(labels))
        if label_key in checked_labels:
            continue
        checked_labels.add(label_key)
        pattern = re.compile(_label_alternation(labels) + r"\s*[:：]?\s*(?:約\s*)?(?P<val>" + _NUMBER + _SQM_TAIL + ")")

        def _area_value(found: re.Match[str]) -> Decimal | None:
            return _to_decimal(found.group("num"))

        master_tsubo = _master_area_tsubo(row.values[col], ctx.table.headers[col])
        if master_tsubo is not None:
            # 正本が坪単位: 原稿の㎡を坪へ換算し、正本の坪数の表示精度（21.21坪なら ±0.005坪）で比較する
            exponent = master_tsubo.as_tuple().exponent
            half_unit = Decimal(1).scaleb(exponent if isinstance(exponent, int) and exponent < 0 else 0) / 2
            sqm_per_tsubo = Decimal(str(_SQM_PER_TSUBO))

            def _area_match(c: _Candidate, tsubo: Decimal = master_tsubo, tolerance: Decimal = half_unit) -> bool:
                return abs(Decimal(c.value) / sqm_per_tsubo - tsubo) <= tolerance + Decimal("0.000001")

            expected_display = f"{_format_number(expected)}㎡（正本 {_format_number(master_tsubo)}坪）"
            expected_tsubo = float(master_tsubo)
        else:

            def _area_match(c: _Candidate, exp: Decimal = expected) -> bool:
                return abs(Decimal(c.value) - exp) <= Decimal("0.005")

            expected_display = f"{_format_number(expected)}㎡"
            expected_tsubo = float(expected) / _SQM_PER_TSUBO
        spec = _field_spec(
            ctx.table, row, col, rule_id="MASTER-AREA-MISMATCH", category="正本突合（面積）", label=header_label or "面積",
            severity="high", expected_display=expected_display,
        )
        in_scope, unassigned = ctx.collect(pattern, _area_value)
        ctx.area_lines.update(c.line_idx + 1 for c in in_scope)
        scoped_eval, unassigned_eval, other_match = in_scope, unassigned, False
        is_area_match = _area_match
        tolerance = ctx.custom_tolerances.get(col)
        if tolerance is not None:
            # カスタム列ルールが比較列にした面積列: ルールが突合した記載はルールの指摘に任せ、残りをルールの許容誤差でも一致とみなす
            def _area_match_with_tolerance(
                c: _Candidate, base=_area_match, exp: Decimal = expected, tol: float = tolerance
            ) -> bool:
                return base(c) or _within_tolerance(Decimal(c.value), exp, tol)

            is_area_match = _area_match_with_tolerance
            other_match = any(is_area_match(c) for c in in_scope if ctx.covered_by_custom_rule(col, c))
            scoped_eval = [c for c in in_scope if not ctx.covered_by_custom_rule(col, c)]
            unassigned_eval = [c for c in unassigned if not ctx.covered_by_custom_rule(col, c)]
        _emit_field_findings(
            ctx.builder,
            spec,
            scoped_eval,
            unassigned_eval,
            is_area_match,
            lambda c, exp=expected: f"{_format_number(exp)}㎡",
            issue_suffix="面積の誤表示は物件の内容について誤認させる不当表示のおそれがあります。",
            other_match_in_scope=other_match,
        )
        # 正本の面積から算出した坪数と、同じ記載に併記された坪数の検算（3% 超の乖離）
        tsubo_spec = _FieldSpec(
            rule_id="MASTER-AREA-MISMATCH",
            category="正本突合（面積・坪換算）",
            field_label=f"{header_label or '面積'}（坪換算）",
            header=ctx.table.headers[col],
            expected_display=f"{_format_number(expected)}㎡ ≒ {expected_tsubo:.2f}坪",
            cell_ref=row.cell_refs[col],
            severity="high",
        )
        tsubo_candidates: list[_Candidate] = []
        for candidate in in_scope:
            line = ctx.match_lines[candidate.line_idx]
            norm_after = _norm_offset_after(line, candidate.end)
            tail = _TSUBO_AFTER_RE.match(line.norm[norm_after : norm_after + 24])
            if tail is None:
                continue
            t_start, t_end = norm_after + tail.start("tsubo"), norm_after + tail.end()
            start, end = line.span(t_start, t_end)
            tsubo_candidates.append(
                _Candidate(candidate.line_idx, start, end, line.text[start:end], float(tail.group("tsubo")))
            )
        # 正本の値と一致を確認した坪換算だけを「正本で検算済み」とし、同一範囲の計算チェック（RE-CALC-AREA）を置き換える
        for candidate in tsubo_candidates:
            if abs(candidate.value - expected_tsubo) / max(expected_tsubo, 0.01) <= _TSUBO_TOLERANCE:
                ctx.area_spans.setdefault(candidate.line_idx + 1, []).append((candidate.start, candidate.end))
        for candidate in tsubo_candidates:
            if abs(candidate.value - expected_tsubo) / max(expected_tsubo, 0.01) <= _TSUBO_TOLERANCE:
                continue
            ctx.builder.add(
                rule_id="MASTER-AREA-MISMATCH",
                category=tsubo_spec.category,
                severity="high",
                title=f"坪換算が正本面積と不一致（原稿「{candidate.observed}」→ 正本 {_format_number(expected)}㎡ ≒ {expected_tsubo:.2f}坪）",
                issue=(
                    f"正本の{header_label or '面積'} {_format_number(expected)}㎡ を坪換算（÷{_SQM_PER_TSUBO}）すると {expected_tsubo:.2f}坪ですが、"
                    f"原稿では「{candidate.observed}」と表示されています（許容差 {int(_TSUBO_TOLERANCE * 100)}% 超）。"
                ),
                guidance=f"坪換算を「{expected_tsubo:.2f}坪」へ修正するか坪表記を削除してください（面積はメートル法表示が原則）。",
                spec=tsubo_spec,
                candidate=candidate,
                replacement=f"{expected_tsubo:.2f}坪",
                requires_evidence=False,
            )


def _norm_offset_after(line: _MatchLine, orig_end: int) -> int:
    """原文オフセット orig_end の直後に当たる正規化テキスト上の位置を返す。"""
    for norm_idx, start in enumerate(line.starts):
        if start >= orig_end:
            return norm_idx
    return len(line.norm)


def _station_core(value: str) -> str:
    """駅名の照合用の核を返す。

    小文字化のうえ、括弧書き（南口 等）・末尾の「駅」・前置き（最寄りは）・英字の事業者名（JR）・路線名（山手線 等）を除く
    （「JR山手線品川駅」→「品川」・「西新宿駅」→「西新宿」）。空白・記号で区切られた路線名・事業者名（「JR山手線 新宿駅」・
    「東急東横線「武蔵小杉」駅」）は最後の部分を駅名とする。区切りなしで続く漢字の事業者名・方角は駅名の一部として残す
    （「西武新宿駅」→「西武新宿」・「京王新宿駅」→「京王新宿」）。照合は核の完全一致で行い、部分一致はしない。
    """
    norm = re.sub(r"\([^)]*\)", " ", unicodedata.normalize("NFKC", value or "").strip().lower())
    cut = norm.rfind("駅")
    if cut > 0:
        norm = norm[:cut]
    segments = [segment for segment in _STATION_NAME_SEPARATOR_RE.split(norm) if segment]
    if not segments:
        return ""
    core = _STATION_LEAD_RE.sub("", segments[-1])
    core = _STATION_ASCII_OPERATOR_RE.sub("", core)
    return _STATION_LINE_PREFIX_RE.sub("", core)


def _text_station(text: str) -> str | None:
    """テキスト中で最後に書かれた駅名の核を返す（「最寄駅」・「2駅」等の駅名ではない語は除く、駅名がなければ None）。"""
    for name in reversed([m.group(1) for m in _STATION_MENTION_RE.finditer(unicodedata.normalize("NFKC", text))]):
        core = _station_core(name)
        if core and core not in _STATION_STOPWORDS and not re.search(r"\d", core):
            return core
    return None


def _clause_station(
    doc_lines: list[str], candidate: _Candidate, all_candidates: list[_Candidate]
) -> tuple[str | None, bool]:
    """記載（徒歩表示・道路距離）が属する駅名の核と、前の行から引き継いだ駅名か を返す（駅名を特定できなければ None）。

    同じ行の直前（直前の同種の記載より後ろ）に書かれた駅名を優先する。同じ行の記載より前に駅名がない場合は、
    同じブロック（空行・見出しの手前まで）で直前に駅名を明記した行（「最寄駅: 西新宿駅」→ 次行「徒歩3分」）の駅を引き継ぐ。
    """
    line_text = doc_lines[candidate.line_idx]
    previous_end = max(
        (c.end for c in all_candidates if c.line_idx == candidate.line_idx and c.end <= candidate.start), default=0
    )
    station = _text_station(line_text[previous_end : candidate.start])
    if station is not None or _text_station(line_text[: candidate.start]) is not None:
        return station, False
    for idx in range(candidate.line_idx - 1, -1, -1):
        text = doc_lines[idx]
        if not text.strip():
            break
        station = _text_station(text)
        if station is not None:
            return station, True
        if _heading_level(text):
            break
    return None, False


def _same_station(name: str | None, station_core: str) -> bool:
    """駅名の核が完全一致するか（「新宿」と「西新宿」のような部分一致は別の駅とする）。"""
    return bool(name) and name == station_core


def _station_owned(
    doc_lines: list[str],
    station_core: str,
    in_scope: list[_Candidate],
    unassigned: list[_Candidate],
) -> tuple[list[_Candidate], list[_Candidate], list[_Candidate]]:
    """正本の最寄駅と異なる駅の記載を除き、(正本の駅を明記した記載, 駅名のない記載, 帰属不能範囲の記載) を返す。

    前の行から引き継いだ駅名は、正本と異なる駅なら記載を除き、正本と同じ駅なら駅名のない記載と同じく扱う
    （引き継ぎだけを根拠に自動置換案の対象を広げない）。
    """
    everything = in_scope + unassigned
    stations = {(c.line_idx, c.start): _clause_station(doc_lines, c, everything) for c in everything}

    def _station(c: _Candidate) -> str | None:
        return stations[(c.line_idx, c.start)][0]

    def _inherited(c: _Candidate) -> bool:
        return stations[(c.line_idx, c.start)][1]

    explicit = [c for c in in_scope if _same_station(_station(c), station_core) and not _inherited(c)]
    neutral = [
        c for c in in_scope if _station(c) is None or (_inherited(c) and _same_station(_station(c), station_core))
    ]
    owned_unassigned = [c for c in unassigned if _station(c) is None or _same_station(_station(c), station_core)]
    return explicit, neutral, owned_unassigned


def _check_walk(ctx: _CheckContext, row: MasterRow) -> None:
    distance_cols = ctx.table.column_indexes("road_distance")
    walk_cols = ctx.table.column_indexes("walk_minutes")
    distance: Decimal | None = None
    distance_col: int | None = None
    for col in distance_cols:
        distance = _master_number(row.values[col], ctx.table.headers[col], kind="road_distance")
        if distance is not None and distance > 0:
            distance_col = col
            break
        distance = None
    walk_col = next((col for col in walk_cols if _to_decimal(re.sub(r"[^\d.]", "", row.values[col] or "")) is not None), None)
    if distance is None and walk_col is None:
        return

    if distance is not None and distance_col is not None:
        expected_minutes = math.ceil(float(distance) / _WALK_METERS_PER_MINUTE)
        basis = f"正本の道路距離 {_format_number(distance)}m ÷ {_WALK_METERS_PER_MINUTE}m/分（端数切り上げ）= 徒歩{expected_minutes}分"
        walk_spec = _field_spec(
            ctx.table, row, distance_col, rule_id="MASTER-WALK-MISMATCH", category="正本突合（徒歩所要時間）",
            label="徒歩所要時間", severity="high", expected_display=f"徒歩{expected_minutes}分（{basis}）",
        )
    elif walk_col is not None:
        expected_minutes = int(Decimal(re.sub(r"[^\d.]", "", row.values[walk_col])))
        basis = f"正本の徒歩分数 {expected_minutes}分"
        walk_spec = _field_spec(
            ctx.table, row, walk_col, rule_id="MASTER-WALK-MISMATCH", category="正本突合（徒歩所要時間）",
            label="徒歩所要時間", severity="high", expected_display=f"徒歩{expected_minutes}分",
        )
    else:
        return

    def _minutes(found: re.Match[str]) -> int:
        return int(found.group("num"))

    in_scope, unassigned = ctx.collect(_WALK_RE, _minutes, group=None)
    station_cols = ctx.table.column_indexes("station")
    station_core = _station_core(row.values[station_cols[0]]) if station_cols else ""
    explicit: list[_Candidate] = []
    if station_core:
        # 正本の最寄駅と異なる駅の徒歩表示（「新宿駅 徒歩3分」等・駅名の核が完全一致しない記載）は別経路のため突合しない
        explicit, neutral, unassigned = _station_owned(ctx.doc_lines, station_core, in_scope, unassigned)
        in_scope = explicit + neutral
    else:
        neutral = in_scope
    ctx.walk_lines.update(c.line_idx + 1 for c in in_scope)
    # 正本の値と一致を確認した記載だけを「正本で検算済み」とし、同一範囲の計算チェック（RE-CALC-WALK）を置き換える
    for candidate in in_scope:
        if candidate.value == expected_minutes:
            ctx.walk_spans.setdefault(candidate.line_idx + 1, []).append((candidate.start, candidate.end))

    risk = (
        "実際より短い所要時間の表示は交通の利便について誤認させる不当表示（不動産公正競争規約・宅建業法第32条）となるおそれがあります。"
    )
    # 正本の最寄駅を明記した徒歩表示は同じ経路の記載と確定できるため、1 件ずつ正本値への置換案を出す
    for candidate in explicit:
        if candidate.value == expected_minutes:
            continue
        ctx.builder.add(
            rule_id="MASTER-WALK-MISMATCH",
            category=walk_spec.category,
            severity="high",
            title=f"徒歩所要時間が正本と不一致（原稿「{candidate.observed}」→ 徒歩{expected_minutes}分）",
            issue=f"原稿の「{candidate.observed}」は {basis} と一致しません。{risk}",
            guidance=f"正本の道路距離・徒歩分数が最新であることを確認のうえ「徒歩{expected_minutes}分」へ修正してください。",
            spec=walk_spec,
            candidate=candidate,
            replacement=f"徒歩{expected_minutes}分",
            requires_evidence=False,
        )
    # 駅名のない徒歩表示は 1 件ずつ独立に評価する（一致する記載が他にあっても不一致の記載は確認指摘として残す）
    _emit_field_findings(
        ctx.builder,
        walk_spec,
        neutral,
        unassigned,
        lambda c: c.value == expected_minutes,
        lambda c: f"徒歩{expected_minutes}分",
        issue_suffix=risk,
        other_match_in_scope=any(c.value == expected_minutes for c in explicit),
    )

    if distance is not None and distance_col is not None:
        distance_spec = _field_spec(
            ctx.table, row, distance_col, rule_id="MASTER-WALK-MISMATCH", category="正本突合（道路距離）",
            label="道路距離", severity="high", expected_display=f"{_format_number(distance)}m",
        )

        def _meters(found: re.Match[str]) -> int:
            return _to_int(found.group("num"))

        dist_scope, dist_unassigned = ctx.collect(_DISTANCE_RE, _meters, group="num", span_to_end=True)
        if station_core:
            # 道路距離も徒歩表示と同じく、正本の最寄駅と異なる駅の記載（「大崎駅 … 道路距離640m」等）は突合しない
            dist_explicit, dist_neutral, dist_unassigned = _station_owned(
                ctx.doc_lines, station_core, dist_scope, dist_unassigned
            )
            dist_scope = sorted(dist_explicit + dist_neutral, key=lambda c: (c.line_idx, c.start))
        ctx.walk_lines.update(c.line_idx + 1 for c in dist_scope)
        _emit_field_findings(
            ctx.builder,
            distance_spec,
            dist_scope,
            dist_unassigned,
            lambda c, exp=int(distance): c.value == exp,
            lambda c, exp=int(distance): f"{exp:,}m" if "," in c.observed else f"{exp}m",
            issue_suffix="徒歩所要時間の算出根拠となる道路距離は正本（測量値）と一致させる必要があります。",
        )


def _check_attributes(ctx: _CheckContext, row: MasterRow) -> None:
    table = ctx.table
    for col in table.column_indexes("transaction_type"):
        expected = row.values[col].strip()
        if not expected:
            continue
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="正本突合（取引態様）", label="取引態様", severity="high")
        in_scope, unassigned = ctx.collect(_TRANSACTION_RE, lambda found: found.group("val"))
        _emit_field_findings(
            ctx.builder, spec, in_scope, unassigned,
            lambda c, exp=expected: _same_transaction_type(str(c.value), exp),
            lambda c, exp=expected: exp,
            issue_suffix="取引態様の誤表示は宅地建物取引業法第34条（取引態様の明示義務）に抵触するおそれがあります。",
        )

    for col in table.column_indexes("license_number"):
        expected = row.values[col].strip()
        if not expected:
            continue
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="正本突合（免許番号）", label="免許番号", severity="high")
        in_scope, unassigned = ctx.collect(_LICENSE_RE, lambda found: found.group("val"))
        _emit_field_findings(
            ctx.builder, spec, in_scope, unassigned,
            lambda c, exp=expected: _norm_compact(str(c.value)) == _norm_compact(exp),
            lambda c, exp=expected: exp,
            issue_suffix="免許番号の未記入・誤記は表示規約上の必要表示事項の欠落となります。",
        )

    for col in table.column_indexes("model_number"):
        expected = row.values[col].strip()
        if not expected:
            continue
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="正本突合（型番）", label="型番", severity="high")
        in_scope, unassigned = ctx.collect(_MODEL_RE, lambda found: found.group("val"))
        _emit_field_findings(
            ctx.builder, spec, in_scope, unassigned,
            lambda c, exp=expected: _norm_compact(str(c.value)) == _norm_compact(exp),
            lambda c, exp=expected: exp,
        )

    for col in table.column_indexes("spec_rev"):
        expected = re.sub(r"(?i)^rev\.?\s*", "", unicodedata.normalize("NFKC", row.values[col]).strip())
        if not expected:
            continue
        spec = _field_spec(
            table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="正本突合（仕様書版数）", label="仕様書 Rev", severity="medium",
            expected_display=f"Rev.{expected}",
        )
        in_scope, unassigned = ctx.collect(_SPEC_REV_RE, lambda found: found.group("val"))
        _emit_field_findings(
            ctx.builder, spec, in_scope, unassigned,
            lambda c, exp=expected: str(c.value) == exp,
            lambda c, exp=expected: exp,
        )

    for col in table.column_indexes("discount_cap"):
        cap = _to_decimal(re.sub(r"[^\d.]", "", row.values[col] or ""))
        if cap is None:
            continue
        spec = _field_spec(
            table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="正本突合（割引上限）", label="割引率", severity="high",
            expected_display=f"{_format_number(cap)}% まで",
        )

        def _discount(found: re.Match[str]) -> Decimal | None:
            return _to_decimal(found.group("val"))

        in_scope, _unassigned = ctx.collect(_DISCOUNT_RE, _discount, span_to_percent=True)
        over = [c for c in in_scope if Decimal(c.value) > cap]
        for candidate in over:
            ctx.builder.add(
                rule_id="MASTER-ATTR-MISMATCH",
                category=spec.category,
                severity="high",
                title=f"割引率 {candidate.observed} が正本の割引上限（{_format_number(cap)}%）を超過",
                issue=f"原稿の割引率「{candidate.observed}」が、正本の割引上限 {_format_number(cap)}% を超えています。",
                guidance=f"割引率を正本の上限 {_format_number(cap)}% 以内へ修正してください。",
                spec=spec,
                candidate=candidate,
                replacement=f"{_format_number(cap)}%",
                requires_evidence=False,
            )

    for kind, pattern, label in (
        ("publication_date", _PUBLICATION_RE, "情報公開日"),
        ("next_update_date", _NEXT_UPDATE_RE, "次回更新予定日"),
    ):
        for col in table.column_indexes(kind):
            expected_date = _parse_date(row.values[col])
            if expected_date is None:
                continue
            spec = _field_spec(
                table, row, col, rule_id="MASTER-ATTR-MISMATCH", category=f"正本突合（{label}）", label=label, severity="medium",
                expected_display=expected_date.isoformat(),
            )
            in_scope, unassigned = ctx.collect(pattern, lambda found: _parse_date(found.group("val")))
            _emit_field_findings(
                ctx.builder, spec, in_scope, unassigned,
                lambda c, exp=expected_date: c.value == exp,
                lambda c, exp=expected_date: _format_date_like(exp, c.observed),
            )


def _check_staleness(ctx: _CheckContext, row: MasterRow, today: date) -> None:
    """正本または原稿の次回更新予定日・有効期限が本日より前なら情報鮮度切れ（おとり広告リスク）として指摘する。"""
    for kind, pattern, label in (
        ("next_update_date", _NEXT_UPDATE_RE, "次回更新予定日"),
        ("expiry_date", _EXPIRY_RE, "有効期限"),
    ):
        cols = ctx.table.column_indexes(kind)
        master_col = next((col for col in cols if _parse_date(row.values[col]) is not None), None)
        master_date = _parse_date(row.values[master_col]) if master_col is not None else None
        in_scope, _ = ctx.collect(pattern, lambda found: _parse_date(found.group("val")))
        stale_draft = [c for c in in_scope if c.value is not None and c.value < today]
        master_stale = master_date is not None and master_date < today
        if not stale_draft and not master_stale:
            continue
        spec = (
            _field_spec(
                ctx.table, row, master_col, rule_id="MASTER-DATE-STALE", category="正本突合（情報鮮度）", label=label,
                severity="high", expected_display=master_date.isoformat() if master_date else "",
            )
            if master_col is not None
            else None
        )
        anchor = stale_draft[0] if stale_draft else (in_scope[0] if in_scope else None)
        stale_text = (
            f"正本の{label}（{master_date.isoformat()}）" if master_stale and master_date else f"原稿の{label}（{anchor.observed if anchor else ''}）"
        )
        ctx.builder.add(
            rule_id="MASTER-DATE-STALE",
            category="正本突合（情報鮮度）",
            severity="high",
            title=f"{label}が経過済み（{stale_text} < 本日 {today.isoformat()}）",
            issue=(
                f"{stale_text}が本日（{today.isoformat()}）より前です。更新されていない物件・商品情報の広告は"
                "おとり広告・不当表示とみなされるおそれがあります。"
            ),
            guidance="正本の情報を最新化して成約済み・販売終了でないことを確認し、次回更新予定日・有効期限を更新してから広告してください。",
            spec=spec,
            candidate=anchor,
            replacement=None,
        )


@dataclass(slots=True)
class _CheckContext:
    """フィールド突合の共通文脈。

    `scope` は対象レコードの突合範囲（対象セクション）、`unassigned` はどのレコードにも帰属できない範囲の行。
    範囲外の記載は正本にない別物件・別商品の可能性があるため自動置換せず `MASTER-SCOPE-AMBIGUOUS` として扱う。
    """

    table: ParsedMasterTable
    doc_lines: list[str]
    match_lines: list[_MatchLine]
    scope: set[int]
    unassigned: set[int]
    builder: _FindingBuilder
    walk_lines: set[int] = field(default_factory=set)
    area_lines: set[int] = field(default_factory=set)
    walk_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    area_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_evaluated: bool = False
    # カスタム列ルールが比較列にした組み込みの価格・面積列 → ルールの許容誤差（%）と、ルールが突合した記載の範囲
    custom_tolerances: dict[int, float] = field(default_factory=dict)
    custom_spans: dict[int, list[tuple[int, int, int]]] = field(default_factory=dict)

    def covered_by_custom_rule(self, col: int, candidate: _Candidate) -> bool:
        """記載が列 `col` を比較列にしたカスタム列ルールで既に突合した記載（同じ行の重なる範囲）かを返す。"""
        return any(
            line_idx == candidate.line_idx and start < candidate.end and candidate.start < end
            for line_idx, start, end in self.custom_spans.get(col, ())
        )

    def within_column_tolerance(self, col: int, observed: Decimal, expected: Decimal) -> bool:
        """列 `col` を比較列にしたカスタム列ルールの許容誤差（なければ完全一致）で、Decimal の値が一致するかを返す。"""
        tolerance = self.custom_tolerances.get(col)
        if tolerance is None:
            return observed == expected
        return _within_tolerance(observed, expected, tolerance)

    def record_price_spans(self, candidates: list[_Candidate]) -> None:
        """正本の価格列で実際に突合した価格の記載範囲（1 始まり行番号 → 原文の文字範囲）を記録する。"""
        for candidate in candidates:
            spans = self.price_spans.setdefault(candidate.line_idx + 1, [])
            if (candidate.start, candidate.end) not in spans:
                spans.append((candidate.start, candidate.end))

    def collect(
        self,
        pattern: re.Pattern[str],
        value_fn,
        *,
        group: str | tuple[str, ...] | None = "val",
        span_to_end: bool = False,
        span_to_percent: bool = False,
        accept=None,
    ) -> tuple[list[_Candidate], list[_Candidate]]:
        """範囲内・帰属不能範囲それぞれのラベル付き記載を返す（`accept(line, match)` が False の一致は除外）。

        `group` に複数のグループ名を渡した場合は、一致に参加した最初のグループの範囲を記載の範囲とする。
        """
        group_names = (group,) if isinstance(group, str) else group

        def _collect(lines: set[int]) -> list[_Candidate]:
            candidates: list[_Candidate] = []
            for line_idx in sorted(lines):
                line = self.match_lines[line_idx]
                for found in pattern.finditer(line.norm):
                    if accept is not None and not accept(line, found):
                        continue
                    if group_names is None:
                        norm_start, norm_end = found.span()
                    else:
                        name = next((name for name in group_names if found.span(name) != (-1, -1)), None)
                        if name is None:
                            continue
                        norm_start, norm_end = found.span(name)
                        if span_to_end:
                            norm_end = found.end()
                    if span_to_percent:
                        percent = line.norm.find("%", norm_end)
                        if percent != -1:
                            norm_end = percent + 1
                    if norm_start >= norm_end or _splits_normalized_expansion(line.starts, line.ends, norm_start, norm_end):
                        continue
                    parsed = value_fn(found)
                    if parsed is None:
                        continue
                    value, style = parsed if isinstance(parsed, tuple) else (parsed, "")
                    start, end = line.span(norm_start, norm_end)
                    candidates.append(_Candidate(line_idx, start, end, line.text[start:end], value, style))
            return candidates

        return _collect(self.scope), _collect(self.unassigned)


# ---------------------------------------------------------------------------
# カスタム列ルール（Pack の MasterColumnRule: 任意の正本列と原稿の「列ラベル: 値」の決定的突合）
# ---------------------------------------------------------------------------

_CUSTOM_NUMBER_VALUE = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_CUSTOM_CELL_NUMBER_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[^\d\s.,]{0,6})")
# 数値の単位 → (種類, 基準単位への倍率)。同じ種類の単位どうしだけ基準単位へ換算して比較する（万円 ↔ 円、坪 ↔ ㎡ 等）
_CUSTOM_UNIT_FACTORS: dict[str, tuple[str, Decimal]] = {
    "億円": ("yen", Decimal(100_000_000)),
    "億": ("yen", Decimal(100_000_000)),
    "万円": ("yen", Decimal(10_000)),
    "万": ("yen", Decimal(10_000)),
    "千円": ("yen", Decimal(1_000)),
    "円": ("yen", Decimal(1)),
    "平方メートル": ("area", Decimal(1)),
    "平方m": ("area", Decimal(1)),
    "平米": ("area", Decimal(1)),
    "sqm": ("area", Decimal(1)),
    "m2": ("area", Decimal(1)),
    "坪": ("area", Decimal(str(_SQM_PER_TSUBO))),
    "%": ("percent", Decimal(1)),
    "km": ("length", Decimal(1_000)),
    "メートル": ("length", Decimal(1)),
    "m": ("length", Decimal(1)),
}
_CUSTOM_UNIT_TOKENS = tuple(sorted(_CUSTOM_UNIT_FACTORS, key=len, reverse=True))
# 列ラベルの直前に許す区切り（行頭・空白・記号・箇条書き記号）。「総階数」の「階数」のような語の一部には一致させない
_CUSTOM_LABEL_BOUNDARY = r"(?<![^\s|/、,。・()「」『』【】\[\]<>*#:;■□●○◆◇★☆※\-])"
# 列ラベルと値の区切りの間に許す括弧書きの補足（「販売価格（税込）: 9,500万円」の「（税込）」）
_CUSTOM_LABEL_QUALIFIER = r"(?:\s*[（(](?P<qual>[^）)\n]{1,12})[）)])?"
# 原稿の数値の記載: 億・万の金額表記（1億2,800万円）・¥ 表記・単位付き（任意）の数値。数値の途中・金額表記の途中で切らない
_CUSTOM_NUMERIC_TAIL = (
    r"\s*[:：]?\s*(?:約\s*)?"
    r"(?:(?P<oku_val>(?P<oku>\d{1,4})\s*億\s*(?:(?P<oku_man>\d{1,3}(?:,\d{3})+|\d{1,4})\s*万)?(?:\s*円)?)"
    r"|(?P<yen_val>¥\s*(?P<yen_symbol>\d{1,3}(?:,\d{3})+|\d+))"
    r"|(?P<val>" + _CUSTOM_NUMBER_VALUE + r")\s*"
    r"(?P<unit>億円|億|万円|万|千円|円|平方メートル|平方m|平米|m2(?!\d)|坪|%|km(?![a-z])|メートル|m(?![a-z0-9]))?)"
    r"(?![\d,.億万千])"
)
# 文字列値の記載を区切る記号（NFKC 後: ／ → /・｜ → |・（ → (）。値に含まれない場合だけ空白・読点（,）・中黒も区切りとする
_CUSTOM_TEXT_STRONG_STOPS = "\n。、/|("
_CUSTOM_TEXT_WEAK_STOPS = ",・"


@dataclass(frozen=True, slots=True)
class _CustomNumber:
    """原稿の数値の記載（`value` は記載の単位での値。億・万・¥ の金額表記は円）と、原稿の単位へ換算した正本の値。"""

    value: Decimal
    unit: str
    text: str
    style: str
    expected: Decimal


def _header_lookup_key(text: str) -> str:
    """列名の完全一致照合用キー（NFKC・空白除去・小文字化）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).lower()


def _find_header_index(table: ParsedMasterTable, column: str) -> int | None:
    target = _header_lookup_key(column)
    if not target:
        return None
    return next((index for index, header in enumerate(table.headers) if _header_lookup_key(header) == target), None)


def _master_cell_number(value: str) -> Decimal | None:
    """正本セル値が数値（末尾に 6 文字以内の単位を許容: 15 / 15階 / 66.0㎡）なら Decimal を返す。"""
    norm = unicodedata.normalize("NFKC", value or "").replace(",", "").strip()
    match = _CUSTOM_CELL_NUMBER_RE.fullmatch(norm)
    return _to_decimal(match.group("num")) if match else None


def _unit_token(text: str) -> str:
    """文字列に含まれる既知の単位（最長一致）を返す（なければ ""）。"""
    norm = unicodedata.normalize("NFKC", text or "").lower()
    return next((token for token in _CUSTOM_UNIT_TOKENS if token in norm), "")


def _master_cell_unit(value: str, header: str) -> str:
    """正本の数値の単位（セル値の末尾の単位を優先し、なければ列名の単位: 販売価格(万円) → 万円）を返す。"""
    norm = unicodedata.normalize("NFKC", value or "").replace(",", "").strip()
    match = _CUSTOM_CELL_NUMBER_RE.fullmatch(norm)
    suffix = match.group("unit").lower() if match else ""
    if suffix in _CUSTOM_UNIT_FACTORS:
        return suffix
    return _unit_token(_header_units(header))


def _expected_in_observed_unit(expected: Decimal, master_unit: str, observed_unit: str, observed_text: str) -> Decimal | None:
    """正本の数値を原稿の記載の単位へ換算する。

    どちらかの単位が不明・同じ単位の場合は換算しない。種類の異なる単位（金額と面積等）は比較できないため None を返す。
    金額（億円・万円・千円・円）は 10 のべき乗の換算で割り切れるため丸めずに Decimal で厳密に比較する（`0.9億円` を
    `8,980万円` と一致扱いにしない）。坪 → ㎡ 等の割り切れない換算は原稿の表記の小数桁へ丸めて表示精度で比較する。
    """
    if not master_unit or not observed_unit or master_unit == observed_unit:
        return expected
    master_kind, master_factor = _CUSTOM_UNIT_FACTORS[master_unit]
    observed_kind, observed_factor = _CUSTOM_UNIT_FACTORS[observed_unit]
    if master_kind != observed_kind:
        return None
    converted = expected * master_factor / observed_factor
    if master_kind == "yen":
        return converted
    decimals = len(observed_text.partition(".")[2])
    return converted.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def _custom_number(found: re.Match[str], expected: Decimal, master_unit: str) -> _CustomNumber | None:
    """原稿の数値の記載を読み、正本の値を記載の単位へ換算した観測値を返す（比較できない単位の記載は None）。"""
    if found.group("oku_val"):
        man = _to_int(found.group("oku_man")) if found.group("oku_man") else 0
        value, unit, text, style = Decimal(int(found.group("oku")) * 100_000_000 + man * 10_000), "円", "", "oku"
    elif found.group("yen_val"):
        text = found.group("yen_symbol")
        value, unit, style = Decimal(_to_int(text)), "円", "yen_symbol"
    else:
        text = found.group("val")
        parsed = _to_decimal(text)
        if parsed is None:
            return None
        value, unit, style = parsed, found.group("unit") or "", ""
    converted = _expected_in_observed_unit(expected, master_unit, unit, text)
    if converted is None:
        return None
    return _CustomNumber(value=value, unit=unit, text=text, style=style, expected=converted)


def _custom_number_replacement(observed: _CustomNumber) -> str:
    """正本の値を原稿の記載の単位・表記（億・万の金額表記 / ¥ 表記 / 3 桁区切り）で整形する。"""
    if observed.style in ("oku", "yen_symbol"):
        return _format_yen(int(observed.expected), observed.style)
    return _format_number_like(observed.expected, observed.text)


def _custom_text_value_pattern(expected: str) -> str:
    """文字列値の記載を、値の区切り記号（正本の値に含まれる空白・読点・中黒は区切りにしない）の手前まで捕捉するパターン。

    正本の値が空白を含む（`Alpha Realty`）場合は空白で途切れさせず、同じ行の次の「ラベル:」の手前までを値とする。
    """
    norm = unicodedata.normalize("NFKC", expected or "")
    stops = _CUSTOM_TEXT_STRONG_STOPS + "".join(ch for ch in _CUSTOM_TEXT_WEAK_STOPS if ch not in norm)
    if not re.search(r"\s", norm):
        stops += r"\s"
    return (
        rf"(?P<val>[^{stops}\s][^{stops}]*?)"
        rf"(?=\s*(?:$|[{stops}]|\s[^\s:：{stops}]{{1,20}}[:：]))"
    )


def _within_tolerance(observed: Decimal, expected: Decimal, tolerance_percent: float) -> bool:
    if observed == expected:
        return True
    if expected == 0:
        return False
    return abs(observed - expected) / abs(expected) * 100 <= Decimal(str(tolerance_percent))


def _format_number_like(value: Decimal, observed: str) -> str:
    """正本の数値を原稿の表記（3 桁区切りの有無）に合わせて整形する。"""
    text = _format_number(value)
    if "," not in observed:
        return text
    integer, _, fraction = text.partition(".")
    grouped = f"{int(integer):,}"
    return f"{grouped}.{fraction}" if fraction else grouped


def _check_custom_columns(ctx: _CheckContext, row: MasterRow, rules: list[MasterColumnRule]) -> None:
    """Pack のカスタム列ルールを対象レコードの正本セル値と原稿の「列ラベル: 値」の記載で決定的に突合する。

    数値セルは `tolerance_percent`（%）以内の差を一致とみなし、文字列セルは正規化後の完全一致で判定する。
    正本にキー列・比較列がない場合は、ルールを実行できなかったことを確認専用の指摘で明示する（黙って省略しない）。
    """
    table = ctx.table
    for rule in rules:
        key_col = _find_header_index(table, rule.key_column)
        col = _find_header_index(table, rule.target_column)
        start = len(ctx.builder.findings)
        if key_col is None or col is None:
            missing = " / ".join(
                f"「{name}」" for name, index in ((rule.key_column, key_col), (rule.target_column, col)) if index is None
            )
            ctx.builder.add(
                rule_id=rule.rule_id,
                category=rule.category,
                severity="low",
                title=f"正本列突合ルール「{rule.title}」の列 {missing} が正本にありません",
                issue=(
                    f"正本「{table.filename}」（{table.sheet_name}）に列 {missing} が見つからないため、"
                    f"正本列突合ルール「{rule.title}」を実行できませんでした。"
                ),
                guidance="Pack の正本列突合ルールの列名を正本の見出しと完全一致させるか、対応する正本を添付して再審査してください。",
            )
        else:
            _check_custom_column(ctx, row, rule, col)
        for finding in ctx.builder.findings[start:]:
            if finding.rule_id == rule.rule_id:
                finding.evidence_citation = rule.citation
                if rule.guidance:
                    finding.suggested_guidance = rule.guidance[:380]


def _column_labels(header: str, fallback: str) -> list[str]:
    """正本列名から原稿の記載と照合するラベル候補（括弧書きを除いた列名・末尾の単位も除いた列名）を返す。

    末尾の単位を除くと 1 文字になる列名（「区分」→「区」等）は単位ではなく語の一部のため、除いた候補を使わない。
    """
    norm = unicodedata.normalize("NFKC", header or "")
    base = re.sub(r"\s+", "", _UNIT_PAREN_RE.sub("", norm)).strip()
    stripped = _strip_header_unit(base)[0]
    labels = [label for label in dict.fromkeys((base, stripped)) if len(label) >= 2]
    return labels or [unicodedata.normalize("NFKC", fallback).strip()]


@dataclass(frozen=True, slots=True)
class _CustomColumnMatcher:
    """カスタム列ルール 1 件の記載の捕捉パターン・値の読み取り・一致判定・置換案。"""

    spec: _FieldSpec
    pattern: re.Pattern[str]
    value_fn: Callable[[re.Match[str]], object]
    group: tuple[str, ...]
    accept: Callable[[_MatchLine, re.Match[str]], bool]
    is_match: Callable[[_Candidate], bool]
    replacement: Callable[[_Candidate], str]

    def collect(self, ctx: _CheckContext) -> tuple[list[_Candidate], list[_Candidate]]:
        return ctx.collect(self.pattern, self.value_fn, group=self.group, accept=self.accept)


def _custom_qualifier_accepted(
    header: str, *, is_currency: bool = False
) -> Callable[[_MatchLine, re.Match[str]], bool]:
    """列ラベル直後の括弧書きや金額直後の税区分（税込 / 税抜・税別）が正本列の税区分と両立する記載だけを受け付ける。

    税区分の明記がない正本列は税込・区分なしの記載とだけ、税抜（税別）の正本列は税抜の記載とだけ突合する（組み込みの
    価格突合と同じ基準）。金額以外の列では同じ行の他項目の税表記を拾わない。
    """
    header_tax = _tax_kind(unicodedata.normalize("NFKC", header or ""))

    def _accept(line: _MatchLine, found: re.Match[str]) -> bool:
        observed_tax = _tax_kind(found.group("qual") or "")
        if not observed_tax:
            groups = found.groupdict()
            matched_unit = (groups.get("unit") or "").lower()
            currency_match = (
                is_currency
                or bool(header_tax)
                or bool(groups.get("oku_val") or groups.get("yen_val"))
                or _CUSTOM_UNIT_FACTORS.get(matched_unit, ("", Decimal(0)))[0] == "yen"
            )
            if currency_match:
                trailing = _TAX_WORD_AFTER_PREV_AMOUNT_RE.match(line.norm[found.end() :])
                observed_tax = (
                    _tax_kind(trailing.group(0))
                    if trailing
                    else _price_clause_tax(line.norm, found.start(), found.end())
                )
        if not observed_tax:
            return True
        return header_tax == "excl" if observed_tax == "excl" else header_tax != "excl"

    return _accept


def _custom_column_matcher(
    table: ParsedMasterTable, row: MasterRow, rule: MasterColumnRule, col: int
) -> _CustomColumnMatcher | None:
    """カスタム列ルール 1 件の突合条件を、対象レコードの正本セル値から組み立てる（セルが空なら None）。

    記載は語の一部ではない列ラベル（「総階数」の「階数」は対象外）と、任意の括弧書きの補足（「販売価格（税込）」）の直後を読む。
    数値セルは正本（セル値の単位、なければ列名の単位: 販売価格(万円)）と原稿の記載の単位（万円・円・億円・坪・㎡ 等）を
    同じ種類どうしで換算して `tolerance_percent` 以内の差を一致とみなし（金額は Decimal で厳密に比較）、置換案は原稿の
    単位・表記で示す。文字列セルは値の区切り記号の手前までの記載全体（「Alpha Realty」）を正規化後の完全一致で判定する。
    """
    expected = row.values[col].strip()
    if not expected:
        return None
    header = table.headers[col]
    labels = _column_labels(header, rule.target_column)
    spec = _field_spec(
        table, row, col, rule_id=rule.rule_id, category=rule.category, label=min(labels, key=len), severity=rule.severity
    )
    escaped = _CUSTOM_LABEL_BOUNDARY + _label_alternation(labels) + _CUSTOM_LABEL_QUALIFIER
    expected_number = _master_cell_number(expected)
    if expected_number is not None:
        master_unit = _master_cell_unit(expected, header)
        is_currency = _CUSTOM_UNIT_FACTORS.get(master_unit, ("", Decimal(0)))[0] == "yen"
        return _CustomColumnMatcher(
            spec=spec,
            pattern=re.compile(escaped + _CUSTOM_NUMERIC_TAIL),
            value_fn=lambda found: _custom_number(found, expected_number, master_unit),
            group=("oku_val", "yen_val", "val"),
            accept=_custom_qualifier_accepted(header, is_currency=is_currency),
            is_match=lambda c: _within_tolerance(c.value.value, c.value.expected, rule.tolerance_percent),
            replacement=lambda c: _custom_number_replacement(c.value),
        )
    return _CustomColumnMatcher(
        spec=spec,
        pattern=re.compile(escaped + r"(?:\s*[:：]\s*|\s+)" + _custom_text_value_pattern(expected)),
        value_fn=lambda found: found.group("val"),
        group=("val",),
        accept=_custom_qualifier_accepted(header, is_currency=False),
        is_match=lambda c: _norm_compact(str(c.value)) == _norm_compact(expected),
        replacement=lambda _c: expected,
    )


def _check_custom_column(ctx: _CheckContext, row: MasterRow, rule: MasterColumnRule, col: int) -> None:
    """カスタム列ルール 1 件を、対象レコードの正本セル値と原稿の「列ラベル: 値」の記載で突合する（`_custom_column_matcher`）。"""
    matcher = _custom_column_matcher(ctx.table, row, rule, col)
    if matcher is None:
        return
    in_scope, unassigned = matcher.collect(ctx)
    _emit_field_findings(ctx.builder, matcher.spec, in_scope, unassigned, matcher.is_match, matcher.replacement)


def _summary_values(master: ParsedMasterTable, row: MasterRow, header_chars: int, value_chars: int, max_cols: int) -> dict[str, str]:
    values: dict[str, str] = {}
    if header_chars <= 0 or value_chars <= 0:
        return values
    for col, (header, value) in enumerate(zip(master.headers, row.values, strict=True)):
        if not value:
            continue
        if len(values) >= max_cols:
            break
        key = header[:header_chars]
        if key in values:
            key = f"{key}#{col + 1}"
        values[key] = value[:value_chars]
    return values


def _build_master_summary(
    master: ParsedMasterTable,
    *,
    status: MasterMatchStatus,
    matched_row: MasterRow | None,
    candidate_source: list[MasterRow],
) -> MasterDatasetSummary:
    """案件へ保存する正本サマリを Cosmos 送信形式で `MAX_MASTER_SUMMARY_WIRE_BYTES` 以下になるまで段階的に切り詰めて返す。

    日本語は送信時に 1 文字 6 バイト（\\uXXXX）になるため、100 列の日本語列名・値を持つ正本でも案件項目の 2MB 上限を
    圧迫しないよう、列名・行の値・候補行のプレビュー・候補件数の順に短くする（全行は binary store の正本に保管済み）。
    """
    from src.workbench_store import cosmos_wire_size

    def _at(level: tuple[int, int, int, int, int, int]) -> MasterDatasetSummary:
        header_chars, value_chars, preview_chars, key_chars, max_candidates, max_cols = level
        candidates: list[dict[str, object]] = []
        for row in candidate_source[: min(max_candidates, MAX_MASTER_CANDIDATE_ROWS)]:
            entry = _candidate_entry(master, row)
            candidates.append(
                {
                    "row_index": entry["row_index"],
                    "key": str(entry["key"])[:key_chars],
                    "preview": str(entry["preview"])[:preview_chars],
                }
            )
        return MasterDatasetSummary(
            filename=master.filename,
            sheet_name=master.sheet_name,
            headers=[header[:header_chars] for header in master.headers[:max_cols]] if header_chars > 0 else [],
            row_count=len(master.rows),
            matched_row_index=matched_row.row_index if matched_row is not None else None,
            matched_record_key=_record_key(master, matched_row) if matched_row is not None else "",
            match_status=status,
            candidate_rows=candidates,
            matched_row_values=(
                _summary_values(master, matched_row, header_chars, value_chars, max_cols) if matched_row is not None else {}
            ),
        )

    for level in _SUMMARY_TRIM_LEVELS[:-1]:
        summary = _at(level)
        if cosmos_wire_size(summary.model_dump()) <= MAX_MASTER_SUMMARY_WIRE_BYTES:
            return summary
    return _at(_SUMMARY_TRIM_LEVELS[-1])


def reconcile_document_with_master(
    document: str,
    master: ParsedMasterTable,
    *,
    selected_row_index: int | None = None,
    today: date | None = None,
    custom_column_rules: list[MasterColumnRule] | None = None,
) -> MasterReconcileResult:
    """原稿と正本を決定的に突合し、案件へ保存するサマリと正本突合指摘（セル座標付き）を返す。

    `custom_column_rules`（Pack の正本列突合ルール）は、組み込みの価格・面積・徒歩・属性・鮮度の突合に続けて
    対象レコードの指定列と原稿の「列ラベル: 値」の記載を同じ突合範囲で決定的に突合する。ルールの `key_column` は
    対象レコードの同定（識別キー列・ID）に使う。実行できるルールの比較列は、徒歩・属性・鮮度の組み込みの突合からは除き、
    価格・面積の組み込みの突合ではルールが突合した記載を除いた残りの記載（ルールのラベルで拾えない記載）をルールの
    許容誤差で突合する。

    突合範囲（対象セクション）は次のとおり厳格に決める（範囲外の記載は自動置換しない）。

    - 他レコードのキーも原稿にある: 対象キーの見出し区間（他レコードを含まない場合）またはキー周辺ブロック
    - 対象キーだけが原稿にある: `_single_record_scope`（物件名の見出し・別物件の見出し・識別ラベル付きブロックで区切る）
    - 正本にない別の識別子（`物件ID: B02` / `ID: B02` 等）を明記した区間: 対象レコードの範囲から除き、帰属不能（確認専用）として扱う
    - 別の識別子を明記した行以降・対象と別の識別子を区切りなく併記した行以降: 対象レコードの識別子を改めて明記するまで
      範囲から除く（下位見出し・行数で途切れない）
    - 手動選択した行のキーが原稿になく、別レコードのキーだけがある: 突合範囲なし（全記載を確認専用にする）
    - 手動選択した行のキーが原稿になく、正本にない別の識別子だけが明記されている: 全指摘を確認専用（置換案なし）へ格下げ
    - どのキーも原稿にない手動選択: 複数の物件・商品を並べた原稿なら突合範囲なし、それ以外は原稿全体
    """
    validate_selected_row_index(master, selected_row_index)
    rules = list(custom_column_rules or [])
    # カスタム列ルールのキー列は、列名のエイリアス辞書にない列名でも識別キー列（ID）として対象レコードの同定に使う
    master = with_extra_key_columns(master, [rule.key_column for rule in rules])
    today = today or datetime.now(_JST).date()
    doc_lines = document.splitlines()
    match_lines = [_MatchLine.of(line) for line in doc_lines]
    occurrences = _find_key_occurrences(master, match_lines)
    rows_by_index = {row.row_index: row for row in master.rows}

    status: MasterMatchStatus
    matched_row: MasterRow | None = None
    matched_rows: list[MasterRow] = []
    if selected_row_index is not None:
        status = "manual"
        matched_row = rows_by_index[selected_row_index]
    else:
        id_rows = {occ.row_index for occ in occurrences if occ.kind == "key_id"}
        row_ids = id_rows or {occ.row_index for occ in occurrences}
        matched_rows = [rows_by_index[index] for index in sorted(row_ids)]
        if len(matched_rows) == 1:
            status, matched_row = "matched", matched_rows[0]
        elif matched_rows:
            status = "ambiguous"
        else:
            status = "not_found"

    summary = _build_master_summary(
        master,
        status=status,
        matched_row=matched_row,
        candidate_source=matched_rows if status == "ambiguous" else list(master.rows),
    )
    builder = _FindingBuilder(master, matched_row, doc_lines)
    result = MasterReconcileResult(summary=summary)

    if status == "ambiguous":
        listing = " / ".join(f"行{row.row_index}（{_record_key(master, row)}）" for row in matched_rows[:10])
        builder.add(
            rule_id="MASTER-KEY-AMBIGUOUS",
            category="正本突合（対象レコードの特定）",
            severity="medium",
            title=f"原稿に一致する正本レコードが {len(matched_rows)} 件あり対象を特定できません",
            issue=(
                f"原稿に複数の正本レコードの識別キーが含まれています（{listing}）。誤った行との突合を防ぐため、"
                "正本の価格・面積・徒歩分数などの突合は行っていません。"
            ),
            guidance="正本の行選択で対象レコードを指定して再審査してください（複数物件の原稿は物件ごとに案件を分けることを推奨します）。",
        )
        result.findings = builder.findings
        return result
    if status == "not_found" or matched_row is None:
        builder.add(
            rule_id="MASTER-KEY-NOT-FOUND",
            category="正本突合（対象レコードの特定）",
            severity="medium",
            title="原稿に一致する正本レコードが見つかりません",
            issue=(
                f"正本「{master.filename}」（{len(master.rows)} 行）の識別キー（物件ID・物件名・SKU・商品名 等）が原稿に見つかりません。"
                "正本との突合は行っていません。"
            ),
            guidance="原稿の物件名・商品名の表記を確認するか、正本の行選択で対象レコードを指定して再審査してください。",
        )
        result.findings = builder.findings
        return result

    total = len(doc_lines)
    everything = set(range(total))
    headings = {idx: level for idx, line in enumerate(doc_lines) if (level := _heading_level(line))}
    blank = {idx for idx, line in enumerate(doc_lines) if not line.strip()}
    same_declared, foreign_declared = _identifier_declarations(match_lines, headings, master, matched_row)
    target_occurrences = [occ for occ in occurrences if occ.row_index == matched_row.row_index]
    anchor_lines = {occ.line_idx for occ in target_occurrences} | same_declared
    other_key_lines = {occ.line_idx for occ in occurrences if occ.row_index != matched_row.row_index}
    # 正本にない別の識別子（物件ID: B02 等）を明記した行は、他レコードのキー行と同じく対象レコードの範囲の境界にする
    foreign_declared_lines: set[int] = set().union(*foreign_declared.values())
    unlisted_lines = foreign_declared_lines - anchor_lines
    identifier_mismatch = not anchor_lines and bool(unlisted_lines)
    # 他レコードの区間（帰属が明らかなため指摘しない行）
    foreign: set[int] = set()
    if anchor_lines and other_key_lines:
        boundaries = other_key_lines | unlisted_lines
        scope = _record_scope(anchor_lines, boundaries, total, headings, blank)
        for row_index in {occ.row_index for occ in occurrences if occ.row_index != matched_row.row_index}:
            row_lines = {occ.line_idx for occ in occurrences if occ.row_index == row_index}
            foreign |= _record_scope(row_lines, anchor_lines | (boundaries - row_lines), total, headings, blank)
        unlisted = _unlisted_record_scope(foreign_declared, anchor_lines, boundaries, total, headings, blank)
        # 正本にない識別子の区間は別レコードとして黙って除外せず、帰属不能（確認専用の MASTER-SCOPE-AMBIGUOUS）として扱う
        foreign -= scope | unlisted
    elif anchor_lines:
        scope = _single_record_scope(anchor_lines, doc_lines, headings, blank)
        if unlisted_lines:
            own_block = _record_scope(anchor_lines, unlisted_lines, total, headings, blank)
            scope -= _unlisted_record_scope(foreign_declared, anchor_lines, unlisted_lines, total, headings, blank) - own_block
    elif other_key_lines or _document_has_multiple_items(doc_lines, headings, blank):
        # 手動選択した行のキーが原稿にない: 原稿の記載は別レコードの値の可能性があるため置換案を出さない
        scope = set()
    else:
        scope = everything
    if anchor_lines and foreign_declared_lines:
        # 別の識別子を明記した行以降（下位見出し・固定の行数を越えても）と、対象と別の識別子を区切りなく併記した行以降は、
        # 対象レコードの識別子を改めて明記するまで対象レコードの範囲から除く（確認専用の MASTER-SCOPE-AMBIGUOUS にする）
        explicit_target = same_declared | {
            occ.line_idx
            for occ in target_occurrences
            if occ.line_idx in headings or _ITEM_LABEL_LINE_RE.match(match_lines[occ.line_idx].norm)
        }
        content_lines = everything - blank - set(headings)
        scope -= _declared_elsewhere_lines(total, explicit_target, foreign_declared_lines, content_lines)
    unassigned = everything - scope - foreign

    # カスタム列ルールが実行できる（キー列・比較列とも正本にある）比較列は、組み込みの徒歩・属性・鮮度の突合（許容誤差なし）の
    # 対象から除く（同じ列を矛盾する基準で二重に判定しない）。組み込みの価格・面積の列は除かず、ルールが突合した記載は
    # ルールの指摘に任せ、ルールのラベルで拾えない記載（「価格: …」「税込価格: …」等）だけをルールの許容誤差で突合する
    custom_rules_by_col: dict[int, list[MasterColumnRule]] = {}
    for rule in rules:
        target_col = _find_header_index(master, rule.target_column)
        if target_col is not None and _find_header_index(master, rule.key_column) is not None:
            custom_rules_by_col.setdefault(target_col, []).append(rule)
    price_area_cols = {*master.column_indexes("price"), *master.column_indexes("area")}
    custom_tolerances = {
        col: min(rule.tolerance_percent for rule in col_rules)
        for col, col_rules in custom_rules_by_col.items()
        if col in price_area_cols
    }
    ctx = _CheckContext(
        table=_without_builtin_columns(master, set(custom_rules_by_col) - set(custom_tolerances)),
        doc_lines=doc_lines,
        match_lines=match_lines,
        scope=scope,
        unassigned=unassigned,
        builder=builder,
        custom_tolerances=custom_tolerances,
    )
    for col in custom_tolerances:
        for rule in custom_rules_by_col[col]:
            matcher = _custom_column_matcher(master, matched_row, rule, col)
            if matcher is None:
                continue
            rule_scoped, rule_unassigned = matcher.collect(ctx)
            ctx.custom_spans.setdefault(col, []).extend((c.line_idx, c.start, c.end) for c in (*rule_scoped, *rule_unassigned))
    _check_price(ctx, matched_row)
    _check_area(ctx, matched_row)
    _check_walk(ctx, matched_row)
    _check_attributes(ctx, matched_row)
    _check_staleness(ctx, matched_row, today)
    if rules:
        ctx.table = master
        _check_custom_columns(ctx, matched_row, rules)
    if identifier_mismatch:
        _downgrade_for_identifier_mismatch(builder, foreign_declared)
        # 別物件・別商品の可能性がある原稿では、正本との一致を根拠に計算チェック・BYOD-PRICE を置き換えない
        ctx.walk_spans, ctx.area_spans, ctx.price_spans = {}, {}, {}
    result.findings = builder.findings
    result.walk_checked_lines = ctx.walk_lines
    result.area_checked_lines = ctx.area_lines
    result.walk_checked_spans = ctx.walk_spans
    result.area_checked_spans = ctx.area_spans
    result.price_checked_spans = ctx.price_spans
    result.price_evaluated = ctx.price_evaluated
    return result


__all__ = [
    "MAX_MASTER_CANDIDATE_ROWS",
    "MAX_MASTER_ROWS",
    "MAX_MASTER_SUMMARY_WIRE_BYTES",
    "MAX_MASTER_UPLOAD_BYTES",
    "SUPPORTED_MASTER_EXTENSIONS",
    "MasterReconcileResult",
    "MasterRow",
    "ParsedMasterTable",
    "parse_master_table",
    "reconcile_document_with_master",
    "validate_selected_row_index",
    "with_extra_key_columns",
]
