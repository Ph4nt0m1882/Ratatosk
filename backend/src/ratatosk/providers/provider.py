import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(slots=True)
class EmbeddingResult:
    """Standardized embedding response returned by any Ratatosk provider."""

    vectors: list[list[float]]
    model: str
    provider: str
    input_tokens: int = 0
    cost_usd: float | None = None


@dataclass(slots=True)
class StructuredGenerationResult(Generic[TModel]):
    """Standardized structured-JSON response returned by any Ratatosk provider."""

    parsed: TModel
    model: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    cost_usd: float | None = None

from ratatosk.core.policies import resolve_user_policy_by_id
from ratatosk.db import get_final_system_prompts
from ratatosk.db.history import (
    get_full_history,
    get_history_by_number,
    get_history_by_token,
    get_history_since_analysis,
)
from ratatosk.db.models import Conversation
from ratatosk.providers.customizations_context import (
    build_rules_context_block,
    resolve_slash_command,
)
from ratatosk.providers.embeddings import embed_texts
from ratatosk.providers.instant_context import (
    InstantContext,
    build_instant_context_block,
)
from ratatosk.providers.persona_context import build_persona_context_block
from ratatosk.providers.rag import build_rag_context_block
from ratatosk.providers.schemas import StreamEvent
from ratatosk.providers.skills import build_skills_context_block


@dataclass(frozen=True)
class EcoMode:
    pass


@dataclass(frozen=True)
class AutoMode:
    pass


@dataclass(frozen=True)
class FullMode:
    pass


@dataclass(frozen=True)
class NoneMode:
    pass


@dataclass(frozen=True)
class FixedMode:
    n: int


type HistoryMode = EcoMode | AutoMode | FullMode | NoneMode | FixedMode


@dataclass(frozen=True)
class NoSearchMode:
    pass


@dataclass(frozen=True)
class StandardSearchMode:
    pass


@dataclass(frozen=True)
class FullSearchMode:
    pass


type SearchMode = NoSearchMode | StandardSearchMode | FullSearchMode


