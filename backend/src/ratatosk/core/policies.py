from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import func, select

from ratatosk.db.models import AccessPolicy, UsageLog, User
from ratatosk.db.session import async_session_maker
from ratatosk.db.usage import convert_usd_to_active_currency

PolicyCategory = Literal["models", "capabilities", "tools", "quotas"]
PolicyValueType = Literal["bool", "int", "float", "str_list"]
PolicySource = Literal["default", "policy", "override", "admin_bypass"]


@dataclass(frozen=True, slots=True)
class PolicyKeySpec:
    """Typed specification for a single VS Code-style policy setting key."""

    key: str
    category: PolicyCategory
    value_type: PolicyValueType
    default: Any
    label: str
    description: str
    nullable: bool = False
    min_value: float | None = None

    def copy_default(self) -> Any:
        if isinstance(self.default, list):
            return list(self.default)
        return self.default

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "category": self.category,
            "value_type": self.value_type,
            "default": self.copy_default(),
            "nullable": self.nullable,
            "min_value": self.min_value,
            "label": self.label,
            "description": self.description,
        }


_SPECS_LIST: tuple[PolicyKeySpec, ...] = (
    # ==================== MODELS ====================
    PolicyKeySpec(
        key="models.allowed",
        category="models",
        value_type="str_list",
        default=None,
        nullable=True,
        label="Allowed models",
        description=(
            "Whitelist of model IDs or glob patterns (e.g. 'gemini-3.1-flash-lite', 'ollama-*/*'). "
            "Null means all models are allowed unless listed in models.blocked."
        ),
    ),
    PolicyKeySpec(
        key="models.blocked",
        category="models",
        value_type="str_list",
        default=[],
        nullable=False,
        label="Blocked models",
        description=(
            "Blacklist of model IDs or glob patterns (e.g. 'gemini-3-pro*', 'openrouter/*'). "
            "Always takes precedence over models.allowed."
        ),
    ),
    # ==================== CAPABILITIES ====================
    PolicyKeySpec(
        key="capabilities.generate_image",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Image generation",
        description="Allow generating images natively or via cross-provider generate_image delegation.",
    ),
    PolicyKeySpec(
        key="capabilities.generate_video",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Video generation",
        description="Allow calling text-to-video models or video generation delegation.",
    ),
    PolicyKeySpec(
        key="capabilities.generate_audio",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Audio & TTS generation",
        description="Allow calling text-to-speech or audio generation models.",
    ),
    PolicyKeySpec(
        key="capabilities.web_search",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Web search & grounding",
        description="Allow live web search modes (standard / deep search). Forces no_search when disabled.",
    ),
    PolicyKeySpec(
        key="capabilities.execute_code",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Code execution & Fluxio sandbox",
        description="Allow executing AI-generated code (Fluxio interactive engine and execution sandboxes).",
    ),
    PolicyKeySpec(
        key="capabilities.upload_attachments",
        category="capabilities",
        value_type="bool",
        default=True,
        label="File & media uploads",
        description="Allow uploading attachments in conversations.",
    ),
    PolicyKeySpec(
        key="capabilities.use_rag",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Knowledge base (RAG)",
        description="Allow semantic retrieval from shared and personal knowledge-base documents.",
    ),
    PolicyKeySpec(
        key="capabilities.upload_documents",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Upload personal RAG documents",
        description="Allow indexing personal knowledge-base documents (separate from reading shared global docs).",
    ),
    PolicyKeySpec(
        key="capabilities.use_skills",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Use Agent Skills",
        description="Expose accessible skills in chat context and allow the read_skill built-in tool.",
    ),
    PolicyKeySpec(
        key="capabilities.manage_skills",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Manage personal skills",
        description="Allow creating, importing, updating, and deleting personal skills.",
    ),
    PolicyKeySpec(
        key="capabilities.use_agents",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Use Subagents (AGENT.md)",
        description="Expose accessible Open Agent Packages to the orchestrator and allow invoking subagents.",
    ),
    PolicyKeySpec(
        key="capabilities.manage_agents",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Manage personal agents",
        description="Allow creating, importing, updating, and deleting personal agent packages.",
    ),
    PolicyKeySpec(
        key="capabilities.manage_modules",
        category="capabilities",
        value_type="bool",
        default=True,
        label="Manage personal modules",
        description=(
            "Allow installing declarative modules (no Python code) and configuring personal instances "
            "of admin-approved builtin modules (e.g. personal MLflow connection)."
        ),
    ),
    # ==================== TOOLS ====================
    PolicyKeySpec(
        key="tools.use_mcp",
        category="tools",
        value_type="bool",
        default=True,
        label="MCP tools & servers",
        description="Allow using MCP tools during chat and creating/importing personal MCP servers.",
    ),
    PolicyKeySpec(
        key="tools.use_mcp_stdio",
        category="tools",
        value_type="bool",
        default=True,
        label="Local stdio MCP servers",
        description=(
            "Allow creating or executing local stdio MCP subprocesses on the host. "
            "Disable for family, child, or untrusted team profiles."
        ),
    ),
    PolicyKeySpec(
        key="tools.use_builtin",
        category="tools",
        value_type="bool",
        default=True,
        label="Built-in assistant tools",
        description="Allow Ratatosk built-in tools (create_file, manage_conversation, inspect_conversation).",
    ),
    # ==================== QUOTAS ====================
    PolicyKeySpec(
        key="quotas.max_daily_tokens",
        category="quotas",
        value_type="int",
        default=None,
        nullable=True,
        min_value=0,
        label="Daily token limit",
        description="Maximum total tokens (input + output + thoughts) per UTC day. Null means unlimited.",
    ),
    PolicyKeySpec(
        key="quotas.max_daily_cost_usd",
        category="quotas",
        value_type="float",
        default=None,
        nullable=True,
        min_value=0.0,
        label="Daily cost limit (USD)",
        description="Maximum estimated daily spending in canonical USD per UTC day. Null means unlimited.",
    ),
)

