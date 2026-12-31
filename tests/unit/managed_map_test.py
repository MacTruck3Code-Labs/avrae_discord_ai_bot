"""T37. Only the explicitly shared chart survives projection."""

from io import BytesIO
from unittest import TestCase
from unittest.mock import call, patch

from PIL import Image

from ai_dm.combat import Encounter
from ai_dm.map_png import render
from ai_dm.party_map import project
from ai_dm.spatial import Board
from tests.unit.managed_spatial_test import DESK, arena


def mapped(**changes):
    scene = arena(DESK).dict()
    scene["party_map"] = {
        "version": "party-v1",
        "origin": (1, 5),
        "rows": [" ........ ", "....D.....", "          "],
        "markers": [dict(actor="pc", label="Attacker"), dict(actor="center", label="Goblin")],
        **changes,
    }
    return Encounter(**scene)


class MapTests(TestCase):
    def test_allowlist_and_mechanical_agreement(self):
        original = mapped()
        before = original.dict()
        view = project(original)
        self.assertEqual(view.origin, (1, 5))
        self.assertEqual(
            list(view.legend()), [("A", "Attacker", (2, 6)), ("B", "Goblin", (6, 6)), ("D", "Overturned desk", None)]
        )
        self.assertEqual(set(view.dict()), {"origin", "rows", "tokens"})
        self.assertNotIn("center", view.json())
        self.assertIn("Dark squares are unmapped", view.description())
        self.assertEqual(original.dict(), before)
        self.assertEqual(project(mapped(markers=[])).tokens, ())
        self.assertEqual(project(mapped(rows=["    D     "], origin=(1, 6))).tokens, ())
        self.assertIsNone(project(arena(DESK)))
        for chart in (
            dict(version="unknown"),
            dict(rows=[". ", "."]),
            dict(rows=["   "]),
            dict(origin=(60, 60)),
            dict(rows=["." * 11]),
            dict(rows=["!" * 3]),
            dict(markers=[dict(actor="pc", label="HP")]),
        ):
            scene = mapped(**chart)
            self.assertIsNotNone(scene.board())
            self.assertIsNone(project(scene))
        self.assertIsNone(project(mapped(rows=[".........."], origin=(1, 6))))
        self.assertIsNone(project(mapped(rows=["#"])))

    def test_unseen_actor_and_terrain_have_no_output_channel(self):
        original = mapped()
        data = original.dict()
        data["grid"]["pieces"][2]["cell"] = (3, 7)
        data["grid"]["terrain"] += (dict(cell=(4, 7), kind="wall"),)
        data["targets"][1].update(hp=1, ac=79, effects=("private",))
        a, b = project(original), project(Encounter(**data))
        self.assertEqual((a, a.description(), list(a.legend())), (b, b.description(), list(b.legend())))
        self.assertEqual(render(a), render(b))
        with Image.open(BytesIO(render(a))) as png:
            self.assertEqual((png.format, png.width, png.info), ("PNG", 1080, {}))
            png.verify()

    def test_disclosure_is_positive_and_per_piece(self):
        for flag in (None, False):
            data = mapped().dict()
            data["public_result"] = flag
            self.assertIsNone(project(Encounter(**data)))
            data["public_result"] = True
            data["facts"]["subjects"][0]["visible"] = flag
            self.assertEqual([t.label for t in project(Encounter(**data)).tokens], ["Attacker"])
            data["turns"]["order"][0]["visible"] = flag
            self.assertFalse(project(Encounter(**data)).tokens)
        data = mapped().dict()
        data["grid"]["terrain"] += (dict(cell=(3, 6), kind="smoke"),)
        data["party_map"]["rows"] = ("..~.D.....",)
        data["party_map"]["origin"] = (1, 6)
        self.assertNotIn("Goblin", project(Encounter(**data)).description())

    def test_masked_corner_is_not_a_sight_oracle(self):
        # From (2, 6) to (3, 5), even contact with one masked corner must exclude the target.
        data = mapped().dict()
        data["grid"]["pieces"][1]["cell"] = (3, 5)
        self.assertIn("Goblin (3, 5)", project(Encounter(**data)).description())
        data["party_map"]["rows"] = (" ........ ", ".. .D.....", "          ")
        outputs = []
        for kind in ("rough", "wall", "smoke"):
            terrain = (*data["grid"]["terrain"], dict(cell=(3, 6), kind=kind))
            scene = Encounter(**{**data, "grid": {**data["grid"], "terrain": terrain}})
            board = scene.board()
            with patch.object(Board, "line", wraps=board.line) as line:
                view = project(scene)
                self.assertNotIn(call((2, 6), (3, 5)), line.call_args_list)
            self.assertEqual([t.label for t in view.tokens], ["Attacker"])
            outputs.append((view.description(), list(view.legend()), render(view)))
        self.assertEqual(outputs, [outputs[0]] * 3)

    def test_unverified_observer_cannot_supply_sight(self):
        for flag in (False, None):
            data = mapped().dict()
            data["turns"]["order"][0]["visible"] = flag
            with patch.object(Board, "line", side_effect=AssertionError):
                view = project(Encounter(**data))
            self.assertEqual(view.tokens, ())
            self.assertIn("Overturned desk (5, 6)", view.description())
        # A known NPC and complete geometry alone do not authorize an observer.
        with patch.object(Board, "line", side_effect=AssertionError):
            self.assertFalse(project(mapped(markers=[dict(actor="center", label="Goblin")])).tokens)
            self.assertFalse(project(mapped(rows=[". ..D....."], origin=(1, 6))).tokens)

    def test_charted_sight_still_requires_the_engine(self):
        for kind, symbol in (("wall", "#"), ("smoke", "~"), ("rough", "^")):
            data = mapped(rows=[f"..{symbol}.D....."], origin=(1, 6)).dict()
            data["grid"]["terrain"] += (dict(cell=(3, 6), kind=kind),)
            view = project(Encounter(**data))
            self.assertEqual("Goblin" in view.description(), kind == "rough")
            self.assertIn("Attacker (2, 6)", view.description())

    def test_published_terrain_key_and_alt(self):
        scene = mapped(rows=["DLH#=~^"], origin=(0, 0)).dict()
        scene["grid"]["terrain"] += tuple(
            dict(cell=(x, 0), kind=kind)
            for x, kind in enumerate(("low", "low", "high", "wall", "glass", "smoke", "rough"))
        )
        view = project(Encounter(**scene))
        for name in ("Overturned desk", "Low obstacle", "High obstacle", "Wall", "Glass", "Smoke", "Rough ground"):
            self.assertIn(name, view.description())
        self.assertLess(len(view.description()), 1024)
        self.assertLess(len(render(view)), 1_000_000)
