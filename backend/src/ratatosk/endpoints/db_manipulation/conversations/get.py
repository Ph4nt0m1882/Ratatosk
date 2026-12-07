from fastapi import HTTPException
from sqlalchemy import func, or_, select

from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.db.models import (
    Attachment,
    Conversation,
    Message,
    MessageAttachment,
    User,
)
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import (
    get_attachment_costs_map,
    get_conversation_cost_breakdown,
    get_message_usage_map,
)

from .models import (
    ConversationManager,
    MessageAttachmentData,
    MessageData,
    MessagesRequest,
    RefMessage,
)


async def _get_authorized_conversation(conversation_id: str, user: User) -> Conversation:
    conv = await Conversation.get_by_id(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return conv


async def get_conversation(conversation_id: str, user: User) -> ConversationManager:
    conv = await _get_authorized_conversation(conversation_id, user)

    async with async_session_maker() as session:
        ranked = (
            select(
                Message.id,
                (
                    func.row_number().over(
                        order_by=(Message.created_at.asc(), Message.id.asc())
                    )
                    - 1
                ).label("msg_index"),
                func.count().over().label("nb_message"),
            )
            .where(Message.conversation_id == conversation_id)
            .cte("ranked")
        )

        stmt = (
            select(ranked.c.id, ranked.c.msg_index, ranked.c.nb_message)
            .where(
                or_(
                    ranked.c.id == conv.cache_anchor,
                    ranked.c.msg_index == ranked.c.nb_message - 1,
                )
            )
            .order_by(ranked.c.msg_index.asc())
            .limit(1)
        )

        row = (await session.execute(stmt)).first()

    total_cost, breakdown, currency = await get_conversation_cost_breakdown(
        conversation_id
    )

    return ConversationManager(
        id=conv.id,
        title=conv.title,
        title_auto=conv.title_auto,
        archived=conv.archived,
        anchor_message=row.id if row else None,
        anchor_message_index=row.msg_index if row else None,
        nb_message=row.nb_message if row else 0,
        total_cost=total_cost,
        cost_breakdown=breakdown,
        currency=currency,
    )


async def get_messages_list(
    request: MessagesRequest, user: User
) -> list[MessageData]:
    await _get_authorized_conversation(request.conversation_id, user)

    if request.ref_message_id is not None:
        ref_msg = await Message.get_by_id(
            request.ref_message_id, fields=["conversation_id"]
        )
        if ref_msg is None or ref_msg["conversation_id"] != request.conversation_id:
            raise HTTPException(
                status_code=404,
                detail="Reference message not found in this conversation",
            )

    async with async_session_maker() as session:
        order_cols = (Message.created_at.asc(), Message.id.asc())
        numbered = (
            select(
                Message.id,
                Message.role,
                Message.model,
                Message.content,
                Message.parts,
                Message.token_count,
                Message.cost,
                Message.created_at,
                func.lag(Message.role).over(order_by=order_cols).label("prev_role"),
                func.lag(Message.token_count)
                .over(order_by=order_cols)
                .label("prev_token_count"),
                func.lag(Message.cost).over(order_by=order_cols).label("prev_cost"),
                (func.row_number().over(order_by=order_cols) - 1).label("idx"),
                func.count().over().label("total"),
            )
            .where(Message.conversation_id == request.conversation_id)
            .cte("numbered")
        )

        stmt = select(
            numbered.c.id,
            numbered.c.role,
            numbered.c.model,
            numbered.c.content,
            numbered.c.parts,
            numbered.c.token_count,
            numbered.c.cost,
            numbered.c.created_at,
            numbered.c.prev_role,
            numbered.c.prev_token_count,
            numbered.c.prev_cost,
            (numbered.c.idx == 0).label("is_first"),
            (numbered.c.idx == numbered.c.total - 1).label("is_last"),
        )

        n = request.nb_requested
        if request.ref_message_id is None:
            # Default: last `n` messages of the conversation
            stmt = stmt.where(numbered.c.idx >= numbered.c.total - n)
        else:
            ref_idx = (
                select(numbered.c.idx)
                .where(numbered.c.id == request.ref_message_id)
                .scalar_subquery()
            )
            match request.ref_message:
                case RefMessage.AFTER:  # ref is previous -> get `n` messages AFTER it
                    stmt = stmt.where(numbered.c.idx.between(ref_idx + 1, ref_idx + n))
                case RefMessage.BEFORE:  # ref is next -> get `n` messages BEFORE it
                    stmt = stmt.where(numbered.c.idx.between(ref_idx - n, ref_idx - 1))
                case RefMessage.AROUND:  # centered around ref (included)
                    half = n // 2
                    stmt = stmt.where(
                        numbered.c.idx.between(ref_idx - half, ref_idx + (n - 1 - half))
                    )

        stmt = stmt.order_by(numbered.c.idx.asc())
        rows = (await session.execute(stmt)).mappings().all()

        attachments_by_msg: dict[str, list[MessageAttachmentData]] = {}
        msg_usage_map: dict[str, dict] = {}
        active_currency = dynamic_settings.currency
        if rows:
            msg_ids = [r["id"] for r in rows]
            msg_usage_map = await get_message_usage_map(msg_ids)
            att_rows = (
                await session.execute(
                    select(
                        MessageAttachment.message_id,
                        MessageAttachment.filename,
                        Attachment,
                    )
                    .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
                    .where(MessageAttachment.message_id.in_(msg_ids))
                )
            ).all()
            att_usage = await get_attachment_costs_map(
                [att.id for _, _, att in att_rows if att.is_generated]
            )
            for msg_id, filename, att in att_rows:
                a_info = att_usage.get(att.id)
                attachments_by_msg.setdefault(msg_id, []).append(
                    MessageAttachmentData(
                        id=att.id,
                        filename=filename,
                        mime_type=att.mime_type,
                        size=att.file_size,
                        width=att.width,
                        height=att.height,
                        is_generated=att.is_generated,
                        source=att.source,
                        cost=a_info["cost"] if a_info else None,
                        currency=a_info["currency"] if a_info else None,
                        input_tokens=a_info["input_tokens"] if a_info else None,
                        output_tokens=a_info["output_tokens"] if a_info else None,
                        model=a_info["model"] if a_info else None,
                    )
                )

    result_list: list[MessageData] = []
    for row in rows:
        row_dict = dict(row)
        row_dict.pop("prev_role", None)
        prev_toks = row_dict.pop("prev_token_count", None)
        prev_cost = row_dict.pop("prev_cost", None)

        usage_payload = msg_usage_map.get(row_dict["id"])
        if usage_payload is None and row_dict["role"] == "assistant":
            out_toks = row_dict.get("token_count")
            out_cost = row_dict.get("cost")
            if out_toks is not None or out_cost is not None:
                in_toks = int(prev_toks or 0) if row["prev_role"] == "user" else 0
                in_cost = float(prev_cost or 0.0) if row["prev_role"] == "user" else 0.0
                usage_payload = {
                    "input_tokens": in_toks,
                    "output_tokens": int(out_toks or 0),
                    "thoughts_tokens": 0,
                    "cost": round(in_cost + float(out_cost or 0.0), 8),
                    "currency": active_currency,
                }

        result_list.append(
            MessageData.model_validate(
                {
                    **row_dict,
                    "usage": usage_payload,
                    "attachments": attachments_by_msg.get(row_dict["id"], []),
                }
            )
        )
    return result_list
