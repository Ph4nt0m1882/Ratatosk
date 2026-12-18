"""REST API for portable Agent Skills (`SKILL.md` + companion files), federated storage targets, and universal import/export."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ratatosk.core.policies import resolve_user_policy
from ratatosk.core.security import get_current_user
from ratatosk.db.models import Command, Rule, Skill, User
from ratatosk.db.session import async_session_maker
from ratatosk.modules.registry import module_registry
from ratatosk.providers.customizations_context import (
    ParsedMarkdownCommand,
    ParsedMarkdownRule,
)
from ratatosk.providers.skills import (
    DiscoveredAssets,
    discover_bundle_assets,
    export_customizations_zip,
    export_local_skill_zip,
    extract_zip_to_files_map,
    fetch_files_from_url,
    list_accessible_skills,
    pack_skill_zip,
    read_local_skill_all_files,
    render_command_markdown,
    render_rule_markdown,
    render_skill_md,
    resolve_and_read_skill_file,
    sanitize_relative_path,
    sha256_bytes,
    delete_local_skill,
)

router = APIRouter(prefix="/skills", tags=["Agent Skills & Import/Export"])


# ==================== SCHEMAS ====================


class SkillFileUploadItem(BaseModel):
    relative_path: str = Field(..., min_length=1, max_length=500)
    content: str
    encoding: Literal["utf-8", "base64"] = "utf-8"


class SkillCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    description: str | None = None
    version: str = Field(default="1.0.0", max_length=64)
    content: str | None = Field(
        default=None,
        description="Optional Markdown body (or full SKILL.md with frontmatter) if `files` does not already include SKILL.md.",
    )
    files: list[SkillFileUploadItem] = Field(default_factory=list)
    frontmatter: dict[str, Any] | None = None
    source_url: str | None = None
    is_global: bool = False
    is_active: bool = True
    overwrite_existing: bool = True
    storage_target: str = Field(
        default="ratatosk",
        description="Storage zone: 'ratatosk' (local DB) or 'module:<instance_id>' (e.g. MLflow).",
    )


class SkillUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    description: str | None = None
    version: str | None = Field(default=None, max_length=64)
    content: str | None = None
    files: list[SkillFileUploadItem] | None = None
    frontmatter: dict[str, Any] | None = None
    is_active: bool | None = None


class SkillTransferRequest(BaseModel):
    skill_id: str | None = Field(
        default=None, description="Local skill UUID or unified skill id (`module:<inst>:<name>`)."
    )
    skill_name: str | None = Field(default=None, max_length=150)
    source_storage: str = Field(default="ratatosk")
    target_storage: str = Field(..., min_length=1)
    target_is_global: bool = False
    delete_source: bool = False
    overwrite_existing: bool = True


class UniversalImportUrlRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=2000)
    kind_hint: Literal["auto", "skill", "rule", "command"] = "auto"
    storage_target: str = Field(
        default="ratatosk",
        description="Storage zone for imported skills: 'ratatosk' or 'module:<instance_id>'.",
    )
    is_global: bool = False
    overwrite_existing: bool = True
    github_token: str | None = None


# ==================== HELPERS ====================


async def _enforce_skill_read_policy(user: User) -> None:
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.use_skills"):
        raise HTTPException(
            status_code=403,
            detail="Agent Skills are disabled by your access policy.",
        )


async def _enforce_skill_write_policy(
    user: User, *, is_global: bool, storage_target: str = "ratatosk"
) -> None:
    if is_global and not user.is_admin and storage_target == "ratatosk":
        raise HTTPException(
            status_code=403,
            detail="Only administrators can manage shared global skills.",
        )
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.manage_skills"):
        raise HTTPException(
            status_code=403,
            detail="Managing skills is disabled by your access policy.",
        )


def _decode_upload_files(
    items: list[SkillFileUploadItem],
    *,
    name: str | None = None,
    description: str | None = None,
    version: str = "1.0.0",
    content: str | None = None,
    frontmatter: dict[str, Any] | None = None,
) -> dict[str, bytes]:
    files_map: dict[str, bytes] = {}
    for item in items:
        rel = sanitize_relative_path(item.relative_path)
        if item.encoding == "base64":
            raw = base64.b64decode(item.content)
        else:
            raw = item.content.encode("utf-8")
        files_map[rel] = raw

    has_skill_md = any(k.upper() == "SKILL.MD" for k in files_map)
    if not has_skill_md:
        if content is None:
            raise ValueError("Provide either 'content' or a 'SKILL.md' entry in 'files'.")
        raw_content = content.strip()
        if raw_content.startswith("---\n"):
            skill_md_str = raw_content + "\n"
        else:
            skill_md_str = render_skill_md(
                name or "skill",
                description,
                raw_content,
                version=version,
                extra_frontmatter=frontmatter,
            )
        files_map["SKILL.md"] = skill_md_str.encode("utf-8")
    return files_map


async def _persist_imported_assets(
    discovered: DiscoveredAssets,
    *,
    user: User,
    is_global: bool,
    storage_target: str,
    overwrite_existing: bool,
    source_url: str | None = None,
) -> dict[str, Any]:
    owner_uid = None if is_global else user.id
    imported_skills: list[dict[str, Any]] = []
    imported_rules: list[dict[str, Any]] = []
    imported_commands: list[dict[str, Any]] = []
    errors: list[str] = []

    for bundle in discovered.skills:
        try:
            view = await module_registry.write_skill_to_storage_target(
                storage_target,
                files=bundle.files,
                owner_user_id=owner_uid,
                actor_user_id=user.id,
                actor_is_admin=bool(user.is_admin),
                name=bundle.name,
                source_url=source_url,
                overwrite_existing=overwrite_existing,
            )
            imported_skills.append(view.to_dict(include_files=True))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"skill '{bundle.name}': {exc}")

    if discovered.rules or discovered.commands:
        if is_global and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can import global rules or commands.",
            )
        now = datetime.now(UTC)
        async with async_session_maker() as session:
            for pr in discovered.rules:
                imported_rules.append(
                    await _upsert_rule_from_parsed(
                        session,
                        pr,
                        owner_uid=owner_uid,
                        source_url=source_url,
                        overwrite_existing=overwrite_existing,
                        now=now,
                    )
                )
            for pc in discovered.commands:
                imported_commands.append(
                    await _upsert_command_from_parsed(
                        session,
                        pc,
                        owner_uid=owner_uid,
                        source_url=source_url,
                        overwrite_existing=overwrite_existing,
                        now=now,
                    )
                )
            await session.commit()

    return {
        "storage_target": storage_target,
        "source_url": source_url,
        "skills": imported_skills,
        "rules": imported_rules,
        "commands": imported_commands,
        "skipped_paths": discovered.skipped_paths,
        "errors": errors,
        "counts": {
            "skills": len(imported_skills),
            "rules": len(imported_rules),
            "commands": len(imported_commands),
        },
    }


async def _upsert_rule_from_parsed(
    session,
    pr: ParsedMarkdownRule,
    *,
    owner_uid: str | None,
    source_url: str | None,
    overwrite_existing: bool,
    now: datetime,
) -> dict[str, Any]:
    scope_cond = (
        Rule.user_id.is_(None) if owner_uid is None else Rule.user_id == owner_uid
    )
    existing = (
        await session.execute(
            select(Rule).where(scope_cond, func.lower(Rule.name) == pr.name.lower())
        )
    ).scalar_one_or_none()

    if existing is not None:
        if not overwrite_existing:
            return {"id": existing.id, "name": existing.name, "status": "skipped"}
        existing.description = pr.description
        existing.content = pr.content
        existing.trigger_mode = pr.trigger_mode
        existing.application_rules = pr.application_rules
        existing.file_patterns = pr.file_patterns or None
        existing.target_tasks = pr.target_tasks or None
        existing.is_active = pr.is_active
        if source_url:
            existing.source_url = source_url
        existing.content_hash = sha256_bytes(render_rule_markdown(existing).encode("utf-8"))
        existing.updated_at = now
        return {"id": existing.id, "name": existing.name, "status": "updated"}

    row = Rule(
        user_id=owner_uid,
        name=pr.name,
        description=pr.description,
        content=pr.content,
        trigger_mode=pr.trigger_mode,
        application_rules=pr.application_rules,
        file_patterns=pr.file_patterns or None,
        target_tasks=pr.target_tasks or None,
        source_url=source_url,
        is_active=pr.is_active,
        created_at=now,
        updated_at=now,
    )
    row.content_hash = sha256_bytes(render_rule_markdown(row).encode("utf-8"))
    session.add(row)
    await session.flush()
    return {"id": row.id, "name": row.name, "status": "created"}


async def _upsert_command_from_parsed(
    session,
    pc: ParsedMarkdownCommand,
    *,
    owner_uid: str | None,
    source_url: str | None,
    overwrite_existing: bool,
    now: datetime,
) -> dict[str, Any]:
    scope_cond = (
        Command.user_id.is_(None) if owner_uid is None else Command.user_id == owner_uid
    )
    existing = (
        await session.execute(
            select(Command).where(scope_cond, func.lower(Command.name) == pc.name.lower())
        )
    ).scalar_one_or_none()

    if existing is not None:
        if not overwrite_existing:
            return {"id": existing.id, "name": existing.name, "status": "skipped"}
        existing.description = pc.description
        existing.content = pc.content
        existing.is_active = pc.is_active
        if source_url:
            existing.source_url = source_url
        existing.content_hash = sha256_bytes(
            render_command_markdown(existing).encode("utf-8")
        )
        existing.updated_at = now
        return {"id": existing.id, "name": existing.name, "status": "updated"}

    row = Command(
        user_id=owner_uid,
        name=pc.name,
        description=pc.description,
        content=pc.content,
        source_url=source_url,
        is_active=pc.is_active,
        created_at=now,
        updated_at=now,
    )
    row.content_hash = sha256_bytes(render_command_markdown(row).encode("utf-8"))
    session.add(row)
    await session.flush()
    return {"id": row.id, "name": row.name, "status": "created"}


# ==================== ROUTES ====================


@router.get("/storage-targets")
async def get_skill_storage_targets(
    user: Annotated[User, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """List available storage zones where skills can be stored (Ratatosk + active writable modules like MLflow)."""
    await _enforce_skill_read_policy(user)
    return await module_registry.list_storage_targets(
        "skills", user.id, is_admin=bool(user.is_admin)
    )


@router.get("/list")
async def list_skills_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    include_global: bool = True,
    include_modules: bool = True,
    only_active: bool = False,
    storage: str | None = None,
    include_files: bool = False,
) -> list[dict[str, Any]]:
    """List unified Agent Skills across Ratatosk local DB, installed modules, and federated backends (e.g. MLflow)."""
    await _enforce_skill_read_policy(user)
    views = await list_accessible_skills(
        user.id,
        include_global=include_global,
        include_modules=include_modules,
        only_active=only_active,
        storage_filter=storage,
    )
    return [v.to_dict(include_files=include_files) for v in views]


@router.get("/file")
async def read_skill_file_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    skill: str,
    relative_path: str = "SKILL.md",
    storage: str | None = None,
) -> dict[str, Any]:
    """Read `SKILL.md` or any companion file inside a local or federated skill."""
    await _enforce_skill_read_policy(user)
    try:
        return await resolve_and_read_skill_file(
            user.id,
            skill,
            relative_path=relative_path,
            storage=storage,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _read_remote_skill_all_files(
    chosen, *, user_id: str
) -> dict[str, bytes]:
    files_map: dict[str, bytes] = {}
    initial_paths = [f.relative_path for f in chosen.files] or ["SKILL.md"]
    discovered_paths: list[str] = list(initial_paths)
    idx = 0
    while idx < len(discovered_paths):
        rel = discovered_paths[idx]
        idx += 1
        if rel in files_map:
            continue
        raw, _mime, avail = await module_registry.read_module_skill_file(
            chosen, rel, user_id=user_id
        )
        files_map[rel] = raw
        for extra in avail:
            if extra not in discovered_paths:
                discovered_paths.append(extra)
    return files_map


@router.get("/export")
async def export_skill_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    skill: str,
    storage: str | None = None,
) -> Response:
    """Export a single skill (local Ratatosk or federated module/MLflow) as a portable `.zip` archive."""
    await _enforce_skill_read_policy(user)
    views = await list_accessible_skills(
        user.id,
        include_global=True,
        include_modules=True,
        only_active=False,
        storage_filter=storage,
    )
    needle = skill.strip().lower()
    chosen = next(
        (v for v in views if v.id.lower() == needle or v.name.lower() == needle),
        None,
    )
    if chosen is None:
        raise HTTPException(status_code=404, detail=f"Skill '{skill}' not found.")

    if chosen.storage == "ratatosk":
        filename, zip_bytes = await export_local_skill_zip(chosen.id)
    else:
        files_map = await _read_remote_skill_all_files(chosen, user_id=user.id)
        filename = f"{chosen.name}.zip"
        zip_bytes = pack_skill_zip(chosen.name, files_map)

    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export-bundle")
async def export_customizations_bundle_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    include_global: bool = True,
    include_skills: bool = True,
    include_rules: bool = True,
    include_commands: bool = True,
) -> Response:
    """Export accessible local skills, rules, and commands as one portable standard `.zip` bundle."""
    await _enforce_skill_read_policy(user)
    zip_bytes = await export_customizations_zip(
        user.id,
        include_global=include_global,
        include_skills=include_skills,
        include_rules=include_rules,
        include_commands=include_commands,
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="ratatosk-customizations.zip"'
        },
    )


@router.get("")
async def get_skill_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    skill_id: str,
    storage: str | None = None,
) -> dict[str, Any]:
    """Get metadata and file manifest of a specific skill (local or federated)."""
    await _enforce_skill_read_policy(user)
    views = await list_accessible_skills(
        user.id,
        include_global=True,
        include_modules=True,
        only_active=False,
        storage_filter=storage,
    )
    needle = skill_id.strip().lower()
    chosen = next(
        (v for v in views if v.id.lower() == needle or v.name.lower() == needle),
        None,
    )
    if chosen is None:
        raise HTTPException(status_code=404, detail="Skill not found.")
    return chosen.to_dict(include_files=True)


@router.post("/create")
async def create_skill_endpoint(
    data: SkillCreateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create or upsert a skill in the chosen storage target (`ratatosk` or `module:<instance_id>`)."""
    await _enforce_skill_write_policy(
        user, is_global=data.is_global, storage_target=data.storage_target
    )
    try:
        files_map = _decode_upload_files(
            data.files,
            name=data.name,
            description=data.description,
            version=data.version,
            content=data.content,
            frontmatter=data.frontmatter,
        )
        view = await module_registry.write_skill_to_storage_target(
            data.storage_target,
            files=files_map,
            owner_user_id=None if data.is_global else user.id,
            actor_user_id=user.id,
            actor_is_admin=bool(user.is_admin),
            name=data.name,
            description=data.description,
            version=data.version,
            frontmatter=data.frontmatter,
            source_url=data.source_url,
            is_active=data.is_active,
            overwrite_existing=data.overwrite_existing,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Remote storage error: {exc}"
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return view.to_dict(include_files=True)


@router.patch("")
async def update_local_skill_endpoint(
    skill_id: str,
    data: SkillUpdateRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a local Ratatosk skill (metadata, active toggle, or companion files)."""
    async with async_session_maker() as session:
        row = await session.get(Skill, skill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Local skill not found.")
    await _enforce_skill_write_policy(user, is_global=(row.user_id is None))
    if row.user_id is not None and row.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")

    skill_orm, existing_files = await read_local_skill_all_files(skill_id)
    if data.files is not None or data.content is not None:
        try:
            new_files = _decode_upload_files(
                data.files or [],
                name=data.name or skill_orm.name,
                description=(
                    data.description
                    if data.description is not None
                    else skill_orm.description
                ),
                version=data.version or skill_orm.version,
                content=data.content,
                frontmatter=(
                    data.frontmatter
                    if data.frontmatter is not None
                    else skill_orm.frontmatter
                ),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        new_files = existing_files

    view = await module_registry.write_skill_to_storage_target(
        "ratatosk",
        files=new_files,
        owner_user_id=skill_orm.user_id,
        actor_user_id=user.id,
        actor_is_admin=bool(user.is_admin),
        name=data.name or skill_orm.name,
        description=(
            data.description
            if data.description is not None
            else skill_orm.description
        ),
        version=data.version or skill_orm.version,
        frontmatter=(
            data.frontmatter
            if data.frontmatter is not None
            else skill_orm.frontmatter
        ),
        source_url=skill_orm.source_url,
        is_active=(
            data.is_active if data.is_active is not None else bool(skill_orm.is_active)
        ),
        overwrite_existing=True,
    )
    return view.to_dict(include_files=True)


@router.delete("")
async def delete_skill_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    skill_id: str | None = None,
    skill_name: str | None = None,
    storage: str = "ratatosk",
) -> dict[str, Any]:
    """Delete a skill from Ratatosk local DB or a writable federated module (e.g. MLflow)."""
    if storage == "ratatosk":
        if not skill_id:
            raise HTTPException(
                status_code=422, detail="skill_id is required when storage='ratatosk'."
            )
        async with async_session_maker() as session:
            row = await session.get(Skill, skill_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Skill not found.")
        await _enforce_skill_write_policy(user, is_global=(row.user_id is None))
        if row.user_id is not None and row.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")
        await delete_local_skill(skill_id)
        return {"status": "deleted", "id": skill_id, "storage": "ratatosk"}

    # Delete from remote federated module storage
    await _enforce_skill_write_policy(user, is_global=False, storage_target=storage)
    target_name = skill_name
    if not target_name and skill_id and ":" in skill_id:
        target_name = skill_id.rsplit(":", 1)[-1]
    if not target_name:
        raise HTTPException(
            status_code=422, detail="skill_name is required for remote storage deletion."
        )
    try:
        deleted = await module_registry.delete_skill_from_storage_target(
            storage,
            target_name,
            actor_user_id=user.id,
            actor_is_admin=bool(user.is_admin),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not deleted:
        raise HTTPException(status_code=404, detail="Skill not found in remote storage.")
    return {"status": "deleted", "name": target_name, "storage": storage}


@router.post("/transfer")
async def transfer_skill_endpoint(
    data: SkillTransferRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Copy or move a skill between storage zones (e.g. Ratatosk <-> MLflow)."""
    await _enforce_skill_write_policy(
        user, is_global=data.target_is_global, storage_target=data.target_storage
    )
    needle = (data.skill_id or data.skill_name or "").strip()
    if not needle:
        raise HTTPException(
            status_code=422, detail="Provide either skill_id or skill_name."
        )

    views = await list_accessible_skills(
        user.id,
        include_global=True,
        include_modules=True,
        only_active=False,
        storage_filter=data.source_storage,
    )
    chosen = next(
        (
            v
            for v in views
            if v.id.lower() == needle.lower() or v.name.lower() == needle.lower()
        ),
        None,
    )
    if chosen is None:
        raise HTTPException(
            status_code=404,
            detail=f"Skill '{needle}' not found in source storage '{data.source_storage}'.",
        )

    if chosen.storage == "ratatosk":
        _orm, files_map = await read_local_skill_all_files(chosen.id)
    else:
        files_map = await _read_remote_skill_all_files(chosen, user_id=user.id)

    try:
        created = await module_registry.write_skill_to_storage_target(
            data.target_storage,
            files=files_map,
            owner_user_id=None if data.target_is_global else user.id,
            actor_user_id=user.id,
            actor_is_admin=bool(user.is_admin),
            name=chosen.name,
            description=chosen.description,
            version=chosen.version,
            source_url=chosen.source_url,
            overwrite_existing=data.overwrite_existing,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    source_deleted = False
    if data.delete_source and data.source_storage != data.target_storage:
        if chosen.storage == "ratatosk":
            if chosen.is_global and not user.is_admin:
                raise HTTPException(
                    status_code=403,
                    detail="Only administrators can move (delete) a global local skill.",
                )
            source_deleted = await delete_local_skill(chosen.id)
        else:
            source_deleted = await module_registry.delete_skill_from_storage_target(
                chosen.storage,
                chosen.name,
                actor_user_id=user.id,
                actor_is_admin=bool(user.is_admin),
            )

    return {
        "skill": created.to_dict(include_files=True),
        "source_storage": chosen.storage,
        "target_storage": data.target_storage,
        "source_deleted": source_deleted,
    }


@router.post("/import/zip")
async def import_zip_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    kind_hint: Literal["auto", "skill", "rule", "command"] = Form(default="auto"),
    storage_target: str = Form(default="ratatosk"),
    is_global: bool = Form(default=False),
    overwrite_existing: bool = Form(default=True),
) -> dict[str, Any]:
    """Import skills (`SKILL.md` + companions), rules, and/or commands from a `.zip` archive."""
    await _enforce_skill_write_policy(
        user, is_global=is_global, storage_target=storage_target
    )
    try:
        raw_bytes = await file.read()
    finally:
        await file.close()

    try:
        files_map = extract_zip_to_files_map(raw_bytes)
        discovered = discover_bundle_assets(
            files_map,
            kind_hint=kind_hint,
            fallback_name=(file.filename or "imported").removesuffix(".zip"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not (discovered.skills or discovered.rules or discovered.commands):
        raise HTTPException(
            status_code=422,
            detail="No importable skills, rules, or commands found in the uploaded archive.",
        )

    return await _persist_imported_assets(
        discovered,
        user=user,
        is_global=is_global,
        storage_target=storage_target,
        overwrite_existing=overwrite_existing,
    )


@router.post("/import/url")
async def import_url_endpoint(
    data: UniversalImportUrlRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Import skills, rules, and/or commands from a GitHub repo/subdirectory, raw `.md`, or `.zip` URL."""
    await _enforce_skill_write_policy(
        user, is_global=data.is_global, storage_target=data.storage_target
    )
    try:
        files_map, fallback = await fetch_files_from_url(
            data.url, github_token=data.github_token
        )
        discovered = discover_bundle_assets(
            files_map, kind_hint=data.kind_hint, fallback_name=fallback
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Failed to fetch import URL: {exc}"
        ) from exc

    if not (discovered.skills or discovered.rules or discovered.commands):
        raise HTTPException(
            status_code=422,
            detail="No importable skills, rules, or commands found at the provided URL.",
        )

    return await _persist_imported_assets(
        discovered,
        user=user,
        is_global=data.is_global,
        storage_target=data.storage_target,
        overwrite_existing=data.overwrite_existing,
        source_url=data.url.strip(),
    )
