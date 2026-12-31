"""T13/T19 initiative, paid actions and typed passive expirations with the pinned adapter."""

from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.combat import Encounter, prepare, prepare_turn
from ai_dm.database.models import Phase
from ai_dm.initiative import Turns, end_turn, spend
from ai_dm.integrations import avrae
from ai_dm.intent import EndTurn, local_combat, local_turn
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from tests.unit.managed_combat_test import ATTACK, CAST, encounter, player


class InitiativeTests(TestCase):
    def setUp(self):
        self.pc = player()
        self.group = (self.pc, self.other(4, "ally"), self.other(5, "rear"))
        self.turns = Turns(
            scope=self.pc.scope,
            rules=self.pc.rules,
            encounter_id="encounter",
            order=[
                dict(
                    character_id=s.character.character_id,
                    owner_id=s.character.owner_id,
                    speed=25 + i * 5,
                    initiative=15,
                    visible=True,
                    drills=True,
                )
                for i, s in enumerate(self.group)
            ],
            round_num=1,
            current=0,
            action=True,
            bonus=True,
            movement=25,
            reacted=(),
            events=[
                dict(event_id="last", character_id="pc", round_num=1, priority=4, boundary="end", kind="marker"),
                dict(event_id="first", character_id="pc", round_num=1, priority=1, boundary="end", kind="extra_lance"),
                dict(event_id="next", character_id="ally", round_num=1, priority=0, boundary="start", kind="marker"),
                dict(event_id="wrap", character_id="rear", round_num=1, priority=0, boundary="end", kind="marker"),
            ],
        )

    def other(self, owner, key):
        pc = self.pc.character.copy(update={"owner_id": owner, "character_id": key})
        return self.pc.copy(update={"character": pc})

    def test_turn_reset_at_owner_start_only_and_avrae_expiry(self):
        turns = self.turns
        ally, rear = self.group[1:]
        for kind in ("signal", "spark_lance", "footwork", "end_turn"):
            self.assertIs(spend(ally, turns, kind), Block.TIMING)
        self.assertIs(end_turn(ally, turns, self.group), Block.TIMING)
        self.assertIs(spend(rear, turns, "brace"), Block.TIMING)
        for kind, amount in (("spark_lance", 1), ("signal", 1), ("footwork", 10), ("footwork", 10)):
            turns, cost = spend(self.pc, turns, kind)
            self.assertEqual(cost.amount, amount)
        for kind in ("signal", "fireball", "footwork", "brace"):
            self.assertIs(spend(self.pc, turns, kind), Block.TIMING)
        for other in (ally, rear):
            turns, cost = spend(other, turns, "brace")
            self.assertEqual(cost.resource_id, "reaction")
            self.assertIs(spend(other, turns, "brace"), Block.TIMING)
        with patch.object(avrae.Combat, "commit", side_effect=AssertionError), patch.object(
            avrae.Character, "from_bot_and_ids_sync", side_effect=AssertionError
        ), patch.object(avrae.Combat, "advance_turn", autospec=True, side_effect=avrae.Combat.advance_turn) as advance:
            turns, expired = end_turn(self.pc, turns, self.group)
            self.assertEqual([e.event_id for e in expired], ["first", "last", "next"])
            self.assertEqual((turns.round_num, turns.current, turns.movement, turns.reacted), (1, 1, 30, ("rear",)))
            self.assertTrue(turns.action and turns.bonus)
            turns, _ = spend(ally, turns, "signal")
            self.assertIs(spend(rear, turns, "brace"), Block.TIMING)
            turns, _ = spend(self.pc, turns, "brace")
            turns, _ = end_turn(ally, turns, self.group)
            self.assertEqual(turns.reacted, ("pc",))
            turns, _ = spend(rear, turns, "signal")
            turns, _ = spend(ally, turns, "brace")
            turns, expired = end_turn(rear, turns, self.group)
            self.assertEqual([e.event_id for e in expired], ["wrap"])
            self.assertEqual((turns.round_num, turns.current, turns.movement, turns.reacted), (2, 0, 25, ("ally",)))
            self.assertIs(spend(self.pc, turns, "extra_lance"), Block.TIMING)
            self.assertEqual(advance.call_count, 3)

    def test_extra_lance_is_explicit_single_use_and_never_a_spell(self):
        turns = self.turns.replace(order=self.turns.order[:1], events=self.turns.events[:2], action=False)
        fixture = encounter(action_available=False)
        scene = Encounter(
            **{**fixture.dict(), "facts": fixture.facts.copy(update={"turn": "initiative"}), "turns": turns}
        )
        extra = local_combat("Attack the goblin with Spark Lance using my extra action")
        for request in (ATTACK, CAST):
            self.assertIs(prepare(self.pc, scene, request, 1), Block.TIMING)
        self.assertIs(prepare(self.pc, encounter(), extra, 1), Block.TIMING)
        attempt = prepare(self.pc, scene, extra, 1)
        self.assertEqual([c.resource_id for c in attempt.costs], ["first", "counter:Spark"])
        turns, _ = spend(self.pc, turns, extra.kind)
        self.assertIs(spend(self.pc, turns, extra.kind), Block.TIMING)
        turns, _ = end_turn(self.pc, turns, (self.pc,))
        self.assertEqual((turns.round_num, turns.current, turns.action), (2, 0, True))

    def test_private_signal_is_not_a_public_trigger_and_visibility_can_be_revoked(self):
        fixture = encounter(action_available=False)
        turns = self.turns.replace(order=self.turns.order[:1], events=())
        scene = Encounter(
            **{**fixture.dict(), "facts": fixture.facts.copy(update={"turn": "initiative"}), "turns": turns}
        )
        signal = local_turn("I give the signal.")
        visible, changed = prepare_turn(self.pc, scene, signal, 5, ())
        self.assertTrue(changed.signal_visible)
        self.assertIsNotNone(visible.observable(scene))
        for policy in (None, False):
            private = scene.copy(update={"public_result": policy})
            entry, changed = prepare_turn(self.pc, private, signal, 6, ())
            self.assertFalse(changed.signal_visible or changed.bonus)
            self.assertIsNone(entry.observable(scene))
            self.assertIsNone(visible.observable(private))
        hidden = turns.replace(order=[turns.active.copy(update={"visible": None})])
        self.assertIsNone(visible.observable(scene.copy(update={"turns": hidden})))
        with self.assertRaises(ValidationError):
            Encounter.parse_obj(scene.dict(exclude={"turns"}))
        with self.assertRaises(ValidationError):
            Encounter.parse_obj({**scene.dict(), "turns": turns.replace(encounter_id="wrong")})

    def test_invalid_timing_scope_roster_or_authority(self):
        events = self.turns.events
        for changes in (
            dict(round_num=2),
            dict(current=3),
            dict(movement=26),
            dict(action=1),
            dict(reacted=("other",)),
            dict(rules={"edition": "2024", "release_id": "fixture"}),
            dict(order=self.turns.order * 2),
            dict(events=[events[0], events[1].copy(update={"priority": 4})]),
            dict(events=[events[0].copy(update={"boundary": "start"})]),
        ):
            with self.assertRaises(ValidationError):
                self.turns.replace(**changes)
        for change in (
            dict(scope=self.pc.scope.copy(update={"channel_id": 9})),
            dict(pending=Phase(action_id="pending", phase_id="decision")),
        ):
            with self.assertRaises(Denied):
                spend(self.pc.copy(update=change), self.turns, "signal")
        with self.assertRaises(Denied):
            spend(self.other(44, "pc"), self.turns, "signal")
        with self.assertRaises(avrae.Unsupported):
            end_turn(self.pc, self.turns, (self.pc, self.group[2], self.group[1]))
        down = self.group[1].copy(update={"character": self.group[1].character.copy(update={"hp": 0})})
        self.assertIs(end_turn(self.pc, self.turns, (self.pc, down, self.group[2])), Block.EFFECT)

    def test_end_turn_requires_complete_local_consent(self):
        self.assertEqual(local_turn("I end my turn."), EndTurn(kind="end_turn"))
        for text in ("Can I end my turn?", "don't end my turn", "end turn -force", "end my turn and attack"):
            self.assertIsNone(local_turn(text))
        with self.assertRaises(ValidationError):
            EndTurn(kind="end_turn", character_id="other")
