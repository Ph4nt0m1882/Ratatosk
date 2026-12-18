import time

from sqlalchemy import select

from ratatosk.db.models import SystemPrompt
from ratatosk.db.session import async_session_maker

_SYSTEM_PROMPTS_TTL_SECONDS = 60.0
_cached_prompts: str | None = None
_cached_prompts_expires_at: float = 0.0


def invalidate_system_prompts_cache() -> None:
    """Clear the cached concatenated system prompt (call after any admin prompt mutation)."""
    global _cached_prompts, _cached_prompts_expires_at
    _cached_prompts = None
    _cached_prompts_expires_at = 0.0


async def get_final_system_prompts(*, use_cache: bool = True) -> str:
    global _cached_prompts, _cached_prompts_expires_at
    now = time.monotonic()
    if use_cache and _cached_prompts is not None and now < _cached_prompts_expires_at:
        return _cached_prompts

    async with async_session_maker() as session:
        stmt = (
            select(SystemPrompt.content)
            .where(SystemPrompt.is_active)
            .order_by(SystemPrompt.hierarchy)
        )
        results = (await session.execute(stmt)).scalars().all()
        joined = "\n\n".join(results)

    _cached_prompts = joined
    _cached_prompts_expires_at = now + _SYSTEM_PROMPTS_TTL_SECONDS
    return joined
