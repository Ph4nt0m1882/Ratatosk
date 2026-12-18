import fnmatch
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

import yaml
from sqlalchemy import or_, select

from ratatosk.db.models import Attachment, Command, Rule
from ratatosk.db.session import async_session_maker
from ratatosk.providers.embeddings import cosine_similarity, embed_texts

logger = logging.getLogger(__name__)

RuleTriggerMode = Literal["always", "auto", "manual", "scoped"]
VALID_RULE_TRIGGER_MODES = ("always", "auto", "manual", "scoped")

EmbedFn = Callable[[Sequence[str]], Awaitable[tuple[list[list[float]], str]]]

_SLUG_RE = re.compile(r"[^a-zA-Z0-9-]+")
_SLASH_CMD_RE = re.compile(r"^\s*/([a-zA-Z0-9_-]+)(?:\s+(.*))?$", re.DOTALL)


def normalize_customization_slug(raw: str, *, fallback: str = "item") -> str:
    """Normalize a rule or command name into a clean lowercase kebab-case slug (without `/` or `@`)."""
    stripped = raw.strip().lstrip("/@").strip()
    slug = _SLUG_RE.sub("-", stripped).strip("-").lower()
    return (slug or fallback)[:100]


def _split_frontmatter(markdown_text: str) -> tuple[dict[str, Any], str]:
    """Extract optional YAML frontmatter (`--- ... ---`) and Markdown body."""
    text = markdown_text.replace("\r\n", "\n").strip()
    if text.startswith("---\n"):
        end_idx = text.find("\n---", 4)
        if end_idx != -1:
            yaml_part = text[4:end_idx]
            rest = text[end_idx + 4 :].lstrip("\n").strip()
            try:
                parsed = yaml.safe_load(yaml_part)
                if isinstance(parsed, dict):
                    return parsed, rest
            except yaml.YAMLError:
                pass
    return {}, text


def _normalize_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [p.strip() for p in val.split(",") if p.strip()]
    if isinstance(val, Sequence):
        return [str(p).strip() for p in val if str(p).strip()]
    return []


@dataclass(slots=True)
class ParsedMarkdownRule:
    name: str
    description: str | None
    content: str
    trigger_mode: RuleTriggerMode
    application_rules: str | None
    file_patterns: list[str]
    target_tasks: list[str]
    is_active: bool = True


@dataclass(slots=True)
class ParsedMarkdownCommand:
    name: str
    description: str | None
    content: str
    is_active: bool = True


def parse_markdown_rule(filename: str, raw_markdown: str) -> ParsedMarkdownRule:
    """Parse a `.md` / `.mdc` rule file (compatible with `.agents/rules`, Cursor, Claude)."""
    meta, body = _split_frontmatter(raw_markdown)
    stem = PurePosixPath(filename.replace("\\", "/")).stem or "rule"
    raw_name = str(meta.get("name") or stem)
    name = normalize_customization_slug(raw_name, fallback="rule")

    desc_raw = meta.get("description")
    description = str(desc_raw).strip() if desc_raw is not None and str(desc_raw).strip() else None

    file_patterns = _normalize_str_list(
        meta.get("file_patterns") or meta.get("globs") or meta.get("files")
    )
    target_tasks = _normalize_str_list(
        meta.get("target_tasks") or meta.get("tasks") or meta.get("ai_types")
    )
    app_rules_raw = meta.get("application_rules") or meta.get("when")
    application_rules = (
        str(app_rules_raw).strip()
        if app_rules_raw is not None and str(app_rules_raw).strip()
        else None
    )

    explicit_mode = str(meta.get("trigger_mode") or meta.get("trigger") or "").strip().lower()
    if explicit_mode in VALID_RULE_TRIGGER_MODES:
        trigger_mode: RuleTriggerMode = explicit_mode  # type: ignore[assignment]
    elif file_patterns or target_tasks:
        trigger_mode = "scoped"
    elif meta.get("alwaysApply") is True or meta.get("always_apply") is True:
        trigger_mode = "always"
    elif application_rules or (meta.get("alwaysApply") is False and description):
        trigger_mode = "auto"
        if not application_rules:
            application_rules = description
    else:
        trigger_mode = "always"

    is_active = bool(meta.get("is_active", True))
    return ParsedMarkdownRule(
        name=name,
        description=description,
        content=body,
        trigger_mode=trigger_mode,
        application_rules=application_rules,
        file_patterns=file_patterns,
        target_tasks=target_tasks,
        is_active=is_active,
    )


