from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sse_starlette.sse import EventSourceResponse

from ratatosk.core.policies import (
    EffectiveAccessPolicy,
    enforce_daily_quotas,
    resolve_user_policy,
)
from ratatosk.core.security import get_current_user
from ratatosk.db.models import Conversation, User
from ratatosk.providers import provider
from ratatosk.providers.model_catalog import model_catalog
from ratatosk.providers.provider import NoSearchMode
from ratatosk.providers.schemas import ModelInfo
from ratatosk.tools.discovery import client_tool_broker

from .models import ChatRequest, ClientToolResultRequest

router = APIRouter(
    prefix="/chat",
    tags=["chat"],
    dependencies=[Depends(get_current_user)],
)


def _is_model_permitted(policy: EffectiveAccessPolicy, m: ModelInfo) -> bool:
    if not policy.is_model_allowed(m.id, m.provider):
        return False
    if m.tasks and not any(policy.allows_task(t) for t in m.tasks):
        return False
    return True


@router.get("/models")
async def get_models(
    user: Annotated[User, Depends(get_current_user)],
    refresh: bool = False,
    task: str | None = None,
):
    models = await provider.list_models(force_update=refresh)
    if task:
        models = [m for m in models if task in (m.tasks or [])]
    policy = await resolve_user_policy(user)
    if policy.admin_bypass:
        return models
    return [m for m in models if _is_model_permitted(policy, m)]


@router.get("/models/providers")
async def get_models_by_id(
    user: Annotated[User, Depends(get_current_user)],
    provider_id: str | None = None,
    refresh: bool = False,
):
    models = await provider.list_models_by_provider(force_update=refresh)
    policy = await resolve_user_policy(user)

    if not policy.admin_bypass:
        models = {
            pid: [m for m in m_list if _is_model_permitted(policy, m)]
            for pid, m_list in models.items()
        }

    if provider_id:
        if provider_id not in models:
            return {"error": f"Provider '{provider_id}' not found."}
        return models[provider_id]
    return models


@router.get("/providers/{provider_id}/logo")
async def get_provider_logo(
    provider_id: str,
    color: bool = True,
    refresh: bool = False,
):
    """Return the auto-updated SVG logo for a provider or model family (color or monochrome)."""
    sub_p = provider.get_subprovider(provider_id)
    sub_cfg = getattr(sub_p, "config", None)
    svg_bytes = await model_catalog.fetch_provider_logo_svg(
        provider_id,
        base_url=getattr(sub_cfg, "base_url", None),
        engine_type=getattr(sub_cfg, "engine_type", None),
        color=color,
        force_update=refresh,
    )
    if not svg_bytes:
        raise HTTPException(
            status_code=404, detail=f"Logo unavailable for provider '{provider_id}'."
        )
    return Response(
        content=svg_bytes,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/stream")
async def chat(
    request: ChatRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> EventSourceResponse:
    if request.conversation_id is not None:
        conv = await Conversation.get_by_id(request.conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if conv.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

    try:
        target_provider, clean_model = await provider._get_provider_for_model(
            request.model
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    policy = await resolve_user_policy(user)
    if not policy.admin_bypass:
        if not policy.is_model_allowed(
            request.model, target_provider.provider_id
        ) or not policy.is_model_allowed(clean_model, target_provider.provider_id):
            raise HTTPException(
                status_code=403,
                detail=f"Model '{request.model}' is not allowed by your access policy.",
            )

        all_models = await provider.list_models()
        matched_info = next(
            (
                m
                for m in all_models
                if m.id in (request.model, clean_model, f"{target_provider.provider_id}/{clean_model}")
            ),
            None,
        )
        if (
            matched_info is not None
            and matched_info.tasks
            and not any(policy.allows_task(t) for t in matched_info.tasks)
        ):
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Model '{request.model}' requires a capability disabled by your access policy."
                ),
            )

        await enforce_daily_quotas(policy)

    effective_search_mode = (
        request.resolve_search_mode()
        if policy.get("capabilities.web_search")
        else NoSearchMode()
    )

    async def _sse_generator() -> AsyncIterator[dict[str, str]]:
        async for event in provider.chat_stream(
            model=request.model,
            messages=[m.model_dump() for m in request.messages],
            user_id=user.id,
            is_admin=user.is_admin,
            conversation_id=request.conversation_id,
            history_mode=request.resolve_history_mode(),
            search_mode=effective_search_mode,
            temperature=request.temperature,
            enable_builtin_tools=request.enable_builtin_tools,
            tool_discovery_mode=request.tool_discovery_mode,
            discovered_sources=request.discovered_sources,
            client_tools=request.client_tools,
            unlocked_tools=request.unlocked_tools,
            instant_context=request.instant_context,
        ):
            yield {"event": event.type, "data": event.model_dump_json()}

    return EventSourceResponse(_sse_generator())


@router.get("/client-tools/pending")
async def list_pending_client_tools(
    user: Annotated[User, Depends(get_current_user)],
):
    return client_tool_broker.list_pending(user_id=None if user.is_admin else user.id)


@router.post("/client-tools/{invocation_id}/result")
async def submit_client_tool_result(
    invocation_id: str,
    payload: ClientToolResultRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    """Resume a paused chat stream with the execution result of a client-side UI/window command."""
    try:
        resolved = client_tool_broker.submit_result(
            invocation_id,
            ok=payload.ok,
            result=payload.result,
            error=payload.error,
            user_id=user.id,
            is_admin=user.is_admin,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not resolved:
        raise HTTPException(
            status_code=404,
            detail=f"Pending client tool invocation '{invocation_id}' not found or already resolved.",
        )
    return {"resolved": True, "invocation_id": invocation_id}
