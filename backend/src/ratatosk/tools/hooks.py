import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any, Literal

from sqlalchemy import or_, select

from ratatosk.db.models import Hook
from ratatosk.db.session import async_session_maker
from ratatosk.providers.schemas import HookEvent, ToolConfirmationEvent
from ratatosk.tools.builtin import ToolExecutionResult

logger = logging.getLogger(__name__)

HookEventType = Literal["pre_tool_use", "post_tool_use"]
HookActionType = Literal["allow", "block", "confirm", "log"]

VALID_HOOK_EVENTS: tuple[str, ...] = ("pre_tool_use", "post_tool_use")
VALID_HOOK_ACTIONS: tuple[str, ...] = ("allow", "block", "confirm", "log")
DEFAULT_CONFIRMATION_TIMEOUT_SECONDS = 120.0

_VALID_OPS = (
    "==",
    "!=",
    ">=",
    "<=",
    ">",
    "<",
    "contains",
    "startswith",
    "endswith",
    "matches",
    "regex",
)
_ATOM_RE = re.compile(
    r"^(?:(NOT)\s+)?([a-zA-Z_][a-zA-Z0-9_.]*)\s+"
    r"(==|!=|>=|<=|>|<|contains|startswith|endswith|matches|regex)\s+(.+)$",
    re.IGNORECASE,
)
_LHS_ALLOWED_PREFIXES = ("arg.", "result.")
_LHS_ALLOWED_EXACT = {"tool_name", "is_admin", "args", "result"}

HOOK_PRESET_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "confirm-delete-conversation",
        "name": "Confirm conversation deletion",
        "tool_pattern": "manage_conversation",
        "event": "pre_tool_use",
        "action": "confirm",
        "condition": 'arg.action == "delete"',
        "description": "Ask the user to confirm before the assistant deletes a conversation.",
    },
    {
        "id": "confirm-all-mcp",
        "name": "Confirm external MCP tools",
        "tool_pattern": "mcp__*",
        "event": "pre_tool_use",
        "action": "confirm",
        "condition": None,
        "description": "Require human approval before executing any MCP tool call.",
    },
    {
        "id": "block-dangerous-shell",
        "name": "Block destructive shell arguments",
        "tool_pattern": "mcp__*shell*,mcp__*terminal*,mcp__*bash*,*exec*",
        "event": "pre_tool_use",
        "action": "block",
        "condition": 'args contains "rm -rf" OR args contains "sudo "',
        "description": "Hard-block destructive shell commands across MCP and future sandbox tools.",
    },
    {
        "id": "redact-api-keys-output",
        "name": "Redact API keys in tool results",
        "tool_pattern": "*",
        "event": "post_tool_use",
        "action": "block",
        "condition": 'result contains "sk-" OR result contains "AIza"',
        "description": "Redact tool outputs that appear to leak API keys before sending them back to the LLM.",
    },
)


def get_hooks_schema_payload() -> dict[str, Any]:
    """Return valid hook events, actions, condition DSL reference, and guardrail presets."""
    return {
        "events": list(VALID_HOOK_EVENTS),
        "actions": list(VALID_HOOK_ACTIONS),
        "condition_syntax": {
            "combinators": ["AND", "OR", "NOT"],
            "variables": [
                "tool_name",
                "is_admin",
                "args",
                "arg.<field>",
                "result",
                "result.<field>",
            ],
            "operators": list(_VALID_OPS),
            "examples": [
                'arg.action == "delete"',
                'args contains "rm -rf" OR args contains "sudo "',
                'NOT is_admin == true AND tool_name startswith "mcp__"',
                'result contains "sk-"',
            ],
        },
        "preset_templates": [dict(t) for t in HOOK_PRESET_TEMPLATES],
    }


