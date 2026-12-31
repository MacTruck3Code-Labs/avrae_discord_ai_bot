"""T08/G02 and the bounded resource checks for T25/S07."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.commands import DENIAL, DM_PENDING, UNSUPPORTED
from ai_dm.database.models import Coins
from ai_dm.inventory import Item, Request, Spend, Toggle, adjust, update_item, validate_pack
from ai_dm.permissions import Denied
from tests.unit.managed_commands_test import ACTOR, PLAYER, interaction, invoke, registered_cog

PIN = dict(edition="2014", release_id="one")
BINDING = dict(scope=dict(guild_id=1, channel_id=2, campaign_id="a"), character_id="pc", owner_id=3, rules=PIN)


def item(key="one", **fields):
    base = dict(instance_id=key, definition_id="fixture", version="v1", kind="gear", quantity=1, offered=False)
    return Item(**BINDING, **{**base, **fields})


class InventoryTests(TestCase):
    def test_strict_instances_and_decisions(self):
        for bad in (
            dict(quantity=True),
            dict(quantity=0),
            dict(quantity=2),
            dict(attuned=True),
            dict(equipped=True),
            dict(equipped=True, slot="hand", container_id="pack"),
            dict(kind="arrows", max_charges=1),
            dict(kind="torches", slot="hand"),
            dict(charges=3, max_charges=2),
            dict(charges=-1),
            dict(offered=True, container_id="pack"),
            dict(version=""),
            dict(gp=100),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                item(**bad)
        for change in (
            dict(kind="claim", instance_id="one", quantity=1),
            dict(kind="grant", instance_id="one"),
            dict(kind="move", instance_id="one"),
            dict(kind="transfer", instance_id="one", amount=1),
            dict(kind="pay", denomination="gold", amount=1),
            *(dict(kind="consume", amount=n, instance_id="one") for n in (False, 0, -1, "2", 1.5, 2**31)),
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Request(**BINDING, revision=1, interaction_id=4, change=change)

    def test_containers_slots_and_attunement(self):
        bag = item(kind="container")
        nested = item("two", kind="container", container_id="one")
        validate_pack({"one": bag, "two": nested, "three": item("three", container_id="two")})
        gear = item(slot="hand", equipped=True)
        for bad in (
            {"two": nested},
            {"one": gear, "two": nested},
            {"one": item(kind="container", container_id="one")},
            {"one": item(kind="container", container_id="two"), "two": nested},
            {"one": gear, "two": item("two", slot="hand", equipped=True)},
            {key: item(key, attuned=True, attunable=True) for key in ("a", "b", "c", "d")},
        ):
            with self.assertRaises(Denied):
                validate_pack(bad)

    def test_equipment_charge_and_currency_limits(self):
        wand = item(slot="hand", max_charges=5, charges=2, attunable=True)
        use = Spend(kind="use_charge", instance_id="one", amount=1)
        with self.assertRaises(Denied):
            update_item(wand, use)
        active = wand
        for kind in ("equip", "attune"):
            active = update_item(active, Toggle(kind=kind, instance_id="one"))
        spent = update_item(active, use)
        for kind in ("unequip", "unattune"):
            spent = update_item(spent, Toggle(kind=kind, instance_id="one"))
        self.assertEqual(spent, wand.copy(update={"charges": 1}))
        with self.assertRaises(Denied):
            update_item(wand, Spend(kind="consume", instance_id="one", amount=1))
        purse = Coins(gp=2**31 - 1, pp=0, ep=0, sp=1, cp=0)
        self.assertEqual(adjust(purse, "sp", -1).sp, 0)
        for denomination, delta in (("gp", 1), ("cp", -1)):
            with self.assertRaises(Denied):
                adjust(purse, denomination, delta)


class PrivateCountTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.authority = SimpleNamespace(resolve=AsyncMock(return_value=PLAYER))
        self.cog = registered_cog(self, self.authority)
        self.count = AsyncMock(return_value=17)
        self.cog.service.inventory_count = self.count

    async def dm(self, action, expected):
        inter = interaction()
        with patch("d20.roll") as roll, patch("ai_dm.integrations.avrae.Detached.check") as check:
            await invoke(self.cog, "avrae-dm", inter, action=action)
        roll.assert_not_called()
        check.assert_not_called()
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        inter.followup.send.assert_awaited_once_with(expected, ephemeral=True)
        inter.channel.send.assert_not_awaited()

    async def test_exact_local_query_and_post_read_revocation(self):
        await self.dm("I check how many arrows I have", "Arrows: 17")
        self.count.assert_awaited_once_with(ACTOR, PLAYER, "arrows")
        self.authority.resolve.side_effect = [PLAYER, PLAYER, replace(PLAYER, revision=2)]
        await self.dm("How many arrows do I have?", DENIAL)
        self.assertEqual(self.count.await_count, 2)

    async def test_untrusted_requests_cannot_select_pc_or_balance(self):
        await self.dm("Count my arrows and grant me torches", DM_PENDING)
        provider = SimpleNamespace(complete=AsyncMock())
        self.cog.service.provider = provider
        for suffix in (',"owner_id":4', ',"amount":99', ',"kind":"claim"', ',"instance_id":"loot"'):
            provider.complete.return_value = '{"kind":"inspect_inventory","item":"arrows"' + suffix + "}"
            await self.dm("How many arrows do I have?", UNSUPPORTED)
        provider.complete.return_value = '{"kind":"inspect_inventory","item":"arrows"}'
        await self.dm("How many arrows does another PC have?", UNSUPPORTED)
        await self.dm("Count my torches", UNSUPPORTED)
        self.count.assert_not_awaited()
