import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update

from ratatosk.core.currency import currency_manager
from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.db.models import ApiKey, UsageLog
from ratatosk.db.session import async_session_maker


def _lookup_google_pricing(model: str) -> tuple[float, float]:
    """Return `(input_per_1m_usd, output_per_1m_usd)` for a Google model ID."""
    clean_id = model.strip().removeprefix("models/").removeprefix("google/")
    try:
        from ratatosk.providers.google.provider import get_google_models_registry

        registry = get_google_models_registry(force_update=False)
        models = registry.get("models", {}) if isinstance(registry, dict) else {}
        if not isinstance(models, dict):
            return 0.0, 0.0
        entry = models.get(clean_id)
        if entry is None:
            # Prefer the longest matching model prefix (deterministic across dict order)
            for k in sorted(models.keys(), key=len, reverse=True):
                if clean_id.startswith(k):
                    entry = models[k]
                    break
        if not isinstance(entry, dict):
            return 0.0, 0.0
        pricing = entry.get("pricing") or {}
        in_rate = float(pricing.get("input_per_1m") or 0.0)
        out_rate = float(pricing.get("output_per_1m") or 0.0)
        return in_rate, out_rate
    except Exception:  # noqa: BLE001
        return 0.0, 0.0


def _lookup_openai_compatible_pricing(provider: str) -> tuple[float, float]:
    """Return `(input_per_1m_usd, output_per_1m_usd)` configured on an OpenAI-compatible provider."""
    cfg = dynamic_settings.get_openai_compatible_provider(provider)
    if cfg is None:
        return 0.0, 0.0
    return (
        float(cfg.input_price_per_1m or 0.0),
        float(cfg.output_price_per_1m or 0.0),
    )


async def compute_model_cost_usd(
    provider: str,
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    thoughts_tokens: int = 0,
) -> float:
    """Compute canonical USD cost from token counts and provider registry pricing."""
    if provider == "google":
        in_rate, out_rate = await asyncio.to_thread(_lookup_google_pricing, model)
        total_out = max(0, int(output_tokens)) + max(0, int(thoughts_tokens))
    else:
        in_rate, out_rate = _lookup_openai_compatible_pricing(provider)
        # OpenAI-compatible completion_tokens already includes reasoning_tokens
        total_out = max(0, int(output_tokens))

    total_in = max(0, int(input_tokens))
    usd = (in_rate * total_in + out_rate * total_out) / 1_000_000.0
    return round(usd, 8)


def convert_usd_to_active_currency(cost_usd: float) -> tuple[float, str]:
    """Convert canonical USD cost into `dynamic_settings.currency`."""
    converted = round(currency_manager.auto_convert(float(cost_usd or 0.0)), 8)
    return converted, dynamic_settings.currency


async def record_usage_log(
    *,
    user_id: str | None = None,
    api_key_id: str | None = None,
    provider: str,
    model: str,
    operation_type: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    thoughts_tokens: int = 0,
    cost_usd: float | None = None,
    conversation_id: str | None = None,
    message_id: str | None = None,
    attachment_id: str | None = None,
) -> UsageLog | None:
    """Persist a telemetry/cost entry in `usage_logs` and atomically update `ApiKey.spent_usd`."""
    if not user_id and not api_key_id:
        return None

    clean_model = model.strip().removeprefix("models/")
    resolved_usd = (
        round(float(cost_usd), 8)
        if cost_usd is not None
        else await compute_model_cost_usd(
            provider,
            clean_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thoughts_tokens=thoughts_tokens,
        )
    )

    entry = UsageLog(
        user_id=user_id,
        api_key_id=api_key_id,
        conversation_id=conversation_id,
        message_id=message_id,
        attachment_id=attachment_id,
        provider=provider,
        model=clean_model,
        operation_type=operation_type,
        input_tokens=max(0, int(input_tokens)),
        output_tokens=max(0, int(output_tokens)),
        thoughts_tokens=max(0, int(thoughts_tokens)),
        cost_usd=resolved_usd,
    )
    async with async_session_maker() as session:
        session.add(entry)
        if api_key_id and resolved_usd > 0.0:
            await session.execute(
                update(ApiKey)
                .where(ApiKey.id == api_key_id)
                .values(spent_usd=ApiKey.spent_usd + resolved_usd)
            )
        await session.commit()
        await session.refresh(entry)
    return entry


