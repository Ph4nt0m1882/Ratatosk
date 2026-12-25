"""Dynamic Tool Discovery (`discover_tools`) & Bidirectional Client Tool Broker (`app_window`).

Implements:
1. `ClientToolSpec` & `ClientToolBroker` (`client_tool_broker`):
   - Lets a connected client (Flutter desktop/mobile/web, CLI, etc.) advertise its
     command-based UI manipulation tools (e.g. theme, locale, sidebar, panes, new chat)
     while respecting the Elephant/Kornak visibility model.
   - Executes client-side tools mid-SSE-stream via `ClientToolRequestEvent` ->
     `POST /chat/client-tools/{invocation_id}/result` (same proven pattern as
     `HookConfirmationBroker`).
2. `DynamicToolSession`:
   - Keeps Turn-1 tool declarations ultra-lightweight by exposing only `discover_tools`
     in `dynamic` mode (zero eager MCP connections, zero 50-MCP schema bloat).
   - Tracks which sources & tools have already been discovered/sent.
   - Enforces the Always-Callable Invariant: any permitted tool (builtin, MCP,
     cross-model, client) can still be executed directly by name even before calling
     `discover_tools`, lazily connecting to the target MCP server only if needed.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from ratatosk.core.policies import EffectiveAccessPolicy
from ratatosk.db.models import MCPServer
from ratatosk.providers.schemas import ClientToolRequestEvent
from ratatosk.tools.builtin import ToolExecutionResult, builtin_registry
from ratatosk.tools.delegation import (
    GENERATE_IMAGE_TOOL_NAME,
    DelegationModelCandidate,
    build_generate_image_declaration,
    build_openai_generate_image_tool,
)
from ratatosk.tools.mcp import (
    MCPToolBinding,
    _discover_single_server_tools,
    get_active_mcp_servers,
    sanitize_mcp_name,
)

logger = logging.getLogger(__name__)

DISCOVER_TOOLS_NAME = "discover_tools"
DEFAULT_CLIENT_TOOL_TIMEOUT_SECONDS = 30.0
_CLIENT_TOOL_NAME_RE = re.compile(r"[^a-zA-Z0-9_]+")


def build_client_tool_name(command_id: str) -> str:
    """Convert a client command ID (e.g. `ui.theme.set`) into a safe LLM tool name (`app__ui_theme_set`)."""
    clean = _CLIENT_TOOL_NAME_RE.sub("_", command_id.strip().lower()).strip("_")
    return f"app__{clean or 'command'}"[:64]


class ClientToolSpec(BaseModel):
    """Schema of a single client-advertised UI/window command."""

    command_id: str = Field(..., min_length=1, max_length=120)
    name: str | None = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=1000)
    category: str = Field(default="app_window", max_length=64)
    parameters_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    def resolved_tool_name(self) -> str:
        if self.name and self.name.strip():
            clean = _CLIENT_TOOL_NAME_RE.sub("_", self.name.strip()).strip("_")
            if clean:
                return clean[:64]
        return build_client_tool_name(self.command_id)

    def to_google_declaration(self) -> dict[str, Any]:
        return {
            "name": self.resolved_tool_name(),
            "description": (self.description or f"Execute app command '{self.command_id}'.").strip(),
            "parameters_json_schema": self.parameters_schema
            or {"type": "object", "properties": {}},
        }

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.resolved_tool_name(),
                "description": (self.description or f"Execute app command '{self.command_id}'.").strip(),
                "parameters": self.parameters_schema
                or {"type": "object", "properties": {}},
            },
        }


@dataclass(slots=True)
class PendingClientToolInvocation:
    invocation_id: str
    tool_name: str
    command_id: str
    args: dict[str, Any]
    user_id: str | None
    conversation_id: str | None
    future: asyncio.Future[dict[str, Any]]


class ClientToolBroker:
    """In-memory async coordinator pausing a chat SSE stream until the client executes a UI tool."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingClientToolInvocation] = {}

    def create_invocation(
        self,
        *,
        tool_name: str,
        command_id: str,
        args: dict[str, Any],
        user_id: str | None,
        conversation_id: str | None,
        timeout_seconds: float = DEFAULT_CLIENT_TOOL_TIMEOUT_SECONDS,
    ) -> tuple[ClientToolRequestEvent, PendingClientToolInvocation]:
        loop = asyncio.get_running_loop()
        inv_id = f"ct_{uuid.uuid4().hex[:16]}"
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        pending = PendingClientToolInvocation(
            invocation_id=inv_id,
            tool_name=tool_name,
            command_id=command_id,
            args=dict(args),
            user_id=user_id,
            conversation_id=conversation_id,
            future=fut,
        )
        self._pending[inv_id] = pending
        ev = ClientToolRequestEvent(
            invocation_id=inv_id,
            tool_name=tool_name,
            command_id=command_id,
            args=dict(args),
            timeout_seconds=timeout_seconds,
        )
        return ev, pending

    async def wait_for_result(
        self,
        pending: PendingClientToolInvocation,
        *,
        timeout_seconds: float = DEFAULT_CLIENT_TOOL_TIMEOUT_SECONDS,
    ) -> ToolExecutionResult:
        try:
            payload = await asyncio.wait_for(pending.future, timeout=timeout_seconds)
            return ToolExecutionResult(output=payload)
        except TimeoutError:
            return ToolExecutionResult(
                output={
                    "error": (
                        f"Client did not respond within {timeout_seconds:.0f}s "
                        f"while executing '{pending.command_id}'."
                    ),
                    "timed_out": True,
                }
            )
        except asyncio.CancelledError:
            raise
        finally:
            self._pending.pop(pending.invocation_id, None)

    def submit_result(
        self,
        invocation_id: str,
        *,
        ok: bool,
        result: Any = None,
        error: str | None = None,
        user_id: str | None = None,
        is_admin: bool = False,
    ) -> bool:
        pending = self._pending.get(invocation_id)
        if pending is None:
            return False
        if not is_admin and pending.user_id and user_id and pending.user_id != user_id:
            raise PermissionError("Not authorized to answer this client tool invocation.")
        if pending.future.done():
            return False

        if ok:
            out = result if isinstance(result, dict) else {"ok": True, "result": result}
            out.setdefault("ok", True)
        else:
            out = {"ok": False, "error": error or "Client tool execution failed."}
        pending.future.set_result(out)
        return True

    def list_pending(self, *, user_id: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in self._pending.values():
            if user_id and p.user_id and p.user_id != user_id:
                continue
            out.append(
                {
                    "invocation_id": p.invocation_id,
                    "tool_name": p.tool_name,
                    "command_id": p.command_id,
                    "args": p.args,
                    "conversation_id": p.conversation_id,
                }
            )
        return out


client_tool_broker = ClientToolBroker()


def build_discover_tools_google_declaration() -> dict[str, Any]:
    return {
        "name": DISCOVER_TOOLS_NAME,
        "description": (
            "Discover and load tools dynamically by source to save context tokens. "
            "Call with empty `source` to list all available tool sources "
            "(e.g. `app_window` for window/UI/theme/language/chat manipulation, "
            "`core` for built-in files/conversations/skills/agents, "
            "`cross_model` for specialized model delegation such as image generation, "
            "and `mcp:<server>` for external MCP servers). "
            "Call with `source=\"<id>\"` to load that source's tools so you can invoke them immediately. "
            "Also reports which sources and tools have already been sent."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": (
                        "Optional source ID to load (e.g. 'app_window', 'core', "
                        "'cross_model', 'mcp:<server>'). Leave empty to list all sources."
                    ),
                }
            },
        },
    }


