import asyncio
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.idle_worker import idle_worker
from ratatosk.db.models import Conversation, Message, Persona
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import convert_usd_to_active_currency, record_usage_log
from ratatosk.providers.embeddings import (
    cosine_similarity,
    embed_texts,
    search_similar_facets,
)

logger = logging.getLogger(__name__)

CONVERSATION_INSPECT_TASK = "conversation_inspect_fifo"
DUPLICATE_TITLE_SIMILARITY_THRESHOLD = 0.90
CATALOG_TOP_K = 25
CATALOG_MIN_SCORE = 0.22
MAX_CORE_FACETS = 4

FALLBACK_INSPECTOR_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
)
DEPRECATED_PREFIXES = ("gemini-2.5-", "gemini-2.0-", "gemini-1.5-")


class PersonaOperation(BaseModel):
    action: Literal["create", "update", "delete"]
    facet_id: str | None = Field(
        default=None,
        description="Existing facet ID from the provided catalog (required for 'update' and 'delete').",
    )
    title: str | None = Field(
        default=None,
        description="Normalized semantic topic title '<Domain> — <Specific Aspect>' (required for 'create', optional for 'update').",
    )
    is_core: bool = Field(
        default=False,
        description="True ONLY for universal cross-topic identity, preferred language/tone, or global profile (max 3-4 facets). False for topic-specific tastes and facts.",
    )
    items: list[str] = Field(
        default_factory=list,
        description="Complete updated list of concise atomic facts under this facet (for 'create' and 'update').",
    )


class ConversationInspectionOutput(BaseModel):
    suggested_title: str | None = Field(
        default=None,
        description="Concise 2-6 word conversation title in the user's language when title_auto is true, or null otherwise.",
    )
    updated_ai_notes: str = Field(
        default="",
        description="Concise rolling scratchpad summarizing key goals, context, decisions, and open threads of this conversation.",
    )
    persona_operations: list[PersonaOperation] = Field(
        default_factory=list,
        description="Durable personal profile/preference updates extracted from the new messages.",
    )


EmbedFn = Callable[[Sequence[str]], Awaitable[tuple[list[list[float]], str]]]
LLMInspectorResult = (
    ConversationInspectionOutput
    | tuple[ConversationInspectionOutput, str, int, int, int]
)
LLMInspectorRunner = Callable[[str, str], Awaitable[LLMInspectorResult]]

INSPECTOR_SYSTEM_PROMPT = """You are Ratatosk's background conversation inspector.
In a SINGLE pass over the incremental conversation turns, produce:
1. `suggested_title`: If `title_auto` is true, propose a clear, concise title (2 to 6 words, no surrounding quotes, matching the user's language). If the existing title is already accurate or `title_auto` is false, return null.
2. `updated_ai_notes`: Merge `previous_ai_notes` with the new turns into a compact, factual rolling summary of this conversation (user goal, key decisions, constraints, unresolved items). Keep under 1200 characters.
3. `persona_operations`: Maintain the user's long-term Persona ONLY when durable personal facts, preferences, dislikes, skills, hardware/software setup, or recurring constraints appear:
   - REUSE FIRST: Check `existing_persona_catalog`. If an existing facet covers the topic, emit `action="update"` with its exact `facet_id` and the full merged `items` list.
   - CREATE WHEN NEW: Only emit `action="create"` if no existing facet matches. Format `title` as `<Domain> — <Specific Aspect>` in the user's language (e.g., `Cinéma — Films préférés`, `Cinéma — Films détestés`, `Dev — Stack & Outils`, `Cuisine — Allergies`).
   - STRICT `is_core` BUDGET: Set `is_core=true` ONLY for universal cross-topic identity, communication tone/language, or core profile. Set `is_core=false` for all domain-specific tastes, hobbies, media, or project facts.
   - CLEANUP: If the user explicitly retracts a preference or asks to forget something, update `items` to remove it, or emit `action="delete"` with `facet_id` if the entire facet becomes empty/obsolete.
   - Ignore transient one-off questions that reveal nothing durable about the user."""


