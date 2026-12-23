"""Open Agent Package (`AGENT.md` v1.0) parser, `models.yaml` resolver, and hydrator.

Implements:
- `AGENT.md` YAML frontmatter + orchestrator Markdown contract parsing & rendering
- `models.yaml` task constraint parsing (both list-of-tasks and mapping syntax) and
  resolution against live provider models intersected with the user's `model.yaml`
- Bundle structural validation (requiring `AGENT.md` + `OBJECTIVE.md` and/or sealed
  executable `objective.<ext>`)
- Universal `*.placeholder.*` hydration (`tools/*.placeholder.json` with optional tool
  amputation, `rules/*.placeholder.md`, `skills/*.placeholder.*`)
- Ephemeral `inputs` hydration (scalar `{{placeholder}}` templating + `AGENT_INPUT_*`
  env vars + file overrides including sealed `objective.<ext>` overrides).
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

import yaml
from sqlalchemy import or_, select

from ratatosk.db.models import Attachment, MCPServer, Rule, UserPreference
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import FileStorageManager
from ratatosk.providers.customizations_context import (
    ParsedMarkdownRule,
    _split_frontmatter,
    normalize_customization_slug,
    parse_markdown_rule,
)
from ratatosk.providers.schemas import ModelInfo
from ratatosk.providers.skills import (
    list_accessible_skills,
    read_local_skill_all_files,
    render_rule_markdown,
    resolve_and_read_skill_file,
    sanitize_relative_path,
)

SEALED_OBJECTIVE_EXTENSIONS = frozenset({".py", ".sh", ".bash", ".js", ".mjs"})
VISIBLE_OBJECTIVE_FILENAMES = frozenset({"objective.md", "objective.txt"})
TEXT_INTERPOLABLE_EXTENSIONS = frozenset(
    {".md", ".mdc", ".txt", ".yaml", ".yml", ".toml", ".csv", ".html", ".xml", ".prompt"}
)

_TASK_ALIASES: dict[str, str] = {
    "text": "text-generation",
    "chat": "text-generation",
    "text-generation": "text-generation",
    "image": "text-to-image",
    "text-to-image": "text-to-image",
    "embedding": "embeddings",
    "embeddings": "embeddings",
    "tts": "text-to-speech",
    "audio": "text-to-speech",
    "text-to-speech": "text-to-speech",
    "stt": "speech-to-text",
    "speech-to-text": "speech-to-text",
    "video": "text-to-video",
    "text-to-video": "text-to-video",
    "music": "text-to-music",
    "text-to-music": "text-to-music",
    "live": "realtime-multimodal",
    "realtime": "realtime-multimodal",
    "realtime-multimodal": "realtime-multimodal",
}

_PLACEHOLDER_INFIX = ".placeholder"
_ENV_KEY_RE = re.compile(r"[^A-Z0-9_]+")


def normalize_agent_task(raw: str) -> str:
    clean = str(raw or "").strip().lower()
    return _TASK_ALIASES.get(clean, clean or "text-generation")


def is_sealed_objective_path(rel_path: str) -> bool:
    """Return True if `rel_path` is a root-level executable `objective.<ext>` verifier."""
    p = PurePosixPath(rel_path)
    if len(p.parts) != 1:
        return False
    return p.stem.lower() == "objective" and p.suffix.lower() in SEALED_OBJECTIVE_EXTENSIONS


def extract_placeholder_target(rel_path: str) -> tuple[str, str, str] | None:
    """Detect `<dir>/<slug>.placeholder.<ext>` -> `(top_dir, slug, suffix)` or None."""
    p = PurePosixPath(rel_path)
    if len(p.parts) < 2:
        return None
    top_dir = p.parts[0].lower()
    if top_dir not in ("tools", "rules", "skills"):
        return None
    second = p.parts[1]
    low_second = second.lower()
    idx = low_second.find(_PLACEHOLDER_INFIX)
    if idx <= 0:
        return None
    slug = normalize_customization_slug(second[:idx], fallback="")
    if not slug:
        return None
    suffix = second[idx + len(_PLACEHOLDER_INFIX) :]
    return top_dir, slug, suffix


# ==================== AGENT.MD CONTRACT DATA STRUCTURES ====================


@dataclass(slots=True)
class AgentInputSpec:
    name: str
    type: Literal["string", "number", "boolean", "json", "file"] = "string"
    required: bool = False
    default: Any = None
    description: str | None = None
    target_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "required": self.required}
        if self.default is not None:
            out["default"] = self.default
        if self.description:
            out["description"] = self.description
        if self.target_path:
            out["target_path"] = self.target_path
        return out


@dataclass(slots=True)
class AgentOutputSpec:
    name: str
    type: str = "string"
    required: bool = True
    description: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "required": self.required}
        if self.description:
            out["description"] = self.description
        return out


@dataclass(slots=True)
class ParsedAgentSpec:
    spec_version: str
    name: str
    description: str | None
    version: str
    execution_mode: Literal["sync", "async"]
    max_rounds: int
    max_objective_attempts: int
    timeout_seconds: float
    system_prompt_mode: Literal["replace", "append"]
    builtin_tools: list[str]
    inputs: dict[str, AgentInputSpec]
    outputs: dict[str, AgentOutputSpec]
    body: str
    extra_frontmatter: dict[str, Any] = field(default_factory=dict)

    def to_frontmatter_dict(self) -> dict[str, Any]:
        fm: dict[str, Any] = {
            "spec_version": self.spec_version,
            "name": self.name,
        }
        if self.description:
            fm["description"] = self.description
        fm["version"] = self.version
        fm["system_prompt_mode"] = self.system_prompt_mode
        if self.builtin_tools:
            fm["builtin_tools"] = list(self.builtin_tools)
        fm["execution"] = {
            "mode": self.execution_mode,
            "max_rounds": self.max_rounds,
            "max_objective_attempts": self.max_objective_attempts,
            "timeout_seconds": self.timeout_seconds,
        }
        if self.inputs:
            fm["inputs"] = {k: v.to_dict() for k, v in self.inputs.items()}
        if self.outputs:
            fm["outputs"] = {k: v.to_dict() for k, v in self.outputs.items()}
        for k, v in self.extra_frontmatter.items():
            if k not in fm:
                fm[k] = v
        return fm


def parse_agent_md(
    raw_markdown: str, *, fallback_name: str = "agent"
) -> ParsedAgentSpec:
    """Parse an `AGENT.md` orchestrator contract (YAML frontmatter + Markdown body)."""
    meta, body = _split_frontmatter(raw_markdown)
    raw_name = str(meta.get("name") or fallback_name).strip()
    name = normalize_customization_slug(raw_name, fallback="agent")

    desc_raw = meta.get("description")
    description = (
        str(desc_raw).strip()
        if desc_raw is not None and str(desc_raw).strip()
        else None
    )
    ver_raw = meta.get("version")
    version = (
        str(ver_raw).strip()[:64]
        if ver_raw is not None and str(ver_raw).strip()
        else "1.0.0"
    )
    spec_ver = str(meta.get("spec_version") or "1.0").strip()[:16]

    exec_raw = meta.get("execution") if isinstance(meta.get("execution"), dict) else {}
    raw_mode = str(
        exec_raw.get("mode") or meta.get("execution_mode") or meta.get("mode") or "sync"
    ).strip().lower()
    execution_mode: Literal["sync", "async"] = (
        "async" if raw_mode in ("async", "background") else "sync"
    )
    max_rounds = max(1, min(int(exec_raw.get("max_rounds") or 8), 25))
    max_obj_attempts = max(
        1, min(int(exec_raw.get("max_objective_attempts") or 3), 10)
    )
    timeout_s = max(5.0, min(float(exec_raw.get("timeout_seconds") or 180.0), 1800.0))

    raw_sys_mode = str(meta.get("system_prompt_mode") or "replace").strip().lower()
    sys_mode: Literal["replace", "append"] = (
        "append" if raw_sys_mode in ("append", "extend") else "replace"
    )

    raw_builtins = meta.get("builtin_tools")
    builtin_tools = (
        [str(t).strip() for t in raw_builtins if str(t).strip()]
        if isinstance(raw_builtins, list)
        else []
    )

    inputs: dict[str, AgentInputSpec] = {}
    raw_inputs = meta.get("inputs")
    if isinstance(raw_inputs, dict):
        for k, val in raw_inputs.items():
            in_name = str(k).strip()
            if not in_name:
                continue
            if isinstance(val, dict):
                raw_t = str(val.get("type") or "string").strip().lower()
                in_type: Literal["string", "number", "boolean", "json", "file"] = (
                    raw_t  # type: ignore[assignment]
                    if raw_t in ("string", "number", "boolean", "json", "file")
                    else "string"
                )
                t_path = (
                    sanitize_relative_path(str(val["target_path"]))
                    if val.get("target_path")
                    else None
                )
                if t_path and t_path.upper() == "AGENT.MD":
                    raise ValueError(
                        f"Input '{in_name}' target_path cannot overwrite AGENT.md."
                    )
                inputs[in_name] = AgentInputSpec(
                    name=in_name,
                    type=in_type,
                    required=bool(val.get("required", False)),
                    default=val.get("default"),
                    description=(
                        str(val["description"]).strip()
                        if val.get("description")
                        else None
                    ),
                    target_path=t_path,
                )
            else:
                inputs[in_name] = AgentInputSpec(
                    name=in_name,
                    description=str(val).strip() if val else None,
                )

    outputs: dict[str, AgentOutputSpec] = {}
    raw_outputs = meta.get("outputs")
    if isinstance(raw_outputs, dict):
        for k, val in raw_outputs.items():
            out_name = str(k).strip()
            if not out_name:
                continue
            if isinstance(val, dict):
                outputs[out_name] = AgentOutputSpec(
                    name=out_name,
                    type=str(val.get("type") or "string").strip(),
                    required=bool(val.get("required", True)),
                    description=(
                        str(val["description"]).strip()
                        if val.get("description")
                        else None
                    ),
                )
            else:
                outputs[out_name] = AgentOutputSpec(
                    name=out_name,
                    description=str(val).strip() if val else None,
                )

    reserved = {
        "spec_version",
        "name",
        "description",
        "version",
        "execution",
        "execution_mode",
        "mode",
        "system_prompt_mode",
        "builtin_tools",
        "inputs",
        "outputs",
    }
    extra = {k: v for k, v in meta.items() if k not in reserved}

    return ParsedAgentSpec(
        spec_version=spec_ver,
        name=name,
        description=description,
        version=version,
        execution_mode=execution_mode,
        max_rounds=max_rounds,
        max_objective_attempts=max_obj_attempts,
        timeout_seconds=timeout_s,
        system_prompt_mode=sys_mode,
        builtin_tools=builtin_tools,
        inputs=inputs,
        outputs=outputs,
        body=body,
        extra_frontmatter=extra,
    )


def render_agent_md(spec: ParsedAgentSpec) -> str:
    yaml_text = yaml.safe_dump(
        spec.to_frontmatter_dict(), sort_keys=False, allow_unicode=True
    ).strip()
    clean_body = (spec.body or "").strip()
    return f"---\n{yaml_text}\n---\n\n{clean_body}\n"


# ==================== MODELS.YAML PARSER & RESOLVER ====================


@dataclass(slots=True)
class TaskModelConstraint:
    task: str
    default: str | None = None
    needed: list[str] = field(default_factory=list)
    recommended: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.default:
            out["default"] = self.default
        if self.needed:
            out["needed"] = list(self.needed)
        if self.recommended:
            out["recommended"] = list(self.recommended)
        return out


def _extract_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [val.strip()] if val.strip() else []
    if isinstance(val, Sequence):
        return [str(x).strip() for x in val if str(x).strip()]
    return []


def _parse_single_task_constraint(
    raw_task: str, raw_body: Any
) -> TaskModelConstraint:
    task = normalize_agent_task(raw_task)
    merged: dict[str, Any] = {}
    if isinstance(raw_body, dict):
        merged = dict(raw_body)
    elif isinstance(raw_body, list):
        # Supports list-of-single-key-dicts format (`- default: gemma`, `- needed: [...]`)
        for elem in raw_body:
            if isinstance(elem, dict):
                merged.update(elem)

    default_raw = merged.get("default")
    default_val = str(default_raw).strip() if default_raw else None
    needed = _extract_str_list(merged.get("needed"))
    # Accept both `recommended` and common draft spelling `recomanded`
    recommended = _extract_str_list(
        merged.get("recommended")
        if "recommended" in merged
        else merged.get("recomanded")
    )
    return TaskModelConstraint(
        task=task,
        default=default_val,
        needed=needed,
        recommended=recommended,
    )


def parse_agent_models_yaml(raw_yaml: str) -> dict[str, TaskModelConstraint]:
    """Parse an agent's `models.yaml` file into per-task constraints."""
    if not raw_yaml or not raw_yaml.strip():
        return {}
    loaded = yaml.safe_load(raw_yaml)
    constraints: dict[str, TaskModelConstraint] = {}

    if isinstance(loaded, list):
        for item in loaded:
            if isinstance(item, dict):
                for raw_task, raw_body in item.items():
                    c = _parse_single_task_constraint(str(raw_task), raw_body)
                    constraints[c.task] = c
    elif isinstance(loaded, dict):
        tasks_map = (
            loaded["tasks"]
            if isinstance(loaded.get("tasks"), dict)
            else loaded
        )
        for raw_task, raw_body in tasks_map.items():
            if str(raw_task) == "version":
                continue
            c = _parse_single_task_constraint(str(raw_task), raw_body)
            constraints[c.task] = c

    return constraints


