"""Isolated Subagent Runtime (`sync` & `async` + Sealed Objective Gate + Scoped Tools).

Enforces all Open Agent Package (`AGENT.md` v1.0) security & token-economy invariants:
1. `AGENT.md` is NEVER visible to the subagent.
2. Executable `objective.<ext>` verifiers live in a sealed sibling directory outside
   the subagent's readable workspace; `stderr` tracebacks are never echoed to the subagent.
3. `SYSTEM.md` replaces the bloated host system prompt by default (`replace` mode).
4. `tools/*.json` exposes only the projected MCP tool subset and enforces `arg_overrides`.
5. Supports both synchronous (`sync`) and background (`async`) tracked agent runs.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import logging
import os
import secrets
import shutil
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.genai import types as genai_types

from ratatosk.core.policies import enforce_daily_quotas, resolve_user_policy_by_id
from ratatosk.db import get_final_system_prompts
from ratatosk.db.usage import compute_model_cost_usd, record_usage_log
from ratatosk.providers.agents_spec import (
    HydratedAgentWorkspace,
    ParsedAgentSpec,
    ScopedMCPToolSpec,
    hydrate_agent_runtime_files,
    load_user_preferred_models_for_task,
    parse_agent_md,
    parse_agent_models_yaml,
    resolve_agent_model_for_task,
)
from ratatosk.providers.agents_storage import (
    read_local_agent_all_files,
    resolve_agent_by_name_or_id,
)
from ratatosk.providers.openai_compatible.provider import (
    _build_request_headers,
    build_openai_endpoint,
)
from ratatosk.providers.skills import parse_skill_md, sanitize_relative_path
from ratatosk.tools.builtin import ToolContext, builtin_registry
from ratatosk.tools.mcp import (
    MCPToolBinding,
    build_mcp_tool_name,
    clean_mcp_input_schema,
    execute_mcp_tool,
    open_mcp_client,
)

logger = logging.getLogger(__name__)

MAX_AGENT_RECURSION_DEPTH = 3
MAX_WORKSPACE_READ_CHARS = 48_000
MAX_RUN_HISTORY_KEPT = 200

_current_agent_depth: contextvars.ContextVar[int] = contextvars.ContextVar(
    "ratatosk_agent_recursion_depth", default=0
)


@dataclass(slots=True)
class ObjectiveVerdict:
    passed: bool
    reason: str
    score: float | None = None
    private_stderr: str = ""

    def to_subagent_dict(self) -> dict[str, Any]:
        """Sanitized payload safe to show to the subagent (zero stderr/source leak!)."""
        out: dict[str, Any] = {"passed": self.passed, "reason": self.reason}
        if self.score is not None:
            out["score"] = self.score
        return out


@dataclass(slots=True)
class LLMTurnResponse:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # [{id, name, args}]
    input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0


LLMTurnDriver = Callable[
    [str, str, list[dict[str, Any]], list[dict[str, Any]]],
    Awaitable[LLMTurnResponse],
]


@dataclass(slots=True)
class AgentRunRecord:
    run_id: str
    agent_id: str
    agent_name: str
    user_id: str | None
    mode: str  # "sync" | "async"
    status: str = "running"  # "running" | "completed" | "failed" | "cancelled"
    model: str | None = None
    provider: str | None = None
    rounds_used: int = 0
    objective_attempts: int = 0
    objective_passed: bool | None = None
    objective_reason: str | None = None
    outputs: Any = None
    modified_files: dict[str, str] = field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    diagnostics_stderr: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    _task: asyncio.Task[Any] | None = field(default=None, repr=False)

    def to_dict(self, *, include_diagnostics: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "mode": self.mode,
            "status": self.status,
            "model": self.model,
            "provider": self.provider,
            "rounds_used": self.rounds_used,
            "objective_attempts": self.objective_attempts,
            "objective_passed": self.objective_passed,
            "objective_reason": self.objective_reason,
            "outputs": self.outputs,
            "modified_files": dict(self.modified_files),
            "usage": {
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost_usd, 8),
            },
            "error": self.error,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }
        if include_diagnostics and self.diagnostics_stderr:
            data["diagnostics_stderr"] = self.diagnostics_stderr
        return data


def _select_interpreter(filename: str) -> list[str]:
    ext = Path(filename).suffix.lower()
    if ext == ".py":
        return [sys.executable]
    if ext == ".bash":
        return ["bash"]
    if ext == ".sh":
        return ["sh"]
    if ext in (".js", ".mjs"):
        return ["node"]
    raise ValueError(f"Unsupported executable script extension: '{ext}'")


async def run_sealed_objective(
    *,
    sealed_file_path: Path,
    workspace_dir: Path,
    agent_name: str,
    resolved_inputs: Mapping[str, Any],
    candidate_output: Any,
    extra_env: Mapping[str, str],
    timeout_seconds: float = 30.0,
) -> ObjectiveVerdict:
    """Execute the sealed `objective.<ext>` verifier in an isolated subprocess.

    Never exposes `sealed_file_path` in `workspace_dir` and never echoes `stderr`
    tracebacks back to the subagent.
    """
    cmd = [*_select_interpreter(sealed_file_path.name), str(sealed_file_path)]
    stdin_payload = json.dumps(
        {
            "agent": agent_name,
            "inputs": dict(resolved_inputs),
            "output": candidate_output,
            "workspace_dir": str(workspace_dir),
        },
        ensure_ascii=False,
    ).encode("utf-8")

    proc_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("RATATOSK_") and "KEY" not in k and "SECRET" not in k
    }
    proc_env.update(extra_env)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(workspace_dir),
            env=proc_env,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(stdin_payload), timeout=timeout_seconds
            )
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            return ObjectiveVerdict(
                passed=False,
                reason=f"Objective verification timed out after {timeout_seconds:.0f}s.",
            )
    except Exception as exc:  # noqa: BLE001
        return ObjectiveVerdict(
            passed=False,
            reason="Objective verifier could not be launched on host.",
            private_stderr=str(exc),
        )

    stdout_txt = stdout_b.decode("utf-8", errors="replace").strip()
    stderr_txt = stderr_b.decode("utf-8", errors="replace").strip()[:4000]

    # Parse last non-empty JSON line or full stdout JSON
    parsed: Any = None
    if stdout_txt:
        try:
            parsed = json.loads(stdout_txt)
        except json.JSONDecodeError:
            for line in reversed(stdout_txt.splitlines()):
                line = line.strip()
                if line.startswith(("{", "true", "false")):
                    try:
                        parsed = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        continue

    if isinstance(parsed, bool):
        return ObjectiveVerdict(
            passed=parsed,
            reason="Objective passed." if parsed else "Objective check returned false.",
            private_stderr=stderr_txt,
        )
    if isinstance(parsed, dict) and "passed" in parsed:
        passed_bool = bool(parsed["passed"])
        reason_str = str(
            parsed.get("reason")
            or ("Objective passed." if passed_bool else "Objective check failed.")
        ).strip()[:1000]
        raw_score = parsed.get("score")
        score_val = float(raw_score) if isinstance(raw_score, (int, float)) else None
        return ObjectiveVerdict(
            passed=passed_bool,
            reason=reason_str,
            score=score_val,
            private_stderr=stderr_txt,
        )

    return ObjectiveVerdict(
        passed=False,
        reason="Objective verifier exited without returning a valid boolean or {'passed': bool, 'reason': ...} JSON verdict.",
        private_stderr=stderr_txt or f"exit_code={proc.returncode}, stdout={stdout_txt[:400]}",
    )


async def _discover_scoped_mcp_tools(
    scoped_specs: list[ScopedMCPToolSpec],
) -> tuple[
    list[dict[str, Any]],
    dict[str, tuple[MCPToolBinding, dict[str, Any]]],
]:
    """Connect to each scoped MCP server and project ONLY allowed tool schemas."""
    declarations: list[dict[str, Any]] = []
    bindings: dict[str, tuple[MCPToolBinding, dict[str, Any]]] = {}

    for spec in scoped_specs:
        try:
            async with open_mcp_client(spec.server, timeout_seconds=12.0) as client:
                tools_res = await client.list_tools()
                for tool in tools_res.tools:
                    if not spec.allows_tool(tool.name):
                        continue
                    full_name = build_mcp_tool_name(spec.server.name, tool.name)
                    desc = (tool.description or tool.title or tool.name).strip()
                    schema = clean_mcp_input_schema(tool.input_schema)
                    # Hide overridden parameters from the LLM schema so it cannot waste tokens or fight overrides
                    forced = spec.arg_overrides.get(tool.name) or {}
                    if forced and isinstance(schema.get("properties"), dict):
                        props = {
                            k: v
                            for k, v in schema["properties"].items()
                            if k not in forced
                        }
                        schema = dict(schema, properties=props)
                        if isinstance(schema.get("required"), list):
                            schema["required"] = [
                                r for r in schema["required"] if r not in forced
                            ]
                    declarations.append(
                        {
                            "name": full_name,
                            "description": f"[MCP: {spec.server.name}] {desc}",
                            "parameters": schema,
                        }
                    )
                    bindings[full_name] = (
                        MCPToolBinding(
                            full_name=full_name,
                            remote_tool_name=tool.name,
                            server=spec.server,
                        ),
                        dict(forced),
                    )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Scoped MCP discovery failed for '%s': %s", spec.server.name, exc
            )
    return declarations, bindings


async def _build_subagent_system_prompt(hydrated: HydratedAgentWorkspace) -> str:
    """Assemble the subagent's lean internal system prompt (never includes AGENT.md!)."""
    blocks: list[str] = []

    if hydrated.system_prompt_md is not None:
        if hydrated.spec.system_prompt_mode == "append":
            host_prompt = await get_final_system_prompts()
            if host_prompt:
                blocks.append(host_prompt)
        blocks.append(hydrated.system_prompt_md.strip())
    else:
        host_prompt = await get_final_system_prompts()
        if host_prompt:
            blocks.append(host_prompt)

    active_rules = [r for r in hydrated.agent_rules if r.is_active and r.content.strip()]
    if active_rules:
        rule_lines = ["<agent_rules>"]
        for r in active_rules:
            rule_lines.append(f"## Rule: {r.name}\n{r.content.strip()}")
        rule_lines.append("</agent_rules>")
        blocks.append("\n\n".join(rule_lines))

    if hydrated.agent_skills:
        skill_lines = [
            "<agent_skills>",
            "Bundled skills available inside `skills/<name>/SKILL.md` (read via `read_workspace_file`):",
        ]
        for slug, s_files in sorted(hydrated.agent_skills.items()):
            desc = ""
            if "SKILL.md" in s_files:
                parsed_s = parse_skill_md(
                    s_files["SKILL.md"].decode("utf-8", errors="replace"),
                    fallback_name=slug,
                )
                desc = parsed_s.description or ""
            skill_lines.append(f"- skills/{slug}/SKILL.md: {desc}")
        skill_lines.append("</agent_skills>")
        blocks.append("\n".join(skill_lines))

    if hydrated.visible_objective_md:
        blocks.append(
            f"<objective>\n{hydrated.visible_objective_md.strip()}\n</objective>"
        )

    out_contract = ["<completion_protocol>"]
    if hydrated.spec.outputs:
        out_contract.append(
            "Required output fields when calling `submit_output`: "
            + json.dumps(
                {k: v.to_dict() for k, v in hydrated.spec.outputs.items()},
                ensure_ascii=False,
            )
        )
    if hydrated.sealed_objective is not None:
        out_contract.append(
            "A sealed objective verifier guards completion. Call `verify_objective` to test candidate outputs "
            "or `submit_output` when ready; if verification fails, address `reason` and retry."
        )
    else:
        out_contract.append(
            "Call `submit_output` with your final structured result once all objective criteria are met."
        )
    out_contract.append("</completion_protocol>")
    blocks.append("\n".join(out_contract))

    return "\n\n".join(b for b in blocks if b)


