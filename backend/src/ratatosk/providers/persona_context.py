import logging
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import select

from ratatosk.db.models import Persona
from ratatosk.db.session import async_session_maker
from ratatosk.providers.embeddings import embed_texts, search_similar_facets

logger = logging.getLogger(__name__)

EmbedFn = Callable[[Sequence[str]], Awaitable[tuple[list[list[float]], str]]]


def _format_facet_lines(facets: Sequence[Persona]) -> list[str]:
    lines: list[str] = []
    for facet in facets:
        clean_items = [str(item).strip() for item in (facet.items or []) if str(item).strip()]
        if not clean_items:
            continue
        lines.append(f"- [{facet.title}]")
        for item in clean_items:
            lines.append(f"  • {item}")
    return lines


async def build_persona_context_block(
    user_id: str | None,
    query_text: str | None = None,
    *,
    conversation_id: str | None = None,
    top_k: int = 6,
    min_score: float = 0.54,
    embed_fn: EmbedFn | None = None,
) -> str:
    """Build `<user_persona>...</user_persona>` combining core facets and vector-matched topic facets."""
    if not user_id:
        return ""

    async with async_session_maker() as session:
        facets = list(
            (
                await session.execute(
                    select(Persona)
                    .where(Persona.user_id == user_id)
                    .order_by(Persona.is_core.desc(), Persona.title.asc())
                )
            )
            .scalars()
            .all()
        )

    if not facets:
        return ""

    core_facets = [f for f in facets if f.is_core and f.items]
    semantic_candidates = [f for f in facets if not f.is_core and f.items and f.embedding]

    matched_semantic: list[Persona] = []
    clean_query = (query_text or "").strip()
    if semantic_candidates and clean_query:
        try:
            if embed_fn is not None:
                vectors, q_model = await embed_fn([clean_query[:2000]])
            else:
                vectors, q_model = await embed_texts(
                    [clean_query[:2000]],
                    user_id=user_id,
                    conversation_id=conversation_id,
                )
            if vectors:
                ranked = search_similar_facets(
                    vectors[0],
                    semantic_candidates,
                    top_k=top_k,
                    min_score=min_score,
                    query_model=q_model,
                )
                matched_semantic = [f for f, _ in ranked]
        except Exception:
            logger.debug(
                "Semantic persona lookup skipped due to embedding error",
                exc_info=True,
            )

    core_lines = _format_facet_lines(core_facets)
    semantic_lines = _format_facet_lines(matched_semantic)

    if not core_lines and not semantic_lines:
        return ""

    sections: list[str] = ["<user_persona>"]
    if core_lines:
        sections.append("Core user profile & preferences:")
        sections.extend(core_lines)
    if semantic_lines:
        sections.append("Relevant personal context for this topic:")
        sections.extend(semantic_lines)
    sections.append("</user_persona>")

    return "\n".join(sections)
