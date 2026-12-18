import base64
import io
import json
import struct
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import delete, or_

from ratatosk.app import app
from ratatosk.core.dynamic_settings import OpenAICompatibleProviderConfig
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import (
    AccessPolicy,
    ApiKey,
    Attachment,
    Document,
    Rule,
    UsageLog,
    User,
)
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.providers import provider
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.openai_compatible import OpenAICompatibleProvider


def _make_tiny_png() -> bytes:
    img = Image.new("RGB", (4, 4), color=(20, 140, 220))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeGoogleModels:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, *, model: str, contents: Any, config: Any = None):
        self.calls.append({"method": "generate_content", "model": model, "contents": contents, "config": config})
        cfg = config if isinstance(config, dict) else {}
        mods = cfg.get("response_modalities") or []

        if "IMAGE" in mods:
            png = _make_tiny_png()
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text=None,
                                    thought=False,
                                    inline_data=SimpleNamespace(data=png, mime_type="image/png"),
                                    function_call=None,
                                )
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=20,
                    candidates_token_count=1290,
                    thoughts_token_count=0,
                ),
            )

        if "AUDIO" in mods:
            pcm = b"\x00\x00" * 480  # 20ms of silence at 24kHz PCM16
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text=None,
                                    thought=False,
                                    inline_data=SimpleNamespace(data=pcm, mime_type="audio/L16;rate=24000"),
                                    function_call=None,
                                )
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=15,
                    candidates_token_count=200,
                    thoughts_token_count=0,
                ),
            )

        # Tool call simulation when tools are passed
        if cfg.get("tools"):
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text=None,
                                    thought=False,
                                    inline_data=None,
                                    function_call=SimpleNamespace(
                                        name="get_weather", args={"city": "Paris"}
                                    ),
                                )
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=40,
                    candidates_token_count=25,
                    thoughts_token_count=0,
                ),
            )

        # Structured JSON simulation
        if cfg.get("response_mime_type") == "application/json":
            return SimpleNamespace(
                text='{"answer": 42}',
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text='{"answer": 42}',
                                    thought=False,
                                    inline_data=None,
                                    function_call=None,
                                )
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=30,
                    candidates_token_count=10,
                    thoughts_token_count=0,
                ),
            )

        # Audio transcription / translation detection
        if isinstance(contents, list) and contents and isinstance(contents[0], dict):
            first_parts = contents[0].get("parts") or []
            if any("inline_data" in p and str(p["inline_data"].get("mime_type", "")).startswith("audio/") for p in first_parts if isinstance(p, dict)):
                instr = str(first_parts[0].get("text") or "")
                out_txt = "Hello world in English" if "translate" in instr.lower() else "Bonjour le monde"
                return SimpleNamespace(
                    text=out_txt,
                    candidates=[
                        SimpleNamespace(
                            finish_reason="STOP",
                            content=SimpleNamespace(
                                parts=[
                                    SimpleNamespace(
                                        text=out_txt,
                                        thought=False,
                                        inline_data=None,
                                        function_call=None,
                                    )
                                ]
                            ),
                        )
                    ],
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=50,
                        candidates_token_count=12,
                        thoughts_token_count=0,
                    ),
                )

        sys_inst = str(cfg.get("system_instruction") or "")
        reply = f"Google reply [sys={bool(sys_inst)}]"
        if "RATATOSK_SECRET_RULE" in sys_inst:
            reply += " +RULE_SEEN"
        if "RATATOSK_RAG_FACT" in sys_inst:
            reply += " +RAG_SEEN"
        return SimpleNamespace(
            text=reply,
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                text="Thinking carefully...",
                                thought=True,
                                inline_data=None,
                                function_call=None,
                            ),
                            SimpleNamespace(
                                text=reply,
                                thought=False,
                                inline_data=None,
                                function_call=None,
                            ),
                        ]
                    ),
                )
            ],
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=50,
                thoughts_token_count=20,
            ),
        )

    async def generate_content_stream(self, *, model: str, contents: Any, config: Any = None):
        self.calls.append({"method": "generate_content_stream", "model": model, "contents": contents, "config": config})

        async def _gen():
            yield SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason=None,
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text="step1 ",
                                    thought=True,
                                    inline_data=None,
                                    function_call=None,
                                ),
                                SimpleNamespace(
                                    text="Hello ",
                                    thought=False,
                                    inline_data=None,
                                    function_call=None,
                                ),
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=80,
                    candidates_token_count=10,
                    thoughts_token_count=5,
                ),
            )
            yield SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(
                                    text="from Gemini!",
                                    thought=False,
                                    inline_data=None,
                                    function_call=None,
                                )
                            ]
                        ),
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=80,
                    candidates_token_count=25,
                    thoughts_token_count=5,
                ),
            )

        return _gen()


