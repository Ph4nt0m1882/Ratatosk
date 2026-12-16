import asyncio
import contextlib
import json
import logging
import os
import platform
import re
import shutil
import socket
import sys
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, field_validator

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import (
    OpenAICompatibleProviderConfig,
    dynamic_settings,
    normalize_provider_slug,
)
from ratatosk.providers.openai_compatible import test_openai_compatible_connection

logger = logging.getLogger(__name__)

DockerEngineType = Literal["vllm", "ollama", "llama_cpp"]
DeployProfileTier = Literal["light", "balanced", "quality"]

CONTAINER_PREFIX = "ratatosk-llm-"
MANAGED_LABEL = "ratatosk.managed=true"
MAX_STORED_JOBS = 30

_SAFE_MODEL_RE = re.compile(r"^[a-zA-Z0-9._:/@-]{1,200}$")
_SAFE_IMAGE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/@-]{0,199}$")
_SAFE_CONTAINER_RE = re.compile(r"^ratatosk-llm-[a-z0-9][a-z0-9_-]{0,60}$")
_SAFE_DOCKER_HOST_RE = re.compile(
    r"^(?:unix://[^\s;|&]+|tcp://[a-zA-Z0-9._:-]+|ssh://[a-zA-Z0-9._@:-]+)$"
)
_HF_REPO_RE = re.compile(r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+$")

_DEFAULT_PORT_BY_ENGINE: dict[str, int] = {
    "vllm": 8001,
    "ollama": 11435,
    "llama_cpp": 8081,
}

_DEFAULT_IMAGE_BY_ENGINE: dict[str, str] = {
    "vllm": "vllm/vllm-openai:latest",
    "ollama": "ollama/ollama:latest",
    "llama_cpp_cuda": "ghcr.io/ggml-org/llama.cpp:server-cuda",
    "llama_cpp_cpu": "ghcr.io/ggml-org/llama.cpp:server",
}


class DockerDeployPreset(BaseModel):
    id: str
    label: str
    friendly_name: str = ""
    profile: DeployProfileTier = "balanced"
    engine: DockerEngineType
    model: str
    description: str
    estimated_vram_gb: float
    min_ram_gb: float = 8.0
    disk_gb: float = 5.0
    supports_cpu: bool = False
    context_window: int = 8192
    gpu_memory_utilization: float = 0.85
    quantization: str | None = None
    tool_call_parser: str | None = None
    requires_hf_token: bool = False
    recommended_for_8gb: bool = True
    tags: list[str] = Field(default_factory=list)


DOCKER_DEPLOY_PRESETS: tuple[DockerDeployPreset, ...] = (
    DockerDeployPreset(
        id="vllm-qwen25-7b-awq",
        label="vLLM — Qwen2.5 7B AWQ (4-bit)",
        friendly_name="Assistant Équilibré GPU (Rapide)",
        profile="balanced",
        engine="vllm",
        model="Qwen/Qwen2.5-7B-Instruct-AWQ",
        description="Best quality/speed balance for 8 GB NVIDIA VRAM with tool calling.",
        estimated_vram_gb=5.5,
        min_ram_gb=8.0,
        disk_gb=5.5,
        supports_cpu=False,
        context_window=8192,
        gpu_memory_utilization=0.85,
        quantization="awq_marlin",
        tool_call_parser="hermes",
        requires_hf_token=False,
        recommended_for_8gb=True,
        tags=["fast", "tools", "multilingual"],
    ),
    DockerDeployPreset(
        id="vllm-qwen25-3b",
        label="vLLM — Qwen2.5 3B Instruct (FP16)",
        friendly_name="Assistant Compact GPU",
        profile="light",
        engine="vllm",
        model="Qwen/Qwen2.5-3B-Instruct",
        description="Compact unquantized Qwen2.5 3B model for 8 GB NVIDIA VRAM.",
        estimated_vram_gb=6.4,
        min_ram_gb=8.0,
        disk_gb=6.2,
        supports_cpu=False,
        context_window=8192,
        gpu_memory_utilization=0.85,
        quantization=None,
        tool_call_parser="hermes",
        requires_hf_token=False,
        recommended_for_8gb=True,
        tags=["compact", "tools"],
    ),
    DockerDeployPreset(
        id="ollama-qwen25-7b",
        label="Ollama — Qwen2.5 7B (Q4_K_M)",
        friendly_name="Assistant Familial Polyvalent (7B)",
        profile="balanced",
        engine="ollama",
        model="qwen2.5:7b",
        description="Easy all-in-one container (~5.2 GB VRAM); also falls back to CPU.",
        estimated_vram_gb=5.2,
        min_ram_gb=8.0,
        disk_gb=4.7,
        supports_cpu=True,
        context_window=8192,
        requires_hf_token=False,
        recommended_for_8gb=True,
        tags=["easy", "tools", "cpu-fallback"],
    ),
    DockerDeployPreset(
        id="ollama-qwen25-3b",
        label="Ollama — Qwen2.5 3B (Fast)",
        friendly_name="Assistant Léger (Petits PC & CPU)",
        profile="light",
        engine="ollama",
        model="qwen2.5:3b",
        description="Ultra-lightweight model (~2.5 GB VRAM); runs smoothly on CPU too.",
        estimated_vram_gb=2.5,
        min_ram_gb=4.0,
        disk_gb=2.2,
        supports_cpu=True,
        context_window=8192,
        requires_hf_token=False,
        recommended_for_8gb=True,
        tags=["lightweight", "cpu-friendly", "fast"],
    ),
    DockerDeployPreset(
        id="llamacpp-qwen25-7b",
        label="llama.cpp — Qwen2.5 7B GGUF (Q4_K_M)",
        friendly_name="Assistant Léger GGUF (7B)",
        profile="balanced",
        engine="llama_cpp",
        model="Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M",
        description="Minimal overhead C++ server with automatic CUDA or CPU image.",
        estimated_vram_gb=5.0,
        min_ram_gb=8.0,
        disk_gb=4.7,
        supports_cpu=True,
        context_window=8192,
        requires_hf_token=False,
        recommended_for_8gb=True,
        tags=["gguf", "low-overhead", "cpu-fallback"],
    ),
    DockerDeployPreset(
        id="ollama-qwen25-14b",
        label="Ollama — Qwen2.5 14B (Q4_K_M)",
        friendly_name="Assistant Haute Qualité (14B)",
        profile="quality",
        engine="ollama",
        model="qwen2.5:14b",
        description="High-quality 14B assistant for 12+ GB VRAM GPUs or 16+ GB RAM hosts.",
        estimated_vram_gb=10.5,
        min_ram_gb=16.0,
        disk_gb=9.0,
        supports_cpu=True,
        context_window=8192,
        requires_hf_token=False,
        recommended_for_8gb=False,
        tags=["quality", "tools", "multilingual"],
    ),
)


def load_curated_docker_presets() -> list[DockerDeployPreset]:
    """Load curated local-model presets from optional local registry cache or built-in defaults.

    Prepared for future sync with `Ph4nt0m1882/AI_registery` (stored in `app_dir/local_models_registry.json`).
    """
    registry_path = settings.app_dir / "local_models_registry.json"
    if registry_path.exists():
        try:
            raw = json.loads(registry_path.read_text(encoding="utf-8"))
            raw_presets = raw.get("presets") if isinstance(raw, dict) else None
            if isinstance(raw_presets, list) and raw_presets:
                parsed = [
                    DockerDeployPreset.model_validate(item)
                    for item in raw_presets
                    if isinstance(item, dict)
                ]
                if parsed:
                    return parsed
        except (OSError, ValueError):
            logger.debug("Falling back to built-in Docker deploy presets", exc_info=True)
    return list(DOCKER_DEPLOY_PRESETS)


class AutoDockerDeployRequest(BaseModel):
    """Zero-jargon deployment request for non-technical users."""

    preset_id: str = Field(
        default="recommended",
        min_length=1,
        max_length=64,
        description="'recommended', a profile tier ('light'/'balanced'/'quality'), or an exact preset ID.",
    )
    hf_token: str = Field(default="", max_length=256)
    api_key: str = Field(default="", max_length=256)
    docker_host: str = Field(default="", max_length=256)
    public_host: str | None = Field(default=None, max_length=128)
    bind_host: str = Field(default="127.0.0.1", max_length=64)

    @field_validator("bind_host")
    @classmethod
    def _validate_bind_host(cls, v: str) -> str:
        clean = v.strip()
        if clean not in ("127.0.0.1", "0.0.0.0", "localhost"):
            raise ValueError("bind_host must be '127.0.0.1', 'localhost', or '0.0.0.0'")
        return clean

    @field_validator("docker_host")
    @classmethod
    def _validate_docker_host(cls, v: str) -> str:
        clean = v.strip()
        if clean and not _SAFE_DOCKER_HOST_RE.match(clean):
            raise ValueError(
                "docker_host must be empty (local) or start with unix://, tcp://, or ssh://"
            )
        return clean


class DockerDeployRequest(BaseModel):
    engine: DockerEngineType = "vllm"
    model: str = Field(..., min_length=1, max_length=200)
    provider_id: str | None = Field(default=None, max_length=48)
    display_name: str | None = Field(default=None, max_length=100)
    host_port: int | None = Field(default=None, ge=1024, le=65535)
    bind_host: str = Field(default="127.0.0.1", max_length=64)
    use_gpu: bool = True
    context_window: int = Field(default=8192, ge=512, le=131072)
    gpu_memory_utilization: float = Field(default=0.85, ge=0.2, le=0.98)
    quantization: str | None = Field(default=None, max_length=40)
    tool_call_parser: str | None = Field(default=None, max_length=40)
    api_key: str = Field(default="", max_length=256)
    hf_token: str = Field(default="", max_length=256)
    custom_image: str | None = Field(default=None, max_length=200)
    docker_host: str = Field(default="", max_length=256)
    public_host: str | None = Field(default=None, max_length=128)
    supports_tools: bool = True
    supports_vision: bool = False

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        clean = v.strip()
        if not _SAFE_MODEL_RE.match(clean):
            raise ValueError(
                "Invalid model identifier. Allowed characters: letters, digits, . _ : / @ -"
            )
        return clean

    @field_validator("bind_host")
    @classmethod
    def _validate_bind_host(cls, v: str) -> str:
        clean = v.strip()
        if clean not in ("127.0.0.1", "0.0.0.0", "localhost"):
            raise ValueError("bind_host must be '127.0.0.1', 'localhost', or '0.0.0.0'")
        return clean

    @field_validator("docker_host")
    @classmethod
    def _validate_docker_host(cls, v: str) -> str:
        clean = v.strip()
        if clean and not _SAFE_DOCKER_HOST_RE.match(clean):
            raise ValueError(
                "docker_host must be empty (local) or start with unix://, tcp://, or ssh://"
            )
        return clean

    @field_validator("quantization", "tool_call_parser")
    @classmethod
    def _validate_opt_token(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            return None
        if not re.match(r"^[a-zA-Z0-9_-]{1,40}$", clean):
            raise ValueError("Invalid parameter value.")
        return clean

    @field_validator("custom_image")
    @classmethod
    def _validate_custom_image(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            return None
        if not _SAFE_IMAGE_RE.match(clean):
            raise ValueError(
                "Invalid Docker image reference. Allowed characters: letters, digits, . _ : / @ -"
            )
        return clean


def _docker_env(docker_host: str = "") -> dict[str, str]:
    env = dict(os.environ)
    if docker_host.strip():
        env["DOCKER_HOST"] = docker_host.strip()
    return env


def _is_wsl() -> bool:
    if sys.platform != "linux":
        return False
    try:
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore")
        return "microsoft" in proc_ver.lower() or "wsl" in proc_ver.lower()
    except OSError:
        return False


def _is_local_port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_available_port(engine: DockerEngineType, preferred: int | None = None) -> int:
    """Pick a free host port avoiding Ratatosk (8000) and already-used ports."""
    used_ports = {8000}
    for cfg in dynamic_settings.openai_compatible_providers:
        m = re.search(r":(\d+)(?:/|$)", cfg.base_url)
        if m:
            used_ports.add(int(m.group(1)))

    if preferred is not None:
        return preferred

    start = _DEFAULT_PORT_BY_ENGINE.get(engine, 8001)
    for candidate in range(start, start + 100):
        if candidate not in used_ports and _is_local_port_free(candidate):
            return candidate
    return start


def build_container_name(provider_id: str) -> str:
    slug = normalize_provider_slug(provider_id, fallback="local")
    return f"{CONTAINER_PREFIX}{slug}"[:63]


def validate_managed_container_name(name: str) -> str:
    clean = name.strip()
    if not _SAFE_CONTAINER_RE.match(clean):
        raise ValueError(
            f"Refusing to operate on non-managed container name '{clean}'."
        )
    return clean


def resolve_docker_image(req: DockerDeployRequest) -> str:
    if req.custom_image and req.custom_image.strip():
        return req.custom_image.strip()
    if req.engine == "vllm":
        return _DEFAULT_IMAGE_BY_ENGINE["vllm"]
    if req.engine == "ollama":
        return _DEFAULT_IMAGE_BY_ENGINE["ollama"]
    return (
        _DEFAULT_IMAGE_BY_ENGINE["llama_cpp_cuda"]
        if req.use_gpu
        else _DEFAULT_IMAGE_BY_ENGINE["llama_cpp_cpu"]
    )


def build_docker_run_command(
    req: DockerDeployRequest,
    *,
    provider_id: str,
    container_name: str,
    host_port: int,
) -> tuple[str, list[str]]:
    """Build a safe `docker run` argv list (no shell interpolation) and return `(image, argv)`."""
    image = resolve_docker_image(req)
    cmd: list[str] = [
        "docker",
        "run",
        "-d",
        "--name",
        container_name,
        "--restart",
        "unless-stopped",
        "--label",
        MANAGED_LABEL,
        "--label",
        f"ratatosk.provider_id={provider_id}",
        "--label",
        f"ratatosk.engine={req.engine}",
        "--label",
        f"ratatosk.model={req.model}",
        "--label",
        f"ratatosk.port={host_port}",
    ]

    if req.use_gpu:
        cmd.extend(["--gpus", "all"])

    if req.engine == "vllm":
        cmd.extend(
            [
                "--ipc=host",
                "-p",
                f"{req.bind_host}:{host_port}:8000",
                "-v",
                "ratatosk-hf-cache:/root/.cache/huggingface",
            ]
        )
        if req.hf_token.strip():
            cmd.extend(["-e", f"HF_TOKEN={req.hf_token.strip()}"])
        cmd.append(image)
        cmd.extend(
            [
                "--model",
                req.model,
                "--host",
                "0.0.0.0",
                "--port",
                "8000",
                "--gpu-memory-utilization",
                f"{req.gpu_memory_utilization:.2f}",
                "--max-model-len",
                str(req.context_window),
            ]
        )
        if req.quantization:
            cmd.extend(["--quantization", req.quantization])
        if req.api_key.strip():
            cmd.extend(["--api-key", req.api_key.strip()])
        if req.supports_tools and req.tool_call_parser:
            cmd.extend(
                [
                    "--enable-auto-tool-choice",
                    "--tool-call-parser",
                    req.tool_call_parser,
                ]
            )
    elif req.engine == "ollama":
        cmd.extend(
            [
                "-p",
                f"{req.bind_host}:{host_port}:11434",
                "-v",
                "ratatosk-ollama-data:/root/.ollama",
                "-e",
                f"OLLAMA_CONTEXT_LENGTH={req.context_window}",
                image,
            ]
        )
    elif req.engine == "llama_cpp":
        cmd.extend(
            [
                "-p",
                f"{req.bind_host}:{host_port}:8080",
                "-v",
                "ratatosk-llamacpp-cache:/root/.cache/llama.cpp",
            ]
        )
        if req.hf_token.strip():
            cmd.extend(["-e", f"HF_TOKEN={req.hf_token.strip()}"])
        cmd.append(image)
        cmd.extend(
            [
                "-hf",
                req.model,
                "--host",
                "0.0.0.0",
                "--port",
                "8080",
                "--ctx-size",
                str(req.context_window),
                "--jinja",
            ]
        )
        if req.use_gpu:
            cmd.extend(["-ngl", "99"])
        if req.api_key.strip():
            cmd.extend(["--api-key", req.api_key.strip()])

    return image, cmd


async def _run_cmd(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", f"Command timed out after {timeout}s"
    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


def _read_local_memory_gb() -> tuple[float | None, float | None]:
    """Read `(total_ram_gb, available_ram_gb)` on Linux/WSL without external dependencies."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return None, None
    try:
        total_kb: int | None = None
        avail_kb: int | None = None
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    total_kb = int(parts[1])
            elif line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    avail_kb = int(parts[1])
            if total_kb is not None and avail_kb is not None:
                break
        total_gb = round(total_kb / (1024 * 1024), 1) if total_kb else None
        avail_gb = round(avail_kb / (1024 * 1024), 1) if avail_kb else None
        return total_gb, avail_gb
    except OSError:
        return None, None


def _read_local_disk_free_gb() -> float | None:
    try:
        usage = shutil.disk_usage(Path.home())
        return round(usage.free / (1024**3), 1)
    except OSError:
        return None


def evaluate_presets_for_hardware(
    presets: list[DockerDeployPreset],
    hardware: dict[str, Any],
    *,
    is_remote: bool = False,
) -> tuple[list[dict[str, Any]], str | None]:
    """Annotate curated presets with hardware compatibility and select a 1-click recommended preset."""
    gpu_ready = bool(hardware.get("gpu_passthrough_ready"))
    gpu_count = int(hardware.get("gpu_count") or 0)
    total_vram_gb = float(hardware.get("total_vram_gb") or 0.0)
    total_ram_gb = hardware.get("total_ram_gb")
    disk_free_gb = hardware.get("disk_free_gb")

    evaluated: list[dict[str, Any]] = []
    for preset in presets:
        entry = preset.model_dump()
        compatibility = "compatible"
        can_deploy = True
        recommended_use_gpu = False
        reason = "Compatible with this machine."

        if disk_free_gb is not None and float(disk_free_gb) < (preset.disk_gb + 1.5):
            compatibility = "insufficient_disk"
            can_deploy = False
            reason = (
                f"Needs ~{preset.disk_gb:.1f} GB free disk space "
                f"({float(disk_free_gb):.1f} GB available)."
            )
        elif gpu_ready and (is_remote or total_vram_gb >= (preset.estimated_vram_gb + 0.5)):
            compatibility = "compatible"
            can_deploy = True
            recommended_use_gpu = True
            if is_remote:
                reason = "Ready for GPU acceleration on the remote Docker host."
            else:
                reason = (
                    f"Fits cleanly in GPU VRAM (~{preset.estimated_vram_gb:.1f} GB "
                    f"needed, {total_vram_gb:.1f} GB detected)."
                )
        elif not preset.supports_cpu:
            can_deploy = False
            recommended_use_gpu = True
            if gpu_count > 0 and not gpu_ready:
                compatibility = "gpu_not_ready"
                reason = "Requires NVIDIA GPU passthrough in Docker (nvidia-container-toolkit)."
            else:
                compatibility = "insufficient_vram"
                reason = (
                    f"Requires an NVIDIA GPU with at least ~{preset.estimated_vram_gb + 0.5:.1f} GB VRAM."
                )
        else:
            recommended_use_gpu = False
            if total_ram_gb is not None and float(total_ram_gb) < preset.min_ram_gb:
                compatibility = "insufficient_ram"
                can_deploy = False
                reason = (
                    f"Needs at least {preset.min_ram_gb:.0f} GB RAM "
                    f"({float(total_ram_gb):.1f} GB detected)."
                )
            else:
                compatibility = "cpu_fallback"
                can_deploy = True
                reason = "Runs on CPU without requiring a dedicated GPU."

        entry["compatibility"] = compatibility
        entry["can_deploy"] = can_deploy
        entry["recommended_use_gpu"] = recommended_use_gpu
        entry["compatibility_reason"] = reason
        evaluated.append(entry)

    # Pick the single best 1-click recommendation for non-technical users
    preferred_order: list[str]
    if gpu_ready and (is_remote or total_vram_gb >= 12.0):
        preferred_order = [
            "ollama-qwen25-14b",
            "vllm-qwen25-7b-awq",
            "ollama-qwen25-7b",
            "ollama-qwen25-3b",
        ]
    elif gpu_ready and total_vram_gb >= 6.0:
        preferred_order = [
            "vllm-qwen25-7b-awq",
            "ollama-qwen25-7b",
            "llamacpp-qwen25-7b",
            "ollama-qwen25-3b",
        ]
    elif total_ram_gb is not None and float(total_ram_gb) >= 10.0:
        preferred_order = [
            "ollama-qwen25-7b",
            "llamacpp-qwen25-7b",
            "ollama-qwen25-3b",
        ]
    else:
        preferred_order = [
            "ollama-qwen25-3b",
            "ollama-qwen25-7b",
            "llamacpp-qwen25-7b",
        ]

    by_id = {p["id"]: p for p in evaluated}
    recommended_id: str | None = None
    for pid in preferred_order:
        cand = by_id.get(pid)
        if cand and cand["can_deploy"]:
            recommended_id = pid
            break
    if recommended_id is None:
        first_ok = next((p for p in evaluated if p["can_deploy"]), None)
        if first_ok is not None:
            recommended_id = first_ok["id"]

    if recommended_id and recommended_id in by_id:
        by_id[recommended_id]["compatibility"] = "recommended"
        by_id[recommended_id]["is_recommended_for_host"] = True
    for p in evaluated:
        p.setdefault("is_recommended_for_host", False)

    return evaluated, recommended_id


def build_deploy_request_from_preset(
    preset_entry: dict[str, Any],
    *,
    hf_token: str = "",
    api_key: str = "",
    docker_host: str = "",
    public_host: str | None = None,
    bind_host: str = "127.0.0.1",
) -> DockerDeployRequest:
    """Translate an evaluated preset entry into a concrete `DockerDeployRequest`."""
    return DockerDeployRequest(
        engine=preset_entry["engine"],
        model=preset_entry["model"],
        provider_id=preset_entry["id"],
        display_name=preset_entry.get("friendly_name") or preset_entry["label"],
        bind_host=bind_host,
        use_gpu=bool(preset_entry.get("recommended_use_gpu", False)),
        context_window=int(preset_entry.get("context_window") or 8192),
        gpu_memory_utilization=float(preset_entry.get("gpu_memory_utilization") or 0.85),
        quantization=preset_entry.get("quantization"),
        tool_call_parser=preset_entry.get("tool_call_parser"),
        api_key=api_key,
        hf_token=hf_token,
        docker_host=docker_host,
        public_host=public_host,
        supports_tools=True,
        supports_vision=False,
    )


def _infer_tool_call_parser(repo_id: str) -> str | None:
    low = repo_id.lower()
    if any(k in low for k in ("qwen", "hermes", "nous")):
        return "hermes"
    if any(k in low for k in ("llama-3", "llama3")):
        return "llama3_json"
    if any(k in low for k in ("mistral", "mixtral", "ministral")):
        return "mistral"
    return None


async def probe_huggingface_model(
    model: str,
    *,
    hf_token: str = "",
    capabilities: dict[str, Any] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Inspect a Hugging Face model repo to detect gated access, format (GGUF/AWQ), engine & VRAM fit."""
    raw = (model or "").strip()
    if not raw or not _SAFE_MODEL_RE.match(raw):
        return {
            "ok": False,
            "exists": False,
            "error": "Invalid Hugging Face model identifier.",
        }

    # Allow llama.cpp quant suffix like `owner/repo-GGUF:Q4_K_M`
    repo_id = raw.split(":", 1)[0].strip()
    if not _HF_REPO_RE.match(repo_id):
        return {
            "ok": False,
            "exists": False,
            "error": "Expected a Hugging Face repository formatted as 'owner/model-name'.",
        }

    api_url = f"https://huggingface.co/api/models/{repo_id}"
    headers: dict[str, str] = {"Accept": "application/json"}
    if hf_token.strip():
        headers["Authorization"] = f"Bearer {hf_token.strip()}"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0, follow_redirects=True)
    try:
        resp = await client.get(api_url, params={"blobs": "true"}, headers=headers)
        if resp.status_code == 404:
            return {
                "ok": False,
                "exists": False,
                "repo_id": repo_id,
                "gated": False,
                "requires_hf_token": False,
                "error": f"Model '{repo_id}' was not found on Hugging Face.",
            }
        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "exists": True,
                "repo_id": repo_id,
                "gated": True,
                "requires_hf_token": True,
                "token_valid": False,
                "error": (
                    f"Model '{repo_id}' is gated or private and requires a valid Hugging Face token (HF_TOKEN)."
                ),
            }
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "exists": None,
            "repo_id": repo_id,
            "error": f"Failed to contact Hugging Face API: {exc}",
        }
    finally:
        if owns_client:
            await client.aclose()

    gated_raw = data.get("gated")
    is_gated = bool(gated_raw) and str(gated_raw).lower() != "false"
    tags = [str(t).lower() for t in (data.get("tags") or [])]
    siblings = [s for s in (data.get("siblings") or []) if isinstance(s, dict)]
    filenames = [str(s.get("rfilename") or "") for s in siblings]
    gguf_files = [f for f in filenames if f.lower().endswith(".gguf")]
    safetensor_files = [f for f in filenames if f.lower().endswith(".safetensors")]

    low_repo = repo_id.lower()
    is_gguf = bool(gguf_files) or "gguf" in tags or "gguf" in low_repo
    is_awq = "awq" in tags or "awq" in low_repo
    is_gptq = "gptq" in tags or "gptq" in low_repo

    # Estimate model weight footprint (GB)
    estimated_size_gb: float | None = None
    if is_gguf and gguf_files:
        # Prefer Q4_K_M file size if present, else smallest/median GGUF file
        gguf_sizes = [
            (str(s.get("rfilename") or ""), int(s.get("size") or 0))
            for s in siblings
            if str(s.get("rfilename") or "").lower().endswith(".gguf")
            and int(s.get("size") or 0) > 0
        ]
        if gguf_sizes:
            q4 = next((sz for name, sz in gguf_sizes if "q4_k_m" in name.lower()), None)
            chosen_bytes = q4 if q4 is not None else sorted(sz for _, sz in gguf_sizes)[len(gguf_sizes) // 2]
            estimated_size_gb = round(chosen_bytes / (1024**3), 2)
    else:
        st_bytes = sum(
            int(s.get("size") or 0)
            for s in siblings
            if str(s.get("rfilename") or "").lower().endswith((".safetensors", ".bin"))
        )
        if st_bytes > 0:
            estimated_size_gb = round(st_bytes / (1024**3), 2)
        else:
            st_meta = data.get("safetensors")
            if isinstance(st_meta, dict) and isinstance(st_meta.get("total"), (int, float)):
                # Approximate bytes per param: ~0.55 B for 4-bit, ~2.0 B for FP16/BF16
                bpp = 0.55 if (is_awq or is_gptq) else 2.0
                estimated_size_gb = round((float(st_meta["total"]) * bpp) / (1024**3), 2)

    estimated_vram_gb = (
        round(estimated_size_gb * 1.2 + 0.6, 1)
        if estimated_size_gb is not None
        else None
    )

    hw = (capabilities or {}).get("hardware") if isinstance(capabilities, dict) else None
    gpu_ready = bool(
        (hw or {}).get(
            "gpu_passthrough_ready",
            (capabilities or {}).get("gpu_passthrough_ready", False),
        )
    )
    total_vram_gb = float((hw or {}).get("total_vram_gb") or 0.0)
    total_ram_gb = (hw or {}).get("total_ram_gb")

    suggested_quantization: str | None = None
    if is_gguf:
        suggested_engine: DockerEngineType = "llama_cpp"
        recommended_use_gpu = gpu_ready
    else:
        suggested_engine = "vllm"
        recommended_use_gpu = True
        if is_awq:
            suggested_quantization = "awq_marlin"
        elif is_gptq:
            suggested_quantization = "gptq"

    suggested_parser = _infer_tool_call_parser(repo_id)

    warnings: list[str] = []
    can_deploy = True
    compatibility = "compatible"

    if is_gated and not hf_token.strip():
        warnings.append(
            "This model is gated on Hugging Face: provide an HF_TOKEN with accepted license terms."
        )

    if suggested_engine == "vllm" and not gpu_ready:
        can_deploy = False
        compatibility = "gpu_not_ready"
        warnings.append(
            "This model is not in GGUF format and requires vLLM with NVIDIA GPU passthrough. "
            "Search for a '-GGUF' variant to run on CPU."
        )
    elif (
        recommended_use_gpu
        and estimated_vram_gb is not None
        and total_vram_gb > 0
        and estimated_vram_gb > total_vram_gb
    ):
        if is_gguf:
            recommended_use_gpu = False
            compatibility = "cpu_fallback"
            warnings.append(
                f"Estimated VRAM (~{estimated_vram_gb} GB) exceeds detected GPU ({total_vram_gb} GB); "
                "recommended to run in CPU mode."
            )
        else:
            can_deploy = False
            compatibility = "insufficient_vram"
            warnings.append(
                f"Estimated VRAM (~{estimated_vram_gb} GB) exceeds detected GPU ({total_vram_gb} GB)."
            )
    elif (
        not recommended_use_gpu
        and estimated_size_gb is not None
        and total_ram_gb is not None
        and (estimated_size_gb + 2.0) > float(total_ram_gb)
    ):
        can_deploy = False
        compatibility = "insufficient_ram"
        warnings.append(
            f"Model size (~{estimated_size_gb} GB) may not fit in system RAM ({total_ram_gb} GB)."
        )

    return {
        "ok": True,
        "exists": True,
        "repo_id": repo_id,
        "gated": is_gated,
        "requires_hf_token": is_gated,
        "pipeline_tag": data.get("pipeline_tag"),
        "likes": int(data.get("likes") or 0),
        "downloads": int(data.get("downloads") or 0),
        "is_gguf": is_gguf,
        "gguf_files_count": len(gguf_files),
        "safetensors_files_count": len(safetensor_files),
        "estimated_size_gb": estimated_size_gb,
        "estimated_vram_gb": estimated_vram_gb,
        "suggested_engine": suggested_engine,
        "suggested_quantization": suggested_quantization,
        "suggested_tool_call_parser": suggested_parser,
        "recommended_use_gpu": recommended_use_gpu,
        "compatibility": compatibility,
        "can_deploy": can_deploy,
        "warnings": warnings,
    }


async def detect_docker_capabilities(docker_host: str = "") -> dict[str, Any]:
    """Probe local (or remote DOCKER_HOST) Docker daemon, host CPU/RAM/disk/GPU hardware, and presets."""
    is_remote = bool(docker_host.strip())
    is_wsl = _is_wsl()
    is_macos = sys.platform == "darwin"
    os_label = (
        "Windows (WSL2)"
        if is_wsl
        else ("macOS" if is_macos else platform.system())
    )

    docker_bin = shutil.which("docker")
    docker_available = False
    docker_version: str | None = None
    docker_error: str | None = None
    runtimes: list[str] = []
    docker_ncpu: int | None = None
    docker_mem_gb: float | None = None

    if not docker_bin:
        docker_error = "Docker CLI not found in PATH."
    else:
        env = _docker_env(docker_host)
        rc, out, err = await _run_cmd(
            ["docker", "info", "--format", "{{json .}}"],
            env=env,
            timeout=10.0,
        )
        if rc == 0 and out.strip():
            try:
                info = json.loads(out)
                docker_available = True
                docker_version = str(info.get("ServerVersion") or "")
                raw_rt = info.get("Runtimes")
                if isinstance(raw_rt, dict):
                    runtimes = sorted(raw_rt.keys())
                if isinstance(info.get("NCPU"), int) and info["NCPU"] > 0:
                    docker_ncpu = int(info["NCPU"])
                if isinstance(info.get("MemTotal"), (int, float)) and info["MemTotal"] > 0:
                    docker_mem_gb = round(float(info["MemTotal"]) / (1024**3), 1)
            except json.JSONDecodeError:
                docker_available = True
        else:
            docker_error = (err or out or "Cannot connect to Docker daemon.").strip()

    gpus: list[dict[str, Any]] = []
    if not is_remote and shutil.which("nvidia-smi"):
        rc_gpu, out_gpu, _ = await _run_cmd(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free,driver_version",
                "--format=csv,noheader,nounits",
            ],
            timeout=5.0,
        )
        if rc_gpu == 0:
            for line in out_gpu.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 4:
                    try:
                        gpus.append(
                            {
                                "name": parts[0],
                                "total_vram_mb": int(float(parts[1])),
                                "free_vram_mb": int(float(parts[2])),
                                "driver_version": parts[3],
                            }
                        )
                    except ValueError:
                        pass

    has_nvidia_runtime = "nvidia" in runtimes
    has_nvidia_cdi = Path("/etc/cdi/nvidia.yaml").exists() or Path(
        "/var/run/cdi/nvidia.yaml"
    ).exists()
    has_nvidia_ctk = shutil.which("nvidia-ctk") is not None

    # On Windows/WSL2 Docker Desktop or remote GPU hosts, `--gpus all` may work natively
    if is_macos and not is_remote:
        gpu_passthrough_ready = False
    elif is_remote:
        gpu_passthrough_ready = docker_available
    elif is_wsl or sys.platform == "win32":
        gpu_passthrough_ready = docker_available and (bool(gpus) or has_nvidia_runtime)
    else:
        gpu_passthrough_ready = (
            docker_available
            and bool(gpus)
            and (has_nvidia_runtime or has_nvidia_cdi or has_nvidia_ctk)
        )

    local_total_ram_gb, local_avail_ram_gb = (
        (None, None) if is_remote else _read_local_memory_gb()
    )
    total_ram_gb = local_total_ram_gb if local_total_ram_gb is not None else docker_mem_gb
    available_ram_gb = local_avail_ram_gb
    cpu_cores = docker_ncpu or (None if is_remote else os.cpu_count())
    disk_free_gb = None if is_remote else _read_local_disk_free_gb()
    total_vram_gb = round(sum(g["total_vram_mb"] for g in gpus) / 1024, 1) if gpus else 0.0
    free_vram_gb = round(sum(g["free_vram_mb"] for g in gpus) / 1024, 1) if gpus else 0.0

    hardware: dict[str, Any] = {
        "cpu_cores": cpu_cores,
        "total_ram_gb": total_ram_gb,
        "available_ram_gb": available_ram_gb,
        "disk_free_gb": disk_free_gb,
        "gpu_count": len(gpus),
        "total_vram_gb": total_vram_gb,
        "free_vram_gb": free_vram_gb,
        "gpu_passthrough_ready": gpu_passthrough_ready,
    }

    presets_catalog = load_curated_docker_presets()
    evaluated_presets, recommended_preset_id = evaluate_presets_for_hardware(
        presets_catalog,
        hardware,
        is_remote=is_remote,
    )

    warnings: list[str] = []
    install_hint: str | None = None

    if not docker_available:
        warnings.append(
            docker_error or "Docker daemon is not reachable."
        )
    elif is_macos and not is_remote:
        warnings.append(
            "On macOS, Docker runs inside a Linux VM without Apple Metal GPU passthrough. "
            "Use Ollama or llama.cpp in CPU mode inside Docker, or run native Ollama/llama-server."
        )
    elif not is_remote and gpus and not gpu_passthrough_ready:
        gpu_name = gpus[0]["name"]
        vram_gb = round(gpus[0]["total_vram_mb"] / 1024, 1)
        warnings.append(
            f"GPU detected ({gpu_name}, {vram_gb} GB VRAM), but nvidia-container-toolkit is not configured in Docker. "
            "Install it to enable CUDA GPU acceleration (--gpus all) for vLLM/Ollama/llama.cpp, or deploy Ollama/llama.cpp in CPU mode."
        )
        install_hint = (
            "sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit && "
            "sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker"
        )
    if disk_free_gb is not None and disk_free_gb < 6.0:
        warnings.append(
            f"Low free disk space ({disk_free_gb:.1f} GB available). Local LLM weights typically require 3–10 GB."
        )

    return {
        "docker_available": docker_available,
        "docker_version": docker_version,
        "docker_error": docker_error,
        "os_name": os_label,
        "is_wsl": is_wsl,
        "is_macos": is_macos,
        "is_remote": is_remote,
        "runtimes": runtimes,
        "gpus": gpus,
        "gpu_passthrough_ready": gpu_passthrough_ready,
        "hardware": hardware,
        "recommended_preset_id": recommended_preset_id,
        "warnings": warnings,
        "install_hint": install_hint,
        "presets": evaluated_presets,
    }


def _resolve_reachable_base_url(req: DockerDeployRequest, host_port: int) -> str:
    host = (req.public_host or "").strip()
    if not host:
        if req.docker_host.startswith(("ssh://", "tcp://")):
            stripped = req.docker_host.split("://", 1)[1]
            if "@" in stripped:
                stripped = stripped.split("@", 1)[1]
            host = stripped.split(":", 1)[0].split("/", 1)[0]
        else:
            host = "127.0.0.1"
    return f"http://{host}:{host_port}/v1"


@dataclass
class DockerDeploymentJob:
    job_id: str
    provider_id: str
    display_name: str
    container_name: str
    engine: DockerEngineType
    model: str
    image: str
    host_port: int
    base_url: str
    docker_host: str = ""
    status: str = "queued"  # queued | pulling | starting | pulling_model | waiting_ready | ready | failed
    error: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    finished_at: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=250))
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def append_log(self, line: str) -> None:
        clean = line.rstrip("\r\n")
        if clean:
            self.logs.append(clean)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "container_name": self.container_name,
            "engine": self.engine,
            "model": self.model,
            "image": self.image,
            "host_port": self.host_port,
            "base_url": self.base_url,
            "docker_host": self.docker_host,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs),
        }


