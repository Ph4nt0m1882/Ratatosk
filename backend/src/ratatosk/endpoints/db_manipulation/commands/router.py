from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import Command, User
from ratatosk.db.session import async_session_maker
from ratatosk.providers.customizations_context import (
    normalize_customization_slug,
    parse_markdown_command,
)

router = APIRouter(prefix="/commands", tags=["Commands"])


class CommandData(BaseModel):
    id: str
    user_id: str | None
    is_global: bool
    name: str
    description: str | None
    content: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CommandCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = None
    content: str = Field(..., min_length=1)
    is_active: bool = True
    is_global: bool = False


class CommandUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    content: str | None = Field(default=None, min_length=1)
    is_active: bool | None = None


class MarkdownCommandFileItem(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)


class CommandMarkdownImportRequest(BaseModel):
    files: list[MarkdownCommandFileItem] = Field(..., min_length=1)
    is_global: bool = False
    overwrite_existing: bool = True


def _to_command_data(cmd: Command) -> CommandData:
    return CommandData(
        id=cmd.id,
        user_id=cmd.user_id,
        is_global=cmd.user_id is None,
        name=cmd.name,
        description=cmd.description,
        content=cmd.content,
        is_active=bool(cmd.is_active),
        created_at=cmd.created_at,
        updated_at=cmd.updated_at,
    )


@router.get("/list")
async def list_commands_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    only_active: bool = False,
    include_global: bool = True,
    all_users: bool = False,
) -> list[CommandData]:
    stmt = select(Command)
    if all_users:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")
    elif include_global:
        stmt = stmt.where(or_(Command.user_id == user.id, Command.user_id.is_(None)))
    else:
        stmt = stmt.where(Command.user_id == user.id)

    if only_active:
        stmt = stmt.where(Command.is_active == True)

    stmt = stmt.order_by(Command.user_id.is_not(None).asc(), Command.name.asc())
    async with async_session_maker() as session:
        rows = (await session.execute(stmt)).scalars().all()
    return [_to_command_data(c) for c in rows]


@router.post("")
async def create_command_endpoint(
    data: CommandCreate,
    user: Annotated[User, Depends(get_current_user)],
) -> CommandData:
    if data.is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can create global commands.",
        )

    owner_id = None if data.is_global else user.id
    slug = normalize_customization_slug(data.name, fallback="command")

    async with async_session_maker() as session:
        cond = (
            Command.user_id.is_(None)
            if owner_id is None
            else (Command.user_id == owner_id)
        )
        dup = (
            await session.execute(select(Command).where(cond, Command.name == slug))
        ).scalar_one_or_none()
        if dup is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Command '/{slug}' already exists.",
            )

        cmd = Command(
            user_id=owner_id,
            name=slug,
            description=data.description.strip() if data.description else None,
            content=data.content.strip(),
            is_active=data.is_active,
        )
        session.add(cmd)
        await session.commit()
        await session.refresh(cmd)
        return _to_command_data(cmd)


@router.post("/import")
async def import_markdown_commands_endpoint(
    request: CommandMarkdownImportRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> list[CommandData]:
    if request.is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can import global commands.",
        )

    owner_id = None if request.is_global else user.id
    saved: list[Command] = []

    async with async_session_maker() as session:
        for item in request.files:
            parsed = parse_markdown_command(item.filename, item.content)
            if not parsed.content.strip():
                continue
            cond = (
                Command.user_id.is_(None)
                if owner_id is None
                else (Command.user_id == owner_id)
            )
            existing = (
                await session.execute(
                    select(Command).where(cond, Command.name == parsed.name)
                )
            ).scalar_one_or_none()

            if existing is not None:
                if not request.overwrite_existing:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Command '/{parsed.name}' already exists.",
                    )
                existing.description = parsed.description
                existing.content = parsed.content
                existing.is_active = parsed.is_active
                existing.updated_at = datetime.now(UTC)
                await session.flush()
                saved.append(existing)
            else:
                new_cmd = Command(
                    user_id=owner_id,
                    name=parsed.name,
                    description=parsed.description,
                    content=parsed.content,
                    is_active=parsed.is_active,
                )
                session.add(new_cmd)
                await session.flush()
                saved.append(new_cmd)

        await session.commit()
        for c in saved:
            await session.refresh(c)

    return [_to_command_data(c) for c in saved]


@router.patch("")
async def patch_command_endpoint(
    command_id: str,
    data: CommandUpdate,
    user: Annotated[User, Depends(get_current_user)],
) -> CommandData:
    async with async_session_maker() as session:
        cmd = await session.get(Command, command_id)
        if cmd is None:
            raise HTTPException(status_code=404, detail="Command not found")
        if cmd.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can modify global commands.",
            )
        if cmd.user_id is not None and cmd.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        if data.name is not None:
            cmd.name = normalize_customization_slug(data.name, fallback="command")
        if data.description is not None:
            cmd.description = data.description.strip() or None
        if data.content is not None:
            cmd.content = data.content.strip()
        if data.is_active is not None:
            cmd.is_active = data.is_active

        cmd.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(cmd)
        return _to_command_data(cmd)


@router.delete("")
async def delete_command_endpoint(
    command_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        cmd = await session.get(Command, command_id)
        if cmd is None:
            raise HTTPException(status_code=404, detail="Command not found")
        if cmd.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can delete global commands.",
            )
        if cmd.user_id is not None and cmd.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        await session.delete(cmd)
        await session.commit()
    return {"status": "deleted", "id": command_id}


@router.get("/export")
async def export_command_markdown_endpoint(
    command_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Export a Slash Command as a portable `.md` file with canonical YAML frontmatter."""
    from ratatosk.providers.skills import render_command_markdown

    async with async_session_maker() as session:
        cmd = await session.get(Command, command_id)
    if cmd is None:
        raise HTTPException(status_code=404, detail="Command not found")
    if cmd.user_id is not None and cmd.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    md = render_command_markdown(cmd)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{cmd.name}.md"'},
    )
