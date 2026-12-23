"""Portable Agent Skills engine (`SKILL.md` + companion files) & universal import/export.

Supports:
- Standard `SKILL.md` YAML frontmatter + arbitrary companion files (`references/*`,
  `scripts/*`, `assets/*`) stored deduplicated via `FileStorageManager`.
- Lossless canonical Markdown export for `Rule`, `Command`, and `Skill` bundles.
- Universal import from `.zip` archives, multi-file uploads, raw URLs, and GitHub
  repository/subdirectory URLs (`github.com/owner/repo[/tree/branch/subpath]`).
- Transparent federation with Ratatosk Modules (`TableExtensionPoint` for `skills`
  and declarative module-bundled skills) so local and remote skills (e.g. MLflow)
  appear in one unified catalog without duplicating remote content in SQL.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import mimetypes
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
import yaml
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import selectinload

from ratatosk.db.models import Command, Rule, Skill, SkillFile
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import DestPaths, FileStorageManager
from ratatosk.providers.customizations_context import (
    ParsedMarkdownCommand,
    ParsedMarkdownRule,
    _split_frontmatter,
    normalize_customization_slug,
    parse_markdown_command,
    parse_markdown_rule,
)
from ratatosk.providers.embeddings import embed_texts

logger = logging.getLogger(__name__)

MAX_IMPORT_ARCHIVE_BYTES = 25 * 1024 * 1024  # 25 MiB
MAX_IMPORT_FILES = 250
MAX_SKILL_FILE_READ_CHARS = 32_000
BUILTIN_SKILLS_DIR = Path(__file__).resolve().parents[3] / "assets" / "skills"

_GITHUB_TREE_RE = re.compile(
    r"^/([^/]+)/([^/]+?)(?:\.git)?(?:/tree/([^/]+)(?:/(.*))?)?/?$"
)
_GITHUB_BLOB_RE = re.compile(r"^/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")


# ==================== PATH & HASH HELPERS ====================


def sanitize_relative_path(raw: str) -> str:
    """Validate and normalize a POSIX relative path inside a skill/module bundle."""
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid relative path: {raw!r}")
    normalized = raw.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    if not normalized:
        raise ValueError(f"Empty relative path: {raw!r}")

    parts: list[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"Path traversal is forbidden: {raw!r}")
        parts.append(part)

    if not parts:
        raise ValueError(f"Invalid relative path: {raw!r}")
    clean = "/".join(parts)
    if len(clean) > 500:
        raise ValueError(f"Relative path too long: {clean[:60]}...")
    return clean


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_bundle_hash(files: Mapping[str, bytes]) -> str:
    """Deterministic SHA-256 fingerprint over sorted `(relative_path, file_sha256)` pairs."""
    h = hashlib.sha256()
    for rel in sorted(files.keys()):
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(sha256_bytes(files[rel]).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def guess_mime_type(rel_path: str, explicit: str | None = None) -> str:
    if explicit and "/" in explicit:
        return explicit.strip().lower()[:100]
    low = rel_path.lower()
    if low.endswith((".md", ".mdc", ".markdown")):
        return "text/markdown"
    if low.endswith((".yaml", ".yml")):
        return "application/x-yaml"
    if low.endswith(".json"):
        return "application/json"
    if low.endswith(".py"):
        return "text/x-python"
    if low.endswith(".sh"):
        return "text/x-shellscript"
    guessed, _ = mimetypes.guess_type(rel_path)
    return (guessed or "text/plain")[:100]


# ==================== CANONICAL MARKDOWN PARSING & RENDERING ====================


@dataclass(slots=True)
class ParsedSkillEntry:
    name: str
    description: str | None
    version: str
    body: str
    frontmatter: dict[str, Any] = field(default_factory=dict)


def parse_skill_md(
    raw_markdown: str, *, fallback_name: str = "skill"
) -> ParsedSkillEntry:
    """Parse a standard `SKILL.md` file (agentskills.io / Antigravity / Claude / MLflow)."""
    meta, body = _split_frontmatter(raw_markdown)
    raw_name = str(meta.get("name") or fallback_name).strip()
    name = normalize_customization_slug(raw_name, fallback="skill")

    desc_raw = meta.get("description")
    description = (
        str(desc_raw).strip()
        if desc_raw is not None and str(desc_raw).strip()
        else None
    )
    ver_raw = meta.get("version")
    version = (
        str(ver_raw).strip()[:64]
        if ver_raw is not None and str(ver_raw).strip()
        else "1.0.0"
    )
    extra = {
        k: v
        for k, v in meta.items()
        if k not in ("name", "description", "version")
    }
    return ParsedSkillEntry(
        name=name,
        description=description,
        version=version,
        body=body,
        frontmatter=extra,
    )


def render_skill_md(
    name: str,
    description: str | None,
    body: str,
    *,
    version: str = "1.0.0",
    extra_frontmatter: dict[str, Any] | None = None,
) -> str:
    """Render a canonical `SKILL.md` with YAML frontmatter."""
    fm: dict[str, Any] = {"name": name}
    if description:
        fm["description"] = description
    if version and version != "1.0.0":
        fm["version"] = version
    if extra_frontmatter:
        for k, v in extra_frontmatter.items():
            if k not in fm and v is not None:
                fm[k] = v
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    clean_body = (body or "").strip()
    return f"---\n{yaml_text}\n---\n\n{clean_body}\n"


def render_rule_markdown(rule: Rule) -> str:
    """Render a `Rule` ORM row as a standard `.md` file with YAML frontmatter."""
    fm: dict[str, Any] = {"name": rule.name}
    if rule.description:
        fm["description"] = rule.description
    fm["trigger_mode"] = rule.trigger_mode
    if rule.application_rules:
        fm["application_rules"] = rule.application_rules
    if rule.file_patterns:
        fm["file_patterns"] = list(rule.file_patterns)
    if rule.target_tasks:
        fm["target_tasks"] = list(rule.target_tasks)
    if not rule.is_active:
        fm["is_active"] = False
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_text}\n---\n\n{(rule.content or '').strip()}\n"


def render_command_markdown(cmd: Command) -> str:
    """Render a `Command` ORM row as a standard `.md` file with YAML frontmatter."""
    fm: dict[str, Any] = {"name": cmd.name}
    if cmd.description:
        fm["description"] = cmd.description
    if not cmd.is_active:
        fm["is_active"] = False
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_text}\n---\n\n{(cmd.content or '').strip()}\n"


# ==================== UNIFIED SKILL DATA STRUCTURES ====================


@dataclass(slots=True)
class SkillFileSummary:
    relative_path: str
    mime_type: str
    file_size: int
    sha256: str
    is_entrypoint: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "mime_type": self.mime_type,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "is_entrypoint": self.is_entrypoint,
        }


@dataclass(slots=True)
class UnifiedSkillView:
    """Unified skill representation across Ratatosk DB, module bundles, and remote connectors (e.g. MLflow)."""

    id: str
    name: str
    description: str | None
    version: str
    is_global: bool
    user_id: str | None
    is_active: bool
    storage: str = "ratatosk"  # "ratatosk" or "module:<instance_id>"
    storage_label: str = "Ratatosk"
    module_id: str | None = None
    module_instance_id: str | None = None
    read_only: bool = False
    source_url: str | None = None
    content_hash: str = ""
    frontmatter: dict[str, Any] = field(default_factory=dict)
    files: list[SkillFileSummary] = field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def to_dict(self, *, include_files: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "is_global": self.is_global,
            "user_id": self.user_id,
            "is_active": self.is_active,
            "storage": self.storage,
            "storage_label": self.storage_label,
            "module_id": self.module_id,
            "module_instance_id": self.module_instance_id,
            "read_only": self.read_only,
            "source_url": self.source_url,
            "content_hash": self.content_hash,
            "frontmatter": dict(self.frontmatter),
            "file_count": len(self.files),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_files:
            data["files"] = [f.to_dict() for f in self.files]
        return data


def build_skill_file_summaries(files: Mapping[str, bytes]) -> list[SkillFileSummary]:
    """Build deterministic `SkillFileSummary` metadata entries for a `{relative_path: bytes}` map."""
    return [
        SkillFileSummary(
            relative_path=rel,
            mime_type=guess_mime_type(rel),
            file_size=len(raw),
            sha256=sha256_bytes(raw),
            is_entrypoint=(rel == "SKILL.md"),
        )
        for rel, raw in sorted(files.items())
    ]


def _skill_orm_to_view(skill: Skill) -> UnifiedSkillView:
    files_out = [
        SkillFileSummary(
            relative_path=f.relative_path,
            mime_type=f.mime_type,
            file_size=int(f.file_size or 0),
            sha256=f.sha256,
            is_entrypoint=bool(f.is_entrypoint),
        )
        for f in (skill.files or [])
    ]
    return UnifiedSkillView(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        version=skill.version,
        is_global=skill.user_id is None,
        user_id=skill.user_id,
        is_active=bool(skill.is_active),
        storage="ratatosk",
        storage_label="Ratatosk",
        read_only=False,
        source_url=skill.source_url,
        content_hash=skill.content_hash,
        frontmatter=dict(skill.frontmatter or {}),
        files=files_out,
        created_at=skill.created_at,
        updated_at=skill.updated_at,
    )


# ==================== LOCAL SKILL STORAGE OPERATIONS ====================


def _normalize_skill_files_map(
    raw_files: Mapping[str, bytes],
    *,
    fallback_name: str = "skill",
    explicit_name: str | None = None,
    explicit_description: str | None = None,
    explicit_version: str | None = None,
    explicit_frontmatter: dict[str, Any] | None = None,
) -> tuple[ParsedSkillEntry, dict[str, bytes]]:
    """Validate a skill bundle map, ensuring canonical `SKILL.md` is present."""
    clean_files: dict[str, bytes] = {}
    entrypoint_key: str | None = None

    for raw_rel, content in raw_files.items():
        rel = sanitize_relative_path(raw_rel)
        if rel.upper() == "SKILL.MD":
            rel = "SKILL.md"
            entrypoint_key = "SKILL.md"
        clean_files[rel] = bytes(content)

    if not clean_files:
        raise ValueError("Skill bundle must contain at least SKILL.md.")

    if entrypoint_key is None:
        # Check if there's a single markdown file we can promote to SKILL.md
        md_keys = [k for k in clean_files if k.lower().endswith((".md", ".mdc"))]
        if len(clean_files) == 1 and md_keys:
            only_key = md_keys[0]
            clean_files["SKILL.md"] = clean_files.pop(only_key)
            entrypoint_key = "SKILL.md"
        else:
            raise ValueError("Skill bundle is missing required root 'SKILL.md' file.")

    skill_md_text = clean_files["SKILL.md"].decode("utf-8", errors="replace")
    parsed = parse_skill_md(skill_md_text, fallback_name=explicit_name or fallback_name)

    if explicit_name:
        parsed.name = normalize_customization_slug(explicit_name, fallback=parsed.name)
    if explicit_description is not None:
        parsed.description = explicit_description.strip() or None
    if explicit_version:
        parsed.version = explicit_version.strip()[:64]
    if explicit_frontmatter:
        merged_fm = dict(parsed.frontmatter)
        merged_fm.update(explicit_frontmatter)
        parsed.frontmatter = merged_fm

    # Re-render SKILL.md only if explicit metadata overrides were requested
    if any(
        x is not None
        for x in (
            explicit_name,
            explicit_description,
            explicit_version,
            explicit_frontmatter,
        )
    ):
        clean_files["SKILL.md"] = render_skill_md(
            parsed.name,
            parsed.description,
            parsed.body,
            version=parsed.version,
            extra_frontmatter=parsed.frontmatter,
        ).encode("utf-8")

    return parsed, clean_files


async def _cleanup_unreferenced_skill_blobs(file_paths: Sequence[str]) -> None:
    """Remove deduplicated disk blobs no longer referenced by any `SkillFile` row."""
    unique_paths = {p for p in file_paths if p}
    if not unique_paths:
        return
    async with async_session_maker() as session:
        still_used = set(
            (
                await session.execute(
                    select(SkillFile.file_path).where(
                        SkillFile.file_path.in_(unique_paths)
                    )
                )
            )
            .scalars()
            .all()
        )
    orphans = unique_paths - still_used
    if not orphans:
        return
    storage = FileStorageManager()
    for rel_path in orphans:
        try:
            await asyncio.to_thread(storage.delete_file, rel_path)
        except Exception:  # noqa: BLE001
            logger.debug("Failed to delete orphan skill blob %s", rel_path, exc_info=True)


async def _compute_skill_embedding_optional(
    name: str,
    description: str | None,
    *,
    user_id: str | None,
) -> tuple[list[float] | None, str | None]:
    text = f"{name}: {description or ''}".strip(": ").strip()
    if not text:
        return None, None
    try:
        vecs, model_id = await embed_texts([text], user_id=user_id)
        if vecs:
            return vecs[0], model_id
    except Exception:  # noqa: BLE001
        logger.debug("Skill saved without semantic embedding", exc_info=True)
    return None, None


async def upsert_local_skill(
    files: Mapping[str, bytes],
    *,
    owner_user_id: str | None,
    actor_user_id: str | None = None,
    name: str | None = None,
    description: str | None = None,
    version: str | None = None,
    frontmatter: dict[str, Any] | None = None,
    source_url: str | None = None,
    is_active: bool = True,
    overwrite_existing: bool = True,
    compute_embedding: bool = True,
) -> UnifiedSkillView:
    """Create or update a local Ratatosk `Skill` and its `SkillFile` bundle."""
    parsed, clean_files = _normalize_skill_files_map(
        files,
        fallback_name=name or "skill",
        explicit_name=name,
        explicit_description=description,
        explicit_version=version,
        explicit_frontmatter=frontmatter,
    )
    bundle_hash = compute_bundle_hash(clean_files)

    storage = FileStorageManager()
    stored_records: list[tuple[str, str, str, int, str, bool]] = []
    for rel_path, raw_bytes in sorted(clean_files.items()):
        _file_hash, disk_rel_path, size = await asyncio.to_thread(
            storage.save_file,
            DestPaths.SKILLS,
            raw_bytes,
        )
        stored_records.append(
            (
                rel_path,
                guess_mime_type(rel_path),
                disk_rel_path,
                size,
                sha256_bytes(raw_bytes),
                rel_path == "SKILL.md",
            )
        )

    emb: list[float] | None = None
    emb_model: str | None = None
    if compute_embedding:
        emb, emb_model = await _compute_skill_embedding_optional(
            parsed.name, parsed.description, user_id=actor_user_id or owner_user_id
        )

    old_blob_paths: list[str] = []
    now = datetime.now(UTC)

    async with async_session_maker() as session:
        scope_cond = (
            Skill.user_id.is_(None)
            if owner_user_id is None
            else Skill.user_id == owner_user_id
        )
        existing = (
            await session.execute(
                select(Skill)
                .options(selectinload(Skill.files))
                .where(scope_cond, func.lower(Skill.name) == parsed.name.lower())
            )
        ).scalar_one_or_none()

        if existing is not None:
            if not overwrite_existing:
                raise FileExistsError(
                    f"Skill '{parsed.name}' already exists in this scope."
                )
            old_blob_paths = [f.file_path for f in existing.files]
            existing.description = parsed.description
            existing.version = parsed.version
            existing.frontmatter = parsed.frontmatter or None
            if source_url is not None:
                existing.source_url = source_url
            existing.content_hash = bundle_hash
            existing.is_active = is_active
            if emb is not None:
                existing.embedding = emb
                existing.embedding_model = emb_model
            existing.updated_at = now

            await session.execute(
                delete(SkillFile).where(SkillFile.skill_id == existing.id)
            )
            skill_obj = existing
        else:
            skill_obj = Skill(
                user_id=owner_user_id,
                name=parsed.name,
                description=parsed.description,
                version=parsed.version,
                frontmatter=parsed.frontmatter or None,
                source_url=source_url,
                content_hash=bundle_hash,
                embedding=emb,
                embedding_model=emb_model,
                is_active=is_active,
                created_at=now,
                updated_at=now,
            )
            session.add(skill_obj)
            await session.flush()

        file_rows = [
            SkillFile(
                skill_id=skill_obj.id,
                relative_path=rel_path,
                mime_type=mime,
                file_path=disk_rel,
                file_size=size,
                sha256=digest,
                is_entrypoint=is_ep,
                created_at=now,
                updated_at=now,
            )
            for rel_path, mime, disk_rel, size, digest, is_ep in stored_records
        ]
        session.add_all(file_rows)
        await session.commit()

        refreshed = (
            await session.execute(
                select(Skill)
                .options(selectinload(Skill.files))
                .where(Skill.id == skill_obj.id)
            )
        ).scalar_one()

    if old_blob_paths:
        await _cleanup_unreferenced_skill_blobs(old_blob_paths)

    return _skill_orm_to_view(refreshed)


async def read_local_skill_file(
    skill_id: str, relative_path: str = "SKILL.md"
) -> tuple[bytes, str]:
    """Read raw bytes and mime_type of a single file inside a local skill."""
    clean_rel = sanitize_relative_path(relative_path)
    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(SkillFile).where(
                    SkillFile.skill_id == skill_id,
                    SkillFile.relative_path == clean_rel,
                )
            )
        ).scalar_one_or_none()
        if row is None and clean_rel.upper() == "SKILL.MD":
            row = (
                await session.execute(
                    select(SkillFile).where(
                        SkillFile.skill_id == skill_id,
                        SkillFile.is_entrypoint.is_(True),
                    )
                )
            ).scalar_one_or_none()
    if row is None:
        raise FileNotFoundError(
            f"File '{clean_rel}' not found inside skill '{skill_id}'."
        )
    storage = FileStorageManager()
    data = await asyncio.to_thread(storage.read_bytes, row.file_path)
    return data, row.mime_type


async def read_local_skill_all_files(skill_id: str) -> tuple[Skill, dict[str, bytes]]:
    """Read all files of a local skill as `{relative_path: bytes}`."""
    async with async_session_maker() as session:
        skill = (
            await session.execute(
                select(Skill)
                .options(selectinload(Skill.files))
                .where(Skill.id == skill_id)
            )
        ).scalar_one_or_none()
    if skill is None:
        raise LookupError(f"Skill '{skill_id}' not found.")

    storage = FileStorageManager()
    files_map: dict[str, bytes] = {}
    for sf in skill.files:
        files_map[sf.relative_path] = await asyncio.to_thread(
            storage.read_bytes, sf.file_path
        )
    return skill, files_map


async def delete_local_skill(skill_id: str) -> bool:
    """Delete a local skill, cascade `SkillFile` rows, and prune unreferenced blobs."""
    async with async_session_maker() as session:
        skill = (
            await session.execute(
                select(Skill)
                .options(selectinload(Skill.files))
                .where(Skill.id == skill_id)
            )
        ).scalar_one_or_none()
        if skill is None:
            return False
        blob_paths = [f.file_path for f in skill.files]
        await session.delete(skill)
        await session.commit()

    await _cleanup_unreferenced_skill_blobs(blob_paths)
    return True


async def export_local_skill_zip(skill_id: str) -> tuple[str, bytes]:
    """Export a local skill as a portable `<slug>/SKILL.md` + companions `.zip`."""
    skill, files_map = await read_local_skill_all_files(skill_id)
    return f"{skill.name}.zip", pack_skill_zip(skill.name, files_map)


def pack_skill_zip(skill_name: str, files_map: Mapping[str, bytes]) -> bytes:
    buf = io.BytesIO()
    prefix = normalize_customization_slug(skill_name, fallback="skill")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in sorted(files_map.items()):
            zf.writestr(f"{prefix}/{sanitize_relative_path(rel_path)}", content)
    return buf.getvalue()


async def export_customizations_zip(
    user_id: str,
    *,
    include_global: bool = True,
    include_skills: bool = True,
    include_rules: bool = True,
    include_commands: bool = True,
) -> bytes:
    """Export accessible skills, rules, and commands in portable standard folder layout."""
    buf = io.BytesIO()
    storage = FileStorageManager()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        async with async_session_maker() as session:
            if include_skills:
                cond = (
                    or_(Skill.user_id == user_id, Skill.user_id.is_(None))
                    if include_global
                    else Skill.user_id == user_id
                )
                skills = (
                    (
                        await session.execute(
                            select(Skill)
                            .options(selectinload(Skill.files))
                            .where(cond)
                            .order_by(Skill.name.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                # Personal overrides global on slug collision
                by_slug: dict[str, Skill] = {}
                for s in skills:
                    key = s.name.lower()
                    if key not in by_slug or s.user_id is not None:
                        by_slug[key] = s
                for slug, s in sorted(by_slug.items()):
                    for sf in s.files:
                        raw = await asyncio.to_thread(storage.read_bytes, sf.file_path)
                        zf.writestr(f"skills/{slug}/{sf.relative_path}", raw)

            if include_rules:
                cond = (
                    or_(Rule.user_id == user_id, Rule.user_id.is_(None))
                    if include_global
                    else Rule.user_id == user_id
                )
                rules = (
                    (await session.execute(select(Rule).where(cond).order_by(Rule.name.asc())))
                    .scalars()
                    .all()
                )
                rules_by_slug: dict[str, Rule] = {}
                for r in rules:
                    key = r.name.lower()
                    if key not in rules_by_slug or r.user_id is not None:
                        rules_by_slug[key] = r
                for slug, r in sorted(rules_by_slug.items()):
                    zf.writestr(f"rules/{slug}.md", render_rule_markdown(r).encode("utf-8"))

            if include_commands:
                cond = (
                    or_(Command.user_id == user_id, Command.user_id.is_(None))
                    if include_global
                    else Command.user_id == user_id
                )
                cmds = (
                    (
                        await session.execute(
                            select(Command).where(cond).order_by(Command.name.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                cmds_by_slug: dict[str, Command] = {}
                for c in cmds:
                    key = c.name.lower()
                    if key not in cmds_by_slug or c.user_id is not None:
                        cmds_by_slug[key] = c
                for slug, c in sorted(cmds_by_slug.items()):
                    zf.writestr(
                        f"commands/{slug}.md",
                        render_command_markdown(c).encode("utf-8"),
                    )

    return buf.getvalue()


# ==================== UNIFIED LISTING & PROGRESSIVE DISCLOSURE ====================


def _load_builtin_skills() -> tuple[list[UnifiedSkillView], dict[str, dict[str, bytes]]]:
    """Load read-only built-in skills shipped in `backend/assets/skills/<slug>/SKILL.md`."""
    views: list[UnifiedSkillView] = []
    bundles: dict[str, dict[str, bytes]] = {}
    if not BUILTIN_SKILLS_DIR.is_dir():
        return views, bundles
    for folder in sorted(BUILTIN_SKILLS_DIR.iterdir()):
        entry = folder / "SKILL.md"
        if not folder.is_dir() or not entry.is_file():
            continue
        files_map: dict[str, bytes] = {}
        for fp in sorted(folder.rglob("*")):
            if fp.is_file():
                rel = str(fp.relative_to(folder)).replace("\\", "/")
                files_map[rel] = fp.read_bytes()
        parsed = parse_skill_md(
            files_map["SKILL.md"].decode("utf-8", errors="replace"),
            fallback_name=folder.name,
        )
        bundles[parsed.name] = files_map
        views.append(
            UnifiedSkillView(
                id=f"builtin:{parsed.name}",
                name=parsed.name,
                description=parsed.description,
                version=parsed.version,
                is_global=True,
                user_id=None,
                is_active=True,
                storage="builtin",
                storage_label="Ratatosk Built-in",
                read_only=True,
                content_hash=compute_bundle_hash(files_map),
                frontmatter=parsed.frontmatter,
                files=build_skill_file_summaries(files_map),
            )
        )
    return views, bundles


async def list_accessible_skills(
    user_id: str | None,
    *,
    include_global: bool = True,
    include_modules: bool = True,
    only_active: bool = False,
    storage_filter: str | None = None,
) -> list[UnifiedSkillView]:
    """Return unified skills catalog merging Ratatosk local DB + built-in skills + active Modules."""
    results: list[UnifiedSkillView] = []

    if not storage_filter or storage_filter == "ratatosk":
        async with async_session_maker() as session:
            stmt = select(Skill).options(selectinload(Skill.files))
            if user_id:
                if include_global:
                    stmt = stmt.where(
                        or_(Skill.user_id == user_id, Skill.user_id.is_(None))
                    )
                else:
                    stmt = stmt.where(Skill.user_id == user_id)
            else:
                stmt = stmt.where(Skill.user_id.is_(None))
            if only_active:
                stmt = stmt.where(Skill.is_active.is_(True))
            stmt = stmt.order_by(Skill.name.asc(), Skill.updated_at.desc())
            rows = (await session.execute(stmt)).scalars().all()
            results.extend(_skill_orm_to_view(r) for r in rows)

    if include_global and (not storage_filter or storage_filter == "builtin"):
        existing_slugs = {s.name.lower() for s in results}
        builtin_views, _ = await asyncio.to_thread(_load_builtin_skills)
        for bv in builtin_views:
            if bv.name.lower() not in existing_slugs:
                results.append(bv)

    if include_modules and storage_filter != "ratatosk":
        try:
            from ratatosk.modules.registry import module_registry

            ext_skills = await module_registry.extend_skills_list(
                user_id,
                include_global=include_global,
                only_active=only_active,
                storage_filter=storage_filter,
            )
            results.extend(ext_skills)
        except Exception:  # noqa: BLE001
            logger.debug("Module skills extension unavailable", exc_info=True)

    return results


async def resolve_and_read_skill_file(
    user_id: str | None,
    skill_name_or_id: str,
    relative_path: str = "SKILL.md",
    *,
    storage: str | None = None,
    include_global: bool = True,
) -> dict[str, Any]:
    """Resolve an accessible skill (local OR module/MLflow) and read a requested file inside it."""
    needle = skill_name_or_id.strip()
    if not needle:
        raise ValueError("skill_name is required.")
    clean_rel = sanitize_relative_path(relative_path or "SKILL.md")

    skills = await list_accessible_skills(
        user_id,
        include_global=include_global,
        include_modules=True,
        only_active=True,
        storage_filter=storage,
    )

    # Prefer exact ID match, then personal slug match, then global/module slug match
    needle_low = needle.lower()
    needle_slug = normalize_customization_slug(needle, fallback=needle_low)
    matches = [
        s
        for s in skills
        if s.id == needle
        or s.name.lower() == needle_low
        or s.name.lower() == needle_slug
    ]
    if not matches:
        raise LookupError(f"Skill '{needle}' not found or not accessible.")

    matches.sort(
        key=lambda s: (
            0 if s.id == needle else 1,
            0 if not s.is_global else 1,
            0 if s.storage == "ratatosk" else 1,
        )
    )
    chosen = matches[0]

    if chosen.storage == "ratatosk":
        raw_bytes, mime_type = await read_local_skill_file(chosen.id, clean_rel)
        available_files = [f.relative_path for f in chosen.files]
    elif chosen.storage == "builtin":
        _, builtin_bundles = await asyncio.to_thread(_load_builtin_skills)
        b_files = builtin_bundles.get(chosen.name) or {}
        if clean_rel.upper() == "SKILL.MD":
            clean_rel = "SKILL.md"
        if clean_rel not in b_files:
            raise FileNotFoundError(
                f"File '{clean_rel}' not found in built-in skill '{chosen.name}'."
            )
        raw_bytes = b_files[clean_rel]
        mime_type = guess_mime_type(clean_rel)
        available_files = sorted(b_files.keys())
    else:
        from ratatosk.modules.registry import module_registry

        raw_bytes, mime_type, available_files = await module_registry.read_module_skill_file(
            chosen,
            clean_rel,
            user_id=user_id,
        )

    is_binary = b"\x00" in raw_bytes[:4096]
    if is_binary:
        text_content = (
            f"[Binary file '{clean_rel}' ({mime_type}, {len(raw_bytes)} bytes) — "
            "not displayed inline.]"
        )
        truncated = False
    else:
        decoded = raw_bytes.decode("utf-8", errors="replace")
        truncated = len(decoded) > MAX_SKILL_FILE_READ_CHARS
        text_content = decoded[:MAX_SKILL_FILE_READ_CHARS]

    return {
        "skill_id": chosen.id,
        "skill_name": chosen.name,
        "version": chosen.version,
        "storage": chosen.storage,
        "storage_label": chosen.storage_label,
        "relative_path": clean_rel,
        "mime_type": mime_type,
        "size": len(raw_bytes),
        "truncated": truncated,
        "available_files": available_files,
        "content": text_content,
    }


async def build_skills_context_block(
    user_id: str | None,
    *,
    max_skills: int = 40,
) -> str:
    """Build compact progressive-disclosure catalog of active skills for the system prompt."""
    skills = await list_accessible_skills(
        user_id,
        include_global=True,
        include_modules=True,
        only_active=True,
    )
    if not skills:
        return ""

    # Deduplicate by (storage, slug) preferring personal over global
    dedup: dict[tuple[str, str], UnifiedSkillView] = {}
    for s in skills:
        key = (s.storage, s.name.lower())
        if key not in dedup or not s.is_global:
            dedup[key] = s

    ordered = sorted(
        dedup.values(),
        key=lambda s: (0 if not s.is_global else 1, s.name.lower()),
    )[:max_skills]

    lines = [
        "### Available Agent Skills",
        (
            "When a user request matches one of the skills below, call the `read_skill` "
            "tool (e.g. `read_skill(skill_name=\"...\")`) to load its `SKILL.md` "
            "instructions and inspect any companion files (`references/`, `scripts/`, etc.) "
            "before following the procedure."
        ),
    ]
    for s in ordered:
        scope_tag = "global" if s.is_global else "personal"
        origin_tag = s.storage_label if s.storage != "ratatosk" else "local"
        desc = (s.description or "No description provided.").replace("\n", " ").strip()
        if len(desc) > 220:
            desc = desc[:217].rstrip() + "..."
        lines.append(f"- `{s.name}` ({scope_tag}, {origin_tag}): {desc}")

    return "\n".join(lines)


# ==================== UNIVERSAL IMPORTER (ZIP, MULTI-FILE, GITHUB, URL) ====================


@dataclass(slots=True)
class DiscoveredSkillBundle:
    name: str
    files: dict[str, bytes]


@dataclass(slots=True)
class DiscoveredAssets:
    skills: list[DiscoveredSkillBundle] = field(default_factory=list)
    rules: list[ParsedMarkdownRule] = field(default_factory=list)
    commands: list[ParsedMarkdownCommand] = field(default_factory=list)
    skipped_paths: list[str] = field(default_factory=list)


def extract_zip_to_files_map(
    raw_zip: bytes, *, subpath: str | None = None
) -> dict[str, bytes]:
    """Safely extract a `.zip` archive into `{relative_path: bytes}` with zip-slip protection."""
    if len(raw_zip) > MAX_IMPORT_ARCHIVE_BYTES:
        raise ValueError(
            f"Archive exceeds maximum allowed size ({MAX_IMPORT_ARCHIVE_BYTES // (1024 * 1024)} MB)."
        )

    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise ValueError("Archive contains no files.")

        # Strip a single common top-level wrapper folder (standard for GitHub archives)
        raw_names = [i.filename.replace("\\", "/").lstrip("/") for i in infos]
        top_dirs = {n.split("/", 1)[0] for n in raw_names if "/" in n}
        strip_prefix = ""
        if len(top_dirs) == 1 and all("/" in n for n in raw_names):
            strip_prefix = next(iter(top_dirs)) + "/"

        clean_sub = ""
        if subpath:
            clean_sub = sanitize_relative_path(subpath).rstrip("/") + "/"

        total_bytes = 0
        for info, raw_name in zip(infos, raw_names):
            # Skip macOS resource forks / hidden git internals
            if "__MACOSX/" in raw_name or "/.git/" in f"/{raw_name}":
                continue
            rel = raw_name[len(strip_prefix) :] if strip_prefix else raw_name
            if clean_sub:
                if not rel.startswith(clean_sub):
                    continue
                rel = rel[len(clean_sub) :]
            if not rel:
                continue
            safe_rel = sanitize_relative_path(rel)
            if len(files) >= MAX_IMPORT_FILES:
                raise ValueError(
                    f"Archive exceeds maximum allowed file count ({MAX_IMPORT_FILES})."
                )
            data = zf.read(info)
            total_bytes += len(data)
            if total_bytes > MAX_IMPORT_ARCHIVE_BYTES:
                raise ValueError("Decompressed archive exceeds maximum allowed size.")
            files[safe_rel] = data

    if not files:
        if subpath:
            raise ValueError(f"No files found under subpath '{subpath}' in archive.")
        raise ValueError("No valid files found in archive.")
    return files


def discover_bundle_assets(
    files: Mapping[str, bytes],
    *,
    kind_hint: Literal["auto", "skill", "rule", "command"] = "auto",
    fallback_name: str = "imported",
) -> DiscoveredAssets:
    """Auto-discover skills (`SKILL.md` + companions), rules, and commands from a file tree."""
    normalized: dict[str, bytes] = {
        sanitize_relative_path(k): bytes(v) for k, v in files.items()
    }
    discovered = DiscoveredAssets()

    if kind_hint == "rule":
        for rel, data in sorted(normalized.items()):
            if rel.lower().endswith((".md", ".mdc")):
                discovered.rules.append(
                    parse_markdown_rule(rel, data.decode("utf-8", errors="replace"))
                )
            else:
                discovered.skipped_paths.append(rel)
        return discovered

    if kind_hint == "command":
        for rel, data in sorted(normalized.items()):
            if rel.lower().endswith((".md", ".mdc")):
                discovered.commands.append(
                    parse_markdown_command(rel, data.decode("utf-8", errors="replace"))
                )
            else:
                discovered.skipped_paths.append(rel)
        return discovered

    # 1. Identify every directory containing a SKILL.md entrypoint
    skill_roots: list[str] = []
    for rel in sorted(normalized.keys()):
        p = PurePosixPath(rel)
        if p.name.upper() == "SKILL.MD":
            parent = "" if str(p.parent) == "." else str(p.parent)
            skill_roots.append(parent)

    # Sort deeper roots first so nested skills don't swallow each other
    skill_roots.sort(key=lambda r: len(r.split("/")) if r else 0, reverse=True)
    claimed_paths: set[str] = set()

    for root in skill_roots:
        prefix = f"{root}/" if root else ""
        bundle_files: dict[str, bytes] = {}
        for rel, data in normalized.items():
            if rel in claimed_paths:
                continue
            if root == "" or rel.startswith(prefix):
                inner_rel = rel[len(prefix) :] if prefix else rel
                if inner_rel.upper() == "SKILL.MD":
                    inner_rel = "SKILL.md"
                bundle_files[inner_rel] = data
                claimed_paths.add(rel)

        if "SKILL.md" in bundle_files:
            folder_fallback = (
                PurePosixPath(root).name if root else fallback_name
            )
            parsed = parse_skill_md(
                bundle_files["SKILL.md"].decode("utf-8", errors="replace"),
                fallback_name=folder_fallback,
            )
            discovered.skills.append(
                DiscoveredSkillBundle(name=parsed.name, files=bundle_files)
            )

    # If explicitly requested as skill and no SKILL.md was found, promote single .md
    if kind_hint == "skill" and not discovered.skills:
        md_files = {
            k: v for k, v in normalized.items() if k.lower().endswith((".md", ".mdc"))
        }
        if md_files:
            first_key = next(iter(sorted(md_files.keys())))
            stem = PurePosixPath(first_key).stem or fallback_name
            bundle_files = dict(normalized)
            bundle_files["SKILL.md"] = bundle_files.pop(first_key)
            parsed = parse_skill_md(
                bundle_files["SKILL.md"].decode("utf-8", errors="replace"),
                fallback_name=stem,
            )
            discovered.skills.append(
                DiscoveredSkillBundle(name=parsed.name, files=bundle_files)
            )
            claimed_paths.update(normalized.keys())

    # 2. Discover rules & commands from unclaimed Markdown files
    for rel, data in sorted(normalized.items()):
        if rel in claimed_paths:
            continue
        low = rel.lower()
        if not low.endswith((".md", ".mdc")):
            discovered.skipped_paths.append(rel)
            continue

        parts = [p.lower() for p in PurePosixPath(rel).parts]
        text = data.decode("utf-8", errors="replace")

        if any(seg in ("commands", "workflows") for seg in parts[:-1]):
            discovered.commands.append(parse_markdown_command(rel, text))
        elif any(seg == "rules" for seg in parts[:-1]) or low.endswith(".mdc"):
            discovered.rules.append(parse_markdown_rule(rel, text))
        elif kind_hint == "auto" and len(normalized) == 1:
            # Single standalone markdown imported via URL/file: infer from frontmatter
            meta, _ = _split_frontmatter(text)
            if "trigger_mode" in meta or "alwaysApply" in meta or "globs" in meta:
                discovered.rules.append(parse_markdown_rule(rel, text))
            elif "argument-hint" in meta:
                discovered.commands.append(parse_markdown_command(rel, text))
            else:
                parsed = parse_skill_md(text, fallback_name=PurePosixPath(rel).stem or fallback_name)
                discovered.skills.append(
                    DiscoveredSkillBundle(
                        name=parsed.name,
                        files={"SKILL.md": data},
                    )
                )
        else:
            discovered.skipped_paths.append(rel)

    return discovered


def parse_github_url(
    url: str,
) -> tuple[str, str, str | None, str | None, Literal["archive", "blob"]] | None:
    """Parse a GitHub URL into `(owner, repo, ref, subpath, mode)` or `None` if non-GitHub."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        return None

    m_blob = _GITHUB_BLOB_RE.match(parsed.path)
    if m_blob:
        owner, repo, ref, filepath = m_blob.groups()
        return owner, repo, ref, filepath, "blob"

    m_tree = _GITHUB_TREE_RE.match(parsed.path)
    if m_tree:
        owner, repo, ref, subpath = m_tree.groups()
        clean_sub = subpath.strip("/") if subpath else None
        return owner, repo, ref, clean_sub, "archive"

    return None


