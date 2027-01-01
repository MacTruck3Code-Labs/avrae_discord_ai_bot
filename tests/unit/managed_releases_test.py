"""Pure manifest policy. The registered probe obtains real receipts through setup."""

import unittest

from ai_dm import releases
from ai_dm.content_review import digest
from ai_dm.database.models import CampaignState, Settings
from ai_dm.database.review import Decision
from ai_dm.database.setup import Status, proposal
from ai_dm.permissions import Denied, OperatorRole
from tests.unit.managed_content_review_test import JOB, report


def receipt(**kwargs):
    selection = report(**kwargs).selection
    return Decision(
        scope=selection.proposal.job.scope,
        owner_id=3,
        job_id=JOB,
        operation="approved",
        revision=0,
        campaign_revision=1,
        digest=digest(selection),
        interactions=(11, 12),
        at_ms=100,
        payload=selection,
    )


class Releases(unittest.TestCase):
    def test_explicit_selection(self):
        v = receipt().digest
        self.assertEqual(releases.parse(f"activate synthetic {v}=none").versions, ((v, ()),))
        self.assertEqual(releases.parse(f"activate synthetic {v}=5,1").versions, ((v, (1, 5)),))
        for args in ("", v, "latest=none", f"{v}=2,2", f"{v}=0", f"{v}=none {v}=1", f"{v}=1 ignore", f"{v}=all"):
            with self.assertRaises((Denied, ValueError)):
                releases.parse("activate synthetic " + args)
        for text in ("publish synthetic " + JOB, "rollback synthetic -1", "rollback synthetic last"):
            with self.assertRaises((Denied, ValueError)):
                releases.parse(text)

    def test_closed_selection_and_distinct_pins(self):
        r = receipt()
        scope = r.scope
        initial = releases.project(scope, 3, "2014", ((r, ()),))
        for exclude in ((4,), (2,), (9,), (1, 2, 3, 4, 5)):
            with self.assertRaises(Denied):
                releases.project(scope, 3, "2014", ((r, exclude),))
        reduced = releases.project(scope, 3, "2014", ((r, (2, 4, 5)),))
        self.assertEqual(initial.automation.package, reduced.automation.package)
        self.assertEqual(initial.automation.approved_digest, r.digest)
        self.assertNotEqual(initial.automation.active_digest, reduced.automation.active_digest)
        self.assertEqual(reduced.automation.active_digest, digest(reduced.manifest))
        self.assertEqual([r.effect.kind for r in reduced.automation.enabled], ["burst", "sentry"])
        self.assertEqual([row.title for row in reduced.catalog.definitions], ["Azure Flare"])
        self.assertTrue(all(d.visibility == "host" for d in initial.catalog.definitions if d.target == "bookshelf"))
        for bad in (receipt(edition="2024"), receipt(channel=4)):
            with self.assertRaises(Denied):
                releases.project(scope, 3, "2014", ((bad, ()),))
        with self.assertRaises(Denied):
            releases.project(scope, 9, "2014", ((r, ()),))
        with self.assertRaises(ValueError):
            releases.project(scope, 3, "2014", ((r, ()), (r, (1,))))

    def test_configuration_cannot_replace_or_unpin(self):
        r = receipt()
        base = releases.project(r.scope, 3, "2014", ())
        initial = CampaignState(
            scope=r.scope,
            operators=[dict(user_id=3, role="host")],
            rules=base.catalog.rules,
            revision=1,
            settings=Settings(party=(7,), auto_decline_seconds=None, manifest="empty"),
        )
        active = releases.project(r.scope, 3, "2014", ((r, ()),)).install(initial)
        status = Status(active.rules, active.settings, False)
        fields = dict(party="7,8", edition="2014", timeout="pause", manifest="published")
        rules, settings = proposal(OperatorRole.HOST, status, fields)
        self.assertEqual((rules, settings.manifest), (active.rules, active.settings.manifest))
        with self.assertRaises(Denied):
            proposal(OperatorRole.HOST, status, dict(fields, manifest="empty"))
        with self.assertRaises(ValueError):
            CampaignState.parse_obj({**active.dict(), "rules": initial.rules})
        self.assertEqual(base.install(active), initial.copy(update={"revision": 3}))
