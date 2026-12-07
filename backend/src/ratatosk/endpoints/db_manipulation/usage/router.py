from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import Conversation, UsageLog, User
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import (
    convert_usd_to_active_currency,
    get_conversation_cost_breakdown,
)

router = APIRouter(prefix="/usage", tags=["Usage & Costs"])


@router.get("/summary")
async def get_usage_summary(
    user: Annotated[User, Depends(get_current_user)],
    user_id: str | None = None,
) -> dict[str, Any]:
    target_user_id = user.id
    if user_id and user_id != user.id:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")
        target_user_id = user_id

    async with async_session_maker() as session:
        by_op_rows = (
            await session.execute(
                select(
                    UsageLog.operation_type,
                    func.count(UsageLog.id),
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.user_id == target_user_id)
                .group_by(UsageLog.operation_type)
            )
        ).all()

        by_model_rows = (
            await session.execute(
                select(
                    UsageLog.provider,
                    UsageLog.model,
                    func.count(UsageLog.id),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.user_id == target_user_id)
                .group_by(UsageLog.provider, UsageLog.model)
                .order_by(func.sum(UsageLog.cost_usd).desc())
            )
        ).all()

    total_usd = 0.0
    by_operation: dict[str, dict[str, Any]] = {}
    for op_type, cnt, in_t, out_t, th_t, usd in by_op_rows:
        f_usd = float(usd or 0.0)
        total_usd += f_usd
        conv_cost, _ = convert_usd_to_active_currency(f_usd)
        by_operation[str(op_type)] = {
            "count": int(cnt),
            "input_tokens": int(in_t),
            "output_tokens": int(out_t),
            "thoughts_tokens": int(th_t),
            "cost": conv_cost,
        }

    by_model = [
        {
            "provider": str(prov),
            "model": str(mdl),
            "count": int(cnt),
            "cost": convert_usd_to_active_currency(float(usd or 0.0))[0],
        }
        for prov, mdl, cnt, usd in by_model_rows
    ]

    total_converted, currency = convert_usd_to_active_currency(total_usd)
    return {
        "user_id": target_user_id,
        "total_cost": total_converted,
        "currency": currency,
        "by_operation": by_operation,
        "by_model": by_model,
    }


@router.get("/conversation")
async def get_conversation_usage(
    conversation_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    conv = await Conversation.get_by_id(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    total_cost, breakdown, currency = await get_conversation_cost_breakdown(
        conversation_id
    )
    return {
        "conversation_id": conversation_id,
        "total_cost": total_cost,
        "currency": currency,
        "by_operation": breakdown,
    }
