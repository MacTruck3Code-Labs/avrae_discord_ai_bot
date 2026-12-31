"""T09, T12 and the pre-M3 T14 gate with synthetic rules and deterministic Avrae dice."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.combat import CombatEntry, Encounter, prepare
from ai_dm.integrations.avrae import Detached
from ai_dm.intent import local_combat
from ai_dm.planning import Block
from tests.unit.managed_avrae_test import sheet, state
from tests.unit.managed_rules_test import frame, rule, subject

CAST = local_combat("I cast Fireball at the goblin.")
ATTACK = local_combat("I attack the goblin with my Spark Lance.")
SPELL = dict(kind="cast", spell_id="fireball", effect_id="fireball-v1", level=3, cost_at="pre_cast")
LANCE = dict(kind="attack", attack_id="spark_lance", effect_id="spark-lance-v1", counter="Spark", cost_at="pre_action")


def player(**changes):
    original = state()
    pc = original.character.copy(update={"sheet": sheet(**{"slots": {"3": 1}, "max_slots": {"3": 2}, **changes})})
    return original.copy(update={"character": pc})


def encounter(spell=SPELL, attack=LANCE, distance=60, triggers=(), **facts):
    target = subject(target="goblin", instance_id="center", distance=distance)
    fixture = frame(
        rule(definition_id="fire", resolution=spell, target="goblin", max_distance=150, interrupts=triggers),
        rule(definition_id="lance", resolution=attack, target="goblin", max_distance=60, interrupts=triggers),
        **{"subjects": (target,), "prepared": ("fireball",), "components_available": True, **facts}
    )
    common = dict(eligible=True, hp=40, ac=15, dex_save=2, effects=())
    return Encounter(
        encounter_id="encounter",
        facts=fixture.dict(exclude={"revision"}),
        known_attacks=("spark_lance",),
        clear_path=True,
        area_complete=True,
        targets=[
            dict(common, instance_id="center", from_center=0, resist=("lightning",)),
            dict(common, instance_id="boundary", from_center=20, resist=("fire",)),
            dict(common, instance_id="outside", from_center=21, resist=()),
        ],
    )


class CombatTests(IsolatedAsyncioTestCase):
    async def test_fireball(self):
        initial = player()
        attempt = prepare(initial, encounter(), CAST, 11)
        self.assertEqual(attempt.dc_or_bonus, 10)
        stage = Detached(initial)
        with patch("d20.expression.random.randrange", side_effect=[2] * 7 + [5, 6, 7]) as dice:
            entry = await stage.automate(attempt)
        self.assertEqual(dice.call_count, 10)
        self.assertEqual(entry.faces, ((3,) * 7 + (6,), (7,), (8,)))
        self.assertEqual([roll.total for roll in entry.rolls], [27, 9, 10])
        self.assertEqual([(i.outcome, i.damage, i.hp) for i in entry.impacts], [("failed", 27, 13), ("saved", 6, 34)])
        self.assertEqual(stage.character().sheet.slots, {"3": 0})
        self.assertEqual(stage.character().sheet.counters, initial.character.sheet.counters)
        self.assertEqual(initial.character.sheet.slots, {"3": 1})
        for key in ("faces", "costs", "impacts", "rolls"):
            with self.assertRaises(ValidationError):
                CombatEntry.parse_obj({**entry.dict(), key: []})

    async def test_attack(self):
        for values, outcome, hp in (
            ([0], "miss", 40),
            ([8], "miss", 40),
            ([9, 6], "hit", 37),
            ([19, 5, 7], "critical", 33),
        ):
            stage = Detached(player())
            with patch("d20.expression.random.randrange", side_effect=values) as dice:
                entry = await stage.automate(prepare(player(), encounter(), ATTACK, 12))
            self.assertEqual(dice.call_count, len(values))
            self.assertEqual(entry.rolls[0].total, values[0] + 6)
            self.assertEqual([(i.outcome, i.hp) for i in entry.impacts], [(outcome, hp)])
            self.assertEqual(stage.character().sheet.counters[0].value, 0)
            self.assertEqual(stage.character().sheet.slots, {"3": 1})

    def test_illegal_actions_and_unsupported_effects(self):
        scene = encounter()
        cases = [
            (player(slots={"3": 0}), scene, CAST, Block.PREREQUISITE),
            (player(counters=[]), scene, ATTACK, Block.PREREQUISITE),
            (player(), scene.copy(update={"known_attacks": ()}), ATTACK, Block.PREREQUISITE),
            (player(), encounter(prepared=()), CAST, Block.PREREQUISITE),
            (player(), encounter(components_available=False), CAST, Block.PREREQUISITE),
            (player(), encounter(distance=151), CAST, Block.PREREQUISITE),
            (player(), encounter(distance=61), ATTACK, Block.PREREQUISITE),
            (player(), encounter(distance=20), CAST, Block.EFFECT),
            (player(), encounter(distance=None), CAST, Block.GEOMETRY),
            (player(), scene.copy(update={"clear_path": None}), ATTACK, Block.GEOMETRY),
            (player(), scene.copy(update={"clear_path": False}), CAST, Block.PREREQUISITE),
            (player(), scene.copy(update={"area_complete": False}), CAST, Block.GEOMETRY),
            (player(), encounter(turn="other"), ATTACK, Block.TIMING),
            (player(), encounter(action_available=False), CAST, Block.TIMING),
            (player(), encounter(can_act=False), ATTACK, Block.PREREQUISITE),
            (player(), encounter(spell=dict(SPELL, effect_id="unknown")), CAST, Block.EFFECT),
            (player(), encounter(attack=dict(LANCE, effect_id="unknown")), ATTACK, Block.EFFECT),
            (player(), encounter(spell=dict(SPELL, spell_id="wrong")), CAST, Block.RULE),
            (player(), encounter(subjects=()), ATTACK, Block.PREREQUISITE),
        ]
        for change, reason in (
            (dict(effects=("concentration",)), Block.EFFECT),
            (dict(from_center=None), Block.GEOMETRY),
        ):
            targets = list(scene.targets)
            targets[1] = targets[1].copy(update=change)
            cases.append((player(), scene.copy(update={"targets": targets}), CAST, reason))
        with patch("d20.expression.random.randrange") as dice:
            for pc, fixture, action, reason in cases:
                self.assertIs(prepare(pc, fixture, action, 11), reason)
            dice.assert_not_called()

    def test_t14_no_implicit_decline(self):
        for action in (CAST, ATTACK):
            for windows in (None, ("pre_action",), ("pre_cast",), ("roll",), ("hit",), ("damage",), ("post_action",)):
                self.assertIs(prepare(player(), encounter(interrupts=windows), action, 1), Block.INTERRUPT)
                if windows:
                    self.assertIs(prepare(player(), encounter(triggers=windows), action, 1), Block.INTERRUPT)
