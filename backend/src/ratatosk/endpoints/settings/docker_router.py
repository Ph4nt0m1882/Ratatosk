from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ratatosk.core.security import get_current_admin
from ratatosk.providers import provider
from ratatosk.providers.docker_deployer import (
    AutoDockerDeployRequest,
    DockerDeployRequest,
    build_deploy_request_from_preset,
    detect_docker_capabilities,
    docker_deployer,
    probe_huggingface_model,
)

docker_router = APIRouter(
    prefix="/providers/docker",
    tags=["Docker Deploy"],
    dependencies=[Depends(get_current_admin)],
)


@docker_router.get("/capabilities")
async def get_docker_capabilities(docker_host: str = "") -> dict[str, Any]:
    return await detect_docker_capabilities(docker_host=docker_host)


@docker_router.get("/containers")
async def list_docker_containers(docker_host: str = "") -> dict[str, Any]:
    containers = await docker_deployer.list_managed_containers(docker_host=docker_host)
    return {
        "containers": containers,
        "jobs": docker_deployer.list_jobs(),
    }


class HuggingFaceProbeRequest(BaseModel):
    model: str = Field(..., min_length=1, max_length=200)
    hf_token: str = Field(default="", max_length=256)
    docker_host: str = Field(default="", max_length=256)


@docker_router.post("/hf-probe")
async def probe_hf_model_endpoint(data: HuggingFaceProbeRequest) -> dict[str, Any]:
    caps = await detect_docker_capabilities(docker_host=data.docker_host)
    return await probe_huggingface_model(
        data.model,
        hf_token=data.hf_token,
        capabilities=caps,
    )


@docker_router.post("/deploy/auto")
async def deploy_docker_auto(data: AutoDockerDeployRequest) -> dict[str, Any]:
    """Zero-jargon 1-click deployment selecting engine, GPU/CPU mode, and port from host hardware."""
    caps = await detect_docker_capabilities(docker_host=data.docker_host)
    if not caps["docker_available"]:
        raise HTTPException(
            status_code=503,
            detail=caps.get("docker_error") or "Docker daemon is not available.",
        )

    presets: list[dict[str, Any]] = list(caps.get("presets") or [])
    requested = data.preset_id.strip().lower()
    chosen: dict[str, Any] | None = None

    if requested == "recommended":
        rec_id = caps.get("recommended_preset_id")
        chosen = next((p for p in presets if p["id"] == rec_id), None)
    elif requested in ("light", "balanced", "quality"):
        chosen = next(
            (p for p in presets if p.get("profile") == requested and p.get("can_deploy")),
            None,
        ) or next((p for p in presets if p.get("profile") == requested), None)
    else:
        chosen = next((p for p in presets if p["id"].lower() == requested), None)

    if chosen is None:
        raise HTTPException(
            status_code=404,
            detail=f"No compatible deployment preset found for '{data.preset_id}'.",
        )
    if not chosen.get("can_deploy", False):
        raise HTTPException(
            status_code=400,
            detail=chosen.get("compatibility_reason")
            or f"Preset '{chosen['id']}' is not compatible with this machine's hardware.",
        )

    deploy_req = build_deploy_request_from_preset(
        chosen,
        hf_token=data.hf_token,
        api_key=data.api_key,
        docker_host=data.docker_host,
        public_host=data.public_host,
        bind_host=data.bind_host,
    )
    job = await docker_deployer.start_deploy(
        deploy_req,
        on_provider_registered=provider.reload_providers,
    )
    return {
        **job.to_dict(),
        "preset_id": chosen["id"],
        "friendly_name": chosen.get("friendly_name") or chosen["label"],
        "use_gpu": deploy_req.use_gpu,
    }


@docker_router.post("/deploy")
async def deploy_docker_server(data: DockerDeployRequest) -> dict[str, Any]:
    caps = await detect_docker_capabilities(docker_host=data.docker_host)
    if not caps["docker_available"]:
        raise HTTPException(
            status_code=503,
            detail=caps.get("docker_error") or "Docker daemon is not available.",
        )
    if data.use_gpu and not caps["gpu_passthrough_ready"] and not data.docker_host:
        hint = caps.get("install_hint")
        msg = (
            "GPU passthrough (--gpus all) is not ready in Docker on this host. "
            + (f"Install nvidia-container-toolkit first ({hint}) or disable GPU mode." if hint else "Disable GPU mode to run on CPU.")
        )
        raise HTTPException(status_code=400, detail=msg)

    job = await docker_deployer.start_deploy(
        data,
        on_provider_registered=provider.reload_providers,
    )
    return job.to_dict()


@docker_router.get("/jobs/{job_id}")
async def get_docker_deploy_job(job_id: str) -> dict[str, Any]:
    job = docker_deployer.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Deployment job not found.")
    return job.to_dict()


@docker_router.post("/containers/{container_name}/start")
async def start_docker_container(
    container_name: str, docker_host: str = ""
) -> dict[str, Any]:
    try:
        return await docker_deployer.start_container(
            container_name,
            docker_host=docker_host,
            on_provider_changed=provider.reload_providers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@docker_router.post("/containers/{container_name}/stop")
async def stop_docker_container(
    container_name: str, docker_host: str = ""
) -> dict[str, Any]:
    try:
        return await docker_deployer.stop_container(
            container_name,
            docker_host=docker_host,
            on_provider_changed=provider.reload_providers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@docker_router.delete("/containers/{container_name}")
async def remove_docker_container(
    container_name: str,
    remove_provider: bool = True,
    docker_host: str = "",
) -> dict[str, Any]:
    try:
        return await docker_deployer.remove_container(
            container_name,
            remove_provider=remove_provider,
            docker_host=docker_host,
            on_provider_changed=provider.reload_providers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@docker_router.get("/containers/{container_name}/logs")
async def get_docker_container_logs(
    container_name: str,
    tail: int = 120,
    docker_host: str = "",
) -> dict[str, Any]:
    try:
        lines = await docker_deployer.get_container_logs(
            container_name,
            tail=tail,
            docker_host=docker_host,
        )
        return {"container_name": container_name, "logs": lines}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
