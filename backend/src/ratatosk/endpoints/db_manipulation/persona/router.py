import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import Conversation, Persona, User
from ratatosk.db.session import async_session_maker
from ratatosk.providers.embeddings import embed_texts
from ratatosk.providers.inspector import inspect_conversation_by_id

from .models import PersonaFacetCreate, PersonaFacetData, PersonaFacetUpdate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/persona", tags=["Persona"])


def _to_facet_data(facet: Persona) -> PersonaFacetData:
    return PersonaFacetData(
        id=facet.id,
        user_id=facet.user_id,
        title=facet.title,
        items=list(facet.items or []),
        is_core=bool(facet.is_core),
        has_embedding=bool(facet.embedding),
        embedding_model=facet.embedding_model,
        created_at=facet.created_at,
        updated_at=facet.updated_at,
    )


def _clean_items(items: list[str]) -> list[str]:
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


@router.get("/list")
async def list_persona_facets(
    user: Annotated[User, Depends(get_current_user)],
    user_id: str | None = None,
    only_core: bool = False,
) -> list[PersonaFacetData]:
    target_user_id = user.id
    if user_id and user_id != user.id:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")
        target_user_id = user_id

    stmt = select(Persona).where(Persona.user_id == target_user_id)
    if only_core:
        stmt = stmt.where(Persona.is_core == True)
    stmt = stmt.order_by(Persona.is_core.desc(), Persona.title.asc())

    async with async_session_maker() as session:
        rows = (await session.execute(stmt)).scalars().all()
    return [_to_facet_data(r) for r in rows]


@router.post("")
async def create_persona_facet(
    data: PersonaFacetCreate,
    user: Annotated[User, Depends(get_current_user)],
) -> PersonaFacetData:
    clean_title = data.title.strip()
    clean_items = _clean_items(data.items)
    if not clean_title or not clean_items:
        raise HTTPException(
            status_code=422, detail="Both title and at least one non-empty item are required"
        )

    vec: list[float] | None = None
    emb_model: str | None = None
    if not data.is_core:
        try:
            vecs, model_id = await embed_texts([clean_title], user_id=user.id)
            if vecs:
                vec = vecs[0]
                emb_model = model_id
        except Exception:
            logger.debug("Manual persona facet created without embedding", exc_info=True)

    async with async_session_maker() as session:
        facet = Persona(
            user_id=user.id,
            title=clean_title,
            items=clean_items,
            is_core=data.is_core,
            embedding=vec,
            embedding_model=emb_model,
        )
        session.add(facet)
        await session.commit()
        await session.refresh(facet)
        return _to_facet_data(facet)


@router.patch("")
async def patch_persona_facet(
    persona_id: str,
    data: PersonaFacetUpdate,
    user: Annotated[User, Depends(get_current_user)],
) -> PersonaFacetData:
    async with async_session_maker() as session:
        facet = await session.get(Persona, persona_id)
        if facet is None:
            raise HTTPException(status_code=404, detail="Persona facet not found")
        if facet.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        title_changed = False
        if data.title is not None:
            new_title = data.title.strip()
            if not new_title:
                raise HTTPException(status_code=422, detail="Title cannot be empty")
            if new_title != facet.title:
                facet.title = new_title
                title_changed = True

        if data.items is not None:
            clean_items = _clean_items(data.items)
            if not clean_items:
                raise HTTPException(
                    status_code=422, detail="Items cannot be empty; delete the facet instead"
                )
            facet.items = clean_items

        if data.is_core is not None:
            facet.is_core = data.is_core
            if facet.is_core:
                facet.embedding = None
                facet.embedding_model = None

        if not facet.is_core and (title_changed or facet.embedding is None):
            try:
                vecs, model_id = await embed_texts([facet.title], user_id=facet.user_id)
                if vecs:
                    facet.embedding = vecs[0]
                    facet.embedding_model = model_id
            except Exception:
                logger.debug("Persona facet updated without refreshing embedding", exc_info=True)

        facet.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(facet)
        return _to_facet_data(facet)


@router.delete("")
async def delete_persona_facet(
    persona_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        facet = await session.get(Persona, persona_id)
        if facet is None:
            raise HTTPException(status_code=404, detail="Persona facet not found")
        if facet.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        await session.delete(facet)
        await session.commit()
    return {"status": "deleted", "id": persona_id}


@router.post("/inspect")
async def trigger_conversation_inspection(
    conversation_id: str,
    user: Annotated[User, Depends(get_current_user)],
    force: bool = False,
) -> dict[str, Any]:
    conv = await Conversation.get_by_id(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    return await inspect_conversation_by_id(
        conversation_id,
        user_id=None if user.is_admin else user.id,
        force=force,
    )
