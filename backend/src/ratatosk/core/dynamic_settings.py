import json
import os
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ratatosk.core.config import settings

OpenAICompatibleEngineType = Literal[
    "generic",
    "vllm",
    "ollama",
    "llama_cpp",
    "openrouter",
    "openai",
]

_PROVIDER_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def normalize_provider_slug(raw: str, *, fallback: str = "openai-compatible") -> str:
    cleaned = _PROVIDER_SLUG_RE.sub("-", str(raw or "").strip().lower()).strip("-_")
    return (cleaned or fallback)[:48]


class OpenAICompatibleProviderConfig(BaseModel):
    """Configuration for a self-hosted or remote OpenAI-compatible server."""

    id: str = Field(..., min_length=1, max_length=48)
    display_name: str = Field(..., min_length=1, max_length=100)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_key: str = Field(default="", max_length=512)
    engine_type: OpenAICompatibleEngineType = "generic"
    enabled: bool = True
    default_context_window: int | None = Field(default=None, gt=0)
    supports_tools: bool = True
    supports_vision: bool = True
    extra_headers: dict[str, str] = Field(default_factory=dict)
    input_price_per_1m: float | None = Field(default=None, ge=0.0)
    output_price_per_1m: float | None = Field(default=None, ge=0.0)
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=600.0)
    docker_container_name: str | None = Field(default=None, max_length=128)
    docker_host: str = Field(default="", max_length=256)

    @field_validator("id")
    @classmethod
    def _clean_id(cls, v: str) -> str:
        slug = normalize_provider_slug(v)
        if slug in ("google", "gemini", "ratatosk"):
            raise ValueError(f"Reserved provider id: '{slug}'")
        return slug

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("display_name cannot be empty")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _clean_base_url(cls, v: str) -> str:
        cleaned = v.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return cleaned

    @field_validator("extra_headers")
    @classmethod
    def _clean_headers(cls, v: dict[str, str]) -> dict[str, str]:
        return {
            str(k).strip(): str(val).strip()
            for k, val in (v or {}).items()
            if str(k).strip()
        }

    def public_summary(self) -> dict:
        """Return safe metadata without exposing the raw API key."""
        raw_key = self.api_key or ""
        masked = ""
        if raw_key:
            masked = f"•••{raw_key[-4:]}" if len(raw_key) > 4 else "••••"
        return {
            "id": self.id,
            "display_name": self.display_name,
            "base_url": self.base_url,
            "has_api_key": bool(raw_key),
            "api_key_preview": masked,
            "engine_type": self.engine_type,
            "enabled": self.enabled,
            "default_context_window": self.default_context_window,
            "supports_tools": self.supports_tools,
            "supports_vision": self.supports_vision,
            "extra_headers": dict(self.extra_headers),
            "input_price_per_1m": self.input_price_per_1m,
            "output_price_per_1m": self.output_price_per_1m,
            "timeout_seconds": self.timeout_seconds,
            "docker_container_name": self.docker_container_name,
            "docker_host": self.docker_host,
        }


