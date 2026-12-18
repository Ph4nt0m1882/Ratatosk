import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ratatosk.core.security import get_current_user
from ratatosk.db.models import Rule, User
from ratatosk.db.session import async_session_maker
from ratatosk.providers.customizations_context import (
    RuleTriggerMode,
    normalize_customization_slug,
    parse_markdown_rule,
)
from ratatosk.providers.embeddings import embed_texts

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rules", tags=["Rules"])


class RuleData(BaseModel):
    id: str
    user_id: str | None
    is_global: bool
    name: str
    description: str | None
    content: str
    trigger_mode: str
    application_rules: str | None
    file_patterns: list[str]
    target_tasks: list[str]
    has_embedding: bool
    embedding_model: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class RuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    description: str | None = None
    content: str = Field(..., min_length=1)
    trigger_mode: RuleTriggerMode = "always"
    application_rules: str | None = None
    file_patterns: list[str] = Field(default_factory=list)
    target_tasks: list[str] = Field(default_factory=list)
    is_active: bool = True
    is_global: bool = False


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    content: str | None = Field(default=None, min_length=1)
    trigger_mode: RuleTriggerMode | None = None
    application_rules: str | None = None
    file_patterns: list[str] | None = None
    target_tasks: list[str] | None = None
    is_active: bool | None = None


class MarkdownFileItem(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)


class RuleMarkdownImportRequest(BaseModel):
    files: list[MarkdownFileItem] = Field(..., min_length=1)
    is_global: bool = False
    overwrite_existing: bool = True


def _to_rule_data(rule: Rule) -> RuleData:
    return RuleData(
        id=rule.id,
        user_id=rule.user_id,
        is_global=rule.user_id is None,
        name=rule.name,
        description=rule.description,
        content=rule.content,
        trigger_mode=rule.trigger_mode,
        application_rules=rule.application_rules,
        file_patterns=list(rule.file_patterns or []),
        target_tasks=list(rule.target_tasks or []),
        has_embedding=bool(rule.embedding),
        embedding_model=rule.embedding_model,
        is_active=bool(rule.is_active),
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


async def _compute_rule_embedding_if_needed(
    *,
    trigger_mode: str,
    name: str,
    application_rules: str | None,
    description: str | None,
    user_id: str | None,
) -> tuple[list[float] | None, str | None]:
    if trigger_mode != "auto":
        return None, None
    source_text = (application_rules or description or name).strip()
    if not source_text:
        return None, None
    try:
        vecs, model_id = await embed_texts(
            [source_text],
            user_id=user_id,
        )
        if vecs:
            return vecs[0], model_id
    except Exception:
        logger.debug("Rule created/updated without auto embedding", exc_info=True)
    return None, None


@router.get("/list")
async def list_rules_endpoint(
    user: Annotated[User, Depends(get_current_user)],
    only_active: bool = False,
    include_global: bool = True,
    all_users: bool = False,
) -> list[RuleData]:
    stmt = select(Rule)
    if all_users:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")
    elif include_global:
        stmt = stmt.where(or_(Rule.user_id == user.id, Rule.user_id.is_(None)))
    else:
        stmt = stmt.where(Rule.user_id == user.id)

    if only_active:
        stmt = stmt.where(Rule.is_active == True)

    stmt = stmt.order_by(Rule.user_id.is_not(None).asc(), Rule.name.asc())
    async with async_session_maker() as session:
        rows = (await session.execute(stmt)).scalars().all()
    return [_to_rule_data(r) for r in rows]


@router.post("")
async def create_rule_endpoint(
    data: RuleCreate,
    user: Annotated[User, Depends(get_current_user)],
) -> RuleData:
    if data.is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can create global rules.",
        )

    owner_id = None if data.is_global else user.id
    slug = normalize_customization_slug(data.name, fallback="rule")
    clean_patterns = [p.strip() for p in data.file_patterns if p.strip()]
    clean_tasks = [t.strip().lower() for t in data.target_tasks if t.strip()]

    async with async_session_maker() as session:
        cond = (
            Rule.user_id.is_(None)
            if owner_id is None
            else (Rule.user_id == owner_id)
        )
        dup = (
            await session.execute(select(Rule).where(cond, Rule.name == slug))
        ).scalar_one_or_none()
        if dup is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Rule '{slug}' already exists.",
            )

        vec, emb_model = await _compute_rule_embedding_if_needed(
            trigger_mode=data.trigger_mode,
            name=slug,
            application_rules=data.application_rules,
            description=data.description,
            user_id=user.id,
        )
        rule = Rule(
            user_id=owner_id,
            name=slug,
            description=data.description.strip() if data.description else None,
            content=data.content.strip(),
            trigger_mode=data.trigger_mode,
            application_rules=(
                data.application_rules.strip() if data.application_rules else None
            ),
            file_patterns=clean_patterns or None,
            target_tasks=clean_tasks or None,
            embedding=vec,
            embedding_model=emb_model,
            is_active=data.is_active,
        )
        session.add(rule)
        await session.commit()
        await session.refresh(rule)
        return _to_rule_data(rule)