class DockerDeploymentManager:
    """Manages asynchronous Docker deployments and container lifecycle for self-hosted LLM engines."""

    def __init__(self) -> None:
        self._jobs: dict[str, DockerDeploymentJob] = {}
        self._jobs_by_container: dict[str, str] = {}

    def get_job(self, job_id: str) -> DockerDeploymentJob | None:
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        return [j.to_dict() for j in self._jobs.values()]

    def _prune_finished_jobs(self) -> None:
        if len(self._jobs) <= MAX_STORED_JOBS:
            return
        finished = sorted(
            (j for j in self._jobs.values() if j.status in ("ready", "failed")),
            key=lambda j: j.finished_at or j.started_at,
        )
        overflow = len(self._jobs) - MAX_STORED_JOBS
        for old_job in finished[:overflow]:
            self._jobs.pop(old_job.job_id, None)
            if self._jobs_by_container.get(old_job.container_name) == old_job.job_id:
                self._jobs_by_container.pop(old_job.container_name, None)

    async def start_deploy(
        self,
        req: DockerDeployRequest,
        *,
        on_provider_registered: Any = None,
    ) -> DockerDeploymentJob:
        self._prune_finished_jobs()
        raw_id = req.provider_id or f"{req.engine}-{req.model.rsplit('/', 1)[-1]}"
        provider_id = normalize_provider_slug(raw_id, fallback=req.engine)
        if provider_id in ("google", "gemini", "ratatosk"):
            provider_id = f"{req.engine}-{provider_id}"

        container_name = build_container_name(provider_id)
        host_port = pick_available_port(req.engine, preferred=req.host_port)
        base_url = _resolve_reachable_base_url(req, host_port)
        display_name = (
            (req.display_name or "").strip()
            or f"{req.engine.upper()} ({req.model.rsplit('/', 1)[-1]})"
        )
        image, run_cmd = build_docker_run_command(
            req,
            provider_id=provider_id,
            container_name=container_name,
            host_port=host_port,
        )

        # Cancel any previous in-flight job for the same container
        prev_job_id = self._jobs_by_container.get(container_name)
        if prev_job_id and prev_job_id in self._jobs:
            prev_task = self._jobs[prev_job_id].task
            if prev_task and not prev_task.done():
                prev_task.cancel()

        job = DockerDeploymentJob(
            job_id=str(uuid.uuid4()),
            provider_id=provider_id,
            display_name=display_name,
            container_name=container_name,
            engine=req.engine,
            model=req.model,
            image=image,
            host_port=host_port,
            base_url=base_url,
            docker_host=req.docker_host,
            status="queued",
        )
        self._jobs[job.job_id] = job
        self._jobs_by_container[container_name] = job.job_id
        job.task = asyncio.create_task(
            self._execute_deploy_job(
                job,
                req,
                run_cmd,
                on_provider_registered=on_provider_registered,
            )
        )
        return job

    async def _stream_subprocess_to_job(
        self,
        job: DockerDeploymentJob,
        argv: list[str],
        *,
        env: dict[str, str],
    ) -> int:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if line and (not job.logs or job.logs[-1] != line):
                job.append_log(line)
        return await proc.wait()

    async def _execute_deploy_job(
        self,
        job: DockerDeploymentJob,
        req: DockerDeployRequest,
        run_cmd: list[str],
        *,
        on_provider_registered: Any = None,
    ) -> None:
        env = _docker_env(req.docker_host)
        try:
            # 1. Pull image (if not already present or update)
            job.status = "pulling"
            job.append_log(f"$ docker pull {job.image}")
            rc_pull = await self._stream_subprocess_to_job(
                job, ["docker", "pull", job.image], env=env
            )
            if rc_pull != 0:
                raise RuntimeError(f"docker pull failed with exit code {rc_pull}")

            # 2. Remove stale container with same name if any
            job.status = "starting"
            await _run_cmd(["docker", "rm", "-f", job.container_name], env=env, timeout=15.0)

            safe_display = " ".join(
                "***" if prev in ("--api-key",) or tok.startswith("HF_TOKEN=") else tok
                for prev, tok in zip(["", *run_cmd[:-1]], run_cmd)
            )
            job.append_log(f"$ {safe_display}")
            rc_run = await self._stream_subprocess_to_job(job, run_cmd, env=env)
            if rc_run != 0:
                raise RuntimeError(f"docker run failed with exit code {rc_run}")

            # 3. For Ollama, wait for daemon then pull the requested model inside container
            if req.engine == "ollama":
                job.status = "pulling_model"
                job.append_log("Waiting for Ollama daemon to initialize...")
                ollama_up = False
                for _ in range(30):
                    rc_v, _, _ = await _run_cmd(
                        ["docker", "exec", job.container_name, "ollama", "list"],
                        env=env,
                        timeout=5.0,
                    )
                    if rc_v == 0:
                        ollama_up = True
                        break
                    await asyncio.sleep(1.0)
                if not ollama_up:
                    raise RuntimeError("Ollama container did not become ready in time.")

                job.append_log(f"$ docker exec {job.container_name} ollama pull {req.model}")
                rc_mp = await self._stream_subprocess_to_job(
                    job,
                    ["docker", "exec", job.container_name, "ollama", "pull", req.model],
                    env=env,
                )
                if rc_mp != 0:
                    raise RuntimeError(
                        f"ollama pull '{req.model}' failed with exit code {rc_mp}"
                    )

            # 4. Wait until OpenAI-compatible `/v1/models` reports ready (or container exits)
            job.status = "waiting_ready"
            job.append_log(f"Waiting for server at {job.base_url} (downloading/loading weights)...")

            ready = False
            max_checks = 300  # Up to ~10 minutes for first-time HF weight downloads
            for check_idx in range(max_checks):
                # Verify container is still running
                rc_ins, out_ins, _ = await _run_cmd(
                    ["docker", "inspect", "-f", "{{.State.Running}}", job.container_name],
                    env=env,
                    timeout=5.0,
                )
                if rc_ins != 0 or out_ins.strip().lower() != "true":
                    _, tail_out, tail_err = await _run_cmd(
                        ["docker", "logs", "--tail", "40", job.container_name],
                        env=env,
                        timeout=10.0,
                    )
                    for ln in (tail_out + "\n" + tail_err).splitlines():
                        job.append_log(ln)
                    raise RuntimeError(
                        "Container exited unexpectedly during startup. Check logs above (e.g. GPU VRAM / CUDA driver / model name)."
                    )

                probe = await test_openai_compatible_connection(
                    base_url=job.base_url,
                    api_key=req.api_key,
                    timeout_seconds=4.0,
                )
                if probe.get("ok") and (
                    req.engine == "ollama" or probe.get("models_count", 0) > 0
                ):
                    ready = True
                    job.append_log(
                        f"Server is READY ({probe.get('models_count')} model(s), {probe.get('latency_ms')} ms)!"
                    )
                    break

                # Stream recent container log tail periodically while weights load
                if check_idx % 4 == 0:
                    _, log_out, log_err = await _run_cmd(
                        ["docker", "logs", "--tail", "6", job.container_name],
                        env=env,
                        timeout=5.0,
                    )
                    for ln in (log_out + "\n" + log_err).splitlines():
                        clean_ln = ln.strip()
                        if clean_ln and (not job.logs or job.logs[-1] != clean_ln):
                            job.append_log(clean_ln)

                await asyncio.sleep(2.0)

            if not ready:
                raise RuntimeError(
                    "Timed out waiting for inference server to respond on /v1/models."
                )

            # 5. Register OpenAI-compatible provider automatically in dynamic_settings
            cfg = OpenAICompatibleProviderConfig(
                id=job.provider_id,
                display_name=job.display_name,
                base_url=job.base_url,
                api_key=req.api_key,
                engine_type=req.engine,
                enabled=True,
                default_context_window=req.context_window,
                supports_tools=req.supports_tools,
                supports_vision=req.supports_vision,
                docker_container_name=job.container_name,
                docker_host=req.docker_host,
            )
            dynamic_settings.upsert_openai_compatible_provider(cfg)
            if callable(on_provider_registered):
                on_provider_registered()

            job.status = "ready"
            job.finished_at = datetime.now(UTC).isoformat()
        except asyncio.CancelledError:
            job.status = "failed"
            job.error = "Deployment cancelled."
            job.finished_at = datetime.now(UTC).isoformat()
        except Exception as exc:  # noqa: BLE001
            job.status = "failed"
            job.error = str(exc)
            job.append_log(f"ERROR: {exc}")
            job.finished_at = datetime.now(UTC).isoformat()

    async def list_managed_containers(
        self, docker_host: str = ""
    ) -> list[dict[str, Any]]:
        if not shutil.which("docker"):
            return []
        env = _docker_env(docker_host)
        rc, out, _ = await _run_cmd(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label={MANAGED_LABEL}",
                "--format",
                "{{json .}}",
            ],
            env=env,
            timeout=10.0,
        )
        if rc != 0:
            return []

        results: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for line in out.strip().splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            name = str(row.get("Names") or "").lstrip("/")
            if not name:
                continue
            seen_names.add(name)
            labels_str = str(row.get("Labels") or "")
            labels: dict[str, str] = {}
            for pair in labels_str.split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    labels[k.strip()] = v.strip()
            job_id = self._jobs_by_container.get(name)
            active_job = self._jobs.get(job_id) if job_id else None
            results.append(
                {
                    "container_name": name,
                    "container_id": str(row.get("ID") or ""),
                    "image": str(row.get("Image") or ""),
                    "state": str(row.get("State") or "unknown").lower(),
                    "status": str(row.get("Status") or ""),
                    "ports": str(row.get("Ports") or ""),
                    "provider_id": labels.get("ratatosk.provider_id", ""),
                    "engine": labels.get("ratatosk.engine", "generic"),
                    "model": labels.get("ratatosk.model", ""),
                    "host_port": int(labels["ratatosk.port"])
                    if labels.get("ratatosk.port", "").isdigit()
                    else None,
                    "active_job_id": active_job.job_id if active_job else None,
                    "active_job_status": active_job.status if active_job else None,
                }
            )

        # Include in-flight pulling jobs whose container doesn't exist yet
        for job in self._jobs.values():
            if job.container_name not in seen_names and job.status not in ("ready", "failed"):
                results.append(
                    {
                        "container_name": job.container_name,
                        "container_id": "",
                        "image": job.image,
                        "state": job.status,
                        "status": f"Deploying ({job.status})",
                        "ports": f"{job.host_port}",
                        "provider_id": job.provider_id,
                        "engine": job.engine,
                        "model": job.model,
                        "host_port": job.host_port,
                        "active_job_id": job.job_id,
                        "active_job_status": job.status,
                    }
                )
        return results

    async def start_container(
        self,
        container_name: str,
        *,
        docker_host: str = "",
        on_provider_changed: Any = None,
    ) -> dict[str, Any]:
        safe_name = validate_managed_container_name(container_name)
        rc, out, err = await _run_cmd(
            ["docker", "start", safe_name],
            env=_docker_env(docker_host),
            timeout=20.0,
        )
        if rc != 0:
            raise RuntimeError((err or out or "docker start failed").strip())

        self._set_linked_provider_enabled(safe_name, enabled=True)
        if callable(on_provider_changed):
            on_provider_changed()
        return {"status": "started", "container_name": safe_name}

    async def stop_container(
        self,
        container_name: str,
        *,
        docker_host: str = "",
        on_provider_changed: Any = None,
    ) -> dict[str, Any]:
        safe_name = validate_managed_container_name(container_name)
        rc, out, err = await _run_cmd(
            ["docker", "stop", safe_name],
            env=_docker_env(docker_host),
            timeout=30.0,
        )
        if rc != 0:
            raise RuntimeError((err or out or "docker stop failed").strip())

        self._set_linked_provider_enabled(safe_name, enabled=False)
        if callable(on_provider_changed):
            on_provider_changed()
        return {"status": "stopped", "container_name": safe_name}

    async def remove_container(
        self,
        container_name: str,
        *,
        remove_provider: bool = True,
        docker_host: str = "",
        on_provider_changed: Any = None,
    ) -> dict[str, Any]:
        safe_name = validate_managed_container_name(container_name)

        job_id = self._jobs_by_container.pop(safe_name, None)
        if job_id and job_id in self._jobs:
            task = self._jobs[job_id].task
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        await _run_cmd(
            ["docker", "rm", "-f", safe_name],
            env=_docker_env(docker_host),
            timeout=20.0,
        )
        if remove_provider:
            for cfg in dynamic_settings.openai_compatible_providers:
                if cfg.docker_container_name == safe_name:
                    dynamic_settings.delete_openai_compatible_provider(cfg.id)
                    break
        if callable(on_provider_changed):
            on_provider_changed()
        return {"status": "removed", "container_name": safe_name}

    async def get_container_logs(
        self,
        container_name: str,
        *,
        tail: int = 120,
        docker_host: str = "",
    ) -> list[str]:
        safe_name = validate_managed_container_name(container_name)
        rc, out, err = await _run_cmd(
            ["docker", "logs", "--tail", str(max(10, min(tail, 500))), safe_name],
            env=_docker_env(docker_host),
            timeout=10.0,
        )
        lines: list[str] = []
        if rc == 0:
            combined = "\n".join(part for part in (out, err) if part)
            lines = [ln for ln in combined.splitlines() if ln.strip()]
        else:
            job_id = self._jobs_by_container.get(safe_name)
            if job_id and job_id in self._jobs:
                lines = list(self._jobs[job_id].logs)
        return lines

    def _set_linked_provider_enabled(self, container_name: str, *, enabled: bool) -> None:
        for cfg in dynamic_settings.openai_compatible_providers:
            if cfg.docker_container_name == container_name:
                updated = cfg.model_copy(update={"enabled": enabled})
                dynamic_settings.upsert_openai_compatible_provider(updated)
                break


docker_deployer = DockerDeploymentManager()
