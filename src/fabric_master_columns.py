"""Fabric Lakehouse の正本テーブル（英語の物理列名）と正本突合エンジンの列見出し（日本語・単位付き）の対応表。

正本突合エンジン（`src.workbench_master_reconcile`）は列見出しの日本語名と括弧書きの単位（`販売価格(万円)`・
`管理費(円)`・`専有面積(㎡)`・`道路距離(m)`）で列の種類と単位を判定する。Fabric のテーブルは Delta 互換の英語の
物理列名（`price_man` 等）のため、そのまま読み込むと単位を失い、`8980`（万円）を `8,980円` と誤って突合してしまう。
ここで物理列名を明示的に列見出しへ対応付け、Fabric シード（`scripts/seed_real_estate_fabric_ontology.py`）の表示名と
完全に一致させる（シード側はこの対応表で表示名を検証する）。

対応表にない英語の物理列名は自動判定しない（`company_id` の `id` を識別キー列と誤認しないよう、種類を判定できて
しまう列名は読み込まない）。日本語の列名（Fabric 側で表示名を列名にしている場合）はそのまま使う。
"""

from __future__ import annotations

# 物理列名（小文字）→ 列見出し。None は意図的に読み込まない列（物件・住戸の識別キーではない ID 等）
FABRIC_COLUMN_HEADERS: dict[str, str | None] = {
    "property_id": "物件ID",
    "property_name": "物件名",
    "unit_no": "住戸番号",
    "unit_number": "住戸番号",
    "room_no": "住戸番号",
    "unit_type": "タイプ",
    "layout": "間取り",
    "floor": "階",
    "area_sqm": "専有面積(㎡)",
    "price_man": "販売価格(万円)",
    "price_excl_tax_man": "税抜価格(万円)",
    "management_fee_yen": "管理費(円)",
    "repair_reserve_yen": "修繕積立金(円)",
    "status": "販売状況",
    "availability_status": "販売状況",
    "sales_status": "販売状況",
    "sales_period": "販売期",
    "station": "最寄駅",
    "nearest_station": "最寄駅",
    "road_distance_m": "道路距離(m)",
    "walk_minutes": "徒歩分数",
    "transaction_type": "取引態様",
    "license_no": "免許番号",
    "license_number": "免許番号",
    "published_on": "情報公開日",
    "published_date": "情報公開日",
    "next_update_on": "次回更新予定日",
    "next_update_date": "次回更新予定日",
    "representative_unit": "代表住戸",
    "address": "所在地",
    "property_type": "物件種別",
    "structure": "構造・規模",
    "total_units": "総戸数",
    "delivery": "引渡予定",
    "seller": "売主",
    "management_company": "管理会社",
    # 会社 ID・住戸キー（物件ID-住戸番号）は物件・住戸の識別キー列として扱わない（親子の帰属判定を壊さない）
    "advertiser_company_id": None,
    "unit_key": None,
}
# テーブル固有の対応（汎用の `name` は物件テーブルでだけ物件名）
FABRIC_TABLE_COLUMN_HEADERS: dict[str, dict[str, str | None]] = {
    "re_property": {"name": "物件名"},
}
# 正本突合に使う Fabric シードのテーブル（主テーブル + 住戸明細）
FABRIC_MASTER_PRIMARY_TABLE = "re_property"
FABRIC_MASTER_DETAIL_TABLES: tuple[str, ...] = ("re_unit",)


def fabric_column_mapping(table_name: str, column: str) -> tuple[bool, str | None]:
    """物理列名の対応（対応表にあるか, 列見出し）を返す。対応表にあり列見出しが None の列は読み込まない。"""
    table_key = (table_name or "").strip().lower().rsplit(".", 1)[-1]
    column_key = (column or "").strip().lower()
    overrides = FABRIC_TABLE_COLUMN_HEADERS.get(table_key, {})
    if column_key in overrides:
        return True, overrides[column_key]
    if column_key in FABRIC_COLUMN_HEADERS:
        return True, FABRIC_COLUMN_HEADERS[column_key]
    return False, None


__all__ = [
    "FABRIC_COLUMN_HEADERS",
    "FABRIC_MASTER_DETAIL_TABLES",
    "FABRIC_MASTER_PRIMARY_TABLE",
    "FABRIC_TABLE_COLUMN_HEADERS",
    "fabric_column_mapping",
]
