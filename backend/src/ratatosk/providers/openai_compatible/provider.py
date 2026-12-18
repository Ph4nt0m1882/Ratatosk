import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

_REAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient

from ratatosk.core.currency import currency_manager
from ratatosk.core.dynamic_settings import (
    OpenAICompatibleProviderConfig,
    dynamic_settings,
)
from ratatosk.core.policies import EffectiveAccessPolicy, resolve_user_policy_by_id
from ratatosk.db.history import save_message
from ratatosk.db.models import Attachment
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import link_usage_logs_to_message, record_usage_log
from ratatosk.file_manager import FileStorageManager
from ratatosk.providers.instant_context import InstantContext
from ratatosk.providers.provider import (
    BaseProvider,
    EcoMode,
    EmbeddingResult,
    HistoryMode,
    SearchMode,
    StandardSearchMode,
    StructuredGenerationResult,
    TModel,
)
from ratatosk.providers.schemas import (
    AttachmentEvent,
    DoneEvent,
    ErrorEvent,
    ImageProgressEvent,
    SourceItem,
    SourcesEvent,
    StreamEvent,
    StreamUsage,
    TextEvent,
    ThinkingEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from ratatosk.tools import (
    GENERATE_IMAGE_TOOL_NAME,
    IMAGE_GENERATION_TASK,
    DelegationModelCandidate,
    MCPToolBinding,
    ToolContext,
    ToolExecutionResult,
    apply_post_tool_hooks,
    build_openai_generate_image_tool,
    builtin_registry,
    discover_mcp_tools,
    execute_mcp_tool,
    get_active_hooks,
    resolve_delegation_models,
    stream_delegated_image,
    stream_pre_tool_hooks,
)

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 10
MODELS_CACHE_TTL_SECONDS = 30.0
MAX_INLINE_TEXT_ATTACHMENT_BYTES = 64 * 1024
_DEFAULT_HISTORY_MODE = EcoMode()
_DEFAULT_SEARCH_MODE = StandardSearchMode()

_EMBEDDING_HINTS = (
    "embed",
    "bge-",
    "e5-",
    "gte-",
    "rerank",
)

_TEXT_MIME_PREFIXES = ("text/",)
_TEXT_MIME_EXACT = {
    "application/json",
    "application/xml",
    "application/yaml",
    "application/x-yaml",
    "application/toml",
    "application/javascript",
    "application/typescript",
    "application/sql",
    "application/x-sh",
    "application/x-python-code",
}


def build_openai_endpoint(base_url: str, path: str) -> str:
    """Resolve an OpenAI-compatible REST endpoint URL.

    If `base_url` has no path segment (e.g. `http://localhost:8001`), `/v1` is
    automatically inserted before `path`. Explicit paths such as
    `http://localhost:8001/v1` or `https://openrouter.ai/api/v1` are preserved.
    """
    clean_base = base_url.strip().rstrip("/")
    clean_path = path.lstrip("/")
    parsed = urlparse(clean_base)
    if parsed.path in ("", "/"):
        return f"{clean_base}/v1/{clean_path}"
    return f"{clean_base}/{clean_path}"


def _build_request_headers(
    api_key: str = "",
    extra_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/json"}
    if extra_headers:
        for k, v in extra_headers.items():
            if k.strip():
                headers[k.strip()] = str(v)
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    return headers


def _parse_models_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return [item for item in payload["data"] if isinstance(item, dict) and item.get("id")]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict) and item.get("id")]
    return []


def _extract_model_pricing(
    entry: dict[str, Any],
    config: OpenAICompatibleProviderConfig,
) -> dict[str, float]:
    raw_pricing = entry.get("pricing")
    if isinstance(raw_pricing, dict):
        if "input_per_1m" in raw_pricing or "output_per_1m" in raw_pricing:
            try:
                return {
                    "input_per_1m": float(raw_pricing.get("input_per_1m") or 0.0),
                    "output_per_1m": float(raw_pricing.get("output_per_1m") or 0.0),
                }
            except (TypeError, ValueError):
                pass
        if "prompt" in raw_pricing or "completion" in raw_pricing:
            # OpenRouter returns per-token USD strings ("0.000001")
            try:
                in_rate = max(0.0, float(raw_pricing.get("prompt") or 0.0) * 1_000_000)
                out_rate = max(
                    0.0, float(raw_pricing.get("completion") or 0.0) * 1_000_000
                )
                return {"input_per_1m": in_rate, "output_per_1m": out_rate}
            except (TypeError, ValueError):
                pass

    return {
        "input_per_1m": float(config.input_price_per_1m or 0.0),
        "output_per_1m": float(config.output_price_per_1m or 0.0),
    }


def _infer_model_tasks(model_id: str, entry: dict[str, Any]) -> list[str]:
    raw_tasks = entry.get("tasks")
    if isinstance(raw_tasks, list) and raw_tasks:
        return [str(t) for t in raw_tasks if str(t).strip()]
    lower_id = model_id.lower()
    if any(hint in lower_id for hint in _EMBEDDING_HINTS):
        return ["embeddings"]
    return ["text-generation"]


def _format_display_name(raw_id: str) -> str:
    clean = raw_id.strip()
    if "/" in clean:
        short = clean.rsplit("/", 1)[-1].strip()
        if short:
            return short
    return clean


class _ThinkTagStreamSplitter:
    """Incrementally splits inline `<think>...</think>` blocks from streamed content."""

    _OPEN_TAG = "<think>"
    _CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._in_think = False
        self._buf = ""

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if not chunk:
            return []
        self._buf += chunk
        out: list[tuple[str, str]] = []

        while self._buf:
            tag = self._CLOSE_TAG if self._in_think else self._OPEN_TAG
            kind = "thinking" if self._in_think else "text"

            idx = self._buf.find(tag)
            if idx != -1:
                if idx > 0:
                    out.append((kind, self._buf[:idx]))
                self._buf = self._buf[idx + len(tag) :]
                self._in_think = not self._in_think
                continue

            # Keep a potential partial tag prefix buffered for the next chunk
            keep = 0
            max_check = min(len(self._buf), len(tag) - 1)
            for suffix_len in range(max_check, 0, -1):
                if tag.startswith(self._buf[-suffix_len:]):
                    keep = suffix_len
                    break

            emit_len = len(self._buf) - keep
            if emit_len > 0:
                out.append((kind, self._buf[:emit_len]))
                self._buf = self._buf[emit_len:]
            break

        return out

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        kind = "thinking" if self._in_think else "text"
        rem = self._buf
        self._buf = ""
        return [(kind, rem)]


