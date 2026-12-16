from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ratatosk.core.policies import (
    get_policy_schema_payload,
    get_user_daily_usage,
    resolve_user_policy,
    validate_policy_rules,
)
from ratatosk.core.security import get_current_admin, get_current_user
from ratatosk.db.models import AccessPolicy, User
from ratatosk.db.session import async_session_maker

router = APIRouter(prefix="/policies", tags=["Access Policies"])


class AccessPolicyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    rules: dict[str, Any] = Field(default_factory=dict)


class AccessPolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    rules: dict[str, Any] | None = None
    merge_rules: dict[str, Any] | None = None
    unset_keys: list[str] | None = None


class AccessPolicyData(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = None
    rules: dict[str, Any] = Field(default_factory=dict)
    assigned_users_count: int = 0
    created_at: AwareDatetime
    updated_at: AwareDatetime


class UserPolicyAssignRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=36)
    policy_id: str | None = Field(default=None, max_length=36)
    policy_overrides: dict[str, Any] | None = None
    merge_overrides: dict[str, Any] | None = None
    unset_override_keys: list[str] | None = None


def _to_policy_data(
    policy: AccessPolicy, *, assigned_users_count: int = 0
) -> AccessPolicyData:
    return AccessPolicyData(
        id=policy.id,
        name=policy.name,
        description=policy.description,
        rules=dict(policy.rules or {}),
        assigned_users_count=assigned_users_count,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )


@router.get("/schema")
async def get_policies_schema() -> dict[str, Any]:
    """Return all supported policy keys, types, defaults, descriptions, and preset templates."""
    return get_policy_schema_payload()


@router.get("/effective")
async def get_effective_policy(
    user: Annotated[User, Depends(get_current_user)],
    user_id: str | None = None,
    include_usage: bool = True,
) -> dict[str, Any]:
    """Return the resolved 3-level effective policy (and optional daily usage) for a user."""
    target_user = user
    if user_id and user_id != user.id:
        if not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Administrator privileges required."
            )
        async with async_session_maker() as session:
            found = await session.get(User, user_id)
        if found is None:
            raise HTTPException(status_code=404, detail="User not found.")
        target_user = found

    effective = await resolve_user_policy(target_user)
    daily_usage = (
        await get_user_daily_usage(target_user.id) if include_usage else None
    )
    return effective.to_dict(daily_usage=daily_usage)


@router.get("/list", dependencies=[Depends(get_current_admin)])
async def list_access_policies() -> list[AccessPolicyData]:
    async with async_session_maker() as session:
        policies = list(
            (
                await session.execute(
                    select(AccessPolicy).order_by(AccessPolicy.name.asc())
                )
            )
            .scalars()
            .all()
        )
        counts_rows = (
            await session.execute(
                select(User.policy_id, func.count(User.id))
                .where(User.policy_id.is_not(None))
                .group_by(User.policy_id)
            )
        ).all()
    counts_map = {str(pid): int(cnt) for pid, cnt in counts_rows if pid}
    return [
        _to_policy_data(p, assigned_users_count=counts_map.get(p.id, 0))
        for p in policies
    ]


@router.get("", dependencies=[Depends(get_current_admin)])
async def get_access_policy(
    policy_id: str | None = None,
    name: str | None = None,
) -> AccessPolicyData:
    if not policy_id and not name:
        raise HTTPException(
            status_code=422, detail="Provide either 'policy_id' or 'name'."
        )
    async with async_session_maker() as session:
        stmt = select(AccessPolicy)
        if policy_id:
            stmt = stmt.where(AccessPolicy.id == policy_id)
        if name:
            stmt = stmt.where(AccessPolicy.name == name.strip())
        policy = (await session.execute(stmt)).scalar_one_or_none()
        if policy is None:
            raise HTTPException(status_code=404, detail="Access policy not found.")
        assigned_cnt = int(
            (
                await session.execute(
                    select(func.count(User.id)).where(User.policy_id == policy.id)
                )
            ).scalar()
            or 0
        )
    return _to_policy_data(policy, assigned_users_count=assigned_cnt)


