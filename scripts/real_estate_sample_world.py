"""不動産ワークベンチ・デモ用の架空データ世界（5 エンティティ）の正本定義。

`generate_workbench_samples.py`（Office / 画像 PDF サンプル）と `seed_real_estate_fabric_ontology.py`
（Fabric Lakehouse / Ontology シード）が同じ値を参照するための単一の定義元。すべて架空の会社・物件・人物で、
連絡先は `03-0000-0000` のみを使う。実在の会社・顧客・本番ホスト名は含めない。

エンティティ:
- Property（物件マスタ 5 件）／ Unit（住戸価格 50 件）／ PriceRevision（価格改定履歴 15 件）
- CompanyLicense（関与会社免許 8 件）／ PastRejection（過去差し戻し履歴 20 件）

販売図面ドラフト（Word 原本・画像マイソク PDF）に意図的に仕込む不備（`BROCHURE_DRAFT_OVERRIDES` ほか）:
- P-001 301号室の販売価格を改定前の旧価格 8,780万円のまま掲載（台帳は 2026-11-20 改定後の 8,980万円）
- P-001 704号室（第1期で成約済）を「販売中」として掲載（おとり広告）
- P-001 502号室は台帳と一致するが、2026-12-15 の販売会議で 9,480万円への改定と管理費見直しに合意済み
  （台帳反映は 2026-12-25 予定）。社内基準 第8条により自動修正せず公開保留とする検証用の矛盾
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

SELLER_COMPANY_ID = "CO-01"
SELLER_NAME = "株式会社みなとみらいレジデンス"
SELLER_HQ = "東京都千代田区丸の内"
CONTACT_PHONE = "03-0000-0000"
SQM_PER_TSUBO = Decimal("3.305785")
WALK_METERS_PER_MINUTE = 80


@dataclass(frozen=True)
class Property:
    """物件マスタ（1 物件 = 1 行。販売価格・専有面積は代表住戸の値）。"""

    property_id: str
    name: str
    price_man: int
    area_sqm: float
    station: str
    road_distance_m: int
    transaction_type: str
    license_number: str
    published_on: date
    next_update_on: date
    address: str
    property_type: str
    structure: str
    total_units: int
    delivery: str
    seller: str
    management_company: str
    representative_unit: str
    fee_rate_per_sqm: int
    reserve_rate_per_sqm: int


@dataclass(frozen=True)
class Unit:
    """住戸価格（販売価格は税込・万円、管理費・修繕積立金は月額・円）。"""

    property_id: str
    unit_no: str
    unit_type: str
    layout: str
    area_sqm: float
    price_man: int
    sales_period: str
    status: str

    @property
    def price_excl_tax_man(self) -> int:
        return _round_half_up(Decimal(self.price_man) / Decimal("1.1"))

    @property
    def management_fee_yen(self) -> int:
        return _monthly_fee(self.area_sqm, PROPERTY_BY_ID[self.property_id].fee_rate_per_sqm)

    @property
    def repair_reserve_yen(self) -> int:
        return _monthly_fee(self.area_sqm, PROPERTY_BY_ID[self.property_id].reserve_rate_per_sqm)


@dataclass(frozen=True)
class PriceRevision:
    revision_id: str
    property_id: str
    unit_no: str
    old_price_man: int
    new_price_man: int
    revised_on: date
    reason: str
    ringi_no: str
    approver: str
    ledger_status: str


@dataclass(frozen=True)
class CompanyLicense:
    company_id: str
    name: str
    role: str
    property_ids: str
    license_kind: str
    license_number: str
    expires_on: date
    head_office: str
    phone: str


@dataclass(frozen=True)
class PastRejection:
    rejection_id: str
    rejected_on: date
    property_id: str
    unit_no: str
    medium: str
    article: str
    finding: str
    before: str
    after: str
    drafter: str
    reviewer: str


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _monthly_fee(area_sqm: float, rate_per_sqm: int) -> int:
    return _round_half_up(Decimal(str(area_sqm)) * rate_per_sqm / 100) * 100


def walk_minutes(road_distance_m: int) -> int:
    """道路距離 80m = 1 分（1 分未満の端数は切り上げ）で徒歩所要時間を算出する。"""
    return -(-road_distance_m // WALK_METERS_PER_MINUTE)


def tsubo(area_sqm: float) -> Decimal:
    """1 坪 = 3.305785㎡ で坪換算し、小数第 2 位（第 3 位を四捨五入）に丸める。"""
    return (Decimal(str(area_sqm)) / SQM_PER_TSUBO).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


PROPERTIES: tuple[Property, ...] = (
    Property(
        "P-001", "パークテラス中原", 8980, 66.0, "武蔵小杉駅", 640, "売主", "国土交通大臣(3)第12345号",
        date(2026, 12, 1), date(2027, 1, 31), "神奈川県川崎市中原区小杉町3丁目", "新築分譲マンション",
        "鉄筋コンクリート造 地上15階建", 86, "2027年3月下旬", SELLER_NAME, "みなとみらいコミュニティ管理株式会社",
        "301", 280, 170,
    ),
    Property(
        "P-002", "フォレストガーデン元住吉", 7480, 70.5, "元住吉駅", 480, "媒介", "神奈川県知事(2)第23456号",
        date(2026, 11, 15), date(2027, 1, 15), "神奈川県川崎市中原区木月2丁目", "新築分譲マンション",
        "鉄筋コンクリート造 地上12階建", 64, "2027年6月下旬", "株式会社元住吉ホームズ", "元住吉ビルサービス株式会社",
        "203", 250, 160,
    ),
    Property(
        "P-003", "コートヴィラ新丸子", 6280, 58.2, "新丸子駅", 320, "代理", "国土交通大臣(1)第34567号",
        date(2026, 12, 5), date(2027, 2, 5), "神奈川県川崎市中原区新丸子町", "新築分譲マンション",
        "鉄筋コンクリート造 地上9階建", 42, "2027年9月下旬", "株式会社新丸子開発", "新丸子コミュニティサービス株式会社",
        "201", 260, 150,
    ),
    Property(
        "P-004", "日吉ヒルトップレジデンス", 9480, 78.3, "日吉駅", 1040, "売主", "国土交通大臣(3)第12345号",
        date(2026, 12, 10), date(2027, 2, 10), "神奈川県横浜市港北区日吉本町1丁目", "新築分譲マンション",
        "鉄筋コンクリート造 地上13階建", 98, "2027年11月下旬", SELLER_NAME, "みなとみらいコミュニティ管理株式会社",
        "205", 270, 180,
    ),
    Property(
        "P-005", "リバーサイドコート向河原", 5980, 55.0, "向河原駅", 560, "媒介", "神奈川県知事(4)第45678号",
        date(2026, 11, 20), date(2027, 1, 20), "神奈川県川崎市中原区下沼部", "新築分譲マンション",
        "鉄筋コンクリート造 地上8階建", 38, "2027年8月下旬", "向河原ディベロップメント株式会社", "向河原管理サービス株式会社",
        "204", 240, 150,
    ),
)
PROPERTY_BY_ID: dict[str, Property] = {item.property_id: item for item in PROPERTIES}


def _units(property_id: str, rows: tuple[tuple[str, str, str, float, int, str, str], ...]) -> tuple[Unit, ...]:
    return tuple(Unit(property_id, *row) for row in rows)


UNITS: tuple[Unit, ...] = (
    *_units(
        "P-001",
        (
            ("301", "A", "3LDK", 66.0, 8980, "第2期", "販売中"),
            ("402", "B", "3LDK", 68.4, 9180, "第2期", "販売中"),
            ("502", "C", "3LDK", 70.5, 9680, "第2期", "販売中"),
            ("601", "D", "2LDK", 58.2, 7680, "第2期", "販売中"),
            ("704", "A", "3LDK", 66.0, 7880, "第1期", "成約済"),
            ("901", "E", "3LDK", 72.1, 10280, "第2期", "販売中"),
            ("1102", "F", "4LDK", 81.5, 11880, "第2期", "販売中"),
            ("1401", "G", "4LDK", 85.0, 12980, "第2期", "販売中"),
        ),
    ),
    *_units(
        "P-002",
        (
            ("203", "A", "3LDK", 70.5, 7480, "第3期", "販売中"),
            ("208", "B", "2LDK", 56.4, 5980, "第3期", "販売中"),
            ("305", "C", "3LDK", 72.8, 7780, "第3期", "商談中"),
            ("402", "A", "3LDK", 70.5, 7680, "第2期", "成約済"),
            ("506", "D", "3LDK", 75.2, 8180, "第3期", "販売中"),
            ("601", "B", "2LDK", 56.4, 6380, "第3期", "販売中"),
            ("703", "E", "4LDK", 82.0, 9280, "第2期", "成約済"),
            ("804", "C", "3LDK", 72.8, 8380, "第3期", "販売中"),
            ("1001", "F", "4LDK", 88.6, 10480, "第3期", "申込済"),
            ("1105", "A", "3LDK", 70.5, 8680, "第3期", "販売中"),
        ),
    ),
    *_units(
        "P-003",
        (
            ("201", "A", "2LDK", 58.2, 6280, "第1期", "販売中"),
            ("205", "B", "3LDK", 65.4, 6880, "第1期", "成約済"),
            ("302", "A", "2LDK", 58.2, 6380, "第1期", "販売中"),
            ("306", "C", "1LDK", 42.6, 4680, "第1期", "販売中"),
            ("403", "B", "3LDK", 65.4, 7080, "第1期", "商談中"),
            ("501", "D", "3LDK", 70.1, 7680, "第1期", "販売中"),
            ("504", "C", "1LDK", 42.6, 4880, "第1期", "成約済"),
            ("602", "A", "2LDK", 58.2, 6680, "第1期", "販売中"),
            ("703", "B", "3LDK", 65.4, 7480, "第1期", "申込済"),
            ("801", "E", "3LDK", 72.9, 8280, "第1期", "販売中"),
        ),
    ),
    *_units(
        "P-004",
        (
            ("101", "A", "3LDK", 78.3, 8980, "第1期", "成約済"),
            ("205", "A", "3LDK", 78.3, 9480, "第2期", "販売中"),
            ("208", "B", "3LDK", 74.6, 8980, "第2期", "販売中"),
            ("303", "C", "4LDK", 86.2, 10580, "第2期", "商談中"),
            ("406", "B", "3LDK", 74.6, 9280, "第2期", "販売中"),
            ("502", "D", "2LDK", 62.4, 7680, "第2期", "販売中"),
            ("605", "A", "3LDK", 78.3, 9980, "第2期", "申込済"),
            ("701", "E", "4LDK", 92.5, 11980, "第2期", "販売中"),
            ("804", "C", "4LDK", 86.2, 11280, "第2期", "販売中"),
            ("903", "D", "2LDK", 62.4, 8280, "第1期", "成約済"),
            ("1001", "F", "4LDK", 101.3, 13980, "第2期", "販売中"),
            ("1203", "E", "4LDK", 92.5, 12480, "第2期", "販売中"),
        ),
    ),
    *_units(
        "P-005",
        (
            ("102", "A", "2LDK", 55.0, 5680, "第1期", "成約済"),
            ("204", "A", "2LDK", 55.0, 5980, "第1期", "販売中"),
            ("207", "B", "3LDK", 63.8, 6680, "第1期", "販売中"),
            ("301", "C", "1LDK", 40.2, 4380, "第1期", "商談中"),
            ("305", "B", "3LDK", 63.8, 6880, "第1期", "販売中"),
            ("402", "D", "3LDK", 68.5, 7480, "第1期", "販売中"),
            ("506", "A", "2LDK", 55.0, 6380, "第1期", "申込済"),
            ("601", "E", "3LDK", 71.0, 7980, "第1期", "販売中"),
            ("603", "C", "1LDK", 40.2, 4780, "第1期", "成約済"),
            ("705", "D", "3LDK", 68.5, 8080, "第1期", "販売中"),
        ),
    ),
)

_APPROVER_SALES = "販売推進部長 石井 浩二"
_APPROVER_BOARD = "取締役 営業本部長 森 健太郎"
PRICE_REVISIONS: tuple[PriceRevision, ...] = (
    PriceRevision("PR-001", "P-003", "201", 6480, 6280, date(2025, 12, 15), "第1期 販売状況を踏まえた価格見直し", "RG-2025-1210", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-002", "P-003", "306", 4780, 4680, date(2025, 12, 15), "第1期 販売状況を踏まえた価格見直し", "RG-2025-1210", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-003", "P-004", "1203", 12880, 12480, date(2026, 7, 10), "2026-06-18 販売会議合意の価格見直し", "RG-2026-0702", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-004", "P-004", "205", 9280, 9480, date(2026, 10, 1), "第2期 価格設定", "RG-2026-0915", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-005", "P-004", "1001", 13780, 13980, date(2026, 10, 1), "第2期 価格設定", "RG-2026-0915", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-006", "P-005", "204", 6180, 5980, date(2026, 11, 1), "売主依頼による価格改定", "RG-2026-1020", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-007", "P-005", "601", 8180, 7980, date(2026, 11, 1), "売主依頼による価格改定", "RG-2026-1020", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-008", "P-005", "705", 8280, 8080, date(2026, 11, 1), "売主依頼による価格改定", "RG-2026-1020", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-009", "P-002", "203", 7280, 7480, date(2026, 11, 10), "第3期 価格設定", "RG-2026-1031", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-010", "P-002", "506", 8080, 8180, date(2026, 11, 10), "第3期 価格設定", "RG-2026-1031", _APPROVER_SALES, "反映済"),
    PriceRevision("PR-011", "P-001", "301", 8780, 8980, date(2026, 11, 20), "第2期 価格設定（建築費上昇の反映）", "RG-2026-1108", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-012", "P-001", "402", 9080, 9180, date(2026, 11, 20), "第2期 価格設定（建築費上昇の反映）", "RG-2026-1108", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-013", "P-001", "901", 10180, 10280, date(2026, 11, 20), "第2期 価格設定（建築費上昇の反映）", "RG-2026-1108", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-014", "P-001", "1102", 11980, 11880, date(2026, 11, 20), "第2期 価格設定（北西向き住戸の見直し）", "RG-2026-1108", _APPROVER_BOARD, "反映済"),
    PriceRevision("PR-015", "P-001", "1401", 12780, 12980, date(2026, 11, 20), "第2期 価格設定（建築費上昇の反映）", "RG-2026-1108", _APPROVER_BOARD, "反映済"),
)

COMPANY_LICENSES: tuple[CompanyLicense, ...] = (
    CompanyLicense(SELLER_COMPANY_ID, SELLER_NAME, "売主", "P-001, P-004", "宅地建物取引業", "国土交通大臣(3)第12345号", date(2029, 3, 31), SELLER_HQ, CONTACT_PHONE),
    CompanyLicense("CO-02", "株式会社港北ハウジング", "媒介", "P-002", "宅地建物取引業", "神奈川県知事(2)第23456号", date(2027, 8, 14), "神奈川県横浜市港北区", CONTACT_PHONE),
    CompanyLicense("CO-03", "新丸子販売パートナーズ株式会社", "販売代理", "P-003", "宅地建物取引業", "国土交通大臣(1)第34567号", date(2028, 5, 31), "東京都港区", CONTACT_PHONE),
    CompanyLicense("CO-04", "株式会社向河原リアルティ", "媒介", "P-005", "宅地建物取引業", "神奈川県知事(4)第45678号", date(2026, 12, 26), "神奈川県川崎市中原区", CONTACT_PHONE),
    CompanyLicense("CO-05", "株式会社元住吉ホームズ", "売主", "P-002", "宅地建物取引業", "国土交通大臣(2)第27777号", date(2028, 11, 30), "東京都渋谷区", CONTACT_PHONE),
    CompanyLicense("CO-06", "株式会社新丸子開発", "売主", "P-003", "宅地建物取引業", "神奈川県知事(5)第18888号", date(2027, 3, 31), "神奈川県川崎市中原区", CONTACT_PHONE),
    CompanyLicense("CO-07", "向河原ディベロップメント株式会社", "売主", "P-005", "宅地建物取引業", "国土交通大臣(1)第39999号", date(2030, 1, 15), "東京都品川区", CONTACT_PHONE),
    CompanyLicense("CO-08", "みなとみらいコミュニティ管理株式会社", "管理会社", "P-001, P-004", "マンション管理業", "国土交通大臣(2)第033333号", date(2028, 9, 30), SELLER_HQ, CONTACT_PHONE),
)

_DRAFTERS = ("中村 彩（販売推進部）", "小林 拓也（販売推進部）", "加藤 真由（販売推進部）", "吉田 翔（販売推進部）")
_REVIEWERS = ("山口 誠（広告審査担当）", "松本 由紀（広告審査担当）")
PAST_REJECTIONS: tuple[PastRejection, ...] = (
    PastRejection("RJ-001", date(2025, 9, 17), "P-004", "", "物件サイト", "第1条", "合理的根拠のない特定用語「最高級」",
                  "日吉の丘に佇む最高級レジデンス", "日吉の丘に佇む、全邸南東向きのレジデンス", _DRAFTERS[0], _REVIEWERS[0]),
    PastRejection("RJ-002", date(2025, 10, 22), "P-003", "205", "ポータルサイト", "第2条", "成約済み住戸（2025-10-15 成約）を販売中として掲載継続",
                  "205号室 3LDK 6,880万円 販売中", "205号室を住戸一覧から削除（成約後 2 営業日以内に取下げ）", _DRAFTERS[1], _REVIEWERS[1]),
    PastRejection("RJ-003", date(2025, 12, 3), "P-003", "201", "折込チラシ", "第3条", "稟議承認前の改定価格を先行掲載（稟議番号なし）",
                  "201号室 価格改定 6,280万円", "稟議 RG-2025-1210 承認・台帳反映（2025-12-15）後に 6,280万円で掲載", _DRAFTERS[2], _REVIEWERS[0]),
    PastRejection("RJ-004", date(2026, 1, 14), "P-004", "", "販売図面", "第4条", "徒歩所要時間を直線距離で算出（道路距離 1,040m は 13 分）",
                  "「日吉」駅 徒歩10分", "「日吉」駅 徒歩13分（道路距離1,040m）", _DRAFTERS[3], _REVIEWERS[1]),
    PastRejection("RJ-005", date(2026, 2, 4), "P-002", "", "販売図面", "第5条", "媒介会社の免許番号に更新回数（括弧書き）が欠落",
                  "神奈川県知事第23456号", "取引態様: 媒介／神奈川県知事(2)第23456号", _DRAFTERS[0], _REVIEWERS[0]),
    PastRejection("RJ-006", date(2026, 2, 18), "P-001", "", "物件サイト（ティザー）", "第6条", "将来の資産価値の上昇を断定",
                  "再開発で資産価値の上昇が確実なエリア", "再開発が進む武蔵小杉エリア（将来の資産価値を保証するものではありません）", _DRAFTERS[1], _REVIEWERS[1]),
    PastRejection("RJ-007", date(2026, 3, 11), "P-001", "", "折込チラシ", "第1条", "特定用語「厳選」「格安」の使用",
                  "厳選された格安プラン", "第1期 2LDK〜4LDK 全12邸", _DRAFTERS[2], _REVIEWERS[0]),
    PastRejection("RJ-008", date(2026, 11, 5), "P-005", "204", "ポータルサイト", "第3条", "旧価格の公表期間が 2 か月未満の二重価格表示",
                  "6,180万円→5,980万円 200万円値下げ！", "5,980万円（税込）のみ表示（旧価格の併記を削除）", _DRAFTERS[3], _REVIEWERS[1]),
    PastRejection("RJ-009", date(2026, 4, 22), "P-003", "", "販売図面", "第7条", "修繕積立金（月額）の記載漏れ",
                  "管理費: 月額11,100円〜19,000円", "管理費: 月額11,100円〜19,000円／修繕積立金: 月額6,400円〜10,900円", _DRAFTERS[0], _REVIEWERS[0]),
    PastRejection("RJ-010", date(2026, 5, 13), "P-004", "101", "ポータルサイト", "第2条", "成約済み住戸を次回更新予定日を過ぎて掲載継続",
                  "101号室 3LDK 8,980万円 販売中", "101号室を掲載から削除し、情報公開日・次回更新予定日を更新", _DRAFTERS[1], _REVIEWERS[1]),
    PastRejection("RJ-011", date(2026, 5, 27), "P-005", "", "販売図面", "第5条", "取引態様の記載漏れと免許番号の仮表記",
                  "宅地建物取引業 免許番号: TBD", "取引態様: 媒介／宅地建物取引業 免許番号: 神奈川県知事(4)第45678号", _DRAFTERS[2], _REVIEWERS[0]),
    PastRejection("RJ-012", date(2026, 6, 10), "P-002", "", "物件サイト", "第6条", "「将来も損をしない」資産形成の断定的訴求",
                  "将来も損をしない、賢い資産形成を", "暮らしやすさで選ぶ、駅徒歩6分の住まい", _DRAFTERS[3], _REVIEWERS[1]),
    PastRejection("RJ-013", date(2026, 6, 24), "P-005", "", "折込チラシ", "第1条", "特定用語「日本一」の使用",
                  "日本一の眺望を誇るリバーサイドレジデンス", "多摩川を望むリバーサイドレジデンス（眺望は住戸により異なります）", _DRAFTERS[0], _REVIEWERS[0]),
    PastRejection("RJ-014", date(2026, 7, 8), "P-004", "1203", "ポータルサイト", "第8条",
                  "2026-06-18 販売会議で合意した価格改定を台帳反映前に先行掲載",
                  "1203号室 4LDK 12,480万円", "公開保留 → 稟議 RG-2026-0702 承認・台帳反映（2026-07-10）後に再審査して掲載", _DRAFTERS[1], _REVIEWERS[1]),
    PastRejection("RJ-015", date(2026, 7, 22), "P-001", "", "物件サイト", "第9条", "外観完成予想図の注記漏れ",
                  "（外観完成予想図）", "※掲載の外観完成予想図は計画段階の図面を基に描き起こしたもので、実際とは異なります。", _DRAFTERS[2], _REVIEWERS[0]),
    PastRejection("RJ-016", date(2026, 8, 19), "P-002", "402", "販売図面", "第2条", "成約済み住戸を価格表に「販売中」で掲載",
                  "402号室 3LDK 7,680万円 販売中", "402号室を価格表から削除", _DRAFTERS[3], _REVIEWERS[1]),
    PastRejection("RJ-017", date(2026, 9, 9), "P-003", "", "販売図面", "第4条", "坪換算の誤り（58.2㎡ は約17.61坪）",
                  "専有面積 58.2㎡（約18.5坪）", "専有面積 58.2㎡（約17.61坪）", _DRAFTERS[0], _REVIEWERS[0]),
    PastRejection("RJ-018", date(2026, 9, 30), "P-004", "", "Web 広告バナー", "第6条", "値上がりの断定と契約を急がせる表現",
                  "次期は値上がり確実。今が買い時", "第2期 販売中（次期の販売価格は未定です）", _DRAFTERS[1], _REVIEWERS[1]),
    PastRejection("RJ-019", date(2026, 10, 21), "P-005", "", "折込チラシ", "第9条", "ローン返済例の前提条件（借入額・金利・返済期間等）の記載漏れ",
                  "月々12万円台から",
                  "月々121,300円（借入額4,500万円／変動金利 年0.725%（2026年10月適用）／35年返済／頭金なし／ボーナス払いなし）",
                  _DRAFTERS[2], _REVIEWERS[0]),
    PastRejection("RJ-020", date(2026, 11, 11), "P-001", "", "ティザー広告", "第7条", "情報公開日・次回更新予定日の記載漏れ",
                  "第2期 近日販売開始", "情報公開日: 2026年12月1日／次回更新予定日: 2027年1月31日", _DRAFTERS[3], _REVIEWERS[1]),
)

# 販売図面ドラフト（P-001 第2期）の住戸一覧に意図的に仕込む不備（住戸番号 → 上書きする項目）
BROCHURE_PROPERTY_ID = "P-001"
BROCHURE_DRAFT_OVERRIDES: dict[str, dict[str, object]] = {
    "301": {"price_man": 8780},
    "704": {"status": "販売中"},
}


def brochure_units() -> tuple[Unit, ...]:
    """販売図面ドラフトの住戸一覧（台帳の P-001 住戸に意図的な不備を上書きした値）。"""
    rows: list[Unit] = []
    for unit in UNITS:
        if unit.property_id != BROCHURE_PROPERTY_ID:
            continue
        overrides = BROCHURE_DRAFT_OVERRIDES.get(unit.unit_no, {})
        rows.append(Unit(**{**unit.__dict__, **overrides}))
    return tuple(rows)


def validate_sample_world() -> None:
    """エンティティ間の参照整合（代表住戸・価格改定・会社・差し戻し事例）を検証し、不整合なら ValueError。"""
    unit_index = {(unit.property_id, unit.unit_no): unit for unit in UNITS}
    if len(UNITS) != 50 or len(unit_index) != len(UNITS):
        raise ValueError("住戸価格は重複のない 50 住戸である必要があります")
    for item in PROPERTIES:
        representative = unit_index.get((item.property_id, item.representative_unit))
        if representative is None or (representative.price_man, representative.area_sqm) != (item.price_man, item.area_sqm):
            raise ValueError(f"{item.property_id} の代表住戸が物件マスタの販売価格・専有面積と一致しません")
    for revision in PRICE_REVISIONS:
        unit = unit_index.get((revision.property_id, revision.unit_no))
        if unit is None or unit.price_man != revision.new_price_man:
            raise ValueError(f"{revision.revision_id} の改定後価格が住戸価格台帳と一致しません")
    licenses = {company.license_number for company in COMPANY_LICENSES}
    if any(item.license_number not in licenses for item in PROPERTIES):
        raise ValueError("物件マスタの免許番号が関与会社免許にありません")
    if len(PRICE_REVISIONS) != 15 or len(COMPANY_LICENSES) != 8 or len(PAST_REJECTIONS) != 20:
        raise ValueError("価格改定 15 件・関与会社 8 社・差し戻し事例 20 件である必要があります")
    for rejection in PAST_REJECTIONS:
        if rejection.property_id not in PROPERTY_BY_ID:
            raise ValueError(f"{rejection.rejection_id} の物件ID が物件マスタにありません")
        if rejection.unit_no and (rejection.property_id, rejection.unit_no) not in unit_index:
            raise ValueError(f"{rejection.rejection_id} の住戸番号が住戸価格台帳にありません")
