import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ratatosk.core.currency import currency_manager
from ratatosk.core.dynamic_settings import (
    DynamicSettingsData,
    DynamicSettingsUpdate,
    OpenAICompatibleEngineType,
    OpenAICompatibleProviderConfig,
    dynamic_settings,
    normalize_provider_slug,
)
from ratatosk.core.security import get_current_admin, get_current_user
from ratatosk.db.models import User
from ratatosk.providers import provider
from ratatosk.providers.embeddings import list_eligible_embedding_models
from ratatosk.providers.inspector import (
    get_default_cheapest_inspector_models,
    list_eligible_inspector_models_async,
)
from ratatosk.providers.openai_compatible import test_openai_compatible_connection

from .docker_router import docker_router

router = APIRouter(
    prefix="/settings",
    tags=["Settings"],
    dependencies=[Depends(get_current_user)],
)
router.include_router(docker_router)


class OpenAICompatibleProviderCreate(BaseModel):
    id: str = Field(..., min_length=1, max_length=48)
    display_name: str = Field(..., min_length=1, max_length=100)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_key: str = Field(default="", max_length=512)
    engine_type: OpenAICompatibleEngineType = "generic"
    enabled: bool = True
    default_context_window: int | None = Field(default=None, gt=0)
    supports_tools: bool = True
    supports_vision: bool = True
    extra_headers: dict[str, str] = Field(default_factory=dict)
    input_price_per_1m: float | None = Field(default=None, ge=0.0)
    output_price_per_1m: float | None = Field(default=None, ge=0.0)
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=600.0)


class OpenAICompatibleProviderPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    api_key: str | None = Field(default=None, max_length=512)
    clear_api_key: bool = False
    engine_type: OpenAICompatibleEngineType | None = None
    enabled: bool | None = None
    default_context_window: int | None = Field(default=None, gt=0)
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    extra_headers: dict[str, str] | None = None
    input_price_per_1m: float | None = Field(default=None, ge=0.0)
    output_price_per_1m: float | None = Field(default=None, ge=0.0)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=600.0)


class OpenAICompatibleTestRequest(BaseModel):
    provider_id: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, str] | None = None
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)


def _redact_settings_for_user(
    data: DynamicSettingsData, *, is_admin: bool
) -> DynamicSettingsData:
    if is_admin:
        return data
    cloned = data.model_copy(deep=True)
    for p in cloned.openai_compatible_providers:
        p.api_key = ""
    return cloned


@router.get("")
async def get_settings(
    user: Annotated[User, Depends(get_current_user)],
) -> DynamicSettingsData:
    return _redact_settings_for_user(dynamic_settings.data, is_admin=user.is_admin)


@router.get("/currencies")
async def list_supported_currencies() -> list[str]:
    return sorted(currency_manager.dictionary.get("rates", {}).keys())


@router.get("/inspector-options")
async def get_inspector_model_options() -> dict[str, Any]:
    available = await list_eligible_inspector_models_async()
    defaults = get_default_cheapest_inspector_models(3, eligible_models=available)
    configured = dynamic_settings.inspector_models
    return {
        "configured_models": configured,
        "default_models": defaults,
        "effective_models": configured if configured else defaults,
        "available_models": available,
    }


@router.get("/embedding-options")
async def get_embedding_model_options() -> dict[str, Any]:
    available = await list_eligible_embedding_models()
    defaults = [m["id"] for m in available[:3]]
    configured = dynamic_settings.embedding_models
    return {
        "configured_models": configured,
        "default_models": defaults,
        "effective_models": configured if configured else defaults,
        "available_models": available,
    }


@router.patch("", dependencies=[Depends(get_current_admin)])
async def patch_settings(data: DynamicSettingsUpdate) -> DynamicSettingsData:
    if (
        data.currency is not None
        and data.currency not in currency_manager.dictionary.get("rates", {})
    ):
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported ISO 4217 currency code: '{data.currency}'",
        )
    updated = dynamic_settings.update(data)
    provider.reload_providers()
    return updated


@router.post("/reset", dependencies=[Depends(get_current_admin)])
async def reset_settings() -> DynamicSettingsData:
    reset = dynamic_settings.reset()
    provider.reload_providers()
    return reset


# ==================== OPENAI-COMPATIBLE PROVIDERS (ADMIN) ====================


@router.get(
    "/providers/openai-compatible",
    dependencies=[Depends(get_current_admin)],
)
async def list_openai_compatible_providers() -> list[dict[str, Any]]:
    return [cfg.public_summary() for cfg in dynamic_settings.openai_compatible_providers]


@router.post(
    "/providers/openai-compatible",
    dependencies=[Depends(get_current_admin)],
)
async def create_openai_compatible_provider(
    data: OpenAICompatibleProviderCreate,
) -> dict[str, Any]:
    try:
        cfg = OpenAICompatibleProviderConfig(**data.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = dynamic_settings.upsert_openai_compatible_provider(cfg)
    provider.reload_providers()
    return saved.public_summary()


@router.patch(
    "/providers/openai-compatible/{provider_id}",
    dependencies=[Depends(get_current_admin)],
)
async def patch_openai_compatible_provider(
    provider_id: str,
    data: OpenAICompatibleProviderPatch,
) -> dict[str, Any]:
    existing = dynamic_settings.get_openai_compatible_provider(provider_id)
    if existing is None:
        raise HTTPException(
            status_code=404, detail=f"Provider '{provider_id}' not found."
        )

    merged = existing.model_dump()
    patch_dict = data.model_dump(exclude_none=True, exclude={"clear_api_key"})
    if data.clear_api_key:
        merged["api_key"] = ""
        patch_dict.pop("api_key", None)
    elif "api_key" in patch_dict and not str(patch_dict["api_key"]).strip():
        # Blank string in edit form keeps existing key unless clear_api_key=True
        patch_dict.pop("api_key", None)

    merged.update(patch_dict)
    try:
        updated_cfg = OpenAICompatibleProviderConfig(**merged)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    saved = dynamic_settings.upsert_openai_compatible_provider(updated_cfg)
    provider.reload_providers()
    return saved.public_summary()


@router.delete(
    "/providers/openai-compatible/{provider_id}",
    dependencies=[Depends(get_current_admin)],
)
async def delete_openai_compatible_provider(provider_id: str) -> dict[str, str]:
    slug = normalize_provider_slug(provider_id)
    deleted = dynamic_settings.delete_openai_compatible_provider(slug)
    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"Provider '{provider_id}' not found."
        )
    provider.reload_providers()
    return {"status": "deleted", "id": slug}


@router.post(
    "/providers/openai-compatible/test",
    dependencies=[Depends(get_current_admin)],
)
async def test_openai_compatible_provider_endpoint(
    data: OpenAICompatibleTestRequest,
) -> dict[str, Any]:
    base_url = (data.base_url or "").strip()
    api_key = data.api_key or ""
    extra_headers = dict(data.extra_headers or {})

    if data.provider_id:
        stored = dynamic_settings.get_openai_compatible_provider(data.provider_id)
        if stored is not None:
            if not base_url:
                base_url = stored.base_url
            if not api_key:
                api_key = stored.api_key
            if not extra_headers:
                extra_headers = dict(stored.extra_headers)

    if not base_url or not base_url.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=422,
            detail="A valid http:// or https:// base_url is required.",
        )

    return await test_openai_compatible_connection(
        base_url=base_url,
        api_key=api_key,
        extra_headers=extra_headers,
        timeout_seconds=data.timeout_seconds,
    )