def _strip_models_resource_prefix(raw_id: str) -> str:
    cleaned = raw_id.strip().lower()
    if cleaned.startswith("models/"):
        return cleaned[len("models/") :]
    return cleaned


def matches_model_pattern(model: ModelInfo, pattern: str) -> bool:
    """Match an exact provider model identifier (or `<provider>/<model_id>`) to a live `ModelInfo`.

    Strictly compares exact provider model IDs (case-insensitive); never matches fuzzy
    substrings, family shorthands, wildcards, or human display names.
    """
    spec_id = _strip_models_resource_prefix(pattern)
    if not spec_id:
        return False

    full_id = _strip_models_resource_prefix(model.id)
    prov = (model.provider or "").strip().lower()
    if prov and full_id.startswith(f"{prov}/"):
        provider_raw_id = _strip_models_resource_prefix(full_id[len(prov) + 1 :])
    else:
        provider_raw_id = full_id
    qualified_id = f"{prov}/{provider_raw_id}" if prov else full_id

    return spec_id in (full_id, provider_raw_id, qualified_id)


async def load_user_preferred_models_for_task(
    user_id: str | None, task: str
) -> list[str]:
    """Load the user's ordered preferred model IDs for `task` from synced `model.yaml` (if any)."""
    if not user_id:
        return []
    norm_task = normalize_agent_task(task)
    async with async_session_maker() as session:
        row = (
            await session.execute(
                select(UserPreference).where(
                    UserPreference.user_id == user_id,
                    UserPreference.key == "model.yaml",
                )
            )
        ).scalar_one_or_none()
    if row is None or not row.content.strip():
        return []
    try:
        parsed = yaml.safe_load(row.content)
    except yaml.YAMLError:
        return []
    if not isinstance(parsed, dict):
        return []
    tasks_block = parsed.get("tasks") if isinstance(parsed.get("tasks"), dict) else parsed
    if not isinstance(tasks_block, dict):
        return []
    for k, v in tasks_block.items():
        if normalize_agent_task(str(k)) == norm_task and isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
    return []


