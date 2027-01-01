import asyncio
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import disnake
from disnake.ext import commands

from ai_dm.commands import DENIAL, DM_PENDING, SETUP_PENDING, ManagedCommands, verify_managed_registration
from ai_dm.setup_views import SetupView
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole


ACTOR = Actor(1, 2, 3)
PLAYER = Grant(ACTOR, "campaign-a", 1, "character-a", 3)
OPERATOR = replace(PLAYER, operator_role=OperatorRole.HOST)


def interaction(actor=ACTOR):
    return SimpleNamespace(
        id=100,
        guild_id=actor.guild_id,
        channel_id=actor.channel_id,
        author=SimpleNamespace(id=actor.user_id),
        response=SimpleNamespace(defer=AsyncMock(), is_done=Mock(return_value=True), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
        channel=SimpleNamespace(id=actor.channel_id, guild=SimpleNamespace(id=actor.guild_id), send=AsyncMock()),
    )


def component(view):
    inter = interaction()
    inter.data = SimpleNamespace(custom_id=view.children[0].custom_id)
    return inter


def fresh_component(view):
    inter = component(view)
    inter.response.is_done.return_value = False

    async def defer(**kwargs):
        inter.response.is_done.return_value = True

    inter.response.defer.side_effect = defer
    return inter


def registered_cog(test, authority=None):
    bot = commands.Bot(command_prefix=commands.when_mentioned, intents=disnake.Intents.none(), help_command=None)
    test.addAsyncCleanup(bot.close)
    cog = ManagedCommands(bot, authority)
    bot.add_cog(cog)
    return cog


async def invoke(cog, name, inter, **options):
    inter.bot = cog.bot
    inter.data = SimpleNamespace(type=disnake.ApplicationCommandType.chat_input)
    inter.filled_options = options
    await cog.bot.get_slash_command(name).invoke(inter)


class ManagedCommandsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.authority = SimpleNamespace(resolve=AsyncMock(return_value=PLAYER))
        self.cog = registered_cog(self, self.authority)

    async def test_real_registration(self):
        bot = self.cog.bot
        verify_managed_registration(bot)
        self.assertEqual({cmd.name for cmd in bot.slash_commands}, {"avrae-dm", "avrae-setup"})
        for cmd in bot.slash_commands:
            self.assertFalse(cmd.children)
            schema = cmd.body.to_dict()
            self.assertIsNone(schema["default_member_permissions"])
            self.assertFalse(schema["dm_permission"])
            options = [(opt["name"], opt["type"], opt.get("required", False)) for opt in schema["options"]]
            if cmd.name == "avrae-dm":
                self.assertEqual(options, [("action", disnake.OptionType.string.value, True)])
            else:
                self.assertEqual(
                    options,
                    [
                        ("instruction", disnake.OptionType.string.value, False),
                        ("attachment", disnake.OptionType.attachment.value, False),
                    ],
                )

    async def test_player_dm_and_setup_denial(self):
        inter = interaction()
        await invoke(self.cog, "avrae-dm", inter, action="look at room")
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        inter.followup.send.assert_awaited_once_with(DM_PENDING, ephemeral=True)
        inter = interaction()
        await invoke(self.cog, "avrae-setup", inter)
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_delegated_operator_grant(self):
        self.authority.resolve.return_value = replace(PLAYER, operator_role=OperatorRole.DELEGATED)
        inter = interaction()
        await invoke(self.cog, "avrae-setup", inter)
        self.assertIsInstance(inter.followup.send.call_args.kwargs["view"], SetupView)

    async def test_default_denies(self):
        inter = interaction()
        cog = registered_cog(self)
        await invoke(cog, "avrae-dm", inter, action="look")
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_scope_and_ownership(self):
        for actor, grant in [
            (Actor(10, 2, 3), PLAYER),
            (Actor(1, 20, 3), PLAYER),
            (Actor(1, 2, 30), PLAYER),
            (ACTOR, replace(PLAYER, character_owner_id=30)),
            (ACTOR, replace(PLAYER, character_id=None)),
            (Actor(None, 2, 3), PLAYER),
        ]:
            with self.subTest(actor=actor, grant=grant):
                self.authority.resolve.return_value = grant
                inter = interaction(actor)
                await invoke(self.cog, "avrae-dm", inter, action="look")
                inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_invalid_identifiers_and_actor_types(self):
        actor = Actor(1, 2, 1)
        grant = replace(OPERATOR, actor=actor, character_owner_id=1)
        for field, operation, values in [
            ("campaign_id", "setup", ["", "  ", None, 7, True]),
            ("character_id", "dm", ["", "  ", None, 7, True]),
            ("character_owner_id", "dm", [True, 1.0, "1", 0, -1, None]),
        ]:
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(Denied):
                    self.authority.resolve.return_value = replace(grant, **{field: value})
                    await self.cog.service.dispatch(actor, operation)
        for invalid in (None, Actor(True, 2, 1), Actor(1, 2.0, 1), Actor(1, 2, True), Actor(1, 2, 0)):
            self.authority.resolve.return_value = replace(grant, actor=invalid)
            with self.assertRaises(Denied):
                await self.cog.service.dispatch(actor, "setup")
            with self.assertRaises(Denied):
                await self.cog.service.dispatch(invalid, "setup")

    async def test_operator_without_character(self):
        for role in (OperatorRole.HOST, OperatorRole.DELEGATED):
            grant = Grant(ACTOR, "campaign-a", 1, operator_role=role)
            self.authority.resolve.return_value = grant
            self.assertEqual(await self.cog.service.setup(ACTOR, grant), SETUP_PENDING)
            with self.assertRaises(Denied):
                await self.cog.service.dispatch(ACTOR, "dm")

    async def test_combat_ack_does_not_wait_for_authority_or_an_earlier_submission(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow_lookup(actor):
            entered.set()
            await release.wait()
            return None

        self.authority.resolve.side_effect = slow_lookup
        self.cog.service.gameplay = SimpleNamespace(reserve_combat=AsyncMock(), execute=AsyncMock())
        requests, tasks = [], []
        try:
            for number in (41, 42):
                inter = interaction()
                inter.id = number
                acknowledged = asyncio.Event()

                async def acknowledge(**kwargs):
                    acknowledged.set()

                inter.response.defer.side_effect = acknowledge
                requests.append(inter)
                tasks.append(asyncio.create_task(invoke(self.cog, "avrae-dm", inter, action="End my turn")))
                await asyncio.wait_for(acknowledged.wait(), 2)
                await asyncio.wait_for(entered.wait(), 2)
                inter.response.defer.assert_awaited_once_with(ephemeral=True)
            self.authority.resolve.assert_awaited_once_with(ACTOR)
        finally:
            release.set()
            await asyncio.gather(*tasks)
        self.cog.service.gameplay.reserve_combat.assert_not_awaited()
        self.cog.service.gameplay.execute.assert_not_awaited()
        for inter in requests:
            inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
            inter.channel.send.assert_not_awaited()

    async def test_dispatch_defers_before_blocking_lookup_and_reserves_once(self):
        view = SetupView(self.cog.service, OPERATOR)
        inter = fresh_component(view)
        entered = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]

        async def resolve(actor):
            index = self.authority.resolve.await_count - 1
            entered[index].set()
            await release[index].wait()
            return OPERATOR

        self.authority.resolve.side_effect = resolve
        task = asyncio.create_task(view._scheduled_task(view.children[0], inter))
        try:
            await asyncio.wait_for(entered[0].wait(), 2)
            inter.response.defer.assert_awaited_once_with(with_message=True, ephemeral=True)
            release[0].set()
            await asyncio.wait_for(entered[1].wait(), 2)
            concurrent = fresh_component(view)
            await view.children[0].callback(concurrent)
            concurrent.response.send_message.assert_awaited_once_with(DENIAL, ephemeral=True)
        finally:
            for event in release:
                event.set()
            await task
        self.assertEqual(self.authority.resolve.await_count, 2)
        inter.response.defer.assert_awaited_once_with(with_message=True, ephemeral=True)
        inter.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True)
        inter.channel.send.assert_not_awaited()

    async def test_component_defer_failure_denies_without_lookup(self):
        view = SetupView(self.cog.service, OPERATOR)
        for handler in (view.interaction_check, view.children[0].callback):
            inter = fresh_component(view)
            inter.response.defer.side_effect = RuntimeError("failed")
            self.assertFalse(await handler(inter))
            inter.response.send_message.assert_awaited_once_with(DENIAL, ephemeral=True)
            inter.followup.send.assert_not_awaited()
            inter.channel.send.assert_not_awaited()
        self.authority.resolve.assert_not_awaited()

    async def test_expiry_or_stop_during_each_lookup(self):
        for direct in (False, True):
            for stop in (False, True):
                with self.subTest(direct=direct, stop=stop):
                    view = SetupView(self.cog.service, OPERATOR)

                    async def resolve(actor):
                        if stop:
                            view.stop()
                        else:
                            view.deadline = 0
                        return OPERATOR

                    self.authority.resolve.side_effect = resolve
                    inter = fresh_component(view)
                    handler = view.children[0].callback if direct else view.interaction_check
                    self.assertFalse(await handler(inter))
                    inter.response.defer.assert_awaited_once_with(with_message=True, ephemeral=True)
                    inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_service_rechecks_binding_and_campaign(self):
        self.authority.resolve.return_value = replace(PLAYER, campaign_id="campaign-b")
        with self.assertRaises(Denied):
            await self.cog.service.dm(ACTOR, PLAYER, "look")
        with self.assertRaises(Denied):
            await self.cog.service.setup(ACTOR, OPERATOR)

    async def test_operator_private_menu_callback_and_replay(self):
        self.authority.resolve.return_value = OPERATOR
        inter = interaction()
        await invoke(self.cog, "avrae-setup", inter)
        args, kwargs = inter.followup.send.call_args
        self.assertEqual(args, (SETUP_PENDING,))
        self.assertTrue(kwargs["ephemeral"])
        view = kwargs["view"]
        self.assertIsInstance(view, SetupView)
        forged = interaction(Actor(4, 2, 3))
        self.assertFalse(await view.interaction_check(forged))
        forged.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
        valid = component(view)
        self.assertTrue(await view.interaction_check(valid))
        await view.children[0].callback(valid)
        valid.response.defer.assert_not_awaited()
        valid.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True)
        replay = component(view)
        self.assertFalse(await view.interaction_check(replay))
        replay.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_expired_and_stopped_callbacks_denied(self):
        self.authority.resolve.return_value = OPERATOR
        for expired in (True, False):
            view = SetupView(self.cog.service, OPERATOR)
            if expired:
                view.deadline = 0
            else:
                view.stop()
            inter = component(view)
            self.assertFalse(await view.interaction_check(inter))
            inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
            direct = component(view)
            await view.children[0].callback(direct)
            direct.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_revoked_callback_and_no_ingestion(self):
        self.authority.resolve.return_value = OPERATOR
        inter = interaction()
        await invoke(self.cog, "avrae-setup", inter, instruction="private text", attachment=Mock())
        inter.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True)
        view = SetupView(self.cog.service, OPERATOR)
        self.authority.resolve.return_value = PLAYER
        inter = component(view)
        self.assertFalse(await view.interaction_check(inter))
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_private_error_never_falls_back(self):
        self.authority.resolve.side_effect = RuntimeError("private detail")
        inter = interaction()
        inter.followup.send.side_effect = RuntimeError("expired interaction")
        await invoke(self.cog, "avrae-dm", inter, action="private action")
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
        inter.channel.send.assert_not_awaited()
