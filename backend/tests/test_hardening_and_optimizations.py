"""Focused tests for offline startup safety, credential encryption at rest, caching, and parallel context coalescing."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import delete

from ratatosk.core.config import settings
from ratatosk.core.currency import CurrencyManager
from ratatosk.core.security import (
    decrypt_secret,
    encrypt_secret,
)
from ratatosk.db.base import Base
from ratatosk.db.models import Document, DocumentChunk, Persona, RatatoskModule, Rule, User
from ratatosk.db.prompts import (
    get_final_system_prompts,
    invalidate_system_prompts_cache,
)
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.file_manager import FileStorageManager
from ratatosk.modules import module_registry, redact_credentials
from ratatosk.providers.embeddings import cosine_similarity, normalize_vector
from ratatosk.providers.provider import BaseProvider, NoneMode


class _MiniProvider(BaseProvider):
    provider_id = "mini"
    display_name = "Mini"

    def is_available(self) -> bool:
        return True

    async def list_models(self):
        return []

    async def chat_stream(self, **kwargs):
        if False:
            yield

    async def calcul_price(self, model: str, token: int, is_input: bool = True) -> float:
        return 0.0


class TestHardeningAndOptimizationsSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.user = User(username="__ut_harden_user__", is_active=True, is_admin=True)
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(User.username == "__ut_harden_user__")
            )
            session.add(self.user)
            await session.commit()
            await session.refresh(self.user)

    async def asyncTearDown(self) -> None:
        invalidate_system_prompts_cache()
        async with async_session_maker() as session:
            await session.execute(
                delete(RatatoskModule).where(RatatoskModule.user_id == self.user.id)
            )
            await session.execute(
                delete(Document).where(Document.user_id == self.user.id)
            )
            await session.execute(
                delete(Persona).where(Persona.user_id == self.user.id)
            )
            await session.execute(
                delete(Rule).where(Rule.user_id == self.user.id)
            )
            await session.execute(delete(User).where(User.id == self.user.id))
            await session.commit()
        await engine.dispose()

    def test_01_currency_manager_offline_fallback_never_crashes(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(settings, "app_dir", Path(tmp)),
            patch(
                "ratatosk.core.currency.httpx.get",
                side_effect=httpx.ConnectError("offline"),
            ),
        ):
            mgr = CurrencyManager()
            self.assertEqual(mgr.convert(10.0, "USD"), 10.0)
            self.assertGreater(mgr.convert(10.0, "EUR"), 0.0)

    async def test_02_module_credentials_encrypted_at_rest_and_backwards_compatible(
        self,
    ) -> None:
        # Legacy plaintext still decrypts cleanly
        self.assertEqual(decrypt_secret("legacy-plain-token"), "legacy-plain-token")
        enc = encrypt_secret("mlf_top_secret_9876")
        self.assertTrue(enc.startswith("enc:v1:"))
        self.assertNotIn("top_secret", enc)
        self.assertEqual(encrypt_secret(enc), enc)  # idempotent
        self.assertEqual(decrypt_secret(enc), "mlf_top_secret_9876")

        row = await module_registry.create_builtin_instance(
            "mlflow",
            owner_user_id=self.user.id,
            name="Encrypted MLflow",
            config={"base_url": "http://mlflow.local:5000"},
            credentials={"bearer_token": "mlf_top_secret_9876"},
        )
        # Raw DB column is encrypted ciphertext
        self.assertTrue(row.credentials["bearer_token"].startswith("enc:v1:"))
        self.assertNotIn("top_secret", row.credentials["bearer_token"])
        # API redaction still shows clean masked preview of original secret
        self.assertEqual(
            redact_credentials(row.credentials)["bearer_token"], "ml***9876"
        )
        # Runtime context receives decrypted secret transparently
        _r, ctx, _rt = await module_registry.get_instance_and_runtime(
            row.id, user_id=self.user.id, is_admin=True
        )
        self.assertEqual(ctx.credentials["bearer_token"], "mlf_top_secret_9876")

    async def test_03_system_prompts_cache_hits_and_invalidates(self) -> None:
        invalidate_system_prompts_cache()
        first = await get_final_system_prompts()
        with patch(
            "ratatosk.db.prompts.async_session_maker",
            side_effect=AssertionError("DB should not be hit while cache is warm"),
        ):
            second = await get_final_system_prompts()
        self.assertEqual(first, second)

        invalidate_system_prompts_cache()
        third = await get_final_system_prompts()
        self.assertEqual(first, third)

    async def test_04_parallel_generate_context_coalesces_identical_embeddings(
        self,
    ) -> None:
        vec = normalize_vector([1.0, 0.5, 0.2, 0.1])
        async with async_session_maker() as session:
            session.add(
                Persona(
                    user_id=self.user.id,
                    title="Tech — Backend",
                    items=["Python expert"],
                    is_core=False,
                    embedding=vec,
                    embedding_model="test-emb",
                )
            )
            session.add(
                Rule(
                    user_id=self.user.id,
                    name="ut-harden-auto-rule",
                    content="Always include type hints.",
                    trigger_mode="auto",
                    application_rules="Python code",
                    embedding=vec,
                    embedding_model="test-emb",
                    is_active=True,
                )
            )
            doc = Document(
                user_id=self.user.id,
                filename="notes.md",
                mime_type="text/markdown",
                file_path="documents/00/fake",
                file_size=20,
            )
            session.add(doc)
            await session.flush()
            session.add(
                DocumentChunk(
                    document_id=doc.id,
                    chunk_index=0,
                    content="Ratatosk uses FastAPI and SQLAlchemy.",
                    embedding=vec,
                    chunk_metadata={"embedding_model": "test-emb"},
                )
            )
            await session.commit()

        embed_call_count = 0

        async def _slow_embed(texts, **kwargs):
            nonlocal embed_call_count
            embed_call_count += 1
            await asyncio.sleep(0.03)
            return [vec for _ in texts], "test-emb"

        dummy = _MiniProvider()
        with patch("ratatosk.providers.provider.embed_texts", side_effect=_slow_embed):
            ctx = await dummy.generate_context(
                conversation_id=None,
                history_mode=NoneMode(),
                user_id=self.user.id,
                is_admin=True,
                query_text="Help me write FastAPI Python code",
            )

        # Persona + auto Rule + RAG all needed the same query embedding concurrently -> 1 single call!
        self.assertEqual(embed_call_count, 1)
        self.assertIn("Python expert", ctx["persona_context"])
        self.assertIn("Always include type hints.", ctx["rules_context"])
        self.assertIn("FastAPI and SQLAlchemy", ctx["rag_context"])

    def test_05_sumprod_cosine_similarity_and_storage_memoization(self) -> None:
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0, places=6)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0, places=6)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [-1.0, 0.0]), -1.0, places=6)
        self.assertEqual(cosine_similarity([0.0, 0.0], [1.0, 0.0]), 0.0)
        self.assertEqual(cosine_similarity([1.0], [1.0, 2.0]), 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            mgr1 = FileStorageManager(root_dir=root)
            self.assertTrue((root / "skills").is_dir())
            mgr2 = FileStorageManager(root_dir=root)
            self.assertEqual(mgr1.root, mgr2.root)


if __name__ == "__main__":
    unittest.main()