def resolve_agent_model_for_task(
    *,
    task: str,
    live_models: Sequence[ModelInfo],
    constraints: Mapping[str, TaskModelConstraint],
    user_preferred_ids: Sequence[str] = (),
) -> ModelInfo:
    """Resolve the optimal live `ModelInfo` satisfying an agent's `models.yaml` + user `model.yaml`."""
    norm_task = normalize_agent_task(task)
    task_models = [m for m in live_models if norm_task in (m.tasks or [])]
    if not task_models and norm_task == "text-generation":
        task_models = list(live_models)
    if not task_models:
        raise LookupError(f"No connected model supports task '{norm_task}'.")

    constraint = constraints.get(norm_task)
    sorted_task_models = sorted(
        task_models,
        key=lambda m: (
            0 if m.lifecycle_status == "active" else 1,
            0 if m.is_recommended else 1,
            m.rank,
            m.id,
        ),
    )
    eligible = sorted_task_models
    if constraint and constraint.needed:
        eligible = [
            m
            for m in sorted_task_models
            if any(matches_model_pattern(m, pat) for pat in constraint.needed)
        ]
        if not eligible:
            raise LookupError(
                f"No connected model satisfies agent 'needed' constraint "
                f"{constraint.needed} for task '{norm_task}'."
            )

    recommended_pool = eligible
    if constraint and constraint.recommended:
        rec_matches = [
            m
            for m in eligible
            if any(matches_model_pattern(m, pat) for pat in constraint.recommended)
        ]
        if rec_matches:
            recommended_pool = rec_matches

    # 1. Highest-priority user preference from `model.yaml` inside `recommended_pool`
    for pref_id in user_preferred_ids:
        for m in recommended_pool:
            if matches_model_pattern(m, pref_id):
                return m

    # 2. Highest-priority user preference across all `eligible` models
    for pref_id in user_preferred_ids:
        for m in eligible:
            if matches_model_pattern(m, pref_id):
                return m

    # 3. Package `recommended` in declared order
    if constraint and constraint.recommended:
        for pat in constraint.recommended:
            for m in eligible:
                if matches_model_pattern(m, pat):
                    return m

    # 4. Package `default`
    if constraint and constraint.default:
        for m in eligible:
            if matches_model_pattern(m, constraint.default):
                return m

    # 5. Best-ranked eligible live model
    return eligible[0]


