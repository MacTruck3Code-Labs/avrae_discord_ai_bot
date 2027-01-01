"""T26/A01. Standalone shape and closure checks. Registered approval and restart live in the native probe."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from ai_dm.adventure import Graph
from ai_dm.database.adventures import parse
from ai_dm.database.models import AdventureStart, CampaignState
from ai_dm.extraction import normalize
from ai_dm.ingestion import LIMITS, adventure_graph, inspect_source
from ai_dm.permissions import Denied
from ai_dm.source_upload import declaration, read_attachment
from ai_dm.spatial import Board
from tests.selfhost.persistence import synthetic_adventure


def raw():
    return json.dumps(synthetic_adventure("2014")).encode()


class AdventureFormat(unittest.TestCase):
    def test_separate_edition_and_parser(self):
        metadata = declaration("stage 2014 adventure tower local-processing host-record")
        source = inspect_source(raw(), "adventure", edition=metadata.edition)
        self.assertEqual(source.pages, ())
        with self.assertRaises(ValueError):
            inspect_source(raw(), "json")
        with self.assertRaises(ValueError):
            inspect_source(raw(), "adventure", edition="2024")
        with self.assertRaises(ValueError):
            normalize(raw(), metadata, source.sha256, (), "a" * 64)
        for data in (
            b'{"pages":[{"page":1,"text":"Adventure: Tide"}]}',
            b"Adventure: Tide",
            b"%PDF-1.4",
            b"[" * 10000,
            raw() + b" " * LIMITS["adventure"],
            raw().replace(b'"version":', b'"version":"adventure-v1","version":'),
            raw().replace(b"adventure-v1", b"adventure-v2"),
            raw().replace(b'"study"', b'"Study"'),
            raw().replace(b'"dc": 14', b'"dc": true'),
            raw().replace(b'"dc": 14', b'"dc": 14.0'),
            raw().replace(b'"dc": 14', b'"dc": 31'),
            raw().replace(b'"dc": 14', b'"dc": 1234567'),
            raw().replace(b'"hp": 8', b'"hp": "8"'),
            raw().replace(b'"quantity": 2', b'"quantity": 0'),
            raw().replace(b'"enter"', b'"success"'),
            raw().replace(b'"text":', b'"action":"grant","text":'),
            raw().replace(b'"hidden"', b'"public"'),
            raw().replace(b'"Desk"', b'"https://example.invalid"'),
        ):
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                inspect_source(data, "adventure", edition="2014")
        for value in ([], [{"id": "one", "start": "hall"}] * 9, [[["id", "arrival"], ["start", "hall"]]]):
            with self.assertRaises(ValueError):
                Graph(**{**synthetic_adventure("2014"), "chapters": value})
        with self.assertRaises(ValueError):
            Graph(**{**synthetic_adventure("2014"), "secrets": synthetic_adventure("2014")["secrets"] * 65})

    def test_ground_v1_positions_and_inert_authored_data(self):
        graph = adventure_graph(raw(), "2014")
        report = graph.review()
        self.assertEqual(report.problems, ())
        self.assertIn("open.objective → find", report.links)
        self.assertEqual(graph.checks[0].dc, 14)
        self.assertEqual(graph.rewards[0].quantity, 2)
        room = graph.locations[1]
        self.assertEqual(room.terrain[1].visibility, "hidden")
        board = Board(room.grid(graph.encounters), set())
        self.assertEqual(board.line((0, 1), (4, 1)).cover, "half")
        with self.assertRaises(TypeError):
            graph.checks[0].dc = 13
        with self.assertRaises(TypeError):
            room.spawns[0] = (1, 1)

    def test_missing_ambiguous_and_mistyped_local_references(self):
        for group, field in (
            ("chapters", "start"),
            ("locations", "chapter"),
            ("edges", "source"),
            ("edges", "destination"),
            ("encounters", "trigger"),
            ("encounters", "creature"),
            ("checks", "location"),
            ("triggers", "objective"),
            ("triggers", "check"),
            ("triggers", "location"),
            ("secrets", "trigger"),
            ("rewards", "trigger"),
        ):
            for key, reason in (("absent", "missing"), ("door", "wrong type")):
                with self.subTest(group=group, field=field, key=key):
                    data = synthetic_adventure("2014")
                    data[group][-1][field] = key
                    problems = Graph(**data).review().problems
                    self.assertTrue(any(f".{field} → {key} · {reason}" in issue for issue in problems))
        for group, field, value, reason in (
            ("locations", "id", "hall", "ambiguous"),
            ("chapters", "start", "hall", "outside chapter"),
            ("checks", "location", "hall", "outside location"),
            ("locations", "spawns", [[0, 0], [0, 0]], "invalid grid"),
            ("locations", "spawns", [[2, 1]], "invalid grid"),
            ("locations", "spawns", [[0, 4]], "invalid grid"),
            ("encounters", "cell", [4, 3], "invalid grid"),
            ("encounters", "cell", [0, 1], "invalid grid"),
            ("encounters", "cell", [5, 0], "invalid grid"),
        ):
            with self.subTest(group=group, field=field, value=value):
                data = synthetic_adventure("2014")
                data[group][-1][field] = value
                self.assertIn(reason, str(Graph(**data).review().problems))

    def test_explicit_start_and_legacy_campaign_compatibility(self):
        version = "a" * 64
        for target in (
            "latest search 3",
            "tower search 3",
            f"{version} study",
            f"{version} study 3,",
            f"{version} study 0",
            f"{version} study 3,04",
            f"{version} study 3 grant",
        ):
            with self.assertRaises(Denied):
                parse("activate adventure " + target)
        old = dict(
            scope=dict(guild_id=1, channel_id=2, campaign_id="east"),
            operators=[dict(user_id=7, role="host")],
            revision=1,
            settings=dict(party=[3, 4], auto_decline_seconds=None, manifest="empty"),
            rules=dict(edition="2014", release_id="empty-2014-v1"),
        )
        self.assertIsNone(CampaignState(**old).adventure)
        fields = dict(
            scope=old["scope"], edition="2014", owner_id=7, chapter="search", location="study", version=version
        )
        for party in ((), (3, 3), (True,), (5,), (2**63,)):
            with self.assertRaises(ValueError):
                CampaignState(**old, adventure=AdventureStart(**fields, party=party))
        selected = AdventureStart(**fields, party=(4, 3))
        self.assertEqual(CampaignState(**old, adventure=selected).adventure, selected)
        for change in (
            dict(edition="2024"),
            dict(scope={**old["scope"], "channel_id": 42}),
            dict(scope={**old["scope"], "campaign_id": "west"}),
        ):
            with self.assertRaises(ValueError):
                CampaignState(**old, adventure={**selected.dict(), **change})


class AdventureUpload(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_json_attachment(self):
        data = raw()
        fields = dict(
            id=7,
            size=len(data),
            filename="tower.json",
            content_type="application/json",
            url="https://cdn.discordapp.com/attachments/2/7/tower.json",
        )
        with patch("ai_dm.source_upload.aiohttp.ClientSession") as session:
            for invalid in (
                dict(filename="tower.txt"),
                dict(content_type="text/plain"),
                dict(size=65537),
                dict(url=fields["url"].replace("/2/", "/3/")),
            ):
                with self.assertRaises(Denied):
                    await read_attachment(SimpleNamespace(**{**fields, **invalid}), 2, "adventure", 65536)
            session.assert_not_called()
            response = SimpleNamespace(
                content_length=len(data),
                status=200,
                headers={},
                content=SimpleNamespace(readexactly=AsyncMock(return_value=data), read=AsyncMock(return_value=b"")),
            )
            client = MagicMock()
            session.return_value.__aenter__.return_value = client
            client.get.return_value.__aenter__.return_value = response
            self.assertEqual(await read_attachment(SimpleNamespace(**fields), 2, "adventure", 65536), data)
