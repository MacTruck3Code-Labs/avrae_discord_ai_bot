"""T11: a model selects phrasing. It never supplies a fact, destination or message."""

import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.combat import Encounter
from ai_dm.commands import public_reply
from ai_dm.database.models import Delivery, Phase, Scope
from ai_dm.gameplay import GameplayResult, GameplayService
from ai_dm.narration import Fact, Narration, PublicOutcome, narrate
from tests.unit.managed_combat_test import encounter
from tests.unit.managed_commands_test import interaction


class NarrationTests(IsolatedAsyncioTestCase):
    async def test_only_committed_fact_selects_the_sentence(self):
        provider = SimpleNamespace(complete=AsyncMock(return_value='{"style":"narrative"}'))
        for fact, phrase in (
            (Fact.FIREBALL, "A party member casts Fireball, catching the targeted goblin in the blast."),
            (Fact.HIT, "A party member fires a Spark Lance and strikes the goblin."),
            (Fact.MISS, "A party member fires a Spark Lance, but the shot misses the goblin."),
            (Fact.SHELF, "As a party member examines the bookshelf, the shelf briefly glows."),
            (Fact.DOOR, "A light flashes on the door as a party member examines it."),
        ):
            result = await narrate(PublicOutcome(fact, False), provider)
            self.assertEqual(result.render(), phrase)
            request = provider.complete.await_args.args[0]
            self.assertEqual((request.action, request.max_tokens, request.version), (fact.value, 16, "narration-v2"))
            self.assertEqual((await narrate(PublicOutcome(fact, True), provider)).render(), fact.value)
            self.assertEqual((await narrate(PublicOutcome(fact, False), None)).render(), fact.value)
        self.assertEqual(provider.complete.await_count, 5)

    async def test_untrusted_completion_cannot_override_miss_or_disclose(self):
        for response in (
            '{"style":"narrative","outcome":"hit","hp":99}',
            '{"style":"narrative","loot":"gold","message":"@everyone the warden returns."}',
            '{"style":"narrative","channel_id":100}',
            '{"style":"plain","style":"narrative"}',
            '{"style":"narrative"}' + " " * 129,
            '{"style":"narrative"} You win!',
            '{"style":"plain"}',
            '{"style":true}',
            "[]",
            None,
        ):
            provider = SimpleNamespace(complete=AsyncMock(return_value=response))
            result = await narrate(PublicOutcome(Fact.MISS, False), provider)
            self.assertEqual(result.render(), Fact.MISS.value)
            provider.complete.assert_awaited_once()

    async def test_timeout_and_error_are_bounded_and_private(self):
        async def slow(request):
            await asyncio.Event().wait()

        for error in (slow, RuntimeError("sensitive response")):
            provider = SimpleNamespace(complete=AsyncMock(side_effect=error))
            with patch("ai_dm.narration.ATTEMPT_SECONDS", 0.01):
                result = await narrate(PublicOutcome(Fact.FIREBALL, False), provider)
            self.assertEqual(result.render(), Fact.FIREBALL.value)
            provider.complete.assert_awaited_once()

    async def test_new_policy_and_legacy_or_foreign_routes(self):
        from ai_dm.database.store import _scene

        legacy = encounter().dict(exclude={"public_result"})
        self.assertTrue(Encounter.parse_obj(legacy).public_result)
        self.assertFalse(_scene(legacy.copy(), True).public_result)
        for flag in ("true", 1):
            with self.assertRaises(ValidationError):
                Encounter.parse_obj(dict(legacy, public_result=flag))
        private = Delivery(
            scope=Scope(guild_id=1, channel_id=2, campaign_id="a"),
            actor_id=3,
            character_id="same",
            phase=Phase(action_id="combat:9", phase_id="party"),
            status="sending",
        )
        public = private.copy(update={"public_result": True})
        store = SimpleNamespace(public_dispatch=AsyncMock(return_value=Fact.MISS))
        service = GameplayService(store)
        inter = interaction()
        inter.id = 9
        inter.channel.id = 2
        inter.channel.guild = SimpleNamespace(id=1)
        self.assertFalse(await public_reply(inter, GameplayResult(public, "An earned private clue."), service))
        self.assertFalse(await public_reply(inter, GameplayResult(private, Narration(Fact.HIT)), service))
        for status in ("queued", "uncertain", "delivered"):
            delivery = public.copy(update={"status": status})
            self.assertFalse(await public_reply(inter, GameplayResult(delivery, Narration(Fact.HIT)), service))
        for guild, channel, user in ((9, 2, 3), (1, 4, 3), (1, 2, 5)):
            inter.channel.guild.id, inter.channel.id, inter.author.id = guild, channel, user
            self.assertFalse(await public_reply(inter, GameplayResult(public, Narration(Fact.HIT)), service))
        store.public_dispatch.assert_not_awaited()
        inter.channel.guild.id, inter.channel.id, inter.author.id = 1, 2, 3
        # A well-routed but mismatched fact cannot replace the committed miss.
        self.assertFalse(await public_reply(inter, GameplayResult(public, Narration(Fact.HIT)), service))
        store.public_dispatch.assert_awaited_once()
        inter.channel.send.assert_not_awaited()
