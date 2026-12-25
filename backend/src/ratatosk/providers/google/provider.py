import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from google import genai
from google.genai import types

from ratatosk.core.config import settings
from ratatosk.core.currency import currency_manager
from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.policies import resolve_user_policy_by_id
from ratatosk.providers.instant_context import InstantContext
from ratatosk.providers.model_catalog import ModelCatalogEntry, model_catalog
from ratatosk.providers.provider import (
    BaseProvider,
    EcoMode,
    EmbeddingResult,
    FullSearchMode,
    HistoryMode,
    NoSearchMode,
    SearchMode,
    StandardSearchMode,
    StructuredGenerationResult,
    TModel,
    collect_tool_result_events,
    load_message_attachments,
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
)
from ratatosk.tools import (
    DISCOVER_TOOLS_NAME,
    GENERATE_IMAGE_TOOL_NAME,
    IMAGE_GENERATION_TASK,
    DelegationModelCandidate,
    DynamicToolSession,
    ToolContext,
    ToolExecutionResult,
    apply_post_tool_hooks,
    builtin_registry,
    client_tool_broker,
    execute_mcp_tool,
    extract_grounding_sources,
    fetch_and_store_web_image,
    find_grounding_insert_offset,
    get_active_hooks,
    resolve_delegation_models,
    stream_google_delegated_image,
    stream_pre_tool_hooks,
)

logger = logging.getLogger(__name__)

GOOGLE_MODELS_CACHE_TTL_SECONDS = 900.0  # Refresh live Google models every 15 min
MAX_TOOL_ROUNDS = 5

_LEGACY_GOOGLE_PREFIXES = (
    "gemini-1.0",
    "gemini-1.5",
    "gemini-2.0",
    "aqa",
    "chat-bison",
    "text-bison",
    "embedding-001",
    "embedding-gecko",
    "imagen-2",
    "imagen-3",
)
_VERSION_RE = re.compile(r"(?:gemini|gemma|imagen|veo|lyria)-(\d+(?:\.\d+)?)")
_DATED_OR_EXP_RE = re.compile(r"(?:-exp|-00\d|-\d{2}-\d{4}|-\d{4}-\d{2}-\d{2}|-\d{8})(?:$|-)")

FULL_SEARCH_DIRECTIVE = (
    "<search_directive>\n"
    "Deep Search mode is active. Base your response on thorough web research:\n"
    "1. Formulate multiple complementary search queries to explore all facets of the topic.\n"
    "2. Inspect relevant URLs in depth using url_context.\n"
    "3. Cross-verify facts across independent sources and synthesize a comprehensive answer.\n"
    "</search_directive>"
)


def _infer_google_tasks(
    model_id: str,
    supported_actions: list[str],
    meta: ModelCatalogEntry | None,
) -> list[str]:
    low = model_id.lower()
    actions = set(supported_actions)

    if "embedContent" in actions or "embed" in low:
        return ["embeddings"]
    if (
        "imagen" in low
        or "-image" in low
        or "image-generation" in low
        or "nano-banana" in low
        or (meta is not None and meta.mode == "image_generation")
    ):
        return ["text-to-image"]
    if "veo" in low or "genie" in low:
        return ["text-to-video"]
    if "lyria" in low:
        return ["text-to-music"]
    if "-tts" in low:
        return ["text-to-speech"]
    if "transcribe" in low:
        return ["speech-to-text"]
    if "robotics" in low:
        return ["robotics"]
    if "deep-research" in low:
        return ["deep-research"]
    if "createDecision" in actions and "generateContent" not in actions:
        return ["classification"]
    if "-live" in low or ("bidiGenerateContent" in actions and "generateContent" not in actions):
        return ["realtime-multimodal"]
    if "generateContent" in actions:
        return ["text-generation"]
    if meta is not None and not actions:
        return meta.infer_tasks()
    return []


def _infer_google_category(model_id: str, tasks: list[str]) -> str:
    low = model_id.lower()
    primary = tasks[0] if tasks else "text-generation"
    task_map = {
        "embeddings": "embedding",
        "text-to-image": "image_gen",
        "text-to-video": "video",
        "text-to-music": "music",
        "text-to-speech": "tts",
        "speech-to-text": "stt",
        "realtime-multimodal": "live",
        "deep-research": "deep_research",
        "robotics": "robotics",
        "classification": "specialized",
    }
    if primary in task_map:
        return task_map[primary]
    if "computer-use" in low or "antigravity" in low:
        return "agent"
    if "gemma" in low:
        return "open_source"
    if "lite" in low or "hydrogen" in low or "helium" in low:
        return "flash_lite"
    if "flash" in low or "carbon" in low:
        return "flash"
    if "pro" in low or "ultra" in low or "neon" in low or "argon" in low:
        return "pro"
    return "general"


def _parse_version_tuple(model_id: str) -> tuple[int, ...]:
    match = _VERSION_RE.search(model_id.lower())
    if not match:
        return (0,)
    parts: list[int] = []
    for piece in match.group(1).split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts) or (0,)


