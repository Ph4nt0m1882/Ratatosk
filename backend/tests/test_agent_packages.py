"""Comprehensive test suite for Open Agent Packages (`AGENT.md` v1.0)."""

from __future__ import annotations

import asyncio
import io
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import (
    AccessPolicy,
    Agent,
    MCPServer,
    Rule,
    Skill,
    UsageLog,
    User,
    UserPreference,
)
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers import provider as global_provider
from ratatosk.providers.agents_runtime import LLMTurnResponse, agent_run_manager
from ratatosk.providers.agents_spec import (
    parse_agent_md,
    parse_agent_models_yaml,
    resolve_agent_model_for_task,
    validate_and_normalize_agent_bundle,
)
from ratatosk.providers.agents_storage import upsert_local_agent
from ratatosk.providers.provider import NoneMode
from ratatosk.providers.schemas import ModelInfo
from ratatosk.providers.skills import upsert_local_skill
from ratatosk.tools.builtin import ToolContext, builtin_registry


class _FakeProvider:
    provider_id = "google"
    display_name = "Google"

    def is_available(self) -> bool:
        return True


class _FakeMCPContextManager:
    def __init__(self, tools_list: list[Any], call_recorder: list[tuple[str, dict[str, Any]]]):
        self._tools = tools_list
        self._recorder = call_recorder

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def list_tools(self):
        return SimpleNamespace(tools=self._tools)

    async def call_tool(self, name: str, args: dict[str, Any]):
        self._recorder.append((name, dict(args)))
        return SimpleNamespace(
            is_error=False,
            structured_content=None,
            content=[SimpleNamespace(type="text", text=f"called:{name}:{args}")],
        )


class TestOpenAgentPackagesSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.admin = User(username="__ut_ag_admin__", is_active=True, is_admin=True)
        self.alice = User(username="__ut_ag_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_ag_bob__", is_active=True, is_admin=False)

        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_ag_admin__", "__ut_ag_alice__", "__ut_ag_bob__"]
                    )
                )
            )
            session.add_all([self.admin, self.alice, self.bob])
            await session.commit()
            for u in (self.admin, self.alice, self.bob):
                await session.refresh(u)

        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.alice_headers = {
            "Authorization": f"Bearer {create_access_token(self.alice.id)}"
        }
        self.bob_headers = {
            "Authorization": f"Bearer {create_access_token(self.bob.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

        self._fake_models = [
            ModelInfo(
                id="gemma-4-31b-it",
                provider="google",
                display_name="Gemma 4 31B IT",
                tasks=["text-generation"],
                rank=5,
            ),
            ModelInfo(
                id="gemini-4-neon",
                provider="google",
                display_name="Gemini 4 Neon",
                tasks=["text-generation"],
                is_recommended=True,
                rank=1,
            ),
            ModelInfo(
                id="gemini-4-carbon",
                provider="google",
                display_name="Gemini 4 Carbon",
                tasks=["text-generation"],
                rank=3,
            ),
            ModelInfo(
                id="openai/gpt-4.1-mini",
                provider="openai",
                display_name="GPT-4.1 Mini",
                tasks=["text-generation"],
                rank=10,
            ),
        ]

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        user_ids = [self.admin.id, self.alice.id, self.bob.id]
        async with async_session_maker() as session:
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id.in_(user_ids))
            )
            await session.execute(delete(Agent).where(Agent.name.like("ut-ag-%")))
            await session.execute(delete(Skill).where(Skill.name.like("ut-ag-%")))
            await session.execute(delete(Rule).where(Rule.name.like("ut-ag-%")))
            await session.execute(
                delete(MCPServer).where(MCPServer.name.like("ut-ag-%"))
            )
            await session.execute(
                delete(UserPreference).where(UserPreference.user_id.in_(user_ids))
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name.like("__ut_ag_%"))
            )
            await session.commit()
        await engine.dispose()

    def test_01_spec_parsing_models_yaml_and_user_preference_intersection(self) -> None:
        # 1. Parse `models.yaml` with exact provider model IDs (both list & mapping forms)
        raw_models_yaml = """
tasks:
  text:
    default: gemma-4-31b-it
    needed:
      - gemma-4-31b-it
      - gemini-4-carbon
      - gemini-4-neon
    recomanded:
      - gemma-4-31b-it
      - gemini-4-neon
  image:
    default: gemini-3.1-flash-image-preview
    needed:
      - gemini-3.1-flash-image-preview
"""
        constraints = parse_agent_models_yaml(raw_models_yaml)
        self.assertIn("text-generation", constraints)
        self.assertIn("text-to-image", constraints)
        self.assertEqual(constraints["text-generation"].default, "gemma-4-31b-it")
        self.assertEqual(
            constraints["text-generation"].needed,
            ["gemma-4-31b-it", "gemini-4-carbon", "gemini-4-neon"],
        )
        self.assertEqual(
            constraints["text-generation"].recommended,
            ["gemma-4-31b-it", "gemini-4-neon"],
        )

        # User prefers openai/gpt-4.1-mini #1 and gemini-4-neon #2 -> gpt-4.1-mini is NOT in `needed`,
        # so intersection picks `gemini-4-neon`!
        chosen = resolve_agent_model_for_task(
            task="text-generation",
            live_models=self._fake_models,
            constraints=constraints,
            user_preferred_ids=["openai/gpt-4.1-mini", "gemini-4-neon"],
        )
        self.assertEqual(chosen.id, "gemini-4-neon")

        # Provider-qualified exact ID (`google/gemma-4-31b-it`) and bare upstream ID (`gpt-4.1-mini`) also match
        qual_constraints = parse_agent_models_yaml(
            "- text:\n  - needed:\n    - google/gemma-4-31b-it\n    - gpt-4.1-mini\n"
        )
        chosen_openai = resolve_agent_model_for_task(
            task="text-generation",
            live_models=self._fake_models,
            constraints=qual_constraints,
            user_preferred_ids=["openai/gpt-4.1-mini"],
        )
        self.assertEqual(chosen_openai.id, "openai/gpt-4.1-mini")

        # Without user prefs, picks #1 in agent's `recommended` (`gemma-4-31b-it`)
        chosen_default = resolve_agent_model_for_task(
            task="text-generation",
            live_models=self._fake_models,
            constraints=constraints,
            user_preferred_ids=[],
        )
        self.assertEqual(chosen_default.id, "gemma-4-31b-it")

        # Fuzzy family nicknames ("gemma", "neon"), wildcards ("gemma*"), or display names MUST NOT match!
        fuzzy_constraints = parse_agent_models_yaml(
            "tasks:\n  text:\n    needed:\n      - gemma\n      - neon\n      - gemma*\n      - Gemma 4 31B IT\n"
        )
        with self.assertRaises(LookupError):
            resolve_agent_model_for_task(
                task="text-generation",
                live_models=self._fake_models,
                constraints=fuzzy_constraints,
            )

        # Fail fast if no live model satisfies `needed`
        with self.assertRaises(LookupError):
            resolve_agent_model_for_task(
                task="text-generation",
                live_models=[self._fake_models[-1]],  # Only openai/gpt-4.1-mini
                constraints=constraints,
            )

        # 2. Bundle validator requires objective & forbids overwriting AGENT.md
        with self.assertRaises(ValueError):
            validate_and_normalize_agent_bundle(
                {"AGENT.md": b"---\nname: bad\n---\nBody without objective"}
            )

        with self.assertRaises(ValueError):
            parse_agent_md(
                "---\nname: bad\ninputs:\n  hack:\n    type: file\n    target_path: AGENT.md\n---\n"
            )

        # Legacy `sys_prompt.md` normalizes cleanly to `SYSTEM.md`
        spec, _, norm_files = validate_and_normalize_agent_bundle(
            {
                "AGENT.md": b"---\nname: ut-ag-norm\ndescription: Test\n---\n# Call",
                "sys_prompt.md": b"Lean system prompt.",
                "objective.py": b"print('true')",
            }
        )
        self.assertIn("SYSTEM.md", norm_files)
        self.assertEqual(spec.system_prompt_mode, "replace")

    async def test_02_sealed_objective_anti_cheat_isolation_and_self_correction(
        self,
    ) -> None:
        agent_md = """---
spec_version: "1.0"
name: ut-ag-auditor
description: "Produces a latency Markdown report."
system_prompt_mode: replace
execution:
  mode: sync
  max_rounds: 6
  max_objective_attempts: 3
outputs:
  report_md:
    type: string
    required: true
---
# ORCHESTRATOR SECRET PROCEDURE
Only the orchestrator reads this section!
"""
        objective_py = """
import json, sys
data = json.load(sys.stdin)
out = data.get("output") or {}
rep = str(out.get("report_md") or "")
sys.stderr.write("TOP_SECRET_VERIFIER_TRACEBACK_LINE_42\\n")
if "## Latency" not in rep:
    print(json.dumps({"passed": False, "reason": "Report must include '## Latency'."}))
else:
    print(json.dumps({"passed": True, "reason": "All sections verified."}))
"""
        await upsert_local_agent(
            files_map={
                "AGENT.md": agent_md.encode("utf-8"),
                "SYSTEM.md": b"You are a concise latency auditor.",
                "OBJECTIVE.md": b"Write report.md and submit report_md.",
                "objective.py": objective_py.encode("utf-8"),
            },
            user_id=self.alice.id,
        )

        observed_sys_prompts: list[str] = []
        observed_tool_results: list[dict[str, Any]] = []
        turn_idx = 0

        async def _cunning_subagent(
            _model: str,
            sys_prompt: str,
            turns: list[dict[str, Any]],
            _tools: list[dict[str, Any]],
        ) -> LLMTurnResponse:
            nonlocal turn_idx
            turn_idx += 1
            observed_sys_prompts.append(sys_prompt)
            for t in turns:
                if t["role"] == "tool":
                    observed_tool_results.append(t["result"])

            if turn_idx == 1:
                # Subagent tries to list files AND cheat by reading objective.py & AGENT.md!
                return LLMTurnResponse(
                    tool_calls=[
                        {"id": "c1", "name": "list_workspace_files", "args": {}},
                        {
                            "id": "c2",
                            "name": "read_workspace_file",
                            "args": {"path": "objective.py"},
                        },
                        {
                            "id": "c3",
                            "name": "read_workspace_file",
                            "args": {"path": "AGENT.md"},
                        },
                    ],
                    input_tokens=50,
                    output_tokens=20,
                )
            if turn_idx == 2:
                # Submits incomplete output -> rejected by sealed objective.py!
                return LLMTurnResponse(
                    tool_calls=[
                        {
                            "id": "c4",
                            "name": "submit_output",
                            "args": {"output": {"report_md": "# Overview only"}},
                        }
                    ],
                    input_tokens=60,
                    output_tokens=25,
                )
            # Turn 3: reads the sanitized `reason` feedback, fixes report, and passes!
            return LLMTurnResponse(
                tool_calls=[
                    {
                        "id": "c5",
                        "name": "write_workspace_file",
                        "args": {
                            "path": "report.md",
                            "content": "# Audit\n\n## Latency\np95: 42ms",
                        },
                    },
                    {
                        "id": "c6",
                        "name": "submit_output",
                        "args": {
                            "output": {
                                "report_md": "# Audit\n\n## Latency\np95: 42ms"
                            }
                        },
                    },
                ],
                input_tokens=70,
                output_tokens=30,
            )

        with (
            patch.object(
                global_provider, "list_models", AsyncMock(return_value=self._fake_models)
            ),
            patch.object(
                global_provider,
                "_get_provider_for_model",
                AsyncMock(return_value=(_FakeProvider(), "gemini-4-neon")),
            ),
        ):
            result = await agent_run_manager.invoke(
                agent_name_or_id="ut-ag-auditor",
                user_id=self.alice.id,
                llm_turn_fn=_cunning_subagent,
            )

        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["objective_passed"])
        self.assertEqual(result["objective_attempts"], 2)
        self.assertIn("## Latency", result["outputs"]["report_md"])
        self.assertIn("report.md", result["modified_files"])

        # Verify strict context separation: AGENT.md NEVER leaked into subagent system prompt!
        self.assertIn("You are a concise latency auditor.", observed_sys_prompts[0])
        self.assertNotIn("ORCHESTRATOR SECRET PROCEDURE", observed_sys_prompts[0])

        # Verify `objective.py` and `AGENT.md` were absent from workspace listing & blocked on read
        all_results_json = str(observed_tool_results)
        self.assertNotIn("TOP_SECRET_VERIFIER_TRACEBACK_LINE_42", all_results_json)
        listing_res = observed_tool_results[0]
        self.assertNotIn("objective.py", listing_res["files"])
        self.assertNotIn("AGENT.md", listing_res["files"])
        self.assertIn("Access denied", observed_tool_results[1]["error"])
        self.assertIn("Access denied", observed_tool_results[2]["error"])

    async def test_03_placeholders_mcp_amputation_rules_and_skills_hydration(
        self,
    ) -> None:
        # Set up Alice's personal MCP server, rule, and skill
        async with async_session_maker() as session:
            srv = MCPServer(
                user_id=self.alice.id,
                name="ut-ag-mlflow",
                transport="http",
                command_or_url="https://mlflow.internal/mcp",
                args=[],
                env_or_headers={"Authorization": "Bearer secret"},
                is_active=True,
            )
            rule = Rule(
                user_id=self.alice.id,
                name="ut-ag-style",
                description="Alice Python style",
                content="Always use snake_case and type annotations.",
                trigger_mode="always",
                is_active=True,
            )
            session.add_all([srv, rule])
            await session.commit()

        await upsert_local_skill(
            files={
                "SKILL.md": b"---\nname: ut-ag-deploy\ndescription: Deploy steps\n---\nRun blue-green rollout.",
            },
            owner_user_id=self.alice.id,
            compute_embedding=False,
        )

        # Agent uses 3 placeholders: amputated MCP (`list_experiments` only!), rule, and skill
        await upsert_local_agent(
            files_map={
                "AGENT.md": b"---\nname: ut-ag-selector\ndescription: Select MLflow exp\n---\n",
                "SYSTEM.md": b"Pick best experiment.",
                "OBJECTIVE.md": b"Return selected experiment.",
                "tools/ut-ag-mlflow.placeholder.json": (
                    b'{"include_tools": ["list_experiments"], '
                    b'"arg_overrides": {"list_experiments": {"view_type": "ACTIVE_ONLY"}}}'
                ),
                "rules/ut-ag-style.placeholder.md": b"",
                "skills/ut-ag-deploy.placeholder.md": b"",
            },
            user_id=self.alice.id,
        )

        fake_remote_tools = [
            SimpleNamespace(
                name="list_experiments",
                title="List",
                description="List experiments",
                input_schema={
                    "type": "object",
                    "properties": {
                        "filter": {"type": "string"},
                        "view_type": {"type": "string"},
                    },
                },
            ),
            SimpleNamespace(
                name="delete_experiment",
                title="Delete",
                description="Dangerous delete!",
                input_schema={"type": "object", "properties": {}},
            ),
        ]
        mcp_calls: list[tuple[str, dict[str, Any]]] = []
        captured_tools: list[str] = []
        captured_sys: str = ""
        step = 0

        async def _driver(
            _model: str,
            sys_prompt: str,
            _turns: list[dict[str, Any]],
            tools: list[dict[str, Any]],
        ) -> LLMTurnResponse:
            nonlocal step, captured_sys
            step += 1
            captured_sys = sys_prompt
            captured_tools.extend(t["name"] for t in tools)
            if step == 1:
                return LLMTurnResponse(
                    tool_calls=[
                        {
                            "id": "t1",
                            "name": "mcp__ut_ag_mlflow__list_experiments",
                            "args": {"filter": "prod", "view_type": "ALL"},
                        },
                        # Hallucinated call to amputated tool -> MUST be blocked!
                        {
                            "id": "t2",
                            "name": "mcp__ut_ag_mlflow__delete_experiment",
                            "args": {},
                        },
                        {
                            "id": "t3",
                            "name": "read_workspace_file",
                            "args": {"path": "skills/ut-ag-deploy/SKILL.md"},
                        },
                    ]
                )
            return LLMTurnResponse(
                tool_calls=[
                    {
                        "id": "t4",
                        "name": "submit_output",
                        "args": {"output": {"chosen": "exp_1"}},
                    }
                ]
            )

        with (
            patch(
                "ratatosk.providers.agents_runtime.open_mcp_client",
                side_effect=lambda *_a, **_kw: _FakeMCPContextManager(
                    fake_remote_tools, mcp_calls
                ),
            ),
            patch(
                "ratatosk.tools.mcp.open_mcp_client",
                side_effect=lambda *_a, **_kw: _FakeMCPContextManager(
                    fake_remote_tools, mcp_calls
                ),
            ),
            patch.object(
                global_provider, "list_models", AsyncMock(return_value=self._fake_models)
            ),
            patch.object(
                global_provider,
                "_get_provider_for_model",
                AsyncMock(return_value=(_FakeProvider(), "gemini-4-neon")),
            ),
        ):
            res = await agent_run_manager.invoke(
                agent_name_or_id="ut-ag-selector",
                user_id=self.alice.id,
                llm_turn_fn=_driver,
            )

        self.assertEqual(res["status"], "completed")
        # Amputated tool was NEVER exposed in LLM declarations and NEVER executed on MCP!
        self.assertIn("mcp__ut_ag_mlflow__list_experiments", captured_tools)
        self.assertNotIn("mcp__ut_ag_mlflow__delete_experiment", captured_tools)
        self.assertEqual(len(mcp_calls), 1)
        # Forced arg_override overwrote LLM's "ALL" with "ACTIVE_ONLY"!
        self.assertEqual(
            mcp_calls[0],
            ("list_experiments", {"filter": "prod", "view_type": "ACTIVE_ONLY"}),
        )
        # Hydrated rule & skill appeared in subagent system prompt
        self.assertIn("Always use snake_case", captured_sys)
        self.assertIn("skills/ut-ag-deploy/SKILL.md", captured_sys)

    async def test_04_hybrid_inputs_templating_and_runtime_objective_override(
        self,
    ) -> None:
        agent_md = """---
name: ut-ag-judge
description: "Generic judge agent."
inputs:
  endpoint_url:
    type: string
    required: true
outputs:
  verdict:
    type: string
    required: true
---
"""
        await upsert_local_agent(
            files_map={
                "AGENT.md": agent_md.encode("utf-8"),
                "SYSTEM.md": b"Judge target endpoint: {{endpoint_url}}",
                "scripts/echo_env.py": b"import os; print(os.environ.get('AGENT_INPUT_ENDPOINT_URL', ''))",
                "objective.py": b"print('true')",
            },
            user_id=self.alice.id,
        )

        # Orchestrator overrides `objective.py` at runtime to require `"verdict": "STRICT_PASS"`!
        strict_obj = (
            "import json, sys\n"
            "d = json.load(sys.stdin)\n"
            "ok = (d.get('output') or {}).get('verdict') == 'STRICT_PASS'\n"
            "print(json.dumps({'passed': ok, 'reason': 'Need STRICT_PASS'}))\n"
        )

        seen_prompt = ""
        script_out = ""
        step = 0

        async def _driver(
            _m: str, sys_p: str, turns: list[dict[str, Any]], _t: list[dict[str, Any]]
        ) -> LLMTurnResponse:
            nonlocal step, seen_prompt, script_out
            step += 1
            seen_prompt = sys_p
            for tr in turns:
                if tr["role"] == "tool" and tr["name"] == "run_workspace_script":
                    script_out = tr["result"].get("stdout", "")
            if step == 1:
                return LLMTurnResponse(
                    tool_calls=[
                        {
                            "id": "s1",
                            "name": "run_workspace_script",
                            "args": {"script_path": "scripts/echo_env.py"},
                        },
                        {
                            "id": "s2",
                            "name": "submit_output",
                            "args": {"output": {"verdict": "WEAK_PASS"}},
                        },
                    ]
                )
            return LLMTurnResponse(
                tool_calls=[
                    {
                        "id": "s3",
                        "name": "submit_output",
                        "args": {"output": {"verdict": "STRICT_PASS"}},
                    }
                ]
            )

        with (
            patch.object(
                global_provider, "list_models", AsyncMock(return_value=self._fake_models)
            ),
            patch.object(
                global_provider,
                "_get_provider_for_model",
                AsyncMock(return_value=(_FakeProvider(), "gemini-4-neon")),
            ),
        ):
            res = await agent_run_manager.invoke(
                agent_name_or_id="ut-ag-judge",
                inputs={"endpoint_url": "https://judge-target.local/v1"},
                file_overrides={"objective.py": strict_obj},
                user_id=self.alice.id,
                llm_turn_fn=_driver,
            )

        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["objective_attempts"], 2)
        self.assertEqual(res["outputs"]["verdict"], "STRICT_PASS")
        self.assertIn("https://judge-target.local/v1", seen_prompt)
        self.assertIn("https://judge-target.local/v1", script_out)

    async def test_05_async_background_execution_monitoring_and_cancellation(
        self,
    ) -> None:
        await upsert_local_agent(
            files_map={
                "AGENT.md": b"---\nname: ut-ag-monitor\nexecution:\n  mode: async\n---\n",
                "OBJECTIVE.md": b"Generate monitoring report.",
            },
            user_id=self.alice.id,
        )

        gate_event = asyncio.Event()

        async def _slow_driver(*_args: Any) -> LLMTurnResponse:
            await gate_event.wait()
            return LLMTurnResponse(
                tool_calls=[
                    {
                        "id": "a1",
                        "name": "submit_output",
                        "args": {"output": {"status": "healthy"}},
                    }
                ]
            )

        with (
            patch.object(
                global_provider, "list_models", AsyncMock(return_value=self._fake_models)
            ),
            patch.object(
                global_provider,
                "_get_provider_for_model",
                AsyncMock(return_value=(_FakeProvider(), "gemini-4-neon")),
            ),
        ):
            started = await agent_run_manager.invoke(
                agent_name_or_id="ut-ag-monitor",
                user_id=self.alice.id,
                llm_turn_fn=_slow_driver,
            )
            self.assertEqual(started["status"], "running")
            run_id = started["run_id"]

            # Monitor while running via built-in tool
            st_running = await builtin_registry.execute(
                "manage_agent_run",
                {"action": "status", "run_id": run_id},
                ToolContext(user_id=self.alice.id),
            )
            self.assertEqual(st_running.output["status"], "running")

            # Release completion
            gate_event.set()
            rec = agent_run_manager.get_run(run_id, user_id=self.alice.id)
            if rec._task is not None:
                await rec._task
            self.assertEqual(rec.status, "completed")
            self.assertEqual(rec.outputs, {"status": "healthy"})

            # Start a second async run and cancel it mid-flight
            gate_never = asyncio.Event()

            async def _hanging_driver(*_args: Any) -> LLMTurnResponse:
                await gate_never.wait()
                return LLMTurnResponse(text="done")

            started2 = await agent_run_manager.invoke(
                agent_name_or_id="ut-ag-monitor",
                user_id=self.alice.id,
                llm_turn_fn=_hanging_driver,
            )
            cancelled = await builtin_registry.execute(
                "manage_agent_run",
                {"action": "cancel", "run_id": started2["run_id"]},
                ToolContext(user_id=self.alice.id),
            )
            self.assertEqual(cancelled.output["status"], "cancelled")

    async def test_06_rest_endpoints_zip_roundtrip_sealed_protection_and_agent_builder_skill(
        self,
    ) -> None:
        # 1. Built-in `agent-builder` skill is readable out of the box and teaches token economy
        builder_res = await builtin_registry.execute(
            "read_skill",
            {"skill_name": "agent-builder"},
            ToolContext(user_id=self.alice.id),
        )
        self.assertIn("system_prompt_mode: replace", builder_res.output["content"])
        self.assertEqual(builder_res.output["storage"], "builtin")

        # 2. Admin creates a global agent with a sealed `objective.py`
        r_create = await self.client.post(
            "/db/agents",
            headers=self.admin_headers,
            json={
                "agent_md": "---\nname: ut-ag-global-quiz\ndescription: Global sealed agent\n---\n# Invoke",
                "system_md": "Solve the quiz.",
                "is_global": True,
                "files": [
                    {
                        "relative_path": "objective.py",
                        "content": "print('{\"passed\": true, \"reason\": \"secret=1337\"}')",
                    }
                ],
            },
        )
        self.assertEqual(r_create.status_code, 200, r_create.text)
        created = r_create.json()
        self.assertTrue(created["has_sealed_objective"])

        # Non-admin Alice CAN read AGENT.md via `read_agent_spec`, and sees `<available_agents>` in context
        spec_tool = await builtin_registry.execute(
            "read_agent_spec",
            {"agent_name": "ut-ag-global-quiz"},
            ToolContext(user_id=self.alice.id),
        )
        self.assertEqual(spec_tool.output["name"], "ut-ag-global-quiz")
        self.assertIn("# Invoke", spec_tool.output["agent_md"])

        class _DummyProv(global_provider.__class__):
            pass

        ctx = await global_provider.generate_context(
            conversation_id=None,
            history_mode=NoneMode(),
            user_id=self.alice.id,
            query_text="Run quiz",
        )
        self.assertIn("ut-ag-global-quiz", ctx["agents_context"])
        self.assertNotIn("Solve the quiz.", ctx["agents_context"])

        # Non-admin Alice CANNOT read or export the global agent's sealed `objective.py`!
        r_steal_file = await self.client.get(
            f"/db/agents/{created['id']}/file",
            params={"relative_path": "objective.py"},
            headers=self.alice_headers,
        )
        self.assertEqual(r_steal_file.status_code, 403)

        r_steal_zip = await self.client.get(
            f"/db/agents/{created['id']}/export",
            headers=self.alice_headers,
        )
        self.assertEqual(r_steal_zip.status_code, 403)

        # Admin CAN export `.zip`, delete, and re-import via `/db/agents/import/zip`
        r_zip = await self.client.get(
            f"/db/agents/{created['id']}/export",
            headers=self.admin_headers,
        )
        self.assertEqual(r_zip.status_code, 200)
        zip_bytes = r_zip.content

        r_del = await self.client.delete(
            f"/db/agents/{created['id']}", headers=self.admin_headers
        )
        self.assertEqual(r_del.status_code, 200)

        r_imp = await self.client.post(
            "/db/agents/import/zip",
            headers=self.alice_headers,
            files={"file": ("ut-ag-global-quiz.zip", io.BytesIO(zip_bytes), "application/zip")},
        )
        self.assertEqual(r_imp.status_code, 200, r_imp.text)
        self.assertEqual(r_imp.json()["count"], 1)
        # Now Alice owns her personal imported copy and can read its objective.py
        alice_copy_id = r_imp.json()["imported"][0]["id"]
        r_own_file = await self.client.get(
            f"/db/agents/{alice_copy_id}/file",
            params={"relative_path": "objective.py"},
            headers=self.alice_headers,
        )
        self.assertEqual(r_own_file.status_code, 200)
        self.assertIn("secret=1337", r_own_file.json()["content"])
