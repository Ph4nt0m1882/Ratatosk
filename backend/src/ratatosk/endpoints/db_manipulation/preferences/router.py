import hashlib
import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import User, UserPreference
from ratatosk.db.session import async_session_maker

router = APIRouter(prefix="/preferences", tags=["User Preferences"])

_SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,118}$")
MAX_PREFERENCE_BYTES = 512 * 1024


def _normalize_key(raw: str) -> str:
    clean = raw.strip().lstrip("/")
    if not clean or ".." in clean or not _SAFE_KEY_RE.match(clean):
        raise HTTPException(
            status_code=400,
            detail="Invalid preference key (allowed: letters, digits, '.', '_', '-', '/').",
        )
    return clean


class PreferenceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: str
    format: str
    content_hash: str
    updated_at: AwareDatetime


class PreferenceData(PreferenceSummary):
    content: str
    created_at: AwareDatetime


class PreferenceUpsertRequest(BaseModel):
    content: str = Field(..., max_length=MAX_PREFERENCE_BYTES)
    format: Literal["yaml", "json", "text"] = "yaml"


@router.get("", response_model=list[PreferenceSummary])
async def list_preferences(
    user: Annotated[User, Depends(get_current_user)],
):
    """List synced preference files belonging to the current user."""
    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(UserPreference)
                .where(UserPreference.user_id == user.id)
                .order_by(UserPreference.key.asc())
            )
        ).scalars().all()
        return [PreferenceSummary.model_validate(r) for r in rows]


@router.get("/{key:path}", response_model=PreferenceData)
async def get_preference(
    key: str,
    user: Annotated[User, Depends(get_current_user)],
):
    """Fetch one synced preference file (e.g. `model.yaml`) for the current user."""
    clean_key = _normalize_key(key)
    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(UserPreference).where(
                    UserPreference.user_id == user.id,
                    UserPreference.key == clean_key,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(
                status_code=404, detail=f"Preference '{clean_key}' not found."
            )
        return PreferenceData.model_validate(row)


@router.put("/{key:path}", response_model=PreferenceData)
async def upsert_preference(
    key: str,
    payload: PreferenceUpsertRequest,
    user: Annotated[User, Depends(get_current_user)],
):
    """Create or update a synced preference file for the current user."""
    clean_key = _normalize_key(key)
    digest = hashlib.sha256(payload.content.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)

    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(UserPreference).where(
                    UserPreference.user_id == user.id,
                    UserPreference.key == clean_key,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = UserPreference(
                user_id=user.id,
                key=clean_key,
                format=payload.format,
                content=payload.content,
                content_hash=digest,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        else:
            row.format = payload.format
            row.content = payload.content
            row.content_hash = digest
            row.updated_at = now
        await session.commit()
        await session.refresh(row)
        return PreferenceData.model_validate(row)


@router.delete("/{key:path}")
async def delete_preference(
    key: str,
    user: Annotated[User, Depends(get_current_user)],
):
    """Remove a synced preference file from the database (keeps local files untouched)."""
    clean_key = _normalize_key(key)
    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(UserPreference).where(
                    UserPreference.user_id == user.id,
                    UserPreference.key == clean_key,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return {"deleted": False, "key": clean_key}
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "key": clean_key}
