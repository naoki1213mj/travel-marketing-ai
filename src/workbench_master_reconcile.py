"""構造化正本（物件台帳・価格表・商品マスター）と原稿の決定的突合エンジン。

- 正本ファイル（`.xlsx` / `.csv`、上限 5MB・最大 2,000 データ行）を解析し、セル座標（Excel は `E4`、CSV は
  `Row N / Col M`）付きの表として保持する。文字列はすべて `sanitize_xml_text` で XML 制御文字を除去する。
  Excel はセルの表示形式も参照し、パーセント表示の 0.2 は「20%」として扱う（セルの生値 0.2・種類 percent は
  `MasterRow.raw_cells` に別途保持し、引用の `raw_cell_value` / `cell_kind` に使う。パーセント書式セルのライブ編集は拒否する）。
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
- 複数シートの Excel は全シートのメタ情報（`sheet_infos` / `available_sheets`）を保持し、変更履歴・メモ・Readme 等の
  シートを主テーブルにしない。主テーブル（`物件マスタ` 等の親シート。`preferred_sheet` 指定を最優先）と明細シート
  （`住戸価格` 等。`detail_tables`）の両方を突合に使う。
- 原稿内の表（`[表 N]` ブロック・` | ` 区切りの連続行・Markdown 表）は `_parse_document_tables` で先頭行を列見出しとして
  構造化し、セルごとに原文の (行, 開始, 終了) を厳密に保持する。二段の列見出し（結合した親見出し「販売条件」の下に
  「販売価格」「販売状況」）は列ごとに末端の見出しへ統合する。キー列（住戸番号・物件ID・SKU 等）で正本の行と 1 対 1 に
  一意対応した行だけを、列見出しに応じてセル単位で決定的に突合する（価格・専有面積・管理費・修繕積立金・販売状況
  （おとり広告）・取引態様・免許番号）。複数行の表があっても `MASTER-KEY-AMBIGUOUS` で中止しない。散文に複数の
  識別キーが混在する場合は従来どおり `MASTER-KEY-AMBIGUOUS` とする。
"""

from __future__ import annotations

import bisect
import csv
import io
import math
import posixpath
import re
import unicodedata
import zipfile
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import PurePath
from typing import Any, Literal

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
# 識別キー列のあるシートを見つけた後に解析するシート位置の上限（超えるシートは読み込まず sheet_infos に記録する）
MAX_MASTER_SHEETS = 30
# 変更履歴・メモ・Readme 等のシート名（識別キー列・価格列があっても主テーブル・明細シートにしない）
_HISTORY_SHEET_RE = re.compile(
    r"履歴|history|change\s*log|メモ|memo|read\s*me|説明|使い方|注意事項|表紙|目次|凡例", re.IGNORECASE
)
# 主テーブルとして優先するシート名（同順位のときの決め手）
_PRIMARY_SHEET_NAME_RE = re.compile(r"マスタ|マスター|台帳|価格表|価格|一覧|master|price|物件|住戸|商品|プラン", re.IGNORECASE)
# 原稿の表の価格列のうち、住戸・商品ごとの確定価格ではない列（価格帯・参考価格・改定前価格・坪単価 等）は突合しない
_NON_COMPARABLE_PRICE_HEADER_RE = re.compile(
    r"帯|最多|参考|目安|予定|旧|改定前|前回|合計|総額|平均|最低|最高|下限|上限|[~～〜]|坪|m2|平米|当たり|あたり"
)
# 原稿の表の列見出しの括弧書きで許容する補足（単位・税区分・月額）。これ以外の補足（改定前・バルコニー 等）が付いた
# 価格・面積の列は、正本に同じ列見出しがない限り突合しない
_ALLOWED_PRICE_QUALIFIER_RE = re.compile(r"税込み?|税抜き?|税別|本体|億円|万円|千円|円|月額|年額|/月|/年|[\s・,、/]")
_ALLOWED_AREA_QUALIFIER_RE = re.compile(r"m2|平米|平方メートル|坪|約|[\s・,、]")
# ライブ編集で受け付けるセル座標と、数式として解釈されうる先頭文字（数式インジェクション対策）
_CELL_REF_RE = re.compile(r"^(?P<col>[A-Z]{1,3})(?P<row>[1-9][0-9]{0,4})$")
_FORMULA_PREFIX_CHARS = frozenset("=+-@\t\r\n")
_NUMERIC_CELL_INPUT_RE = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_SML_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_XML_NS = "http://www.w3.org/XML/1998/namespace"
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
    "key_unit",
    "availability",
    "representative_unit",
]

