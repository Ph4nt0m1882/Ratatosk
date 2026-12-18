"""Provider-agnostic embeddings facade delegating to `RatatoskProvider` + built-in local fallback.

Automatically routes embedding calls to configured/active providers (Google, OpenAI,
OpenRouter, Ollama, vLLM, llama.cpp, etc.) and falls back seamlessly to Ratatosk's
zero-dependency `ratatosk/local-embed-v1` offline embedder when no external provider
supports embeddings or credentials are unavailable.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.db.models import Persona
from ratatosk.db.usage import record_usage_log
from ratatosk.providers.local_fallback import LOCAL_EMBEDDING_MODEL_ID

DEFAULT_EMBEDDING_DIM = 768
FALLBACK_EMBEDDING_MODELS = (
    "gemini-embedding-2",
    "gemini-embedding-001",
    LOCAL_EMBEDDING_MODEL_ID,
)


def normalize_vector(vec: Sequence[float]) -> list[float]:
    """Return L2-normalized copy of a vector (safe for zero vectors)."""
    if not vec:
        return []
    floats = [float(x) for x in vec]
    norm_sq = math.sumprod(floats, floats)
    if norm_sq <= 1e-18:
        return [0.0] * len(floats)
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return [round(x * inv_norm, 7) for x in floats]


def cosine_similarity(
    vec_a: Sequence[float] | None, vec_b: Sequence[float] | None
) -> float:
    """Compute cosine similarity between two equal-length float vectors using C-accelerated `math.sumprod`."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    norm_a = math.sumprod(vec_a, vec_a)
    if norm_a <= 1e-18:
        return 0.0
    norm_b = math.sumprod(vec_b, vec_b)
    if norm_b <= 1e-18:
        return 0.0
    return math.sumprod(vec_a, vec_b) / math.sqrt(norm_a * norm_b)


async def list_eligible_embedding_models(
    *, force_update: bool = False
) -> list[dict[str, Any]]:
    """List embedding models across all active Ratatosk providers + built-in local fallback."""
    from ratatosk.providers import provider

    return await provider.list_embedding_models(force_update=force_update)


def resolve_embedding_model_candidates() -> list[str]:
    """Synchronously resolve ordered embedding model IDs (admin config + cached providers + local fallback)."""
    ordered: list[str] = []
    for m_id in dynamic_settings.embedding_models:
        if m_id and m_id not in ordered:
            ordered.append(m_id)

    try:
        from ratatosk.providers import provider

        provider._ensure_providers_fresh()
        for sub_p in provider._subproviders:
            if not sub_p.supports_embeddings or not sub_p.is_available():
                continue
            if sub_p.provider_id == "google" and hasattr(
                sub_p, "_list_google_embedding_candidates"
            ):
                for m_id in sub_p._list_google_embedding_candidates():
                    if m_id not in ordered:
                        ordered.append(m_id)
            else:
                cached = getattr(sub_p, "_models_cache", {}) or {}
                for m_id, entry in cached.items():
                    if "embeddings" in (entry.get("tasks") or []) and m_id not in ordered:
                        ordered.append(m_id)
    except Exception:  # noqa: BLE001
        pass

    if LOCAL_EMBEDDING_MODEL_ID not in ordered:
        ordered.append(LOCAL_EMBEDDING_MODEL_ID)
    return ordered


async def embed_texts(
    texts: Sequence[str],
    *,
    model: str | None = None,
    output_dimensionality: int = DEFAULT_EMBEDDING_DIM,
    client: Any = None,
    user_id: str | None = None,
    conversation_id: str | None = None,
    allow_local_fallback: bool = True,
) -> tuple[list[list[float]], str]:
    """Embed one or more text strings into L2-normalized vectors via `RatatoskProvider`.

    Returns `(vectors, resolved_model_id)`.
    """
    from ratatosk.providers import provider

    res = await provider.embed_texts(
        texts,
        model=model,
        output_dimensionality=output_dimensionality,
        allow_local_fallback=allow_local_fallback,
        client=client,
    )

    if user_id and res.vectors and res.provider != "ratatosk":
        await record_usage_log(
            user_id=user_id,
            conversation_id=conversation_id,
            provider=res.provider,
            model=res.model,
            operation_type="embedding",
            input_tokens=res.input_tokens,
            output_tokens=0,
            cost_usd=res.cost_usd,
        )

    return res.vectors, res.model


def search_similar_facets(
    query_vec: Sequence[float],
    facets: Sequence[Persona],
    *,
    top_k: int = 6,
    min_score: float = 0.54,
    query_model: str | None = None,
) -> list[tuple[Persona, float]]:
    """Rank Persona facets by cosine similarity against `query_vec`."""
    if not query_vec or top_k <= 0:
        return []

    scored: list[tuple[float, str, Persona]] = []
    for facet in facets:
        emb = facet.embedding
        if not emb or len(emb) != len(query_vec):
            continue
        if (
            query_model
            and facet.embedding_model
            and facet.embedding_model != query_model
        ):
            continue
        score = cosine_similarity(query_vec, emb)
        if score >= min_score:
            scored.append((score, facet.title.lower(), facet))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(facet, score) for score, _, facet in scored[:top_k]]