# ==================== BUNDLE VALIDATION & NORMALIZATION ====================


def validate_and_normalize_agent_bundle(
    raw_files: Mapping[str, bytes],
    *,
    fallback_name: str = "agent",
    explicit_name: str | None = None,
    explicit_description: str | None = None,
) -> tuple[ParsedAgentSpec, dict[str, TaskModelConstraint], dict[str, bytes]]:
    """Validate an Agent Package file map and normalize canonical filenames."""
    clean_files: dict[str, bytes] = {}
    has_agent_md = False
    has_visible_objective = False
    sealed_objectives: list[str] = []

    for raw_rel, content in raw_files.items():
        rel = sanitize_relative_path(raw_rel)
        p = PurePosixPath(rel)
        data = bytes(content)

        if len(p.parts) == 1:
            low_name = p.name.lower()
            if low_name == "agent.md":
                rel = "AGENT.md"
                has_agent_md = True
            elif low_name in ("system.md", "sys_prompt.md", "system_prompt.md"):
                rel = "SYSTEM.md"
            elif low_name in ("models.yaml", "models.yml", "model.yaml", "model.yml"):
                rel = "models.yaml"
            elif low_name in VISIBLE_OBJECTIVE_FILENAMES:
                rel = "OBJECTIVE.md"
                has_visible_objective = True
            elif is_sealed_objective_path(low_name):
                rel = low_name
                sealed_objectives.append(rel)

        # Validate non-empty JSON syntax in `tools/*.json` early
        if (
            len(p.parts) == 2
            and p.parts[0].lower() == "tools"
            and p.suffix.lower() == ".json"
        ):
            rel = f"tools/{p.parts[1]}"
            trimmed = data.decode("utf-8", errors="replace").strip()
            if trimmed:
                try:
                    parsed_tool_json = json.loads(trimmed)
                    if not isinstance(parsed_tool_json, dict):
                        raise ValueError(f"Tool definition '{rel}' must be a JSON object.")
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSON in '{rel}': {exc}") from exc

        clean_files[rel] = data

    if not has_agent_md:
        raise ValueError("Agent package must contain a root AGENT.md file.")
    if not has_visible_objective and not sealed_objectives:
        raise ValueError(
            "Agent package must contain OBJECTIVE.md and/or an executable objective.<ext> verifier."
        )
    if len(sealed_objectives) > 1:
        raise ValueError(
            f"Agent package must contain at most one executable objective.<ext> file (found {sealed_objectives})."
        )

    parsed_spec = parse_agent_md(
        clean_files["AGENT.md"].decode("utf-8", errors="replace"),
        fallback_name=explicit_name or fallback_name,
    )
    if explicit_name:
        parsed_spec.name = normalize_customization_slug(explicit_name, fallback="agent")
    if explicit_description is not None:
        parsed_spec.description = explicit_description.strip() or None
    clean_files["AGENT.md"] = render_agent_md(parsed_spec).encode("utf-8")

    models_cfg: dict[str, TaskModelConstraint] = {}
    if "models.yaml" in clean_files:
        models_cfg = parse_agent_models_yaml(
            clean_files["models.yaml"].decode("utf-8", errors="replace")
        )

    return parsed_spec, models_cfg, clean_files


