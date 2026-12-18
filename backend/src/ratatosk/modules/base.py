"""Runtime base class and typed Extension Point hooks for Ratatosk Modules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ratatosk.modules.manifest import ModuleManifest

if TYPE_CHECKING:
    from ratatosk.providers.skills import UnifiedSkillView


@dataclass(slots=True)
class ModuleContext:
    """Resolved execution context passed to a module runtime for a specific DB instance."""

    instance_id: str
    module_id: str
    name: str
    user_id: str | None  # None = global server instance
    is_active: bool
    manifest: ModuleManifest
    config: dict[str, Any] = field(default_factory=dict)
    credentials: dict[str, Any] = field(default_factory=dict)
    install_dir: Path | None = None

    @property
    def is_global(self) -> bool:
        return self.user_id is None

    @property
    def storage_key(self) -> str:
        return f"module:{self.instance_id}"


class BaseModuleRuntime:
    """Base class for Python-backed Ratatosk modules (connectors, table extensions, generators).

    Subclasses implement only the extension points declared in their `manifest`:
    - `test_connection(ctx)`: health/status discovery for UI setup
    - `list_skills`, `read_skill_file`, `upsert_skill`, `delete_skill`: `skills` table federation
    - `list_prompts`: `prompts` table federation
    - `list_models`: `models` table federation
    - `extend_table(table, ctx, query)`: generic hook for any other Ratatosk table
    - `handle_action(ctx, action, payload)`: custom RPC/media generator/game backend action
    """

    manifest: ModuleManifest

    def __init__(self, manifest: ModuleManifest) -> None:
        self.manifest = manifest

    async def test_connection(self, ctx: ModuleContext) -> dict[str, Any]:
        return {
            "ok": True,
            "module_id": ctx.module_id,
            "instance_id": ctx.instance_id,
            "name": ctx.name,
            "message": "Module runtime is active.",
        }

    # ---------- Skills Table Extension Point ----------

    async def list_skills(
        self,
        ctx: ModuleContext,
        *,
        only_active: bool = False,
    ) -> list[UnifiedSkillView]:
        return []

    async def read_skill_file(
        self,
        ctx: ModuleContext,
        skill_name: str,
        relative_path: str = "SKILL.md",
    ) -> tuple[bytes, str, list[str]]:
        raise NotImplementedError(
            f"Module '{ctx.module_id}' does not implement read_skill_file."
        )

    async def upsert_skill(
        self,
        ctx: ModuleContext,
        skill_name: str,
        files: Mapping[str, bytes],
        *,
        description: str | None = None,
        version: str | None = None,
    ) -> UnifiedSkillView:
        raise NotImplementedError(
            f"Module '{ctx.module_id}' does not support writing skills."
        )

    async def delete_skill(
        self,
        ctx: ModuleContext,
        skill_name: str,
    ) -> bool:
        raise NotImplementedError(
            f"Module '{ctx.module_id}' does not support deleting skills."
        )

    # ---------- Prompts / Models / Generic Table Extension Points ----------

    async def list_prompts(self, ctx: ModuleContext) -> list[dict[str, Any]]:
        return []

    async def list_models(self, ctx: ModuleContext) -> list[dict[str, Any]]:
        return []

    async def extend_table(
        self,
        table: str,
        ctx: ModuleContext,
        *,
        query: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Generic table extension hook invoked by `ModuleRegistry.extend_table`."""
        if table == "prompts":
            return await self.list_prompts(ctx)
        if table == "models":
            return await self.list_models(ctx)
        if table == "skills":
            items = await self.list_skills(
                ctx, only_active=bool((query or {}).get("only_active", False))
            )
            return [s.to_dict(include_files=True) for s in items]
        return []

    # ---------- Custom Action / Media Generator / Game Backend Hook ----------

    async def handle_action(
        self,
        ctx: ModuleContext,
        action: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        raise LookupError(
            f"Module '{ctx.module_id}' does not expose action '{action}'."
        )
