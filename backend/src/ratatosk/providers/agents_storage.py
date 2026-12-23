"""Database storage, deduplicated blob lifecycle, ZIP/URL import-export, and progressive disclosure for Open Agent Packages (`AGENT.md`)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import selectinload

from ratatosk.db.models import Agent, AgentFile, SkillFile
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import DestPaths, FileStorageManager
from ratatosk.providers.agents_spec import (
    ParsedAgentSpec,
    extract_placeholder_target,
    is_sealed_objective_path,
    validate_and_normalize_agent_bundle,
)
from ratatosk.providers.customizations_context import normalize_customization_slug
from ratatosk.providers.skills import (
    compute_bundle_hash,
    guess_mime_type,
    pack_skill_zip,
    sanitize_relative_path,
    sha256_bytes,
)


@dataclass(slots=True)
class AgentFileSummary:
    relative_path: str
    mime_type: str
    file_size: int
    sha256: str
    is_entrypoint: bool = False
    is_sealed_objective: bool = False
    is_placeholder: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "mime_type": self.mime_type,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "is_entrypoint": self.is_entrypoint,
            "is_sealed_objective": self.is_sealed_objective,
            "is_placeholder": self.is_placeholder,
        }


@dataclass(slots=True)
class AgentPackageView:
    id: str
    name: str
    description: str | None
    version: str
    execution_mode: str
    system_prompt_mode: str
    is_global: bool
    user_id: str | None
    is_active: bool
    source_url: str | None = None
    content_hash: str = ""
    frontmatter: dict[str, Any] = field(default_factory=dict)
    models_config: dict[str, Any] = field(default_factory=dict)
    files: list[AgentFileSummary] = field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def has_sealed_objective(self) -> bool:
        return any(f.is_sealed_objective for f in self.files)

    @property
    def placeholders(self) -> list[str]:
        return [f.relative_path for f in self.files if f.is_placeholder]

    def to_dict(self, *, include_files: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "execution_mode": self.execution_mode,
            "system_prompt_mode": self.system_prompt_mode,
            "is_global": self.is_global,
            "user_id": self.user_id,
            "is_active": self.is_active,
            "source_url": self.source_url,
            "content_hash": self.content_hash,
            "frontmatter": dict(self.frontmatter),
            "models_config": dict(self.models_config),
            "has_sealed_objective": self.has_sealed_objective,
            "placeholders": self.placeholders,
            "file_count": len(self.files),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_files:
            data["files"] = [f.to_dict() for f in self.files]
        return data


def _agent_orm_to_view(agent: Agent) -> AgentPackageView:
    files_out = [
        AgentFileSummary(
            relative_path=f.relative_path,
            mime_type=f.mime_type,
            file_size=int(f.file_size or 0),
            sha256=f.sha256,
            is_entrypoint=bool(f.is_entrypoint),
            is_sealed_objective=bool(f.is_sealed_objective),
            is_placeholder=extract_placeholder_target(f.relative_path) is not None,
        )
        for f in (agent.files or [])
    ]
    return AgentPackageView(
        id=agent.id,
        name=agent.name,
        description=agent.description,
        version=agent.version,
        execution_mode=agent.execution_mode,
        system_prompt_mode=agent.system_prompt_mode,
        is_global=agent.user_id is None,
        user_id=agent.user_id,
        is_active=bool(agent.is_active),
        source_url=agent.source_url,
        content_hash=agent.content_hash,
        frontmatter=dict(agent.frontmatter or {}),
        models_config=dict(agent.models_config or {}),
        files=files_out,
        created_at=agent.created_at,
        updated_at=agent.updated_at,
    )


async def _cleanup_unreferenced_agent_blobs(file_paths: Sequence[str]) -> None:
    unique_paths = {p for p in file_paths if p}
    if not unique_paths:
        return
    storage = FileStorageManager()
    async with async_session_maker() as session:
        for rel_blob in unique_paths:
            cnt_agent = (
                await session.execute(
                    select(func.count(AgentFile.id)).where(
                        AgentFile.file_path == rel_blob
                    )
                )
            ).scalar_one()
            cnt_skill = (
                await session.execute(
                    select(func.count(SkillFile.id)).where(
                        SkillFile.file_path == rel_blob
                    )
                )
            ).scalar_one()
            if cnt_agent == 0 and cnt_skill == 0:
                await asyncio.to_thread(storage.delete_file, rel_blob)


async def upsert_local_agent(
    *,
    files_map: Mapping[str, bytes],
    user_id: str | None,
    fallback_name: str = "agent",
    explicit_name: str | None = None,
    explicit_description: str | None = None,
    source_url: str | None = None,
    is_active: bool = True,
    agent_id: str | None = None,
    overwrite_by_name: bool = True,
) -> AgentPackageView:
    """Validate and persist an Open Agent Package in SQL + deduplicated FileStorageManager."""
    parsed_spec, models_cfg, clean_files = validate_and_normalize_agent_bundle(
        files_map,
        fallback_name=fallback_name,
        explicit_name=explicit_name,
        explicit_description=explicit_description,
    )
    bundle_hash = compute_bundle_hash(clean_files)
    models_json = {task: c.to_dict() for task, c in models_cfg.items()}

    storage = FileStorageManager()
    saved_blobs: dict[str, tuple[str, str, int, str]] = {}
    for rel, raw_bytes in sorted(clean_files.items()):
        _b_hash, blob_rel_path, size = await asyncio.to_thread(
            storage.save_file, DestPaths.AGENTS, raw_bytes
        )
        saved_blobs[rel] = (
            blob_rel_path,
            guess_mime_type(rel),
            size,
            sha256_bytes(raw_bytes),
        )

    old_blob_paths: list[str] = []
    now = datetime.now(UTC)

    async with async_session_maker() as session:
        target: Agent | None = None
        if agent_id:
            target = (
                await session.execute(
                    select(Agent)
                    .options(selectinload(Agent.files))
                    .where(Agent.id == agent_id)
                )
            ).scalar_one_or_none()
            if target is None:
                raise LookupError(f"Agent '{agent_id}' not found.")
        elif overwrite_by_name:
            scope_cond = (
                Agent.user_id.is_(None)
                if user_id is None
                else Agent.user_id == user_id
            )
            target = (
                await session.execute(
                    select(Agent)
                    .options(selectinload(Agent.files))
                    .where(scope_cond, Agent.name == parsed_spec.name)
                )
            ).scalar_one_or_none()

        if target is None:
            target = Agent(
                user_id=user_id,
                name=parsed_spec.name,
                description=parsed_spec.description,
                version=parsed_spec.version,
                execution_mode=parsed_spec.execution_mode,
                system_prompt_mode=parsed_spec.system_prompt_mode,
                frontmatter=parsed_spec.to_frontmatter_dict(),
                models_config=models_json,
                source_url=source_url,
                content_hash=bundle_hash,
                is_active=is_active,
                created_at=now,
                updated_at=now,
            )
            session.add(target)
            await session.flush()
        else:
            old_blob_paths = [f.file_path for f in (target.files or [])]
            target.name = parsed_spec.name
            target.description = parsed_spec.description
            target.version = parsed_spec.version
            target.execution_mode = parsed_spec.execution_mode
            target.system_prompt_mode = parsed_spec.system_prompt_mode
            target.frontmatter = parsed_spec.to_frontmatter_dict()
            target.models_config = models_json
            if source_url is not None:
                target.source_url = source_url
            target.content_hash = bundle_hash
            target.is_active = is_active
            target.updated_at = now
            await session.execute(
                delete(AgentFile).where(AgentFile.agent_id == target.id)
            )
            await session.flush()

        for rel, (blob_rel, mime, size, digest) in saved_blobs.items():
            session.add(
                AgentFile(
                    agent_id=target.id,
                    relative_path=rel,
                    mime_type=mime,
                    file_path=blob_rel,
                    file_size=size,
                    sha256=digest,
                    is_entrypoint=(rel == "AGENT.md"),
                    is_sealed_objective=is_sealed_objective_path(rel),
                    created_at=now,
                    updated_at=now,
                )
            )

        await session.commit()
        refreshed = (
            await session.execute(
                select(Agent)
                .options(selectinload(Agent.files))
                .where(Agent.id == target.id)
            )
        ).scalar_one()
        view = _agent_orm_to_view(refreshed)

    new_blob_set = {v[0] for v in saved_blobs.values()}
    orphans = [p for p in old_blob_paths if p not in new_blob_set]
    await _cleanup_unreferenced_agent_blobs(orphans)
    return view


async def list_accessible_agents(
    user_id: str | None,
    *,
    only_active: bool = True,
    include_global: bool = True,
) -> list[AgentPackageView]:
    """Return accessible agents (personal overrides global by slug)."""
    async with async_session_maker() as session:
        if user_id and include_global:
            cond = or_(Agent.user_id.is_(None), Agent.user_id == user_id)
        elif user_id:
            cond = Agent.user_id == user_id
        else:
            cond = Agent.user_id.is_(None)

        stmt = select(Agent).options(selectinload(Agent.files)).where(cond)
        if only_active:
            stmt = stmt.where(Agent.is_active.is_(True))
        stmt = stmt.order_by(Agent.created_at.asc())
        rows = (await session.execute(stmt)).scalars().all()

    by_slug: dict[str, AgentPackageView] = {}
    for row in rows:
        if row.user_id is None:
            by_slug[row.name] = _agent_orm_to_view(row)
    for row in rows:
        if row.user_id is not None:
            by_slug[row.name] = _agent_orm_to_view(row)
    return sorted(by_slug.values(), key=lambda v: v.name)


async def get_local_agent_orm(agent_id: str) -> Agent | None:
    async with async_session_maker() as session:
        return (
            await session.execute(
                select(Agent)
                .options(selectinload(Agent.files))
                .where(Agent.id == agent_id)
            )
        ).scalar_one_or_none()


async def resolve_agent_by_name_or_id(
    user_id: str | None,
    name_or_id: str,
    *,
    only_active: bool = True,
    include_global: bool = True,
) -> Agent:
    clean = name_or_id.strip()
    if not clean:
        raise LookupError("Agent name or ID cannot be empty.")

    direct = await get_local_agent_orm(clean)
    if direct is not None:
        if (
            (direct.user_id is None and include_global)
            or (user_id is not None and direct.user_id == user_id)
        ) and (not only_active or direct.is_active):
            return direct

    slug = normalize_customization_slug(clean, fallback=clean.lower())
    async with async_session_maker() as session:
        if user_id and include_global:
            cond = or_(Agent.user_id.is_(None), Agent.user_id == user_id)
        elif user_id:
            cond = Agent.user_id == user_id
        else:
            cond = Agent.user_id.is_(None)

        stmt = (
            select(Agent)
            .options(selectinload(Agent.files))
            .where(cond, Agent.name == slug)
        )
        if only_active:
            stmt = stmt.where(Agent.is_active.is_(True))
        rows = (await session.execute(stmt)).scalars().all()

    if not rows:
        raise LookupError(f"Agent '{name_or_id}' not found or inactive.")
    # Prefer personal override over global
    for r in rows:
        if user_id and r.user_id == user_id:
            return r
    return rows[0]


async def read_local_agent_all_files(agent: Agent) -> dict[str, bytes]:
    storage = FileStorageManager()
    out: dict[str, bytes] = {}
    for f in agent.files or []:
        out[f.relative_path] = await asyncio.to_thread(storage.read_bytes, f.file_path)
    return out


async def read_local_agent_single_file(
    agent: Agent, relative_path: str
) -> tuple[AgentFile, bytes]:
    clean_rel = sanitize_relative_path(relative_path)
    if clean_rel.upper() == "AGENT.MD":
        clean_rel = "AGENT.md"
    target = next(
        (f for f in (agent.files or []) if f.relative_path == clean_rel),
        None,
    )
    if target is None:
        raise FileNotFoundError(
            f"File '{clean_rel}' does not exist in agent '{agent.name}'."
        )
    raw = await asyncio.to_thread(FileStorageManager().read_bytes, target.file_path)
    return target, raw


async def delete_local_agent(agent_id: str) -> bool:
    async with async_session_maker() as session:
        agent = (
            await session.execute(
                select(Agent)
                .options(selectinload(Agent.files))
                .where(Agent.id == agent_id)
            )
        ).scalar_one_or_none()
        if agent is None:
            return False
        blob_paths = [f.file_path for f in (agent.files or [])]
        await session.delete(agent)
        await session.commit()
    await _cleanup_unreferenced_agent_blobs(blob_paths)
    return True


async def export_local_agent_zip(agent: Agent) -> tuple[str, bytes]:
    files_map = await read_local_agent_all_files(agent)
    return f"{agent.name}.zip", pack_skill_zip(agent.name, files_map)


def discover_agent_bundles_from_files(
    raw_files: Mapping[str, bytes],
    *,
    fallback_name: str = "agent",
) -> list[tuple[str, dict[str, bytes]]]:
    """Locate one or more Agent Package roots (directories containing `AGENT.md`) inside an archive."""
    normalized = {
        sanitize_relative_path(k): bytes(v) for k, v in raw_files.items()
    }
    agent_roots: list[str] = []
    for rel in sorted(normalized.keys()):
        p = PurePosixPath(rel)
        if p.name.upper() == "AGENT.MD":
            parent = "" if str(p.parent) == "." else str(p.parent)
            agent_roots.append(parent)

    if not agent_roots:
        raise ValueError("No AGENT.md file found in imported archive.")

    # Sort shallowest first so nested files inside an agent stay in that agent!
    agent_roots.sort(key=lambda r: len(r.split("/")) if r else 0)
    claimed_roots: list[str] = []
    bundles: list[tuple[str, dict[str, bytes]]] = []

    for root in agent_roots:
        if any(root.startswith(f"{prev}/") for prev in claimed_roots if prev):
            continue
        claimed_roots.append(root)
        prefix = f"{root}/" if root else ""
        sub_files: dict[str, bytes] = {}
        for rel, data in normalized.items():
            if root == "" or rel.startswith(prefix):
                inner = rel[len(prefix) :] if prefix else rel
                sub_files[inner] = data
        folder_name = PurePosixPath(root).name if root else fallback_name
        bundles.append((folder_name, sub_files))

    return bundles


async def build_agents_context_block(user_id: str | None) -> str:
    """Build the Level-0 progressive disclosure `<available_agents>` catalog for the Orchestrator."""
    agents = await list_accessible_agents(
        user_id, only_active=True, include_global=True
    )
    if not agents:
        return ""

    lines = [
        "<available_agents>",
        "Autonomous Open Agent Packages available for delegation. "
        "Before calling `invoke_agent`, call `read_agent_spec(agent_name=\"...\")` "
        "to inspect its `AGENT.md` contract (`inputs`, `outputs`, invocation & monitoring procedure).",
    ]
    for a in agents:
        desc = (a.description or "Specialized subagent").replace("\n", " ").strip()
        lines.append(
            f"- {a.name} (mode={a.execution_mode}): {desc}"
        )
    lines.append("</available_agents>")
    return "\n".join(lines)


def serialize_orchestrator_agent_contract(
    agent: Agent,
    parsed_spec: ParsedAgentSpec,
    agent_md_text: str,
) -> dict[str, Any]:
    """Build the Level-1 contract payload returned by `read_agent_spec` to the Orchestrator."""
    placeholders = [
        f.relative_path
        for f in (agent.files or [])
        if extract_placeholder_target(f.relative_path) is not None
    ]
    return {
        "name": parsed_spec.name,
        "version": parsed_spec.version,
        "description": parsed_spec.description,
        "execution": {
            "mode": parsed_spec.execution_mode,
            "max_rounds": parsed_spec.max_rounds,
            "max_objective_attempts": parsed_spec.max_objective_attempts,
            "timeout_seconds": parsed_spec.timeout_seconds,
        },
        "inputs": {k: v.to_dict() for k, v in parsed_spec.inputs.items()},
        "outputs": {k: v.to_dict() for k, v in parsed_spec.outputs.items()},
        "models_config": dict(agent.models_config or {}),
        "placeholders": placeholders,
        "has_sealed_objective": any(
            bool(f.is_sealed_objective) for f in (agent.files or [])
        ),
        "agent_md": agent_md_text,
    }
