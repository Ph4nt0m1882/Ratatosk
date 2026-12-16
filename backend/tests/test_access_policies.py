import json
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.dynamic_settings import OpenAICompatibleProviderConfig
from ratatosk.core.policies import (
    build_effective_policy,
    validate_policy_rules,
)
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import AccessPolicy, MCPServer, UsageLog, User
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers import provider
from ratatosk.providers.openai_compatible import OpenAICompatibleProvider
from ratatosk.tools.mcp import get_active_mcp_servers


class TestAccessPoliciesSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.child = User(username="__ut_pol_child__", is_active=True, is_admin=False)
        self.parent = User(username="__ut_pol_parent__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_pol_admin__", is_active=True, is_admin=True)

        async with async_session_maker() as session:
            await session.execute(
                delete(AccessPolicy).where(
                    AccessPolicy.name.in_(
                        ["__ut_pol_enfant__", "__ut_pol_famille__", "__ut_pol_temp__"]
                    )
                )
            )
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_pol_child__", "__ut_pol_parent__", "__ut_pol_admin__"]
                    )
                )
            )
            session.add_all([self.child, self.parent, self.admin])
            await session.commit()
            for u in (self.child, self.parent, self.admin):
                await session.refresh(u)

        self.child_headers = {
            "Authorization": f"Bearer {create_access_token(self.child.id)}"
        }
        self.parent_headers = {
            "Authorization": f"Bearer {create_access_token(self.parent.id)}"
        }
        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        uids = [self.child.id, self.parent.id, self.admin.id]
        async with async_session_maker() as session:
            await session.execute(
                delete(MCPServer).where(MCPServer.user_id.in_(uids))
            )
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id.in_(uids))
            )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.execute(
                delete(AccessPolicy).where(
                    AccessPolicy.name.in_(
                        ["__ut_pol_enfant__", "__ut_pol_famille__", "__ut_pol_temp__"]
                    )
                )
            )
            await session.commit()
        await engine.dispose()

    async def test_01_schema_validation_sparse_pruning_and_three_level_cascade(
        self,
    ) -> None:
        # 1. Self-documenting schema endpoint accessible to authenticated users
        r_schema = await self.client.get(
            "/db/policies/schema", headers=self.child_headers
        )
        self.assertEqual(r_schema.status_code, 200)
        schema_data = r_schema.json()
        keys = {k["key"] for k in schema_data["keys"]}
        self.assertIn("models.allowed", keys)
        self.assertIn("capabilities.execute_code", keys)
        self.assertIn("quotas.max_daily_cost_usd", keys)
        preset_ids = {t["id"] for t in schema_data["preset_templates"]}
        self.assertTrue({"child", "family", "guest", "developer"}.issubset(preset_ids))

        # 2. Sparse validation & strict type rejection
        sparse = validate_policy_rules(
            {
                "capabilities.generate_image": True,  # matches default -> pruned
                "capabilities.execute_code": False,  # diverges -> kept
                "models.blocked": [" gemini-pro ", "gemini-pro", ""],
                "quotas.max_daily_tokens": 50000,
            },
            prune_defaults=True,
        )
        self.assertNotIn("capabilities.generate_image", sparse)
        self.assertEqual(sparse["capabilities.execute_code"], False)
        self.assertEqual(sparse["models.blocked"], ["gemini-pro"])
        self.assertEqual(sparse["quotas.max_daily_tokens"], 50000)

        # User overrides keep explicit default-valued keys so they can override a restrictive group policy
        ov = validate_policy_rules(
            {"capabilities.generate_image": True}, prune_defaults=False
        )
        self.assertEqual(ov, {"capabilities.generate_image": True})

        with self.assertRaises(ValueError):
            validate_policy_rules({"unknown.policy.key": True})
        with self.assertRaises(ValueError):
            validate_policy_rules({"quotas.max_daily_tokens": True})  # bool is not int
        with self.assertRaises(ValueError):
            validate_policy_rules({"quotas.max_daily_tokens": -5})
        with self.assertRaises(ValueError):
            validate_policy_rules({"capabilities.execute_code": "no"})

        # 3. VS Code 3-level cascade: Defaults -> Group Policy -> User Overrides
        fake_group = AccessPolicy(
            id="pol-1",
            name="Enfant",
            rules={
                "capabilities.generate_image": False,
                "capabilities.execute_code": False,
                "quotas.max_daily_tokens": 50000,
            },
        )
        eff = build_effective_policy(
            user_id=self.child.id,
            is_admin=False,
            policy=fake_group,
            user_overrides={
                "capabilities.generate_image": True,  # re-enables despite group=False!
                "quotas.max_daily_tokens": 100000,
            },
        )
        self.assertTrue(eff.get("capabilities.generate_image"))
        self.assertEqual(eff.sources["capabilities.generate_image"], "override")
        self.assertFalse(eff.get("capabilities.execute_code"))
        self.assertEqual(eff.sources["capabilities.execute_code"], "policy")
        self.assertTrue(eff.get("capabilities.web_search"))
        self.assertEqual(eff.sources["capabilities.web_search"], "default")
        self.assertEqual(eff.get("quotas.max_daily_tokens"), 100000)

        # 4. Admin always bypasses restrictions
        eff_admin = build_effective_policy(
            user_id=self.admin.id,
            is_admin=True,
            policy=fake_group,
            user_overrides={"capabilities.web_search": False},
        )
        self.assertTrue(eff_admin.admin_bypass)
        self.assertTrue(eff_admin.get("capabilities.execute_code"))
        self.assertTrue(eff_admin.get("capabilities.web_search"))
        self.assertIsNone(eff_admin.get("quotas.max_daily_tokens"))

    async def test_02_policy_crud_assign_self_edit_guard_and_delete_set_null(
        self,
    ) -> None:
        # Non-admin denied CRUD
        r_forbid = await self.client.post(
            "/db/policies",
            headers=self.child_headers,
            json={"name": "__ut_pol_enfant__", "rules": {}},
        )
        self.assertEqual(r_forbid.status_code, 403)

        # Admin creates policy with sparse pruning
        r_create = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={
                "name": "__ut_pol_enfant__",
                "description": "Profil enfant sécurisé",
                "rules": {
                    "capabilities.execute_code": False,
                    "capabilities.web_search": True,  # default -> pruned
                    "tools.use_mcp": False,
                },
            },
        )
        self.assertEqual(r_create.status_code, 200, r_create.text)
        pol = r_create.json()
        pol_id = pol["id"]
        self.assertEqual(
            pol["rules"],
            {"capabilities.execute_code": False, "tools.use_mcp": False},
        )

        # Duplicate name -> 409
        r_dup = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={"name": "__ut_pol_enfant__", "rules": {}},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Partial PATCH with merge_rules & unset_keys
        r_patch = await self.client.patch(
            "/db/policies",
            params={"policy_id": pol_id},
            headers=self.admin_headers,
            json={
                "merge_rules": {"capabilities.generate_video": False},
                "unset_keys": ["tools.use_mcp"],
            },
        )
        self.assertEqual(r_patch.status_code, 200, r_patch.text)
        self.assertEqual(
            r_patch.json()["rules"],
            {
                "capabilities.execute_code": False,
                "capabilities.generate_video": False,
            },
        )

        # Assign policy + per-user override to child
        r_assign = await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={
                "user_id": self.child.id,
                "policy_id": pol_id,
                "policy_overrides": {"capabilities.generate_video": True},
            },
        )
        self.assertEqual(r_assign.status_code, 200, r_assign.text)
        eff = r_assign.json()
        self.assertEqual(eff["policy_id"], pol_id)
        self.assertFalse(eff["effective"]["capabilities.execute_code"])
        self.assertTrue(eff["effective"]["capabilities.generate_video"])
        self.assertEqual(eff["sources"]["capabilities.generate_video"], "override")

        # List shows assigned_users_count == 1
        r_list = await self.client.get(
            "/db/policies/list", headers=self.admin_headers
        )
        self.assertEqual(r_list.status_code, 200)
        found = next(p for p in r_list.json() if p["id"] == pol_id)
        self.assertEqual(found["assigned_users_count"], 1)

        # Non-admin CANNOT self-escalate or clear policy via PATCH /db/users/me
        r_me = await self.client.patch(
            "/db/users/me",
            headers=self.child_headers,
            json={
                "policy_id": None,
                "policy_overrides": {"capabilities.execute_code": True},
            },
        )
        self.assertEqual(r_me.status_code, 200)
        self.assertIn("X-Server-Notice", r_me.headers)
        self.assertEqual(r_me.json()["policy_id"], pol_id)
        self.assertEqual(
            r_me.json()["policy_overrides"], {"capabilities.generate_video": True}
        )

        # Non-admin cannot view another user's effective policy
        r_eff_forbid = await self.client.get(
            "/db/policies/effective",
            params={"user_id": self.parent.id},
            headers=self.child_headers,
        )
        self.assertEqual(r_eff_forbid.status_code, 403)

        # Deleting the policy cleanly clears user.policy_id via ON DELETE SET NULL
        r_del = await self.client.delete(
            "/db/policies",
            params={"policy_id": pol_id},
            headers=self.admin_headers,
        )
        self.assertEqual(r_del.status_code, 200)

        r_eff_after = await self.client.get(
            "/db/policies/effective", headers=self.child_headers
        )
        self.assertEqual(r_eff_after.status_code, 200)
        self.assertIsNone(r_eff_after.json()["policy_id"])
        self.assertTrue(r_eff_after.json()["effective"]["capabilities.execute_code"])

    async def test_03_chat_models_filtering_and_stream_model_guard(self) -> None:
        r_create = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={
                "name": "__ut_pol_famille__",
                "rules": {
                    "models.allowed": ["gemini-2.5-*"],
                    "models.blocked": ["*pro*"],
                    "capabilities.generate_image": False,
                },
            },
        )
        pol_id = r_create.json()["id"]
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={"user_id": self.child.id, "policy_id": pol_id},
        )

        # 1. /chat/models filters strictly for child while admin sees all
        r_child_models = await self.client.get(
            "/chat/models", headers=self.child_headers
        )
        self.assertEqual(r_child_models.status_code, 200)
        child_models = r_child_models.json()
        for m in child_models:
            self.assertTrue(m["id"].lower().startswith("gemini-2.5-"), m["id"])
            self.assertNotIn("pro", m["id"].lower())
            self.assertNotEqual(m["tasks"], ["text-to-image"])

        r_admin_models = await self.client.get(
            "/chat/models", headers=self.admin_headers
        )
        self.assertGreater(len(r_admin_models.json()), len(child_models))

        # 2. /chat/stream blocks disallowed model with HTTP 403 before invoking provider
        r_blocked = await self.client.post(
            "/chat/stream",
            headers=self.child_headers,
            json={
                "model": "gemini-2.5-pro",
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )
        self.assertEqual(r_blocked.status_code, 403)
        self.assertIn("not allowed by your access policy", r_blocked.json()["detail"])

    async def test_04_daily_token_and_cost_quotas_enforcement(self) -> None:
        r_create = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={
                "name": "__ut_pol_temp__",
                "rules": {
                    "quotas.max_daily_tokens": 1000,
                    "quotas.max_daily_cost_usd": 0.50,
                },
            },
        )
        pol_id = r_create.json()["id"]
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={"user_id": self.child.id, "policy_id": pol_id},
        )
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={"user_id": self.admin.id, "policy_id": pol_id},
        )

        now = datetime.now(UTC)
        yesterday = now - timedelta(days=1, hours=2)
        async with async_session_maker() as session:
            # Yesterday's big usage must NOT count toward today's quota
            session.add(
                UsageLog(
                    user_id=self.child.id,
                    provider="google",
                    model="gemini-2.5-flash",
                    operation_type="chat",
                    input_tokens=50_000,
                    output_tokens=50_000,
                    thoughts_tokens=0,
                    cost_usd=9.99,
                    created_at=yesterday,
                )
            )
            # Today's usage exceeds max_daily_tokens (1200 >= 1000) and cost (0.60 >= 0.50)
            session.add(
                UsageLog(
                    user_id=self.child.id,
                    provider="google",
                    model="gemini-2.5-flash",
                    operation_type="chat",
                    input_tokens=800,
                    output_tokens=300,
                    thoughts_tokens=100,
                    cost_usd=0.60,
                    created_at=now,
                )
            )
            await session.commit()

        # Verify daily_usage snapshot only includes today's UTC usage
        r_eff = await self.client.get(
            "/db/policies/effective", headers=self.child_headers
        )
        self.assertEqual(r_eff.status_code, 200)
        usage = r_eff.json()["daily_usage"]
        self.assertEqual(usage["tokens_used"], 1200)
        self.assertAlmostEqual(usage["cost_usd"], 0.60, places=4)

        # Child hits HTTP 429 on token quota
        r_tok_429 = await self.client.post(
            "/chat/stream",
            headers=self.child_headers,
            json={
                "model": "gemini-2.5-flash",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )
        self.assertEqual(r_tok_429.status_code, 429)
        self.assertIn("Daily token quota exceeded", r_tok_429.json()["detail"])

        # Raise child's token override above 1200 -> now hits daily USD cost quota (429)
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={
                "user_id": self.child.id,
                "policy_overrides": {"quotas.max_daily_tokens": 5000},
            },
        )
        r_cost_429 = await self.client.post(
            "/chat/stream",
            headers=self.child_headers,
            json={
                "model": "gemini-2.5-flash",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )
        self.assertEqual(r_cost_429.status_code, 429)
        self.assertIn("Daily spending quota exceeded", r_cost_429.json()["detail"])

    async def test_05_capability_enforcement_uploads_mcp_web_search_and_delegation(
        self,
    ) -> None:
        # 1. Assign restrictive policy to child (uploads off, stdio off, web_search off, image_gen off, builtin off)
        r_create = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={
                "name": "__ut_pol_enfant__",
                "rules": {
                    "capabilities.upload_attachments": False,
                    "capabilities.web_search": False,
                    "capabilities.generate_image": False,
                    "tools.use_builtin": False,
                    "tools.use_mcp": True,
                    "tools.use_mcp_stdio": False,
                },
            },
        )
        pol_id = r_create.json()["id"]
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={"user_id": self.child.id, "policy_id": pol_id},
        )

        # Upload blocked -> 403
        r_up = await self.client.post(
            "/db/attachments/upload",
            headers=self.child_headers,
            files={"file": ("hello.txt", b"hello world", "text/plain")},
        )
        self.assertEqual(r_up.status_code, 403)

        # MCP stdio blocked -> 403, while MCP sse succeeds -> 200
        r_stdio = await self.client.post(
            "/db/mcp",
            headers=self.child_headers,
            json={
                "name": "local-shell",
                "transport": "stdio",
                "command_or_url": "npx",
                "args": ["-y", "demo"],
            },
        )
        self.assertEqual(r_stdio.status_code, 403)

        r_sse = await self.client.post(
            "/db/mcp",
            headers=self.child_headers,
            json={
                "name": "remote-docs",
                "transport": "sse",
                "command_or_url": "https://mcp.example.org/sse",
            },
        )
        self.assertEqual(r_sse.status_code, 200, r_sse.text)

        # Verify get_active_mcp_servers(..., allow_stdio=False) excludes stdio servers
        async with async_session_maker() as session:
            session.add(
                MCPServer(
                    user_id=self.child.id,
                    name="preexisting-stdio",
                    transport="stdio",
                    command_or_url="echo",
                    args=["hi"],
                    is_active=True,
                )
            )
            await session.commit()

        filtered_servers = await get_active_mcp_servers(
            self.child.id, allow_stdio=False
        )
        self.assertTrue(all(s.transport != "stdio" for s in filtered_servers))
        self.assertTrue(any(s.name == "remote-docs" for s in filtered_servers))

        # Disable tools.use_mcp via user override -> even SSE MCP creation returns 403
        await self.client.put(
            "/db/policies/assign",
            headers=self.admin_headers,
            json={
                "user_id": self.child.id,
                "merge_overrides": {"tools.use_mcp": False},
            },
        )
        r_sse_blocked = await self.client.post(
            "/db/mcp",
            headers=self.child_headers,
            json={
                "name": "remote-docs-2",
                "transport": "sse",
                "command_or_url": "https://mcp.example.org/sse2",
            },
        )
        self.assertEqual(r_sse_blocked.status_code, 403)

        # 2. GoogleProvider stream strips web_search, builtin tools, MCP, and generate_image for child
        captured_google_configs: list[dict[str, Any]] = []

        async def _fake_google_stream(*, model: str, contents: Any, config: dict):
            captured_google_configs.append(config)

            async def _gen():
                yield SimpleNamespace(
                    model_version=model,
                    candidates=[
                        SimpleNamespace(
                            content=SimpleNamespace(
                                parts=[
                                    SimpleNamespace(
                                        thought=False,
                                        text="Réponse sécurisée.",
                                        function_call=None,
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

            return _gen()

        google_sub = provider.get_subprovider("google")
        self.assertIsNotNone(google_sub)
        fake_aio = SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=_fake_google_stream)
        )
        with (
            patch.object(google_sub, "is_available", return_value=True),
            patch.object(google_sub, "_client", SimpleNamespace(aio=fake_aio)),
        ):
            r_stream = await self.client.post(
                "/chat/stream",
                headers=self.child_headers,
                json={
                    "model": "gemini-2.5-flash",
                    "search_mode": "full_search",
                    "enable_builtin_tools": True,
                    "messages": [{"role": "user", "content": "Bonjour"}],
                },
            )
            self.assertEqual(r_stream.status_code, 200)
            self.assertNotIn("tools", captured_google_configs[-1])

        # 3. OpenAICompatibleProvider omits generate_image & builtin tools when policy disables them
        captured_oai_payloads: list[dict[str, Any]] = []

        def _oai_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
            captured_oai_payloads.append(json.loads(request.content.decode("utf-8")))
            body = (
                'data: {"model":"qwen2.5:7b","choices":[{"index":0,"delta":{"content":"OK"}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(200, content=body)

        async def _fake_delegation_catalogs() -> dict[str, Any]:
            return {
                "google": {
                    "gemini-3.1-flash-image": {
                        "id": "gemini-3.1-flash-image",
                        "display_name": "Nano Banana 2",
                        "tasks": ["text-to-image"],
                        "tier": "featured",
                        "is_recommended": True,
                        "rank": 1,
                    }
                }
            }

        cfg = OpenAICompatibleProviderConfig(
            id="ollama-pol-ut",
            display_name="Ollama Policy UT",
            base_url="http://localhost:11434/v1",
            engine_type="ollama",
            supports_tools=True,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_oai_handler)
        ) as mock_http:
            sub_p = OpenAICompatibleProvider(
                cfg,
                http_client=mock_http,
                delegation_catalogs_fn=_fake_delegation_catalogs,
            )
            _ = [
                ev
                async for ev in sub_p.chat_stream(
                    model="qwen2.5:7b",
                    messages=[{"role": "user", "content": "Dessine un chat"}],
                    user_id=self.child.id,
                    is_admin=False,
                )
            ]

        self.assertEqual(len(captured_oai_payloads), 1)
        self.assertNotIn("tools", captured_oai_payloads[0])


if __name__ == "__main__":
    unittest.main()
