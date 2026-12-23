"""Community-driven AI model pricing & metadata catalog (models.dev + LiteLLM).

Replaces bespoke self-hosted model scrapers by combining:
1. Live model discovery directly from each provider's API (`models.list()` / `/v1/models`)
2. Lightweight disk-cached community metadata & pricing (`models.dev/api.json` and
   `BerriAI/litellm` `model_prices_and_context_window.json`) fetched via `httpx`
   with ETag conditional requests and zero heavy SDK dependencies.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ratatosk.core.config import settings

logger = logging.getLogger(__name__)

MODELS_DEV_URL = "https://models.dev/api.json"
MODELS_DEV_LOGO_URL_TEMPLATE = "https://models.dev/logos/{slug}.svg"
LOBE_ICONS_SVG_BASE = (
    "https://raw.githubusercontent.com/lobehub/lobe-icons/master/"
    "packages/static-svg/icons"
)
LITELLM_PRICES_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json"
)
CATALOG_REFRESH_TTL_SECONDS = 6 * 3600.0  # Refresh at most every 6h unless forced
LOGO_CACHE_TTL_SECONDS = 7 * 24 * 3600.0  # Refresh provider SVG logos weekly
_SAFE_LOGO_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")

_LOCAL_ENGINE_TYPES = frozenset({"ollama", "vllm", "llama_cpp", "lmstudio"})

# Map remote base_url hostnames -> canonical provider slug used by models.dev / LiteLLM
_HOST_TO_PROVIDER: dict[str, str] = {
    "generativelanguage.googleapis.com": "google",
    "aiplatform.googleapis.com": "google",
    "api.openai.com": "openai",
    "api.anthropic.com": "anthropic",
    "api.mistral.ai": "mistral",
    "codestral.mistral.ai": "mistral",
    "api.groq.com": "groq",
    "api.deepseek.com": "deepseek",
    "api.x.ai": "xai",
    "openrouter.ai": "openrouter",
    "api.together.xyz": "togetherai",
    "api.fireworks.ai": "fireworks-ai",
    "api.cohere.com": "cohere",
    "api.perplexity.ai": "perplexity",
    "api.cerebras.ai": "cerebras",
    "api.sambanova.ai": "sambanova",
}

_PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
    "google_ai_studio": "google",
    "google-ai-studio": "google",
    "vertex": "google",
    "vertex_ai": "google",
    "claude": "anthropic",
    "together": "togetherai",
    "together_ai": "togetherai",
    "fireworks": "fireworks-ai",
    "fireworks_ai": "fireworks-ai",
    "x-ai": "xai",
}

# LiteLLM `litellm_provider` / prefix aliases mapped back to our canonical slugs
_LITELLM_PREFIX_TO_CANONICAL: dict[str, str] = {
    "gemini": "google",
    "google": "google",
    "vertex_ai": "google",
    "vertex_ai-language-models": "google",
    "vertex_ai-vision-models": "google",
    "vertex_ai-embedding-models": "google",
    "openai": "openai",
    "anthropic": "anthropic",
    "mistral": "mistral",
    "groq": "groq",
    "deepseek": "deepseek",
    "xai": "xai",
    "openrouter": "openrouter",
    "together_ai": "togetherai",
    "fireworks_ai": "fireworks-ai",
    "cohere": "cohere",
    "cohere_chat": "cohere",
    "perplexity": "perplexity",
}

_SUFFIX_STRIP_RE = re.compile(
    r"(?:"
    r":free|:beta|:extended"
    r"|-preview-\d{2}-\d{4}|-preview-\d{4}-\d{2}-\d{2}|-preview-\d{4}|-preview"
    r"|-exp-\d{4}|-exp"
    r"|-latest"
    r"|-\d{8}|-\d{4}-\d{2}-\d{2}|-00\d"
    r")$",
    re.IGNORECASE,
)


@dataclass(slots=True, frozen=True)
class ModelCatalogEntry:
    """Normalized metadata & pricing for one AI model."""

    id: str
    provider: str
    display_name: str | None = None
    family: str | None = None
    release_date: str | None = None
    open_weights: bool | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    input_per_1m: float | None = None
    output_per_1m: float | None = None
    cache_read_per_1m: float | None = None
    per_image_usd: float | None = None
    input_modalities: tuple[str, ...] = ()
    output_modalities: tuple[str, ...] = ()
    mode: str | None = None
    supports_reasoning: bool | None = None
    supports_tools: bool | None = None
    supports_structured_outputs: bool | None = None
    supports_vision: bool | None = None
    supports_caching: bool | None = None
    status: str | None = None
    deprecation_date: str | None = None
    source: str = ""

    @property
    def is_deprecated(self) -> bool:
        if (self.status or "").lower() in ("deprecated", "retired", "sunset"):
            return True
        if self.deprecation_date:
            return True
        return False

    def infer_tasks(self) -> list[str]:
        """Translate normalized mode/modalities into Ratatosk canonical task names."""
        mode = (self.mode or "").lower()
        if mode == "embedding":
            return ["embeddings"]
        if mode == "image_generation":
            return ["text-to-image"]
        if mode == "audio_speech":
            return ["text-to-speech"]
        if mode == "audio_transcription":
            return ["speech-to-text"]
        if mode == "video_generation":
            return ["text-to-video"]
        if mode == "realtime":
            return ["realtime-multimodal"]

        out_mods = set(self.output_modalities)
        if out_mods:
            tasks: list[str] = []
            if "text" in out_mods:
                tasks.append("text-generation")
            if "image" in out_mods:
                tasks.append("text-to-image")
            if "audio" in out_mods and "text" not in out_mods:
                tasks.append("text-to-speech")
            if "video" in out_mods:
                tasks.append("text-to-video")
            if tasks:
                return tasks
        return ["text-generation"]


# Tiny offline safety-net baseline (used ONLY when no disk cache and no network exist)
_BUILTIN_BASELINE: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry(
        id="gemini-2.5-pro",
        provider="google",
        display_name="Gemini 2.5 Pro",
        family="gemini-2.5",
        release_date="2025-06-17",
        context_window=1048576,
        max_output_tokens=65536,
        input_per_1m=1.25,
        output_per_1m=10.0,
        cache_read_per_1m=0.31,
        input_modalities=("text", "image", "audio", "video", "pdf"),
        output_modalities=("text",),
        mode="chat",
        supports_reasoning=True,
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        supports_caching=True,
        source="builtin",
    ),
    ModelCatalogEntry(
        id="gemini-2.5-flash",
        provider="google",
        display_name="Gemini 2.5 Flash",
        family="gemini-2.5",
        release_date="2025-06-17",
        context_window=1048576,
        max_output_tokens=65536,
        input_per_1m=0.30,
        output_per_1m=2.50,
        cache_read_per_1m=0.075,
        input_modalities=("text", "image", "audio", "video", "pdf"),
        output_modalities=("text",),
        mode="chat",
        supports_reasoning=True,
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        supports_caching=True,
        source="builtin",
    ),
    ModelCatalogEntry(
        id="gemini-2.5-flash-lite",
        provider="google",
        display_name="Gemini 2.5 Flash-Lite",
        family="gemini-2.5",
        release_date="2025-07-22",
        context_window=1048576,
        max_output_tokens=65536,
        input_per_1m=0.10,
        output_per_1m=0.40,
        cache_read_per_1m=0.025,
        input_modalities=("text", "image", "audio", "video", "pdf"),
        output_modalities=("text",),
        mode="chat",
        supports_reasoning=True,
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        supports_caching=True,
        source="builtin",
    ),
    ModelCatalogEntry(
        id="gemini-embedding-001",
        provider="google",
        display_name="Gemini Embedding 001",
        family="gemini-embedding",
        release_date="2025-07-14",
        context_window=2048,
        input_per_1m=0.15,
        output_per_1m=0.0,
        input_modalities=("text",),
        output_modalities=(),
        mode="embedding",
        source="builtin",
    ),
    ModelCatalogEntry(
        id="gpt-4o",
        provider="openai",
        display_name="GPT-4o",
        family="gpt-4o",
        context_window=128000,
        max_output_tokens=16384,
        input_per_1m=2.50,
        output_per_1m=10.0,
        input_modalities=("text", "image"),
        output_modalities=("text",),
        mode="chat",
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        source="builtin",
    ),
    ModelCatalogEntry(
        id="gpt-4o-mini",
        provider="openai",
        display_name="GPT-4o Mini",
        family="gpt-4o",
        context_window=128000,
        max_output_tokens=16384,
        input_per_1m=0.15,
        output_per_1m=0.60,
        input_modalities=("text", "image"),
        output_modalities=("text",),
        mode="chat",
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        source="builtin",
    ),
    ModelCatalogEntry(
        id="claude-sonnet-4-5",
        provider="anthropic",
        display_name="Claude Sonnet 4.5",
        family="claude-4",
        context_window=200000,
        max_output_tokens=64000,
        input_per_1m=3.0,
        output_per_1m=15.0,
        input_modalities=("text", "image", "pdf"),
        output_modalities=("text",),
        mode="chat",
        supports_reasoning=True,
        supports_tools=True,
        supports_structured_outputs=True,
        supports_vision=True,
        source="builtin",
    ),
)


def is_local_endpoint(
    base_url: str | None = None,
    engine_type: str | None = None,
) -> bool:
    """Return True if a provider runs locally/on LAN (so cloud prices must not apply)."""
    if engine_type and engine_type.strip().lower() in _LOCAL_ENGINE_TYPES:
        return True
    if not base_url:
        return False
    try:
        host = (urlparse(base_url.strip()).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("localhost", "0.0.0.0") or host.endswith((".local", ".lan", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def infer_canonical_provider(
    provider_hint: str | None = None,
    base_url: str | None = None,
) -> str | None:
    """Resolve a provider slug or remote base_url into a canonical catalog provider."""
    if base_url:
        try:
            host = (urlparse(base_url.strip()).hostname or "").lower()
            if host in _HOST_TO_PROVIDER:
                return _HOST_TO_PROVIDER[host]
        except ValueError:
            pass
    if provider_hint:
        slug = provider_hint.strip().lower()
        if slug in _PROVIDER_ALIASES:
            return _PROVIDER_ALIASES[slug]
        if slug and slug not in ("openai-compatible", "generic", "local", "custom"):
            return slug
    return None


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
        return v if v >= 0.0 else None
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = int(value)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_models_dev(payload: dict[str, Any]) -> dict[tuple[str, str], ModelCatalogEntry]:
    entries: dict[tuple[str, str], ModelCatalogEntry] = {}
    if not isinstance(payload, dict):
        return entries

    for raw_prov, prov_obj in payload.items():
        if not isinstance(prov_obj, dict):
            continue
        models_map = prov_obj.get("models")
        if not isinstance(models_map, dict):
            continue
        canon_prov = _PROVIDER_ALIASES.get(raw_prov.lower(), raw_prov.lower())
        for raw_id, m in models_map.items():
            if not isinstance(m, dict):
                continue
            model_id = str(m.get("id") or raw_id).strip()
            if not model_id:
                continue
            cost = m.get("cost") if isinstance(m.get("cost"), dict) else {}
            limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
            mods = m.get("modalities") if isinstance(m.get("modalities"), dict) else {}
            caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}

            in_mods = tuple(
                str(x).lower() for x in (mods.get("input") or []) if isinstance(x, str)
            )
            out_mods = tuple(
                str(x).lower() for x in (mods.get("output") or []) if isinstance(x, str)
            )
            # models.dev v1 puts booleans at top level (`reasoning`, `tool_call`, `structured_output`),
            # while v2 nests them inside `capabilities`. Support both cleanly.
            reasoning = caps.get("reasoning") if "reasoning" in caps else m.get("reasoning")
            tools = (
                caps.get("tools")
                if "tools" in caps
                else (m.get("tool_call") if "tool_call" in m else None)
            )
            structured = (
                caps.get("json")
                if "json" in caps
                else (m.get("structured_output") if "structured_output" in m else None)
            )
            vision = caps.get("vision") if "vision" in caps else ("image" in in_mods or None)

            in_1m = _safe_float(cost.get("input"))
            out_1m = _safe_float(cost.get("output"))
            cache_1m = _safe_float(cost.get("cache_read"))

            entry = ModelCatalogEntry(
                id=model_id,
                provider=canon_prov,
                display_name=str(m.get("name")).strip() if m.get("name") else None,
                family=str(m.get("family")).strip() if m.get("family") else None,
                release_date=(
                    str(m.get("release_date")).strip() if m.get("release_date") else None
                ),
                open_weights=(
                    bool(m["open_weights"]) if isinstance(m.get("open_weights"), bool) else None
                ),
                context_window=_safe_int(limit.get("context")),
                max_output_tokens=_safe_int(limit.get("output")),
                input_per_1m=in_1m,
                output_per_1m=out_1m,
                cache_read_per_1m=cache_1m,
                input_modalities=in_mods,
                output_modalities=out_mods,
                supports_reasoning=bool(reasoning) if isinstance(reasoning, bool) else None,
                supports_tools=bool(tools) if isinstance(tools, bool) else None,
                supports_structured_outputs=(
                    bool(structured) if isinstance(structured, bool) else None
                ),
                supports_vision=bool(vision) if isinstance(vision, bool) else None,
                supports_caching=True if cache_1m is not None else None,
                status=str(m.get("status")).strip().lower() if m.get("status") else None,
                source="models.dev",
            )
            entries[(canon_prov, model_id.lower())] = entry
    return entries


def _parse_litellm(payload: dict[str, Any]) -> dict[tuple[str, str], ModelCatalogEntry]:
    entries: dict[tuple[str, str], ModelCatalogEntry] = {}
    if not isinstance(payload, dict):
        return entries

    for raw_key, m in payload.items():
        if raw_key == "sample_spec" or not isinstance(m, dict):
            continue
        raw_prov = str(m.get("litellm_provider") or "").strip().lower()
        clean_id = raw_key.strip()
        prefix_prov = ""
        if "/" in clean_id:
            head, tail = clean_id.split("/", 1)
            if head.lower() in _LITELLM_PREFIX_TO_CANONICAL:
                prefix_prov = _LITELLM_PREFIX_TO_CANONICAL[head.lower()]
                clean_id = tail

        canon_prov = (
            _LITELLM_PREFIX_TO_CANONICAL.get(raw_prov)
            or prefix_prov
            or _PROVIDER_ALIASES.get(raw_prov, raw_prov)
            or "unknown"
        )
        if not clean_id or canon_prov == "unknown":
            continue

        in_tok = _safe_float(m.get("input_cost_per_token"))
        out_tok = _safe_float(m.get("output_cost_per_token"))
        cache_tok = _safe_float(m.get("cache_read_input_token_cost"))
        per_img = _safe_float(m.get("output_cost_per_image"))

        entry = ModelCatalogEntry(
            id=clean_id,
            provider=canon_prov,
            context_window=_safe_int(m.get("max_input_tokens") or m.get("max_tokens")),
            max_output_tokens=_safe_int(m.get("max_output_tokens") or m.get("max_tokens")),
            input_per_1m=round(in_tok * 1_000_000.0, 6) if in_tok is not None else None,
            output_per_1m=round(out_tok * 1_000_000.0, 6) if out_tok is not None else None,
            cache_read_per_1m=(
                round(cache_tok * 1_000_000.0, 6) if cache_tok is not None else None
            ),
            per_image_usd=per_img,
            mode=str(m.get("mode")).strip().lower() if m.get("mode") else None,
            supports_reasoning=(
                bool(m["supports_reasoning"])
                if isinstance(m.get("supports_reasoning"), bool)
                else None
            ),
            supports_tools=(
                bool(m["supports_function_calling"])
                if isinstance(m.get("supports_function_calling"), bool)
                else None
            ),
            supports_structured_outputs=(
                bool(m["supports_response_schema"])
                if isinstance(m.get("supports_response_schema"), bool)
                else None
            ),
            supports_vision=(
                bool(m["supports_vision"])
                if isinstance(m.get("supports_vision"), bool)
                else None
            ),
            supports_caching=(
                bool(m["supports_prompt_caching"])
                if isinstance(m.get("supports_prompt_caching"), bool)
                else (True if cache_tok is not None else None)
            ),
            deprecation_date=(
                str(m.get("deprecation_date")).strip()
                if m.get("deprecation_date")
                else None
            ),
            source="litellm",
        )
        key = (canon_prov, clean_id.lower())
        # Prefer direct provider keys (e.g. `gemini/...`) over vertex_ai duplicates
        if key not in entries or not raw_prov.startswith("vertex_ai"):
            entries[key] = entry
    return entries


def _merge_entries(
    primary: ModelCatalogEntry, secondary: ModelCatalogEntry
) -> ModelCatalogEntry:
    """Merge models.dev (primary) + LiteLLM (secondary), preserving non-null fields."""
    return ModelCatalogEntry(
        id=primary.id,
        provider=primary.provider,
        display_name=primary.display_name or secondary.display_name,
        family=primary.family or secondary.family,
        release_date=primary.release_date or secondary.release_date,
        open_weights=(
            primary.open_weights
            if primary.open_weights is not None
            else secondary.open_weights
        ),
        context_window=primary.context_window or secondary.context_window,
        max_output_tokens=primary.max_output_tokens or secondary.max_output_tokens,
        input_per_1m=(
            primary.input_per_1m
            if primary.input_per_1m is not None
            else secondary.input_per_1m
        ),
        output_per_1m=(
            primary.output_per_1m
            if primary.output_per_1m is not None
            else secondary.output_per_1m
        ),
        cache_read_per_1m=(
            primary.cache_read_per_1m
            if primary.cache_read_per_1m is not None
            else secondary.cache_read_per_1m
        ),
        per_image_usd=(
            primary.per_image_usd
            if primary.per_image_usd is not None
            else secondary.per_image_usd
        ),
        input_modalities=primary.input_modalities or secondary.input_modalities,
        output_modalities=primary.output_modalities or secondary.output_modalities,
        mode=primary.mode or secondary.mode,
        supports_reasoning=(
            primary.supports_reasoning
            if primary.supports_reasoning is not None
            else secondary.supports_reasoning
        ),
        supports_tools=(
            primary.supports_tools
            if primary.supports_tools is not None
            else secondary.supports_tools
        ),
        supports_structured_outputs=(
            primary.supports_structured_outputs
            if primary.supports_structured_outputs is not None
            else secondary.supports_structured_outputs
        ),
        supports_vision=(
            primary.supports_vision
            if primary.supports_vision is not None
            else secondary.supports_vision
        ),
        supports_caching=(
            primary.supports_caching
            if primary.supports_caching is not None
            else secondary.supports_caching
        ),
        status=primary.status or secondary.status,
        deprecation_date=primary.deprecation_date or secondary.deprecation_date,
        source="merged",
    )


def _strip_model_variants(model_id: str) -> list[str]:
    """Generate progressive normalized candidates from specific snapshot to base family."""
    clean = model_id.strip().lower().removeprefix("models/")
    candidates = [clean]
    cur = clean
    for _ in range(4):
        nxt = _SUFFIX_STRIP_RE.sub("", cur).strip("-_:")
        if not nxt or nxt == cur:
            break
        candidates.append(nxt)
        cur = nxt
    return candidates


_SVG_EM_DIM_RE = re.compile(r'\s(?:width|height)="\d*\.?\d+em"', re.IGNORECASE)
_SVG_STYLE_RE = re.compile(r'\sstyle="[^"]*"', re.IGNORECASE)
_SVG_DEFS_RE = re.compile(r"(<defs\b[^>]*>.*?</defs>)", re.IGNORECASE | re.DOTALL)
_SVG_OPEN_TAG_RE = re.compile(r"(<svg\b[^>]*>)", re.IGNORECASE)


def _sanitize_svg_for_clients(raw_bytes: bytes) -> bytes:
    """Normalize lobe-icons / models.dev SVGs for cross-platform renderers (incl. flutter_svg).

    - Replaces CSS `1em` width/height with explicit pixel dimensions (`24`) so non-DOM
      SVG engines never collapse the viewport.
    - Strips HTML-only `style="..."` attributes on `<svg>`.
    - Hoists `<defs>...</defs>` directly after `<svg ...>` so single-pass parsers resolve
      gradient `url(#...)` references cleanly.
    """
    try:
        text = raw_bytes.decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001
        return raw_bytes
    if "<svg" not in text[:512].lower():
        return raw_bytes

    def _clean_open(match: re.Match[str]) -> str:
        tag = _SVG_EM_DIM_RE.sub("", match.group(1))
        tag = _SVG_STYLE_RE.sub("", tag)
        if "width=" not in tag.lower():
            tag = tag[:-1] + ' width="24">'
        if "height=" not in tag.lower():
            tag = tag[:-1] + ' height="24">'
        return tag

    text = _SVG_OPEN_TAG_RE.sub(_clean_open, text, count=1)

    defs_matches = _SVG_DEFS_RE.findall(text)
    if defs_matches:
        text = _SVG_DEFS_RE.sub("", text)
        hoisted = "".join(defs_matches)
        text = _SVG_OPEN_TAG_RE.sub(lambda m: m.group(1) + hoisted, text, count=1)

    return text.encode("utf-8")


class ModelPricingCatalog:
    """In-memory indexed, disk-cached community model metadata & pricing service."""

    def __init__(self) -> None:
        self._by_provider: dict[str, dict[str, ModelCatalogEntry]] = {}
        self._by_bare_id: dict[str, ModelCatalogEntry] = {}
        self._sorted_keys_by_provider: dict[str, list[str]] = {}
        self._loaded_from_disk: bool = False
        self._last_checked_mono: float = 0.0
        self._source_counts: dict[str, int] = {}

    @property
    def _models_dev_path(self) -> Path:
        return settings.cache_dir / "models_dev_catalog.json"

    @property
    def _litellm_path(self) -> Path:
        return settings.cache_dir / "litellm_prices.json"

    @property
    def _meta_path(self) -> Path:
        return settings.cache_dir / "model_catalog.meta.json"

    def _load_meta(self) -> dict[str, Any]:
        if not self._meta_path.exists():
            return {}
        try:
            data = json.loads(self._meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_meta(self, meta: dict[str, Any]) -> None:
        try:
            self._meta_path.parent.mkdir(parents=True, exist_ok=True)
            self._meta_path.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def _rebuild_index(
        self,
        models_dev_raw: dict[str, Any] | None,
        litellm_raw: dict[str, Any] | None,
    ) -> None:
        md_entries = _parse_models_dev(models_dev_raw or {})
        ll_entries = _parse_litellm(litellm_raw or {})

        merged: dict[tuple[str, str], ModelCatalogEntry] = {}
        for item in _BUILTIN_BASELINE:
            merged[(item.provider, item.id.lower())] = item

        for key, ll_entry in ll_entries.items():
            merged[key] = ll_entry

        for key, md_entry in md_entries.items():
            if key in merged and merged[key].source == "litellm":
                merged[key] = _merge_entries(md_entry, merged[key])
            else:
                merged[key] = md_entry

        by_provider: dict[str, dict[str, ModelCatalogEntry]] = {}
        by_bare_id: dict[str, ModelCatalogEntry] = {}
        for (prov, low_id), entry in merged.items():
            by_provider.setdefault(prov, {})[low_id] = entry
            # Prefer non-openrouter direct provider entries for bare-ID fallback
            if low_id not in by_bare_id or by_bare_id[low_id].provider == "openrouter":
                by_bare_id[low_id] = entry

        self._by_provider = by_provider
        self._by_bare_id = by_bare_id
        self._sorted_keys_by_provider = {
            prov: sorted(m.keys(), key=len, reverse=True)
            for prov, m in by_provider.items()
        }
        self._source_counts = {
            "models_dev": len(md_entries),
            "litellm": len(ll_entries),
            "total": len(merged),
        }
        self._loaded_from_disk = True

    def load_from_disk(self) -> None:
        """Load cached community JSONs from disk (never touches the network)."""
        md_raw: dict[str, Any] | None = None
        ll_raw: dict[str, Any] | None = None
        if self._models_dev_path.exists():
            try:
                md_raw = json.loads(self._models_dev_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                md_raw = None
        if self._litellm_path.exists():
            try:
                ll_raw = json.loads(self._litellm_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                ll_raw = None
        self._rebuild_index(md_raw, ll_raw)

    def seed_for_tests(
        self,
        *,
        models_dev_raw: dict[str, Any] | None = None,
        litellm_raw: dict[str, Any] | None = None,
    ) -> None:
        """Populate in-memory catalog directly for deterministic unit tests."""
        self._rebuild_index(models_dev_raw, litellm_raw)
        self._last_checked_mono = time.monotonic()

    def _needs_remote_refresh(self, force_update: bool) -> bool:
        if force_update:
            return True
        if self._last_checked_mono == 0.0:
            meta = self._load_meta()
            checked_iso = meta.get("checked_at")
            if isinstance(checked_iso, str) and checked_iso:
                try:
                    dt = datetime.fromisoformat(checked_iso.replace("Z", "+00:00"))
                    age = (datetime.now(UTC) - dt).total_seconds()
                    if 0 <= age < CATALOG_REFRESH_TTL_SECONDS and (
                        self._models_dev_path.exists() or self._litellm_path.exists()
                    ):
                        self._last_checked_mono = time.monotonic() - age
                        return False
                except ValueError:
                    pass
            return True
        return (time.monotonic() - self._last_checked_mono) >= CATALOG_REFRESH_TTL_SECONDS

    def _fetch_one_sync(
        self,
        url: str,
        target: Path,
        etag: str | None,
    ) -> tuple[bool, str | None]:
        headers = {"Accept": "application/json"}
        if etag:
            headers["If-None-Match"] = etag
        try:
            resp = httpx.get(url, headers=headers, timeout=8.0, follow_redirects=True)
            if resp.status_code == 304:
                return False, etag
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                return False, etag
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return True, resp.headers.get("ETag") or etag
        except Exception as exc:  # noqa: BLE001
            logger.debug("Catalog sync skipped for %s: %s", url, exc)
            return False, etag

    def ensure_loaded(
        self, *, force_update: bool = False, allow_network: bool = True
    ) -> None:
        """Ensure index is populated (disk cache first, conditional HTTP on TTL)."""
        if not self._loaded_from_disk:
            self.load_from_disk()
        if not allow_network or not self._needs_remote_refresh(force_update):
            return

        meta = self._load_meta()
        md_etag = None if force_update else meta.get("models_dev_etag")
        ll_etag = None if force_update else meta.get("litellm_etag")

        md_changed, new_md_etag = self._fetch_one_sync(
            MODELS_DEV_URL, self._models_dev_path, md_etag
        )
        ll_changed, new_ll_etag = self._fetch_one_sync(
            LITELLM_PRICES_URL, self._litellm_path, ll_etag
        )

        self._last_checked_mono = time.monotonic()
        meta["models_dev_etag"] = new_md_etag
        meta["litellm_etag"] = new_ll_etag
        meta["checked_at"] = datetime.now(UTC).isoformat()
        self._save_meta(meta)

        if md_changed or ll_changed:
            self.load_from_disk()

    async def refresh_async(self, *, force_update: bool = False) -> None:
        """Async non-blocking refresh of both community JSON catalogs in parallel."""
        if not self._loaded_from_disk:
            self.load_from_disk()
        if not self._needs_remote_refresh(force_update):
            return

        meta = self._load_meta()
        md_etag = None if force_update else meta.get("models_dev_etag")
        ll_etag = None if force_update else meta.get("litellm_etag")

        async def _fetch_one(
            client: httpx.AsyncClient, url: str, target: Path, etag: str | None
        ) -> tuple[bool, str | None]:
            headers = {"Accept": "application/json"}
            if etag:
                headers["If-None-Match"] = etag
            try:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 304:
                    return False, etag
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    return False, etag
                target.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(
                    target.write_text, json.dumps(data, ensure_ascii=False), "utf-8"
                )
                return True, resp.headers.get("ETag") or etag
            except Exception as exc:  # noqa: BLE001
                logger.debug("Async catalog sync skipped for %s: %s", url, exc)
                return False, etag

        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            (md_changed, new_md_etag), (ll_changed, new_ll_etag) = await asyncio.gather(
                _fetch_one(client, MODELS_DEV_URL, self._models_dev_path, md_etag),
                _fetch_one(client, LITELLM_PRICES_URL, self._litellm_path, ll_etag),
            )

        self._last_checked_mono = time.monotonic()
        meta["models_dev_etag"] = new_md_etag
        meta["litellm_etag"] = new_ll_etag
        meta["checked_at"] = datetime.now(UTC).isoformat()
        self._save_meta(meta)

        if md_changed or ll_changed:
            await asyncio.to_thread(self.load_from_disk)

    def lookup(
        self,
        model_id: str,
        *,
        provider_hint: str | None = None,
        base_url: str | None = None,
        engine_type: str | None = None,
        allow_network: bool = False,
    ) -> ModelCatalogEntry | None:
        """Resolve pricing & metadata for a model across community catalogs."""
        if not self._loaded_from_disk:
            self.ensure_loaded(allow_network=allow_network)

        raw = (model_id or "").strip().removeprefix("models/")
        if not raw:
            return None

        local = is_local_endpoint(base_url, engine_type)
        canon_prov = infer_canonical_provider(provider_hint, base_url)

        # Handle slash-prefixed IDs (e.g. OpenRouter `anthropic/claude-sonnet-4` or `google/gemini-2.5-flash`)
        embedded_prov: str | None = None
        bare_model = raw
        if "/" in raw:
            head, tail = raw.split("/", 1)
            maybe = infer_canonical_provider(head)
            if maybe and tail:
                embedded_prov = maybe
                bare_model = tail

        variants = _strip_model_variants(bare_model)
        raw_variants = _strip_model_variants(raw) if bare_model != raw else variants

        found: ModelCatalogEntry | None = None

        # 1. Exact / variant match in target provider namespace(s)
        search_providers: list[str] = []
        for p in (canon_prov, embedded_prov):
            if p and p not in search_providers:
                search_providers.append(p)

        for prov in search_providers:
            prov_map = self._by_provider.get(prov)
            if not prov_map:
                continue
            for cand in (*raw_variants, *variants):
                if cand in prov_map:
                    found = prov_map[cand]
                    break
            if found:
                break

        # 2. Longest matching prefix within the same provider namespace
        if found is None:
            for prov in search_providers:
                prov_map = self._by_provider.get(prov)
                keys = self._sorted_keys_by_provider.get(prov)
                if not prov_map or not keys:
                    continue
                low_bare = bare_model.lower()
                for k in keys:
                    if low_bare.startswith(k) and (
                        len(low_bare) == len(k)
                        or low_bare[len(k)] in ("-", "_", ".", ":", "/")
                    ):
                        found = prov_map[k]
                        break
                if found:
                    break

        # 3. Cross-provider bare-ID fallback (e.g. custom proxy forwarding `gpt-4o` or `claude-sonnet-4-5`)
        if found is None:
            for cand in variants:
                if cand in self._by_bare_id:
                    found = self._by_bare_id[cand]
                    break

        if found is None:
            return None

        if local:
            return replace(
                found,
                input_per_1m=0.0,
                output_per_1m=0.0,
                cache_read_per_1m=None,
                per_image_usd=None,
            )
        return found

    def lookup_pricing_usd_per_1m(
        self,
        provider: str,
        model_id: str,
        *,
        base_url: str | None = None,
        engine_type: str | None = None,
    ) -> tuple[float, float]:
        """Return `(input_per_1m_usd, output_per_1m_usd)` for any provider/model."""
        if is_local_endpoint(base_url, engine_type):
            return 0.0, 0.0
        entry = self.lookup(
            model_id,
            provider_hint=provider,
            base_url=base_url,
            engine_type=engine_type,
            allow_network=False,
        )
        if entry is None:
            return 0.0, 0.0
        return float(entry.input_per_1m or 0.0), float(entry.output_per_1m or 0.0)

    def list_provider_entries(
        self, provider: str, *, allow_network: bool = False
    ) -> list[ModelCatalogEntry]:
        """Return all known catalog entries for a canonical provider slug."""
        if not self._loaded_from_disk:
            self.ensure_loaded(allow_network=allow_network)
        canon = infer_canonical_provider(provider) or provider.lower()
        return list(self._by_provider.get(canon, {}).values())

    async def fetch_provider_logo_svg(
        self,
        provider_id: str,
        *,
        base_url: str | None = None,
        engine_type: str | None = None,
        color: bool = True,
        force_update: bool = False,
    ) -> bytes | None:
        """Fetch & disk-cache an auto-updated brand SVG logo (provider OR model family).

        Sources (auto-updated & cached weekly via ETag):
        1. `@lobehub/lobe-icons` (`{slug}-color.svg` when `color=True`, else `{slug}.svg`)
           — gives the true Google "G" for `google`, Gemini sparkle for `gemini`,
           Gemma gem for `gemma`, plus OpenAI/Anthropic/Claude/Mistral/Ollama/etc.
        2. `models.dev/logos/{slug}.svg` as automatic fallback.
        """
        raw_low = provider_id.strip().lower()
        # Preserve explicit model-family brand slugs (`gemini`, `gemma`, `claude`, etc.)
        # instead of aliasing `gemini` -> `google`!
        _DIRECT_BRAND_SLUGS = frozenset(
            {
                "google",
                "gemini",
                "gemma",
                "openai",
                "anthropic",
                "claude",
                "mistral",
                "deepseek",
                "groq",
                "grok",
                "xai",
                "openrouter",
                "ollama",
                "vllm",
                "qwen",
                "meta",
                "cohere",
                "perplexity",
                "huggingface",
                "together",
                "fireworks",
                "lmstudio",
            }
        )
        if raw_low in _DIRECT_BRAND_SLUGS:
            slug = raw_low
        else:
            slug = infer_canonical_provider(provider_id, base_url)
            if not slug and engine_type:
                eng = engine_type.strip().lower()
                if eng in ("ollama", "vllm", "lmstudio", "huggingface"):
                    slug = eng
            if not slug:
                slug = raw_low

        if not slug or not _SAFE_LOGO_SLUG_RE.match(slug):
            return None

        variant = "color" if color else "mono"
        logo_dir = settings.cache_dir / "brand_logos"
        svg_path = logo_dir / f"{slug}_{variant}.svg"
        meta_path = logo_dir / f"{slug}_{variant}.meta.json"

        cached_bytes: bytes | None = None
        if svg_path.exists():
            try:
                cached_bytes = svg_path.read_bytes()
            except OSError:
                cached_bytes = None

        etag: str | None = None
        cached_url: str | None = None
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    etag = meta.get("etag")
                    cached_url = meta.get("url")
                    checked_iso = meta.get("checked_at")
                    if (
                        cached_bytes
                        and not force_update
                        and isinstance(checked_iso, str)
                        and checked_iso
                    ):
                        dt = datetime.fromisoformat(checked_iso.replace("Z", "+00:00"))
                        if (
                            datetime.now(UTC) - dt
                        ).total_seconds() < LOGO_CACHE_TTL_SECONDS:
                            return _sanitize_svg_for_clients(cached_bytes)
            except (OSError, ValueError):
                pass

        # Lobe-icons uses `grok` for xAI and `together` for togetherai
        lobe_slug = {"xai": "grok", "togetherai": "together", "fireworks-ai": "fireworks"}.get(
            slug, slug
        )
        candidate_urls: list[str] = []
        if color:
            candidate_urls.append(f"{LOBE_ICONS_SVG_BASE}/{lobe_slug}-color.svg")
        candidate_urls.append(f"{LOBE_ICONS_SVG_BASE}/{lobe_slug}.svg")
        candidate_urls.append(MODELS_DEV_LOGO_URL_TEMPLATE.format(slug=slug))

        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
                for url in candidate_urls:
                    headers = {"Accept": "image/svg+xml"}
                    if etag and cached_url == url and not force_update:
                        headers["If-None-Match"] = etag
                    resp = await client.get(url, headers=headers)
                    if resp.status_code == 304 and cached_bytes:
                        meta_path.parent.mkdir(parents=True, exist_ok=True)
                        meta_path.write_text(
                            json.dumps(
                                {
                                    "url": url,
                                    "etag": etag,
                                    "checked_at": datetime.now(UTC).isoformat(),
                                }
                            ),
                            encoding="utf-8",
                        )
                        return _sanitize_svg_for_clients(cached_bytes)
                    if resp.status_code == 200 and b"<svg" in resp.content[:512].lower():
                        body = _sanitize_svg_for_clients(resp.content)
                        logo_dir.mkdir(parents=True, exist_ok=True)
                        svg_path.write_bytes(body)
                        meta_path.write_text(
                            json.dumps(
                                {
                                    "url": url,
                                    "etag": resp.headers.get("ETag") or etag,
                                    "checked_at": datetime.now(UTC).isoformat(),
                                }
                            ),
                            encoding="utf-8",
                        )
                        return body
        except Exception as exc:  # noqa: BLE001
            logger.debug("Brand logo fetch skipped for %s: %s", slug, exc)

        return _sanitize_svg_for_clients(cached_bytes) if cached_bytes else None


model_catalog = ModelPricingCatalog()
