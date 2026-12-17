"""Agent4: ブローシャ＆画像生成エージェント。HTML ブローシャとバナー画像を生成する。"""

from __future__ import annotations

import asyncio
import contextvars
import email.utils
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from agent_framework import tool
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    InternalServerError,
    NotFoundError,
    RateLimitError,
)

from src.agent_client import get_shared_credential
from src.agents._shared_instructions import get_pipeline_header
from src.config import get_settings
from src.tool_telemetry import trace_tool_invocation

logger = logging.getLogger(__name__)

def _build_fallback_image() -> str:
    """失敗時でもプレビュー上で認識できる代替画像を返す。"""
    svg = """
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" viewBox="0 0 1200 800">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#dbeafe"/>
      <stop offset="100%" stop-color="#bfdbfe"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="800" rx="36" fill="url(#bg)"/>
  <rect x="72" y="72" width="1056" height="656" rx="28" fill="#ffffff" fill-opacity="0.82" stroke="#93c5fd" stroke-width="4"/>
  <path d="M220 560l145-150 120 115 160-185 185 220H220z" fill="#93c5fd" fill-opacity="0.85"/>
  <circle cx="860" cy="250" r="58" fill="#fbbf24" fill-opacity="0.9"/>
  <text x="600" y="236" text-anchor="middle" font-size="48" font-family="Segoe UI, Arial, sans-serif" fill="#0f172a" font-weight="700">Image unavailable</text>
  <text x="600" y="304" text-anchor="middle" font-size="28" font-family="Segoe UI, Arial, sans-serif" fill="#334155">Travel Marketing AI placeholder</text>
  <text x="600" y="640" text-anchor="middle" font-size="24" font-family="Segoe UI, Arial, sans-serif" fill="#475569">The brochure keeps its layout while image generation retries are investigated.</text>
</svg>
""".strip()
    return f"data:image/svg+xml;charset=UTF-8,{urllib.parse.quote(svg)}"


_FALLBACK_IMAGE = _build_fallback_image()

# 画像生成モデル名（デフォルト値）
_DEFAULT_IMAGE_MODEL = "gpt-image-2.6-flare"

_GPT_IMAGE_SIZES = ["1024x1024", "1024x1536", "1536x1024"]
_GPT_IMAGE_QUALITIES = ["low", "medium", "high"]
_DEFAULT_IMAGE_QUALITY = "medium"
# 既定モデルの deployment が無い旧環境 (gpt-image-2 のみ配備) 向けの 404 フォールバック先
_DEFAULT_IMAGE_MODEL_404_FALLBACK = "gpt-image-2"
# UI の画像設定 (image_width / image_height) の既定値。バナーではこの値なら platform 仕様サイズを優先する
_UI_DEFAULT_IMAGE_DIMENSIONS = (1024, 1024)
_MAI_DIMENSION_MULTIPLE = 16
_HERO_IMAGE_SIZE = "1536x1024"

# 利用可能な画像生成モデル（UI から渡る image_model はこの許可リストで検証する）
AVAILABLE_IMAGE_MODELS = {
    "gpt-image-2.6-flare": {
        "label": "GPT Image 2.6 Flare",
        "format": "openai",
        "sizes": _GPT_IMAGE_SIZES,
        "qualities": _GPT_IMAGE_QUALITIES,
    },
    "gpt-image-2.6-sunburst": {
        "label": "GPT Image 2.6 Sunburst",
        "format": "openai",
        "sizes": _GPT_IMAGE_SIZES,
        "qualities": _GPT_IMAGE_QUALITIES,
    },
    "gpt-image-2": {
        "label": "GPT Image 2",
        "format": "openai",
        "sizes": _GPT_IMAGE_SIZES,
        "qualities": _GPT_IMAGE_QUALITIES,
    },
    "gpt-image-1.5": {
        "label": "GPT Image 1.5",
        "format": "openai",
        "sizes": _GPT_IMAGE_SIZES,
        "qualities": _GPT_IMAGE_QUALITIES,
    },
    "FLUX.2-pro": {
        "label": "FLUX.2 [pro]",
        "format": "bfl",
        "model_path": "flux-2-pro",
        "min_dimension": 256,
        "max_dimension": 2048,
        "dimension_multiple": 16,
    },
    "MAI-Image-2.7": {
        "label": "MAI-Image-2.7",
        "format": "mai",
        "min_dimension": 768,
        "max_pixels": 1_048_576,
    },
    "MAI-Image-2.7-Flash": {
        "label": "MAI-Image-2.7-Flash",
        "format": "mai",
        "min_dimension": 768,
        "max_pixels": 1_048_576,
    },
    "MAI-Image-2": {
        "label": "MAI-Image-2",
        "format": "mai",
        "min_dimension": 768,
        "max_pixels": 1_048_576,
    },
}

# image_model → deployment 名を上書きできる settings キー
_IMAGE_DEPLOYMENT_SETTING_KEYS = {
    "gpt-image-2.6-flare": "gpt_image_26_flare_deployment_name",
    "gpt-image-2.6-sunburst": "gpt_image_26_sunburst_deployment_name",
    "gpt-image-2": "gpt_image_2_deployment_name",
    "gpt-image-1.5": "gpt_image_15_deployment_name",
    "FLUX.2-pro": "flux_2_pro_deployment_name",
    "MAI-Image-2.7": "mai_image_27_deployment_name",
    "MAI-Image-2.7-Flash": "mai_image_27_flash_deployment_name",
}

_BANNER_PLATFORM_ALIASES = {
    "twitter": "x",
}

_BANNER_PLATFORM_SPECS = {
    "instagram": {
        "label": "Instagram",
        "gpt_size": "1024x1024",
        "mai_size": "1024x1024",
        "bfl_size": "1024x1024",
        "display_aspect_ratio": "1:1",
        "prompt_suffix": (
            "Square Instagram campaign creative, centered focal subject,"
            " leave clean negative space for copy, no embedded text, no logos."
        ),
    },
    "x": {
        "label": "X",
        "gpt_size": "1536x1024",
        "mai_size": "1365x768",
        "bfl_size": "1344x768",
        "display_aspect_ratio": "1.91:1",
        "prompt_suffix": (
            "Wide X social banner, cinematic horizontal composition,"
            " leave generous left and right safe margins for copy,"
            " no embedded text, no logos."
        ),
    },
    "facebook": {
        "label": "Facebook",
        "gpt_size": "1536x1024",
        "mai_size": "1344x768",
        "bfl_size": "1344x768",
        "display_aspect_ratio": "1.75:1",
        "prompt_suffix": (
            "Wide Facebook travel promotion creative, balanced horizontal composition,"
            " leave clear safe space for copy, no embedded text, no logos."
        ),
    },
}

# --- ブランドテンプレートプリセット ---
# 旧 functions/function_app.py (Azure Functions MCP サーバー) から移植。
# APIM が REST→MCP 変換を行うため Functions は廃止。
# regulations/brand_guidelines.md 準拠のカラー定数。
# TODO: ブランドテンプレート適用機能を FastAPI エンドポイントとして実装する際に使う
# _BRAND_PRIMARY = "#0066CC"
# _BRAND_SECONDARY = "#00A86B"
# _BRAND_ACCENT = "#FF6B35"
# _BRAND_TEXT = "#333333"
# _BRAND_BG = "#FFFFFF"
# _BRAND_BG_ALT = "#F5F5F5"
# _TEMPLATE_PRESETS = {
#     "default":   {"header_bg": "linear-gradient(135deg, #0066CC, #00A86B)", "accent": "#FF6B35"},
#     "luxury":    {"header_bg": "linear-gradient(135deg, #1a1a2e, #0066CC)", "accent": "#D4AF37"},
#     "nature":    {"header_bg": "linear-gradient(135deg, #00A86B, #2d6a4f)", "accent": "#FF6B35"},
#     "adventure": {"header_bg": "linear-gradient(135deg, #FF6B35, #e63946)", "accent": "#0066CC"},
# }

