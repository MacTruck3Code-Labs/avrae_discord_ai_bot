"""T18 / scoped T30 / G08. Only synthetic NPCs and deterministic dice."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm import npc, tactics
from ai_dm.combat import Encounter
from ai_dm.intent import EndTurn, local_move, local_stance
from ai_dm.patrol import PatrolEngine
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Journal, party, project
from tests.selfhost.persistence import A, patrol, ARC
from tests.unit.managed_reactions_test import choose, DICE
from tests.unit.managed_sparring_test import roster

LEAVE = "Move 5 feet west"


async def run(scene, phrase="", players=None):
    players = players or roster(scene)
    active = players[scene.turns.current]
    scene = scene.for_player(active.character.owner_id, active.character.character_id)
    request = local_move(phrase) or local_stance(phrase) if phrase else EndTurn(kind="end_turn")
    root = tactics.prepare(active, scene, request, 501)
    if isinstance(root, Block):
        return root
    engine = PatrolEngine(scene, players, root)
    engine.start()
    await engine.advance()
    return engine


def journal(engine):
    return Journal.parse_raw(engine.checkpoint(1, 501, None, None, 0).json())


def resume(engine, scene=None):
    entry = journal(engine)
    fresh = PatrolEngine(
        scene or engine.scene, tuple(engine.players.values()), entry.root, settled=entry.outcome == "ended"
    )
    fresh.restore(entry)
    return fresh


class PatrolTests(IsolatedAsyncioTestCase):
    async def test_step_hit_save_and_handoff(self):
        for edition in ("2014", "2024"):
            raw = patrol(A, edition, shield=True).dict()
            raw["grid"]["terrain"] += (dict(cell=(3, 6), kind="rough"),)
            rows = list(raw["party_map"]["rows"])
            rows[4] = "...^.D...."
            raw["party_map"]["rows"] = rows
            with patch(DICE, side_effect=[9]) as dice:
                first = await run(Encounter.parse_obj(raw))
            self.assertEqual(first.choice(), "shield")
            self.assertEqual(first.eligible(), ("same",))
            self.assertEqual(first.scene.turns.current, 0)
            self.assertEqual(first.progress.activations[0].spent, 10)
            self.assertEqual(first.scene.grid.locate("aim"), (3, 6))
            self.assertIsNone(tactics.map_change(journal(first), first.scene))
            self.assertEqual(dice.call_count, 1)
            engine = resume(first)
            with patch(DICE, side_effect=[]):
                choose(engine, "shield")
                await engine.advance()
            self.assertEqual(engine.outcome, "ended")
            self.assertEqual(engine.scene.turns.current, 1)
            self.assertEqual(len(engine.progress.expired), 4)
            self.assertEqual(engine.scene.turns.reacted, ("same",))
            self.assertEqual(engine.scene.turns.reactions.shielded, ("same",))
            self.assertEqual(engine.impacts[0].outcome, "miss")
            self.assertEqual(engine.rolls, first.rolls)
            self.assertEqual([c.resource for c in engine.costs], ["action", "reaction", "slot:1"])
            entry = journal(resume(engine))
            self.assertIn("misses", party(entry, engine.scene))
            self.assertIn("(3, 6)", tactics.map_change(entry, engine.scene).description())
            self.assertNotIn("Attack roll", project(entry, "same", entry.root.actor_id, False).message)

    async def test_private_knowledge_and_no_fallback_target(self):
        for key in ("hidden", "unaware", "wall", "dead", "ineligible", "slow"):
            raw = patrol(A, "2014").dict()
            if key == "hidden":
                raw["turns"]["order"][0]["visible"] = False
            elif key == "unaware":
                raw["turns"]["reactions"]["orders"][0]["aware"] = False
            elif key == "wall":
                raw["grid"]["terrain"] += (dict(cell=(3, 6), kind="wall"),)
            elif key == "dead":
                raw["targets"][0]["hp"] = 0
            elif key == "ineligible":
                raw["targets"][0]["eligible"] = False
            else:
                raw["grid"]["terrain"] += (dict(cell=(3, 6), kind="rough"),)
                raw["turns"]["reactions"]["orders"][0]["speed"] = 5
            with patch.object(npc, "propose") as chooser, patch(DICE, side_effect=[]):
                engine = await run(Encounter.parse_obj(raw))
                chooser.assert_not_called()
            self.assertEqual(engine.scene.turns.current, 1)
            self.assertFalse(engine.costs)
            self.assertEqual(engine.scene.grid.locate("aim"), (4, 6))

    async def test_choice_is_closed_bounded_and_filtered(self):
        scene = patrol(A, "2024")
        for value in (None, True, [], {}, {"actor": "same", "choice": "step"}, "attack", "skip", TimeoutError()):
            with patch.object(npc, "propose", side_effect=[value]) as proposer, patch(DICE, side_effect=[]):
                engine = await run(scene)
            proposer.assert_called_once_with(
                npc.Observation(goal="press", tactic="aggressive", wounded=False, options=("step", "pass"))
            )
            self.assertEqual(engine.scene.grid, scene.grid)
            self.assertFalse(engine.rolls or engine.costs)
        with patch.object(npc, "propose", return_value="step") as proposer:
            engine = await run(scene)
        self.assertEqual(proposer.call_count, 2)
        self.assertEqual(engine.scene.grid.locate("aim"), (3, 6))
        self.assertFalse(engine.costs)
        raw = scene.dict()
        raw["turns"]["reactions"]["orders"][0]["npc"] = "same"
        with self.assertRaises(ValidationError):
            Encounter.parse_obj(raw)

    async def test_exit_shield_and_reaction_reset(self):
        for edition in ("2014", "2024"):
            scene = patrol(A, edition, shield=True, goal="guard")
            with patch(DICE, side_effect=[12, 1]):
                engine = await run(scene, LEAVE)
                self.assertEqual(engine.choice(), "shield")
                self.assertFalse(npc.threat(engine.scene, "aim").reaction)
                self.assertEqual(engine.progress.spent, 0)
                engine = resume(engine)
                choose(engine, "decline")
                await engine.advance()
            self.assertEqual(engine.progress.spent, 5)
            self.assertEqual(engine.impacts[0].damage, 4)
            self.assertIn("opportunity attack hits", party(journal(engine), engine.scene))
            players = tuple(engine.players.values())
            no_more = await run(engine.scene, "Move 5 feet east then 5 feet west", players)
            self.assertFalse(no_more.costs or no_more.rolls)
            after = await run(no_more.scene, players=players)
            self.assertTrue(npc.threat(after.scene, "aim").reaction)
            disengage = await run(scene, "Disengage")
            self.assertFalse((await run(disengage.scene, LEAVE)).costs)

    async def test_ready_attack_interrupts_and_stops_downed_npc(self):
        for edition in ("2014", "2024"):
            raw = patrol(A, edition).dict()
            raw["targets"][0]["hp"] = 2
            ready = await run(Encounter.parse_obj(raw), ARC)
            engine = resume(await run(ready.scene, players=tuple(ready.players.values())))
            self.assertEqual(engine.choice(), "release")
            self.assertEqual(engine.scene.grid.locate("aim"), (3, 6))
            with patch(DICE, side_effect=[14, 3]):
                choose(engine, "release")
                await engine.advance()
            self.assertEqual(engine.scene.targets[0].hp, 0)
            self.assertFalse(engine.profile.held)
            self.assertEqual([c.resource for c in engine.costs], ["reaction"])
            self.assertEqual(engine.scene.turns.current, 1)
            self.assertNotIn("0 HP", project(journal(engine), "same", engine.root.actor_id, False).message)

    async def test_player_opportunity_before_withdrawal_and_pin(self):
        scene = patrol(A, "2014", goal="withdraw")
        engine = await run(scene)
        self.assertEqual(engine.choice(), "opportunity")
        self.assertEqual(engine.scene.grid.locate("aim"), (3, 6))
        self.assertFalse(engine.costs)
        for key in ("opponent", "after"):
            raw = engine.scene.dict()
            raw["turns"]["reactions"]["orders"][0][key] = "friend"
            with self.assertRaises(Denied):
                resume(engine, Encounter.parse_obj(raw))
        with patch(DICE, side_effect=[19, 1, 1]):
            choose(engine, "opportunity")
            await engine.advance()
        self.assertEqual(engine.impacts[0].outcome, "critical")
        self.assertEqual(engine.scene.grid.locate("aim"), (4, 6))
        self.assertEqual(engine.scene.turns.reacted, ("same",))

    async def test_goal_tactic_and_dispatch(self):
        raw = patrol(A, "2014", goal="guard").dict()
        raw["targets"][0]["hp"] = 4
        raw["turns"]["reactions"]["orders"][0]["tactic"] = "cautious"
        self.assertFalse((await run(Encounter.parse_obj(raw))).costs)
        raw["turns"]["reactions"]["orders"][0]["tactic"] = "aggressive"
        raw["others"][0]["facts"]["subjects"][0]["visible"] = False
        with patch(DICE, side_effect=[0]):
            engine = await run(Encounter.parse_obj(raw))
        self.assertEqual(len(engine.rolls), 1)
        self.assertIsNone(party(journal(engine), engine.scene))

    async def test_two_orders_independent_knowledge_and_round_wrap(self):
        raw = patrol(A, "2024", goal="guard").dict()
        profile = raw["turns"]["reactions"]
        order = profile["orders"][0]
        profile["orders"] += (dict(order, npc="other", aware=False),)
        raw["targets"] += (dict(raw["targets"][0], instance_id="other"),)
        raw["grid"]["pieces"] += (dict(actor="other", cell=(2, 5)),)
        raw["grid"]["threats"] += (dict(npc="other", reach=5, reaction=True),)
        for aware in (False, True):
            profile["orders"][1]["aware"] = aware
            with patch(DICE, side_effect=[0, 0]) as dice:
                engine = await run(Encounter.parse_obj(raw))
            self.assertEqual(dice.call_count, 1 + int(aware))
            self.assertEqual([c.pc for c in engine.costs], ["aim", "other"] if aware else ["aim"])
            self.assertEqual(len(engine.progress.activations), 2)
            if aware:
                self.assertIsNone(party(journal(engine), engine.scene))
            second = await run(engine.scene, players=tuple(engine.players.values()))
            self.assertEqual(resume(second).scene.turns.round_num, 2)
            self.assertFalse(second.progress.activations)

    async def test_revalidation_and_reaction_rejection(self):
        scene = patrol(A, "2014", goal="guard")
        with patch.object(npc, "propose", return_value="attack"), patch(DICE, side_effect=[]):
            engine = await run(scene, LEAVE)
        self.assertTrue(npc.threat(engine.scene, "aim").reaction)
        self.assertFalse(engine.costs)
        raw = patrol(A, "2014").dict()
        raw["grid"]["complete"] = False
        self.assertIs(await run(Encounter.parse_obj(raw)), Block.GEOMETRY)
        players = roster(scene)
        root = tactics.prepare(players[0], scene, EndTurn(kind="end_turn"), 400)
        engine = PatrolEngine(scene, players, root)
        engine.start()

        def changed(view):
            engine.scene = scene.copy(update={"grid": scene.grid.moved("same", (3, 7))})
            return "attack"

        with patch.object(npc, "propose", side_effect=changed), patch(DICE, side_effect=[]):
            with self.assertRaises(Denied):
                await engine.advance()
        self.assertFalse(engine.costs)

    async def test_stopped_on_zero_hp_no_second_turn_or_roll(self):
        scene = patrol(A, "2024", goal="guard")
        players = list(roster(scene))
        players[0] = players[0].copy(update={"character": players[0].character.copy(update={"hp": 1})})
        with patch(DICE, side_effect=[19, 7, 7]):
            engine = await run(scene, players=players)
        self.assertEqual(engine.outcome, "stopped")
        self.assertEqual(engine.scene.turns.current, 0)
        self.assertEqual(engine.impacts[0].hp, 0)
        self.assertIs(await run(engine.scene, players=tuple(engine.players.values())), Block.PREREQUISITE)

    async def test_entry_before_attack_and_fresh_target_decision(self):
        raw = patrol(A, "2024", shield=True).dict()
        raw["turns"]["reactions"]["duelists"][0]["guard_entry"] = True
        engine = await run(Encounter.parse_obj(raw))
        self.assertEqual(engine.stack[-1].kind, "enter")
        self.assertEqual(engine.scene.grid.locate("aim"), (3, 6))
        self.assertFalse(engine.rolls)
        choose(engine, "decline")
        with patch(DICE, side_effect=[9]):
            await engine.advance()
        self.assertEqual(engine.choice(), "shield")
        self.assertEqual(len(engine.rolls), 1)
        self.assertFalse(engine.scene.turns.reacted)
        engine = resume(engine)
        choose(engine, "shield")
        await engine.advance()
        self.assertEqual(engine.scene.turns.current, 1)
        self.assertEqual(engine.impacts[0].outcome, "miss")

    async def test_turn_may_target_another_player_but_never_spends_for_them(self):
        raw = patrol(A, "2014").dict()
        raw["turns"]["reactions"]["orders"][0]["opponent"] = "friend"
        raw["others"][0]["facts"]["prepared"] = ("shield",)
        raw["grid"]["pieces"][1]["cell"] = (2, 7)
        with patch(DICE, side_effect=[9]):
            engine = await run(Encounter.parse_obj(raw))
        self.assertEqual(engine.eligible(), ("friend",))
        self.assertFalse(engine.scene.turns.reacted)
        self.assertEqual(engine.players["friend"].character.sheet.slots["1"], 2)
        entry = journal(engine)
        self.assertFalse(project(entry, "same", entry.root.actor_id, False).choices)
        self.assertEqual(project(entry, "friend", 4, False).choices, ("shield", "decline"))
        with patch(DICE, side_effect=[2]):
            choose(engine, "decline")
            await engine.advance()
        entry = journal(engine)
        self.assertNotIn("HP", project(entry, "same", entry.root.actor_id, False).message)
        self.assertIn("HP", project(entry, "friend", 4, False).message)
        self.assertEqual(engine.players["friend"].character.sheet.slots["1"], 2)

    async def test_occupancy_is_checked_only_after_proposal(self):
        for edition in ("2014", "2024"):
            for goal, cell in (("press", (3, 6)), ("withdraw", (4, 6))):
                raw = patrol(A, edition, goal=goal).dict()
                raw["turns"]["order"][1]["visible"] = False
                raw["facts"]["subjects"][1]["visible"] = False
                with patch.object(npc, "propose", return_value="pass") as chooser:
                    await run(Encounter.parse_obj(raw))
                raw["grid"]["pieces"][1]["cell"] = cell
                scene = Encounter.parse_obj(raw)
                with patch.object(npc, "propose", return_value="step") as blocked, patch(DICE, side_effect=[]) as dice:
                    engine = await run(scene)
                self.assertEqual(engine.outcome, "ended")
                self.assertEqual(engine.scene.turns.current, 1)
                self.assertEqual(engine.scene.grid, scene.grid)
                self.assertEqual(engine.progress.activations, (tactics.Activation(npc="aim"),))
                self.assertFalse(engine.costs or engine.stack or engine.impacts)
                self.assertEqual(blocked.call_args_list, chooser.call_args_list)
                blocked.assert_called_once()
                dice.assert_not_called()

    async def test_missing_or_ambiguous_patrol_observer_fails_before_policy(self):
        for edition in ("2014", "2024"):
            for issue in ("missing", "ambiguous", "unknown"):
                raw = patrol(A, edition, goal="withdraw").dict()
                facts = raw["others"][0]["facts"]
                if issue == "missing":
                    facts["subjects"] = facts["subjects"][1:]
                elif issue == "ambiguous":
                    facts["subjects"] += (dict(facts["subjects"][0], instance_id="another"),)
                else:
                    facts["subjects"][0]["visible"] = None
                with patch.object(npc, "propose") as chooser, self.assertRaises(Denied):
                    await run(Encounter.parse_obj(raw))
                chooser.assert_not_called()

    async def test_only_validated_collision_can_pass(self):
        from ai_dm.spatial import Board, Occupied

        raw = patrol(A, "2024", goal="withdraw").dict()
        raw["grid"]["pieces"][1]["cell"] = (4, 6)
        raw["grid"]["terrain"] += (dict(cell=(4, 6), kind="rough"),)
        scene = Encounter.parse_obj(raw)
        step = local_move("Move 5 feet east")
        board = scene.board()
        self.assertIs(board.check_route("aim", step, 5), Block.TIMING)
        self.assertEqual(board.check_route("aim", step, 10), Occupied((4, 6)))
        self.assertIs(board.route("aim", step, 10), Block.PREREQUISITE)

        # A different failure at full-state validation must abort, even with an occupant.
        original = Board.check_route

        def fail_full_check(current, actor, move, budget):
            if current.grid.threats:
                return Block.PREREQUISITE
            return original(current, actor, move, budget)

        with patch.object(Board, "check_route", fail_full_check), self.assertRaises(Denied):
            await run(scene)

        # A new occupant arriving during selection is stale state, not a legal pass.
        clear = patrol(A, "2014", goal="withdraw")
        players = roster(clear)
        root = tactics.prepare(players[0], clear, EndTurn(kind="end_turn"), 401)
        engine = PatrolEngine(clear, players, root)
        engine.start()

        def changed(view):
            engine.scene = engine.scene.copy(update={"grid": clear.grid.moved("friend", (4, 6))})
            return "step"

        with patch.object(npc, "propose", side_effect=changed), self.assertRaises(Denied):
            await engine.advance()
        self.assertFalse(engine.costs or engine.rolls)

    async def test_blocked_first_npc_does_not_skip_next_opportunity(self):
        for edition in ("2014", "2024"):
            raw = patrol(A, edition, goal="withdraw").dict()
            raw["grid"]["pieces"][1]["cell"] = (2, 4)
            profile = raw["turns"]["reactions"]
            profile["orders"] = (dict(profile["orders"][0], npc="other"), *profile["orders"])
            raw["targets"] += (dict(raw["targets"][0], instance_id="other"),)
            raw["grid"]["pieces"] += (dict(actor="other", cell=(2, 5)),)
            raw["grid"]["threats"] += (dict(npc="other", reach=5, reaction=True),)
            with patch.object(npc, "propose", wraps=npc.propose) as chooser:
                engine = resume(await run(Encounter.parse_obj(raw)))
                self.assertEqual(engine.choice(), "opportunity")
                self.assertEqual(engine.eligible(), ("same",))
                self.assertEqual(engine.scene.turns.current, 0)
                self.assertEqual(engine.progress.activations[0], tactics.Activation(npc="other"))
                choose(engine, "decline")
                await engine.advance()
                self.assertEqual(chooser.call_count, 2)
            self.assertEqual(engine.scene.turns.current, 1)
            self.assertEqual(engine.scene.grid.locate("aim"), (4, 6))
            self.assertEqual(engine.scene.grid.locate("other"), (2, 5))
            self.assertFalse(engine.rolls or engine.costs)
