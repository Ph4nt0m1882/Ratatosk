from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.idle_worker import idle_worker
from ratatosk.core.security import ensure_owner_or_admin
from ratatosk.db.models import Attachment, Conversation, Message, User
from ratatosk.db.session import async_session_maker
from ratatosk.endpoints.db_manipulation.attachments.remove import (
    ATTACHMENT_PURGE_TASK,
    list_conversation_attachment_ids,
    schedule_attachment_expiration,
)

from .get import get_conversation
from .models import ConversationManager, ConversationUpdate


async def _get_owned_conversation(
    session: AsyncSession, conversation_id: str, user: User
) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    ensure_owner_or_admin(conversation.user_id, user, global_admin_only=False)
    return conversation


async def update_conversation(
    id: str, data: ConversationUpdate, user: User
) -> ConversationManager:
    clean_update = data.model_dump(exclude_none=True)

    async with async_session_maker() as session:
        conversation = await _get_owned_conversation(session, id, user)
        was_archived = conversation.archived
        for key, value in clean_update.items():
            setattr(conversation, key, value)

        archive_toggled = (
            "archived" in clean_update and conversation.archived != was_archived
        )
        if archive_toggled:
            await session.flush()
            await _sync_archive_attachments(id, conversation.archived, session)

        await session.commit()
        await session.refresh(conversation)

    if archive_toggled:
        idle_worker.mark_dirty(ATTACHMENT_PURGE_TASK)

    return await get_conversation(id, user)


async def _sync_archive_attachments(
    conversation_id: str, archived: bool, session: AsyncSession
) -> None:
    """Apply or clear attachment expiration when a conversation's archive state changes."""
    conv_attachment_ids = await list_conversation_attachment_ids(
        session, conversation_id
    )
    if not conv_attachment_ids:
        return

    if not archived:
        await session.execute(
            update(Attachment)
            .where(Attachment.id.in_(conv_attachment_ids))
            .values(expires_at=None)
        )
        return

    if dynamic_settings.expire_attachments_on_archive:
        await schedule_attachment_expiration(
            session,
            conv_attachment_ids,
            retention_days=dynamic_settings.attachment_retention_days_on_archive,
            active_only=True,
        )


async def update_anchor(
    id: str, anchor_id: str | None, user: User
) -> ConversationManager:
    async with async_session_maker() as session:
        conversation = await _get_owned_conversation(session, id, user)

        if anchor_id is not None:
            stmt = (
                select(Message.id)
                .where(Message.id == anchor_id)
                .where(Message.conversation_id == id)
            )
            if (await session.execute(stmt)).scalar_one_or_none() is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Message {anchor_id} not found in conversation {id}",
                )

        conversation.cache_anchor = anchor_id
        await session.commit()
        await session.refresh(conversation)

    return await get_conversation(id, user)
