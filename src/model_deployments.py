"""モデル deployment の安全な選択と可用性判定。"""

import logging
import os
from typing import TypedDict

from src.config import AppSettings, get_settings

logger = logging.getLogger(__name__)

DEFAULT_MODEL_DEPLOYMENT = "gpt-5-4-mini"
MODEL_ROUTER_DEPLOYMENT = "model-router"
DECISION_MODEL_DEPLOYMENT = "Microsoft-Decision-1.1"

_TRUE_VALUES = {"1", "true", "yes", "y", "on", "enabled"}
_BASE_MODEL_DEPLOYMENTS = (
    DEFAULT_MODEL_DEPLOYMENT,
    "gpt-6.3-astra",
    "gpt-6.1-sol",
    "gpt-6-luna",
    "gpt-5.4",
    "gpt-4-1-mini",
    "gpt-4.1",
)
_GPT_55_MODEL_NAMES = {"gpt-5.5", "gpt-5-5", "gpt-55"}
_MODEL_ROUTER_NAMES = {"model-router", "model_router", "router"}
_DECISION_MODEL_NAMES = {"microsoft-decision-1.1", "decision-1.1", "decision-1-1", "decision_1_1"}
_NO_SAMPLING_PARAM_PREFIXES = (
    "gpt-6.1",
    "gpt-6-1",
    "gpt-6-luna",
    "gpt-6.0-luna",
    "gpt-6-sol",
    "gpt-6-astra",
    "gpt-5.5",
    "gpt-5-5",
    "gpt-5.6",
    "gpt-5-6",
    "o1",
    "o3",
    "o4",
)


def supports_sampling_parameters(model_name: str | None) -> bool:
    """指定モデル deployment が temperature / top_p パラメータを受け付けるかを返す。

    East US 2 Foundry Responses API 実測に基づき、gpt-6.1-sol / gpt-6-luna / gpt-5.5 等の
    推論・固定サンプリング系モデルへ temperature/top_p を送って HTTP 400 になるのを防ぐ。
    """
    normalized = (model_name or "").strip().lower()
    if not normalized:
        return True
    return not any(normalized.startswith(prefix) for prefix in _NO_SAMPLING_PARAM_PREFIXES)


def build_agent_default_options(
    model_settings: dict | None,
    *,
    default_max_output_tokens: int | None = None,
    settings: AppSettings | None = None,
) -> dict:
    """モデル互換性を考慮して Agent Framework 用の default_options 辞書を組み立てる。

    model_settings に model が無い場合は既定 MODEL_NAME を解決し、エイリアス（gpt-5.5 等）と
    解決後 deployment 名の両方で sampling パラメータ可否を判定する。
    """
    opts: dict = {}
    if default_max_output_tokens is not None:
        opts["max_output_tokens"] = default_max_output_tokens
    if not model_settings:
        return opts

    resolved_settings = settings or get_settings()
    raw_model = str(model_settings.get("model") or "").strip() or (
        _setting(resolved_settings, "model_name").strip() or DEFAULT_MODEL_DEPLOYMENT
    )
    resolved_deployment = _resolve_or_none(raw_model, resolved_settings) or raw_model
    allow_sampling = supports_sampling_parameters(raw_model) and supports_sampling_parameters(resolved_deployment)
    if allow_sampling and "temperature" in model_settings:
        opts["temperature"] = model_settings["temperature"]
    if "max_tokens" in model_settings:
        opts["max_output_tokens"] = model_settings["max_tokens"]
    if allow_sampling and "top_p" in model_settings:
        opts["top_p"] = model_settings["top_p"]
    return opts


class ModelAvailability(TypedDict):
    """機能別モデル可用性。"""

    configured: bool
    available: bool


class ModelDeploymentUnavailableError(ValueError):
    """選択された model/deployment がこの環境では使えない。"""

    code = "MODEL_DEPLOYMENT_UNAVAILABLE"

    def __init__(self, selected_model: str, allowed_models: list[str]) -> None:
        allowed = ", ".join(allowed_models) if allowed_models else DEFAULT_MODEL_DEPLOYMENT
        super().__init__(
            f"MODEL_DEPLOYMENT_UNAVAILABLE: 選択されたモデル deployment '{selected_model}' はこの環境で利用できません。"
            f" 利用可能な deployment: {allowed}"
        )
        self.selected_model = selected_model
        self.allowed_models = allowed_models


