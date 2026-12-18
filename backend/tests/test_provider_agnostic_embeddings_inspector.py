"""Tests for provider-agnostic embeddings & conversation inspection + built-in Ratatosk fallbacks."""

import json
import math
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from ratatosk.app import app
from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import (
    DynamicSettingsUpdate,
    OpenAICompatibleProviderConfig,
    dynamic_settings,
)
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import Conversation, Message, Persona, UsageLog, User
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers import provider
from ratatosk.providers.embeddings import cosine_similarity, embed_texts
from ratatosk.providers.inspector import inspect_conversation_by_id
from ratatosk.providers.local_fallback import (
    LOCAL_EMBEDDING_MODEL_ID,
    LOCAL_INSPECTOR_MODEL_ID,
    embed_texts_local,
    run_local_heuristic_inspector,
)


class TestProviderAgnosticEmbeddingsAndInspector(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._settings_snapshot = dynamic_settings.data.model_copy(deep=True)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.user = User(username="__ut_prov_agn_user__", is_active=True, is_admin=True)
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(User.username == "__ut_prov_agn_user__")
            )
            session.add(self.user)
            await session.commit()
            await session.refresh(self.user)

        self.headers = {
            "Authorization": f"Bearer {create_access_token(self.user.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        dynamic_settings.update(
            DynamicSettingsUpdate(**self._settings_snapshot.model_dump())
        )
        provider.reload_providers()
        async with async_session_maker() as session:
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id == self.user.id)
            )
            await session.execute(
                delete(Persona).where(Persona.user_id == self.user.id)
            )
            await session.execute(
                delete(Conversation).where(Conversation.user_id == self.user.id)
            )
            await session.execute(delete(User).where(User.id == self.user.id))
            await session.commit()
        await engine.dispose()

    def test_01_builtin_local_embedder_determinism_and_similarity(self) -> None:
        vecs1, model_id = embed_texts_local(
            [
                "Réglage du chauffage et de la température du thermostat du salon",
                "Quelle temperature pour chauffer le salon avec le thermostat ?",
                "Recette de la tarte aux myrtilles avec cardamome et citron vert",
            ],
            output_dimensionality=768,
        )
        self.assertEqual(model_id, LOCAL_EMBEDDING_MODEL_ID)
        self.assertEqual(len(vecs1), 3)
        for v in vecs1:
            self.assertEqual(len(v), 768)
            norm = math.sqrt(sum(x * x for x in v))
            self.assertAlmostEqual(norm, 1.0, places=4)

        # Deterministic across invocations
        vecs2, _ = embed_texts_local(
            ["Réglage du chauffage et de la température du thermostat du salon"],
            output_dimensionality=768,
        )
        self.assertEqual(vecs1[0], vecs2[0])

        sim_related = cosine_similarity(vecs1[0], vecs1[1])
        sim_unrelated = cosine_similarity(vecs1[0], vecs1[2])
        self.assertGreater(sim_related, 0.50)
        self.assertGreater(sim_related, sim_unrelated + 0.35)

    def test_02_builtin_local_inspector_title_notes_and_persona(self) -> None:
        payload = {
            "conversation_title": "New Conversation",
            "title_auto": True,
            "previous_ai_notes": "",
            "existing_persona_catalog": [
                {
                    "id": "existing-tech-1",
                    "title": "Technique — Outils & Stack",
                    "is_core": False,
                    "items": ["Utilise Docker"],
                }
            ],
            "new_messages": [
                {
                    "role": "user",
                    "content": (
                        "Bonjour ! Je m'appelle Aymeric, j'utilise Python et Flutter, "
                        "et je déteste Alembic pour les migrations BDD."
                    ),
                },
                {
                    "role": "assistant",
                    "content": "Parfait, on peut garder un schéma propre sans Alembic.",
                },
            ],
        }
        out = run_local_heuristic_inspector(json.dumps(payload, ensure_ascii=False))
        self.assertIsNotNone(out["suggested_title"])
        self.assertNotIn("Bonjour", out["suggested_title"])
        self.assertIn("Aymeric", out["updated_ai_notes"])

        ops_by_title = {op["title"]: op for op in out["persona_operations"]}
        self.assertIn("Profil — Identité", ops_by_title)
        self.assertTrue(ops_by_title["Profil — Identité"]["is_core"])
        self.assertEqual(ops_by_title["Profil — Identité"]["action"], "create")

        # Must REUSE existing facet in catalog via action='update'
        self.assertIn("Technique — Outils & Stack", ops_by_title)
        self.assertEqual(ops_by_title["Technique — Outils & Stack"]["action"], "update")
        self.assertEqual(
            ops_by_title["Technique — Outils & Stack"]["facet_id"], "existing-tech-1"
        )
        self.assertIn("Utilise Docker", ops_by_title["Technique — Outils & Stack"]["items"])

        self.assertIn("Préférences — À éviter", ops_by_title)
        self.assertFalse(ops_by_title["Préférences — À éviter"]["is_core"])

    async def test_03_openai_compatible_embeddings_routing_without_google_key(self) -> None:
        seen_dim_attempts: list[bool] = []

        def _oai_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"id": "nomic-embed-text"},
                            {"id": "qwen3:8b"},
                        ]
                    },
                )
            if path.endswith("/embeddings"):
                body = json.loads(request.content.decode("utf-8"))
                has_dim = "dimensions" in body
                seen_dim_attempts.append(has_dim)
                if has_dim:
                    # Simulate Ollama/llama.cpp rejecting `dimensions` parameter
                    return httpx.Response(
                        400, json={"error": {"message": "dimensions not supported"}}
                    )
                inputs = body["input"]
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": i, "embedding": [float(i + 1), 2.0, 3.0, 4.0]}
                            for i in range(len(inputs))
                        ],
                        "usage": {"prompt_tokens": 18, "total_tokens": 18},
                    },
                )
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(_oai_handler)
        orig_async_client = httpx.AsyncClient

        def _patched_oai_client(*args, **kwargs):
            kwargs["transport"] = mock_transport
            return orig_async_client(*args, **kwargs)

        cfg = OpenAICompatibleProviderConfig(
            id="ollama-test",
            display_name="Ollama Local",
            base_url="http://ollama.local:11434",
            engine_type="ollama",
            enabled=True,
        )
        dynamic_settings.update(
            DynamicSettingsUpdate(
                openai_compatible_providers=[cfg],
                embedding_models=[],
            )
        )

        with (
            patch.object(settings, "google_api_key", ""),
            patch(
                "ratatosk.providers.openai_compatible.provider.httpx.AsyncClient",
                side_effect=_patched_oai_client,
            ),
        ):
            provider.reload_providers()
            # 1. /settings/embedding-options lists Ollama embedding model + built-in fallback
            r_opts = await self.client.get(
                "/settings/embedding-options", headers=self.headers
            )
            self.assertEqual(r_opts.status_code, 200, r_opts.text)
            opts = r_opts.json()
            avail_ids = [m["id"] for m in opts["available_models"]]
            self.assertIn("ollama-test/nomic-embed-text", avail_ids)
            self.assertIn(LOCAL_EMBEDDING_MODEL_ID, avail_ids)

            # 2. embed_texts automatically routes to Ollama (with retry without `dimensions`)
            vecs, model_id = await embed_texts(
                ["Hello Ratatosk", "Bonjour monde"],
                user_id=self.user.id,
            )
            self.assertEqual(model_id, "ollama-test/nomic-embed-text")
            self.assertEqual(len(vecs), 2)
            self.assertEqual(seen_dim_attempts, [True, False])

            # 3. UsageLog recorded under provider='ollama-test' (NOT 'google'!)
            async with async_session_maker() as session:
                logs = (
                    await session.execute(
                        select(UsageLog).where(
                            UsageLog.user_id == self.user.id,
                            UsageLog.operation_type == "embedding",
                        )
                    )
                ).scalars().all()
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].provider, "ollama-test")
                self.assertEqual(logs[0].model, "ollama-test/nomic-embed-text")
                self.assertEqual(logs[0].input_tokens, 18)

    async def test_04_openai_compatible_structured_inspector_end_to_end_without_google(
        self,
    ) -> None:
        seen_formats: list[str | None] = []

        def _oai_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "qwen3-mini"}, {"id": "bge-small-embed"}]},
                )
            if path.endswith("/embeddings"):
                inputs = json.loads(request.content.decode("utf-8"))["input"]
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"index": i, "embedding": [0.5, 0.5, 0.5, 0.5]}
                            for i in range(len(inputs))
                        ],
                        "usage": {"prompt_tokens": 10},
                    },
                )
            if path.endswith("/chat/completions"):
                body = json.loads(request.content.decode("utf-8"))
                rf = (body.get("response_format") or {}).get("type")
                seen_formats.append(rf)
                if rf == "json_schema":
                    # Simulate server not supporting json_schema -> triggers cascade to json_object
                    return httpx.Response(
                        400, json={"error": {"message": "json_schema unsupported"}}
                    )
                reply_json = json.dumps(
                    {
                        "suggested_title": "Configuration serveur Ollama",
                        "updated_ai_notes": "L'utilisateur configure Ollama avec Qwen3.",
                        "persona_operations": [
                            {
                                "action": "create",
                                "facet_id": None,
                                "title": "Infra — Serveurs IA",
                                "is_core": False,
                                "items": ["Utilise Ollama sur son serveur local"],
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": f"<think>analyzing...</think>\n```json\n{reply_json}\n```",
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 45},
                    },
                )
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(_oai_handler)
        orig_async_client = httpx.AsyncClient

        def _patched_oai_client(*args, **kwargs):
            kwargs["transport"] = mock_transport
            return orig_async_client(*args, **kwargs)

        cfg = OpenAICompatibleProviderConfig(
            id="ollama-insp",
            display_name="Ollama Inspector",
            base_url="http://ollama-insp.local:11434",
            engine_type="ollama",
            enabled=True,
            input_price_per_1m=0.10,
            output_price_per_1m=0.20,
        )
        dynamic_settings.update(
            DynamicSettingsUpdate(
                openai_compatible_providers=[cfg],
                inspector_models=[],
                embedding_models=[],
            )
        )

        # Create real conversation + message
        t0 = datetime.now(UTC) - timedelta(seconds=30)
        async with async_session_maker() as session:
            conv = Conversation(
                user_id=self.user.id,
                title="New Conversation",
                title_auto=True,
                analyzed_at=t0,
            )
            session.add(conv)
            await session.flush()
            session.add(
                Message(
                    conversation_id=conv.id,
                    role="user",
                    model="ollama-insp/qwen3-mini",
                    content="Je configure Ollama sur mon serveur local pour faire tourner Qwen3.",
                    created_at=t0 + timedelta(seconds=5),
                )
            )
            await session.commit()
            conv_id = conv.id

        with (
            patch.object(settings, "google_api_key", ""),
            patch(
                "ratatosk.providers.openai_compatible.provider.httpx.AsyncClient",
                side_effect=_patched_oai_client,
            ),
        ):
            provider.reload_providers()
            r_opts = await self.client.get(
                "/settings/inspector-options", headers=self.headers
            )
            self.assertEqual(r_opts.status_code, 200)
            avail_ids = [m["id"] for m in r_opts.json()["available_models"]]
            self.assertIn("ollama-insp/qwen3-mini", avail_ids)
            self.assertIn(LOCAL_INSPECTOR_MODEL_ID, avail_ids)

            res = await inspect_conversation_by_id(conv_id, user_id=self.user.id)
            self.assertEqual(res["status"], "inspected")
            self.assertEqual(res["title"], "Configuration serveur Ollama")
            self.assertEqual(res["model"], "ollama-insp/qwen3-mini")
            self.assertEqual(res["persona_changes"]["created"], 1)
            self.assertEqual(seen_formats, ["json_schema", "json_object"])

            async with async_session_maker() as session:
                logs = (
                    await session.execute(
                        select(UsageLog).where(
                            UsageLog.user_id == self.user.id,
                            UsageLog.operation_type == "inspect_worker",
                        )
                    )
                ).scalars().all()
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].provider, "ollama-insp")
                self.assertEqual(logs[0].model, "ollama-insp/qwen3-mini")

    async def test_05_offline_zero_provider_automatic_fallback_for_embeddings_and_inspector(
        self,
    ) -> None:
        dynamic_settings.update(
            DynamicSettingsUpdate(
                openai_compatible_providers=[],
                inspector_models=[],
                embedding_models=[],
            )
        )

        t0 = datetime.now(UTC) - timedelta(seconds=30)
        async with async_session_maker() as session:
            conv = Conversation(
                user_id=self.user.id,
                title="New Conversation",
                title_auto=True,
                analyzed_at=t0,
            )
            session.add(conv)
            await session.flush()
            session.add(
                Message(
                    conversation_id=conv.id,
                    role="user",
                    model="anthropic/claude-sonnet",
                    content="Salut ! Je m'appelle Clara et je préfère Rust pour les systèmes embarqués.",
                    created_at=t0 + timedelta(seconds=5),
                )
            )
            await session.commit()
            conv_id = conv.id

        with (
            patch.object(settings, "google_api_key", ""),
            patch.object(settings, "openai_compatible_base_url", ""),
        ):
            provider.reload_providers()

            # 1. Embeddings fall back seamlessly to ratatosk/local-embed-v1
            vecs, emb_model = await embed_texts(["Systèmes embarqués en Rust"], user_id=self.user.id)
            self.assertEqual(emb_model, LOCAL_EMBEDDING_MODEL_ID)
            self.assertEqual(len(vecs), 1)
            self.assertEqual(len(vecs[0]), 768)

            # 2. Conversation inspector falls back seamlessly to ratatosk/local-inspector-v1
            res = await inspect_conversation_by_id(conv_id, user_id=self.user.id)
            self.assertEqual(res["status"], "inspected")
            self.assertEqual(res["model"], LOCAL_INSPECTOR_MODEL_ID)
            self.assertNotEqual(res["title"], "New Conversation")
            self.assertGreaterEqual(res["persona_changes"]["created"], 1)

            async with async_session_maker() as session:
                facets = (
                    await session.execute(
                        select(Persona).where(Persona.user_id == self.user.id)
                    )
                ).scalars().all()
                self.assertTrue(any(f.embedding_model == LOCAL_EMBEDDING_MODEL_ID for f in facets))


if __name__ == "__main__":
    unittest.main()
