import asyncio
import math
from collections.abc import Sequence
from typing import Any

from google import genai
from google.genai import types

from ratatosk.core.config import settings
from ratatosk.db.models import Persona
from ratatosk.db.usage import record_usage_log

DEFAULT_EMBEDDING_DIM = 768
FALLBACK_EMBEDDING_MODELS = ("gemini-embedding-2", "gemini-embedding-001")


def normalize_vector(vec: Sequence[float]) -> list[float]:
    """Return L2-normalized copy of a vector (safe for zero vectors)."""
    norm_sq = sum(float(x) * float(x) for x in vec)
    if norm_sq <= 1e-18:
        return [0.0 for _ in vec]
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return [round(float(x) * inv_norm, 7) for x in vec]


def cosine_similarity(vec_a: Sequence[float] | None, vec_b: Sequence[float] | None) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        fa = float(a)
        fb = float(b)
        dot += fa * fb
        norm_a += fa * fa
        norm_b += fb * fb
    if norm_a <= 1e-18 or norm_b <= 1e-18:
        return 0.0
    return dot / math.sqrt(norm_a * norm_b)


def resolve_embedding_model_candidates() -> list[str]:
    """Resolve ordered embedding model IDs from the cached Google models registry."""
    try:
        from ratatosk.providers.google.provider import get_google_models_registry

        registry = get_google_models_registry(force_update=False)
        raw_models = registry.get("models", {}) if isinstance(registry, dict) else {}
        entries = (
            [v for v in raw_models.values() if isinstance(v, dict)]
            if isinstance(raw_models, dict)
            else []
        )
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
        for fb in FALLBACK_EMBEDDING_MODELS:
            if fb not in ordered:
                ordered.append(fb)
        return ordered
    except Exception:  # noqa: BLE001
        return list(FALLBACK_EMBEDDING_MODELS)


async def embed_texts(
    texts: Sequence[str],
    *,
    output_dimensionality: int = DEFAULT_EMBEDDING_DIM,
    client: Any = None,
    user_id: str | None = None,
    conversation_id: str | None = None,
) -> tuple[list[list[float]], str]:
    """Embed one or more text strings into L2-normalized vectors.

    Returns `(vectors, resolved_model_id)`.
    """
    cleaned = [str(t or "").strip() or " " for t in texts]
    if not cleaned:
        return [], FALLBACK_EMBEDDING_MODELS[0]

    if client is None:
        if not settings.google_api_key:
            raise RuntimeError("Google API key is not configured for embeddings.")
        client = genai.Client(api_key=settings.google_api_key)

    candidates = await asyncio.to_thread(resolve_embedding_model_candidates)
    last_err: Exception | None = None

    for model_id in candidates:
        try:
            content_items = [
                types.Content(parts=[types.Part.from_text(text=t)])
                for t in cleaned
            ]
            response = await client.aio.models.embed_content(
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
                if user_id:
                    meta = getattr(response, "metadata", None)
                    billable_chars = getattr(meta, "billable_character_count", None) if meta else None
                    est_tokens = (
                        max(1, int(billable_chars) // 4)
                        if billable_chars
                        else max(1, sum(len(t) for t in cleaned) // 4)
                    )
                    await record_usage_log(
                        user_id=user_id,
                        conversation_id=conversation_id,
                        provider="google",
                        model=model_id,
                        operation_type="embedding",
                        input_tokens=est_tokens,
                        output_tokens=0,
                    )
                return vectors, model_id
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue

    raise RuntimeError(f"All embedding models failed: {last_err}")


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
