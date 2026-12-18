"""リクエストから会話所有者識別子を導出する。"""

import base64
import hashlib
import hmac
import json
import math
import time
from typing import Literal, NotRequired, TypedDict

from fastapi import Request

from src.config import AppSettings, get_settings

IdentityErrorCode = Literal["missing_token", "invalid_token", "identity_mismatch", "untrusted_token"]
_TRUE_VALUES = {"1", "true", "yes", "y", "on", "enabled"}
DELEGATED_USER_ID_PREFIX = "user-"
_MAX_ROLE_CLAIMS = 50
# 信頼境界（APIM 等）とアプリ間の時計ずれとして許容する秒数
_EXPIRY_CLOCK_SKEW_SECONDS = 30


class RequestIdentity(TypedDict):
    """リクエスト単位の呼び出し元情報。

    `roles` は Entra アプリロール claim、`aud` / `iss` はトークンの宛先・発行者（匿名・旧呼び出し元では省略可）。
    `exp_valid` は `exp` claim が有限の数値で現在時刻（時計ずれ許容後）以降の場合だけ True（`exp` なしは False）。
    `iss_valid` は `iss` claim が Microsoft Entra ID の正規のテナント発行者 URL（v2.0 / v1）と完全一致する場合だけ True。
    """

    user_id: str
    auth_mode: Literal["delegated", "anonymous"]
    oid: str
    tid: str
    upn: str
    auth_error: IdentityErrorCode | None
    roles: NotRequired[list[str]]
    aud: NotRequired[str]
    iss: NotRequired[str]
    exp_valid: NotRequired[bool]
    iss_valid: NotRequired[bool]


