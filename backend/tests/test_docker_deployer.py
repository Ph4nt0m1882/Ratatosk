import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.config import settings
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import User
from ratatosk.db.session import async_session_maker, engine
from ratatosk.providers.docker_deployer import (
    DOCKER_DEPLOY_PRESETS,
    DockerDeploymentJob,
    DockerDeployRequest,
    build_container_name,
    build_docker_run_command,
    detect_docker_capabilities,
    evaluate_presets_for_hardware,
    load_curated_docker_presets,
    probe_huggingface_model,
    validate_managed_container_name,
)


class TestDockerDeployerSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self.user = User(username="__ut_dkr_user__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_dkr_admin__", is_active=True, is_admin=True)
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_dkr_user__", "__ut_dkr_admin__"])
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
        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(User.id.in_([self.user.id, self.admin.id]))
            )
            await session.commit()
        await engine.dispose()

    def test_01_command_builders_for_vllm_ollama_and_llamacpp(self) -> None:
        # 1. vLLM AWQ 8GB GPU command
        req_vllm = DockerDeployRequest(
            engine="vllm",
            model="Qwen/Qwen2.5-7B-Instruct-AWQ",
            use_gpu=True,
            context_window=8192,
            gpu_memory_utilization=0.85,
            quantization="awq_marlin",
            tool_call_parser="hermes",
            api_key="local-secret",
        )
        cname = build_container_name("vllm-qwen")
        self.assertEqual(cname, "ratatosk-llm-vllm-qwen")
        image, cmd = build_docker_run_command(
            req_vllm,
            provider_id="vllm-qwen",
            container_name=cname,
            host_port=8001,
        )
        self.assertEqual(image, "vllm/vllm-openai:latest")
        self.assertIn("--gpus", cmd)
        self.assertIn("--ipc=host", cmd)
        self.assertIn("127.0.0.1:8001:8000", cmd)
        self.assertIn("--quantization", cmd)
        self.assertIn("awq_marlin", cmd)
        self.assertIn("--enable-auto-tool-choice", cmd)
        self.assertIn("--tool-call-parser", cmd)
        self.assertIn("hermes", cmd)
        self.assertIn("--api-key", cmd)

        # 2. Ollama CPU command
        req_ollama = DockerDeployRequest(
            engine="ollama",
            model="qwen2.5:3b",
            use_gpu=False,
            context_window=8192,
        )
        img_o, cmd_o = build_docker_run_command(
            req_ollama,
            provider_id="ollama-qwen",
            container_name="ratatosk-llm-ollama-qwen",
            host_port=11435,
        )
        self.assertEqual(img_o, "ollama/ollama:latest")
        self.assertNotIn("--gpus", cmd_o)
        self.assertIn("127.0.0.1:11435:11434", cmd_o)

        # 3. llama.cpp CPU vs CUDA image selection
        req_llama_cpu = DockerDeployRequest(
            engine="llama_cpp",
            model="Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M",
            use_gpu=False,
        )
        img_lc, cmd_lc = build_docker_run_command(
            req_llama_cpu,
            provider_id="llama-qwen",
            container_name="ratatosk-llm-llama-qwen",
            host_port=8081,
        )
        self.assertEqual(img_lc, "ghcr.io/ggml-org/llama.cpp:server")
        self.assertNotIn("-ngl", cmd_lc)

        req_llama_gpu = req_llama_cpu.model_copy(update={"use_gpu": True})
        img_lg, cmd_lg = build_docker_run_command(
            req_llama_gpu,
            provider_id="llama-qwen",
            container_name="ratatosk-llm-llama-qwen",
            host_port=8081,
        )
        self.assertEqual(img_lg, "ghcr.io/ggml-org/llama.cpp:server-cuda")
        self.assertIn("-ngl", cmd_lg)

    def test_02_container_name_and_input_validation_safety(self) -> None:
        self.assertEqual(
            validate_managed_container_name("ratatosk-llm-vllm"),
            "ratatosk-llm-vllm",
        )
        with self.assertRaises(ValueError):
            validate_managed_container_name("postgres-prod")
        with self.assertRaises(ValueError):
            DockerDeployRequest(engine="vllm", model="foo; rm -rf /")
        with self.assertRaises(ValueError):
            DockerDeployRequest(
                engine="vllm",
                model="Qwen/Qwen2.5-3B-Instruct",
                docker_host="ssh://evil;whoami",
            )
        with self.assertRaises(ValueError):
            DockerDeployRequest(
                engine="vllm",
                model="Qwen/Qwen2.5-3B-Instruct",
                custom_image="vllm/vllm-openai:latest; rm -rf /",
            )
        with self.assertRaises(ValueError):
            DockerDeployRequest(
                engine="vllm",
                model="Qwen/Qwen2.5-3B-Instruct",
                custom_image="--privileged",
            )

    async def test_03_admin_endpoints_and_capabilities_probe(self) -> None:
        caps = await detect_docker_capabilities()
        self.assertIn("docker_available", caps)
        self.assertIn("presets", caps)
        self.assertGreaterEqual(len(caps["presets"]), 4)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Non-admin denied -> 403
            r_user = await client.get(
                "/settings/providers/docker/capabilities",
                headers=self.user_headers,
            )
            self.assertEqual(r_user.status_code, 403)

            # Admin succeeds -> 200
            r_admin = await client.get(
                "/settings/providers/docker/capabilities",
                headers=self.admin_headers,
            )
            self.assertEqual(r_admin.status_code, 200)
            self.assertIn("gpu_passthrough_ready", r_admin.json())

            # Refuses non-managed container name -> 400
            r_bad_name = await client.post(
                "/settings/providers/docker/containers/random-other-container/stop",
                headers=self.admin_headers,
            )
            self.assertEqual(r_bad_name.status_code, 400)

            # GPU guard when gpu_passthrough_ready is False -> 400 with install hint
            fake_caps = {
                "docker_available": True,
                "gpu_passthrough_ready": False,
                "install_hint": "sudo apt-get install -y nvidia-container-toolkit",
            }
            with patch(
                "ratatosk.endpoints.settings.docker_router.detect_docker_capabilities",
                return_value=fake_caps,
            ):
                r_no_gpu = await client.post(
                    "/settings/providers/docker/deploy",
                    headers=self.admin_headers,
                    json={
                        "engine": "vllm",
                        "model": "Qwen/Qwen2.5-3B-Instruct",
                        "use_gpu": True,
                    },
                )
                self.assertEqual(r_no_gpu.status_code, 400)
                self.assertIn("nvidia-container-toolkit", r_no_gpu.json()["detail"])

    def test_04_hardware_evaluation_presets_and_local_registry_override(self) -> None:
        presets = list(DOCKER_DEPLOY_PRESETS)

        # 1. 16 GB NVIDIA GPU ready -> recommends 14B quality preset on GPU
        eval_16g, rec_16g = evaluate_presets_for_hardware(
            presets,
            {
                "cpu_cores": 12,
                "total_ram_gb": 32.0,
                "disk_free_gb": 100.0,
                "gpu_count": 1,
                "total_vram_gb": 16.0,
                "gpu_passthrough_ready": True,
            },
        )
        self.assertEqual(rec_16g, "ollama-qwen25-14b")
        by_id_16g = {p["id"]: p for p in eval_16g}
        self.assertEqual(by_id_16g["ollama-qwen25-14b"]["compatibility"], "recommended")
        self.assertTrue(by_id_16g["ollama-qwen25-14b"]["recommended_use_gpu"])

        # 2. 8 GB NVIDIA GPU ready -> recommends vLLM 7B AWQ; 14B falls back to CPU
        eval_8g, rec_8g = evaluate_presets_for_hardware(
            presets,
            {
                "cpu_cores": 8,
                "total_ram_gb": 16.0,
                "disk_free_gb": 80.0,
                "gpu_count": 1,
                "total_vram_gb": 8.0,
                "gpu_passthrough_ready": True,
            },
        )
        self.assertEqual(rec_8g, "vllm-qwen25-7b-awq")
        by_id_8g = {p["id"]: p for p in eval_8g}
        self.assertTrue(by_id_8g["vllm-qwen25-7b-awq"]["recommended_use_gpu"])
        self.assertEqual(by_id_8g["ollama-qwen25-14b"]["compatibility"], "cpu_fallback")

        # 3. CPU-only host with 16 GB RAM -> recommends Ollama 7B; vLLM presets blocked
        eval_cpu, rec_cpu = evaluate_presets_for_hardware(
            presets,
            {
                "cpu_cores": 8,
                "total_ram_gb": 16.0,
                "disk_free_gb": 50.0,
                "gpu_count": 0,
                "total_vram_gb": 0.0,
                "gpu_passthrough_ready": False,
            },
        )
        self.assertEqual(rec_cpu, "ollama-qwen25-7b")
        by_id_cpu = {p["id"]: p for p in eval_cpu}
        self.assertFalse(by_id_cpu["ollama-qwen25-7b"]["recommended_use_gpu"])
        self.assertFalse(by_id_cpu["vllm-qwen25-7b-awq"]["can_deploy"])
        self.assertEqual(
            by_id_cpu["vllm-qwen25-7b-awq"]["compatibility"], "insufficient_vram"
        )

        # 4. Small 6 GB RAM CPU-only mini-PC -> recommends lightweight 3B
        _, rec_small = evaluate_presets_for_hardware(
            presets,
            {
                "cpu_cores": 4,
                "total_ram_gb": 6.0,
                "disk_free_gb": 30.0,
                "gpu_count": 0,
                "total_vram_gb": 0.0,
                "gpu_passthrough_ready": False,
            },
        )
        self.assertEqual(rec_small, "ollama-qwen25-3b")

        # 5. Low disk space (2 GB) -> blocks presets with insufficient_disk
        eval_disk, rec_disk = evaluate_presets_for_hardware(
            presets,
            {
                "cpu_cores": 4,
                "total_ram_gb": 16.0,
                "disk_free_gb": 2.0,
                "gpu_count": 0,
                "total_vram_gb": 0.0,
                "gpu_passthrough_ready": False,
            },
        )
        self.assertIsNone(rec_disk)
        self.assertTrue(all(p["compatibility"] == "insufficient_disk" for p in eval_disk))

        # 6. Local curated registry JSON override (future AI_registery sync format)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            (tmp_path / "local_models_registry.json").write_text(
                json.dumps(
                    {
                        "presets": [
                            {
                                "id": "custom-registry-model",
                                "label": "Custom Registry",
                                "friendly_name": "Modèle Curaté",
                                "profile": "light",
                                "engine": "ollama",
                                "model": "gemma3:4b",
                                "description": "Loaded from local_models_registry.json",
                                "estimated_vram_gb": 3.0,
                                "supports_cpu": True,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(settings, "app_dir", tmp_path):
                loaded = load_curated_docker_presets()
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded[0].id, "custom-registry-model")
                self.assertEqual(loaded[0].model, "gemma3:4b")

    async def test_05_huggingface_model_probe_gguf_awq_and_gated(self) -> None:
        def _hf_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/api/models/Qwen/Qwen2.5-7B-Instruct-GGUF":
                return httpx.Response(
                    200,
                    json={
                        "id": "Qwen/Qwen2.5-7B-Instruct-GGUF",
                        "gated": False,
                        "pipeline_tag": "text-generation",
                        "likes": 500,
                        "downloads": 120000,
                        "tags": ["gguf", "qwen2"],
                        "siblings": [
                            {
                                "rfilename": "qwen2.5-7b-instruct-q4_k_m.gguf",
                                "size": int(4.68 * (1024**3)),
                            }
                        ],
                    },
                )
            if path == "/api/models/Qwen/Qwen2.5-7B-Instruct-AWQ":
                return httpx.Response(
                    200,
                    json={
                        "id": "Qwen/Qwen2.5-7B-Instruct-AWQ",
                        "gated": False,
                        "pipeline_tag": "text-generation",
                        "tags": ["awq", "transformers"],
                        "siblings": [
                            {
                                "rfilename": "model.safetensors",
                                "size": int(5.1 * (1024**3)),
                            }
                        ],
                    },
                )
            if path == "/api/models/meta-llama/Llama-3.1-8B-Instruct":
                if request.headers.get("Authorization") == "Bearer hf_valid":
                    return httpx.Response(
                        200,
                        json={
                            "id": "meta-llama/Llama-3.1-8B-Instruct",
                            "gated": "manual",
                            "pipeline_tag": "text-generation",
                            "tags": ["llama"],
                            "safetensors": {"total": 8_000_000_000},
                            "siblings": [],
                        },
                    )
                return httpx.Response(403, json={"error": "Gated repository"})
            return httpx.Response(404, json={"error": "Not found"})

        caps_cpu = {
            "gpu_passthrough_ready": False,
            "hardware": {
                "total_ram_gb": 16.0,
                "total_vram_gb": 0.0,
                "gpu_passthrough_ready": False,
            },
        }
        caps_gpu_8g = {
            "gpu_passthrough_ready": True,
            "hardware": {
                "total_ram_gb": 16.0,
                "total_vram_gb": 8.0,
                "gpu_passthrough_ready": True,
            },
        }

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_hf_handler)
        ) as mock_client:
            # 1. GGUF on CPU host -> suggests llama_cpp, CPU-compatible
            res_gguf = await probe_huggingface_model(
                "Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M",
                capabilities=caps_cpu,
                http_client=mock_client,
            )
            self.assertTrue(res_gguf["ok"])
            self.assertTrue(res_gguf["is_gguf"])
            self.assertFalse(res_gguf["requires_hf_token"])
            self.assertEqual(res_gguf["suggested_engine"], "llama_cpp")
            self.assertEqual(res_gguf["suggested_tool_call_parser"], "hermes")
            self.assertFalse(res_gguf["recommended_use_gpu"])
            self.assertTrue(res_gguf["can_deploy"])

            # 2. AWQ on 8 GB GPU -> suggests vllm + awq_marlin + hermes
            res_awq = await probe_huggingface_model(
                "Qwen/Qwen2.5-7B-Instruct-AWQ",
                capabilities=caps_gpu_8g,
                http_client=mock_client,
            )
            self.assertTrue(res_awq["ok"])
            self.assertEqual(res_awq["suggested_engine"], "vllm")
            self.assertEqual(res_awq["suggested_quantization"], "awq_marlin")
            self.assertEqual(res_awq["suggested_tool_call_parser"], "hermes")
            self.assertTrue(res_awq["recommended_use_gpu"])
            self.assertTrue(res_awq["can_deploy"])

            # 3. Gated Llama without token -> 403 -> requires_hf_token=True
            res_gated_no_tok = await probe_huggingface_model(
                "meta-llama/Llama-3.1-8B-Instruct",
                capabilities=caps_gpu_8g,
                http_client=mock_client,
            )
            self.assertFalse(res_gated_no_tok["ok"])
            self.assertTrue(res_gated_no_tok["gated"])
            self.assertTrue(res_gated_no_tok["requires_hf_token"])

            # 4. Gated Llama with valid token -> inspects metadata + flags llama3_json
            res_gated_ok = await probe_huggingface_model(
                "meta-llama/Llama-3.1-8B-Instruct",
                hf_token="hf_valid",
                capabilities=caps_gpu_8g,
                http_client=mock_client,
            )
            self.assertTrue(res_gated_ok["ok"])
            self.assertTrue(res_gated_ok["gated"])
            self.assertEqual(res_gated_ok["suggested_tool_call_parser"], "llama3_json")
            # 8B FP16 (~15 GB) exceeds 8 GB GPU -> insufficient_vram
            self.assertFalse(res_gated_ok["can_deploy"])
            self.assertEqual(res_gated_ok["compatibility"], "insufficient_vram")

            # 5. Unknown repo -> exists=False
            res_404 = await probe_huggingface_model(
                "nobody/nonexistent-model",
                capabilities=caps_cpu,
                http_client=mock_client,
            )
            self.assertFalse(res_404["ok"])
            self.assertFalse(res_404["exists"])

    async def test_06_auto_deploy_endpoint_and_hf_probe_endpoint(self) -> None:
        fake_caps_cpu = {
            "docker_available": True,
            "gpu_passthrough_ready": False,
            "recommended_preset_id": "ollama-qwen25-7b",
            "hardware": {
                "cpu_cores": 8,
                "total_ram_gb": 16.0,
                "disk_free_gb": 80.0,
                "gpu_count": 0,
                "total_vram_gb": 0.0,
                "gpu_passthrough_ready": False,
            },
            "presets": [
                {
                    "id": "ollama-qwen25-7b",
                    "label": "Ollama — Qwen2.5 7B (Q4_K_M)",
                    "friendly_name": "Assistant Familial Polyvalent (7B)",
                    "profile": "balanced",
                    "engine": "ollama",
                    "model": "qwen2.5:7b",
                    "context_window": 8192,
                    "gpu_memory_utilization": 0.85,
                    "can_deploy": True,
                    "recommended_use_gpu": False,
                    "compatibility": "recommended",
                    "compatibility_reason": "Runs on CPU.",
                }
            ],
        }
        fake_job = DockerDeploymentJob(
            job_id="job-auto-1",
            provider_id="ollama-qwen25-7b",
            display_name="Assistant Familial Polyvalent (7B)",
            container_name="ratatosk-llm-ollama-qwen25-7b",
            engine="ollama",
            model="qwen2.5:7b",
            image="ollama/ollama:latest",
            host_port=11435,
            base_url="http://127.0.0.1:11435/v1",
            status="queued",
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Non-admin denied on both endpoints
            r_u1 = await client.post(
                "/settings/providers/docker/deploy/auto",
                headers=self.user_headers,
                json={"preset_id": "recommended"},
            )
            self.assertEqual(r_u1.status_code, 403)
            r_u2 = await client.post(
                "/settings/providers/docker/hf-probe",
                headers=self.user_headers,
                json={"model": "Qwen/Qwen2.5-7B-Instruct-GGUF"},
            )
            self.assertEqual(r_u2.status_code, 403)

            # Admin auto-deploy with zero technical parameters
            mock_start = AsyncMock(return_value=fake_job)
            with (
                patch(
                    "ratatosk.endpoints.settings.docker_router.detect_docker_capabilities",
                    return_value=fake_caps_cpu,
                ),
                patch(
                    "ratatosk.endpoints.settings.docker_router.docker_deployer.start_deploy",
                    mock_start,
                ),
            ):
                r_auto = await client.post(
                    "/settings/providers/docker/deploy/auto",
                    headers=self.admin_headers,
                    json={"preset_id": "recommended"},
                )
                self.assertEqual(r_auto.status_code, 200)
                body = r_auto.json()
                self.assertEqual(body["job_id"], "job-auto-1")
                self.assertEqual(body["preset_id"], "ollama-qwen25-7b")
                self.assertFalse(body["use_gpu"])
                called_req = mock_start.call_args.args[0]
                self.assertEqual(called_req.engine, "ollama")
                self.assertEqual(called_req.model, "qwen2.5:7b")
                self.assertFalse(called_req.use_gpu)

            # Admin HF probe endpoint
            with (
                patch(
                    "ratatosk.endpoints.settings.docker_router.detect_docker_capabilities",
                    return_value=fake_caps_cpu,
                ),
                patch(
                    "ratatosk.endpoints.settings.docker_router.probe_huggingface_model",
                    AsyncMock(
                        return_value={
                            "ok": True,
                            "exists": True,
                            "repo_id": "Qwen/Qwen2.5-7B-Instruct-GGUF",
                            "gated": False,
                            "requires_hf_token": False,
                            "suggested_engine": "llama_cpp",
                        }
                    ),
                ),
            ):
                r_probe = await client.post(
                    "/settings/providers/docker/hf-probe",
                    headers=self.admin_headers,
                    json={"model": "Qwen/Qwen2.5-7B-Instruct-GGUF"},
                )
                self.assertEqual(r_probe.status_code, 200)
                self.assertEqual(r_probe.json()["suggested_engine"], "llama_cpp")


if __name__ == "__main__":
    unittest.main()
