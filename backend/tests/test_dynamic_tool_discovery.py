"""End-to-end tests for Dynamic Tool Discovery (`discover_tools`) and bidirectional Client Window Tools."""

from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.dynamic_settings import OpenAICompatibleProviderConfig
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import MCPServer, User
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.openai_compatible.provider import OpenAICompatibleProvider
from ratatosk.providers.provider import NoSearchMode
from ratatosk.providers.schemas import (
    ClientToolRequestEvent,
    DoneEvent,
    TextEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from ratatosk.tools.discovery import ClientToolSpec, client_tool_broker


class _FakeMCPClientCtx:
    def __init__(self, tools: list[Any], calls: list[tuple[str, dict[str, Any]]]):
        self._tools = tools
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def list_tools(self):
        return SimpleNamespace(tools=self._tools)

    async def call_tool(self, name: str, args: dict[str, Any]):
        self._calls.append((name, dict(args)))
        return SimpleNamespace(
            is_error=False,
            structured_content={"ok": True, "tool": name, "args": args},
            content=[SimpleNamespace(type="text", text=f"mcp_ok:{name}")],
        )


def _google_chunk(
    *,
    model: str,
    text: str | None = None,
    fn_call: tuple[str, str, dict[str, Any]] | None = None,
):
    parts = []
    if fn_call is not None:
        cid, cname, cargs = fn_call
        parts.append(
            SimpleNamespace(
                thought=False,
                text=None,
                function_call=SimpleNamespace(id=cid, name=cname, args=cargs),
            )
        )
    if text is not None:
        parts.append(SimpleNamespace(thought=False, text=text, function_call=None))
    return SimpleNamespace(
        model_version=model,
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(parts=parts),
                grounding_metadata=None,
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=15,
            candidates_token_count=8,
            thoughts_token_count=0,
        ),
    )


