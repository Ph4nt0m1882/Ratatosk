"""Central Ratatosk Module Registry & Extension Point Engine (VS Code-style single entrypoint)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import shutil
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import or_, select

from ratatosk.core.config import settings
from ratatosk.core.security import (
    decrypt_credentials_dict,
    decrypt_secret,
    encrypt_credentials_dict,
)
from ratatosk.db.models import RatatoskModule
from ratatosk.db.session import async_session_maker
from ratatosk.modules.base import BaseModuleRuntime, ModuleContext
from ratatosk.modules.manifest import ModuleContributes, ModuleManifest
from ratatosk.providers.customizations_context import (
    ParsedMarkdownCommand,
    ParsedMarkdownRule,
    parse_markdown_command,
    parse_markdown_rule,
)
from ratatosk.providers.skills import (
    SkillFileSummary,
    UnifiedSkillView,
    compute_bundle_hash,
    discover_bundle_assets,
    guess_mime_type,
    parse_skill_md,
    sanitize_relative_path,
    sha256_bytes,
    upsert_local_skill,
)

logger = logging.getLogger(__name__)

_CODE_EXTENSIONS = (".py", ".pyc", ".pyo", ".so", ".pyd", ".dll")
_DEFAULT_CACHE_TTL_SECONDS = 20.0


def redact_secret(value: Any) -> str:
    raw = str(value or "")
    if not raw:
        return ""
    if len(raw) <= 6:
        return "***"
    return f"{raw[:2]}***{raw[-4:]}"


def redact_credentials(creds: Mapping[str, Any] | None) -> dict[str, str]:
    if not creds:
        return {}
    return {
        str(k): redact_secret(decrypt_secret(str(v)))
        for k, v in creds.items()
        if v not in (None, "")
    }


def detect_backend_code(
    files: Mapping[str, bytes], manifest: ModuleManifest
) -> bool:
    """Return True if a module bundle contains backend Python code or declares a backend entrypoint."""
    if manifest.backend_entrypoint:
        return True
    for raw_rel in files.keys():
        low = raw_rel.replace("\\", "/").lower()
        if any(low.endswith(ext) for ext in _CODE_EXTENSIONS):
            return True
    return False


def _modules_root_dir() -> Path:
    root = (Path(settings.app_dir) / "modules").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_install_dir(install_path: str | None) -> Path | None:
    if not install_path:
        return None
    root = _modules_root_dir()
    candidate = (root / install_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate if candidate.exists() and candidate.is_dir() else None


class ModuleRegistry:
    """Manages builtin & installed modules, extension points, and federated storage routing."""

    def __init__(self, cache_ttl_seconds: float = _DEFAULT_CACHE_TTL_SECONDS) -> None:
        self._builtins: dict[str, BaseModuleRuntime] = {}
        self._dynamic_runtimes: dict[str, BaseModuleRuntime] = {}
        self._cache_ttl = cache_ttl_seconds
        # (instance_id, cache_key) -> (expires_at, payload)
        self._cache: dict[tuple[str, str], tuple[float, Any]] = {}

    # ==================== BUILTIN REGISTRATION ====================

    def register_builtin(self, runtime: BaseModuleRuntime) -> None:
        self._builtins[runtime.manifest.id] = runtime

    def get_builtin(self, module_id: str) -> BaseModuleRuntime | None:
        return self._builtins.get(module_id)

    def list_builtin_catalog(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for mid, rt in sorted(self._builtins.items()):
            out.append(
                {
                    "module_id": mid,
                    "source_kind": "builtin",
                    "has_backend_code": True,
                    "manifest": rt.manifest.model_dump(),
                }
            )
        return out

    # ==================== CACHE HELPERS ====================

    def invalidate_cache(self, instance_id: str | None = None) -> None:
        if instance_id is None:
            self._cache.clear()
            return
        for k in [key for key in self._cache if key[0] == instance_id]:
            self._cache.pop(k, None)

    def _cache_get(self, instance_id: str, key: str) -> tuple[bool, Any]:
        entry = self._cache.get((instance_id, key))
        if entry is None:
            return False, None
        expires_at, val = entry
        if time.monotonic() > expires_at:
            self._cache.pop((instance_id, key), None)
            return False, None
        return True, val

    def _cache_set(self, instance_id: str, key: str, value: Any) -> None:
        self._cache[(instance_id, key)] = (time.monotonic() + self._cache_ttl, value)

    # ==================== RUNTIME & CONTEXT RESOLUTION ====================

    def _build_context(self, row: RatatoskModule) -> ModuleContext:
        manifest = ModuleManifest.model_validate(row.manifest)
        return ModuleContext(
            instance_id=row.id,
            module_id=row.module_id,
            name=row.name,
            user_id=row.user_id,
            is_active=bool(row.is_active),
            manifest=manifest,
            config=dict(row.config or {}),
            credentials=decrypt_credentials_dict(row.credentials),
            install_dir=_resolve_install_dir(row.install_path),
        )

    def _resolve_runtime(self, ctx: ModuleContext) -> BaseModuleRuntime | None:
        if ctx.module_id in self._builtins:
            return self._builtins[ctx.module_id]
        if not ctx.manifest.backend_entrypoint or ctx.install_dir is None:
            return None

        # Only dynamically load Python entrypoints for admin-installed global modules
        if ctx.user_id is not None:
            return None

        cached = self._dynamic_runtimes.get(ctx.instance_id)
        if cached is not None:
            return cached

        ep = ctx.manifest.backend_entrypoint.strip()
        if ":" not in ep:
            logger.warning(
                "Invalid backend_entrypoint '%s' on module '%s' (expected 'path/to/file.py:factory')",
                ep,
                ctx.module_id,
            )
            return None
        rel_py, factory_name = ep.split(":", 1)
        try:
            safe_py = sanitize_relative_path(rel_py)
        except ValueError:
            return None

        py_path = (ctx.install_dir / safe_py).resolve()
        try:
            py_path.relative_to(ctx.install_dir.resolve())
        except ValueError:
            return None
        if not py_path.is_file():
            return None

        try:
            mod_name = f"ratatosk_ext_{ctx.instance_id.replace('-', '_')}"
            spec = importlib.util.spec_from_file_location(mod_name, py_path)
            if spec is None or spec.loader is None:
                return None
            py_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(py_mod)
            factory = getattr(py_mod, factory_name.strip(), None)
            if factory is None:
                return None
            instance = factory(ctx.manifest) if callable(factory) else factory
            if not isinstance(instance, BaseModuleRuntime):
                logger.warning(
                    "Module '%s' backend factory did not return a BaseModuleRuntime",
                    ctx.module_id,
                )
                return None
            self._dynamic_runtimes[ctx.instance_id] = instance
            return instance
        except Exception:  # noqa: BLE001
            logger.exception("Failed loading dynamic backend runtime for %s", ctx.module_id)
            return None

    async def _load_accessible_rows(
        self,
        user_id: str | None,
        *,
        include_global: bool = True,
        only_active: bool = True,
    ) -> list[RatatoskModule]:
        async with async_session_maker() as session:
            stmt = select(RatatoskModule)
            if user_id:
                if include_global:
                    stmt = stmt.where(
                        or_(
                            RatatoskModule.user_id == user_id,
                            RatatoskModule.user_id.is_(None),
                        )
                    )
                else:
                    stmt = stmt.where(RatatoskModule.user_id == user_id)
            else:
                stmt = stmt.where(RatatoskModule.user_id.is_(None))
            if only_active:
                stmt = stmt.where(RatatoskModule.is_active.is_(True))
            stmt = stmt.order_by(RatatoskModule.name.asc())
            return list((await session.execute(stmt)).scalars().all())

    async def get_instance_and_runtime(
        self,
        instance_id: str,
        *,
        user_id: str | None,
        is_admin: bool = False,
        require_write_owner: bool = False,
    ) -> tuple[RatatoskModule, ModuleContext, BaseModuleRuntime | None]:
        async with async_session_maker() as session:
            row = await session.get(RatatoskModule, instance_id)
        if row is None:
            raise LookupError(f"Module instance '{instance_id}' not found.")

        if require_write_owner:
            if row.user_id is None and not is_admin:
                raise PermissionError(
                    "Only administrators can modify or write to a global server module."
                )
            if row.user_id is not None and row.user_id != user_id and not is_admin:
                raise PermissionError("Not enough permissions for this module instance.")
        else:
            if row.user_id is not None and row.user_id != user_id and not is_admin:
                raise PermissionError("Not enough permissions for this module instance.")

        ctx = self._build_context(row)
        rt = self._resolve_runtime(ctx)
        return row, ctx, rt

    # ==================== INSTALLATION & INSTANTIATION ====================

    async def create_builtin_instance(
        self,
        module_id: str,
        *,
        owner_user_id: str | None,
        name: str | None = None,
        config: dict[str, Any] | None = None,
        credentials: dict[str, Any] | None = None,
        is_active: bool = True,
    ) -> RatatoskModule:
        """Instantiate an admin-approved builtin module (e.g. MLflow) globally or for a user."""
        rt = self.get_builtin(module_id)
        if rt is None:
            raise LookupError(f"Unknown builtin module '{module_id}'.")
        manifest = rt.manifest

        merged_config: dict[str, Any] = {}
        for field_spec in manifest.settings_schema:
            if not field_spec.is_credential and field_spec.default is not None:
                merged_config[field_spec.key] = field_spec.default
        if config:
            merged_config.update(config)

        clean_creds = encrypt_credentials_dict(credentials)

        now = datetime.now(UTC)
        row = RatatoskModule(
            module_id=manifest.id,
            user_id=owner_user_id,
            name=(name or manifest.name).strip()[:150],
            version=manifest.version,
            description=manifest.description,
            source_kind="builtin",
            source_url=manifest.homepage,
            install_path=None,
            has_backend_code=True,
            manifest=manifest.model_dump(),
            config=merged_config,
            credentials=clean_creds,
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )
        async with async_session_maker() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
        return row

    async def install_module_bundle(
        self,
        files: Mapping[str, bytes],
        *,
        owner_user_id: str | None,
        actor_is_admin: bool,
        source_kind: str = "zip",
        source_url: str | None = None,
        name_override: str | None = None,
        config: dict[str, Any] | None = None,
        credentials: dict[str, Any] | None = None,
        is_active: bool = True,
        auto_wrap_declarative: bool = True,
    ) -> RatatoskModule:
        """Install a module from a file bundle (`ratatosk.module.json` + assets / optional backend)."""
        clean_files: dict[str, bytes] = {
            sanitize_relative_path(k): bytes(v) for k, v in files.items()
        }
        if not clean_files:
            raise ValueError("Module bundle contains no files.")

        manifest_raw: bytes | None = None
        for key in ("ratatosk.module.json", "manifest.json"):
            if key in clean_files:
                manifest_raw = clean_files[key]
                break

        if manifest_raw is not None:
            try:
                parsed_json = json.loads(manifest_raw.decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"Invalid ratatosk.module.json: {exc}") from exc
            manifest = ModuleManifest.model_validate(parsed_json)
        elif auto_wrap_declarative:
            # Auto-wrap a standard skills/rules/commands bundle into a declarative manifest
            discovered = discover_bundle_assets(clean_files, kind_hint="auto")
            if not (discovered.skills or discovered.rules or discovered.commands):
                raise ValueError(
                    "Bundle has no ratatosk.module.json and no discoverable skills/rules/commands."
                )
            skill_dirs = sorted(
                {
                    str(PurePosixPath(k).parent)
                    if str(PurePosixPath(k).parent) != "."
                    else "."
                    for k in clean_files
                    if PurePosixPath(k).name.upper() == "SKILL.MD"
                }
            )
            rule_paths = sorted(
                k
                for k in clean_files
                if k.lower().endswith((".md", ".mdc"))
                and any(p.lower() == "rules" for p in PurePosixPath(k).parts[:-1])
            )
            cmd_paths = sorted(
                k
                for k in clean_files
                if k.lower().endswith((".md", ".mdc"))
                and any(
                    p.lower() in ("commands", "workflows")
                    for p in PurePosixPath(k).parts[:-1]
                )
            )
            inferred_name = name_override or (
                discovered.skills[0].name if discovered.skills else "custom-module"
            )
            manifest = ModuleManifest(
                id=inferred_name,
                name=inferred_name,
                description="Auto-imported declarative Ratatosk module bundle.",
                categories=["declarative"],
                contributes=ModuleContributes(
                    skills=skill_dirs,
                    rules=rule_paths,
                    commands=cmd_paths,
                ),
            )
            clean_files["ratatosk.module.json"] = json.dumps(
                manifest.model_dump(), indent=2, ensure_ascii=False
            ).encode("utf-8")
        else:
            raise ValueError("Missing required 'ratatosk.module.json' in module bundle.")

        has_backend = detect_backend_code(clean_files, manifest)
        if has_backend and not actor_is_admin:
            raise PermissionError(
                "Only administrators can install modules containing backend Python code."
            )
        if has_backend and owner_user_id is not None:
            raise PermissionError(
                "Modules with backend Python code must be installed as global server modules by an administrator."
            )

        now = datetime.now(UTC)
        merged_config: dict[str, Any] = {}
        for field_spec in manifest.settings_schema:
            if not field_spec.is_credential and field_spec.default is not None:
                merged_config[field_spec.key] = field_spec.default
        if config:
            merged_config.update(config)

        row = RatatoskModule(
            module_id=manifest.id,
            user_id=owner_user_id,
            name=(name_override or manifest.name).strip()[:150],
            version=manifest.version,
            description=manifest.description,
            source_kind=source_kind,
            source_url=source_url,
            install_path=None,
            has_backend_code=has_backend,
            manifest=manifest.model_dump(),
            config=merged_config,
            credentials=encrypt_credentials_dict(credentials),
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )

        async with async_session_maker() as session:
            session.add(row)
            await session.flush()
            rel_install_dir = f"{manifest.id}_{row.id}"
            target_dir = (_modules_root_dir() / rel_install_dir).resolve()

            def _write_tree() -> None:
                target_dir.mkdir(parents=True, exist_ok=True)
                for rel_path, content in clean_files.items():
                    dest = (target_dir / rel_path).resolve()
                    dest.relative_to(target_dir)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(content)

            await asyncio.to_thread(_write_tree)
            row.install_path = rel_install_dir
            await session.commit()
            await session.refresh(row)

        self.invalidate_cache(row.id)
        return row

    async def delete_module_instance(self, instance_id: str) -> bool:
        async with async_session_maker() as session:
            row = await session.get(RatatoskModule, instance_id)
            if row is None:
                return False
            install_dir = _resolve_install_dir(row.install_path)
            await session.delete(row)
            await session.commit()

        self.invalidate_cache(instance_id)
        self._dynamic_runtimes.pop(instance_id, None)
        if install_dir is not None:
            try:
                await asyncio.to_thread(shutil.rmtree, install_dir, True)
            except Exception:  # noqa: BLE001
                logger.debug("Failed removing module dir %s", install_dir, exc_info=True)
        return True

    # ==================== DECLARATIVE BUNDLED ASSETS ====================

    def _scan_declarative_skills(self, ctx: ModuleContext) -> list[UnifiedSkillView]:
        if ctx.install_dir is None or not ctx.manifest.contributes.skills:
            return []

        views: list[UnifiedSkillView] = []
        root = ctx.install_dir.resolve()
        seen_dirs: set[Path] = set()

        for pattern in ctx.manifest.contributes.skills:
            clean_pat = pattern.strip().lstrip("./")
            if clean_pat in ("", "."):
                candidates = [root]
            elif "*" in clean_pat:
                candidates = [p for p in root.glob(clean_pat) if p.is_dir()]
            else:
                p = (root / sanitize_relative_path(clean_pat)).resolve()
                candidates = [p] if p.is_dir() else []

            for skill_dir in sorted(candidates):
                try:
                    skill_dir.relative_to(root)
                except ValueError:
                    continue
                if skill_dir in seen_dirs:
                    continue
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.is_file():
                    continue
                seen_dirs.add(skill_dir)

                raw_md = skill_md.read_text(encoding="utf-8", errors="replace")
                parsed = parse_skill_md(raw_md, fallback_name=skill_dir.name)

                file_summaries: list[SkillFileSummary] = []
                files_bytes: dict[str, bytes] = {}
                for fp in sorted(skill_dir.rglob("*")):
                    if not fp.is_file():
                        continue
                    rel = fp.relative_to(skill_dir).as_posix()
                    data = fp.read_bytes()
                    files_bytes[rel] = data
                    file_summaries.append(
                        SkillFileSummary(
                            relative_path=rel,
                            mime_type=guess_mime_type(rel),
                            file_size=len(data),
                            sha256=sha256_bytes(data),
                            is_entrypoint=(rel == "SKILL.md"),
                        )
                    )

                views.append(
                    UnifiedSkillView(
                        id=f"module:{ctx.instance_id}:{parsed.name}",
                        name=parsed.name,
                        description=parsed.description,
                        version=parsed.version,
                        is_global=ctx.is_global,
                        user_id=ctx.user_id,
                        is_active=ctx.is_active,
                        storage=ctx.storage_key,
                        storage_label=ctx.name,
                        module_id=ctx.module_id,
                        module_instance_id=ctx.instance_id,
                        read_only=True,
                        source_url=None,
                        content_hash=compute_bundle_hash(files_bytes),
                        frontmatter=parsed.frontmatter,
                        files=file_summaries,
                    )
                )
        return views

    def _find_declarative_skill_dir(
        self, ctx: ModuleContext, skill_name: str
    ) -> Path | None:
        if ctx.install_dir is None:
            return None
        root = ctx.install_dir.resolve()
        target = skill_name.lower()
        for pattern in ctx.manifest.contributes.skills:
            clean_pat = pattern.strip().lstrip("./")
            if clean_pat in ("", "."):
                candidates = [root]
            elif "*" in clean_pat:
                candidates = [p for p in root.glob(clean_pat) if p.is_dir()]
            else:
                p = (root / sanitize_relative_path(clean_pat)).resolve()
                candidates = [p] if p.is_dir() else []
            for skill_dir in candidates:
                try:
                    skill_dir.relative_to(root)
                except ValueError:
                    continue
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.is_file():
                    continue
                parsed = parse_skill_md(
                    skill_md.read_text(encoding="utf-8", errors="replace"),
                    fallback_name=skill_dir.name,
                )
                if parsed.name.lower() == target:
                    return skill_dir
        return None

    async def get_bundled_rules(
        self, user_id: str | None, *, include_global: bool = True
    ) -> list[tuple[ModuleContext, ParsedMarkdownRule]]:
        rows = await self._load_accessible_rows(
            user_id, include_global=include_global, only_active=True
        )
        out: list[tuple[ModuleContext, ParsedMarkdownRule]] = []
        for row in rows:
            ctx = self._build_context(row)
            if ctx.install_dir is None or not ctx.manifest.contributes.rules:
                continue
            root = ctx.install_dir.resolve()
            for pat in ctx.manifest.contributes.rules:
                clean_pat = pat.strip().lstrip("./")
                paths = (
                    list(root.glob(clean_pat))
                    if "*" in clean_pat
                    else [root / sanitize_relative_path(clean_pat)]
                )
                for fp in sorted(paths):
                    try:
                        resolved = fp.resolve()
                        resolved.relative_to(root)
                    except ValueError:
                        continue
                    if not resolved.is_file():
                        continue
                    txt = await asyncio.to_thread(
                        resolved.read_text, encoding="utf-8", errors="replace"
                    )
                    out.append((ctx, parse_markdown_rule(resolved.name, txt)))
        return out

    async def get_bundled_commands(
        self, user_id: str | None, *, include_global: bool = True
    ) -> list[tuple[ModuleContext, ParsedMarkdownCommand]]:
        rows = await self._load_accessible_rows(
            user_id, include_global=include_global, only_active=True
        )
        out: list[tuple[ModuleContext, ParsedMarkdownCommand]] = []
        for row in rows:
            ctx = self._build_context(row)
            if ctx.install_dir is None or not ctx.manifest.contributes.commands:
                continue
            root = ctx.install_dir.resolve()
            for pat in ctx.manifest.contributes.commands:
                clean_pat = pat.strip().lstrip("./")
                paths = (
                    list(root.glob(clean_pat))
                    if "*" in clean_pat
                    else [root / sanitize_relative_path(clean_pat)]
                )
                for fp in sorted(paths):
                    try:
                        resolved = fp.resolve()
                        resolved.relative_to(root)
                    except ValueError:
                        continue
                    if not resolved.is_file():
                        continue
                    txt = await asyncio.to_thread(
                        resolved.read_text, encoding="utf-8", errors="replace"
                    )
                    out.append((ctx, parse_markdown_command(resolved.name, txt)))
        return out

    # ==================== TABLE EXTENSION POINTS (FEDERATION) ====================

    async def extend_skills_list(
        self,
        user_id: str | None,
        *,
        include_global: bool = True,
        only_active: bool = False,
        storage_filter: str | None = None,
    ) -> list[UnifiedSkillView]:
        """Collect skills from declarative module bundles AND federated backend modules (e.g. MLflow)."""
        rows = await self._load_accessible_rows(
            user_id, include_global=include_global, only_active=True
        )
        all_views: list[UnifiedSkillView] = []

        for row in rows:
            ctx = self._build_context(row)
            if storage_filter and storage_filter != ctx.storage_key:
                continue

            # 1. Declarative skills bundled inside module directory
            if ctx.install_dir is not None and ctx.manifest.contributes.skills:
                try:
                    bundled = await asyncio.to_thread(self._scan_declarative_skills, ctx)
                    all_views.extend(bundled)
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "Failed scanning bundled skills for module %s",
                        ctx.instance_id,
                        exc_info=True,
                    )

            # 2. Federated skills via Table Extension Point (e.g. MLflow)
            enabled_tables = ctx.config.get("enabled_tables")
            skills_enabled = (
                True
                if enabled_tables is None
                else ("skills" in enabled_tables)
            )
            if skills_enabled and ctx.manifest.supports_table_extension("skills", mode="read"):
                rt = self._resolve_runtime(ctx)
                if rt is not None:
                    cache_key = f"skills:{int(only_active)}"
                    hit, cached = self._cache_get(ctx.instance_id, cache_key)
                    if hit:
                        all_views.extend(cached)
                    else:
                        try:
                            remote_items = await rt.list_skills(
                                ctx, only_active=only_active
                            )
                            self._cache_set(ctx.instance_id, cache_key, remote_items)
                            all_views.extend(remote_items)
                        except Exception:  # noqa: BLE001
                            logger.warning(
                                "Federated skills query failed for module '%s' (%s)",
                                ctx.name,
                                ctx.instance_id,
                                exc_info=True,
                            )

        return all_views

    async def read_module_skill_file(
        self,
        skill_view: UnifiedSkillView,
        relative_path: str = "SKILL.md",
        *,
        user_id: str | None,
    ) -> tuple[bytes, str, list[str]]:
        if not skill_view.module_instance_id:
            raise LookupError("Skill view has no module_instance_id.")
        _row, ctx, rt = await self.get_instance_and_runtime(
            skill_view.module_instance_id,
            user_id=user_id,
            is_admin=False,
        )
        clean_rel = sanitize_relative_path(relative_path)

        # Try declarative bundled skill first
        skill_dir = await asyncio.to_thread(
            self._find_declarative_skill_dir, ctx, skill_view.name
        )
        if skill_dir is not None:
            target = (skill_dir / clean_rel).resolve()
            try:
                target.relative_to(skill_dir.resolve())
            except ValueError as exc:
                raise ValueError("Path traversal forbidden.") from exc
            if not target.is_file():
                raise FileNotFoundError(
                    f"File '{clean_rel}' not found in module skill '{skill_view.name}'."
                )
            data = await asyncio.to_thread(target.read_bytes)
            avail = sorted(
                fp.relative_to(skill_dir).as_posix()
                for fp in skill_dir.rglob("*")
                if fp.is_file()
            )
            return data, guess_mime_type(clean_rel), avail

        if rt is None:
            raise LookupError(
                f"Module '{ctx.name}' runtime is unavailable for reading '{skill_view.name}'."
            )
        return await rt.read_skill_file(ctx, skill_view.name, clean_rel)

    async def write_skill_to_storage_target(
        self,
        storage_target: str,
        *,
        files: Mapping[str, bytes],
        owner_user_id: str | None,
        actor_user_id: str | None,
        actor_is_admin: bool,
        name: str | None = None,
        description: str | None = None,
        version: str | None = None,
        frontmatter: dict[str, Any] | None = None,
        source_url: str | None = None,
        is_active: bool = True,
        overwrite_existing: bool = True,
    ) -> UnifiedSkillView:
        """Route a skill write/import to either Ratatosk local DB or a federated module (e.g. MLflow)."""
        target = (storage_target or "ratatosk").strip()
        if target == "ratatosk":
            return await upsert_local_skill(
                files,
                owner_user_id=owner_user_id,
                actor_user_id=actor_user_id,
                name=name,
                description=description,
                version=version,
                frontmatter=frontmatter,
                source_url=source_url,
                is_active=is_active,
                overwrite_existing=overwrite_existing,
            )

        if not target.startswith("module:"):
            raise ValueError(
                f"Invalid storage_target '{target}'. Expected 'ratatosk' or 'module:<instance_id>'."
            )
        instance_id = target.removeprefix("module:").strip()
        _row, ctx, rt = await self.get_instance_and_runtime(
            instance_id,
            user_id=actor_user_id,
            is_admin=actor_is_admin,
            require_write_owner=True,
        )
        if rt is None or not ctx.manifest.supports_table_extension("skills", mode="write"):
            raise ValueError(
                f"Module '{ctx.name}' does not support writing skills as a storage target."
            )

        # Ensure SKILL.md metadata parsed cleanly to derive canonical name
        clean_files = {sanitize_relative_path(k): bytes(v) for k, v in files.items()}
        if "SKILL.md" not in clean_files:
            # Handle case-insensitive SKILL.md
            for k in list(clean_files.keys()):
                if k.upper() == "SKILL.MD":
                    clean_files["SKILL.md"] = clean_files.pop(k)
                    break
        if "SKILL.md" not in clean_files:
            raise ValueError("Skill bundle must contain SKILL.md.")

        parsed = parse_skill_md(
            clean_files["SKILL.md"].decode("utf-8", errors="replace"),
            fallback_name=name or "skill",
        )
        skill_slug = name or parsed.name
        view = await rt.upsert_skill(
            ctx,
            skill_slug,
            clean_files,
            description=description if description is not None else parsed.description,
            version=version or parsed.version,
        )
        self.invalidate_cache(ctx.instance_id)
        return view

    async def delete_skill_from_storage_target(
        self,
        storage_target: str,
        skill_name: str,
        *,
        actor_user_id: str | None,
        actor_is_admin: bool,
    ) -> bool:
        target = storage_target.strip()
        if not target.startswith("module:"):
            raise ValueError("Expected 'module:<instance_id>' storage target.")
        instance_id = target.removeprefix("module:").strip()
        _row, ctx, rt = await self.get_instance_and_runtime(
            instance_id,
            user_id=actor_user_id,
            is_admin=actor_is_admin,
            require_write_owner=True,
        )
        if rt is None or not ctx.manifest.supports_table_extension("skills", mode="delete"):
            raise ValueError(f"Module '{ctx.name}' does not support deleting skills.")
        deleted = await rt.delete_skill(ctx, skill_name)
        self.invalidate_cache(ctx.instance_id)
        return deleted

    async def extend_table(
        self,
        table: str,
        user_id: str | None,
        *,
        query: dict[str, Any] | None = None,
        include_global: bool = True,
    ) -> list[dict[str, Any]]:
        """Generic DB table extension dispatcher: merges items from all active modules extending `table`."""
        rows = await self._load_accessible_rows(
            user_id, include_global=include_global, only_active=True
        )
        merged: list[dict[str, Any]] = []

        for row in rows:
            ctx = self._build_context(row)
            enabled_tables = ctx.config.get("enabled_tables")
            if enabled_tables is not None and table not in enabled_tables:
                continue
            if not ctx.manifest.supports_table_extension(table, mode="read"):
                continue
            rt = self._resolve_runtime(ctx)
            if rt is None:
                continue

            cache_key = f"table:{table}:{json.dumps(query or {}, sort_keys=True)}"
            hit, cached = self._cache_get(ctx.instance_id, cache_key)
            if hit:
                merged.extend(cached)
                continue

            try:
                items = await rt.extend_table(table, ctx, query=query)
                annotated: list[dict[str, Any]] = []
                for item in items:
                    rec = dict(item)
                    rec.setdefault("storage", ctx.storage_key)
                    rec.setdefault("storage_label", ctx.name)
                    rec.setdefault("module_id", ctx.module_id)
                    rec.setdefault("module_instance_id", ctx.instance_id)
                    rec.setdefault("is_global", ctx.is_global)
                    annotated.append(rec)
                self._cache_set(ctx.instance_id, cache_key, annotated)
                merged.extend(annotated)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "Table extension '%s' failed for module '%s' (%s)",
                    table,
                    ctx.name,
                    ctx.instance_id,
                    exc_info=True,
                )

        return merged

    # ==================== FLUTTER MOD HOST & CONTRIBUTIONS ====================

    async def list_storage_targets(
        self,
        table: str,
        user_id: str | None,
        *,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        """List available storage zones for a table (always includes Ratatosk + writable modules)."""
        targets: list[dict[str, Any]] = [
            {
                "id": "ratatosk",
                "label": "Ratatosk (Local DB)",
                "kind": "ratatosk",
                "is_global": False,
                "writable": True,
                "deletable": True,
            }
        ]
        rows = await self._load_accessible_rows(
            user_id, include_global=True, only_active=True
        )
        for row in rows:
            ctx = self._build_context(row)
            enabled_tables = ctx.config.get("enabled_tables")
            if enabled_tables is not None and table not in enabled_tables:
                continue
            if not ctx.manifest.supports_storage_target(table):
                continue
            can_write = (row.user_id == user_id) or (row.user_id is None and is_admin)
            targets.append(
                {
                    "id": ctx.storage_key,
                    "label": ctx.name,
                    "kind": ctx.module_id,
                    "module_instance_id": ctx.instance_id,
                    "is_global": ctx.is_global,
                    "writable": can_write
                    and ctx.manifest.supports_table_extension(table, mode="write"),
                    "deletable": can_write
                    and ctx.manifest.supports_table_extension(table, mode="delete"),
                }
            )
        return targets

    async def get_contributions(
        self,
        user_id: str | None,
        *,
        slot_filter: str | None = None,
        include_global: bool = True,
    ) -> dict[str, Any]:
        """Aggregate all VS Code-style contribution points across active modules for Flutter & Chat."""
        rows = await self._load_accessible_rows(
            user_id, include_global=include_global, only_active=True
        )

        ui_slots: list[dict[str, Any]] = []
        ui_slots_by_slot: dict[str, list[dict[str, Any]]] = {}
        media_generators: list[dict[str, Any]] = []
        table_extensions: list[dict[str, Any]] = []
        mcp_servers: list[dict[str, Any]] = []
        hooks: list[dict[str, Any]] = []
        tools: list[dict[str, Any]] = []

        for row in rows:
            ctx = self._build_context(row)
            c = ctx.manifest.contributes

            for slot in c.ui_slots:
                if slot_filter and slot.slot != slot_filter:
                    continue
                entry = {
                    **slot.model_dump(),
                    "module_id": ctx.module_id,
                    "module_instance_id": ctx.instance_id,
                    "module_name": ctx.name,
                    "is_global": ctx.is_global,
                    "asset_url": f"/modules/{ctx.instance_id}/assets/{sanitize_relative_path(slot.entry_path)}",
                }
                ui_slots.append(entry)
                ui_slots_by_slot.setdefault(slot.slot, []).append(entry)

            for mg in c.media_generators:
                media_generators.append(
                    {
                        **mg.model_dump(),
                        "module_id": ctx.module_id,
                        "module_instance_id": ctx.instance_id,
                        "module_name": ctx.name,
                        "is_global": ctx.is_global,
                    }
                )

            for te in c.table_extensions:
                enabled_tables = ctx.config.get("enabled_tables")
                if enabled_tables is not None and te.table not in enabled_tables:
                    continue
                table_extensions.append(
                    {
                        **te.model_dump(),
                        "storage_key": ctx.storage_key,
                        "module_id": ctx.module_id,
                        "module_instance_id": ctx.instance_id,
                        "module_name": ctx.name,
                        "is_global": ctx.is_global,
                    }
                )

            for m in c.mcp_servers:
                mcp_servers.append(
                    {
                        **m,
                        "module_id": ctx.module_id,
                        "module_instance_id": ctx.instance_id,
                    }
                )

            for h in c.hooks:
                hooks.append(
                    {
                        **h,
                        "module_id": ctx.module_id,
                        "module_instance_id": ctx.instance_id,
                    }
                )

            for t in c.tools:
                tools.append(
                    {
                        **t,
                        "module_id": ctx.module_id,
                        "module_instance_id": ctx.instance_id,
                    }
                )

        return {
            "ui_slots": ui_slots,
            "ui_slots_by_slot": ui_slots_by_slot,
            "media_generators": media_generators,
            "table_extensions": table_extensions,
            "mcp_servers": mcp_servers,
            "hooks": hooks,
            "tools": tools,
        }

    async def read_module_asset(
        self,
        instance_id: str,
        relative_path: str,
        *,
        user_id: str | None,
        is_admin: bool = False,
    ) -> tuple[bytes, str]:
        """Safely serve a static UI asset (HTML/JS/CSS/RFW JSON) from an installed module."""
        _row, ctx, _rt = await self.get_instance_and_runtime(
            instance_id, user_id=user_id, is_admin=is_admin
        )
        if ctx.install_dir is None:
            raise FileNotFoundError(
                f"Module '{ctx.name}' has no installed asset directory."
            )
        clean_rel = sanitize_relative_path(relative_path)
        # Never expose backend Python source files via the public UI asset endpoint
        if any(clean_rel.lower().endswith(ext) for ext in _CODE_EXTENSIONS):
            raise PermissionError("Backend code files cannot be served as UI assets.")

        target = (ctx.install_dir / clean_rel).resolve()
        try:
            target.relative_to(ctx.install_dir.resolve())
        except ValueError as exc:
            raise PermissionError("Path traversal forbidden.") from exc
        if not target.is_file():
            raise FileNotFoundError(f"Asset '{clean_rel}' not found.")

        data = await asyncio.to_thread(target.read_bytes)
        return data, guess_mime_type(clean_rel)

    async def aclose(self) -> None:
        """Close any pooled HTTP clients held by active module runtimes."""
        for rt in (*self._builtins.values(), *self._dynamic_runtimes.values()):
            close_fn = getattr(rt, "aclose", None)
            if callable(close_fn):
                try:
                    await close_fn()
                except Exception:  # noqa: BLE001
                    logger.debug("Module runtime aclose error", exc_info=True)


module_registry = ModuleRegistry()
