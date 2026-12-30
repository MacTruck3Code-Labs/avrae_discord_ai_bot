"""Offline checks, deliberately separate from the upstream Discord pytest fixtures."""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock
import yaml

from scripts.selfhost.bootstrap import configure, seed_fixture, FIXTURE, verify_dependencies
from scripts.selfhost.generate_secrets import generate


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "secrets"
        generate(self.path)

    def test_secrets_private_directory_unique_values(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o700)
        values = {(self.path / name).read_text() for name in ("mongo_root", "mongo_app", "mongo_key", "redis_app")}
        self.assertEqual(len(values), 4)
        with self.assertRaises(FileExistsError):
            generate(self.path)

    def test_config_only_local_credentials(self):
        env = {"AVRAE_SELF_HOSTED": "1"}
        configure(self.path, env)
        self.assertIn("@mongo:27017/avrae?replicaSet=avrae-rs", env["MONGO_URL"])
        self.assertIn("@redis:6379/0", env["REDIS_URL"])
        self.assertEqual(env["AWS_EC2_METADATA_DISABLED"], "true")
        self.assertEqual(env["NO_DICECLOUDV2"], "1")
        self.assertNotIn("DISCORD_BOT_TOKEN", env)

    def test_external_config_denied(self):
        for key in ("DISCORD_BOT_TOKEN", "MONGO_URL", "REDIS_URL", "KAFKA_BOOTSTRAP_SERVER", "AWS_ACCESS_KEY_ID"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                configure(self.path, {"AVRAE_SELF_HOSTED": "1", key: "fixture"})

    def test_missing_and_invalid_secret_denied(self):
        file = self.path / "redis_app"
        file.unlink()
        with self.assertRaises(FileNotFoundError):
            configure(self.path, {"AVRAE_SELF_HOSTED": "1"})
        file.write_text("invalid")
        with self.assertRaises(ValueError):
            configure(self.path, {"AVRAE_SELF_HOSTED": "1"})

    def test_explicit_mode_required(self):
        with self.assertRaises(ValueError):
            configure(self.path, {})


class ComposeTests(unittest.TestCase):
    def test_isolation_and_digest_pins(self):
        spec = yaml.safe_load(Path("docker-compose.selfhost.yml").read_text())
        self.assertTrue(spec["networks"]["internal"]["internal"])
        for name, service in spec["services"].items():
            self.assertNotIn("ports", service, name)
            self.assertEqual(service["networks"], ["internal"])
            if "image" in service:
                self.assertRegex(service["image"], "@sha256:[a-f0-9]{64}$")
            self.assertNotIn("privileged", service)
        bot = spec["services"]["bot"]
        self.assertTrue(bot["read_only"])
        self.assertEqual(set(bot["secrets"]), {"mongo_app", "redis_app"})
        self.assertEqual(bot["cap_drop"], ["ALL"])
        self.assertEqual(bot["depends_on"]["mongo-init"]["condition"], "service_completed_successfully")
        self.assertIn("USER 10001:10001", Path("Dockerfile.selfhost").read_text())

    def test_allowlist_and_exclusions(self):
        content = Path("Dockerfile.selfhost.dockerignore").read_text()
        self.assertTrue(content.startswith("# Self-host"))
        self.assertIn("\n**\n", content)
        for pattern in ("**/.selfhost-secrets", "**/avrae-google.json", "**/*.key", "**/*.pdf", "**/*.json"):
            self.assertIn(pattern, content)
        self.assertNotIn("!tests/**", content)


class FixtureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = MagicMock()
        self.coll = self.bot.mdb.static_data
        self.coll.count_documents = AsyncMock(return_value=0)
        self.coll.find_one = AsyncMock(return_value=None)
        self.coll.insert_one = AsyncMock()
        self.comp = MagicMock()
        self.comp.reload = AsyncMock()
        self.comp.books = [MagicMock(name="book")]
        self.comp.books[0].name = "Synthetic bootstrap source"

    async def test_seed_and_reuse(self):
        await seed_fixture(self.bot, self.comp)
        self.coll.insert_one.assert_awaited_once()
        self.coll.find_one.return_value = FIXTURE
        await seed_fixture(self.bot, self.comp)
        self.coll.insert_one.assert_awaited_once()
        self.assertEqual(self.comp.reload.await_count, 2)

    async def test_nonfixture_data_preserved(self):
        self.coll.find_one.return_value = {"object": [{"name": "user content"}]}
        with self.assertRaises(RuntimeError):
            await seed_fixture(self.bot, self.comp)
        self.coll.insert_one.assert_not_awaited()
        self.comp.reload.assert_not_awaited()

    async def test_missing_primary_fails(self):
        self.bot.mclient.admin.command = AsyncMock(return_value={"setName": "other", "isWritablePrimary": True})
        with self.assertRaises(RuntimeError):
            await verify_dependencies(self.bot)


if __name__ == "__main__":
    unittest.main()
