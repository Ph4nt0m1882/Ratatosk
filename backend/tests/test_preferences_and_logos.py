"""Tests for user_preferences DB sync table, provider SVG logo proxy, and deprecation status."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import User, UserPreference
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers.model_catalog import model_catalog


class TestPreferencesAndProviderLogos(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.alice = User(username="__ut_pref_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_pref_bob__", is_active=True, is_admin=False)
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_pref_alice__", "__ut_pref_bob__"])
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

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        async with async_session_maker() as session:
            await session.execute(
                delete(UserPreference).where(
                    UserPreference.user_id.in_([self.alice.id, self.bob.id])
                )
            )
            await session.execute(
                delete(User).where(User.id.in_([self.alice.id, self.bob.id]))
            )
            await session.commit()
        await engine.dispose()

    async def test_01_preferences_crud_order_preservation_and_user_isolation(
        self,
    ) -> None:
        # Initially empty
        r0 = await self.client.get("/db/preferences", headers=self.alice_headers)
        self.assertEqual(r0.status_code, 200)
        self.assertEqual(r0.json(), [])

        r_miss = await self.client.get(
            "/db/preferences/model.yaml", headers=self.alice_headers
        )
        self.assertEqual(r_miss.status_code, 404)

        # Reject path traversal keys
        r_bad = await self.client.put(
            "/db/preferences/..%2Fsecret.yaml",
            json={"content": "x", "format": "yaml"},
            headers=self.alice_headers,
        )
        self.assertEqual(r_bad.status_code, 400)

        # Upsert model.yaml preserving exact order
        yaml_v1 = (
            "version: 1\n"
            "tasks:\n"
            "  text-generation:\n"
            "    - gemini-4-neon\n"
            "    - openai/gpt-4.1-mini\n"
            "    - legacy-model-removed\n"
        )
        r_put = await self.client.put(
            "/db/preferences/model.yaml",
            json={"content": yaml_v1, "format": "yaml"},
            headers=self.alice_headers,
        )
        self.assertEqual(r_put.status_code, 200)
        body = r_put.json()
        self.assertEqual(body["key"], "model.yaml")
        self.assertEqual(body["content"], yaml_v1)
        self.assertEqual(len(body["content_hash"]), 64)

        # Bob is strictly isolated from Alice's preferences
        r_bob = await self.client.get(
            "/db/preferences/model.yaml", headers=self.bob_headers
        )
        self.assertEqual(r_bob.status_code, 404)

        # Update overwrites cleanly
        yaml_v2 = "version: 1\ntasks:\n  text-generation:\n    - openai/gpt-4.1-mini\n"
        r_upd = await self.client.put(
            "/db/preferences/model.yaml",
            json={"content": yaml_v2, "format": "yaml"},
            headers=self.alice_headers,
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertNotEqual(r_upd.json()["content_hash"], body["content_hash"])

        # List shows 1 entry
        r_list = await self.client.get("/db/preferences", headers=self.alice_headers)
        self.assertEqual(len(r_list.json()), 1)
        self.assertEqual(r_list.json()[0]["key"], "model.yaml")

        # Delete removes from DB
        r_del = await self.client.delete(
            "/db/preferences/model.yaml", headers=self.alice_headers
        )
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(r_del.json()["deleted"])

    async def test_02_provider_svg_logo_proxy_endpoint(self) -> None:
        fake_svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>'
        with patch.object(
            model_catalog,
            "fetch_provider_logo_svg",
            AsyncMock(return_value=fake_svg),
        ):
            r = await self.client.get(
                "/chat/providers/google/logo", headers=self.alice_headers
            )
            self.assertEqual(r.status_code, 200)
            self.assertIn("image/svg+xml", r.headers["content-type"])
            self.assertIn(b"<svg", r.content)

        with patch.object(
            model_catalog,
            "fetch_provider_logo_svg",
            AsyncMock(return_value=None),
        ):
            r404 = await self.client.get(
                "/chat/providers/unknown_local/logo", headers=self.alice_headers
            )
            self.assertEqual(r404.status_code, 404)