@router.post("", dependencies=[Depends(get_current_admin)])
async def create_access_policy(data: AccessPolicyCreate) -> AccessPolicyData:
    clean_name = data.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Policy name cannot be empty.")
    try:
        sparse_rules = validate_policy_rules(data.rules, prune_defaults=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    policy = AccessPolicy(
        name=clean_name,
        description=(data.description or "").strip() or None,
        rules=sparse_rules,
    )
    async with async_session_maker() as session:
        session.add(policy)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"An access policy named '{clean_name}' already exists.",
            ) from exc
        await session.refresh(policy)

    return _to_policy_data(policy, assigned_users_count=0)


@router.patch("", dependencies=[Depends(get_current_admin)])
async def update_access_policy(
    policy_id: str,
    data: AccessPolicyUpdate,
) -> AccessPolicyData:
    fields_set = data.model_fields_set
    async with async_session_maker() as session:
        policy = await session.get(AccessPolicy, policy_id)
        if policy is None:
            raise HTTPException(status_code=404, detail="Access policy not found.")

        if "name" in fields_set and data.name is not None:
            clean_name = data.name.strip()
            if not clean_name:
                raise HTTPException(
                    status_code=422, detail="Policy name cannot be empty."
                )
            policy.name = clean_name

        if "description" in fields_set:
            policy.description = (data.description or "").strip() or None

        current_rules = dict(policy.rules or {})
        rules_changed = False

        if "rules" in fields_set and data.rules is not None:
            current_rules = dict(data.rules)
            rules_changed = True
        if data.merge_rules:
            current_rules.update(data.merge_rules)
            rules_changed = True
        if data.unset_keys:
            for k in data.unset_keys:
                current_rules.pop(k, None)
            rules_changed = True

        if rules_changed:
            try:
                policy.rules = validate_policy_rules(
                    current_rules, prune_defaults=True
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        policy.updated_at = datetime.now(UTC)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"An access policy named '{policy.name}' already exists.",
            ) from exc
        await session.refresh(policy)

        assigned_cnt = int(
            (
                await session.execute(
                    select(func.count(User.id)).where(User.policy_id == policy.id)
                )
            ).scalar()
            or 0
        )

    return _to_policy_data(policy, assigned_users_count=assigned_cnt)


@router.delete("", dependencies=[Depends(get_current_admin)])
async def delete_access_policy(policy_id: str) -> dict[str, str]:
    async with async_session_maker() as session:
        policy = await session.get(AccessPolicy, policy_id)
        if policy is None:
            raise HTTPException(status_code=404, detail="Access policy not found.")
        await session.delete(policy)
        await session.commit()
    return {"status": "deleted", "id": policy_id}


@router.put("/assign", dependencies=[Depends(get_current_admin)])
async def assign_user_policy(data: UserPolicyAssignRequest) -> dict[str, Any]:
    """Assign a group policy and/or per-user sparse overrides to a user (VS Code 3-level cascade)."""
    fields_set = data.model_fields_set

    async with async_session_maker() as session:
        target_user = await session.get(User, data.user_id)
        if target_user is None:
            raise HTTPException(status_code=404, detail="User not found.")

        if "policy_id" in fields_set:
            if data.policy_id:
                pol = await session.get(AccessPolicy, data.policy_id)
                if pol is None:
                    raise HTTPException(
                        status_code=404, detail="Access policy not found."
                    )
                target_user.policy_id = pol.id
            else:
                target_user.policy_id = None

        current_overrides = dict(target_user.policy_overrides or {})
        overrides_changed = False

        if "policy_overrides" in fields_set:
            if data.policy_overrides is None:
                current_overrides = {}
            else:
                current_overrides = dict(data.policy_overrides)
            overrides_changed = True

        if data.merge_overrides:
            current_overrides.update(data.merge_overrides)
            overrides_changed = True

        if data.unset_override_keys:
            for k in data.unset_override_keys:
                current_overrides.pop(k, None)
            overrides_changed = True

        if overrides_changed:
            try:
                validated = validate_policy_rules(
                    current_overrides, prune_defaults=False
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            target_user.policy_overrides = validated or None

        await session.commit()
        await session.refresh(target_user)

    effective = await resolve_user_policy(target_user)
    return effective.to_dict()
