from fastapi import HTTPException
from sqlalchemy import func, select

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.db.models import Conversation, Message, User
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import get_conversation_costs_map

from .models import ConversationMetadata


async def requests_conversations(
    user: User,
    user_id: str | None = None,
    only_not_archived: bool = True,
) -> list[ConversationMetadata]:
    if not user.is_admin:
        if user_id is not None and user_id != user.id:
            raise HTTPException(status_code=403, detail="Not enough permissions")
        user_id = user.id

    async with async_session_maker() as session:
        last_msg_expr = func.max(Message.created_at)
        stmt = (
            select(
                Conversation.id,
                Conversation.title,
                Conversation.archived,
                last_msg_expr.label("last_message"),
                func.count(Message.id).label("nb_message"),
                Conversation.user_id.label("owner_id"),
                User.username.label("owner_name"),
            )
            .join(User, Conversation.user_id == User.id)
            .outerjoin(Message, Conversation.id == Message.conversation_id)
            .group_by(Conversation.id, User.username)
            .order_by(func.coalesce(last_msg_expr, Conversation.created_at).desc())
        )

        if user_id is not None:
            stmt = stmt.where(Conversation.user_id == user_id)
        if only_not_archived:
            stmt = stmt.where(~Conversation.archived)

        results = await session.execute(stmt)
        raw_rows = results.mappings().all()

    costs_map = await get_conversation_costs_map([r["id"] for r in raw_rows])
    active_currency = dynamic_settings.currency

    return [
        ConversationMetadata.model_validate(
            {
                **dict(row),
                "total_cost": costs_map.get(row["id"], 0.0),
                "currency": active_currency,
            }
        )
        for row in raw_rows
    ]