def build_discover_tools_openai_tool() -> dict[str, Any]:
    decl = build_discover_tools_google_declaration()
    return {
        "type": "function",
        "function": {
            "name": decl["name"],
            "description": decl["description"],
            "parameters": decl["parameters_json_schema"],
        },
    }


@dataclass
class DynamicToolSession:
    """Per-turn tool discovery & lazy execution session shared by Google and OpenAI providers."""

    user_id: str | None
    is_admin: bool
    enable_builtin_tools: bool
    unlocked_tools: list[str] | None = None
    policy: EffectiveAccessPolicy | None = None
    mode: Literal["dynamic", "eager"] = "dynamic"
    client_tools: list[ClientToolSpec] = field(default_factory=list)
    image_candidates: list[DelegationModelCandidate] = field(default_factory=list)
    initial_discovered_sources: list[str] = field(default_factory=list)

    # Runtime state populated by `initialize()` and `discover_tools()`
    allow_builtin: bool = True
    allow_mcp: bool = True
    allow_mcp_stdio: bool = True
    allow_image_gen: bool = True

    client_tools_by_name: dict[str, ClientToolSpec] = field(default_factory=dict)
    mcp_servers_by_slug: dict[str, MCPServer] = field(default_factory=dict)
    mcp_decls_by_slug: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    mcp_bindings: dict[str, MCPToolBinding] = field(default_factory=dict)
    discovered_sources: list[str] = field(default_factory=list)
    discovered_tools: list[str] = field(default_factory=list)

    async def initialize(self) -> None:
        self.allow_builtin = (
            bool(self.policy.get("tools.use_builtin")) if self.policy else True
        )
        self.allow_mcp = bool(self.policy.get("tools.use_mcp")) if self.policy else True
        self.allow_mcp_stdio = (
            bool(self.policy.get("tools.use_mcp_stdio")) if self.policy else True
        )
        self.allow_image_gen = (
            bool(self.policy.get("capabilities.generate_image"))
            if self.policy
            else True
        )

        self.client_tools_by_name = {
            ct.resolved_tool_name(): ct for ct in (self.client_tools or [])
        }

        if not self.enable_builtin_tools:
            return

        if self.allow_mcp:
            servers = await get_active_mcp_servers(
                self.user_id, allow_stdio=self.allow_mcp_stdio
            )
            self.mcp_servers_by_slug = {
                sanitize_mcp_name(srv.name): srv for srv in servers
            }

        if self.mode == "eager":
            # Load all permitted sources upfront (legacy eager behavior)
            if self.allow_builtin:
                self._mark_source_discovered("core")
            if self.client_tools_by_name:
                self._mark_source_discovered("app_window")
            if self.allow_image_gen and self.image_candidates:
                self._mark_source_discovered("cross_model")
            if self.allow_mcp and self.mcp_servers_by_slug:
                await asyncio.gather(
                    *(
                        self._ensure_mcp_slug_loaded(slug)
                        for slug in self.mcp_servers_by_slug
                    )
                )
                for slug in self.mcp_servers_by_slug:
                    self._mark_source_discovered(f"mcp:{slug}")
        else:
            # Dynamic mode: only pre-load sources explicitly remembered from earlier in the session
            for src in self.initial_discovered_sources:
                norm = self._resolve_source_id(src)
                if norm is not None:
                    await self._load_source_if_needed(norm)

    def _mark_source_discovered(self, source_id: str) -> None:
        if source_id not in self.discovered_sources:
            self.discovered_sources.append(source_id)

    def _record_discovered_tool(self, tool_name: str) -> None:
        if tool_name not in self.discovered_tools:
            self.discovered_tools.append(tool_name)

    def has_any_discoverable_sources(self) -> bool:
        if not self.enable_builtin_tools:
            return False
        return bool(
            self.allow_builtin
            or self.client_tools_by_name
            or (self.allow_image_gen and self.image_candidates)
            or (self.allow_mcp and self.mcp_servers_by_slug)
        )

    def list_available_sources(self) -> list[dict[str, Any]]:
        sources: list[dict[str, Any]] = []
        if self.client_tools_by_name:
            sources.append(
                {
                    "id": "app_window",
                    "kind": "client_ui",
                    "label": "App & Window Manipulation",
                    "description": (
                        "Control the Ratatosk application window & UI "
                        "(themes, language, sidebar, panes, settings, new conversation)."
                    ),
                    "tool_count": len(self.client_tools_by_name),
                    "already_discovered": "app_window" in self.discovered_sources,
                }
            )
        if self.allow_builtin:
            core_specs = builtin_registry.list_exposed_specs(
                self.unlocked_tools, is_admin=self.is_admin
            )
            sources.append(
                {
                    "id": "core",
                    "kind": "builtin",
                    "label": "Ratatosk Core Tools",
                    "description": (
                        "Built-in workspace & orchestration tools "
                        "(create files, manage conversations, read skills, invoke subagents)."
                    ),
                    "tool_count": len(core_specs),
                    "already_discovered": "core" in self.discovered_sources,
                }
            )
        if self.allow_image_gen and self.image_candidates:
            sources.append(
                {
                    "id": "cross_model",
                    "kind": "delegation",
                    "label": "Cross-Model Delegation",
                    "description": (
                        "Delegate specialized tasks to dedicated models (e.g. image generation)."
                    ),
                    "tool_count": 1,
                    "already_discovered": "cross_model" in self.discovered_sources,
                }
            )
        if self.allow_mcp:
            for slug, srv in sorted(self.mcp_servers_by_slug.items()):
                src_id = f"mcp:{slug}"
                loaded_decls = self.mcp_decls_by_slug.get(slug)
                entry: dict[str, Any] = {
                    "id": src_id,
                    "kind": "mcp",
                    "label": f"MCP: {srv.name}",
                    "description": f"External MCP server '{srv.name}' ({srv.transport}).",
                    "already_discovered": src_id in self.discovered_sources,
                }
                if loaded_decls is not None:
                    entry["tool_count"] = len(loaded_decls)
                sources.append(entry)
        return sources

    def _resolve_source_id(self, raw_source: str) -> str | None:
        q = (raw_source or "").strip().lower()
        if not q:
            return None
        if q in ("app_window", "app", "window", "ui", "app_manip"):
            return "app_window" if self.client_tools_by_name else None
        if q in ("core", "builtin", "ratatosk"):
            return "core" if self.allow_builtin else None
        if q in ("cross_model", "cross-model", "delegation", "image", "image_gen"):
            return (
                "cross_model"
                if (self.allow_image_gen and self.image_candidates)
                else None
            )
        if self.allow_mcp:
            if q.startswith("mcp:"):
                slug = sanitize_mcp_name(q[4:])
                if slug in self.mcp_servers_by_slug:
                    return f"mcp:{slug}"
            slug_direct = sanitize_mcp_name(q)
            if slug_direct in self.mcp_servers_by_slug:
                return f"mcp:{slug_direct}"
        return None

    async def _ensure_mcp_slug_loaded(self, slug: str) -> list[dict[str, Any]]:
        if slug in self.mcp_decls_by_slug:
            return self.mcp_decls_by_slug[slug]
        srv = self.mcp_servers_by_slug.get(slug)
        if srv is None:
            return []
        decls, bindings = await _discover_single_server_tools(srv)
        self.mcp_decls_by_slug[slug] = decls
        self.mcp_bindings.update(bindings)
        return decls

    async def _load_source_if_needed(self, source_id: str) -> list[dict[str, Any]]:
        """Load declarations for `source_id`, mark it discovered, and return tool summaries."""
        summaries: list[dict[str, Any]] = []
        if source_id == "app_window":
            for t_name, ct in self.client_tools_by_name.items():
                self._record_discovered_tool(t_name)
                summaries.append(
                    {
                        "name": t_name,
                        "command_id": ct.command_id,
                        "description": ct.description,
                        "parameters": ct.parameters_schema,
                    }
                )
        elif source_id == "core":
            for spec in builtin_registry.list_exposed_specs(
                self.unlocked_tools, is_admin=self.is_admin
            ):
                self._record_discovered_tool(spec.name)
                summaries.append(
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters_schema,
                    }
                )
        elif source_id == "cross_model":
            decl = build_generate_image_declaration(self.image_candidates)
            if decl is not None:
                self._record_discovered_tool(decl["name"])
                summaries.append(
                    {
                        "name": decl["name"],
                        "description": decl["description"],
                        "parameters": decl.get("parameters_json_schema") or {},
                    }
                )
        elif source_id.startswith("mcp:"):
            slug = source_id[4:]
            decls = await self._ensure_mcp_slug_loaded(slug)
            for decl in decls:
                self._record_discovered_tool(decl["name"])
                summaries.append(
                    {
                        "name": decl["name"],
                        "description": decl.get("description") or decl["name"],
                        "parameters": decl.get("parameters_json_schema") or {},
                    }
                )
        self._mark_source_discovered(source_id)
        return summaries

    async def handle_discover_tools(self, args: dict[str, Any]) -> ToolExecutionResult:
        raw_source = str(args.get("source") or "").strip()
        if not raw_source or raw_source.lower() in ("list", "all", "sources"):
            return ToolExecutionResult(
                output={
                    "sources": self.list_available_sources(),
                    "already_discovered_sources": list(self.discovered_sources),
                    "already_discovered_tools": list(self.discovered_tools),
                    "hint": (
                        "Call `discover_tools(source=\"<source_id>\")` to load the full "
                        "tool schemas of a source into your active toolset."
                    ),
                }
            )

        resolved_id = self._resolve_source_id(raw_source)
        if resolved_id is None:
            return ToolExecutionResult(
                output={
                    "error": f"Unknown or unavailable tool source '{raw_source}'.",
                    "available_sources": [s["id"] for s in self.list_available_sources()],
                    "already_discovered_sources": list(self.discovered_sources),
                }
            )

        tools_list = await self._load_source_if_needed(resolved_id)
        return ToolExecutionResult(
            output={
                "source": resolved_id,
                "tools": tools_list,
                "already_discovered_sources": list(self.discovered_sources),
                "already_discovered_tools": list(self.discovered_tools),
                "note": (
                    f"Loaded {len(tools_list)} tool(s) from '{resolved_id}'. "
                    "They are now active in your tool declarations and ready to call."
                ),
            }
        )

    def get_google_declarations(self) -> list[dict[str, Any]]:
        if not self.enable_builtin_tools:
            return []
        decls: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add(d: dict[str, Any]) -> None:
            name = d["name"]
            if name not in seen:
                seen.add(name)
                decls.append(d)

        if self.mode == "dynamic" and self.has_any_discoverable_sources():
            _add(build_discover_tools_google_declaration())

        for src_id in self.discovered_sources:
            if src_id == "core" and self.allow_builtin:
                for d in builtin_registry.get_google_declarations(
                    self.unlocked_tools, is_admin=self.is_admin
                ):
                    _add(d)
            elif src_id == "app_window":
                for ct in self.client_tools_by_name.values():
                    _add(ct.to_google_declaration())
            elif src_id == "cross_model" and self.allow_image_gen and self.image_candidates:
                img_decl = build_generate_image_declaration(self.image_candidates)
                if img_decl is not None:
                    _add(img_decl)
            elif src_id.startswith("mcp:") and self.allow_mcp:
                slug = src_id[4:]
                for d in self.mcp_decls_by_slug.get(slug, []):
                    _add(d)
        return decls

    def get_openai_tools(self) -> list[dict[str, Any]]:
        if not self.enable_builtin_tools:
            return []
        tools: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add(t: dict[str, Any]) -> None:
            name = t["function"]["name"]
            if name not in seen:
                seen.add(name)
                tools.append(t)

        if self.mode == "dynamic" and self.has_any_discoverable_sources():
            _add(build_discover_tools_openai_tool())

        for src_id in self.discovered_sources:
            if src_id == "core" and self.allow_builtin:
                for t in builtin_registry.get_openai_tools(
                    self.unlocked_tools, is_admin=self.is_admin
                ):
                    _add(t)
            elif src_id == "app_window":
                for ct in self.client_tools_by_name.values():
                    _add(ct.to_openai_tool())
            elif src_id == "cross_model" and self.allow_image_gen and self.image_candidates:
                img_tool = build_openai_generate_image_tool(self.image_candidates)
                if img_tool is not None:
                    _add(img_tool)
            elif src_id.startswith("mcp:") and self.allow_mcp:
                slug = src_id[4:]
                for decl in self.mcp_decls_by_slug.get(slug, []):
                    _add(
                        {
                            "type": "function",
                            "function": {
                                "name": decl["name"],
                                "description": decl.get("description") or decl["name"],
                                "parameters": decl.get("parameters_json_schema")
                                or {"type": "object", "properties": {}},
                            },
                        }
                    )
        return tools

    async def resolve_mcp_binding(self, call_name: str) -> MCPToolBinding | None:
        """Return an MCP binding, lazily connecting to the target server if called directly."""
        if not self.allow_mcp:
            return None
        existing = self.mcp_bindings.get(call_name)
        if existing is not None:
            return existing
        if call_name.startswith("mcp__"):
            parts = call_name.split("__", 2)
            if len(parts) == 3:
                slug = parts[1]
                if slug in self.mcp_servers_by_slug:
                    await self._ensure_mcp_slug_loaded(slug)
                    return self.mcp_bindings.get(call_name)
        return None

    async def can_execute(self, call_name: str) -> bool:
        """Always-callable check: any permitted tool can be invoked even before discovery."""
        if not self.enable_builtin_tools:
            return False
        if call_name == DISCOVER_TOOLS_NAME:
            return True
        if call_name in self.client_tools_by_name:
            return True
        if self.allow_builtin and builtin_registry.get(call_name) is not None:
            return True
        if (
            self.allow_image_gen
            and call_name == GENERATE_IMAGE_TOOL_NAME
            and bool(self.image_candidates)
        ):
            return True
        if self.allow_mcp and await self.resolve_mcp_binding(call_name) is not None:
            return True
        return False
