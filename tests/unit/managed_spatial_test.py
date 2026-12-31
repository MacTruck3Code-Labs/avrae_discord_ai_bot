"""T13, T15 (detection), G03 and G05. Original synthetic ground encounters."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.combat import CombatEntry, Encounter, TurnEntry, prepare, prepare_turn
from ai_dm.initiative import Turns
from ai_dm.integrations.avrae import Detached
from ai_dm.intent import Move, local_move
from ai_dm.planning import Block
from ai_dm.spatial import Grid, Opportunity, crossed, distance
from tests.unit.managed_combat_test import ATTACK, CAST, SPELL, encounter, player

DESK = ((5, 6), "low")
FLANK = local_move("I move 15 feet northeast.")


def arena(*terrain, start=(2, 6), center=(6, 6), reach=5, reaction=True, straight=False):
    pc = player()
    scene = encounter(distance=None, action_available=False).dict()
    scene["facts"]["turn"] = "initiative"
    if straight:
        scene["facts"]["manifest"]["definitions"][0].update(
            layer="house", approval_id="direct", resolution=dict(SPELL, effect_id="straight-burst-v1")
        )
    for npc in scene["targets"]:
        npc.update(from_center=None, ac=14)
    turns = Turns(
        scope=pc.scope,
        rules=pc.rules,
        encounter_id="encounter",
        round_num=1,
        current=0,
        action=True,
        bonus=True,
        movement=20,
        reacted=(),
        events=(),
        order=[dict(owner_id=3, character_id="pc", speed=20, initiative=10, visible=True)],
    )
    pos = {"pc": start, "center": center, "boundary": (10, 6), "outside": (11, 6)}
    grid = Grid(
        version="ground-v1",
        width=40,
        height=16,
        complete=True,
        terrain=[dict(cell=cell, kind=kind) for cell, kind in terrain],
        pieces=[dict(actor=key, cell=cell) for key, cell in pos.items()],
        threats=[dict(npc=key, reach=reach, reaction=reaction) for key in pos if key != "pc"],
    )
    return Encounter(**{**scene, "turns": turns, "grid": grid, "clear_path": None, "area_complete": None})


class SpatialTests(IsolatedAsyncioTestCase):
    def test_geometry_and_sight(self):
        self.assertEqual(distance((0, 0), (2, 3)), 15)
        for x in range(6):
            for y in range(6):
                a, b = (2, 2), (x, y)
                self.assertEqual(set(crossed(a, b)), set(crossed(b, a)))
        for kind, sight, cover in (("wall", False, "total"), ("glass", True, "total"), ("smoke", False, "none")):
            scene = arena(((4, 6), kind))
            line = scene.board().line((2, 6), (6, 6))
            self.assertEqual((line.sight, line.cover), (sight, cover))
            self.assertIs(prepare(player(), scene, ATTACK, 10), Block.PREREQUISITE)
            self.assertIs(prepare(player(), scene, CAST, 10), Block.PREREQUISITE)
        self.assertEqual(arena().board().line((2, 6), (10, 6)).cover, "half")
        scene = arena(start=(0, 6), center=(12, 6))
        self.assertEqual(prepare(player(), scene, ATTACK, 1).geometry.aim.feet, 60)
        self.assertIs(prepare(player(), arena(start=(0, 6), center=(13, 6)), ATTACK, 1), Block.PREREQUISITE)
        self.assertIs(prepare(player(), arena(start=(0, 6), center=(31, 6)), CAST, 1), Block.PREREQUISITE)
        self.assertIs(prepare(player(), arena(start=(5, 6)), ATTACK, 1), Block.EFFECT)
        self.assertIs(prepare(player(), arena(), CAST, 1), Block.EFFECT)

    def test_movement(self):
        scene = arena(DESK, ((3, 5), "rough"))
        entry, turns = prepare_turn(player(), scene, FLANK, 10, ())
        self.assertEqual(entry.path, ((2, 6), (3, 5), (4, 4), (5, 3)))
        self.assertEqual((turns.movement, turns.action, turns.bonus, turns.reacted), (0, True, True, ()))
        self.assertEqual(entry.costs[0].amount, 20)
        with self.assertRaises(ValidationError):
            TurnEntry(**{**entry.dict(), "costs": []})
        for request in ("15 feet east", "5 feet north then 20 feet west", "15 feet west", "20 feet northeast"):
            self.assertIsInstance(prepare_turn(player(), scene, local_move("walk " + request), 10, ()), Block)
        for fixture in (arena(((2, 5), "wall")), arena(((3, 6), "low")), arena(center=(3, 5))):
            self.assertIs(prepare_turn(player(), fixture, FLANK, 10, ()), Block.PREREQUISITE)
        for phrase in (
            "Move? 5 feet north",
            "move/attack 5 feet north",
            "Move\tNOT 5 feet north",
            "I walk! 5 feet north",
            "move 0 feet north",
            "move 2 feet north",
            "move 5 feet north -ignore",
            "move to the flank",
            "move 5 feet east then attack",
            "move 5 feet east?",
            "don't move 5 feet east",
        ):
            self.assertNotIsInstance(local_move(phrase), Move)
        with self.assertRaises(ValidationError):
            Move(**FLANK.dict(), cost=0)

    async def test_grid_loss_suppresses_only_the_public_spatial_outcome(self):
        for request, rolls in ((ATTACK, [9]), (CAST, [1] * 8 + [7, 6])):
            scene = arena(DESK, start=(0, 6))
            with patch("d20.expression.random.randrange", side_effect=rolls):
                receipt = await Detached(player()).automate(prepare(player(), scene, request, 10))
            entry = CombatEntry.parse_obj(receipt.dict())
            self.assertIsNotNone(entry.observable(scene))
            for grid in (None, scene.grid.copy(update={"complete": False})):
                missing = scene.copy(update={"grid": grid})
                self.assertIsNone(entry.observable(missing))
                self.assertEqual(entry.summary(missing), entry.summary(scene))
        fixed = encounter()
        with patch("d20.expression.random.randrange", side_effect=[0]):
            legacy = await Detached(player()).automate(prepare(player(), fixed, ATTACK, 10))
        restored = CombatEntry.parse_obj(legacy.dict(exclude={"geometry"}))
        self.assertIsNotNone(restored.observable(fixed))
        self.assertIsNone(restored.observable(fixed.copy(update={"public_result": None})))

    def test_prior_movement_receipt_still_requires_grid(self):
        scene = arena(DESK)
        entry, _ = prepare_turn(player(), scene, FLANK, 10, ())
        prior = TurnEntry.parse_obj(entry.dict(exclude={"grid_bound"}))
        self.assertTrue(prior.spatial)
        self.assertIsNone(prior.observable(scene.copy(update={"grid": None})))

    def test_t15_pre_exit_only(self):
        scene = arena(start=(4, 6), reach=10)
        move = local_move("move 5 feet north, then 5 feet west")
        route = scene.board().route("pc", move, 10)
        self.assertEqual(route.triggers, (Opportunity("center", "pc", (4, 5), (3, 5), 5),))
        self.assertIs(prepare_turn(player(), scene, move, 1, ()), Block.INTERRUPT)
        self.assertEqual(scene.grid.locate("pc"), (4, 6))
        self.assertEqual(scene.turns.movement, 20)
        for fixture in (
            arena(start=(4, 6)),
            arena(start=(4, 6), reach=10, reaction=False),
            arena(((5, 6), "smoke"), start=(4, 6), reach=10),
        ):
            self.assertFalse(fixture.board().route("pc", move, 10).triggers)
        entering = local_move("move 5 feet east")
        self.assertFalse(arena(start=(4, 6)).board().route("pc", entering, 5).triggers)
        self.assertIs(prepare_turn(player(), scene, local_move("move 25 feet south"), 1, ()), Block.TIMING)

    def test_incomplete_geometry(self):
        for grid in (dict(complete=False), dict(threats=[]), dict(pieces=[])):
            scene = arena()
            fixture = scene.copy(update={"grid": Grid(**{**scene.grid.dict(), **grid})})
            for request in (ATTACK, CAST):
                self.assertIs(prepare(player(), fixture, request, 10), Block.GEOMETRY)
            self.assertIs(prepare_turn(player(), fixture, FLANK, 10, ()), Block.GEOMETRY)
        scene = arena()
        for change in (
            dict(terrain=[dict(cell=(2, 6), kind="wall")]),
            dict(pieces=scene.grid.pieces * 2),
            dict(version="unapproved"),
            dict(width=True),
        ):
            with self.assertRaises(ValidationError):
                Grid(**{**scene.grid.dict(), **change})
        with self.assertRaises(ValidationError):
            Encounter(**{**scene.dict(), "clear_path": True})

    async def test_cover_nonstacking_and_critical(self):
        for extra, face, expected, bonus in (
            ("low", 10, "hit", 2),
            ("high", 12, "miss", 5),
            ("high", 19, "critical", 5),
        ):
            scene = arena(DESK, ((4, 6), extra))
            attempt = prepare(player(), scene, ATTACK, 1)
            self.assertEqual(attempt.geometry.bonus(attempt.definition, 0), bonus)
            with patch("d20.expression.random.randrange", side_effect=[face, 1, 1]):
                entry = await Detached(player()).automate(attempt)
            self.assertEqual(entry.impacts[0].outcome, expected)
            self.assertEqual(entry.affected[0].ac, 14)
            with self.assertRaises(ValidationError):
                CombatEntry(**{**entry.dict(), "geometry": None})

    async def test_dex_cover_uses_blast_origin_and_specific_spread(self):
        for kind, straight, total in (("low", True, 10), ("high", True, 13), ("high", False, 8), ("wall", False, 8)):
            scene = arena(((8, 6), kind), start=(0, 6), straight=straight)
            attempt = prepare(player(), scene, CAST, 1)
            self.assertEqual([t.instance_id for t in attempt.affected], ["center", "boundary"])
            self.assertEqual(attempt.geometry.lines[1].feet, 20)
            with patch("d20.expression.random.randrange", side_effect=[2] * 8 + [5, 5]):
                entry = await Detached(player()).automate(attempt)
            self.assertEqual(entry.rolls[-1].total, total)
            self.assertEqual(entry.impacts[1].damage, 6 if straight else 12)
            self.assertEqual(entry.affected[1].dex_save, 2)
        sealed = arena(*[((8, y), "wall") for y in range(2, 11)], start=(0, 6))
        direct = arena(((8, 6), "glass"), start=(0, 6), straight=True)
        for fixture in (sealed, direct):
            self.assertEqual(len(prepare(player(), fixture, CAST, 1).affected), 1)
