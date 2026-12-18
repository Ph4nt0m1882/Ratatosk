"""Revolut-style virtual API card authentication, budget enforcement, and OpenAI error helpers."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import InvalidToken
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select, update

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.policies import (
    EffectiveAccessPolicy,
    _matches_model_patterns,
    build_effective_policy,
    enforce_daily_quotas,
    resolve_user_policy,
)
from ratatosk.core.security import FERNET, hash_token
from ratatosk.db.models import AccessPolicy, ApiKey, User
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import (
    convert_usd_to_active_currency,
    get_api_key_period_spend_usd,
    record_usage_log,
)

API_KEY_PREFIX_LIVE = "rk_live_"
API_KEY_PREFIX_ONCE = "rk_once_"


class OpenAIAPIError(Exception):
    """Exception formatted identically to OpenAI's REST error envelope."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        error_type: str = "invalid_request_error",
        code: str | None = None,
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_type = error_type
        self.code = code
        self.param = param

    def to_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=self.status_code,
            content={
                "error": {
                    "message": self.message,
                    "type": self.error_type,
                    "param": self.param,
                    "code": self.code,
                }
            },
        )


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def generate_api_key(*, is_disposable: bool = False) -> tuple[str, str, str]:
    """Generate `(plaintext_key, safe_display_prefix, sha256_hash)`."""
    prefix = API_KEY_PREFIX_ONCE if is_disposable else API_KEY_PREFIX_LIVE
    full_key = f"{prefix}{secrets.token_urlsafe(32)}"
    return full_key, full_key[:16], hash_token(full_key)


def compute_api_key_status(key: ApiKey, *, now: datetime | None = None) -> str:
    """Return Revolut-style card status: active | frozen | revoked | expired | exhausted."""
    now_utc = now or datetime.now(UTC)
    if key.revoked_at is not None:
        return "revoked"
    exp = _as_utc(key.expires_at)
    if exp is not None and exp <= now_utc:
        return "expired"
    if key.max_requests is not None and key.request_count >= key.max_requests:
        return "exhausted"
    if (
        key.max_total_cost_usd is not None
        and float(key.spent_usd or 0.0) >= float(key.max_total_cost_usd)
    ):
        return "exhausted"
    if not key.is_active:
        return "frozen"
    return "active"


def serialize_api_key(
    key: ApiKey,
    *,
    daily_spent_usd: float | None = None,
    monthly_spent_usd: float | None = None,
    raw_secret: str | None = None,
) -> dict[str, Any]:
    spent_usd = round(float(key.spent_usd or 0.0), 8)
    spent_conv, currency = convert_usd_to_active_currency(spent_usd)

    remaining_usd: float | None = None
    remaining_conv: float | None = None
    if key.max_total_cost_usd is not None:
        remaining_usd = round(max(0.0, float(key.max_total_cost_usd) - spent_usd), 8)
        remaining_conv = convert_usd_to_active_currency(remaining_usd)[0]

    data: dict[str, Any] = {
        "id": key.id,
        "name": key.name,
        "user_id": key.user_id,
        "created_by_user_id": key.created_by_user_id,
        "policy_id": key.policy_id,
        "is_guest": key.user_id is None,
        "guest_name": key.guest_name,
        "key_prefix": key.key_prefix,
        "status": compute_api_key_status(key),
        "is_active": bool(key.is_active),
        "is_disposable": bool(key.is_disposable),
        "max_requests": key.max_requests,
        "request_count": int(key.request_count or 0),
        "max_total_cost_usd": key.max_total_cost_usd,
        "daily_cost_limit_usd": key.daily_cost_limit_usd,
        "monthly_cost_limit_usd": key.monthly_cost_limit_usd,
        "spent_usd": spent_usd,
        "spent": spent_conv,
        "remaining_budget_usd": remaining_usd,
        "remaining_budget": remaining_conv,
        "currency": currency,
        "allowed_models": list(key.allowed_models) if key.allowed_models is not None else None,
        "blocked_models": list(key.blocked_models or []),
        "allow_ratatosk_context": bool(key.allow_ratatosk_context),
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "created_at": key.created_at.isoformat() if key.created_at else None,
        "updated_at": key.updated_at.isoformat() if key.updated_at else None,
    }
    if daily_spent_usd is not None:
        data["daily_spent_usd"] = round(daily_spent_usd, 8)
        data["daily_spent"] = convert_usd_to_active_currency(daily_spent_usd)[0]
    if monthly_spent_usd is not None:
        data["monthly_spent_usd"] = round(monthly_spent_usd, 8)
        data["monthly_spent"] = convert_usd_to_active_currency(monthly_spent_usd)[0]
    if raw_secret is not None:
        data["api_key"] = raw_secret
    return data