async def get_api_key_period_spend_usd(
    api_key_id: str, *, since: datetime
) -> float:
    """Return canonical USD spend for one API key since `since` (UTC)."""
    async with async_session_maker() as session:
        val = (
            await session.execute(
                select(func.coalesce(func.sum(UsageLog.cost_usd), 0.0)).where(
                    UsageLog.api_key_id == api_key_id,
                    UsageLog.created_at >= since,
                )
            )
        ).scalar()
    return round(float(val or 0.0), 8)


async def get_usage_summary(
    *,
    user_id: str | None = None,
    api_key_id: str | None = None,
    days: int | None = 30,
) -> dict[str, Any]:
    """Aggregate usage & cost breakdown by model, provider, operation_type, and API key."""
    filters = []
    if user_id is not None:
        filters.append(UsageLog.user_id == user_id)
    if api_key_id is not None:
        filters.append(UsageLog.api_key_id == api_key_id)
    since_dt: datetime | None = None
    if days is not None and days > 0:
        since_dt = datetime.now(UTC) - timedelta(days=days)
        filters.append(UsageLog.created_at >= since_dt)

    async with async_session_maker() as session:
        tot_row = (
            await session.execute(
                select(
                    func.count(UsageLog.id),
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                ).where(*filters)
            )
        ).one()

        def _group_query(col):
            return (
                select(
                    col,
                    func.count(UsageLog.id),
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(*filters)
                .group_by(col)
                .order_by(func.coalesce(func.sum(UsageLog.cost_usd), 0.0).desc())
            )

        by_model_rows = (await session.execute(_group_query(UsageLog.model))).all()
        by_provider_rows = (await session.execute(_group_query(UsageLog.provider))).all()
        by_op_rows = (await session.execute(_group_query(UsageLog.operation_type))).all()
        by_key_rows = (await session.execute(_group_query(UsageLog.api_key_id))).all()

    def _fmt_bucket(rows, key_name: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k, cnt, in_t, out_t, th_t, usd in rows:
            f_usd = round(float(usd or 0.0), 8)
            conv, cur = convert_usd_to_active_currency(f_usd)
            out.append(
                {
                    key_name: str(k) if k is not None else None,
                    "requests": int(cnt or 0),
                    "input_tokens": int(in_t or 0),
                    "output_tokens": int(out_t or 0),
                    "thoughts_tokens": int(th_t or 0),
                    "cost_usd": f_usd,
                    "cost": conv,
                    "currency": cur,
                }
            )
        return out

    total_usd = round(float(tot_row[4] or 0.0), 8)
    total_conv, currency = convert_usd_to_active_currency(total_usd)
    return {
        "window_days": days,
        "since": since_dt.isoformat() if since_dt else None,
        "requests": int(tot_row[0] or 0),
        "input_tokens": int(tot_row[1] or 0),
        "output_tokens": int(tot_row[2] or 0),
        "thoughts_tokens": int(tot_row[3] or 0),
        "total_tokens": int(tot_row[1] or 0) + int(tot_row[2] or 0) + int(tot_row[3] or 0),
        "cost_usd": total_usd,
        "cost": total_conv,
        "currency": currency,
        "by_model": _fmt_bucket(by_model_rows, "model"),
        "by_provider": _fmt_bucket(by_provider_rows, "provider"),
        "by_operation": _fmt_bucket(by_op_rows, "operation_type"),
        "by_api_key": _fmt_bucket(by_key_rows, "api_key_id"),
    }


async def link_usage_logs_to_message(
    log_ids: Sequence[str],
    *,
    conversation_id: str | None,
    message_id: str | None,
) -> None:
    """Backfill `conversation_id` and `message_id` onto usage logs created mid-turn (e.g. generated images)."""
    ids = [lid for lid in log_ids if lid]
    if not ids or (not conversation_id and not message_id):
        return

    values: dict[str, Any] = {}
    if conversation_id:
        values["conversation_id"] = conversation_id
    if message_id:
        values["message_id"] = message_id

    async with async_session_maker() as session:
        await session.execute(
            update(UsageLog).where(UsageLog.id.in_(ids)).values(**values)
        )
        await session.commit()


async def get_conversation_costs_map(
    conversation_ids: Sequence[str],
) -> dict[str, float]:
    """Return converted total cost per `conversation_id` in active currency."""
    ids = [cid for cid in conversation_ids if cid]
    if not ids:
        return {}

    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(
                    UsageLog.conversation_id,
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.conversation_id.in_(ids))
                .group_by(UsageLog.conversation_id)
            )
        ).all()

    return {
        str(cid): convert_usd_to_active_currency(float(usd or 0.0))[0]
        for cid, usd in rows
        if cid
    }