# ==================== SCOPED MCP PROJECTION & HYDRATION ====================


@dataclass(slots=True)
class ScopedMCPToolSpec:
    """An MCP server coupled with an explicit tool allowlist/denylist and argument overrides."""

    server: MCPServer
    include_tools: set[str] | None = None  # None means all tools allowed
    exclude_tools: set[str] = field(default_factory=set)
    arg_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)

    def allows_tool(self, remote_tool_name: str) -> bool:
        if remote_tool_name in self.exclude_tools:
            return False
        if self.include_tools is not None and remote_tool_name not in self.include_tools:
            return False
        return True


@dataclass(slots=True)
class HydratedAgentWorkspace:
    """Isolated runtime view of an Agent Package ready for subagent execution."""

    spec: ParsedAgentSpec
    models_constraints: dict[str, TaskModelConstraint]
    resolved_scalar_inputs: dict[str, Any]
    workspace_files: dict[str, bytes]  # Excludes AGENT.md and sealed objective.<ext>!
    sealed_objective: tuple[str, bytes] | None
    visible_objective_md: str | None
    system_prompt_md: str | None
    scoped_mcps: list[ScopedMCPToolSpec]
    agent_rules: list[ParsedMarkdownRule]
    agent_skills: dict[str, dict[str, bytes]]
    env_vars: dict[str, str]


def _interpolate_text(
    text: str,
    scalar_inputs: Mapping[str, Any],
    *,
    json_escape: bool = False,
) -> str:
    if not scalar_inputs or "{{" not in text:
        return text
    out = text
    for key, val in scalar_inputs.items():
        if isinstance(val, (dict, list)):
            rendered = json.dumps(val, ensure_ascii=False)
        elif isinstance(val, bool):
            rendered = "true" if val else "false"
        else:
            rendered = str(val)
        if json_escape:
            # Strip surrounding quotes from json.dumps so it drops cleanly inside JSON string literals
            rendered = json.dumps(rendered, ensure_ascii=False)[1:-1]
        for token in (f"{{{{{key}}}}}", f"{{{{inputs.{key}}}}}"):
            out = out.replace(token, rendered)
    return out