def parse_markdown_command(filename: str, raw_markdown: str) -> ParsedMarkdownCommand:
    """Parse a `.md` slash command file (compatible with `.claude/commands/*.md`)."""
    meta, body = _split_frontmatter(raw_markdown)
    stem = PurePosixPath(filename.replace("\\", "/")).stem or "command"
    raw_name = str(meta.get("name") or stem)
    name = normalize_customization_slug(raw_name, fallback="command")
    desc_raw = meta.get("description") or meta.get("argument-hint")
    description = str(desc_raw).strip() if desc_raw is not None and str(desc_raw).strip() else None
    is_active = bool(meta.get("is_active", True))
    return ParsedMarkdownCommand(
        name=name,
        description=description,
        content=body,
        is_active=is_active,
    )


@dataclass(slots=True)
class ResolvedSlashCommand:
    name: str
    system_block: str
    effective_user_text: str


async def resolve_slash_command(
    user_id: str | None,
    raw_user_message: str | None,
) -> ResolvedSlashCommand | None:
    """Detect `/command [args]` at the start of a message and expand its template.

    Personal commands override global commands sharing the same slug.
    """
    text = (raw_user_message or "").strip()
    if not text.startswith("/"):
        return None

    m = _SLASH_CMD_RE.match(text)
    if m is None:
        return None

    slug = normalize_customization_slug(m.group(1), fallback="")
    if not slug:
        return None
    args_text = (m.group(2) or "").strip()

    owner_filter = (
        Command.user_id.is_(None)
        if not user_id
        else or_(Command.user_id == user_id, Command.user_id.is_(None))
    )
    async with async_session_maker() as session:
        rows = list(
            (
                await session.execute(
                    select(Command).where(
                        Command.is_active == True,
                        Command.name == slug,
                        owner_filter,
                    )
                )
            )
            .scalars()
            .all()
        )

    if not rows:
        try:
            from ratatosk.modules.registry import module_registry

            bundled_cmds = await module_registry.get_bundled_commands(user_id)
            matched_bundled = [
                (ctx, cmd)
                for ctx, cmd in bundled_cmds
                if cmd.is_active and cmd.name.lower() == slug.lower()
            ]
            if matched_bundled:
                # Personal module takes precedence over global module
                matched_bundled.sort(key=lambda pair: 0 if not pair[0].is_global else 1)
                _ctx, chosen_cmd = matched_bundled[0]
                template = chosen_cmd.content.strip()
                if "{{args}}" in template:
                    expanded = template.replace("{{args}}", args_text).strip()
                    sys_block = f'<active_command name="/{chosen_cmd.name}">\n{expanded}\n</active_command>'
                else:
                    sys_block = f'<active_command name="/{chosen_cmd.name}">\n{template}\n</active_command>'
                effective_user = (
                    args_text if args_text else f"Execute command /{chosen_cmd.name}"
                )
                return ResolvedSlashCommand(
                    name=chosen_cmd.name,
                    system_block=sys_block,
                    effective_user_text=effective_user,
                )
        except Exception:  # noqa: BLE001
            logger.debug("Module bundled commands lookup skipped", exc_info=True)
        return None

    # Personal command takes priority over global command
    chosen = next((c for c in rows if c.user_id == user_id), rows[0])
    template = chosen.content.strip()

    if "{{args}}" in template:
        expanded = template.replace("{{args}}", args_text).strip()
        sys_block = f'<active_command name="/{chosen.name}">\n{expanded}\n</active_command>'
        effective_user = args_text if args_text else f"Execute command /{chosen.name}"
    else:
        sys_block = f'<active_command name="/{chosen.name}">\n{template}\n</active_command>'
        effective_user = args_text if args_text else f"Execute command /{chosen.name}"

    return ResolvedSlashCommand(
        name=chosen.name,
        system_block=sys_block,
        effective_user_text=effective_user,
    )


