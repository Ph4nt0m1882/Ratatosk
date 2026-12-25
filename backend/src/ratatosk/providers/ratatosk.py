import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import (
    OpenAICompatibleProviderConfig,
    dynamic_settings,
    normalize_provider_slug,
)
from ratatosk.providers.google import GoogleProvider
from ratatosk.providers.instant_context import InstantContext
from ratatosk.providers.local_fallback import (
    LOCAL_EMBEDDING_MODEL_ID,
    LOCAL_INSPECTOR_MODEL_ID,
    embed_texts_local,
    run_local_heuristic_inspector,
)
from ratatosk.providers.openai_compatible import OpenAICompatibleProvider
from ratatosk.providers.provider import (
    BaseProvider,
    EcoMode,
    EmbeddingResult,
    HistoryMode,
    SearchMode,
    StandardSearchMode,
    StructuredGenerationResult,
    TModel,
)
from ratatosk.providers.schemas import ModelInfo, StreamEvent

logger = logging.getLogger(__name__)

_DEPRECATED_INSPECTOR_PREFIXES = (
    "gemini-2.0-",
    "gemini-1.5-",
    "gemini-1.0-",
    "aqa",
    "chat-bison",
    "text-bison",
)


_GOOGLE_FAMILY_PREFIXES = (
    "models/",
    "gemini-",
    "gemma-",
    "imagen-",
    "veo-",
    "lyria-",
    "deep-research-",
)


