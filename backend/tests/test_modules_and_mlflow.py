"""Test suite for VS Code-style Ratatosk Modules, Flutter UI contributions, security guards, and federated MLflow."""

import io
import json
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from ratatosk.app import app
from ratatosk.core.config import settings
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import RatatoskModule, Skill, User
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.modules import module_registry
from ratatosk.modules.builtin.mlflow.module import compute_mlflow_tree_digest
from ratatosk.providers.customizations_context import (
    build_rules_context_block,
    resolve_slash_command,
)
from ratatosk.tools.builtin import ToolContext, builtin_registry


def _build_zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, data in entries.items():
            zf.writestr(path, data.encode("utf-8") if isinstance(data, str) else data)
    return buf.getvalue()


class _FakeMLflowServer:
    """In-memory mock of a real MLflow 3.18+ server (multipart tar.gz + artifacts proxy) OR 2.x fallback."""

    def __init__(self, *, native_skills_api: bool = True) -> None:
        self.native_skills_api = native_skills_api
        # name -> {meta dict, files: {rel: bytes}, version: int, token: str}
        self.skills: dict[str, dict[str, Any]] = {}
        self.prompts: list[dict[str, Any]] = [
            {
                "name": "mlflow-support-reply",
                "version": "3",
                "template": "Hello {{user}}, how can we help?",
                "description": "Support prompt stored in MLflow",
                "tags": {"team": "support"},
                "aliases": ["production"],
            }
        ]
        self.registered_models: dict[str, dict[str, Any]] = {
            "fraud-detector-xgb": {
                "name": "fraud-detector-xgb",
                "description": "Currently training fraud model",
                "tags": [{"key": "stage", "value": "training"}],
                "latest_versions": [
                    {
                        "version": "1",
                        "status": "READY",
                        "current_stage": "Staging",
                        "run_id": "run-abc-123",
                    }
                ],
            }
        }
        self.seen_auth_headers: list[str | None] = []

    def seed_native_skill(
        self, name: str, description: str, files: dict[str, bytes], version: int = 2
    ) -> None:
        token = f"{abs(hash(name)) % 10**32:032x}"
        self.skills[name] = {
            "name": name,
            "organization": "",
            "description": description,
            "status": "active",
            "latest_version": version,
            "source_type": "mlflow",
            "source": f"mlflow-artifacts:/skills/{name}/{token}",
            "digest": compute_mlflow_tree_digest(files),
            "files": dict(files),
            "aliases": [{"alias": "latest", "version": version}],
            "tags": {},
        }

    @staticmethod
    def _parse_multipart(request: httpx.Request) -> tuple[dict[str, Any], dict[str, bytes]]:
        ctype = request.headers.get("content-type", "")
        boundary = ctype.split("boundary=", 1)[1].strip().strip('"').encode("ascii")
        meta: dict[str, Any] = {}
        files_out: dict[str, bytes] = {}
        for part in request.content.split(b"--" + boundary):
            if b"\r\n\r\n" not in part:
                continue
            head, body = part.split(b"\r\n\r\n", 1)
            body = body.rstrip(b"\r\n")
            head_str = head.decode("utf-8", errors="replace")
            if 'name="metadata"' in head_str:
                meta = json.loads(body.decode("utf-8"))
            elif 'name="content"' in head_str:
                with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as tar:
                    for m in tar.getmembers():
                        if m.isfile():
                            fh = tar.extractfile(m)
                            assert fh is not None
                            files_out[m.name] = fh.read()
        return meta, files_out

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen_auth_headers.append(request.headers.get("authorization"))
        path = request.url.path
        method = request.method.upper()

        if path == "/version":
            return httpx.Response(200, text="3.18.0" if self.native_skills_api else "2.22.0")

        # Native MLflow 3.18+ Skill Registry
        if path == "/api/3.0/mlflow/skills":
            if not self.native_skills_api:
                return httpx.Response(404, json={"error": "Not Found"})
            if method == "GET":
                public_skills = [
                    {k: v for k, v in s.items() if k != "files"}
                    for s in self.skills.values()
                ]
                return httpx.Response(200, json={"skills": public_skills})

        if path.startswith("/api/3.0/mlflow/skills/"):
            if not self.native_skills_api:
                return httpx.Response(404, json={"error": "Not Found"})
            rest = path.removeprefix("/api/3.0/mlflow/skills/")
            parts = rest.split("/")
            skill_name = parts[0]

            # POST /api/3.0/mlflow/skills/{name}/versions (multipart atomic upload!)
            if len(parts) == 2 and parts[1] == "versions" and method == "POST":
                meta, extracted_files = self._parse_multipart(request)
                actual_digest = compute_mlflow_tree_digest(extracted_files)
                if meta.get("digest") and meta["digest"] != actual_digest:
                    return httpx.Response(400, json={"message": "Digest mismatch"})
                prev_v = self.skills.get(skill_name, {}).get("latest_version", 0)
                new_v = prev_v + 1
                self.seed_native_skill(
                    skill_name,
                    self.skills.get(skill_name, {}).get("description") or "",
                    extracted_files,
                    version=new_v,
                )
                s = self.skills[skill_name]
                return httpx.Response(
                    200,
                    json={
                        "name": s["name"],
                        "version": new_v,
                        "organization": s["organization"],
                        "source_type": "mlflow",
                        "source": s["source"],
                        "digest": s["digest"],
                        "status": meta.get("status", "active"),
                        "aliases": ["latest"],
                    },
                )

            # GET /api/3.0/mlflow/skills/{name}/aliases/{alias}
            if len(parts) == 3 and parts[1] == "aliases" and method == "GET":
                alias = parts[2]
                s = self.skills.get(skill_name)
                if s is None or alias != "latest":
                    return httpx.Response(404)
                return httpx.Response(
                    200,
                    json={
                        "name": s["name"],
                        "version": s["latest_version"],
                        "organization": s["organization"],
                        "source_type": "mlflow",
                        "source": s["source"],
                        "digest": s["digest"],
                        "status": s["status"],
                        "aliases": ["latest"],
                    },
                )

            # PATCH /api/3.0/mlflow/skills/{name}
            if len(parts) == 1 and method == "PATCH":
                s = self.skills.get(skill_name)
                if s is None:
                    return httpx.Response(404)
                body = json.loads(request.content.decode("utf-8"))
                if "description" in body:
                    s["description"] = body["description"]
                return httpx.Response(
                    200, json={k: v for k, v in s.items() if k != "files"}
                )

            # GET / DELETE /api/3.0/mlflow/skills/{name}
            if len(parts) == 1 and method == "GET":
                s = self.skills.get(skill_name)
                if s is None:
                    return httpx.Response(404)
                return httpx.Response(
                    200, json={k: v for k, v in s.items() if k != "files"}
                )
            if len(parts) == 1 and method == "DELETE":
                if skill_name in self.skills:
                    del self.skills[skill_name]
                    return httpx.Response(200, json={})
                return httpx.Response(404)

        # MLflow Artifact Proxy list & download (/api/2.0/mlflow-artifacts/artifacts)
        if path == "/api/2.0/mlflow-artifacts/artifacts" and method == "GET":
            req_path = request.url.params.get("path", "").strip("/")
            for s in self.skills.values():
                prefix = s["source"].removeprefix("mlflow-artifacts:/").strip("/")
                if req_path == prefix or req_path.startswith(f"{prefix}/"):
                    sub = req_path.removeprefix(prefix).strip("/")
                    entries_map: dict[str, dict[str, Any]] = {}
                    for rel, raw in s["files"].items():
                        if sub and not rel.startswith(f"{sub}/"):
                            continue
                        rem = rel[len(sub) + 1 :] if sub else rel
                        if "/" in rem:
                            dname = rem.split("/", 1)[0]
                            dpath = f"{req_path}/{dname}"
                            entries_map[dpath] = {"path": dpath, "is_dir": True}
                        else:
                            fpath = f"{req_path}/{rem}"
                            entries_map[fpath] = {
                                "path": fpath,
                                "is_dir": False,
                                "file_size": len(raw),
                            }
                    return httpx.Response(200, json={"files": list(entries_map.values())})
            return httpx.Response(200, json={"files": []})

        if path.startswith("/api/2.0/mlflow-artifacts/artifacts/") and method == "GET":
            art_rel = path.removeprefix("/api/2.0/mlflow-artifacts/artifacts/").strip("/")
            for s in self.skills.values():
                prefix = s["source"].removeprefix("mlflow-artifacts:/").strip("/")
                if art_rel.startswith(f"{prefix}/"):
                    inner = art_rel.removeprefix(f"{prefix}/")
                    if inner in s["files"]:
                        return httpx.Response(200, content=s["files"][inner])
            return httpx.Response(404)

        # Prompt Registry
        if path == "/api/2.0/mlflow/prompts/search" and method == "POST":
            return httpx.Response(200, json={"prompts": self.prompts})

        # Registered Models (also used by fallback skills)
        if path == "/api/2.0/mlflow/registered-models/search":
            return httpx.Response(
                200,
                json={"registered_models": list(self.registered_models.values())},
            )
        if path == "/api/2.0/mlflow/registered-models/get":
            name = request.url.params.get("name", "")
            rm = self.registered_models.get(name)
            if rm is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"registered_model": rm})
        if path == "/api/2.0/mlflow/registered-models/create" and method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            name = body["name"]
            if name in self.registered_models:
                return httpx.Response(
                    400, json={"error_code": "RESOURCE_ALREADY_EXISTS"}
                )
            self.registered_models[name] = {
                "name": name,
                "description": body.get("description", ""),
                "tags": body.get("tags") or [],
                "latest_versions": [],
            }
            return httpx.Response(200, json={"registered_model": self.registered_models[name]})
        if path == "/api/2.0/mlflow/registered-models/set-tag" and method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            rm = self.registered_models.get(body["name"])
            if rm is None:
                return httpx.Response(404)
            tags = [t for t in rm["tags"] if t["key"] != body["key"]]
            tags.append({"key": body["key"], "value": body["value"]})
            rm["tags"] = tags
            return httpx.Response(200, json={})
        if path == "/api/2.0/mlflow/registered-models/delete" and method == "DELETE":
            body = json.loads(request.content.decode("utf-8"))
            if body["name"] in self.registered_models:
                del self.registered_models[body["name"]]
                return httpx.Response(200, json={})
            return httpx.Response(404)

        return httpx.Response(404)


class TestModulesAndMLflowSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._app_dir_patch = patch.object(settings, "app_dir", Path(self._tmp.name))
        self._app_dir_patch.start()
        module_registry.invalidate_cache()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.admin = User(username="__ut_mod_admin__", is_active=True, is_admin=True)
        self.alice = User(username="__ut_mod_alice__", is_active=True, is_admin=False)

        async with async_session_maker() as session:
            await session.execute(
                delete(RatatoskModule).where(
                    RatatoskModule.module_id.in_(
                        ["ut-chess-arena", "ut-py-plugin", "mlflow"]
                    )
                )
            )
            await session.execute(delete(Skill).where(Skill.name.like("ut-mod-%")))
            await session.execute(
                delete(User).where(
                    User.username.in_(["__ut_mod_admin__", "__ut_mod_alice__"])
                )
            )
            session.add_all([self.admin, self.alice])
            await session.commit()
            await session.refresh(self.admin)
            await session.refresh(self.alice)

        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.alice_headers = {
            "Authorization": f"Bearer {create_access_token(self.alice.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        uids = [self.admin.id, self.alice.id]
        async with async_session_maker() as session:
            await session.execute(
                delete(RatatoskModule).where(
                    RatatoskModule.user_id.in_(uids)
                    | RatatoskModule.module_id.in_(["ut-chess-arena", "ut-py-plugin"])
                )
            )
            await session.execute(
                delete(Skill).where(
                    Skill.user_id.in_(uids) | Skill.name.like("ut-mod-%")
                )
            )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.commit()
        await engine.dispose()
        module_registry.invalidate_cache()
        self._app_dir_patch.stop()
        self._tmp.cleanup()

    async def test_01_declarative_game_and_notebook_module_contributions_assets_and_bundled_ai(
        self,
    ) -> None:
        manifest = {
            "manifest_version": 1,
            "id": "ut-chess-arena",
            "name": "Chess Arena & Notebook Pack",
            "version": "1.0.0",
            "description": "Adds a playable AI Chess game, a Notebook mindmap media type, and bundled coaching skill/rule/command.",
            "categories": ["games", "notebook", "skills"],
            "contributes": {
                "skills": ["skills/*"],
                "rules": ["rules/*.md"],
                "commands": ["commands/*.md"],
                "media_generators": [
                    {
                        "id": "chess-pgn-board",
                        "label": "Interactive Chess PGN Card",
                        "mime_types": ["application/x-chess-pgn"],
                        "viewer_slot_id": "chess-game-ui",
                    }
                ],
                "ui_slots": [
                    {
                        "id": "chess-game-ui",
                        "slot": "games",
                        "title": "Play Chess with AI",
                        "renderer": "webview",
                        "entry_path": "ui/index.html",
                        "permissions": ["chat", "theme"],
                    },
                    {
                        "id": "notebook-pgn-viewer",
                        "slot": "notebook_media",
                        "title": "PGN Replay Viewer",
                        "renderer": "rfw",
                        "entry_path": "ui/viewer.rfw.json",
                    },
                ],
            },
        }
        mod_zip = _build_zip(
            {
                "ratatosk.module.json": json.dumps(manifest),
                "ui/index.html": "<html><body><h1>Ratatosk Chess</h1></body></html>",
                "ui/viewer.rfw.json": '{"widget": "ChessReplay"}',
                "skills/ut-mod-chess-coach/SKILL.md": (
                    "---\nname: ut-mod-chess-coach\ndescription: Grandmaster coaching hints\n---\n\n"
                    "Explain pawn structure before giving the best move."
                ),
                "skills/ut-mod-chess-coach/references/openings.md": "Sicilian Defense: 1.e4 c5",
                "rules/chess-notation.md": (
                    "---\nname: chess-notation\ntrigger_mode: manual\n---\n\nAlways use algebraic SAN notation."
                ),
                "commands/analyze-pgn.md": (
                    "---\nname: analyze-pgn\ndescription: Analyze a PGN game\n---\n\nAnalyze this PGN: {{args}}"
                ),
            }
        )

        # Non-admin CAN install a pure declarative module (no Python code!)
        r_inst = await self.client.post(
            "/modules/install/zip",
            headers=self.alice_headers,
            data={"is_global": "false"},
            files={"file": ("chess-arena.zip", mod_zip, "application/zip")},
        )
        self.assertEqual(r_inst.status_code, 200, r_inst.text)
        mod = r_inst.json()
        self.assertFalse(mod["has_backend_code"])
        inst_id = mod["id"]

        # 1. Flutter Mod Host discovery via GET /modules/contributions
        r_contrib = await self.client.get(
            "/modules/contributions", headers=self.alice_headers
        )
        self.assertEqual(r_contrib.status_code, 200)
        c = r_contrib.json()
        self.assertIn("games", c["ui_slots_by_slot"])
        self.assertIn("notebook_media", c["ui_slots_by_slot"])
        game_slot = c["ui_slots_by_slot"]["games"][0]
        self.assertEqual(game_slot["id"], "chess-game-ui")
        self.assertEqual(game_slot["asset_url"], f"/modules/{inst_id}/assets/ui/index.html")
        self.assertEqual(c["media_generators"][0]["id"], "chess-pgn-board")

        # 2. Serving static UI mod asset
        r_asset = await self.client.get(
            game_slot["asset_url"], headers=self.alice_headers
        )
        self.assertEqual(r_asset.status_code, 200)
        self.assertIn("Ratatosk Chess", r_asset.text)

        # 3. Bundled skill is visible in unified /db/skills/list WITHOUT duplicating in SQL skills table!
        r_skills = await self.client.get("/db/skills/list", headers=self.alice_headers)
        self.assertEqual(r_skills.status_code, 200)
        chess_skill = next(
            (s for s in r_skills.json() if s["name"] == "ut-mod-chess-coach"), None
        )
        self.assertIsNotNone(chess_skill)
        self.assertEqual(chess_skill["storage"], f"module:{inst_id}")
        async with async_session_maker() as session:
            sql_cnt = await session.scalar(
                select(func.count())
                .select_from(Skill)
                .where(Skill.name == "ut-mod-chess-coach")
            )
            self.assertEqual(sql_cnt, 0)

        # 4. read_skill tool reads both SKILL.md and companion file from module bundle
        res_skill = await builtin_registry.execute(
            "read_skill",
            {
                "skill_name": "ut-mod-chess-coach",
                "file_path": "references/openings.md",
            },
            ToolContext(user_id=self.alice.id, is_admin=False),
        )
        self.assertIn("Sicilian Defense", res_skill.output["content"])

        # 5. Bundled rule (@chess-notation) & slash command (/analyze-pgn) work live in chat context
        rules_block = await build_rules_context_block(
            self.alice.id, query_text="Please review @chess-notation 1.e4 e5"
        )
        self.assertIn("algebraic SAN notation", rules_block)

        resolved_cmd = await resolve_slash_command(self.alice.id, "/analyze-pgn 1.e4 c5")
        self.assertIsNotNone(resolved_cmd)
        assert resolved_cmd is not None
        self.assertIn("Analyze this PGN: 1.e4 c5", resolved_cmd.system_block)

    async def test_02_security_python_backend_module_admin_only_and_dynamic_extension(
        self,
    ) -> None:
        py_manifest = {
            "manifest_version": 1,
            "id": "ut-py-plugin",
            "name": "Dynamic Python Table Extender",
            "version": "1.0.0",
            "backend_entrypoint": "backend/ext.py:create_module",
            "contributes": {
                "table_extensions": [
                    {"table": "documents", "modes": ["read"], "label": "Virtual Docs"}
                ]
            },
        }
        py_code = """
from ratatosk.modules.base import BaseModuleRuntime, ModuleContext

class DemoExt(BaseModuleRuntime):
    async def extend_table(self, table: str, ctx: ModuleContext, *, query=None):
        if table == "documents":
            return [{"id": "vdoc-1", "filename": "virtual_note.md", "summary": "From Python module!"}]
        return []

    async def handle_action(self, ctx: ModuleContext, action: str, payload: dict):
        if action == "ping":
            return {"pong": payload.get("msg", "ok")}
        return await super().handle_action(ctx, action, payload)

def create_module(manifest):
    return DemoExt(manifest)
"""
        py_zip = _build_zip(
            {
                "ratatosk.module.json": json.dumps(py_manifest),
                "backend/ext.py": py_code,
            }
        )

        # 1. Non-admin CANNOT install a module with backend Python code -> 403!
        r_forbid = await self.client.post(
            "/modules/install/zip",
            headers=self.alice_headers,
            data={"is_global": "false"},
            files={"file": ("py-plugin.zip", py_zip, "application/zip")},
        )
        self.assertEqual(r_forbid.status_code, 403)

        # 2. Admin CAN install it globally
        r_ok = await self.client.post(
            "/modules/install/zip",
            headers=self.admin_headers,
            data={"is_global": "true"},
            files={"file": ("py-plugin.zip", py_zip, "application/zip")},
        )
        self.assertEqual(r_ok.status_code, 200, r_ok.text)
        inst_id = r_ok.json()["id"]
        self.assertTrue(r_ok.json()["has_backend_code"])

        # 3. Asset endpoint NEVER serves Python source code -> 403!
        r_py_leak = await self.client.get(
            f"/modules/{inst_id}/assets/backend/ext.py", headers=self.alice_headers
        )
        self.assertEqual(r_py_leak.status_code, 403)

        # 4. Generic Table Extension Point dynamically extends `documents` for Alice!
        r_ext = await self.client.get(
            "/modules/extensions/documents", headers=self.alice_headers
        )
        self.assertEqual(r_ext.status_code, 200, r_ext.text)
        ext_data = r_ext.json()
        self.assertEqual(ext_data["count"], 1)
        self.assertEqual(ext_data["items"][0]["filename"], "virtual_note.md")
        self.assertEqual(ext_data["items"][0]["storage"], f"module:{inst_id}")

        # 5. Custom action RPC works
        r_act = await self.client.post(
            f"/modules/{inst_id}/action/ping",
            headers=self.alice_headers,
            json={"payload": {"msg": "ratatosk"}},
        )
        self.assertEqual(r_act.status_code, 200)
        self.assertEqual(r_act.json(), {"pong": "ratatosk"})

    async def test_03_mlflow_federated_native_skills_prompts_models_and_storage_transfer(
        self,
    ) -> None:
        fake_mlflow = _FakeMLflowServer(native_skills_api=True)
        # Pre-seed a skill directly inside MLflow (NOT in Ratatosk!)
        fake_mlflow.seed_native_skill(
            "ut-mod-mlflow-existing",
            "Skill living purely on MLflow server",
            {
                "SKILL.md": (
                    b"---\nname: ut-mod-mlflow-existing\n"
                    b"description: Skill living purely on MLflow server\n---\n\n"
                    b"Log metrics with mlflow.log_metric."
                ),
                "references/metrics.md": b"Track loss and accuracy per epoch.",
            },
        )

        mock_transport = httpx.MockTransport(fake_mlflow.handler)
        orig_async_client = httpx.AsyncClient

        def _patched_mlflow_client(*args, **kwargs):
            kwargs["transport"] = mock_transport
            return orig_async_client(*args, **kwargs)

        with (
            patch(
                "ratatosk.modules.builtin.mlflow.module.httpx.AsyncClient",
                side_effect=_patched_mlflow_client,
            ),
            patch("ratatosk.providers.skills.embed_texts", side_effect=RuntimeError("skip")),
        ):
            # 1. Catalog exposes builtin MLflow module
            r_cat = await self.client.get("/modules/catalog", headers=self.alice_headers)
            self.assertEqual(r_cat.status_code, 200)
            self.assertTrue(any(m["module_id"] == "mlflow" for m in r_cat.json()))

            # 2. Alice creates her OWN personal MLflow connection (credentials redacted!)
            r_inst = await self.client.post(
                "/modules/instances",
                headers=self.alice_headers,
                json={
                    "module_id": "mlflow",
                    "name": "MLflow Labo Alice",
                    "is_global": False,
                    "config": {
                        "base_url": "http://mlflow.local:5000",
                        "enabled_tables": ["skills", "prompts", "models"],
                    },
                    "credentials": {"bearer_token": "mlf_super_secret_token_9876"},
                },
            )
            self.assertEqual(r_inst.status_code, 200, r_inst.text)
            inst = r_inst.json()
            inst_id = inst["id"]
            storage_key = f"module:{inst_id}"
            self.assertTrue(inst["has_credentials"])
            self.assertNotIn("super_secret", json.dumps(inst))
            self.assertEqual(inst["credentials_masked"]["bearer_token"], "ml***9876")

            # 3. Connection test probes version, skills, prompts, and models
            r_test = await self.client.post(
                f"/modules/{inst_id}/test", headers=self.alice_headers
            )
            self.assertEqual(r_test.status_code, 200, r_test.text)
            t = r_test.json()
            self.assertTrue(t["ok"])
            self.assertEqual(t["server_version"], "3.18.0")
            self.assertTrue(t["skills_api_native"])
            self.assertEqual(t["skills_count"], 1)
            self.assertEqual(t["prompts_count"], 1)
            self.assertEqual(t["models_count"], 1)
            self.assertIn("Bearer mlf_super_secret_token_9876", fake_mlflow.seen_auth_headers)

            # 4. Storage targets include BOTH Ratatosk and MLflow Labo Alice!
            r_targets = await self.client.get(
                "/db/skills/storage-targets", headers=self.alice_headers
            )
            self.assertEqual(r_targets.status_code, 200)
            target_ids = [x["id"] for x in r_targets.json()]
            self.assertIn("ratatosk", target_ids)
            self.assertIn(storage_key, target_ids)

            # 5. Unified /db/skills/list shows MLflow skill with ZERO SQL duplication
            r_list = await self.client.get("/db/skills/list", headers=self.alice_headers)
            self.assertEqual(r_list.status_code, 200)
            ml_skill = next(
                (s for s in r_list.json() if s["name"] == "ut-mod-mlflow-existing"), None
            )
            self.assertIsNotNone(ml_skill)
            self.assertEqual(ml_skill["storage"], storage_key)
            async with async_session_maker() as session:
                local_cnt = await session.scalar(
                    select(func.count())
                    .select_from(Skill)
                    .where(Skill.name == "ut-mod-mlflow-existing")
                )
                self.assertEqual(local_cnt, 0)

            # 6. read_skill reads SKILL.md & companion file directly from MLflow!
            rs = await builtin_registry.execute(
                "read_skill",
                {
                    "skill_name": "ut-mod-mlflow-existing",
                    "file_path": "references/metrics.md",
                },
                ToolContext(user_id=self.alice.id, is_admin=False),
            )
            self.assertIn("Track loss and accuracy", rs.output["content"])

            # 7. Choose MLflow as storage_target when creating a NEW skill (zero local SQL row!)
            r_create_ml = await self.client.post(
                "/db/skills/create",
                headers=self.alice_headers,
                json={
                    "name": "ut-mod-saved-in-mlflow",
                    "description": "Stored straight in MLflow",
                    "content": "Direct-to-MLflow procedure.",
                    "storage_target": storage_key,
                },
            )
            self.assertEqual(r_create_ml.status_code, 200, r_create_ml.text)
            self.assertEqual(r_create_ml.json()["storage"], storage_key)
            self.assertIn("ut-mod-saved-in-mlflow", fake_mlflow.skills)
            async with async_session_maker() as session:
                local_cnt2 = await session.scalar(
                    select(func.count())
                    .select_from(Skill)
                    .where(Skill.name == "ut-mod-saved-in-mlflow")
                )
                self.assertEqual(local_cnt2, 0)

            # 8. Transfer skill from MLflow -> Ratatosk (copy, keeping source)
            r_tr = await self.client.post(
                "/db/skills/transfer",
                headers=self.alice_headers,
                json={
                    "skill_name": "ut-mod-mlflow-existing",
                    "source_storage": storage_key,
                    "target_storage": "ratatosk",
                    "delete_source": False,
                },
            )
            self.assertEqual(r_tr.status_code, 200, r_tr.text)
            self.assertEqual(r_tr.json()["skill"]["storage"], "ratatosk")
            self.assertEqual(r_tr.json()["skill"]["file_count"], 2)

            # 9. Extended tables: prompts (/db/system_prompts/extended) & models (/modules/extensions/models)
            r_prompts = await self.client.get(
                "/db/system_prompts/extended", headers=self.alice_headers
            )
            self.assertEqual(r_prompts.status_code, 200)
            ext_prompts = r_prompts.json()["extensions"]
            self.assertEqual(len(ext_prompts), 1)
            self.assertEqual(ext_prompts[0]["name"], "mlflow-support-reply")

            r_models = await self.client.get(
                "/modules/extensions/models", headers=self.alice_headers
            )
            self.assertEqual(r_models.status_code, 200)
            self.assertEqual(r_models.json()["items"][0]["name"], "fraud-detector-xgb")

            # 10. Delete skill directly in MLflow
            r_del_ml = await self.client.delete(
                "/db/skills",
                headers=self.alice_headers,
                params={
                    "skill_name": "ut-mod-saved-in-mlflow",
                    "storage": storage_key,
                },
            )
            self.assertEqual(r_del_ml.status_code, 200)
            self.assertNotIn("ut-mod-saved-in-mlflow", fake_mlflow.skills)

    async def test_04_mlflow_model_registry_fallback_when_skills_api_not_available(
        self,
    ) -> None:
        fake_old_mlflow = _FakeMLflowServer(native_skills_api=False)
        mock_transport = httpx.MockTransport(fake_old_mlflow.handler)
        orig_async_client = httpx.AsyncClient

        def _patched_client(*args, **kwargs):
            kwargs["transport"] = mock_transport
            return orig_async_client(*args, **kwargs)

        with patch(
            "ratatosk.modules.builtin.mlflow.module.httpx.AsyncClient",
            side_effect=_patched_client,
        ):
            r_inst = await self.client.post(
                "/modules/instances",
                headers=self.alice_headers,
                json={
                    "module_id": "mlflow",
                    "name": "MLflow OSS 2.x",
                    "config": {
                        "base_url": "http://old-mlflow.local:5000",
                        "fallback_model_registry_for_skills": True,
                    },
                },
            )
            self.assertEqual(r_inst.status_code, 200)
            inst_id = r_inst.json()["id"]
            storage_key = f"module:{inst_id}"

            # Write skill -> automatically uses MLflow Registered Models fallback!
            r_create = await self.client.post(
                "/db/skills/create",
                headers=self.alice_headers,
                json={
                    "name": "ut-mod-fallback-skill",
                    "description": "Stored via Model Registry fallback",
                    "content": "Fallback works seamlessly!",
                    "storage_target": storage_key,
                },
            )
            self.assertEqual(r_create.status_code, 200, r_create.text)

            # List & read back from MLflow fallback
            r_list = await self.client.get(
                "/db/skills/list",
                headers=self.alice_headers,
                params={"storage": storage_key},
            )
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(len(r_list.json()), 1)
            self.assertEqual(r_list.json()[0]["name"], "ut-mod-fallback-skill")

            r_read = await self.client.get(
                "/db/skills/file",
                headers=self.alice_headers,
                params={"skill": "ut-mod-fallback-skill", "storage": storage_key},
            )
            self.assertEqual(r_read.status_code, 200, r_read.text)
            self.assertIn("Fallback works seamlessly!", r_read.json()["content"])

            # Real ML models list excludes internal ratatosk-skill-- entries!
            r_models = await self.client.get(
                "/modules/extensions/models", headers=self.alice_headers
            )
            self.assertEqual(r_models.status_code, 200)
            model_names = [m["name"] for m in r_models.json()["items"]]
            self.assertEqual(model_names, ["fraud-detector-xgb"])


if __name__ == "__main__":
    unittest.main()