class BaseProvider(ABC):
    provider_id: str  # e.g., "openai", "anthropic", "google"
    display_name: str  # e.g., "OpenAI", "Anthropic", "Google"
    supports_embeddings: bool = False
    supports_structured_output: bool = False

    @abstractmethod
    def is_available(self) -> bool:
        """Check if the provider is available (e.g., API key is set)."""

    @abstractmethod
    async def list_models(self) -> list[dict[str, any]]:
        """List available models from the provider."""

    @abstractmethod
    async def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        user_id: str | None = None,
        is_admin: bool = False,
        conversation_id: str | None = None,
        history_mode: HistoryMode = EcoMode(),
        search_mode: SearchMode = StandardSearchMode(),
        temperature: float = 0.7,
        enable_builtin_tools: bool = True,
        unlocked_tools: list[str] | None = None,
        instant_context: InstantContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream structured chat events from the provider."""

    @abstractmethod
    async def calcul_price(
        self, model: str, token: int, is_input: bool = True
    ) -> float:
        """return the cost of a message in usd"""

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        output_dimensionality: int = 768,
    ) -> EmbeddingResult:
        """Embed one or more strings into L2-normalized vectors (optional provider capability)."""
        raise NotImplementedError(
            f"Provider '{getattr(self, 'provider_id', self.__class__.__name__)}' does not support embeddings."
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
        """Generate a validated Pydantic JSON object (optional provider capability)."""
        raise NotImplementedError(
            f"Provider '{getattr(self, 'provider_id', self.__class__.__name__)}' does not support structured output."
        )

    async def generate_context(
        self,
        conversation_id: str | None,
        history_mode: HistoryMode,
        instant_context: InstantContext | None = None,
        user_id: str | None = None,
        is_admin: bool = False,
        query_text: str | None = None,
        active_tasks: list[str] | None = None,
        raw_attachments: list[dict[str, Any]] | None = None,
    ) -> dict:
        """Build full chat turn context using parallelized DB waves and deduplicated in-flight embeddings."""
        context: dict[str, Any] = {}
        effective_user_id = user_id

        async def _load_history() -> list:
            if conversation_id is None:
                return []
            match history_mode:
                case EcoMode():
                    return await get_history_since_analysis(conversation_id)
                case AutoMode():
                    return await get_history_by_token(conversation_id, 1000)
                case FullMode():
                    return await get_full_history(conversation_id)
                case NoneMode():
                    return []
                case FixedMode(n=limit):
                    return await get_history_by_number(conversation_id, limit)
            return []

        async def _load_conv() -> dict[str, Any] | None:
            if conversation_id is None:
                return None
            return await Conversation.get_by_id(
                conversation_id, ["user_id", "title", "ai_notes"]
            )

        # Wave 1: independent base metadata & history in parallel
        system_prompts, instant_block, history, conv = await asyncio.gather(
            get_final_system_prompts(),
            build_instant_context_block(instant_context),
            _load_history(),
            _load_conv(),
        )
        context["System prompts"] = system_prompts
        context["instant_context"] = instant_block
        context["history"] = history
        if conv is not None:
            if effective_user_id is None:
                effective_user_id = conv["user_id"]
            context["conversation title"] = conv["title"]
            context["AI notes"] = conv["ai_notes"] or ""
        else:
            context["conversation title"] = "New Conversation"
            context["AI notes"] = ""

        # Wave 1b: slash command expansion + user policy resolution in parallel
        resolved_cmd, user_policy = await asyncio.gather(
            resolve_slash_command(effective_user_id, query_text),
            resolve_user_policy_by_id(effective_user_id, is_admin=is_admin),
        )
        effective_query = (
            resolved_cmd.effective_user_text if resolved_cmd else query_text
        )
        context["command_context"] = (
            resolved_cmd.system_block if resolved_cmd else ""
        )
        context["effective_user_text"] = (
            resolved_cmd.effective_user_text if resolved_cmd else None
        )

        # Coalesce identical concurrent embedding requests across Persona / Rules / RAG
        embed_inflight: dict[tuple[str, ...], asyncio.Task[tuple[list[list[float]], str]]] = {}

        async def _shared_embed_fn(
            texts: Sequence[str],
        ) -> tuple[list[list[float]], str]:
            key = tuple(texts)
            task = embed_inflight.get(key)
            if task is None:
                task = asyncio.create_task(
                    embed_texts(
                        texts,
                        user_id=effective_user_id,
                        conversation_id=conversation_id,
                    )
                )
                embed_inflight[key] = task
            return await task

        async def _load_rag() -> tuple[str, list[Any]]:
            if not user_policy.get("capabilities.use_rag"):
                return "", []
            return await build_rag_context_block(
                effective_user_id,
                effective_query,
                conversation_id=conversation_id,
                embed_fn=_shared_embed_fn,
            )

        async def _load_skills() -> str:
            if not user_policy.get("capabilities.use_skills"):
                return ""
            return await build_skills_context_block(effective_user_id)

        # Wave 2: persona, rules, RAG, and skills catalog all in parallel
        persona_block, rules_block, (rag_block, rag_sources), skills_block = (
            await asyncio.gather(
                build_persona_context_block(
                    effective_user_id,
                    effective_query,
                    conversation_id=conversation_id,
                    embed_fn=_shared_embed_fn,
                ),
                build_rules_context_block(
                    effective_user_id,
                    query_text=query_text,
                    active_tasks=active_tasks,
                    raw_attachments=raw_attachments,
                    conversation_id=conversation_id,
                    embed_fn=_shared_embed_fn,
                ),
                _load_rag(),
                _load_skills(),
            )
        )
        context["persona_context"] = persona_block
        context["rules_context"] = rules_block
        context["rag_context"] = rag_block
        context["rag_sources"] = rag_sources
        context["skills_context"] = skills_block

        return context
