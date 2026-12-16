from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import Hook, User
from ratatosk.db.session import async_session_maker
from ratatosk.tools.hooks import (
    HookEventType,
    confirmation_broker,
    evaluate_user_hooks,
    get_hooks_schema_payload,
    validate_hook_config,
)

router = APIRouter(prefix="/hooks", tags=["Tool Guardrails (Hooks)"])


class HookCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    tool_pattern: str = Field(..., min_length=1, max_length=255)
    event: str = Field(default="pre_tool_use", min_length=1, max_length=50)
    action: str = Field(default="confirm", min_length=1, max_length=50)
    condition: str | None = Field(default=None, max_length=2000)
    is_active: bool = True
    is_global: bool = False


class HookUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    tool_pattern: str | None = Field(default=None, min_length=1, max_length=255)
    event: str | None = Field(default=None, min_length=1, max_length=50)
    action: str | None = Field(default=None, min_length=1, max_length=50)
    condition: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None


class HookData(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    user_id: str | None = None
    is_global: bool
    name: str
    tool_pattern: str
    event: str
    action: str
    condition: str | None = None
    is_active: bool
    created_at: AwareDatetime
    updated_at: AwareDatetime


class HookDryRunRequest(BaseModel):
    tool_name: str = Field(..., min_length=1, max_length=255)
    event: HookEventType = "pre_tool_use"
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    target_user_id: str | None = None


class HookConfirmationResolveRequest(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=500)


def _to_hook_data(hook: Hook) -> HookData:
    return HookData(
        id=hook.id,
        user_id=hook.user_id,
        is_global=hook.user_id is None,
        name=hook.name,
        tool_pattern=hook.tool_pattern,
        event=hook.event,
        action=hook.action,
        condition=hook.condition,
        is_active=hook.is_active,
        created_at=hook.created_at,
        updated_at=hook.updated_at,
    )


@router.get("/schema")
async def get_hooks_schema() -> dict[str, Any]:
    """Return valid hook events, actions, condition DSL syntax, and guardrail presets."""
    return get_hooks_schema_payload()


@router.get("/list")
async def list_hooks(
    user: Annotated[User, Depends(get_current_user)],
    only_active: bool = False,
    include_global: bool = True,
    all_users: bool = False,
    user_id: str | None = None,
) -> list[HookData]:
    async with async_session_maker() as session:
        stmt = select(Hook)
        if all_users:
            if not user.is_admin:
                raise HTTPException(
                    status_code=403, detail="Administrator privileges required."
                )
        else:
            target_uid = user.id
            if user_id and user_id != user.id:
                if not user.is_admin:
                    raise HTTPException(
                        status_code=403, detail="Not enough permissions."
                    )
                target_uid = user_id

            if include_global:
                stmt = stmt.where(
                    or_(Hook.user_id == target_uid, Hook.user_id.is_(None))
                )
            else:
                stmt = stmt.where(Hook.user_id == target_uid)

        if only_active:
            stmt = stmt.where(Hook.is_active.is_(True))

        stmt = stmt.order_by(Hook.user_id.is_not(None).asc(), Hook.name.asc())
        rows = (await session.execute(stmt)).scalars().all()

    return [_to_hook_data(h) for h in rows]


@router.get("")
async def get_hook(
    hook_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> HookData:
    async with async_session_maker() as session:
        hook = await session.get(Hook, hook_id)
    if hook is None:
        raise HTTPException(status_code=404, detail="Hook not found.")
    if hook.user_id is not None and hook.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")
    return _to_hook_data(hook)


@router.post("")
async def create_hook(
    data: HookCreate,
    user: Annotated[User, Depends(get_current_user)],
) -> HookData:
    if data.is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can create global hooks.",
        )

    clean_name = data.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="Hook name cannot be empty.")

    try:
        pat, ev, act, cond = validate_hook_config(
            tool_pattern=data.tool_pattern,
            event=data.event,
            action=data.action,
            condition=data.condition,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    hook = Hook(
        user_id=None if data.is_global else user.id,
        name=clean_name,
        tool_pattern=pat,
        event=ev,
        action=act,
        condition=cond,
        is_active=data.is_active,
    )
    async with async_session_maker() as session:
        session.add(hook)
        await session.commit()
        await session.refresh(hook)

    return _to_hook_data(hook)


@router.patch("")
async def update_hook(
    hook_id: str,
    data: HookUpdate,
    user: Annotated[User, Depends(get_current_user)],
) -> HookData:
    fields_set = data.model_fields_set
    async with async_session_maker() as session:
        hook = await session.get(Hook, hook_id)
        if hook is None:
            raise HTTPException(status_code=404, detail="Hook not found.")
        if hook.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can modify global hooks.",
            )
        if hook.user_id is not None and hook.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")

        next_name = (
            data.name.strip()
            if ("name" in fields_set and data.name is not None)
            else hook.name
        )
        if not next_name:
            raise HTTPException(status_code=422, detail="Hook name cannot be empty.")

        next_pat = (
            data.tool_pattern
            if ("tool_pattern" in fields_set and data.tool_pattern is not None)
            else hook.tool_pattern
        )
        next_ev = (
            data.event
            if ("event" in fields_set and data.event is not None)
            else hook.event
        )
        next_act = (
            data.action
            if ("action" in fields_set and data.action is not None)
            else hook.action
        )
        next_cond = data.condition if "condition" in fields_set else hook.condition

        try:
            pat, ev, act, cond = validate_hook_config(
                tool_pattern=next_pat,
                event=next_ev,
                action=next_act,
                condition=next_cond,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        hook.name = next_name
        hook.tool_pattern = pat
        hook.event = ev
        hook.action = act
        hook.condition = cond
        if "is_active" in fields_set and data.is_active is not None:
            hook.is_active = data.is_active
        hook.updated_at = datetime.now(UTC)

        await session.commit()
        await session.refresh(hook)

    return _to_hook_data(hook)


@router.delete("")
async def delete_hook(
    hook_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        hook = await session.get(Hook, hook_id)
        if hook is None:
            raise HTTPException(status_code=404, detail="Hook not found.")
        if hook.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can delete global hooks.",
            )
        if hook.user_id is not None and hook.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")
        await session.delete(hook)
        await session.commit()
    return {"status": "deleted", "id": hook_id}


@router.post("/test")
async def dry_run_hooks(
    data: HookDryRunRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Dry-run active hooks for a simulated tool call or result without executing any tool."""
    target_uid = user.id
    target_is_admin = bool(user.is_admin)

    if data.target_user_id and data.target_user_id != user.id:
        if not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Administrator privileges required."
            )
        async with async_session_maker() as session:
            target = await session.get(User, data.target_user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Target user not found.")
        target_uid = target.id
        target_is_admin = bool(target.is_admin)

    decision = await evaluate_user_hooks(
        target_uid,
        tool_name=data.tool_name,
        event=data.event,
        args=data.args,
        result=data.result,
        is_admin=target_is_admin,
    )
    return decision.to_dict()


@router.get("/pending")
async def list_pending_confirmations(
    user: Annotated[User, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List in-flight tool confirmations waiting for user approval."""
    return confirmation_broker.list_pending(
        user_id=user.id,
        is_admin=bool(user.is_admin),
    )


@router.post("/confirm/{confirmation_id}")
async def resolve_tool_confirmation(
    confirmation_id: str,
    data: HookConfirmationResolveRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Approve or deny a pending interactive tool confirmation triggered by a `confirm` hook."""
    try:
        ticket = confirmation_broker.resolve(
            confirmation_id,
            approved=data.approved,
            resolver_user_id=user.id,
            resolver_is_admin=bool(user.is_admin),
            reason=data.reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ticket.to_dict()
