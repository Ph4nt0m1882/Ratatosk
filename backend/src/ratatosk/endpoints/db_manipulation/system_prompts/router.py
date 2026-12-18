from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from ratatosk.core.security import get_current_admin, get_current_user
from ratatosk.db.models import User
from ratatosk.db.prompts import invalidate_system_prompts_cache

from .add import add_new_system_prompts
from .get import get_system_prompts
from .list import requests_system_prompts
from .models import (
    SystemPromptContent,
    SystemPromptCreate,
    SystemPromptMetadata,
    SystemPromptRequest,
    SystemPromptUpdate,
)
from .remove import remove_system_prompts
from .reset import reset_all_system_prompt, reset_system_prompt
from .update import update_system_prompts

router = APIRouter(prefix="/system_prompts", tags=["System_Prompts"])


@router.get("/list")
async def list_system_prompts(
    only_active: bool = False,
) -> list[SystemPromptMetadata]:
    return await requests_system_prompts(only_active)


@router.get("/extended")
async def list_extended_system_prompts(
    user: Annotated[User, Depends(get_current_user)],
    only_active: bool = False,
) -> dict[str, Any]:
    """Return local Ratatosk system prompts alongside federated prompts from active modules (e.g. MLflow)."""
    from ratatosk.modules import module_registry

    local_prompts = await requests_system_prompts(only_active)
    federated = await module_registry.extend_table("prompts", user.id)
    return {
        "local": [p.model_dump() for p in local_prompts],
        "extensions": federated,
    }


@router.get("")
async def system_prompt(
    filter: Annotated[SystemPromptRequest, Query()],
) -> SystemPromptContent:
    return await get_system_prompts(filter)


@router.post("", dependencies=[Depends(get_current_admin)])
async def post_system_prompt(data: SystemPromptCreate) -> SystemPromptContent:
    res = await add_new_system_prompts(data)
    invalidate_system_prompts_cache()
    return res


@router.patch("", dependencies=[Depends(get_current_admin)])
async def patch_system_prompt(
    id: str,
    data: SystemPromptUpdate,
    response: Response,
) -> SystemPromptContent:
    res = await update_system_prompts(id, data, response)
    invalidate_system_prompts_cache()
    return res


@router.delete("", status_code=204, dependencies=[Depends(get_current_admin)])
async def delete_system_prompts(id: str):
    res = await remove_system_prompts(id)
    invalidate_system_prompts_cache()
    return res


@router.post("/reset", dependencies=[Depends(get_current_admin)])
async def post_reset_system_prompts(id: str) -> SystemPromptContent:
    res = await reset_system_prompt(id)
    invalidate_system_prompts_cache()
    return res


@router.post("/reset/all", dependencies=[Depends(get_current_admin)])
async def post_reset_all_system_prompts() -> list[SystemPromptMetadata]:
    res = await reset_all_system_prompt()
    invalidate_system_prompts_cache()
    return res
