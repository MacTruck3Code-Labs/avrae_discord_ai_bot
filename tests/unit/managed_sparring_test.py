"""T15, T17. Both pinned editions, deterministic draws, detached Avrae sheets."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm import tactics
from ai_dm.combat import Encounter, prepare
from ai_dm.initiative import end_turn
from ai_dm.intent import local_move, local_stance, Unsupported
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, Journal, party, project
from ai_dm.sparring import Sparring
from tests.selfhost.persistence import A, arena, ARC, EXIT, MELEE
from tests.unit.managed_combat_test import player
from tests.unit.managed_reactions_test import choose, DICE, LANCE


def roster(scene):
    actors = []
    for seat in scene.turns.order:
        state = player(slots={"1": 2, "3": 2}, max_slots={"1": 2, "3": 2})
        pc = state.character.copy(update={"character_id": seat.character_id, "owner_id": seat.owner_id})
        actors.append(state.copy(update={"character": pc, "scope": A, "rules": scene.turns.rules}))
    return tuple(actors)


async def start(scene, phrase, players=None):
    players = players or roster(scene)
    active = players[scene.turns.current]
    scene = scene.for_player(active.character.owner_id, active.character.character_id)
    root = tactics.prepare(active, scene, local_move(phrase) or local_stance(phrase), 501)
    if isinstance(root, Block):
        return root
    engine = Sparring(scene, players, root)
    engine.start()
    await engine.advance()
    return engine


def end(engine):
    players = tuple(engine.players.values())
    turns, _ = end_turn(players[engine.scene.turns.current], engine.scene.turns, players)
    return engine.scene.copy(update={"turns": turns}), players


def restore(engine):
    entry = Journal.parse_raw(engine.checkpoint(1, 501, None, None, 0).json())
    fresh = Sparring(engine.scene, tuple(engine.players.values()), entry.root)
    fresh.restore(entry)
    return fresh


class SparringTests(IsolatedAsyncioTestCase):
    async def test_exit_after_rough_step_death_stops_prefix(self):
        for edition in ("2014", "2024"):
            raw = arena(A, edition).dict()
            raw["grid"]["terrain"] += (dict(cell=(2, 7), kind="rough"),)
            scene = Encounter.parse_obj(raw)
            self.assertIs(await start(scene, "Move 20 feet south"), Block.TIMING)
            engine = restore(await start(scene, EXIT))
            self.assertEqual(engine.eligible(), ("friend",))
            self.assertEqual(engine.scene.grid.locate("same"), (2, 8))
            self.assertEqual(engine.scene.turns.movement, 5)
            self.assertEqual(engine.progress.spent, 15)
            with patch(DICE, side_effect=[19, 7, 7]) as draws:
                choose(engine, "opportunity")
                await engine.advance()
                self.assertEqual(draws.call_count, 3)
            self.assertEqual(engine.outcome, "stopped")
            self.assertEqual(engine.players["same"].character.hp, 0)
            self.assertEqual(engine.scene.grid.locate("same"), (2, 8))
            self.assertEqual(engine.scene.turns.movement, 5)
            self.assertEqual(engine.scene.turns.reacted, ("friend",))
            self.assertEqual(engine.scene.turns.current, 0)

    async def test_exit_sight_directions_and_exemptions(self):
        for edition in ("2014", "2024"):
            scene = arena(A, edition)
            for variant in ("spent", "unknown", "smoke", "hidden", "incapacitated", "exempt", "reach", "ally", "zero"):
                raw = scene.dict()
                guard = raw["turns"]["reactions"]["duelists"][1]
                if variant == "spent":
                    raw["turns"]["reacted"] = ("friend",)
                elif variant == "unknown":
                    raw["grid"]["complete"] = False
                elif variant == "smoke":
                    raw["grid"]["terrain"] += (dict(cell=(2, 8), kind="smoke"),)
                elif variant == "hidden":
                    raw["others"][0]["facts"]["subjects"][1]["visible"] = False
                elif variant == "incapacitated":
                    raw["others"][0]["facts"]["can_act"] = False
                elif variant == "exempt":
                    raw["turns"]["reactions"]["duelists"][0]["exempt"] = True
                elif variant == "ally":
                    guard["opponent"] = None
                else:
                    guard["reach"] = 0 if variant == "zero" else 10
                result = await start(Encounter.parse_obj(raw), EXIT)
                if variant == "unknown":
                    self.assertIs(result, Block.GEOMETRY)
                else:
                    self.assertEqual(result.outcome, "moved", variant)
                    if variant in ("hidden", "smoke"):
                        self.assertIsNone(party(result.checkpoint(1, 501, None, None, 0), result.scene))
            action = await start(scene, "I disengage.")
            self.assertFalse(action.scene.turns.action)
            self.assertEqual((await start(action.scene, EXIT)).outcome, "moved")
            self.assertFalse(end(action)[0].turns.reactions.disengaged)
            for phrase in (
                "Teleport 15 feet south",
                "I am pushed 15 feet south",
                "Move 15 feet south without provoking",
            ):
                self.assertFalse(hasattr(local_move(phrase), "path"))

    async def test_guard_specific_entry_and_one_budget(self):
        raw = arena(A, "2024").dict()
        raw["grid"]["pieces"][0]["cell"] = (2, 9)
        route = "Move 5 feet north then 5 feet south"
        ordinary = await start(Encounter.parse_obj(raw), route)
        self.assertEqual(ordinary.stack[-1].kind, "exit")
        raw["turns"]["reactions"]["duelists"][1]["guard_entry"] = True
        engine = await start(Encounter.parse_obj(raw), route)
        self.assertEqual(engine.stack[-1].kind, "enter")
        self.assertEqual(engine.progress.spent, 5)
        with patch(DICE, side_effect=[0]):
            choose(engine, "opportunity")
            await engine.advance()
        self.assertEqual(engine.progress.spent, 10)
        self.assertEqual(engine.outcome, "moved")
        self.assertEqual(len(engine.impacts), 1)
        self.assertEqual(engine.impacts[0].outcome, "miss")
        self.assertIsNone(tactics.map_change(engine.checkpoint(1, 501, None, None, 0), engine.scene))

    async def test_after_step_decline_release_and_expire(self):
        for edition in ("2014", "2024"):
            for phrase in (MELEE, ARC):
                engine = await start(arena(A, edition), phrase)
                held = engine.profile.ready("same")
                self.assertEqual(held.expires_start, 2)
                self.assertEqual(held.concentrating, phrase == ARC)
                self.assertEqual(engine.players["same"].character.sheet.slots["1"], 2 - int(phrase == ARC))
                self.assertIs(await start(engine.scene, phrase), Block.TIMING)
                scene, players = end(engine)
                motion = await start(scene, "Move 5 feet north then 5 feet south", players)
                self.assertEqual(motion.choice(), "release")
                self.assertEqual(motion.progress.completed, 1)
                choose(motion, "decline")
                await motion.advance()
                self.assertEqual(motion.progress.completed, 2)
                self.assertEqual(motion.profile.ready("same"), held)
                expired, _ = end(motion)
                self.assertFalse(expired.turns.reactions.held)
                self.assertFalse(expired.turns.reacted)
                motion = restore(motion)
                with patch(DICE, side_effect=[15, 2]):
                    choose(motion, "release")
                    await motion.advance()
                self.assertEqual(motion.impacts[0].damage, 3 if phrase == ARC else 6)
                self.assertEqual(motion.players["same"].character.sheet.slots["1"], 2 - int(phrase == ARC))
                self.assertFalse(motion.profile.held)
                self.assertEqual(motion.scene.turns.reacted, ("same",))
                self.assertFalse(end(motion)[0].turns.reacted)

    async def test_no_blind_or_out_of_reach_release(self):
        for phrase in (ARC, MELEE):
            engine = await start(arena(A, "2014"), phrase)
            scene, players = end(engine)
            raw = scene.dict()
            raw["turns"]["reactions"]["disengaged"] = True
            raw["grid"]["terrain"] += (dict(cell=(1, 8), kind="smoke"),)
            result = await start(Encounter.parse_obj(raw), "Move 5 feet south", players)
            self.assertEqual(result.outcome, "moved")
            self.assertTrue(result.profile.held)
            raw["grid"]["terrain"] = ()
            raw["party_map"] = None
            result = await start(Encounter.parse_obj(raw), "Move 5 feet south", players)
            self.assertEqual(result.outcome, "waiting" if phrase == ARC else "moved")
            raw["turns"]["reactions"]["held"][0]["expires_start"] = 1
            with self.assertRaises(ValidationError):
                Encounter.parse_obj(raw)

    async def test_cast_counterspell_and_lost_concentration(self):
        for edition in ("2014", "2024"):
            engine = await start(arena(A, edition, counter=True), ARC)
            self.assertEqual(engine.choice(), "counterspell")
            self.assertFalse(engine.profile.held)
            choose(engine, "counterspell")
            with patch(DICE, side_effect=[0] if edition == "2024" else []):
                await engine.advance()
            self.assertEqual(engine.outcome, "countered")
            self.assertEqual(engine.players["same"].character.sheet.slots["1"], 1 + int(edition == "2024"))
            self.assertFalse(engine.scene.turns.action or engine.profile.held)
            for save in (0, 19):
                engine = await start(arena(A, edition), ARC)
                move = await start(engine.scene, EXIT, tuple(engine.players.values()))
                with patch(DICE, side_effect=[12, 1, save]):
                    choose(move, "opportunity")
                    await move.advance()
                self.assertEqual(bool(move.profile.held), bool(save))
                self.assertEqual(move.rolls[-1].dc, 10)
                self.assertEqual(move.players["same"].character.sheet.slots["1"], 1)
                self.assertEqual(move.progress.spent, 15)

    async def test_other_attack_breaks_hold(self):
        engine = await start(arena(A, "2014"), ARC)
        scene, players = end(engine)
        scene = scene.for_player(4, "friend")
        scene = scene.copy(update={"grid": scene.grid.moved("friend", (1, 10))})
        attempt = prepare(players[1], scene, LANCE, 600, partner=players[0].character)
        attack = Coordinator(scene, players, attempt)
        with patch(DICE, side_effect=[11, 3, 0]):
            attack.start()
            await attack.advance()
        self.assertFalse(attack.scene.turns.reactions.held)

    async def test_nested_shield_pin_and_private_result(self):
        for edition in ("2014", "2024"):
            engine = await start(arena(A, edition, shield=True, counter=True), EXIT)
            with patch(DICE, side_effect=[9]):
                choose(engine, "opportunity")
                await engine.advance()
            self.assertEqual(engine.choice(), "shield")
            entry = engine.checkpoint(1, 501, None, None, 0)
            self.assertNotIn("Attack roll", project(entry, "same", entry.root.actor_id, False).message)
            with self.assertRaises(Denied):
                engine.restore(entry.copy(update={"progress": tactics.Progress()}))
            engine = restore(engine)
            choose(engine, "shield")
            with patch(DICE, side_effect=[]):
                await engine.advance()
            self.assertEqual(engine.impacts[0].outcome, "miss")
            self.assertEqual(engine.scene.turns.reacted, ("friend", "same"))
            self.assertEqual(engine.progress.spent, 15)

    async def test_closed_requests_and_resources(self):
        for attack in (ARC + " then move", MELEE + "?", "ready arc bolt --free", "disengage and attack"):
            self.assertIsInstance(local_stance(attack), Unsupported)
        for key, value in (("components_available", False), ("prepared", ()), ("can_act", False)):
            raw = arena(A, "2014").dict()
            raw["facts"][key] = value
            self.assertIs(await start(Encounter.parse_obj(raw), ARC), Block.PREREQUISITE)
        raw = arena(A, "2024").dict()
        raw["turns"]["reactions"]["slot_users"] = ("same",)
        self.assertIs(await start(Encounter.parse_obj(raw), ARC), Block.PREREQUISITE)

    async def test_spent_slot_not_reserved_twice_and_concentration_private(self):
        for edition in ("2014", "2024"):
            ready = await start(arena(A, edition, shield=True), ARC)
            motion = await start(ready.scene, EXIT, tuple(ready.players.values()))
            with patch(DICE, side_effect=[9, 3, 0]):
                choose(motion, "opportunity")
                await motion.advance()
                if edition == "2014":
                    self.assertEqual(motion.choice(), "shield")
                    choose(motion, "decline")
                    await motion.advance()
            self.assertEqual(motion.outcome, "moved")
            self.assertFalse(motion.profile.held)
            entry = motion.checkpoint(1, 501, None, None, 0)
            mine = project(entry, "same", entry.root.actor_id, False)
            self.assertIn("lost concentration", mine.message)
            self.assertNotIn("concentration", project(entry, "friend", 4, False).message)
            self.assertNotIn("concentration", party(entry, motion.scene))

    async def test_entry_decline_does_not_cancel_ready_but_attack_spends_only_reaction(self):
        raw = arena(A, "2024").dict()
        raw["turns"]["reactions"]["duelists"][0]["guard_entry"] = True
        raw["grid"]["pieces"][1]["cell"] = (1, 8)
        engine = await start(Encounter.parse_obj(raw), MELEE)
        scene, players = end(engine)
        for accept in (False, True):
            motion = await start(scene, "Move 5 feet north", players)
            self.assertEqual(motion.choice(), "opportunity")
            with patch(DICE, side_effect=[0] if accept else []):
                choose(motion, "opportunity" if accept else "decline")
                await motion.advance()
            if accept:
                self.assertEqual(motion.outcome, "moved")
                self.assertEqual(motion.scene.turns.reacted, ("same",))
            else:
                self.assertEqual(motion.choice(), "release")
                self.assertFalse(motion.scene.turns.reacted)

    async def test_secret_attacker_and_blocked_npc(self):
        raw = arena(A, "2014").dict()
        raw["turns"]["order"][1]["visible"] = False
        engine = await start(Encounter.parse_obj(raw), EXIT)
        with patch(DICE, side_effect=[0]):
            choose(engine, "opportunity")
            await engine.advance()
        self.assertIsNone(party(engine.checkpoint(1, 501, None, None, 0), engine.scene))
        raw["grid"]["pieces"][2]["cell"] = (3, 6)
        self.assertIs(await start(Encounter.parse_obj(raw), EXIT), Block.INTERRUPT)

    async def test_specific_2024_after_disengage_window_without_movement(self):
        for edition in ("2014", "2024"):
            raw = arena(A, edition).dict()
            raw["turns"]["reactions"]["duelists"][1]["guard_disengage"] = True
            if edition == "2014":
                with self.assertRaises(ValidationError):
                    Encounter.parse_obj(raw)
                continue
            engine = restore(await start(Encounter.parse_obj(raw), "Disengage"))
            self.assertFalse(engine.scene.turns.action)
            self.assertEqual(engine.choice(), "opportunity")
            self.assertEqual(engine.stack[-1].kind, "disengage")
            self.assertEqual(engine.scene.turns.movement, 20)
            with patch(DICE, side_effect=[0]):
                choose(engine, "opportunity")
                await engine.advance()
            self.assertEqual(engine.scene.turns.reacted, ("friend",))
            self.assertEqual(engine.outcome, "disengaged")
            self.assertEqual(engine.progress.spent, 0)
            self.assertIn("opportunity attack misses", party(engine.checkpoint(1, 501, None, None, 0), engine.scene))
            raw["grid"]["pieces"][0]["cell"] = (2, 9)
            self.assertEqual((await start(Encounter.parse_obj(raw), "Disengage")).outcome, "disengaged")
