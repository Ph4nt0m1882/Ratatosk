"""REST API for Revolut-style virtual API cards (`/api-keys`) and cost analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ratatosk.core.api_keys import generate_api_key, serialize_api_key
from ratatosk.core.security import (
    ensure_owner_or_admin,
    get_current_user,
    resolve_list_target_user,
)
from ratatosk.db.models import AccessPolicy, ApiKey, UsageLog, User
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import get_usage_summary

router = APIRouter(prefix="/api-keys", tags=["API Keys & Cost Tracking"])


# ==================== SCHEMAS ====================


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    is_guest: bool = Field(
        default=False,
        description="Admin-only: issue a standalone virtual card for someone without a Ratatosk account.",
    )
    guest_name: str | None = Field(default=None, max_length=150)
    user_id: str | None = Field(
        default=None,
        description="Admin-only: assign the key to another existing user.",
    )
    policy_id: str | None = Field(
        default=None,
        description="Admin-only: bind an AccessPolicy profile to this key (ideal for guest cards).",
    )
    is_disposable: bool = Field(
        default=False,
        description="Revolut-style ephemeral card: auto-revokes once `max_requests` (default 1) is used.",
    )
    max_requests: int | None = Field(default=None, ge=1)
    max_total_cost_usd: float | None = Field(default=None, ge=0.0)
    daily_cost_limit_usd: float | None = Field(default=None, ge=0.0)
    monthly_cost_limit_usd: float | None = Field(default=None, ge=0.0)
    allowed_models: list[str] | None = None
    blocked_models: list[str] | None = None
    allow_ratatosk_context: bool = Field(
        default=False,
        description="Allow opt-in Ratatosk RAG/rules/persona context injection on /v1 calls.",
    )
    expires_at: datetime | None = None
    expires_in_hours: float | None = Field(default=None, gt=0.0)


class ApiKeyUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    guest_name: str | None = Field(default=None, max_length=150)
    policy_id: str | None = None
    is_active: bool | None = Field(
        default=None, description="False = freeze card, True = unfreeze card."
    )
    max_requests: int | None = Field(default=None, ge=1)
    max_total_cost_usd: float | None = Field(default=None, ge=0.0)
    add_budget_usd: float | None = Field(
        default=None,
        gt=0.0,
        description="Revolut-style top-up: increase `max_total_cost_usd` by this amount.",
    )
    daily_cost_limit_usd: float | None = Field(default=None, ge=0.0)
    monthly_cost_limit_usd: float | None = Field(default=None, ge=0.0)
    allowed_models: list[str] | None = None
    blocked_models: list[str] | None = None
    allow_ratatosk_context: bool | None = None
    expires_at: datetime | None = None


def _clean_model_list(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    cleaned = [v.strip() for v in values if v and v.strip()]
    return list(dict.fromkeys(cleaned))


async def _batch_period_spend_maps(
    key_ids: list[str],
) -> tuple[dict[str, float], dict[str, float]]:
    if not key_ids:
        return {}, {}
    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    async with async_session_maker() as session:
        day_rows = (
            await session.execute(
                select(
                    UsageLog.api_key_id,
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(
                    UsageLog.api_key_id.in_(key_ids),
                    UsageLog.created_at >= day_start,
                )
                .group_by(UsageLog.api_key_id)
            )
        ).all()
        month_rows = (
            await session.execute(
                select(
                    UsageLog.api_key_id,
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(
                    UsageLog.api_key_id.in_(key_ids),
                    UsageLog.created_at >= month_start,
                )
                .group_by(UsageLog.api_key_id)
            )
        ).all()
    return (
        {str(k): float(v or 0.0) for k, v in day_rows if k},
        {str(k): float(v or 0.0) for k, v in month_rows if k},
    )


async def _get_owned_key(session, key_id: str, user: User) -> ApiKey:
    key = await session.get(ApiKey, key_id)
    if key is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    ensure_owner_or_admin(key.user_id, user, resource="guest API keys")
    return key


# ==================== ROUTES ====================


@router.post("")
async def create_api_key_endpoint(
    data: ApiKeyCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a Revolut-style virtual API card (returns plaintext `api_key` ONCE)."""
    if data.is_guest and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can issue standalone guest API keys.",
        )
    if data.user_id and data.user_id != user.id and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can issue API keys for another user.",
        )
    if data.policy_id and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can attach a custom AccessPolicy to an API key.",
        )

    owner_uid: str | None = None if data.is_guest else (data.user_id or user.id)

    async with async_session_maker() as session:
        if owner_uid is not None and owner_uid != user.id:
            if await session.get(User, owner_uid) is None:
                raise HTTPException(status_code=404, detail="Target user not found.")
        if data.policy_id:
            if await session.get(AccessPolicy, data.policy_id) is None:
                raise HTTPException(status_code=404, detail="Access policy not found.")

        expires_at = data.expires_at
        if expires_at is None and data.expires_in_hours is not None:
            expires_at = datetime.now(UTC) + timedelta(hours=data.expires_in_hours)

        eff_max_requests = (
            data.max_requests
            if data.max_requests is not None
            else (1 if data.is_disposable else None)
        )
        raw_secret, key_prefix, key_hash = generate_api_key(
            is_disposable=data.is_disposable
        )
        now = datetime.now(UTC)
        row = ApiKey(
            user_id=owner_uid,
            created_by_user_id=user.id,
            policy_id=data.policy_id,
            name=data.name.strip()[:150],
            guest_name=(data.guest_name.strip()[:150] if data.guest_name else None),
            key_prefix=key_prefix,
            key_hash=key_hash,
            is_active=True,
            is_disposable=data.is_disposable,
            max_requests=eff_max_requests,
            max_total_cost_usd=data.max_total_cost_usd,
            daily_cost_limit_usd=data.daily_cost_limit_usd,
            monthly_cost_limit_usd=data.monthly_cost_limit_usd,
            allowed_models=_clean_model_list(data.allowed_models),
            blocked_models=_clean_model_list(data.blocked_models),
            allow_ratatosk_context=data.allow_ratatosk_context,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

    return serialize_api_key(
        row, daily_spent_usd=0.0, monthly_spent_usd=0.0, raw_secret=raw_secret
    )


@router.get("/list")
async def list_api_keys_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    all_keys: bool = False,
    only_guests: bool = False,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    """List virtual API cards with live spending, remaining budget, and card status."""
    if only_guests:
        if not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Administrator privileges required."
            )
        stmt = select(ApiKey).where(ApiKey.user_id.is_(None))
    else:
        target_uid = resolve_list_target_user(
            user, all_users=all_keys, user_id=user_id
        )
        stmt = select(ApiKey)
        if target_uid is not None:
            stmt = stmt.where(ApiKey.user_id == target_uid)

    stmt = stmt.order_by(ApiKey.created_at.desc())
    async with async_session_maker() as session:
        rows = list((await session.execute(stmt)).scalars().all())

    day_map, month_map = await _batch_period_spend_maps([r.id for r in rows])
    return [
        serialize_api_key(
            r,
            daily_spent_usd=day_map.get(r.id, 0.0),
            monthly_spent_usd=month_map.get(r.id, 0.0),
        )
        for r in rows
    ]