def _normalize_google_model_entry(
    *,
    clean_id: str,
    display_name: str | None,
    description: str | None,
    input_token_limit: int | None,
    output_token_limit: int | None,
    supported_actions: list[str],
    thinking_flag: bool | None,
    meta: ModelCatalogEntry | None,
) -> dict[str, Any] | None:
    tasks = _infer_google_tasks(clean_id, supported_actions, meta)
    if not tasks:
        return None

    low = clean_id.lower()
    model_icon = (
        "gemma"
        if "gemma" in low
        else (
            "gemini"
            if any(k in low for k in ("gemini", "nano-banana", "imagen", "veo", "lyria"))
            else "google"
        )
    )
    desc_text = (description or "").strip()
    desc_low = desc_text.lower()
    is_legacy = low.startswith(_LEGACY_GOOGLE_PREFIXES)
    is_deprecated = (
        is_legacy
        or (meta is not None and meta.is_deprecated)
        or "deprecated" in desc_low
        or "discontinued" in desc_low
        or "shut down" in desc_low
    )
    deprecation_note: str | None = None
    if is_deprecated:
        if meta and meta.deprecation_date:
            deprecation_note = f"Deprecated ({meta.deprecation_date})"
        elif is_legacy:
            deprecation_note = "Legacy generation — slated for retirement"
        else:
            deprecation_note = "Deprecated by provider"
    category = _infer_google_category(clean_id, tasks)

    ctx_window = (
        input_token_limit
        or (meta.context_window if meta else None)
    )
    max_output = (
        output_token_limit
        or (meta.max_output_tokens if meta else None)
    )

    pricing: dict[str, float] = {}
    if meta is not None:
        if meta.input_per_1m is not None:
            pricing["input_per_1m"] = meta.input_per_1m
        if meta.output_per_1m is not None:
            pricing["output_per_1m"] = meta.output_per_1m
        if meta.cache_read_per_1m is not None:
            pricing["cache_read_per_1m"] = meta.cache_read_per_1m
        if meta.per_image_usd is not None:
            pricing["per_image_usd"] = meta.per_image_usd

    is_text = "text-generation" in tasks
    features = {
        "thinking": (
            bool(thinking_flag)
            if thinking_flag is not None
            else bool(meta.supports_reasoning)
            if meta and meta.supports_reasoning is not None
            else False
        ),
        "function_calling": (
            bool(meta.supports_tools)
            if meta and meta.supports_tools is not None
            else (is_text and "gemma" not in low)
        ),
        "structured_outputs": (
            bool(meta.supports_structured_outputs)
            if meta and meta.supports_structured_outputs is not None
            else is_text
        ),
        "caching": bool(meta.supports_caching) if meta and meta.supports_caching else False,
        "streaming": "generateContent" in supported_actions or is_text,
    }

    return {
        "id": clean_id,
        "full_id": f"models/{clean_id}",
        "display_name": (display_name or (meta.display_name if meta else None) or clean_id).strip(),
        "icon": model_icon,
        "category": category,
        "tier": "legacy" if is_legacy else "standard",
        "lifecycle_status": "deprecated" if is_deprecated else "active",
        "deprecation_note": deprecation_note,
        "is_recommended": False,
        "description": desc_text or None,
        "tasks": tasks,
        "limits": {
            "context_window": ctx_window,
            "max_output_tokens": max_output,
        },
        "context_window": ctx_window,
        "pricing": pricing,
        "features": features,
        "supported_actions": supported_actions,
        "release_date": meta.release_date if meta else None,
        "rank": 999,
    }


