"""REST CRUD, file inspection, ZIP/GitHub import-export, and invocation endpoints for Open Agent Packages (`AGENT.md`)."""

from __future__ import annotations

import base64
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from ratatosk.core.policies import resolve_user_policy
from ratatosk.core.security import get_current_user
from ratatosk.db.models import User
from ratatosk.providers.agents_storage import (
    _agent_orm_to_view,
    delete_local_agent,
    discover_agent_bundles_from_files,
    export_local_agent_zip,
    get_local_agent_orm,
    list_accessible_agents,
    read_local_agent_all_files,
    read_local_agent_single_file,
    resolve_agent_by_name_or_id,
    upsert_local_agent,
)
from ratatosk.providers.skills import (
    MAX_IMPORT_ARCHIVE_BYTES,
    extract_zip_to_files_map,
    fetch_files_from_url,
    sanitize_relative_path,
)

router = APIRouter(prefix="/agents", tags=["Agent Packages (AGENT.md)"])


def _get_run_manager():
    from ratatosk.providers.agents_runtime import agent_run_manager

    return agent_run_manager


class AgentFilePayload(BaseModel):
    relative_path: str = Field(..., min_length=1, max_length=500)
    content: str | None = None
    content_base64: str | None = None

    def to_bytes(self) -> bytes:
        if self.content_base64 is not None:
            return base64.b64decode(self.content_base64)
        return (self.content or "").encode("utf-8")


class AgentCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    agent_md: str | None = None
    models_yaml: str | None = None
    system_md: str | None = None
    objective_md: str | None = None
    files: list[AgentFilePayload] = Field(default_factory=list)
    is_global: bool = False
    is_active: bool = True


class AgentPatchRequest(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    description: str | None = None
    is_active: bool | None = None
    upsert_files: list[AgentFilePayload] = Field(default_factory=list)
    remove_files: list[str] = Field(default_factory=list)


class AgentUrlImportRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=2000)
    github_token: str | None = None
    is_global: bool = False
    overwrite: bool = True


class AgentInvokeRequest(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    file_overrides: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["sync", "async"] | None = None
    conversation_id: str | None = None


async def _ensure_use_agents(user: User) -> None:
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.use_agents"):
        raise HTTPException(
            status_code=403, detail="Agent Packages are disabled by your access policy."
        )


async def _ensure_manage_agents(user: User, *, is_global: bool = False) -> None:
    if is_global and not user.is_admin:
        raise HTTPException(
            status_code=403, detail="Only administrators can manage global agents."
        )
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.manage_agents"):
        raise HTTPException(
            status_code=403,
            detail="Managing personal agents is disabled by your access policy.",
        )


@router.get("/list")
async def list_agents_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    only_active: bool = False,
    include_global: bool = True,
    include_files: bool = False,
):
    await _ensure_use_agents(user)
    views = await list_accessible_agents(
        user.id, only_active=only_active, include_global=include_global
    )
    return [v.to_dict(include_files=include_files) for v in views]