class DynamicSettingsData(BaseModel):
    """Runtime settings persisted in app_dir/settings.json and editable at runtime."""

    agent_name: str = Field(default="Ratatosk", min_length=1, max_length=100)
    currency: str = Field(default="USD", min_length=3, max_length=3)

    # Session & token lifetimes
    access_token_expire_minutes: int = Field(default=15, gt=0)
    refresh_token_expire_days: int = Field(default=15, gt=0)

    # Background inspector models (up to 3 ordered model IDs; empty = auto 3 cheapest paid models)
    inspector_models: list[str] = Field(default_factory=list, max_length=3)

    # Embedding models (up to 3 ordered model IDs; empty = auto across active providers + local fallback)
    embedding_models: list[str] = Field(default_factory=list, max_length=3)

    # OpenAI-compatible provider endpoints (self-hosted vLLM/Ollama/llama.cpp or cloud)
    openai_compatible_providers: list[OpenAICompatibleProviderConfig] = Field(
        default_factory=list
    )

    # Attachment retention policies
    keep_generated_attachments: bool = True
    attachment_retention_days_on_delete: int = Field(default=7, ge=0)
    expire_attachments_on_archive: bool = False
    attachment_retention_days_on_archive: int = Field(default=30, ge=0)

    @field_validator("currency")
    @classmethod
    def _normalize_currency(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("inspector_models", "embedding_models")
    @classmethod
    def _normalize_inspector_models(cls, v: list[str]) -> list[str]:
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in v or []:
            m = str(item or "").strip()
            if m and m not in seen:
                seen.add(m)
                cleaned.append(m)
            if len(cleaned) >= 3:
                break
        return cleaned

    @field_validator("openai_compatible_providers")
    @classmethod
    def _dedup_providers(
        cls, v: list[OpenAICompatibleProviderConfig]
    ) -> list[OpenAICompatibleProviderConfig]:
        by_id: dict[str, OpenAICompatibleProviderConfig] = {}
        for item in v or []:
            by_id[item.id] = item
        return list(by_id.values())


class DynamicSettingsUpdate(BaseModel):
    agent_name: str | None = Field(default=None, min_length=1, max_length=100)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    access_token_expire_minutes: int | None = Field(default=None, gt=0)
    refresh_token_expire_days: int | None = Field(default=None, gt=0)
    inspector_models: list[str] | None = None
    embedding_models: list[str] | None = None
    openai_compatible_providers: list[OpenAICompatibleProviderConfig] | None = None
    keep_generated_attachments: bool | None = None
    attachment_retention_days_on_delete: int | None = Field(default=None, ge=0)
    expire_attachments_on_archive: bool | None = None
    attachment_retention_days_on_archive: int | None = Field(default=None, ge=0)

    @field_validator("currency")
    @classmethod
    def _normalize_currency(cls, v: str | None) -> str | None:
        return v.strip().upper() if v is not None else None

    @field_validator("inspector_models", "embedding_models")
    @classmethod
    def _normalize_inspector_models(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in v:
            m = str(item or "").strip()
            if m and m not in seen:
                seen.add(m)
                cleaned.append(m)
            if len(cleaned) >= 3:
                break
        return cleaned


class DynamicSettingsManager:
    def __init__(self, file_path: Path) -> None:
        self._file_path = file_path
        self._data = self._load()

    def _load(self) -> DynamicSettingsData:
        if self._file_path.exists():
            try:
                raw = json.loads(self._file_path.read_text(encoding="utf-8"))
                data = DynamicSettingsData.model_validate(raw)
                # Backfill any newly introduced default fields on disk
                if set(DynamicSettingsData.model_fields.keys()) - set(raw.keys()):
                    self._save(data)
                return data
            except (ValueError, OSError):
                pass

        data = DynamicSettingsData()
        self._save(data)
        return data

    def _save(self, data: DynamicSettingsData) -> None:
        self._file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._file_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(data.model_dump(), indent=4, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, self._file_path)

    @property
    def data(self) -> DynamicSettingsData:
        return self._data

    def update(self, patch: DynamicSettingsUpdate) -> DynamicSettingsData:
        updates = patch.model_dump(exclude_none=True)
        if updates:
            merged = {**self._data.model_dump(), **updates}
            self._data = DynamicSettingsData.model_validate(merged)
            self._save(self._data)
        return self._data

    def reset(self) -> DynamicSettingsData:
        self._data = DynamicSettingsData()
        self._save(self._data)
        return self._data

    @property
    def agent_name(self) -> str:
        return self._data.agent_name

    @property
    def currency(self) -> str:
        return self._data.currency

    @property
    def access_token_expire_minutes(self) -> int:
        return self._data.access_token_expire_minutes

    @property
    def refresh_token_expire_days(self) -> int:
        return self._data.refresh_token_expire_days

    @property
    def inspector_models(self) -> list[str]:
        return list(self._data.inspector_models)

    @property
    def embedding_models(self) -> list[str]:
        return list(self._data.embedding_models)

    @property
    def keep_generated_attachments(self) -> bool:
        return self._data.keep_generated_attachments

    @property
    def attachment_retention_days_on_delete(self) -> int:
        return self._data.attachment_retention_days_on_delete

    @property
    def expire_attachments_on_archive(self) -> bool:
        return self._data.expire_attachments_on_archive

    @property
    def attachment_retention_days_on_archive(self) -> int:
        return self._data.attachment_retention_days_on_archive

    @property
    def openai_compatible_providers(self) -> list[OpenAICompatibleProviderConfig]:
        return [p.model_copy(deep=True) for p in self._data.openai_compatible_providers]

    def get_openai_compatible_provider(
        self, provider_id: str
    ) -> OpenAICompatibleProviderConfig | None:
        slug = normalize_provider_slug(provider_id)
        for p in self._data.openai_compatible_providers:
            if p.id == slug:
                return p.model_copy(deep=True)
        return None

    def upsert_openai_compatible_provider(
        self, cfg: OpenAICompatibleProviderConfig
    ) -> OpenAICompatibleProviderConfig:
        items = list(self._data.openai_compatible_providers)
        replaced = False
        for idx, existing in enumerate(items):
            if existing.id == cfg.id:
                items[idx] = cfg
                replaced = True
                break
        if not replaced:
            items.append(cfg)
        self.update(DynamicSettingsUpdate(openai_compatible_providers=items))
        return cfg

    def delete_openai_compatible_provider(self, provider_id: str) -> bool:
        slug = normalize_provider_slug(provider_id)
        items = [p for p in self._data.openai_compatible_providers if p.id != slug]
        if len(items) == len(self._data.openai_compatible_providers):
            return False
        self.update(DynamicSettingsUpdate(openai_compatible_providers=items))
        return True


dynamic_settings = DynamicSettingsManager(settings.settings_file)

