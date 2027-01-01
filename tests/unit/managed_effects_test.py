"""T12 and T19. Synthetic effects, detached native primitives and replayed patrol checkpoints."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.combat import Encounter, prepare
from ai_dm.integrations.avrae import Detached
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, party, project
from tests.selfhost.persistence import A, ARC, patrol
from tests.unit.managed_combat_test import CAST, encounter, player
from tests.unit.managed_patrol_test import LEAVE, journal, resume, run
from tests.unit.managed_reactions_test import DICE, LANCE, choose
from tests.unit.managed_sparring_test import roster


def event(kind, priority, pc="same", boundary="end", number=1, **kw):
    return dict(
        event_id=f"e{priority}",
        character_id=pc,
        kind=kind,
        priority=priority,
        boundary=boundary,
        round_num=number,
        **kw,
    )


def fixture(*events, edition="2014", aware=False, shield=False):
    raw = patrol(A, edition, goal="guard", shield=shield).dict()
    raw["turns"]["events"] = events
    profile = raw["turns"]["reactions"]
    profile["profile"] = "effects-v1"
    profile["orders"][0]["aware"] = aware
    return Encounter.parse_obj(raw)


def injured(scene, hp=0, **values):
    a, b = roster(scene)
    pc = b.character.copy(update={"hp": hp, "sheet": b.character.sheet.copy(update=values)})
    return a, b.copy(update={"character": pc})


class EffectsTests(IsolatedAsyncioTestCase):
    async def test_native_graph_save_before_resistance_immunity_and_vulnerability(self):
        scene = encounter()
        raw = scene.dict()
        raw["targets"][0]["effects"] = ("vulnerable_fire",)
        raw["targets"][1]["effects"] = ("immune_fire",)
        raw["targets"][2].update(from_center=15, resist=("fire",))
        scene = Encounter.parse_obj(raw)
        state = player()
        with patch(DICE, side_effect=[2] * 7 + [5, 19, 1, 19]):
            result = await Detached(state).automate(prepare(state, scene, CAST, 1))
        self.assertEqual(result.rolls[0].total, 27)
        self.assertEqual([i.damage for i in result.impacts], [26, 0, 6])
        raw["targets"][1]["effects"] = ("unreviewed",)
        self.assertIs(prepare(state, Encounter.parse_obj(raw), CAST, 2), Block.EFFECT)

    async def test_damage_order_and_timed_passives(self):
        for edition in ("2014", "2024"):
            scene = fixture(
                event("buffer", 1, amount=5),
                event("buffer", 2, amount=8),
                event("fire", 3, amount=7),
                event("resist", 4, element="fire"),
                event("vulnerable", 5, element="fire"),
                event("fire", 6, amount=3),
                event("fire", 7, "friend", "start", amount=10),
                event("immune", 8, "friend", "start", element="fire"),
                edition=edition,
            )
            with patch(DICE, side_effect=[]):
                engine = resume(await run(scene))
            self.assertEqual([c.amount for c in engine.changes], [5, 0, 6, 3, 0])
            self.assertEqual(engine.players["same"].character.hp, 11)
            self.assertFalse(engine.scene.turns.events)
            self.assertEqual([e.priority for e in engine.progress.expired], list(range(1, 9)))
            self.assertNotIn("HP", party(journal(engine), engine.scene))
            second = await run(engine.scene, players=tuple(engine.players.values()))
            self.assertFalse(second.changes)

    async def test_concentration_per_source_and_native_checks(self):
        for edition, dc in (("2014", 40), ("2024", 30)):
            scene = fixture(
                event("buffer", 1, amount=100),
                event("hazard", 2, amount=3),
                event("fire", 3, amount=81),
                event("poisoned", 4),
                event("focus", 5),
                event("fire", 6, amount=2),
                edition=edition,
            )
            ready = await run(scene, ARC)
            with patch(DICE, side_effect=[19, 1, 7, 19]):
                engine = resume(await run(ready.scene, players=tuple(ready.players.values())))
            self.assertEqual(
                [(r.faces, r.roll.total, r.dc) for r in engine.rolls],
                [((20, 2), 3, 12), ((8,), 10, 10), ((20,), 22, dc)],
            )
            self.assertFalse(engine.profile.held)
            self.assertEqual(engine.players["same"].character.sheet.temp_hp, 14)
            self.assertEqual(engine.players["same"].character.sheet.slots["1"], 1)
            self.assertIn("lost concentration", project(journal(engine), "same", engine.root.actor_id, False).message)
            with self.assertRaises(Denied):
                project(journal(engine), "friend", 4, False)
            self.assertNotIn("concentration", party(journal(engine), engine.scene))

    async def test_shield_resume_concentration_and_zero_cleanup(self):
        for amount, faces, hp, kept in ((1, [2, 15], 9, True), (1, [2, 0], 9, False), (14, [2], 0, False)):
            scene = fixture(event("fire", 1, amount=amount), aware=True, shield=True)
            ready = await run(scene, ARC)
            with patch(DICE, side_effect=[15, 12]):
                pending = resume(await run(ready.scene, players=tuple(ready.players.values())))
            self.assertEqual(pending.scene.turns.current, 0)
            self.assertFalse(pending.scene.turns.events)
            self.assertEqual(pending.choice(), "shield")
            with patch(DICE, side_effect=faces):
                choose(pending, "decline")
                await pending.advance()
            final = resume(pending)
            self.assertEqual(final.players["same"].character.hp, hp)
            self.assertEqual(bool(final.profile.held), kept)
            self.assertEqual(len(final.progress.expired), 1)
            self.assertEqual(final.scene.turns.current, 1)

    async def test_death_faces_stability_and_revive(self):
        for edition in ("2014", "2024"):
            scene = fixture(event("focus", 1, "friend", number=2), edition=edition)
            for face, successes, fails, expected in (
                (1, 0, 0, (0, 0, 2)),
                (1, 0, 1, (0, 0, 3)),
                (7, 0, 2, (0, 0, 3)),
                (8, 0, 0, (0, 1, 0)),
                (10, 2, 1, (0, 3, 0)),
                (20, 2, 2, (1, 0, 0)),
            ):
                with patch(DICE, side_effect=[face - 1]):
                    engine = resume(await run(scene, players=injured(scene, successes=successes, fails=fails)))
                pc = engine.players["friend"].character
                self.assertEqual((pc.hp, pc.sheet.successes, pc.sheet.fails), expected)
                self.assertEqual(engine.rolls[0].faces, (face,))
                self.assertIn("Death roll", project(journal(engine), "friend", 4, False).message)
                self.assertNotIn("Death roll", project(journal(engine), "same", engine.root.actor_id, False).message)
                self.assertNotIn("roll", party(journal(engine), engine.scene))
                if not pc.hp:
                    self.assertIs(await run(engine.scene, LEAVE, tuple(engine.players.values())), Block.PREREQUISITE)
                    with patch(DICE, side_effect=[]):
                        after = await run(engine.scene, players=tuple(engine.players.values()))
                    self.assertEqual(after.scene.turns.current, 0)

    async def test_stable_damage_massive_death_and_healing(self):
        for kind, amount, hp, successes, fails, draws, expected in (
            ("buffer", 5, 0, 3, 0, [], (0, 3, 0)),
            ("fire", 2, 0, 3, 0, [9], (0, 1, 1)),
            ("fire", 18, 0, 0, 0, [], (0, 0, 3)),
            ("fire", 19, 1, 0, 0, [], (0, 0, 3)),
            ("heal", 4, 0, 3, 0, [], (4, 0, 0)),
            ("heal", 4, 0, 1, 2, [], (4, 0, 0)),
            ("heal", 4, 0, 0, 3, [], (0, 0, 3)),
            ("heal", 10, 15, 0, 0, [], (18, 0, 0)),
        ):
            scene = fixture(event(kind, 1, "friend", "start", amount=amount))
            with patch(DICE, side_effect=draws):
                engine = await run(scene, players=injured(scene, hp, successes=successes, fails=fails))
            pc = engine.players["friend"].character
            self.assertEqual((pc.hp, pc.sheet.successes, pc.sheet.fails), expected)
        stage = Detached(injured(scene)[1])
        stage.take_damage(2, "piercing", True, scene.turns)
        self.assertEqual(stage.character().sheet.fails, 2)

    async def test_conditions_attack_counter_and_reaction(self):
        scene = fixture(event("incapacitated", 1), aware=True, shield=True)
        self.assertIs(await run(scene, LEAVE), Block.PREREQUISITE)
        self.assertIs(await run(scene, ARC), Block.PREREQUISITE)
        with patch(DICE, side_effect=[12]):
            self.assertEqual((await run(scene)).choice(), "shield")  # expired before NPC
        raw = fixture(event("poisoned", 1), event("immune", 2, "friend", element="lightning")).dict()
        raw["grid"]["pieces"][1]["cell"] = (1, 9)
        raw["grid"]["pieces"][2]["cell"] = (4, 6)
        raw["others"][0]["facts"]["prepared"] = ("shield",)
        scene = Encounter.parse_obj(raw)
        players = roster(scene)
        root = prepare(players[0], scene, LANCE, 500, partner=players[1].character)
        for faces in ([19, 0], [19, 12]):
            engine = Coordinator(scene, players, root)
            with patch(DICE, side_effect=faces):
                engine.start()
                await engine.advance()
            self.assertEqual(engine.players["same"].character.sheet.counters[0].value, 0)
            if not faces[1]:
                self.assertEqual(engine.outcome, "miss")
            else:
                entry = journal(engine)
                fresh = Coordinator(engine.scene, tuple(engine.players.values()), root)
                fresh.restore(entry)
                choose(fresh, "decline")
                with patch(DICE, side_effect=[7]):
                    await fresh.advance()
                self.assertEqual(fresh.impacts[0].damage, 0)
                self.assertEqual(fresh.costs, engine.costs)
                self.assertEqual(fresh.rolls[0], engine.rolls[0])

    async def test_hidden_effect_and_incapacitated_responder(self):
        scene = fixture(
            event("fire", 1, "friend", "start", amount=15),
            event("incapacitated", 2, number=2),
            aware=True,
            shield=True,
        )
        raw = scene.dict()
        raw["turns"]["order"][1]["visible"] = False
        with patch(DICE, side_effect=[12, 0, 19]):
            engine = resume(await run(Encounter.parse_obj(raw)))
        entry = journal(engine)
        self.assertFalse(entry.waiting)
        self.assertFalse(engine.scene.turns.reacted)
        self.assertEqual(engine.players["friend"].character.hp, 1)
        self.assertIn("Death roll", project(entry, "friend", 4, False).message)
        self.assertNotIn("Death roll", project(entry, "same", entry.root.actor_id, False).message)
        self.assertNotIn("conscious", party(entry, engine.scene))
        self.assertIsNone(party(entry, engine.scene.copy(update={"public_result": False})))

    async def test_no_save_for_immune_damage_or_passed_hazard(self):
        scene = fixture(event("hazard", 1, amount=5), event("fire", 2, amount=5), event("immune", 3, element="fire"))
        ready = await run(scene, ARC)
        with patch(DICE, side_effect=[15]):
            engine = resume(await run(ready.scene, players=tuple(ready.players.values())))
        self.assertEqual([r.roll.roll_id for r in engine.rolls], ["perception"])
        self.assertTrue(engine.profile.held)
        self.assertEqual(engine.players["same"].character.hp, 15)

    def test_unsupported_phase_or_untrusted_state(self):
        for item in (
            event("script", 1),
            event("fire", 2, amount=True),
            event("heal", 3, amount=201),
            event("fire", 4, boundary="post_hit", amount=3),
            event("resist", 5, element="unknown"),
            event("fire", 6, "foreign", amount=1),
            event("hazard", 7, amount=5, dc=1),
        ):
            with self.assertRaises(ValidationError):
                fixture(item)
        with self.assertRaises(ValidationError):
            fixture(event("fire", 1, amount=1), event("heal", 1, amount=1))


class DeliveryTests(IsolatedAsyncioTestCase):
    def test_length_edges_and_lossless_results(self):
        from types import SimpleNamespace
        from ai_dm.commands import _private_pages, _party_pages
        from ai_dm.reactions import Ticket

        prompt = "Choose Shield?"
        for size in (1999, 2000, 2001):
            detail = "x" * (size - len(prompt) - 1)
            ticket = Ticket.construct(summary=prompt, history=(detail,))
            pages = _private_pages(ticket)
            self.assertEqual(" ".join(pages), ticket.message)
            self.assertEqual(len(pages), 1 + int(size > 2000))
            if size > 2000:
                self.assertEqual(pages[0], prompt)
            view = SimpleNamespace(description=lambda: detail)
            public = _party_pages("A goblin hits.", view)
            self.assertEqual(len(public), 1 + int(size > 2000))
            self.assertEqual(" ".join(public), "A goblin hits. " + detail)
        self.assertEqual(_party_pages("A. " * 666 + "B. C.", None), ["A. " * 666 + "B.", "C."])

    async def test_public_rechecks_before_final_map_and_marks_partial_sends_uncertain(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from ai_dm.commands import decision_reply
        from ai_dm.reactions import Ticket
        from tests.selfhost.persistence import PLAYER, synthetic_interaction

        message = "A goblin moves. " * 110 + "A goblin misses."
        legend = "L" * 300
        board = SimpleNamespace(description=lambda: legend)
        for mode in ("sent", "stale", "failure", "private_failure"):
            inter = synthetic_interaction(SimpleNamespace(bot=None), PLAYER, 201, fail=mode == "private_failure")
            ticket = Ticket.construct(summary="Private", history=(), movement=True)
            decisions = SimpleNamespace(
                dispatch=AsyncMock(side_effect=[True, "claim", board, message, None if mode == "stale" else message]),
                finish=AsyncMock(),
            )
            service = SimpleNamespace(gameplay=SimpleNamespace(decisions=decisions))
            if mode == "failure":
                inter.channel.send.side_effect = [None, TimeoutError()]
            with patch("ai_dm.map_delivery.attachment", return_value={"file": "map"}):
                await decision_reply(inter, service, PLAYER, 201, ticket)
            calls = inter.channel.send.await_args_list
            if mode == "private_failure":
                decisions.finish.assert_not_awaited()
                self.assertFalse(calls)
                continue
            decisions.finish.assert_awaited_once_with("claim", mode == "sent")
            self.assertEqual(calls[0].args, (message,))
            self.assertNotIn("file", calls[0].kwargs)
            if mode == "stale":
                self.assertEqual(len(calls), 1)
            else:
                self.assertEqual(calls[1].args, (legend,))
                self.assertEqual(calls[1].kwargs["file"], "map")

    async def test_attack_consequence_precedes_incoming_tick(self):
        for edition in ("2014", "2024"):
            scene = fixture(event("fire", 1, "friend", "start", amount=15), edition=edition, aware=True)
            players = list(roster(scene))
            players[0] = players[0].copy(update={"character": players[0].character.copy(update={"hp": 1})})
            with patch(DICE, side_effect=[14, 1, 19]):
                engine = resume(await run(scene, players=tuple(players)))
            self.assertEqual(
                party(journal(engine), engine.scene),
                "A party member ends their turn. A goblin's attack hits. A party member falls unconscious."
                " A party member falls unconscious. A party member regains consciousness.",
            )