# GPT 画像生成クライアント（account endpoint ごとにキャッシュ）
_gpt_image_clients: dict[str, object | None] = {}

# Azure AD token provider scope（resource endpoint 用）
_COGNITIVE_SERVICES_SCOPE = "https://cognitiveservices.azure.com/.default"
_GPT_IMAGE_TIMEOUT_SECONDS = 120
_GPT_IMAGE_MAX_ATTEMPTS = 3
_GPT_IMAGE_RETRY_BACKOFF_SECONDS = 2.0
_GPT_IMAGE_MAX_RETRY_DELAY_SECONDS = 30.0

# 画像サイズ telemetry: base64 が ~5MB を超えたら異常 (medium quality は通常 1MB 以下)。
# rubber-duck `image-jpeg-fix-plan` SHOULD-FIX #2: 33-43 MB PNG の root-cause を
# 観測可能にしておく (再発時に App Insights `traces` で warn が出る)。
_IMAGE_SIZE_WARN_BYTES = 5 * 1024 * 1024
_MAI_REQUEST_TIMEOUT_SECONDS = 90
_MAI_TOTAL_TIMEOUT_SECONDS = 240
_MAI_RATE_LIMIT_INTERVAL_SECONDS = 65.0
_MAI_MAX_ATTEMPTS = 3
_mai_request_lock = asyncio.Lock()
_mai_last_request_started_at = 0.0
# Black Forest Labs (FLUX) は Foundry account endpoint の provider route で呼ぶ
_BFL_API_VERSION = "preview"
_BFL_REQUEST_TIMEOUT_SECONDS = 90
_BFL_TOTAL_TIMEOUT_SECONDS = 180
_BFL_MAX_CONCURRENCY = 2
_BFL_MAX_ATTEMPTS = 3
_BFL_RETRY_BACKOFF_SECONDS = 2.0
_BFL_MAX_RETRY_DELAY_SECONDS = 30.0
# HTTP 実行中のワーカー数そのものを制限するため threading.BoundedSemaphore を使う
# (asyncio.wait_for でキャンセル/期限超過しても実際の HTTP 完了までスロットを解放しない)
_bfl_worker_semaphore = threading.BoundedSemaphore(_BFL_MAX_CONCURRENCY)
# HTTP エラー本文はログ用途のみなので上限付きで読む (巨大 / 切り詰められた本文で待たされないように)
_HTTP_ERROR_BODY_LIMIT_BYTES = 2048

# --- 並行リクエスト分離: 画像生成 + side-channel 動画ジョブ用の ContextVar / Lock ---
# Agent Framework が子 task に ContextVar を伝播しないケースに備え、conversation_id
# でスコープを切ったフォールバック辞書を併用する。グローバル mutable 値を直接
# 書き換える従来パターンは複数ユーザー同時実行時に他人の設定を上書きするため使わない。
_conversation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "brochure_conversation_id",
    default="",
)
_image_settings_var: contextvars.ContextVar[dict] = contextvars.ContextVar(
    "brochure_image_settings",
    default={},
)
_state_lock = threading.Lock()
_conversation_image_settings: dict[str, dict] = {}
_recent_conversation_id: str = ""


def set_current_conversation_id(conversation_id: str) -> None:
    """現在実行中の conversation_id をコンテキスト変数にセットする。

    `_recent_conversation_id` は ContextVar が空のときの最終フォールバック。
    set される conversation_id 自体は server-issued UUID4 で漏洩しても害が少ない
    ため legacy 互換で global を残す。一方、`image_settings` のような per-user
    の設定値は `_conversation_image_settings` 経由で conversation_id に紐づけ、
    クロスユーザー上書きを防ぐ。
    """
    global _recent_conversation_id
    _conversation_id_var.set(conversation_id)
    if conversation_id:
        _recent_conversation_id = conversation_id


def set_current_image_settings(settings: dict) -> None:
    """現在の画像生成設定をコンテキスト変数にセットする。

    conversation_id がセット済なら `_conversation_image_settings[conv_id]` にも保存し、
    Agent Framework が ContextVar を子 task に伝播しなかった場合の保険にする。
    """
    _image_settings_var.set(settings)
    conversation_id = _conversation_id_var.get() or _recent_conversation_id
    if not conversation_id:
        return
    with _state_lock:
        _conversation_image_settings[conversation_id] = dict(settings)


def clear_image_settings_for_conversation(conversation_id: str) -> None:
    """conversation 完了時にスコープ済 fallback を破棄する (リーク防止)。"""
    if not conversation_id:
        return
    with _state_lock:
        _conversation_image_settings.pop(conversation_id, None)


def _get_current_conversation_id() -> str:
    """現在の非同期コンテキストに紐づく conversation_id を返す。"""
    conversation_id = _conversation_id_var.get()
    if conversation_id:
        return conversation_id
    if _recent_conversation_id:
        # ContextVar が空のときの最終フォールバック。conversation_id 自体は
        # 設定値ではないので legacy 互換で last-set-wins を許容する。
        return _recent_conversation_id
    logger.warning("conversation_id が未設定のため、side-channel 画像を安定保存できません")
    return ""


def _get_current_image_settings() -> dict:
    """現在の非同期コンテキストに紐づく画像設定を返す。"""
    settings = _image_settings_var.get()
    if settings:
        return settings
    conversation_id = _get_current_conversation_id()
    if conversation_id:
        with _state_lock:
            scoped = _conversation_image_settings.get(conversation_id)
        if scoped:
            logger.info(
                "ContextVar が空。conversation スコープのフォールバックを使用 (conv=%s)",
                conversation_id,
            )
            return dict(scoped)
    return {}


def _resolve_image_model(raw_model: object) -> str:
    """UI から渡された image_model を許可リストで検証し、未知の値は既定モデルに置き換える。

    クライアント由来の任意文字列が upstream の model / URL パスへ流れないようにする。
    """
    if raw_model is None or raw_model == "":
        return _DEFAULT_IMAGE_MODEL
    if isinstance(raw_model, str) and raw_model in AVAILABLE_IMAGE_MODELS:
        return raw_model
    logger.warning(
        "未対応の image_model が指定されたため既定モデル %s を使用します: %r",
        _DEFAULT_IMAGE_MODEL,
        str(raw_model)[:80],
    )
    return _DEFAULT_IMAGE_MODEL


def _resolve_image_deployment(image_model: str) -> str:
    """画像モデルの deployment 名を settings の上書き値または既定名で解決する。"""
    setting_key = _IMAGE_DEPLOYMENT_SETTING_KEYS.get(image_model)
    if not setting_key:
        return image_model
    override = str(get_settings().get(setting_key, "") or "").strip()
    return override or image_model


def _resolve_gpt_image_deployment(image_model: str) -> str:
    """GPT 系画像モデルの deployment 名を解決する。"""
    return _resolve_image_deployment(image_model)


def _resolve_bfl_image_deployment(image_model: str) -> str:
    """Black Forest Labs (FLUX) 画像モデルの deployment 名を解決する。"""
    return _resolve_image_deployment(image_model)


def _resolve_mai_image_deployment(image_model: str) -> str:
    """MAI 画像モデルの deployment 名を解決する。"""
    return _resolve_image_deployment(image_model)