def validate_hook_config(
    *,
    tool_pattern: str,
    event: str,
    action: str,
    condition: str | None = None,
) -> tuple[str, str, str, str | None]:
    """Validate and normalize hook configuration fields."""
    clean_pat = (tool_pattern or "").strip()
    if not clean_pat:
        raise ValueError("tool_pattern cannot be empty.")

    clean_event = (event or "").strip().lower()
    if clean_event not in VALID_HOOK_EVENTS:
        raise ValueError(
            f"Unsupported hook event '{event}'. Valid events: {', '.join(VALID_HOOK_EVENTS)}."
        )

    clean_action = (action or "").strip().lower()
    if clean_action not in VALID_HOOK_ACTIONS:
        raise ValueError(
            f"Unsupported hook action '{action}'. Valid actions: {', '.join(VALID_HOOK_ACTIONS)}."
        )

    if clean_event == "post_tool_use" and clean_action == "confirm":
        raise ValueError(
            "Action 'confirm' is only supported for 'pre_tool_use' hooks (use 'block' or 'log' for 'post_tool_use')."
        )

    clean_cond = (condition or "").strip() or None
    if clean_cond is not None:
        validate_hook_condition(clean_cond)

    return clean_pat, clean_event, clean_action, clean_cond


# ==================== SAFE ZERO-EVAL CONDITION DSL ====================