def _is_text_mime(mime_type: str) -> bool:
    clean = (mime_type or "").split(";", 1)[0].strip().lower()
    return clean.startswith(_TEXT_MIME_PREFIXES) or clean in _TEXT_MIME_EXACT


async def _build_openai_attachment_parts(
    attachments: list[dict[str, Any]] | None,
    *,
    supports_vision: bool = True,
) -> tuple[list[dict[str, Any]], list[SourceItem]]:
    """Load attachments and convert them to OpenAI multimodal content blocks + SourceItems."""
    if not attachments:
        return [], []

    att_entries: list[tuple[str, str]] = []
    for a in attachments:
        if isinstance(a, dict):
            aid = a.get("id") or a.get("attachment_id")
            if aid:
                att_entries.append((str(aid), str(a.get("filename") or "attachment")))
    if not att_entries:
        return [], []

    att_ids = [aid for aid, _ in att_entries]
    async with async_session_maker() as session:
        rows = (
            (
                await session.execute(
                    select(Attachment).where(Attachment.id.in_(att_ids))
                )
            )
            .scalars()
            .all()
        )
    by_id = {r.id: r for r in rows}
    storage = FileStorageManager()
    parts: list[dict[str, Any]] = []
    sources: list[SourceItem] = []

    for aid, filename in att_entries:
        att = by_id.get(aid)
        if att is None:
            continue
        sources.append(
            SourceItem(
                kind="attachment",
                title=filename,
                attachment_id=att.id,
                url=att.external_uri,
                mime_type=att.mime_type,
            )
        )
        mime = (att.mime_type or "application/octet-stream").lower()
        if att.file_path and storage.path_exists(att.file_path):
            raw_bytes = await asyncio.to_thread(
                storage.resolve_path(att.file_path).read_bytes
            )
            if mime.startswith("image/") and supports_vision:
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    }
                )
            elif _is_text_mime(mime):
                decoded = raw_bytes[:MAX_INLINE_TEXT_ATTACHMENT_BYTES].decode(
                    "utf-8", errors="replace"
                )
                truncated_note = (
                    "\n...[truncated]"
                    if len(raw_bytes) > MAX_INLINE_TEXT_ATTACHMENT_BYTES
                    else ""
                )
                parts.append(
                    {
                        "type": "text",
                        "text": (
                            f'<attachment filename="{filename}" mime_type="{mime}">\n'
                            f"{decoded}{truncated_note}\n"
                            "</attachment>"
                        ),
                    }
                )
            else:
                parts.append(
                    {
                        "type": "text",
                        "text": (
                            f'[Attached file: "{filename}" ({mime}, {len(raw_bytes)} bytes)]'
                        ),
                    }
                )
        elif att.external_uri and mime.startswith("image/") and supports_vision:
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": att.external_uri},
                }
            )

    return parts, sources


def _extract_text_from_parts(raw_parts: Any, fallback_content: str) -> str:
    if not raw_parts or not isinstance(raw_parts, list):
        return str(fallback_content or "")
    chunks: list[str] = []
    for p in raw_parts:
        if not isinstance(p, dict):
            continue
        p_type = p.get("type")
        if p_type in ("thinking", "thought", "tool_call", "tool_response", "sources"):
            continue
        if p.get("thought") is True:
            continue
        if "text" in p and p["text"] is not None:
            chunks.append(str(p["text"]))
    return "\n".join(chunks).strip() if chunks else str(fallback_content or "")


def _build_system_prompt(context: dict[str, Any]) -> str:
    sections: list[str] = []
    for key in (
        "System prompts",
        "persona_context",
        "rules_context",
        "command_context",
        "skills_context",
        "rag_context",
    ):
        val = (context.get(key) or "").strip()
        if val:
            sections.append(val)

    title = context.get("conversation title", "New Conversation")
    ai_notes = context.get("AI notes", "")
    if ai_notes or (title and title != "New Conversation"):
        sections.append(
            "<conversation_context>\n"
            f"Conversation title: {title}\n"
            f"Summary of previous exchanges (AI Notes):\n{ai_notes or 'None'}\n"
            "</conversation_context>"
        )

    instant_block = (context.get("instant_context") or "").strip()
    if instant_block:
        sections.append(instant_block)

    return "\n\n".join(sections)


def _should_retry_without_tools(status_code: int, body_text: str) -> bool:
    if status_code not in (400, 422):
        return False
    low = body_text.lower()
    return any(
        needle in low
        for needle in (
            "auto-tool-choice",
            "tool_choice",
            "tool-call-parser",
            "tool calling",
            "does not support tools",
            "tools is not supported",
            "function calling",
        )
    )


def _should_retry_without_stream_options(status_code: int, body_text: str) -> bool:
    if status_code not in (400, 422):
        return False
    low = body_text.lower()
    return "stream_options" in low or "include_usage" in low