@dataclass(slots=True)
class AuthenticatedApiPrincipal:
    """Resolved caller on `/v1/*`: user session, user-linked API card, or standalone guest card."""

    user: User | None
    api_key: ApiKey | None
    policy: EffectiveAccessPolicy

    @property
    def user_id(self) -> str | None:
        return self.user.id if self.user is not None else None

    @property
    def api_key_id(self) -> str | None:
        return self.api_key.id if self.api_key is not None else None

    @property
    def is_admin(self) -> bool:
        return bool(self.user.is_admin) if self.user is not None else False

    @property
    def can_use_ratatosk_context(self) -> bool:
        if self.api_key is None:
            return True
        return bool(self.api_key.allow_ratatosk_context)

    def is_model_allowed(
        self, model_id: str, provider_id: str | None = None
    ) -> bool:
        if not self.policy.is_model_allowed(model_id, provider_id):
            return False
        if self.api_key is not None:
            blocked = self.api_key.blocked_models or []
            if blocked and _matches_model_patterns(blocked, model_id, provider_id):
                return False
            allowed = self.api_key.allowed_models
            if allowed is not None:
                return _matches_model_patterns(allowed, model_id, provider_id)
        return True

    def ensure_model_allowed(
        self, model_id: str, provider_id: str | None = None
    ) -> None:
        if not self.is_model_allowed(model_id, provider_id):
            raise OpenAIAPIError(
                403,
                f"Model '{model_id}' is not allowed for this API key or access policy.",
                error_type="permission_error",
                code="model_not_allowed",
                param="model",
            )

    def ensure_capability(self, cap_key: str, label: str) -> None:
        if not self.policy.get(cap_key):
            raise OpenAIAPIError(
                403,
                f"{label} is disabled by the active access policy.",
                error_type="permission_error",
                code="capability_disabled",
            )

    async def check_and_reserve_request_slot(self) -> None:
        """Enforce user quotas + virtual card budgets and atomically reserve a request slot."""
        if self.user is not None:
            try:
                await enforce_daily_quotas(self.policy)
            except HTTPException as exc:
                raise OpenAIAPIError(
                    429,
                    str(exc.detail),
                    error_type="insufficient_quota",
                    code="insufficient_quota",
                ) from exc

        if self.api_key is None:
            return

        now = datetime.now(UTC)
        key = self.api_key

        if (
            key.max_total_cost_usd is not None
            and float(key.spent_usd or 0.0) >= float(key.max_total_cost_usd)
        ):
            raise OpenAIAPIError(
                429,
                f"API key lifetime budget exceeded (${float(key.spent_usd):.4f}/${float(key.max_total_cost_usd):.4f} USD).",
                error_type="insufficient_quota",
                code="insufficient_quota",
            )

        if key.daily_cost_limit_usd is not None:
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            day_spent = await get_api_key_period_spend_usd(key.id, since=day_start)
            if day_spent >= float(key.daily_cost_limit_usd):
                raise OpenAIAPIError(
                    429,
                    f"API key daily spending limit exceeded (${day_spent:.4f}/${float(key.daily_cost_limit_usd):.4f} USD).",
                    error_type="insufficient_quota",
                    code="insufficient_quota",
                )

        if key.monthly_cost_limit_usd is not None:
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            month_spent = await get_api_key_period_spend_usd(key.id, since=month_start)
            if month_spent >= float(key.monthly_cost_limit_usd):
                raise OpenAIAPIError(
                    429,
                    f"API key monthly spending limit exceeded (${month_spent:.4f}/${float(key.monthly_cost_limit_usd):.4f} USD).",
                    error_type="insufficient_quota",
                    code="insufficient_quota",
                )

        # Atomic slot reservation prevents concurrent calls from bypassing max_requests / disposable cards
        async with async_session_maker() as session:
            stmt = (
                update(ApiKey)
                .where(
                    ApiKey.id == key.id,
                    ApiKey.is_active.is_(True),
                    ApiKey.revoked_at.is_(None),
                    or_(
                        ApiKey.max_requests.is_(None),
                        ApiKey.request_count < ApiKey.max_requests,
                    ),
                )
                .values(
                    request_count=ApiKey.request_count + 1,
                    last_used_at=now,
                    updated_at=now,
                )
            )
            res = await session.execute(stmt)
            if (res.rowcount or 0) == 0:
                raise OpenAIAPIError(
                    429,
                    "API key request limit reached or key is no longer active.",
                    error_type="insufficient_quota",
                    code="insufficient_quota",
                )

            refreshed = await session.get(ApiKey, key.id)
            if refreshed is not None:
                eff_max = (
                    refreshed.max_requests
                    if refreshed.max_requests is not None
                    else (1 if refreshed.is_disposable else None)
                )
                if refreshed.is_disposable and eff_max is not None and refreshed.request_count >= eff_max:
                    refreshed.revoked_at = now
                    refreshed.is_active = False
                    refreshed.updated_at = now
                self.api_key = refreshed
            await session.commit()

    async def record_cost(
        self,
        *,
        provider: str,
        model: str,
        operation_type: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        thoughts_tokens: int = 0,
        cost_usd: float | None = None,
    ) -> tuple[float, float, str, float | None]:
        """Log usage & cost in DB, update virtual card balance, and return `(usd, converted, currency, remaining_usd)`."""
        entry = await record_usage_log(
            user_id=self.user_id,
            api_key_id=self.api_key_id,
            provider=provider,
            model=model,
            operation_type=operation_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thoughts_tokens=thoughts_tokens,
            cost_usd=cost_usd,
        )
        usd = round(float(entry.cost_usd if entry is not None else (cost_usd or 0.0)), 8)
        conv, cur = convert_usd_to_active_currency(usd)

        remaining_usd: float | None = None
        if self.api_key is not None:
            new_spent = round(float(self.api_key.spent_usd or 0.0) + usd, 8)
            self.api_key.spent_usd = new_spent
            if self.api_key.max_total_cost_usd is not None:
                remaining_usd = round(
                    max(0.0, float(self.api_key.max_total_cost_usd) - new_spent), 8
                )
        return usd, conv, cur, remaining_usd

    def build_cost_headers(
        self,
        *,
        provider: str,
        model: str,
        cost_usd: float,
        cost_converted: float,
        currency: str,
        remaining_budget_usd: float | None = None,
    ) -> dict[str, str]:
        headers = {
            "X-Ratatosk-Provider": provider,
            "X-Ratatosk-Model": model,
            "X-Ratatosk-Cost-Usd": f"{cost_usd:.8f}",
            "X-Ratatosk-Cost": f"{cost_converted:.8f}",
            "X-Ratatosk-Currency": currency,
        }
        if remaining_budget_usd is not None:
            headers["X-Ratatosk-Budget-Remaining-Usd"] = f"{remaining_budget_usd:.8f}"
        if self.api_key is not None:
            headers["X-Ratatosk-Api-Key-Prefix"] = self.api_key.key_prefix
        return headers


