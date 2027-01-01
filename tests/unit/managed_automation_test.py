"""T21, T25, T14, T16, S07. Simulate closed programs on detached Avrae state, without database access."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.automation import Approved, Balance, Package, Recipe
from ai_dm.combat import Encounter, prepare
from ai_dm.database.interrupts import validate_release
from ai_dm.database.models import CampaignState, Character, PlayerState
from ai_dm.integrations.avrae import Detached, import_local
from ai_dm.intent import Invocation, local_combat
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, Journal, Response, party, project
from tests.selfhost.persistence import HOST, imported_fixture, local_pc

DICE = "d20.expression.random.randrange"
BURST = local_combat("I cast Reed Flare at the goblin.")
BOLT = local_combat("I use my Reed Rod on my sparring partner.")


def players(scene):
    result = []
    for seat in scene.turns.order:
        pc = local_pc(1).dict()
        pc.update(character_id=seat.character_id, owner_id=seat.owner_id)
        pc["staged"].update(slots={"1": 1, "3": 1}, max_slots={"1": 1, "3": 1})
        result.append(
            PlayerState(
                scope=scene.turns.scope,
                rules=scene.turns.rules,
                revision=2,
                character=import_local(Character.parse_obj(pc)),
                pending=None,
            )
        )
    return tuple(result)


class Imported(IsolatedAsyncioTestCase):
    def test_reference_only_missing_conflicting_or_executable_data(self):
        scene, _ = imported_fixture(701)
        spell, gear, creature = scene.automation.package.recipes
        for recipe, changes in (
            (spell, dict(effect="unknown")),
            (spell, dict(window="post_action")),
            (spell, dict(alias="!cast")),
            (spell, dict(dice="999999d20")),
            (spell, dict(script="run()")),
            (gear, dict(restore=True)),
            (gear, dict(restore=3)),
            (gear, dict(counter="!alias")),
            (gear, dict(attunement=1)),
            (gear, dict(recharge=dict(gear.effect.recharge.dict(), boundary="end"))),
            (creature, dict(effect="other")),
            (creature, dict(hazard=dict(creature.effect.hazard.dict(), kind="fire"))),
        ):
            row = recipe.dict()
            row["effect"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Recipe.parse_obj(row)
        for changes in (
            dict(status="conflict"),
            dict(warnings=("unsupported_field",)),
            dict(status="incomplete"),
            dict(status="unsupported"),
            dict(dependencies=("0" * 64,)),
            dict(requires=("rod",)),
            dict(facts=dict(kind="spell", level=3)),
            dict(name="Counterspell"),
            dict(name="!attack"),
            dict(facts=dict(kind="spell", level=1, range_ft=150)),
            dict(facts=creature.candidate.facts),
        ):
            row = spell.dict()
            row["candidate"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Recipe.parse_obj(row)
        for action in (
            "Cast Reed Flare at the goblin -i",
            "Use my Reed Rod on my sparring partner and run",
            "Cast Reed Flare at the goblin?",
            "I use my @Rod on my sparring partner",
        ):
            self.assertNotIsInstance(local_combat(action), Invocation)
        with self.assertRaises(ValidationError):
            Invocation.parse_obj(dict(BOLT.dict(), charges=99))

    def test_pins_scope_source_edition_and_activation(self):
        scene, _ = imported_fixture(701)
        release = scene.automation
        package = release.package
        for change in (
            dict(approved_digest="f" * 64),
            dict(active_digest="f" * 64),
            dict(package=dict(package.dict(), binding="f" * 64)),
            dict(package=dict(package.dict(), host=4)),
        ):
            with self.assertRaises(ValidationError):
                Approved.parse_obj({**release.dict(), **change})
        for change in (
            dict(recipes=package.recipes * 2),
            dict(recipes=()),
            dict(parser=True),
            dict(rules=dict(edition="2024", release_id="synthetic-v1")),
            dict(sha256="f" * 64),
        ):
            with self.assertRaises(ValidationError):
                Package.parse_obj({**package.dict(), **change})
        wrong = package.dict()
        wrong["recipes"][0]["effect"]["effect"] = "fireball-2024-v1"
        with self.assertRaises(ValidationError):
            Package.parse_obj(wrong)
        campaign = CampaignState(
            scope=package.scope,
            rules=package.rules,
            revision=1,
            operators=[dict(user_id=HOST.user_id, role="host")],
            automation_digest=package.digest,
        )
        validate_release(campaign, scene)
        for different in (scene.copy(update={"automation": None}), imported_fixture(702)[0]):
            with self.assertRaises(Denied):
                validate_release(campaign, different)
        with self.assertRaises(Denied):
            validate_release(campaign.copy(update={"operators": ()}), scene)
        for field, value in (("hp", 48), ("ac", 13), ("dex_save", 4)):
            raw = scene.dict()
            raw["targets"][0][field] = value
            with self.assertRaises(Denied):
                release.validate_scene(Encounter.parse_obj(raw))
        changed = scene.dict()
        changed["turns"]["events"][0]["round_num"] = 3
        with self.assertRaises(Denied):
            release.validate_scene(Encounter.parse_obj(changed))

    def test_no_guessing_or_fallback(self):
        scene, _ = imported_fixture(701)
        actor, peer = players(scene)
        with patch(DICE, side_effect=AssertionError) as dice:
            for updates in (
                dict(prepared=()),
                dict(can_act=False),
                dict(components_available=False),
                dict(interrupts=("hit",)),
                dict(interrupts=None),
            ):
                altered = scene.copy(update={"facts": scene.facts.copy(update=updates)})
                self.assertIsInstance(prepare(actor, altered, BURST, 4), Block)
            self.assertIs(prepare(actor, scene.copy(update={"automation": None}), BURST, 4), Block.EFFECT)
            self.assertIs(prepare(peer, scene, BURST, 4), Block.TIMING)
            self.assertIs(
                prepare(actor, scene.copy(update={"turns": scene.turns.replace(action=False)}), BURST, 4), Block.TIMING
            )
            raw = scene.dict()
            raw["grid"]["pieces"][2]["cell"] = (4, 6)
            self.assertIs(prepare(actor, Encounter.parse_obj(raw), BURST, 4), Block.EFFECT)
            raw = scene.dict()
            rule = scene.automation.definition(scene.automation.lookup(BURST))
            for view in (raw, *raw["others"]):
                manifest = view["facts"]["manifest"]
                manifest["definitions"] += (
                    dict(
                        rule.dict(),
                        layer="house",
                        definition_id="override",
                        source_id=manifest["sources"][0]["source_id"],
                        locator=manifest["sources"][0]["locators"][0],
                    ),
                )
            self.assertIs(prepare(actor, Encounter.parse_obj(raw), BURST, 4), Block.RULE)
            dice.assert_not_called()

    async def test_edition_cast_parity_no_repeat_cost_and_no_mutation(self):
        for channel in (701, 702):
            scene, _ = imported_fixture(channel)
            roster = players(scene)
            frozen = scene.json(), roster[0].json()
            root = prepare(roster[0], scene, BURST, 5)
            engine = Coordinator(scene, roster, root)
            engine.start()
            await engine.advance()
            self.assertEqual(engine.eligible(), ("friend",))
            self.assertEqual(engine.players["same"].character.sheet.slots["3"], int(channel == 702))
            self.assertEqual(engine.rolls, [])
            engine.respond(Response(by=4, pc="friend", choice="decline"))
            # Check the adapter's original closed blast with the same frozen DC, cover and damage dice.
            values = [1] * 7 + [2, 6]
            with patch(DICE, side_effect=values):
                await engine.advance()
            with patch(DICE, side_effect=values):
                native = await Detached(roster[0]).paid_blast(root)
            self.assertEqual(engine.impacts, native.impacts)
            self.assertEqual([x.roll for x in engine.rolls], list(native.rolls))
            self.assertEqual(native.impacts[0].damage, 8)
            self.assertEqual(engine.players["same"].character.sheet.slots["3"], 0)
            self.assertEqual((scene.json(), roster[0].json()), frozen)

    async def test_critical_and_miss_timing_pin_and_privacy(self):
        for face in (1, 20):
            scene, gear = imported_fixture(703)
            roster = players(scene)
            root = prepare(roster[0], scene, BOLT, 5, partner=roster[1].character)
            engine = Coordinator(scene, roster, root)
            owned = gear.copy(update=dict(equipped=True, offered=False, attuned=True))
            engine.balances = (Balance(before=owned, after=owned.copy(update={"charges": 1}), event=None),)
            with patch(DICE, side_effect=[face - 1, 1, 2]) as dice:
                engine.start()
                await engine.advance()
                self.assertEqual(dice.call_count, 1)
                self.assertEqual(engine.players["same"].character.sheet.counters[0].value, 0)
                self.assertEqual(roster[0].character.sheet.counters[0].value, 1)
                if face == 20:
                    prior = engine.checkpoint(2, 5, None, None, 123)
                    self.assertEqual(prior.choices, ("shield", "decline"))
                    self.assertNotIn("charge", project(prior, "friend", 4, False).message.lower())
                    restored = Coordinator(engine.scene, tuple(engine.players.values()), root)
                    with self.assertRaises(Denied):
                        restored.restore(prior.copy(update={"balances": ()}))
                    restored.restore(Journal.parse_raw(prior.json()))
                    restored.respond(Response(by=4, pc="friend", choice="shield"))
                    await restored.advance()
                    self.assertEqual(restored.impacts[0].damage, 5)
                    self.assertEqual(dice.call_count, 3)
                else:
                    self.assertEqual(engine.outcome, "miss")
                    entry = engine.checkpoint(2, 5, None, None, 123)
                    self.assertIn("misses", party(entry, scene))
                    self.assertIsNone(party(entry, scene.copy(update={"public_result": False})))
                    self.assertNotIn("Reed", party(entry, scene))

    async def test_explicit_charge_only_cost_and_wrong_instance(self):
        scene, gear = imported_fixture(704)
        data = scene.automation.package.dict()
        data["recipes"][1]["effect"].update(counter=None, attunement=False)
        package = Package.parse_obj(data)
        approval = Approved(
            package=package, approved_digest=package.digest, active_digest=package.digest, origin="synthetic-fixture-v1"
        )
        scene = scene.copy(update={"automation": approval})
        roster = players(scene)
        root = prepare(roster[0], scene, BOLT, 10, partner=roster[1].character)
        self.assertEqual(len(root.costs), 2)
        item = gear.copy(update={"version": package.digest, "equipped": True, "offered": False, "attunable": False})
        for changes in (dict(owner_id=4), dict(character_id="other"), dict(version=gear.version), dict(slot="other")):
            other = item.copy(update=changes)
            engine = Coordinator(scene, roster, root)
            engine.balances = (Balance(before=other, after=other.copy(update={"charges": 1}), event=None),)
            with patch(DICE, side_effect=AssertionError) as dice, self.assertRaises(Denied):
                engine.start()
            dice.assert_not_called()
        for changes in (dict(charges=0), dict(owner_id=4, charges=1), dict(equipped=False, charges=1)):
            with self.assertRaises(ValidationError):
                Balance(before=item, after=item.copy(update=changes), event=None)
        engine = Coordinator(scene, roster, root)
        engine.balances = (Balance(before=item, after=item.copy(update={"charges": 1}), event=None),)
        with patch(DICE, side_effect=[0]):
            engine.start()
            await engine.advance()
        self.assertEqual(engine.outcome, "miss")
        self.assertEqual(engine.players["same"].character.sheet.counters, roster[0].character.sheet.counters)
        self.assertEqual([c.resource for c in engine.costs], [c.resource_id for c in root.costs])