def _matches_file_patterns(
    patterns: Sequence[str],
    attached_files: Sequence[tuple[str, str]],
) -> bool:
    """Return True if any `(filename, mime_type)` matches any glob/MIME pattern."""
    if not patterns or not attached_files:
        return False

    for raw_pat in patterns:
        pat = raw_pat.strip().lower()
        if not pat:
            continue
        for fname, mime in attached_files:
            f_low = fname.lower()
            base_low = PurePosixPath(f_low.replace("\\", "/")).name
            m_low = mime.lower()
            if "/" in pat:
                if fnmatch.fnmatchcase(m_low, pat) or fnmatch.fnmatchcase(f_low, pat):
                    return True
            else:
                norm_pat = f"*{pat}" if pat.startswith(".") else pat
                if fnmatch.fnmatchcase(base_low, norm_pat) or fnmatch.fnmatchcase(
                    f_low, norm_pat
                ):
                    return True
    return False


def _extract_manual_mentions(query_text: str) -> set[str]:
    return {
        normalize_customization_slug(m.group(1), fallback="")
        for m in re.finditer(r"(?:^|\s)@([a-zA-Z0-9_-]+)", query_text or "")
    } - {""}


async def _load_attachment_tuples(
    raw_attachments: Sequence[dict[str, Any]] | None,
) -> list[tuple[str, str]]:
    if not raw_attachments:
        return []
    pairs: list[tuple[str, str]] = []
    att_ids: list[str] = []
    filenames_by_id: dict[str, str] = {}
    for item in raw_attachments:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("id") or item.get("attachment_id") or "").strip()
        fname = str(item.get("filename") or "attachment").strip()
        mime = str(item.get("mime_type") or "").strip()
        if mime:
            pairs.append((fname, mime))
        elif aid:
            att_ids.append(aid)
            filenames_by_id[aid] = fname

    if att_ids:
        async with async_session_maker() as session:
            rows = (
                await session.execute(
                    select(Attachment.id, Attachment.mime_type).where(
                        Attachment.id.in_(att_ids)
                    )
                )
            ).all()
        for aid, mime in rows:
            pairs.append((filenames_by_id.get(aid, "attachment"), str(mime or "")))
    return pairs