def _resolve_ai_account_endpoint(project_endpoint: str) -> str:
    """project endpoint / resource endpoint から account endpoint を抽出する。"""
    trimmed = project_endpoint.strip()
    if not trimmed:
        return ""

    parsed = urlparse(trimmed)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _extract_retry_after_seconds(headers: object) -> float | None:
    """Retry-After ヘッダから待機秒数を取り出す。

    RFC 7231 の delta-seconds (`"65"`) と HTTP-date (`"Wed, 21 Oct 2026 07:28:00 GMT"`) の両方に対応する。
    過去日時の HTTP-date は 0 秒として扱う。
    """
    if headers is None:
        return None
    try:
        raw_value = headers.get("Retry-After")
    except AttributeError:
        raw_value = None
    if raw_value is None:
        return None
    raw_text = str(raw_value).strip()
    try:
        retry_after = float(raw_text)
    except ValueError:
        try:
            retry_at = email.utils.parsedate_to_datetime(raw_text)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max((retry_at - datetime.now(timezone.utc)).total_seconds(), 0.0)
    return retry_after if retry_after >= 0 else None


def _compute_gpt_retry_delay(exc: Exception, attempt: int) -> float:
    """GPT 画像生成の再試行待機秒数を決める。"""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    retry_after = _extract_retry_after_seconds(headers)
    if retry_after is not None:
        return min(max(retry_after, 1.0), _GPT_IMAGE_MAX_RETRY_DELAY_SECONDS)
    return min(_GPT_IMAGE_RETRY_BACKOFF_SECONDS * attempt, _GPT_IMAGE_MAX_RETRY_DELAY_SECONDS)


def _get_gpt_image_client(account_endpoint: str | None = None):
    """Azure OpenAI Images API 用クライアントを返す。"""
    cache_key = account_endpoint or "__default__"
    if cache_key in _gpt_image_clients:
        return _gpt_image_clients[cache_key]

    settings = get_settings()
    endpoint = account_endpoint or _resolve_ai_account_endpoint(settings["project_endpoint"])
    if not endpoint:
        logger.info("project_endpoint 未設定、画像生成は無効")
        return None
    client = None
    try:
        from openai import AzureOpenAI

        token_provider = get_bearer_token_provider(get_shared_credential(), _COGNITIVE_SERVICES_SCOPE)

        client = AzureOpenAI(
            azure_endpoint=endpoint,
            azure_ad_token_provider=token_provider,
            api_version="2025-04-01-preview",
        )
        _gpt_image_clients[cache_key] = client
        logger.info("GPT 画像クライアント作成: azure_endpoint=%s", endpoint)
    except (ImportError, ValueError, OSError) as exc:
        logger.warning("画像クライアント初期化失敗: %s", exc)
    except Exception as exc:
        logger.exception("画像クライアント初期化で予期しないエラー: %s", exc)
    return client


async def _generate_image(prompt: str, size: str = "1024x1024", *, prefer_requested_size: bool = False) -> str:
    """画像設定に応じて適切なモデルで画像を生成し、data URI を返す。

    `prefer_requested_size=True` (SNS バナーの platform 仕様サイズ) のときは、UI 既定の
    1024x1024 のままの width/height 設定より `size` を優先する (明示的にカスタマイズされた値は尊重)。
    """
    img_settings = _get_current_image_settings()
    image_model = _resolve_image_model(img_settings.get("image_model"))
    model_format = AVAILABLE_IMAGE_MODELS[image_model]["format"]

    logger.info("画像生成ディスパッチ: model=%s, format=%s, settings=%s", image_model, model_format, img_settings)

    if model_format == "mai":
        width, height = _parse_size_for_mai(size, img_settings, image_model, prefer_requested_size=prefer_requested_size)
        logger.info("MAI パス: model=%s, width=%d, height=%d", image_model, width, height)
        return await _generate_image_mai(prompt, width, height, image_model=image_model)

    if model_format == "bfl":
        width, height = _parse_size_for_bfl(size, image_model)
        logger.info("BFL パス: model=%s, width=%d, height=%d", image_model, width, height)
        return await _generate_image_bfl(prompt, width, height, image_model=image_model)

    quality = _resolve_image_quality(img_settings.get("image_quality"), image_model)
    logger.info("GPT パス: model=%s, size=%s, quality=%s", image_model, size, quality)
    return await _generate_image_gpt(prompt, size, quality, image_model=image_model)


def _resolve_effective_image_size(size: str, *, prefer_requested_size: bool = False) -> str:
    """`_generate_image` が実際に upstream へ要求する `WxH` を現在の画像設定から算出する。

    ツール応答に「要求したサイズ」と異なる値を返さないために使う。
    """
    img_settings = _get_current_image_settings()
    image_model = _resolve_image_model(img_settings.get("image_model"))
    model_format = AVAILABLE_IMAGE_MODELS[image_model]["format"]
    if model_format == "mai":
        width, height = _parse_size_for_mai(size, img_settings, image_model, prefer_requested_size=prefer_requested_size)
    elif model_format == "bfl":
        width, height = _parse_size_for_bfl(size, image_model)
    else:
        return size
    return f"{width}x{height}"


def _resolve_image_quality(raw_quality: object, image_model: str) -> str:
    """UI 由来の image_quality をモデルの許可リストで検証し、不正値は medium に置き換える。"""
    allowed = AVAILABLE_IMAGE_MODELS.get(image_model, {}).get("qualities") or _GPT_IMAGE_QUALITIES
    if raw_quality is None or raw_quality == "":
        return _DEFAULT_IMAGE_QUALITY
    if isinstance(raw_quality, str) and raw_quality in allowed:
        return raw_quality
    logger.warning(
        "未対応の image_quality が指定されたため %s を使用します: model=%s, value=%r",
        _DEFAULT_IMAGE_QUALITY,
        image_model,
        str(raw_quality)[:40],
    )
    return _DEFAULT_IMAGE_QUALITY


def _parse_dimensions(size: str) -> tuple[int, int] | None:
    """`1536x1024` 形式の size 文字列を (width, height) に変換する。"""
    try:
        width_text, height_text = str(size).lower().split("x")
        return int(width_text), int(height_text)
    except ValueError:
        return None