def parse_bool_setting(value: str | None) -> bool:
    """環境変数由来の文字列を安全に bool へ変換する。"""
    return (value or "").strip().lower() in _TRUE_VALUES


def split_model_allowlist(value: str | None) -> list[str]:
    """カンマ区切り allowlist を順序維持で正規化する。"""
    models: list[str] = []
    for raw_item in (value or "").replace("\n", ",").split(","):
        item = raw_item.strip()
        if item and item not in models:
            models.append(item)
    return models


def _has_value(value: str | None) -> bool:
    return bool((value or "").strip())


def _setting(settings: AppSettings, key: str) -> str:
    """テスト用の部分 dict も許容して設定値を読む。"""
    return str(settings.get(key, ""))


def _add_model(models: list[str], model: str | None) -> None:
    normalized = (model or "").strip()
    if normalized and normalized not in models:
        models.append(normalized)


def gpt_55_availability(settings: AppSettings | None = None) -> ModelAvailability:
    """GPT-5.5 deployment の設定・利用可否を返す。"""
    resolved = settings or get_settings()
    configured = (
        parse_bool_setting(_setting(resolved, "enable_gpt_55"))
        or _has_value(_setting(resolved, "gpt_55_deployment_name"))
        or _setting(resolved, "model_name").strip().lower() in _GPT_55_MODEL_NAMES
    )
    return {"configured": configured, "available": configured and _has_value(_setting(resolved, "project_endpoint"))}


def model_router_availability(settings: AppSettings | None = None) -> ModelAvailability:
    """Model Router deployment の設定・利用可否を返す。"""
    resolved = settings or get_settings()
    configured = (
        parse_bool_setting(_setting(resolved, "enable_model_router"))
        or _has_value(_setting(resolved, "model_router_endpoint"))
        or _has_value(_setting(resolved, "model_router_deployment_name"))
    )
    return {"configured": configured, "available": configured and _has_value(_setting(resolved, "project_endpoint"))}


def decision_model_availability(settings: AppSettings | None = None) -> ModelAvailability:
    """Microsoft-Decision-1.1 等、判定特化モデル deployment の設定・利用可否を返す。"""
    resolved = settings or get_settings()
    configured = parse_bool_setting(_setting(resolved, "enable_decision_model")) or _has_value(
        _setting(resolved, "decision_model_deployment_name")
    )
    return {"configured": configured, "available": configured and _has_value(_setting(resolved, "project_endpoint"))}


def get_allowed_model_deployments(settings: AppSettings | None = None) -> list[str]:
    """この環境で選択を許可する deployment 名を返す。"""
    resolved = settings or get_settings()
    models: list[str] = []
    for model in _BASE_MODEL_DEPLOYMENTS:
        _add_model(models, model)

    _add_model(models, _setting(resolved, "model_name") or DEFAULT_MODEL_DEPLOYMENT)
    for model in split_model_allowlist(_setting(resolved, "model_deployment_allowlist")):
        _add_model(models, model)

    if gpt_55_availability(resolved)["available"]:
        _add_model(models, _setting(resolved, "gpt_55_deployment_name") or "gpt-5.5")

    if model_router_availability(resolved)["available"]:
        _add_model(models, _setting(resolved, "model_router_deployment_name") or MODEL_ROUTER_DEPLOYMENT)

    if decision_model_availability(resolved)["available"]:
        _add_model(models, _setting(resolved, "decision_model_deployment_name") or DECISION_MODEL_DEPLOYMENT)

    return models


def _resolve_or_none(model_id: str | None, settings: AppSettings) -> str | None:
    try:
        return resolve_model_deployment(model_id, settings=settings)
    except ModelDeploymentUnavailableError:
        return None