def _rank_and_feature_google_models(
    entries: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Assign deterministic rank & featured recommendations from live Google models."""
    cat_prio = {
        "pro": 0,
        "flash": 1,
        "flash_lite": 2,
        "general": 3,
        "open_source": 4,
        "image_gen": 5,
        "embedding": 6,
    }

    def _sort_key(e: dict[str, Any]) -> tuple[Any, ...]:
        m_id = str(e["id"]).lower()
        is_legacy = 1 if e.get("tier") == "legacy" else 0
        is_text = 0 if "text-generation" in (e.get("tasks") or []) else 1
        is_dated_or_exp = 1 if _DATED_OR_EXP_RE.search(m_id) else 0
        is_preview = 1 if "preview" in m_id else 0
        ver = tuple(-v for v in _parse_version_tuple(m_id))
        # Pad version tuple to 2 elements for safe comparison
        ver2 = (ver[0] if len(ver) > 0 else 0, ver[1] if len(ver) > 1 else 0)
        rel = str(e.get("release_date") or "")
        # Reverse release date string via tuple of negative codepoints is overkill;
        # ISO YYYY-MM-DD sorts lexically, so map year/month/day to ints when present.
        rel_num = 0
        if len(rel) >= 10 and rel[4:5] == "-" and rel[7:8] == "-":
            try:
                rel_num = -int(rel[:4] + rel[5:7] + rel[8:10])
            except ValueError:
                rel_num = 0
        return (
            is_legacy,
            is_text,
            is_dated_or_exp,
            is_preview,
            ver2,
            rel_num,
            cat_prio.get(str(e.get("category") or ""), 20),
            m_id,
        )

    ordered = sorted(entries, key=_sort_key)
    featured_roles: set[str] = set()
    catalog: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(ordered, start=1):
        entry["rank"] = idx
        cat = str(entry.get("category") or "")
        if (
            entry.get("tier") != "legacy"
            and cat in ("pro", "flash", "flash_lite", "image_gen", "embedding")
            and cat not in featured_roles
            and not _DATED_OR_EXP_RE.search(str(entry["id"]).lower())
        ):
            featured_roles.add(cat)
            entry["is_recommended"] = True
            entry["tier"] = "featured"
        catalog[entry["id"]] = entry
    return catalog


def _catalog_entries_to_google_dict(
    entries: list[ModelCatalogEntry],
) -> dict[str, dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for meta in entries:
        tasks = meta.infer_tasks()
        actions = (
            ["embedContent"]
            if "embeddings" in tasks
            else ["generateContent"]
        )
        row = _normalize_google_model_entry(
            clean_id=meta.id,
            display_name=meta.display_name,
            description=None,
            input_token_limit=meta.context_window,
            output_token_limit=meta.max_output_tokens,
            supported_actions=actions,
            thinking_flag=meta.supports_reasoning,
            meta=meta,
        )
        if row is not None:
            normalized.append(row)
    return _rank_and_feature_google_models(normalized)


def _to_google_parts(raw_parts: list[dict] | None, fallback_content: str) -> list[dict]:
    """Convert normalized Ratatosk DB parts into Google GenAI-compatible Part dicts."""
    if not raw_parts:
        return [{"text": str(fallback_content)}]

    google_parts: list[dict] = []
    for p in raw_parts:
        if not isinstance(p, dict):
            continue
        p_type = p.get("type")
        if p_type in ("thinking", "thought") or p.get("thought") is True:
            continue
        if p_type == "tool_call" and "name" in p:
            sig_b64 = p.get("thought_signature_b64")
            if sig_b64:
                google_parts.append(
                    {
                        "function_call": {
                            "name": p["name"],
                            "args": p.get("args", {}),
                        },
                        "thought_signature": base64.b64decode(sig_b64),
                    }
                )
        elif p_type == "tool_response":
            continue
        elif "function_call" in p:
            google_parts.append({"function_call": p["function_call"]})
        elif "function_response" in p:
            google_parts.append({"function_response": p["function_response"]})
        elif "inline_data" in p:
            google_parts.append({"inline_data": p["inline_data"]})
        elif "file_data" in p:
            google_parts.append({"file_data": p["file_data"]})
        elif "text" in p and p["text"] is not None:
            google_parts.append({"text": str(p["text"])})

    return google_parts or [{"text": str(fallback_content)}]


async def _build_google_attachment_parts(
    attachments: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[SourceItem]]:
    """Load local or external attachments and format them as Google GenAI parts and SourceItems."""
    loaded, sources = await load_message_attachments(attachments)
    parts: list[dict[str, Any]] = []
    for att, _filename, raw_bytes in loaded:
        if raw_bytes is not None:
            parts.append(
                {"inline_data": {"mime_type": att.mime_type, "data": raw_bytes}}
            )
        elif att.external_uri:
            parts.append(
                {
                    "file_data": {
                        "mime_type": att.mime_type,
                        "file_uri": att.external_uri,
                    }
                }
            )
    return parts, sources


class GoogleProvider(BaseProvider):
    supports_embeddings = True
    supports_structured_output = True

    def __init__(self):
        self.provider_id = "google"
        self.display_name = "Google"

        self._client = None
        self._models_cache: dict[str, dict[str, Any]] = {}
        self._models_cached_at: float = 0.0
        if self.is_available():
            self._client = genai.Client(api_key=settings.google_api_key)

    def _get_client(self) -> Any:
        if not settings.google_api_key:
            raise RuntimeError("Google API key is not configured.")
        if self._client is None:
            self._client = genai.Client(api_key=settings.google_api_key)
        return self._client

    def is_available(self) -> bool:
        return bool(settings.google_api_key)

    @property
    def _live_cache_path(self):
        return settings.cache_dir / "google_live_models.json"

    def _load_live_snapshot(self) -> dict[str, dict[str, Any]]:
        path = self._live_cache_path
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_live_snapshot(self, catalog: dict[str, dict[str, Any]]) -> None:
        try:
            path = self._live_cache_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def get_cached_models_sync(self) -> dict[str, dict[str, Any]]:
        """Return cached live Google models synchronously (or community catalog fallback)."""
        if self._models_cache:
            return self._models_cache
        snap = self._load_live_snapshot()
        if snap:
            self._models_cache = snap
            return snap
        return _catalog_entries_to_google_dict(
            model_catalog.list_provider_entries("google", allow_network=False)
        )

    async def list_models(
        self, force_update: bool = False
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Fetch real-time available models from Google API and enrich with community pricing."""
        now = time.monotonic()
        if (
            not force_update
            and self._models_cache
            and (now - self._models_cached_at) < GOOGLE_MODELS_CACHE_TTL_SECONDS
        ):
            return self._models_cache

        if not self.is_available():
            return {}

        # Refresh community pricing catalog + query Google's real-time models.list() in parallel
        async def _fetch_live_google() -> list[Any]:
            client = self._get_client()
            pager = await client.aio.models.list(config={"page_size": 100})
            items: list[Any] = []
            async for m in pager:
                items.append(m)
            return items

        _, live_result = await asyncio.gather(
            model_catalog.refresh_async(force_update=force_update),
            _fetch_live_google(),
            return_exceptions=True,
        )

        if isinstance(live_result, BaseException):
            logger.warning(
                "Live Google models.list() failed (%s); falling back to cached catalog.",
                live_result,
            )
            fallback = self.get_cached_models_sync()
            self._models_cache = fallback
            self._models_cached_at = time.monotonic()
            return fallback

        normalized: list[dict[str, Any]] = []
        for m in live_result:
            raw_name = str(getattr(m, "name", "") or "").strip()
            clean_id = raw_name.removeprefix("models/")
            if not clean_id:
                continue
            actions = [
                str(a)
                for a in (getattr(m, "supported_actions", None) or [])
                if a
            ]
            meta = model_catalog.lookup(
                clean_id, provider_hint="google", allow_network=False
            )
            row = _normalize_google_model_entry(
                clean_id=clean_id,
                display_name=getattr(m, "display_name", None),
                description=getattr(m, "description", None),
                input_token_limit=getattr(m, "input_token_limit", None),
                output_token_limit=getattr(m, "output_token_limit", None),
                supported_actions=actions,
                thinking_flag=getattr(m, "thinking", None),
                meta=meta,
            )
            if row is not None:
                normalized.append(row)

        if not normalized:
            fallback = self.get_cached_models_sync()
            self._models_cache = fallback
            self._models_cached_at = time.monotonic()
            return fallback

        catalog = _rank_and_feature_google_models(normalized)
        self._models_cache = catalog
        self._models_cached_at = time.monotonic()
        await asyncio.to_thread(self._save_live_snapshot, catalog)
        return catalog

    def _adapt_context_for_google(
        self, context: dict[str, Any], messages: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], str | None]:
        final_system_prompt = context.get("System prompts") or ""

        def _adapt_messages_for_google(raw_messages: list) -> list[dict[str, Any]]:
            nonlocal final_system_prompt
            adapted = []

            for m in raw_messages:
                if isinstance(m, dict):
                    role = m.get("role", "user")
                    content = m.get("content", "")
                    raw_parts = m.get("parts")
                else:
                    role = m.role
                    content = m.content
                    raw_parts = m.parts

                parts = _to_google_parts(raw_parts, content)

                if role == "system":
                    sys_text = content or parts[0].get("text", "")
                    final_system_prompt = (
                        f"{final_system_prompt}\n\n{sys_text}"
                        if final_system_prompt
                        else sys_text
                    )
                    continue

                adapted.append(
                    {
                        "role": "model" if role == "assistant" else role,
                        "parts": parts,
                    }
                )

            return adapted

        history = context.get("history") or []
        contents = _adapt_messages_for_google(history) + _adapt_messages_for_google(
            messages
        )

        persona_block = context.get("persona_context") or ""
        if persona_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{persona_block}"
                if final_system_prompt
                else persona_block
            )

        rules_block = context.get("rules_context") or ""
        if rules_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{rules_block}"
                if final_system_prompt
                else rules_block
            )

        command_block = context.get("command_context") or ""
        if command_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{command_block}"
                if final_system_prompt
                else command_block
            )

        skills_block = context.get("skills_context") or ""
        if skills_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{skills_block}"
                if final_system_prompt
                else skills_block
            )

        agents_block = context.get("agents_context") or ""
        if agents_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{agents_block}"
                if final_system_prompt
                else agents_block
            )

        rag_block = context.get("rag_context") or ""
        if rag_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{rag_block}"
                if final_system_prompt
                else rag_block
            )

        title = context.get("conversation title", "New Conversation")
        ai_notes = context.get("AI notes", "")
        if ai_notes or (title and title != "New Conversation"):
            conv_block = (
                "<conversation_context>\n"
                f"Conversation title: {title}\n"
                f"Summary of previous exchanges (AI Notes):\n{ai_notes or 'None'}\n"
                "</conversation_context>"
            )
            final_system_prompt = (
                f"{final_system_prompt}\n\n{conv_block}"
                if final_system_prompt
                else conv_block
            )

        instant_block = context.get("instant_context") or ""
        if instant_block:
            final_system_prompt = (
                f"{final_system_prompt}\n\n{instant_block}"
                if final_system_prompt
                else instant_block
            )

        return contents, final_system_prompt or None

    async def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        user_id: str | None = None,
        is_admin: bool = False,
        conversation_id: str | None = None,
        history_mode: HistoryMode = EcoMode(),
        search_mode: SearchMode = StandardSearchMode(),
        temperature: float = 0.7,
        enable_builtin_tools: bool = True,
        tool_discovery_mode: str = "dynamic",
        discovered_sources: list[str] | None = None,
        client_tools: list[Any] | None = None,
        unlocked_tools: list[str] | None = None,
        instant_context: InstantContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if not self.is_available():
            yield ErrorEvent(message="Google API key is not set.")
            return

        attachment_sources: list[SourceItem] = []
        web_queries: list[str] = []
        web_sources: list[dict[str, str]] = []
        seen_web_urls: set[str] = set()
        assistant_attachments: list[dict[str, str]] = []
        delegated_log_ids: list[str] = []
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
            models_catalog = await self.list_models()
            model_entry = (
                models_catalog.get(model, {})
                if isinstance(models_catalog, dict)
                else {}
            )
            active_tasks = list(
                model_entry.get("tasks") or ["text-generation"]
            )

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
            effective_cmd_text = context.get("effective_user_text")
            enriched_messages: list[dict[str, Any]] = []
            for idx, msg in enumerate(messages):
                msg_copy = dict(msg)
                if (
                    idx == latest_user_idx
                    and isinstance(effective_cmd_text, str)
                    and effective_cmd_text
                ):
                    msg_copy["content"] = effective_cmd_text
                    if "parts" in msg_copy and isinstance(msg_copy["parts"], list):
                        msg_copy["parts"] = [
                            {"text": effective_cmd_text}
                            if isinstance(p, dict) and "text" in p
                            else p
                            for p in msg_copy["parts"]
                        ]
                att_parts, msg_att_sources = await _build_google_attachment_parts(
                    msg_copy.get("attachments")
                )
                attachment_sources.extend(msg_att_sources)
                if att_parts:
                    base_parts = list(msg_copy.get("parts") or [])
                    if not base_parts and msg_copy.get("content"):
                        base_parts.append({"text": str(msg_copy["content"])})
                    msg_copy["parts"] = base_parts + att_parts
                enriched_messages.append(msg_copy)

            contents, final_system_prompt = self._adapt_context_for_google(
                context, enriched_messages
            )

            user_policy = await resolve_user_policy_by_id(user_id, is_admin=is_admin)
            allow_web_search = bool(user_policy.get("capabilities.web_search"))
            allow_image_gen = bool(user_policy.get("capabilities.generate_image"))

            if not allow_web_search:
                search_mode = NoSearchMode()

            if isinstance(search_mode, FullSearchMode):
                final_system_prompt = (
                    f"{final_system_prompt}\n\n{FULL_SEARCH_DIRECTIVE}"
                    if final_system_prompt
                    else FULL_SEARCH_DIRECTIVE
                )

            server_side_tools_cfg: list[dict[str, Any]] = []
            image_candidates: list[DelegationModelCandidate] = []
            is_gemma = (
                model.lower().startswith("gemma")
                or model_entry.get("family") == "gemma"
            )
            supports_fn_calling = bool(
                model_entry.get("features", {}).get("function_calling", True)
            )
            has_server_side_tools = not isinstance(search_mode, NoSearchMode)

            if has_server_side_tools:
                server_side_tools_cfg.append({"google_search": {}})
                if not is_gemma:
                    server_side_tools_cfg.append({"url_context": {}})

            if enable_builtin_tools and supports_fn_calling and allow_image_gen:
                image_candidates = resolve_delegation_models(
                    task=IMAGE_GENERATION_TASK,
                    active_model=model,
                    active_provider_id=self.provider_id,
                    provider_catalogs={self.provider_id: models_catalog},
                )

            effective_discovery_mode = (
                "eager" if tool_discovery_mode == "eager" else "dynamic"
            )
            tool_session = DynamicToolSession(
                user_id=user_id,
                is_admin=is_admin,
                enable_builtin_tools=enable_builtin_tools and supports_fn_calling,
                unlocked_tools=unlocked_tools,
                policy=user_policy,
                mode=effective_discovery_mode,
                client_tools=list(client_tools or []),
                image_candidates=image_candidates,
                initial_discovered_sources=list(discovered_sources or []),
            )
            await tool_session.initialize()

            full_thoughts = ""
            full_message = ""
            tool_calls_saved: list[dict[str, Any]] = []
            last_chunk = None
            input_tokens = 0
            candidates_tokens = 0
            thoughts_tokens = 0
            delegated_cost = 0.0
            active_hooks = await get_active_hooks(user_id)
            tool_ctx = ToolContext(
                user_id=user_id,
                conversation_id=conversation_id,
                is_admin=is_admin,
                pending_messages=list(messages),
            )

            for _round in range(MAX_TOOL_ROUNDS):
                config: dict[str, Any] = {
                    "temperature": temperature,
                    "automatic_function_calling": {"disable": True},
                }
                if final_system_prompt:
                    config["system_instruction"] = final_system_prompt

                round_tools_cfg = list(server_side_tools_cfg)
                fn_declarations = tool_session.get_google_declarations()
                if fn_declarations:
                    round_tools_cfg.append({"function_declarations": fn_declarations})
                if round_tools_cfg:
                    config["tools"] = round_tools_cfg
                if has_server_side_tools and fn_declarations:
                    config["tool_config"] = {
                        "include_server_side_tool_invocations": True
                    }

                response = await self._client.aio.models.generate_content_stream(
                    model=model,
                    contents=contents,
                    config=config,
                )

                pending_builtin_calls: list[
                    tuple[str | None, str, dict[str, Any], Any]
                ] = []
                round_last_chunk = None

                async for chunk in response:
                    last_chunk = chunk
                    round_last_chunk = chunk
                    candidates = getattr(chunk, "candidates", None) or []
                    first_cand = candidates[0] if candidates else None
                    parts = (
                        getattr(first_cand.content, "parts", None)
                        if first_cand and getattr(first_cand, "content", None)
                        else None
                    )

                    grounding = (
                        getattr(first_cand, "grounding_metadata", None)
                        if first_cand
                        else None
                    )
                    if grounding is not None:
                        c_queries, c_sources = extract_grounding_sources(grounding)
                        for q in c_queries:
                            if q not in web_queries:
                                web_queries.append(q)
                        for src in c_sources:
                            if src["url"] not in seen_web_urls:
                                seen_web_urls.add(src["url"])
                                web_sources.append(src)

                    if parts:
                        for part in parts:
                            is_thought = getattr(part, "thought", False) is True
                            part_text = getattr(part, "text", None)
                            fn_call = getattr(part, "function_call", None)

                            if is_thought and part_text:
                                full_thoughts += part_text
                                yield ThinkingEvent(delta=part_text)
                            elif fn_call is not None:
                                call_id = getattr(fn_call, "id", None)
                                call_name = getattr(fn_call, "name", "")
                                call_args = dict(getattr(fn_call, "args", None) or {})
                                thought_sig = getattr(
                                    part, "thought_signature", None
                                )
                                sig_b64: str | None = None
                                if isinstance(thought_sig, bytes):
                                    sig_b64 = base64.b64encode(thought_sig).decode(
                                        "ascii"
                                    )
                                elif isinstance(thought_sig, str):
                                    sig_b64 = thought_sig

                                saved_call: dict[str, Any] = {
                                    "type": "tool_call",
                                    "id": call_id,
                                    "name": call_name,
                                    "args": call_args,
                                }
                                if sig_b64:
                                    saved_call["thought_signature_b64"] = sig_b64
                                tool_calls_saved.append(saved_call)

                                yield ToolCallEvent(
                                    id=call_id, name=call_name, args=call_args
                                )
                                if await tool_session.can_execute(call_name):
                                    pending_builtin_calls.append(
                                        (
                                            call_id,
                                            call_name,
                                            call_args,
                                            thought_sig,
                                        )
                                    )
                            elif part_text:
                                full_message += part_text
                                yield TextEvent(delta=part_text)
                    elif getattr(chunk, "text", None):
                        full_message += chunk.text
                        yield TextEvent(delta=chunk.text)

                round_usage = (
                    getattr(round_last_chunk, "usage_metadata", None)
                    if round_last_chunk
                    else None
                )
                if round_usage:
                    input_tokens += round_usage.prompt_token_count or 0
                    candidates_tokens += round_usage.candidates_token_count or 0
                    thoughts_tokens += round_usage.thoughts_token_count or 0

                if not pending_builtin_calls:
                    break

                model_call_parts: list[dict[str, Any]] = []
                tool_response_parts: list[dict[str, Any]] = []

                for (
                    call_id,
                    call_name,
                    call_args,
                    thought_sig,
                ) in pending_builtin_calls:
                    call_part: dict[str, Any] = {
                        "function_call": {"name": call_name, "args": call_args}
                    }
                    if thought_sig is not None:
                        call_part["thought_signature"] = thought_sig
                    model_call_parts.append(call_part)

                    blocked_res: ToolExecutionResult | None = None
                    async for hook_item in stream_pre_tool_hooks(
                        active_hooks,
                        tool_name=call_name,
                        tool_call_id=call_id,
                        args=call_args,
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
                        if call_name == DISCOVER_TOOLS_NAME:
                            exec_res = await tool_session.handle_discover_tools(
                                call_args
                            )
                        elif call_name in tool_session.client_tools_by_name:
                            ct_spec = tool_session.client_tools_by_name[call_name]
                            req_ev, pending_inv = client_tool_broker.create_invocation(
                                tool_name=call_name,
                                command_id=ct_spec.command_id,
                                args=call_args,
                                user_id=user_id,
                                conversation_id=conversation_id,
                            )
                            yield req_ev
                            exec_res = await client_tool_broker.wait_for_result(
                                pending_inv
                            )
                        elif (
                            call_name == GENERATE_IMAGE_TOOL_NAME
                            and tool_session.allow_image_gen
                            and image_candidates
                        ):
                            exec_res = ToolExecutionResult(
                                output={"error": "Image generation returned no result."}
                            )
                            async for item in stream_google_delegated_image(
                                client=self._client,
                                candidates=image_candidates,
                                args=call_args,
                                ctx=tool_ctx,
                                step_delay_seconds=0.28,
                            ):
                                if isinstance(item, ImageProgressEvent):
                                    yield item
                                else:
                                    exec_res = item
                            del_log_id = exec_res.output.get("usage_log_id")
                            if isinstance(del_log_id, str) and del_log_id:
                                delegated_log_ids.append(del_log_id)
                            del_usage = exec_res.output.get("usage")
                            del_model = exec_res.output.get("delegated_model")
                            if isinstance(del_usage, dict) and isinstance(del_model, str):
                                d_in = int(del_usage.get("input_tokens") or 0)
                                d_out = int(del_usage.get("output_tokens") or 0) + int(
                                    del_usage.get("thoughts_tokens") or 0
                                )
                                delegated_cost += await self.calcul_price(
                                    del_model, d_in, is_input=True
                                )
                                delegated_cost += await self.calcul_price(
                                    del_model, d_out, is_input=False
                                )
                        elif (
                            mcp_binding := await tool_session.resolve_mcp_binding(
                                call_name
                            )
                        ) is not None:
                            exec_res = await execute_mcp_tool(
                                mcp_binding, call_args, tool_ctx
                            )
                        else:
                            exec_res = await builtin_registry.execute(
                                call_name, call_args, tool_ctx
                            )

                        exec_res, post_hook_events = apply_post_tool_hooks(
                            active_hooks,
                            tool_name=call_name,
                            tool_call_id=call_id,
                            args=call_args,
                            exec_res=exec_res,
                            is_admin=is_admin,
                        )
                        for post_ev in post_hook_events:
                            yield post_ev
                    for ev in collect_tool_result_events(
                        call_id=call_id,
                        call_name=call_name,
                        exec_res=exec_res,
                        stream_offset=len(full_message),
                        tool_calls_saved=tool_calls_saved,
                        assistant_attachments=assistant_attachments,
                    ):
                        yield ev

                    tool_response_parts.append(
                        {
                            "function_response": {
                                "name": call_name,
                                "response": exec_res.output,
                            }
                        }
                    )

                contents.append({"role": "model", "parts": model_call_parts})
                contents.append({"role": "user", "parts": tool_response_parts})

        except Exception as exc:  # noqa: BLE001
            yield ErrorEvent(message=str(exc))
            return

        if web_sources and not isinstance(search_mode, NoSearchMode):
            max_images = 2 if isinstance(search_mode, FullSearchMode) else 1
            candidate_web_sources = web_sources[:3]
            tasks = [
                fetch_and_store_web_image(
                    src["url"],
                    user_id=user_id,
                    title=src["title"],
                    source_page_url=src["url"],
                )
                for src in candidate_web_sources
            ]
            fetched_atts = await asyncio.gather(*tasks)
            kept = 0
            for src, att in zip(candidate_web_sources, fetched_atts):
                if att is not None:
                    kept += 1
                    ext = (
                        att.mime_type.split("/", 1)[-1].split("+", 1)[0]
                        if "/" in att.mime_type
                        else "png"
                    )
                    fname = f"web_image_{kept}.{ext}"
                    offset = find_grounding_insert_offset(
                        full_message, src, slot_index=kept - 1
                    )
                    assistant_attachments.append(
                        {
                            "id": att.id,
                            "filename": fname,
                            "mime_type": att.mime_type,
                            "insert_offset": offset,
                            "label": src.get("title") or fname,
                        }
                    )
                    yield AttachmentEvent(
                        id=att.id,
                        filename=fname,
                        mime_type=att.mime_type,
                        is_generated=False,
                        external_uri=att.external_uri,
                        insert_offset=offset,
                    )
                    if kept >= max_images:
                        break

        source_items: list[SourceItem] = [
            *attachment_sources,
            *(context.get("rag_sources") or []),
        ]
        for src in web_sources:
            source_items.append(
                SourceItem(
                    kind="web",
                    title=src["title"],
                    url=src["url"],
                    queries=web_queries,
                )
            )
        if source_items:
            yield SourcesEvent(items=source_items)

        resolved_model = (
            getattr(last_chunk, "model_version", None) or model
            if last_chunk is not None
            else model
        )
        total_output_tokens = candidates_tokens + thoughts_tokens

        pricing_model = resolved_model
        if isinstance(models_catalog, dict) and pricing_model not in models_catalog:
            pricing_model = model

        input_cost = await self.calcul_price(pricing_model, input_tokens, is_input=True)
        output_cost = (
            await self.calcul_price(
                pricing_model, total_output_tokens, is_input=False
            )
            + delegated_cost
        )

        user_msg_id: str | None = None
        assistant_msg_id: str | None = None

        if last_chunk is not None and user_id is not None:
            if tool_ctx is not None and tool_ctx.conversation_id:
                conversation_id = tool_ctx.conversation_id
            conversation_id, user_msg_id, assistant_msg_id = (
                await self._persist_chat_turn(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    messages=messages,
                    resolved_model=resolved_model,
                    pricing_model=pricing_model,
                    full_message=full_message,
                    full_thoughts=full_thoughts,
                    tool_calls_saved=tool_calls_saved,
                    source_items=source_items,
                    assistant_attachments=assistant_attachments,
                    input_tokens=input_tokens,
                    output_tokens=candidates_tokens,
                    thoughts_tokens=thoughts_tokens,
                    assistant_token_count=total_output_tokens,
                    input_cost=input_cost,
                    output_cost=output_cost,
                    delegated_log_ids=delegated_log_ids,
                )
            )

        yield DoneEvent(
            conversation_id=conversation_id,
            user_message_id=user_msg_id,
            assistant_message_id=assistant_msg_id,
            model=resolved_model,
            usage=StreamUsage(
                input_tokens=input_tokens,
                output_tokens=candidates_tokens,
                thoughts_tokens=thoughts_tokens,
                cost=round(input_cost + output_cost, 8),
                currency=dynamic_settings.currency,
            ),
        )

    async def calcul_price(
        self, model: str, token: int, is_input: bool = True
    ) -> float:
        models_catalog = await self.list_models()
        model_data = (
            models_catalog.get(model)
            if isinstance(models_catalog, dict)
            else next((m for m in models_catalog if m.get("id") == model), None)
        )
        rate = 0.0
        if model_data and isinstance(model_data.get("pricing"), dict):
            pricing = model_data["pricing"]
            rate = float(
                (pricing.get("input_per_1m") or 0.0)
                if is_input
                else (pricing.get("output_per_1m") or 0.0)
            )
        if rate <= 0.0:
            in_rate, out_rate = model_catalog.lookup_pricing_usd_per_1m("google", model)
            rate = in_rate if is_input else out_rate
        if rate <= 0.0:
            return 0.0

        total_cost = (rate / 1_000_000) * token
        return currency_manager.auto_convert(total_cost)

    def _list_google_embedding_candidates(self) -> list[str]:
        fallback = ("gemini-embedding-001", "gemini-embedding-2")
        try:
            raw_models = self.get_cached_models_sync()
            entries = [v for v in raw_models.values() if isinstance(v, dict)]
            all_ids = {str(e.get("id") or "") for e in entries}
            candidates: list[tuple[int, int, str]] = []
            for entry in entries:
                m_id = str(entry.get("id") or "").strip()
                if not m_id or "embeddings" not in (entry.get("tasks") or []):
                    continue
                if m_id.endswith("-preview") and m_id.removesuffix("-preview") in all_ids:
                    continue
                rec_prio = 0 if entry.get("is_recommended") else 1
                rank = int(entry.get("rank", 999))
                candidates.append((rec_prio, rank, m_id))
            candidates.sort()
            ordered = [m_id for _, _, m_id in candidates]
            for fb in fallback:
                if fb not in ordered:
                    ordered.append(fb)
            return ordered
        except Exception:  # noqa: BLE001
            return list(fallback)

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        output_dimensionality: int = 768,
        client: Any = None,
    ) -> EmbeddingResult:
        from ratatosk.providers.embeddings import normalize_vector

        cleaned = [str(t or "").strip() or " " for t in texts]
        active_client = client if client is not None else self._get_client()
        candidates = (
            [model.removeprefix("google/")]
            if model
            else await asyncio.to_thread(self._list_google_embedding_candidates)
        )
        if not cleaned:
            return EmbeddingResult(
                vectors=[],
                model=candidates[0] if candidates else "gemini-embedding-2",
                provider=self.provider_id,
                input_tokens=0,
            )

        last_err: Exception | None = None
        for model_id in candidates:
            try:
                content_items = [
                    types.Content(parts=[types.Part.from_text(text=t)])
                    for t in cleaned
                ]
                response = await active_client.aio.models.embed_content(
                    model=model_id,
                    contents=content_items,
                    config=types.EmbedContentConfig(
                        output_dimensionality=output_dimensionality
                    ),
                )
                raw_embeddings = getattr(response, "embeddings", None) or []
                vectors = [
                    normalize_vector(getattr(emb, "values", None) or [])
                    for emb in raw_embeddings
                ]
                if len(vectors) == len(cleaned) and all(vectors):
                    meta = getattr(response, "metadata", None)
                    billable_chars = (
                        getattr(meta, "billable_character_count", None)
                        if meta
                        else None
                    )
                    est_tokens = (
                        max(1, int(billable_chars) // 4)
                        if billable_chars
                        else max(1, sum(len(t) for t in cleaned) // 4)
                    )
                    return EmbeddingResult(
                        vectors=vectors,
                        model=model_id,
                        provider=self.provider_id,
                        input_tokens=est_tokens,
                    )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
        raise RuntimeError(f"Google embedding failed: {last_err}")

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
        active_client = self._get_client()
        clean_model = model.removeprefix("google/")
        schema = response_schema.model_json_schema()
        response = await active_client.aio.models.generate_content(
            model=clean_model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                response_mime_type="application/json",
                response_json_schema=schema,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=True
                ),
            ),
        )
        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise RuntimeError(
                f"Google model '{clean_model}' returned empty structured response."
            )
        parsed = response_schema.model_validate_json(raw_text)
        usage = getattr(response, "usage_metadata", None)
        in_toks = int(getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
        out_toks = (
            int(getattr(usage, "candidates_token_count", 0) or 0) if usage else 0
        )
        th_toks = int(getattr(usage, "thoughts_token_count", 0) or 0) if usage else 0
        resolved_model = str(getattr(response, "model_version", None) or clean_model)
        return StructuredGenerationResult(
            parsed=parsed,
            model=resolved_model,
            provider=self.provider_id,
            input_tokens=in_toks,
            output_tokens=out_toks,
            thoughts_tokens=th_toks,
        )