async def build_rules_context_block(
    user_id: str | None,
    *,
    query_text: str | None = None,
    active_tasks: Sequence[str] | None = None,
    raw_attachments: Sequence[dict[str, Any]] | None = None,
    conversation_id: str | None = None,
    auto_top_k: int = 5,
    auto_min_score: float = 0.55,
    embed_fn: EmbedFn | None = None,
) -> str:
    """Evaluate all 4 Rule trigger modes (`always`, `auto`, `manual`, `scoped`) and build `<active_rules>`."""
    owner_filter = (
        Rule.user_id.is_(None)
        if not user_id
        else or_(Rule.user_id == user_id, Rule.user_id.is_(None))
    )
    async with async_session_maker() as session:
        rules = list(
            (
                await session.execute(
                    select(Rule)
                    .where(Rule.is_active == True, owner_filter)
                    .order_by(Rule.user_id.is_not(None).asc(), Rule.name.asc())
                )
            )
            .scalars()
            .all()
        )

    # Also include declarative rules bundled inside active Ratatosk modules (zero SQL duplication)
    try:
        from types import SimpleNamespace
        from ratatosk.modules.registry import module_registry

        bundled_rules = await module_registry.get_bundled_rules(user_id)
        for m_ctx, parsed_rule in bundled_rules:
            if not parsed_rule.is_active:
                continue
            rules.append(
                SimpleNamespace(
                    id=f"module:{m_ctx.instance_id}:rule:{parsed_rule.name}",
                    user_id=m_ctx.user_id,
                    name=parsed_rule.name,
                    description=parsed_rule.description,
                    content=parsed_rule.content,
                    trigger_mode=parsed_rule.trigger_mode,
                    application_rules=parsed_rule.application_rules,
                    file_patterns=parsed_rule.file_patterns,
                    target_tasks=parsed_rule.target_tasks,
                    embedding=None,
                    embedding_model=None,
                    is_active=True,
                )  # type: ignore[arg-type]
            )
    except Exception:  # noqa: BLE001
        logger.debug("Module bundled rules lookup skipped", exc_info=True)

    if not rules:
        return ""

    task_set = {t.strip().lower() for t in (active_tasks or ("text-generation",)) if t}
    clean_query = (query_text or "").strip()
    mentioned_names = _extract_manual_mentions(clean_query)
    attached_files = await _load_attachment_tuples(raw_attachments)

    matched_rules: list[Rule] = []
    auto_candidates: list[Rule] = []

    for rule in rules:
        mode = (rule.trigger_mode or "always").lower()
        r_tasks = {t.strip().lower() for t in (rule.target_tasks or []) if t}
        r_files = list(rule.file_patterns or [])

        if mode == "always":
            if not r_tasks or bool(r_tasks & task_set):
                matched_rules.append(rule)
        elif mode == "manual":
            if rule.name.lower() in mentioned_names:
                matched_rules.append(rule)
        elif mode == "scoped":
            task_ok = bool(r_tasks & task_set) if r_tasks else True
            file_ok = _matches_file_patterns(r_files, attached_files) if r_files else True
            if (r_tasks or r_files) and task_ok and file_ok:
                matched_rules.append(rule)
        elif mode == "auto" and rule.embedding and (not r_tasks or bool(r_tasks & task_set)):
            auto_candidates.append(rule)

    if auto_candidates and clean_query:
        try:
            if embed_fn is not None:
                vecs, q_model = await embed_fn([clean_query[:2000]])
            else:
                vecs, q_model = await embed_texts(
                    [clean_query[:2000]],
                    user_id=user_id,
                    conversation_id=conversation_id,
                )
            if vecs:
                q_vec = vecs[0]
                scored: list[tuple[float, Rule]] = []
                for cand in auto_candidates:
                    if (
                        cand.embedding
                        and len(cand.embedding) == len(q_vec)
                        and (
                            not q_model
                            or not cand.embedding_model
                            or cand.embedding_model == q_model
                        )
                    ):
                        sim = cosine_similarity(q_vec, cand.embedding)
                        if sim >= auto_min_score:
                            scored.append((sim, cand))
                scored.sort(key=lambda item: (-item[0], item[1].name))
                matched_rules.extend(r for _, r in scored[:auto_top_k])
        except Exception:
            logger.debug("Auto rule vector lookup skipped", exc_info=True)

    if not matched_rules:
        return ""

    # Deduplicate by rule ID while preserving order (global first, then personal)
    seen_ids: set[str] = set()
    has_auto = any((r.trigger_mode or "").lower() == "auto" for r in matched_rules)
    lines: list[str] = ["<active_rules>"]
    if has_auto:
        lines.append(
            'Rules with mode="always", "manual", or "scoped" are mandatory. '
            'Rules with mode="auto" are semantic candidates: apply an auto rule ONLY if '
            'the user request genuinely matches its `when` condition; otherwise ignore it completely.'
        )
    for r in matched_rules:
        if r.id in seen_ids or not r.content.strip():
            continue
        seen_ids.add(r.id)
        scope_tag = "global" if r.user_id is None else "user"
        when_attr = ""
        if (r.trigger_mode or "").lower() == "auto":
            cond_txt = (r.application_rules or r.description or "").replace('"', "'").strip()
            if cond_txt:
                when_attr = f' when="{cond_txt}"'
        lines.append(
            f'<rule name="{r.name}" scope="{scope_tag}" mode="{r.trigger_mode}"{when_attr}>'
        )
        lines.append(r.content.strip())
        lines.append("</rule>")
    lines.append("</active_rules>")

    return "\n".join(lines) if len(lines) > 2 else ""


async def get_task_scoped_rules_prompt(
    user_id: str | None,
    *,
    task: str,
) -> str:
    """Return active global + personal rules specifically targeting an AI task (e.g. `text-to-image`)."""
    target = task.strip().lower()
    if not target:
        return ""

    owner_filter = (
        Rule.user_id.is_(None)
        if not user_id
        else or_(Rule.user_id == user_id, Rule.user_id.is_(None))
    )
    async with async_session_maker() as session:
        rows = list(
            (
                await session.execute(
                    select(Rule)
                    .where(Rule.is_active == True, owner_filter)
                    .order_by(Rule.user_id.is_not(None).asc(), Rule.name.asc())
                )
            )
            .scalars()
            .all()
        )

    matched = [
        r
        for r in rows
        if target in {t.strip().lower() for t in (r.target_tasks or []) if t}
        and not (r.file_patterns or [])
        and r.content.strip()
    ]
    if not matched:
        return ""

    parts = [f"- [{r.name}]: {r.content.strip()}" for r in matched]
    return "Mandatory generation rules:\n" + "\n".join(parts)
