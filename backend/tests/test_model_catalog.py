"""Tests for community ModelPricingCatalog (models.dev + LiteLLM) and live provider enrichment."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import (
    DynamicSettingsUpdate,
    OpenAICompatibleProviderConfig,
    dynamic_settings,
)
from ratatosk.db.usage import compute_model_cost_usd
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.model_catalog import (
    ModelPricingCatalog,
    infer_canonical_provider,
    is_local_endpoint,
    model_catalog,
)
from ratatosk.providers.openai_compatible.provider import OpenAICompatibleProvider


class _AsyncPagerMock:
    def __init__(self, items):
        self._items = list(items)

    def __aiter__(self):
        async def _gen():
            for it in self._items:
                yield it

        return _gen()


class TestModelCatalogAndLiveProviders(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._settings_snapshot = dynamic_settings.data.model_copy(deep=True)
        model_catalog.seed_for_tests(
            models_dev_raw={
                "google": {
                    "name": "Google",
                    "models": {
                        "gemini-2.5-flash": {
                            "name": "Gemini 2.5 Flash",
                            "family": "gemini-2.5",
                            "release_date": "2025-06-17",
                            "limit": {"context": 1048576, "output": 65536},
                            "cost": {"input": 0.30, "output": 2.50, "cache_read": 0.075},
                            "modalities": {
                                "input": ["text", "image", "audio", "video", "pdf"],
                                "output": ["text"],
                            },
                            "capabilities": {
                                "reasoning": True,
                                "tools": True,
                                "json": True,
                                "vision": True,
                            },
                        },
                        "gemini-2.5-pro": {
                            "name": "Gemini 2.5 Pro",
                            "family": "gemini-2.5",
                            "release_date": "2025-06-17",
                            "limit": {"context": 1048576, "output": 65536},
                            "cost": {"input": 1.25, "output": 10.00},
                            "modalities": {"input": ["text", "image"], "output": ["text"]},
                            "capabilities": {"reasoning": True, "tools": True, "json": True},
                        },
                    },
                },
                "openai": {
                    "name": "OpenAI",
                    "models": {
                        "gpt-4.1-mini": {
                            "name": "GPT-4.1 Mini",
                            "release_date": "2025-04-14",
                            "limit": {"context": 1047576, "output": 32768},
                            "cost": {"input": 0.40, "output": 1.60},
                            "capabilities": {"tools": True, "json": True, "vision": True},
                        }
                    },
                },
            },
            litellm_raw={
                "gemini/gemini-2.5-flash-image": {
                    "litellm_provider": "gemini",
                    "mode": "image_generation",
                    "max_input_tokens": 32768,
                    "input_cost_per_token": 3e-7,
                    "output_cost_per_token": 2.5e-6,
                    "output_cost_per_image": 0.039,
                },
                "gemini/gemini-embedding-001": {
                    "litellm_provider": "gemini",
                    "mode": "embedding",
                    "max_input_tokens": 2048,
                    "input_cost_per_token": 1.5e-7,
                },
                "mistral/mistral-small-latest": {
                    "litellm_provider": "mistral",
                    "mode": "chat",
                    "max_input_tokens": 128000,
                    "input_cost_per_token": 1e-7,
                    "output_cost_per_token": 3e-7,
                    "supports_function_calling": True,
                },
            },
        )

    def tearDown(self) -> None:
        dynamic_settings.update(
            DynamicSettingsUpdate(**self._settings_snapshot.model_dump())
        )

    def test_01_endpoint_classification_and_variant_matching(self) -> None:
        self.assertTrue(is_local_endpoint("http://127.0.0.1:11434/v1", "ollama"))
        self.assertTrue(is_local_endpoint("http://192.168.1.42:8001/v1", "generic"))
        self.assertTrue(is_local_endpoint("http://nas.local:8000", "generic"))
        self.assertFalse(is_local_endpoint("https://api.openai.com/v1", "generic"))
        self.assertFalse(is_local_endpoint("https://api.mistral.ai/v1", "generic"))

        self.assertEqual(
            infer_canonical_provider("my-openai", "https://api.openai.com/v1"),
            "openai",
        )
        self.assertEqual(
            infer_canonical_provider("custom-mistral", "https://api.mistral.ai/v1"),
            "mistral",
        )

        # Dated preview snapshot automatically inherits base family pricing!
        preview = model_catalog.lookup(
            "gemini-2.5-flash-preview-09-2026", provider_hint="google"
        )
        self.assertIsNotNone(preview)
        assert preview is not None
        self.assertAlmostEqual(preview.input_per_1m or 0.0, 0.30, places=4)
        self.assertAlmostEqual(preview.output_per_1m or 0.0, 2.50, places=4)

        # Local endpoint lookup strips cloud pricing to $0.0
        local_hit = model_catalog.lookup(
            "gpt-4.1-mini", base_url="http://localhost:8001/v1", engine_type="vllm"
        )
        self.assertIsNotNone(local_hit)
        assert local_hit is not None
        self.assertEqual(local_hit.input_per_1m, 0.0)
        self.assertEqual(local_hit.output_per_1m, 0.0)

        # LiteLLM image + embedding enrichment works seamlessly
        img = model_catalog.lookup("gemini-2.5-flash-image", provider_hint="google")
        self.assertIsNotNone(img)
        assert img is not None
        self.assertEqual(img.infer_tasks(), ["text-to-image"])
        self.assertAlmostEqual(img.per_image_usd or 0.0, 0.039, places=4)

    async def test_02_google_provider_live_discovery_and_enrichment(self) -> None:
        fake_models = [
            SimpleNamespace(
                name="models/gemini-2.5-flash",
                display_name="Gemini 2.5 Flash",
                description="Fast multimodal model",
                input_token_limit=1048576,
                output_token_limit=65536,
                supported_actions=["generateContent", "countTokens"],
                thinking=True,
            ),
            SimpleNamespace(
                name="models/gemini-2.5-pro",
                display_name="Gemini 2.5 Pro",
                description="Flagship reasoning model",
                input_token_limit=1048576,
                output_token_limit=65536,
                supported_actions=["generateContent", "countTokens"],
                thinking=True,
            ),
            SimpleNamespace(
                name="models/gemini-2.5-flash-image",
                display_name="Nano Banana",
                description="Image generation",
                input_token_limit=32768,
                output_token_limit=32768,
                supported_actions=["generateContent"],
                thinking=False,
            ),
            SimpleNamespace(
                name="models/gemini-embedding-001",
                display_name="Gemini Embedding 001",
                description="Text embeddings",
                input_token_limit=2048,
                output_token_limit=1,
                supported_actions=["embedContent"],
                thinking=False,
            ),
            SimpleNamespace(
                name="models/gemini-1.5-pro-001",
                display_name="Gemini 1.5 Pro",
                description="Legacy model",
                input_token_limit=1000000,
                output_token_limit=8192,
                supported_actions=["generateContent"],
                thinking=False,
            ),
        ]

        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    list=AsyncMock(return_value=_AsyncPagerMock(fake_models))
                )
            )
        )

        with patch.object(settings, "google_api_key", "fake-key"):
            gp = GoogleProvider()
            gp._client = fake_client
            with (
                patch.object(model_catalog, "refresh_async", AsyncMock()),
                patch.object(gp, "_save_live_snapshot"),
            ):
                catalog = await gp.list_models(force_update=True)

        assert isinstance(catalog, dict)
        self.assertIn("gemini-2.5-flash", catalog)
        self.assertIn("gemini-2.5-pro", catalog)
        self.assertIn("gemini-2.5-flash-image", catalog)
        self.assertIn("gemini-embedding-001", catalog)

        # Tasks are cleanly separated
        self.assertEqual(catalog["gemini-2.5-flash"]["tasks"], ["text-generation"])
        self.assertEqual(catalog["gemini-2.5-flash-image"]["tasks"], ["text-to-image"])
        self.assertEqual(catalog["gemini-embedding-001"]["tasks"], ["embeddings"])

        # Community pricing enriched onto live Google models
        self.assertAlmostEqual(
            catalog["gemini-2.5-flash"]["pricing"]["input_per_1m"], 0.30, places=4
        )
        self.assertAlmostEqual(
            catalog["gemini-2.5-pro"]["pricing"]["output_per_1m"], 10.0, places=4
        )

        # Active flagship/flash models auto-featured, legacy 1.5 marked legacy
        self.assertTrue(catalog["gemini-2.5-pro"]["is_recommended"])
        self.assertTrue(catalog["gemini-2.5-flash"]["is_recommended"])
        self.assertEqual(catalog["gemini-1.5-pro-001"]["tier"], "legacy")
        self.assertLess(
            catalog["gemini-2.5-pro"]["rank"], catalog["gemini-1.5-pro-001"]["rank"]
        )

    async def test_03_openai_compatible_cloud_enriches_prices_while_local_stays_zero(
        self,
    ) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "gpt-4.1-mini"},
                        {"id": "mistral-small-latest"},
                    ]
                },
            )

        # 1. Remote OpenAI cloud provider -> enriches $0.40 / $1.60 automatically
        cloud_cfg = OpenAICompatibleProviderConfig(
            id="openai-cloud",
            display_name="OpenAI",
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
            engine_type="generic",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as cli:
            cloud_prov = OpenAICompatibleProvider(cloud_cfg, http_client=cli)
            with patch.object(model_catalog, "refresh_async", AsyncMock()):
                cloud_cat = await cloud_prov.list_models(force_update=True)

        m_cloud = cloud_cat["openai-cloud/gpt-4.1-mini"]
        self.assertAlmostEqual(m_cloud["pricing"]["input_per_1m"], 0.40, places=4)
        self.assertAlmostEqual(m_cloud["pricing"]["output_per_1m"], 1.60, places=4)
        self.assertEqual(m_cloud["context_window"], 1047576)

        # 2. Local vLLM provider -> pricing stays strictly $0.00!
        local_cfg = OpenAICompatibleProviderConfig(
            id="local-vllm",
            display_name="Local vLLM",
            base_url="http://127.0.0.1:8001/v1",
            engine_type="vllm",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as cli:
            local_prov = OpenAICompatibleProvider(local_cfg, http_client=cli)
            local_cat = await local_prov.list_models(force_update=True)

        m_local = local_cat["local-vllm/gpt-4.1-mini"]
        self.assertEqual(m_local["pricing"]["input_per_1m"], 0.0)
        self.assertEqual(m_local["pricing"]["output_per_1m"], 0.0)

        # 3. Unified compute_model_cost_usd works for Google AND remote OpenAI-compatible
        dynamic_settings.update(
            DynamicSettingsUpdate(openai_compatible_providers=[cloud_cfg, local_cfg])
        )
        google_usd = await compute_model_cost_usd(
            "google",
            "gemini-2.5-flash",
            input_tokens=1_000_000,
            output_tokens=500_000,
            thoughts_tokens=500_000,
        )
        self.assertAlmostEqual(google_usd, 2.80, places=4)

        cloud_usd = await compute_model_cost_usd(
            "openai-cloud",
            "openai-cloud/gpt-4.1-mini",
            input_tokens=1_000_000,
            output_tokens=1_000_000,
        )
        self.assertAlmostEqual(cloud_usd, 2.00, places=4)

        local_usd = await compute_model_cost_usd(
            "local-vllm",
            "local-vllm/gpt-4.1-mini",
            input_tokens=1_000_000,
            output_tokens=1_000_000,
        )
        self.assertEqual(local_usd, 0.0)

    def test_04_offline_baseline_works_without_disk_or_network(self) -> None:
        fresh = ModelPricingCatalog()
        fresh._rebuild_index(None, None)
        entry = fresh.lookup("gemini-2.5-flash-lite", provider_hint="google")
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertAlmostEqual(entry.input_per_1m or 0.0, 0.10, places=4)
        self.assertAlmostEqual(entry.output_per_1m or 0.0, 0.40, places=4)
