"""T21/T23/T24. Synthetic edition pins, approval evidence and withheld sources."""

from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.catalog import lookup_request, references
from ai_dm.combat import prepare
from ai_dm.database.models import CampaignState
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.rules import Catalog, CitedDefinition, select, verify_catalog
from tests.selfhost.persistence import CATALOG_PINS, HOST, cited_encounter, cited_scene, imported_fixture
from tests.unit.managed_automation_test import BURST, DICE, players


class CatalogTests(TestCase):
    def setUp(self):
        facts = cited_scene(711).facts
        self.catalog = facts.manifest
        self.shelf, self.door = facts.subjects

    def test_independent_pin_and_current_authority(self):
        campaign = CampaignState(
            scope=self.catalog.scope,
            rules=self.catalog.rules,
            operators=[dict(user_id=HOST.user_id, role="host")],
            revision=0,
            catalog_digest=CATALOG_PINS[711],
        )
        verify_catalog(campaign, self.catalog)
        for changes in (
            dict(operators=()),
            dict(operators=[dict(user_id=HOST.user_id, role="delegated")]),
            dict(catalog_digest=None),
            dict(catalog_digest=CATALOG_PINS[712]),
            dict(rules=dict(edition="2014", release_id="other")),
        ):
            with self.subTest(changes=changes), self.assertRaises(Denied):
                verify_catalog(CampaignState.parse_obj({**campaign.dict(), **changes}), self.catalog)
        with self.assertRaises(Denied):
            verify_catalog(campaign, cited_scene(712).facts.manifest)

    def test_approval_and_compatibility_are_not_inferred(self):
        for target, changes in (
            ("audit", dict(host=4)),
            ("audit", dict(scope=cited_scene(712).facts.manifest.scope)),
            ("audit", dict(decision="pending")),
            ("audit", dict(decision_id="other")),
            ("audit", dict(approved_at_ms=True)),
            ("audit", dict(digest="0" * 64)),
            ("house", dict(audit=None)),
            ("house", dict(version="other")),
            ("house", dict(page=5)),
            ("house", dict(max_distance=30)),
            ("house", dict(resolution={"kind": "automatic"})),
            ("source", dict(compatible_with="2024")),
            ("source", dict(excluded=None)),
            ("source", dict(revision="stale")),
            ("source", dict(rules=dict(edition="2024", release_id="study-v1"))),
        ):
            data = self.catalog.dict()
            row = data["definitions"][-1]
            {"house": row, "audit": row["audit"], "source": data["sources"][0]}[target].update(changes)
            with self.subTest(target=target, changes=changes), self.assertRaises(ValidationError):
                Catalog.parse_obj(data)

    def test_applicability_ties_and_approved_supplement(self):
        general, specific, discretionary, excluded, hidden, house = self.catalog.definitions
        self.assertEqual(select(self.catalog, self.shelf, None), house)
        self.assertIsNone(select(self.catalog, self.door, None))
        self.assertIsNone(select(self.catalog, self.shelf.copy(update={"instance_id": "other"}), None))

        def winner(*rows):
            return select(Catalog.parse_obj(dict(self.catalog.dict(), definitions=rows)), self.door, None)

        self.assertEqual(winner(discretionary), discretionary)
        supplement = dict(
            discretionary.dict(),
            definition_id="extra",
            layer="supplement",
            approval_id="extra-review",
            ruling_id=None,
            audit=dict(house.audit.dict(), decision_id="extra-review"),
        )
        supplement["audit"]["digest"] = CitedDefinition.parse_obj(supplement).digest
        self.assertEqual(winner(discretionary, supplement).layer, "supplement")
        core = dict(general.dict(), target="door")
        self.assertEqual(winner(supplement, core, discretionary).layer, "general")
        self.assertIsNone(winner(core, dict(core, definition_id="duplicate"), supplement))
        self.assertIsNone(winner(core, excluded))
        self.assertIsNone(select(self.catalog, self.shelf, "missing"))

    def test_lookup_never_falls_back_to_names_or_returns_private_mechanics(self):
        for text in ("Look up rule ID Silver", "Find rules about cop", "Find rules about key", "Look up rule ID gate"):
            self.assertFalse(references(self.catalog, lookup_request(text), review=False))
        results = references(self.catalog, lookup_request("Find rules about SHELF"), review=False)
        self.assertEqual([r.definition_id for r in results], ["search", "local"])
        for field in ("resolution", "dc", "decision_id", "instance_id", "approved_at_ms"):
            self.assertNotIn(field, results[1].json())
        for bad in ("Look up rule ID search override", "Find rules about .*", "Find rules about " + "X" * 65):
            with self.assertRaises(Denied):
                lookup_request(bad)

    def test_imported_target_specificity_and_no_fallback(self):
        for channel in (701, 702, 705, 706):
            scene = cited_encounter(imported_fixture(channel)[0])
            catalog = scene.facts.manifest
            self.assertEqual(catalog.digest, CATALOG_PINS[channel])
            with patch(DICE, side_effect=AssertionError) as dice:
                attempt = prepare(players(scene)[0], scene, BURST, 9)
                if channel in (705, 706):
                    self.assertIs(attempt, Block.RULE)
                else:
                    self.assertEqual(attempt.definition.layer, "specific")
                    self.assertEqual(
                        attempt.definition.resolution.effect_id, "fireball-v1" if channel == 701 else "fireball-2024-v1"
                    )
                dice.assert_not_called()
            for key in ("excluded", "page", "effect"):
                data = catalog.dict()
                if key == "excluded":
                    data["sources"][1]["excluded"] = True
                elif key == "page":
                    data["definitions"][2]["page"] = 2
                else:
                    data["definitions"][2]["resolution"]["level"] = 2
                with self.assertRaises(Denied):
                    scene.automation.extend(Catalog.parse_obj(data))
