"""Unified REST API for VS Code-style Ratatosk Modules, Flutter Mod Host contributions, and Table Extensions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ratatosk.core.policies import resolve_user_policy
from ratatosk.core.security import encrypt_secret, get_current_user
from ratatosk.db.models import RatatoskModule, User
from ratatosk.db.session import async_session_maker
from ratatosk.modules import module_registry, redact_credentials
from ratatosk.providers.skills import extract_zip_to_files_map, fetch_files_from_url

router = APIRouter(
    prefix="/modules",
    tags=["Modules & Extensions"],
    dependencies=[Depends(get_current_user)],
)


# ==================== SCHEMAS ====================


class ModuleInstanceCreateRequest(BaseModel):
    module_id: str = Field(..., min_length=1, max_length=150)
    name: str | None = Field(default=None, max_length=150)
    is_global: bool = False
    is_active: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] = Field(default_factory=dict)


class ModuleInstanceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    is_active: bool | None = None
    config: dict[str, Any] | None = None
    credentials: dict[str, Any] | None = Field(
        default=None,
        description="Partial credential update; set a key to null or empty string to clear it.",
    )


class ModuleInstallUrlRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=2000)
    name: str | None = Field(default=None, max_length=150)
    is_global: bool = False
    is_active: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] = Field(default_factory=dict)
    github_token: str | None = None
    auto_wrap_declarative: bool = True


class ModuleActionRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


# ==================== SERIALIZATION & GUARDS ====================


def _to_module_data(row: RatatoskModule) -> dict[str, Any]:
    masked = redact_credentials(row.credentials)
    return {
        "id": row.id,
        "module_id": row.module_id,
        "user_id": row.user_id,
        "is_global": row.user_id is None,
        "name": row.name,
        "version": row.version,
        "description": row.description,
        "source_kind": row.source_kind,
        "source_url": row.source_url,
        "has_backend_code": bool(row.has_backend_code),
        "manifest": row.manifest or {},
        "config": row.config or {},
        "credentials_masked": masked,
        "has_credentials": bool(masked),
        "is_active": bool(row.is_active),
        "storage_key": f"module:{row.id}",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def _enforce_module_manage_policy(user: User, *, is_global: bool) -> None:
    if is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can install or configure global server modules.",
        )
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.manage_modules"):
        raise HTTPException(
            status_code=403,
            detail="Managing modules is disabled by your access policy.",
        )


# ==================== FIXED ROUTES (BEFORE /{instance_id}) ====================


@router.get("/catalog")
async def list_builtin_modules_catalog() -> list[dict[str, Any]]:
    """List admin-approved builtin modules available to instantiate (e.g. MLflow)."""
    return module_registry.list_builtin_catalog()


@router.get("/list")
async def list_modules_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    include_global: bool = True,
    only_active: bool = False,
) -> list[dict[str, Any]]:
    """List installed/configured module instances accessible to the current user (secrets redacted)."""
    async with async_session_maker() as session:
        stmt = select(RatatoskModule)
        if include_global:
            stmt = stmt.where(
                or_(
                    RatatoskModule.user_id == user.id,
                    RatatoskModule.user_id.is_(None),
                )
            )
        else:
            stmt = stmt.where(RatatoskModule.user_id == user.id)
        if only_active:
            stmt = stmt.where(RatatoskModule.is_active.is_(True))
        stmt = stmt.order_by(RatatoskModule.user_id.is_not(None).asc(), RatatoskModule.name.asc())
        rows = (await session.execute(stmt)).scalars().all()
    return [_to_module_data(r) for r in rows]


@router.get("/contributions")
async def get_module_contributions_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    slot: str | None = None,
    include_global: bool = True,
) -> dict[str, Any]:
    """Single Mod Host discovery endpoint for Flutter (games, notebook media, panels, tools, table extensions)."""
    return await module_registry.get_contributions(
        user.id, slot_filter=slot, include_global=include_global
    )


@router.get("/extensions/{table}")
async def query_table_extension_endpoint(
    table: str,
    user: Annotated[User, Depends(get_current_user)],
    include_global: bool = True,
) -> dict[str, Any]:
    """Query federated items contributed by active modules for any Ratatosk table (skills, prompts, models, etc.)."""
    clean_table = table.strip().lower()
    items = await module_registry.extend_table(
        clean_table, user.id, include_global=include_global
    )
    return {
        "table": clean_table,
        "count": len(items),
        "items": items,
    }


@router.post("/instances")
async def create_builtin_module_instance_endpoint(
    data: ModuleInstanceCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a configured global (admin) or personal (user) instance of an approved builtin module (e.g. MLflow)."""
    await _enforce_module_manage_policy(user, is_global=data.is_global)
    try:
        row = await module_registry.create_builtin_instance(
            data.module_id,
            owner_user_id=None if data.is_global else user.id,
            name=data.name,
            config=data.config,
            credentials=data.credentials,
            is_active=data.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _to_module_data(row)


@router.post("/install/zip")
async def install_module_zip_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    is_global: bool = Form(default=False),
    is_active: bool = Form(default=True),
    auto_wrap_declarative: bool = Form(default=True),
) -> dict[str, Any]:
    """Install a Ratatosk module from a `.zip` bundle (`ratatosk.module.json` + assets).

    Security rule: bundles containing backend Python code (`.py` or `backend_entrypoint`)
    can ONLY be installed as global server modules by an administrator.
    """
    await _enforce_module_manage_policy(user, is_global=is_global)
    try:
        raw_bytes = await file.read()
    finally:
        await file.close()

    try:
        files_map = extract_zip_to_files_map(raw_bytes)
        row = await module_registry.install_module_bundle(
            files_map,
            owner_user_id=None if is_global else user.id,
            actor_is_admin=bool(user.is_admin),
            source_kind="zip",
            name_override=name,
            is_active=is_active,
            auto_wrap_declarative=auto_wrap_declarative,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _to_module_data(row)


@router.post("/install/url")
async def install_module_url_endpoint(
    data: ModuleInstallUrlRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Install a Ratatosk module from a GitHub repo/subpath or `.zip` URL (backend Python = admin-only)."""
    await _enforce_module_manage_policy(user, is_global=data.is_global)
    try:
        files_map, fallback = await fetch_files_from_url(
            data.url, github_token=data.github_token
        )
        row = await module_registry.install_module_bundle(
            files_map,
            owner_user_id=None if data.is_global else user.id,
            actor_is_admin=bool(user.is_admin),
            source_kind="github" if "github.com" in data.url.lower() else "url",
            source_url=data.url.strip(),
            name_override=data.name or fallback,
            config=data.config,
            credentials=data.credentials,
            is_active=data.is_active,
            auto_wrap_declarative=data.auto_wrap_declarative,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Failed to download module URL: {exc}"
        ) from exc
    return _to_module_data(row)


# ==================== INSTANCE ROUTES ====================


@router.get("/{instance_id}")
async def get_module_instance_endpoint(
    instance_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    try:
        row, _ctx, _rt = await module_registry.get_instance_and_runtime(
            instance_id, user_id=user.id, is_admin=bool(user.is_admin)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _to_module_data(row)


@router.patch("/{instance_id}")
async def update_module_instance_endpoint(
    instance_id: str,
    data: ModuleInstanceUpdateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    async with async_session_maker() as session:
        row = await session.get(RatatoskModule, instance_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Module instance not found.")
        await _enforce_module_manage_policy(user, is_global=(row.user_id is None))
        if row.user_id is not None and row.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")

        if data.name is not None and data.name.strip():
            row.name = data.name.strip()[:150]
        if data.is_active is not None:
            row.is_active = data.is_active
        if data.config is not None:
            merged_cfg = dict(row.config or {})
            merged_cfg.update(data.config)
            row.config = merged_cfg
        if data.credentials is not None:
            merged_creds = dict(row.credentials or {})
            for k, v in data.credentials.items():
                if v in (None, ""):
                    merged_creds.pop(k, None)
                else:
                    merged_creds[str(k)] = encrypt_secret(str(v))
            row.credentials = merged_creds
        row.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(row)

    module_registry.invalidate_cache(instance_id)
    return _to_module_data(row)


@router.delete("/{instance_id}")
async def delete_module_instance_endpoint(
    instance_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        row = await session.get(RatatoskModule, instance_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Module instance not found.")
    await _enforce_module_manage_policy(user, is_global=(row.user_id is None))
    if row.user_id is not None and row.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")

    await module_registry.delete_module_instance(instance_id)
    return {"status": "deleted", "id": instance_id}


@router.post("/{instance_id}/test")
async def test_module_instance_endpoint(
    instance_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Run health/capability diagnostics on a module instance (e.g. probe MLflow server)."""
    try:
        _row, ctx, rt = await module_registry.get_instance_and_runtime(
            instance_id, user_id=user.id, is_admin=bool(user.is_admin)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if rt is None:
        return {
            "ok": True,
            "module_id": ctx.module_id,
            "instance_id": ctx.instance_id,
            "name": ctx.name,
            "declarative_only": True,
            "message": "Declarative module is installed and valid.",
        }
    return await rt.test_connection(ctx)


@router.post("/{instance_id}/action/{action}")
async def run_module_action_endpoint(
    instance_id: str,
    action: str,
    data: ModuleActionRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Dispatch a custom backend action exposed by a module (games, media generators, connectors)."""
    try:
        _row, ctx, rt = await module_registry.get_instance_and_runtime(
            instance_id, user_id=user.id, is_admin=bool(user.is_admin)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not ctx.is_active:
        raise HTTPException(status_code=409, detail="Module instance is inactive.")
    if rt is None:
        raise HTTPException(
            status_code=400,
            detail=f"Module '{ctx.name}' is declarative-only and exposes no backend actions.",
        )
    try:
        return await rt.handle_action(ctx, action, data.payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{instance_id}/assets/{asset_path:path}")
async def serve_module_ui_asset_endpoint(
    instance_id: str,
    asset_path: str,
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Serve static UI assets (HTML/JS/CSS/RFW JSON) for Flutter WebView / RFW mods (blocks Python files)."""
    try:
        data, mime_type = await module_registry.read_module_asset(
            instance_id,
            asset_path,
            user_id=user.id,
            is_admin=bool(user.is_admin),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return Response(content=data, media_type=mime_type)
