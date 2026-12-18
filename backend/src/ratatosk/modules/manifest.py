"""Pydantic schema for the unified VS Code-style `ratatosk.module.json` manifest."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_MODULE_SLUG_RE = re.compile(r"[^a-zA-Z0-9-]+")


class ModuleSettingField(BaseModel):
    """Typed setting field used by the frontend to auto-render module configuration forms."""

    key: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=150)
    type: Literal[
        "string", "url", "secret", "bool", "int", "float", "select", "multi_select"
    ] = "string"
    default: Any = None
    required: bool = False
    is_credential: bool = False
    description: str = ""
    options: list[str] = Field(default_factory=list)


class TableExtensionContribution(BaseModel):
    """Declares that a module extends a Ratatosk DB table/domain dynamically without duplication."""

    table: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Target table/domain (e.g. 'skills', 'prompts', 'rules', 'commands', 'documents', 'models').",
    )
    modes: list[Literal["read", "write", "delete"]] = Field(
        default_factory=lambda: ["read"]
    )
    supports_storage_target: bool = False
    label: str | None = None
    description: str | None = None


class MediaGeneratorContribution(BaseModel):
    """Declares a custom Notebook / chat media generator contributed by a module."""

    id: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    mime_types: list[str] = Field(default_factory=list)
    viewer_slot_id: str | None = None
    action: str | None = None


class UISlotContribution(BaseModel):
    """Declares a Flutter Mod Host UI contribution (game, notebook viewer, side panel, card, etc.)."""

    id: str = Field(..., min_length=1, max_length=100)
    slot: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Target UI mount point (e.g. 'games', 'notebook_media', 'chat_panel', 'sidebar_tab').",
    )
    title: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    icon: str | None = None
    renderer: Literal["webview", "rfw", "sdui_json", "fluxio"] = "webview"
    entry_path: str = Field(
        ...,
        min_length=1,
        max_length=300,
        description="Relative asset path inside module bundle (e.g. 'ui/index.html' or 'ui/view.rfw.json').",
    )
    permissions: list[str] = Field(default_factory=list)


class ModuleContributes(BaseModel):
    """VS Code-style contribution points declared in `ratatosk.module.json`."""

    model_config = ConfigDict(extra="allow")

    skills: list[str] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    mcp_servers: list[dict[str, Any]] = Field(default_factory=list)
    hooks: list[dict[str, Any]] = Field(default_factory=list)
    table_extensions: list[TableExtensionContribution] = Field(default_factory=list)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    media_generators: list[MediaGeneratorContribution] = Field(default_factory=list)
    ui_slots: list[UISlotContribution] = Field(default_factory=list)
    routes: list[str] = Field(default_factory=list)


class ModuleManifest(BaseModel):
    """Single entry point manifest (`ratatosk.module.json`) for every Ratatosk module/mod."""

    model_config = ConfigDict(extra="allow")

    manifest_version: int = Field(default=1, ge=1, le=10)
    id: str = Field(..., min_length=1, max_length=150)
    name: str = Field(..., min_length=1, max_length=150)
    version: str = Field(default="1.0.0", min_length=1, max_length=64)
    description: str = ""
    author: str | None = None
    homepage: str | None = None
    icon: str | None = None
    categories: list[str] = Field(default_factory=list)
    multi_instance: bool = False
    backend_entrypoint: str | None = None
    settings_schema: list[ModuleSettingField] = Field(default_factory=list)
    contributes: ModuleContributes = Field(default_factory=ModuleContributes)

    @field_validator("id")
    @classmethod
    def _clean_id(cls, value: str) -> str:
        stripped = value.strip().lstrip("/@").replace(".", "-")
        slug = _MODULE_SLUG_RE.sub("-", stripped).strip("-").lower()[:100]
        if not slug:
            raise ValueError("Module id cannot be empty.")
        return slug

    def supports_table_extension(
        self, table: str, *, mode: Literal["read", "write", "delete"] | None = None
    ) -> bool:
        for ext in self.contributes.table_extensions:
            if ext.table == table:
                if mode is None or mode in ext.modes:
                    return True
        return False

    def supports_storage_target(self, table: str) -> bool:
        return any(
            ext.table == table and ext.supports_storage_target
            for ext in self.contributes.table_extensions
        )
