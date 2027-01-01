"""Manifest policy and inventory reads. The registered probe obtains real receipts through setup."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from ai_dm import releases
from ai_dm.content_review import digest
from ai_dm.database import automation, inventory
from ai_dm.database.models import CampaignState, Settings
from ai_dm.database.releases import Change, Publication, _incompatible_gear
from ai_dm.database.review import Decision
from ai_dm.database.setup import Status, proposal
from ai_dm.inventory import Item, Owner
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


class HistoricalInventory(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.approval = receipt()
        scope = self.approval.scope
        self.owner = Owner(scope=scope, owner_id=7, character_id="same")
        self.empty = CampaignState(
            scope=scope,
            operators=[dict(user_id=3, role="host")],
            revision=1,
            rules=releases.project(scope, 3, "2014", ()).catalog.rules,
            settings=Settings(party=(7,), auto_decline_seconds=None, manifest="empty"),
        )
        self.full = releases.project(scope, 3, "2014", ((self.approval, ()),))
        self.excluded = releases.project(scope, 3, "2014", ((self.approval, (2, 4, 5)),))

    def reader(self, origin, *items):
        audit = Change(
            scope=self.owner.scope,
            owner_id=3,
            interactions=(21, 22),
            at_ms=200,
            campaign_revision=2,
            operation="activate",
            target_revision=None,
            before="empty",
            after=origin.manifest,
            release_id=origin.manifest.rules.release_id,
            migration=dict(decision="retain", incompatible_gear=False, incompatible_sheets=False),
        )

        async def rows(query, *args, **kwargs):
            self.assertEqual(query, {**self.owner.query(), "offered": False})
            for item in items:
                yield item.dict()

        return SimpleNamespace(
            dm_inventory=SimpleNamespace(find=rows),
            dm_content_changes=SimpleNamespace(find_one=AsyncMock(return_value=audit.dict())),
        )

    async def test_empty_origin_and_nested_pack_are_scoped_and_require_history(self):
        current = self.full.install(self.empty)
        bag = Item(
            **self.owner.dict(),
            rules=self.empty.rules,
            instance_id="pack",
            definition_id="bag",
            kind="container",
            version="local",
            quantity=1,
            offered=False,
        )
        stack = Item(**{
            **bag.dict(),
            "instance_id": "stack",
            "kind": "arrows",
            "definition_id": "arrow",
            "quantity": 9,
            "container_id": "pack",
        })
        db = self.reader(self.full, bag, stack)
        self.assertEqual(await inventory.owned(db, self.owner, current, None), {"pack": bag, "stack": stack})
        db.dm_content_changes.find_one.assert_awaited_once_with(
            {**self.owner.scope.query(), "before": "empty"}, {"_id": 0}, session=None
        )
        db.dm_content_changes.find_one.return_value = None
        with self.assertRaises(Denied):
            await inventory.owned(db, self.owner, current, None)
        for bad in (
            {"owner_id": 8},
            {"character_id": "friend"},
            {"container_id": "missing"},
            {"scope": receipt(channel=4).scope},
            {"rules": self.excluded.manifest.rules},
            {"rules": self.empty.rules.copy(update={"edition": "2024"})},
        ):
            with self.subTest(bad=bad), self.assertRaises(Denied):
                await inventory.owned(self.reader(self.full, bag, stack.copy(update=bad)), self.owner, current, None)

    async def test_gear_warning_requires_the_original_package_and_enabled_conduit_pair(self):
        package = self.full.automation.package
        spell, rod, _ = package.recipes
        version = package.digest
        definition = rod.candidate.candidate_id
        publication = Publication(
            scope=self.owner.scope,
            owner_id=3,
            interactions=(17, 18),
            at_ms=150,
            campaign_revision=1,
            version=self.approval.digest,
            approval=self.approval,
        )
        keys = [(version, "local-tool"), ("local", definition), (version, spell.candidate.candidate_id)]

        async def gear(query, fields, session):
            self.assertEqual(query, {**self.owner.scope.query(), "kind": "gear"})
            self.assertEqual({k for k, v in fields.items() if v}, {"rules", "version", "definition_id"})
            for item_version, candidate in keys:
                yield dict(rules=origin.manifest.rules.dict(), version=item_version, definition_id=candidate)

        for origin in (self.full, self.excluded):
            current = origin.install(self.empty)
            db = self.reader(origin)
            db.dm_inventory.find = gear
            db.dm_content_releases = SimpleNamespace(find_one=AsyncMock(return_value=publication.dict()))
            self.assertFalse(await _incompatible_gear(db, current, None, None))
            db.dm_content_releases.find_one.assert_awaited_once()
            keys.append((version, definition))
            self.assertEqual(await _incompatible_gear(db, current, None, None), origin == self.full)
            self.assertFalse(await _incompatible_gear(db, current, self.full.automation, None))
            keys.pop()

    async def test_excluded_or_incompatible_gear_is_readable_without_recharge(self):
        recipe = self.full.automation.package.recipes[1]
        event = recipe.effect.recharge
        rod = Item(
            **self.owner.dict(),
            rules=self.full.manifest.rules,
            definition_id=recipe.candidate.candidate_id,
            instance_id="rod",
            kind="gear",
            quantity=1,
            version=self.full.automation.package.digest,
            offered=False,
            slot=recipe.effect.slot,
            attunable=True,
            max_charges=2,
            charges=1,
        )
        alternate = releases.project(self.owner.scope, 3, "2014", ((receipt(choices="2=conduit/1d8/hit"), ()),))
        for origin, target in ((self.full, self.excluded), (self.excluded, self.full), (self.full, alternate)):
            current = target.install(origin.install(self.empty))
            item = rod.copy(update={"rules": origin.manifest.rules})
            db = self.reader(origin, item)
            self.assertEqual(await inventory.owned(db, self.owner, current, None), {"rod": item})
            turns = SimpleNamespace(active=self.owner, round_num=event.round_num)
            engine = SimpleNamespace(
                scene=SimpleNamespace(automation=target.automation, turns=turns),
                players={"same": SimpleNamespace(character=self.owner)},
                progress=SimpleNamespace(expired=(event,)),
            )
            self.assertEqual(await automation.recharge(db, current, engine, None), ())
