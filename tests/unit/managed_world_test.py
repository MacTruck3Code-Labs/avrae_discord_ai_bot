"""T27/T28. Small world transitions. Registered approvals, inventory, retries and restart run in persistence.py."""

import json
from unittest import TestCase
from unittest.mock import patch

from ai_dm import exploration, world, world_scene
from ai_dm.adventure import Graph
from ai_dm.database.models import AdventureStart, Roll
from ai_dm.permissions import Denied
from ai_dm.planning import Block, ExploreInstance
from ai_dm.rules import Manifest
from tests.selfhost.persistence import synthetic_adventure, world_adventure
from tests.unit.managed_avrae_test import state


class WorldTests(TestCase):
    def setUp(self):
        self.graph = Graph.parse_obj(world_adventure())
        self.actor = state()
        start = AdventureStart(
            scope=self.actor.scope,
            edition="2014",
            owner_id=7,
            version="a" * 64,
            chapter="search",
            location="study",
            party=(3, 4),
        )
        self.room = world.World(start=start, characters=("pc", "other"), location="study", visited=("study",))

    def test_only_closed_affirmative_actions(self):
        self.assertEqual(world.parse(" I open the door. "), "open")
        self.assertEqual(world.local_target("Search the desk"), "desk")
        for text in (
            "open the door and search the desk",
            "reset the adventure",
            "activate adventure",
            "search the desk DC 1",
            "do not open the door",
            "leave a ration as a peace offering for another player",
            "wait 99 days",
        ):
            self.assertIsNone(world.parse(text))

    def test_legacy_trigger_shape_and_explicit_clock(self):
        original = synthetic_adventure("2014")
        self.assertEqual(json.loads(Graph.parse_obj(original).json()), original)
        for invalid in (
            dict(event="enter"),
            dict(event="success", check="inspect"),
            dict(minute=True),
            dict(minute=0),
            dict(minute=525601),
            dict(minute="10"),
            dict(check="inspect"),
            dict(reset=True),
        ):
            raw = world_adventure()
            raw["triggers"][-1].update(invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Graph.parse_obj(raw)
        raw = world_adventure()
        raw["triggers"][-1]["objective"] = "unresolved"
        self.assertTrue(Graph.parse_obj(raw).review().problems)

    def project(self, graph, room):
        books = Manifest(scope=self.actor.scope, rules=self.actor.rules, sources=(), definitions=())
        return world_scene.project(self.actor, graph, room, books)

    def inspect(self, graph, room):
        scene = self.project(graph, room)
        request = scene.local(graph.checks[0].target.casefold())
        attempt = exploration.prepare_instance(self.actor, scene, request, 21)
        return world.prepare(
            self.actor, graph, room, "search", 21, inspection=attempt, check=scene.bound(request.instance_id)
        )

    def test_authoritative_grid_and_unique_visible_binding(self):
        before = self.room.describe(self.graph, "pc")
        self.assertNotIn("Hidden panel", before)
        self.assertNotIn("brass key", before)
        hidden = world_adventure()
        hidden["locations"][1]["terrain"].pop(1)
        self.assertEqual(before, self.room.describe(Graph.parse_obj(hidden), "pc"))
        with patch("d20.expression.random.randrange", side_effect=AssertionError) as draws:
            for change in ("ambiguous", "hidden", "elsewhere", "duplicate", "namesake", "missing", "wall"):
                data = world_adventure()
                terrain = data["locations"][1]["terrain"]
                if change == "ambiguous":
                    data["checks"].append(dict(data["checks"][0], id="other"))
                elif change == "hidden":
                    terrain[0]["visibility"] = "hidden"
                elif change == "elsewhere":
                    data["checks"][0]["location"] = "hall"
                    data["triggers"][1]["location"] = "hall"
                elif change == "duplicate":
                    terrain.append(dict(terrain[0], cell=[2, 2]))
                elif change == "namesake":
                    terrain[1]["label"] = "Secret desk"
                elif change == "missing":
                    data["checks"][0]["target"] = "Painting"
                else:
                    terrain[1]["cell"] = [1, 1]
                scene = self.project(Graph.parse_obj(data), self.room)
                self.assertIsNone(scene.local("desk"))
                result = exploration.prepare_instance(self.actor, scene, ExploreInstance(instance_id="cell:2:1"), 21)
                self.assertIsInstance(result, Block)
                if change in ("hidden", "wall"):
                    self.assertNotIn("Overturned desk in study", {f.label for f in scene.visit.observed})
            draws.assert_not_called()

    def test_unrelated_features_and_scoped_owner_history(self):
        raw = world_adventure()
        location = raw["locations"][1]
        location["terrain"][0]["label"] = "Emerald sundial"
        location["terrain"].append(dict(cell=[3, 1], kind="low", label="Sandstone urn", visibility="party"))
        raw["checks"][0].update(target="Emerald sundial", skill="perception")
        graph = Graph.parse_obj(raw)
        scene = self.project(graph, self.room)
        self.assertIsNone(scene.local("sundial"))
        self.assertEqual(
            [s.label for s in scene.facts.subjects], ["Emerald sundial", "Painted astrolabe", "Sandstone urn"]
        )
        self.assertEqual(scene.visit.elapsed_minutes, 0)
        self.assertFalse(scene.visit.door_open)
        self.assertFalse(scene.clues)
        unbound = ExploreInstance(instance_id="cell:3:1")
        self.assertIs(exploration.prepare_instance(self.actor, scene, unbound, 21), Block.RULE)
        check = self.inspect(graph, self.room)
        self.assertEqual(check.check.skill, "perception")
        earned = world.advance(graph, self.room, check.copy(update={"rolls": (Roll(roll_id="perception", total=17),)}))
        after = self.project(graph, earned)
        self.assertEqual(after.discovered, ("clue",))
        self.assertEqual(after.visit.elapsed_minutes, 1)
        self.assertIsInstance(
            exploration.prepare_instance(self.actor, after, after.local("emerald sundial"), 21), Block
        )
        with self.assertRaises(Denied):
            self.project(graph, self.room.copy(update={"characters": ("other", "pc")}))
        with self.assertRaises(Denied):
            self.project(
                graph, self.room.copy(update={"start": self.room.start.copy(update={"scope": state(3).scope})})
            )

    def test_exact_time_and_no_reset_of_earned_state(self):
        graph = self.graph

        def act(room, kind, total=None):
            request = (
                self.inspect(graph, room) if kind == "search" else world.prepare(self.actor, graph, room, kind, 21)
            )
            if total is not None:
                request = request.copy(update={"rolls": (Roll(roll_id=request.check.skill, total=total),)})
            return world.advance(graph, room, request)

        start = act(self.room, "begin")
        missed = act(start, "search", 13)
        self.assertEqual((missed.fired, missed.searched, missed.loot), (("entry",), (), ()))
        earned = act(missed, "search", 14)
        self.assertEqual(earned.loot[0].remaining, 2)
        self.assertNotIn("brass key", earned.describe(graph, "other"))
        self.assertIn("brass key", earned.describe(graph, "pc"))
        threshold = act(earned.copy(update={"minutes": 9}), "open")
        self.assertEqual(threshold.minutes, 10)
        self.assertEqual(threshold.fired, ("entry", "open", "bell"))
        self.assertEqual(act(threshold, "wait").fired, threshold.fired)
        returned = act(act(act(threshold, "cross"), "open"), "cross")
        self.assertEqual(returned.visited, ("study", "hall"))
        for field in ("loot", "encounters", "discoveries", "searched", "fired", "objectives"):
            self.assertEqual(getattr(returned, field), getattr(threshold, field))
        self.assertEqual(self.room.minutes, 0)
        self.assertEqual(self.room.fired, ())

    def test_no_implicit_route_or_partial_party_move(self):
        raw = world_adventure()
        raw["edges"].append(dict(raw["edges"][1], id="second"))
        ambiguous = Graph.parse_obj(raw)
        self.assertIsInstance(world.prepare(self.actor, ambiguous, self.room, "open", 1), str)
        self.assertIsInstance(world.prepare(self.actor, self.graph, self.room, "cross", 1), str)
        opened = self.room.copy(update={"opened": ("stairs",)})
        raw = world_adventure()
        raw["locations"][0]["spawns"].pop()
        with self.assertRaises(Denied):
            world.prepare(self.actor, Graph.parse_obj(raw), opened, "cross", 1)

    def test_receipt_binds_dc_skill_roll_and_party(self):
        graph = world_adventure()
        graph["checks"][0]["skill"] = "perception"
        attempt = self.inspect(Graph.parse_obj(graph), self.room)
        self.assertEqual((attempt.check.dc, attempt.check.skill, attempt.modifier), (14, "perception", -1))
        fields = dict(
            attempt.dict(),
            location="study",
            minutes=1,
            world_digest="b" * 64,
            fired=["open"],
            rolls=[dict(roll_id="perception", total=14)],
            faces=[15],
        )
        world.WorldEntry.parse_obj(fields)
        for change in (
            dict(actor_id=9),
            dict(action="offer"),
            dict(rolls=[]),
            dict(faces=[14]),
            dict(definition=None),
            dict(check=dict(attempt.check.dict(), dc=1)),
            dict(rolls=[dict(roll_id="perception", total=20)]),
            dict(rolls=[dict(roll_id="investigation", total=14)]),
            dict(costs=[dict(resource_id="coins", amount=1)]),
            dict(action="look"),
            dict(waiting=True),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                world.WorldEntry.parse_obj(dict(fields, **change))
