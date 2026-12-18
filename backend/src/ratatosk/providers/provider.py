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
        """return the context of a conversation_id"""
        context = {}

        ## System prompts
        context["System prompts"] = await get_final_system_prompts()
        context["instant_context"] = await build_instant_context_block(
            instant_context
        )

        effective_user_id = user_id

        if conversation_id is not None:
            ## Message history
            match history_mode:
                case EcoMode():
                    context["history"] = await get_history_since_analysis(
                        conversation_id
                    )
                case AutoMode():
                    estimated_max_token = 1000
                    context["history"] = await get_history_by_token(
                        conversation_id, estimated_max_token
                    )
                case FullMode():
                    context["history"] = await get_full_history(conversation_id)
                case NoneMode():
                    context["history"] = []
                case FixedMode(n=limit):
                    context["history"] = await get_history_by_number(
                        conversation_id, limit
                    )

            ## AI notes & conversation title
            conv = await Conversation.get_by_id(
                conversation_id, ["user_id", "title", "ai_notes"]
            )
            if effective_user_id is None and conv:
                effective_user_id = conv["user_id"]
            context["conversation title"] = (
                conv["title"] if conv else "New Conversation"
            )
            context["AI notes"] = (conv["ai_notes"] or "") if conv else ""

        else:
            context["history"] = []
            context["conversation title"] = "New Conversation"
            context["AI notes"] = ""

        resolved_cmd = await resolve_slash_command(effective_user_id, query_text)
        effective_query = (
            resolved_cmd.effective_user_text if resolved_cmd else query_text
        )

        embed_cache: dict[tuple[str, ...], tuple[list[list[float]], str]] = {}

        async def _shared_embed_fn(
            texts: Sequence[str],
        ) -> tuple[list[list[float]], str]:
            key = tuple(texts)
            if key not in embed_cache:
                embed_cache[key] = await embed_texts(
                    texts,
                    user_id=effective_user_id,
                    conversation_id=conversation_id,
                )
            return embed_cache[key]

        context["persona_context"] = await build_persona_context_block(
            effective_user_id,
            effective_query,
            conversation_id=conversation_id,
            embed_fn=_shared_embed_fn,
        )
        context["rules_context"] = await build_rules_context_block(
            effective_user_id,
            query_text=query_text,
            active_tasks=active_tasks,
            raw_attachments=raw_attachments,
            conversation_id=conversation_id,
            embed_fn=_shared_embed_fn,
        )
        context["command_context"] = (
            resolved_cmd.system_block if resolved_cmd else ""
        )
        context["effective_user_text"] = (
            resolved_cmd.effective_user_text if resolved_cmd else None
        )

        user_policy = await resolve_user_policy_by_id(
            effective_user_id, is_admin=is_admin
        )
        if user_policy.get("capabilities.use_rag"):
            rag_block, rag_sources = await build_rag_context_block(
                effective_user_id,
                effective_query,
                conversation_id=conversation_id,
                embed_fn=_shared_embed_fn,
            )
        else:
            rag_block, rag_sources = "", []
        context["rag_context"] = rag_block
        context["rag_sources"] = rag_sources

        if user_policy.get("capabilities.use_skills"):
            context["skills_context"] = await build_skills_context_block(
                effective_user_id
            )
        else:
            context["skills_context"] = ""

        return context