@router.get("/usage/summary")
async def get_usage_summary_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    days: int | None = 30,
    api_key_id: str | None = None,
    user_id: str | None = None,
    all_users: bool = False,
) -> dict[str, Any]:
    """Aggregated cost & token telemetry across models, providers, operations, and API keys."""
    if api_key_id:
        async with async_session_maker() as session:
            await _get_owned_key(session, api_key_id, user)
        return await get_usage_summary(api_key_id=api_key_id, days=days)

    target_uid = resolve_list_target_user(user, all_users=all_users, user_id=user_id)
    return await get_usage_summary(user_id=target_uid, days=days)


@router.get("/{key_id}")
async def get_api_key_detail_endpoint(
    key_id: str,
    user: Annotated[User, Depends(get_current_user)],
    days: int | None = 30,
) -> dict[str, Any]:
    """Get a single virtual API card with live spend and per-model/operation cost breakdown."""
    async with async_session_maker() as session:
        key = await _get_owned_key(session, key_id, user)
    day_map, month_map = await _batch_period_spend_maps([key.id])
    summary = await get_usage_summary(api_key_id=key.id, days=days)
    data = serialize_api_key(
        key,
        daily_spent_usd=day_map.get(key.id, 0.0),
        monthly_spent_usd=month_map.get(key.id, 0.0),
    )
    data["usage_summary"] = summary
    return data


