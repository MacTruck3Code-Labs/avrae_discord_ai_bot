"""T03/T23 local setup policy. Registered end-to-end callbacks also run in the self-host probe."""

import unittest

from ai_dm.database.models import Rules, Settings
from ai_dm.database.setup import Status, proposal
from ai_dm.permissions import Denied, OperatorRole
from tests.selfhost.persistence import A, reaction_scene
from tests.unit.managed_reactions_test import create


HOST = OperatorRole.HOST
DELEGATE = OperatorRole.DELEGATED
FRESH = Status(None, None, False)
FIELDS = dict(edition="2014", party="11, 22", timeout="pause", manifest="empty")


class SetupPolicy(unittest.TestCase):
    def test_explicit_edition_roster_and_empty_manifest_only(self):
        for edition in ("2014", "2024"):
            rules, settings = proposal(HOST, FRESH, {**FIELDS, "edition": edition})
            self.assertEqual(rules, Rules(edition=edition, release_id=f"empty-{edition}-v1"))
            self.assertEqual(settings, Settings(party=(11, 22), auto_decline_seconds=None, manifest="empty"))
        for name in FIELDS:
            with self.assertRaises(Denied):
                proposal(HOST, FRESH, {k: v for k, v in FIELDS.items() if k != name})
        for key, bad in {
            "edition": ["2015", 2014, "2014/2024"],
            "party": ["", "1,1", "1,01", "0", "1,", "1.0", "３", str(2**63), ",".join(map(str, range(1, 14)))],
            "timeout": ["", "0", "-1", "86401", "skip", True],
            "manifest": ["latest", "approved", {"$ne": None}, "empty\n", "empty + imported"],
            "role": ["host"],
            "campaign_id": ["other"],
        }.items():
            for value in bad:
                with self.subTest(key=key, value=value), self.assertRaises((Denied, ValueError)):
                    proposal(HOST, FRESH, {**FIELDS, key: value})

    def test_scope_and_immutable_pins(self):
        rules, settings = proposal(HOST, FRESH, FIELDS)
        live = Status(rules, settings, False)
        for role, status, fields in (
            (DELEGATE, FRESH, FIELDS),
            (DELEGATE, live, {**FIELDS, "timeout": "1"}),
            (DELEGATE, live, {"party": "33", "timeout": "1"}),
            (HOST, live, FIELDS),
            (HOST, live, {**FIELDS, "edition": "2024"}),
            (HOST, Status(rules, None, False), FIELDS),
            (HOST, Status(rules, settings, True), {**FIELDS, "party": "33"}),
            (None, live, {"timeout": "1"}),
        ):
            with self.assertRaises(Denied):
                proposal(role, status, fields)
        same, updated = proposal(DELEGATE, live, {"timeout": "86400"})
        self.assertEqual((same, updated.party, updated.auto_decline_seconds), (rules, settings.party, 86400))

    def test_only_configured_timeout_sets_new_deadline(self):
        engine = create(reaction_scene(A, "2014"))
        for value, deadline in (("pause", None), ("60", 60010)):
            _, settings = proposal(HOST, FRESH, {**FIELDS, "timeout": value})
            entry = engine.checkpoint(1, 500, None, None, 10, settings=settings)
            self.assertTrue(entry.waiting)
            self.assertEqual(entry.deadline, deadline)