async def fetch_files_from_url(
    url: str,
    *,
    github_token: str | None = None,
    timeout: float = 30.0,
) -> tuple[dict[str, bytes], str]:
    """Download files from a GitHub repo/subdir URL, raw `.md` URL, or `.zip` archive URL.

    Returns `(files_map, inferred_fallback_name)`.
    """
    clean_url = url.strip()
    parsed = urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Import URL must be a valid http:// or https:// address.")

    headers: dict[str, str] = {"User-Agent": "Ratatosk-Importer/1.0"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token.strip()}"

    gh = parse_github_url(clean_url)
    async with httpx.AsyncClient(
        follow_redirects=True, timeout=timeout, headers=headers
    ) as client:
        if gh is not None:
            owner, repo, ref, subpath, mode = gh
            if mode == "blob" and ref and subpath:
                raw_url = (
                    f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{subpath}"
                )
                resp = await client.get(raw_url)
                resp.raise_for_status()
                filename = PurePosixPath(subpath).name or "SKILL.md"
                return {filename: resp.content}, PurePosixPath(subpath).stem or repo

            # Archive download (full repo or specific branch/subpath)
            if ref:
                archive_url = (
                    f"https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{ref}"
                )
                resp = await client.get(archive_url)
                if resp.status_code == 404:
                    # Fallback for tag or commit SHA
                    archive_url = f"https://api.github.com/repos/{owner}/{repo}/zipball/{ref}"
                    resp = await client.get(archive_url)
            else:
                archive_url = f"https://api.github.com/repos/{owner}/{repo}/zipball"
                resp = await client.get(archive_url)

            resp.raise_for_status()
            files_map = extract_zip_to_files_map(resp.content, subpath=subpath)
            fallback = PurePosixPath(subpath).name if subpath else repo
            return files_map, fallback

        # Generic HTTP(S) URL: detect ZIP vs single text/Markdown file
        resp = await client.get(clean_url)
        resp.raise_for_status()
        if len(resp.content) > MAX_IMPORT_ARCHIVE_BYTES:
            raise ValueError("Remote resource exceeds maximum allowed size.")

        ctype = (resp.headers.get("content-type") or "").lower()
        path_name = PurePosixPath(parsed.path).name or "SKILL.md"
        if (
            "zip" in ctype
            or path_name.lower().endswith(".zip")
            or resp.content[:4] == b"PK\x03\x04"
        ):
            files_map = extract_zip_to_files_map(resp.content)
            return files_map, PurePosixPath(path_name).stem or "imported"

        return {path_name: resp.content}, PurePosixPath(path_name).stem or "imported"