@router.patch("/{key_id}")
async def update_api_key_endpoint(
    key_id: str,
    data: ApiKeyUpdateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a virtual API card's budgets, freeze state, top-up, model filters, or expiration."""
    fields = data.model_fields_set
    if "policy_id" in fields and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can change an API key's AccessPolicy.",
        )

    async with async_session_maker() as session:
        key = await _get_owned_key(session, key_id, user)
        if key.revoked_at is not None and data.is_active is True:
            raise HTTPException(
                status_code=409,
                detail="Cannot unfreeze a permanently revoked API key.",
            )

        if "policy_id" in fields:
            if data.policy_id and await session.get(AccessPolicy, data.policy_id) is None:
                raise HTTPException(status_code=404, detail="Access policy not found.")
            key.policy_id = data.policy_id
        if "name" in fields and data.name is not None:
            key.name = data.name.strip()[:150]
        if "guest_name" in fields:
            key.guest_name = data.guest_name.strip()[:150] if data.guest_name else None
        if "is_active" in fields and data.is_active is not None:
            key.is_active = data.is_active
        if "max_requests" in fields:
            key.max_requests = data.max_requests
        if "max_total_cost_usd" in fields:
            key.max_total_cost_usd = data.max_total_cost_usd
        if data.add_budget_usd is not None:
            base = (
                float(key.max_total_cost_usd)
                if key.max_total_cost_usd is not None
                else float(key.spent_usd or 0.0)
            )
            key.max_total_cost_usd = round(base + float(data.add_budget_usd), 8)
        if "daily_cost_limit_usd" in fields:
            key.daily_cost_limit_usd = data.daily_cost_limit_usd
        if "monthly_cost_limit_usd" in fields:
            key.monthly_cost_limit_usd = data.monthly_cost_limit_usd
        if "allowed_models" in fields:
            key.allowed_models = _clean_model_list(data.allowed_models)
        if "blocked_models" in fields:
            key.blocked_models = _clean_model_list(data.blocked_models)
        if "allow_ratatosk_context" in fields and data.allow_ratatosk_context is not None:
            key.allow_ratatosk_context = data.allow_ratatosk_context
        if "expires_at" in fields:
            key.expires_at = data.expires_at

        key.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(key)

    day_map, month_map = await _batch_period_spend_maps([key.id])
    return serialize_api_key(
        key,
        daily_spent_usd=day_map.get(key.id, 0.0),
        monthly_spent_usd=month_map.get(key.id, 0.0),
    )


async def _set_key_frozen_state(
    key_id: str, user: User, *, frozen: bool
) -> dict[str, Any]:
    async with async_session_maker() as session:
        key = await _get_owned_key(session, key_id, user)
        if not frozen and key.revoked_at is not None:
            raise HTTPException(
                status_code=409,
                detail="Cannot unfreeze a permanently revoked API key.",
            )
        key.is_active = not frozen
        key.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(key)
    return serialize_api_key(key)


@router.post("/{key_id}/freeze")
async def freeze_api_key_endpoint(
    key_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Revolut-style instant card freeze (temporarily blocks all `/v1/*` requests)."""
    return await _set_key_frozen_state(key_id, user, frozen=True)


@router.post("/{key_id}/unfreeze")
async def unfreeze_api_key_endpoint(
    key_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Re-enable a frozen virtual API card."""
    return await _set_key_frozen_state(key_id, user, frozen=False)


@router.post("/{key_id}/revoke")
async def revoke_api_key_endpoint(
    key_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Permanently revoke an API key while preserving its full cost & usage audit trail."""
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        key = await _get_owned_key(session, key_id, user)
        if key.revoked_at is None:
            key.revoked_at = now
        key.is_active = False
        key.updated_at = now
        await session.commit()
        await session.refresh(key)
    return serialize_api_key(key)


@router.delete("/{key_id}")
async def delete_api_key_endpoint(
    key_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    """Delete an API key record (`usage_logs` are preserved with `api_key_id = NULL`)."""
    async with async_session_maker() as session:
        key = await _get_owned_key(session, key_id, user)
        await session.delete(key)
        await session.commit()
    return {"status": "deleted", "id": key_id}