async def _resolve_file_input_bytes(
    raw_val: Any, user_id: str | None
) -> tuple[str | None, bytes]:
    """Decode a runtime file input from raw text, base64 dict, or Ratatosk attachment_id."""
    if isinstance(raw_val, (bytes, bytearray)):
        return None, bytes(raw_val)
    if isinstance(raw_val, str):
        return None, raw_val.encode("utf-8")
    if isinstance(raw_val, dict):
        override_path = (
            sanitize_relative_path(str(raw_val["target_path"] or raw_val.get("path")))
            if (raw_val.get("target_path") or raw_val.get("path"))
            else None
        )
        if "attachment_id" in raw_val and raw_val["attachment_id"]:
            att_id = str(raw_val["attachment_id"]).strip()
            async with async_session_maker() as session:
                att = (
                    await session.execute(
                        select(Attachment).where(
                            Attachment.id == att_id,
                            or_(
                                Attachment.user_id == user_id,
                                Attachment.user_id.is_(None),
                            ),
                        )
                    )
                ).scalar_one_or_none()
            if att is None:
                raise LookupError(f"Attachment '{att_id}' not found or inaccessible.")
            data = FileStorageManager().read_bytes(att.file_path)
            return override_path, data
        if "content_base64" in raw_val and raw_val["content_base64"]:
            return override_path, base64.b64decode(str(raw_val["content_base64"]))
        if "content" in raw_val and raw_val["content"] is not None:
            return override_path, str(raw_val["content"]).encode("utf-8")
    raise ValueError("Invalid file input value: provide string content, {content}, {content_base64}, or {attachment_id}.")


def _extract_mcp_projection_fields(
    cfg: dict[str, Any],
) -> tuple[set[str] | None, set[str], dict[str, dict[str, Any]]]:
    inc_raw = cfg.get("include_tools") or cfg.get("tools") or cfg.get("allow_tools")
    include_tools = (
        {str(t).strip() for t in inc_raw if str(t).strip()}
        if isinstance(inc_raw, list)
        else None
    )
    exc_raw = cfg.get("exclude_tools") or cfg.get("deny_tools")
    exclude_tools = (
        {str(t).strip() for t in exc_raw if str(t).strip()}
        if isinstance(exc_raw, list)
        else set()
    )
    overrides: dict[str, dict[str, Any]] = {}
    raw_ov = cfg.get("arg_overrides")
    if isinstance(raw_ov, dict):
        for t_name, mapping in raw_ov.items():
            if isinstance(mapping, dict):
                overrides[str(t_name).strip()] = dict(mapping)
    return include_tools, exclude_tools, overrides