class TestDynamicToolDiscoveryAndWindowTools(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.alice = User(username="__ut_dtd_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_dtd_bob__", is_active=True, is_admin=False)
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_dtd_alice__", "__ut_dtd_bob__"])
                )
            )
            session.add_all([self.alice, self.bob])
            await session.commit()
            await session.refresh(self.alice)
            await session.refresh(self.bob)

        self.alice_headers = {
            "Authorization": f"Bearer {create_access_token(self.alice.id)}"
        }
        self.bob_headers = {
            "Authorization": f"Bearer {create_access_token(self.bob.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

        self.window_tools = [
            ClientToolSpec(
                command_id="ui.theme.set",
                description="Change the active Ratatosk UI theme.",
                category="Appearance",
                parameters_schema={
                    "type": "object",
                    "properties": {"theme_id": {"type": "string"}},
                    "required": ["theme_id"],
                },
            ),
            ClientToolSpec(
                command_id="ui.locale.set",
                description="Change UI language (fr or en).",
                category="System",
                parameters_schema={
                    "type": "object",
                    "properties": {"locale": {"type": "string"}},
                    "required": ["locale"],
                },
            ),
            ClientToolSpec(
                command_id="chat.new",
                description="Open a brand-new blank conversation.",
                category="Navigation",
            ),
        ]

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        async with async_session_maker() as session:
            await session.execute(
                delete(MCPServer).where(MCPServer.user_id.in_([self.alice.id, self.bob.id]))
            )
            await session.execute(
                delete(User).where(User.id.in_([self.alice.id, self.bob.id]))
            )
            await session.commit()
        await engine.dispose()

    async def test_01_dynamic_discovery_slims_round1_and_loads_app_window_tools_live(
        self,
    ) -> None:
        # Register an MCP server for Alice to verify Turn 1 does NOT eagerly connect to it!
        async with async_session_maker() as session:
            session.add(
                MCPServer(
                    user_id=self.alice.id,
                    name="ut-dtd-mlflow",
                    transport="http",
                    command_or_url="http://fake-mlflow.local/mcp",
                    is_active=True,
                )
            )
            await session.commit()

        mcp_connect_count = 0

        def _count_mcp_connect(*_a, **_kw):
            nonlocal mcp_connect_count
            mcp_connect_count += 1
            return _FakeMCPClientCtx([], [])

        seen_decls_per_round: list[list[str]] = []
        round_idx = 0

        async def _fake_google_stream(*, model, contents, config):
            nonlocal round_idx
            round_idx += 1
            decls = [
                d["name"]
                for t in config.get("tools", [])
                for d in t.get("function_declarations", [])
            ]
            seen_decls_per_round.append(decls)

            if round_idx == 1:
                # Round 1: ask for available sources
                async def _r1():
                    yield _google_chunk(
                        model=model,
                        fn_call=("c1", "discover_tools", {}),
                    )

                return _r1()

            if round_idx == 2:
                # Round 2: select `app_window` source
                async def _r2():
                    yield _google_chunk(
                        model=model,
                        fn_call=("c2", "discover_tools", {"source": "app_window"}),
                    )

                return _r2()

            if round_idx == 3:
                # Round 3: call newly injected window tool `app__ui_theme_set`!
                async def _r3():
                    yield _google_chunk(
                        model=model,
                        fn_call=(
                            "c3",
                            "app__ui_theme_set",
                            {"theme_id": "sakura"},
                        ),
                    )

                return _r3()

            async def _r4():
                yield _google_chunk(
                    model=model,
                    text="Thème Sakura activé avec succès !",
                )

            return _r4()

        provider = GoogleProvider.__new__(GoogleProvider)
        provider.provider_id = "google"
        provider.display_name = "Google"
        provider._client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=_fake_google_stream)
            )
        )

        events: list[Any] = []
        with (
            patch.object(provider, "is_available", return_value=True),
            patch.object(provider, "list_models", return_value={}),
            patch(
                "ratatosk.tools.mcp.open_mcp_client",
                side_effect=_count_mcp_connect,
            ),
        ):
            async for ev in provider.chat_stream(
                model="gemini-4-neon",
                messages=[{"role": "user", "content": "Passe en thème Sakura"}],
                user_id=self.alice.id,
                search_mode=NoSearchMode(),
                tool_discovery_mode="dynamic",
                client_tools=self.window_tools,
            ):
                events.append(ev)
                if isinstance(ev, ClientToolRequestEvent):
                    # Verify Bob cannot hijack Alice's pending client tool invocation (403)
                    r_forbid = await self.client.post(
                        f"/chat/client-tools/{ev.invocation_id}/result",
                        headers=self.bob_headers,
                        json={"ok": True, "result": {"hacked": True}},
                    )
                    self.assertEqual(r_forbid.status_code, 403)

                    # Alice's Flutter client executes `ui.theme.set` and replies via REST!
                    r_ok = await self.client.post(
                        f"/chat/client-tools/{ev.invocation_id}/result",
                        headers=self.alice_headers,
                        json={
                            "ok": True,
                            "result": {
                                "theme_id": ev.args["theme_id"],
                                "theme_name": "Sakura",
                            },
                        },
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)

        # 1. Round 1 ONLY sent `discover_tools` (ZERO bloat, ZERO eager MCP connections!)
        self.assertEqual(seen_decls_per_round[0], ["discover_tools"])
        self.assertEqual(mcp_connect_count, 0)

        # 2. Round 3 (after `discover_tools(source="app_window")`) has all 3 window tools injected!
        self.assertIn("app__ui_theme_set", seen_decls_per_round[2])
        self.assertIn("app__ui_locale_set", seen_decls_per_round[2])
        self.assertIn("app__chat_new", seen_decls_per_round[2])

        # 3. Tool results track available sources + discovered sources + client tool output
        tool_results = [e for e in events if isinstance(e, ToolResultEvent)]
        self.assertEqual(len(tool_results), 3)
        source_ids = [s["id"] for s in tool_results[0].result["sources"]]
        self.assertIn("app_window", source_ids)
        self.assertIn("core", source_ids)
        self.assertIn("mcp:ut_dtd_mlflow", source_ids)
        self.assertIn("app_window", tool_results[1].result["already_discovered_sources"])
        self.assertEqual(tool_results[2].result["theme_name"], "Sakura")

        # 4. Final text & done event cleanly emitted
        texts = "".join(e.delta for e in events if isinstance(e, TextEvent))
        self.assertIn("Sakura", texts)
        self.assertTrue(any(isinstance(e, DoneEvent) for e in events))

    async def test_02_always_callable_direct_mcp_and_client_tools_without_discovery(
        self,
    ) -> None:
        # Even in `dynamic` mode, if the model already knows a tool name (e.g. from history/SKILL.md)
        # and calls `mcp__ut_dtd_calc__add` directly on Round 1, Ratatosk lazily connects & executes it!
        async with async_session_maker() as session:
            session.add(
                MCPServer(
                    user_id=self.alice.id,
                    name="ut-dtd-calc",
                    transport="http",
                    command_or_url="http://fake-calc.local/mcp",
                    is_active=True,
                )
            )
            await session.commit()

        mcp_calls: list[tuple[str, dict[str, Any]]] = []
        fake_tools = [
            SimpleNamespace(
                name="add",
                title="Add",
                description="Add two numbers",
                input_schema={"type": "object", "properties": {"a": {"type": "number"}}},
            )
        ]

        round_idx = 0

        async def _fake_google_stream(*, model, contents, config):
            nonlocal round_idx
            round_idx += 1
            if round_idx == 1:
                async def _r1():
                    yield _google_chunk(
                        model=model,
                        fn_call=("direct_1", "mcp__ut_dtd_calc__add", {"a": 2, "b": 3}),
                    )

                return _r1()

            async def _r2():
                yield _google_chunk(model=model, text="Résultat direct: 5")

            return _r2()

        provider = GoogleProvider.__new__(GoogleProvider)
        provider.provider_id = "google"
        provider.display_name = "Google"
        provider._client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=_fake_google_stream)
            )
        )

        events: list[Any] = []
        with (
            patch.object(provider, "is_available", return_value=True),
            patch.object(provider, "list_models", return_value={}),
            patch(
                "ratatosk.tools.mcp.open_mcp_client",
                side_effect=lambda *_a, **_kw: _FakeMCPClientCtx(fake_tools, mcp_calls),
            ),
        ):
            async for ev in provider.chat_stream(
                model="gemini-4-neon",
                messages=[{"role": "user", "content": "Calcule 2+3"}],
                user_id=self.alice.id,
                search_mode=NoSearchMode(),
                tool_discovery_mode="dynamic",
            ):
                events.append(ev)

        self.assertEqual(len(mcp_calls), 1)
        self.assertEqual(mcp_calls[0], ("add", {"a": 2, "b": 3}))
        tool_results = [e for e in events if isinstance(e, ToolResultEvent)]
        self.assertEqual(len(tool_results), 1)
        self.assertIn("mcp_ok:add", str(tool_results[0].result))

    async def test_03_openai_compatible_dynamic_discovery_and_window_tool_roundtrip(
        self,
    ) -> None:
        cfg = OpenAICompatibleProviderConfig(
            id="ut-oai",
            display_name="Fake OpenAI",
            base_url="http://fake-oai.local/v1",
            api_key="sk-fake",
            enabled=True,
            supports_tools=True,
        )
        oai_provider = OpenAICompatibleProvider(cfg)
        captured_tool_names: list[list[str]] = []
        call_num = 0

        class _FakeStreamResp:
            def __init__(self, lines: list[str]):
                self.status_code = 200
                self._lines = lines

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return None

            async def aiter_lines(self):
                for ln in self._lines:
                    yield ln

        class _FakeHttpxClient:
            def stream(self, _method, _url, *, headers=None, json=None):
                nonlocal call_num
                call_num += 1
                t_names = [t["function"]["name"] for t in (json.get("tools") or [])]
                captured_tool_names.append(t_names)
                if call_num == 1:
                    chunk = {
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "oai_c1",
                                            "function": {
                                                "name": "discover_tools",
                                                "arguments": '{"source": "app_window"}',
                                            },
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                    return _FakeStreamResp([f"data: {json_dumps(chunk)}", "data: [DONE]"])
                if call_num == 2:
                    chunk = {
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "oai_c2",
                                            "function": {
                                                "name": "app__ui_locale_set",
                                                "arguments": '{"locale": "en"}',
                                            },
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                    return _FakeStreamResp([f"data: {json_dumps(chunk)}", "data: [DONE]"])
                chunk = {"choices": [{"delta": {"content": "Switched to English!"}}]}
                return _FakeStreamResp([f"data: {json_dumps(chunk)}", "data: [DONE]"])

            async def aclose(self):
                return None

        json_dumps = json.dumps
        events: list[Any] = []
        with (
            patch.object(
                oai_provider,
                "list_models",
                AsyncMock(return_value={"ut-oai/gpt-test": {"tasks": ["text-generation"]}}),
            ),
            patch.object(
                oai_provider,
                "_make_client",
                return_value=(_FakeHttpxClient(), True),
            ),
        ):
            async for ev in oai_provider.chat_stream(
                model="gpt-test",
                messages=[{"role": "user", "content": "Switch to English"}],
                user_id=self.alice.id,
                tool_discovery_mode="dynamic",
                client_tools=self.window_tools,
            ):
                events.append(ev)
                if isinstance(ev, ClientToolRequestEvent):
                    ok = client_tool_broker.submit_result(
                        ev.invocation_id,
                        ok=True,
                        result={"locale": "en"},
                        user_id=self.alice.id,
                    )
                    self.assertTrue(ok)

        self.assertEqual(captured_tool_names[0], ["discover_tools"])
        self.assertIn("app__ui_locale_set", captured_tool_names[1])
        self.assertIn("Switched to English!", "".join(e.delta for e in events if isinstance(e, TextEvent)))
        self.assertTrue(any(isinstance(e, DoneEvent) for e in events))


if __name__ == "__main__":
    unittest.main()
