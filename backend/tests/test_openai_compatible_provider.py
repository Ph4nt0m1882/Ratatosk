import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from PIL import Image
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
from ratatosk.db.models import Attachment, Conversation, Message, UsageLog, User
from ratatosk.db.session import async_session_maker, engine
from ratatosk.db.usage import compute_model_cost_usd
from ratatosk.providers import provider as global_provider
from ratatosk.providers.openai_compatible import (
    OpenAICompatibleProvider,
    build_openai_endpoint,
    test_openai_compatible_connection,
)
from ratatosk.providers.schemas import (
    AttachmentEvent,
    DoneEvent,
    ImageProgressEvent,
    TextEvent,
    ThinkingEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from ratatosk.tools.builtin import ToolVisibility, builtin_registry


def _sse_body(frames: list[dict[str, Any] | str]) -> bytes:
    lines: list[str] = []
    for f in frames:
        if isinstance(f, str):
            lines.append(f"data: {f}\n\n")
        else:
            lines.append(f"data: {json.dumps(f)}\n\n")
    return "".join(lines).encode("utf-8")


class TestOpenAICompatibleProviderSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self._settings_snapshot = dynamic_settings.data.model_copy(deep=True)
        self.user = User(username="__ut_oai_user__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_oai_admin__", is_active=True, is_admin=True)

        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_oai_user__", "__ut_oai_admin__"])
                )
            )
            session.add_all([self.user, self.admin])
            await session.commit()
            await session.refresh(self.user)
            await session.refresh(self.admin)

        self.user_headers = {
            "Authorization": f"Bearer {create_access_token(self.user.id)}"
        }
        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }

    async def asyncTearDown(self) -> None:
        dynamic_settings.update(
            DynamicSettingsUpdate(**self._settings_snapshot.model_dump())
        )
        global_provider.reload_providers()
        async with async_session_maker() as session:
            await session.execute(
                delete(UsageLog).where(
                    UsageLog.user_id.in_([self.user.id, self.admin.id])
                )
            )
            await session.execute(
                delete(Conversation).where(
                    Conversation.user_id.in_([self.user.id, self.admin.id])
                )
            )
            await session.execute(
                delete(Attachment).where(
                    Attachment.user_id.in_([self.user.id, self.admin.id])
                )
            )
            await session.execute(
                delete(User).where(User.id.in_([self.user.id, self.admin.id]))
            )
            await session.commit()
        await engine.dispose()

    async def test_01_endpoint_normalization_model_discovery_and_probe(self) -> None:
        self.assertEqual(
            build_openai_endpoint("http://localhost:8001", "models"),
            "http://localhost:8001/v1/models",
        )
        self.assertEqual(
            build_openai_endpoint("http://localhost:8001/v1/", "chat/completions"),
            "http://localhost:8001/v1/chat/completions",
        )
        self.assertEqual(
            build_openai_endpoint("https://openrouter.ai/api/v1", "models"),
            "https://openrouter.ai/api/v1/models",
        )

        def _handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/v1/models")
            self.assertEqual(request.headers.get("Authorization"), "Bearer secret-key")
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {
                            "id": "Qwen/Qwen2.5-7B-Instruct",
                            "object": "model",
                            "max_model_len": 32768,
                        },
                        {
                            "id": "BAAI/bge-m3",
                            "object": "model",
                            "max_model_len": 8192,
                        },
                    ],
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler)
        ) as mock_client:
            probe = await test_openai_compatible_connection(
                base_url="http://localhost:8001",
                api_key="secret-key",
                http_client=mock_client,
            )
            self.assertTrue(probe["ok"])
            self.assertEqual(probe["models_count"], 2)

            cfg = OpenAICompatibleProviderConfig(
                id="vllm",
                display_name="vLLM Local",
                base_url="http://localhost:8001",
                api_key="secret-key",
                engine_type="vllm",
            )
            sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
            catalog = await sub_p.list_models(force_update=True)

            self.assertIn("vllm/Qwen/Qwen2.5-7B-Instruct", catalog)
            qwen = catalog["vllm/Qwen/Qwen2.5-7B-Instruct"]
            self.assertEqual(qwen["display_name"], "Qwen2.5-7B-Instruct")
            self.assertEqual(qwen["context_window"], 32768)
            self.assertEqual(qwen["tasks"], ["text-generation"])
            self.assertEqual(qwen["pricing"]["input_per_1m"], 0.0)

            bge = catalog["vllm/BAAI/bge-m3"]
            self.assertEqual(bge["tasks"], ["embeddings"])

    async def test_02_streaming_thinking_tags_reasoning_content_and_persistence(
        self,
    ) -> None:
        captured_requests: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/models":
                return httpx.Response(
                    200,
                    json={"data": [{"id": "Qwen/Qwen3-8B", "max_model_len": 32768}]},
                )
            captured_requests.append(json.loads(request.content.decode("utf-8")))
            body = _sse_body(
                [
                    {
                        "id": "chatcmpl-1",
                        "model": "Qwen/Qwen3-8B",
                        "choices": [
                            {"index": 0, "delta": {"reasoning_content": "First step. "}}
                        ],
                    },
                    {
                        "id": "chatcmpl-1",
                        "model": "Qwen/Qwen3-8B",
                        "choices": [
                            {"index": 0, "delta": {"content": "<thi"}}
                        ],
                    },
                    {
                        "id": "chatcmpl-1",
                        "model": "Qwen/Qwen3-8B",
                        "choices": [
                            {"index": 0, "delta": {"content": "nk>Second step</thi"}}
                        ],
                    },
                    {
                        "id": "chatcmpl-1",
                        "model": "Qwen/Qwen3-8B",
                        "choices": [
                            {"index": 0, "delta": {"content": "nk>Bonjour Aymeric!"}}
                        ],
                    },
                    {
                        "id": "chatcmpl-1",
                        "model": "Qwen/Qwen3-8B",
                        "choices": [],
                        "usage": {
                            "prompt_tokens": 120,
                            "completion_tokens": 45,
                            "completion_tokens_details": {"reasoning_tokens": 20},
                        },
                    },
                    "[DONE]",
                ]
            )
            return httpx.Response(
                200,
                content=body,
                headers={"Content-Type": "text/event-stream"},
            )

        cfg = OpenAICompatibleProviderConfig(
            id="vllm",
            display_name="vLLM Local",
            base_url="http://localhost:8001/v1",
            engine_type="vllm",
            supports_tools=False,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler)
        ) as mock_client:
            sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
            events = [
                ev
                async for ev in sub_p.chat_stream(
                    model="Qwen/Qwen3-8B",
                    messages=[{"role": "user", "content": "Dis bonjour"}],
                    user_id=self.user.id,
                )
            ]

        self.assertEqual(len(captured_requests), 1)
        self.assertEqual(captured_requests[0]["model"], "Qwen/Qwen3-8B")

        thoughts = "".join(e.delta for e in events if isinstance(e, ThinkingEvent))
        texts = "".join(e.delta for e in events if isinstance(e, TextEvent))
        done_events = [e for e in events if isinstance(e, DoneEvent)]

        self.assertEqual(thoughts, "First step. Second step")
        self.assertEqual(texts, "Bonjour Aymeric!")
        self.assertEqual(len(done_events), 1)
        done = done_events[0]
        self.assertEqual(done.model, "vllm/Qwen/Qwen3-8B")
        self.assertEqual(done.usage.input_tokens, 120)
        self.assertEqual(done.usage.output_tokens, 45)
        self.assertEqual(done.usage.thoughts_tokens, 20)
        self.assertIsNotNone(done.conversation_id)

        async with async_session_maker() as session:
            saved_msgs = (
                (
                    await session.execute(
                        select(Message).where(
                            Message.conversation_id == done.conversation_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(len(saved_msgs), 2)
            logs = (
                (
                    await session.execute(
                        select(UsageLog).where(
                            UsageLog.conversation_id == done.conversation_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].provider, "vllm")
            self.assertEqual(logs[0].input_tokens, 120)

    async def test_03_tool_calling_loop_and_vllm_auto_retry_without_tools(self) -> None:
        # Register a tiny temporary test tool
        def _ut_oai_add(a: int, b: int) -> dict[str, int]:
            """Add two integers."""
            return {"sum": a + b}

        builtin_registry.register(
            _ut_oai_add,
            name="__ut_oai_add__",
            visibility=ToolVisibility.KORNAK,
        )
        try:
            call_count = 0

            def _tool_handler(request: httpx.Request) -> httpx.Response:
                nonlocal call_count
                if request.url.path == "/v1/models":
                    return httpx.Response(200, json={"data": [{"id": "local-llm"}]})
                call_count += 1
                req_json = json.loads(request.content.decode("utf-8"))
                if call_count == 1:
                    self.assertIn("tools", req_json)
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
                                                    "id": "call_abc",
                                                    "type": "function",
                                                    "function": {
                                                        "name": "__ut_oai_add__",
                                                        "arguments": '{"a": 19, ',
                                                    },
                                                }
                                            ]
                                        },
                                    }
                                ],
                            },
                            {
                                "model": "local-llm",
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {
                                            "tool_calls": [
                                                {
                                                    "index": 0,
                                                    "function": {"arguments": '"b": 23}'},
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

                # Round 2 receives role="tool" message with {"sum": 42}
                tool_msgs = [m for m in req_json["messages"] if m.get("role") == "tool"]
                self.assertEqual(len(tool_msgs), 1)
                self.assertIn("42", tool_msgs[0]["content"])
                body = _sse_body(
                    [
                        {
                            "model": "local-llm",
                            "choices": [{"index": 0, "delta": {"content": "Result is 42."}}],
                        },
                        "[DONE]",
                    ]
                )
                return httpx.Response(200, content=body)

            cfg = OpenAICompatibleProviderConfig(
                id="vllm",
                display_name="vLLM",
                base_url="http://localhost:8001/v1",
                supports_tools=True,
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_tool_handler)
            ) as mock_client:
                sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
                events = [
                    ev
                    async for ev in sub_p.chat_stream(
                        model="local-llm",
                        messages=[{"role": "user", "content": "Add 19 and 23"}],
                        unlocked_tools=["__ut_oai_add__"],
                    )
                ]

            self.assertEqual(call_count, 2)
            self.assertTrue(
                any(
                    isinstance(e, ToolCallEvent) and e.name == "__ut_oai_add__"
                    for e in events
                )
            )
            self.assertTrue(
                any(
                    isinstance(e, ToolResultEvent) and e.result.get("sum") == 42
                    for e in events
                )
            )
            self.assertEqual(
                "".join(e.delta for e in events if isinstance(e, TextEvent)),
                "Result is 42.",
            )

            # Now test vLLM launched without --enable-auto-tool-choice -> automatic retry without tools
            retry_calls = 0

            def _vllm_no_tools_handler(request: httpx.Request) -> httpx.Response:
                nonlocal retry_calls
                if request.url.path == "/v1/models":
                    return httpx.Response(200, json={"data": [{"id": "local-llm"}]})
                retry_calls += 1
                req_json = json.loads(request.content.decode("utf-8"))
                if "tools" in req_json:
                    return httpx.Response(
                        400,
                        json={
                            "message": '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser'
                        },
                    )
                body = _sse_body(
                    [
                        {
                            "model": "local-llm",
                            "choices": [{"index": 0, "delta": {"content": "Fallback ok"}}],
                        },
                        "[DONE]",
                    ]
                )
                return httpx.Response(200, content=body)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_vllm_no_tools_handler)
            ) as mock_client:
                sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
                events = [
                    ev
                    async for ev in sub_p.chat_stream(
                        model="local-llm",
                        messages=[{"role": "user", "content": "Hello"}],
                    )
                ]

            self.assertEqual(retry_calls, 2)
            self.assertEqual(
                "".join(e.delta for e in events if isinstance(e, TextEvent)),
                "Fallback ok",
            )
        finally:
            builtin_registry._tools.pop("__ut_oai_add__", None)

    async def test_04_admin_endpoints_key_redaction_and_ratatosk_routing(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Non-admin denied
            r_forbid = await client.post(
                "/settings/providers/openai-compatible",
                headers=self.user_headers,
                json={
                    "id": "vllm-ut",
                    "display_name": "vLLM UT",
                    "base_url": "http://127.0.0.1:8001/v1",
                },
            )
            self.assertEqual(r_forbid.status_code, 403)

            # Admin creates provider with API key
            r_create = await client.post(
                "/settings/providers/openai-compatible",
                headers=self.admin_headers,
                json={
                    "id": "vllm-ut",
                    "display_name": "vLLM UT",
                    "base_url": "http://127.0.0.1:8001/v1",
                    "api_key": "sk-super-secret-9999",
                    "engine_type": "vllm",
                },
            )
            self.assertEqual(r_create.status_code, 200)
            body = r_create.json()
            self.assertEqual(body["id"], "vllm-ut")
            self.assertTrue(body["has_api_key"])
            self.assertEqual(body["api_key_preview"], "•••9999")
            self.assertNotIn("sk-super-secret-9999", json.dumps(body))

            # Non-admin GET /settings must NOT leak api_key
            r_user_settings = await client.get("/settings", headers=self.user_headers)
            self.assertEqual(r_user_settings.status_code, 200)
            self.assertNotIn("sk-super-secret-9999", r_user_settings.text)

            # RatatoskProvider routes namespaced HuggingFace model ID cleanly
            target_p, clean_model = await global_provider._get_provider_for_model(
                "vllm-ut/Qwen/Qwen2.5-7B-Instruct"
            )
            self.assertEqual(target_p.provider_id, "vllm-ut")
            self.assertEqual(clean_model, "Qwen/Qwen2.5-7B-Instruct")

            # Admin deletes provider
            r_del = await client.delete(
                "/settings/providers/openai-compatible/vllm-ut",
                headers=self.admin_headers,
            )
            self.assertEqual(r_del.status_code, 200)

    async def test_05_usage_log_canonical_usd_cost_for_openrouter_and_custom_pricing(
        self,
    ) -> None:
        # 1. OpenRouter per-model pricing persisted in canonical USD (not 0.0, no reasoning double-count)
        def _openrouter_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/models":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "anthropic/claude-3.7-sonnet",
                                "pricing": {
                                    "prompt": "0.000003",  # $3 / 1M
                                    "completion": "0.000015",  # $15 / 1M
                                },
                            }
                        ]
                    },
                )
            body = _sse_body(
                [
                    {
                        "id": "chatcmpl-or",
                        "model": "anthropic/claude-3.7-sonnet",
                        "choices": [{"index": 0, "delta": {"content": "Hello!"}}],
                    },
                    {
                        "id": "chatcmpl-or",
                        "model": "anthropic/claude-3.7-sonnet",
                        "choices": [],
                        "usage": {
                            "prompt_tokens": 1000,
                            "completion_tokens": 200,
                            "completion_tokens_details": {"reasoning_tokens": 50},
                        },
                    },
                    "[DONE]",
                ]
            )
            return httpx.Response(200, content=body)

        cfg = OpenAICompatibleProviderConfig(
            id="openrouter-ut",
            display_name="OpenRouter UT",
            base_url="https://openrouter.ai/api/v1",
            engine_type="openrouter",
            supports_tools=False,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_openrouter_handler)
        ) as mock_client:
            sub_p = OpenAICompatibleProvider(cfg, http_client=mock_client)
            events = [
                ev
                async for ev in sub_p.chat_stream(
                    model="anthropic/claude-3.7-sonnet",
                    messages=[{"role": "user", "content": "Hi"}],
                    user_id=self.user.id,
                )
            ]

        done = next(e for e in events if isinstance(e, DoneEvent))
        # Expected USD: (3.0 * 1000 + 15.0 * 200) / 1_000_000 = 0.003 + 0.003 = 0.006 USD
        async with async_session_maker() as session:
            logs = (
                (
                    await session.execute(
                        select(UsageLog).where(
                            UsageLog.conversation_id == done.conversation_id
                        )
                    )
                )
                .scalars()
                .all()
            )
        self.assertEqual(len(logs), 1)
        self.assertAlmostEqual(logs[0].cost_usd, 0.006, places=6)

        # 2. Fallback compute_model_cost_usd reads configured provider rates from dynamic_settings
        dynamic_settings.upsert_openai_compatible_provider(
            OpenAICompatibleProviderConfig(
                id="custom-paid-ut",
                display_name="Custom Paid",
                base_url="http://127.0.0.1:8009/v1",
                input_price_per_1m=2.0,
                output_price_per_1m=8.0,
            )
        )
        fallback_usd = await compute_model_cost_usd(
            "custom-paid-ut",
            "custom-paid-ut/my-model",
            input_tokens=500_000,
            output_tokens=250_000,
            thoughts_tokens=100_000,
        )
        # (2.0 * 0.5) + (8.0 * 0.25) = 1.0 + 2.0 = 3.0 USD (reasoning not double-counted)
        self.assertAlmostEqual(fallback_usd, 3.0, places=6)

    async def test_06_cross_provider_generate_image_delegation_to_google(self) -> None:
        img_buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=(20, 140, 90)).save(img_buf, format="PNG")
        real_png_bytes = img_buf.getvalue()

        fake_google_catalog = {
            "gemini-3.1-flash-image": {
                "id": "gemini-3.1-flash-image",
                "display_name": "Nano Banana 2",
                "tasks": ["text-to-image"],
                "tier": "featured",
                "is_recommended": True,
                "description": {"en": "Fast high-res image synthesis."},
                "pricing": {"input_per_1m": 0.5, "output_per_1m": 3.0},
                "rank": 7,
            }
        }

        async def _fake_delegation_catalogs() -> dict[str, Any]:
            return {"google": fake_google_catalog}

        async def _fake_google_image_stream(*, model: str, contents: Any, config: dict):
            async def _gen():
                yield SimpleNamespace(
                    model_version=model,
                    candidates=[
                        SimpleNamespace(
                            content=SimpleNamespace(
                                parts=[
                                    SimpleNamespace(
                                        thought=False,
                                        text=None,
                                        inline_data=SimpleNamespace(
                                            data=real_png_bytes,
                                            mime_type="image/png",
                                        ),
                                    )
                                ]
                            )
                        )
                    ],
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10,
                        candidates_token_count=100,
                        thoughts_token_count=0,
                    ),
                )

            return _gen()

        fake_google_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    generate_content_stream=_fake_google_image_stream
                )
            )
        )

        round_num = 0
        captured_tool_names: list[str] = []

        def _ollama_handler(request: httpx.Request) -> httpx.Response:
            nonlocal round_num
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
            round_num += 1
            req_json = json.loads(request.content.decode("utf-8"))
            if round_num == 1:
                for t in req_json.get("tools", []):
                    fn = t.get("function") or {}
                    if fn.get("name"):
                        captured_tool_names.append(fn["name"])
                body = _sse_body(
                    [
                        {
                            "model": "qwen2.5:7b",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": "call_img_cross",
                                                "type": "function",
                                                "function": {
                                                    "name": "generate_image",
                                                    "arguments": json.dumps(
                                                        {
                                                            "prompt": "A Nordic squirrel painting on Yggdrasil",
                                                            "aspect_ratio": "16:9",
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
            self.assertEqual(len(tool_msgs), 1)
            tool_payload = json.loads(tool_msgs[0]["content"])
            self.assertEqual(tool_payload["status"], "generated")
            self.assertEqual(tool_payload["delegated_model"], "gemini-3.1-flash-image")
            body = _sse_body(
                [
                    {
                        "model": "qwen2.5:7b",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "content": (
                                        f"Voici ton illustration :\n\n{tool_payload['embed_markdown']}"
                                    )
                                },
                            }
                        ],
                    },
                    {
                        "model": "qwen2.5:7b",
                        "choices": [],
                        "usage": {"prompt_tokens": 80, "completion_tokens": 25},
                    },
                    "[DONE]",
                ]
            )
            return httpx.Response(200, content=body)

        cfg = OpenAICompatibleProviderConfig(
            id="ollama-cross-ut",
            display_name="Ollama Local",
            base_url="http://localhost:11434/v1",
            engine_type="ollama",
            supports_tools=True,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(settings, "app_dir", Path(tmpdir)):
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(_ollama_handler)
                ) as mock_client:
                    sub_p = OpenAICompatibleProvider(
                        cfg,
                        http_client=mock_client,
                        delegation_catalogs_fn=_fake_delegation_catalogs,
                        google_client=fake_google_client,
                    )
                    events = [
                        ev
                        async for ev in sub_p.chat_stream(
                            model="qwen2.5:7b",
                            messages=[
                                {"role": "user", "content": "Dessine un écureuil nordique"}
                            ],
                            user_id=self.user.id,
                        )
                    ]

        self.assertIn("generate_image", captured_tool_names)
        self.assertEqual(round_num, 2)
        self.assertTrue(any(isinstance(e, ToolCallEvent) and e.name == "generate_image" for e in events))
        self.assertTrue(any(isinstance(e, ImageProgressEvent) for e in events))
        self.assertTrue(any(isinstance(e, ToolResultEvent) and e.name == "generate_image" for e in events))
        att_events = [e for e in events if isinstance(e, AttachmentEvent)]
        self.assertEqual(len(att_events), 1)
        self.assertTrue(att_events[0].is_generated)
        self.assertEqual(att_events[0].model, "gemini-3.1-flash-image")

        done = next(e for e in events if isinstance(e, DoneEvent))
        self.assertIsNotNone(done.assistant_message_id)

        async with async_session_maker() as session:
            logs = (
                (
                    await session.execute(
                        select(UsageLog).where(
                            UsageLog.conversation_id == done.conversation_id
                        )
                    )
                )
                .scalars()
                .all()
            )
        op_types = {log.operation_type: log for log in logs}
        self.assertIn("chat", op_types)
        self.assertIn("image_gen", op_types)
        self.assertEqual(op_types["image_gen"].provider, "google")
        self.assertEqual(op_types["image_gen"].message_id, done.assistant_message_id)
        self.assertEqual(op_types["image_gen"].attachment_id, att_events[0].id)


if __name__ == "__main__":
    unittest.main()
