"""業種・業務別 Domain Pack の Pydantic スキーマ定義。"""

from __future__ import annotations

import re
import string
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PackTier = Literal["primary", "template", "custom"]

# 実務対応の重点パック（日常 UI の既定・先頭グループ）。その他の内蔵 Pack は業種テンプレート扱い。
PRIMARY_DOMAIN_PACK_IDS: frozenset[str] = frozenset({"real_estate", "legal_regulatory"})


class DomainRule(BaseModel):
    """正規表現ベースの決定的検査ルール（誤表現・根拠不足・矛盾検出）。"""

    rule_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=64)
    severity: Literal["high", "medium", "low"]
    title: str = Field(..., min_length=1, max_length=120)
    pattern: str = Field(..., min_length=1, max_length=400)
    issue_template: str = Field(..., min_length=1, max_length=500)
    citation: str = Field(..., min_length=1, max_length=200)
    suggested_replacement: str | None = Field(default=None, max_length=200)
    suggested_guidance: str = Field(..., min_length=1, max_length=400)
    requires_evidence: bool = Field(default=False)

    @field_validator("pattern")
    @classmethod
    def _validate_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"不正な正規表現パターンです: {exc}") from exc
        return value

    @field_validator("issue_template")
    @classmethod
    def _validate_issue_template(cls, value: str) -> str:
        try:
            fields = [fname for _, fname, _, _ in string.Formatter().parse(value) if fname is not None]
        except ValueError as exc:
            raise ValueError(f"issue_template の書式が不正です: {exc}") from exc
        unknown = [f for f in fields if f != "match"]
        if unknown:
            raise ValueError(f"issue_template で使用できるプレースホルダーは {{match}} のみです: {unknown}")
        try:
            value.format(match="sample")
        except (KeyError, ValueError, IndexError) as exc:
            raise ValueError(f"issue_template の展開に失敗しました: {exc}") from exc
        return value


class RequiredItemRule(BaseModel):
    """人が確認すべき必須記載・前提条件チェックルール。

    - `required_groups`: 項目ごとのキーワード群（いずれか 1 語の部分一致で記載ありとみなす）
    - `required_group_patterns`: 項目ごとの正規表現（`re.search` で文脈付きの記載構造を確認する）。
      同じ項目名が両方にある場合は正規表現を優先し、単語の偶然一致（「道路距離」の「道」等）で通過させない。
    """

    rule_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=64)
    severity: Literal["high", "medium", "low"]
    title: str = Field(..., min_length=1, max_length=120)
    any_keywords: list[str] = Field(..., min_length=1)
    required_groups: dict[str, list[str]] = Field(default_factory=dict)
    required_group_patterns: dict[str, str] = Field(default_factory=dict)
    issue: str = Field(..., min_length=1, max_length=500)
    citation: str = Field(..., min_length=1, max_length=200)
    suggested_addition: str = Field(..., min_length=1, max_length=400)

    @field_validator("required_group_patterns")
    @classmethod
    def _validate_group_patterns(cls, value: dict[str, str]) -> dict[str, str]:
        for label, pattern in value.items():
            if not label.strip() or not pattern or len(pattern) > 400:
                raise ValueError(f"required_group_patterns の項目「{label}」の定義が不正です（空または 400 文字超）。")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"required_group_patterns の項目「{label}」の正規表現が不正です: {exc}") from exc
        return value

    def group_labels(self) -> list[str]:
        """記載確認する項目名を定義順（キーワード群 → 正規表現のみの項目）で返す。"""
        labels = list(self.required_groups)
        labels.extend(label for label in self.required_group_patterns if label not in self.required_groups)
        return labels

    def missing_group_labels(self, document: str) -> list[str]:
        """文書内で記載を確認できなかった項目名を返す（正規表現定義がある項目は正規表現で判定）。"""
        missing: list[str] = []
        for label in self.group_labels():
            pattern = self.required_group_patterns.get(label)
            if pattern is not None:
                present = re.search(pattern, document) is not None
            else:
                present = any(kw in document for kw in self.required_groups.get(label, []))
            if not present:
                missing.append(label)
        return missing


class DomainPack(BaseModel):
    """1 つの業種・業務ドメインを表すバージョン固定マニフェスト。"""

    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{1,39}$")
    version: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=80)
    short_name: str = Field(..., min_length=1, max_length=32)
    audience: str = Field(..., min_length=1, max_length=80)
    description: str = Field(..., min_length=1, max_length=300)
    accent_color: str = Field(default="#0f6cbd", max_length=32)
    knowledge_base_name: str = Field(default="regulations-kb", min_length=1, max_length=80)
    regulations_summary: str = Field(..., min_length=1, max_length=2000)
    rules: list[DomainRule] = Field(default_factory=list)
    required_items: list[RequiredItemRule] = Field(default_factory=list)
    sample_title: str = Field(..., min_length=1, max_length=120)
    sample_document: str = Field(..., min_length=1, max_length=20000)
    sample_custom_regulation: str = Field(default="", max_length=4000)
    sample_change_scenario: str = Field(default="", max_length=400)

    def pack_tier(self) -> PackTier:
        """内蔵・overlay Pack の階層（重点パック / 業種テンプレート）を返す。カスタム Pack は API 層で上書きする。"""
        return "primary" if self.id in PRIMARY_DOMAIN_PACK_IDS else "template"

    def public_summary(self) -> dict[str, object]:
        """フロントエンドへ公開して安全なメタデータのみを返す。"""
        return {
            "id": self.id,
            "pack_tier": self.pack_tier(),
            "version": self.version,
            "name": self.name,
            "short_name": self.short_name,
            "audience": self.audience,
            "description": self.description,
            "accent_color": self.accent_color,
            "rule_count": len(self.rules),
            "required_item_count": len(self.required_items),
            "sample_title": self.sample_title,
            "sample_document": self.sample_document,
            "sample_custom_regulation": self.sample_custom_regulation,
            "sample_change_scenario": self.sample_change_scenario,
        }