async def test_openai_compatible_connection(
    *,
    base_url: str,
    api_key: str = "",
    extra_headers: dict[str, str] | None = None,
    timeout_seconds: float = 10.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Probe an OpenAI-compatible server's `/models` endpoint and measure latency."""
    endpoint = build_openai_endpoint(base_url, "models")
    headers = _build_request_headers(api_key=api_key, extra_headers=extra_headers)
    t0 = time.perf_counter()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=min(timeout_seconds, 15.0),
        follow_redirects=True,
    )
    try:
        resp = await client.get(endpoint, headers=headers)
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        if resp.status_code >= 400:
            snippet = resp.text.strip()[:300]
            return {
                "ok": False,
                "endpoint": endpoint,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "models_count": 0,
                "models": [],
                "error": f"HTTP {resp.status_code}: {snippet or resp.reason_phrase}",
            }
        data = resp.json()
        entries = _parse_models_payload(data)
        model_ids = [str(e["id"]) for e in entries]
        return {
            "ok": True,
            "endpoint": endpoint,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "models_count": len(model_ids),
            "models": model_ids[:50],
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "ok": False,
            "endpoint": endpoint,
            "status_code": None,
            "latency_ms": latency_ms,
            "models_count": 0,
            "models": [],
            "error": str(exc),
        }
    finally:
        if owns_client:
            await client.aclose()