def _validate_output_contract(
    spec: ParsedAgentSpec, candidate: Any
) -> str | None:
    """Return an error string if required output keys from `AGENT.md` are missing."""
    if not spec.outputs:
        return None
    if not isinstance(candidate, dict):
        return (
            "Output must be a JSON object containing required keys: "
            + ", ".join(k for k, v in spec.outputs.items() if v.required)
        )
    missing = [
        k
        for k, v in spec.outputs.items()
        if v.required and (k not in candidate or candidate[k] is None)
    ]
    if missing:
        return f"Missing required output fields: {missing}"
    return None


async def _emulate_json_tool_turn_google(
    *,
    client: Any,
    clean_model: str,
    system_prompt: str,
    conversation_turns: list[dict[str, Any]],
    tool_specs: list[dict[str, Any]],
) -> LLMTurnResponse:
    """Fallback JSON tool-call protocol for open-weights Google models lacking native function-calling API."""
    tools_doc = json.dumps(tool_specs, ensure_ascii=False)
    preamble = (
        f"{system_prompt}\n\n"
        "You do not have native API tool bindings; instead, to invoke tools you MUST respond ONLY "
        'with a valid JSON object of the form: {"tool_calls": [{"name": "<tool_name>", "args": {...}}]}.\n'
        f"Available tools:\n{tools_doc}\n"
    )
    contents: list[dict[str, Any]] = []
    first_user_seen = False
    for turn in conversation_turns:
        role = turn["role"]
        if role == "user":
            txt = turn["content"]
            if not first_user_seen:
                txt = f"{preamble}\n---\n{txt}"
                first_user_seen = True
            contents.append({"role": "user", "parts": [{"text": txt}]})
        elif role == "assistant":
            payload = (
                json.dumps({"tool_calls": turn["tool_calls"]}, ensure_ascii=False)
                if turn.get("tool_calls")
                else (turn.get("content") or "")
            )
            contents.append({"role": "model", "parts": [{"text": payload}]})
        elif role == "tool":
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                f"Tool result for `{turn['name']}`:\n"
                                f"{json.dumps(turn['result'], ensure_ascii=False)}"
                            )
                        }
                    ],
                }
            )

    resp = await client.aio.models.generate_content(
        model=clean_model,
        contents=contents,
        config=genai_types.GenerateContentConfig(
            temperature=0.2,
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        ),
    )
    raw_txt = (getattr(resp, "text", None) or "").strip()
    cleaned = raw_txt
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3:
            cleaned = "\n".join(lines[1:-1]).strip()
    t_calls: list[dict[str, Any]] = []
    try:
        start_brace = cleaned.find("{")
        end_brace = cleaned.rfind("}")
        if start_brace != -1 and end_brace > start_brace:
            parsed = json.loads(cleaned[start_brace : end_brace + 1])
            if isinstance(parsed, dict):
                raw_list = parsed.get("tool_calls")
                if isinstance(raw_list, list):
                    for idx, item in enumerate(raw_list):
                        if isinstance(item, dict) and item.get("name"):
                            t_calls.append(
                                {
                                    "id": f"emu_{idx}",
                                    "name": str(item["name"]),
                                    "args": dict(item.get("args") or {}),
                                }
                            )
                elif parsed.get("name"):
                    t_calls.append(
                        {
                            "id": "emu_0",
                            "name": str(parsed["name"]),
                            "args": dict(parsed.get("args") or {}),
                        }
                    )
    except json.JSONDecodeError:
        pass

    usage = getattr(resp, "usage_metadata", None)
    return LLMTurnResponse(
        text="" if t_calls else raw_txt,
        tool_calls=t_calls,
        input_tokens=int(getattr(usage, "prompt_token_count", 0) or 0) if usage else 0,
        output_tokens=int(getattr(usage, "candidates_token_count", 0) or 0) if usage else 0,
    )