POLICY_SPECS: dict[str, PolicyKeySpec] = {spec.key: spec for spec in _SPECS_LIST}

POLICY_PRESET_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "child",
        "name": "Enfant",
        "description": "Safe family profile: code execution, video, and MCP disabled with tight daily quotas.",
        "rules": {
            "capabilities.execute_code": False,
            "capabilities.generate_video": False,
            "tools.use_mcp": False,
            "tools.use_mcp_stdio": False,
            "quotas.max_daily_tokens": 50_000,
            "quotas.max_daily_cost_usd": 0.25,
        },
    },
    {
        "id": "family",
        "name": "Famille",
        "description": "Balanced household profile: local stdio MCP and code execution disabled, reasonable daily budget.",
        "rules": {
            "capabilities.execute_code": False,
            "tools.use_mcp_stdio": False,
            "quotas.max_daily_cost_usd": 2.0,
        },
    },
    {
        "id": "guest",
        "name": "Invité",
        "description": "Restricted trial access: text chat only, no uploads/media/MCP, strict daily quota.",
        "rules": {
            "capabilities.generate_image": False,
            "capabilities.generate_video": False,
            "capabilities.generate_audio": False,
            "capabilities.execute_code": False,
            "capabilities.upload_attachments": False,
            "tools.use_mcp": False,
            "tools.use_mcp_stdio": False,
            "quotas.max_daily_tokens": 20_000,
            "quotas.max_daily_cost_usd": 0.10,
        },
    },
    {
        "id": "developer",
        "name": "Développeur",
        "description": "Unrestricted capabilities & tools with a soft daily spending ceiling.",
        "rules": {
            "quotas.max_daily_cost_usd": 10.0,
        },
    },
)

TASK_TO_CAPABILITY_KEY: dict[str, str] = {
    "text-to-image": "capabilities.generate_image",
    "image-generation": "capabilities.generate_image",
    "text-to-video": "capabilities.generate_video",
    "video-generation": "capabilities.generate_video",
    "text-to-speech": "capabilities.generate_audio",
    "audio-generation": "capabilities.generate_audio",
}


def get_policy_schema_payload() -> dict[str, Any]:
    """Return the self-documenting policy catalog + family/team preset templates."""
    categories: dict[str, list[dict[str, Any]]] = {}
    for spec in _SPECS_LIST:
        categories.setdefault(spec.category, []).append(spec.to_dict())
    return {
        "keys": [spec.to_dict() for spec in _SPECS_LIST],
        "by_category": categories,
        "preset_templates": [dict(t) for t in POLICY_PRESET_TEMPLATES],
    }


def _validate_single_policy_value(spec: PolicyKeySpec, value: Any) -> Any:
    if value is None:
        if spec.nullable:
            return None
        raise ValueError(f"Policy '{spec.key}' cannot be null.")

    if spec.value_type == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"Policy '{spec.key}' must be a boolean.")
        return value

    if spec.value_type == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"Policy '{spec.key}' must be an integer.")
        if spec.min_value is not None and value < spec.min_value:
            raise ValueError(
                f"Policy '{spec.key}' must be >= {int(spec.min_value)}."
            )
        return value

    if spec.value_type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Policy '{spec.key}' must be a number.")
        fval = float(value)
        if spec.min_value is not None and fval < spec.min_value:
            raise ValueError(f"Policy '{spec.key}' must be >= {spec.min_value}.")
        return round(fval, 6)

    if spec.value_type == "str_list":
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise ValueError(f"Policy '{spec.key}' must be a list of strings.")
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in value:
            norm = item.strip()
            if norm and norm not in seen:
                seen.add(norm)
                cleaned.append(norm)
        return cleaned

    raise ValueError(f"Unsupported value type for '{spec.key}'.")


