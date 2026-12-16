import io
import json
import tempfile
import unittest
import zipfile
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from ratatosk.app import app
from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import OpenAICompatibleProviderConfig
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import (
    AccessPolicy,
    Conversation,
    Document,
    DocumentChunk,
    UsageLog,
    User,
)
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.file_manager import FileStorageManager
from ratatosk.providers import provider
from ratatosk.providers.embeddings import normalize_vector
from ratatosk.providers.openai_compatible import OpenAICompatibleProvider
from ratatosk.providers.rag import chunk_document_text, extract_document_text
from ratatosk.providers.schemas import SourcesEvent


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    p_xml = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


async def _deterministic_embed(
    texts: Sequence[str], **_kwargs: Any
) -> tuple[list[list[float]], str]:
    """Deterministic 4-dim semantic mock: [chauffage, cuisine, reseau, jardin]."""
    vectors: list[list[float]] = []
    for raw in texts:
        low = raw.lower()
        v = [
            1.0 if any(w in low for w in ("chauffage", "thermostat", "radiateur", "chaudière")) else 0.05,
            1.0 if any(w in low for w in ("crêpe", "recette", "farine", "cuisine")) else 0.05,
            1.0 if any(w in low for w in ("wifi", "box", "routeur", "réseau")) else 0.05,
            1.0 if any(w in low for w in ("jardin", "tomate", "arrosage", "potager")) else 0.05,
        ]
        vectors.append(normalize_vector(v))
    return vectors, "mock-embed-v1"


class TestRAGDocumentsSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._app_dir_patch = patch.object(settings, "app_dir", Path(self._tmp.name))
        self._app_dir_patch.start()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.alice = User(username="__ut_rag_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_rag_bob__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_rag_admin__", is_active=True, is_admin=True)

        async with async_session_maker() as session:
            await session.execute(
                delete(Document).where(Document.filename.like("__ut_rag_%"))
            )
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name == "__ut_rag_pol__")
            )
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_rag_alice__", "__ut_rag_bob__", "__ut_rag_admin__"]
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
                delete(Document).where(
                    Document.user_id.in_(uids) | Document.filename.like("__ut_rag_%")
                )
            )
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id.in_(uids))
            )
            await session.execute(
                delete(Conversation).where(Conversation.user_id.in_(uids))
            )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name == "__ut_rag_pol__")
            )
            await session.commit()
        await engine.dispose()
        self._app_dir_patch.stop()
        self._tmp.cleanup()

    def test_01_text_extraction_markdown_html_docx_and_binary_rejection(self) -> None:
        md = extract_document_text(b"# Guide\n\nBonjour Ratatosk.", "guide.md")
        self.assertIn("Bonjour Ratatosk.", md)

        html_raw = (
            b"<html><head><style>body{color:red}</style><script>alert(1)</script></head>"
            b"<body><h1>Maison</h1><p>Le thermostat est dans le salon.</p></body></html>"
        )
        html_txt = extract_document_text(html_raw, "page.html", "text/html")
        self.assertIn("Le thermostat est dans le salon.", html_txt)
        self.assertNotIn("alert(1)", html_txt)
        self.assertNotIn("color:red", html_txt)

        docx_bytes = _make_docx_bytes(
            ["Procédure Wi-Fi", "Le mot de passe du routeur est inscrit sous la box."]
        )
        docx_txt = extract_document_text(docx_bytes, "wifi.docx")
        self.assertIn("Procédure Wi-Fi", docx_txt)
        self.assertIn("sous la box", docx_txt)

        with self.assertRaises(ValueError):
            extract_document_text(b"", "empty.txt")
        with self.assertRaises(ValueError):
            extract_document_text(b"\x89PNG\r\n\x1a\n\x00\x00", "pic.png", "image/png")
        with self.assertRaises(ValueError):
            extract_document_text(b"ELF\x00\x01\x02\x00binary", "prog.bin")

    def test_02_overlapping_boundary_aware_chunking_with_headings(self) -> None:
        doc_text = (
            "# Chauffage\n\n"
            + ("Pour régler le thermostat du salon, tourner la molette vers 20 degrés. " * 6)
            + "\n\n## Wi-Fi Maison\n\n"
            + ("Le routeur principal se trouve dans le bureau près de la prise fibre. " * 6)
        )
        slices = chunk_document_text(doc_text, chunk_size=220, overlap=45)
        self.assertGreaterEqual(len(slices), 3)
        self.assertEqual(slices[0].index, 0)
        self.assertEqual(slices[0].section, "Chauffage")
        self.assertTrue(any(s.section == "Wi-Fi Maison" for s in slices))
        # Consecutive chunks overlap smoothly (char_start < previous char_end)
        self.assertLess(slices[1].char_start, slices[0].char_end)

    async def test_03_crud_upload_text_download_reindex_delete_cascade_and_isolation(
        self,
    ) -> None:
        with patch("ratatosk.providers.rag.embed_texts", side_effect=_deterministic_embed):
            # 1. Non-admin cannot upload a shared global document
            r_forbid = await self.client.post(
                "/db/documents/upload",
                headers=self.alice_headers,
                data={"is_global": "true"},
                files={"file": ("__ut_rag_global.md", b"# Maison\nChauffage salon.", "text/markdown")},
            )
            self.assertEqual(r_forbid.status_code, 403)

            # 2. Admin uploads global document; Alice ingests private document
            shared_content = (
                b"# Manuel Maison\n\n## Chauffage\n"
                b"Le thermostat du salon est programme a 20 degres en hiver.\n"
            )
            r_glob = await self.client.post(
                "/db/documents/upload",
                headers=self.admin_headers,
                data={"is_global": "true"},
                files={"file": ("__ut_rag_maison.md", shared_content, "text/markdown")},
            )
            self.assertEqual(r_glob.status_code, 200, r_glob.text)
            glob_doc = r_glob.json()
            self.assertTrue(glob_doc["is_global"])
            self.assertGreaterEqual(glob_doc["chunk_count"], 1)

            alice_text = (
                "# Recettes\n\n"
                + ("Pour de bonnes crêpes, mélanger farine, oeufs, lait et beurre fondu. " * 12)
            )
            r_alice = await self.client.post(
                "/db/documents/text",
                headers=self.alice_headers,
                json={
                    "filename": "__ut_rag_crepes.md",
                    "content": alice_text,
                    "is_global": False,
                    "chunk_size": 500,
                    "chunk_overlap": 80,
                },
            )
            self.assertEqual(r_alice.status_code, 200, r_alice.text)
            alice_doc = r_alice.json()
            self.assertFalse(alice_doc["is_global"])
            self.assertGreaterEqual(alice_doc["chunk_count"], 2)

            # 3. Listing & privacy isolation: Bob sees global doc, NOT Alice's private doc
            r_bob_list = await self.client.get(
                "/db/documents/list", headers=self.bob_headers
            )
            bob_ids = {d["id"] for d in r_bob_list.json()}
            self.assertIn(glob_doc["id"], bob_ids)
            self.assertNotIn(alice_doc["id"], bob_ids)

            r_bob_get = await self.client.get(
                "/db/documents",
                params={"document_id": alice_doc["id"]},
                headers=self.bob_headers,
            )
            self.assertEqual(r_bob_get.status_code, 403)

            # 4. Alice gets detail with chunks & downloads original bytes
            r_det = await self.client.get(
                "/db/documents",
                params={"document_id": alice_doc["id"], "include_chunks": "true"},
                headers=self.alice_headers,
            )
            self.assertEqual(r_det.status_code, 200)
            self.assertEqual(len(r_det.json()["chunks"]), alice_doc["chunk_count"])
            self.assertEqual(r_det.json()["embedding_model"], "mock-embed-v1")

            r_dl = await self.client.get(
                "/db/documents/download",
                params={"document_id": glob_doc["id"]},
                headers=self.alice_headers,
            )
            self.assertEqual(r_dl.status_code, 200)
            self.assertEqual(r_dl.content, shared_content)

            # 5. Reindex Alice's doc with smaller chunk_size -> more chunks persisted
            r_reidx = await self.client.post(
                "/db/documents/reindex",
                params={
                    "document_id": alice_doc["id"],
                    "chunk_size": 200,
                    "chunk_overlap": 40,
                },
                headers=self.alice_headers,
            )
            self.assertEqual(r_reidx.status_code, 200, r_reidx.text)
            self.assertGreater(r_reidx.json()["chunk_count"], alice_doc["chunk_count"])

            # 6. Deduplicated disk safety + cascade delete on DocumentChunk
            r_dup = await self.client.post(
                "/db/documents/upload",
                headers=self.bob_headers,
                data={"is_global": "false"},
                files={"file": ("__ut_rag_maison_bob.md", shared_content, "text/markdown")},
            )
            self.assertEqual(r_dup.status_code, 200)
            bob_dup_id = r_dup.json()["id"]

            async with async_session_maker() as session:
                glob_row = await session.get(Document, glob_doc["id"])
                stored_path = glob_row.file_path

            # Delete Bob's copy -> shared blob must still exist for global doc!
            r_del_bob = await self.client.delete(
                "/db/documents",
                params={"document_id": bob_dup_id},
                headers=self.bob_headers,
            )
            self.assertEqual(r_del_bob.status_code, 200)
            self.assertTrue(FileStorageManager().path_exists(stored_path))

            # Delete global doc as admin -> blob removed & chunks cascaded
            r_del_glob = await self.client.delete(
                "/db/documents",
                params={"document_id": glob_doc["id"]},
                headers=self.admin_headers,
            )
            self.assertEqual(r_del_glob.status_code, 200)
            self.assertFalse(FileStorageManager().path_exists(stored_path))

            async with async_session_maker() as session:
                orphan_chunks = (
                    await session.execute(
                        select(DocumentChunk).where(
                            DocumentChunk.document_id == glob_doc["id"]
                        )
                    )
                ).scalars().all()
            self.assertEqual(orphan_chunks, [])

    async def test_04_semantic_search_scopes_and_policy_enforcement(self) -> None:
        with patch("ratatosk.providers.rag.embed_texts", side_effect=_deterministic_embed):
            await self.client.post(
                "/db/documents/text",
                headers=self.admin_headers,
                json={
                    "filename": "__ut_rag_global_chauffage.md",
                    "content": "# Chauffage\nLe thermostat central règle tous les radiateurs.",
                    "is_global": True,
                },
            )
            await self.client.post(
                "/db/documents/text",
                headers=self.alice_headers,
                json={
                    "filename": "__ut_rag_alice_cuisine.md",
                    "content": "# Cuisine\nRecette secrète des crêpes à la farine de sarrasin.",
                    "is_global": False,
                },
            )
            await self.client.post(
                "/db/documents/text",
                headers=self.bob_headers,
                json={
                    "filename": "__ut_rag_bob_jardin.md",
                    "content": "# Jardin\nArrosage automatique du potager de tomates à 20h.",
                    "is_global": False,
                },
            )

            # Alice searches 'all' for chauffage -> finds global doc
            r_s1 = await self.client.post(
                "/db/documents/search",
                headers=self.alice_headers,
                json={"query": "Comment régler le thermostat du chauffage ?", "scope": "all"},
            )
            self.assertEqual(r_s1.status_code, 200)
            self.assertEqual(r_s1.json()["results"][0]["filename"], "__ut_rag_global_chauffage.md")

            # Alice searches 'private' for crêpes -> finds her own doc
            r_s2 = await self.client.post(
                "/db/documents/search",
                headers=self.alice_headers,
                json={"query": "Recette crêpes farine", "scope": "private"},
            )
            self.assertEqual(r_s2.json()["results"][0]["filename"], "__ut_rag_alice_cuisine.md")

            # Alice searches for Bob's private jardin -> must NOT match Bob's doc
            r_s3 = await self.client.post(
                "/db/documents/search",
                headers=self.alice_headers,
                json={"query": "arrosage potager tomates jardin", "scope": "all", "min_score": 0.6},
            )
            self.assertEqual(r_s3.json()["count"], 0)

            # Policy enforcement: disable upload_documents -> upload blocked (403), search still allowed (200)
            r_pol = await self.client.post(
                "/db/policies",
                headers=self.admin_headers,
                json={
                    "name": "__ut_rag_pol__",
                    "rules": {"capabilities.upload_documents": False},
                },
            )
            pol_id = r_pol.json()["id"]
            await self.client.put(
                "/db/policies/assign",
                headers=self.admin_headers,
                json={"user_id": self.alice.id, "policy_id": pol_id},
            )

            r_up_403 = await self.client.post(
                "/db/documents/text",
                headers=self.alice_headers,
                json={"filename": "__ut_rag_denied.md", "content": "Nope"},
            )
            self.assertEqual(r_up_403.status_code, 403)

            r_search_ok = await self.client.post(
                "/db/documents/search",
                headers=self.alice_headers,
                json={"query": "thermostat chauffage"},
            )
            self.assertEqual(r_search_ok.status_code, 200)

            # Disable use_rag via user override -> search blocked (403)
            await self.client.put(
                "/db/policies/assign",
                headers=self.admin_headers,
                json={
                    "user_id": self.alice.id,
                    "policy_overrides": {"capabilities.use_rag": False},
                },
            )
            r_search_403 = await self.client.post(
                "/db/documents/search",
                headers=self.alice_headers,
                json={"query": "thermostat chauffage"},
            )
            self.assertEqual(r_search_403.status_code, 403)

    async def test_05_end_to_end_rag_injection_and_document_sources_in_both_providers(
        self,
    ) -> None:
        with (
            patch("ratatosk.providers.rag.embed_texts", side_effect=_deterministic_embed),
            patch("ratatosk.providers.provider.embed_texts", side_effect=_deterministic_embed),
        ):
            r_doc = await self.client.post(
                "/db/documents/text",
                headers=self.admin_headers,
                json={
                    "filename": "__ut_rag_manuel_wifi.md",
                    "content": "# Réseau Wi-Fi\nLa clé Wi-Fi de la box familiale est Yggdrasil-2026.",
                    "is_global": True,
                },
            )
            self.assertEqual(r_doc.status_code, 200)
            wifi_doc_id = r_doc.json()["id"]

            # 1. OpenAICompatibleProvider injects <knowledge_base> + yields SourcesEvent(kind='document')
            captured_oai_msgs: list[list[dict[str, Any]]] = []

            def _oai_handler(request: httpx.Request) -> httpx.Response:
                if request.url.path == "/v1/models":
                    return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
                req_json = json.loads(request.content.decode("utf-8"))
                captured_oai_msgs.append(req_json["messages"])
                body = (
                    'data: {"model":"qwen2.5:7b","choices":[{"index":0,"delta":{"content":"La clé est Yggdrasil-2026."}}]}\n\n'
                    "data: [DONE]\n\n"
                ).encode("utf-8")
                return httpx.Response(200, content=body)

            cfg = OpenAICompatibleProviderConfig(
                id="ollama-rag-ut",
                display_name="Ollama RAG UT",
                base_url="http://localhost:11434/v1",
                supports_tools=False,
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_oai_handler)
            ) as mock_http:
                sub_p = OpenAICompatibleProvider(cfg, http_client=mock_http)
                oai_events = [
                    ev
                    async for ev in sub_p.chat_stream(
                        model="qwen2.5:7b",
                        messages=[
                            {"role": "user", "content": "Quelle est la clé wifi de la box ?"}
                        ],
                        user_id=self.alice.id,
                        is_admin=False,
                    )
                ]

            sys_prompt_oai = captured_oai_msgs[0][0]["content"]
            self.assertIn("<knowledge_base>", sys_prompt_oai)
            self.assertIn("Yggdrasil-2026", sys_prompt_oai)
            src_ev_oai = next(e for e in oai_events if isinstance(e, SourcesEvent))
            self.assertEqual(src_ev_oai.items[0].kind, "document")
            self.assertEqual(src_ev_oai.items[0].document_id, wifi_doc_id)

            # 2. GoogleProvider injects <knowledge_base> + emits SSE sources(kind='document')
            captured_g_configs: list[dict[str, Any]] = []

            async def _fake_g_stream(*, model: str, contents: Any, config: dict):
                captured_g_configs.append(config)

                async def _gen():
                    yield SimpleNamespace(
                        model_version=model,
                        candidates=[
                            SimpleNamespace(
                                content=SimpleNamespace(
                                    parts=[
                                        SimpleNamespace(
                                            thought=False,
                                            text="D'après le manuel, la clé Wi-Fi est Yggdrasil-2026.",
                                            function_call=None,
                                        )
                                    ]
                                ),
                                grounding_metadata=None,
                            )
                        ],
                        usage_metadata=SimpleNamespace(
                            prompt_token_count=20,
                            candidates_token_count=12,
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
                r_g = await self.client.post(
                    "/chat/stream",
                    headers=self.alice_headers,
                    json={
                        "model": "gemini-2.5-flash",
                        "search_mode": "no_search",
                        "enable_builtin_tools": False,
                        "messages": [
                            {"role": "user", "content": "C'est quoi le wifi de la box ?"}
                        ],
                    },
                )
                self.assertEqual(r_g.status_code, 200)
                self.assertIn(
                    "<knowledge_base>", captured_g_configs[-1]["system_instruction"]
                )
                self.assertIn(
                    "Yggdrasil-2026", captured_g_configs[-1]["system_instruction"]
                )
                g_events = [
                    json.loads(line.removeprefix("data:").strip())
                    for line in r_g.text.splitlines()
                    if line.startswith("data:")
                ]
                g_src = next(e for e in g_events if e["type"] == "sources")
                self.assertEqual(g_src["items"][0]["kind"], "document")
                self.assertEqual(g_src["items"][0]["document_id"], wifi_doc_id)

                # 3. Disable use_rag for Alice -> <knowledge_base> is omitted!
                await self.client.put(
                    "/db/policies/assign",
                    headers=self.admin_headers,
                    json={
                        "user_id": self.alice.id,
                        "policy_overrides": {"capabilities.use_rag": False},
                    },
                )
                r_g_off = await self.client.post(
                    "/chat/stream",
                    headers=self.alice_headers,
                    json={
                        "model": "gemini-2.5-flash",
                        "search_mode": "no_search",
                        "enable_builtin_tools": False,
                        "messages": [
                            {"role": "user", "content": "C'est quoi le wifi de la box ?"}
                        ],
                    },
                )
                self.assertEqual(r_g_off.status_code, 200)
                self.assertNotIn(
                    "<knowledge_base>",
                    captured_g_configs[-1].get("system_instruction", ""),
                )


if __name__ == "__main__":
    unittest.main()