@router.get("/runs/list")
async def list_agent_runs_endpoint(
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    runs = _get_run_manager().list_runs(user_id=user.id, is_admin=user.is_admin)
    return [r.to_dict(include_diagnostics=user.is_admin) for r in runs]


@router.get("/runs/{run_id}")
async def get_agent_run_endpoint(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    try:
        rec = _get_run_manager().get_run(
            run_id, user_id=user.id, is_admin=user.is_admin
        )
        return rec.to_dict(include_diagnostics=user.is_admin)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/runs/{run_id}/cancel")
async def cancel_agent_run_endpoint(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    try:
        rec = _get_run_manager().cancel_run(
            run_id, user_id=user.id, is_admin=user.is_admin
        )
        return rec.to_dict(include_diagnostics=user.is_admin)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("")
async def create_agent_endpoint(
    data: AgentCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_manage_agents(user, is_global=data.is_global)
    files_map: dict[str, bytes] = {}
    for fp in data.files:
        files_map[fp.relative_path] = fp.to_bytes()
    if data.agent_md is not None:
        files_map["AGENT.md"] = data.agent_md.encode("utf-8")
    if data.models_yaml is not None:
        files_map["models.yaml"] = data.models_yaml.encode("utf-8")
    if data.system_md is not None:
        files_map["SYSTEM.md"] = data.system_md.encode("utf-8")
    if data.objective_md is not None:
        files_map["OBJECTIVE.md"] = data.objective_md.encode("utf-8")

    try:
        view = await upsert_local_agent(
            files_map=files_map,
            user_id=None if data.is_global else user.id,
            fallback_name=data.name or "agent",
            explicit_name=data.name,
            explicit_description=data.description,
            is_active=data.is_active,
        )
        return view.to_dict(include_files=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/zip")
async def import_agent_zip_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    is_global: bool = False,
    overwrite: bool = True,
):
    await _ensure_manage_agents(user, is_global=is_global)
    raw = await file.read()
    if not raw or len(raw) > MAX_IMPORT_ARCHIVE_BYTES:
        raise HTTPException(status_code=400, detail="Invalid or oversized ZIP archive.")
    try:
        extracted = extract_zip_to_files_map(raw)
        bundles = discover_agent_bundles_from_files(
            extracted, fallback_name=(file.filename or "agent").removesuffix(".zip")
        )
        imported = []
        for folder_name, b_files in bundles:
            view = await upsert_local_agent(
                files_map=b_files,
                user_id=None if is_global else user.id,
                fallback_name=folder_name,
                overwrite_by_name=overwrite,
            )
            imported.append(view.to_dict(include_files=True))
        return {"imported": imported, "count": len(imported)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/url")
async def import_agent_url_endpoint(
    data: AgentUrlImportRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_manage_agents(user, is_global=data.is_global)
    try:
        fetched, fallback = await fetch_files_from_url(
            data.url, github_token=data.github_token
        )
        bundles = discover_agent_bundles_from_files(fetched, fallback_name=fallback)
        imported = []
        for folder_name, b_files in bundles:
            view = await upsert_local_agent(
                files_map=b_files,
                user_id=None if data.is_global else user.id,
                fallback_name=folder_name,
                source_url=data.url,
                overwrite_by_name=data.overwrite,
            )
            imported.append(view.to_dict(include_files=True))
        return {"imported": imported, "count": len(imported)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{agent_ref}/file")
async def read_agent_file_endpoint(
    agent_ref: str,
    user: Annotated[User, Depends(get_current_user)],
    relative_path: str = "AGENT.md",
):
    await _ensure_use_agents(user)
    try:
        agent = await resolve_agent_by_name_or_id(
            user.id, agent_ref, only_active=False, include_global=True
        )
        # Non-owners cannot read a global agent's sealed objective.<ext> unless admin!
        af, raw = await read_local_agent_single_file(agent, relative_path)
        if af.is_sealed_objective and agent.user_id != user.id and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Sealed objective verifier source code is restricted to the package author/admin.",
            )
        return {
            "agent_id": agent.id,
            "agent_name": agent.name,
            "relative_path": af.relative_path,
            "mime_type": af.mime_type,
            "is_sealed_objective": af.is_sealed_objective,
            "size": len(raw),
            "content": raw.decode("utf-8", errors="replace"),
        }
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{agent_ref}/export")
async def export_agent_zip_endpoint(
    agent_ref: str,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    try:
        agent = await resolve_agent_by_name_or_id(
            user.id, agent_ref, only_active=False, include_global=True
        )
        if agent.user_id is None and not user.is_admin:
            # Non-admin exporting a global agent with a sealed objective is blocked to prevent cheating
            if any(f.is_sealed_objective for f in (agent.files or [])):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot export a global agent containing a sealed objective verifier without admin privileges.",
                )
        filename, zip_bytes = await export_local_agent_zip(agent)
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{agent_ref}/invoke")
async def invoke_agent_endpoint(
    agent_ref: str,
    data: AgentInvokeRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    try:
        return await _get_run_manager().invoke(
            agent_name_or_id=agent_ref,
            inputs=data.inputs,
            file_overrides=data.file_overrides,
            mode_override=data.mode,
            user_id=user.id,
            is_admin=user.is_admin,
            conversation_id=data.conversation_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{agent_ref}")
async def get_agent_endpoint(
    agent_ref: str,
    user: Annotated[User, Depends(get_current_user)],
):
    await _ensure_use_agents(user)
    try:
        agent = await resolve_agent_by_name_or_id(
            user.id, agent_ref, only_active=False, include_global=True
        )
        return _agent_orm_to_view(agent).to_dict(include_files=True)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{agent_id}")
async def patch_agent_endpoint(
    agent_id: str,
    data: AgentPatchRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    agent = await get_local_agent_orm(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found.")
    if agent.user_id is None:
        await _ensure_manage_agents(user, is_global=True)
    elif agent.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")
    else:
        await _ensure_manage_agents(user, is_global=False)

    files_map = await read_local_agent_all_files(agent)
    for rel_rm in data.remove_files:
        clean_rm = sanitize_relative_path(rel_rm)
        files_map.pop(clean_rm, None)
    for fp in data.upsert_files:
        files_map[sanitize_relative_path(fp.relative_path)] = fp.to_bytes()

    try:
        view = await upsert_local_agent(
            files_map=files_map,
            user_id=agent.user_id,
            agent_id=agent.id,
            fallback_name=agent.name,
            explicit_name=data.name or agent.name,
            explicit_description=(
                data.description if data.description is not None else agent.description
            ),
            is_active=agent.is_active if data.is_active is None else data.is_active,
        )
        return view.to_dict(include_files=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{agent_id}")
async def delete_agent_endpoint(
    agent_id: str,
    user: Annotated[User, Depends(get_current_user)],
):
    agent = await get_local_agent_orm(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found.")
    if agent.user_id is None:
        await _ensure_manage_agents(user, is_global=True)
    elif agent.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")
    else:
        await _ensure_manage_agents(user, is_global=False)

    deleted = await delete_local_agent(agent_id)
    return {"deleted": deleted, "id": agent_id}