async def _default_provider_llm_turn(
    provider_obj: Any,
    clean_model: str,
    system_prompt: str,
    conversation_turns: list[dict[str, Any]],
    tool_specs: list[dict[str, Any]],
) -> LLMTurnResponse:
    """Execute one non-streaming LLM turn on GoogleProvider or OpenAICompatibleProvider."""
    if provider_obj.provider_id == "google":
        client = provider_obj._get_client()
        contents: list[dict[str, Any]] = []
        for turn in conversation_turns:
            role = turn["role"]
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": turn["content"]}]})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if turn.get("content"):
                    parts.append({"text": turn["content"]})
                for tc in turn.get("tool_calls") or []:
                    part_d: dict[str, Any] = {
                        "function_call": {"name": tc["name"], "args": tc.get("args") or {}}
                    }
                    if tc.get("thought_signature"):
                        part_d["thought_signature"] = tc["thought_signature"]
                    parts.append(part_d)
                contents.append({"role": "model", "parts": parts or [{"text": ""}]})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "function_response": {
                                    "name": turn["name"],
                                    "response": turn["result"],
                                }
                            }
                        ],
                    }
                )

        g_tools = (
            [
                genai_types.Tool(
                    function_declarations=[
                        genai_types.FunctionDeclaration(
                            name=t["name"],
                            description=t["description"],
                            parameters_json_schema=t["parameters"],
                        )
                        for t in tool_specs
                    ]
                )
            ]
            if tool_specs
            else None
        )
        try:
            resp = await client.aio.models.generate_content(
                model=clean_model,
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system_prompt or None,
                    tools=g_tools,
                    temperature=0.3,
                    automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                        disable=True
                    ),
                ),
            )
        except Exception as exc:
            err_low = str(exc).lower()
            if (
                "developer instruction is not enabled" not in err_low
                and "function calling is not enabled" not in err_low
                and "tool use is not supported" not in err_low
            ):
                raise
            # Fallback for lightweight open-weights models without native function-calling API
            return await _emulate_json_tool_turn_google(
                client=client,
                clean_model=clean_model,
                system_prompt=system_prompt,
                conversation_turns=conversation_turns,
                tool_specs=tool_specs,
            )
        text_chunks: list[str] = []
        t_calls: list[dict[str, Any]] = []
        candidates = getattr(resp, "candidates", None) or []
        if candidates:
            content_obj = getattr(candidates[0], "content", None)
            for idx, p in enumerate(getattr(content_obj, "parts", None) or []):
                if getattr(p, "thought", False):
                    continue
                fc = getattr(p, "function_call", None)
                if fc is not None and getattr(fc, "name", None):
                    call_entry: dict[str, Any] = {
                        "id": getattr(fc, "id", None) or f"call_{idx}",
                        "name": fc.name,
                        "args": dict(getattr(fc, "args", None) or {}),
                    }
                    sig = getattr(p, "thought_signature", None)
                    if sig:
                        call_entry["thought_signature"] = sig
                    t_calls.append(call_entry)
                elif getattr(p, "text", None):
                    text_chunks.append(str(p.text))

        usage = getattr(resp, "usage_metadata", None)
        return LLMTurnResponse(
            text="".join(text_chunks),
            tool_calls=t_calls,
            input_tokens=int(getattr(usage, "prompt_token_count", 0) or 0) if usage else 0,
            output_tokens=int(getattr(usage, "candidates_token_count", 0) or 0) if usage else 0,
            thoughts_tokens=int(getattr(usage, "thoughts_token_count", 0) or 0) if usage else 0,
        )

    # OpenAI-compatible subprovider
    messages: list[dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    for turn in conversation_turns:
        role = turn["role"]
        if role == "user":
            messages.append({"role": "user", "content": turn["content"]})
        elif role == "assistant":
            msg_d: dict[str, Any] = {"role": "assistant", "content": turn.get("content") or ""}
            if turn.get("tool_calls"):
                msg_d["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                        },
                    }
                    for tc in turn["tool_calls"]
                ]
            messages.append(msg_d)
        elif role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": turn["tool_call_id"],
                    "name": turn["name"],
                    "content": json.dumps(turn["result"], ensure_ascii=False),
                }
            )

    payload: dict[str, Any] = {
        "model": provider_obj._strip_provider_prefix(clean_model),
        "messages": messages,
        "stream": False,
        "temperature": 0.3,
    }
    if tool_specs:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tool_specs
        ]

    endpoint = build_openai_endpoint(provider_obj.config.base_url, "chat/completions")
    headers = _build_request_headers(
        api_key=provider_obj.config.api_key,
        extra_headers=provider_obj.config.extra_headers,
    )
    client, owns = provider_obj._make_client()
    try:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    finally:
        if owns:
            await client.aclose()

    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    t_calls = []
    for idx, raw_tc in enumerate(msg.get("tool_calls") or []):
        fn = raw_tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            parsed_args = (
                json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            )
        except json.JSONDecodeError:
            parsed_args = {}
        t_calls.append(
            {
                "id": raw_tc.get("id") or f"call_{idx}",
                "name": str(fn.get("name") or ""),
                "args": parsed_args if isinstance(parsed_args, dict) else {},
            }
        )
    usage_d = data.get("usage") or {}
    return LLMTurnResponse(
        text=str(msg.get("content") or ""),
        tool_calls=t_calls,
        input_tokens=int(usage_d.get("prompt_tokens") or 0),
        output_tokens=int(usage_d.get("completion_tokens") or 0),
    )