class OpenAICompatibleProvider(BaseProvider):
    """Generic OpenAI-compatible provider supporting self-hosted & cloud endpoints.

    Serves as the common foundation for vLLM, Ollama, llama.cpp (`llama-server`),
    LM Studio, OpenRouter, OpenAI, Groq, Mistral, etc.
    """

    supports_embeddings = True
    supports_structured_output = True

    def __init__(
        self,
        config: OpenAICompatibleProviderConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        delegation_catalogs_fn: Callable[
            [], Awaitable[dict[str, dict[str, Any] | list[dict[str, Any]]]]
        ]
        | None = None,
        google_client: Any = None,
    ) -> None:
        self.config = config
        self.provider_id = config.id
        self.display_name = config.display_name
        self._external_client = http_client
        self._delegation_catalogs_fn = delegation_catalogs_fn
        self._google_client = google_client
        self._models_cache: dict[str, dict[str, Any]] = {}
        self._models_cached_at: float = 0.0
        self._pooled_client: httpx.AsyncClient | None = None
        self._pooled_loop_id: int | None = None

    def is_available(self) -> bool:
        return bool(self.config.enabled and self.config.base_url.strip())

    def _make_client(
        self, *, timeout_seconds: float | None = None
    ) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        t = timeout_seconds if timeout_seconds is not None else self.config.timeout_seconds
        # Reuse a persistent keep-alive client in production (when httpx.AsyncClient isn't mocked)
        if httpx.AsyncClient is _REAL_HTTPX_ASYNC_CLIENT and timeout_seconds is None:
            try:
                loop_id = id(asyncio.get_running_loop())
            except RuntimeError:
                loop_id = None
            if (
                loop_id is not None
                and self._pooled_client is not None
                and not self._pooled_client.is_closed
                and self._pooled_loop_id == loop_id
            ):
                return self._pooled_client, False
            if loop_id is not None:
                client = httpx.AsyncClient(
                    timeout=httpx.Timeout(connect=10.0, read=t, write=30.0, pool=10.0),
                    limits=httpx.Limits(max_keepalive_connections=10, max_connections=30),
                    follow_redirects=True,
                )
                self._pooled_client = client
                self._pooled_loop_id = loop_id
                return client, False
        return httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=t, write=30.0, pool=10.0),
            follow_redirects=True,
        ), True

    async def aclose(self) -> None:
        if self._pooled_client is not None and not self._pooled_client.is_closed:
            await self._pooled_client.aclose()
        self._pooled_client = None
        self._pooled_loop_id = None

    def _strip_provider_prefix(self, model: str) -> str:
        prefix = f"{self.provider_id}/"
        if model.startswith(prefix):
            return model[len(prefix) :]
        return model

    async def list_models(
        self, force_update: bool = False
    ) -> dict[str, dict[str, Any]]:
        if not self.is_available():
            return {}

        now = time.monotonic()
        if (
            not force_update
            and self._models_cache
            and (now - self._models_cached_at) < MODELS_CACHE_TTL_SECONDS
        ):
            return self._models_cache

        endpoint = build_openai_endpoint(self.config.base_url, "models")
        headers = _build_request_headers(
            api_key=self.config.api_key,
            extra_headers=self.config.extra_headers,
        )
        client, owns_client = self._make_client(timeout_seconds=8.0)
        try:
            resp = await client.get(endpoint, headers=headers)
            resp.raise_for_status()
            entries = _parse_models_payload(resp.json())
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Failed to fetch models from OpenAI-compatible provider '%s' (%s): %s",
                self.provider_id,
                endpoint,
                exc,
            )
            return {} if force_update else self._models_cache
        finally:
            if owns_client:
                await client.aclose()

        catalog: dict[str, dict[str, Any]] = {}
        for idx, entry in enumerate(entries):
            remote_id = str(entry["id"]).strip()
            if not remote_id:
                continue
            namespaced_id = f"{self.provider_id}/{remote_id}"
            ctx_win = (
                entry.get("max_model_len")
                or entry.get("context_length")
                or entry.get("context_window")
                or self.config.default_context_window
            )
            try:
                ctx_win_int = int(ctx_win) if ctx_win is not None else None
            except (TypeError, ValueError):
                ctx_win_int = self.config.default_context_window

            pricing = _extract_model_pricing(entry, self.config)
            tasks = _infer_model_tasks(remote_id, entry)
            display_name = str(entry.get("name") or _format_display_name(remote_id))
            desc = (
                str(entry.get("description")).strip()
                if entry.get("description")
                else f"{self.display_name} ({remote_id})"
            )

            catalog[namespaced_id] = {
                "id": namespaced_id,
                "remote_id": remote_id,
                "display_name": display_name,
                "icon": self.config.engine_type,
                "category": self.config.engine_type
                if self.config.engine_type != "generic"
                else "local",
                "tasks": tasks,
                "tier": "standard",
                "context_window": ctx_win_int,
                "pricing": pricing,
                "is_recommended": False,
                "description": desc,
                "rank": 100 + idx,
            }

        self._models_cache = catalog
        self._models_cached_at = time.monotonic()
        return catalog

    async def _build_openai_messages(
        self,
        context: dict[str, Any],
        incoming_messages: list[dict[str, Any]],
        *,
        latest_user_idx: int | None,
    ) -> tuple[list[dict[str, Any]], list[SourceItem]]:
        openai_messages: list[dict[str, Any]] = []
        attachment_sources: list[SourceItem] = []

        system_prompt = _build_system_prompt(context)
        if system_prompt:
            openai_messages.append({"role": "system", "content": system_prompt})

        history = context.get("history") or []
        for h in history:
            if isinstance(h, dict):
                role = str(h.get("role") or "user")
                content = str(h.get("content") or "")
                raw_parts = h.get("parts")
            else:
                role = str(getattr(h, "role", "user"))
                content = str(getattr(h, "content", "") or "")
                raw_parts = getattr(h, "parts", None)

            text_val = _extract_text_from_parts(raw_parts, content)
            if role == "system":
                if text_val:
                    openai_messages.append({"role": "system", "content": text_val})
                continue
            mapped_role = "assistant" if role in ("assistant", "model") else "user"
            openai_messages.append({"role": mapped_role, "content": text_val})

        effective_cmd_text = context.get("effective_user_text")
        for idx, msg in enumerate(incoming_messages):
            role = str(msg.get("role") or "user")
            content = str(msg.get("content") or "")
            if (
                idx == latest_user_idx
                and isinstance(effective_cmd_text, str)
                and effective_cmd_text
            ):
                content = effective_cmd_text

            if role == "system":
                if content:
                    openai_messages.append({"role": "system", "content": content})
                continue

            mapped_role = "assistant" if role in ("assistant", "model") else "user"
            att_parts, msg_sources = await _build_openai_attachment_parts(
                msg.get("attachments"),
                supports_vision=self.config.supports_vision,
            )
            attachment_sources.extend(msg_sources)

            if att_parts:
                blocks: list[dict[str, Any]] = []
                if content:
                    blocks.append({"type": "text", "text": content})
                blocks.extend(att_parts)
                # Flatten to plain string if all blocks are text (maximum compatibility)
                if all(b.get("type") == "text" for b in blocks):
                    openai_messages.append(
                        {
                            "role": mapped_role,
                            "content": "\n\n".join(str(b["text"]) for b in blocks),
                        }
                    )
                else:
                    openai_messages.append({"role": mapped_role, "content": blocks})
            else:
                openai_messages.append({"role": mapped_role, "content": content})

        return openai_messages, attachment_sources

    async def _collect_delegation_catalogs(
        self,
        active_catalog: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any] | list[dict[str, Any]]]:
        if self._delegation_catalogs_fn is not None:
            custom = await self._delegation_catalogs_fn()
            merged = dict(custom)
            merged.setdefault(self.provider_id, active_catalog)
            return merged

        try:
            from ratatosk.providers import provider as global_provider

            return await global_provider.get_delegation_catalogs(
                active_provider_id=self.provider_id,
                active_catalog=active_catalog,
            )
        except Exception:  # noqa: BLE001
            return {self.provider_id: active_catalog}

    async def _build_tools_payload(
        self,
        *,
        active_model: str,
        active_catalog: dict[str, dict[str, Any]],
        user_id: str | None,
        is_admin: bool,
        enable_builtin_tools: bool,
        unlocked_tools: list[str] | None,
        policy: EffectiveAccessPolicy | None = None,
    ) -> tuple[
        list[dict[str, Any]],
        dict[str, MCPToolBinding],
        list[DelegationModelCandidate],
    ]:
        if not enable_builtin_tools or not self.config.supports_tools:
            return [], {}, []

        allow_builtin = bool(policy.get("tools.use_builtin")) if policy else True
        allow_mcp = bool(policy.get("tools.use_mcp")) if policy else True
        allow_mcp_stdio = bool(policy.get("tools.use_mcp_stdio")) if policy else True
        allow_image_gen = (
            bool(policy.get("capabilities.generate_image")) if policy else True
        )

        openai_tools: list[dict[str, Any]] = []
        if allow_builtin:
            openai_tools.extend(
                builtin_registry.get_openai_tools(unlocked_tools, is_admin=is_admin)
            )

        mcp_bindings: dict[str, MCPToolBinding] = {}
        if allow_mcp:
            mcp_decls, mcp_bindings = await discover_mcp_tools(
                user_id, allow_stdio=allow_mcp_stdio
            )
            for decl in mcp_decls:
                openai_tools.append(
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

        image_candidates: list[DelegationModelCandidate] = []
        if allow_image_gen:
            provider_catalogs = await self._collect_delegation_catalogs(active_catalog)
            image_candidates = resolve_delegation_models(
                task=IMAGE_GENERATION_TASK,
                active_model=active_model,
                active_provider_id=self.provider_id,
                provider_catalogs=provider_catalogs,
                allow_cross_provider=True,
            )
            image_tool = build_openai_generate_image_tool(image_candidates)
            if image_tool is not None:
                openai_tools.append(image_tool)

        return openai_tools, mcp_bindings, image_candidates

    async def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        user_id: str | None = None,
        is_admin: bool = False,
        conversation_id: str | None = None,
        history_mode: HistoryMode = _DEFAULT_HISTORY_MODE,
        search_mode: SearchMode = _DEFAULT_SEARCH_MODE,
        temperature: float = 0.7,
        enable_builtin_tools: bool = True,
        unlocked_tools: list[str] | None = None,
        instant_context: InstantContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if not self.is_available():
            yield ErrorEvent(
                message=f"OpenAI-compatible provider '{self.display_name}' is not enabled or configured."
            )
            return

        remote_model = self._strip_provider_prefix(model)
        namespaced_model = f"{self.provider_id}/{remote_model}"
        attachment_sources: list[SourceItem] = []
        assistant_attachments: list[dict[str, Any]] = []
        tool_ctx: ToolContext | None = None

        latest_user_query = ""
        latest_user_atts: list[dict[str, Any]] = []
        latest_user_idx: int | None = None
        for idx in range(len(messages) - 1, -1, -1):
            m = messages[idx]
            if isinstance(m, dict) and m.get("role", "user") == "user":
                latest_user_query = str(m.get("content") or "")
                latest_user_atts = list(m.get("attachments") or [])
                latest_user_idx = idx
                if latest_user_query or latest_user_atts:
                    break

        try:
            catalog = await self.list_models()
            model_entry = catalog.get(namespaced_model, {})
            active_tasks = list(model_entry.get("tasks") or ["text-generation"])

            context = await self.generate_context(
                conversation_id,
                history_mode,
                instant_context=instant_context,
                user_id=user_id,
                is_admin=is_admin,
                query_text=latest_user_query,
                active_tasks=active_tasks,
                raw_attachments=latest_user_atts,
            )

            openai_messages, attachment_sources = await self._build_openai_messages(
                context,
                messages,
                latest_user_idx=latest_user_idx,
            )
            user_policy = await resolve_user_policy_by_id(user_id, is_admin=is_admin)
            allow_builtin = bool(user_policy.get("tools.use_builtin"))
            allow_mcp = bool(user_policy.get("tools.use_mcp"))
            allow_image_gen = bool(user_policy.get("capabilities.generate_image"))

            openai_tools, mcp_bindings, image_candidates = await self._build_tools_payload(
                active_model=namespaced_model,
                active_catalog=catalog,
                user_id=user_id,
                is_admin=is_admin,
                enable_builtin_tools=enable_builtin_tools,
                unlocked_tools=unlocked_tools,
                policy=user_policy,
            )

            endpoint = build_openai_endpoint(self.config.base_url, "chat/completions")
            headers = _build_request_headers(
                api_key=self.config.api_key,
                extra_headers=self.config.extra_headers,
            )
            headers["Content-Type"] = "application/json"

            full_thoughts = ""
            full_message = ""
            tool_calls_saved: list[dict[str, Any]] = []
            input_tokens = 0
            output_tokens = 0
            thoughts_tokens = 0
            delegated_cost = 0.0
            delegated_log_ids: list[str] = []
            resolved_remote_model = remote_model
            got_any_chunk = False
            include_stream_options = True
            include_tools = bool(openai_tools)

            active_hooks = await get_active_hooks(user_id)
            tool_ctx = ToolContext(
                user_id=user_id,
                conversation_id=conversation_id,
                is_admin=is_admin,
                pending_messages=list(messages),
            )

            client, owns_client = self._make_client()
            try:
                for _round in range(MAX_TOOL_ROUNDS):
                    round_text = ""
                    round_tool_calls: dict[int, dict[str, Any]] = {}
                    think_splitter = _ThinkTagStreamSplitter()

                    while True:
                        payload: dict[str, Any] = {
                            "model": remote_model,
                            "messages": openai_messages,
                            "temperature": temperature,
                            "stream": True,
                        }
                        if include_stream_options:
                            payload["stream_options"] = {"include_usage": True}
                        if include_tools and openai_tools:
                            payload["tools"] = openai_tools

                        async with client.stream(
                            "POST", endpoint, headers=headers, json=payload
                        ) as resp:
                            if resp.status_code >= 400:
                                err_body = (await resp.aread()).decode(
                                    "utf-8", errors="replace"
                                )
                                if (
                                    include_stream_options
                                    and _should_retry_without_stream_options(
                                        resp.status_code, err_body
                                    )
                                ):
                                    include_stream_options = False
                                    continue
                                if include_tools and _should_retry_without_tools(
                                    resp.status_code, err_body
                                ):
                                    logger.info(
                                        "Server '%s' rejected tool declarations; retrying without tools.",
                                        self.provider_id,
                                    )
                                    include_tools = False
                                    continue
                                raise RuntimeError(
                                    f"HTTP {resp.status_code} from {self.display_name}: {err_body[:400]}"
                                )

                            async for raw_line in resp.aiter_lines():
                                line = raw_line.strip()
                                if not line or line.startswith(":"):
                                    continue
                                if not line.startswith("data:"):
                                    continue
                                data_str = line[5:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    chunk = json.loads(data_str)
                                except json.JSONDecodeError:
                                    continue

                                got_any_chunk = True
                                if isinstance(chunk.get("model"), str) and chunk["model"]:
                                    resolved_remote_model = chunk["model"]

                                usage = chunk.get("usage")
                                if isinstance(usage, dict):
                                    input_tokens += int(usage.get("prompt_tokens") or 0)
                                    output_tokens += int(
                                        usage.get("completion_tokens") or 0
                                    )
                                    details = usage.get("completion_tokens_details")
                                    if isinstance(details, dict):
                                        thoughts_tokens += int(
                                            details.get("reasoning_tokens") or 0
                                        )

                                choices = chunk.get("choices")
                                if not isinstance(choices, list) or not choices:
                                    continue
                                choice = choices[0]
                                if not isinstance(choice, dict):
                                    continue
                                delta = choice.get("delta") or choice.get("message") or {}
                                if not isinstance(delta, dict):
                                    continue

                                reasoning_delta = (
                                    delta.get("reasoning_content")
                                    or delta.get("reasoning")
                                )
                                if isinstance(reasoning_delta, str) and reasoning_delta:
                                    full_thoughts += reasoning_delta
                                    yield ThinkingEvent(delta=reasoning_delta)

                                content_delta = delta.get("content")
                                if isinstance(content_delta, str) and content_delta:
                                    for piece_kind, piece_text in think_splitter.feed(
                                        content_delta
                                    ):
                                        if piece_kind == "thinking":
                                            full_thoughts += piece_text
                                            yield ThinkingEvent(delta=piece_text)
                                        else:
                                            round_text += piece_text
                                            full_message += piece_text
                                            yield TextEvent(delta=piece_text)

                                delta_tcs = delta.get("tool_calls")
                                if isinstance(delta_tcs, list):
                                    for fallback_idx, tc in enumerate(delta_tcs):
                                        if not isinstance(tc, dict):
                                            continue
                                        idx_key = int(
                                            tc.get("index", fallback_idx)
                                        )
                                        acc = round_tool_calls.setdefault(
                                            idx_key,
                                            {
                                                "id": None,
                                                "name": "",
                                                "arguments": "",
                                            },
                                        )
                                        if tc.get("id"):
                                            acc["id"] = str(tc["id"])
                                        fn = tc.get("function")
                                        if isinstance(fn, dict):
                                            if fn.get("name"):
                                                acc["name"] += str(fn["name"])
                                            if fn.get("arguments"):
                                                acc["arguments"] += str(
                                                    fn["arguments"]
                                                )
                        break

                    for piece_kind, piece_text in think_splitter.flush():
                        if piece_kind == "thinking":
                            full_thoughts += piece_text
                            yield ThinkingEvent(delta=piece_text)
                        else:
                            round_text += piece_text
                            full_message += piece_text
                            yield TextEvent(delta=piece_text)

                    if not round_tool_calls:
                        break

                    # Execute assembled tool calls and feed results back for next round
                    ordered_calls = [
                        round_tool_calls[k] for k in sorted(round_tool_calls.keys())
                    ]
                    assistant_tool_calls_payload: list[dict[str, Any]] = []
                    tool_result_messages: list[dict[str, Any]] = []

                    for seq_i, tc in enumerate(ordered_calls):
                        call_id = tc["id"] or f"call_{_round}_{seq_i}"
                        call_name = tc["name"].strip()
                        raw_args = tc["arguments"].strip() or "{}"
                        try:
                            parsed_args = json.loads(raw_args)
                            if not isinstance(parsed_args, dict):
                                parsed_args = {"value": parsed_args}
                        except json.JSONDecodeError:
                            parsed_args = {"raw_arguments": raw_args}

                        assistant_tool_calls_payload.append(
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": call_name,
                                    "arguments": raw_args,
                                },
                            }
                        )
                        tool_calls_saved.append(
                            {
                                "type": "tool_call",
                                "id": call_id,
                                "name": call_name,
                                "args": parsed_args,
                            }
                        )
                        yield ToolCallEvent(
                            id=call_id, name=call_name, args=parsed_args
                        )

                        blocked_res: ToolExecutionResult | None = None
                        async for hook_item in stream_pre_tool_hooks(
                            active_hooks,
                            tool_name=call_name,
                            tool_call_id=call_id,
                            args=parsed_args,
                            user_id=user_id,
                            conversation_id=conversation_id,
                            is_admin=is_admin,
                        ):
                            if isinstance(hook_item, ToolExecutionResult):
                                blocked_res = hook_item
                            else:
                                yield hook_item

                        if blocked_res is not None:
                            exec_res = blocked_res
                        else:
                            if (
                                allow_image_gen
                                and call_name == GENERATE_IMAGE_TOOL_NAME
                                and image_candidates
                            ):
                                exec_res = ToolExecutionResult(
                                    output={"error": "Image generation returned no result."}
                                )
                                async for item in stream_delegated_image(
                                    candidates=image_candidates,
                                    args=parsed_args,
                                    ctx=tool_ctx,
                                    google_client=self._google_client,
                                    step_delay_seconds=0.28,
                                ):
                                    if isinstance(item, ImageProgressEvent):
                                        yield item
                                    else:
                                        exec_res = item
                                del_log_id = exec_res.output.get("usage_log_id")
                                if isinstance(del_log_id, str) and del_log_id:
                                    delegated_log_ids.append(del_log_id)
                                del_cost = exec_res.output.get("cost")
                                if isinstance(del_cost, (int, float)) and del_cost > 0:
                                    delegated_cost += float(del_cost)
                            elif allow_mcp and call_name in mcp_bindings:
                                exec_res = await execute_mcp_tool(
                                    mcp_bindings[call_name], parsed_args, tool_ctx
                                )
                            elif allow_builtin:
                                exec_res = await builtin_registry.execute(
                                    call_name, parsed_args, tool_ctx
                                )
                            else:
                                exec_res = ToolExecutionResult(
                                    output={
                                        "error": f"Tool '{call_name}' is disabled by your access policy."
                                    }
                                )

                            exec_res, post_hook_events = apply_post_tool_hooks(
                                active_hooks,
                                tool_name=call_name,
                                tool_call_id=call_id,
                                args=parsed_args,
                                exec_res=exec_res,
                                is_admin=is_admin,
                            )
                            for post_ev in post_hook_events:
                                yield post_ev

                        tool_calls_saved.append(
                            {
                                "type": "tool_response",
                                "id": call_id,
                                "name": call_name,
                                "result": exec_res.output,
                            }
                        )
                        yield ToolResultEvent(
                            id=call_id, name=call_name, result=exec_res.output
                        )

                        for att_info in exec_res.attachments:
                            stream_offset = len(full_message)
                            assistant_attachments.append(
                                {
                                    "id": att_info.id,
                                    "filename": att_info.filename,
                                    "mime_type": att_info.mime_type,
                                    "insert_offset": stream_offset,
                                }
                            )
                            yield AttachmentEvent(
                                id=att_info.id,
                                filename=att_info.filename,
                                mime_type=att_info.mime_type,
                                is_generated=att_info.is_generated,
                                external_uri=att_info.external_uri,
                                insert_offset=stream_offset,
                                cost=att_info.cost,
                                currency=att_info.currency,
                                input_tokens=att_info.input_tokens,
                                output_tokens=att_info.output_tokens,
                                model=att_info.model,
                            )

                        tool_result_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": json.dumps(
                                    exec_res.output, ensure_ascii=False
                                ),
                            }
                        )

                    openai_messages.append(
                        {
                            "role": "assistant",
                            "content": round_text or None,
                            "tool_calls": assistant_tool_calls_payload,
                        }
                    )
                    openai_messages.extend(tool_result_messages)
            finally:
                if owns_client:
                    await client.aclose()

        except Exception as exc:  # noqa: BLE001
            yield ErrorEvent(message=str(exc))
            return

        all_sources: list[SourceItem] = [
            *attachment_sources,
            *(context.get("rag_sources") or []),
        ]
        if all_sources:
            yield SourcesEvent(items=all_sources)

        resolved_namespaced_model = (
            f"{self.provider_id}/{self._strip_provider_prefix(resolved_remote_model)}"
        )
        input_cost_usd = await self.calcul_price_usd(
            resolved_namespaced_model, input_tokens, is_input=True
        )
        output_cost_usd = await self.calcul_price_usd(
            resolved_namespaced_model, output_tokens, is_input=False
        )
        input_cost = currency_manager.auto_convert(input_cost_usd)
        output_cost = currency_manager.auto_convert(output_cost_usd) + delegated_cost

        user_msg_id: str | None = None
        assistant_msg_id: str | None = None

        if got_any_chunk and user_id is not None:
            if tool_ctx is not None and tool_ctx.conversation_id:
                conversation_id = tool_ctx.conversation_id
            user_msg = messages[-1] if messages else {}
            conversation_id, user_msg_id = await save_message(
                user_id=user_id,
                conversation_id=conversation_id,
                role=user_msg.get("role", "user"),
                model=resolved_namespaced_model,
                content=user_msg.get("content", ""),
                parts=user_msg.get("parts"),
                token_count=input_tokens,
                cost=input_cost,
                attachments=user_msg.get("attachments"),
            )

            persisted_message = full_message
            unreferenced_atts = [
                a
                for a in assistant_attachments
                if f"attachment://{a['id']}" not in persisted_message
            ]
            for att_entry in sorted(
                unreferenced_atts,
                key=lambda x: int(x.get("insert_offset") or 0),
                reverse=True,
            ):
                aid = att_entry["id"]
                label = str(
                    att_entry.get("label") or att_entry.get("filename") or "attachment"
                )
                is_img = str(att_entry.get("mime_type") or "").startswith("image/")
                tag = (
                    f"![{label}](attachment://{aid})"
                    if is_img
                    else f"[{label}](attachment://{aid})"
                )
                raw_off = int(att_entry.get("insert_offset") or 0)
                if raw_off <= 0 and persisted_message:
                    first_break = persisted_message.find("\n\n")
                    raw_off = (
                        first_break
                        if first_break != -1
                        else len(persisted_message)
                    )
                off = max(0, min(raw_off, len(persisted_message)))
                before = persisted_message[:off].rstrip()
                after = persisted_message[off:].lstrip()
                if before and after:
                    persisted_message = f"{before}\n\n{tag}\n\n{after}"
                elif before:
                    persisted_message = f"{before}\n\n{tag}"
                elif after:
                    persisted_message = f"{tag}\n\n{after}"
                else:
                    persisted_message = tag

            assistant_parts: list[dict[str, Any]] = []
            if full_thoughts:
                assistant_parts.append({"type": "thinking", "text": full_thoughts})
            assistant_parts.extend(tool_calls_saved)
            if all_sources:
                assistant_parts.append(
                    {
                        "type": "sources",
                        "items": [
                            s.model_dump(exclude_none=True) for s in all_sources
                        ],
                    }
                )
            assistant_parts.append({"type": "text", "text": persisted_message})

            _, assistant_msg_id = await save_message(
                user_id=user_id,
                conversation_id=conversation_id,
                role="assistant",
                model=resolved_namespaced_model,
                content=persisted_message,
                parts=assistant_parts,
                token_count=output_tokens,
                cost=output_cost,
                attachments=assistant_attachments or None,
            )
            await record_usage_log(
                user_id=user_id,
                conversation_id=conversation_id,
                message_id=assistant_msg_id,
                provider=self.provider_id,
                model=resolved_namespaced_model,
                operation_type="chat",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                thoughts_tokens=thoughts_tokens,
                cost_usd=round(input_cost_usd + output_cost_usd, 8),
            )
            if delegated_log_ids:
                await link_usage_logs_to_message(
                    delegated_log_ids,
                    conversation_id=conversation_id,
                    message_id=assistant_msg_id,
                )

        yield DoneEvent(
            conversation_id=conversation_id,
            user_message_id=user_msg_id,
            assistant_message_id=assistant_msg_id,
            model=resolved_namespaced_model,
            usage=StreamUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                thoughts_tokens=thoughts_tokens,
                cost=round(input_cost + output_cost, 8),
                currency=dynamic_settings.currency,
            ),
        )

    async def calcul_price_usd(
        self, model: str, token: int, is_input: bool = True
    ) -> float:
        """Compute canonical USD cost for `token` tokens on `model`."""
        remote = self._strip_provider_prefix(model)
        namespaced = f"{self.provider_id}/{remote}"
        model_data = self._models_cache.get(namespaced)
        if model_data and isinstance(model_data.get("pricing"), dict):
            pricing = model_data["pricing"]
            rate = (
                float(pricing.get("input_per_1m") or 0.0)
                if is_input
                else float(pricing.get("output_per_1m") or 0.0)
            )
        else:
            rate = (
                float(self.config.input_price_per_1m or 0.0)
                if is_input
                else float(self.config.output_price_per_1m or 0.0)
            )
        if rate <= 0.0 or token <= 0:
            return 0.0
        return round((rate / 1_000_000) * token, 8)

    async def calcul_price(
        self, model: str, token: int, is_input: bool = True
    ) -> float:
        usd = await self.calcul_price_usd(model, token, is_input=is_input)
        if usd <= 0.0:
            return 0.0
        return currency_manager.auto_convert(usd)

    @staticmethod
    def _extract_json_object_text(raw: str) -> str:
        """Strip `<think>...</think>` blocks and Markdown code fences around JSON payloads."""
        text = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL).strip()
        fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
        if fence:
            text = fence.group(1).strip()
        if not text.startswith("{"):
            first = text.find("{")
            last = text.rfind("}")
            if first != -1 and last != -1 and last > first:
                text = text[first : last + 1]
        return text

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        output_dimensionality: int = 768,
    ) -> EmbeddingResult:
        from ratatosk.providers.embeddings import normalize_vector

        cleaned = [str(t or "").strip() or " " for t in texts]
        remote_model = self._strip_provider_prefix(model) if model else ""
        if not remote_model:
            catalog = await self.list_models(force_update=False)
            for m in catalog.values():
                if "embeddings" in (m.get("tasks") or []):
                    remote_model = str(m.get("remote_id") or self._strip_provider_prefix(m["id"]))
                    break
        if not remote_model:
            raise ValueError(
                f"OpenAI-compatible provider '{self.provider_id}' exposes no embedding models."
            )

        namespaced_model = f"{self.provider_id}/{remote_model}"
        if not cleaned:
            return EmbeddingResult(
                vectors=[],
                model=namespaced_model,
                provider=self.provider_id,
                input_tokens=0,
                cost_usd=0.0,
            )

        endpoint = build_openai_endpoint(self.config.base_url, "embeddings")
        headers = _build_request_headers(
            api_key=self.config.api_key,
            extra_headers=self.config.extra_headers,
        )
        headers["Content-Type"] = "application/json"

        payload_with_dim: dict[str, Any] = {
            "model": remote_model,
            "input": cleaned,
            "dimensions": output_dimensionality,
        }
        payload_no_dim: dict[str, Any] = {
            "model": remote_model,
            "input": cleaned,
        }

        client, owns_client = self._make_client(timeout_seconds=30.0)
        try:
            resp = await client.post(endpoint, headers=headers, json=payload_with_dim)
            if resp.status_code in (400, 422):
                # Some self-hosted engines (Ollama / llama.cpp / older vLLM) reject `dimensions`
                resp = await client.post(endpoint, headers=headers, json=payload_no_dim)
            resp.raise_for_status()
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()

        raw_items = data.get("data") or []
        if isinstance(raw_items, list):
            raw_items = sorted(
                raw_items, key=lambda item: int(item.get("index", 0)) if isinstance(item, dict) else 0
            )
        vectors = [
            normalize_vector(item.get("embedding") or [])
            for item in raw_items
            if isinstance(item, dict)
        ]
        if len(vectors) != len(cleaned) or not all(vectors):
            raise RuntimeError(
                f"Provider '{self.provider_id}' returned incomplete embeddings ({len(vectors)}/{len(cleaned)})."
            )

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        in_toks = int(
            usage.get("prompt_tokens")
            or usage.get("total_tokens")
            or max(1, sum(len(t) for t in cleaned) // 4)
        )
        cost_usd = await self.calcul_price_usd(namespaced_model, in_toks, is_input=True)
        return EmbeddingResult(
            vectors=vectors,
            model=namespaced_model,
            provider=self.provider_id,
            input_tokens=in_toks,
            cost_usd=cost_usd,
        )

    async def generate_structured(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[TModel],
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
    ) -> StructuredGenerationResult[TModel]:
        remote_model = self._strip_provider_prefix(model)
        namespaced_model = f"{self.provider_id}/{remote_model}"
        schema = response_schema.model_json_schema()

        endpoint = build_openai_endpoint(self.config.base_url, "chat/completions")
        headers = _build_request_headers(
            api_key=self.config.api_key,
            extra_headers=self.config.extra_headers,
        )
        headers["Content-Type"] = "application/json"

        schema_instruction = (
            f"{system_prompt}\n\n"
            "Return ONLY a single valid JSON object matching this exact JSON Schema "
            "(no markdown fences, no commentary):\n"
            f"{json.dumps(schema, ensure_ascii=False)}"
        )

        attempts: list[dict[str, Any]] = [
            {
                "model": remote_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_output_tokens,
                "stream": False,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": response_schema.__name__,
                        "schema": schema,
                        "strict": False,
                    },
                },
            },
            {
                "model": remote_model,
                "messages": [
                    {"role": "system", "content": schema_instruction},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_output_tokens,
                "stream": False,
                "response_format": {"type": "json_object"},
            },
            {
                "model": remote_model,
                "messages": [
                    {"role": "system", "content": schema_instruction},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_output_tokens,
                "stream": False,
            },
        ]

        data: dict[str, Any] | None = None
        last_err: Exception | None = None
        client, owns_client = self._make_client(timeout_seconds=60.0)
        try:
            for idx, body in enumerate(attempts):
                try:
                    resp = await client.post(endpoint, headers=headers, json=body)
                    if resp.status_code in (400, 422) and idx < len(attempts) - 1:
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    break
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    if idx == len(attempts) - 1:
                        raise
        finally:
            if owns_client:
                await client.aclose()

        if not data:
            raise RuntimeError(
                f"Structured generation failed on '{namespaced_model}': {last_err}"
            )

        choices = data.get("choices") or []
        msg = choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
        raw_content = str(msg.get("content") or "").strip()
        if not raw_content:
            raise RuntimeError(
                f"OpenAI-compatible model '{namespaced_model}' returned empty structured content."
            )

        clean_json = self._extract_json_object_text(raw_content)
        parsed = response_schema.model_validate_json(clean_json)

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        in_toks = int(usage.get("prompt_tokens") or 0)
        out_toks = int(usage.get("completion_tokens") or 0)
        th_toks = int(
            (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        )
        in_usd = await self.calcul_price_usd(namespaced_model, in_toks, is_input=True)
        out_usd = await self.calcul_price_usd(namespaced_model, out_toks, is_input=False)
        return StructuredGenerationResult(
            parsed=parsed,
            model=namespaced_model,
            provider=self.provider_id,
            input_tokens=in_toks,
            output_tokens=out_toks,
            thoughts_tokens=th_toks,
            cost_usd=round(in_usd + out_usd, 8),
        )