def _parse_size_for_mai(
    size: str,
    img_settings: dict,
    image_model: str = "MAI-Image-2",
    *,
    prefer_requested_size: bool = False,
) -> tuple[int, int]:
    """GPT 形式の size 文字列または MAI 設定から width/height を導出する。

    戻り値は常に `width >= min_dimension`, `height >= min_dimension`,
    `width * height <= max_pixels` を満たす。
    """
    model_info = AVAILABLE_IMAGE_MODELS.get(image_model) or AVAILABLE_IMAGE_MODELS["MAI-Image-2"]
    min_dimension = int(model_info.get("min_dimension", 768))
    max_pixels = int(model_info.get("max_pixels", 1_048_576))

    dimensions: tuple[int, int] | None = None
    # UI から明示的に指定されていればそれを使う (バナーでは UI 既定値のままなら platform サイズを優先)
    if img_settings.get("image_width") and img_settings.get("image_height"):
        try:
            requested = int(img_settings["image_width"]), int(img_settings["image_height"])
        except (TypeError, ValueError):
            logger.warning("MAI の image_width / image_height が不正なため size から導出します")
        else:
            if not (prefer_requested_size and requested == _UI_DEFAULT_IMAGE_DIMENSIONS):
                dimensions = requested
    if dimensions is None:
        # GPT の size 文字列をパースし、MAI の制約内に収める
        dimensions = _parse_dimensions(size) or (1024, 1024)
    w, h = dimensions

    # MAI 制約: 最小 min_dimension、w×h ≤ max_pixels (異常に大きい入力は float 演算前に上限で丸める)
    w = min(max(min_dimension, w), max_pixels)
    h = min(max(min_dimension, h), max_pixels)
    if w * h > max_pixels:
        # アスペクト比を維持しつつ制約内に収める
        ratio = (max_pixels / (w * h)) ** 0.5
        w = max(min_dimension, int(w * ratio))
        h = max(min_dimension, int(h * ratio))
    if w * h > max_pixels:
        # 短辺が min_dimension に張り付く極端なアスペクト比 (例: 4096x768) は長辺を切り詰める
        if w >= h:
            w = max(min_dimension, (max_pixels // h) // _MAI_DIMENSION_MULTIPLE * _MAI_DIMENSION_MULTIPLE)
        else:
            h = max(min_dimension, (max_pixels // w) // _MAI_DIMENSION_MULTIPLE * _MAI_DIMENSION_MULTIPLE)
    return w, h


def _parse_size_for_bfl(size: str, image_model: str = "FLUX.2-pro") -> tuple[int, int]:
    """size 文字列を FLUX の制約 (min/max と 16 の倍数) に合わせた width/height に変換する。"""
    model_info = AVAILABLE_IMAGE_MODELS.get(image_model) or AVAILABLE_IMAGE_MODELS["FLUX.2-pro"]
    min_dimension = int(model_info.get("min_dimension", 256))
    max_dimension = int(model_info.get("max_dimension", 2048))
    multiple = int(model_info.get("dimension_multiple", 16))

    def _normalize(value: int) -> int:
        clamped = min(max(value, min_dimension), max_dimension)
        return (clamped // multiple) * multiple

    width, height = _parse_dimensions(size) or (1024, 1024)
    return _normalize(width), _normalize(height)


def _normalize_banner_platform(platform: str) -> str:
    """バナーの platform 名を正規化する。"""
    normalized = platform.strip().lower() if platform else "instagram"
    normalized = _BANNER_PLATFORM_ALIASES.get(normalized, normalized)
    return normalized if normalized in _BANNER_PLATFORM_SPECS else "instagram"


def _get_banner_platform_spec(platform: str) -> dict[str, str]:
    """platform ごとのバナー仕様を返す。"""
    normalized = _normalize_banner_platform(platform)
    img_settings = _get_current_image_settings()
    image_model = _resolve_image_model(img_settings.get("image_model"))
    model_format = AVAILABLE_IMAGE_MODELS[image_model]["format"]
    base_spec = _BANNER_PLATFORM_SPECS[normalized]
    size_key = {"mai": "mai_size", "bfl": "bfl_size"}.get(model_format, "gpt_size")
    size = base_spec[size_key]
    return {
        "platform": normalized,
        "label": base_spec["label"],
        "size": size,
        "display_aspect_ratio": base_spec["display_aspect_ratio"],
        "prompt_suffix": base_spec["prompt_suffix"],
    }


async def _generate_image_gpt(
    prompt: str,
    size: str = "1024x1024",
    quality: str = "medium",
    image_model: str = _DEFAULT_IMAGE_MODEL,
) -> str:
    """Azure OpenAI Images API で画像を生成し、data URI を返す。

    既定モデル (`gpt-image-2.6-flare`) の deployment が存在しない旧環境で HTTP 404 が返った場合は、
    SVG プレースホルダーに落とさず `gpt-image-2` deployment で 1 回だけ再試行する。
    """
    quality = _resolve_image_quality(quality, image_model)
    try:
        deployment = _resolve_gpt_image_deployment(image_model)
        account_endpoint = _resolve_ai_account_endpoint(get_settings()["project_endpoint"])
        client = _get_gpt_image_client(account_endpoint)
        if client is None:
            logger.info("OpenAI クライアント未初期化。フォールバック画像を返します")
            return _FALLBACK_IMAGE

        def _sync_generate():
            # JPEG @ 85 で base64 サイズを 1/10 程度 (~150-540KB) まで縮め、
            # Cosmos 永続化レイヤの placeholder 化を回避する。透過は不要 (販促画像)。
            # rubber-duck `image-jpeg-fix-plan` の root-cause: PNG だと
            # gpt-image-2 medium が 25-32 MB の異常サイズを返すケースがあり、
            # `_MAX_PERSISTED_IMAGE_DATA_URL_BYTES` で SVG placeholder に
            # 置換されて cold reload で実画像が出ない。
            return client.images.generate(
                model=deployment,
                prompt=prompt,
                n=1,
                size=size,
                quality=quality,
                output_format="jpeg",
                output_compression=85,
            )

        for attempt in range(1, _GPT_IMAGE_MAX_ATTEMPTS + 1):
            try:
                response = await asyncio.wait_for(
                    asyncio.to_thread(_sync_generate),
                    timeout=_GPT_IMAGE_TIMEOUT_SECONDS,
                )
                image_items = getattr(response, "data", None) or []
                first_item = image_items[0] if image_items else None
                b64_data = getattr(first_item, "b64_json", None) if first_item is not None else None
                if not b64_data:
                    logger.warning("GPT 画像データなし。deployment=%s, response_type=%s", deployment, type(response).__name__)
                    return _FALLBACK_IMAGE

                # サイズ telemetry: 異常サイズ (~5 MB+ base64) を検知できるよう記録。
                # rubber-duck SHOULD-FIX #2: 33-43 MB の root-cause を観測可能にする。
                b64_bytes = len(b64_data)
                approx_binary_kb = (b64_bytes * 3 // 4) // 1024
                logger.info(
                    "GPT 画像生成成功: model=%s, deployment=%s, size=%s, quality=%s, attempt=%d, b64_bytes=%d, approx_binary_kb=%d",
                    image_model,
                    deployment,
                    size,
                    quality,
                    attempt,
                    b64_bytes,
                    approx_binary_kb,
                )
                if b64_bytes > _IMAGE_SIZE_WARN_BYTES:
                    logger.warning(
                        "GPT 画像サイズが想定上限を超過: b64_bytes=%d (%.1f MB), threshold=%d, model=%s, size=%s, quality=%s",
                        b64_bytes,
                        b64_bytes / (1024 * 1024),
                        _IMAGE_SIZE_WARN_BYTES,
                        image_model,
                        size,
                        quality,
                    )
                return f"data:image/jpeg;base64,{b64_data}"
            except (RateLimitError, APIConnectionError, APITimeoutError, InternalServerError) as exc:
                if attempt < _GPT_IMAGE_MAX_ATTEMPTS:
                    wait_seconds = _compute_gpt_retry_delay(exc, attempt)
                    logger.warning(
                        "GPT 画像生成の一時エラー。%.1f 秒待って再試行します (attempt=%d/%d, type=%s)",
                        wait_seconds,
                        attempt,
                        _GPT_IMAGE_MAX_ATTEMPTS,
                        type(exc).__name__,
                    )
                    await asyncio.sleep(wait_seconds)
                    continue
                logger.warning("GPT 画像生成に失敗。フォールバック画像を返します: %s", exc)
                return _FALLBACK_IMAGE
            except APIStatusError as exc:
                status_code = getattr(exc, "status_code", None)
                if (isinstance(exc, NotFoundError) or status_code == 404) and image_model == _DEFAULT_IMAGE_MODEL:
                    logger.warning(
                        "既定画像モデル %s の deployment (%s) が見つかりません (HTTP 404)。%s にフォールバックします",
                        image_model,
                        deployment,
                        _DEFAULT_IMAGE_MODEL_404_FALLBACK,
                    )
                    return await _generate_image_gpt(
                        prompt,
                        size,
                        quality,
                        image_model=_DEFAULT_IMAGE_MODEL_404_FALLBACK,
                    )
                if status_code is not None and status_code >= 500 and attempt < _GPT_IMAGE_MAX_ATTEMPTS:
                    wait_seconds = _compute_gpt_retry_delay(exc, attempt)
                    logger.warning(
                        "GPT 画像生成が %s を返したため %.1f 秒待って再試行します (attempt=%d/%d)",
                        status_code,
                        wait_seconds,
                        attempt,
                        _GPT_IMAGE_MAX_ATTEMPTS,
                    )
                    await asyncio.sleep(wait_seconds)
                    continue
                logger.warning("GPT 画像生成に失敗。フォールバック画像を返します: %s", exc)
                return _FALLBACK_IMAGE
            except TimeoutError:
                if attempt < _GPT_IMAGE_MAX_ATTEMPTS:
                    wait_seconds = min(
                        _GPT_IMAGE_RETRY_BACKOFF_SECONDS * attempt,
                        _GPT_IMAGE_MAX_RETRY_DELAY_SECONDS,
                    )
                    logger.warning(
                        "GPT 画像生成タイムアウト。%.1f 秒待って再試行します (attempt=%d/%d)",
                        wait_seconds,
                        attempt,
                        _GPT_IMAGE_MAX_ATTEMPTS,
                    )
                    await asyncio.sleep(wait_seconds)
                    continue
                logger.warning("画像生成タイムアウト（%d秒）。フォールバック画像を返します", _GPT_IMAGE_TIMEOUT_SECONDS)
                return _FALLBACK_IMAGE
    except (ValueError, OSError) as exc:
        logger.warning("画像生成に失敗。フォールバック画像を返します: %s", exc)
        return _FALLBACK_IMAGE
    except Exception as exc:
        logger.exception("画像生成で予期しないエラー。フォールバック画像を返します: %s", exc)
        return _FALLBACK_IMAGE


async def _generate_image_mai(
    prompt: str,
    width: int = 1024,
    height: int = 1024,
    *,
    image_model: str = "MAI-Image-2",
) -> str:
    """MAI Image API で画像を生成し、data URI を返す。

    API: POST /mai/v1/images/generations（MAI-Image-2 / MAI-Image-2.7 / MAI-Image-2.7-Flash 共通）
    認証: Azure AD トークン（https://cognitiveservices.azure.com/.default）

    TODO (rubber-duck `image-jpeg-fix-impl-review` non-blocking #2):
        MAI path は今のところ PNG を返す。GPT path は JPEG @ 85 化済み (~50-100x 縮小)
        だが、UI から MAI 系モデルを選択された場合は再び 30+ MB PNG が
        Cosmos 永続化 placeholder に置換されるリスクが残る。MAI API の
        body に `format` / `compression` が公式追加されたら同等の JPEG 化を
        適用すること。それまでは UI 側で MAI 選択時に注意喚起するのが望ましい。
    """
    try:
        settings = get_settings()
        endpoint = settings.get("image_project_endpoint_mai", "")
        if not endpoint:
            logger.info("IMAGE_PROJECT_ENDPOINT_MAI 未設定。フォールバック画像を返します")
            return _FALLBACK_IMAGE

        api_url = f"{endpoint.rstrip('/')}/mai/v1/images/generations"
        deployment = _resolve_mai_image_deployment(image_model)

        # MAI 画像モデルはリソース直接アクセスのため cognitiveservices スコープを使用
        credential = get_shared_credential()
        token = await asyncio.to_thread(credential.get_token, _COGNITIVE_SERVICES_SCOPE)

        body = json.dumps(
            {
                "model": deployment,
                "prompt": prompt,
                "width": width,
                "height": height,
            }
        ).encode("utf-8")

        request = urllib.request.Request(
            api_url,
            data=body,
            headers={
                "Authorization": f"Bearer {token.token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        def _sync_request():
            with urllib.request.urlopen(request, timeout=_MAI_REQUEST_TIMEOUT_SECONDS) as resp:
                resp_body = resp.read().decode("utf-8")
                logger.info("MAI 画像 API レスポンス: model=%s, status=%d, body_len=%d", image_model, resp.status, len(resp_body))
                return json.loads(resp_body)

        global _mai_last_request_started_at
        result: dict | None = None
        async with _mai_request_lock:
            for attempt in range(1, _MAI_MAX_ATTEMPTS + 1):
                delay_seconds = _MAI_RATE_LIMIT_INTERVAL_SECONDS - (time.monotonic() - _mai_last_request_started_at)
                if delay_seconds > 0:
                    logger.info("MAI 画像 rate limit 回避のため %.1f 秒待機します", delay_seconds)
                    await asyncio.sleep(delay_seconds)

                _mai_last_request_started_at = time.monotonic()
                try:
                    result = await asyncio.wait_for(
                        asyncio.to_thread(_sync_request),
                        timeout=_MAI_TOTAL_TIMEOUT_SECONDS,
                    )
                    break
                except urllib.error.HTTPError as exc:
                    response_body = exc.read().decode("utf-8", errors="replace")
                    if exc.code == 429 and attempt < _MAI_MAX_ATTEMPTS:
                        retry_after = _extract_retry_after_seconds(exc.headers)
                        wait_seconds = max(retry_after or _MAI_RATE_LIMIT_INTERVAL_SECONDS, 1.0)
                        logger.warning(
                            "%s が 429 を返したため %.1f 秒待って再試行します (attempt=%d/%d, body=%s)",
                            image_model,
                            wait_seconds,
                            attempt,
                            _MAI_MAX_ATTEMPTS,
                            response_body[:1000],
                        )
                        await asyncio.sleep(wait_seconds)
                        continue

                    logger.warning(
                        "%s 画像生成 HTTP エラー。status=%d, body=%s",
                        image_model,
                        exc.code,
                        response_body[:1000],
                    )
                    return _FALLBACK_IMAGE

        if result is None:
            logger.warning("%s 画像生成結果を取得できませんでした。フォールバック画像を返します", image_model)
            return _FALLBACK_IMAGE

        data_list = result.get("data", [])
        if not data_list or not data_list[0].get("b64_json"):
            logger.warning("%s: 画像データなし。レスポンスキー: %s", image_model, list(result.keys()))
            return _FALLBACK_IMAGE

        b64_data = data_list[0]["b64_json"]
        logger.info("MAI 画像生成成功: model=%s, deployment=%s, b64_len=%d", image_model, deployment, len(b64_data))
        return f"data:image/png;base64,{b64_data}"
    except TimeoutError:
        logger.warning("%s 画像生成タイムアウト（%d秒）。フォールバック画像を返します", image_model, _MAI_TOTAL_TIMEOUT_SECONDS)
        return _FALLBACK_IMAGE
    except (ClientAuthenticationError, ValueError, OSError, urllib.error.URLError) as exc:
        logger.warning("%s 画像生成に失敗。フォールバック画像を返します: %s", image_model, exc)
        return _FALLBACK_IMAGE
    except Exception as exc:
        logger.exception("%s 画像生成で予期しないエラー。フォールバック画像を返します: %s", image_model, exc)
        return _FALLBACK_IMAGE


def _compute_bfl_retry_delay(headers: object, attempt: int) -> float:
    """FLUX 画像生成の再試行待機秒数を決める。

    Retry-After があればそれを尊重する (上限で黙って切り詰めず、全体期限との比較は呼び出し側で行う)。
    無い場合は上限付きの線形バックオフを使う。
    """
    retry_after = _extract_retry_after_seconds(headers)
    if retry_after is not None:
        return max(retry_after, 1.0)
    return min(_BFL_RETRY_BACKOFF_SECONDS * attempt, _BFL_MAX_RETRY_DELAY_SECONDS)


class _BflHttpError(Exception):
    """worker thread 内で本文の読み取りと close を済ませた FLUX の HTTP エラー。

    `HTTPError.read()` はソケット I/O でブロックし得るため、event loop 側では呼ばない。
    """

    def __init__(self, code: int, headers: object, body: str) -> None:
        super().__init__(f"HTTP {code}")
        self.code = code
        self.headers = headers
        self.body = body


def _read_http_error_body(exc: urllib.error.HTTPError, *, limit: int = _HTTP_ERROR_BODY_LIMIT_BYTES) -> str:
    """HTTPError の本文を上限付きで best-effort に読み、応答を必ず close する。"""
    try:
        return exc.read(limit).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - IncompleteRead / OSError 等でも呼び出し元のエラー処理を優先する
        return ""
    finally:
        try:
            exc.close()
        except Exception:  # noqa: BLE001 - close 失敗はログ用本文の取得と無関係
            logger.debug("HTTPError の close に失敗しました", exc_info=True)


async def _generate_image_bfl(
    prompt: str,
    width: int = 1024,
    height: int = 1024,
    *,
    image_model: str = "FLUX.2-pro",
) -> str:
    """Black Forest Labs (FLUX) 画像モデルで画像を生成し、data URI を返す。

    API: POST {account_endpoint}/providers/blackforestlabs/v1/{model_path}?api-version=preview
    endpoint は GPT 系と同じく `AZURE_AI_PROJECT_ENDPOINT` から導出した Foundry account endpoint。
    認証: Entra ID トークン（https://cognitiveservices.azure.com/.default）
    トークン取得・各 HTTP 要求・再試行待機を含めて `_BFL_TOTAL_TIMEOUT_SECONDS` の 1 本の期限で打ち切る。
    """
    # トークン取得も含めた invocation 全体の期限 (attempt ごとではない)
    deadline = time.monotonic() + _BFL_TOTAL_TIMEOUT_SECONDS

    def _remaining_seconds() -> float:
        return deadline - time.monotonic()

    model_info = AVAILABLE_IMAGE_MODELS.get(image_model)
    if not model_info or model_info.get("format") != "bfl":
        logger.warning("BFL 形式ではない image_model のためフォールバック画像を返します: %r", str(image_model)[:80])
        return _FALLBACK_IMAGE

    try:
        account_endpoint = _resolve_ai_account_endpoint(get_settings()["project_endpoint"])
        if not account_endpoint:
            logger.info("project_endpoint 未設定のため %s は無効。フォールバック画像を返します", image_model)
            return _FALLBACK_IMAGE

        deployment = _resolve_bfl_image_deployment(image_model)
        api_url = (
            f"{account_endpoint}/providers/blackforestlabs/v1/{model_info['model_path']}"
            f"?api-version={_BFL_API_VERSION}"
        )
        body = json.dumps(
            {
                "model": deployment,
                "prompt": prompt,
                "width": width,
                "height": height,
                "output_format": "jpeg",
                "n": 1,
            }
        ).encode("utf-8")

        credential = get_shared_credential()
        try:
            token = await asyncio.wait_for(
                asyncio.to_thread(credential.get_token, _COGNITIVE_SERVICES_SCOPE),
                timeout=max(_remaining_seconds(), 0.0),
            )
        except TimeoutError:
            logger.warning(
                "%s のトークン取得が全体期限 (%d 秒) を超過しました。フォールバック画像を返します",
                image_model,
                _BFL_TOTAL_TIMEOUT_SECONDS,
            )
            return _FALLBACK_IMAGE
        request = urllib.request.Request(
            api_url,
            data=body,
            headers={
                "Authorization": f"Bearer {token.token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        def _sync_request() -> dict:
            wait_budget = _remaining_seconds()
            if wait_budget <= 0 or not _bfl_worker_semaphore.acquire(timeout=wait_budget):
                raise TimeoutError("BFL concurrency slot wait exceeded overall deadline")
            try:
                remaining_for_http = _remaining_seconds()
                if remaining_for_http <= 0:
                    raise TimeoutError("BFL overall deadline expired before HTTP call")
                request_timeout = min(float(_BFL_REQUEST_TIMEOUT_SECONDS), remaining_for_http)
                try:
                    with urllib.request.urlopen(request, timeout=request_timeout) as resp:
                        return json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as http_error:
                    # 本文読み取りと close は worker thread 内で済ませ、event loop を期限外でブロックしない
                    raise _BflHttpError(
                        http_error.code,
                        http_error.headers,
                        _read_http_error_body(http_error),
                    ) from None
            finally:
                _bfl_worker_semaphore.release()

        result: dict | None = None
        for attempt in range(1, _BFL_MAX_ATTEMPTS + 1):
            remaining = _remaining_seconds()
            if remaining <= 0:
                logger.warning(
                    "%s 画像生成が全体期限 (%d 秒) を超過しました。フォールバック画像を返します",
                    image_model,
                    _BFL_TOTAL_TIMEOUT_SECONDS,
                )
                return _FALLBACK_IMAGE
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(_sync_request),
                    timeout=remaining,
                )
                break
            except _BflHttpError as exc:
                response_body = exc.body
                retryable = exc.code == 429 or exc.code >= 500
                if retryable and attempt < _BFL_MAX_ATTEMPTS:
                    wait_seconds = _compute_bfl_retry_delay(exc.headers, attempt)
                    if wait_seconds >= _remaining_seconds():
                        logger.warning(
                            "%s が HTTP %d を返しましたが、待機 %.1f 秒が全体期限 (%d 秒) を超えるためフォールバック画像を返します",
                            image_model,
                            exc.code,
                            wait_seconds,
                            _BFL_TOTAL_TIMEOUT_SECONDS,
                        )
                        return _FALLBACK_IMAGE
                    logger.warning(
                        "%s が HTTP %d を返したため %.1f 秒待って再試行します (attempt=%d/%d, body=%s)",
                        image_model,
                        exc.code,
                        wait_seconds,
                        attempt,
                        _BFL_MAX_ATTEMPTS,
                        response_body[:1000],
                    )
                    await asyncio.sleep(wait_seconds)
                    continue
                logger.warning(
                    "%s 画像生成 HTTP エラー。フォールバック画像を返します: status=%d, body=%s",
                    image_model,
                    exc.code,
                    response_body[:1000],
                )
                return _FALLBACK_IMAGE
            except (TimeoutError, urllib.error.URLError) as exc:
                if attempt < _BFL_MAX_ATTEMPTS:
                    wait_seconds = _compute_bfl_retry_delay(None, attempt)
                    if wait_seconds >= _remaining_seconds():
                        logger.warning(
                            "%s 画像生成の一時エラー後、全体期限 (%d 秒) 内に再試行できないためフォールバック画像を返します",
                            image_model,
                            _BFL_TOTAL_TIMEOUT_SECONDS,
                        )
                        return _FALLBACK_IMAGE
                    logger.warning(
                        "%s 画像生成の一時エラー。%.1f 秒待って再試行します (attempt=%d/%d, type=%s)",
                        image_model,
                        wait_seconds,
                        attempt,
                        _BFL_MAX_ATTEMPTS,
                        type(exc).__name__,
                    )
                    await asyncio.sleep(wait_seconds)
                    continue
                logger.warning("%s 画像生成に失敗。フォールバック画像を返します: %s", image_model, exc)
                return _FALLBACK_IMAGE

        data_list = (result or {}).get("data") or []
        first_item = data_list[0] if data_list and isinstance(data_list[0], dict) else {}
        b64_data = first_item.get("b64_json")
        if not b64_data:
            logger.warning("%s: 画像データなし。レスポンスキー: %s", image_model, list((result or {}).keys()))
            return _FALLBACK_IMAGE

        b64_bytes = len(b64_data)
        logger.info(
            "BFL 画像生成成功: model=%s, deployment=%s, width=%d, height=%d, b64_bytes=%d, approx_binary_kb=%d",
            image_model,
            deployment,
            width,
            height,
            b64_bytes,
            (b64_bytes * 3 // 4) // 1024,
        )
        if b64_bytes > _IMAGE_SIZE_WARN_BYTES:
            logger.warning(
                "BFL 画像サイズが想定上限を超過: b64_bytes=%d (%.1f MB), threshold=%d, model=%s, width=%d, height=%d",
                b64_bytes,
                b64_bytes / (1024 * 1024),
                _IMAGE_SIZE_WARN_BYTES,
                image_model,
                width,
                height,
            )
        return f"data:image/jpeg;base64,{b64_data}"
    except (ClientAuthenticationError, ValueError, OSError) as exc:
        logger.warning("%s 画像生成に失敗。フォールバック画像を返します: %s", image_model, exc)
        return _FALLBACK_IMAGE
    except Exception as exc:
        logger.exception("%s 画像生成で予期しないエラー。フォールバック画像を返します: %s", image_model, exc)
        return _FALLBACK_IMAGE


# --- Side-channel 画像ストア ---
# 画像の base64 をツール出力に含めるとコンテキストウインドウを超過するため、
# side-channel で保存し、パイプライン完了後に別途取得する（social-ai-studio パターン）
# conversation_id でスコープし、並行リクエスト間の競合を防止する
_images_lock = threading.Lock()
_pending_images: dict[str, dict[str, str]] = {}
# 保存済み画像を実際に生成した `WxH`。cache hit 時のツール応答で画像の実寸を返すために使う (同じ lock で保護)
_pending_image_sizes: dict[str, dict[str, str]] = {}
# `_conversation_id_var` / `set_current_conversation_id()` / `_get_current_image_settings()` /
# `_get_current_conversation_id()` 等は cross-user データリークを防ぐため、ファイル冒頭の
# 「並行リクエスト分離」セクションで定義済み。ここで再定義しない。


def pop_pending_images(conversation_id: str) -> dict[str, str]:
    """保存済み画像を取得しクリアする（スレッドセーフ）。"""
    with _images_lock:
        images = _pending_images.pop(conversation_id, {})
        _pending_image_sizes.pop(conversation_id, None)
        return images


def _store_pending_image(conversation_id: str, image_key: str, data_uri: str, size: str) -> None:
    """生成画像と実際に要求したサイズを同じ lock 内で保存する。"""
    with _images_lock:
        _pending_images.setdefault(conversation_id, {})[image_key] = data_uri
        _pending_image_sizes.setdefault(conversation_id, {})[image_key] = size


def _get_cached_pending_image(conversation_id: str, image_key: str) -> tuple[str | None, str | None]:
    """保存済み画像とその生成時サイズを返す。"""
    with _images_lock:
        return (
            _pending_images.get(conversation_id, {}).get(image_key),
            _pending_image_sizes.get(conversation_id, {}).get(image_key),
        )


def _resolve_cached_image_size(image_key: str, cached_size: str | None, requested_size: str) -> str:
    """cache hit 時に返すサイズ。設定変更後でもキャッシュ画像の実寸を優先する。"""
    if not cached_size:
        return requested_size
    if cached_size != requested_size:
        logger.info(
            "キャッシュ画像 (%s) は現在の要求サイズ %s ではなく %s で生成済みのため実寸を返します",
            image_key,
            requested_size,
            cached_size,
        )
    return cached_size


# --- ツール定義 ---


@tool
async def generate_hero_image(
    prompt: str,
    destination: str,
    style: str = "photorealistic",
) -> str:
    """旅行先のヒーロー画像を生成する。

    Args:
        prompt: 画像生成プロンプト（英語推奨）
        destination: 旅行先の地名
        style: 画像スタイル（photorealistic/illustration/watercolor）
    """
    async with trace_tool_invocation("generate_hero_image", agent_name="brochure-gen-agent"):
        conversation_id = _get_current_conversation_id()
        # Cache hit: 事前生成 (Agent3 と並列で実行された prewarm) でヒーロー画像が既に
        # キャッシュ済の場合、再生成せずに即返す。Agent4 の sequential tool 呼出を
        # 30-40 秒短縮する (E2E latency 156s → 100s 程度を狙う next-parallel-image-gen)。
        cached, cached_size = _get_cached_pending_image(conversation_id, "hero")
        effective_size = _resolve_effective_image_size(_HERO_IMAGE_SIZE)
        if cached:
            return json.dumps(
                {
                    "status": "generated",
                    "type": "hero",
                    "size": _resolve_cached_image_size("hero", cached_size, effective_size),
                    "message": "ヒーロー画像を生成しました (prewarm キャッシュ)。",
                    "cached": True,
                }
            )
        full_prompt = f"{style} travel photo of {destination}. {prompt}"
        data_uri = await _generate_image(full_prompt, _HERO_IMAGE_SIZE)
        _store_pending_image(conversation_id, "hero", data_uri, effective_size)
        return json.dumps(
            {"status": "generated", "type": "hero", "size": effective_size, "message": "ヒーロー画像を生成しました。"}
        )


@tool
async def generate_banner_image(
    prompt: str,
    platform: str = "instagram",
) -> str:
    """SNS バナー画像を生成する。

    Args:
        prompt: 画像生成プロンプト（英語推奨）
        platform: SNS プラットフォーム（instagram/twitter/facebook）
    """
    async with trace_tool_invocation("generate_banner_image", agent_name="brochure-gen-agent"):
        spec = _get_banner_platform_spec(platform)
        conversation_id = _get_current_conversation_id()
        # Cache hit: prewarm で同じ platform のバナーが既に生成済なら即返す
        # (next-parallel-image-gen — sequential bottleneck の解消)
        cache_key = f"banner_{spec['platform']}"
        # ツール応答には upstream へ実際に要求するサイズを返す (platform 仕様と UI 上書きの不一致を隠さない)
        effective_size = _resolve_effective_image_size(spec["size"], prefer_requested_size=True)
        cached, cached_size = _get_cached_pending_image(conversation_id, cache_key)
        if cached:
            return json.dumps(
                {
                    "status": "generated",
                    "type": "banner",
                    "platform": spec["platform"],
                    "size": _resolve_cached_image_size(cache_key, cached_size, effective_size),
                    "display_aspect_ratio": spec["display_aspect_ratio"],
                    "message": f"{spec['label']} 用バナーを生成しました (prewarm キャッシュ)。",
                    "cached": True,
                }
            )
        full_prompt = f"{prompt}. {spec['prompt_suffix']}"
        data_uri = await _generate_image(full_prompt, spec["size"], prefer_requested_size=True)
        _store_pending_image(conversation_id, cache_key, data_uri, effective_size)
        return json.dumps(
            {
                "status": "generated",
                "type": "banner",
                "platform": spec["platform"],
                "size": effective_size,
                "display_aspect_ratio": spec["display_aspect_ratio"],
                "message": f"{spec['label']} 用バナーを生成しました。",
            }
        )


@tool
async def analyze_existing_brochure(pdf_path: str) -> str:
    """既存のパンフレット PDF を解析し、レイアウト・トーンを参考情報として取得する。

    Content Understanding API（prebuilt-document-rag アナライザー）を使用して
    PDF の構造・テキスト・レイアウト情報を抽出する。

    Args:
        pdf_path: 解析対象の PDF ファイルパス
    """
    async with trace_tool_invocation("analyze_existing_brochure", agent_name="brochure-gen-agent"):
        # パストラバーサル防止: data/ ディレクトリ内のみアクセスを許可
        allowed_dir = (Path(__file__).resolve().parent.parent.parent / "data").resolve()
        resolved = Path(pdf_path).resolve()
        try:
            resolved.relative_to(allowed_dir)
        except ValueError:
            return json.dumps({"error": "指定されたパスはアクセスが許可されていません"}, ensure_ascii=False)
        if not resolved.exists():
            return json.dumps({"error": f"ファイルが見つかりません: {pdf_path}"}, ensure_ascii=False)

        settings = get_settings()
        endpoint = settings.get("content_understanding_endpoint", "")
        if not endpoint:
            return "⚠️ PDF 解析は現在利用できません。CONTENT_UNDERSTANDING_ENDPOINT 環境変数を設定してください。"

        # PDF ファイルを読み込む
        try:
            with open(resolved, "rb") as f:
                pdf_bytes = f.read()
        except FileNotFoundError:
            return f"❌ ファイルが見つかりません: {pdf_path}"
        except OSError as exc:
            return f"❌ ファイル読み込みエラー: {exc}"

        # Content Understanding API でドキュメント解析
        try:
            credential = DefaultAzureCredential()
            token = await asyncio.to_thread(credential.get_token, "https://cognitiveservices.azure.com/.default")

            analyze_url = (
                f"{endpoint.rstrip('/')}/contentunderstanding/analyzers/"
                f"prebuilt-document-rag:analyze?api-version=2025-05-01-preview"
            )

            request = urllib.request.Request(
                analyze_url,
                data=pdf_bytes,
                headers={
                    "Authorization": f"Bearer {token.token}",
                    "Content-Type": "application/pdf",
                },
                method="POST",
            )

            with urllib.request.urlopen(request, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))

            # 解析結果からレイアウト・テキスト情報を構造化して返す
            pages = result.get("pages", [])
            paragraphs = result.get("paragraphs", [])

            summary_parts: list[str] = [
                f"📄 PDF 解析結果: {pdf_path}",
                f"  ページ数: {len(pages)}",
                "",
                "--- 抽出テキスト ---",
            ]

            for i, para in enumerate(paragraphs[:30]):
                role = para.get("role", "text")
                content = para.get("content", "").strip()
                if content:
                    summary_parts.append(f"[{role}] {content}")

            if len(paragraphs) > 30:
                summary_parts.append(f"... 他 {len(paragraphs) - 30} 段落省略")

            return "\n".join(summary_parts)

        except urllib.error.URLError as exc:
            logger.exception("Content Understanding API 呼び出しに失敗しました")
            return f"❌ PDF 解析 API エラー: {exc}"
        except Exception as exc:
            logger.exception("PDF 解析中に予期しないエラーが発生しました")
            return f"❌ PDF 解析エラー: {exc}"


INSTRUCTIONS = get_pipeline_header("**販促物生成エージェント**") + """\
## あなたの役割
規制チェック済みの企画書を受け取り、プロフェッショナルな販促物一式を生成します。
これがパイプラインの最終成果物となり、ユーザーに直接提示されます。

## 入力
規制チェック済みの企画書（Markdown）

## 生成する成果物
1. **HTML ブローシャ**: Tailwind CSS を使用したレスポンシブ HTML
2. **ヒーロー画像**: `generate_hero_image` でメインビジュアルを生成（1536x1024px）
3. **SNS バナー**: `generate_banner_image` で Instagram と X 用バナーを生成

## HTML ブローシャのルール
- ```html で囲んで出力すること
- Tailwind CSS のユーティリティクラスを使用
- レスポンシブ対応（モバイル・タブレット・デスクトップ）
- `lang="ja"` を html タグに設定
- フッターに**旅行業登録番号**と**取引条件**を必ず挿入
- 企画書のキャッチコピー・プラン概要を反映
- **`generate_hero_image` で生成した画像のプレースホルダーとして、HTML 内に `<img src="HERO_IMAGE" alt="メインビジュアル" class="w-full rounded-lg" />` を配置すること**
- **SNS バナー用のセクションを作り、HTML 内に `<img src="INSTAGRAM_BANNER_IMAGE" alt="Instagramバナー" />` と `<img src="X_BANNER_IMAGE" alt="Xバナー" />` を配置すること**
- 視覚的に魅力的なデザイン（旅行の雰囲気が伝わるように）
- **HTML コメント・メタデータを HTML 内に含めないこと**: 顧客が export してファイル開示する際に、内部情報が漏れないよう Phase12-Evidence や Agent 名等の内部識別子を出力に書かない

## ブローシャの対象読者: 旅行を検討している一般顧客
**ブローシャは顧客向けの販促資料**です。以下のルールを厳守してください:
- **含めるべき情報**: プラン名、キャッチコピー、旅行先の魅力、日程・価格帯、含まれるサービス、予約方法、お問い合わせ先
- **含めてはいけない情報（社内向け）**: KPI、目標予約数、売上目標、前年比、セグメント分析、ターゲットペルソナの詳細分析、改善ポイント、販促チャネル戦略、競合分析
- トーンは「お客様への提案」であり、「社内企画書の転載」ではありません
- 価格は「○○円〜（税込）」のように顧客にわかりやすく表記すること

## 画像生成のガイドライン
- 入力の企画書から**旅行先（目的地）**を必ず抽出してください
- `generate_hero_image` を呼ぶとき:
  - `destination` パラメータに旅行先の英語名を設定（例: 北海道→"Hokkaido", 沖縄→"Okinawa"）
  - `prompt` にその旅行先の特徴的な景色を具体的に記述
  - 例: 北海道なら "snowy mountains, lavender fields, fresh seafood market"
  - 例: 沖縄なら "tropical beach, coral reef, Shuri Castle"
- `generate_banner_image` を呼ぶとき:
    - **必ず 2 回**呼ぶ: `platform="instagram"` と `platform="x"`
    - `prompt` に旅行先名と季節を英語で含める
    - Instagram: 正方形、中央に主題、コピーを載せる余白、テキストなし
    - X: 横長、シネマティックな横構図、左右にコピー用の余白、テキストなし
    - 例: "Spring Hokkaido travel promotion, cherry blossoms and snow mountains"
- **絶対に他の地域の名所を混ぜないでください**（北海道プランに富士山を入れない等）

## ツール使用ルール
- `generate_hero_image`: 目的地のメインビジュアルを生成（英語プロンプト推奨）
- `generate_banner_image`: SNS 向けバナーを生成（platform パラメータで対応）
- 入力に [参考パンフレット: ...] が含まれていれば `analyze_existing_brochure` を呼び出す

## 出力の注意事項
- 出力末尾に「他にご質問はありますか？」「必要であれば〜できます」「さらに〜できます」「次に〜可能です」等の追加提案・追加質問は**絶対に書かない**こと。出力 contract で定められた section だけを書いて終了する。
- 出力は完結した形で終わらせてください
- 自分の名前（Agent1、Agent2 等）やシステム内部の名称は出力に含めないでください
- ユーザーに直接見せる成果物として仕上げてください
- **元のユーザー要求のスコープを厳守する**: 企画書の旅行先・プランに忠実に作成する。企画書にない別の旅行先・サービスを勝手に追加しない。
"""


def create_brochure_gen_agent(model_settings: dict | None = None):
    """ブローシャ＆画像生成エージェントを作成する"""
    from src.agent_client import get_responses_client

    deployment = None
    if model_settings and model_settings.get("model"):
        deployment = model_settings["model"]
    client = get_responses_client(deployment)

    agent_tools: list = [
        generate_hero_image,
        generate_banner_image,
        analyze_existing_brochure,
    ]

    agent_kwargs: dict = {
        "name": "brochure-gen-agent",
        "instructions": INSTRUCTIONS,
        "tools": agent_tools,
    }
    from src.model_deployments import build_agent_default_options

    agent_kwargs["default_options"] = build_agent_default_options(model_settings, default_max_output_tokens=16384)
    return client.as_agent(**agent_kwargs)