def validate_policy_rules(
    raw: dict[str, Any] | None,
    *,
    prune_defaults: bool = True,
) -> dict[str, Any]:
    """Validate a sparse policy JSON map against `POLICY_SPECS`.

    When `prune_defaults=True` (group `AccessPolicy.rules`), keys equal to their
    global default are omitted so DB storage remains sparse.
    When `prune_defaults=False` (`User.policy_overrides`), explicit keys are kept
    even when equal to the global default so a user override can re-enable a key
    restricted by their group policy.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Policy rules must be a JSON object mapping keys to values.")

    validated: dict[str, Any] = {}
    for key, raw_val in raw.items():
        if not isinstance(key, str) or key not in POLICY_SPECS:
            raise ValueError(
                f"Unknown policy key '{key}'. Check GET /db/policies/schema for valid keys."
            )
        spec = POLICY_SPECS[key]
        clean_val = _validate_single_policy_value(spec, raw_val)
        if prune_defaults and clean_val == spec.default:
            continue
        validated[key] = clean_val

    return validated


def _matches_model_patterns(
    patterns: Sequence[str],
    model_id: str,
    provider_id: str | None = None,
) -> bool:
    clean_model = (model_id or "").strip().lower()
    if not clean_model:
        return False

    candidates = {clean_model}
    if provider_id:
        clean_prov = provider_id.strip().lower()
        if clean_prov:
            if clean_model.startswith(f"{clean_prov}/"):
                candidates.add(clean_model.removeprefix(f"{clean_prov}/"))
            else:
                candidates.add(f"{clean_prov}/{clean_model}")
    elif "/" in clean_model:
        candidates.add(clean_model.split("/", 1)[1])

    for raw_pat in patterns:
        pat = raw_pat.strip().lower()
        if not pat:
            continue
        for cand in candidates:
            if cand == pat or fnmatchcase(cand, pat):
                return True
    return False


@dataclass(slots=True)
class EffectiveAccessPolicy:
    """Resolved 3-level VS Code cascade: Defaults -> Group Policy -> User Overrides."""

    user_id: str | None = None
    is_admin: bool = False
    admin_bypass: bool = False
    policy_id: str | None = None
    policy_name: str | None = None
    policy_rules: dict[str, Any] = field(default_factory=dict)
    user_overrides: dict[str, Any] = field(default_factory=dict)
    effective: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, PolicySource] = field(default_factory=dict)

    def get(self, key: str) -> Any:
        spec = POLICY_SPECS[key]
        if self.admin_bypass:
            return spec.copy_default()
        val = self.effective.get(key, spec.copy_default())
        return list(val) if isinstance(val, list) else val

    def is_model_allowed(
        self,
        model_id: str,
        provider_id: str | None = None,
    ) -> bool:
        if self.admin_bypass:
            return True

        blocked = self.get("models.blocked") or []
        if blocked and _matches_model_patterns(blocked, model_id, provider_id):
            return False

        allowed = self.get("models.allowed")
        if allowed is not None:
            return _matches_model_patterns(allowed, model_id, provider_id)

        return True

    def allows_task(self, task: str) -> bool:
        if self.admin_bypass:
            return True
        cap_key = TASK_TO_CAPABILITY_KEY.get((task or "").strip().lower())
        if cap_key is None:
            return True
        return bool(self.get(cap_key))

    def to_dict(
        self, *, daily_usage: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "user_id": self.user_id,
            "is_admin": self.is_admin,
            "admin_bypass": self.admin_bypass,
            "policy_id": self.policy_id,
            "policy_name": self.policy_name,
            "policy_rules": dict(self.policy_rules),
            "user_overrides": dict(self.user_overrides),
            "effective": dict(self.effective),
            "sources": dict(self.sources),
        }
        if daily_usage is not None:
            out["daily_usage"] = daily_usage
        return out


def build_effective_policy(
    *,
    user_id: str | None = None,
    is_admin: bool = False,
    policy: AccessPolicy | None = None,
    user_overrides: dict[str, Any] | None = None,
) -> EffectiveAccessPolicy:
    """Compute the 3-level effective policy purely in memory."""
    admin_bypass = bool(is_admin)
    policy_rules = dict(policy.rules or {}) if policy is not None else {}
    overrides = dict(user_overrides or {})

    effective: dict[str, Any] = {}
    sources: dict[str, PolicySource] = {}

    for key, spec in POLICY_SPECS.items():
        if admin_bypass:
            effective[key] = spec.copy_default()
            sources[key] = "admin_bypass"
            continue

        if key in overrides:
            effective[key] = overrides[key]
            sources[key] = "override"
        elif key in policy_rules:
            effective[key] = policy_rules[key]
            sources[key] = "policy"
        else:
            effective[key] = spec.copy_default()
            sources[key] = "default"

    return EffectiveAccessPolicy(
        user_id=user_id,
        is_admin=is_admin,
        admin_bypass=admin_bypass,
        policy_id=policy.id if policy is not None else None,
        policy_name=policy.name if policy is not None else None,
        policy_rules=policy_rules,
        user_overrides=overrides,
        effective=effective,
        sources=sources,
    )


async def resolve_user_policy(user: User | None) -> EffectiveAccessPolicy:
    """Resolve the full 3-level effective policy for a `User` ORM object."""
    if user is None:
        return build_effective_policy()

    policy_obj: AccessPolicy | None = None
    if user.policy_id:
        async with async_session_maker() as session:
            policy_obj = await session.get(AccessPolicy, user.policy_id)

    return build_effective_policy(
        user_id=user.id,
        is_admin=bool(user.is_admin),
        policy=policy_obj,
        user_overrides=user.policy_overrides,
    )


async def resolve_user_policy_by_id(
    user_id: str | None,
    *,
    is_admin: bool = False,
) -> EffectiveAccessPolicy:
    """Resolve effective policy given only `user_id` (fast path when `is_admin=True`)."""
    if is_admin:
        return build_effective_policy(user_id=user_id, is_admin=True)
    if not user_id:
        return build_effective_policy()

    async with async_session_maker() as session:
        user = await session.get(User, user_id)
        if user is None:
            return build_effective_policy(user_id=user_id, is_admin=False)
        policy_obj = (
            await session.get(AccessPolicy, user.policy_id)
            if user.policy_id
            else None
        )

    return build_effective_policy(
        user_id=user.id,
        is_admin=bool(user.is_admin),
        policy=policy_obj,
        user_overrides=user.policy_overrides,
    )


async def get_user_daily_usage(user_id: str) -> dict[str, Any]:
    """Compute today's (UTC) token count and canonical USD cost from `usage_logs`."""
    now = datetime.now(UTC)
    window_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    window_reset = window_start + timedelta(days=1)

    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(
                    func.coalesce(func.sum(UsageLog.input_tokens), 0),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0),
                    func.coalesce(func.sum(UsageLog.thoughts_tokens), 0),
                    func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                ).where(
                    UsageLog.user_id == user_id,
                    UsageLog.created_at >= window_start,
                )
            )
        ).one()

    in_t = int(row[0] or 0)
    out_t = int(row[1] or 0)
    th_t = int(row[2] or 0)
    total_tokens = in_t + out_t + th_t
    cost_usd = round(float(row[3] or 0.0), 8)
    cost_converted, currency = convert_usd_to_active_currency(cost_usd)

    return {
        "tokens_used": total_tokens,
        "input_tokens": in_t,
        "output_tokens": out_t,
        "thoughts_tokens": th_t,
        "cost_usd": cost_usd,
        "cost": cost_converted,
        "currency": currency,
        "window_start": window_start.isoformat(),
        "window_reset_at": window_reset.isoformat(),
    }


async def enforce_daily_quotas(policy: EffectiveAccessPolicy) -> None:
    """Raise HTTP 429 if the user has reached their daily token or USD budget."""
    if policy.admin_bypass or not policy.user_id:
        return

    max_tokens = policy.get("quotas.max_daily_tokens")
    max_cost = policy.get("quotas.max_daily_cost_usd")
    if max_tokens is None and max_cost is None:
        return

    usage = await get_user_daily_usage(policy.user_id)
    if max_tokens is not None and usage["tokens_used"] >= int(max_tokens):
        raise HTTPException(
            status_code=429,
            detail=(
                f"Daily token quota exceeded ({usage['tokens_used']}/{int(max_tokens)} tokens). "
                f"Resets at {usage['window_reset_at']}."
            ),
        )
    if max_cost is not None and usage["cost_usd"] >= float(max_cost):
        raise HTTPException(
            status_code=429,
            detail=(
                f"Daily spending quota exceeded (${usage['cost_usd']:.4f}/${float(max_cost):.4f} USD). "
                f"Resets at {usage['window_reset_at']}."
            ),
        )
