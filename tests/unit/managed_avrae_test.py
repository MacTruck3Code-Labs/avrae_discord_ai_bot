"""T02/T05. Exercise the pinned primitives without bot, native storage, Discord or network."""

from contextlib import ExitStack
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import d20
import disnake
from pydantic import ValidationError

from ai_dm.database.models import Character, LocalSheet, PlayerState, Rules, Scope
from ai_dm.integrations import avrae


def sheet(**changes):
    data = dict(
        name="Cinder",
        stats=dict(prof_bonus=2, strength=12, dexterity=16, constitution=11, intelligence=10, wisdom=8, charisma=9),
        proficiencies=("stealth", "wisdomSave"),
        ac=13,
        max_hp=18,
        temp_hp=0,
        coinpurse=dict(gp=5, pp=0, sp=0, ep=0, cp=0),
        slots={"1": 1},
        max_slots={"1": 2},
        counters=[dict(name="Spark", value=1, maximum=2)],
    )
    return LocalSheet(**{**data, **changes})


def state(channel=2):
    pc = Character(character_id="pc", owner_id=3, hp=15, staged=sheet())
    return PlayerState(
        scope=Scope(guild_id=1, channel_id=channel, campaign_id=f"campaign-{channel}"),
        rules=Rules(edition="2014", release_id="fixture"),
        revision=1,
        character=avrae.import_local(pc),
        pending=None,
    )


