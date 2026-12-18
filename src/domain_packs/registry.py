"""Domain Pack レジストリ（内蔵 Pack + DOMAIN_PACKS_PATH による顧客別 overlay）。

サーバー側許可リストのみから論理名解決を行い、ブラウザからの任意パス・KB 名指定を遮断する。
"""

from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from src.domain_packs._schema import ORG_PACK_ID_PREFIX, PRIMARY_DOMAIN_PACK_IDS, DomainPack

logger = logging.getLogger(__name__)

__all__ = [
    "ORG_PACK_ID_PREFIX",
    "PRIMARY_DOMAIN_PACK_IDS",
    "get_domain_pack",
    "is_reserved_org_pack_id",
    "list_domain_packs",
    "reset_domain_pack_cache",
]

_BUILTIN_PACKS_DIR = Path(__file__).resolve().parent / "packs"
# 重点パック（不動産広告・法令/規程/約款）を先頭に置き、その他は業種テンプレートとして続ける
_PREFERRED_ORDER = (
    "real_estate",
    "legal_regulatory",
    "retail_cpg",
    "manufacturing",
    "insurance_fin",
    "travel",
    "proposal_review",
)


def is_reserved_org_pack_id(pack_id: str) -> bool:
    """組織共有 Pack 専用の予約 ID 名前空間（`org-` 接頭辞）かを返す。"""
    return (pack_id or "").strip().lower().startswith(ORG_PACK_ID_PREFIX)


def _load_packs_from_dir(directory: Path, *, source_label: str) -> dict[str, DomainPack]:
    """指定ディレクトリの *.json Pack を Pydantic 検証付きで読み込む。

    `org-` 接頭辞は Entra ID 認証済み利用者専用の組織共有ストアだけが使える予約名前空間のため、内蔵・overlay の
    Pack では読み込まない（匿名利用者へ組織共有 Pack と同じ ID の Pack が解決されることを防ぐ）。
    """
    loaded: dict[str, DomainPack] = {}
    if not directory.is_dir():
        return loaded

    for path in sorted(directory.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            pack = DomainPack.model_validate(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
            logger.warning("Domain Pack の読み込みをスキップ (%s / %s): %s", source_label, path.name, exc)
            continue
        if is_reserved_org_pack_id(pack.id):
            logger.warning(
                "組織共有予約プレフィックス 'org-' は overlay / 内蔵 Pack では使用できません (%s / %s: %s)",
                source_label,
                path.name,
                pack.id,
            )
            continue
        loaded[pack.id] = pack
    return loaded


@lru_cache(maxsize=4)
def _load_registry(overlay_dir: str) -> dict[str, DomainPack]:
    packs = _load_packs_from_dir(_BUILTIN_PACKS_DIR, source_label="builtin")
    if overlay_dir:
        overlay_path = Path(overlay_dir).expanduser().resolve()
        overlay_packs = _load_packs_from_dir(overlay_path, source_label="overlay")
        packs.update(overlay_packs)
    return packs


def reset_domain_pack_cache() -> None:
    """テストや overlay 切替時にキャッシュを初期化する。"""
    _load_registry.cache_clear()


def _current_registry() -> dict[str, DomainPack]:
    overlay_dir = os.environ.get("DOMAIN_PACKS_PATH", "").strip()
    return _load_registry(overlay_dir)


def list_domain_packs() -> list[DomainPack]:
    """利用可能な Domain Pack 一覧を推奨順で返す（社内提案テンプレートは overlay を含めて常に末尾）。"""
    registry = _current_registry()
    ordered: list[DomainPack] = []
    tail_ids = ("proposal_review",)
    for preferred_id in _PREFERRED_ORDER:
        if preferred_id in registry and preferred_id not in tail_ids:
            ordered.append(registry[preferred_id])
    for pack_id in sorted(registry):
        if pack_id not in _PREFERRED_ORDER:
            ordered.append(registry[pack_id])
    for tail_id in tail_ids:
        if tail_id in registry:
            ordered.append(registry[tail_id])
    return ordered


def get_domain_pack(domain_id: str) -> DomainPack | None:
    """許可リスト内の domain_id から DomainPack を返す。未登録・`org-` 予約名前空間は None。"""
    normalized = (domain_id or "").strip().lower()
    if is_reserved_org_pack_id(normalized):
        return None
    return _current_registry().get(normalized)