@router.post("/import")
async def import_markdown_rules_endpoint(
    request: RuleMarkdownImportRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> list[RuleData]:
    if request.is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can import global rules.",
        )

    owner_id = None if request.is_global else user.id
    saved: list[Rule] = []

    async with async_session_maker() as session:
        for item in request.files:
            parsed = parse_markdown_rule(item.filename, item.content)
            if not parsed.content.strip():
                continue
            cond = (
                Rule.user_id.is_(None)
                if owner_id is None
                else (Rule.user_id == owner_id)
            )
            existing = (
                await session.execute(
                    select(Rule).where(cond, Rule.name == parsed.name)
                )
            ).scalar_one_or_none()

            vec, emb_model = await _compute_rule_embedding_if_needed(
                trigger_mode=parsed.trigger_mode,
                name=parsed.name,
                application_rules=parsed.application_rules,
                description=parsed.description,
                user_id=user.id,
            )

            if existing is not None:
                if not request.overwrite_existing:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Rule '{parsed.name}' already exists.",
                    )
                existing.description = parsed.description
                existing.content = parsed.content
                existing.trigger_mode = parsed.trigger_mode
                existing.application_rules = parsed.application_rules
                existing.file_patterns = parsed.file_patterns or None
                existing.target_tasks = parsed.target_tasks or None
                existing.embedding = vec
                existing.embedding_model = emb_model
                existing.is_active = parsed.is_active
                existing.updated_at = datetime.now(UTC)
                await session.flush()
                saved.append(existing)
            else:
                new_rule = Rule(
                    user_id=owner_id,
                    name=parsed.name,
                    description=parsed.description,
                    content=parsed.content,
                    trigger_mode=parsed.trigger_mode,
                    application_rules=parsed.application_rules,
                    file_patterns=parsed.file_patterns or None,
                    target_tasks=parsed.target_tasks or None,
                    embedding=vec,
                    embedding_model=emb_model,
                    is_active=parsed.is_active,
                )
                session.add(new_rule)
                await session.flush()
                saved.append(new_rule)

        await session.commit()
        for r in saved:
            await session.refresh(r)

    return [_to_rule_data(r) for r in saved]


@router.patch("")
async def patch_rule_endpoint(
    rule_id: str,
    data: RuleUpdate,
    user: Annotated[User, Depends(get_current_user)],
) -> RuleData:
    async with async_session_maker() as session:
        rule = await session.get(Rule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="Rule not found")
        if rule.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Only administrators can modify global rules."
            )
        if rule.user_id is not None and rule.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        needs_reembed = False
        if data.name is not None:
            new_slug = normalize_customization_slug(data.name, fallback="rule")
            if new_slug != rule.name:
                rule.name = new_slug
                needs_reembed = True
        if data.description is not None:
            rule.description = data.description.strip() or None
            needs_reembed = True
        if data.content is not None:
            rule.content = data.content.strip()
        if data.trigger_mode is not None and data.trigger_mode != rule.trigger_mode:
            rule.trigger_mode = data.trigger_mode
            needs_reembed = True
        if data.application_rules is not None:
            rule.application_rules = data.application_rules.strip() or None
            needs_reembed = True
        if data.file_patterns is not None:
            rule.file_patterns = [p.strip() for p in data.file_patterns if p.strip()] or None
        if data.target_tasks is not None:
            rule.target_tasks = [
                t.strip().lower() for t in data.target_tasks if t.strip()
            ] or None
        if data.is_active is not None:
            rule.is_active = data.is_active

        if rule.trigger_mode != "auto":
            rule.embedding = None
            rule.embedding_model = None
        elif needs_reembed or rule.embedding is None:
            vec, emb_model = await _compute_rule_embedding_if_needed(
                trigger_mode=rule.trigger_mode,
                name=rule.name,
                application_rules=rule.application_rules,
                description=rule.description,
                user_id=user.id,
            )
            if vec is not None:
                rule.embedding = vec
                rule.embedding_model = emb_model

        rule.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(rule)
        return _to_rule_data(rule)


@router.delete("")
async def delete_rule_endpoint(
    rule_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        rule = await session.get(Rule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="Rule not found")
        if rule.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Only administrators can delete global rules."
            )
        if rule.user_id is not None and rule.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        await session.delete(rule)
        await session.commit()
    return {"status": "deleted", "id": rule_id}


@router.get("/export")
async def export_rule_markdown_endpoint(
    rule_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Export a Rule as a portable `.md` file with canonical YAML frontmatter."""
    from ratatosk.providers.skills import render_rule_markdown

    async with async_session_maker() as session:
        rule = await session.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    if rule.user_id is not None and rule.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    md = render_rule_markdown(rule)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{rule.name}.md"'},
    )