def get_workbench_default_review_model(settings: AppSettings | None = None) -> str:
    """ワークベンチ AI 文脈補助審査の既定 deployment を返す（UI の既定表示と実行時の既定を同一に保つ唯一の解決関数）。

    `WORKBENCH_REVIEW_MODEL` が設定され allowlist で解決できる場合はそれを、未設定・未許可の場合は
    `MODEL_NAME`（解決できなければ `gpt-5-4-mini`）を既定とする。
    """
    resolved = settings or get_settings()
    configured = os.environ.get("WORKBENCH_REVIEW_MODEL", "").strip()
    if configured:
        deployment = _resolve_or_none(configured, resolved)
        if deployment is not None:
            return deployment
        logger.warning("WORKBENCH_REVIEW_MODEL=%s はこの環境で利用できないため既定モデルを使用します", configured)
    return _resolve_or_none(None, resolved) or DEFAULT_MODEL_DEPLOYMENT


def get_workbench_review_models(settings: AppSettings | None = None) -> list[dict[str, str]]:
    """ワークベンチ AI 文脈補助審査で選択可能なモデル一覧と役割ラベルを返す。

    一覧の各 `id` は必ず `resolve_model_deployment()` を通過する（解決できない候補・同一 deployment への
    別名は除外）。`is_default` は `get_workbench_default_review_model()` と同じ解決結果に一致する 1 件だけ。
    """
    resolved = settings or get_settings()
    default_deployment = get_workbench_default_review_model(resolved)
    role_map = {
        DEFAULT_MODEL_DEPLOYMENT: "standard",
        "gpt-6.3-astra": "flagship",
        "gpt-6.1-sol": "deep_reasoning",
        "gpt-6-luna": "balanced",
        "gpt-5.4": "deep_reasoning",
        "gpt-4-1-mini": "fast_legacy",
        "gpt-4.1": "balanced",
        "gpt-5.5": "flagship",
    }
    decision_name = _setting(resolved, "decision_model_deployment_name").strip() or DECISION_MODEL_DEPLOYMENT
    router_name = _setting(resolved, "model_router_deployment_name").strip() or MODEL_ROUTER_DEPLOYMENT

    items: list[dict[str, str]] = []
    seen_deployments: set[str] = set()
    for model_id in get_allowed_model_deployments(resolved):
        deployment = _resolve_or_none(model_id, resolved)
        if deployment is None or deployment in seen_deployments:
            continue
        seen_deployments.add(deployment)
        if model_id == decision_name or model_id.lower() in _DECISION_MODEL_NAMES:
            role = "decision_specialist"
        elif model_id == router_name or model_id.lower() in _MODEL_ROUTER_NAMES:
            role = "auto_router"
        else:
            role = role_map.get(model_id, "custom")
        items.append(
            {
                "id": model_id,
                "role": role,
                "is_default": "true" if deployment == default_deployment else "false",
            }
        )
    return items


def resolve_model_deployment(
    selected_model: str | None,
    *,
    settings: AppSettings | None = None,
) -> str:
    """UI/リクエストのモデル選択を実 deployment 名へ解決し allowlist 検証する。"""
    resolved = settings or get_settings()
    selected = (selected_model or "").strip() or (_setting(resolved, "model_name").strip() or DEFAULT_MODEL_DEPLOYMENT)
    selected_key = selected.lower()

    if selected_key in _GPT_55_MODEL_NAMES:
        if not gpt_55_availability(resolved)["available"]:
            raise ModelDeploymentUnavailableError(selected, get_allowed_model_deployments(resolved))
        return _setting(resolved, "gpt_55_deployment_name").strip() or "gpt-5.5"

    if selected_key in _MODEL_ROUTER_NAMES:
        if not model_router_availability(resolved)["available"]:
            raise ModelDeploymentUnavailableError(selected, get_allowed_model_deployments(resolved))
        return _setting(resolved, "model_router_deployment_name").strip() or MODEL_ROUTER_DEPLOYMENT

    if selected_key in _DECISION_MODEL_NAMES:
        if not decision_model_availability(resolved)["available"]:
            raise ModelDeploymentUnavailableError(selected, get_allowed_model_deployments(resolved))
        return _setting(resolved, "decision_model_deployment_name").strip() or DECISION_MODEL_DEPLOYMENT

    allowed = get_allowed_model_deployments(resolved)
    if selected not in allowed:
        raise ModelDeploymentUnavailableError(selected, allowed)
    return selected