async def get_conversation_cost_breakdown(
    conversation_id: str,
) -> tuple[float, dict[str, float], str]:
    """Return `(total_cost, breakdown_by_operation, currency)` for a single conversation."""
    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(
                    UsageLog.operation_type,
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.conversation_id == conversation_id)
                .group_by(UsageLog.operation_type)
            )
        ).all()

    breakdown: dict[str, float] = {}
    total_usd = 0.0
    for op_type, usd in rows:
        f_usd = float(usd or 0.0)
        total_usd += f_usd
        breakdown[str(op_type)] = convert_usd_to_active_currency(f_usd)[0]

    total_conv, currency = convert_usd_to_active_currency(total_usd)
    return total_conv, breakdown, currency


async def get_attachment_costs_map(
    attachment_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Return usage details (`cost`, `currency`, `input_tokens`, `output_tokens`, `model`) per `attachment_id`."""
    ids = [aid for aid in attachment_ids if aid]
    if not ids:
        return {}

    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(
                    UsageLog.attachment_id,
                    func.max(UsageLog.model),
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.attachment_id.in_(ids))
                .group_by(UsageLog.attachment_id)
            )
        ).all()

    out: dict[str, dict[str, Any]] = {}
    for aid, mdl, in_t, out_t, th_t, usd in rows:
        if not aid:
            continue
        conv_cost, currency = convert_usd_to_active_currency(float(usd or 0.0))
        out[str(aid)] = {
            "model": str(mdl) if mdl else None,
            "input_tokens": int(in_t or 0),
            "output_tokens": int(out_t or 0) + int(th_t or 0),
            "cost": conv_cost,
            "currency": currency,
        }
    return out


async def get_message_usage_map(
    message_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Return aggregated turn usage (`input_tokens`, `output_tokens`, `thoughts_tokens`, `cost`, `currency`) per `message_id`."""
    ids = [mid for mid in message_ids if mid]
    if not ids:
        return {}

    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(
                    UsageLog.message_id,
                    UsageLog.operation_type,
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                )
                .where(UsageLog.message_id.in_(ids))
                .group_by(UsageLog.message_id, UsageLog.operation_type)
            )
        ).all()

    acc: dict[str, dict[str, Any]] = {}
    for mid, op_type, in_t, out_t, th_t, usd in rows:
        if not mid:
            continue
        s_mid = str(mid)
        entry = acc.setdefault(
            s_mid,
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "thoughts_tokens": 0,
                "cost_usd": 0.0,
            },
        )
        entry["cost_usd"] += float(usd or 0.0)
        if op_type == "chat":
            entry["input_tokens"] += int(in_t or 0)
            entry["output_tokens"] += int(out_t or 0)
            entry["thoughts_tokens"] += int(th_t or 0)

    out: dict[str, dict[str, Any]] = {}
    for mid, data in acc.items():
        conv_cost, currency = convert_usd_to_active_currency(data["cost_usd"])
        out[mid] = {
            "input_tokens": data["input_tokens"],
            "output_tokens": data["output_tokens"],
            "thoughts_tokens": data["thoughts_tokens"],
            "cost": conv_cost,
            "currency": currency,
        }
    return out
