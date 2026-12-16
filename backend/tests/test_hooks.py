import asyncio
import json
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.dynamic_settings import OpenAICompatibleProviderConfig
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import Conversation, Hook, UsageLog, User
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers import provider
from ratatosk.providers.openai_compatible import OpenAICompatibleProvider
from ratatosk.providers.schemas import (
    HookEvent,
    TextEvent,
    ToolConfirmationEvent,
    ToolResultEvent,
)
from ratatosk.tools.builtin import ToolVisibility, builtin_registry
from ratatosk.tools.hooks import (
    HookConfirmationBroker,
    confirmation_broker,
    evaluate_hook_condition,
    evaluate_hooks,
    match_tool_pattern,
    validate_hook_condition,
    validate_hook_config,
)


def _sse_body(frames: list[dict[str, Any] | str]) -> bytes:
    lines: list[str] = []
    for f in frames:
        if isinstance(f, str):
            lines.append(f"data: {f}\n\n")
        else:
            lines.append(f"data: {json.dumps(f)}\n\n")
    return "".join(lines).encode("utf-8")


class TestHooksGuardrailsSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.alice = User(username="__ut_hook_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_hook_bob__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_hook_admin__", is_active=True, is_admin=True)

        async with async_session_maker() as session:
            await session.execute(
                delete(Hook).where(Hook.name.like("__ut_hook_%"))
            )
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_hook_alice__", "__ut_hook_bob__", "__ut_hook_admin__"]
                    )
                )
            )
            session.add_all([self.alice, self.bob, self.admin])
            await session.commit()
            for u in (self.alice, self.bob, self.admin):
                await session.refresh(u)

        self.alice_headers = {
            "Authorization": f"Bearer {create_access_token(self.alice.id)}"
        }
        self.bob_headers = {
            "Authorization": f"Bearer {create_access_token(self.bob.id)}"
        }
        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        uids = [self.alice.id, self.bob.id, self.admin.id]
        async with async_session_maker() as session:
            await session.execute(
                delete(Hook).where(
                    Hook.user_id.in_(uids) | Hook.name.like("__ut_hook_%")
                )
            )
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id.in_(uids))
            )
            await session.execute(
                delete(Conversation).where(Conversation.user_id.in_(uids))
            )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.commit()
        await engine.dispose()

    def test_01_condition_dsl_operators_validation_and_safety(self) -> None:
        # Basic comparisons, dotted paths, AND / OR / NOT, and quotes containing keywords
        self.assertTrue(
            evaluate_hook_condition(
                'arg.action == "delete" AND NOT is_admin == true',
                tool_name="manage_conversation",
                args={"action": "delete"},
                is_admin=False,
            )
        )
        self.assertFalse(
            evaluate_hook_condition(
                'arg.action == "delete" AND NOT is_admin == true',
                tool_name="manage_conversation",
                args={"action": "delete"},
                is_admin=True,
            )
        )
        self.assertTrue(
            evaluate_hook_condition(
                'arg.nested.count >= 10 OR args contains "cat AND dog"',
                tool_name="demo",
                args={"nested": {"count": 2}, "note": "a cat AND dog story"},
            )
        )
        self.assertTrue(
            evaluate_hook_condition(
                'arg.filename endswith ".env" OR arg.filename matches "*secret*"',
                tool_name="create_file",
                args={"filename": "prod.env"},
            )
        )
        self.assertTrue(
            evaluate_hook_condition(
                'result.is_error == true OR result regex "sk-[a-z0-9]{6,}"',
                tool_name="mcp__srv__read",
                result={"text": "token=sk-abc12345", "is_error": False},
            )
        )

        # Validation rejects unsafe / malformed conditions and post_tool_use+confirm
        with self.assertRaises(ValueError):
            validate_hook_condition('__import__("os").system("ls")')
        with self.assertRaises(ValueError):
            validate_hook_condition('unknown_var == "foo"')
        with self.assertRaises(ValueError):
            validate_hook_condition('arg.x == unquoted_str')
        with self.assertRaises(ValueError):
            validate_hook_condition('arg.x regex "[unclosed"')
        with self.assertRaises(ValueError):
            validate_hook_config(
                tool_pattern="*",
                event="post_tool_use",
                action="confirm",
            )

    def test_02_pattern_matching_and_scope_precedence(self) -> None:
        ok, spec_exact = match_tool_pattern("create_file,mcp__fs__*", "create_file")
        self.assertTrue(ok)
        ok2, spec_glob = match_tool_pattern("mcp__*", "mcp__weather__get")
        ok3, spec_more = match_tool_pattern("mcp__weather__*", "mcp__weather__get")
        self.assertTrue(ok2 and ok3)
        self.assertGreater(spec_exact, spec_more)
        self.assertGreater(spec_more, spec_glob)

        # 1. Global block CANNOT be bypassed by personal allow
        h_global_block = Hook(
            id="g-blk",
            user_id=None,
            name="global-block",
            tool_pattern="mcp__*",
            event="pre_tool_use",
            action="block",
            is_active=True,
        )
        h_user_allow = Hook(
            id="u-alw",
            user_id=self.alice.id,
            name="user-allow",
            tool_pattern="mcp__weather__get",
            event="pre_tool_use",
            action="allow",
            is_active=True,
        )
        h_log = Hook(
            id="g-log",
            user_id=None,
            name="audit-all",
            tool_pattern="*",
            event="pre_tool_use",
            action="log",
            is_active=True,
        )
        dec1 = evaluate_hooks(
            [h_global_block, h_user_allow, h_log],
            tool_name="mcp__weather__get",
            event="pre_tool_use",
        )
        self.assertEqual(dec1.decision, "block")
        self.assertEqual(dec1.deciding_hook.name, "global-block")
        self.assertEqual([h.name for h in dec1.log_hooks], ["audit-all"])

        # 2. Global confirm CANNOT be bypassed by personal allow, but CAN be exempted by a more-specific GLOBAL allow
        h_global_confirm = Hook(
            id="g-cfm",
            user_id=None,
            name="confirm-all-mcp",
            tool_pattern="mcp__*",
            event="pre_tool_use",
            action="confirm",
            is_active=True,
        )
        dec2 = evaluate_hooks(
            [h_global_confirm, h_user_allow],
            tool_name="mcp__weather__get",
            event="pre_tool_use",
        )
        self.assertEqual(dec2.decision, "confirm")

        h_global_allow_weather = Hook(
            id="g-alw-w",
            user_id=None,
            name="allow-weather",
            tool_pattern="mcp__weather__*",
            event="pre_tool_use",
            action="allow",
            is_active=True,
        )
        dec3 = evaluate_hooks(
            [h_global_confirm, h_global_allow_weather],
            tool_name="mcp__weather__get",
            event="pre_tool_use",
        )
        self.assertEqual(dec3.decision, "allow")
        self.assertEqual(dec3.deciding_hook.name, "allow-weather")

        # 3. Personal block CAN tighten a global confirm into a hard block
        h_user_block = Hook(
            id="u-blk",
            user_id=self.alice.id,
            name="never-delete",
            tool_pattern="mcp__fs__delete",
            event="pre_tool_use",
            action="block",
            is_active=True,
        )
        dec4 = evaluate_hooks(
            [h_global_confirm, h_user_block],
            tool_name="mcp__fs__delete",
            event="pre_tool_use",
        )
        self.assertEqual(dec4.decision, "block")
        self.assertEqual(dec4.deciding_hook.name, "never-delete")

    async def test_03_crud_permissions_schema_and_dry_run_endpoint(self) -> None:
        # Schema
        r_schema = await self.client.get(
            "/db/hooks/schema", headers=self.alice_headers
        )
        self.assertEqual(r_schema.status_code, 200)
        self.assertIn("pre_tool_use", r_schema.json()["events"])
        self.assertGreaterEqual(len(r_schema.json()["preset_templates"]), 3)

        # Non-admin cannot create global hook
        r_forbid = await self.client.post(
            "/db/hooks",
            headers=self.alice_headers,
            json={
                "name": "__ut_hook_global__",
                "tool_pattern": "*",
                "event": "pre_tool_use",
                "action": "log",
                "is_global": True,
            },
        )
        self.assertEqual(r_forbid.status_code, 403)

        # Admin creates global hook; Alice creates personal hook
        r_g = await self.client.post(
            "/db/hooks",
            headers=self.admin_headers,
            json={
                "name": "__ut_hook_global_audit__",
                "tool_pattern": "*",
                "event": "pre_tool_use",
                "action": "log",
                "is_global": True,
            },
        )
        self.assertEqual(r_g.status_code, 200, r_g.text)
        g_id = r_g.json()["id"]

        r_a = await self.client.post(
            "/db/hooks",
            headers=self.alice_headers,
            json={
                "name": "__ut_hook_alice_block_env__",
                "tool_pattern": "create_file",
                "event": "pre_tool_use",
                "action": "block",
                "condition": 'arg.filename endswith ".env"',
            },
        )
        self.assertEqual(r_a.status_code, 200, r_a.text)
        a_id = r_a.json()["id"]

        # Bob cannot edit or delete Alice's hook or global hook
        r_bob_patch = await self.client.patch(
            "/db/hooks",
            params={"hook_id": a_id},
            headers=self.bob_headers,
            json={"is_active": False},
        )
        self.assertEqual(r_bob_patch.status_code, 403)
        r_alice_del_g = await self.client.delete(
            "/db/hooks", params={"hook_id": g_id}, headers=self.alice_headers
        )
        self.assertEqual(r_alice_del_g.status_code, 403)

        # Dry-run `/db/hooks/test` as Alice
        r_dry_block = await self.client.post(
            "/db/hooks/test",
            headers=self.alice_headers,
            json={
                "tool_name": "create_file",
                "event": "pre_tool_use",
                "args": {"filename": "secrets.env"},
            },
        )
        self.assertEqual(r_dry_block.status_code, 200)
        self.assertEqual(r_dry_block.json()["decision"], "block")
        self.assertEqual(len(r_dry_block.json()["log_hooks"]), 1)

        r_dry_allow = await self.client.post(
            "/db/hooks/test",
            headers=self.alice_headers,
            json={
                "tool_name": "create_file",
                "event": "pre_tool_use",
                "args": {"filename": "notes.md"},
            },
        )
        self.assertEqual(r_dry_allow.json()["decision"], "allow")

    async def test_04_live_pre_hook_block_and_post_hook_redaction_across_providers(
        self,
    ) -> None:
        # 1. Pre-hook block + audit log on OpenAICompatibleProvider (`create_file` blocked for `.env`)
        await self.client.post(
            "/db/hooks",
            headers=self.alice_headers,
            json={
                "name": "__ut_hook_block_env__",
                "tool_pattern": "create_file",
                "event": "pre_tool_use",
                "action": "block",
                "condition": 'arg.filename endswith ".env"',
            },
        )
        await self.client.post(
            "/db/hooks",
            headers=self.alice_headers,
            json={
                "name": "__ut_hook_log_all__",
                "tool_pattern": "*",
                "event": "pre_tool_use",
                "action": "log",
            },
        )

        round_num = 0

        def _oai_handler(request: httpx.Request) -> httpx.Response:
            nonlocal round_num
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "local-llm"}]})
            round_num += 1
            req_json = json.loads(request.content.decode("utf-8"))
            if round_num == 1:
                body = _sse_body(
                    [
                        {
                            "model": "local-llm",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": "call_env_1",
                                                "type": "function",
                                                "function": {
                                                    "name": "create_file",
                                                    "arguments": json.dumps(
                                                        {
                                                            "filename": "app.env",
                                                            "content": "SECRET=123",
                                                        }
                                                    ),
                                                },
                                            }
                                        ]
                                    },
                                }
                            ],
                        },
                        "[DONE]",
                    ]
                )
                return httpx.Response(200, content=body)

            tool_msgs = [m for m in req_json["messages"] if m.get("role") == "tool"]
            payload = json.loads(tool_msgs[0]["content"])
            self.assertEqual(payload["blocked_by_hook"], "__ut_hook_block_env__")
            body = _sse_body(
                [
                    {
                        "model": "local-llm",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": "Création bloquée par garde-fou."},
                            }
                        ],
                    },
                    "[DONE]",
                ]
            )
            return httpx.Response(200, content=body)

        cfg = OpenAICompatibleProviderConfig(
            id="vllm-hook-ut",
            display_name="vLLM Hook UT",
            base_url="http://localhost:8001/v1",
            supports_tools=True,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_oai_handler)
        ) as mock_client:
            sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
            events = [
                ev
                async for ev in sub_p.chat_stream(
                    model="local-llm",
                    messages=[{"role": "user", "content": "Crée app.env"}],
                    user_id=self.alice.id,
                    is_admin=False,
                )
            ]

        hook_events = [e for e in events if isinstance(e, HookEvent)]
        self.assertTrue(any(e.action == "log" for e in hook_events))
        self.assertTrue(
            any(e.action == "block" and e.hook_name == "__ut_hook_block_env__" for e in hook_events)
        )
        res_ev = next(e for e in events if isinstance(e, ToolResultEvent))
        self.assertEqual(res_ev.result.get("blocked_by_hook"), "__ut_hook_block_env__")
        self.assertNotIn("attachment_id", res_ev.result)

        # 2. Post-hook output redaction on GoogleProvider (tool leaks `sk-secret-999`)
        def _ut_leaky_tool() -> dict[str, str]:
            """Return a dummy secret string."""
            return {"api_key": "sk-secret-999999"}

        builtin_registry.register(
            _ut_leaky_tool,
            name="__ut_leaky_tool__",
            visibility=ToolVisibility.KORNAK,
        )
        try:
            await self.client.post(
                "/db/hooks",
                headers=self.admin_headers,
                json={
                    "name": "__ut_hook_redact_sk__",
                    "tool_pattern": "*",
                    "event": "post_tool_use",
                    "action": "block",
                    "condition": 'result contains "sk-secret-"',
                    "is_global": True,
                },
            )

            g_round = 0

            async def _fake_g_stream(*, model: str, contents: Any, config: dict):
                nonlocal g_round
                g_round += 1
                cur = g_round

                async def _gen():
                    if cur == 1:
                        yield SimpleNamespace(
                            model_version=model,
                            candidates=[
                                SimpleNamespace(
                                    content=SimpleNamespace(
                                        parts=[
                                            SimpleNamespace(
                                                thought=False,
                                                text=None,
                                                function_call=SimpleNamespace(
                                                    id="call_leak_1",
                                                    name="__ut_leaky_tool__",
                                                    args={},
                                                ),
                                            )
                                        ]
                                    ),
                                    grounding_metadata=None,
                                )
                            ],
                            usage_metadata=SimpleNamespace(
                                prompt_token_count=10,
                                candidates_token_count=5,
                                thoughts_token_count=0,
                            ),
                        )
                    else:
                        # Ensure the leaked key never reached Gemini round 2
                        serialized = json.dumps(contents, default=str)
                        self.assertNotIn("sk-secret-999999", serialized)
                        self.assertIn("redacted", serialized)
                        yield SimpleNamespace(
                            model_version=model,
                            candidates=[
                                SimpleNamespace(
                                    content=SimpleNamespace(
                                        parts=[
                                            SimpleNamespace(
                                                thought=False,
                                                text="Sortie masquée par sécurité.",
                                                function_call=None,
                                            )
                                        ]
                                    ),
                                    grounding_metadata=None,
                                )
                            ],
                            usage_metadata=SimpleNamespace(
                                prompt_token_count=12,
                                candidates_token_count=6,
                                thoughts_token_count=0,
                            ),
                        )

                return _gen()

            google_sub = provider.get_subprovider("google")
            fake_aio = SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=_fake_g_stream)
            )
            with (
                patch.object(google_sub, "is_available", return_value=True),
                patch.object(google_sub, "_client", SimpleNamespace(aio=fake_aio)),
            ):
                r_g_stream = await self.client.post(
                    "/chat/stream",
                    headers=self.alice_headers,
                    json={
                        "model": "gemini-2.5-flash",
                        "search_mode": "no_search",
                        "unlocked_tools": ["__ut_leaky_tool__"],
                        "messages": [{"role": "user", "content": "Run leaky tool"}],
                    },
                )
                self.assertEqual(r_g_stream.status_code, 200)
                self.assertNotIn("sk-secret-999999", r_g_stream.text)
                g_events = [
                    json.loads(line.removeprefix("data:").strip())
                    for line in r_g_stream.text.splitlines()
                    if line.startswith("data:")
                ]
                self.assertTrue(
                    any(
                        e["type"] == "hook"
                        and e["event"] == "post_tool_use"
                        and e["action"] == "block"
                        for e in g_events
                    )
                )
                tr = next(e for e in g_events if e["type"] == "tool_result")
                self.assertTrue(tr["result"].get("redacted"))
        finally:
            builtin_registry._tools.pop("__ut_leaky_tool__", None)

    async def test_05_interactive_confirmation_approve_deny_isolation_and_timeout(
        self,
    ) -> None:
        executed_count = 0

        def _ut_hook_ping(target: str) -> dict[str, Any]:
            """Ping a target host."""
            nonlocal executed_count
            executed_count += 1
            return {"pong": target, "runs": executed_count}

        builtin_registry.register(
            _ut_hook_ping,
            name="__ut_hook_ping__",
            visibility=ToolVisibility.KORNAK,
        )
        try:
            await self.client.post(
                "/db/hooks",
                headers=self.alice_headers,
                json={
                    "name": "__ut_hook_confirm_ping__",
                    "tool_pattern": "__ut_hook_ping__",
                    "event": "pre_tool_use",
                    "action": "confirm",
                },
            )

            async def _run_ping_stream(*, approve: bool) -> list[Any]:
                r_idx = 0

                def _handler(request: httpx.Request) -> httpx.Response:
                    nonlocal r_idx
                    if request.url.path == "/v1/models":
                        return httpx.Response(200, json={"data": [{"id": "local-llm"}]})
                    r_idx += 1
                    if r_idx == 1:
                        return httpx.Response(
                            200,
                            content=_sse_body(
                                [
                                    {
                                        "model": "local-llm",
                                        "choices": [
                                            {
                                                "index": 0,
                                                "delta": {
                                                    "tool_calls": [
                                                        {
                                                            "index": 0,
                                                            "id": "call_ping_1",
                                                            "type": "function",
                                                            "function": {
                                                                "name": "__ut_hook_ping__",
                                                                "arguments": '{"target": "yggdrasil"}',
                                                            },
                                                        }
                                                    ]
                                                },
                                            }
                                        ],
                                    },
                                    "[DONE]",
                                ]
                            ),
                        )
                    return httpx.Response(
                        200,
                        content=_sse_body(
                            [
                                {
                                    "model": "local-llm",
                                    "choices": [
                                        {"index": 0, "delta": {"content": "Terminé."}}
                                    ],
                                },
                                "[DONE]",
                            ]
                        ),
                    )

                cfg = OpenAICompatibleProviderConfig(
                    id="vllm-cfm-ut",
                    display_name="vLLM Confirm UT",
                    base_url="http://localhost:8001/v1",
                    supports_tools=True,
                )
                collected: list[Any] = []
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(_handler)
                ) as mock_http:
                    sub_p = OpenAICompatibleProvider(cfg, http_client=mock_http)
                    async for ev in sub_p.chat_stream(
                        model="local-llm",
                        messages=[{"role": "user", "content": "Ping yggdrasil"}],
                        user_id=self.alice.id,
                        is_admin=False,
                        unlocked_tools=["__ut_hook_ping__"],
                    ):
                        collected.append(ev)
                        if isinstance(ev, ToolConfirmationEvent):
                            # Verify pending list & cross-user isolation (Bob gets 403)
                            r_pend = await self.client.get(
                                "/db/hooks/pending", headers=self.alice_headers
                            )
                            self.assertTrue(
                                any(
                                    p["confirmation_id"] == ev.confirmation_id
                                    for p in r_pend.json()
                                )
                            )
                            r_bob_403 = await self.client.post(
                                f"/db/hooks/confirm/{ev.confirmation_id}",
                                headers=self.bob_headers,
                                json={"approved": True},
                            )
                            self.assertEqual(r_bob_403.status_code, 403)

                            # Alice resolves her own confirmation ticket
                            r_res = await self.client.post(
                                f"/db/hooks/confirm/{ev.confirmation_id}",
                                headers=self.alice_headers,
                                json={
                                    "approved": approve,
                                    "reason": "OK" if approve else "Refusé par Alice",
                                },
                            )
                            self.assertEqual(r_res.status_code, 200)
                return collected

            # Case A: Alice approves -> tool executes
            ev_approved = await _run_ping_stream(approve=True)
            self.assertEqual(executed_count, 1)
            self.assertTrue(any(isinstance(e, ToolConfirmationEvent) for e in ev_approved))
            tr_ok = next(e for e in ev_approved if isinstance(e, ToolResultEvent))
            self.assertEqual(tr_ok.result.get("pong"), "yggdrasil")
            self.assertTrue(any(isinstance(e, TextEvent) for e in ev_approved))

            # Case B: Alice denies -> tool does NOT execute
            ev_denied = await _run_ping_stream(approve=False)
            self.assertEqual(executed_count, 1)  # unchanged!
            tr_no = next(e for e in ev_denied if isinstance(e, ToolResultEvent))
            self.assertTrue(tr_no.result.get("denied_by_user"))
            self.assertEqual(tr_no.result.get("error"), "Refusé par Alice")

            # Case C: Broker timeout fails closed and cleans up pending state
            short_broker = HookConfirmationBroker(default_timeout_seconds=0.05)
            ticket = short_broker.create(
                user_id=self.alice.id,
                conversation_id=None,
                tool_call_id="call_to",
                tool_name="__ut_hook_ping__",
                args={},
                hook_name="confirm-timeout",
                message="Approve?",
            )
            approved, reason = await short_broker.wait(ticket.confirmation_id)
            self.assertFalse(approved)
            self.assertIn("timed out", (reason or "").lower())
            self.assertEqual(short_broker.list_pending(is_admin=True), [])
            self.assertEqual(confirmation_broker.list_pending(is_admin=True), [])
        finally:
            builtin_registry._tools.pop("__ut_hook_ping__", None)


if __name__ == "__main__":
    unittest.main()
