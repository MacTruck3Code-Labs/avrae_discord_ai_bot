import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import disnake
from disnake.ext import commands

from ai_dm.commands import DENIAL, DM_PENDING, SETUP_PENDING, ManagedCommands, SetupView
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole


ACTOR = Actor(1, 2, 3)
PLAYER = Grant(ACTOR, "campaign-a", 1, "character-a", 3)
OPERATOR = replace(PLAYER, operator_role=OperatorRole.HOST)


def interaction(actor=ACTOR):
    return SimpleNamespace(
        guild_id=actor.guild_id,
        channel_id=actor.channel_id,
        author=SimpleNamespace(id=actor.user_id),
        response=SimpleNamespace(defer=AsyncMock(), is_done=Mock(return_value=True), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
        channel=SimpleNamespace(send=AsyncMock()),
    )


class ManagedCommandsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.authority = SimpleNamespace(resolve=AsyncMock(return_value=PLAYER))
        self.cog = ManagedCommands(None, self.authority)

    async def test_real_registration(self):
        bot = commands.Bot(command_prefix="!", intents=disnake.Intents.none())
        bot.add_cog(self.cog)
        try:
            root = bot.get_slash_command("avrae-ai")
            self.assertEqual(set(root.children), {"dm", "setup"})
            schema = root.body.to_dict()
            self.assertIsNone(schema["default_member_permissions"])
            self.assertFalse(schema["dm_permission"])
            children = {option["name"]: option for option in schema["options"]}
            self.assertEqual(children["dm"]["options"][0]["name"], "action")
            self.assertTrue(children["dm"]["options"][0]["required"])
            self.assertEqual({x["name"] for x in children["setup"]["options"]}, {"instruction", "attachment"})
            self.assertEqual({x.name for x in bot.slash_commands}, {"avrae-ai"})
        finally:
            await bot.close()

    async def test_player_dm_and_setup_denial(self):
        inter = interaction()
        await self.cog.dm.callback(self.cog, inter, "look at room")
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        inter.followup.send.assert_awaited_once_with(DM_PENDING, ephemeral=True)
        inter = interaction()
        await self.cog.setup_campaign.callback(self.cog, inter)
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_delegated_operator_grant(self):
        self.authority.resolve.return_value = replace(PLAYER, operator_role=OperatorRole.DELEGATED)
        inter = interaction()
        await self.cog.setup_campaign.callback(self.cog, inter)
        self.assertIsInstance(inter.followup.send.call_args.kwargs["view"], SetupView)

    async def test_default_denies(self):
        inter = interaction()
        cog = ManagedCommands(None)
        await cog.dm.callback(cog, inter, "look")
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
                await self.cog.dm.callback(self.cog, inter, "look")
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
        await self.cog.setup_campaign.callback(self.cog, inter)
        args, kwargs = inter.followup.send.call_args
        self.assertEqual(args, (SETUP_PENDING,))
        self.assertTrue(kwargs["ephemeral"])
        view = kwargs["view"]
        self.assertIsInstance(view, SetupView)
        forged = interaction(Actor(4, 2, 3))
        self.assertFalse(await view.interaction_check(forged))
        forged.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
        valid = interaction()
        self.assertTrue(await view.interaction_check(valid))
        await view.children[0].callback(valid)
        valid.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True)
        replay = interaction()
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
            inter = interaction()
            self.assertFalse(await view.interaction_check(inter))
            inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
            direct = interaction()
            await view.children[0].callback(direct)
            direct.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_revoked_callback_and_no_ingestion(self):
        self.authority.resolve.return_value = OPERATOR
        inter = interaction()
        await self.cog.setup_campaign.callback(self.cog, inter, "private text", Mock())
        inter.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True)
        view = SetupView(self.cog.service, OPERATOR)
        self.authority.resolve.return_value = PLAYER
        inter = interaction()
        self.assertFalse(await view.interaction_check(inter))
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)

    async def test_private_error_never_falls_back(self):
        self.authority.resolve.side_effect = RuntimeError("private detail")
        inter = interaction()
        inter.followup.send.side_effect = RuntimeError("expired interaction")
        await self.cog.dm.callback(self.cog, inter, "private action")
        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
        inter.channel.send.assert_not_awaited()