# 正規化済み列名（NFKC・小文字・空白と括弧書きの単位を除去）→ 列の種類
# 住戸単位の識別キー（key_unit）と販売状況（availability）は既存の列名判定の優先順位を変えないよう末尾に置く。
# 物件マスタの代表住戸（代表住戸番号・代表号室）は住戸の識別キーと誤認しないよう key_unit より前で判定する
# （物件の代表価格と、その代表住戸の住戸明細の価格を連動させる手掛かり。突合対象の列ではない）
_FIELD_ALIASES: dict[FieldKind, tuple[str, ...]] = {
    "key_id": ("物件id", "物件コード", "物件番号", "商品コード", "sku", "プランid", "プランコード", "id", "コード", "code", "productid"),
    "key_name": ("物件名", "マンション名", "建物名", "商品名", "プラン名", "ツアー名", "productname", "propertyname"),
    "price": (
        "販売価格", "税込価格", "本体価格", "税抜価格", "分譲価格", "売出価格", "価格", "売価", "賃料", "家賃", "定価",
        "希望小売価格", "通常価格", "管理費", "共益費", "修繕積立金", "単価", "販売額", "price",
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
    "representative_unit": (
        "代表住戸", "代表住戸番号", "代表号室", "代表住戸no", "代表部屋番号", "代表住戸id", "representativeunit",
    ),
    "key_unit": (
        "住戸番号", "号室", "部屋番号", "住戸id", "住戸", "室番号", "unitid", "roomno", "ルーム", "ルーム番号", "ルームno",
        "タイプ住戸", "タイプ住戸番号", "unitno", "unitnumber", "unit", "roomnumber", "room",
    ),
    "availability": ("販売状況", "販売ステータス", "ステータス", "状況", "募集状況", "status"),
}
# 部分一致では判定しない短い別名（「住戸価格」を住戸キー列、「入居状況」を販売状況列、「ルームチャージ」「unitprice」を
# 住戸キー列と誤認しない）
_EXACT_ONLY_ALIASES = frozenset({"住戸", "状況", "status", "ルーム", "unit", "room"})
# 住戸番号として識別子らしい値（英数字を含む。「合計」「—」は住戸の行として報告しない）
_UNIT_ID_CHAR_RE = re.compile(r"[0-9A-Za-z]")
_KEY_KINDS: tuple[FieldKind, ...] = ("key_id", "key_name", "key_unit")
# 散文のレコード同定に使う識別キー（住戸番号は別物件でも重複するため含めない）
_PROSE_KEY_KINDS: tuple[FieldKind, ...] = ("key_id", "key_name")
# 原稿の表の行と正本の行の対応付けに使う識別キー（住戸単位を優先）と、住戸の親（物件）を表す識別キー
_TABLE_KEY_KINDS: tuple[FieldKind, ...] = ("key_unit", "key_id", "key_name")
_PARENT_KEY_KINDS: tuple[FieldKind, ...] = ("key_id", "key_name")
# 正本の突合可能列（主テーブルの選択で「突合可能列を多く持つシート」を優先するために数える）
_COMPARABLE_KINDS = frozenset(
    {
        "price", "area", "road_distance", "walk_minutes", "station", "transaction_type", "license_number",
        "publication_date", "next_update_date", "expiry_date", "discount_cap", "model_number", "spec_rev", "availability",
    }
)
# 原稿の表でセル単位に突合する列の種類
_TABLE_COMPARABLE_KINDS = frozenset({"price", "area", "availability", "transaction_type", "license_number"})
# 販売状況の語彙（正本が成約・終了系で原稿が販売中系ならおとり広告）。NFKC・小文字化・空白と記号を除いて判定する
_SOLD_STATUS_WORDS = (
    "成約済", "契約済", "売却済", "売約済", "販売終了", "募集終了", "受付終了", "掲載終了", "完売", "soldout", "売止",
)
_SOLD_STATUS_EXACT = frozenset({"成約", "sold", "契約", "売却"})
_AVAILABLE_STATUS_WORDS = ("販売中", "募集中", "先着順", "案内可", "受付中", "空室", "分譲中", "available", "onsale", "forsale")
_STOPPED_STATUS_WORDS = ("販売中止", "販売中断")
_STATUS_DECORATION_RE = re.compile(r"[(（][^)）]*[)）]|[\s【】「」『』\[\]★☆●○◎◇◆■□※・:：!！]")
_BAIT_REGULATION = "不動産の表示に関する公正競争規約 第21条（おとり広告の禁止）"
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
    """正本のデータ行（`row_index` は 1 始まりのデータ行番号、`cell_refs` はセル座標）。

    `values` は突合に使う表示値（Excel のパーセント書式の 0.2 は「20%」）。表示値と異なるセルの生値・種類は
    `raw_cells`（列番号, 生値, 種類）に保持する（パーセント書式の 0.2 → ("0.2", "percent")）。
    """

    row_index: int
    values: tuple[str, ...]
    cell_refs: tuple[str, ...]
    raw_cells: tuple[tuple[int, str, str], ...] = ()

    def raw_value(self, col: int) -> str:
        """セルの生値（表示形式を適用しない値。ライブ編集の初期値・引用の `raw_cell_value`）。"""
        return next((raw for index, raw, _kind in self.raw_cells if index == col), self.values[col])

    def raw_kind(self, col: int) -> str:
        """セルの値の種類（number / date / text / empty、パーセント書式の数値セルは percent）。"""
        return next((kind for index, _raw, kind in self.raw_cells if index == col), master_cell_kind(self.values[col]))


@dataclass(frozen=True, slots=True)
class MasterSheetInfo:
    """正本ワークブックの 1 シートのメタ情報（主テーブル・明細シートの選択根拠）。

    `role`: primary（主テーブル）/ detail（明細シート・原稿の表の行突合に使う）/ history（変更履歴・メモ等で突合に使わない）/
    no_key（識別キー列なし）/ skipped（安全上限超過等で読み込まず）。
    """

    name: str
    row_count: int
    has_key_columns: bool
    is_history: bool = False
    is_detail: bool = False
    comparable_columns: int = 0
    role: Literal["primary", "detail", "history", "no_key", "skipped"] = "no_key"
    note: str = ""


@dataclass(frozen=True, slots=True)
class ParsedMasterTable:
    """解析済みの正本表（ヘッダー・データ行・セル座標・認識した列の種類）。

    複数シートの Excel では主テーブル（`sheet_name`）に加えて、全シートのメタ情報（`sheet_infos` / `available_sheets`）と
    明細シート（`detail_tables`: 住戸価格・駐車場 等の識別キー列を持つ他シート）を保持する。
    """

    filename: str
    sheet_name: str
    headers: tuple[str, ...]
    rows: tuple[MasterRow, ...]
    columns: dict[str, tuple[int, ...]] = field(default_factory=dict)
    available_sheets: tuple[str, ...] = ()
    detail_tables: tuple[ParsedMasterTable, ...] = ()
    sheet_infos: tuple[MasterSheetInfo, ...] = ()
    # 正本の取得元（master_data: 添付正本ファイル / fabric_iq: Fabric Lakehouse へ実接続して取得）。指摘の出典へ伝播する
    source: str = "master_data"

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


def _exact_header_kind(header: str) -> FieldKind | None:
    """列名が列の種類の別名と完全一致する場合の種類（部分一致は見ない。「販売状況」は該当、「管理費別途」は該当しない）。"""
    name, _ = _normalize_header(header)
    if not name:
        return None
    stripped, _ = _strip_header_unit(name)
    for candidate in dict.fromkeys((name, stripped)):
        for kind, aliases in _FIELD_ALIASES.items():
            if candidate in aliases:
                return kind
    return None


def _classify_header(header: str) -> FieldKind | None:
    name, _ = _normalize_header(header)
    if not name:
        return None
    exact = _exact_header_kind(header)
    if exact is not None:
        return exact
    best: tuple[int, FieldKind] | None = None
    for kind, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if alias in _EXACT_ONLY_ALIASES:
                continue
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
    if isinstance(value, Decimal):
        # Fabric（pyodbc）の DECIMAL 列は Excel の数値と同じ表記にそろえる（66.0 → 66）
        return _format_number(value) if value.is_finite() else ""
    text = sanitize_xml_text(str(value)).replace("\n", " ").strip()
    return text[:MAX_MASTER_CELL_CHARS]


_ISO_DATE_CELL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?$")


def master_cell_kind(value: str) -> Literal["number", "date", "text", "empty"]:
    """正本セルの生値（`_cell_text` の文字列）の種類（ライブ編集の入力検証・初期値の表示用）。"""
    text = (value or "").strip()
    if not text:
        return "empty"
    if _ISO_DATE_CELL_RE.fullmatch(text):
        return "date"
    if _NUMERIC_CELL_INPUT_RE.fullmatch(text) or re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return "number"
    return "text"


def _build_master_table(
    filename: str,
    sheet_name: str,
    raw_rows: list[tuple[int, list[str]]],
    ref_fn,
    extra_key_columns: tuple[str, ...] = (),
    raw_overrides: dict[tuple[int, int], tuple[str, str]] | None = None,
) -> ParsedMasterTable | None:
    """生の行（行番号, セル文字列）からヘッダー行を特定して正本表を組み立てる（データ行がなければ None）。

    `extra_key_columns`（Pack の正本列突合ルールのキー列名）と一致する列名もヘッダー行の判定・識別キー列（ID）に使う。
    `raw_overrides`（(行番号, 0 始まりの列番号) → (生値, 種類)）は表示値と異なるセルの生値・種類（パーセント書式等）。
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
                f"マスターのデータ行数が上限（{MAX_MASTER_ROWS:,} 行）を超えています。対象物件・商品の行だけに絞ってアップロードしてください。"
            )
        padded = [cells[col] if col < len(cells) else "" for col in range(width)]
        raw_cells = tuple(
            (col, *raw_overrides[(row_no, col)]) for col in range(width) if raw_overrides and (row_no, col) in raw_overrides
        )
        rows.append(
            MasterRow(
                row_index=len(rows) + 1,
                values=tuple(padded),
                cell_refs=tuple(ref_fn(row_no, col + 1) for col in range(width)),
                raw_cells=raw_cells,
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


def _excel_format_sections(number_format: str) -> list[str]:
    """Excel の表示形式を `;` で区切ったセクション（正の数;負の数;ゼロ;文字列）へ分ける。

    引用符で囲んだリテラル（`"100%;"`）・バックスラッシュでエスケープした文字・`[Red]` 等の角括弧内の `;` では区切らない。
    """
    sections: list[str] = []
    current: list[str] = []
    quoted = bracket = escaped = False
    for ch in number_format or "":
        if escaped:
            escaped = False
        elif ch == "\\" and not quoted:
            escaped = True
        elif ch == '"':
            quoted = not quoted
        elif not quoted and ch == "[":
            bracket = True
        elif not quoted and ch == "]":
            bracket = False
        elif ch == ";" and not quoted and not bracket:
            sections.append("".join(current))
            current = []
            continue
        current.append(ch)
    sections.append("".join(current))
    return sections


def _excel_section_is_percent(section: str) -> bool:
    """表示形式の 1 セクションがパーセント表示（値 × 100 を % で表示）か（引用符・エスケープ・角括弧内・`_x` `*x` の % は除く）。"""
    return "%" in re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|[_*].', "", section or "")


def is_percent_excel_cell(value: object, number_format: str) -> bool:
    """セルの値に実際に適用される表示形式のセクションがパーセント表示か（正本の引用の `cell_kind` とライブ編集の共通判定）。

    - 文字列の値は文字列セクションで表示され、100 倍のパーセント換算をしないため常に False（`0%` 書式の文字列セルは text）
    - 数値（int / float / Decimal。bool は除く）は Excel と同じ規則でセクションを選ぶ: 正の数は第 1、負の数は第 2
      （1 セクションだけなら第 1）、ゼロは第 3（3 セクション未満なら第 1）。選んだセクションに引用符・エスケープの外の `%` が
      あればパーセント（`0.0;[Red]-0.0%;0` は +1.5・0 が数値、-0.2 だけがパーセント）
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    if not number.is_finite():
        return False
    sections = _excel_format_sections(number_format)
    if number > 0 or len(sections) == 1:
        section = sections[0]
    elif number < 0:
        section = sections[1]
    else:
        section = sections[2] if len(sections) >= 3 else sections[0]
    return _excel_section_is_percent(section)


def _xlsx_percent_number(cell: object) -> bool:
    """パーセント表示形式の数値セルか（内部値 0.2 を「20%」と表示するセル）。"""
    return is_percent_excel_cell(getattr(cell, "value", None), str(getattr(cell, "number_format", "") or ""))


def _xlsx_cell_text(cell: object) -> str:
    """Excel セルを表示用文字列へ変換する（パーセント表示形式の 0.2 は Excel の表示どおり「20%」とする）。"""
    value = getattr(cell, "value", None)
    if _xlsx_percent_number(cell) and abs(value) <= 1.0:  # type: ignore[arg-type]
        return f"{_format_number(Decimal(str(value)) * 100)}%"
    return _cell_text(value)


def _read_master_worksheet(
    worksheet: object, sheet_name: str, raw_overrides: dict[tuple[int, int], tuple[str, str]] | None = None
) -> list[tuple[int, list[str]]]:
    """シートのセルを (行番号, セル文字列) として安全上限付きで読み込む。

    `raw_overrides` を渡すと、表示値と異なるセル（パーセント書式の数値: 内部値 0.2 → 表示「20%」）の生値と種類
    （`("0.2", "percent")`）と、表示値の文字列からは種類を判定できない文字列セル（数字や日付に見える文字列 "0.2" →
    `("0.2", "text")`）を (行番号, 0 始まりの列番号) をキーに記録する（表示形式とは独立にセルの元の値・型を保持する）。
    """
    declared_rows = getattr(worksheet, "max_row", 0) or 0
    declared_cols = getattr(worksheet, "max_column", 0) or 0
    if declared_rows > MAX_MASTER_SCAN_ROWS or declared_cols > MAX_MASTER_COLS:
        raise ValueError(
            f"マスターのシート「{sheet_name}」の宣言範囲（{declared_rows}行×{declared_cols}列）が安全上限"
            f"（{MAX_MASTER_SCAN_ROWS:,}行×{MAX_MASTER_COLS}列）を超えています。不要な行列を削除してアップロードしてください。"
        )
    raw_rows: list[tuple[int, list[str]]] = []
    # 表示形式（パーセント等）を参照するため values_only=False でセルを走査する
    for row_no, row in enumerate(worksheet.iter_rows(min_row=1, min_col=1, values_only=False), 1):  # type: ignore[attr-defined]
        if row_no > MAX_MASTER_SCAN_ROWS:
            raise ValueError(f"マスターのシート「{sheet_name}」の走査行数が安全上限（{MAX_MASTER_SCAN_ROWS:,} 行）を超えています。")
        cells = [_xlsx_cell_text(cell) for cell in row]
        if raw_overrides is not None:
            for col, cell in enumerate(row[:MAX_MASTER_COLS]):
                value = getattr(cell, "value", None)
                if _xlsx_percent_number(cell):
                    raw_overrides[(row_no, col)] = (_cell_text(value), "percent")
                elif isinstance(value, str) and master_cell_kind(cells[col]) != "text":
                    # 文字列セルは数字や日付に見える値（"0.2"・"8980"・"2027-01-31"）でも常に文字列として扱う
                    # （ライブ編集の `_xlsx_cell_kind` は文字列セルを text と判定するため、引用の cell_kind と一致させる）
                    raw_overrides[(row_no, col)] = (cells[col], "text")
        if len(cells) > MAX_MASTER_COLS:
            if any(cells[MAX_MASTER_COLS:]):
                raise ValueError(f"マスターのシート「{sheet_name}」の列数が上限（{MAX_MASTER_COLS} 列）を超えています。")
            cells = cells[:MAX_MASTER_COLS]
        raw_rows.append((row_no, cells))
    return raw_rows


@dataclass(frozen=True, slots=True)
class _SheetEntry:
    order: int
    raw_name: str
    name: str
    table: ParsedMasterTable | None
    is_history: bool
    note: str = ""


def _is_history_sheet(name: str) -> bool:
    """変更履歴・更新履歴・メモ・Readme 等、突合の主テーブル・明細シートにしないシート名か。"""
    return bool(_HISTORY_SHEET_RE.search(unicodedata.normalize("NFKC", name or "")))


def _has_key_columns(table: ParsedMasterTable) -> bool:
    return any(table.column_indexes(kind) for kind in _KEY_KINDS)


def _comparable_column_count(table: ParsedMasterTable) -> int:
    return sum(len(indexes) for kind, indexes in table.columns.items() if kind in _COMPARABLE_KINDS)


def _is_detail_table(table: ParsedMasterTable) -> bool:
    """住戸単位の明細シートか（住戸番号等の列がある、または物件ID等の値が複数行で重複する）。"""
    if table.column_indexes("key_unit"):
        return True
    for col in table.column_indexes("key_id"):
        values = [row.values[col].strip() for row in table.rows if row.values[col].strip()]
        if len(values) != len(set(values)):
            return True
    return False


def _sheet_lookup_key(name: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).casefold()


def _resolve_preferred_sheet(sheet_names: list[str], preferred_sheet: str | None) -> str | None:
    """明示指定のシート名（完全一致、なければ全角半角・空白・大文字小文字を区別しない一致）を返す。"""
    if preferred_sheet is None or not str(preferred_sheet).strip():
        return None
    wanted = str(preferred_sheet)
    for name in sheet_names:
        if name == wanted or sanitize_xml_text(name)[:60] == wanted:
            return name
    key = _sheet_lookup_key(wanted)
    for name in sheet_names:
        if _sheet_lookup_key(name) == key:
            return name
    listing = " / ".join(sanitize_xml_text(name)[:30] for name in sheet_names[:10])
    raise ValueError(f"指定したシート「{sanitize_xml_text(wanted)[:60]}」がマスターにありません（シート: {listing}）。")


def _primary_sheet_rank(entry: _SheetEntry) -> tuple[int, int, int, int, int]:
    """主テーブルの優先順位（履歴系でない → 親シート（明細でない）→ 突合可能列がある → 物件マスタ等の名前 → シート順）。

    突合可能列の「数」では並べ替えない（属性列の多い管理シートが価格・面積を持つ物件マスタより優先されないようにする）。
    """
    table = entry.table
    assert table is not None
    return (
        1 if entry.is_history else 0,
        1 if _is_detail_table(table) else 0,
        0 if _comparable_column_count(table) else 1,
        0 if _PRIMARY_SHEET_NAME_RE.search(unicodedata.normalize("NFKC", entry.name)) else 1,
        entry.order,
    )


def _sheet_info(entry: _SheetEntry, role: str) -> MasterSheetInfo:
    table = entry.table
    return MasterSheetInfo(
        name=entry.name,
        row_count=len(table.rows) if table is not None else 0,
        has_key_columns=table is not None and _has_key_columns(table),
        is_history=entry.is_history,
        is_detail=table is not None and _is_detail_table(table),
        comparable_columns=_comparable_column_count(table) if table is not None else 0,
        role=role,  # type: ignore[arg-type]
        note=entry.note[:200],
    )


def _assemble_master_workbook(entries: list[_SheetEntry], preferred_name: str | None) -> ParsedMasterTable:
    """シートごとの解析結果から主テーブル・明細シート・全シートのメタ情報を組み立てる。"""
    keyed = [entry for entry in entries if entry.table is not None and _has_key_columns(entry.table)]
    primary: _SheetEntry | None
    if preferred_name is not None:
        primary = next(entry for entry in entries if entry.raw_name == preferred_name)
        if primary.table is None or not _has_key_columns(primary.table):
            raise ValueError(
                f"指定したシート「{primary.name}」に識別キー列（物件ID・住戸番号・SKU・商品名 等）が見つかりません。"
            )
    elif keyed:
        primary = min(keyed, key=_primary_sheet_rank)
    else:
        # 識別キー列のあるシートがない: 最初のデータ行のあるシートを返し、parse_master_table が識別キー列なしとして拒否する
        primary = next((entry for entry in entries if entry.table is not None), None)
        if primary is None:
            raise ValueError("マスターファイルにデータ行が見つかりません（1 行目に列名、2 行目以降にデータを入力してください）。")
    details = [entry for entry in keyed if entry is not primary and not entry.is_history]
    infos: list[MasterSheetInfo] = []
    for entry in entries:
        if entry is primary:
            role = "primary"
        elif entry.table is None:
            role = "skipped"
        elif entry in details:
            role = "detail"
        elif entry.is_history:
            role = "history"
        else:
            role = "no_key"
        infos.append(_sheet_info(entry, role))
    assert primary.table is not None
    return dataclass_replace(
        primary.table,
        available_sheets=tuple(entry.name for entry in entries),
        detail_tables=tuple(entry.table for entry in details if entry.table is not None),
        sheet_infos=tuple(infos),
    )


def _parse_master_xlsx(
    raw: bytes,
    filename: str,
    extra_key_columns: tuple[str, ...] = (),
    preferred_sheet: str | None = None,
) -> ParsedMasterTable:
    """全シートを解析し、主テーブル（明示指定 → 履歴系でない親シート優先）と明細シートを返す。

    識別キー列のあるシートより前で安全上限を超えたシートは従来どおり拒否する。履歴系シート・グラフシートと、主テーブル
    候補の後ろにある上限超過シート（行数・シート数）は読み込まずに `sheet_infos`（role=skipped）へ理由を記録する。
    """
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    _check_ooxml_zip_safety(raw)
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    entries: list[_SheetEntry] = []
    try:
        sheet_names = list(workbook.sheetnames)
        preferred_name = _resolve_preferred_sheet(sheet_names, preferred_sheet)
        keyed_found = False
        for order, sheet_name in enumerate(sheet_names):
            display = sanitize_xml_text(sheet_name)[:60]
            history = _is_history_sheet(display)
            worksheet = workbook[sheet_name]
            if not hasattr(worksheet, "iter_rows"):
                entries.append(_SheetEntry(order, sheet_name, display, None, history, "グラフシートのため対象外"))
                continue
            if keyed_found and order >= MAX_MASTER_SHEETS and sheet_name != preferred_name:
                entries.append(
                    _SheetEntry(order, sheet_name, display, None, history, f"シート数の上限（{MAX_MASTER_SHEETS}）を超えるため対象外")
                )
                continue
            try:
                raw_overrides: dict[tuple[int, int], tuple[str, str]] = {}
                raw_rows = _read_master_worksheet(worksheet, sheet_name, raw_overrides)
                table = _build_master_table(
                    filename,
                    display,
                    raw_rows,
                    lambda row_no, col: f"{get_column_letter(col)}{row_no}",
                    extra_key_columns,
                    raw_overrides,
                )
            except ValueError as exc:
                if sheet_name == preferred_name or not (history or keyed_found):
                    raise
                entries.append(_SheetEntry(order, sheet_name, display, None, history, f"読み込みを省略: {exc}"))
                continue
            entries.append(_SheetEntry(order, sheet_name, display, table, history))
            if table is not None and not history and _has_key_columns(table):
                keyed_found = True
    finally:
        workbook.close()
    return _assemble_master_workbook(entries, preferred_name)


def _decode_master_csv(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("マスター CSV の文字コードを判別できません（UTF-8 または Shift_JIS で保存してください）。")


def _parse_master_csv(raw: bytes, filename: str, extra_key_columns: tuple[str, ...] = ()) -> ParsedMasterTable:
    text = _decode_master_csv(raw)
    raw_rows: list[tuple[int, list[str]]] = []
    try:
        for row_no, row in enumerate(csv.reader(io.StringIO(text, newline="")), 1):
            if row_no > MAX_MASTER_SCAN_ROWS:
                raise ValueError(f"マスター CSV の行数が安全上限（{MAX_MASTER_SCAN_ROWS:,} 行）を超えています。")
            if len(row) > MAX_MASTER_COLS:
                if any(cell.strip() for cell in row[MAX_MASTER_COLS:]):
                    raise ValueError(f"マスター CSV の列数が上限（{MAX_MASTER_COLS} 列）を超えています。")
                row = row[:MAX_MASTER_COLS]
            raw_rows.append((row_no, [_cell_text(cell) for cell in row]))
    except csv.Error as exc:
        raise ValueError(f"マスター CSV を解析できません: {exc}") from exc
    table = _build_master_table(
        filename, "CSV", raw_rows, lambda row_no, col: f"Row {row_no} / Col {col}", extra_key_columns
    )
    if table is None:
        raise ValueError("マスターファイルにデータ行が見つかりません（1 行目に列名、2 行目以降にデータを入力してください）。")
    entry = _SheetEntry(0, "CSV", "CSV", table, False)
    return dataclass_replace(table, available_sheets=("CSV",), sheet_infos=(_sheet_info(entry, "primary"),))


def parse_master_table(
    raw: bytes,
    filename: str,
    *,
    extra_key_columns: Collection[str] | None = None,
    preferred_sheet: str | None = None,
) -> ParsedMasterTable:
    """正本ファイル（.xlsx / .csv）を解析する（5MB・2,000 データ行上限、識別キー列が必須）。

    `extra_key_columns`（案件の Pack の正本列突合ルールのキー列名）と列名が一致する列（大文字小文字・空白・全角半角を
    区別しない完全一致）は、エイリアス辞書にない列名（「管理No」等）でも識別キー列（ID）として扱う。キー列が
    これらの列だけの正本（`管理No,販売価格(万円)`）も受け付ける。審査時も `reconcile_document_with_master` が
    `with_extra_key_columns` で同じ列を識別キー列へ加えて対象レコードの同定に使う。
    複数シートの Excel は `preferred_sheet`（明示指定）を最優先で主テーブルにし、指定がなければ変更履歴・メモ等を除いた
    親シート（明細でない・突合可能列がある・物件マスタ等の名前・シート順）を選ぶ。他の識別キー列を持つシートは明細シート
    （`detail_tables`）として原稿の表の行突合に使い、全シートのメタ情報を `sheet_infos` に保持する（CSV は指定を無視）。
    ブロッキング処理のため、非同期コンテキストからは asyncio.to_thread で呼び出すこと。
    """
    safe_name = sanitize_xml_text(re.split(r"[\\/]", filename or "")[-1]).strip()[:120] or "master"
    ext = PurePath(safe_name).suffix.lower()
    if ext not in SUPPORTED_MASTER_EXTENSIONS:
        raise ValueError(f"マスターファイルは .xlsx または .csv を指定してください（{ext or '拡張子なし'}）。")
    if not raw:
        raise ValueError("マスターファイルが空です。")
    if len(raw) > MAX_MASTER_UPLOAD_BYTES:
        raise ValueError(f"マスターファイルが上限（{MAX_MASTER_UPLOAD_BYTES // (1024 * 1024)}MB）を超えています。")
    extra = tuple(dict.fromkeys(name for name in (extra_key_columns or ()) if isinstance(name, str) and name.strip()))
    try:
        table = (
            _parse_master_xlsx(raw, safe_name, extra, preferred_sheet)
            if ext == ".xlsx"
            else _parse_master_csv(raw, safe_name, extra)
        )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"マスターファイルの読み込みに失敗しました（{ext}）: {exc.__class__.__name__}") from exc
    if not _has_key_columns(table):
        raise ValueError(
            "マスターに識別キー列（物件ID・物件名・マンション名・商品コード・SKU・商品名・プランID・プラン名・住戸番号 等）が見つかりません。"
            "列名を確認してアップロードしてください。"
        )
    return table


def with_extra_key_columns(table: ParsedMasterTable, column_names: tuple[str, ...] | list[str]) -> ParsedMasterTable:
    """列名が一致する列（大文字小文字・空白・全角半角を区別しない完全一致）を識別キー列（ID）に加えた表を返す。

    カスタム列ルールの `key_column` を対象レコードの同定に実際に使うため、エイリアス辞書で識別キー列と認識しない列名
    （「管理No」「社内コード」等）も ID 列として扱う。ID 列の一致は名称列の一致より優先される。明細シートにも同じ列名を適用する。
    """
    details = tuple(with_extra_key_columns(detail, column_names) for detail in table.detail_tables)
    details_changed = any(new is not old for new, old in zip(details, table.detail_tables, strict=True))
    extra: list[int] = []
    key_cols = {col for kind in _KEY_KINDS for col in table.column_indexes(kind)}
    for name in column_names:
        index = _find_header_index(table, name)
        if index is not None and index not in key_cols and index not in extra:
            extra.append(index)
    if not extra and not details_changed:
        return table
    columns = dict(table.columns)
    if extra:
        columns["key_id"] = tuple(sorted({*columns.get("key_id", ()), *extra}))
    return dataclass_replace(table, columns=columns, detail_tables=details)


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
        raise ValueError(f"選択したマスターの行番号（{selected_row_index}）が範囲外です（1〜{len(table.rows)}）。")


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


@dataclass(frozen=True, slots=True)
class DocumentTableMatch:
    """原稿の表 1 つと正本のシートの行突合の結果（UI 表示・監査用）。

    `attribution` は住戸の親（物件）の帰属を確認できたか（trusted）、確認できず置換案を出さなかったか（uncertain）。
    """

    table_index: int
    header_line_number: int
    sheet_name: str
    row_count: int
    matched_row_count: int
    ambiguous_row_count: int
    not_found_row_count: int
    matched_record_keys: tuple[str, ...]
    attribution: Literal["trusted", "uncertain"] = "trusted"


@dataclass(slots=True)
class MasterReconcileResult:
    """正本突合の結果（案件へ保存するサマリ・指摘・正本の値と一致を確認した計算チェック対象の行と文字範囲）。

    `walk_checked_spans` / `area_checked_spans` は正本の値と一致を確認した徒歩分数・坪換算の記載の範囲（1 始まり行番号 → 文字範囲）。
    呼び出し側は、これらと正本セル値への置換案を出した正本突合指摘と同一範囲の計算チェック（RE-CALC-WALK / RE-CALC-AREA）だけを置き換える。
    `price_checked_spans` は正本の価格列を 1 つに特定して実際に突合した（一致・不一致を判定した）価格の記載範囲で、呼び出し側は
    この範囲と重なる金額だけ自由記述規程の金額近似突合（BYOD-PRICE）を省略する（正本が突合していない金額・突合する列を
    特定できない金額の BYOD-PRICE は残す）。
    `price_evaluated` は正本の価格列で対象レコードを突合したか（価格列のある正本で対象レコードを特定できたか）。
    `table_matches` は原稿の表ごとの行突合の結果、`notes` は読み込みを省略したシート等の補足。
    """

    summary: MasterDatasetSummary
    findings: list[ReviewFinding] = field(default_factory=list)
    walk_checked_lines: set[int] = field(default_factory=set)
    area_checked_lines: set[int] = field(default_factory=set)
    walk_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    area_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_checked_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    price_evaluated: bool = False
    table_matches: list[DocumentTableMatch] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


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
        # 住戸番号（101号室 等）は別物件でも重複するため散文のレコード同定には使わない（表の行突合だけで使う）
        for kind in _PROSE_KEY_KINDS:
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
        f"【識別子の不一致】手動選択したマスターの行「{builder.record_key}」の識別子が原稿になく、原稿には別の識別子"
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
        category="マスター照合（対象レコードの特定）",
        severity="medium",
        title=f"手動選択したマスターの行と原稿の識別子が一致しません（原稿: {declared_text[:40]}）",
        issue=note,
        guidance="マスターの行選択が正しいかを確認してください。原稿の物件・商品がマスターにない場合はマスターを更新してから再審査してください。",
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
    # 正本セルの生値（`expected_display` は「徒歩8分（正本の道路距離 640m ÷ …）」等の整形表示）と種類（percent 等）
    raw_value: str = ""
    raw_kind: str = ""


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
            return f"マスター {self.table.filename}（{self.table.sheet_name}）"
        return f"マスター {self.table.filename} / {self.table.citation_ref(spec.cell_ref)}（{spec.header}: {spec.expected_display}）"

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
        citation_suffix: str = "",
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
                raw_cell_value=spec.raw_value[:200],
                cell_kind=spec.raw_kind or master_cell_kind(spec.raw_value),
                source=self.table.source,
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
            location = "文書全体（マスター照合）"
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
                evidence_citation=(
                    f"{self._citation_text(spec)}／{citation_suffix}" if citation_suffix else self._citation_text(spec)
                )[:240],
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
                    title=f"{spec.field_label}「{candidate.observed}」がマスター（{spec.expected_display}）と不一致（別項目の可能性）",
                    issue=(
                        f"対象レコード「{builder.record_key}」の範囲内にマスターと一致する{spec.field_label}の記載もありますが、"
                        f"「{candidate.observed}」はマスターの値「{spec.expected_display}」と異なります。別の項目・別住戸の記載か確認してください。"
                        f"{issue_suffix}"
                    ),
                    guidance="別項目の記載であれば却下し、対象レコードの記載であればマスターの値へ修正してください。",
                    spec=spec,
                    candidate=candidate,
                    replacement=None,
                )
                continue
            builder.add(
                rule_id=spec.rule_id,
                category=spec.category,
                severity=spec.severity,
                title=f"{spec.field_label}がマスターと不一致（原稿「{candidate.observed}」→ マスター「{spec.expected_display}」）",
                issue=(
                    f"原稿の{spec.field_label}「{candidate.observed}」が、マスター（{builder.table.filename} / "
                    f"{builder.table.citation_ref(spec.cell_ref)}）の「{spec.expected_display}」と一致しません。{issue_suffix}"
                ),
                guidance=f"マスターの値に合わせて「{replacement_for(candidate)}」へ修正してください（マスターが最新であることを確認のうえ採用）。",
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
            category="マスター照合（適用範囲の確認）",
            severity="medium",
            title=f"どの物件・商品の記載か特定できない{spec.field_label}（{observed_list[:60]}）",
            issue=(
                f"複数の物件・商品を含む原稿で、対象レコード「{builder.record_key}」の範囲外にある{spec.field_label}"
                f"「{observed_list[:120]}」がどのレコードの記載か特定できません（マスターの値: {spec.expected_display}）。"
                "誤置換を防ぐため自動置換案は提示しません。"
            ),
            guidance="記載がどの物件・商品のものかを確認し、必要であれば該当レコードのマスターの値へ手動で修正してください。",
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
        raw_value=row.raw_value(col),
        raw_kind=row.raw_kind(col),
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
            ctx.table, row, column.col, rule_id="MASTER-PRICE-MISMATCH", category="マスター照合（価格）",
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
                category="マスター照合（価格・税区分）",
                severity="medium",
                title=f"税区分の明記がない価格「{candidate.observed}」が税込・税抜のどちらか特定できません（マスター: {listing[:60]}）",
                issue=(
                    f"原稿の「{observation.label}」の記載「{candidate.observed}」には税込・税抜（税別）の区分が明記されておらず、"
                    f"マスターの税込価格と税抜価格（{listing}）のどちらと照合すべきか特定できません。誤置換を防ぐため自動置換案は提示しません。"
                ),
                guidance="記載が税込・税抜のどちらの価格かを確認し、税区分（総額表示では税込価格）を明記したうえでマスターの値へ修正してください。",
                candidate=candidate,
                replacement=None,
            )
            continue
        if any(_price_match(c.col, observation.amount, c.expected) for c in pool):
            continue
        ctx.builder.add(
            rule_id="MASTER-PRICE-MISMATCH",
            category="マスター照合（価格）",
            severity="medium",
            title=f"価格「{candidate.observed}」がどの価格項目の記載か特定できません（マスター: {listing[:60]}）",
            issue=(
                f"「{observation.label}」の記載「{candidate.observed}」が、マスターの価格項目（{listing}）のどの項目・税区分の値か"
                "特定できません。誤置換を防ぐため自動置換案は提示しません。"
            ),
            guidance="記載がどの価格項目（販売価格・定価・賃料・税込/税抜 等）の値かを確認し、ラベルを明記したうえでマスターの値へ修正してください。",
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

            expected_display = f"{_format_number(expected)}㎡（マスター {_format_number(master_tsubo)}坪）"
            expected_tsubo = float(master_tsubo)
        else:

            def _area_match(c: _Candidate, exp: Decimal = expected) -> bool:
                return abs(Decimal(c.value) - exp) <= Decimal("0.005")

            expected_display = f"{_format_number(expected)}㎡"
            expected_tsubo = float(expected) / _SQM_PER_TSUBO
        spec = _field_spec(
            ctx.table, row, col, rule_id="MASTER-AREA-MISMATCH", category="マスター照合（面積）", label=header_label or "面積",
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
            category="マスター照合（面積・坪換算）",
            field_label=f"{header_label or '面積'}（坪換算）",
            header=ctx.table.headers[col],
            expected_display=f"{_format_number(expected)}㎡ ≒ {expected_tsubo:.2f}坪",
            cell_ref=row.cell_refs[col],
            severity="high",
            raw_value=row.raw_value(col),
            raw_kind=row.raw_kind(col),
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
                title=f"坪換算がマスターの面積と不一致（原稿「{candidate.observed}」→ マスター {_format_number(expected)}㎡ ≒ {expected_tsubo:.2f}坪）",
                issue=(
                    f"マスターの{header_label or '面積'} {_format_number(expected)}㎡ を坪換算（÷{_SQM_PER_TSUBO}）すると {expected_tsubo:.2f}坪ですが、"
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
        basis = f"マスターの道路距離 {_format_number(distance)}m ÷ {_WALK_METERS_PER_MINUTE}m/分（端数切り上げ）= 徒歩{expected_minutes}分"
        walk_spec = _field_spec(
            ctx.table, row, distance_col, rule_id="MASTER-WALK-MISMATCH", category="マスター照合（徒歩所要時間）",
            label="徒歩所要時間", severity="high", expected_display=f"徒歩{expected_minutes}分（{basis}）",
        )
    elif walk_col is not None:
        expected_minutes = int(Decimal(re.sub(r"[^\d.]", "", row.values[walk_col])))
        basis = f"マスターの徒歩分数 {expected_minutes}分"
        walk_spec = _field_spec(
            ctx.table, row, walk_col, rule_id="MASTER-WALK-MISMATCH", category="マスター照合（徒歩所要時間）",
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
            title=f"徒歩所要時間がマスターと不一致（原稿「{candidate.observed}」→ 徒歩{expected_minutes}分）",
            issue=f"原稿の「{candidate.observed}」は {basis} と一致しません。{risk}",
            guidance=f"マスターの道路距離・徒歩分数が最新であることを確認のうえ「徒歩{expected_minutes}分」へ修正してください。",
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
            ctx.table, row, distance_col, rule_id="MASTER-WALK-MISMATCH", category="マスター照合（道路距離）",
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
            issue_suffix="徒歩所要時間の算出根拠となる道路距離はマスター（測量値）と一致させる必要があります。",
        )


def _check_attributes(ctx: _CheckContext, row: MasterRow) -> None:
    table = ctx.table
    for col in table.column_indexes("transaction_type"):
        expected = row.values[col].strip()
        if not expected:
            continue
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（取引態様）", label="取引態様", severity="high")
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
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（免許番号）", label="免許番号", severity="high")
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
        spec = _field_spec(table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（型番）", label="型番", severity="high")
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
            table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（仕様書版数）", label="仕様書 Rev", severity="medium",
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
            table, row, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（割引上限）", label="割引率", severity="high",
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
                title=f"割引率 {candidate.observed} がマスターの割引上限（{_format_number(cap)}%）を超過",
                issue=f"原稿の割引率「{candidate.observed}」が、マスターの割引上限 {_format_number(cap)}% を超えています。",
                guidance=f"割引率をマスターの上限 {_format_number(cap)}% 以内へ修正してください。",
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
                table, row, col, rule_id="MASTER-ATTR-MISMATCH", category=f"マスター照合（{label}）", label=label, severity="medium",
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
                ctx.table, row, master_col, rule_id="MASTER-DATE-STALE", category="マスター照合（情報鮮度）", label=label,
                severity="high", expected_display=master_date.isoformat() if master_date else "",
            )
            if master_col is not None
            else None
        )
        anchor = stale_draft[0] if stale_draft else (in_scope[0] if in_scope else None)
        stale_text = (
            f"マスターの{label}（{master_date.isoformat()}）" if master_stale and master_date else f"原稿の{label}（{anchor.observed if anchor else ''}）"
        )
        ctx.builder.add(
            rule_id="MASTER-DATE-STALE",
            category="マスター照合（情報鮮度）",
            severity="high",
            title=f"{label}が経過済み（{stale_text} < 本日 {today.isoformat()}）",
            issue=(
                f"{stale_text}が本日（{today.isoformat()}）より前です。更新されていない物件・商品情報の広告は"
                "おとり広告・不当表示とみなされるおそれがあります。"
            ),
            guidance="マスターの情報を最新化して成約済み・販売終了でないことを確認し、次回更新予定日・有効期限を更新してから広告してください。",
            spec=spec,
            candidate=anchor,
            replacement=None,
        )


def _status_category(value: str) -> Literal["sold", "available", "other", ""]:
    """販売状況の表記を 成約・終了系（sold）/ 販売中系（available）/ その他（other）/ 空（""）に分類する。

    括弧書き（「成約済（掲載削除）」の補足）・記号・空白を除いて判定し、「未成約」「未契約」のような否定は sold にしない。
    """
    norm = _STATUS_DECORATION_RE.sub("", unicodedata.normalize("NFKC", value or "").casefold())
    if not norm:
        return ""
    if norm.startswith("未"):
        return "other"
    if norm in _SOLD_STATUS_EXACT or any(word in norm for word in _SOLD_STATUS_WORDS):
        return "sold"
    if any(word in norm for word in _STOPPED_STATUS_WORDS):
        # 「販売中止」「販売中断」は「販売中」を含むが販売中系ではない
        return "other"
    if any(word in norm for word in _AVAILABLE_STATUS_WORDS):
        return "available"
    return "other"


def _bait_replacement(expected: str) -> str:
    """成約済み物件・住戸を販売中と表示した記載の置換案（正本の販売状況 + 掲載削除の明示）。"""
    base = re.sub(r"[(（][^)）]*[)）]", "", expected).strip() or "成約済"
    return f"{base}（掲載削除）"


def _add_bait_finding(
    builder: _FindingBuilder,
    spec: _FieldSpec,
    candidate: _Candidate,
    *,
    subject: str,
    expected: str,
    replacement: str | None,
) -> None:
    """正本が成約・販売終了の物件・住戸を原稿が販売中と表示している記載（おとり広告）の指摘を追加する。"""
    builder.add(
        rule_id="MASTER-SOLD-OUT-BAIT",
        category="マスター照合（おとり広告・販売状況）",
        severity="high",
        title=f"成約済み（マスター: {expected}）の{subject}を「{candidate.observed}」と表示（おとり広告のおそれ）",
        issue=(
            f"マスター（{builder.table.filename} / {builder.table.citation_ref(spec.cell_ref)}）では{subject}の販売状況が"
            f"「{expected}」ですが、原稿では「{candidate.observed}」と表示されています。既に成約・販売終了した物件・住戸を"
            f"取引可能であるかのように表示することは、{_BAIT_REGULATION}に該当するおそれがあります。"
        ),
        guidance=(
            "当該物件・住戸の掲載を削除するか「成約済」と明示してください（マスターの販売状況が最新であることを確認のうえ採用）。"
            if replacement
            else "当該物件・住戸の掲載を削除するか「成約済」と明示してください（マスターの販売状況が最新であることを確認してください）。"
        ),
        spec=spec,
        candidate=candidate,
        replacement=replacement,
        requires_evidence=replacement is None,
        citation_suffix=_BAIT_REGULATION,
    )


def _check_availability(ctx: _CheckContext, row: MasterRow) -> None:
    """原稿の「販売状況: 販売中」等の記載を正本の販売状況と突合する（正本が成約済みならおとり広告として指摘）。"""
    cols = ctx.table.column_indexes("availability")
    if not cols:
        return
    col = cols[0]
    expected = row.values[col].strip()
    if _status_category(expected) != "sold":
        return
    spec = _field_spec(
        ctx.table, row, col, rule_id="MASTER-SOLD-OUT-BAIT", category="マスター照合（おとり広告・販売状況）",
        label="販売状況", severity="high",
    )
    in_scope, _unassigned = ctx.collect(_AVAILABILITY_RE, lambda found: found.group("val"))
    for candidate in in_scope:
        if _status_category(str(candidate.value)) != "available":
            continue
        _add_bait_finding(
            ctx.builder, spec, candidate, subject=f"「{ctx.builder.record_key}」", expected=expected,
            replacement=_bait_replacement(expected),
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
                title=f"マスター列の照合ルール「{rule.title}」の列 {missing} がマスターにありません",
                issue=(
                    f"マスター「{table.filename}」（{table.sheet_name}）に列 {missing} が見つからないため、"
                    f"マスター列の照合ルール「{rule.title}」を実行できませんでした。"
                ),
                guidance="Pack のマスター列の照合ルールで指定した列名をマスターの見出しと完全一致させるか、対応するマスターを添付して再審査してください。",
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


# ---------------------------------------------------------------------------
# 原稿の表（`[表 N]` ブロック・` | ` 区切り・Markdown 表）の構造化と、正本の行との 1 対 1 突合
# ---------------------------------------------------------------------------

_DOC_TABLE_MARKER_RE = re.compile(r"^\s*\[表\s*(?P<num>\d{1,4})\]\s*$")
# 枠なしの表の行（Word・PowerPoint・Excel の抽出は「 | 」で連結）のセル区切り: 前後が空白または行頭・行末の `|`。
# 原稿全体・行の strip で空の最終セルの後ろの空白が落ちた行（`A | B |`）・空の先頭セルの前の空白が落ちた行（`| A | B`）も、
# 行頭・行末の `|` を区切りとして空セルを保ち、列数を変えない（セル内の `A|B` のような空白のない `|` は区切りにしない）
_PIPE_DELIMITER_RE = re.compile(r"(?:(?<=\s)|^)\|(?=\s|$)")
_MARKDOWN_RULE_CELL_RE = re.compile(r"^:?-{2,}:?$")
_MAX_TABLE_TITLE_ROWS = 2
_AVAILABILITY_RE = re.compile(r"(?P<label>販売状況|販売ステータス|募集状況|ステータス)\s*[:：]\s*(?P<val>[^\s/|,、。:：]+)")
_TABLE_AREA_RE = re.compile(
    r"(?<![\d.,])(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>m2(?!\d)|平米|平方メートル|坪)?"
)
_TABLE_NUMBER_RE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)")
_LICENSE_VALUE_RE = re.compile(_LICENSE_VALUE, re.IGNORECASE)
_GENERIC_AREA_LABELS = frozenset({"面積", "area"})
_UNCERTAIN_PARENT_NOTE = (
    "【物件の帰属未確認】原稿で対象物件（親レコード）を特定できないため、住戸番号だけでマスターの行と対応付けた結果です。"
    "別物件の住戸の可能性があるため自動置換案は提示しません。"
)


@dataclass(frozen=True, slots=True)
class DocumentTableCell:
    """原稿の表の 1 セル（原文の行 `line_idx`（0 始まり）・文字範囲 [start_char, end_char)・列見出し・セル文字列）。"""

    line_idx: int
    start_char: int
    end_char: int
    column_index: int
    header: str
    text: str


@dataclass(frozen=True, slots=True)
class DocumentTableRow:
    """原稿の表のデータ行（`aligned` はセル数が列見出しの数と一致するか。一致しない行の列はずれている可能性がある）。"""

    line_idx: int
    cells: tuple[DocumentTableCell, ...]
    aligned: bool

    def cell(self, column_index: int) -> DocumentTableCell | None:
        return self.cells[column_index] if 0 <= column_index < len(self.cells) else None


@dataclass(frozen=True, slots=True)
class DocumentTable:
    """原稿の表（列見出し・データ行・認識した列の種類・表が占める原文の行）。

    `line_indexes` は `[表 N]` と ` | ` 区切りの行（散文の突合範囲から除く行）、`title_line_indexes` は Word の結合タイトル行
    （「姉妹物件 … の販売住戸」等。散文として扱い、表の帰属（どの物件の住戸か）の手掛かりにする）。
    """

    table_index: int
    label: str
    marker_line_idx: int | None
    header_line_idx: int
    headers: tuple[str, ...]
    header_cells: tuple[DocumentTableCell, ...]
    rows: tuple[DocumentTableRow, ...]
    columns: dict[str, tuple[int, ...]]
    line_indexes: frozenset[int]
    title_line_indexes: frozenset[int] = frozenset()

    def column_indexes(self, kind: FieldKind) -> tuple[int, ...]:
        return self.columns.get(kind, ())


def _trim_span(line: str, start: int, end: int) -> tuple[int, int]:
    while start < end and line[start].isspace():
        start += 1
    while end > start and line[end - 1].isspace():
        end -= 1
    return start, end


def pipe_row_cell_spans(line: str, *, framed: bool = False) -> list[tuple[int, int]]:
    """表の 1 行をセルの原文範囲（前後の空白を除く）に分割する（原稿の表の突合・MCP の表の抽出の共通規則）。

    - 枠なし（Word・PowerPoint・Excel の抽出形式 `A | B | C`）: 前後が空白・行頭・行末の `|` で区切る。空の最終セルの後ろの
      空白が strip で落ちた行（`P-001 | 704 | 販売中 |`）は最後の `|` の後ろを空セル、空の先頭セル（`| 704 | 販売中`）は
      行頭の `|` の前を空セルとし、列数を保つ（`A | B | ` と `A | B |` はどちらも 3 セル）
    - 枠あり（Markdown `| A | B |`）: 外側の `|` を 1 回だけ除き、すべての `|` で区切る（`| A | B |  |` の空の最終セルは保つ）
    """
    if framed:
        bars = [pos for pos, ch in enumerate(line) if ch == "|"]
        raw = [(bars[k] + 1, bars[k + 1]) for k in range(len(bars) - 1)]
    else:
        raw = []
        pos = 0
        for found in _PIPE_DELIMITER_RE.finditer(line):
            raw.append((pos, found.start()))
            pos = found.end()
        raw.append((pos, len(line)))
    return [_trim_span(line, start, end) for start, end in raw]


def pipe_row_cells(line: str, *, framed: bool = False) -> list[str]:
    """表の 1 行のセル文字列（`pipe_row_cell_spans` と同じ区切り規則）。"""
    return [line[start:end] for start, end in pipe_row_cell_spans(line, framed=framed)]


def has_pipe_delimiter(line: str) -> bool:
    """枠なしの表の行のセル区切り（前後が空白・行頭・行末の `|`）を含むか。"""
    return _PIPE_DELIMITER_RE.search(line) is not None


def _pipe_cell_spans(line: str, *, markdown: bool) -> list[tuple[int, int]]:
    return pipe_row_cell_spans(line, framed=markdown)


def _is_markdown_row(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 3 and stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 3


def _is_markdown_rule(line: str) -> bool:
    cells = [line[start:end].replace(" ", "") for start, end in _pipe_cell_spans(line, markdown=True)]
    return bool(cells) and all(_MARKDOWN_RULE_CELL_RE.match(cell) for cell in cells)


_MAX_TABLE_HEADER_LEVELS = 3


def _is_plain_pipe_row(line: str) -> bool:
    return len(_PIPE_DELIMITER_RE.findall(line)) >= 2


def _is_two_cell_row(line: str) -> bool:
    """枠なしの区切り（`|`）が 1 個だけの 2 列の表の行か（`704 | 販売中`・空の 2 列目が strip で落ちた `704 |` を含む）。"""
    return len(_PIPE_DELIMITER_RE.findall(line)) == 1 and not _is_markdown_row(line)


# 項目と値の組の行（「所在地 | 神奈川県…」「売主 | 株式会社…」）の項目名になる物件の属性の語（照合用の正規化名）。
# 列の種類として認識する見出し語（物件ID・物件名・取引態様・販売価格 等）に加えて項目名とみなす
_METADATA_KEY_WORDS = frozenset(
    {
        "所在地", "所在", "住所", "地番", "交通", "アクセス", "沿線", "路線", "構造", "建物構造", "規模", "階数", "階建",
        "総戸数", "総区画数", "販売戸数", "販売区画数", "今回販売戸数", "売主", "事業主", "販売代理", "販売会社", "販売提携",
        "施工", "施工会社", "設計", "管理会社", "管理形態", "管理方式", "竣工", "竣工時期", "竣工予定", "完成時期", "完成予定",
        "築年月", "引渡時期", "引渡し時期", "引渡日", "引渡予定", "入居時期", "入居予定", "入居可能時期", "用途地域", "地目",
        "敷地面積", "建築面積", "建築確認番号", "確認番号", "物件種別", "種別", "間取り", "間取", "向き", "主要採光面",
        "駐車場", "駐輪場", "備考", "特記事項", "広告主", "取扱会社", "問合せ先", "問い合わせ先", "お問い合わせ", "電話番号",
        "tel", "権利形態", "土地権利", "建ぺい率", "建蔽率", "容積率", "物件概要", "エリア", "名称", "件名", "免許", "担当",
        "担当者", "作成日", "更新日",
    }
)


def _header_cell_name(text: str) -> str:
    """見出しのセルの照合用の正規化名（括弧書き・末尾の単位を除く。「専有面積(㎡)」「専有面積㎡」は「専有面積」）。"""
    return _strip_header_unit(_normalize_header(text)[0])[0]


def _nonempty_cells(cells: Sequence[str]) -> list[str]:
    return [text for text in (unicodedata.normalize("NFKC", cell or "").strip() for cell in cells) if text]


def is_key_value_row(cells: Sequence[str]) -> bool:
    """表の 1 行が項目と値の組（「物件ID | P-001」「物件名 | パークテラス中原」）か（表の列見出し行ではない）。

    空でないセルがちょうど 2 つで、1 つ目が物件の属性の項目名（物件ID・物件名・所在地・交通・取引態様・販売価格 等。住戸番号等の
    住戸の識別キー列は除く）、2 つ目が値（括弧書き・単位を除いた見出しに数字を含むか、列見出しの語（`_header_label_kind`）では
    ない）の行。「専有面積(㎡)」（NFKC で「m2」になる単位の数字）・「販売価格税込」は列見出しの語のため、「物件ID | 専有面積(㎡)」
    「物件名 | 販売価格税込」は 2 列の表の列見出し行であり項目と値の組の行ではない（列見出し行の判定 `is_table_header_row` と同じ規則）。
    Excel 原稿の表の列の投影（`xlsx_row_columns`）と原稿の表の構造化（`parse_document_tables`）で共通に使う。
    """
    texts = _nonempty_cells(cells)
    if len(texts) != 2:
        return False
    key, value = texts
    key_name = _header_cell_name(key)
    if not key_name or len(key) > 20 or any(ch.isdigit() for ch in key_name):
        return False
    kind = _classify_header(key)
    if kind == "key_unit" or (kind is None and key_name not in _METADATA_KEY_WORDS):
        return False
    return any(ch.isdigit() for ch in _header_cell_name(value)) or _header_label_kind(value) is None


# 見出し語の前後に付いた括弧なしの税区分（「販売価格税込」「税込販売価格」）。括弧書き（販売価格（税込））は _normalize_header で除く
_HEADER_TAX_AFFIX_RE = re.compile(r"^(?:税込み?|税抜き?|税別)|(?:税込み?|税抜き?|税別)$")


def _header_label_kind(text: str) -> FieldKind | None:
    """表の行のセルが列見出しの語である場合の列の種類（列見出し行・多段見出しの行の判定に共通で使う完全一致の分類）。

    括弧書き（「販売価格（税込）」「専有面積(㎡)」）・末尾の単位（「専有面積㎡」「価格万円」）・前後の税区分（「販売価格税込」）を
    除いた見出し語が列の種類の別名と完全一致するセルだけを見出しの語とする。部分一致は見ない（データ行の備考「QRコードで予約」は
    物件コードの「コード」を含むが見出しの語ではない）。
    """
    kind = _exact_header_kind(text)
    if kind is not None:
        return kind
    name = _header_cell_name(text)
    bare = _HEADER_TAX_AFFIX_RE.sub("", name)
    return _exact_header_kind(bare) if bare and bare != name else None


def is_table_header_row(cells: Sequence[str]) -> bool:
    """表の 1 行が列見出し行（「住戸番号 | 販売状況 | 備考」「物件ID | 住戸番号 | 販売価格(税込) | …」）か。

    空でないセルが 2 つ以上で項目と値の組の行ではなく、どのセルもデータ値（括弧書き・単位を除いた見出しに数字）を含まず、
    列見出しの語（`_header_label_kind`。別名との完全一致）が 2 つ以上あるか、識別キー列（住戸番号・物件ID・物件名）の列見出しの語を
    含む行。見出し語の部分一致だけの行（英字の住戸番号・備考「QRコードで予約」のデータ行）は列見出し行にしない。
    Excel 原稿の空行の後の表の区切り（`xlsx_table_break_rows`）・列の投影（`xlsx_row_columns`）と、原稿の表の構造化
    （`parse_document_tables` の新しい列見出し行での表の分割・表の続きの判定）で共通に使う唯一の列見出し行の判定。
    """
    texts = _nonempty_cells(cells)
    if len(texts) < 2 or is_key_value_row(texts):
        return False
    if any(len(text) > 40 or any(ch.isdigit() for ch in _header_cell_name(text)) for text in texts):
        return False
    kinds = [_header_label_kind(text) for text in texts]
    return sum(1 for kind in kinds if kind is not None) >= 2 or any(kind in _KEY_KINDS for kind in kinds)


def _table_header_position(rows: Sequence[Sequence[str]]) -> int | None:
    """表の行（セル文字列）のうち列見出し行の位置（タイトル行を除く最初の 2 セル以上の行）。

    その行から項目と値の組の行（物件ID | P-001・物件名 | パークテラス中原）が続き、直後に表の列見出し行がある場合は、
    項目と値の組の行を表の帰属の手掛かり（タイトル行）として列見出し行から表を始める。
    """
    first = next((pos for pos, cells in enumerate(rows) if len(_nonempty_cells(cells)) >= 2), None)
    if first is None or first > _MAX_TABLE_TITLE_ROWS:
        return None
    pos = first
    while pos < len(rows) and is_key_value_row(rows[pos]):
        pos += 1
    if first < pos < len(rows) and is_table_header_row(rows[pos]):
        return pos
    return first


def _split_at_key_value_blocks(doc_lines: list[str], rows: list[int]) -> list[list[int]]:
    """枠なしの表の連続行を、列見出し行の直前に続く項目と値の組の行の位置で分ける（空行なしで並べた複数物件の表）。

    項目と値の組の行は後ろの表の先頭（タイトル行）に含め、`_build_document_table` で表の帰属の手掛かりにする。
    """
    texts = [pipe_row_cells(doc_lines[line_idx]) for line_idx in rows]
    segments: list[list[int]] = [[]]
    pos = 0
    while pos < len(rows):
        if not is_key_value_row(texts[pos]):
            segments[-1].append(rows[pos])
            pos += 1
            continue
        end = pos
        while end < len(rows) and is_key_value_row(texts[end]):
            end += 1
        if end < len(rows) and is_table_header_row(texts[end]) and segments[-1]:
            segments.append([])
        segments[-1].extend(rows[pos:end])
        pos = end
    return [segment for segment in segments if segment]


def _split_at_new_headers(doc_lines: list[str], rows: list[int]) -> list[list[int]]:
    """枠なしの表の連続行を、データ行の後に現れる列見出し行（`住戸番号 | 備考 | 販売状況`）の位置で分ける。

    空行なしで縦に並べた列の並びが違う表と、表の間の空行を落としていた旧抽出形式の Excel 原稿の案件で、後ろの表の列見出し行を
    前の表のデータ行として読まない。列見出し行の直後の下位の列見出し（多段見出しの 2 段目）の行では分けない。列見出し行・データ行の
    区別は Excel 原稿の抽出（`xlsx_table_break_rows` / `xlsx_row_columns`）と同じ `is_table_header_row`（列見出しの語の完全一致）で
    行い、見出し語の部分一致だけの行（英字の住戸番号・備考「QRコードで予約」）はデータ行として扱う（その行だけの表の直後の新しい
    列見出し行でも分ける）。
    """
    segments: list[list[int]] = [[]]
    header_seen = data_seen = False
    for line_idx in rows:
        texts = _nonempty_cells(pipe_row_cells(doc_lines[line_idx]))
        header = is_table_header_row(texts)
        if header and data_seen:
            segments.append([])
            header_seen = data_seen = False
        if not header_seen:
            header_seen = len(texts) >= 2
        elif texts and not header and not is_key_value_row(texts):
            data_seen = True
        segments[-1].append(line_idx)
    return [segment for segment in segments if segment]


def _key_value_lines_above(doc_lines: list[str], start: int) -> list[int]:
    """表の直前（空行なし）に続く項目と値の組の行（`物件ID | P-001`・`物件名 | パークテラス中原`）。表の帰属の手掛かりにする。"""
    lines: list[int] = []
    cursor = start - 1
    while cursor >= 0 and _is_two_cell_row(doc_lines[cursor]) and is_key_value_row(pipe_row_cells(doc_lines[cursor])):
        lines.append(cursor)
        cursor -= 1
    return sorted(lines)


def _continuation_rows(doc_lines: list[str], rows: list[int], cursor: int) -> list[int]:
    """表の後ろの空行（同じシート内）の後に続く、列見出しのないデータ行（表の続き）の行番号。

    Excel 原稿の表の途中の空行（`301 | 販売中 | 角住戸` / 空行 / `704 | 販売中 |`）で表を終えず、空行の後の行も同じ列見出しで
    突合する。空行の後の行は表と同じ列数、空行なしで続く行（空の末尾セルを詰めていた旧抽出形式の `704 | 販売中`）は表の列数以下の
    2 セル以上で、列見出し行・項目と値の組の行ではなく、識別キー列（住戸番号・物件ID・物件名）のセルが英数字を含む行だけを続きとする。
    """
    texts = [pipe_row_cells(doc_lines[line_idx]) for line_idx in rows]
    header_pos = _table_header_position(texts)
    if header_pos is None:
        return []
    header = texts[header_pos]
    width = len(header)
    key_cols = [col for col, text in enumerate(header) if _classify_header(text) in _TABLE_KEY_KINDS]
    if width < 2 or not key_cols:
        return []
    found: list[int] = []
    probe = cursor
    total = len(doc_lines)
    while probe < total:
        line_idx = probe
        while line_idx < total and not doc_lines[line_idx].strip():
            line_idx += 1
        if line_idx >= total:
            break
        line = doc_lines[line_idx]
        if _DOC_TABLE_MARKER_RE.match(line) or _is_markdown_row(line) or not has_pipe_delimiter(line):
            break
        cells = pipe_row_cells(line)
        fits = len(cells) == width if line_idx > probe else 2 <= len(cells) <= width
        if not fits or is_table_header_row(cells) or is_key_value_row(cells):
            break
        if not any(col < len(cells) and _UNIT_ID_CHAR_RE.search(cells[col]) for col in key_cols):
            break
        found.append(line_idx)
        probe = line_idx + 1
    return found


def _is_two_column_header(line: str) -> bool:
    """`[表 N]` のない 2 列の表（`住戸番号 | 備考`）の列見出し行か。

    2 セルとも空でなくデータ値（括弧書き・単位を除いた見出しの数字。「専有面積(㎡)」の NFKC の「m2」は単位のため除く）を含まず、
    住戸番号等の列（住戸番号・号室・部屋番号・住戸・ルーム・unit_no 等）を含むか、2 セルとも列見出しの語（`_header_label_kind`。
    列見出し行の判定 `is_table_header_row` と同じ完全一致）の行だけを見出しとする（散文中の `|`・「物件名 | パークテラス中原」の
    ような項目と値の組の行は表にしない）。
    """
    if not _is_two_cell_row(line):
        return False
    cells = [unicodedata.normalize("NFKC", cell).strip() for cell in pipe_row_cells(line)]
    if not all(cells) or any(any(ch.isdigit() for ch in _header_cell_name(cell)) or len(cell) > 30 for cell in cells):
        return False
    kinds = [_header_label_kind(cell) for cell in cells]
    return "key_unit" in kinds or all(kind is not None for kind in kinds)


def _two_column_table_rows(doc_lines: list[str], start: int) -> list[int]:
    """2 列の表の列見出し行（`start`）と、続く 2 セルのデータ行（1 行以上なければ空リスト）。

    1 列目が列見出しと別の種類の見出し語（「販売価格 | 7,880万円」のような項目と値の組）の行と、データ行の後の新しい 2 列の表の
    列見出し行（空行なしで縦に並べた `住戸番号 | 販売状況`）で表は終わる。
    """
    key_kind = _classify_header(pipe_row_cells(doc_lines[start])[0])
    rows = [start]
    cursor = start + 1
    while cursor < len(doc_lines) and _is_two_cell_row(doc_lines[cursor]):
        if _classify_header(pipe_row_cells(doc_lines[cursor])[0]) not in (None, key_kind):
            break
        if len(rows) >= 2 and _is_two_column_header(doc_lines[cursor]):
            break
        rows.append(cursor)
        cursor += 1
    return rows if len(rows) >= 2 else []


def _is_subheader_row(texts: list[str]) -> bool:
    """列見出し行の直後の行が下位の列見出し（多段見出しの 2 段目: 販売価格・販売状況 等）か。

    データ値（括弧書き・単位を除いた見出しの金額・面積・物件ID・住戸番号 等の数字。「専有面積(㎡)」の NFKC の「m2」は単位の
    ため除く）を含まず、列見出しの語（`_header_label_kind`。列見出し行の判定と同じ完全一致）が 2 つ以上ある行だけを見出しと
    みなす（「66.0㎡」「7,880万円」「704」等の数字・「販売中」「売主」・備考「QRコードで予約」等のデータ行は見出しにならない）。
    """
    cells = [unicodedata.normalize("NFKC", text).strip() for text in texts]
    if any(any(ch.isdigit() for ch in _header_cell_name(cell)) for cell in cells):
        return False
    return sum(1 for cell in cells if cell and _header_label_kind(cell) is not None) >= 2


def _merged_header_cells(
    doc_lines: list[str], header_rows: list[tuple[int, list[tuple[int, int]]]]
) -> tuple[DocumentTableCell, ...]:
    """多段の列見出し（結合した親見出し + 末端の見出し）を列ごとに 1 つへ統合する（末端の具体的な見出しを優先）。

    「販売条件」の下に「販売価格」「販売状況」が並ぶ見出しは「販売価格」「販売状況」、縦に結合した「物件ID」は「物件ID」とする。
    """
    width = max(len(spans) for _line_idx, spans in header_rows)
    cells: list[DocumentTableCell] = []
    for col in range(width):
        chosen: tuple[int, int, int] | None = None
        for line_idx, spans in reversed(header_rows):
            if col < len(spans) and spans[col][1] > spans[col][0]:
                chosen = (line_idx, *spans[col])
                break
        if chosen is None:
            line_idx, spans = header_rows[0]
            start, end = spans[col] if col < len(spans) else (len(doc_lines[line_idx]), len(doc_lines[line_idx]))
            chosen = (line_idx, start, end)
        line_idx, start, end = chosen
        text = doc_lines[line_idx][start:end]
        cells.append(DocumentTableCell(line_idx, start, end, col, text, text))
    return tuple(cells)


def _build_document_table(
    doc_lines: list[str],
    row_line_idxs: list[int],
    *,
    markdown: bool,
    table_index: int,
    label: str,
    marker_line_idx: int | None,
    extra_lines: list[int] | None = None,
) -> DocumentTable | None:
    parsed: list[tuple[int, list[tuple[int, int]]]] = []
    for line_idx in row_line_idxs:
        line = doc_lines[line_idx]
        if markdown and _is_markdown_rule(line):
            continue
        parsed.append((line_idx, _pipe_cell_spans(line, markdown=markdown)))
    header_pos = _table_header_position([[doc_lines[line_idx][start:end] for start, end in spans] for line_idx, spans in parsed])
    if header_pos is None:
        return None
    header_idx, header_spans = parsed[header_pos]
    header_rows = [(header_idx, header_spans)]
    while header_pos + len(header_rows) < len(parsed) and len(header_rows) < _MAX_TABLE_HEADER_LEVELS:
        line_idx, spans = parsed[header_pos + len(header_rows)]
        if not _is_subheader_row([doc_lines[line_idx][start:end] for start, end in spans]):
            break
        header_rows.append((line_idx, spans))
    header_cells = _merged_header_cells(doc_lines, header_rows)
    headers = tuple(cell.text for cell in header_cells)
    rows: list[DocumentTableRow] = []
    for line_idx, spans in parsed[header_pos + len(header_rows) :]:
        if not any(end > start for start, end in spans):
            continue
        line = doc_lines[line_idx]
        cells = tuple(
            DocumentTableCell(line_idx, start, end, col, headers[col] if col < len(headers) else "", line[start:end])
            for col, (start, end) in enumerate(spans)
        )
        rows.append(DocumentTableRow(line_idx, cells, aligned=len(spans) == len(headers)))
    if not rows:
        return None
    # 列見出し行より前の行（` | ` を含む結合タイトル行・Markdown のタイトル行・項目と値の組の行）は散文として表の帰属の手掛かりにする
    caption_lines = {line_idx for line_idx, _spans in parsed[:header_pos]}
    lines = set(row_line_idxs) - caption_lines
    if marker_line_idx is not None:
        lines.add(marker_line_idx)
    return DocumentTable(
        table_index=table_index,
        label=label,
        marker_line_idx=marker_line_idx,
        header_line_idx=header_idx,
        headers=headers,
        header_cells=header_cells,
        rows=tuple(rows),
        columns=_classify_headers(headers),
        line_indexes=frozenset(lines),
        title_line_indexes=frozenset(set(extra_lines or ()) | caption_lines),
    )


def _parse_document_tables(doc_lines: list[str]) -> list[DocumentTable]:
    """原稿テキストの表を構造化する（`_extract_docx_text` の出力形式を変えず、セルの原文オフセットを厳密に保持する）。

    - `[表 N]` の直後に続く ` | ` 区切りの行（Word の結合タイトル行など ` | ` のない先頭行は 2 行まで許容）
    - マーカーのない ` | ` を 2 個以上含む連続行（2 行以上）と、Markdown の表（`| a | b |`。区切り行 `|---|` は除く）
    - マーカーのない 2 列の表（`|` が 1 個の行。Excel 原稿の `住戸番号 | 備考`）は、列見出し行が住戸番号等の列か 2 つの認識できる
      見出し語で、続く行も 2 セルに分かれる場合だけ（`_is_two_column_header`。散文中の `|` は表にしない）
    タイトル行を除く最初の 2 セル以上の行を列見出し行とし（直後の行がデータ値を含まない見出し語の行なら多段見出しとして列ごとに
    末端の見出しへ統合する）、後続のデータ行の各セルを (行, 開始, 終了, 列見出し, 文字列) で返す。
    項目と値の組の行（`物件ID | P-001`・`物件名 | パークテラス中原`）は列見出し行にせず、直後（空行なし）の列見出し行から表を
    始めて、項目と値の組の行を表の帰属の手掛かり（タイトル行）にする。表の後ろの空行の後に続く列見出しのないデータ行（Excel 原稿の
    表の途中の空行の後の `704 | 販売中 |`）は表の続きとして同じ列見出しで読む（`_continuation_rows`）。マーカーのない表の
    データ行の後に空行なしで列見出し行（空行なしで縦に並べた別の表・表の間の空行を落としていた旧抽出形式の Excel 原稿の
    `住戸番号 | 備考 | 販売状況`）が続く場合は、その行から新しい表として読む（`_split_at_new_headers`）。
    セルのオフセットは原文の行に対する位置のため、Word 原本への変更履歴（w:del / w:ins）をセル単位で書き戻せる。
    """
    tables: list[DocumentTable] = []
    total = len(doc_lines)
    idx = 0
    while idx < total:
        line = doc_lines[idx]
        marker = _DOC_TABLE_MARKER_RE.match(line)
        if marker:
            cursor = idx + 1
            title_rows: list[int] = []
            while (
                cursor < total
                and len(title_rows) < _MAX_TABLE_TITLE_ROWS
                and doc_lines[cursor].strip()
                and not has_pipe_delimiter(doc_lines[cursor])
                and not _is_markdown_row(doc_lines[cursor])
                and not _DOC_TABLE_MARKER_RE.match(doc_lines[cursor])
            ):
                title_rows.append(cursor)
                cursor += 1
            rows: list[int] = []
            while (
                cursor < total
                and (has_pipe_delimiter(doc_lines[cursor]) or _is_markdown_row(doc_lines[cursor]))
                and not _DOC_TABLE_MARKER_RE.match(doc_lines[cursor])
            ):
                rows.append(cursor)
                cursor += 1
            if rows:
                # Word 等の抽出は枠なし（行頭・行末の `|` は空セルの区切り）。区切り行（|---|）のある Markdown の表だけ枠ありで読む
                framed = all(_is_markdown_row(doc_lines[row]) for row in rows) and any(
                    _is_markdown_rule(doc_lines[row]) for row in rows
                )
                table = _build_document_table(
                    doc_lines, rows, markdown=framed, table_index=len(tables) + 1, label=f"表 {marker.group('num')}",
                    marker_line_idx=idx, extra_lines=title_rows,
                )
                if table is not None:
                    tables.append(table)
                idx = cursor
            else:
                idx += 1
            continue
        markdown = _is_markdown_row(line)
        if markdown or _is_plain_pipe_row(line):
            cursor = idx
            rows = []
            while cursor < total and (
                _is_markdown_row(doc_lines[cursor]) if markdown else _is_plain_pipe_row(doc_lines[cursor])
            ):
                rows.append(cursor)
                cursor += 1
            if markdown:
                segments = [rows]
            else:
                segments = [
                    part
                    for segment in _split_at_key_value_blocks(doc_lines, rows)
                    for part in _split_at_new_headers(doc_lines, segment)
                ]
            if not markdown:
                continuation = _continuation_rows(doc_lines, segments[-1], cursor)
                segments[-1] = segments[-1] + continuation
                cursor = max(cursor, continuation[-1] + 1) if continuation else cursor
            for segment in segments:
                if len(segment) < 2:
                    continue
                table = _build_document_table(
                    doc_lines, segment, markdown=markdown, table_index=len(tables) + 1, label=f"表{len(tables) + 1}",
                    marker_line_idx=None, extra_lines=None if markdown else _key_value_lines_above(doc_lines, segment[0]),
                )
                if table is not None:
                    tables.append(table)
            idx = cursor
            continue
        two_column_rows = _two_column_table_rows(doc_lines, idx) if _is_two_column_header(line) else []
        if two_column_rows:
            table = _build_document_table(
                doc_lines, two_column_rows, markdown=False, table_index=len(tables) + 1, label=f"表{len(tables) + 1}",
                marker_line_idx=None, extra_lines=_key_value_lines_above(doc_lines, idx),
            )
            if table is not None:
                tables.append(table)
            idx = two_column_rows[-1] + 1
            continue
        idx += 1
    return tables


def _norm_table_key(kind: str, value: str) -> str:
    """表のキー値の照合用正規化（NFKC・空白除去・小文字化。住戸番号は「住戸」「号室」等の前後の語を除く）。"""
    norm = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).casefold()
    if kind == "key_unit":
        norm = re.sub(r"^(?:住戸|部屋|room|unit|no\.?|#)[:：#.]?", "", norm)
        norm = re.sub(r"(?:号室|号|室)$", "", norm)
    elif kind == "key_id":
        norm = norm.rstrip("._-")
    return norm


class _MasterKeyIndex:
    """正本の表 1 つの識別キー（種類 → 正規化値 → 行）の索引（2,000 行 × 表の行数の総当たりを避ける）。"""

    __slots__ = ("_index", "order", "table")

    def __init__(self, table: ParsedMasterTable, order: int) -> None:
        self.table = table
        self.order = order
        self._index: dict[str, dict[str, list[MasterRow]]] = {}

    def rows_for(self, kind: str, value: str) -> list[MasterRow]:
        index = self._index.get(kind)
        if index is None:
            index = {}
            for row in self.table.rows:
                for col in self.table.column_indexes(kind):  # type: ignore[arg-type]
                    key = _norm_table_key(kind, row.values[col])
                    if not key:
                        continue
                    bucket = index.setdefault(key, [])
                    if not bucket or bucket[-1] is not row:
                        bucket.append(row)
            self._index[kind] = index
        return index.get(value, [])


@dataclass(frozen=True, slots=True)
class _ParentKeys:
    """住戸の親（物件）の識別キー値（正規化済みの物件ID・物件名）。"""

    ids: frozenset[str]
    names: frozenset[str]


def _parent_keys(table: ParsedMasterTable, rows: list[MasterRow]) -> _ParentKeys | None:
    ids = {_norm_table_key("key_id", row.values[col]) for row in rows for col in table.column_indexes("key_id")} - {""}
    names = {_norm_table_key("key_name", row.values[col]) for row in rows for col in table.column_indexes("key_name")} - {""}
    return _ParentKeys(frozenset(ids), frozenset(names)) if ids or names else None


def _single_parent(table: ParsedMasterTable, rows: list[MasterRow]) -> _ParentKeys | None:
    """行がすべて同じ物件（物件ID が 1 種類、ID 列がなければ物件名が 1 種類）に属する場合だけ、その親を返す。"""
    ids = {_norm_table_key("key_id", row.values[col]) for row in rows for col in table.column_indexes("key_id")} - {""}
    if len(ids) > 1:
        return None
    names = {_norm_table_key("key_name", row.values[col]) for row in rows for col in table.column_indexes("key_name")} - {""}
    if ids:
        return _ParentKeys(frozenset(ids), frozenset(names) if len(names) == 1 else frozenset())
    return _ParentKeys(frozenset(), frozenset(names)) if len(names) == 1 else None


def _shared_parent_keys(table: ParsedMasterTable, rows: list[MasterRow]) -> _ParentKeys | None:
    """散文の識別キーが一致した複数行が、すべて同じ物件（親）の住戸明細行か（住戸列があり、物件ID または物件名が 1 種類）。"""
    if len(rows) < 2 or not table.column_indexes("key_unit"):
        return None
    for kind in _PARENT_KEY_KINDS:
        cols = table.column_indexes(kind)
        values = {_norm_table_key(kind, row.values[col]) for row in rows for col in cols} - {""}
        if len(values) == 1:
            return _ParentKeys(frozenset(values), frozenset()) if kind == "key_id" else _ParentKeys(frozenset(), frozenset(values))
    return None


def _parent_filter(table: ParsedMasterTable, parent: _ParentKeys | None) -> Callable[[MasterRow], bool] | None:
    """明細行が親（物件）に属するかの判定関数（比較できる親キー列が正本にない場合は None）。"""
    if parent is None:
        return None
    for kind, values in (("key_id", parent.ids), ("key_name", parent.names)):
        cols = table.column_indexes(kind)  # type: ignore[arg-type]
        if values and cols:
            return lambda row, cols=cols, values=values, kind=kind: any(
                _norm_table_key(kind, row.values[col]) in values for col in cols
            )
    return None


@dataclass(frozen=True, slots=True)
class _DocRowMatch:
    """原稿の表の 1 行と正本の行の対応付け（`candidates` が 1 件なら一意に対応）。

    `self_identified` は行自身の物件名・物件ID のセルから親（物件）を特定して絞り込んだか（表の帰属に依存しない）。
    """

    row: DocumentTableRow
    key_cell: DocumentTableCell
    key_kind: str
    candidates: tuple[MasterRow, ...]
    parent_needed: bool
    parent_applied: bool
    self_identified: bool = False


def _row_own_parent(
    doc_table: DocumentTable, row: DocumentTableRow, kinds: list[FieldKind], primary_index: _MasterKeyIndex | None
) -> tuple[_ParentKeys | None, bool]:
    """行自身の物件名・物件ID のセル（正本の明細シートにない列）を主テーブルで引き、親（物件）を返す。

    戻り値は (親, 値はあるが主テーブルにない)。主テーブルで 1 物件に決まらない場合は親を返さない。
    """
    if primary_index is None:
        return None, False
    for kind in kinds:
        if not primary_index.table.column_indexes(kind):
            continue
        for col in doc_table.column_indexes(kind):
            cell = row.cell(col)
            value = _norm_table_key(kind, cell.text) if cell is not None else ""
            if not value:
                continue
            rows = primary_index.rows_for(kind, value)
            if not rows:
                return None, True
            return _single_parent(primary_index.table, list(rows)), False
    return None, False


def _match_document_table(
    doc_table: DocumentTable,
    index: _MasterKeyIndex,
    parent: _ParentKeys | None,
    primary_index: _MasterKeyIndex | None = None,
) -> list[_DocRowMatch] | None:
    """原稿の表の各行を正本の表 1 つの行へ識別キーで対応付ける（共通のキー列がなければ None）。

    住戸番号だけで対応付ける行（原稿の行に正本の明細シートと共通の物件ID・物件名がなく、明細シートに親キー列がある）は、
    行自身の物件名・物件ID を主テーブルで引いた物件、なければ表・散文で特定した物件（`parent`）の明細行だけに絞り込む。
    どちらも特定できない場合は帰属未確認として扱う。
    """
    master = index.table
    shared = [kind for kind in _TABLE_KEY_KINDS if doc_table.column_indexes(kind) and master.column_indexes(kind)]
    if not shared:
        return None
    master_parent_kinds = [kind for kind in _PARENT_KEY_KINDS if master.column_indexes(kind)]
    own_parent_kinds = [kind for kind in _PARENT_KEY_KINDS if doc_table.column_indexes(kind) and kind not in shared]
    belongs = _parent_filter(master, parent)
    matches: list[_DocRowMatch] = []
    for row in doc_table.rows:
        keys: dict[str, tuple[str, DocumentTableCell]] = {}
        for kind in shared:
            for col in doc_table.column_indexes(kind):
                cell = row.cell(col)
                value = _norm_table_key(kind, cell.text) if cell is not None else ""
                if cell is not None and value:
                    keys[kind] = (value, cell)
                    break
        if not keys:
            continue
        found: dict[int, MasterRow] | None = None
        for kind, (value, _cell) in keys.items():
            rows = {row_.row_index: row_ for row_ in index.rows_for(kind, value)}
            found = rows if found is None else {key: item for key, item in found.items() if key in rows}
        candidates = tuple(sorted((found or {}).values(), key=lambda item: item.row_index))
        parent_needed = (
            "key_unit" in keys and bool(master_parent_kinds) and not any(kind in keys for kind in _PARENT_KEY_KINDS)
        )
        parent_applied = self_identified = False
        if parent_needed:
            own_parent, own_unknown = _row_own_parent(doc_table, row, own_parent_kinds, primary_index)
            own_filter = _parent_filter(master, own_parent)
            if own_unknown:
                candidates, parent_applied, self_identified = (), True, True
            elif own_filter is not None:
                candidates = tuple(item for item in candidates if own_filter(item))
                parent_applied = self_identified = True
            elif belongs is not None:
                candidates = tuple(item for item in candidates if belongs(item))
                parent_applied = True
        key_kind = next(kind for kind in _TABLE_KEY_KINDS if kind in keys)
        matches.append(
            _DocRowMatch(row, keys[key_kind][1], key_kind, candidates, parent_needed, parent_applied, self_identified)
        )
    return matches


def _mapped_table_column_count(doc_table: DocumentTable, master: ParsedMasterTable) -> int:
    return sum(
        len(cols)
        for kind, cols in doc_table.columns.items()
        if kind in _TABLE_COMPARABLE_KINDS and master.column_indexes(kind)  # type: ignore[arg-type]
    )


def _is_unit_table(doc_table: DocumentTable) -> bool:
    """住戸番号等の列（住戸番号・号室・部屋番号・住戸 等）を持ち、住戸の値がある行が 1 行以上ある原稿の表（住戸の表）か。

    住戸の値の書式（数字の有無。「A」「Aタイプ」も住戸）と、正本の行と一致するかには依存しない（住戸の表は常に表として扱い、
    表の全行（備考セルの散文を含む）を散文の突合から除く）。
    """
    unit_cols = doc_table.column_indexes("key_unit")
    return any(
        (cell := row.cell(col)) is not None and cell.text.strip() for row in doc_table.rows for col in unit_cols
    )


def _table_has_candidates(doc_table: DocumentTable, indexes: list[_MasterKeyIndex]) -> bool:
    """原稿の表を表として突合する対象か（住戸の表、またはいずれかの行が正本のいずれかの表の行と識別キーで対応する表）。

    住戸の表（`_is_unit_table`）は正本の行と 1 行も一致しなくても対象にする（正本に住戸明細がなければ明細不足の要確認、
    明細にない住戸は行ごとに正本にない行の要確認を出し、親の代表価格へは決してフォールバックしない）。
    """
    if _is_unit_table(doc_table):
        return True
    primary = indexes[0] if indexes else None
    return any(
        any(match.candidates for match in (_match_document_table(doc_table, index, None, primary) or ()))
        for index in indexes
    )


def _unit_detail_missing(doc_table: DocumentTable, indexes: list[_MasterKeyIndex]) -> bool:
    """住戸の表（`_is_unit_table`）に対し、正本に住戸明細（住戸番号の列を持つ表）がないか。

    この場合は親の表（物件マスタ・物件単位の CSV）の代表価格等を各住戸へ当てはめず、自動置換を一切出さない。
    表の列が正本の親の表と突合できる列（価格・面積・販売状況）を共有しているか・住戸の値が数字かには依存しない
    （「住戸番号 | 販売状況 | 備考」の表の備考セルの「販売価格: 7,880万円」を、表ごと散文の突合から除いて親の代表価格へ
    置換させないため）。
    """
    if not indexes or not _is_unit_table(doc_table):
        return False
    return not any(index.table.column_indexes("key_unit") for index in indexes)


def _select_master_for_table(
    doc_table: DocumentTable, indexes: list[_MasterKeyIndex], parent: _ParentKeys | None
) -> tuple[_MasterKeyIndex, list[_DocRowMatch]] | None:
    """原稿の表と最も多くの行が一意に対応する正本の表（主テーブル・明細シート）を選ぶ。

    住戸番号等の列（key_unit）を持つ原稿の表は、住戸番号の列を持つ正本の表（住戸価格 等の明細シート）だけから選ぶ。
    正本にない住戸（999 号室 等）が混在して明細シートで一意に対応する行が減っても、物件ID・物件名だけで全行が一致する
    親の表（物件マスタ）へは決して切り替えない（住戸の価格を物件の代表価格と突合する誤置換・成約済住戸の見逃しを防ぐ）。
    明細シートに一致しない行は呼び出し側が行ごとに `MASTER-ROW-NOT-FOUND`（置換案なし）として報告する。正本に住戸明細が
    1 つもない場合は None を返し、呼び出し側が `MASTER-UNIT-DETAIL-MISSING`（要確認・置換案なし）を表ごとに 1 件出す。
    """
    primary = indexes[0] if indexes else None
    unit_indexes = (
        [index for index in indexes if index.table.column_indexes("key_unit")] if doc_table.column_indexes("key_unit") else []
    )
    if doc_table.column_indexes("key_unit") and not unit_indexes:
        # 住戸明細のない正本: 親の表（物件の代表価格等）へフォールバックしない（呼び出し側が明細不足の要確認を出す）
        return None
    best: tuple[tuple[int, int, int, int, int], _MasterKeyIndex, list[_DocRowMatch]] | None = None
    for index in unit_indexes or indexes:
        matches = _match_document_table(doc_table, index, parent, primary)
        if not matches:
            continue
        unique = sum(1 for match in matches if len(match.candidates) == 1)
        found = sum(1 for match in matches if match.candidates)
        if not found and not unit_indexes:
            continue
        unit_keyed = 1 if doc_table.column_indexes("key_unit") and index.table.column_indexes("key_unit") else 0
        score = (unique, found, unit_keyed, _mapped_table_column_count(doc_table, index.table), -index.order)
        if best is None or score > best[0]:
            best = (score, index, matches)
    return (best[1], best[2]) if best is not None else None


@dataclass(slots=True)
class _TableOutcome:
    """原稿の表の突合結果（指摘・表ごとの結果・正本で突合した価格・面積の記載範囲）。"""

    findings: list[ReviewFinding] = field(default_factory=list)
    matches: list[DocumentTableMatch] = field(default_factory=list)
    price_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    area_spans: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    area_lines: set[int] = field(default_factory=set)
    price_evaluated: bool = False

    @property
    def matched_row_count(self) -> int:
        return sum(match.matched_row_count for match in self.matches)

    def record_span(self, spans: dict[int, list[tuple[int, int]]], candidate: _Candidate) -> None:
        bucket = spans.setdefault(candidate.line_idx + 1, [])
        if (candidate.start, candidate.end) not in bucket:
            bucket.append((candidate.start, candidate.end))


@dataclass(slots=True)
class _RowCheck:
    """原稿の表の 1 行と、一意に対応した正本の行のセル単位突合の文脈。"""

    doc_table: DocumentTable
    master: ParsedMasterTable
    mrow: MasterRow
    line: _MatchLine
    builder: _FindingBuilder
    row_label: str
    outcome: _TableOutcome


def _cell_hits(line: _MatchLine, cell: DocumentTableCell, pattern: re.Pattern[str]) -> list[tuple[re.Match[str], int, int]]:
    """セルの範囲内の一致を (一致, 原文開始, 原文終了) で返す（正規化で展開された文字の途中で切る一致は除く）。"""
    norm_start = bisect.bisect_left(line.starts, cell.start_char)
    norm_end = bisect.bisect_left(line.starts, cell.end_char)
    hits: list[tuple[re.Match[str], int, int]] = []
    for found in pattern.finditer(line.norm, norm_start, norm_end):
        start, end = found.span()
        if start >= end or _splits_normalized_expansion(line.starts, line.ends, start, end):
            continue
        orig_start, orig_end = line.span(start, end)
        hits.append((found, orig_start, orig_end))
    return hits


def _cell_norm_text(line: _MatchLine, cell: DocumentTableCell) -> str:
    return line.norm[bisect.bisect_left(line.starts, cell.start_char) : bisect.bisect_left(line.starts, cell.end_char)]


def _header_qualifier_remainder(header: str, allowed: re.Pattern[str]) -> str:
    """列見出しの括弧書き（「価格（改定前）」の「改定前」）から許容する補足（単位・税区分等）を除いた残りを返す。"""
    _name, qualifiers = _normalize_header(header)
    return allowed.sub("", qualifiers)


def _yen_difference_text(observed: int, expected: int) -> str:
    diff = observed - expected
    if diff == 0:
        return ""
    magnitude = abs(diff)
    amount = f"{magnitude // 10_000:,}万円" if magnitude % 10_000 == 0 else f"{magnitude:,}円"
    return f"マスターより {amount} {'安く' if diff < 0 else '高く'}表示"


def _table_price_cell(check: _RowCheck, cell: DocumentTableCell, header: str) -> None:
    """価格系の列（販売価格・管理費・修繕積立金 等）のセルの金額を、種類・税区分が両立する正本の価格列と突合する。

    セル内のラベルのない金額（`8,780万円`）を読み、列見出しに単位がある場合（`販売価格(万円)`）は数値だけのセルも読む。
    金額が 2 つ以上あるセル（価格帯）と、価格帯・参考価格・改定前価格等の列は突合しない。
    """
    doc_label = _header_label(header)
    full_header = unicodedata.normalize("NFKC", header or "")
    if _NON_COMPARABLE_PRICE_HEADER_RE.search(full_header) or _header_qualifier_remainder(header, _ALLOWED_PRICE_QUALIFIER_RE):
        return
    columns = _price_columns(check.master, check.mrow)
    families = _label_price_families(doc_label)
    family_cols = [column for column in columns if column.family in families or column.label == doc_label]
    if not family_cols:
        return
    hits = _cell_hits(check.line, cell, _AMOUNT_RE)
    multiplier = 1
    if len(hits) == 1:
        found, start, end = hits[0]
        parsed = _amount_from_match(found)
        if parsed is None:
            return
        amount, style = parsed
    elif not hits:
        if "円" not in _header_units(header):
            return
        numbers = _cell_hits(check.line, cell, _TABLE_NUMBER_RE)
        if len(numbers) != 1:
            return
        found, start, end = numbers[0]
        value = _to_decimal(found.group(0))
        if value is None:
            return
        multiplier = _header_multiplier(header)
        amount, style = int(value * multiplier), "bare"
    else:
        return
    tax = _tax_kind(_cell_norm_text(check.line, cell)) or _tax_kind(unicodedata.normalize("NFKC", header or ""))
    tax_ambiguous = (
        tax == "" and any(column.tax == "incl" for column in family_cols) and any(column.tax == "excl" for column in family_cols)
    )
    targets: list[_PriceColumn] = []
    if not tax_ambiguous:
        exact = [column for column in family_cols if column.label == doc_label]
        targets = _pick_tax_columns(exact, tax) or _pick_tax_columns(family_cols, tax)
    candidate = _Candidate(cell.line_idx, start, end, check.line.text[start:end], amount, style)
    if len(targets) == 1:
        target = targets[0]
        check.outcome.record_span(check.outcome.price_spans, candidate)
        check.outcome.price_evaluated = True
        if amount == target.expected:
            return
        replacement = (
            _format_number_like(Decimal(target.expected) / multiplier, candidate.observed)
            if style == "bare"
            else _format_yen(target.expected, style)
        )
        expected_display = _format_yen(target.expected, "man")
        spec = _field_spec(
            check.master, check.mrow, target.col, rule_id="MASTER-PRICE-MISMATCH", category="マスター照合（価格）",
            label=_price_column_label(target), severity="high", expected_display=expected_display,
        )
        difference = _yen_difference_text(amount, target.expected)
        check.builder.add(
            rule_id="MASTER-PRICE-MISMATCH",
            category="マスター照合（価格）",
            severity="high",
            title=f"{check.row_label} の{spec.field_label}がマスターと不一致（原稿「{candidate.observed}」→ マスター「{expected_display}」）",
            issue=(
                f"原稿の{check.row_label}の「{header}」欄「{candidate.observed}」が、マスター（{check.master.filename} / "
                f"{check.master.citation_ref(spec.cell_ref)}）の「{expected_display}」と一致しません（{difference}）。"
                "価格の誤表示は不当表示（おとり広告・二重価格表示）のおそれがあります。"
            ),
            guidance=f"マスターの値に合わせて「{replacement}」へ修正してください（マスターが最新であることを確認のうえ採用）。",
            spec=spec,
            candidate=candidate,
            replacement=replacement,
            requires_evidence=False,
        )
        return
    if tax_ambiguous and any(column.tax == "incl" and column.expected == amount for column in family_cols):
        return
    if not targets and tax == "excl":
        return
    pool = targets or family_cols
    if any(column.expected == amount for column in pool):
        return
    listing = " / ".join(f"{_price_column_label(column)}: {_format_yen(column.expected, 'man')}" for column in pool)[:160]
    check.builder.add(
        rule_id="MASTER-PRICE-MISMATCH",
        category="マスター照合（価格・税区分）" if tax_ambiguous else "マスター照合（価格）",
        severity="medium",
        title=f"{check.row_label} の「{header}」欄「{candidate.observed}」と照合するマスターの価格項目を特定できません（マスター: {listing[:60]}）",
        issue=(
            f"原稿の{check.row_label}の「{header}」欄「{candidate.observed}」が、マスターの価格項目（{listing}）のどの項目・税区分の値か"
            "特定できません。誤置換を防ぐため自動置換案は提示しません。"
        ),
        guidance="列見出しに価格の種類・税区分（税込/税抜）を明記したうえでマスターの値と照合してください。",
        candidate=candidate,
        replacement=None,
    )


def _table_area_cell(check: _RowCheck, cell: DocumentTableCell, header: str) -> None:
    """面積の列のセル（`70.12㎡` / 列見出しに単位がある数値 / 坪表記）を正本の面積列と突合する。"""
    master, mrow = check.master, check.mrow
    area_cols = master.column_indexes("area")
    if not area_cols:
        return
    doc_label = _header_label(header)

    def _sqm_first(cols: list[int] | tuple[int, ...]) -> list[int]:
        return sorted(cols, key=lambda col: _master_area_tsubo(mrow.values[col], master.headers[col]) is not None)

    exact = [col for col in area_cols if _header_label(master.headers[col]) == doc_label]
    master_generic = all(_header_label(master.headers[c]) in _GENERIC_AREA_LABELS for c in area_cols)
    principal = [c for c in area_cols if _header_label(master.headers[c]) in {"専有面積", *_GENERIC_AREA_LABELS}]
    if _header_qualifier_remainder(header, _ALLOWED_AREA_QUALIFIER_RE):
        # 「面積（バルコニー）」のような補足付きの列は、正本に括弧書きまで同じ列見出しがある場合だけ突合する
        same = [col for col in area_cols if _normalize_header(master.headers[col]) == _normalize_header(header)]
        if not same:
            return
        col = same[0]
    elif exact:
        col = _sqm_first(exact)[0]
    elif doc_label in _GENERIC_AREA_LABELS and (principal or len(area_cols) == 1):
        col = _sqm_first(principal or area_cols)[0]
    elif doc_label == "専有面積" and master_generic:
        # バルコニー面積・土地面積 等の限定された面積の列は、正本に同じ名前の列がない限り突合しない
        col = _sqm_first(area_cols)[0]
    else:
        return
    expected_sqm = _master_number(mrow.values[col], master.headers[col], kind="area")
    if expected_sqm is None or expected_sqm <= 0:
        return
    master_tsubo = _master_area_tsubo(mrow.values[col], master.headers[col])
    header_tsubo = "坪" in _header_units(header)
    hits = _cell_hits(check.line, cell, _TABLE_AREA_RE)

    def _is_tsubo(found: re.Match[str]) -> bool:
        unit = found.group("unit")
        return unit == "坪" if unit else header_tsubo

    sqm_hits = [hit for hit in hits if not _is_tsubo(hit[0])]
    tsubo_hits = [hit for hit in hits if _is_tsubo(hit[0])]
    if len(sqm_hits) == 1:
        hit, in_tsubo = sqm_hits[0], False
    elif not sqm_hits and len(tsubo_hits) == 1:
        hit, in_tsubo = tsubo_hits[0], True
    else:
        return
    found, start, end = hit
    value = _to_decimal(found.group("num"))
    if value is None:
        return
    _num_start, num_end = check.line.span(*found.span("num"))
    unit_text = check.line.text[num_end:end]
    sqm_per_tsubo = Decimal(str(_SQM_PER_TSUBO))
    if in_tsubo:
        expected_tsubo = master_tsubo if master_tsubo is not None else expected_sqm / sqm_per_tsubo
        decimals = len(found.group("num").partition(".")[2])
        unit_step = Decimal(1).scaleb(-decimals)
        is_match = abs(value - expected_tsubo) <= unit_step / 2 + Decimal("0.000001")
        replacement = f"{expected_tsubo.quantize(unit_step, rounding=ROUND_HALF_UP):f}{unit_text}"
        expected_display = f"{_format_number(expected_sqm)}㎡（≒ {expected_tsubo.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}坪）"
    elif master_tsubo is not None:
        exponent = master_tsubo.as_tuple().exponent
        half_unit = Decimal(1).scaleb(exponent if isinstance(exponent, int) and exponent < 0 else 0) / 2
        is_match = abs(value / sqm_per_tsubo - master_tsubo) <= half_unit + Decimal("0.000001")
        replacement = f"{_format_number(expected_sqm)}{unit_text}"
        expected_display = f"{_format_number(expected_sqm)}㎡（マスター {_format_number(master_tsubo)}坪）"
    else:
        is_match = abs(value - expected_sqm) <= Decimal("0.005")
        replacement = f"{_format_number(expected_sqm)}{unit_text}"
        expected_display = f"{_format_number(expected_sqm)}㎡"
    candidate = _Candidate(cell.line_idx, start, end, check.line.text[start:end], value)
    check.outcome.area_lines.add(cell.line_idx + 1)
    if is_match:
        check.outcome.record_span(check.outcome.area_spans, candidate)
        return
    label = _header_label(master.headers[col]) or "面積"
    spec = _field_spec(
        master, mrow, col, rule_id="MASTER-AREA-MISMATCH", category="マスター照合（面積）", label=label, severity="high",
        expected_display=expected_display,
    )
    check.builder.add(
        rule_id="MASTER-AREA-MISMATCH",
        category="マスター照合（面積）",
        severity="high",
        title=f"{check.row_label} の{label}がマスターと不一致（原稿「{candidate.observed}」→ マスター「{expected_display}」）",
        issue=(
            f"原稿の{check.row_label}の「{header}」欄「{candidate.observed}」が、マスター（{master.filename} / "
            f"{master.citation_ref(spec.cell_ref)}）の「{expected_display}」と一致しません。"
            "面積の誤表示は物件の内容について誤認させる不当表示のおそれがあります。"
        ),
        guidance=f"マスターの値に合わせて「{replacement}」へ修正してください（マスターが最新であることを確認のうえ採用）。",
        spec=spec,
        candidate=candidate,
        replacement=replacement,
        requires_evidence=False,
    )


def _pick_master_column(master: ParsedMasterTable, kind: FieldKind, header: str) -> int | None:
    cols = master.column_indexes(kind)
    if not cols:
        return None
    label = _header_label(header)
    return next((col for col in cols if _header_label(master.headers[col]) == label), cols[0])


def _table_availability_cell(check: _RowCheck, cell: DocumentTableCell, header: str) -> None:
    """販売状況の列のセルを正本の販売状況と突合する（正本が成約・終了系で原稿が販売中系ならおとり広告）。"""
    col = _pick_master_column(check.master, "availability", header)
    if col is None:
        return
    expected = check.mrow.values[col].strip()
    master_category = _status_category(expected)
    observed_category = _status_category(cell.text)
    if not master_category or not observed_category:
        return
    candidate = _Candidate(cell.line_idx, cell.start_char, cell.end_char, cell.text, cell.text)
    if master_category == "sold" and observed_category == "available":
        spec = _field_spec(
            check.master, check.mrow, col, rule_id="MASTER-SOLD-OUT-BAIT", category="マスター照合（おとり広告・販売状況）",
            label="販売状況", severity="high",
        )
        _add_bait_finding(
            check.builder, spec, candidate, subject=check.row_label, expected=expected, replacement=_bait_replacement(expected)
        )
        return
    if master_category == observed_category and (
        master_category != "other" or _norm_compact(expected) == _norm_compact(cell.text)
    ):
        return
    spec = _field_spec(
        check.master, check.mrow, col, rule_id="MASTER-ATTR-MISMATCH", category="マスター照合（販売状況）",
        label="販売状況", severity="medium",
    )
    check.builder.add(
        rule_id="MASTER-ATTR-MISMATCH",
        category="マスター照合（販売状況）",
        severity="medium",
        title=f"{check.row_label} の販売状況がマスターと不一致（原稿「{cell.text}」→ マスター「{expected}」）",
        issue=(
            f"原稿の{check.row_label}の販売状況「{cell.text}」が、マスター（{check.master.filename} / "
            f"{check.master.citation_ref(spec.cell_ref)}）の「{expected}」と一致しません。"
        ),
        guidance="マスターの販売状況が最新であることを確認のうえ、原稿の表示をマスターに合わせてください。",
        spec=spec,
        candidate=candidate,
        replacement=expected,
        requires_evidence=False,
    )


def _table_text_attr_cell(check: _RowCheck, cell: DocumentTableCell, header: str, kind: FieldKind) -> None:
    """取引態様・免許番号の列のセルを正本の値と突合する（免許番号はセル内の免許番号の表記だけを比較する）。"""
    col = _pick_master_column(check.master, kind, header)
    if col is None:
        return
    expected = check.mrow.values[col].strip()
    if not expected:
        return
    if kind == "license_number":
        hits = _cell_hits(check.line, cell, _LICENSE_VALUE_RE)
        if len(hits) != 1:
            return
        _found, start, end = hits[0]
        observed = check.line.text[start:end]
        same = _norm_compact(observed) == _norm_compact(expected)
        label, category, risk = "免許番号", "マスター照合（免許番号）", "免許番号の未記入・誤記は表示規約上の必要表示事項の欠落となります。"
    else:
        start, end = cell.start_char, cell.end_char
        observed = cell.text
        same = _same_transaction_type(re.sub(r"[(（][^)）]*[)）]", "", observed), expected)
        label, category, risk = "取引態様", "マスター照合（取引態様）", "取引態様の誤表示は宅地建物取引業法第34条（取引態様の明示義務）に抵触するおそれがあります。"
    if same:
        return
    spec = _field_spec(check.master, check.mrow, col, rule_id="MASTER-ATTR-MISMATCH", category=category, label=label, severity="high")
    check.builder.add(
        rule_id="MASTER-ATTR-MISMATCH",
        category=category,
        severity="high",
        title=f"{check.row_label} の{label}がマスターと不一致（原稿「{observed}」→ マスター「{expected}」）",
        issue=(
            f"原稿の{check.row_label}の{label}「{observed}」が、マスター（{check.master.filename} / "
            f"{check.master.citation_ref(spec.cell_ref)}）の「{expected}」と一致しません。{risk}"
        ),
        guidance=f"マスターの値に合わせて「{expected}」へ修正してください（マスターが最新であることを確認のうえ採用）。",
        spec=spec,
        candidate=_Candidate(cell.line_idx, start, end, observed, observed),
        replacement=expected,
        requires_evidence=False,
    )


def _downgrade_uncertain_findings(findings: list[ReviewFinding], note: str) -> list[ReviewFinding]:
    """帰属を確認できない行の指摘を確認専用（置換案なし・重大度 medium）へ格下げする。"""
    return [
        finding.model_copy(
            update={
                "suggested_replacement": None,
                "requires_evidence": True,
                "severity": "medium" if finding.severity == "high" else finding.severity,
                "issue": f"{note}{finding.issue}"[:480],
            }
        )
        for finding in findings
    ]


def _reconcile_table_row(
    doc_table: DocumentTable,
    master: ParsedMasterTable,
    mrow: MasterRow,
    match: _DocRowMatch,
    doc_lines: list[str],
    match_lines: list[_MatchLine],
    outcome: _TableOutcome,
    *,
    uncertain: bool,
) -> list[ReviewFinding]:
    """原稿の表の 1 行と一意に対応した正本の行を、列見出しに応じてセル単位で突合する。"""
    builder = _FindingBuilder(master, mrow, doc_lines)
    row = match.row
    key_header = doc_table.headers[match.key_cell.column_index] if match.key_cell.column_index < len(doc_table.headers) else ""
    row_label = f"{doc_table.label}・{key_header} {match.key_cell.text}".strip()
    if not row.aligned:
        builder.add(
            rule_id="MASTER-SCOPE-AMBIGUOUS",
            category="マスター照合（表の列の対応）",
            severity="medium",
            title=f"{row_label} の行はセル数が列見出しと一致しないため照合していません",
            issue=(
                f"原稿の{row_label}の行（{len(row.cells)} セル）は列見出し（{len(doc_table.headers)} 列）とセル数が一致せず、"
                "セルと列見出しの対応を特定できないためマスターと照合していません（結合セル等）。"
            ),
            guidance="表の行を列見出しと同じ列構成に揃えるか、マスターの値と手動で照合してください。",
            candidate=_Candidate(match.key_cell.line_idx, match.key_cell.start_char, match.key_cell.end_char, match.key_cell.text, None),
            replacement=None,
        )
        return builder.findings
    check = _RowCheck(doc_table, master, mrow, match_lines[row.line_idx], builder, row_label, outcome)
    kinds = {col: kind for kind, cols in doc_table.columns.items() for col in cols}
    for col, header in enumerate(doc_table.headers):
        kind = kinds.get(col)
        cell = row.cell(col)
        if kind not in _TABLE_COMPARABLE_KINDS or cell is None or not cell.text.strip():
            continue
        if kind == "price":
            _table_price_cell(check, cell, header)
        elif kind == "area":
            _table_area_cell(check, cell, header)
        elif kind == "availability":
            _table_availability_cell(check, cell, header)
        else:
            _table_text_attr_cell(check, cell, header, kind)  # type: ignore[arg-type]
    if not doc_table.column_indexes("availability"):
        col = _pick_master_column(master, "availability", "")
        expected = mrow.values[col].strip() if col is not None else ""
        if col is not None and _status_category(expected) == "sold":
            spec = _field_spec(
                master, mrow, col, rule_id="MASTER-SOLD-OUT-BAIT", category="マスター照合（おとり広告・販売状況）",
                label="販売状況", severity="high",
            )
            key = match.key_cell
            _add_bait_finding(
                builder, spec, _Candidate(key.line_idx, key.start_char, key.end_char, key.text, key.text),
                subject=row_label, expected=expected, replacement=None,
            )
    if uncertain:
        return _downgrade_uncertain_findings(builder.findings, _UNCERTAIN_PARENT_NOTE)
    return builder.findings


def _unit_detail_missing_findings(
    doc_table: DocumentTable, master: ParsedMasterTable, doc_lines: list[str]
) -> list[ReviewFinding]:
    """住戸明細のない正本に対する住戸の表の要確認（親の代表価格等を各住戸へ当てはめた自動置換は出さない）。"""
    unit_col = doc_table.column_indexes("key_unit")[0]
    units = [cell.text for row in doc_table.rows if (cell := row.cell(unit_col)) is not None and cell.text.strip()]
    first = next((row.cell(unit_col) for row in doc_table.rows if row.cell(unit_col) is not None), None)
    listing = " / ".join(units[:10])
    builder = _FindingBuilder(master, None, doc_lines)
    builder.add(
        rule_id="MASTER-UNIT-DETAIL-MISSING",
        category="マスター照合（住戸明細の不足）",
        severity="medium",
        title=f"{doc_table.label} の住戸（{listing[:40]}）を照合できる住戸明細がマスターにありません",
        issue=(
            f"原稿の{doc_table.label}は住戸番号ごとの価格・販売状況等を掲載していますが、マスター「{master.filename}」"
            f"（{master.sheet_name}）には住戸番号の列を持つ住戸明細がありません。物件単位の値（代表住戸の価格等）を各住戸へ"
            "当てはめると誤置換になるため、住戸の値の照合と自動置換は行っていません。"
        ),
        guidance="住戸番号・販売価格・販売状況を持つ住戸明細（住戸価格シート等）をマスターに追加して再審査するか、住戸ごとの値を手動で照合してください。",
        candidate=(
            _Candidate(first.line_idx, first.start_char, first.end_char, first.text, None) if first is not None else None
        ),
        replacement=None,
    )
    return builder.findings


def _reportable_missing_key(match: _DocRowMatch) -> bool:
    """正本にない行として報告する行か（キーが識別子らしい値: 住戸番号は英数字を含む・それ以外は 2 文字以上）。

    住戸の行は列がそろわない行も報告する（住戸の表の行は散文の突合から除くため、報告しないと黙って突合されない）。
    住戸番号の書式（「704」「A」「Aタイプ」）は問わず、「合計」「—」のような英数字のない値だけを除く。
    """
    text = unicodedata.normalize("NFKC", match.key_cell.text).strip()
    if not text:
        return False
    if match.key_kind == "key_unit":
        return bool(_UNIT_ID_CHAR_RE.search(text))
    return match.row.aligned and len(text) >= 2


def _reconcile_document_tables(
    doc_tables: list[DocumentTable],
    indexes: list[_MasterKeyIndex],
    doc_lines: list[str],
    match_lines: list[_MatchLine],
    *,
    parent: _ParentKeys | None,
    trusted_lines: set[int],
    table_parents: dict[int, tuple[_ParentKeys | None, bool]] | None = None,
) -> _TableOutcome:
    """原稿の表ごとに対応する正本の表を選び、一意に対応した行をセル単位で突合する。

    - 一意に対応した行: 列見出しに応じたセル単位の決定的突合（`MASTER-KEY-AMBIGUOUS` で中止しない）
    - 複数の正本行に対応する行: 表ごとに確認専用の `MASTER-SCOPE-AMBIGUOUS` を 1 件
    - 正本にない行: 行ごとに確認専用の `MASTER-ROW-NOT-FOUND`（置換案なし）
    - 住戸番号の列を持つ表で正本に住戸明細がない: 親の表へフォールバックせず、表ごとに確認専用の
      `MASTER-UNIT-DETAIL-MISSING`（置換案なし）を 1 件
    住戸番号だけで対応付けた行の親（物件）は、行自身の物件名・物件ID → 表のタイトル行・直前の行で明記した物件
    （`table_parents`）→ 散文で特定した物件（`parent`。表が対象物件の範囲 `trusted_lines` にある場合だけ確認済み）の順に
    決め、確認できた場合だけ置換案を出す。タイトル行・直前の行が別物件・正本にない物件を示す場合は帰属未確認とする。
    """
    outcome = _TableOutcome()
    for doc_table in doc_tables:
        if _unit_detail_missing(doc_table, indexes):
            outcome.findings.extend(_unit_detail_missing_findings(doc_table, indexes[0].table, doc_lines))
            outcome.matches.append(
                DocumentTableMatch(
                    table_index=doc_table.table_index,
                    header_line_number=doc_table.header_line_idx + 1,
                    sheet_name=indexes[0].table.sheet_name,
                    row_count=len(doc_table.rows),
                    matched_row_count=0,
                    ambiguous_row_count=0,
                    not_found_row_count=0,
                    matched_record_keys=(),
                    attribution="uncertain",
                )
            )
            continue
        local_parent, local_conflict = (table_parents or {}).get(doc_table.table_index, (None, False))
        table_parent = local_parent if local_parent is not None else (None if local_conflict else parent)
        selected = _select_master_for_table(doc_table, indexes, table_parent)
        if selected is None:
            continue
        index, matches = selected
        master = index.table
        in_trusted = local_parent is not None or (not local_conflict and doc_table.header_line_idx in trusted_lines)
        matched_keys: list[str] = []
        ambiguous: list[_DocRowMatch] = []
        not_found = 0
        uncertain_any = False
        for match in matches:
            if len(match.candidates) == 1:
                uncertain = match.parent_needed and not (
                    match.self_identified or (match.parent_applied and in_trusted)
                )
                uncertain_any = uncertain_any or uncertain
                outcome.findings.extend(
                    _reconcile_table_row(
                        doc_table, master, match.candidates[0], match, doc_lines, match_lines, outcome, uncertain=uncertain
                    )
                )
                matched_keys.append(_record_key(master, match.candidates[0]))
                continue
            if match.candidates:
                ambiguous.append(match)
                continue
            if not _reportable_missing_key(match):
                continue
            not_found += 1
            key = match.key_cell
            builder = _FindingBuilder(master, None, doc_lines)
            key_header = doc_table.headers[key.column_index] if key.column_index < len(doc_table.headers) else "キー"
            scope_note = "の対象物件の明細行" if match.parent_applied else ""
            builder.add(
                rule_id="MASTER-ROW-NOT-FOUND",
                category="マスター照合（表の行の特定）",
                severity="medium",
                title=f"{doc_table.label} の{key_header}「{key.text}」に一致するマスターの行がありません（{master.sheet_name}）",
                issue=(
                    f"原稿の{doc_table.label}の{key_header}「{key.text}」に一致する行がマスター「{master.filename}」（{master.sheet_name}）"
                    f"{scope_note}に見つかりません。マスターにない物件・住戸の掲載は根拠を確認できないため、マスターとの照合は行っていません。"
                ),
                guidance="マスターに当該物件・住戸があるかを確認し、マスターを更新するか原稿から削除してください。",
                candidate=_Candidate(key.line_idx, key.start_char, key.end_char, key.text, None),
                replacement=None,
            )
            outcome.findings.extend(builder.findings)
        if ambiguous:
            first = ambiguous[0].key_cell
            listing = " / ".join(match.key_cell.text for match in ambiguous[:10])
            builder = _FindingBuilder(master, None, doc_lines)
            builder.add(
                rule_id="MASTER-SCOPE-AMBIGUOUS",
                category="マスター照合（表の行の特定）",
                severity="medium",
                title=f"{doc_table.label} の {len(ambiguous)} 行をマスターの行へ一意に対応付けできません（{listing[:40]}）",
                issue=(
                    f"原稿の{doc_table.label}の行（{listing[:120]}）がマスター「{master.sheet_name}」の複数の行に一致します"
                    "（別物件の同じ住戸番号等）。誤った行との照合を防ぐため、これらの行は照合していません。"
                ),
                guidance="表に物件ID・物件名の列を加えるか、原稿で対象物件を明記してから再審査してください。",
                candidate=_Candidate(first.line_idx, first.start_char, first.end_char, first.text, None),
                replacement=None,
            )
            outcome.findings.extend(builder.findings)
        outcome.matches.append(
            DocumentTableMatch(
                table_index=doc_table.table_index,
                header_line_number=doc_table.header_line_idx + 1,
                sheet_name=master.sheet_name,
                row_count=len(doc_table.rows),
                matched_row_count=len(matched_keys),
                ambiguous_row_count=len(ambiguous),
                not_found_row_count=not_found,
                matched_record_keys=tuple(matched_keys[:50]),
                attribution="uncertain" if uncertain_any else "trusted",
            )
        )
    return outcome


def _foreign_identifier_lines(match_lines: list[_MatchLine], parent: _ParentKeys, excluded: set[int]) -> set[int]:
    """親（物件）と異なる識別子（物件ID: B02 等）を明記した行（表の行は除く）。"""
    lines: set[int] = set()
    for idx, line in enumerate(match_lines):
        if idx in excluded:
            continue
        for found in _ID_DECLARATION_RE.finditer(line.norm):
            value = _norm_table_key("key_id", found.group("val"))
            if value and value not in parent.ids:
                lines.add(idx)
    return lines


def _table_context_parents(
    doc_tables: list[DocumentTable],
    master: ParsedMasterTable,
    doc_lines: list[str],
    match_lines: list[_MatchLine],
    occurrences: list[_KeyOccurrence],
    table_lines: set[int],
) -> dict[int, tuple[_ParentKeys | None, bool]]:
    """表のタイトル行（なければ直前の行。空行は除く）で明記した物件を、表ごとの親（物件）として返す。

    戻り値は 表番号 → (親, 帰属の衝突)。複数の物件・正本にない識別子（物件ID: B02 等）を明記している場合は衝突とし、
    表の住戸行に置換案を出さない。何も明記していない表は (None, False)（散文で特定した物件を使う）。
    """
    rows_by_index = {row.row_index: row for row in master.rows}
    rows_by_line: dict[int, set[int]] = {}
    for occ in occurrences:
        rows_by_line.setdefault(occ.line_idx, set()).add(occ.row_index)
    known_ids = {
        _norm_table_key("key_id", row.values[col]) for row in master.rows for col in master.column_indexes("key_id")
    } - {""}
    parents: dict[int, tuple[_ParentKeys | None, bool]] = {}
    for doc_table in doc_tables:
        start = min(doc_table.line_indexes | doc_table.title_line_indexes)
        previous = start - 1
        while previous >= 0 and not doc_lines[previous].strip():
            previous -= 1
        candidates = [sorted(doc_table.title_line_indexes)]
        if previous >= 0 and previous not in table_lines:
            candidates.append([previous])
        rows: list[MasterRow] = []
        unknown_declared = False
        # 表のタイトル行で物件を明記していればそれを、なければ直前の行を表の帰属の手掛かりにする
        for context in candidates:
            rows = [rows_by_index[index] for line in context for index in sorted(rows_by_line.get(line, ()))]
            unknown_declared = any(
                (value := _norm_table_key("key_id", found.group("val"))) and value not in known_ids
                for line in context
                for found in _ID_DECLARATION_RE.finditer(match_lines[line].norm)
            )
            if rows or unknown_declared:
                break
        parent = _single_parent(master, rows) if rows else None
        conflict = unknown_declared or (bool(rows) and parent is None)
        parents[doc_table.table_index] = (None if conflict else parent, conflict)
    return parents


def _promoted_table_record(
    doc_tables: list[DocumentTable], indexes: list[_MasterKeyIndex]
) -> tuple[MasterRow, set[int]] | None:
    """散文に識別キーがない原稿で、表の行（物件ID・物件名で自己同定）がすべて主テーブルの同じ 1 レコードに対応する場合に
    そのレコードと表の行番号を返す（散文の徒歩・取引態様等の突合をそのレコードで行うため）。

    主テーブルが住戸明細の場合と、表に正本にない行・複数の正本行に一致する行・別レコードの行がある場合は昇格しない
    （原稿が他の物件・住戸も扱っている可能性があるため）。
    """
    if not indexes or _is_detail_table(indexes[0].table):
        return None
    primary = indexes[0]
    rows: dict[int, MasterRow] = {}
    lines: set[int] = set()
    for doc_table in doc_tables:
        if _unit_detail_missing(doc_table, indexes):
            # 住戸明細のない正本: 表の行の物件ID・物件名だけで主テーブルのレコードを自己同定する（住戸の値は突合しない）
            matches = _match_document_table(doc_table, primary, None, primary) or []
        else:
            selected = _select_master_for_table(doc_table, indexes, None)
            if selected is None or selected[0] is not primary:
                continue
            matches = selected[1]
        for match in matches:
            if len(match.candidates) != 1 or match.parent_needed:
                return None
            rows[match.candidates[0].row_index] = match.candidates[0]
            lines.add(match.row.line_idx)
    if len(rows) != 1:
        return None
    return next(iter(rows.values())), lines


def _merge_spans(target: dict[int, list[tuple[int, int]]], extra: dict[int, list[tuple[int, int]]]) -> None:
    for line_no, spans in extra.items():
        bucket = target.setdefault(line_no, [])
        for span in spans:
            if span not in bucket:
                bucket.append(span)


def _table_record_key_text(outcome: _TableOutcome) -> str:
    """表の行突合だけで突合した場合のサマリ表示キー（全行が同じ物件の住戸なら物件の識別子を先頭に付ける）。"""
    sheets = " / ".join(dict.fromkeys(match.sheet_name for match in outcome.matches if match.matched_row_count))
    keys = [key for match in outcome.matches for key in match.matched_record_keys if key]
    heads = {key.split(" ", 1)[0] for key in keys}
    prefix = f"{heads.pop()} " if len(heads) == 1 and all(" " in key for key in keys) else ""
    return f"{prefix}表で {outcome.matched_row_count} 行を照合（{sheets}）"[:120]


# ---------------------------------------------------------------------------
# ライブデモ用の正本セル編集
# ---------------------------------------------------------------------------


def _sml_tag(tag: str) -> str:
    return f"{{{_SML_MAIN_NS}}}{tag}"


def _cell_coordinates(ref: str) -> tuple[int, int]:
    """セル座標（`F2`・`$F$2`）を (列番号, 行番号) に変換する。"""
    from openpyxl.utils import column_index_from_string

    found = re.fullmatch(r"\$?([A-Z]{1,3})\$?([1-9][0-9]*)", ref or "")
    if found is None:
        raise ValueError(f"セル座標「{sanitize_xml_text(ref)[:20]}」を解釈できません。")
    return column_index_from_string(found.group(1)), int(found.group(2))


def _package_part_path(source_part: str, target: str) -> str:
    """リレーションシップの Target（相対・絶対）をパッケージ内のパスへ解決する。"""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def _rels_path(part: str) -> str:
    return posixpath.join(posixpath.dirname(part), "_rels", f"{posixpath.basename(part)}.rels")


def _xlsx_workbook_part(archive: zipfile.ZipFile) -> str:
    """パッケージのルートのリレーションシップからブック（workbook.xml）のパートのパスを返す。"""
    from src.workbench_office_patch import _parse_xml_part

    root_rels = _parse_xml_part(archive.read("_rels/.rels"))
    return next(
        (
            _package_part_path("", str(rel.get("Target") or ""))
            for rel in root_rels.findall(f"{{{_PACKAGE_REL_NS}}}Relationship")
            if str(rel.get("Type") or "").endswith("/officeDocument")
        ),
        "xl/workbook.xml",
    )


def _xlsx_related_part(archive: zipfile.ZipFile, workbook_part: str, rel_type_suffix: str) -> str | None:
    """ブックのリレーションシップから種類（`/styles`・`/sharedStrings`）が一致するパートのパスを返す。"""
    from src.workbench_office_patch import _parse_xml_part

    names = set(archive.namelist())
    rels_part = _rels_path(workbook_part)
    if rels_part not in names:
        return None
    for rel in _parse_xml_part(archive.read(rels_part)).findall(f"{{{_PACKAGE_REL_NS}}}Relationship"):
        if str(rel.get("Type") or "").endswith(rel_type_suffix):
            part = _package_part_path(workbook_part, str(rel.get("Target") or ""))
            return part if part in names else None
    return None


def _xlsx_worksheet_part(archive: zipfile.ZipFile, sheet_name: str) -> tuple[str, list[str]]:
    """シート名（完全一致）のワークシートのパートのパスと、全ワークシートのパートのパスを返す。"""
    from src.workbench_office_patch import _parse_xml_part

    names = set(archive.namelist())
    workbook_part = _xlsx_workbook_part(archive)
    if workbook_part not in names or _rels_path(workbook_part) not in names:
        raise ValueError("マスター Excel のブック構造（workbook.xml）を読み込めません。")
    workbook = _parse_xml_part(archive.read(workbook_part))
    rels = {
        str(rel.get("Id") or ""): rel
        for rel in _parse_xml_part(archive.read(_rels_path(workbook_part))).findall(f"{{{_PACKAGE_REL_NS}}}Relationship")
    }
    sheets = workbook.findall(f"{_sml_tag('sheets')}/{_sml_tag('sheet')}")
    worksheet_parts: list[str] = []
    target_part: str | None = None
    for sheet in sheets:
        rel = rels.get(str(sheet.get(f"{{{_OFFICE_REL_NS}}}id") or ""))
        is_worksheet = rel is not None and str(rel.get("Type") or "").endswith("/worksheet")
        part = _package_part_path(workbook_part, str(rel.get("Target") or "")) if rel is not None else ""
        if is_worksheet and part in names:
            worksheet_parts.append(part)
        if sheet.get("name") == sheet_name:
            if not is_worksheet or part not in names:
                raise ValueError(f"シート「{sanitize_xml_text(sheet_name)[:60]}」はワークシートではないため書き換えできません（グラフシート等）。")
            target_part = part
    if target_part is None:
        listing = " / ".join(sanitize_xml_text(str(sheet.get("name") or ""))[:30] for sheet in sheets[:10])
        raise ValueError(f"シート「{sanitize_xml_text(sheet_name)[:60]}」がマスターにありません（シート: {listing}）。")
    return target_part, worksheet_parts


def _locate_cell(sheet_data: Any, col_index: int, row_index: int, ref: str) -> Any:
    """`sheetData` から対象セルの要素を探し、なければ行・列の順序を保って作成する。"""
    from lxml import etree

    row_el = None
    before = None
    for candidate in sheet_data.findall(_sml_tag("row")):
        number = candidate.get("r")
        if number is None or not number.isdigit():
            raise ValueError("行番号のない行を含むシートは書き換えできません。")
        if int(number) == row_index:
            row_el = candidate
            break
        if int(number) > row_index:
            before = candidate
            break
    if row_el is None:
        row_el = etree.Element(_sml_tag("row"), r=str(row_index))
        if before is not None:
            before.addprevious(row_el)
        else:
            sheet_data.append(row_el)
    before = None
    for candidate in row_el.findall(_sml_tag("c")):
        cell_ref = candidate.get("r")
        if cell_ref is None:
            raise ValueError("セル座標のないセルを含む行は書き換えできません。")
        col, _row = _cell_coordinates(cell_ref)
        if col == col_index:
            return candidate
        if col > col_index:
            before = candidate
            break
    cell_el = etree.Element(_sml_tag("c"), r=ref)
    if before is not None:
        before.addprevious(cell_el)
    else:
        row_el.append(cell_el)
    return cell_el


def _inside_merged_area(root: Any, col_index: int, row_index: int) -> bool:
    """セルが結合範囲の左上以外の位置にあるか。"""
    for merge in root.findall(f"{_sml_tag('mergeCells')}/{_sml_tag('mergeCell')}"):
        bounds = str(merge.get("ref") or "").split(":")
        if len(bounds) != 2:
            continue
        (left, top), (right, bottom) = _cell_coordinates(bounds[0]), _cell_coordinates(bounds[1])
        if left <= col_index <= right and top <= row_index <= bottom and (col_index, row_index) != (left, top):
            return True
    return False


def _formulas_may_depend_on(sheet_part: str, sheet_name: str, parts: dict[str, Any]) -> bool:
    """編集するシートに数式がある、または他シートの数式が編集するシートを参照しているか（依存セルのキャッシュ値の陳腐化防止）。"""
    quoted = {sheet_name, f"'{sheet_name}'"}
    for part, root in parts.items():
        for formula in root.iter(_sml_tag("f")):
            if part == sheet_part or any(f"{name}!" in (formula.text or "") for name in quoted):
                return True
    return False


_CJK_DATE_FORMAT_IDS = frozenset(range(27, 37)) | frozenset(range(50, 59))
_EXCEL_EPOCH_1900 = date(1899, 12, 30)
_EXCEL_EPOCH_1904 = date(1904, 1, 1)
_DATE_INPUT_RE = re.compile(r"^\d{4}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?$")
_ERA_DATE_INPUT_RE = re.compile(r"^(?:令和|平成|昭和)\s*(?:元|\d{1,2})\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日$")
XlsxCellKind = Literal["number", "date", "text", "empty"]


def _xlsx_cell_formats(archive: zipfile.ZipFile, workbook_part: str) -> list[tuple[int | None, str]]:
    """セル書式（cellXfs）ごとの (表示形式 ID, 表示形式コード)（styles.xml の numFmt と組み込みの表示形式から引く）。"""
    from openpyxl.styles.numbers import BUILTIN_FORMATS

    from src.workbench_office_patch import _parse_xml_part

    styles_part = _xlsx_related_part(archive, workbook_part, "/styles")
    if styles_part is None:
        return []
    root = _parse_xml_part(archive.read(styles_part))
    custom = {
        int(fmt.get("numFmtId")): str(fmt.get("formatCode") or "")
        for fmt in root.iter(_sml_tag("numFmt"))
        if str(fmt.get("numFmtId") or "").isdigit()
    }
    cell_xfs = root.find(_sml_tag("cellXfs"))
    if cell_xfs is None:
        return []
    formats: list[tuple[int | None, str]] = []
    for xf in cell_xfs.findall(_sml_tag("xf")):
        fmt_text = str(xf.get("numFmtId") or "0")
        if not fmt_text.isdigit():
            formats.append((None, ""))
            continue
        fmt_id = int(fmt_text)
        formats.append((fmt_id, custom.get(fmt_id) or BUILTIN_FORMATS.get(fmt_id) or ""))
    return formats


def _xlsx_date_style_indexes(archive: zipfile.ZipFile, workbook_part: str) -> frozenset[int]:
    """日付の表示形式を持つセル書式（cellXfs）のインデックス（日付セルは数値のシリアル値で保存されるため区別する）。"""
    from openpyxl.styles.numbers import is_date_format

    return frozenset(
        index
        for index, (fmt_id, code) in enumerate(_xlsx_cell_formats(archive, workbook_part))
        if fmt_id is not None and (fmt_id in _CJK_DATE_FORMAT_IDS or (code and is_date_format(code)))
    )


def _xlsx_cell_number_format(archive: zipfile.ZipFile, workbook_part: str, cell_el: Any) -> str:
    """セルの表示形式コード（セル書式 `s` の cellXfs から引く。書式なし・不正な参照は空文字）。"""
    style = str(cell_el.get("s") or "0")
    if not style.isdigit():
        return ""
    formats = _xlsx_cell_formats(archive, workbook_part)
    index = int(style)
    return formats[index][1] if index < len(formats) else ""


def _percent_edit_blocked(cell_kind: XlsxCellKind, cell_el: Any, number_format: str, text: str) -> bool:
    """ライブ編集がパーセント書式の数値（内部値 0.2 を「20%」と表示）に当たるか（正本の引用の `cell_kind` と同じ判定）。

    既存の数値セルの値に適用されるセクションがパーセント表示か、数値として書き込む新しい値（数値セル・空セルへの数値）に
    適用されるセクションがパーセント表示の場合だけ拒否する。文字列セル（`0%` 書式でも文字列セクションで表示）は拒否しない。
    """
    if not number_format:
        return False
    if cell_kind == "number":
        value_el = cell_el.find(_sml_tag("v"))
        existing = _to_decimal((value_el.text or "") if value_el is not None else "")
        if existing is not None and is_percent_excel_cell(existing, number_format):
            return True
    if cell_kind in ("number", "empty"):
        number = _numeric_input(text)
        return number is not None and is_percent_excel_cell(number, number_format)
    return False


def _xlsx_uses_1904_dates(archive: zipfile.ZipFile, workbook_part: str) -> bool:
    from src.workbench_office_patch import _parse_xml_part

    properties = _parse_xml_part(archive.read(workbook_part)).find(_sml_tag("workbookPr"))
    return properties is not None and str(properties.get("date1904") or "").lower() in {"1", "true"}


def _xlsx_cell_kind(cell_el: Any, date_styles: frozenset[int]) -> XlsxCellKind:
    """既存セルの値の種類（数値・日付（シリアル値）・文字列・空）。"""
    value_el = cell_el.find(_sml_tag("v"))
    if value_el is None and cell_el.find(_sml_tag("is")) is None:
        return "empty"
    cell_type = cell_el.get("t")
    if cell_type == "d":
        return "date"
    if cell_type in (None, "n") and value_el is not None and _to_decimal(value_el.text or "") is not None:
        style = str(cell_el.get("s") or "0")
        return "date" if style.isdigit() and int(style) in date_styles else "number"
    return "text"


def _xlsx_cell_existing_text(archive: zipfile.ZipFile, workbook_part: str, cell_el: Any) -> str:
    """既存の文字列セルの値（インライン文字列・共有文字列）。"""
    from src.workbench_office_patch import _parse_xml_part

    if cell_el.get("t") == "s":
        value_el = cell_el.find(_sml_tag("v"))
        index_text = (value_el.text or "").strip() if value_el is not None else ""
        part = _xlsx_related_part(archive, workbook_part, "/sharedStrings")
        if part is None or not index_text.isdigit():
            return ""
        items = _parse_xml_part(archive.read(part)).findall(_sml_tag("si"))
        index = int(index_text)
        return "".join(node.text or "" for node in items[index].iter(_sml_tag("t"))) if index < len(items) else ""
    inline = cell_el.find(_sml_tag("is"))
    if inline is not None:
        return "".join(node.text or "" for node in inline.iter(_sml_tag("t")))
    value_el = cell_el.find(_sml_tag("v"))
    return (value_el.text or "") if value_el is not None else ""


def _excel_date_serial(value: date, *, date1904: bool) -> int:
    return (value - (_EXCEL_EPOCH_1904 if date1904 else _EXCEL_EPOCH_1900)).days


def _write_cell_value(cell_el: Any, *, number: str | None = None, text: str | None = None) -> None:
    """セルの値を数値（`number`）またはインライン文字列（`text`）として書き換える（スタイル属性は保持）。"""
    from lxml import etree

    for child in list(cell_el):
        if child.tag in {_sml_tag("v"), _sml_tag("is")}:
            cell_el.remove(child)
    ext = cell_el.find(_sml_tag("extLst"))
    if number is not None:
        cell_el.attrib.pop("t", None)
        value = etree.Element(_sml_tag("v"))
        value.text = number
    else:
        cell_el.set("t", "inlineStr")
        value = etree.Element(_sml_tag("is"))
        text_el = etree.SubElement(value, _sml_tag("t"))
        text_el.text = text or ""
        text_el.set(f"{{{_XML_NS}}}space", "preserve")
    if ext is not None:
        ext.addprevious(value)
    else:
        cell_el.append(value)


def _numeric_input(text: str) -> Decimal | None:
    """数値として書き込める入力（半角化した数字・桁区切りのカンマ・小数だけ）を Decimal にする。単位・説明文付きは None。"""
    norm = unicodedata.normalize("NFKC", text).strip()
    if not _NUMERIC_CELL_INPUT_RE.fullmatch(norm):
        return None
    return Decimal(norm.replace(",", ""))


def _date_input(text: str) -> date | None:
    """日付として書き込める入力（2027-01-31 / 2027/1/31 / 2027年1月31日 / 令和9年1月31日 だけ）。説明文付きは None。"""
    norm = unicodedata.normalize("NFKC", text).strip()
    if not (_DATE_INPUT_RE.fullmatch(norm) or _ERA_DATE_INPUT_RE.fullmatch(norm)):
        return None
    return _parse_date(norm)


def _apply_typed_cell_value(
    archive: zipfile.ZipFile, workbook_part: str, cell_el: Any, ref: str, text: str
) -> bool:
    """セルの種類に応じて値を検証して書き換える（既存値と同一なら書き換えず False を返す）。

    - 数値セル: 数値（`8780` / `8,780` / `66.0`、全角数字は半角化）だけを受け付け、単位・説明文付きの値（「道路距離 640m
      → 徒歩 8分」「66.0㎡（19.97坪）」）は ValueError で拒否する（数値列の型を文字列へ壊さない）
    - 日付セル（日付の表示形式のシリアル値）: 日付だけを受け付けてシリアル値で書き込む
    - 文字列セル: 文字列のまま書き込む / 空セル: 数値なら数値、それ以外は文字列
    """
    kind = _xlsx_cell_kind(cell_el, _xlsx_date_style_indexes(archive, workbook_part))
    preview = sanitize_xml_text(text)[:40]
    if kind == "number":
        number = _numeric_input(text)
        if number is None:
            raise ValueError(
                f"セル {ref} は数値セルのため、数値だけを入力してください（単位・説明文を含む「{preview}」は書き込めません。"
                "例: 8780 / 66.0）。"
            )
        value_el = cell_el.find(_sml_tag("v"))
        if _to_decimal(value_el.text or "") == number:
            return False
        _write_cell_value(cell_el, number=format(number, "f"))
        return True
    if kind == "date":
        parsed = _date_input(text)
        if parsed is None:
            raise ValueError(f"セル {ref} は日付セルのため、日付だけを入力してください（「{preview}」は書き込めません。例: 2027-01-31）。")
        if cell_el.get("t") == "d":
            value_el = cell_el.find(_sml_tag("v"))
            if _parse_date((value_el.text or "") if value_el is not None else "") == parsed:
                return False
            cell_el.attrib.pop("t", None)
        serial = _excel_date_serial(parsed, date1904=_xlsx_uses_1904_dates(archive, workbook_part))
        value_el = cell_el.find(_sml_tag("v"))
        if value_el is not None and _to_decimal(value_el.text or "") == Decimal(serial):
            return False
        _write_cell_value(cell_el, number=str(serial))
        return True
    if kind == "text":
        if _xlsx_cell_existing_text(archive, workbook_part, cell_el) == text:
            return False
        _write_cell_value(cell_el, text=text)
        return True
    number = _numeric_input(text)
    if number is not None:
        _write_cell_value(cell_el, number=format(number, "f"))
    else:
        _write_cell_value(cell_el, text=text)
    return True


def update_master_xlsx_cell(raw_bytes: bytes, *, sheet_name: str, cell_ref: str, new_value: str) -> bytes:
    """正本 Excel の指定セル（例: `住戸価格!F2` の 8980 → 8780、`成約済` → `販売中`）を安全に書き換えたバイナリを返す。

    - 対象シートの XML の 1 セルだけを書き換え、他のパート（他シート・数式の計算結果・画像・グラフ・書式）はそのまま残す
    - ZIP 安全性（展開後サイズ）・ファイルサイズ上限・シート名の完全一致・セル座標（`^[A-Z]{1,3}[1-9][0-9]{0,4}$`、
      正本の安全上限 100 列 × 10,000 行以内）を検証する
    - 数式として解釈されうる値（先頭が `=` `+` `-` `@`・タブ・改行。前後の空白（全角・ノーブレークスペース等）を除いた
      先頭も NFKC で判定）と、数式セル・結合セル・グラフシート、編集するシートに依存しうる数式がある正本は拒否する
      （数式インジェクション・依存セルの計算結果の陳腐化の防止）
    - 数値セルは数値（`8780` / `8,780` / `66.0`）だけを受け付け、単位・説明文を含む値（指摘の整形表示値「道路距離 640m
      → 徒歩 8分」「66.0㎡（19.97坪）」等）は ValueError（API は 400）で拒否する。日付の表示形式のセルは日付だけを
      受け付けてシリアル値で書き込み、文字列セルは文字列のまま、空セルへの数値は数値として書き込む（表示形式は保持）
    - パーセント書式のセル（内部値 0.2 を「20%」と表示）は、入力の単位（25 / 25% / 0.25）を取り違えると 100 倍の誤変換
      （2,500%）になるため ValueError（API は 400）で拒否する。判定は正本の引用の `cell_kind` と同じ `is_percent_excel_cell`
      （値に適用される表示形式のセクション単位。`0.0;[Red]-0.0%;0` の正の数・ゼロや、`0%` 書式の文字列セルは拒否しない）
    - 既存値と同一の値（`8,980` と 8980 等）は書き換えず、入力のバイト列をそのまま返す
    ブロッキング処理のため、非同期コンテキストからは asyncio.to_thread で呼び出すこと。
    """
    from lxml import etree

    from src.workbench_office_patch import _parse_xml_part

    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        raise ValueError("マスター Excel が空です。")
    if len(raw_bytes) > MAX_MASTER_UPLOAD_BYTES:
        raise ValueError(f"マスターファイルが上限（{MAX_MASTER_UPLOAD_BYTES // (1024 * 1024)}MB）を超えています。")
    if not isinstance(sheet_name, str) or not sheet_name:
        raise ValueError("シート名を指定してください。")
    ref = cell_ref if isinstance(cell_ref, str) else ""
    if _CELL_REF_RE.fullmatch(ref) is None:
        raise ValueError("セル座標の形式が不正です（例: F2。列は英大文字 1〜3 文字、行は 1〜99999）。")
    if not isinstance(new_value, str):
        raise ValueError("新しい値は文字列で指定してください。")
    col_index, row_index = _cell_coordinates(ref)
    if col_index > MAX_MASTER_COLS or row_index > MAX_MASTER_SCAN_ROWS:
        raise ValueError(
            f"セル座標 {ref} がマスターの安全上限（{MAX_MASTER_COLS} 列 × {MAX_MASTER_SCAN_ROWS:,} 行）の範囲外です。"
        )
    raw_text = sanitize_xml_text(new_value)
    text = raw_text.strip()
    if raw_text[:1] in _FORMULA_PREFIX_CHARS or (text and unicodedata.normalize("NFKC", text[0])[:1] in _FORMULA_PREFIX_CHARS):
        raise ValueError("数式として解釈されうる値（先頭が = + - @ 等）は書き込めません（数式インジェクション防止）。")
    if not text:
        raise ValueError("新しい値が空です。")
    if len(text) > MAX_MASTER_CELL_CHARS:
        raise ValueError(f"新しい値が上限（{MAX_MASTER_CELL_CHARS} 文字）を超えています。")
    raw = bytes(raw_bytes)
    _check_ooxml_zip_safety(raw)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            sheet_part, worksheet_parts = _xlsx_worksheet_part(archive, sheet_name)
            roots = {part: _parse_xml_part(archive.read(part)) for part in worksheet_parts}
            root = roots[sheet_part]
            sheet_data = root.find(_sml_tag("sheetData"))
            if sheet_data is None:
                raise ValueError(f"シート「{sanitize_xml_text(sheet_name)[:60]}」のセルデータを読み込めません。")
            if _inside_merged_area(root, col_index, row_index):
                raise ValueError(f"セル {ref} は結合セルの一部のため書き換えできません。")
            cell_el = _locate_cell(sheet_data, col_index, row_index, ref)
            if cell_el.find(_sml_tag("f")) is not None:
                raise ValueError(f"セル {ref} は数式セルのため書き換えできません。")
            if _formulas_may_depend_on(sheet_part, sheet_name, roots):
                raise ValueError(
                    "編集するシートに依存しうる数式を含むマスターはライブ編集できません（数式の計算結果が更新されず照合が不整合になるため）。"
                )
            workbook_part = _xlsx_workbook_part(archive)
            cell_kind = _xlsx_cell_kind(cell_el, _xlsx_date_style_indexes(archive, workbook_part))
            if _percent_edit_blocked(cell_kind, cell_el, _xlsx_cell_number_format(archive, workbook_part, cell_el), text):
                # 内部値 0.2 を「20%」と表示するセルへ「25」を書くと 2,500% になる（100 倍の誤変換）ため拒否する
                raise ValueError(
                    f"セル {ref} はパーセント書式セルです。パーセント書式セルのライブ編集には未対応です"
                    "（内部値と表示値が 100 倍異なり誤変換のおそれがあるため。マスター Excel を直接修正して再添付してください）。"
                )
            if not _apply_typed_cell_value(archive, workbook_part, cell_el, ref, text):
                # 既存値と同一の値: 正本を一切書き換えず元のバイト列を返す（書式・他パートの再圧縮もしない）
                return raw
            patched_part = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
                for info in archive.infolist():
                    target.writestr(info, patched_part if info.filename == sheet_part else archive.read(info.filename))
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError) as exc:
        raise ValueError(f"マスター Excel を読み込めません: {exc.__class__.__name__}") from exc
    patched = output.getvalue()
    if len(patched) > MAX_MASTER_UPLOAD_BYTES:
        raise ValueError(f"書き換え後のマスターファイルが上限（{MAX_MASTER_UPLOAD_BYTES // (1024 * 1024)}MB）を超えています。")
    return patched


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
    record_key_override: str = "",
) -> MasterDatasetSummary:
    """案件へ保存する正本サマリを Cosmos 送信形式で `MAX_MASTER_SUMMARY_WIRE_BYTES` 以下になるまで段階的に切り詰めて返す。

    日本語は送信時に 1 文字 6 バイト（\\uXXXX）になるため、100 列の日本語列名・値を持つ正本でも案件項目の 2MB 上限を
    圧迫しないよう、列名・行の値・候補行のプレビュー・候補件数の順に短くする（全行は binary store の正本に保管済み）。
    `record_key_override` は散文で 1 行を特定せず原稿の表の行突合だけで突合した場合の表示用キー（`表突合 8 行（住戸価格）`）。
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
            matched_record_key=(
                _record_key(master, matched_row) if matched_row is not None else record_key_override[: max(key_chars, 0)]
            ),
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

    原稿内の表（`_parse_document_tables`）のうち、キー列の値が正本（主テーブル・明細シート）の行と対応する表は、散文の
    レコード同定・突合範囲から除き、行ごとに 1 対 1 で決定的に突合する（`_reconcile_document_tables`）。表の行が複数でも
    `MASTER-KEY-AMBIGUOUS` で中止しない。住戸番号だけの表は散文で特定した物件（親）の明細行に絞り込み、散文の識別キーが
    同じ物件の複数の住戸明細行に一致する場合（明細シートだけの正本）はその物件を親として表を突合する。
    """
    validate_selected_row_index(master, selected_row_index)
    rules = list(custom_column_rules or [])
    # カスタム列ルールのキー列は、列名のエイリアス辞書にない列名でも識別キー列（ID）として対象レコードの同定に使う
    master = with_extra_key_columns(master, [rule.key_column for rule in rules])
    today = today or datetime.now(_JST).date()
    doc_lines = document.splitlines()
    match_lines = [_MatchLine.of(line) for line in doc_lines]
    key_indexes = [_MasterKeyIndex(table, order) for order, table in enumerate((master, *master.detail_tables))]
    reconcilable_tables = [
        table for table in _parse_document_tables(doc_lines) if _table_has_candidates(table, key_indexes)
    ]
    table_lines: set[int] = set().union(*(table.line_indexes for table in reconcilable_tables))
    occurrences = _find_key_occurrences(master, match_lines)
    if table_lines:
        # 表の行のキー（各住戸・各物件）は表として突合するため、散文のレコード同定（曖昧判定）には使わない
        occurrences = [occ for occ in occurrences if occ.line_idx not in table_lines]
    table_parents = (
        _table_context_parents(reconcilable_tables, master, doc_lines, match_lines, occurrences, table_lines)
        if reconcilable_tables
        else {}
    )
    rows_by_index = {row.row_index: row for row in master.rows}

    status: MasterMatchStatus
    matched_row: MasterRow | None = None
    matched_rows: list[MasterRow] = []
    promoted_lines: set[int] = set()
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
            promoted = _promoted_table_record(reconcilable_tables, key_indexes) if reconcilable_tables else None
            if promoted is not None:
                # 識別キーが表の行にだけある原稿: 表の行が自己同定した 1 レコードで散文（徒歩・取引態様 等）も突合する
                (matched_row, promoted_lines), status = promoted, "matched"

    if status in {"ambiguous", "not_found"} or matched_row is None:
        return _reconcile_without_unique_record(
            master,
            status=status,
            matched_rows=matched_rows,
            occurrences=occurrences,
            reconcilable_tables=reconcilable_tables,
            table_lines=table_lines,
            table_parents=table_parents,
            key_indexes=key_indexes,
            doc_lines=doc_lines,
            match_lines=match_lines,
        )

    summary = _build_master_summary(
        master,
        status=status,
        matched_row=matched_row,
        candidate_source=list(master.rows),
    )
    builder = _FindingBuilder(master, matched_row, doc_lines)
    result = MasterReconcileResult(summary=summary, notes=_skipped_sheet_notes(master))

    total = len(doc_lines)
    everything = set(range(total))
    headings = {idx: level for idx, line in enumerate(doc_lines) if (level := _heading_level(line))}
    blank = {idx for idx, line in enumerate(doc_lines) if not line.strip()}
    same_declared, foreign_declared = _identifier_declarations(match_lines, headings, master, matched_row)
    if table_lines:
        same_declared -= table_lines
        foreign_declared = {
            label: lines - table_lines for label, lines in foreign_declared.items() if lines - table_lines
        }
    target_occurrences = [occ for occ in occurrences if occ.row_index == matched_row.row_index]
    anchor_lines = {occ.line_idx for occ in target_occurrences} | same_declared | promoted_lines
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
    tables = _TableOutcome()
    if reconcilable_tables:
        # 表の住戸行は、対象レコードの範囲（識別子の不一致がない場合）にある表だけ親（物件）の帰属を確認済みとする
        tables = _reconcile_document_tables(
            reconcilable_tables,
            key_indexes,
            doc_lines,
            match_lines,
            parent=_parent_keys(master, [matched_row]),
            trusted_lines=set() if identifier_mismatch else set(scope),
            table_parents=table_parents,
        )
        scope -= table_lines
        unassigned -= table_lines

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
    _check_availability(ctx, matched_row)
    if rules:
        ctx.table = master
        _check_custom_columns(ctx, matched_row, rules)
    if identifier_mismatch:
        _downgrade_for_identifier_mismatch(builder, foreign_declared)
        # 別物件・別商品の可能性がある原稿では、正本との一致を根拠に計算チェック・BYOD-PRICE を置き換えない
        ctx.walk_spans, ctx.area_spans, ctx.price_spans = {}, {}, {}
    elif tables.matches:
        _merge_spans(ctx.price_spans, tables.price_spans)
        _merge_spans(ctx.area_spans, tables.area_spans)
        ctx.area_lines |= tables.area_lines
        ctx.price_evaluated = ctx.price_evaluated or tables.price_evaluated
    result.findings = _combine_findings(builder.findings, tables.findings)
    result.table_matches = tables.matches
    result.walk_checked_lines = ctx.walk_lines
    result.area_checked_lines = ctx.area_lines
    result.walk_checked_spans = ctx.walk_spans
    result.area_checked_spans = ctx.area_spans
    result.price_checked_spans = ctx.price_spans
    result.price_evaluated = ctx.price_evaluated
    return result