def _extract_bearer_token(request: Request) -> str:
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token
    alt = (request.headers.get("x-api-key") or "").strip()
    if alt:
        return alt
    raise OpenAIAPIError(
        401,
        "Missing API key. Pass 'Authorization: Bearer rk_...' or 'x-api-key' header.",
        error_type="authentication_error",
        code="invalid_api_key",
    )


async def authenticate_openai_request(request: Request) -> AuthenticatedApiPrincipal:
    """Authenticate an OpenAI `/v1/*` request via virtual API card (`rk_*`) or Ratatosk session token."""
    token = _extract_bearer_token(request)
    now = datetime.now(UTC)

    if token.startswith("rk_"):
        key_hash = hash_token(token)
        async with async_session_maker() as session:
            api_key = (
                await session.execute(
                    select(ApiKey).where(ApiKey.key_hash == key_hash)
                )
            ).scalar_one_or_none()
            if api_key is None:
                raise OpenAIAPIError(
                    401,
                    "Invalid API key provided.",
                    error_type="authentication_error",
                    code="invalid_api_key",
                )
            if api_key.revoked_at is not None:
                raise OpenAIAPIError(
                    401,
                    "This API key has been permanently revoked.",
                    error_type="authentication_error",
                    code="api_key_revoked",
                )
            exp = _as_utc(api_key.expires_at)
            if exp is not None and exp <= now:
                raise OpenAIAPIError(
                    401,
                    "This API key has expired.",
                    error_type="authentication_error",
                    code="api_key_expired",
                )
            if not api_key.is_active:
                raise OpenAIAPIError(
                    403,
                    "This virtual API card is currently frozen.",
                    error_type="permission_error",
                    code="api_key_frozen",
                )

            user: User | None = None
            if api_key.user_id is not None:
                user = await session.get(User, api_key.user_id)
                if user is None or not user.is_active:
                    raise OpenAIAPIError(
                        401,
                        "The user account owning this API key is inactive.",
                        error_type="authentication_error",
                        code="account_inactive",
                    )

            card_policy = (
                await session.get(AccessPolicy, api_key.policy_id)
                if api_key.policy_id
                else None
            )

        if user is not None:
            policy = await resolve_user_policy(user)
            if card_policy is not None and not policy.admin_bypass:
                # Apply optional card-level policy overrides on top when assigned
                merged_overrides = {**(user.policy_overrides or {})}
                policy = build_effective_policy(
                    user_id=user.id,
                    is_admin=bool(user.is_admin),
                    policy=card_policy,
                    user_overrides=merged_overrides,
                )
        else:
            # Standalone guest virtual card (no user account!)
            policy = build_effective_policy(
                user_id=None,
                is_admin=False,
                policy=card_policy,
            )

        return AuthenticatedApiPrincipal(user=user, api_key=api_key, policy=policy)

    # Fallback: accept regular Ratatosk user OAuth2/Fernet session token
    try:
        user_id = FERNET.decrypt(
            token.encode(),
            ttl=dynamic_settings.access_token_expire_minutes * 60,
        ).decode()
    except InvalidToken as exc:
        raise OpenAIAPIError(
            401,
            "Invalid or expired authentication token.",
            error_type="authentication_error",
            code="invalid_api_key",
        ) from exc

    user = await User.get_by_id(user_id)
    if user is None or not user.is_active:
        raise OpenAIAPIError(
            401,
            "Inactive or non-existent user.",
            error_type="authentication_error",
            code="invalid_api_key",
        )
    policy = await resolve_user_policy(user)
    return AuthenticatedApiPrincipal(user=user, api_key=None, policy=policy)