class AgentRunManager:
    """Executes and tracks synchronous and asynchronous Open Agent Package runs."""

    def __init__(self) -> None:
        self._runs: dict[str, AgentRunRecord] = {}

    def _register_run(self, record: AgentRunRecord) -> None:
        if len(self._runs) >= MAX_RUN_HISTORY_KEPT:
            terminal = [
                k
                for k, r in self._runs.items()
                if r.status in ("completed", "failed", "cancelled")
            ]
            for old_k in terminal[: max(1, len(terminal) // 2)]:
                self._runs.pop(old_k, None)
        self._runs[record.run_id] = record

    def get_run(
        self, run_id: str, *, user_id: str | None = None, is_admin: bool = False
    ) -> AgentRunRecord:
        rec = self._runs.get(run_id)
        if rec is None:
            raise LookupError(f"Agent run '{run_id}' not found.")
        if not is_admin and rec.user_id != user_id:
            raise PermissionError("Not authorized to inspect this agent run.")
        return rec

    def list_runs(
        self, *, user_id: str | None = None, is_admin: bool = False
    ) -> list[AgentRunRecord]:
        items = [
            r
            for r in self._runs.values()
            if is_admin or r.user_id == user_id
        ]
        return sorted(items, key=lambda r: r.started_at, reverse=True)

    def cancel_run(
        self, run_id: str, *, user_id: str | None = None, is_admin: bool = False
    ) -> AgentRunRecord:
        rec = self.get_run(run_id, user_id=user_id, is_admin=is_admin)
        if rec.status == "running" and rec._task is not None:
            rec._task.cancel()
            rec.status = "cancelled"
            rec.finished_at = datetime.now(UTC)
        return rec

    async def invoke(
        self,
        *,
        agent_name_or_id: str,
        inputs: Mapping[str, Any] | None = None,
        file_overrides: Mapping[str, Any] | None = None,
        mode_override: str | None = None,
        user_id: str | None = None,
        is_admin: bool = False,
        conversation_id: str | None = None,
        llm_turn_fn: LLMTurnDriver | None = None,
    ) -> dict[str, Any]:
        """Hydrate and execute an Open Agent Package (`sync` or `async`)."""
        depth = _current_agent_depth.get()
        if depth >= MAX_AGENT_RECURSION_DEPTH:
            raise RuntimeError(
                f"Maximum subagent recursion depth ({MAX_AGENT_RECURSION_DEPTH}) exceeded."
            )

        policy = await resolve_user_policy_by_id(user_id, is_admin=is_admin)
        if not policy.get("capabilities.use_agents"):
            raise PermissionError("Subagents are disabled by your access policy.")
        if not policy.admin_bypass:
            await enforce_daily_quotas(policy)

        agent = await resolve_agent_by_name_or_id(
            user_id, agent_name_or_id, only_active=True, include_global=True
        )
        base_files = await read_local_agent_all_files(agent)
        spec = parse_agent_md(
            base_files["AGENT.md"].decode("utf-8", errors="replace"),
            fallback_name=agent.name,
        )
        models_constraints = (
            parse_agent_models_yaml(
                base_files["models.yaml"].decode("utf-8", errors="replace")
            )
            if "models.yaml" in base_files
            else {}
        )

        allow_stdio = bool(policy.get("tools.use_mcp_stdio"))
        allow_exec = bool(policy.get("capabilities.execute_code"))

        hydrated = await hydrate_agent_runtime_files(
            base_files=base_files,
            spec=spec,
            models_constraints=models_constraints,
            raw_inputs=inputs,
            file_overrides=file_overrides,
            user_id=user_id,
            allow_stdio=allow_stdio,
        )
        if hydrated.sealed_objective is not None and not allow_exec:
            raise PermissionError(
                "Executing sealed objective verifiers requires 'capabilities.execute_code' in your access policy."
            )

        # Resolve live model satisfying agent `models.yaml` + user `model.yaml`
        from ratatosk.providers import provider as global_provider

        live_models = await global_provider.list_models(force_update=False)
        if not policy.admin_bypass:
            live_models = [
                m
                for m in live_models
                if policy.is_model_allowed(m.id, m.provider)
            ]
        user_prefs = await load_user_preferred_models_for_task(
            user_id, "text-generation"
        )
        chosen_model = resolve_agent_model_for_task(
            task="text-generation",
            live_models=live_models,
            constraints=models_constraints,
            user_preferred_ids=user_prefs,
        )
        sub_provider, clean_model = await global_provider._get_provider_for_model(
            chosen_model.id
        )

        eff_mode = (
            mode_override.strip().lower()
            if mode_override and mode_override.strip().lower() in ("sync", "async")
            else spec.execution_mode
        )
        record = AgentRunRecord(
            run_id=f"run_{uuid.uuid4().hex[:16]}",
            agent_id=agent.id,
            agent_name=spec.name,
            user_id=user_id,
            mode=eff_mode,
            model=chosen_model.id,
            provider=sub_provider.provider_id,
        )
        self._register_run(record)

        coro = self._execute_hydrated_run(
            record=record,
            hydrated=hydrated,
            sub_provider=sub_provider,
            clean_model=clean_model,
            allow_exec=allow_exec,
            allow_mcp=bool(policy.get("tools.use_mcp")),
            is_admin=is_admin,
            conversation_id=conversation_id,
            parent_depth=depth,
            llm_turn_fn=llm_turn_fn,
        )

        if eff_mode == "async":
            record._task = asyncio.create_task(coro)
            return {
                "run_id": record.run_id,
                "agent_name": record.agent_name,
                "mode": "async",
                "status": "running",
                "model": record.model,
            }

        await coro
        return record.to_dict(include_diagnostics=is_admin)

    async def _execute_hydrated_run(
        self,
        *,
        record: AgentRunRecord,
        hydrated: HydratedAgentWorkspace,
        sub_provider: Any,
        clean_model: str,
        allow_exec: bool,
        allow_mcp: bool,
        is_admin: bool,
        conversation_id: str | None,
        parent_depth: int,
        llm_turn_fn: LLMTurnDriver | None,
    ) -> None:
        token = _current_agent_depth.set(parent_depth + 1)
        tmp_root = Path(
            tempfile.mkdtemp(prefix=f"ratatosk_agent_{record.agent_name}_")
        ).resolve()
        workspace_dir = (tmp_root / "workspace").resolve()
        sealed_dir = (tmp_root / f".sealed_{secrets.token_hex(8)}").resolve()

        try:
            workspace_dir.mkdir(parents=True, exist_ok=True)
            for rel, data in hydrated.workspace_files.items():
                dest = (workspace_dir / rel).resolve()
                if dest.is_relative_to(workspace_dir):
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)

            sealed_script_path: Path | None = None
            if hydrated.sealed_objective is not None:
                sealed_dir.mkdir(parents=True, exist_ok=True)
                obj_name, obj_bytes = hydrated.sealed_objective
                sealed_script_path = (sealed_dir / obj_name).resolve()
                sealed_script_path.write_bytes(obj_bytes)

            await asyncio.wait_for(
                self._run_tool_loop(
                    record=record,
                    hydrated=hydrated,
                    workspace_dir=workspace_dir,
                    sealed_script_path=sealed_script_path,
                    sub_provider=sub_provider,
                    clean_model=clean_model,
                    allow_exec=allow_exec,
                    allow_mcp=allow_mcp,
                    is_admin=is_admin,
                    conversation_id=conversation_id,
                    llm_turn_fn=llm_turn_fn,
                ),
                timeout=hydrated.spec.timeout_seconds,
            )
        except asyncio.CancelledError:
            record.status = "cancelled"
            record.error = "Agent run was cancelled."
        except TimeoutError:
            record.status = "failed"
            record.error = (
                f"Agent run exceeded timeout ({hydrated.spec.timeout_seconds:.0f}s)."
            )
        except Exception as exc:  # noqa: BLE001
            record.status = "failed"
            record.error = str(exc)
        finally:
            record.finished_at = datetime.now(UTC)
            _current_agent_depth.reset(token)
            shutil.rmtree(tmp_root, ignore_errors=True)

            if (record.input_tokens > 0 or record.output_tokens > 0) and record.user_id:
                try:
                    await record_usage_log(
                        user_id=record.user_id,
                        provider=record.provider or "ratatosk",
                        model=record.model or clean_model,
                        operation_type="agent_run",
                        input_tokens=record.input_tokens,
                        output_tokens=record.output_tokens,
                        cost_usd=record.cost_usd,
                        conversation_id=conversation_id,
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("Failed to log agent_run usage", exc_info=True)

    async def _run_tool_loop(
        self,
        *,
        record: AgentRunRecord,
        hydrated: HydratedAgentWorkspace,
        workspace_dir: Path,
        sealed_script_path: Path | None,
        sub_provider: Any,
        clean_model: str,
        allow_exec: bool,
        allow_mcp: bool,
        is_admin: bool,
        conversation_id: str | None,
        llm_turn_fn: LLMTurnDriver | None,
    ) -> None:
        system_prompt = await _build_subagent_system_prompt(hydrated)
        has_scripts = any(k.startswith("scripts/") for k in hydrated.workspace_files)

        # Build isolated subagent tool declarations & handlers
        tool_specs: list[dict[str, Any]] = [
            {
                "name": "list_workspace_files",
                "description": "List relative file paths inside your isolated agent workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "default": "."},
                    },
                },
            },
            {
                "name": "read_workspace_file",
                "description": "Read a UTF-8 file inside your isolated agent workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_workspace_file",
                "description": "Create or overwrite a UTF-8 file (e.g. report.md or fixed code) inside your workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "submit_output",
                "description": "Submit final structured outputs for objective validation and complete the run.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "output": {
                            "type": "object",
                            "description": "Final output object matching required outputs.",
                        }
                    },
                    "required": ["output"],
                },
            },
        ]

        if has_scripts and allow_exec:
            tool_specs.append(
                {
                    "name": "run_workspace_script",
                    "description": "Execute a helper script under `scripts/` inside your workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "script_path": {"type": "string"},
                            "args": {
                                "type": "array",
                                "items": {"type": "string"},
                                "default": [],
                            },
                        },
                        "required": ["script_path"],
                    },
                }
            )

        if sealed_script_path is not None:
            tool_specs.append(
                {
                    "name": "verify_objective",
                    "description": "Run the sealed objective verifier against a candidate output without completing yet.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "candidate_output": {"type": "object", "default": {}},
                        },
                    },
                }
            )

        mcp_bindings: dict[str, tuple[MCPToolBinding, dict[str, Any]]] = {}
        if allow_mcp and hydrated.scoped_mcps:
            mcp_decls, mcp_bindings = await _discover_scoped_mcp_tools(
                hydrated.scoped_mcps
            )
            tool_specs.extend(mcp_decls)

        allowed_builtins: dict[str, Any] = {}
        for b_name in hydrated.spec.builtin_tools:
            b_spec = builtin_registry.get(b_name)
            if b_spec is not None and (not b_spec.admin_only or is_admin):
                allowed_builtins[b_name] = b_spec
                tool_specs.append(
                    {
                        "name": b_spec.name,
                        "description": b_spec.description,
                        "parameters": b_spec.parameters_schema,
                    }
                )

        def _confine_path(raw_rel: str) -> Path:
            clean = sanitize_relative_path(raw_rel)
            if clean.upper() == "AGENT.MD" or (
                sealed_script_path is not None
                and clean.lower() == sealed_script_path.name.lower()
            ):
                raise PermissionError(
                    f"Access denied: '{raw_rel}' is sealed and unreadable by the subagent."
                )
            resolved = (workspace_dir / clean).resolve()
            if not resolved.is_relative_to(workspace_dir):
                raise PermissionError("Path traversal outside workspace is forbidden.")
            return resolved

        async def _check_gate(candidate: Any) -> dict[str, Any]:
            schema_err = _validate_output_contract(hydrated.spec, candidate)
            if schema_err:
                return {"passed": False, "reason": schema_err}
            if sealed_script_path is None:
                record.objective_passed = True
                record.objective_reason = "Output contract satisfied."
                return {"passed": True, "reason": record.objective_reason}

            record.objective_attempts += 1
            verdict = await run_sealed_objective(
                sealed_file_path=sealed_script_path,
                workspace_dir=workspace_dir,
                agent_name=hydrated.spec.name,
                resolved_inputs=hydrated.resolved_scalar_inputs,
                candidate_output=candidate,
                extra_env=hydrated.env_vars,
            )
            record.objective_passed = verdict.passed
            record.objective_reason = verdict.reason
            if verdict.private_stderr:
                record.diagnostics_stderr = verdict.private_stderr
            return verdict.to_subagent_dict()

        initial_task_msg = "Execute your assigned task."
        if hydrated.resolved_scalar_inputs:
            initial_task_msg += "\n\nInputs:\n" + json.dumps(
                hydrated.resolved_scalar_inputs, ensure_ascii=False, indent=2
            )

        turns: list[dict[str, Any]] = [{"role": "user", "content": initial_task_msg}]
        tool_ctx = ToolContext(
            user_id=record.user_id,
            conversation_id=conversation_id,
            is_admin=is_admin,
        )

        for round_idx in range(1, hydrated.spec.max_rounds + 1):
            record.rounds_used = round_idx
            if llm_turn_fn is not None:
                resp = await llm_turn_fn(
                    record.model or clean_model, system_prompt, turns, tool_specs
                )
            else:
                resp = await _default_provider_llm_turn(
                    sub_provider, clean_model, system_prompt, turns, tool_specs
                )

            record.input_tokens += resp.input_tokens
            record.output_tokens += resp.output_tokens
            turn_cost = await compute_model_cost_usd(
                record.provider or "google",
                record.model or clean_model,
                input_tokens=resp.input_tokens,
                output_tokens=resp.output_tokens,
                thoughts_tokens=resp.thoughts_tokens,
            )
            record.cost_usd += turn_cost

            if resp.tool_calls:
                turns.append(
                    {
                        "role": "assistant",
                        "content": resp.text,
                        "tool_calls": resp.tool_calls,
                    }
                )
                for tc in resp.tool_calls:
                    t_name = tc["name"]
                    t_args = tc.get("args") or {}
                    t_res: dict[str, Any]

                    try:
                        if t_name == "list_workspace_files":
                            raw_dir = str(t_args.get("directory") or ".").strip()
                            target_dir = (
                                workspace_dir
                                if raw_dir in ("", ".")
                                else _confine_path(raw_dir)
                            )
                            files_list = sorted(
                                str(p.relative_to(workspace_dir)).replace("\\", "/")
                                for p in target_dir.rglob("*")
                                if p.is_file()
                            )
                            t_res = {"files": files_list}

                        elif t_name == "read_workspace_file":
                            fp = _confine_path(str(t_args.get("path") or ""))
                            if not fp.is_file():
                                t_res = {"error": f"File not found: {t_args.get('path')}"}
                            else:
                                content = fp.read_text(encoding="utf-8", errors="replace")
                                t_res = {
                                    "path": str(fp.relative_to(workspace_dir)),
                                    "content": content[:MAX_WORKSPACE_READ_CHARS],
                                }

                        elif t_name == "write_workspace_file":
                            fp = _confine_path(str(t_args.get("path") or ""))
                            content_str = str(t_args.get("content") or "")
                            fp.parent.mkdir(parents=True, exist_ok=True)
                            fp.write_text(content_str, encoding="utf-8")
                            rel_written = str(fp.relative_to(workspace_dir)).replace("\\", "/")
                            record.modified_files[rel_written] = content_str[:MAX_WORKSPACE_READ_CHARS]
                            t_res = {"status": "written", "path": rel_written}

                        elif t_name == "run_workspace_script" and has_scripts and allow_exec:
                            rel_sc = sanitize_relative_path(str(t_args.get("script_path") or ""))
                            if not rel_sc.startswith("scripts/"):
                                raise PermissionError("Only scripts inside `scripts/` may be executed.")
                            sc_path = _confine_path(rel_sc)
                            raw_sc_args = [str(a) for a in (t_args.get("args") or [])]
                            cmd = [*_select_interpreter(sc_path.name), str(sc_path), *raw_sc_args]
                            sc_env = {
                                k: v
                                for k, v in os.environ.items()
                                if not k.startswith("RATATOSK_") and "KEY" not in k and "SECRET" not in k
                            }
                            sc_env.update(hydrated.env_vars)
                            proc = await asyncio.create_subprocess_exec(
                                *cmd,
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                                cwd=str(workspace_dir),
                                env=sc_env,
                            )
                            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=30.0)
                            t_res = {
                                "exit_code": proc.returncode,
                                "stdout": out_b.decode("utf-8", errors="replace")[:16000],
                                "stderr": err_b.decode("utf-8", errors="replace")[:4000],
                            }

                        elif t_name == "verify_objective" and sealed_script_path is not None:
                            if record.objective_attempts >= hydrated.spec.max_objective_attempts:
                                t_res = {
                                    "passed": False,
                                    "reason": "Maximum objective verification attempts reached.",
                                }
                            else:
                                t_res = await _check_gate(t_args.get("candidate_output") or {})

                        elif t_name == "submit_output":
                            candidate = t_args.get("output")
                            gate = await _check_gate(candidate)
                            if gate["passed"]:
                                record.outputs = candidate
                                record.status = "completed"
                                return
                            rem = hydrated.spec.max_objective_attempts - record.objective_attempts
                            if rem <= 0 and sealed_script_path is not None:
                                record.status = "failed"
                                record.error = f"Objective verification failed after {record.objective_attempts} attempts: {gate['reason']}"
                                return
                            t_res = {
                                "status": "objective_failed",
                                "passed": False,
                                "reason": gate["reason"],
                                "attempts_remaining": max(0, rem),
                            }

                        elif t_name in mcp_bindings:
                            binding, forced_args = mcp_bindings[t_name]
                            merged_args = {**t_args, **forced_args}
                            res = await execute_mcp_tool(binding, merged_args, tool_ctx)
                            t_res = res.output

                        elif t_name in allowed_builtins:
                            res = await builtin_registry.execute(t_name, t_args, tool_ctx)
                            t_res = res.output

                        else:
                            t_res = {
                                "error": f"Tool '{t_name}' is not permitted in this agent's scoped toolset."
                            }
                    except Exception as exc:  # noqa: BLE001
                        t_res = {"error": str(exc)}

                    turns.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "name": t_name,
                            "result": t_res,
                        }
                    )
                continue

            # Model stopped calling tools without calling `submit_output`: parse text & run gate!
            candidate_final: Any = resp.text.strip()
            if candidate_final.startswith("{"):
                try:
                    candidate_final = json.loads(candidate_final)
                except json.JSONDecodeError:
                    pass
            elif not hydrated.spec.outputs:
                candidate_final = {"response": candidate_final}

            gate = await _check_gate(candidate_final)
            if gate["passed"]:
                record.outputs = candidate_final
                record.status = "completed"
                return

            rem = hydrated.spec.max_objective_attempts - record.objective_attempts
            if sealed_script_path is not None and rem <= 0:
                record.status = "failed"
                record.error = (
                    f"Objective verification failed after {record.objective_attempts} attempts: {gate['reason']}"
                )
                return

            turns.append({"role": "assistant", "content": resp.text})
            turns.append(
                {
                    "role": "user",
                    "content": (
                        f"Completion rejected by objective gate: {gate['reason']}\n"
                        "Fix the issue and call `submit_output`."
                    ),
                }
            )

        record.status = "failed"
        record.error = f"Agent reached max_rounds ({hydrated.spec.max_rounds}) without passing its objective."


agent_run_manager = AgentRunManager()
