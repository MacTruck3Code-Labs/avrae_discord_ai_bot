"""Offline contract tests. Transaction evidence lives in tests/selfhost/persistence.py."""

import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.database.models import Campaign, Character, Checkpoint, Phase, Rules, Scope
from ai_dm.database.schema import migrate
from ai_dm.database.store import Store
from ai_dm.permissions import Actor, Denied, authorize


class ContractTests(unittest.TestCase):
    def test_scope_and_pin(self):
        for value in (None, 0, True, "10", 1.0, -1, 2**63, {"$ne": 0}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                Scope(guild_id=value, channel_id=1, campaign_id="a")
        for value in (None, "", " a", "a\n", "$or", {"$ne": None}, True, "z" * 129):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                Phase(action_id=value, phase_id="one")
        for edition in (2014, "2023", None):
            with self.assertRaises(ValidationError):
                Rules(edition=edition, release_id="one")
        with self.assertRaises(ValidationError):
            Rules(edition="2014")

    def test_reject_ambiguous_roles_and_nonowned_fields(self):
        scope = Scope(guild_id=1, channel_id=2, campaign_id="a")
        rules = Rules(edition="2014", release_id="one")
        for roles in (["admin"], ["host", "delegated"]):
            with self.assertRaises(ValidationError):
                Campaign(scope=scope, rules=rules, operators=[{"user_id": 3, "role": role} for role in roles])
        with self.assertRaises(ValidationError):
            Character(character_id="pc", owner_id=3, hp=1, inventory={})
        data = dict(
            scope=scope,
            rules=rules,
            revision=0,
            character_id="pc",
            interaction_id=4,
            phase=Phase(action_id="action", phase_id="one"),
            waiting=False,
            hp=10,
            rolls=(),
            costs=(),
        )
        for invalid in ({"actor_id": 3}, {"revision": True}, {"waiting": 1}, {"hp": -1}, {"costs": [{"amount": 0}]}):
            with self.assertRaises(ValidationError):
                Checkpoint(**{**data, **invalid})


class BindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_campaign_route_must_match_actor_before_grant_or_write(self):
        actor = Actor(1, 2, 3)
        rules = Rules(edition="2014", release_id="one")
        for guild_id, channel_id in ((1, 20), (10, 2)):
            with self.subTest(guild=guild_id, channel=channel_id):
                stored = Scope(guild_id=guild_id, channel_id=channel_id, campaign_id="a")
                campaign = Campaign(scope=stored, rules=rules, operators=[{"user_id": 3, "role": "host"}])
                db = SimpleNamespace(dm_campaigns=AsyncMock(), dm_character_state=AsyncMock())
                db.dm_campaigns.find_one.return_value = {**campaign.dict(), "revision": 0}
                db.dm_character_state.find_one.return_value = None
                store = Store(db)
                result = Checkpoint(
                    scope=stored,
                    rules=rules,
                    revision=0,
                    character_id="pc",
                    interaction_id=4,
                    phase=Phase(action_id="action", phase_id="one"),
                    waiting=False,
                    hp=10,
                    rolls=(),
                    costs=(),
                )
                with patch("ai_dm.database.store.transaction", return_value=nullcontext()):
                    with self.assertRaises(Denied):
                        await authorize(store.authority, actor, "setup")
                    with self.assertRaises(Denied):
                        await store.commit(actor, result)
                db.dm_character_state.find_one.assert_not_awaited()
                db.dm_campaigns.update_one.assert_not_awaited()


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_primary_or_future_schema_refused(self):
        for hello in ({}, {"setName": "other", "isWritablePrimary": True}, {"setName": "avrae-rs"}):
            db = SimpleNamespace(client=SimpleNamespace(admin=SimpleNamespace(command=AsyncMock(return_value=hello))))
            with self.assertRaises(RuntimeError):
                await migrate(db)
        db.client.admin.command.return_value = {"setName": "avrae-rs", "isWritablePrimary": True}
        for version in (2, True, "1"):
            db.dm_schema = SimpleNamespace(find_one=AsyncMock(return_value={"version": version}))
            with self.assertRaises(RuntimeError):
                await migrate(db)