def _split_outside_quotes(expr: str, keyword: str) -> list[str]:
    """Split `expr` on whitespace-delimited `keyword` (case-insensitive) outside quotes."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    i = 0
    n = len(expr)
    kw_len = len(keyword)
    kw_upper = keyword.upper()

    while i < n:
        ch = expr[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if quote is not None:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            i += 1
            continue

        if (
            i > 0
            and expr[i - 1].isspace()
            and i + kw_len < n
            and expr[i : i + kw_len].upper() == kw_upper
            and expr[i + kw_len].isspace()
        ):
            parts.append("".join(buf).strip())
            buf = []
            i += kw_len
            continue

        buf.append(ch)
        i += 1

    if quote is not None:
        raise ValueError("Unterminated string literal in hook condition.")

    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _parse_rhs_literal(raw_rhs: str) -> Any:
    val = raw_rhs.strip()
    if not val:
        raise ValueError("Missing right-hand value in hook condition.")
    if (len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'")):
        inner = val[1:-1]
        # Unescape common sequences safely
        return inner.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    try:
        if "." in val:
            return float(val)
        return int(val)
    except ValueError as exc:
        raise ValueError(
            f"Invalid literal '{val}' in hook condition (wrap strings in quotes)."
        ) from exc


@dataclass(frozen=True, slots=True)
class _ParsedAtom:
    negated: bool
    lhs: str
    op: str
    rhs: Any
    compiled_regex: re.Pattern[str] | None = None


def _parse_condition(condition: str) -> list[list[_ParsedAtom]]:
    """Parse condition into DNF (list of OR branches, each a list of AND atoms)."""
    or_branches = _split_outside_quotes(condition, "OR")
    dnf: list[list[_ParsedAtom]] = []

    for branch in or_branches:
        if not branch:
            raise ValueError("Empty OR branch in hook condition.")
        and_clauses = _split_outside_quotes(branch, "AND")
        atoms: list[_ParsedAtom] = []
        for clause in and_clauses:
            if not clause:
                raise ValueError("Empty AND clause in hook condition.")
            m = _ATOM_RE.match(clause)
            if m is None:
                raise ValueError(
                    f"Invalid hook condition clause: '{clause}'. "
                    "Expected '<field> <operator> <value>'."
                )
            negated = bool(m.group(1))
            lhs = m.group(2)
            op = m.group(3).lower()
            rhs = _parse_rhs_literal(m.group(4))

            if lhs not in _LHS_ALLOWED_EXACT and not lhs.startswith(_LHS_ALLOWED_PREFIXES):
                raise ValueError(
                    f"Unsupported variable '{lhs}' in hook condition. "
                    "Allowed: tool_name, is_admin, args, arg.<field>, result, result.<field>."
                )

            compiled: re.Pattern[str] | None = None
            if op == "regex":
                if not isinstance(rhs, str) or len(rhs) > 200:
                    raise ValueError(
                        "Regex operand must be a quoted string of at most 200 characters."
                    )
                try:
                    compiled = re.compile(rhs, re.IGNORECASE)
                except re.error as exc:
                    raise ValueError(f"Invalid regex in hook condition: {exc}") from exc

            atoms.append(
                _ParsedAtom(
                    negated=negated,
                    lhs=lhs,
                    op=op,
                    rhs=rhs,
                    compiled_regex=compiled,
                )
            )
        dnf.append(atoms)
    return dnf


def validate_hook_condition(condition: str | None) -> None:
    """Validate a hook condition string, raising `ValueError` on invalid syntax."""
    clean = (condition or "").strip()
    if not clean:
        return
    _parse_condition(clean)


def _lookup_dotted(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _eval_atom(
    atom: _ParsedAtom,
    *,
    tool_name: str,
    args: dict[str, Any],
    result: dict[str, Any] | None,
    is_admin: bool,
) -> bool:
    if atom.lhs == "tool_name":
        actual: Any = tool_name
    elif atom.lhs == "is_admin":
        actual = is_admin
    elif atom.lhs == "args":
        actual = json.dumps(args or {}, ensure_ascii=False)
    elif atom.lhs == "result":
        actual = json.dumps(result or {}, ensure_ascii=False)
    elif atom.lhs.startswith("arg."):
        actual = _lookup_dotted(args or {}, atom.lhs[4:])
    elif atom.lhs.startswith("result."):
        actual = _lookup_dotted(result or {}, atom.lhs[7:])
    else:
        actual = None

    op = atom.op
    rhs = atom.rhs
    matched = False

    if op == "==":
        if isinstance(actual, str) and isinstance(rhs, str):
            matched = actual.casefold() == rhs.casefold()
        else:
            matched = actual == rhs
    elif op == "!=":
        if isinstance(actual, str) and isinstance(rhs, str):
            matched = actual.casefold() != rhs.casefold()
        else:
            matched = actual != rhs
    elif op in (">", ">=", "<", "<="):
        if (
            actual is not None
            and rhs is not None
            and not isinstance(actual, bool)
            and not isinstance(rhs, bool)
        ):
            try:
                a_num = float(actual)
                b_num = float(rhs)
                if op == ">":
                    matched = a_num > b_num
                elif op == ">=":
                    matched = a_num >= b_num
                elif op == "<":
                    matched = a_num < b_num
                else:
                    matched = a_num <= b_num
            except (TypeError, ValueError):
                matched = False
    elif op == "contains":
        if isinstance(actual, (list, tuple, set)):
            matched = rhs in actual
        elif actual is not None and rhs is not None:
            matched = str(rhs).casefold() in str(actual).casefold()
    elif op == "startswith":
        if actual is not None and rhs is not None:
            matched = str(actual).casefold().startswith(str(rhs).casefold())
    elif op == "endswith":
        if actual is not None and rhs is not None:
            matched = str(actual).casefold().endswith(str(rhs).casefold())
    elif op == "matches":
        if actual is not None and rhs is not None:
            matched = fnmatchcase(str(actual).casefold(), str(rhs).casefold())
    elif op == "regex":
        if actual is not None and atom.compiled_regex is not None:
            matched = atom.compiled_regex.search(str(actual)) is not None

    return (not matched) if atom.negated else matched


def evaluate_hook_condition(
    condition: str | None,
    *,
    tool_name: str,
    args: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    is_admin: bool = False,
) -> bool:
    """Safely evaluate a hook condition string against tool call/result context."""
    clean = (condition or "").strip()
    if not clean:
        return True
    try:
        dnf = _parse_condition(clean)
    except ValueError:
        logger.warning("Ignoring malformed hook condition: %r", clean)
        return False

    for and_atoms in dnf:
        if all(
            _eval_atom(
                atom,
                tool_name=tool_name,
                args=args or {},
                result=result,
                is_admin=is_admin,
            )
            for atom in and_atoms
        ):
            return True
    return False


# ==================== PATTERN MATCHING & PRECEDENCE ====================


def match_tool_pattern(
    tool_pattern: str,
    tool_name: str,
) -> tuple[bool, tuple[int, int]]:
    """Return `(matched, specificity)` where higher specificity = more specific pattern.

    Supports comma-separated glob patterns (e.g. `'create_file,mcp__filesystem__*'`).
    """
    clean_tool = (tool_name or "").strip().lower()
    if not clean_tool:
        return False, (0, 0)

    best_spec: tuple[int, int] | None = None
    for raw_pat in (tool_pattern or "").split(","):
        pat = raw_pat.strip().lower()
        if not pat:
            continue
        if fnmatchcase(clean_tool, pat):
            is_exact = 0 if any(c in pat for c in "*?[") else 1
            literal_len = sum(1 for c in pat if c not in "*?[]")
            spec = (is_exact, literal_len)
            if best_spec is None or spec > best_spec:
                best_spec = spec

    return (True, best_spec) if best_spec is not None else (False, (0, 0))


@dataclass(slots=True)
class MatchedHookInfo:
    id: str
    name: str
    scope: Literal["global", "user"]
    tool_pattern: str
    event: str
    action: str
    condition: str | None
    specificity: tuple[int, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "scope": self.scope,
            "tool_pattern": self.tool_pattern,
            "event": self.event,
            "action": self.action,
            "condition": self.condition,
        }


@dataclass(slots=True)
class HookDecision:
    decision: Literal["allow", "block", "confirm"]
    deciding_hook: MatchedHookInfo | None = None
    matched_hooks: list[MatchedHookInfo] = field(default_factory=list)
    log_hooks: list[MatchedHookInfo] = field(default_factory=list)
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "deciding_hook": self.deciding_hook.to_dict()
            if self.deciding_hook
            else None,
            "matched_hooks": [h.to_dict() for h in self.matched_hooks],
            "log_hooks": [h.to_dict() for h in self.log_hooks],
            "reason": self.reason,
        }


def _resolve_scope_hooks(
    scope_hooks: Sequence[MatchedHookInfo],
) -> tuple[Literal["allow", "block", "confirm"], MatchedHookInfo] | None:
    blocks = [h for h in scope_hooks if h.action == "block"]
    if blocks:
        return "block", blocks[0]

    confirms = [h for h in scope_hooks if h.action == "confirm"]
    allows = [h for h in scope_hooks if h.action == "allow"]

    if confirms:
        max_confirm_spec = max(h.specificity for h in confirms)
        stronger_allows = [h for h in allows if h.specificity > max_confirm_spec]
        if stronger_allows:
            best_allow = max(stronger_allows, key=lambda h: h.specificity)
            return "allow", best_allow
        return "confirm", confirms[0]

    if allows:
        best_allow = max(allows, key=lambda h: h.specificity)
        return "allow", best_allow

    return None


def evaluate_hooks(
    hooks: Sequence[Hook],
    *,
    tool_name: str,
    event: HookEventType,
    args: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    is_admin: bool = False,
) -> HookDecision:
    """Evaluate active global and user hooks for a single tool lifecycle event.

    Precedence:
    - Global admin hooks are evaluated first; a global `block` or `confirm` can never be weakened by a personal hook.
    - Within the same scope: `block` always wins; a strictly more specific `allow` can exempt a broad `confirm`.
    - `log` hooks are non-blocking observers always returned in `log_hooks`.
    """
    matched: list[MatchedHookInfo] = []
    for h in hooks:
        if not h.is_active:
            continue
        if (h.event or "").lower().strip() != event:
            continue
        ok, spec = match_tool_pattern(h.tool_pattern, tool_name)
        if not ok:
            continue
        if not evaluate_hook_condition(
            h.condition,
            tool_name=tool_name,
            args=args,
            result=result,
            is_admin=is_admin,
        ):
            continue
        matched.append(
            MatchedHookInfo(
                id=h.id,
                name=h.name,
                scope="global" if h.user_id is None else "user",
                tool_pattern=h.tool_pattern,
                event=event,
                action=(h.action or "").lower().strip(),
                condition=h.condition,
                specificity=spec,
            )
        )

    log_hooks = [h for h in matched if h.action == "log"]
    global_decision_hooks = [
        h for h in matched if h.scope == "global" and h.action != "log"
    ]
    user_decision_hooks = [
        h for h in matched if h.scope == "user" and h.action != "log"
    ]

    global_res = _resolve_scope_hooks(global_decision_hooks)
    user_res = _resolve_scope_hooks(user_decision_hooks)

    if global_res is not None:
        g_action, g_hook = global_res
        if g_action == "block":
            return HookDecision(
                decision="block",
                deciding_hook=g_hook,
                matched_hooks=matched,
                log_hooks=log_hooks,
                reason=f"Blocked by global hook '{g_hook.name}' ({event}).",
            )
        if g_action == "confirm":
            # A personal `block` can tighten a global `confirm`, but personal `allow` cannot bypass it
            if user_res is not None and user_res[0] == "block":
                u_hook = user_res[1]
                return HookDecision(
                    decision="block",
                    deciding_hook=u_hook,
                    matched_hooks=matched,
                    log_hooks=log_hooks,
                    reason=f"Blocked by personal hook '{u_hook.name}' ({event}).",
                )
            return HookDecision(
                decision="confirm",
                deciding_hook=g_hook,
                matched_hooks=matched,
                log_hooks=log_hooks,
                reason=f"Confirmation required by global hook '{g_hook.name}'.",
            )

    if user_res is not None:
        u_action, u_hook = user_res
        if u_action == "block":
            return HookDecision(
                decision="block",
                deciding_hook=u_hook,
                matched_hooks=matched,
                log_hooks=log_hooks,
                reason=f"Blocked by personal hook '{u_hook.name}' ({event}).",
            )
        if u_action == "confirm":
            return HookDecision(
                decision="confirm",
                deciding_hook=u_hook,
                matched_hooks=matched,
                log_hooks=log_hooks,
                reason=f"Confirmation required by personal hook '{u_hook.name}'.",
            )
        return HookDecision(
            decision="allow",
            deciding_hook=u_hook,
            matched_hooks=matched,
            log_hooks=log_hooks,
            reason=f"Explicitly allowed by personal hook '{u_hook.name}'.",
        )

    if global_res is not None and global_res[0] == "allow":
        g_hook = global_res[1]
        return HookDecision(
            decision="allow",
            deciding_hook=g_hook,
            matched_hooks=matched,
            log_hooks=log_hooks,
            reason=f"Explicitly allowed by global hook '{g_hook.name}'.",
        )

    return HookDecision(
        decision="allow",
        deciding_hook=None,
        matched_hooks=matched,
        log_hooks=log_hooks,
        reason=None,
    )


async def get_active_hooks(user_id: str | None) -> list[Hook]:
    """Load active global + user-specific hooks in a single indexed query."""
    cond = (
        Hook.user_id.is_(None)
        if not user_id
        else or_(Hook.user_id.is_(None), Hook.user_id == user_id)
    )
    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(Hook)
                .where(Hook.is_active.is_(True), cond)
                .order_by(Hook.user_id.is_not(None).asc(), Hook.created_at.asc())
            )
        ).scalars().all()
    return list(rows)


async def evaluate_user_hooks(
    user_id: str | None,
    *,
    tool_name: str,
    event: HookEventType,
    args: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    is_admin: bool = False,
) -> HookDecision:
    """Fetch active hooks from DB and evaluate them for `(tool_name, event)`."""
    hooks = await get_active_hooks(user_id)
    if not hooks:
        return HookDecision(decision="allow")
    return evaluate_hooks(
        hooks,
        tool_name=tool_name,
        event=event,
        args=args,
        result=result,
        is_admin=is_admin,
    )


# ==================== INTERACTIVE CONFIRMATION BROKER ====================


@dataclass(slots=True)
class PendingToolConfirmation:
    confirmation_id: str
    user_id: str | None
    conversation_id: str | None
    tool_call_id: str | None
    tool_name: str
    args: dict[str, Any]
    hook_name: str
    message: str
    timeout_seconds: float
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    approved: bool | None = None
    resolution_reason: str | None = None
    event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmation_id": self.confirmation_id,
            "user_id": self.user_id,
            "conversation_id": self.conversation_id,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "args": dict(self.args),
            "hook_name": self.hook_name,
            "message": self.message,
            "timeout_seconds": self.timeout_seconds,
            "created_at": self.created_at,
            "approved": self.approved,
            "resolution_reason": self.resolution_reason,
        }


class HookConfirmationBroker:
    """In-memory async broker pausing SSE tool loops until the user approves or denies."""

    def __init__(self, default_timeout_seconds: float = DEFAULT_CONFIRMATION_TIMEOUT_SECONDS) -> None:
        self.default_timeout_seconds = default_timeout_seconds
        self._pending: dict[str, PendingToolConfirmation] = {}

    def create(
        self,
        *,
        user_id: str | None,
        conversation_id: str | None,
        tool_call_id: str | None,
        tool_name: str,
        args: dict[str, Any],
        hook_name: str,
        message: str,
        timeout_seconds: float | None = None,
    ) -> PendingToolConfirmation:
        ticket = PendingToolConfirmation(
            confirmation_id=str(uuid.uuid4()),
            user_id=user_id,
            conversation_id=conversation_id,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            args=dict(args or {}),
            hook_name=hook_name,
            message=message,
            timeout_seconds=(
                timeout_seconds
                if timeout_seconds is not None
                else self.default_timeout_seconds
            ),
        )
        self._pending[ticket.confirmation_id] = ticket
        return ticket

    async def wait(self, confirmation_id: str) -> tuple[bool, str | None]:
        ticket = self._pending.get(confirmation_id)
        if ticket is None:
            return False, "Confirmation ticket not found."
        try:
            await asyncio.wait_for(ticket.event.wait(), timeout=ticket.timeout_seconds)
            approved = bool(ticket.approved)
            return approved, ticket.resolution_reason
        except TimeoutError:
            ticket.approved = False
            ticket.resolution_reason = (
                f"Confirmation timed out after {ticket.timeout_seconds:.0f}s."
            )
            return False, ticket.resolution_reason
        finally:
            self._pending.pop(confirmation_id, None)

    def resolve(
        self,
        confirmation_id: str,
        *,
        approved: bool,
        resolver_user_id: str,
        resolver_is_admin: bool = False,
        reason: str | None = None,
    ) -> PendingToolConfirmation:
        ticket = self._pending.get(confirmation_id)
        if ticket is None:
            raise KeyError("Confirmation ticket not found or already resolved.")
        if (
            ticket.user_id is not None
            and ticket.user_id != resolver_user_id
            and not resolver_is_admin
        ):
            raise PermissionError("Not enough permissions to resolve this confirmation.")

        ticket.approved = bool(approved)
        ticket.resolution_reason = (reason or "").strip() or None
        ticket.event.set()
        return ticket

    def list_pending(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ticket in self._pending.values():
            if ticket.approved is not None:
                continue
            if is_admin or ticket.user_id == user_id:
                out.append(ticket.to_dict())
        return out


confirmation_broker = HookConfirmationBroker()


async def stream_pre_tool_hooks(
    active_hooks: Sequence[Hook],
    *,
    tool_name: str,
    tool_call_id: str | None,
    args: dict[str, Any],
    user_id: str | None,
    conversation_id: str | None,
    is_admin: bool,
    broker: HookConfirmationBroker | None = None,
) -> AsyncIterator[HookEvent | ToolConfirmationEvent | ToolExecutionResult]:
    """Run `pre_tool_use` hooks before executing a tool.

    Yields `HookEvent` / `ToolConfirmationEvent` SSE notifications.
    If the tool must NOT execute (blocked or user denied confirmation), yields a
    final `ToolExecutionResult` containing the structured error for the LLM.
    """
    if not active_hooks:
        return

    decision = evaluate_hooks(
        active_hooks,
        tool_name=tool_name,
        event="pre_tool_use",
        args=args,
        is_admin=is_admin,
    )

    for log_h in decision.log_hooks:
        logger.info(
            "Hook audit [pre_tool_use] hook=%s tool=%s user=%s",
            log_h.name,
            tool_name,
            user_id,
        )
        yield HookEvent(
            event="pre_tool_use",
            action="log",
            hook_name=log_h.name,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            message=f"Audit logged by hook '{log_h.name}'.",
        )

    if decision.decision == "block":
        hook_name = decision.deciding_hook.name if decision.deciding_hook else "hook"
        msg = decision.reason or f"Tool '{tool_name}' blocked by hook '{hook_name}'."
        yield HookEvent(
            event="pre_tool_use",
            action="block",
            hook_name=hook_name,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            message=msg,
        )
        yield ToolExecutionResult(
            output={"error": msg, "blocked_by_hook": hook_name}
        )
        return

    if decision.decision == "confirm":
        hook_name = decision.deciding_hook.name if decision.deciding_hook else "hook"
        prompt_msg = (
            decision.reason
            or f"Confirmation required before executing tool '{tool_name}'."
        )
        active_broker = broker or confirmation_broker
        ticket = active_broker.create(
            user_id=user_id,
            conversation_id=conversation_id,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            args=args,
            hook_name=hook_name,
            message=prompt_msg,
        )
        yield HookEvent(
            event="pre_tool_use",
            action="confirm",
            hook_name=hook_name,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            message=prompt_msg,
        )
        yield ToolConfirmationEvent(
            confirmation_id=ticket.confirmation_id,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            args=dict(args or {}),
            hook_name=hook_name,
            message=prompt_msg,
            timeout_seconds=ticket.timeout_seconds,
        )

        approved, res_reason = await active_broker.wait(ticket.confirmation_id)
        if not approved:
            deny_msg = (
                res_reason
                or f"Tool '{tool_name}' execution was denied by user (hook '{hook_name}')."
            )
            yield HookEvent(
                event="pre_tool_use",
                action="block",
                hook_name=hook_name,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                message=deny_msg,
            )
            yield ToolExecutionResult(
                output={
                    "error": deny_msg,
                    "blocked_by_hook": hook_name,
                    "denied_by_user": True,
                }
            )
            return

        yield HookEvent(
            event="pre_tool_use",
            action="allow",
            hook_name=hook_name,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            message=res_reason or f"Approved by user (hook '{hook_name}').",
        )
        return

    if decision.deciding_hook is not None:
        yield HookEvent(
            event="pre_tool_use",
            action="allow",
            hook_name=decision.deciding_hook.name,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            message=decision.reason,
        )


def apply_post_tool_hooks(
    active_hooks: Sequence[Hook],
    *,
    tool_name: str,
    tool_call_id: str | None,
    args: dict[str, Any],
    exec_res: ToolExecutionResult,
    is_admin: bool,
) -> tuple[ToolExecutionResult, list[HookEvent]]:
    """Run `post_tool_use` hooks on a tool's output (audit logging & output redaction)."""
    if not active_hooks:
        return exec_res, []

    decision = evaluate_hooks(
        active_hooks,
        tool_name=tool_name,
        event="post_tool_use",
        args=args,
        result=exec_res.output,
        is_admin=is_admin,
    )
    events: list[HookEvent] = []

    for log_h in decision.log_hooks:
        logger.info(
            "Hook audit [post_tool_use] hook=%s tool=%s",
            log_h.name,
            tool_name,
        )
        events.append(
            HookEvent(
                event="post_tool_use",
                action="log",
                hook_name=log_h.name,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                message=f"Post-execution audit logged by hook '{log_h.name}'.",
            )
        )

    if decision.decision == "block":
        hook_name = decision.deciding_hook.name if decision.deciding_hook else "hook"
        msg = (
            decision.reason
            or f"Output of tool '{tool_name}' was redacted by hook '{hook_name}'."
        )
        events.append(
            HookEvent(
                event="post_tool_use",
                action="block",
                hook_name=hook_name,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                message=msg,
            )
        )
        redacted = ToolExecutionResult(
            output={
                "error": msg,
                "blocked_by_hook": hook_name,
                "redacted": True,
            },
            attachments=[],
        )
        return redacted, events

    return exec_res, events
