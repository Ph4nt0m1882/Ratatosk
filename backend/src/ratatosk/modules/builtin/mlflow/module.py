"""Federated MLflow Module for Ratatosk (Skills, Prompts, and Registered Models without DB duplication).

Speaks the official MLflow 3.18+ Skill Registry REST API (`/api/3.0/mlflow/skills`,
multipart `tar.gz` atomic version upload with canonical length-framed SHA-256 digest,
and `/api/2.0/mlflow-artifacts/artifacts/...` proxy retrieval), with automatic fallback
to tagged MLflow Registered Models on older MLflow 2.x/3.x servers.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import logging
import struct
import tarfile
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from ratatosk.modules.base import BaseModuleRuntime, ModuleContext
from ratatosk.modules.manifest import (
    ModuleContributes,
    ModuleManifest,
    ModuleSettingField,
    TableExtensionContribution,
)
from ratatosk.providers.customizations_context import normalize_customization_slug
from ratatosk.providers.skills import (
    SkillFileSummary,
    UnifiedSkillView,
    compute_bundle_hash,
    fetch_files_from_url,
    guess_mime_type,
    parse_skill_md,
    sanitize_relative_path,
    sha256_bytes,
)

logger = logging.getLogger(__name__)

_FALLBACK_MODEL_PREFIX = "ratatosk-skill--"


MLFLOW_MANIFEST = ModuleManifest(
    manifest_version=1,
    id="mlflow",
    name="MLflow",
    version="1.0.0",
    description=(
        "Connects an MLflow server to federate Agent Skills (read/write storage target), "
        "Prompt Registry entries, and Registered Models directly into Ratatosk without duplicating data."
    ),
    author="Ratatosk",
    icon="science",
    categories=["connector", "mlops", "skills", "prompts", "models"],
    multi_instance=True,
    backend_entrypoint="builtin:mlflow",
    settings_schema=[
        ModuleSettingField(
            key="base_url",
            label="MLflow Tracking Server URL",
            type="url",
            default="http://localhost:5000",
            required=True,
            description="Base HTTP(S) URL of your MLflow server (e.g. https://mlflow.example.com).",
        ),
        ModuleSettingField(
            key="organization",
            label="Organization / Namespace (optional)",
            type="string",
            default="",
            required=False,
            description="Optional MLflow Skill Registry organization prefix (@org).",
        ),
        ModuleSettingField(
            key="default_alias",
            label="Default Alias",
            type="string",
            default="production",
            required=False,
            description="Preferred MLflow version alias when resolving skills or prompts (falls back to 'latest').",
        ),
        ModuleSettingField(
            key="enabled_tables",
            label="Extended Ratatosk Tables",
            type="multi_select",
            default=["skills", "prompts", "models"],
            options=["skills", "prompts", "models"],
            description="Choose which Ratatosk tables dynamically include live MLflow items.",
        ),
        ModuleSettingField(
            key="fallback_model_registry_for_skills",
            label="Model Registry Fallback for Skills",
            type="bool",
            default=True,
            description=(
                "If this MLflow server does not expose /api/3.0/mlflow/skills yet, "
                "store and read Ratatosk skills via tagged MLflow Registered Models."
            ),
        ),
        ModuleSettingField(
            key="verify_ssl",
            label="Verify TLS Certificates",
            type="bool",
            default=True,
        ),
        ModuleSettingField(
            key="bearer_token",
            label="Bearer Token (optional)",
            type="secret",
            is_credential=True,
            description="Optional Authorization: Bearer token for authenticated MLflow / Databricks servers.",
        ),
        ModuleSettingField(
            key="username",
            label="Basic Auth Username (optional)",
            type="string",
            is_credential=True,
        ),
        ModuleSettingField(
            key="password",
            label="Basic Auth Password (optional)",
            type="secret",
            is_credential=True,
        ),
    ],
    contributes=ModuleContributes(
        table_extensions=[
            TableExtensionContribution(
                table="skills",
                modes=["read", "write", "delete"],
                supports_storage_target=True,
                label="MLflow Skill Registry",
                description="Browse, load, and store Agent Skills directly in MLflow.",
            ),
            TableExtensionContribution(
                table="prompts",
                modes=["read"],
                supports_storage_target=False,
                label="MLflow Prompt Registry",
                description="Expose MLflow Prompt Registry entries alongside Ratatosk prompts.",
            ),
            TableExtensionContribution(
                table="models",
                modes=["read"],
                supports_storage_target=False,
                label="MLflow Registered Models",
                description="Inspect models registered and trained in your MLflow server.",
            ),
        ]
    ),
)


# ==================== MLFLOW CANONICAL DIGEST & ARCHIVE ====================


def compute_mlflow_tree_digest(files: Mapping[str, bytes]) -> str:
    """Compute MLflow 3.18+ canonical length-framed SHA-256 tree digest."""
    hasher = hashlib.sha256()
    ordered = sorted(
        ((sanitize_relative_path(k), bytes(v)) for k, v in files.items()),
        key=lambda item: item[0].encode("utf-8"),
    )
    for rel_path, raw_bytes in ordered:
        path_bytes = rel_path.encode("utf-8")
        hasher.update(struct.pack(">Q", len(path_bytes)))
        hasher.update(path_bytes)
        hasher.update(struct.pack(">Q", len(raw_bytes)))
        hasher.update(raw_bytes)
    return hasher.hexdigest()


def pack_mlflow_tar_gz(files: Mapping[str, bytes]) -> bytes:
    """Pack skill files into a reproducible PAX gzip-compressed tar archive for MLflow."""
    buf = io.BytesIO()
    ordered = sorted(
        ((sanitize_relative_path(k), bytes(v)) for k, v in files.items()),
        key=lambda item: item[0].encode("utf-8"),
    )
    with (
        gzip.GzipFile(filename="", fileobj=buf, mode="wb", mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        for rel_path, raw_bytes in ordered:
            info = tarfile.TarInfo(name=rel_path)
            info.size = len(raw_bytes)
            info.mtime = 0
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tar.addfile(info, io.BytesIO(raw_bytes))
    return buf.getvalue()


def _tags_to_dict(raw_tags: Any) -> dict[str, str]:
    if isinstance(raw_tags, dict):
        return {str(k): str(v) for k, v in raw_tags.items()}
    out: dict[str, str] = {}
    if isinstance(raw_tags, list):
        for item in raw_tags:
            if isinstance(item, dict) and "key" in item:
                out[str(item["key"])] = str(item.get("value", ""))
    return out


def _aliases_to_dict(raw_aliases: Any) -> dict[str, int]:
    if isinstance(raw_aliases, dict):
        return {str(k): int(v) for k, v in raw_aliases.items()}
    out: dict[str, int] = {}
    if isinstance(raw_aliases, list):
        for item in raw_aliases:
            if isinstance(item, dict) and "alias" in item and "version" in item:
                out[str(item["alias"])] = int(item["version"])
    return out


def _ms_to_dt(ms: Any) -> datetime | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(float(ms) / 1000.0, tz=UTC)
    except (ValueError, TypeError, OSError):
        return None


def _encode_files_payload(files: Mapping[str, bytes]) -> dict[str, dict[str, str]]:
    encoded: dict[str, dict[str, str]] = {}
    for rel, raw in sorted(files.items()):
        safe = sanitize_relative_path(rel)
        encoded[safe] = {
            "mime_type": guess_mime_type(safe),
            "sha256": sha256_bytes(raw),
            "b64": base64.b64encode(raw).decode("ascii"),
        }
    return encoded


def _decode_files_payload(raw_payload: Any) -> dict[str, bytes]:
    if not isinstance(raw_payload, dict):
        return {}
    out: dict[str, bytes] = {}
    for rel, entry in raw_payload.items():
        safe = sanitize_relative_path(str(rel))
        if isinstance(entry, str):
            out[safe] = entry.encode("utf-8")
        elif isinstance(entry, dict):
            if "b64" in entry:
                out[safe] = base64.b64decode(entry["b64"])
            elif "content" in entry:
                out[safe] = str(entry["content"]).encode("utf-8")
    return out


def _mlflow_http_error(resp: httpx.Response, context: str) -> RuntimeError:
    body_preview = (resp.text or "").strip()[:500]
    return RuntimeError(
        f"MLflow {context} failed (HTTP {resp.status_code}): {body_preview or resp.reason_phrase}"
    )


class MLflowModuleRuntime(BaseModuleRuntime):
    """HTTP-only federated MLflow connector (zero heavy mlflow SDK dependency required)."""

    def __init__(self) -> None:
        super().__init__(MLFLOW_MANIFEST)

    @staticmethod
    def _base_url(ctx: ModuleContext) -> str:
        raw = str(ctx.config.get("base_url") or "").strip().rstrip("/")
        if not raw:
            raise ValueError(
                f"MLflow module '{ctx.name}' is missing required config 'base_url'."
            )
        if not raw.startswith(("http://", "https://")):
            raise ValueError(
                f"Invalid MLflow base_url '{raw}'. Expected http:// or https://."
            )
        return raw

    @staticmethod
    def _org(ctx: ModuleContext) -> str:
        return str(ctx.config.get("organization") or "").strip().lstrip("@")

    @staticmethod
    def _default_alias(ctx: ModuleContext) -> str:
        return str(ctx.config.get("default_alias") or "").strip()

    @staticmethod
    def _fallback_enabled(ctx: ModuleContext) -> bool:
        return bool(ctx.config.get("fallback_model_registry_for_skills", True))

    def _build_client(
        self, ctx: ModuleContext, *, timeout: float = 20.0
    ) -> httpx.AsyncClient:
        base_url = self._base_url(ctx)
        headers: dict[str, str] = {"Accept": "application/json"}
        token = str(ctx.credentials.get("bearer_token") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        username = str(ctx.credentials.get("username") or "").strip()
        password = str(ctx.credentials.get("password") or "")
        auth = httpx.BasicAuth(username, password) if username else None
        verify_ssl = bool(ctx.config.get("verify_ssl", True))
        return httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            auth=auth,
            verify=verify_ssl,
            follow_redirects=True,
            timeout=timeout,
        )

    @staticmethod
    def _skill_path_segment(ctx: ModuleContext, skill_name: str) -> str:
        org = MLflowModuleRuntime._org(ctx)
        clean_name = quote(skill_name.strip(), safe="")
        if org:
            return f"@{quote(org, safe='')}/{clean_name}"
        return clean_name

    # ==================== ARTIFACT PROXY HELPERS ====================

    async def _list_mlflow_artifacts_recursive(
        self,
        client: httpx.AsyncClient,
        root_prefix: str,
        *,
        max_depth: int = 6,
    ) -> list[str]:
        """Recursively list relative file paths inside an MLflow artifact directory."""
        clean_root = root_prefix.strip("/")
        discovered: list[str] = []
        queue: list[tuple[str, int]] = [(clean_root, 0)]

        while queue:
            cur_path, depth = queue.pop(0)
            if depth > max_depth:
                continue
            r = await client.get(
                "/api/2.0/mlflow-artifacts/artifacts",
                params={"path": cur_path},
            )
            if r.status_code != 200:
                break
            entries = r.json().get("files") or []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                raw_p = str(entry.get("path") or "").strip("/")
                if not raw_p:
                    continue
                full_p = (
                    raw_p
                    if raw_p.startswith(f"{clean_root}/") or raw_p == clean_root
                    else f"{cur_path}/{raw_p}"
                )
                if entry.get("is_dir"):
                    queue.append((full_p, depth + 1))
                else:
                    rel = full_p.removeprefix(f"{clean_root}/")
                    if rel:
                        discovered.append(rel)

        return sorted(set(discovered))

    async def _resolve_native_skill_version(
        self,
        client: httpx.AsyncClient,
        ctx: ModuleContext,
        skill_name: str,
    ) -> dict[str, Any] | None:
        """Resolve preferred SkillVersion dict from MLflow 3.18+ (`default_alias` -> `latest` -> `latest_version`)."""
        seg = self._skill_path_segment(ctx, skill_name)
        aliases_to_try: list[str] = []
        pref = self._default_alias(ctx)
        if pref and pref.lower() != "latest":
            aliases_to_try.append(pref)
        aliases_to_try.append("latest")

        for alias in aliases_to_try:
            r_al = await client.get(
                f"/api/3.0/mlflow/skills/{seg}/aliases/{quote(alias, safe='')}"
            )
            if r_al.status_code == 200:
                return r_al.json()

        # Fallback: inspect parent skill and fetch its latest_version directly
        r_skill = await client.get(f"/api/3.0/mlflow/skills/{seg}")
        if r_skill.status_code != 200:
            return None
        skill_data = r_skill.json()
        latest_ver = skill_data.get("latest_version")
        if latest_ver is not None:
            r_ver = await client.get(
                f"/api/3.0/mlflow/skills/{seg}/versions/{latest_ver}"
            )
            if r_ver.status_code == 200:
                return r_ver.json()
        return skill_data

    # ==================== CONNECTION TEST & DISCOVERY ====================

    async def test_connection(self, ctx: ModuleContext) -> dict[str, Any]:
        warnings: list[str] = []
        server_version: str | None = None
        skills_api_native = False
        skills_count = 0
        prompts_count = 0
        models_count = 0

        try:
            async with self._build_client(ctx, timeout=10.0) as client:
                # 1. Server version / liveness
                r_ver = await client.get("/version")
                if r_ver.status_code == 200:
                    server_version = r_ver.text.strip()[:64]
                elif r_ver.status_code in (401, 403):
                    return {
                        "ok": False,
                        "module_id": ctx.module_id,
                        "instance_id": ctx.instance_id,
                        "error": f"Authentication failed (HTTP {r_ver.status_code}). Check credentials.",
                    }
                else:
                    r_health = await client.get("/health")
                    if r_health.status_code >= 500:
                        return {
                            "ok": False,
                            "module_id": ctx.module_id,
                            "instance_id": ctx.instance_id,
                            "error": f"MLflow server returned HTTP {r_health.status_code}",
                        }

                # 2. Check native MLflow 3 Skill Registry
                r_skills = await client.get(
                    "/api/3.0/mlflow/skills", params={"max_results": 100}
                )
                if r_skills.status_code == 200:
                    skills_api_native = True
                    payload = r_skills.json()
                    raw_items = (
                        payload
                        if isinstance(payload, list)
                        else payload.get("skills") or payload.get("items") or []
                    )
                    skills_count = len(raw_items)
                elif r_skills.status_code in (401, 403):
                    return {
                        "ok": False,
                        "module_id": ctx.module_id,
                        "instance_id": ctx.instance_id,
                        "error": f"Authentication failed (HTTP {r_skills.status_code}). Check credentials.",
                    }
                elif r_skills.status_code == 404:
                    warnings.append(
                        "Native /api/3.0/mlflow/skills not detected on this server; "
                        + (
                            "Model Registry fallback is enabled for skills."
                            if self._fallback_enabled(ctx)
                            else "enable Model Registry fallback to store skills."
                        )
                    )

                # 3. Check Registered Models (also discovers fallback skills & tagged prompts)
                r_models = await client.get(
                    "/api/2.0/mlflow/registered-models/search",
                    params={"max_results": 200},
                )
                if r_models.status_code == 200:
                    rm_list = r_models.json().get("registered_models") or []
                    for rm in rm_list:
                        tags = _tags_to_dict(rm.get("tags"))
                        if tags.get("ratatosk.kind") == "skill":
                            if not skills_api_native:
                                skills_count += 1
                        elif tags.get("mlflow.prompt.is_prompt") == "true":
                            prompts_count += 1
                        else:
                            models_count += 1
                elif r_models.status_code in (401, 403):
                    return {
                        "ok": False,
                        "module_id": ctx.module_id,
                        "instance_id": ctx.instance_id,
                        "error": f"Authentication failed on MLflow API (HTTP {r_models.status_code}).",
                    }

                # 4. Check dedicated Prompt Registry endpoint if available
                if prompts_count == 0:
                    try:
                        r_prompts = await client.post(
                            "/api/2.0/mlflow/prompts/search",
                            json={"max_results": 100},
                        )
                        if r_prompts.status_code == 200:
                            p_data = r_prompts.json()
                            p_list = (
                                p_data
                                if isinstance(p_data, list)
                                else p_data.get("prompts") or []
                            )
                            prompts_count = len(p_list)
                    except Exception:  # noqa: BLE001
                        pass

        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "module_id": ctx.module_id,
                "instance_id": ctx.instance_id,
                "name": ctx.name,
                "error": str(exc),
            }

        return {
            "ok": True,
            "module_id": ctx.module_id,
            "instance_id": ctx.instance_id,
            "name": ctx.name,
            "base_url": self._base_url(ctx),
            "server_version": server_version,
            "skills_api_native": skills_api_native,
            "skills_count": skills_count,
            "prompts_count": prompts_count,
            "models_count": models_count,
            "warnings": warnings,
        }

    # ==================== SKILLS FEDERATION ====================

    def _native_skill_dict_to_view(
        self,
        ctx: ModuleContext,
        raw: dict[str, Any],
        *,
        known_files: Mapping[str, bytes] | None = None,
    ) -> UnifiedSkillView:
        name = normalize_customization_slug(
            str(raw.get("name") or "skill"), fallback="skill"
        )
        desc = raw.get("description")
        version = str(raw.get("version") or raw.get("latest_version") or "1")
        tags = _tags_to_dict(raw.get("tags"))
        aliases = _aliases_to_dict(raw.get("aliases"))
        status = str(raw.get("status") or "active").lower()

        raw_files: dict[str, bytes] = {}
        if known_files:
            raw_files = {sanitize_relative_path(k): bytes(v) for k, v in known_files.items()}
        elif raw.get("files"):
            raw_files = _decode_files_payload(raw.get("files"))
        elif raw.get("content"):
            raw_files = {"SKILL.md": str(raw["content"]).encode("utf-8")}

        file_summaries = [
            SkillFileSummary(
                relative_path=rel,
                mime_type=guess_mime_type(rel),
                file_size=len(b),
                sha256=sha256_bytes(b),
                is_entrypoint=(rel == "SKILL.md"),
            )
            for rel, b in sorted(raw_files.items())
        ]
        if not file_summaries:
            file_summaries = [
                SkillFileSummary(
                    relative_path="SKILL.md",
                    mime_type="text/markdown",
                    file_size=0,
                    sha256="",
                    is_entrypoint=True,
                )
            ]

        return UnifiedSkillView(
            id=f"module:{ctx.instance_id}:{name}",
            name=name,
            description=str(desc).strip() if desc else None,
            version=version,
            is_global=ctx.is_global,
            user_id=ctx.user_id,
            is_active=(status != "deleted"),
            storage=ctx.storage_key,
            storage_label=ctx.name,
            module_id=ctx.module_id,
            module_instance_id=ctx.instance_id,
            read_only=False,
            source_url=f"{self._base_url(ctx)}/api/3.0/mlflow/skills/{self._skill_path_segment(ctx, name)}",
            content_hash=(
                str(raw.get("digest"))
                if raw.get("digest")
                else (compute_bundle_hash(raw_files) if raw_files else version)
            ),
            frontmatter={
                "mlflow_mode": "native_v3",
                "mlflow_status": status,
                "mlflow_source_type": raw.get("source_type"),
                "mlflow_source": raw.get("source"),
                "mlflow_aliases": aliases,
                "mlflow_tags": tags,
                "organization": raw.get("organization") or self._org(ctx) or None,
            },
            files=file_summaries,
            created_at=_ms_to_dt(raw.get("creation_timestamp")),
            updated_at=_ms_to_dt(raw.get("last_updated_timestamp")),
        )

    def _fallback_rm_to_view(
        self, ctx: ModuleContext, rm: dict[str, Any]
    ) -> UnifiedSkillView | None:
        tags = _tags_to_dict(rm.get("tags"))
        if tags.get("ratatosk.kind") != "skill":
            return None
        rm_name = str(rm.get("name") or "")
        slug = tags.get("ratatosk.skill_name") or rm_name.removeprefix(
            _FALLBACK_MODEL_PREFIX
        )
        slug = normalize_customization_slug(slug, fallback="skill")
        desc = tags.get("ratatosk.description") or rm.get("description") or None
        version = tags.get("ratatosk.version") or "1.0.0"

        files_map: dict[str, bytes] = {}
        latest_versions = rm.get("latest_versions") or []
        if latest_versions and isinstance(latest_versions[0], dict):
            lv_tags = _tags_to_dict(latest_versions[0].get("tags"))
            if "ratatosk.files_json" in lv_tags:
                try:
                    files_map = _decode_files_payload(
                        json.loads(lv_tags["ratatosk.files_json"])
                    )
                except Exception:  # noqa: BLE001
                    pass
        if not files_map and "ratatosk.files_json" in tags:
            try:
                files_map = _decode_files_payload(json.loads(tags["ratatosk.files_json"]))
            except Exception:  # noqa: BLE001
                pass

        file_summaries = [
            SkillFileSummary(
                relative_path=rel,
                mime_type=guess_mime_type(rel),
                file_size=len(b),
                sha256=sha256_bytes(b),
                is_entrypoint=(rel == "SKILL.md"),
            )
            for rel, b in sorted(files_map.items())
        ]
        return UnifiedSkillView(
            id=f"module:{ctx.instance_id}:{slug}",
            name=slug,
            description=str(desc).strip() if desc else None,
            version=version,
            is_global=ctx.is_global,
            user_id=ctx.user_id,
            is_active=True,
            storage=ctx.storage_key,
            storage_label=ctx.name,
            module_id=ctx.module_id,
            module_instance_id=ctx.instance_id,
            read_only=False,
            source_url=f"{self._base_url(ctx)}/#/models/{quote(rm_name, safe='')}",
            content_hash=compute_bundle_hash(files_map) if files_map else version,
            frontmatter={
                "mlflow_model_name": rm_name,
                "mlflow_mode": "model_registry_fallback",
            },
            files=file_summaries,
            created_at=_ms_to_dt(rm.get("creation_timestamp")),
            updated_at=_ms_to_dt(rm.get("last_updated_timestamp")),
        )

    async def list_skills(
        self,
        ctx: ModuleContext,
        *,
        only_active: bool = False,
    ) -> list[UnifiedSkillView]:
        params: dict[str, Any] = {"max_results": 200}
        org = self._org(ctx)
        if org:
            safe_org = org.replace("'", "\\'")
            params["filter_string"] = f"organization = '{safe_org}'"

        async with self._build_client(ctx) as client:
            r = await client.get("/api/3.0/mlflow/skills", params=params)
            if r.status_code == 200:
                payload = r.json()
                raw_items = (
                    payload
                    if isinstance(payload, list)
                    else payload.get("skills") or payload.get("items") or []
                )
                views = [
                    self._native_skill_dict_to_view(ctx, item)
                    for item in raw_items
                    if isinstance(item, dict)
                ]
                if only_active:
                    views = [v for v in views if v.is_active]
                return views

            if r.status_code == 404 and self._fallback_enabled(ctx):
                r_rm = await client.get(
                    "/api/2.0/mlflow/registered-models/search",
                    params={"max_results": 200},
                )
                if r_rm.status_code == 200:
                    views = []
                    for rm in r_rm.json().get("registered_models") or []:
                        v = self._fallback_rm_to_view(ctx, rm)
                        if v is not None:
                            views.append(v)
                    return views
                return []

            raise _mlflow_http_error(r, "list_skills")

    async def read_skill_file(
        self,
        ctx: ModuleContext,
        skill_name: str,
        relative_path: str = "SKILL.md",
    ) -> tuple[bytes, str, list[str]]:
        clean_rel = sanitize_relative_path(relative_path or "SKILL.md")
        seg = self._skill_path_segment(ctx, skill_name)

        async with self._build_client(ctx) as client:
            # 1. Native MLflow 3.18+ Skill Registry version resolution
            ver_obj = await self._resolve_native_skill_version(client, ctx, skill_name)
            if ver_obj is not None:
                # 1a. Inline files (if returned by a custom/mock server)
                files_map = _decode_files_payload(ver_obj.get("files"))
                if not files_map and ver_obj.get("content"):
                    files_map["SKILL.md"] = str(ver_obj["content"]).encode("utf-8")
                if clean_rel in files_map:
                    return (
                        files_map[clean_rel],
                        guess_mime_type(clean_rel),
                        sorted(files_map.keys()),
                    )

                # 1b. Standard MLflow artifact store (`mlflow-artifacts:/skills/...`)
                source_str = str(
                    ver_obj.get("source") or ver_obj.get("artifact_uri") or ""
                ).strip()
                subpath = str(ver_obj.get("subpath") or "").strip("/")

                if source_str.startswith("mlflow-artifacts:/"):
                    art_prefix = source_str.removeprefix("mlflow-artifacts:/").strip("/")
                    if subpath:
                        art_prefix = f"{art_prefix}/{subpath}"
                    avail = await self._list_mlflow_artifacts_recursive(client, art_prefix)
                    r_art = await client.get(
                        f"/api/2.0/mlflow-artifacts/artifacts/{quote(art_prefix, safe='/')}/{quote(clean_rel, safe='/')}"
                    )
                    if r_art.status_code == 200:
                        return (
                            r_art.content,
                            guess_mime_type(clean_rel),
                            sorted(set(avail) | {clean_rel}),
                        )
                    raise FileNotFoundError(
                        f"File '{clean_rel}' not found in MLflow artifact '{art_prefix}' (HTTP {r_art.status_code})."
                    )

                # 1c. External Git / ZIP source registered in MLflow Skill Registry
                source_type = str(ver_obj.get("source_type") or "").lower()
                if source_str.startswith(("http://", "https://")) and source_type in (
                    "git",
                    "zip",
                ):
                    fetch_url = source_str
                    if source_type == "git" and "github.com" in source_str.lower():
                        ref = str(ver_obj.get("ref") or "HEAD").strip()
                        base_git = source_str.removesuffix(".git").rstrip("/")
                        fetch_url = (
                            f"{base_git}/tree/{ref}/{subpath}"
                            if subpath
                            else f"{base_git}/tree/{ref}"
                        )
                    fetched_files, _fb = await fetch_files_from_url(fetch_url)
                    if clean_rel in fetched_files:
                        return (
                            fetched_files[clean_rel],
                            guess_mime_type(clean_rel),
                            sorted(fetched_files.keys()),
                        )

                raise FileNotFoundError(
                    f"File '{clean_rel}' not found in MLflow skill '{skill_name}'."
                )

            # 2. Model Registry fallback when native endpoint returns 404
            r_probe = await client.get(f"/api/3.0/mlflow/skills/{seg}")
            if r_probe.status_code == 404 and self._fallback_enabled(ctx):
                rm_name = f"{_FALLBACK_MODEL_PREFIX}{normalize_customization_slug(skill_name, fallback='skill')}"
                r_rm = await client.get(
                    "/api/2.0/mlflow/registered-models/get",
                    params={"name": rm_name},
                )
                if r_rm.status_code != 200:
                    raise LookupError(f"Skill '{skill_name}' not found in MLflow.")
                rm = r_rm.json().get("registered_model") or {}
                tags = _tags_to_dict(rm.get("tags"))
                files_map = {}
                if "ratatosk.files_json" in tags:
                    files_map = _decode_files_payload(
                        json.loads(tags["ratatosk.files_json"])
                    )
                if clean_rel not in files_map:
                    raise FileNotFoundError(
                        f"File '{clean_rel}' not found in MLflow skill '{skill_name}'."
                    )
                return (
                    files_map[clean_rel],
                    guess_mime_type(clean_rel),
                    sorted(files_map.keys()),
                )

            raise LookupError(f"Skill '{skill_name}' not found in MLflow.")

    async def upsert_skill(
        self,
        ctx: ModuleContext,
        skill_name: str,
        files: Mapping[str, bytes],
        *,
        description: str | None = None,
        version: str | None = None,
    ) -> UnifiedSkillView:
        slug = normalize_customization_slug(skill_name, fallback="skill")
        clean_files = {sanitize_relative_path(k): bytes(v) for k, v in files.items()}
        if "SKILL.md" not in clean_files:
            raise ValueError("Skill bundle must contain SKILL.md.")

        parsed = parse_skill_md(
            clean_files["SKILL.md"].decode("utf-8", errors="replace"),
            fallback_name=slug,
        )
        eff_desc = description if description is not None else parsed.description
        eff_ver = version or parsed.version or "1.0.0"

        org = self._org(ctx)
        seg = self._skill_path_segment(ctx, slug)
        digest = compute_mlflow_tree_digest(clean_files)
        tar_gz_bytes = pack_mlflow_tar_gz(clean_files)
        metadata_json = json.dumps(
            {
                "name": slug,
                "organization": org,
                "digest": digest,
                "status": "active",
            }
        )

        async with self._build_client(ctx, timeout=30.0) as client:
            # 1. Official MLflow 3.18+ atomic multipart registration:
            #    POST /api/3.0/mlflow/skills/[<@org>/]<name>/versions
            r = await client.post(
                f"/api/3.0/mlflow/skills/{seg}/versions",
                files={
                    "metadata": (None, metadata_json, "application/json"),
                    "content": ("content.tar.gz", tar_gz_bytes, "application/gzip"),
                },
            )
            if r.status_code in (200, 201):
                ver_resp = r.json()
                # Also sync description on parent Skill if explicitly provided
                if eff_desc:
                    try:
                        await client.patch(
                            f"/api/3.0/mlflow/skills/{seg}",
                            json={"description": eff_desc},
                        )
                    except Exception:  # noqa: BLE001
                        pass
                ver_resp.setdefault("name", slug)
                ver_resp.setdefault("description", eff_desc)
                ver_resp.setdefault("organization", org)
                ver_resp.setdefault("digest", digest)
                return self._native_skill_dict_to_view(
                    ctx, ver_resp, known_files=clean_files
                )

            # 2. Fallback to MLflow Model Registry ONLY when server lacks /api/3.0/mlflow/skills (404/405)
            if r.status_code in (404, 405) and self._fallback_enabled(ctx):
                rm_name = f"{_FALLBACK_MODEL_PREFIX}{slug}"
                encoded_files = _encode_files_payload(clean_files)
                files_json = json.dumps(encoded_files, ensure_ascii=False)
                rm_tags = [
                    {"key": "ratatosk.kind", "value": "skill"},
                    {"key": "ratatosk.skill_name", "value": slug},
                    {"key": "ratatosk.version", "value": eff_ver},
                    {"key": "ratatosk.description", "value": (eff_desc or "")[:2000]},
                    {"key": "ratatosk.files_json", "value": files_json},
                ]
                r_create = await client.post(
                    "/api/2.0/mlflow/registered-models/create",
                    json={
                        "name": rm_name,
                        "description": eff_desc or f"Ratatosk Skill '{slug}'",
                        "tags": rm_tags,
                    },
                )
                if r_create.status_code == 400 and "RESOURCE_ALREADY_EXISTS" in r_create.text:
                    for tag in rm_tags:
                        r_tag = await client.post(
                            "/api/2.0/mlflow/registered-models/set-tag",
                            json={
                                "name": rm_name,
                                "key": tag["key"],
                                "value": tag["value"],
                            },
                        )
                        if r_tag.status_code >= 400:
                            raise _mlflow_http_error(r_tag, "registered-models/set-tag")
                elif r_create.status_code >= 400:
                    raise _mlflow_http_error(r_create, "registered-models/create")

                file_summaries = [
                    SkillFileSummary(
                        relative_path=rel,
                        mime_type=guess_mime_type(rel),
                        file_size=len(b),
                        sha256=sha256_bytes(b),
                        is_entrypoint=(rel == "SKILL.md"),
                    )
                    for rel, b in sorted(clean_files.items())
                ]
                return UnifiedSkillView(
                    id=f"module:{ctx.instance_id}:{slug}",
                    name=slug,
                    description=eff_desc,
                    version=eff_ver,
                    is_global=ctx.is_global,
                    user_id=ctx.user_id,
                    is_active=True,
                    storage=ctx.storage_key,
                    storage_label=ctx.name,
                    module_id=ctx.module_id,
                    module_instance_id=ctx.instance_id,
                    read_only=False,
                    source_url=f"{self._base_url(ctx)}/#/models/{quote(rm_name, safe='')}",
                    content_hash=compute_bundle_hash(clean_files),
                    frontmatter={
                        "mlflow_model_name": rm_name,
                        "mlflow_mode": "model_registry_fallback",
                    },
                    files=file_summaries,
                    updated_at=datetime.now(UTC),
                )

            raise _mlflow_http_error(r, f"register skill '{slug}'")

    async def delete_skill(self, ctx: ModuleContext, skill_name: str) -> bool:
        seg = self._skill_path_segment(ctx, skill_name)
        async with self._build_client(ctx) as client:
            r = await client.delete(f"/api/3.0/mlflow/skills/{seg}")
            if r.status_code in (200, 204):
                return True
            if r.status_code == 404 and self._fallback_enabled(ctx):
                rm_name = f"{_FALLBACK_MODEL_PREFIX}{normalize_customization_slug(skill_name, fallback='skill')}"
                r_del = await client.request(
                    "DELETE",
                    "/api/2.0/mlflow/registered-models/delete",
                    json={"name": rm_name},
                )
                return r_del.status_code in (200, 204)
            return False

    # ==================== PROMPTS & REGISTERED MODELS FEDERATION ====================

    async def list_prompts(self, ctx: ModuleContext) -> list[dict[str, Any]]:
        prompts_out: list[dict[str, Any]] = []
        async with self._build_client(ctx) as client:
            # 1. Dedicated Prompt Registry search endpoint (MLflow 3)
            try:
                r = await client.post(
                    "/api/2.0/mlflow/prompts/search",
                    json={"max_results": 200},
                )
                if r.status_code == 200:
                    data = r.json()
                    items = (
                        data if isinstance(data, list) else data.get("prompts") or []
                    )
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        prompts_out.append(
                            {
                                "id": f"module:{ctx.instance_id}:prompt:{item.get('name')}",
                                "name": str(item.get("name") or ""),
                                "description": item.get("description")
                                or item.get("commit_message"),
                                "content": item.get("template") or "",
                                "version": str(item.get("version") or "1"),
                                "tags": _tags_to_dict(item.get("tags")),
                                "aliases": item.get("aliases") or [],
                                "read_only": True,
                            }
                        )
                    if prompts_out:
                        return prompts_out
            except Exception:  # noqa: BLE001
                pass

            # 2. MLflow OSS prompt-tagged registered models (`mlflow.prompt.is_prompt = 'true'`)
            r_rm = await client.get(
                "/api/2.0/mlflow/registered-models/search",
                params={"max_results": 200},
            )
            if r_rm.status_code == 200:
                for rm in r_rm.json().get("registered_models") or []:
                    tags = _tags_to_dict(rm.get("tags"))
                    if tags.get("mlflow.prompt.is_prompt") != "true":
                        continue
                    latest = (rm.get("latest_versions") or [{}])[0]
                    lv_tags = (
                        _tags_to_dict(latest.get("tags"))
                        if isinstance(latest, dict)
                        else {}
                    )
                    prompts_out.append(
                        {
                            "id": f"module:{ctx.instance_id}:prompt:{rm.get('name')}",
                            "name": str(rm.get("name") or ""),
                            "description": rm.get("description")
                            or lv_tags.get("mlflow.prompt.commit_message"),
                            "content": lv_tags.get("mlflow.prompt.text") or "",
                            "version": str(latest.get("version") or "1")
                            if isinstance(latest, dict)
                            else "1",
                            "tags": tags,
                            "aliases": rm.get("aliases") or [],
                            "read_only": True,
                        }
                    )
        return prompts_out

    async def list_models(self, ctx: ModuleContext) -> list[dict[str, Any]]:
        models_out: list[dict[str, Any]] = []
        async with self._build_client(ctx) as client:
            r = await client.get(
                "/api/2.0/mlflow/registered-models/search",
                params={"max_results": 200},
            )
            if r.status_code != 200:
                return []
            for rm in r.json().get("registered_models") or []:
                tags = _tags_to_dict(rm.get("tags"))
                if (
                    tags.get("ratatosk.kind") == "skill"
                    or tags.get("mlflow.prompt.is_prompt") == "true"
                ):
                    continue
                versions = []
                for v in rm.get("latest_versions") or []:
                    if isinstance(v, dict):
                        versions.append(
                            {
                                "version": str(v.get("version") or ""),
                                "status": v.get("status"),
                                "stage": v.get("current_stage"),
                                "run_id": v.get("run_id"),
                                "source": v.get("source"),
                            }
                        )
                models_out.append(
                    {
                        "id": f"module:{ctx.instance_id}:model:{rm.get('name')}",
                        "name": str(rm.get("name") or ""),
                        "description": rm.get("description"),
                        "tags": tags,
                        "aliases": rm.get("aliases") or [],
                        "latest_versions": versions,
                        "created_at": (
                            dt.isoformat()
                            if (dt := _ms_to_dt(rm.get("creation_timestamp")))
                            else None
                        ),
                        "updated_at": (
                            dt.isoformat()
                            if (dt := _ms_to_dt(rm.get("last_updated_timestamp")))
                            else None
                        ),
                    }
                )
        return models_out

    # ==================== CUSTOM ACTIONS ====================

    async def handle_action(
        self,
        ctx: ModuleContext,
        action: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if action == "test":
            return await self.test_connection(ctx)
        if action == "list_models":
            return {"models": await self.list_models(ctx)}
        if action == "list_prompts":
            return {"prompts": await self.list_prompts(ctx)}
        if action == "list_skills":
            skills = await self.list_skills(ctx)
            return {"skills": [s.to_dict(include_files=True) for s in skills]}
        return await super().handle_action(ctx, action, payload)
