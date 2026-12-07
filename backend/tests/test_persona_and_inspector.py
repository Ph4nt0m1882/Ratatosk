import json
import unittest
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from ratatosk.app import app
from ratatosk.core.dynamic_settings import DynamicSettingsUpdate, dynamic_settings
from ratatosk.core.idle_worker import idle_worker
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import (
    Attachment,
    Conversation,
    Message,
    MessageAttachment,
    Persona,
    User,
)
from ratatosk.db.session import async_session_maker, engine
from ratatosk.db.usage import record_usage_log
from ratatosk.providers.embeddings import normalize_vector
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.inspector import (
    CONVERSATION_INSPECT_TASK,
    ConversationInspectionOutput,
    PersonaOperation,
    enqueue_conversation_inspection,
    get_default_cheapest_inspector_models,
    inspect_conversation_by_id,
    inspection_queue,
    process_next_conversation_inspection,
    resolve_inspector_model_candidates,
)
from ratatosk.providers.instant_context import (
    InstantContext,
    build_instant_context_block,
)
from ratatosk.providers.persona_context import build_persona_context_block
from ratatosk.tools import ToolContext, builtin_registry


def _fake_topic_vector(text: str) -> list[float]:
    """Deterministic 4D topic embedding for unit testing semantic search & deduplication."""
    t = text.casefold()
    # Axis 0: Cinema / movies | Axis 1: Dev / coding | Axis 2: Cooking / food | Axis 3: Baseline
    v0 = 1.0 if any(k in t for k in ("ciné", "cinema", "film", "movie", "acteur", "dune")) else 0.02
    v1 = 1.0 if any(k in t for k in ("dev", "code", "rust", "python", "nixos", "stack")) else 0.02
    v2 = 1.0 if any(k in t for k in ("cuisine", "allerg", "arachide", "recette", "plat")) else 0.02
    # Distinguish "films détestés" slightly from "films préférés" (< 0.90) while keeping "films adorés" >= 0.99
    v3 = 0.65 if "détest" in t else 0.05
    return normalize_vector([v0, v1, v2, v3])


async def _fake_embed_fn(texts: Sequence[str]) -> tuple[list[list[float]], str]:
    return ([_fake_topic_vector(t) for t in texts], "gemini-embedding-2")


class TestPersonaAndInspectorSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        inspection_queue.clear()
        self.alice = User(username="__ut_persona_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_persona_bob__", is_active=True, is_admin=False)

        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_persona_alice__", "__ut_persona_bob__"])
                )
            )
            session.add_all([self.alice, self.bob])
            await session.commit()
            await session.refresh(self.alice)
            await session.refresh(self.bob)

        self.alice_token = create_access_token(self.alice.id)
        self.bob_token = create_access_token(self.bob.id)

    async def asyncTearDown(self) -> None:
        inspection_queue.clear()
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_persona_alice__", "__ut_persona_bob__"])
                )
            )
            await session.commit()
        await engine.dispose()

    async def test_01_core_always_injected_and_semantic_facets_filtered_by_vector(
        self,
    ) -> None:
        async with async_session_maker() as session:
            session.add_all(
                [
                    Persona(
                        user_id=self.alice.id,
                        title="Identité & Ton",
                        items=["S'appelle Alice", "Préfère un ton direct et concis"],
                        is_core=True,
                        embedding=None,
                    ),
                    Persona(
                        user_id=self.alice.id,
                        title="Cinéma — Films préférés",
                        items=["Dune: Part Two", "Blade Runner 2049"],
                        is_core=False,
                        embedding=_fake_topic_vector("Cinéma — Films préférés"),
                        embedding_model="gemini-embedding-2",
                    ),
                    Persona(
                        user_id=self.alice.id,
                        title="Cinéma — Films détestés",
                        items=["Comédies musicales trop longues"],
                        is_core=False,
                        embedding=_fake_topic_vector("Cinéma — Films détestés"),
                        embedding_model="gemini-embedding-2",
                    ),
                    Persona(
                        user_id=self.alice.id,
                        title="Dev — Stack & Outils",
                        items=["Utilise NixOS, Python 3.14 et Flutter"],
                        is_core=False,
                        embedding=_fake_topic_vector("Dev — Stack & Outils"),
                        embedding_model="gemini-embedding-2",
                    ),
                ]
            )
            await session.commit()

        movie_block = await build_persona_context_block(
            self.alice.id,
            "Quel film aller voir au cinéma ce soir ?",
            embed_fn=_fake_embed_fn,
        )
        self.assertIn("<user_persona>", movie_block)
        self.assertIn("[Identité & Ton]", movie_block)
        self.assertIn("Dune: Part Two", movie_block)
        self.assertIn("[Cinéma — Films détestés]", movie_block)
        self.assertNotIn("[Dev — Stack & Outils]", movie_block)

        # Verify prompt prefix cache order: System prompts -> Persona -> Conversation -> Instant
        instant_str = await build_instant_context_block(
            InstantContext(local_datetime="2026-11-20T20:45:12+01:00", timezone="Europe/Paris")
        )
        gp = object.__new__(GoogleProvider)
        _, final_sys = gp._adapt_context_for_google(
            {
                "System prompts": "# SYSTEM BASE",
                "persona_context": movie_block,
                "history": [],
                "conversation title": "Soirée ciné",
                "AI notes": "Cherche une séance SF.",
                "instant_context": instant_str,
            },
            [{"role": "user", "content": "Quel film aller voir au cinéma ce soir ?"}],
        )
        assert final_sys is not None
        idx_sys = final_sys.index("# SYSTEM BASE")
        idx_persona = final_sys.index("<user_persona>")
        idx_conv = final_sys.index("<conversation_context>")
        idx_inst = final_sys.index("<instant_context>")
        self.assertLess(idx_sys, idx_persona)
        self.assertLess(idx_persona, idx_conv)
        self.assertLess(idx_conv, idx_inst)

    async def test_02_single_pass_inspect_vector_catalog_and_anti_duplicate_merge(
        self,
    ) -> None:
        t0 = datetime(2026, 11, 20, 18, 0, 0, tzinfo=UTC)
        async with async_session_maker() as session:
            existing_cinema = Persona(
                user_id=self.alice.id,
                title="Cinéma — Films préférés",
                items=["Arrival"],
                is_core=False,
                embedding=_fake_topic_vector("Cinéma — Films préférés"),
                embedding_model="gemini-embedding-2",
            )
            existing_dev = Persona(
                user_id=self.alice.id,
                title="Dev — Stack & Outils",
                items=["Neovim"],
                is_core=False,
                embedding=_fake_topic_vector("Dev — Stack & Outils"),
                embedding_model="gemini-embedding-2",
            )
            conv = Conversation(
                user_id=self.alice.id,
                title="New Conversation",
                title_auto=True,
                analyzed_at=t0,
            )
            session.add_all([existing_cinema, existing_dev, conv])
            await session.commit()
            await session.refresh(existing_cinema)
            await session.refresh(conv)

            m1 = Message(
                conversation_id=conv.id,
                role="user",
                model="gemini-4-carbon",
                content="J'adore Dune au cinéma, et au fait je suis allergique aux arachides.",
                created_at=t0 + timedelta(seconds=10),
            )
            session.add(m1)
            await session.commit()

        captured_catalog_titles: list[str] = []

        async def mock_llm(_sys: str, payload_json: str) -> ConversationInspectionOutput:
            payload = json.loads(payload_json)
            captured_catalog_titles.extend(
                entry["title"] for entry in payload["existing_persona_catalog"]
            )
            # Deliberately request 'create' with near-duplicate title "Cinéma — Films adorés"
            # to verify the >= 0.90 vector guard merges into "Cinéma — Films préférés"!
            return ConversationInspectionOutput(
                suggested_title="Goûts cinéma & allergies",
                updated_ai_notes="Alice partage ses films SF favoris et son allergie aux arachides.",
                persona_operations=[
                    PersonaOperation(
                        action="create",
                        title="Cinéma — Films adorés",
                        is_core=False,
                        items=["Dune"],
                    ),
                    PersonaOperation(
                        action="create",
                        title="Cuisine — Allergies",
                        is_core=False,
                        items=["Allergique aux arachides"],
                    ),
                ],
            )

        res = await inspect_conversation_by_id(
            conv.id,
            llm_runner=mock_llm,
            embed_fn=_fake_embed_fn,
        )
        self.assertEqual(res["status"], "inspected")
        self.assertEqual(res["title"], "Goûts cinéma & allergies")
        self.assertIn("Cinéma — Films préférés", captured_catalog_titles)
        # Near-duplicate merged (updated=1) + genuinely new facet created (created=1)
        self.assertEqual(res["persona_changes"], {"created": 1, "updated": 1, "deleted": 0})

        # Second call immediately after must be up_to_date without invoking LLM
        res_repeat = await inspect_conversation_by_id(
            conv.id,
            llm_runner=mock_llm,
            embed_fn=_fake_embed_fn,
        )
        self.assertEqual(res_repeat["status"], "up_to_date")

        async with async_session_maker() as session:
            facets = (
                await session.execute(
                    select(Persona).where(Persona.user_id == self.alice.id)
                )
            ).scalars().all()
            by_title = {f.title: f for f in facets}
            self.assertIn("Cinéma — Films préférés", by_title)
            self.assertNotIn("Cinéma — Films adorés", by_title)
            self.assertEqual(
                by_title["Cinéma — Films préférés"].items,
                ["Arrival", "Dune"],
            )
            self.assertEqual(
                by_title["Cuisine — Allergies"].items,
                ["Allergique aux arachides"],
            )

    async def test_03_builtin_tool_strictly_scoped_to_active_conversation(self) -> None:
        # 1. Tool schema must expose NO conversation_id parameter
        spec = builtin_registry.get("inspect_conversation")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.parameters_schema.get("properties"), {})

        # 2. Even if extra args are passed to execute(), it rejects them or never touches another conversation
        async with async_session_maker() as session:
            other_conv = Conversation(
                user_id=self.alice.id,
                title="Other Untouched Conv",
                title_auto=True,
            )
            session.add(other_conv)
            await session.commit()
            await session.refresh(other_conv)

        # Calling on Turn 1 with ctx.conversation_id=None creates a brand-new active conversation
        ctx = ToolContext(
            user_id=self.alice.id,
            conversation_id=None,
            is_admin=False,
            pending_messages=[
                {"role": "user", "content": "Retiens que je m'appelle Alice."}
            ],
        )

        # Patch inspect_conversation_by_id via server module to avoid real network call
        import ratatosk.tools.server as server_tools

        orig_fn = server_tools.inspect_conversation_by_id
        inspected_targets: list[str] = []

        async def stub_inspect(cid: str, **kwargs):
            inspected_targets.append(cid)
            return {
                "status": "inspected",
                "conversation_id": cid,
                "extra_count": len(kwargs.get("extra_messages") or []),
            }

        server_tools.inspect_conversation_by_id = stub_inspect
        try:
            exec_res = await builtin_registry.execute("inspect_conversation", {}, ctx)
        finally:
            server_tools.inspect_conversation_by_id = orig_fn

        self.assertIsNotNone(ctx.conversation_id)
        self.assertNotEqual(ctx.conversation_id, other_conv.id)
        self.assertEqual(inspected_targets, [ctx.conversation_id])
        self.assertEqual(exec_res.output["status"], "inspected")
        self.assertEqual(exec_res.output["extra_count"], 1)

    async def test_04_idle_worker_fifo_drains_one_by_one(self) -> None:
        t0 = datetime(2026, 11, 20, 19, 0, 0, tzinfo=UTC)
        conv_ids: list[str] = []
        async with async_session_maker() as session:
            for idx in range(3):
                c = Conversation(
                    user_id=self.alice.id,
                    title=f"Conv {idx}",
                    title_auto=False,
                    analyzed_at=t0,
                )
                session.add(c)
                await session.flush()
                conv_ids.append(c.id)
                session.add(
                    Message(
                        conversation_id=c.id,
                        role="user",
                        model="gemini-4-hydrogen",
                        content=f"Message dans conv {idx}",
                        created_at=t0 + timedelta(seconds=5 + idx),
                    )
                )
            await session.commit()

        # Enqueue with duplicate conv_ids[0] -> must preserve strict FIFO [0, 1, 2]
        enqueue_conversation_inspection(conv_ids[0])
        enqueue_conversation_inspection(conv_ids[1])
        enqueue_conversation_inspection(conv_ids[0])
        enqueue_conversation_inspection(conv_ids[2])
        self.assertEqual(inspection_queue.pending_count(), 3)

        processed_order: list[str] = []

        async def fast_llm(_sys: str, payload_json: str) -> ConversationInspectionOutput:
            p = json.loads(payload_json)
            return ConversationInspectionOutput(
                suggested_title=None,
                updated_ai_notes=f"Notes for {p['conversation_title']}",
                persona_operations=[],
            )

        for expected_cid in conv_ids:
            out = await process_next_conversation_inspection(
                llm_runner=fast_llm,
                embed_fn=_fake_embed_fn,
            )
            self.assertEqual(out["status"], "inspected")
            processed_order.append(out["conversation_id"])

        self.assertEqual(processed_order, conv_ids)
        for cid in conv_ids:
            self.assertNotIn(cid, inspection_queue._queued)
            again = await inspect_conversation_by_id(
                cid, llm_runner=fast_llm, embed_fn=_fake_embed_fn
            )
            self.assertEqual(again["status"], "up_to_date")
        self.assertIn(CONVERSATION_INSPECT_TASK, idle_worker._tasks)

    async def test_05_persona_crud_endpoints_and_user_isolation(self) -> None:
        transport = ASGITransport(app=app)
        alice_headers = {"Authorization": f"Bearer {self.alice_token}"}
        bob_headers = {"Authorization": f"Bearer {self.bob_token}"}

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            create_resp = await client.post(
                "/db/persona",
                headers=alice_headers,
                json={
                    "title": "Profil Principal",
                    "items": ["Développeuse backend", "Basée à Lyon"],
                    "is_core": True,
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            created = create_resp.json()
            facet_id = created["id"]
            self.assertTrue(created["is_core"])

            list_resp = await client.get("/db/persona/list", headers=alice_headers)
            self.assertEqual(list_resp.status_code, 200)
            self.assertEqual(len(list_resp.json()), 1)

            # Bob cannot modify or delete Alice's persona facet
            bob_patch = await client.patch(
                "/db/persona",
                params={"persona_id": facet_id},
                headers=bob_headers,
                json={"items": ["Hacked"]},
            )
            self.assertEqual(bob_patch.status_code, 403)

            alice_patch = await client.patch(
                "/db/persona",
                params={"persona_id": facet_id},
                headers=alice_headers,
                json={"items": ["Développeuse fullstack", "Basée à Lyon"]},
            )
            self.assertEqual(alice_patch.status_code, 200)
            self.assertEqual(
                alice_patch.json()["items"],
                ["Développeuse fullstack", "Basée à Lyon"],
            )

            del_resp = await client.delete(
                "/db/persona",
                params={"persona_id": facet_id},
                headers=alice_headers,
            )
            self.assertEqual(del_resp.status_code, 200)

            list_after = await client.get("/db/persona/list", headers=alice_headers)
            self.assertEqual(list_after.json(), [])

    async def test_06_cheapest_paid_inspector_models_and_admin_override(self) -> None:
        orig_models = dynamic_settings.inspector_models
        try:
            dynamic_settings.update(DynamicSettingsUpdate(inspector_models=[]))
            defaults = get_default_cheapest_inspector_models(limit=3)
            self.assertEqual(len(defaults), 3)
            from ratatosk.providers.inspector import list_eligible_inspector_models

            by_id = {m["id"]: m for m in list_eligible_inspector_models()}
            default_costs = [
                (by_id[m_id]["input_price_per_1m"] or 0.0)
                + (by_id[m_id]["output_price_per_1m"] or 0.0)
                for m_id in defaults
            ]
            # Every default model must be non-free (> 0) and ordered cheapest-first
            self.assertTrue(all(c > 0.0 for c in default_costs))
            self.assertEqual(default_costs, sorted(default_costs))

            # Admin overrides with 3 custom models
            custom_3 = ["gemini-3.5-flash-lite", "gemma-4-31b-it", "gemini-4-hydrogen"]
            dynamic_settings.update(DynamicSettingsUpdate(inspector_models=custom_3))
            resolved = resolve_inspector_model_candidates()
            self.assertEqual(resolved[:3], custom_3)
        finally:
            dynamic_settings.update(DynamicSettingsUpdate(inspector_models=orig_models))

    async def test_07_usage_logs_conversation_attachment_costs_and_survival_on_delete(
        self,
    ) -> None:
        orig_currency = dynamic_settings.currency
        dynamic_settings.update(DynamicSettingsUpdate(currency="USD"))
        try:
            async with async_session_maker() as session:
                conv = Conversation(
                    user_id=self.alice.id,
                    title="Cost Tracked Conv",
                    title_auto=False,
                )
                att = Attachment(
                    user_id=self.alice.id,
                    source="delegation:gemini-nano-banana-2.1",
                    mime_type="image/png",
                    file_size=1024,
                    is_generated=True,
                )
                session.add_all([conv, att])
                await session.flush()

                msg = Message(
                    conversation_id=conv.id,
                    role="assistant",
                    model="gemini-4-carbon",
                    content="![img](attachment://" + att.id + ")",
                    token_count=500,
                    cost=0.015,
                )
                session.add(msg)
                await session.flush()
                session.add(
                    MessageAttachment(
                        message_id=msg.id,
                        attachment_id=att.id,
                        filename="banana.png",
                    )
                )
                await session.commit()
                conv_id, att_id, msg_id = conv.id, att.id, msg.id

            await record_usage_log(
                user_id=self.alice.id,
                conversation_id=conv_id,
                message_id=msg_id,
                provider="google",
                model="gemini-4-carbon",
                operation_type="chat",
                input_tokens=1000,
                output_tokens=500,
                cost_usd=0.0070,
            )
            await record_usage_log(
                user_id=self.alice.id,
                conversation_id=conv_id,
                message_id=msg_id,
                attachment_id=att_id,
                provider="google",
                model="gemini-nano-banana-2.1",
                operation_type="image_gen",
                input_tokens=50,
                output_tokens=1290,
                cost_usd=0.00975,
            )
            await record_usage_log(
                user_id=self.alice.id,
                conversation_id=conv_id,
                provider="google",
                model="gemini-3.1-flash-lite",
                operation_type="inspect_worker",
                input_tokens=400,
                output_tokens=120,
                cost_usd=0.00028,
            )

            transport = ASGITransport(app=app)
            alice_headers = {"Authorization": f"Bearer {self.alice_token}"}
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                mgr_resp = await client.get(
                    "/db/conversations/manager",
                    params={"conversation_id": conv_id},
                    headers=alice_headers,
                )
                self.assertEqual(mgr_resp.status_code, 200)
                mgr = mgr_resp.json()
                self.assertAlmostEqual(mgr["total_cost"], 0.01703, places=6)
                self.assertAlmostEqual(mgr["cost_breakdown"]["image_gen"], 0.00975, places=6)
                self.assertAlmostEqual(
                    mgr["cost_breakdown"]["inspect_worker"], 0.00028, places=6
                )

                msgs_resp = await client.get(
                    "/db/conversations/messages",
                    params={"conversation_id": conv_id},
                    headers=alice_headers,
                )
                self.assertEqual(msgs_resp.status_code, 200)
                loaded_att = msgs_resp.json()[0]["attachments"][0]
                self.assertAlmostEqual(loaded_att["cost"], 0.00975, places=6)

                # Delete conversation -> user's lifetime spend in /db/usage/summary MUST survive!
                del_conv = await client.delete(
                    "/db/conversations",
                    params={"conversation_id": conv_id},
                    headers=alice_headers,
                )
                self.assertEqual(del_conv.status_code, 200)

                summary_resp = await client.get(
                    "/db/usage/summary", headers=alice_headers
                )
                self.assertEqual(summary_resp.status_code, 200)
                summary = summary_resp.json()
                self.assertAlmostEqual(summary["total_cost"], 0.01703, places=6)
                self.assertEqual(summary["by_operation"]["image_gen"]["count"], 1)
        finally:
            dynamic_settings.update(DynamicSettingsUpdate(currency=orig_currency))


if __name__ == "__main__":
    unittest.main()
