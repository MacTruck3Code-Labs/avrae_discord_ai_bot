"""T14, T16, T17. Synthetic staged combat with deterministic detached dice."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.combat import Encounter, prepare
from ai_dm.database.models import PlayerState
from ai_dm.initiative import end_turn
from ai_dm.intent import local_combat
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, Journal, Response, party, project
from tests.selfhost.persistence import A, reaction_scene
from tests.unit.managed_combat_test import CAST, player

DICE = "d20.expression.random.randrange"
LANCE = local_combat("I attack my sparring partner with my Spark Lance.")


def create(scene, request=CAST, slots=2):
    pc = player(slots={"1": 1, "3": 2}, max_slots={"1": 1, "3": 2}).character
    roster = []
    for i, seat in enumerate(scene.turns.order):
        sheet = pc.sheet.copy(update={"slots": {"1": int(bool(slots)), "3": slots}}) if i else pc.sheet
        linked = pc.copy(update={"owner_id": seat.owner_id, "character_id": seat.character_id, "sheet": sheet})
        roster.append(PlayerState(scope=A, rules=scene.turns.rules, revision=1, character=linked, pending=None))
    attempt = prepare(roster[0], scene, request, 500, partner=roster[1].character)
    if isinstance(attempt, Block):
        return attempt
    engine = Coordinator(scene, roster, attempt)
    engine.start()
    return engine


def choose(engine, choice):
    pc = engine.eligible()[0]
    engine.respond(Response(by=engine.players[pc].character.owner_id, pc=pc, choice=choice))


class Reactions(IsolatedAsyncioTestCase):
    async def test_shield_after_hit_only_and_expires_at_next_start(self):
        for edition in ("2014", "2024"):
            scene = reaction_scene(A, edition)
            for face in (1, 7, 8, 13, 20):
                with patch(DICE, side_effect=[face - 1, 2, 3]) as dice:
                    engine = create(scene, LANCE)
                    await engine.advance()
                    self.assertEqual(dice.call_count, 1)
                    hit = face >= 8
                    self.assertEqual(engine.outcome, "waiting" if hit else "miss")
                    if not hit:
                        self.assertEqual(engine.scene.turns.reacted, ())
                        continue
                    self.assertEqual(engine.eligible(), ("friend",))
                    self.assertEqual(engine.players["friend"].character.hp, 15)
                    choose(engine, "shield")
                    await engine.advance()
                    self.assertEqual(engine.scene.turns.reactions.shielded, ("friend",))
                    self.assertEqual(engine.players["friend"].character.sheet.slots["1"], 0)
                    self.assertEqual(engine.players["friend"].character.hp, {8: 15, 13: 12, 20: 8}[face])
                    self.assertEqual(dice.call_count, {8: 1, 13: 2, 20: 3}[face])
                    turns, _ = end_turn(engine.players["same"], engine.scene.turns, tuple(engine.players.values()))
                    self.assertFalse(turns.reactions.shielded or turns.reacted)

    async def test_counterspell_against_counterspell_unwinds_in_reverse_order(self):
        for edition in ("2014", "2024"):
            scene = reaction_scene(A, edition, nested=True)
            engine = create(scene)
            await engine.advance()
            self.assertEqual(engine.eligible(), ("friend", "watcher"))
            choose(engine, "counterspell")
            await engine.advance()
            self.assertEqual(engine.eligible(), ("watcher",))
            prior = engine.checkpoint(1, 500, None, None, 10)
            resume = Coordinator(engine.scene, tuple(engine.players.values()), engine.root)
            resume.restore(Journal.parse_raw(prior.json()))
            choose(resume, "counterspell")
            modern = edition == "2024"
            with patch(DICE, side_effect=([0] if modern else []) + [2] * 8 + [6, 8, 10]) as dice:
                await resume.advance()
            self.assertEqual(dice.call_count, 11 + int(modern))
            self.assertEqual(resume.outcome, "blast")
            self.assertEqual(
                [p.character.sheet.slots["3"] for p in resume.players.values()], [1, 2 if modern else 1, 1]
            )
            self.assertEqual(resume.scene.turns.reacted, ("friend", "watcher"))
            self.assertEqual(resume.impacts[0].damage, 24)
            self.assertEqual(resume.impacts[1].damage, 6)
            self.assertEqual(resume.impacts[2].damage, 12)

    async def test_2024_save_pass_and_multiple_suspended_windows(self):
        scene = reaction_scene(A, "2024", nested=True)
        engine = create(scene)
        choose(engine, "counterspell")
        choose(engine, "decline")
        with patch(DICE, side_effect=[9]) as dice:
            await engine.advance()
        self.assertEqual(dice.call_count, 1)
        self.assertEqual(engine.eligible(), ("watcher",))
        self.assertEqual((engine.rolls[0].dc, engine.rolls[0].roll.total), (10, 10))
        self.assertEqual(engine.players["same"].character.sheet.slots["3"], 2)
        choose(engine, "counterspell")
        with patch(DICE, side_effect=[8]) as dice:
            await engine.advance()
        self.assertEqual(dice.call_count, 1)
        self.assertEqual(engine.outcome, "countered")
        self.assertEqual([p.character.sheet.slots["3"] for p in engine.players.values()], [2, 1, 1])
        self.assertFalse(engine.impacts)

    async def test_shield_can_be_interrupted_and_never_rerolls_attack(self):
        for edition in ("2014", "2024"):
            scene = reaction_scene(A, edition, nested=True)
            with patch(DICE, side_effect=[8]):
                engine = create(scene, LANCE)
            choose(engine, "shield")
            self.assertEqual(engine.eligible(), ("watcher",))
            choose(engine, "counterspell")
            with patch(DICE, side_effect=([0] if edition == "2024" else []) + [4]):
                await engine.advance()
            self.assertEqual(engine.outcome, "hit")
            self.assertEqual(engine.players["friend"].character.hp, 10)
            self.assertEqual(engine.players["friend"].character.sheet.slots["1"], int(edition == "2024"))
            self.assertFalse(engine.scene.turns.reactions.shielded)

    def test_windows_require_legal_choices(self):
        for edition in ("2014", "2024"):
            scene = reaction_scene(A, edition)
            for fact, value in (("components_available", False), ("can_act", False), ("prepared", ())):
                raw = scene.dict()
                raw["others"][0]["facts"][fact] = value
                changed = Encounter.parse_obj(raw)
                with patch(DICE, side_effect=[8]):
                    self.assertEqual(create(changed, LANCE).eligible(), ())
                self.assertEqual(create(changed).eligible(), ())
            self.assertEqual(create(scene, slots=0).eligible(), ())
            for x, expect in ((14, True), (15, False)):
                raw = scene.dict()
                raw["grid"]["pieces"][1]["cell"] = (x, 12)
                self.assertEqual(bool(create(Encounter.parse_obj(raw)).eligible()), expect)
            for terrain in ("wall", "glass", "smoke"):
                raw = scene.dict()
                raw["grid"]["terrain"] += (dict(cell=(1, 11), kind=terrain),)
                self.assertEqual(create(Encounter.parse_obj(raw)).eligible(), ())
            raw = scene.dict()
            raw["turns"]["reacted"] = ["friend"]
            self.assertFalse(create(Encounter.parse_obj(raw)).eligible())
            raw = scene.dict()
            raw["turns"]["order"][0]["visible"] = False
            self.assertFalse(create(Encounter.parse_obj(raw)).eligible())
            raw = scene.dict()
            for view in (raw, *raw["others"]):
                view["facts"]["manifest"]["definitions"][0]["interrupts"] = ("damage",)
            self.assertIs(create(Encounter.parse_obj(raw)), Block.INTERRUPT)

    def test_own_turn_slot_limit_and_authority(self):
        for edition in ("2014", "2024"):
            raw = reaction_scene(A, edition).dict()
            raw["facts"]["prepared"] += ("counterspell",)
            engine = create(Encounter.parse_obj(raw))
            with self.assertRaises(Denied):
                engine.respond(Response(by=1, pc="friend", choice="counterspell"))
            choose(engine, "counterspell")
            self.assertEqual(engine.eligible(), ("same",) if edition == "2014" else ())

    def test_checkpoint_pins_and_private_projection(self):
        engine = create(reaction_scene(A, "2014", public=False))
        entry = engine.checkpoint(1, 500, None, None, 0)
        self.assertIsNone(entry.deadline)
        self.assertIsNone(party(entry, engine.scene))
        self.assertFalse(project(entry, "same", entry.root.actor_id, False).choices)
        self.assertFalse(project(entry, "friend", 4, True).choices == entry.choices)
        for forged in (entry.copy(update={"eligible": ("same",)}), entry.copy(update={"costs": ()})):
            with self.assertRaises(Denied):
                engine.restore(forged)
        engine.scene = engine.scene.copy(update={"public_result": True})
        with self.assertRaises(Denied):
            engine.restore(entry)
        for timeout in (True, -1, 0, 86401):
            with self.assertRaises(ValidationError):
                reaction_scene(A, "2024", timeout=timeout)
        raw = reaction_scene(A, "2024").dict()
        raw["turns"]["order"] += tuple(
            dict(raw["turns"]["order"][0], character_id=str(n), owner_id=n, initiative=1) for n in range(10, 13)
        )
        with self.assertRaises(ValidationError):
            Encounter.parse_obj(raw)

    def test_only_grid_end_turn_receipts_cross_the_2024_boundary(self):
        from ai_dm.combat import TurnEntry, prepare_turn
        from ai_dm.database.models import Cost
        from ai_dm.intent import local_move, local_turn

        scene = reaction_scene(A, "2024")
        players = tuple(create(scene).players.values())
        end = local_turn("I end my turn.")
        receipt, _ = prepare_turn(players[0], scene, end, 500, players)
        receipt.validate_scene(scene)
        with self.assertRaises(ValidationError):
            TurnEntry.parse_obj({**receipt.dict(), "grid_bound": False})
        for text, cost, path in (
            ("I give the signal.", Cost(resource_id="bonus", amount=1), ()),
            ("I move 5 feet north.", Cost(resource_id="movement", amount=5), ((2, 6), (2, 5))),
        ):
            request = local_turn(text) or local_move(text)
            self.assertIs(prepare_turn(players[0], scene, request, 501, players), Block.EFFECT)
            with self.assertRaises(ValidationError):
                TurnEntry.parse_obj(
                    {**receipt.dict(), "request": request, "costs": (cost,), "path": path, "expired": ()}
                )
        with self.assertRaises(Denied):
            receipt.validate_scene(reaction_scene(A, "2014"))

    def test_counterspell_is_specific_to_each_observer_and_current_caster(self):
        for edition in ("2014", "2024"):
            raw = reaction_scene(A, edition, nested=True).dict()
            raw["others"][1]["facts"]["subjects"][1]["visible"] = False
            scene = Encounter.parse_obj(raw)
            engine = create(scene)
            self.assertEqual(engine.eligible(), ("friend", "watcher"))
            choose(engine, "counterspell")
            self.assertFalse(engine.eligible())
            self.assertFalse(scene.for_player(4, "friend").observable_actor())
            self.assertTrue(scene.observable_actor())
            raw["others"][1]["facts"]["subjects"][1]["visible"] = None
            with self.assertRaises(Denied), patch(DICE, side_effect=AssertionError):
                create(Encounter.parse_obj(raw), LANCE)