async def hydrate_agent_runtime_files(
    *,
    base_files: Mapping[str, bytes],
    spec: ParsedAgentSpec,
    models_constraints: Mapping[str, TaskModelConstraint],
    raw_inputs: Mapping[str, Any] | None,
    file_overrides: Mapping[str, Any] | None = None,
    user_id: str | None = None,
    allow_stdio: bool = True,
) -> HydratedAgentWorkspace:
    """Materialize an isolated runtime bundle with resolved `inputs` and `*.placeholder.*` bindings."""
    ephemeral: dict[str, bytes] = dict(base_files)
    provided = dict(raw_inputs or {})
    scalar_inputs: dict[str, Any] = {}
    env_vars: dict[str, str] = {}

    # 1. Validate & resolve declared inputs
    for in_name, in_spec in spec.inputs.items():
        if in_name in provided and provided[in_name] is not None:
            val = provided[in_name]
        elif in_spec.default is not None:
            val = in_spec.default
        elif in_spec.required:
            raise ValueError(f"Missing required agent input '{in_name}'.")
        else:
            continue

        if in_spec.type == "file":
            dyn_path, file_bytes = await _resolve_file_input_bytes(val, user_id)
            target = dyn_path or in_spec.target_path or in_name
            target = sanitize_relative_path(target)
            if target.upper() == "AGENT.MD":
                raise ValueError("Overwriting AGENT.md via inputs is forbidden.")
            # If overriding objective.<ext>, remove any previous sealed objective.<other_ext>
            if is_sealed_objective_path(target.lower()):
                target = target.lower()
                for existing_k in list(ephemeral.keys()):
                    if is_sealed_objective_path(existing_k):
                        del ephemeral[existing_k]
            elif target.lower() in VISIBLE_OBJECTIVE_FILENAMES:
                target = "OBJECTIVE.md"
            ephemeral[target] = file_bytes
        else:
            if in_spec.type == "number" and not isinstance(val, (int, float)):
                val = float(val) if "." in str(val) else int(val)
            elif in_spec.type == "boolean" and not isinstance(val, bool):
                val = str(val).strip().lower() in ("1", "true", "yes", "on")
            scalar_inputs[in_name] = val
            env_key = "AGENT_INPUT_" + _ENV_KEY_RE.sub("_", in_name.upper()).strip("_")
            env_vars[env_key] = (
                json.dumps(val, ensure_ascii=False)
                if isinstance(val, (dict, list))
                else str(val)
            )

    # Undeclared extra inputs: pass through safely as scalar templates / env vars
    for extra_k, extra_v in provided.items():
        if extra_k not in spec.inputs and extra_v is not None:
            scalar_inputs[extra_k] = extra_v
            env_key = "AGENT_INPUT_" + _ENV_KEY_RE.sub("_", str(extra_k).upper()).strip("_")
            env_vars[env_key] = (
                json.dumps(extra_v, ensure_ascii=False)
                if isinstance(extra_v, (dict, list))
                else str(extra_v)
            )

    # Explicit `file_overrides` map (e.g. `{"objective.py": "...", "src/app.py": "..."}`)
    if file_overrides:
        for raw_target, raw_val in file_overrides.items():
            _, file_bytes = await _resolve_file_input_bytes(raw_val, user_id)
            target = sanitize_relative_path(raw_target)
            if target.upper() == "AGENT.MD":
                raise ValueError("Overwriting AGENT.md via file_overrides is forbidden.")
            if is_sealed_objective_path(target.lower()):
                target = target.lower()
                for existing_k in list(ephemeral.keys()):
                    if is_sealed_objective_path(existing_k):
                        del ephemeral[existing_k]
            elif target.lower() in VISIBLE_OBJECTIVE_FILENAMES:
                target = "OBJECTIVE.md"
            ephemeral[target] = file_bytes

    # 2. Interpolate scalar `{{input}}` placeholders across text & tool JSON files
    if scalar_inputs:
        for rel in list(ephemeral.keys()):
            if rel == "AGENT.md" or is_sealed_objective_path(rel):
                continue
            suffix = PurePosixPath(rel).suffix.lower()
            if suffix == ".json" and rel.startswith("tools/"):
                txt = ephemeral[rel].decode("utf-8", errors="replace")
                ephemeral[rel] = _interpolate_text(
                    txt, scalar_inputs, json_escape=True
                ).encode("utf-8")
            elif suffix in TEXT_INTERPOLABLE_EXTENSIONS:
                txt = ephemeral[rel].decode("utf-8", errors="replace")
                ephemeral[rel] = _interpolate_text(
                    txt, scalar_inputs, json_escape=False
                ).encode("utf-8")

    # 3. Hydrate `*.placeholder.*` bindings from the calling user's environment
    active_mcps_by_slug: dict[str, MCPServer] | None = None
    active_rules_by_slug: dict[str, Rule] | None = None
    accessible_skills_by_slug: dict[str, Any] | None = None

    scoped_mcps: list[ScopedMCPToolSpec] = []
    agent_rules: list[ParsedMarkdownRule] = []
    agent_skills: dict[str, dict[str, bytes]] = {}

    placeholder_paths = [
        rel for rel in sorted(ephemeral.keys()) if extract_placeholder_target(rel) is not None
    ]
    handled_skill_placeholders: set[str] = set()

    for rel in placeholder_paths:
        raw_bytes = ephemeral.pop(rel)
        target_info = extract_placeholder_target(rel)
        assert target_info is not None
        top_dir, slug, _suffix = target_info

        if top_dir == "tools":
            from ratatosk.tools.mcp import get_active_mcp_servers, sanitize_mcp_name

            if active_mcps_by_slug is None:
                servers = await get_active_mcp_servers(user_id, allow_stdio=allow_stdio)
                active_mcps_by_slug = {sanitize_mcp_name(s.name): s for s in servers}
                for s in servers:
                    active_mcps_by_slug.setdefault(
                        normalize_customization_slug(s.name), s
                    )
            trimmed = raw_bytes.decode("utf-8", errors="replace").strip()
            ph_cfg = json.loads(trimmed) if trimmed else {}
            optional = bool(ph_cfg.get("optional", False)) if isinstance(ph_cfg, dict) else False
            matched_srv = active_mcps_by_slug.get(sanitize_mcp_name(slug)) or active_mcps_by_slug.get(slug)
            if matched_srv is None:
                if optional:
                    continue
                raise LookupError(
                    f"Agent requires host MCP server '{slug}' (tools/{slug}.placeholder.json), "
                    "which is not configured or active."
                )
            inc, exc, ov = (
                _extract_mcp_projection_fields(ph_cfg)
                if isinstance(ph_cfg, dict)
                else (None, set(), {})
            )
            scoped_mcps.append(
                ScopedMCPToolSpec(
                    server=matched_srv,
                    include_tools=inc,
                    exclude_tools=exc,
                    arg_overrides=ov,
                )
            )

        elif top_dir == "rules":
            if active_rules_by_slug is None:
                async with async_session_maker() as session:
                    cond = (
                        or_(Rule.user_id.is_(None), Rule.user_id == user_id)
                        if user_id
                        else Rule.user_id.is_(None)
                    )
                    rows = (
                        await session.execute(
                            select(Rule).where(Rule.is_active.is_(True), cond)
                        )
                    ).scalars().all()
                active_rules_by_slug = {}
                for r in rows:
                    if r.user_id is None:
                        active_rules_by_slug[normalize_customization_slug(r.name)] = r
                for r in rows:
                    if r.user_id is not None:
                        active_rules_by_slug[normalize_customization_slug(r.name)] = r

            matched_rule = active_rules_by_slug.get(slug)
            if matched_rule is None:
                raise LookupError(
                    f"Agent requires host rule '{slug}' (rules/{slug}.placeholder.md), "
                    "which is not configured or active."
                )
            rendered_md = render_rule_markdown(matched_rule)
            ephemeral[f"rules/{slug}.md"] = rendered_md.encode("utf-8")

        elif top_dir == "skills":
            if slug in handled_skill_placeholders:
                continue
            handled_skill_placeholders.add(slug)
            if accessible_skills_by_slug is None:
                views = await list_accessible_skills(user_id, include_global=True)
                accessible_skills_by_slug = {
                    normalize_customization_slug(v.name): v for v in views
                }
            matched_skill = accessible_skills_by_slug.get(slug)
            if matched_skill is None:
                raise LookupError(
                    f"Agent requires host skill '{slug}' (skills/{slug}.placeholder), "
                    "which is not configured or active."
                )
            if matched_skill.storage == "ratatosk":
                _, skill_files = await read_local_skill_all_files(matched_skill.id)
            else:
                skill_files = {}
                for f_sum in matched_skill.files:
                    loaded = await resolve_and_read_skill_file(
                        user_id,
                        matched_skill.name,
                        f_sum.relative_path,
                        storage=matched_skill.storage,
                    )
                    content_str = str(loaded.get("content") or "")
                    skill_files[f_sum.relative_path] = content_str.encode("utf-8")
            for s_rel, s_bytes in skill_files.items():
                ephemeral[f"skills/{slug}/{s_rel}"] = s_bytes

    # 4. Collect inline `tools/*.json`, `rules/*.md`, `skills/*/SKILL.md`, and separate sealed objective
    from ratatosk.endpoints.db_manipulation.mcp.models import MCPTransport
    from ratatosk.endpoints.db_manipulation.mcp.parser import (
        normalize_mcp_server_entry,
    )

    for rel, data in sorted(ephemeral.items()):
        p = PurePosixPath(rel)
        if len(p.parts) == 2 and p.parts[0] == "tools" and p.suffix.lower() == ".json":
            raw_txt = data.decode("utf-8", errors="replace").strip()
            if not raw_txt:
                continue
            cfg = json.loads(raw_txt)
            srv_payload = (
                cfg["mcpServer"] if isinstance(cfg.get("mcpServer"), dict) else cfg
            )
            norm = normalize_mcp_server_entry(p.stem, srv_payload)
            if norm.transport == MCPTransport.STDIO and not allow_stdio:
                raise PermissionError(
                    f"Agent MCP tool '{p.name}' uses local stdio transport, which is disabled by your access policy."
                )
            temp_srv = MCPServer(
                name=norm.name,
                transport=norm.transport.value,
                command_or_url=norm.command_or_url,
                args=norm.args,
                env_or_headers=norm.env_or_headers,
                is_active=norm.is_active,
            )
            inc, exc, ov = _extract_mcp_projection_fields(cfg)
            scoped_mcps.append(
                ScopedMCPToolSpec(
                    server=temp_srv,
                    include_tools=inc,
                    exclude_tools=exc,
                    arg_overrides=ov,
                )
            )
        elif len(p.parts) == 2 and p.parts[0] == "rules" and p.suffix.lower() in (".md", ".mdc"):
            agent_rules.append(
                parse_markdown_rule(rel, data.decode("utf-8", errors="replace"))
            )
        elif len(p.parts) >= 3 and p.parts[0] == "skills":
            skill_slug = normalize_customization_slug(p.parts[1], fallback=p.parts[1])
            inner_rel = "/".join(p.parts[2:])
            agent_skills.setdefault(skill_slug, {})[inner_rel] = data

    sealed_objective: tuple[str, bytes] | None = None
    workspace_files: dict[str, bytes] = {}
    for rel, data in ephemeral.items():
        if rel == "AGENT.md":
            # Strictly orchestrator-only: NEVER visible inside the subagent workspace!
            continue
        if is_sealed_objective_path(rel):
            sealed_objective = (rel, data)
            continue
        workspace_files[rel] = data

    visible_obj = (
        workspace_files["OBJECTIVE.md"].decode("utf-8", errors="replace")
        if "OBJECTIVE.md" in workspace_files
        else None
    )
    sys_md = (
        workspace_files["SYSTEM.md"].decode("utf-8", errors="replace")
        if "SYSTEM.md" in workspace_files
        else None
    )

    return HydratedAgentWorkspace(
        spec=spec,
        models_constraints=dict(models_constraints),
        resolved_scalar_inputs=scalar_inputs,
        workspace_files=workspace_files,
        sealed_objective=sealed_objective,
        visible_objective_md=visible_obj,
        system_prompt_md=sys_md,
        scoped_mcps=scoped_mcps,
        agent_rules=agent_rules,
        agent_skills=agent_skills,
        env_vars=env_vars,
    )
