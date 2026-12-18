import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.core.idle_worker import idle_worker
from ratatosk.core.security import ensure_owner_or_admin
from ratatosk.db.models import (
    Attachment,
    Conversation,
    Message,
    MessageAttachment,
    User,
)
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import FileStorageManager

from .stats import ATTACHMENT_STATS_TASK

ATTACHMENT_PURGE_TASK = "attachments_purge"


def active_conversation_attachment_ref():
    """Correlated subquery matching attachments still referenced by any non-archived conversation."""
    return (
        select(MessageAttachment.attachment_id)
        .join(Message, Message.id == MessageAttachment.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            MessageAttachment.attachment_id == Attachment.id,
            Conversation.archived.is_(False),
        )
    )


async def list_conversation_attachment_ids(
    session: AsyncSession, conversation_id: str
) -> list[str]:
    return list(
        (
            await session.execute(
                select(MessageAttachment.attachment_id)
                .join(Message, Message.id == MessageAttachment.message_id)
                .where(Message.conversation_id == conversation_id)
                .distinct()
            )
        )
        .scalars()
        .all()
    )


async def schedule_attachment_expiration(
    session: AsyncSession,
    attachment_ids: Sequence[str],
    *,
    retention_days: int,
    active_only: bool = False,
) -> None:
    """Set `expires_at` on attachments no longer referenced (either globally or by non-archived conversations)."""
    if not attachment_ids:
        return
    ref_clause = (
        exists(active_conversation_attachment_ref())
        if active_only
        else exists().where(MessageAttachment.attachment_id == Attachment.id)
    )
    conditions = [Attachment.id.in_(attachment_ids), ~ref_clause]
    if dynamic_settings.keep_generated_attachments:
        conditions.append(Attachment.is_generated.is_(False))
    expires_at = datetime.now(UTC) + timedelta(days=retention_days)
    await session.execute(
        update(Attachment).where(*conditions).values(expires_at=expires_at)
    )


async def delete_attachment(
    attachment_id: str, user: User, strict: bool = False
) -> dict[str, str | int]:
    """Soft-delete an attachment (or all copies sharing its blob when strict=True)."""
    if strict and not user.is_admin:
        raise HTTPException(
            status_code=403, detail="Strict deletion requires admin privileges"
        )

    async with async_session_maker() as session:
        attachment = await session.get(Attachment, attachment_id)

        if attachment is None:
            raise HTTPException(status_code=404, detail="Attachment not found")
        ensure_owner_or_admin(attachment.user_id, user, global_admin_only=False)

        if strict:
            conditions = [Attachment.id == attachment_id]
            if attachment.file_path:
                conditions.append(Attachment.file_path == attachment.file_path)
            if attachment.file_hash:
                conditions.append(Attachment.file_hash == attachment.file_hash)
            target_ids = list(
                (await session.execute(select(Attachment.id).where(or_(*conditions))))
                .scalars()
                .all()
            )
        else:
            target_ids = [attachment_id]

        await session.execute(
            update(Attachment)
            .where(Attachment.id.in_(target_ids))
            .values(expires_at=datetime.now(UTC))
        )
        await session.execute(
            delete(MessageAttachment).where(
                MessageAttachment.attachment_id.in_(target_ids)
            )
        )
        await session.commit()

    idle_worker.mark_dirty(ATTACHMENT_PURGE_TASK)
    idle_worker.mark_dirty(ATTACHMENT_STATS_TASK)
    return {
        "status": "scheduled_for_purge",
        "id": attachment_id,
        "affected": len(target_ids),
    }


async def purge_expired_attachments() -> int:
    """Purge expired, unreferenced attachment rows and remove unshared disk blobs."""
    file_manager = FileStorageManager()
    now = datetime.now(UTC)

    async with async_session_maker() as session:
        stmt = select(Attachment).where(
            Attachment.expires_at.is_not(None),
            Attachment.expires_at <= now,
            ~exists(active_conversation_attachment_ref()),
        )
        expired_rows = list((await session.execute(stmt)).scalars().all())
        if not expired_rows:
            return 0

        expired_ids = [a.id for a in expired_rows]
        await session.execute(
            delete(MessageAttachment).where(
                MessageAttachment.attachment_id.in_(expired_ids)
            )
        )

        candidate_paths: set[str] = set()
        for attachment in expired_rows:
            if attachment.file_path:
                candidate_paths.add(attachment.file_path)
            await session.delete(attachment)

        await session.commit()

        still_used_paths: set[str] = set()
        if candidate_paths:
            used_rows = await session.execute(
                select(Attachment.file_path)
                .where(Attachment.file_path.in_(candidate_paths))
                .distinct()
            )
            still_used_paths = {p for p in used_rows.scalars().all() if p}

    for fp in candidate_paths - still_used_paths:
        await asyncio.to_thread(file_manager.delete_file, fp)

    idle_worker.mark_dirty(ATTACHMENT_STATS_TASK)
    return len(expired_rows)
