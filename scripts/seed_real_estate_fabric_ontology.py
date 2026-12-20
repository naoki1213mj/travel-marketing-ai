"""不動産広告審査デモの架空データ世界（5 エンティティ）を Fabric Lakehouse / Ontology 用のシードとして出力する。

出力（`--output-dir`、既定 `data/fabric_seed/real_estate/`）:
- csv/re_*.csv          : Lakehouse の Files へアップロードして「テーブルに読み込む」できる UTF-8 CSV（列名は Delta 互換の英字）
- lakehouse_seed.sql    : Fabric ノートブック（Spark SQL）で実行する DDL（`CREATE TABLE IF NOT EXISTS ... USING DELTA`）と
                          再実行しても結果が変わらない投入文（`INSERT OVERWRITE`）
- ontology.json         : Ontology のエンティティ型（Property / Unit / PriceRevision / CompanyLicense / PastRejection）・
                          キー・表示名・テーブルへのバインド、およびリレーション型の定義

値の正本は `scripts/real_estate_sample_world.py`（Office / 画像 PDF サンプルと同一）。すべて架空の会社・物件・人物で、
Azure / Fabric への接続は行わない（ファイルを書き出すだけ）。

審査ワークベンチの Fabric IQ（ライブ正本）として使う場合は `WORKBENCH_FABRIC_MASTER_TABLE=re_property`・
`WORKBENCH_FABRIC_MASTER_DETAIL_TABLES=re_unit` を設定する。英語の物理列名は `src/fabric_master_columns.py` の対応表で
単位付きの列見出し（`price_man` → `販売価格(万円)` 等）へ変換されるため、出力前に `validate_master_column_mapping` で
物件・住戸テーブルの全列の表示名が対応表と一致することを検証する（単位の食い違いによる誤突合を防ぐ）。

使い方:
    uv run python scripts/seed_real_estate_fabric_ontology.py
    uv run python scripts/seed_real_estate_fabric_ontology.py --output-dir out/re_seed --schema dbo
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.real_estate_sample_world import (  # noqa: E402
    COMPANY_LICENSES,
    PAST_REJECTIONS,
    PRICE_REVISIONS,
    PROPERTIES,
    UNITS,
    validate_sample_world,
)
from src.fabric_master_columns import (  # noqa: E402
    FABRIC_MASTER_DETAIL_TABLES,
    FABRIC_MASTER_PRIMARY_TABLE,
    fabric_column_mapping,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "fabric_seed" / "real_estate"
ONTOLOGY_NAME = "RealEstateAdvertisingReview"
_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True)
class Column:
    name: str
    sql_type: str
    display_name: str
    nullable: bool = False


@dataclass(frozen=True)
class Table:
    """Delta テーブル 1 つ分の定義と行データ。"""

    name: str
    description: str
    columns: tuple[Column, ...]
    rows: tuple[tuple[object, ...], ...]


def _company_links() -> tuple[tuple[object, ...], ...]:
    """関与会社（`property_ids` のカンマ区切り）を物件 × 会社の関係行へ正規化する。"""
    return tuple(
        (property_id.strip(), company.company_id, company.role)
        for company in COMPANY_LICENSES
        for property_id in company.property_ids.split(",")
        if property_id.strip()
    )


def build_tables() -> tuple[Table, ...]:
    """5 エンティティのテーブルと、多対多の関係（物件 × 関与会社）テーブルを返す。"""
    advertiser_by_license = {company.license_number: company.company_id for company in COMPANY_LICENSES}
    return (
        Table(
            "re_property",
            "物件マスタ（1 物件 = 1 行。販売価格・専有面積は代表住戸の値）",
            (
                Column("property_id", "STRING", "物件ID"),
                Column("name", "STRING", "物件名"),
                Column("price_man", "INT", "販売価格(万円)"),
                Column("area_sqm", "DECIMAL(6,1)", "専有面積(㎡)"),
                Column("station", "STRING", "最寄駅"),
                Column("road_distance_m", "INT", "道路距離(m)"),
                Column("transaction_type", "STRING", "取引態様"),
                Column("license_number", "STRING", "免許番号"),
                Column("advertiser_company_id", "STRING", "広告主の会社ID"),
                Column("published_on", "DATE", "情報公開日"),
                Column("next_update_on", "DATE", "次回更新予定日"),
                Column("representative_unit", "STRING", "代表住戸"),
                Column("address", "STRING", "所在地"),
                Column("property_type", "STRING", "物件種別"),
                Column("structure", "STRING", "構造・規模"),
                Column("total_units", "INT", "総戸数"),
                Column("delivery", "STRING", "引渡予定"),
                Column("seller", "STRING", "売主"),
                Column("management_company", "STRING", "管理会社"),
            ),
            tuple(
                (item.property_id, item.name, item.price_man, item.area_sqm, item.station, item.road_distance_m,
                 item.transaction_type, item.license_number, advertiser_by_license[item.license_number],
                 item.published_on, item.next_update_on, item.representative_unit, item.address, item.property_type,
                 item.structure, item.total_units, item.delivery, item.seller, item.management_company)
                for item in PROPERTIES
            ),
        ),
        Table(
            "re_unit",
            "住戸価格（販売価格は税込・万円、管理費・修繕積立金は月額・円）",
            (
                Column("unit_key", "STRING", "住戸キー"),
                Column("property_id", "STRING", "物件ID"),
                Column("unit_no", "STRING", "住戸番号"),
                Column("unit_type", "STRING", "タイプ"),
                Column("layout", "STRING", "間取り"),
                Column("area_sqm", "DECIMAL(6,1)", "専有面積(㎡)"),
                Column("price_man", "INT", "販売価格(万円)"),
                Column("price_excl_tax_man", "INT", "税抜価格(万円)"),
                Column("management_fee_yen", "INT", "管理費(円)"),
                Column("repair_reserve_yen", "INT", "修繕積立金(円)"),
                Column("sales_period", "STRING", "販売期"),
                Column("status", "STRING", "販売状況"),
            ),
            tuple(
                (f"{unit.property_id}-{unit.unit_no}", unit.property_id, unit.unit_no, unit.unit_type, unit.layout,
                 unit.area_sqm, unit.price_man, unit.price_excl_tax_man, unit.management_fee_yen,
                 unit.repair_reserve_yen, unit.sales_period, unit.status)
                for unit in UNITS
            ),
        ),
        Table(
            "re_price_revision",
            "価格改定履歴（稟議番号付き。台帳反映済みの改定だけを有効とする）",
            (
                Column("revision_id", "STRING", "改定ID"),
                Column("unit_key", "STRING", "住戸キー"),
                Column("property_id", "STRING", "物件ID"),
                Column("unit_no", "STRING", "住戸番号"),
                Column("old_price_man", "INT", "旧価格(万円)"),
                Column("new_price_man", "INT", "新価格(万円)"),
                Column("revised_on", "DATE", "改定日"),
                Column("reason", "STRING", "改定理由"),
                Column("ringi_no", "STRING", "稟議番号"),
                Column("approver", "STRING", "承認者"),
                Column("ledger_status", "STRING", "台帳反映"),
            ),
            tuple(
                (rev.revision_id, f"{rev.property_id}-{rev.unit_no}", rev.property_id, rev.unit_no, rev.old_price_man,
                 rev.new_price_man, rev.revised_on, rev.reason, rev.ringi_no, rev.approver, rev.ledger_status)
                for rev in PRICE_REVISIONS
            ),
        ),
        Table(
            "re_company_license",
            "関与会社免許（宅地建物取引業・マンション管理業の免許／登録と有効期限）",
            (
                Column("company_id", "STRING", "会社ID"),
                Column("name", "STRING", "会社名"),
                Column("role", "STRING", "役割"),
                Column("property_ids", "STRING", "対象物件ID"),
                Column("license_kind", "STRING", "免許・登録種別"),
                Column("license_number", "STRING", "免許番号"),
                Column("expires_on", "DATE", "有効期限"),
                Column("head_office", "STRING", "本店所在地"),
                Column("phone", "STRING", "電話番号"),
            ),
            tuple(
                (company.company_id, company.name, company.role, company.property_ids, company.license_kind,
                 company.license_number, company.expires_on, company.head_office, company.phone)
                for company in COMPANY_LICENSES
            ),
        ),
        Table(
            "re_past_rejection",
            "過去差し戻し履歴（広告表示社内基準の条項と是正前後）",
            (
                Column("rejection_id", "STRING", "差戻ID"),
                Column("rejected_on", "DATE", "差戻日"),
                Column("property_id", "STRING", "物件ID"),
                Column("unit_key", "STRING", "住戸キー", nullable=True),
                Column("unit_no", "STRING", "住戸番号", nullable=True),
                Column("medium", "STRING", "媒体"),
                Column("article", "STRING", "条項"),
                Column("finding", "STRING", "指摘内容"),
                Column("before_text", "STRING", "是正前"),
                Column("after_text", "STRING", "是正後"),
                Column("drafter", "STRING", "起案者"),
                Column("reviewer", "STRING", "審査者"),
            ),
            tuple(
                (case.rejection_id, case.rejected_on, case.property_id,
                 f"{case.property_id}-{case.unit_no}" if case.unit_no else None, case.unit_no or None, case.medium,
                 case.article, case.finding, case.before, case.after, case.drafter, case.reviewer)
                for case in PAST_REJECTIONS
            ),
        ),
        Table(
            "re_property_company",
            "物件 × 関与会社の関係（売主・販売代理・媒介・管理会社）",
            (
                Column("property_id", "STRING", "物件ID"),
                Column("company_id", "STRING", "会社ID"),
                Column("role", "STRING", "役割"),
            ),
            _company_links(),
        ),
    )


def validate_master_column_mapping(tables: tuple[Table, ...]) -> None:
    """正本突合に使う物件・住戸テーブルの全列が、ワークベンチの列見出しの対応表に表示名どおり登録されているか検証する。

    対応表にない列・表示名（単位を含む）が食い違う列があると、Fabric IQ の正本突合で単位を失い（`8980` 万円を
    `8,980円` と誤認する等）誤った置換案を出すため ValueError で出力を止める。対応表で意図的に読み込まない列
    （会社 ID・住戸キー）は検証対象外。
    """
    by_name = {table.name: table for table in tables}
    for table_name in (FABRIC_MASTER_PRIMARY_TABLE, *FABRIC_MASTER_DETAIL_TABLES):
        for column in by_name[table_name].columns:
            mapped, header = fabric_column_mapping(table_name, column.name)
            if not mapped:
                raise ValueError(f"{table_name}.{column.name} が正本突合の列見出しの対応表（src/fabric_master_columns.py）にありません")
            if header is not None and header != column.display_name:
                raise ValueError(
                    f"{table_name}.{column.name} の表示名「{column.display_name}」が正本突合の列見出し「{header}」と一致しません"
                )


ENTITY_TYPES = (
    ("Property", "物件", "re_property", ("property_id",), "name"),
    ("Unit", "住戸", "re_unit", ("unit_key",), "unit_key"),
    ("PriceRevision", "価格改定", "re_price_revision", ("revision_id",), "revision_id"),
    ("CompanyLicense", "関与会社免許", "re_company_license", ("company_id",), "name"),
    ("PastRejection", "過去差し戻し事例", "re_past_rejection", ("rejection_id",), "rejection_id"),
)
# (名前, 表示名, 元, 先, 多重度, バインドするテーブル, 元エンティティのキーに対応する列, 先エンティティのキーに対応する列)
RELATIONSHIP_TYPES = (
    ("hasUnit", "住戸を持つ", "Property", "Unit", "one-to-many", "re_unit", ("property_id",), ("unit_key",)),
    ("hasPriceRevision", "価格改定がある", "Unit", "PriceRevision", "one-to-many", "re_price_revision",
     ("unit_key",), ("revision_id",)),
    ("involvesCompany", "関与会社", "Property", "CompanyLicense", "many-to-many", "re_property_company",
     ("property_id",), ("company_id",)),
    ("advertisedUnderLicense", "広告主の免許", "Property", "CompanyLicense", "many-to-one", "re_property",
     ("property_id",), ("advertiser_company_id",)),
    ("hasPastRejection", "差し戻し事例がある", "Property", "PastRejection", "one-to-many", "re_past_rejection",
     ("property_id",), ("rejection_id",)),
    ("rejectionConcernsUnit", "対象住戸", "PastRejection", "Unit", "many-to-one", "re_past_rejection",
     ("rejection_id",), ("unit_key",)),
)


def _csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _sql_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _sql_literal(value: object, sql_type: str) -> str:
    if value is None:
        return "NULL"
    if sql_type == "DATE":
        return f"DATE'{value.isoformat()}'" if isinstance(value, date) else "NULL"
    if sql_type == "INT" or sql_type.startswith("DECIMAL"):
        return str(value)
    return _sql_string(str(value))


def render_csv(table: Table) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([column.name for column in table.columns])
    for row in table.rows:
        writer.writerow([_csv_value(value) for value in row])
    return buf.getvalue()


def render_lakehouse_sql(tables: tuple[Table, ...], schema: str) -> str:
    """Spark SQL の DDL と投入文（`INSERT OVERWRITE` のため再実行しても同じ結果になる）を返す。"""
    lines = [
        "-- 不動産広告審査デモ（架空データ）: 5 エンティティ + 物件 × 関与会社の関係テーブル",
        "-- scripts/seed_real_estate_fabric_ontology.py で生成。Fabric ノートブック（Spark SQL）で実行する。",
        "",
    ]
    for table in tables:
        qualified = f"{schema}.{table.name}"
        column_lines = ",\n".join(
            f"  {column.name} {column.sql_type}{'' if column.nullable else ' NOT NULL'} COMMENT {_sql_string(column.display_name)}"
            for column in table.columns
        )
        lines.append(
            f"CREATE TABLE IF NOT EXISTS {qualified} (\n{column_lines}\n) USING DELTA COMMENT {_sql_string(table.description)};"
        )
        values = ",\n".join(
            "  (" + ", ".join(_sql_literal(value, column.sql_type) for value, column in zip(row, table.columns, strict=True)) + ")"
            for row in table.rows
        )
        lines.append(f"INSERT OVERWRITE {qualified} VALUES\n{values};")
        lines.append("")
    return "\n".join(lines)


def build_ontology(tables: tuple[Table, ...], schema: str) -> dict[str, object]:
    """エンティティ型・キー・表示名・テーブルのバインドと、リレーション型の定義を返す。"""
    by_name = {table.name: table for table in tables}
    entity_types = [
        {
            "name": name,
            "displayName": display_name,
            "description": by_name[table_name].description,
            "binding": {"table": f"{schema}.{table_name}"},
            "keys": list(keys),
            "displayProperty": display_property,
            "properties": [
                {"name": column.name, "dataType": column.sql_type, "displayName": column.display_name, "nullable": column.nullable}
                for column in by_name[table_name].columns
            ],
        }
        for name, display_name, table_name, keys, display_property in ENTITY_TYPES
    ]
    relationship_types = [
        {
            "name": name,
            "displayName": display_name,
            "source": source,
            "target": target,
            "cardinality": cardinality,
            "binding": {
                "table": f"{schema}.{table_name}",
                "sourceKeyColumns": list(source_keys),
                "targetKeyColumns": list(target_keys),
            },
        }
        for name, display_name, source, target, cardinality, table_name, source_keys, target_keys in RELATIONSHIP_TYPES
    ]
    return {
        "ontology": ONTOLOGY_NAME,
        "version": "1.0.0",
        "description": "架空の不動産デベロッパー（株式会社みなとみらいレジデンス）の広告審査用データ世界。実在の会社・物件・人物とは関係ありません。",
        "entityTypes": entity_types,
        "relationshipTypes": relationship_types,
    }


def write_seed(output_dir: Path, schema: str) -> list[Path]:
    """CSV・Spark SQL・Ontology 定義を書き出し、書き出したファイルのパスを返す。"""
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"スキーマ名が不正です: {schema!r}")
    validate_sample_world()
    tables = build_tables()
    validate_master_column_mapping(tables)
    written: list[Path] = []
    csv_dir = output_dir / "csv"
    csv_dir.mkdir(parents=True, exist_ok=True)
    for table in tables:
        path = csv_dir / f"{table.name}.csv"
        path.write_text(render_csv(table), encoding="utf-8", newline="")
        written.append(path)
    sql_path = output_dir / "lakehouse_seed.sql"
    sql_path.write_text(render_lakehouse_sql(tables, schema), encoding="utf-8", newline="\n")
    written.append(sql_path)
    ontology_path = output_dir / "ontology.json"
    ontology_path.write_text(json.dumps(build_ontology(tables, schema), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    written.append(ontology_path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="出力先ディレクトリ")
    parser.add_argument("--schema", default="dbo", help="Lakehouse のスキーマ名（既定: dbo）")
    args = parser.parse_args(argv)
    for path in write_seed(args.output_dir, args.schema):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