def _combine_findings(prose: list[ReviewFinding], table: list[ReviewFinding]) -> list[ReviewFinding]:
    """散文の正本突合指摘と表の行突合の指摘を結合する（表の指摘がある場合だけ `MST-001` から採番し直す）。"""
    if not table:
        return prose
    combined = [*prose, *table]
    for seq, finding in enumerate(combined, 1):
        finding.finding_id = f"MST-{seq:03d}"
    return combined


def _skipped_sheet_notes(master: ParsedMasterTable) -> list[str]:
    return [
        f"マスターのシート「{info.name}」は読み込みを省略しました（{info.note}）。"[:240]
        for info in master.sheet_infos
        if info.role == "skipped"
    ]


def _reconcile_without_unique_record(
    master: ParsedMasterTable,
    *,
    status: MasterMatchStatus,
    matched_rows: list[MasterRow],
    occurrences: list[_KeyOccurrence],
    reconcilable_tables: list[DocumentTable],
    table_lines: set[int],
    table_parents: dict[int, tuple[_ParentKeys | None, bool]],
    key_indexes: list[_MasterKeyIndex],
    doc_lines: list[str],
    match_lines: list[_MatchLine],
) -> MasterReconcileResult:
    """散文で対象レコードを 1 行に特定できない（曖昧・見つからない）原稿の突合。

    原稿の表が正本の行と一意に対応する場合は、表の行を 1 対 1 で突合する。散文の識別キーが同じ物件の複数の住戸明細行
    だけに一致する場合（明細シートだけの正本で「P-001」を明記した原稿）は、その物件を親として表の住戸行を突合し、
    `MASTER-KEY-AMBIGUOUS` を出さない。その物件の記載範囲は、別の物件の識別キー・正本にない識別子を明記した区間を
    除いて決める（別物件の見出しの下の表には置換案を出さない）。散文に複数の物件の識別キーが混在する場合は従来どおり
    `MASTER-KEY-AMBIGUOUS`（価格・面積等の散文の突合は行わない）とし、表の行突合の結果だけを併記する。
    """
    parent: _ParentKeys | None = None
    trusted_lines: set[int] = set()
    if status == "ambiguous" and reconcilable_tables:
        parent = _shared_parent_keys(master, matched_rows)
        belongs = _parent_filter(master, parent)
        if parent is not None and belongs is not None:
            rows_by_index = {row.row_index: row for row in master.rows}
            total = len(doc_lines)
            anchor_lines = {occ.line_idx for occ in occurrences if belongs(rows_by_index[occ.row_index])}
            other_lines = {occ.line_idx for occ in occurrences if not belongs(rows_by_index[occ.row_index])}
            other_lines |= _foreign_identifier_lines(match_lines, parent, table_lines)
            other_lines -= anchor_lines
            if other_lines:
                headings = {idx: level for idx, line in enumerate(doc_lines) if (level := _heading_level(line))}
                blank = {idx for idx, line in enumerate(doc_lines) if not line.strip()}
                trusted_lines = _record_scope(anchor_lines, other_lines, total, headings, blank)
            else:
                trusted_lines = set(range(total))
    tables = (
        _reconcile_document_tables(
            reconcilable_tables,
            key_indexes,
            doc_lines,
            match_lines,
            parent=parent,
            trusted_lines=trusted_lines,
            table_parents=table_parents,
        )
        if reconcilable_tables
        else _TableOutcome()
    )
    tables_matched = any(match.matched_row_count and match.attribution == "trusted" for match in tables.matches)
    builder = _FindingBuilder(master, None, doc_lines)
    if status == "ambiguous" and not (parent is not None and tables_matched):
        summary = _build_master_summary(master, status=status, matched_row=None, candidate_source=matched_rows)
        listing = " / ".join(f"行{row.row_index}（{_record_key(master, row)}）" for row in matched_rows[:10])
        builder.add(
            rule_id="MASTER-KEY-AMBIGUOUS",
            category="マスター照合（対象レコードの特定）",
            severity="medium",
            title=f"原稿に一致するマスターの行が {len(matched_rows)} 件あり対象を特定できません",
            issue=(
                f"原稿にマスターの複数の行の識別キーが含まれています（{listing}）。誤った行との照合を防ぐため、"
                "マスターの価格・面積・徒歩分数などの照合は行っていません。"
            ),
            guidance="マスターの行選択で対象レコードを指定して再審査してください（複数物件の原稿は物件ごとに案件を分けることを推奨します）。",
        )
    elif status == "not_found" and not tables_matched:
        summary = _build_master_summary(master, status=status, matched_row=None, candidate_source=list(master.rows))
        builder.add(
            rule_id="MASTER-KEY-NOT-FOUND",
            category="マスター照合（対象レコードの特定）",
            severity="medium",
            title="原稿に一致するマスターの行が見つかりません",
            issue=(
                f"マスター「{master.filename}」（{len(master.rows)} 行）の識別キー（物件ID・物件名・SKU・商品名 等）が原稿に見つかりません。"
                "マスターとの照合は行っていません。"
            ),
            guidance="原稿の物件名・商品名の表記を確認するか、マスターの行選択で対象レコードを指定して再審査してください。",
        )
    else:
        summary = _build_master_summary(
            master,
            status="matched",
            matched_row=None,
            candidate_source=matched_rows or list(master.rows),
            record_key_override=_table_record_key_text(tables),
        )
    result = MasterReconcileResult(summary=summary, notes=_skipped_sheet_notes(master))
    result.findings = _combine_findings(builder.findings, tables.findings)
    result.table_matches = tables.matches
    result.price_checked_spans = tables.price_spans
    result.area_checked_spans = tables.area_spans
    result.area_checked_lines = tables.area_lines
    result.price_evaluated = tables.price_evaluated
    return result


parse_document_tables = _parse_document_tables

__all__ = [
    "MAX_MASTER_CANDIDATE_ROWS",
    "MAX_MASTER_ROWS",
    "MAX_MASTER_SHEETS",
    "MAX_MASTER_SUMMARY_WIRE_BYTES",
    "MAX_MASTER_UPLOAD_BYTES",
    "SUPPORTED_MASTER_EXTENSIONS",
    "DocumentTable",
    "DocumentTableCell",
    "DocumentTableMatch",
    "DocumentTableRow",
    "MasterReconcileResult",
    "MasterRow",
    "MasterSheetInfo",
    "ParsedMasterTable",
    "has_pipe_delimiter",
    "is_percent_excel_cell",
    "master_cell_kind",
    "parse_document_tables",
    "parse_master_table",
    "pipe_row_cell_spans",
    "pipe_row_cells",
    "reconcile_document_with_master",
    "update_master_xlsx_cell",
    "validate_selected_row_index",
    "with_extra_key_columns",
]
