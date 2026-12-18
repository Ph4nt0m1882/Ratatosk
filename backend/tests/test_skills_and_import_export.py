"""Test suite for portable Agent Skills (`SKILL.md` + companions), universal import/export, and progressive disclosure."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from ratatosk.app import app
from ratatosk.core.config import settings
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import (
    AccessPolicy,
    Command,
    RatatoskModule,
    Rule,
    Skill,
    SkillFile,
    User,
)
from ratatosk.db.session import async_session_maker, engine, sync_schema_columns
from ratatosk.modules import module_registry
from ratatosk.providers.provider import BaseProvider, NoneMode
from ratatosk.providers.skills import (
    parse_github_url,
    parse_skill_md,
    render_skill_md,
    sanitize_relative_path,
)
from ratatosk.tools.builtin import ToolContext, builtin_registry


class _DummyProvider(BaseProvider):
    provider_name = "dummy"

    def is_available(self) -> bool:
        return True

    def calcul_price(self, *args, **kwargs):
        return 0.0

    async def list_models(self, force_update: bool = False):
        return []

    async def chat_stream(self, **kwargs):
        if False:
            yield


def _build_zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, data in entries.items():
            zf.writestr(path, data.encode("utf-8") if isinstance(data, str) else data)
    return buf.getvalue()


class TestSkillsAndImportExportSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._app_dir_patch = patch.object(settings, "app_dir", Path(self._tmp.name))
        self._app_dir_patch.start()
        module_registry.invalidate_cache()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(sync_schema_columns)

        self.admin = User(username="__ut_skill_admin__", is_active=True, is_admin=True)
        self.alice = User(username="__ut_skill_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_skill_bob__", is_active=True, is_admin=False)

        async with async_session_maker() as session:
            await session.execute(delete(Skill).where(Skill.name.like("ut-skill-%")))
            await session.execute(delete(Rule).where(Rule.name.like("ut-skill-%")))
            await session.execute(delete(Command).where(Command.name.like("ut-skill-%")))
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name == "__ut_skill_pol__")
            )
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_skill_admin__", "__ut_skill_alice__", "__ut_skill_bob__"]
                    )
                )
            )
            session.add_all([self.admin, self.alice, self.bob])
            await session.commit()
            for u in (self.admin, self.alice, self.bob):
                await session.refresh(u)

        self.admin_headers = {
            "Authorization": f"Bearer {create_access_token(self.admin.id)}"
        }
        self.alice_headers = {
            "Authorization": f"Bearer {create_access_token(self.alice.id)}"
        }
        self.bob_headers = {
            "Authorization": f"Bearer {create_access_token(self.bob.id)}"
        }
        self.client = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        uids = [self.admin.id, self.alice.id, self.bob.id]
        async with async_session_maker() as session:
            await session.execute(
                delete(Skill).where(
                    Skill.user_id.in_(uids) | Skill.name.like("ut-skill-%")
                )
            )
            await session.execute(
                delete(Rule).where(
                    Rule.user_id.in_(uids) | Rule.name.like("ut-skill-%")
                )
            )
            await session.execute(
                delete(Command).where(
                    Command.user_id.in_(uids) | Command.name.like("ut-skill-%")
                )
            )
            await session.execute(
                delete(RatatoskModule).where(RatatoskModule.user_id.in_(uids))
            )
            await session.execute(
                delete(AccessPolicy).where(AccessPolicy.name == "__ut_skill_pol__")
            )
            await session.execute(delete(User).where(User.id.in_(uids)))
            await session.commit()
        await engine.dispose()
        module_registry.invalidate_cache()
        self._app_dir_patch.stop()
        self._tmp.cleanup()

    def test_01_skill_md_parsing_rendering_and_security_guards(self) -> None:
        raw = render_skill_md(
            "ut-skill-review",
            "Code review guidelines",
            "# Steps\n1. Check tests.",
            version="2.1.0",
            extra_frontmatter={"license": "MIT", "allowed-tools": ["read_skill"]},
        )
        parsed = parse_skill_md(raw)
        self.assertEqual(parsed.name, "ut-skill-review")
        self.assertEqual(parsed.description, "Code review guidelines")
        self.assertEqual(parsed.version, "2.1.0")
        self.assertEqual(parsed.frontmatter.get("license"), "MIT")
        self.assertIn("Check tests.", parsed.body)

        self.assertEqual(
            sanitize_relative_path("./references\\guide.md"), "references/guide.md"
        )
        for bad in ("../secret.txt", "a/../../b", "", "\x00bad"):
            with self.assertRaises(ValueError):
                sanitize_relative_path(bad)

        gh_tree = parse_github_url(
            "https://github.com/acme/skills-repo/tree/main/skills/my-skill"
        )
        self.assertEqual(gh_tree, ("acme", "skills-repo", "main", "skills/my-skill", "archive"))
        gh_blob = parse_github_url(
            "https://github.com/acme/skills-repo/blob/v2/rules/style.md"
        )
        self.assertEqual(gh_blob, ("acme", "skills-repo", "v2", "rules/style.md", "blob"))

    async def test_02_local_skill_crud_companions_export_and_user_isolation(self) -> None:
        with patch("ratatosk.providers.skills.embed_texts", side_effect=RuntimeError("skip")):
            # Non-admin cannot create global skill
            r_forbid = await self.client.post(
                "/db/skills/create",
                headers=self.alice_headers,
                json={
                    "name": "ut-skill-global-nope",
                    "content": "Should fail",
                    "is_global": True,
                },
            )
            self.assertEqual(r_forbid.status_code, 403)

            # Admin creates global multi-file skill
            r_glob = await self.client.post(
                "/db/skills/create",
                headers=self.admin_headers,
                json={
                    "name": "ut-skill-deploy",
                    "description": "Server deployment playbook",
                    "version": "1.2.0",
                    "is_global": True,
                    "files": [
                        {
                            "relative_path": "SKILL.md",
                            "content": (
                                "---\nname: ut-skill-deploy\n"
                                "description: Server deployment playbook\n"
                                "version: 1.2.0\n---\n\n# Deploy\nRead `references/ports.md`."
                            ),
                        },
                        {
                            "relative_path": "references/ports.md",
                            "content": "Backend runs on port 8000; MLflow on 5000.",
                        },
                        {
                            "relative_path": "scripts/check.sh",
                            "content": "#!/bin/sh\necho ok\n",
                        },
                    ],
                },
            )
            self.assertEqual(r_glob.status_code, 200, r_glob.text)
            glob_skill = r_glob.json()
            self.assertTrue(glob_skill["is_global"])
            self.assertEqual(glob_skill["storage"], "ratatosk")
            self.assertEqual(glob_skill["file_count"], 3)

            # Alice creates a personal skill
            r_priv = await self.client.post(
                "/db/skills/create",
                headers=self.alice_headers,
                json={
                    "name": "ut-skill-alice-notes",
                    "description": "Alice personal cooking notes",
                    "content": "Secret spice: cardamom.",
                    "is_global": False,
                },
            )
            self.assertEqual(r_priv.status_code, 200, r_priv.text)
            priv_skill = r_priv.json()

            # Bob sees global skill, NOT Alice's private skill
            r_bob_list = await self.client.get(
                "/db/skills/list", headers=self.bob_headers
            )
            self.assertEqual(r_bob_list.status_code, 200)
            bob_names = {s["name"] for s in r_bob_list.json()}
            self.assertIn("ut-skill-deploy", bob_names)
            self.assertNotIn("ut-skill-alice-notes", bob_names)

            # Read companion file via REST
            r_file = await self.client.get(
                "/db/skills/file",
                headers=self.alice_headers,
                params={
                    "skill": "ut-skill-deploy",
                    "relative_path": "references/ports.md",
                },
            )
            self.assertEqual(r_file.status_code, 200, r_file.text)
            f_data = r_file.json()
            self.assertIn("port 8000", f_data["content"])
            self.assertIn("scripts/check.sh", f_data["available_files"])

            # Export single skill as ZIP and verify intact layout
            r_exp = await self.client.get(
                "/db/skills/export",
                headers=self.alice_headers,
                params={"skill": "ut-skill-deploy"},
            )
            self.assertEqual(r_exp.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(r_exp.content)) as zf:
                names = set(zf.namelist())
                self.assertIn("ut-skill-deploy/SKILL.md", names)
                self.assertIn("ut-skill-deploy/references/ports.md", names)
                self.assertIn("ut-skill-deploy/scripts/check.sh", names)

            # Delete private skill cascades SkillFile rows
            r_del = await self.client.delete(
                "/db/skills",
                headers=self.alice_headers,
                params={"skill_id": priv_skill["id"]},
            )
            self.assertEqual(r_del.status_code, 200)
            async with async_session_maker() as session:
                left = (
                    await session.execute(
                        select(SkillFile).where(SkillFile.skill_id == priv_skill["id"])
                    )
                ).scalars().all()
                self.assertEqual(len(left), 0)

    async def test_03_universal_zip_and_github_url_import_and_markdown_exports(self) -> None:
        # Build a realistic GitHub repo zipball (with repo-main/ wrapper) containing
        # a multi-file skill, a rule, and a slash command
        repo_zip = _build_zip(
            {
                "awesome-ai-main/.agents/skills/ut-skill-git/SKILL.md": (
                    "---\nname: ut-skill-git\ndescription: Git workflow skill\n---\n\nAlways rebase cleanly."
                ),
                "awesome-ai-main/.agents/skills/ut-skill-git/references/branching.md": (
                    "Use feature/<slug> branches."
                ),
                "awesome-ai-main/.agents/rules/ut-skill-tone.md": (
                    "---\nname: ut-skill-tone\ntrigger_mode: always\n---\n\nReply concisely."
                ),
                "awesome-ai-main/.claude/commands/ut-skill-summarize.md": (
                    "---\nname: ut-skill-summarize\ndescription: Summarize text\n---\n\nSummarize: {{args}}"
                ),
            }
        )

        # Mock httpx for GitHub URL fetch
        def _mock_handler(request: httpx.Request) -> httpx.Response:
            if "codeload.github.com/acme/awesome-ai" in str(request.url):
                return httpx.Response(200, content=repo_zip)
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(_mock_handler)
        orig_async_client = httpx.AsyncClient

        def _patched_client(*args, **kwargs):
            kwargs["transport"] = mock_transport
            return orig_async_client(*args, **kwargs)

        with (
            patch("ratatosk.providers.skills.embed_texts", side_effect=RuntimeError("skip")),
            patch("ratatosk.providers.skills.httpx.AsyncClient", side_effect=_patched_client),
        ):
            r_url = await self.client.post(
                "/db/skills/import/url",
                headers=self.alice_headers,
                json={
                    "url": "https://github.com/acme/awesome-ai/tree/main/.agents",
                    "is_global": False,
                },
            )
            self.assertEqual(r_url.status_code, 200, r_url.text)
            res = r_url.json()
            self.assertEqual(res["counts"]["skills"], 1)
            self.assertEqual(res["counts"]["rules"], 1)
            self.assertEqual(res["counts"]["commands"], 0)  # .claude/commands was outside .agents subpath!

            # Now import the full archive via /import/zip
            r_zip = await self.client.post(
                "/db/skills/import/zip",
                headers=self.alice_headers,
                data={"is_global": "false", "overwrite_existing": "true"},
                files={"file": ("awesome.zip", repo_zip, "application/zip")},
            )
            self.assertEqual(r_zip.status_code, 200, r_zip.text)
            zres = r_zip.json()
            self.assertEqual(zres["counts"]["skills"], 1)
            self.assertEqual(zres["counts"]["rules"], 1)
            self.assertEqual(zres["counts"]["commands"], 1)

            rule_id = zres["rules"][0]["id"]
            cmd_id = zres["commands"][0]["id"]

            # Export rule & command as canonical Markdown
            r_exp_rule = await self.client.get(
                "/db/rules/export",
                headers=self.alice_headers,
                params={"rule_id": rule_id},
            )
            self.assertEqual(r_exp_rule.status_code, 200)
            self.assertIn("trigger_mode: always", r_exp_rule.text)
            self.assertIn("Reply concisely.", r_exp_rule.text)

            r_exp_cmd = await self.client.get(
                "/db/commands/export",
                headers=self.alice_headers,
                params={"command_id": cmd_id},
            )
            self.assertEqual(r_exp_cmd.status_code, 200)
            self.assertIn("Summarize: {{args}}", r_exp_cmd.text)

            # Export full customizations bundle ZIP
            r_bundle = await self.client.get(
                "/db/skills/export-bundle",
                headers=self.alice_headers,
                params={"include_global": "false"},
            )
            self.assertEqual(r_bundle.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(r_bundle.content)) as zf:
                names = set(zf.namelist())
                self.assertIn("skills/ut-skill-git/SKILL.md", names)
                self.assertIn("skills/ut-skill-git/references/branching.md", names)
                self.assertIn("rules/ut-skill-tone.md", names)
                self.assertIn("commands/ut-skill-summarize.md", names)

    async def test_04_progressive_disclosure_read_skill_tool_and_policy_guard(self) -> None:
        with patch("ratatosk.providers.skills.embed_texts", side_effect=RuntimeError("skip")):
            await self.client.post(
                "/db/skills/create",
                headers=self.alice_headers,
                json={
                    "name": "ut-skill-sql",
                    "description": "PostgreSQL optimization checklist",
                    "files": [
                        {
                            "relative_path": "SKILL.md",
                            "content": (
                                "---\nname: ut-skill-sql\n"
                                "description: PostgreSQL optimization checklist\n---\n\n"
                                "Step 1: Always run EXPLAIN ANALYZE."
                            ),
                        },
                        {
                            "relative_path": "references/indexes.md",
                            "content": "Prefer partial B-tree indexes for sparse filters.",
                        },
                    ],
                },
            )

        # 1. generate_context injects lightweight catalog (NOT the full body!)
        dummy = _DummyProvider()
        ctx = await dummy.generate_context(
            conversation_id=None,
            history_mode=NoneMode(),
            user_id=self.alice.id,
            query_text="Help me tune my SQL query",
        )
        skills_block = ctx.get("skills_context") or ""
        self.assertIn("ut-skill-sql", skills_block)
        self.assertIn("PostgreSQL optimization checklist", skills_block)
        self.assertIn("read_skill", skills_block)
        self.assertNotIn("EXPLAIN ANALYZE", skills_block)  # Progressive disclosure!

        # 2. Builtin tool `read_skill` loads SKILL.md and companion files on demand
        res1 = await builtin_registry.execute(
            "read_skill",
            {"skill_name": "ut-skill-sql"},
            ToolContext(user_id=self.alice.id, is_admin=False),
        )
        self.assertIn("EXPLAIN ANALYZE", res1.output["content"])
        self.assertIn("references/indexes.md", res1.output["available_files"])

        res2 = await builtin_registry.execute(
            "read_skill",
            {"skill_name": "ut-skill-sql", "file_path": "references/indexes.md"},
            ToolContext(user_id=self.alice.id, is_admin=False),
        )
        self.assertIn("partial B-tree indexes", res2.output["content"])

        # 3. Access policy disabling capabilities.use_skills blocks context, tool, and REST
        async with async_session_maker() as session:
            pol = AccessPolicy(
                name="__ut_skill_pol__",
                rules={"capabilities.use_skills": False, "capabilities.manage_skills": False},
            )
            session.add(pol)
            await session.flush()
            alice_db = await session.get(User, self.alice.id)
            assert alice_db is not None
            alice_db.policy_id = pol.id
            await session.commit()

        ctx_blocked = await dummy.generate_context(
            conversation_id=None,
            history_mode=NoneMode(),
            user_id=self.alice.id,
            query_text="Help me tune my SQL query",
        )
        self.assertEqual(ctx_blocked.get("skills_context"), "")

        res_blocked = await builtin_registry.execute(
            "read_skill",
            {"skill_name": "ut-skill-sql"},
            ToolContext(user_id=self.alice.id, is_admin=False),
        )
        self.assertIn("disabled", res_blocked.output.get("error", "").lower())

        r_rest_blocked = await self.client.get("/db/skills/list", headers=self.alice_headers)
        self.assertEqual(r_rest_blocked.status_code, 403)


if __name__ == "__main__":
    unittest.main()