class RequestIdentityError(Exception):
    """owner 境界で認証済み identity が必要なときのエラー。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _sanitize_text(value: object) -> str:
    """ヘッダー・claim 由来文字列を軽量に正規化する。"""
    return str(value).strip() if value is not None else ""


def _build_user_id(oid: str, tid: str) -> str:
    """oid/tid 由来の安定した user_id を返す。"""
    digest = hashlib.sha256(f"{tid}:{oid}".encode("utf-8")).hexdigest()[:32]
    return f"{DELEGATED_USER_ID_PREFIX}{digest}"


def is_delegated_owner_id(owner_id: str) -> bool:
    """所有者 ID が Entra ID 認証済み利用者（oid/tid 由来）のものかを返す（匿名 Cookie 由来は `anon-`）。"""
    return (owner_id or "").startswith(DELEGATED_USER_ID_PREFIX)


def _role_claims(claims: dict[str, object]) -> list[str]:
    """Entra アプリロール（`roles` claim）を返す。

    文字列だけの配列（上限件数以内）以外は不正な claim として空にする（文字列単体・数値などとの混在・上限超過の配列を
    一部だけ採用しない）。
    """
    raw = claims.get("roles")
    if not isinstance(raw, list) or len(raw) > _MAX_ROLE_CLAIMS or not all(isinstance(role, str) for role in raw):
        return []
    return [role.strip() for role in raw if role.strip()]


def _exp_status(claims: dict[str, object]) -> tuple[bool, bool]:
    """`exp` claim の (不正または期限切れか, 有効な期限か) を返す。

    `exp` がない場合は (False, False)。ある場合は bool 以外の有限の int / float で、時計ずれ許容後も現在時刻以降のときだけ有効。
    """
    if "exp" not in claims:
        return False, False
    raw_exp = claims["exp"]
    if isinstance(raw_exp, bool) or not isinstance(raw_exp, (int, float)):
        return True, False
    try:
        # float に収まらない巨大な整数（10**400 等）は OverflowError になるため不正扱いにする
        exp = float(raw_exp)
    except (ValueError, TypeError, OverflowError):
        return True, False
    if not math.isfinite(exp):
        return True, False
    if exp < time.time() - _EXPIRY_CLOCK_SKEW_SECONDS:
        return True, False
    return False, True


def _is_canonical_entra_issuer(issuer: object, tenant_id: str) -> bool:
    """`iss` が指定テナントの Microsoft Entra ID 正規発行者 URL と完全一致するかを返す（大文字小文字は区別しない）。

    受け付けるのは `https://login.microsoftonline.com/{tid}/v2.0`（末尾スラッシュ任意）と `https://sts.windows.net/{tid}/` だけ。
    テナント ID を含むだけの任意の URL（`https://evil.example/{tid}` 等）は一致とみなさない。
    """
    tenant = (tenant_id or "").strip().lower()
    if not tenant or not isinstance(issuer, str):
        return False
    candidate = issuer.strip().lower()
    v2_issuer = f"https://login.microsoftonline.com/{tenant}/v2.0"
    return candidate in {v2_issuer, f"{v2_issuer}/", f"https://sts.windows.net/{tenant}/"}


def _build_anonymous_user_id(request: Request) -> str:
    """認証なしリクエスト向けの匿名 user_id を返す。

    優先順位 (next-anonymous-auth-replacement, 2026-05-02):
      1. `request.state.tm_session_id` (cookie 由来、安定) — 推奨
         ただし真の str かつ >= 16 chars のみ採用 (test fixture の MagicMock や
         malformed 値による誤判定を防ぐ — rubber-duck cookie-impl-review)
      2. fingerprint (IP + UA + Accept-Language) — legacy fallback only
         (fingerprint shift で APPROVAL_CONTEXT_NOT_FOUND を引き起こすため)

    cookie 経路は session_cookie_middleware が /api/* リクエストに対してのみ
    request.state.tm_session_id をセットする。それ以外 (テスト fixture や
    static 経由の test client) では fingerprint fallback で互換性維持。
    """
    session_id = ""
    state = getattr(request, "state", None)
    if state is not None:
        raw = getattr(state, "tm_session_id", "")
        if isinstance(raw, str):
            stripped = raw.strip()
            # token_urlsafe(32) → ~43 chars。短すぎる文字列は怪しいので fallback
            if len(stripped) >= 16:
                session_id = stripped
    if session_id:
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]
        return f"anon-{digest}"

    forwarded_for = _sanitize_text(request.headers.get("x-forwarded-for"))
    client_host = _sanitize_text(getattr(request.client, "host", ""))
    user_agent = _sanitize_text(request.headers.get("user-agent"))
    accept_language = _sanitize_text(request.headers.get("accept-language"))
    fingerprint = "|".join(value for value in (forwarded_for, client_host, user_agent, accept_language) if value)
    if not fingerprint:
        fingerprint = "anonymous"
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:32]
    return f"anon-{digest}"


def _decode_jwt_payload(token: str) -> dict[str, object]:
    """署名検証済み前提の JWT payload をデコードする。"""
    parts = token.split(".")
    if len(parts) != 3:
        return {}

    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        decoded = base64.urlsafe_b64decode(f"{payload}{padding}".encode("utf-8")).decode("utf-8")
        data = json.loads(decoded)
    except (ValueError, TypeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _parse_bool_setting(value: str | None) -> bool:
    """環境変数由来の文字列を bool として解釈する。"""
    return (value or "").strip().lower() in _TRUE_VALUES


def _setting(settings: AppSettings, key: str) -> str:
    """TypedDict の追加設定をテスト用部分 dict でも安全に読む。"""
    return str(settings.get(key, ""))


def owner_authentication_required(settings: AppSettings | None = None) -> bool:
    """owner-scoped API で認証済み identity が必要かを返す。"""
    resolved = settings or get_settings()
    return _parse_bool_setting(_setting(resolved, "require_authenticated_owner"))


def _has_trusted_auth_boundary(request: Request, settings: AppSettings) -> bool:
    """署名検証済み bearer claims として扱える運用境界かを判定する。"""
    if _parse_bool_setting(_setting(settings, "trust_auth_header_claims")):
        return True

    header_name = _sanitize_text(_setting(settings, "trusted_auth_header_name"))
    if not header_name:
        return False

    actual_value = _sanitize_text(request.headers.get(header_name))
    if not actual_value:
        return False

    expected_value = _sanitize_text(_setting(settings, "trusted_auth_header_value"))
    if not expected_value:
        # fail-closed: header_name は設定されているのに secret 値が無いと、
        # 任意の値を持つ偽 header で trust 境界を成立させてしまう (footgun)。
        # secret 値が設定されているときだけ定数時間比較で trust する。
        return False
    return hmac.compare_digest(actual_value, expected_value)


def _raise_owner_boundary_error(auth_error: IdentityErrorCode) -> None:
    """owner 境界違反を HTTP レイヤーで扱える例外へ変換する。"""
    if auth_error == "identity_mismatch":
        raise RequestIdentityError(403, "IDENTITY_MISMATCH", "認証されたユーザーの tenant が一致しません")
    if auth_error == "invalid_token":
        raise RequestIdentityError(401, "INVALID_AUTH_TOKEN", "有効な認証トークンが必要です")
    if auth_error == "untrusted_token":
        raise RequestIdentityError(
            401,
            "AUTH_HEADER_UNTRUSTED",
            "Authorization claims are not trusted by the configured authentication boundary",
        )
    raise RequestIdentityError(401, "AUTHENTICATION_REQUIRED", "認証が必要です")


def request_has_bearer_token(request: Request) -> bool:
    """Authorization Bearer の有無を返す。"""
    authorization = _sanitize_text(request.headers.get("authorization"))
    return authorization.lower().startswith("bearer ")


def extract_request_identity(
    request: Request,
    *,
    expected_tenant_id: str = "",
    enforce_owner_boundary: bool = False,
) -> RequestIdentity:
    """Bearer token または匿名フォールバックから呼び出し元を解決する。"""
    settings = get_settings()
    require_owner_identity = enforce_owner_boundary and owner_authentication_required(settings)
    anonymous_identity: RequestIdentity = {
        "user_id": _build_anonymous_user_id(request),
        "auth_mode": "anonymous",
        "oid": "",
        "tid": "",
        "upn": "",
        "auth_error": "missing_token",
    }

    if not request_has_bearer_token(request):
        if require_owner_identity:
            _raise_owner_boundary_error("missing_token")
        return anonymous_identity

    if not _has_trusted_auth_boundary(request, settings):
        untrusted_identity: RequestIdentity = {**anonymous_identity, "auth_error": "untrusted_token"}
        if require_owner_identity:
            _raise_owner_boundary_error("untrusted_token")
        return untrusted_identity

    authorization = _sanitize_text(request.headers.get("authorization"))
    token = authorization.split(" ", 1)[1] if " " in authorization else ""
    claims = _decode_jwt_payload(token)
    oid = _sanitize_text(claims.get("oid"))
    tid = _sanitize_text(claims.get("tid"))
    upn = _sanitize_text(claims.get("preferred_username") or claims.get("upn") or claims.get("email"))

    exp_rejected, exp_valid = _exp_status(claims)
    if exp_rejected:
        if require_owner_identity:
            _raise_owner_boundary_error("invalid_token")
        return {**anonymous_identity, "auth_error": "invalid_token"}

    issuer_present = "iss" in claims
    if expected_tenant_id and (
        (tid and tid != expected_tenant_id)
        or (issuer_present and not _is_canonical_entra_issuer(claims.get("iss"), expected_tenant_id))
    ):
        if require_owner_identity:
            _raise_owner_boundary_error("identity_mismatch")
        return {**anonymous_identity, "auth_error": "identity_mismatch"}

    if not oid or not tid:
        if require_owner_identity:
            _raise_owner_boundary_error("invalid_token")
        return {**anonymous_identity, "auth_error": "invalid_token"}

    return {
        "user_id": _build_user_id(oid, tid),
        "auth_mode": "delegated",
        "oid": oid,
        "tid": tid,
        "upn": upn,
        "auth_error": None,
        "roles": _role_claims(claims),
        "aud": _sanitize_text(claims.get("aud")),
        "iss": _sanitize_text(claims.get("iss")),
        "exp_valid": exp_valid,
        "iss_valid": issuer_present and _is_canonical_entra_issuer(claims.get("iss"), tid),
    }