class _FakeGoogleProvider(GoogleProvider):
    def __init__(self) -> None:
        super().__init__()
        self.fake_models = _FakeGoogleModels()
        self._fake_client = SimpleNamespace(aio=SimpleNamespace(models=self.fake_models))

    def is_available(self) -> bool:
        return True

    def _get_client(self):
        return self._fake_client

    async def list_models(self, force_update: bool = False):
        return {
            "gemini-3.1-flash-lite": {
                "id": "gemini-3.1-flash-lite",
                "display_name": "Gemini 3.1 Flash Lite",
                "tasks": ["text-generation"],
                "pricing": {"input_per_1m": 0.25, "output_per_1m": 1.50},
                "is_recommended": True,
                "rank": 1,
            },
            "gemini-3.1-flash-image": {
                "id": "gemini-3.1-flash-image",
                "display_name": "Gemini 3.1 Flash Image",
                "tasks": ["text-to-image"],
                "pricing": {"input_per_1m": 0.50, "output_per_1m": 30.0},
                "is_recommended": True,
                "rank": 1,
            },
            "gemini-2.5-flash-preview-tts": {
                "id": "gemini-2.5-flash-preview-tts",
                "display_name": "Gemini TTS",
                "tasks": ["text-to-speech"],
                "pricing": {"input_per_1m": 0.50, "output_per_1m": 10.0},
                "is_recommended": True,
                "rank": 1,
            },
        }


class TestOpenAICompatibleApiSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.admin = User(username="__ut_oai_admin__", is_active=True, is_admin=True)
        self.user = User(username="__ut_oai_user__", is_active=True, is_admin=False)
        self.created_key_ids: list[str] = []
        self.created_policy_ids: list[str] = []
        self.created_doc_ids: list[str] = []
        self.created_rule_ids: list[str] = []
        self.created_att_ids: list[str] = []

        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_oai_admin__", "__ut_oai_user__"])
                )
            )
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name == "__ut_oai_guest_pol__")
            )
            session.add_all([self.admin, self.user])
            await session.commit()
            await session.refresh(self.admin)
            await session.refresh(self.user)

        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.user_headers = {
            "Authorization": f"Bearer {create_access_token(self.user.id)}"
        }

        # Configure mock OpenAI-compatible provider with known pricing ($1000/1M tokens -> easy exact budget tests)
        self.oai_cfg = OpenAICompatibleProviderConfig(
            id="oai-mock",
            display_name="Mock Upstream OAI",
            base_url="http://mock-oai.local/v1",
            api_key="upstream-secret",
            engine_type="vllm",
            enabled=True,
            input_price_per_1m=1000.0,
            output_price_per_1m=1000.0,
        )
        self.upstream_calls: list[dict[str, Any]] = []

        def _mock_oai_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "qwen-test-7b", "object": "model"}]},
                )
            if path.endswith("/chat/completions"):
                body = json.loads(request.content.decode("utf-8"))
                self.upstream_calls.append(body)
                if body.get("stream"):
                    sse = (
                        'data: {"id":"up-1","object":"chat.completion.chunk","created":1,"model":"qwen-test-7b","choices":[{"index":0,"delta":{"role":"assistant","content":"Hi "},"finish_reason":null}]}\n\n'
                        'data: {"id":"up-1","object":"chat.completion.chunk","created":1,"model":"qwen-test-7b","choices":[{"index":0,"delta":{"content":"upstream!"},"finish_reason":"stop"}]}\n\n'
                        'data: {"id":"up-1","object":"chat.completion.chunk","created":1,"model":"qwen-test-7b","choices":[],"usage":{"prompt_tokens":200,"completion_tokens":300,"total_tokens":500}}\n\n'
                        "data: [DONE]\n\n"
                    )
                    return httpx.Response(
                        200,
                        content=sse.encode("utf-8"),
                        headers={"Content-Type": "text/event-stream"},
                    )
                return httpx.Response(
                    200,
                    json={
                        "id": "up-chat-1",
                        "object": "chat.completion",
                        "created": 1700000001,
                        "model": "qwen-test-7b",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "Hello from upstream Qwen!",
                                },
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 500,
                            "completion_tokens": 500,
                            "total_tokens": 1000,
                        },
                    },
                )
            return httpx.Response(404, json={"error": "not found"})

        self._mock_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_oai_handler)
        )
        self.mock_oai_provider = OpenAICompatibleProvider(
            self.oai_cfg,
            http_client=self._mock_http_client,
        )
        self.fake_google = _FakeGoogleProvider()

        self._orig_subproviders = list(provider._subproviders)
        self._orig_models_cache = dict(provider._models_cache)
        self._ensure_fresh_patcher = patch.object(
            provider, "_ensure_providers_fresh", lambda: None
        )
        self._ensure_fresh_patcher.start()
        provider._subproviders = [self.fake_google, self.mock_oai_provider]
        provider._models_cache.clear()

        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self._mock_http_client.aclose()
        self._ensure_fresh_patcher.stop()
        provider._subproviders = self._orig_subproviders
        provider._models_cache = self._orig_models_cache

        uids = [self.admin.id, self.user.id]
        async with async_session_maker() as session:
            if self.created_key_ids:
                await session.execute(
                    delete(UsageLog).where(UsageLog.api_key_id.in_(self.created_key_ids))
                )
                await session.execute(
                    delete(ApiKey).where(ApiKey.id.in_(self.created_key_ids))
                )
            await session.execute(
                delete(UsageLog).where(UsageLog.user_id.in_(uids))
            )
            await session.execute(
                delete(ApiKey).where(
                    or_(
                        ApiKey.user_id.in_(uids),
                        ApiKey.created_by_user_id.in_(uids),
                    )
                )
            )
            if self.created_doc_ids:
                await session.execute(
                    delete(Document).where(Document.id.in_(self.created_doc_ids))
                )
            if self.created_rule_ids:
                await session.execute(
                    delete(Rule).where(Rule.id.in_(self.created_rule_ids))
                )
            if self.created_att_ids:
                await session.execute(
                    delete(Attachment).where(Attachment.id.in_(self.created_att_ids))
                )
            await session.execute(
                delete(Attachment).where(
                    or_(
                        Attachment.user_id.in_(uids),
                        Attachment.source.like("openai_file:key_%"),
                    )
                )
            )
            if self.created_policy_ids:
                await session.execute(
                    delete(AccessPolicy).where(
                        AccessPolicy.id.in_(self.created_policy_ids)
                    )
                )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.commit()
        await engine.dispose()

    # ==================== 1. REVOLUT VIRTUAL CARDS & GUEST KEYS ====================

    async def test_01_revolut_virtual_cards_crud_guest_freeze_revoke_and_topup(self) -> None:
        # Non-admin cannot issue standalone guest card
        r_forbid = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "Unauthorized Guest", "is_guest": True},
        )
        self.assertEqual(r_forbid.status_code, 403)

        # Admin issues a standalone guest virtual card (NO Ratatosk user account!)
        r_guest = await self.client.post(
            "/api-keys",
            headers=self.admin_headers,
            json={
                "name": "Carte Cadeau Mamie",
                "is_guest": True,
                "guest_name": "Mamie",
                "max_total_cost_usd": 2.0,
                "allowed_models": ["oai-mock/*"],
            },
        )
        self.assertEqual(r_guest.status_code, 200, r_guest.text)
        guest_card = r_guest.json()
        self.created_key_ids.append(guest_card["id"])
        self.assertTrue(guest_card["is_guest"])
        self.assertIsNone(guest_card["user_id"])
        self.assertEqual(guest_card["status"], "active")
        self.assertTrue(guest_card["api_key"].startswith("rk_live_"))
        guest_secret = guest_card["api_key"]
        guest_headers = {"Authorization": f"Bearer {guest_secret}"}

        # Secret is never shown again on list/detail
        r_list = await self.client.get(
            "/api-keys/list", headers=self.admin_headers, params={"only_guests": True}
        )
        self.assertEqual(r_list.status_code, 200)
        listed = next(k for k in r_list.json() if k["id"] == guest_card["id"])
        self.assertNotIn("api_key", listed)
        self.assertEqual(listed["guest_name"], "Mamie")

        # Guest card authenticates on /v1/models and ONLY sees allowed models
        r_models = await self.client.get("/v1/models", headers=guest_headers)
        self.assertEqual(r_models.status_code, 200, r_models.text)
        model_ids = [m["id"] for m in r_models.json()["data"]]
        self.assertIn("oai-mock/qwen-test-7b", model_ids)
        self.assertNotIn("gemini-3.1-flash-lite", model_ids)

        # Calling a non-allowed model returns 403 in OpenAI error envelope
        r_blocked = await self.client.post(
            "/v1/chat/completions",
            headers=guest_headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        self.assertEqual(r_blocked.status_code, 403)
        self.assertEqual(r_blocked.json()["error"]["code"], "model_not_allowed")

        # Freeze card (Revolut instant freeze) -> 403 api_key_frozen
        r_freeze = await self.client.post(
            f"/api-keys/{guest_card['id']}/freeze", headers=self.admin_headers
        )
        self.assertEqual(r_freeze.status_code, 200)
        self.assertEqual(r_freeze.json()["status"], "frozen")

        r_frozen_call = await self.client.get("/v1/models", headers=guest_headers)
        self.assertEqual(r_frozen_call.status_code, 403)
        self.assertEqual(r_frozen_call.json()["error"]["code"], "api_key_frozen")

        # Unfreeze + Top-up budget (+$3.00 -> $5.00)
        r_unfreeze = await self.client.post(
            f"/api-keys/{guest_card['id']}/unfreeze", headers=self.admin_headers
        )
        self.assertEqual(r_unfreeze.status_code, 200)
        self.assertEqual(r_unfreeze.json()["status"], "active")

        r_topup = await self.client.patch(
            f"/api-keys/{guest_card['id']}",
            headers=self.admin_headers,
            json={"add_budget_usd": 3.0},
        )
        self.assertEqual(r_topup.status_code, 200)
        self.assertAlmostEqual(r_topup.json()["max_total_cost_usd"], 5.0, places=4)

        # Permanent revoke -> 401 api_key_revoked and cannot be unfrozen
        r_rev = await self.client.post(
            f"/api-keys/{guest_card['id']}/revoke", headers=self.admin_headers
        )
        self.assertEqual(r_rev.status_code, 200)
        self.assertEqual(r_rev.json()["status"], "revoked")

        r_after_rev = await self.client.get("/v1/models", headers=guest_headers)
        self.assertEqual(r_after_rev.status_code, 401)
        self.assertEqual(r_after_rev.json()["error"]["code"], "api_key_revoked")

        r_bad_unfreeze = await self.client.post(
            f"/api-keys/{guest_card['id']}/unfreeze", headers=self.admin_headers
        )
        self.assertEqual(r_bad_unfreeze.status_code, 409)

    # ==================== 2. DISPOSABLE CARD & BUDGET ENFORCEMENT ====================

    async def test_02_disposable_single_use_card_and_budget_enforcement(self) -> None:
        # 2a. Disposable single-use card (`rk_once_...`) auto-revokes after 1 call
        r_disp = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "One-Shot Embed", "is_disposable": True},
        )
        self.assertEqual(r_disp.status_code, 200)
        disp = r_disp.json()
        self.created_key_ids.append(disp["id"])
        self.assertTrue(disp["api_key"].startswith("rk_once_"))
        self.assertEqual(disp["max_requests"], 1)
        disp_headers = {"Authorization": f"Bearer {disp['api_key']}"}

        r_1 = await self.client.post(
            "/v1/embeddings",
            headers=disp_headers,
            json={"model": "ratatosk/local-embed-v1", "input": "hello world"},
        )
        self.assertEqual(r_1.status_code, 200, r_1.text)

        # Second call immediately fails because card auto-revoked!
        r_2 = await self.client.post(
            "/v1/embeddings",
            headers=disp_headers,
            json={"model": "ratatosk/local-embed-v1", "input": "second try"},
        )
        self.assertEqual(r_2.status_code, 401)
        self.assertEqual(r_2.json()["error"]["code"], "api_key_revoked")

        # 2b. Lifetime budget enforcement ($0.50 cap; mock upstream costs $1.00 for 1000 tokens)
        r_budget = await self.client.post(
            "/api-keys",
            headers=self.admin_headers,
            json={
                "name": "Guest $0.50 Cap",
                "is_guest": True,
                "max_total_cost_usd": 0.50,
            },
        )
        self.assertEqual(r_budget.status_code, 200)
        b_card = r_budget.json()
        self.created_key_ids.append(b_card["id"])
        b_headers = {"Authorization": f"Bearer {b_card['api_key']}"}

        # First call succeeds (500 in + 500 out @ $1000/1M = $1.00 -> exceeds $0.50 cap for next call)
        r_ok = await self.client.post(
            "/v1/chat/completions",
            headers=b_headers,
            json={
                "model": "oai-mock/qwen-test-7b",
                "messages": [{"role": "user", "content": "test cost"}],
            },
        )
        self.assertEqual(r_ok.status_code, 200, r_ok.text)
        self.assertAlmostEqual(float(r_ok.headers["x-ratatosk-cost-usd"]), 1.0, places=4)
        self.assertAlmostEqual(
            float(r_ok.headers["x-ratatosk-budget-remaining-usd"]), 0.0, places=4
        )

        # Second call blocked with 429 insufficient_quota
        r_quota = await self.client.post(
            "/v1/chat/completions",
            headers=b_headers,
            json={
                "model": "oai-mock/qwen-test-7b",
                "messages": [{"role": "user", "content": "over budget"}],
            },
        )
        self.assertEqual(r_quota.status_code, 429)
        self.assertEqual(r_quota.json()["error"]["type"], "insufficient_quota")

        # Card detail & usage summary accurately report the $1.00 guest spend
        r_detail = await self.client.get(
            f"/api-keys/{b_card['id']}", headers=self.admin_headers
        )
        self.assertEqual(r_detail.status_code, 200)
        detail = r_detail.json()
        self.assertEqual(detail["status"], "exhausted")
        self.assertAlmostEqual(detail["spent_usd"], 1.0, places=4)
        self.assertAlmostEqual(detail["usage_summary"]["cost_usd"], 1.0, places=4)

        # 2c. Admin personal card with model restriction STILL enforces card restriction
        r_adm_card = await self.client.post(
            "/api-keys",
            headers=self.admin_headers,
            json={"name": "Admin Scoped", "allowed_models": ["gemini-3.1-flash-lite"]},
        )
        self.assertEqual(r_adm_card.status_code, 200)
        adm_card = r_adm_card.json()
        self.created_key_ids.append(adm_card["id"])
        r_adm_deny = await self.client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {adm_card['api_key']}"},
            json={
                "model": "oai-mock/qwen-test-7b",
                "messages": [{"role": "user", "content": "blocked"}],
            },
        )
        self.assertEqual(r_adm_deny.status_code, 403)

    # ==================== 3. CHAT / STREAM / TOOLS / VISION / COMPLETIONS / RESPONSES ====================

    async def test_03_chat_completions_google_and_openai_stream_tools_vision_structured(self) -> None:
        r_key = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "Dev Key"},
        )
        key_data = r_key.json()
        self.created_key_ids.append(key_data["id"])
        headers = {"Authorization": f"Bearer {key_data['api_key']}"}

        # 3a. Google non-stream with vision data-URI + reasoning_content
        png_b64 = base64.b64encode(_make_tiny_png()).decode("ascii")
        r_g = await self.client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe image"},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{png_b64}"},
                            },
                        ],
                    }
                ],
            },
        )
        self.assertEqual(r_g.status_code, 200, r_g.text)
        g_body = r_g.json()
        self.assertEqual(g_body["object"], "chat.completion")
        self.assertIn("Google reply", g_body["choices"][0]["message"]["content"])
        self.assertEqual(
            g_body["choices"][0]["message"]["reasoning_content"], "Thinking carefully..."
        )
        self.assertEqual(g_body["usage"]["prompt_tokens"], 100)
        self.assertEqual(
            g_body["usage"]["completion_tokens_details"]["reasoning_tokens"], 20
        )

        # 3b. Google tool calling -> authentic OpenAI tool_calls
        r_tools = await self.client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "Weather in Paris?"}],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_weather",
                            "description": "Get city weather",
                            "parameters": {
                                "type": "object",
                                "properties": {"city": {"type": "string"}},
                                "required": ["city"],
                            },
                        },
                    }
                ],
                "tool_choice": "auto",
            },
        )
        self.assertEqual(r_tools.status_code, 200, r_tools.text)
        t_choice = r_tools.json()["choices"][0]
        self.assertEqual(t_choice["finish_reason"], "tool_calls")
        self.assertEqual(
            t_choice["message"]["tool_calls"][0]["function"]["name"], "get_weather"
        )
        self.assertEqual(
            json.loads(t_choice["message"]["tool_calls"][0]["function"]["arguments"]),
            {"city": "Paris"},
        )

        # 3c. Google structured output (json_schema)
        r_json = await self.client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "Give answer"}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "Answer",
                        "schema": {
                            "type": "object",
                            "properties": {"answer": {"type": "integer"}},
                        },
                    },
                },
            },
        )
        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(
            json.loads(r_json.json()["choices"][0]["message"]["content"]), {"answer": 42}
        )

        # 3d. Google SSE streaming with stream_options.include_usage=True
        r_stream = await self.client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "Stream!"}],
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        )
        self.assertEqual(r_stream.status_code, 200)
        sse_lines = [
            ln[6:] for ln in r_stream.text.splitlines() if ln.startswith("data: ")
        ]
        self.assertEqual(sse_lines[-1], "[DONE]")
        chunks = [json.loads(x) for x in sse_lines[:-1]]
        combined = "".join(
            (c["choices"][0]["delta"].get("content") or "")
            for c in chunks
            if c.get("choices")
        )
        self.assertEqual(combined, "Hello from Gemini!")
        self.assertTrue(any(c.get("usage", {}).get("prompt_tokens") == 80 for c in chunks))

        # 3e. Upstream OpenAI-compatible SSE streaming
        r_oai_stream = await self.client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "oai-mock/qwen-test-7b",
                "messages": [{"role": "user", "content": "Stream upstream"}],
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        )
        self.assertEqual(r_oai_stream.status_code, 200)
        self.assertIn("upstream!", r_oai_stream.text)
        self.assertIn("data: [DONE]", r_oai_stream.text)

        # 3f. Legacy /v1/completions + modern /v1/responses
        r_cmpl = await self.client.post(
            "/v1/completions",
            headers=headers,
            json={"model": "oai-mock/qwen-test-7b", "prompt": "Say hello"},
        )
        self.assertEqual(r_cmpl.status_code, 200, r_cmpl.text)
        self.assertEqual(r_cmpl.json()["object"], "text_completion")
        self.assertEqual(
            r_cmpl.json()["choices"][0]["text"], "Hello from upstream Qwen!"
        )

        r_resp = await self.client.post(
            "/v1/responses",
            headers=headers,
            json={
                "model": "gemini-3.1-flash-lite",
                "instructions": "Be brief",
                "input": "Hello Responses API",
            },
        )
        self.assertEqual(r_resp.status_code, 200, r_resp.text)
        resp_json = r_resp.json()
        self.assertEqual(resp_json["object"], "response")
        self.assertIn("Google reply", resp_json["output_text"])

    # ==================== 4. OPT-IN RATATOSK CONTEXT (RAG & RULES) ====================

    async def test_04_opt_in_ratatosk_context_enrichment_rag_and_rules(self) -> None:
        # Create a personal rule & personal RAG doc for `self.user`
        r_rule = await self.client.post(
            "/db/rules",
            headers=self.user_headers,
            json={
                "name": "ut-oai-secret-rule",
                "content": "Always mention RATATOSK_SECRET_RULE.",
                "trigger_mode": "always",
            },
        )
        self.assertEqual(r_rule.status_code, 200, r_rule.text)
        self.created_rule_ids.append(r_rule.json()["id"])

        r_doc = await self.client.post(
            "/db/documents/text",
            headers=self.user_headers,
            json={
                "filename": "ratatosk_notes.md",
                "content": "Important knowledge fact: RATATOSK_RAG_FACT is stored in Ratatosk RAG.",
            },
        )
        self.assertEqual(r_doc.status_code, 200, r_doc.text)
        self.created_doc_ids.append(r_doc.json()["id"])

        # Card with allow_ratatosk_context=False rejects opt-in context, stays pure stateless otherwise
        r_strict = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "Pure Proxy Card", "allow_ratatosk_context": False},
        )
        strict_card = r_strict.json()
        self.created_key_ids.append(strict_card["id"])
        strict_h = {"Authorization": f"Bearer {strict_card['api_key']}"}

        r_deny_ctx = await self.client.post(
            "/v1/chat/completions",
            headers=strict_h,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "Hello"}],
                "ratatosk": {"use_rules": True},
            },
        )
        self.assertEqual(r_deny_ctx.status_code, 403)
        self.assertEqual(r_deny_ctx.json()["error"]["code"], "ratatosk_context_disabled")

        r_pure = await self.client.post(
            "/v1/chat/completions",
            headers=strict_h,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )
        self.assertEqual(r_pure.status_code, 200)
        self.assertNotIn("RULE_SEEN", r_pure.json()["choices"][0]["message"]["content"])

        # Card with allow_ratatosk_context=True injects rules & RAG when explicitly requested
        r_ctx = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "Ratatosk Enriched Card", "allow_ratatosk_context": True},
        )
        ctx_card = r_ctx.json()
        self.created_key_ids.append(ctx_card["id"])
        ctx_h = {"Authorization": f"Bearer {ctx_card['api_key']}"}

        r_enriched = await self.client.post(
            "/v1/chat/completions",
            headers=ctx_h,
            json={
                "model": "gemini-3.1-flash-lite",
                "messages": [
                    {"role": "user", "content": "What is RATATOSK_RAG_FACT in Ratatosk RAG?"}
                ],
                "ratatosk": {"use_rules": True, "use_rag": True, "rag_top_k": 3},
            },
        )
        self.assertEqual(r_enriched.status_code, 200, r_enriched.text)
        enriched_txt = r_enriched.json()["choices"][0]["message"]["content"]
        self.assertIn("+RULE_SEEN", enriched_txt)
        self.assertIn("+RAG_SEEN", enriched_txt)

    # ==================== 5. EMBEDDINGS, IMAGES, TTS, AUDIO STT & FILES ====================

    async def test_05_embeddings_images_tts_audio_transcriptions_and_files(self) -> None:
        r_key = await self.client.post(
            "/api-keys",
            headers=self.user_headers,
            json={"name": "Multimodal Key"},
        )
        card = r_key.json()
        self.created_key_ids.append(card["id"])
        headers = {"Authorization": f"Bearer {card['api_key']}"}

        # 5a. Embeddings (float + base64 packed float32)
        r_emb = await self.client.post(
            "/v1/embeddings",
            headers=headers,
            json={
                "model": "ratatosk/local-embed-v1",
                "input": ["alpha", "beta"],
                "dimensions": 64,
                "encoding_format": "base64",
            },
        )
        self.assertEqual(r_emb.status_code, 200, r_emb.text)
        emb_data = r_emb.json()["data"]
        self.assertEqual(len(emb_data), 2)
        raw_floats = base64.b64decode(emb_data[0]["embedding"])
        unpacked = struct.unpack(f"<{len(raw_floats) // 4}f", raw_floats)
        self.assertEqual(len(unpacked), 64)

        # 5b. Images generations (`b64_json` and `url`)
        r_img_b64 = await self.client.post(
            "/v1/images/generations",
            headers=headers,
            json={"prompt": "A glowing squirrel in a neon forest", "size": "1792x1024"},
        )
        self.assertEqual(r_img_b64.status_code, 200, r_img_b64.text)
        img_bytes = base64.b64decode(r_img_b64.json()["data"][0]["b64_json"])
        self.assertTrue(img_bytes.startswith(b"\x89PNG"))

        r_img_url = await self.client.post(
            "/v1/images/generations",
            headers=headers,
            json={"prompt": "Stored image", "response_format": "url"},
        )
        self.assertEqual(r_img_url.status_code, 200, r_img_url.text)
        img_url = r_img_url.json()["data"][0]["url"]
        self.assertIn("/db/attachments/full?attachment_id=", img_url)
        self.created_att_ids.append(img_url.split("attachment_id=")[-1])

        # 5c. Audio speech (TTS) -> PCM16 auto-wrapped as RIFF WAV
        r_tts = await self.client.post(
            "/v1/audio/speech",
            headers=headers,
            json={"input": "Bonjour Ratatosk", "voice": "alloy", "response_format": "wav"},
        )
        self.assertEqual(r_tts.status_code, 200, r_tts.text)
        self.assertEqual(r_tts.headers["content-type"], "audio/wav")
        self.assertTrue(r_tts.content.startswith(b"RIFF"))

        # 5d. Audio transcriptions (json & text) + translations (verbose_json)
        wav_bytes = r_tts.content
        r_stt = await self.client.post(
            "/v1/audio/transcriptions",
            headers=headers,
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            data={"model": "gemini-3.1-flash-lite", "language": "fr"},
        )
        self.assertEqual(r_stt.status_code, 200, r_stt.text)
        self.assertEqual(r_stt.json()["text"], "Bonjour le monde")

        r_trans = await self.client.post(
            "/v1/audio/translations",
            headers=headers,
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            data={"model": "gemini-3.1-flash-lite", "response_format": "verbose_json"},
        )
        self.assertEqual(r_trans.status_code, 200, r_trans.text)
        self.assertEqual(r_trans.json()["task"], "translate")
        self.assertEqual(r_trans.json()["text"], "Hello world in English")

        # 5e. Files API upload / list / retrieve / content / isolation / delete
        r_up = await self.client.post(
            "/v1/files",
            headers=headers,
            files={"file": ("notes.txt", b"hello openai files", "text/plain")},
            data={"purpose": "user_data"},
        )
        self.assertEqual(r_up.status_code, 200, r_up.text)
        f_obj = r_up.json()
        self.assertTrue(f_obj["id"].startswith("file-"))
        self.assertEqual(f_obj["filename"], "notes.txt")
        self.created_att_ids.append(f_obj["id"].removeprefix("file-"))

        r_flist = await self.client.get("/v1/files", headers=headers)
        self.assertEqual(r_flist.status_code, 200)
        self.assertTrue(any(f["id"] == f_obj["id"] for f in r_flist.json()["data"]))

        r_fcontent = await self.client.get(
            f"/v1/files/{f_obj['id']}/content", headers=headers
        )
        self.assertEqual(r_fcontent.status_code, 200)
        self.assertEqual(r_fcontent.content, b"hello openai files")

        # Guest card cannot read user's file (403)
        r_gkey = await self.client.post(
            "/api-keys",
            headers=self.admin_headers,
            json={"name": "Isolated Guest", "is_guest": True},
        )
        g_card = r_gkey.json()
        self.created_key_ids.append(g_card["id"])
        r_g_forbid = await self.client.get(
            f"/v1/files/{f_obj['id']}/content",
            headers={"Authorization": f"Bearer {g_card['api_key']}"},
        )
        self.assertEqual(r_g_forbid.status_code, 403)

        r_fdel = await self.client.delete(f"/v1/files/{f_obj['id']}", headers=headers)
        self.assertEqual(r_fdel.status_code, 200)
        self.assertTrue(r_fdel.json()["deleted"])

        # 5f. Policy capability block on guest card (generate_image disabled -> 403)
        r_pol = await self.client.post(
            "/db/policies",
            headers=self.admin_headers,
            json={
                "name": "__ut_oai_guest_pol__",
                "rules": {"capabilities.generate_image": False},
            },
        )
        self.assertEqual(r_pol.status_code, 200, r_pol.text)
        pol_id = r_pol.json()["id"]
        self.created_policy_ids.append(pol_id)

        r_g_pol = await self.client.post(
            "/api-keys",
            headers=self.admin_headers,
            json={"name": "No-Image Guest", "is_guest": True, "policy_id": pol_id},
        )
        gp_card = r_g_pol.json()
        self.created_key_ids.append(gp_card["id"])

        r_img_block = await self.client.post(
            "/v1/images/generations",
            headers={"Authorization": f"Bearer {gp_card['api_key']}"},
            json={"prompt": "blocked image"},
        )
        self.assertEqual(r_img_block.status_code, 403)
        self.assertEqual(r_img_block.json()["error"]["code"], "capability_disabled")
