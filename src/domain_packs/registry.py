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

from src.domain_packs._schema import DomainPack

logger = logging.getLogger(__name__)

_BUILTIN_PACKS_DIR = Path(__file__).resolve().parent / "packs"
_PREFERRED_ORDER = (
    "proposal_review",
    "retail_cpg",
    "manufacturing",
    "travel",
    "insurance_fin",
    "real_estate",
    "legal_regulatory",
)


def _load_packs_from_dir(directory: Path, *, source_label: str) -> dict[str, DomainPack]:
    """指定ディレクトリの *.json Pack を Pydantic 検証付きで読み込む。"""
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
    """利用可能な Domain Pack 一覧を推奨順で返す。"""
    registry = _current_registry()
    ordered: list[DomainPack] = []
    for preferred_id in _PREFERRED_ORDER:
        if preferred_id in registry:
            ordered.append(registry[preferred_id])
    for pack_id in sorted(registry):
        if pack_id not in _PREFERRED_ORDER:
            ordered.append(registry[pack_id])
    return ordered


def get_domain_pack(domain_id: str) -> DomainPack | None:
    """許可リスト内の domain_id から DomainPack を返す。未登録は None。"""
    normalized = (domain_id or "").strip().lower()
    return _current_registry().get(normalized)
