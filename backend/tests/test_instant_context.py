import unittest

import httpx

from ratatosk.endpoints.chat.models import ChatRequest
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.instant_context import (
    InstantContext,
    InstantDevice,
    InstantLocation,
    _weather_cache,
    build_instant_context_block,
)


class TestInstantContextSuite(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        _weather_cache.clear()

    async def test_01_empty_instant_context_returns_empty_string(self) -> None:
        self.assertEqual(await build_instant_context_block(None), "")
        self.assertEqual(await build_instant_context_block(InstantContext()), "")

    async def test_02_all_six_options_and_iso_normalization(self) -> None:
        ctx = InstantContext(
            local_datetime="2026-11-19T22:02:49+01:00",
            timezone="Europe/Paris",
            location=InstantLocation(
                street="12 Rue de la République",
                postal_code="69002",
                city="Lyon",
                region="Auvergne-Rhône-Alpes",
                country="France",
                latitude=45.76404,
                longitude=4.83566,
            ),
            weather="9°C, Light rain",
            device=InstantDevice(os="Linux", form_factor="desktop"),
            ui_locale="fr",
            clipboard="Traceback (most recent call last):\n  ValueError: boom",
        )
        block = await build_instant_context_block(ctx)

        self.assertTrue(block.startswith("<instant_context>\n"))
        self.assertTrue(block.endswith("\n</instant_context>"))
        # Seconds (:49) stripped to preserve prompt prefix cache
        self.assertIn(
            "- Current local date & time: Thursday, 2026-11-19 22:02 (Europe/Paris)",
            block,
        )
        self.assertIn(
            "- User location: 12 Rue de la République, 69002 Lyon, Auvergne-Rhône-Alpes, France (45.76404, 4.83566)",
            block,
        )
        self.assertIn("- Current local weather: 9°C, Light rain", block)
        self.assertIn("- Client device: Linux • desktop", block)
        self.assertIn("- App interface language: fr", block)
        self.assertIn(
            "<user_clipboard>\nTraceback (most recent call last):\n  ValueError: boom\n</user_clipboard>",
            block,
        )

    async def test_03_open_meteo_weather_lookup_and_cache(self) -> None:
        call_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(
                200,
                json={
                    "current": {
                        "temperature_2m": 14.2,
                        "apparent_temperature": 13.0,
                        "weather_code": 2,
                        "wind_speed_10m": 11.5,
                    }
                },
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as mock_client:
            ctx = InstantContext(
                location=InstantLocation(latitude=48.8566, longitude=2.3522),
                include_weather=True,
            )
            block_1 = await build_instant_context_block(ctx, http_client=mock_client)
            block_2 = await build_instant_context_block(ctx, http_client=mock_client)

        self.assertEqual(call_count, 1)  # Second call served from 20m cache
        self.assertIn(
            "14.2°C (feels like 13.0°C), Partly cloudy, wind 11.5 km/h",
            block_1,
        )
        self.assertEqual(block_1, block_2)

    async def test_04_chat_request_and_prompt_end_placement(self) -> None:
        req = ChatRequest.model_validate(
            {
                "model": "gemini-4-carbon",
                "messages": [{"role": "user", "content": "What should I wear today?"}],
                "instant_context": {
                    "local_datetime": "2026-11-19T08:15:33-05:00",
                    "timezone": "America/Montreal",
                    "device": {"os": "Android", "form_factor": "mobile"},
                },
            }
        )
        self.assertIsNotNone(req.instant_context)
        instant_str = await build_instant_context_block(req.instant_context)

        gp = object.__new__(GoogleProvider)
        _, final_sys = gp._adapt_context_for_google(
            {
                "System prompts": "# CORE IDENTITY",
                "history": [],
                "conversation title": "Morning Plan",
                "AI notes": "Planning outdoor walk.",
                "instant_context": instant_str,
            },
            [{"role": "user", "content": "What should I wear today?"}],
        )

        self.assertIsNotNone(final_sys)
        assert final_sys is not None
        # Verify strict ordering: static system prompts -> conversation_context -> instant_context last
        idx_core = final_sys.index("# CORE IDENTITY")
        idx_conv = final_sys.index("<conversation_context>")
        idx_inst = final_sys.index("<instant_context>")
        self.assertLess(idx_core, idx_conv)
        self.assertLess(idx_conv, idx_inst)
        self.assertIn("Thursday, 2026-11-19 08:15 (America/Montreal)", final_sys)
        self.assertIn("Android • mobile", final_sys)


if __name__ == "__main__":
    unittest.main()
