import unittest
from collections.abc import Sequence

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from ratatosk.app import app
from ratatosk.core.security import create_access_token
from ratatosk.db.base import Base
from ratatosk.db.models import Command, Rule, User
from ratatosk.db.session import async_session_maker, engine
from ratatosk.providers.customizations_context import (
    build_rules_context_block,
    get_task_scoped_rules_prompt,
    parse_markdown_command,
    parse_markdown_rule,
    resolve_slash_command,
)
from ratatosk.providers.embeddings import normalize_vector


def _fake_rule_vec(text: str) -> list[float]:
    t = text.casefold()
    v0 = 1.0 if any(w in t for w in ("sql", "postgres", "database", "migration")) else 0.02
    v1 = 1.0 if any(w in t for w in ("flutter", "dart", "widget")) else 0.02
    return normalize_vector([v0, v1, 0.05])


async def _fake_embed_fn(texts: Sequence[str]) -> tuple[list[list[float]], str]:
    return ([_fake_rule_vec(t) for t in texts], "gemini-embedding-2")


class TestRulesAndCommandsSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self.alice = User(username="__ut_rc_alice__", is_active=True, is_admin=False)
        self.bob = User(username="__ut_rc_bob__", is_active=True, is_admin=False)
        self.admin = User(username="__ut_rc_admin__", is_active=True, is_admin=True)

        async with async_session_maker() as session:
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_rc_alice__", "__ut_rc_bob__", "__ut_rc_admin__"]
                    )
                )
            )
            await session.execute(
                delete(Rule).where(
                    Rule.name.in_(
                        [
                            "global-always-uv",
                            "auto-sql-index",
                            "manual- pirate",
                            "manual-pirate",
                            "scoped-dart-files",
                            "scoped-safe-images",
                            "flutter-style",
                        ]
                    )
                )
            )
            await session.execute(
                delete(Command).where(
                    Command.name.in_(["translate", "commit", "review-pr"])
                )
            )
            session.add_all([self.alice, self.bob, self.admin])
            await session.commit()
            for u in (self.alice, self.bob, self.admin):
                await session.refresh(u)

        self.alice_token = create_access_token(self.alice.id)
        self.bob_token = create_access_token(self.bob.id)
        self.admin_token = create_access_token(self.admin.id)

    async def asyncTearDown(self) -> None:
        async with async_session_maker() as session:
            await session.execute(
                delete(Rule).where(
                    Rule.name.in_(
                        [
                            "global-always-uv",
                            "auto-sql-index",
                            "manual-pirate",
                            "scoped-dart-files",
                            "scoped-safe-images",
                            "flutter-style",
                        ]
                    )
                )
            )
            await session.execute(
                delete(Command).where(
                    Command.name.in_(["translate", "commit", "review-pr"])
                )
            )
            await session.execute(
                delete(User).where(
                    User.username.in_(
                        ["__ut_rc_alice__", "__ut_rc_bob__", "__ut_rc_admin__"]
                    )
                )
            )
            await session.commit()
        await engine.dispose()

    async def test_01_all_four_rule_modes_always_auto_manual_and_scoped(self) -> None:
        async with async_session_maker() as session:
            session.add_all(
                [
                    # 1. Global ALWAYS rule
                    Rule(
                        user_id=None,
                        name="global-always-uv",
                        content="Always use uv instead of pip.",
                        trigger_mode="always",
                    ),
                    # 2. Personal AUTO rule (vector semantic match)
                    Rule(
                        user_id=self.alice.id,
                        name="auto-sql-index",
                        content="Always add B-Tree indexes on foreign keys.",
                        trigger_mode="auto",
                        application_rules="When designing PostgreSQL database migrations",
                        embedding=_fake_rule_vec(
                            "auto-sql-index: When designing PostgreSQL database migrations"
                        ),
                        embedding_model="gemini-embedding-2",
                    ),
                    # 3. Personal MANUAL rule (@manual-pirate)
                    Rule(
                        user_id=self.alice.id,
                        name="manual-pirate",
                        content="Speak like a 17th-century pirate.",
                        trigger_mode="manual",
                    ),
                    # 4a. SCOPED by file pattern (*.dart)
                    Rule(
                        user_id=self.alice.id,
                        name="scoped-dart-files",
                        content="Decompose Flutter widgets into small sub-widgets.",
                        trigger_mode="scoped",
                        file_patterns=["*.dart"],
                    ),
                    # 4b. Global SCOPED by AI task (text-to-image)
                    Rule(
                        user_id=None,
                        name="scoped-safe-images",
                        content="Never generate vulgar or NSFW imagery.",
                        trigger_mode="scoped",
                        target_tasks=["text-to-image"],
                    ),
                ]
            )
            await session.commit()

        # Case A: Plain SQL question (no @mention, no .dart attachment, text-generation model)
        block_sql = await build_rules_context_block(
            self.alice.id,
            query_text="Help me write a Postgres database migration",
            active_tasks=["text-generation"],
            embed_fn=_fake_embed_fn,
        )
        self.assertIn("global-always-uv", block_sql)
        self.assertIn("auto-sql-index", block_sql)
        self.assertNotIn("manual-pirate", block_sql)
        self.assertNotIn("scoped-dart-files", block_sql)
        self.assertNotIn("scoped-safe-images", block_sql)

        # Case B: Manual @manual-pirate + attached main.dart file
        block_manual_and_file = await build_rules_context_block(
            self.alice.id,
            query_text="Review this file @manual-pirate",
            active_tasks=["text-generation"],
            raw_attachments=[
                {"filename": "chat_sidebar.dart", "mime_type": "text/x-dart"}
            ],
            embed_fn=_fake_embed_fn,
        )
        self.assertIn("global-always-uv", block_manual_and_file)
        self.assertIn("manual-pirate", block_manual_and_file)
        self.assertIn("scoped-dart-files", block_manual_and_file)
        self.assertNotIn("auto-sql-index", block_manual_and_file)

        # Case C: Delegated text-to-image guardrail lookup
        img_guardrail = await get_task_scoped_rules_prompt(
            self.alice.id,
            task="text-to-image",
        )
        self.assertIn("scoped-safe-images", img_guardrail)
        self.assertIn("Never generate vulgar or NSFW imagery.", img_guardrail)

    async def test_02_slash_commands_args_placeholder_and_personal_override(
        self,
    ) -> None:
        async with async_session_maker() as session:
            session.add_all(
                [
                    Command(
                        user_id=None,
                        name="translate",
                        description="Global English translator",
                        content="Translate the following into English:\n{{args}}",
                    ),
                    Command(
                        user_id=self.alice.id,
                        name="translate",
                        description="Alice personal Japanese translator",
                        content="Translate concisely into Japanese:\n{{args}}",
                    ),
                    Command(
                        user_id=self.alice.id,
                        name="commit",
                        content="Write a Conventional Commit message for the staged diff.",
                    ),
                ]
            )
            await session.commit()

        # Alice gets her personal override for /translate
        alice_cmd = await resolve_slash_command(
            self.alice.id, "/translate Bonjour le monde"
        )
        self.assertIsNotNone(alice_cmd)
        assert alice_cmd is not None
        self.assertIn("Japanese", alice_cmd.system_block)
        self.assertIn("Bonjour le monde", alice_cmd.system_block)
        self.assertEqual(alice_cmd.effective_user_text, "Bonjour le monde")

        # Bob gets the global /translate
        bob_cmd = await resolve_slash_command(
            self.bob.id, "/translate Salut tout le monde"
        )
        self.assertIsNotNone(bob_cmd)
        assert bob_cmd is not None
        self.assertIn("English", bob_cmd.system_block)

        # Command without {{args}} and no trailing text
        commit_cmd = await resolve_slash_command(self.alice.id, "/commit")
        self.assertIsNotNone(commit_cmd)
        assert commit_cmd is not None
        self.assertIn("Conventional Commit", commit_cmd.system_block)

    async def test_03_markdown_import_and_rest_permissions(self) -> None:
        md_rule = """---
name: Flutter Style
description: Apply clean Flutter decomposition
globs: "*.dart, *.arb"
---
Always split large widgets into small readable sub-widgets.
"""
        parsed_r = parse_markdown_rule("flutter.md", md_rule)
        self.assertEqual(parsed_r.name, "flutter-style")
        self.assertEqual(parsed_r.trigger_mode, "scoped")
        self.assertEqual(parsed_r.file_patterns, ["*.dart", "*.arb"])

        md_cmd = """---
description: Thorough pull request security review
---
Review PR {{args}} for SQL injection and auth bypasses.
"""
        parsed_c = parse_markdown_command("review_pr.md", md_cmd)
        self.assertEqual(parsed_c.name, "review-pr")

        transport = ASGITransport(app=app)
        alice_headers = {"Authorization": f"Bearer {self.alice_token}"}
        admin_headers = {"Authorization": f"Bearer {self.admin_token}"}

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Non-admin cannot create global rule
            forbid_resp = await client.post(
                "/db/rules",
                headers=alice_headers,
                json={
                    "name": "global-attempt",
                    "content": "Nope",
                    "is_global": True,
                },
            )
            self.assertEqual(forbid_resp.status_code, 403)

            # Admin imports global rule from Markdown
            imp_rule = await client.post(
                "/db/rules/import",
                headers=admin_headers,
                json={
                    "is_global": True,
                    "files": [{"filename": "flutter.md", "content": md_rule}],
                },
            )
            self.assertEqual(imp_rule.status_code, 200)
            self.assertTrue(imp_rule.json()[0]["is_global"])

            # Alice imports personal slash command from Markdown
            imp_cmd = await client.post(
                "/db/commands/import",
                headers=alice_headers,
                json={
                    "is_global": False,
                    "files": [{"filename": "review_pr.md", "content": md_cmd}],
                },
            )
            self.assertEqual(imp_cmd.status_code, 200)
            self.assertEqual(imp_cmd.json()[0]["name"], "review-pr")

            # Alice sees both the global rule and can list her commands
            rules_list = await client.get("/db/rules/list", headers=alice_headers)
            self.assertEqual(rules_list.status_code, 200)
            self.assertTrue(
                any(r["name"] == "flutter-style" for r in rules_list.json())
            )


if __name__ == "__main__":
    unittest.main()
