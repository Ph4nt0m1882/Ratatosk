import time
from datetime import datetime
from typing import Literal

import httpx
from pydantic import BaseModel, Field

WEATHER_CACHE_TTL_SECONDS = 1200.0  # 20 minutes
MAX_CLIPBOARD_CHARS = 12_000

_weather_cache: dict[tuple[float, float], tuple[float, str]] = {}
_geocode_cache: dict[str, tuple[float, tuple[float, float, str]]] = {}

WMO_WEATHER_DESCRIPTIONS: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


class InstantLocation(BaseModel):
    street: str | None = Field(default=None, max_length=180)
    postal_code: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)


class InstantDevice(BaseModel):
    os: str | None = Field(default=None, max_length=64)
    form_factor: Literal["desktop", "mobile", "tablet", "web"] | None = None


class InstantContext(BaseModel):
    """Client-provided live situational context at instant T (all fields opt-in)."""

    local_datetime: str | None = Field(default=None, max_length=80)
    timezone: str | None = Field(default=None, max_length=64)
    location: InstantLocation | None = None
    include_weather: bool = False
    weather: str | None = Field(default=None, max_length=200)
    device: InstantDevice | None = None
    ui_locale: str | None = Field(default=None, max_length=16)
    clipboard: str | None = Field(default=None, max_length=MAX_CLIPBOARD_CHARS)


def _format_datetime_for_prompt(
    raw_dt: str | None, timezone_name: str | None
) -> str | None:
    """Normalize ISO-8601 timestamps to 'Weekday, YYYY-MM-DD HH:MM' to preserve prefix caching."""
    clean_tz = (timezone_name or "").strip()
    if not raw_dt or not raw_dt.strip():
        return f"Timezone: {clean_tz}" if clean_tz else None

    text = raw_dt.strip()
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        formatted = dt.strftime("%A, %Y-%m-%d %H:%M")
        if clean_tz:
            return f"{formatted} ({clean_tz})"
        if dt.tzinfo is not None:
            offset = dt.strftime("%z")
            if len(offset) == 5:
                offset = f"UTC{offset[:3]}:{offset[3:]}"
            return f"{formatted} ({offset})"
        return formatted
    except ValueError:
        return f"{text} ({clean_tz})" if clean_tz and clean_tz not in text else text


def _format_location_line(loc: InstantLocation) -> str | None:
    city_part = " ".join(
        p.strip() for p in (loc.postal_code, loc.city) if p and p.strip()
    )
    parts = [
        p.strip()
        for p in (loc.street, city_part or None, loc.region, loc.country)
        if p and p.strip()
    ]
    coords = (
        f"{loc.latitude:.5f}, {loc.longitude:.5f}"
        if loc.latitude is not None and loc.longitude is not None
        else None
    )
    if parts and coords:
        return f"{', '.join(parts)} ({coords})"
    if parts:
        return ", ".join(parts)
    if coords:
        return coords
    return None


async def _resolve_coordinates_from_city(
    loc: InstantLocation,
    client: httpx.AsyncClient,
) -> tuple[float, float, str] | None:
    query_parts = [p.strip() for p in (loc.city, loc.country) if p and p.strip()]
    if not query_parts:
        return None
    query = ", ".join(query_parts)
    cache_key = query.lower()
    now = time.monotonic()

    cached = _geocode_cache.get(cache_key)
    if cached and (now - cached[0]) < WEATHER_CACHE_TTL_SECONDS:
        return cached[1]

    resp = await client.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": loc.city or query, "count": 1, "format": "json"},
    )
    resp.raise_for_status()
    results = resp.json().get("results") or []
    if not results:
        return None
    first = results[0]
    lat = float(first["latitude"])
    lon = float(first["longitude"])
    resolved_label = ", ".join(
        str(x) for x in (first.get("name"), first.get("country")) if x
    )
    val = (lat, lon, resolved_label)
    _geocode_cache[cache_key] = (now, val)
    return val


async def fetch_live_weather(
    loc: InstantLocation,
    http_client: httpx.AsyncClient | None = None,
) -> str | None:
    """Fetch current weather from Open-Meteo with a 20-minute coordinate cache."""
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=3.5)
    try:
        lat = loc.latitude
        lon = loc.longitude
        if lat is None or lon is None:
            geocoded = await _resolve_coordinates_from_city(loc, client)
            if geocoded is None:
                return None
            lat, lon, _ = geocoded

        key = (round(lat, 2), round(lon, 2))
        now = time.monotonic()
        cached = _weather_cache.get(key)
        if cached and (now - cached[0]) < WEATHER_CACHE_TTL_SECONDS:
            return cached[1]

        resp = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": key[0],
                "longitude": key[1],
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            },
        )
        resp.raise_for_status()
        current = resp.json().get("current") or {}
        temp = current.get("temperature_2m")
        feels = current.get("apparent_temperature")
        code = current.get("weather_code")
        wind = current.get("wind_speed_10m")

        if temp is None:
            return None

        condition = WMO_WEATHER_DESCRIPTIONS.get(
            int(code) if code is not None else -1, "Unknown conditions"
        )
        summary = f"{temp}°C"
        if feels is not None:
            summary += f" (feels like {feels}°C)"
        summary += f", {condition}"
        if wind is not None:
            summary += f", wind {wind} km/h"

        _weather_cache[key] = (now, summary)
        return summary
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
    finally:
        if owns_client:
            await client.aclose()


async def build_instant_context_block(
    instant: InstantContext | None,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """Build the `<instant_context>` prompt block from opt-in client signals.

    Returns an empty string when `instant` is None or contains no active fields.
    """
    if instant is None:
        return ""

    lines: list[str] = []

    # 1. Local Date, Time & Timezone
    dt_line = _format_datetime_for_prompt(
        instant.local_datetime, instant.timezone
    )
    if dt_line:
        lines.append(f"- Current local date & time: {dt_line}")

    # 2. Geolocation
    if instant.location is not None:
        loc_line = _format_location_line(instant.location)
        if loc_line:
            lines.append(f"- User location: {loc_line}")

    # 3. Local Weather (explicit client string or Open-Meteo lookup from location)
    weather_str = (instant.weather or "").strip() or None
    if weather_str is None and instant.include_weather and instant.location is not None:
        weather_str = await fetch_live_weather(
            instant.location, http_client=http_client
        )
    if weather_str:
        lines.append(f"- Current local weather: {weather_str}")

    # 4. Device & OS
    if instant.device is not None:
        dev_parts = [
            p.strip()
            for p in (instant.device.os, instant.device.form_factor)
            if p and p.strip()
        ]
        if dev_parts:
            lines.append(f"- Client device: {' • '.join(dev_parts)}")

    # 5. UI Locale fallback hint
    if instant.ui_locale and instant.ui_locale.strip():
        loc_code = instant.ui_locale.strip()
        lines.append(
            f"- App interface language: {loc_code} "
            "(always reply in the language of the user's message; use this only when the message has no natural-language text)"
        )

    # 6. Active Clipboard snapshot (fenced as untrusted data)
    clipboard_block = ""
    if instant.clipboard and instant.clipboard.strip():
        clipped = instant.clipboard[:MAX_CLIPBOARD_CHARS]
        clipboard_block = (
            "\n<user_clipboard>\n"
            f"{clipped}\n"
            "</user_clipboard>"
        )

    if not lines and not clipboard_block:
        return ""

    body = "\n".join(lines) + clipboard_block
    return f"<instant_context>\n{body}\n</instant_context>"