class Validation(TestCase):
    def test_no_live_or_executable_fields_or_invalid_resources(self):
        for invalid in (
            dict(live="beyond"),
            dict(active=True),
            dict(owner="3"),
            dict(cvars={"code": "test"}),
            dict(attacks=[]),
            dict(automation=[]),
            dict(stats={**sheet().stats.dict(), "wisdom": False}),
            dict(coinpurse={**sheet().coinpurse.dict(), "gp": -1}),
            dict(slots={"1": 3}),
            dict(slots={"1": True}),
            dict(slots={"0": 1}, max_slots={"0": 2}),
            dict(slots=[("1", 1)]),
            dict(stats=list(sheet().stats.dict().items())),
            dict(counters=[[("name", "Test"), ("value", 1), ("maximum", 1)]]),
            dict(counters=[dict(name="Test", maximum="1d6", value=1)]),
            dict(counters=[dict(name="Test", maximum=1, value=2)]),
            dict(counters=[dict(name=name, maximum=1, value=1) for name in ("Test", "test")]),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                sheet(**invalid)
        with self.assertRaises(ValidationError):
            Character(character_id="pc", owner_id=3, hp=12, staged=sheet(), sheet=sheet())
        with self.assertRaises(ValidationError):
            Character(character_id="pc", owner_id=3, hp=19, staged=sheet())

    def test_unrecognized_proficiency_fails_import(self):
        pc = Character(character_id="pc", owner_id=3, hp=12, staged=sheet(proficiencies=["arbitrary"]))
        with self.assertRaises(avrae.Unsupported):
            avrae.import_local(pc)

    def test_missing_or_unlinked_pc_is_not_playable(self):
        for staged in (None, sheet()):
            pc = Character(character_id="pc", owner_id=3, hp=12, staged=staged)
            with self.assertRaises(avrae.Unsupported):
                avrae.Detached(state().copy(update={"character": pc}))


class Adapter(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for target in (
            "socket.socket.connect",
            "socket.getaddrinfo",
            "cogs5e.models.automation.get_guild_member",
            "cogs5e.models.character.Character.from_ctx",
            "cogs5e.models.character.Character.from_bot_and_channel_id",
            "cogs5e.models.character.Character.from_bot_and_ids",
            "cogs5e.models.character.Character.from_bot_and_ids_sync",
            "cogs5e.models.character.Character.commit",
            "cogs5e.models.character.DDBSheetSync.__init__",
            "cogs5e.models.character.DicecloudIntegration.__init__",
            "cogs5e.models.sheet.integrations.LiveIntegration.commit_soon",
            "cogs5e.initiative.Combat.from_ctx",
            "cogs5e.initiative.Combat.commit",
            "cogs5e.initiative.Combat.final",
            "disnake.abc.Messageable.send",
        ):
            blocked = stack.enter_context(patch(target, side_effect=AssertionError(target)))
            stack.callback(blocked.assert_not_called)

    async def test_controlled_dice_and_passive_effect_parity(self):
        stage = avrae.Detached(state())
        reference = avrae.Character.from_dict(stage._char.to_dict())
        with patch("d20.expression.random.randrange", return_value=10):
            args = avrae.ParsedArguments.empty_args
            check = avrae.checkutils.run_check("stealth", reference, args(), disnake.Embed())
            save = avrae.checkutils.run_save("wis", reference, args(), disnake.Embed())
            self.assertEqual(stage.check("stealth").total, check.rolls[0].total)
            self.assertEqual(stage.save("wis").total, save.rolls[0].total)
            self.assertEqual(stage.check("stealth").total, d20.roll("1d20+5").total)
            self.assertEqual(save.rolls[0].total, 12)
            stage.join(11)
            stage.ward()
            restored = avrae.Detached.restore(state(), stage.combat())
            self.assertEqual(restored.save("wis").total, save.rolls[0].total + 2)
        with patch("d20.expression.random.randrange", return_value=3):
            self.assertEqual((await restored.temp_hp(6)).total, d20.roll("1d6").total)
        self.assertEqual(restored.character().sheet.temp_hp, 4)
        self.assertIsNone(restored._char._live_integration)
        self.assertIsNone(restored._char.spellbook._live_integration)
        self.assertIsNone(restored._char.coinpurse._live_integration)

    async def test_native_round_trip_links_one_pc_without_shared_state(self):
        first = state()
        stage = avrae.Detached(first)
        stage.join(12)
        stage.ward()
        snapshot = stage.combat()
        self.assertNotIn("hp", snapshot.data["combatants"][0])
        stage = avrae.Detached.restore(first, snapshot)
        self.assertEqual(stage.combat(), snapshot)
        self.assertIs(stage._caster.character, stage._char)
        self.assertIs(stage._caster.spellbook, stage._char.spellbook)
        stage._caster.hp = 11
        stage.use_slot(1)
        stage.spend_gold(2)
        stage.use_counter("Spark")
        pc = stage.character()
        self.assertEqual((pc.hp, pc.sheet.slots["1"], pc.sheet.coinpurse.gp, pc.sheet.counters[0].value), (11, 0, 3, 0))
        fresh = avrae.Detached.restore(first.copy(update={"character": pc}), snapshot)
        self.assertEqual(fresh._char.to_dict(), stage._char.to_dict())
        self.assertEqual(fresh._caster.hp, 11)
        self.assertEqual(avrae.Detached(first).character(), state(3).character)
        self.assertEqual(first.character.sheet, sheet())

    async def test_mismatch_or_unsupported_combat_rejected_without_lookup(self):
        stage = avrae.Detached(state())
        stage.join(11)
        stage.ward()
        for invalid in (
            stage.combat().copy(update={"revision": 2}),
            stage.combat().copy(update={"rules": Rules(edition="2024", release_id="fixture")}),
            stage.combat().copy(update={"scope": state(3).scope}),
        ):
            with self.assertRaises(avrae.Unsupported):
                avrae.Detached.restore(state(), invalid)
        for key, value in (
            ("character_owner", "4"),
            ("controller_id", 3.0),
            ("character_id", "other"),
            ("type", "group"),
            ("hp", 1),
            ("effects", [{"buttons": ["invalid"]}]),
        ):
            invalid = stage.combat()
            invalid.data["combatants"][0][key] = value
            with self.subTest(key=key), self.assertRaises(avrae.Unsupported):
                avrae.Detached.restore(state(), invalid)
        invalid = stage.combat()
        invalid.data["combatants"][0]["effects"][0]["effects"]["save_bonus"] = "100d20"
        with self.assertRaises(avrae.Unsupported):
            avrae.Detached.restore(state(), invalid)

    async def test_raw_flags_and_unbounded_inputs_rejected(self):
        stage = avrae.Detached(state())
        with patch("d20.expression.random.randrange", side_effect=AssertionError):
            for operation, value in (
                (stage.check, "stealth -b 99"),
                (stage.save, "dex -i"),
                (stage.use_slot, True),
                (stage.use_counter, "unknown"),
                (stage.spend_gold, -1),
            ):
                with self.assertRaises(avrae.Unsupported):
                    operation(value)
            for value in ("1d6", {"type": "castspell"}, 1000):
                with self.assertRaises(avrae.Unsupported):
                    await stage.temp_hp(value)
        self.assertEqual(stage.character(), state().character)