def _dedup_clean_items(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in items:
        val = str(raw or "").strip()
        if not val:
            continue
        key = val.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(val)
    return cleaned


def _merge_items(existing: Sequence[str], incoming: Sequence[str]) -> list[str]:
    return _dedup_clean_items([*(existing or []), *(incoming or [])])


def list_eligible_inspector_models() -> list[dict[str, Any]]:
    """Return structured-output text-generation models sorted: cheapest PAID (> 0) first, free (0) after."""
    try:
        from ratatosk.providers.google.provider import get_google_models_registry

        registry = get_google_models_registry(force_update=False)
        raw_models = registry.get("models", {}) if isinstance(registry, dict) else {}
        if not isinstance(raw_models, dict) or not raw_models:
            return [
                {
                    "id": m_id,
                    "display_name": m_id,
                    "provider": "google",
                    "input_price_per_1m": None,
                    "output_price_per_1m": None,
                    "is_free": False,
                }
                for m_id in FALLBACK_INSPECTOR_MODELS
            ]

        all_ids = {
            str(e.get("id") or "")
            for e in raw_models.values()
            if isinstance(e, dict)
        }
        sortable: list[tuple[int, float, int, int, str, dict[str, Any]]] = []
        for entry in raw_models.values():
            if not isinstance(entry, dict):
                continue
            m_id = str(entry.get("id") or "").strip()
            if not m_id or m_id.startswith(DEPRECATED_PREFIXES):
                continue
            if entry.get("tier") in ("legacy", "specialized"):
                continue
            tasks = entry.get("tasks") or []
            if "text-generation" not in tasks:
                continue
            if not entry.get("features", {}).get("structured_outputs", True):
                continue
            # Skip -preview duplicates and -latest rolling aliases when canonical models exist
            if m_id.endswith("-preview") and m_id.removesuffix("-preview") in all_ids:
                continue
            if m_id.endswith("-latest"):
                continue

            pricing = entry.get("pricing") or {}
            in_p = pricing.get("input_per_1m")
            out_p = pricing.get("output_per_1m")
            if in_p is None and out_p is None:
                continue
            f_in = float(in_p or 0.0)
            f_out = float(out_p or 0.0)
            combined_cost = round(f_in + f_out, 6)
            is_free = combined_cost <= 0.0

            # Group 0: paid models (cheapest first); Group 1: free models (not favored by default)
            price_group = 1 if is_free else 0
            rec_prio = 0 if entry.get("is_recommended") else 1
            rank = int(entry.get("rank", 999))
            info = {
                "id": m_id,
                "display_name": str(entry.get("display_name") or m_id),
                "provider": "google",
                "input_price_per_1m": f_in,
                "output_price_per_1m": f_out,
                "is_free": is_free,
            }
            sortable.append((price_group, combined_cost, rec_prio, rank, m_id, info))

        sortable.sort(key=lambda item: item[:5])
        return [item[5] for item in sortable]
    except Exception:  # noqa: BLE001
        return [
            {
                "id": m_id,
                "display_name": m_id,
                "provider": "google",
                "input_price_per_1m": None,
                "output_price_per_1m": None,
                "is_free": False,
            }
            for m_id in FALLBACK_INSPECTOR_MODELS
        ]


def get_default_cheapest_inspector_models(limit: int = 3) -> list[str]:
    """Return the default 3 cheapest paid models across active providers."""
    eligible = list_eligible_inspector_models()
    paid = [m["id"] for m in eligible if not m.get("is_free")]
    if len(paid) >= limit:
        return paid[:limit]
    combined = list(paid)
    for m in eligible:
        if m["id"] not in combined:
            combined.append(m["id"])
        if len(combined) >= limit:
            break
    return combined or list(FALLBACK_INSPECTOR_MODELS[:limit])


def resolve_inspector_model_candidates() -> list[str]:
    """Resolve ordered inspector model candidates: admin's 3-model choice first, then cheapest paid defaults."""
    configured = list(dynamic_settings.inspector_models)
    defaults = get_default_cheapest_inspector_models(limit=3)
    ordered: list[str] = []
    for m_id in [*configured, *defaults, *FALLBACK_INSPECTOR_MODELS]:
        if m_id and m_id not in ordered:
            ordered.append(m_id)
    return ordered


async def _default_llm_inspector_runner(
    system_prompt: str,
    user_payload: str,
) -> tuple[ConversationInspectionOutput, str, int, int, int]:
    if not settings.google_api_key:
        raise RuntimeError("Google API key is not configured for conversation inspection.")

    client = genai.Client(api_key=settings.google_api_key)
    candidates = await asyncio.to_thread(resolve_inspector_model_candidates)
    schema = ConversationInspectionOutput.model_json_schema()
    last_err: Exception | None = None

    for model_id in candidates:
        try:
            response = await client.aio.models.generate_content(
                model=model_id,
                contents=user_payload,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                    max_output_tokens=1024,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                ),
            )
            raw_text = (getattr(response, "text", None) or "").strip()
            if raw_text:
                parsed = ConversationInspectionOutput.model_validate_json(raw_text)
                usage = getattr(response, "usage_metadata", None)
                in_toks = int(getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
                out_toks = int(getattr(usage, "candidates_token_count", 0) or 0) if usage else 0
                th_toks = int(getattr(usage, "thoughts_token_count", 0) or 0) if usage else 0
                resolved_model = str(getattr(response, "model_version", None) or model_id)
                return parsed, resolved_model, in_toks, out_toks, th_toks
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue

    raise RuntimeError(f"All inspector models failed: {last_err}")


async def _select_catalog_via_vector_search(
    all_facets: Sequence[Persona],
    new_turns_text: str,
    embed_fn: EmbedFn,
) -> list[dict[str, Any]]:
    """Build the existing Persona catalog for the LLM using core facets + vector search."""
    core_facets = [f for f in all_facets if f.is_core]
    non_core = [f for f in all_facets if not f.is_core]

    selected_non_core: list[Persona] = []
    if non_core:
        with_emb = [f for f in non_core if f.embedding]
        without_emb = [f for f in non_core if not f.embedding]

        if with_emb and new_turns_text.strip():
            try:
                vecs, _ = await embed_fn([new_turns_text[:3000]])
                if vecs:
                    ranked = search_similar_facets(
                        vecs[0],
                        with_emb,
                        top_k=CATALOG_TOP_K,
                        min_score=CATALOG_MIN_SCORE,
                    )
                    selected_non_core = [f for f, _ in ranked]
            except Exception:
                logger.debug(
                    "Vector catalog lookup fell back to direct facet listing",
                    exc_info=True,
                )
                selected_non_core = list(with_emb[:CATALOG_TOP_K])
        else:
            selected_non_core = list(with_emb[:CATALOG_TOP_K])

        seen_ids = {f.id for f in selected_non_core}
        for f in without_emb[:10]:
            if f.id not in seen_ids:
                selected_non_core.append(f)

    catalog: list[dict[str, Any]] = []
    for facet in [*core_facets, *selected_non_core]:
        catalog.append(
            {
                "id": facet.id,
                "title": facet.title,
                "is_core": facet.is_core,
                "items": list(facet.items or []),
            }
        )
    return catalog


async def inspect_conversation_by_id(
    conversation_id: str,
    *,
    user_id: str | None = None,
    extra_messages: Sequence[dict[str, Any]] | None = None,
    force: bool = False,
    llm_runner: LLMInspectorRunner | None = None,
    embed_fn: EmbedFn | None = None,
) -> dict[str, Any]:
    """Single-pass incremental inspection updating title, AI notes, Persona facets, and watermark."""
    active_llm = llm_runner or _default_llm_inspector_runner

    async with async_session_maker() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            return {"status": "error", "error": "Conversation not found"}
        if user_id is not None and conv.user_id != user_id:
            return {"status": "error", "error": "Permission denied"}

        db_messages = list(
            (
                await session.execute(
                    select(Message)
                    .where(
                        Message.conversation_id == conv.id,
                        Message.created_at > conv.analyzed_at,
                    )
                    .order_by(Message.created_at.asc(), Message.id.asc())
                )
            )
            .scalars()
            .all()
        )

        turns_for_prompt: list[dict[str, str]] = [
            {"role": m.role, "content": m.content}
            for m in db_messages
            if (m.content or "").strip()
        ]
        for extra in extra_messages or ():
            if isinstance(extra, dict):
                e_content = str(extra.get("content") or "").strip()
                if e_content:
                    turns_for_prompt.append(
                        {
                            "role": str(extra.get("role") or "user"),
                            "content": e_content,
                        }
                    )

        if not turns_for_prompt and not force:
            return {
                "status": "up_to_date",
                "conversation_id": conv.id,
                "title": conv.title,
                "ai_notes": conv.ai_notes or "",
                "persona_changes": {"created": 0, "updated": 0, "deleted": 0},
            }

        all_user_facets = list(
            (
                await session.execute(
                    select(Persona)
                    .where(Persona.user_id == conv.user_id)
                    .order_by(Persona.is_core.desc(), Persona.title.asc())
                )
            )
            .scalars()
            .all()
        )

        target_user_id = conv.user_id
        current_title = conv.title
        title_auto = bool(conv.title_auto)
        prev_ai_notes = conv.ai_notes or ""
        last_db_msg_ts = db_messages[-1].created_at if db_messages else None

    async def _tracked_embed(texts: Sequence[str]) -> tuple[list[list[float]], str]:
        return await embed_texts(
            texts,
            user_id=target_user_id,
            conversation_id=conversation_id,
        )

    active_embed: EmbedFn = embed_fn or _tracked_embed

    new_turns_text = "\n".join(
        f"{t['role']}: {t['content']}" for t in turns_for_prompt
    )
    catalog = await _select_catalog_via_vector_search(
        all_user_facets, new_turns_text, active_embed
    )

    payload_str = json.dumps(
        {
            "conversation_title": current_title,
            "title_auto": title_auto,
            "previous_ai_notes": prev_ai_notes,
            "existing_persona_catalog": catalog,
            "new_messages": turns_for_prompt,
        },
        ensure_ascii=False,
    )

    raw_llm_res = await active_llm(INSPECTOR_SYSTEM_PROMPT, payload_str)
    inspector_model = "custom"
    inspection_cost_converted = 0.0
    inspection_currency = dynamic_settings.currency
    if isinstance(raw_llm_res, tuple):
        inspection, inspector_model, in_toks, out_toks, th_toks = raw_llm_res
        usage_entry = await record_usage_log(
            user_id=target_user_id,
            conversation_id=conversation_id,
            provider="google",
            model=inspector_model,
            operation_type="inspect_worker",
            input_tokens=in_toks,
            output_tokens=out_toks,
            thoughts_tokens=th_toks,
        )
        if usage_entry is not None:
            inspection_cost_converted, inspection_currency = (
                convert_usd_to_active_currency(usage_entry.cost_usd)
            )
    else:
        inspection = raw_llm_res

    counts = {"created": 0, "updated": 0, "deleted": 0}

    async with async_session_maker() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            return {"status": "error", "error": "Conversation no longer exists"}

        if conv.title_auto and inspection.suggested_title:
            clean_suggested = inspection.suggested_title.strip().strip("\"'")
            if clean_suggested:
                conv.title = clean_suggested[:255]

        clean_notes = inspection.updated_ai_notes.strip()
        if clean_notes:
            conv.ai_notes = clean_notes

        facets_rows = list(
            (
                await session.execute(
                    select(Persona).where(Persona.user_id == target_user_id)
                )
            )
            .scalars()
            .all()
        )
        by_id: dict[str, Persona] = {f.id: f for f in facets_rows}
        by_title_lower: dict[str, Persona] = {
            f.title.strip().casefold(): f for f in facets_rows
        }
        core_count = sum(1 for f in facets_rows if f.is_core)

        for op in inspection.persona_operations:
            if op.action == "delete":
                target = by_id.get(op.facet_id or "")
                if target is not None:
                    if target.is_core:
                        core_count = max(0, core_count - 1)
                    by_id.pop(target.id, None)
                    by_title_lower.pop(target.title.strip().casefold(), None)
                    await session.delete(target)
                    counts["deleted"] += 1
                continue

            if op.action == "update":
                target = by_id.get(op.facet_id or "")
                if target is None and op.title:
                    target = by_title_lower.get(op.title.strip().casefold())

                if target is not None:
                    clean_items = _dedup_clean_items(op.items)
                    if not clean_items:
                        if target.is_core:
                            core_count = max(0, core_count - 1)
                        by_id.pop(target.id, None)
                        by_title_lower.pop(target.title.strip().casefold(), None)
                        await session.delete(target)
                        counts["deleted"] += 1
                        continue

                    old_title_key = target.title.strip().casefold()
                    title_changed = False
                    if op.title and op.title.strip():
                        new_title = op.title.strip()[:255]
                        if new_title != target.title:
                            by_title_lower.pop(old_title_key, None)
                            target.title = new_title
                            by_title_lower[new_title.casefold()] = target
                            title_changed = True

                    if op.is_core != target.is_core:
                        if op.is_core and core_count < MAX_CORE_FACETS:
                            target.is_core = True
                            target.embedding = None
                            target.embedding_model = None
                            core_count += 1
                        elif not op.is_core:
                            target.is_core = False
                            core_count = max(0, core_count - 1)

                    target.items = clean_items
                    target.updated_at = datetime.now(UTC)

                    if not target.is_core and (
                        title_changed or target.embedding is None
                    ):
                        try:
                            vecs, emb_model = await active_embed([target.title])
                            if vecs:
                                target.embedding = vecs[0]
                                target.embedding_model = emb_model
                        except Exception:
                            logger.warning(
                                "Failed to compute embedding for updated facet '%s'",
                                target.title,
                                exc_info=True,
                            )

                    counts["updated"] += 1
                    continue
                # If LLM asked to update a non-existent ID but supplied title + items, fall through to create

            if op.action in ("create", "update"):
                clean_title = (op.title or "").strip()[:255]
                clean_items = _dedup_clean_items(op.items)
                if not clean_title or not clean_items:
                    continue

                # Guard 1: exact case-insensitive title match -> merge items
                exact_match = by_title_lower.get(clean_title.casefold())
                if exact_match is not None:
                    exact_match.items = _merge_items(exact_match.items, clean_items)
                    exact_match.updated_at = datetime.now(UTC)
                    counts["updated"] += 1
                    continue

                effective_is_core = bool(op.is_core and core_count < MAX_CORE_FACETS)
                new_vec: list[float] | None = None
                new_emb_model: str | None = None

                if not effective_is_core:
                    try:
                        vecs, emb_model = await active_embed([clean_title])
                        if vecs:
                            new_vec = vecs[0]
                            new_emb_model = emb_model
                    except Exception:
                        logger.warning(
                            "Failed to compute embedding for new facet '%s'",
                            clean_title,
                            exc_info=True,
                        )

                    # Guard 2: vector anti-duplicate check (>= 0.90) across all user facets
                    if new_vec is not None:
                        best_existing: Persona | None = None
                        best_sim = 0.0
                        for candidate in by_id.values():
                            if candidate.is_core or not candidate.embedding:
                                continue
                            sim = cosine_similarity(new_vec, candidate.embedding)
                            if sim > best_sim:
                                best_sim = sim
                                best_existing = candidate

                        if (
                            best_existing is not None
                            and best_sim >= DUPLICATE_TITLE_SIMILARITY_THRESHOLD
                        ):
                            best_existing.items = _merge_items(
                                best_existing.items, clean_items
                            )
                            best_existing.updated_at = datetime.now(UTC)
                            counts["updated"] += 1
                            continue

                new_facet = Persona(
                    user_id=target_user_id,
                    title=clean_title,
                    items=clean_items,
                    is_core=effective_is_core,
                    embedding=new_vec,
                    embedding_model=new_emb_model,
                )
                session.add(new_facet)
                await session.flush()
                by_id[new_facet.id] = new_facet
                by_title_lower[clean_title.casefold()] = new_facet
                if effective_is_core:
                    core_count += 1
                counts["created"] += 1

        if last_db_msg_ts is not None:
            conv.analyzed_at = last_db_msg_ts
        elif force and not extra_messages:
            conv.analyzed_at = datetime.now(UTC)

        await session.commit()
        await session.refresh(conv)
        final_title = conv.title
        final_notes = conv.ai_notes or ""

    return {
        "status": "inspected",
        "conversation_id": conversation_id,
        "title": final_title,
        "ai_notes": final_notes,
        "persona_changes": counts,
        "model": inspector_model,
        "cost": inspection_cost_converted,
        "currency": inspection_currency,
    }


class ConversationInspectionQueue:
    """Deduplicated FIFO queue draining pending conversation inspections one by one."""

    def __init__(self) -> None:
        self._queue: deque[str] = deque()
        self._queued: set[str] = set()

    def enqueue(self, conversation_id: str | None) -> None:
        if not conversation_id:
            return
        if conversation_id not in self._queued:
            self._queue.append(conversation_id)
            self._queued.add(conversation_id)
        idle_worker.mark_dirty(CONVERSATION_INSPECT_TASK)

    def pending_count(self) -> int:
        return len(self._queue)

    def clear(self) -> None:
        self._queue.clear()
        self._queued.clear()

    async def _replenish_from_db(self, limit: int = 16) -> None:
        async with async_session_maker() as session:
            rows = (
                await session.execute(
                    select(Conversation.id)
                    .join(Message, Message.conversation_id == Conversation.id)
                    .where(Message.created_at > Conversation.analyzed_at)
                    .group_by(Conversation.id)
                    .order_by(func.min(Message.created_at).asc())
                    .limit(limit)
                )
            ).scalars().all()

        for cid in rows:
            if cid not in self._queued:
                self._queue.append(cid)
                self._queued.add(cid)

    async def pop_next(self) -> str | None:
        if not self._queue:
            await self._replenish_from_db()
        if not self._queue:
            return None
        conv_id = self._queue.popleft()
        self._queued.discard(conv_id)
        return conv_id


inspection_queue = ConversationInspectionQueue()


def enqueue_conversation_inspection(conversation_id: str | None) -> None:
    """Enqueue a conversation into the FIFO background inspection queue."""
    inspection_queue.enqueue(conversation_id)


async def process_next_conversation_inspection(
    *,
    llm_runner: LLMInspectorRunner | None = None,
    embed_fn: EmbedFn | None = None,
) -> dict[str, Any]:
    """Pop and inspect strictly ONE conversation from the FIFO queue per idle tick."""
    next_id = await inspection_queue.pop_next()
    if next_id is None:
        return {"status": "idle_empty"}

    try:
        result = await inspect_conversation_by_id(
            next_id,
            llm_runner=llm_runner,
            embed_fn=embed_fn,
        )
    finally:
        if inspection_queue.pending_count() > 0:
            idle_worker.mark_dirty(CONVERSATION_INSPECT_TASK)

    # Check if more unanalyzed conversations exist in DB so the next idle tick continues draining
    if inspection_queue.pending_count() == 0:
        await inspection_queue._replenish_from_db(limit=4)
        if inspection_queue.pending_count() > 0:
            idle_worker.mark_dirty(CONVERSATION_INSPECT_TASK)

    return result


idle_worker.register(
    CONVERSATION_INSPECT_TASK,
    process_next_conversation_inspection,
    min_interval=10.0,
    max_interval=1800.0,
    dirty_only=True,
    initial_dirty=True,
)