class RatatoskProvider(BaseProvider):
    supports_embeddings = True
    supports_structured_output = True

    def __init__(self):
        self.provider_id = "ratatosk"
        self.display_name = "Ratatosk"

        self._google_provider = GoogleProvider()
        self._subproviders: list[BaseProvider] = []
        self._models_cache: dict[str, BaseProvider] = {}
        self._config_signature: str = ""
        self.reload_providers()

    def _collect_openai_compatible_configs(self) -> list[OpenAICompatibleProviderConfig]:
        configs = list(dynamic_settings.openai_compatible_providers)
        seen_ids = {c.id for c in configs}

        if settings.openai_compatible_base_url.strip():
            env_slug = normalize_provider_slug(
                settings.openai_compatible_id, fallback="openai-compatible"
            )
            if env_slug not in seen_ids:
                try:
                    configs.append(
                        OpenAICompatibleProviderConfig(
                            id=env_slug,
                            display_name=settings.openai_compatible_name.strip()
                            or "OpenAI Compatible",
                            base_url=settings.openai_compatible_base_url,
                            api_key=settings.openai_compatible_api_key,
                        )
                    )
                except ValueError:
                    pass
        return configs

    def _compute_signature(
        self, configs: list[OpenAICompatibleProviderConfig]
    ) -> str:
        google_sig = f"google:{bool(settings.google_api_key)}"
        oai_sig = "|".join(
            f"{c.id}:{c.base_url}:{c.enabled}:{c.engine_type}:{c.supports_tools}:{c.supports_vision}:{bool(c.api_key)}:{c.input_price_per_1m}:{c.output_price_per_1m}"
            for c in configs
        )
        return f"{google_sig}||{oai_sig}"

    def reload_providers(self) -> None:
        """Rebuild active subproviders from static (.env) and dynamic settings."""
        configs = self._collect_openai_compatible_configs()
        candidates: list[BaseProvider] = [self._google_provider]
        for cfg in configs:
            if cfg.enabled:
                candidates.append(OpenAICompatibleProvider(cfg))
        self._subproviders = [p for p in candidates if p.is_available()]
        self._models_cache.clear()
        self._config_signature = self._compute_signature(configs)

    def _ensure_providers_fresh(self) -> None:
        configs = self._collect_openai_compatible_configs()
        if self._compute_signature(configs) != self._config_signature:
            self.reload_providers()

    def is_available(self) -> bool:
        self._ensure_providers_fresh()
        return len(self._subproviders) > 0

    async def aclose(self) -> None:
        """Close pooled HTTP clients across all active subproviders."""
        for sub_p in self._subproviders:
            close_fn = getattr(sub_p, "aclose", None)
            if callable(close_fn):
                try:
                    await close_fn()
                except Exception:  # noqa: BLE001
                    logger.debug("Subprovider aclose error", exc_info=True)

    def get_subprovider(self, provider_id: str) -> BaseProvider | None:
        """Return an active subprovider by `provider_id` (or None if disabled/missing)."""
        self._ensure_providers_fresh()
        for sub_p in self._subproviders:
            if sub_p.provider_id == provider_id:
                return sub_p
        return None

    async def get_delegation_catalogs(
        self,
        *,
        active_provider_id: str,
        active_catalog: dict[str, Any] | list[dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any] | list[dict[str, Any]]]:
        """Collect raw model catalogs across active subproviders for cross-provider delegation."""
        self._ensure_providers_fresh()
        catalogs: dict[str, dict[str, Any] | list[dict[str, Any]]] = {}
        if active_catalog is not None:
            catalogs[active_provider_id] = active_catalog

        for sub_p in self._subproviders:
            if sub_p.provider_id == active_provider_id and active_catalog is not None:
                continue
            try:
                raw_models = await sub_p.list_models(force_update=False)
            except TypeError:
                try:
                    raw_models = await sub_p.list_models()
                except Exception:  # noqa: BLE001
                    continue
            except Exception:  # noqa: BLE001
                continue
            if raw_models:
                catalogs[sub_p.provider_id] = raw_models
        return catalogs

    async def list_models(self, force_update: bool = False) -> list[ModelInfo]:
        """List all available models from the subproviders."""
        self._ensure_providers_fresh()
        unified_list: list[ModelInfo] = []
        self._models_cache.clear()

        for sub_p in self._subproviders:
            try:
                raw_models = await sub_p.list_models(force_update=force_update)
            except TypeError:
                raw_models = await sub_p.list_models()

            models_iterable = (
                raw_models.values() if isinstance(raw_models, dict) else raw_models
            )

            for m in models_iterable:
                raw_desc = m.get("description")
                if isinstance(raw_desc, dict):
                    desc_map = {
                        str(k): str(v)
                        for k, v in raw_desc.items()
                        if isinstance(v, str) and v.strip()
                    }
                    desc_str = desc_map.get("en") or desc_map.get("fr")
                elif isinstance(raw_desc, str):
                    desc_map = None
                    desc_str = raw_desc
                else:
                    desc_map = None
                    desc_str = None

                pricing_dict = (
                    m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
                )
                from ratatosk.providers.model_catalog import infer_canonical_provider

                sub_cfg = getattr(sub_p, "config", None)
                logo_slug = infer_canonical_provider(
                    sub_p.provider_id,
                    getattr(sub_cfg, "base_url", None),
                ) or (
                    getattr(sub_cfg, "engine_type", None)
                    if getattr(sub_cfg, "engine_type", None)
                    in ("ollama", "vllm", "lmstudio")
                    else sub_p.provider_id
                )
                lifecycle = (
                    "deprecated"
                    if m.get("lifecycle_status") == "deprecated"
                    or m.get("tier") == "legacy"
                    else "active"
                )

                model_info = ModelInfo(
                    id=m["id"],
                    provider=sub_p.provider_id,
                    provider_display_name=getattr(sub_p, "display_name", sub_p.provider_id),
                    provider_logo_slug=logo_slug,
                    display_name=m.get("display_name", m["id"]),
                    icon=m.get("icon"),
                    category=m.get("category", "general"),
                    tasks=m.get("tasks", ["text-generation"]),
                    tier=m.get("tier", "standard"),
                    lifecycle_status=lifecycle,
                    deprecation_note=m.get("deprecation_note"),
                    context_window=m.get("limits", {}).get("context_window")
                    if "limits" in m
                    else m.get("context_window"),
                    input_price_per_1m=pricing_dict.get("input_per_1m"),
                    output_price_per_1m=pricing_dict.get("output_per_1m"),
                    is_recommended=m.get("is_recommended", False),
                    description=desc_str,
                    descriptions=desc_map,
                    rank=int(m.get("rank", 999)),
                )
                unified_list.append(model_info)
                self._models_cache[model_info.id] = sub_p
                remote_id = m.get("remote_id")
                if isinstance(remote_id, str) and remote_id and remote_id not in self._models_cache:
                    self._models_cache[remote_id] = sub_p

        return unified_list

    async def list_models_by_provider(
        self, force_update: bool = False
    ) -> dict[str, list[ModelInfo]]:
        """List all available models grouped by provider."""
        all_models = await self.list_models(force_update=force_update)
        grouped: dict[str, list[ModelInfo]] = {}
        for m in all_models:
            grouped.setdefault(m.provider, []).append(m)
        return grouped

    async def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        user_id: str | None = None,
        is_admin: bool = False,
        conversation_id: str | None = None,
        history_mode: HistoryMode = EcoMode(),
        search_mode: SearchMode = StandardSearchMode(),
        temperature: float = 0.7,
        enable_builtin_tools: bool = True,
        tool_discovery_mode: str = "dynamic",
        discovered_sources: list[str] | None = None,
        client_tools: list[Any] | None = None,
        unlocked_tools: list[str] | None = None,
        instant_context: InstantContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """automatically route the chat request to the appropriate subprovider based on the model."""
        target_provider, clean_model = await self._get_provider_for_model(model)
        async for event in target_provider.chat_stream(
            model=clean_model,
            messages=messages,
            user_id=user_id,
            is_admin=is_admin,
            conversation_id=conversation_id,
            history_mode=history_mode,
            search_mode=search_mode,
            temperature=temperature,
            enable_builtin_tools=enable_builtin_tools,
            tool_discovery_mode=tool_discovery_mode,
            discovered_sources=discovered_sources,
            client_tools=client_tools,
            unlocked_tools=unlocked_tools,
            instant_context=instant_context,
        ):
            yield event

    async def calcul_price(
        self, model: str, token: int, is_input: bool = True
    ) -> float:
        target_provider, clean_model = await self._get_provider_for_model(model)
        return await target_provider.calcul_price(clean_model, token, is_input)

    async def _get_provider_for_model(self, model: str) -> tuple[BaseProvider, str]:
        """Route a model ID (or 'provider/model') to its BaseProvider in O(1)."""
        self._ensure_providers_fresh()

        if "/" in model:
            provider, clean_model = model.split("/", 1)
            for sub_p in self._subproviders:
                if sub_p.provider_id == provider or sub_p.display_name == provider:
                    return sub_p, clean_model

        if model not in self._models_cache:
            await self.list_models()

        target_provider = self._models_cache.get(model)
        if not target_provider:
            low = model.strip().lower()
            if low.startswith(_GOOGLE_FAMILY_PREFIXES):
                google_sub = next(
                    (
                        p
                        for p in self._subproviders
                        if p.provider_id == "google" and p.is_available()
                    ),
                    None,
                )
                if google_sub is not None:
                    return google_sub, model.removeprefix("models/")
            raise ValueError(
                f"Model '{model}' unknown or no available provider to handle it."
            )
        return target_provider, model

    # ==================== MULTI-PROVIDER EMBEDDINGS ROUTING ====================

    @staticmethod
    def builtin_embedding_model_entry() -> dict[str, Any]:
        return {
            "id": LOCAL_EMBEDDING_MODEL_ID,
            "display_name": "Ratatosk Built-in Local Embedder (offline)",
            "provider": "ratatosk",
            "input_price_per_1m": 0.0,
            "is_free": True,
            "is_builtin": True,
        }

    @staticmethod
    def builtin_inspector_model_entry() -> dict[str, Any]:
        return {
            "id": LOCAL_INSPECTOR_MODEL_ID,
            "display_name": "Ratatosk Built-in Local Inspector (offline heuristic)",
            "provider": "ratatosk",
            "input_price_per_1m": 0.0,
            "output_price_per_1m": 0.0,
            "is_free": True,
            "is_builtin": True,
        }

    async def list_embedding_models(
        self, *, force_update: bool = False
    ) -> list[dict[str, Any]]:
        """Discover embedding models across all active subproviders + Ratatosk built-in fallback."""
        self._ensure_providers_fresh()
        sortable: list[tuple[int, int, int, str, dict[str, Any]]] = []

        for sub_p in self._subproviders:
            if not sub_p.supports_embeddings or not sub_p.is_available():
                continue
            try:
                raw_models = await sub_p.list_models(force_update=force_update)
            except TypeError:
                raw_models = await sub_p.list_models()
            except Exception:  # noqa: BLE001
                continue

            entries = (
                list(raw_models.values())
                if isinstance(raw_models, dict)
                else list(raw_models or [])
            )
            all_ids = {str(e.get("id") or "") for e in entries if isinstance(e, dict)}
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                m_id = str(entry.get("id") or "").strip()
                if not m_id or "embeddings" not in (entry.get("tasks") or []):
                    continue
                if m_id.endswith("-preview") and m_id.removesuffix("-preview") in all_ids:
                    continue

                pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
                in_p = pricing.get("input_per_1m")
                f_in = float(in_p) if in_p is not None else 0.0
                rec_prio = 0 if entry.get("is_recommended") else 1
                rank = int(entry.get("rank", 999))
                info = {
                    "id": m_id,
                    "display_name": str(entry.get("display_name") or m_id),
                    "provider": sub_p.provider_id,
                    "input_price_per_1m": f_in if in_p is not None else None,
                    "is_free": f_in <= 0.0,
                    "is_builtin": False,
                }
                sortable.append((0, rec_prio, rank, m_id, info))
                self._models_cache[m_id] = sub_p

        sortable.sort(key=lambda item: item[:4])
        results = [item[4] for item in sortable]
        results.append(self.builtin_embedding_model_entry())
        return results

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        output_dimensionality: int = 768,
        allow_local_fallback: bool = True,
        client: Any = None,
    ) -> EmbeddingResult:
        """Route embeddings across configured/active subproviders with built-in offline fallback."""
        self._ensure_providers_fresh()
        cleaned = [str(t or "").strip() or " " for t in texts]

        # Backwards-compatible fast path when a caller explicitly injects a Google client
        if client is not None:
            return await self._google_provider.embed_texts(
                cleaned,
                model=model,
                output_dimensionality=output_dimensionality,
                client=client,
            )

        candidates: list[str] = []
        if model:
            candidates.append(model.strip())
        else:
            for cfg_m in dynamic_settings.embedding_models:
                if cfg_m and cfg_m not in candidates:
                    candidates.append(cfg_m)
            discovered = await self.list_embedding_models(force_update=False)
            for item in discovered:
                m_id = str(item["id"])
                if m_id not in candidates:
                    candidates.append(m_id)

        if allow_local_fallback and LOCAL_EMBEDDING_MODEL_ID not in candidates:
            candidates.append(LOCAL_EMBEDDING_MODEL_ID)

        if not cleaned:
            first_model = candidates[0] if candidates else LOCAL_EMBEDDING_MODEL_ID
            first_provider = (
                "ratatosk"
                if first_model == LOCAL_EMBEDDING_MODEL_ID
                else (first_model.split("/", 1)[0] if "/" in first_model else "google")
            )
            return EmbeddingResult(
                vectors=[],
                model=first_model,
                provider=first_provider,
                input_tokens=0,
                cost_usd=0.0,
            )

        last_err: Exception | None = None
        for cand in candidates:
            if cand == LOCAL_EMBEDDING_MODEL_ID:
                if not allow_local_fallback and model != LOCAL_EMBEDDING_MODEL_ID:
                    continue
                vecs, local_model = embed_texts_local(
                    cleaned, output_dimensionality=output_dimensionality
                )
                return EmbeddingResult(
                    vectors=vecs,
                    model=local_model,
                    provider="ratatosk",
                    input_tokens=0,
                    cost_usd=0.0,
                )

            try:
                sub_p, clean_model = await self._get_provider_for_model(cand)
                if not sub_p.supports_embeddings or not sub_p.is_available():
                    continue
                return await sub_p.embed_texts(
                    cleaned,
                    model=clean_model,
                    output_dimensionality=output_dimensionality,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.debug(
                    "Embedding candidate '%s' failed, trying next provider: %s",
                    cand,
                    exc,
                )
                continue

        raise RuntimeError(f"All embedding providers failed: {last_err}")

    # ==================== MULTI-PROVIDER STRUCTURED OUTPUT / INSPECTOR ROUTING ====================

    @staticmethod
    def extract_structured_model_rows(
        provider_id: str, raw_models: Any
    ) -> list[tuple[int, float, int, int, str, dict[str, Any]]]:
        """Filter and build sortable structured-output model tuples for one provider's catalog."""
        entries = (
            list(raw_models.values())
            if isinstance(raw_models, dict)
            else list(raw_models or [])
        )
        all_ids = {str(e.get("id") or "") for e in entries if isinstance(e, dict)}
        rows: list[tuple[int, float, int, int, str, dict[str, Any]]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            m_id = str(entry.get("id") or "").strip()
            if not m_id or "text-generation" not in (entry.get("tasks") or []):
                continue
            if provider_id == "google" and (
                m_id.startswith(_DEPRECATED_INSPECTOR_PREFIXES)
                or entry.get("tier") in ("legacy", "specialized")
                or not entry.get("features", {}).get("structured_outputs", True)
                or (m_id.endswith("-preview") and m_id.removesuffix("-preview") in all_ids)
                or m_id.endswith("-latest")
            ):
                continue

            pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
            in_p, out_p = pricing.get("input_per_1m"), pricing.get("output_per_1m")
            if provider_id == "google" and in_p is None and out_p is None:
                continue
            f_in, f_out = float(in_p or 0.0), float(out_p or 0.0)
            combined_cost = round(f_in + f_out, 6)
            is_free = combined_cost <= 0.0
            info = {
                "id": m_id,
                "display_name": str(entry.get("display_name") or m_id),
                "provider": provider_id,
                "input_price_per_1m": f_in,
                "output_price_per_1m": f_out,
                "is_free": is_free,
                "is_builtin": False,
            }
            rows.append(
                (
                    1 if is_free else 0,
                    combined_cost,
                    0 if entry.get("is_recommended") else 1,
                    int(entry.get("rank", 999)),
                    m_id,
                    info,
                )
            )
        return rows

    async def list_structured_models(
        self, *, force_update: bool = False
    ) -> list[dict[str, Any]]:
        """List eligible structured-output text-generation models across all active providers + built-in fallback."""
        self._ensure_providers_fresh()
        sortable: list[tuple[int, float, int, int, str, dict[str, Any]]] = []

        for sub_p in self._subproviders:
            if not sub_p.supports_structured_output or not sub_p.is_available():
                continue
            try:
                raw_models = await sub_p.list_models(force_update=force_update)
            except TypeError:
                raw_models = await sub_p.list_models()
            except Exception:  # noqa: BLE001
                continue

            for row in self.extract_structured_model_rows(sub_p.provider_id, raw_models):
                sortable.append(row)
                self._models_cache[row[4]] = sub_p

        sortable.sort(key=lambda item: item[:5])
        results = [item[5] for item in sortable]
        results.append(self.builtin_inspector_model_entry())
        return results

    async def generate_structured(
        self,
        *,
        model: str | None = None,
        models: Sequence[str] | None = None,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[TModel],
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
        allow_local_fallback: bool = True,
    ) -> StructuredGenerationResult[TModel]:
        """Route structured JSON generation across subproviders with built-in local heuristic fallback."""
        self._ensure_providers_fresh()
        candidates: list[str] = []
        if model:
            candidates.append(model.strip())
        if models:
            for m in models:
                if m and m not in candidates:
                    candidates.append(m)
        if not candidates:
            discovered = await self.list_structured_models(force_update=False)
            candidates = [str(item["id"]) for item in discovered]

        if allow_local_fallback and LOCAL_INSPECTOR_MODEL_ID not in candidates:
            candidates.append(LOCAL_INSPECTOR_MODEL_ID)

        last_err: Exception | None = None
        for cand in candidates:
            if cand == LOCAL_INSPECTOR_MODEL_ID:
                if not allow_local_fallback and model != LOCAL_INSPECTOR_MODEL_ID:
                    continue
                try:
                    raw_dict = run_local_heuristic_inspector(user_prompt)
                    parsed = response_schema.model_validate(raw_dict)
                    return StructuredGenerationResult(
                        parsed=parsed,
                        model=LOCAL_INSPECTOR_MODEL_ID,
                        provider="ratatosk",
                        input_tokens=0,
                        output_tokens=0,
                        thoughts_tokens=0,
                        cost_usd=0.0,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    continue

            try:
                sub_p, clean_model = await self._get_provider_for_model(cand)
                if not sub_p.supports_structured_output or not sub_p.is_available():
                    continue
                return await sub_p.generate_structured(
                    model=clean_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_schema=response_schema,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.debug(
                    "Structured generation candidate '%s' failed, trying next provider: %s",
                    cand,
                    exc,
                )
                continue

        raise RuntimeError(f"All structured-output providers failed: {last_err}")
