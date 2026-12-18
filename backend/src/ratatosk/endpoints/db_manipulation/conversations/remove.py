from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.idle_worker import idle_worker
from ratatosk.db.models import User
from ratatosk.db.session import async_session_maker
from ratatosk.endpoints.db_manipulation.attachments.remove import (
    ATTACHMENT_PURGE_TASK,
    list_conversation_attachment_ids,
    schedule_attachment_expiration,
)

from .update import _get_owned_conversation


async def remove_conversation(id: str, user: User):
    async with async_session_maker() as session:
        conversation = await _get_owned_conversation(session, id, user)
        conv_attachment_ids = await list_conversation_attachment_ids(session, id)

        await session.delete(conversation)
        await session.flush()

        if conv_attachment_ids:
            await schedule_attachment_expiration(
                session,
                conv_attachment_ids,
                retention_days=dynamic_settings.attachment_retention_days_on_delete,
                active_only=False,
            )

        await session.commit()

        if conv_attachment_ids:
            idle_worker.mark_dirty(ATTACHMENT_PURGE_TASK)
