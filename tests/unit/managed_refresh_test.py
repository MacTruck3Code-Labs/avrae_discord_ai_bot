"""T36 offline importer parity, untrusted input, policy and resource conservation."""

from copy import deepcopy
from hashlib import sha256
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from pydantic import ValidationError

from ai_dm.database.models import Beyond, CampaignState, Character, Cost, Counter
from ai_dm.integrations.avrae import import_local
from ai_dm.integrations.beyond import LIMIT, project
from ai_dm.permissions import Denied
from ai_dm.refresh import Approval, ConflictError, review
from tests.selfhost.persistence import A, B, HOST, RULES, beyond_export, beyond_input, beyond_pc


class Refresh(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pc = import_local(beyond_pc())
        self.campaign = CampaignState(
            scope=A, rules=RULES, operators=[dict(user_id=HOST.user_id, role="host")], revision=1
        )
        with patch("aiohttp.ClientSession", side_effect=AssertionError), patch(
            "socket.socket.connect", side_effect=AssertionError
        ):
            self.export = await beyond_export()

    def candidate(self, data=None, **changes):
        stream = beyond_input(A, self.export if data is None else data, **changes)
        return project(Approval(**json.loads(stream.readline())), HOST.user_id, stream.read())

    def test_native_shape_identity_edition_and_limits(self):
        for path, bad in (
            ("owner", str(HOST.user_id)),
            ("owner", [str(self.pc.owner_id)]),
            ("sheet_type", "local"),
            ("upstream", "beyond-124"),
            ("import_version", 18),
            ("import_version", 19.0),
            ("options_v2.version", "2024"),
            ("levels.total_level", 6),
            ("levels.classes", {"Wizard": True}),
            ("stats.prof_bonus", 4),
            ("stats.wisdom", False),
            ("skills.investigation.prof", 2),
            ("saves.dexteritySave.value", True),
            ("max_hp", False),
            ("spellbook.max_slots", {}),
            ("spellbook.pact_slot_level", 2),
            ("overrides.spells", [{}]),
            ("attacks", [{"name": "@everyone"}]),
            ("actions", [{"name": "A"}, {"name": "a"}]),
            ("consumables", []),
            ("resistances.resist", ["cold"]),
        ):
            data = deepcopy(self.export)
            key, *sub = path.split(".")
            target = data
            for part in sub:
                target, key = target[key], part
            target[key] = bad
            with self.subTest(path=path), self.assertRaises((ValueError, TypeError, ConflictError)):
                review(self.campaign, self.pc, self.candidate(data), 123)
        approval = self.candidate().approval
        for raw in (b'{"upstream":1,"upstream":2}', b'{"hp":NaN}', b"[]", b" " * (LIMIT + 1)):
            with self.assertRaises(ValueError):
                project(approval.copy(update={"sha256": sha256(raw).hexdigest()}), HOST.user_id, raw)
        with self.assertRaises(ValueError):
            self.candidate(sha256="a" * 64)

    def test_no_script_prose_native_activation_or_balance_import(self):
        data = self.export
        data.update(active=True, live="beyond", cvars={"test": "UNTRUSTED"}, hp=999999)
        data["attacks"][0]["automation"] = [{"type": "UNTRUSTED"}]
        data["actions"][0]["snippet"] = "UNTRUSTED"
        data["spellbook"]["slots"] = {"1": 42}
        with patch("cogs5e.models.character.Character.commit", side_effect=AssertionError), patch(
            "cogs5e.models.character.DDBSheetSync.__init__", side_effect=AssertionError
        ), patch("cogs5e.models.character.Character.from_bot_and_ids", side_effect=AssertionError):
            plan = review(self.campaign, self.pc, self.candidate(data), 123)
        self.assertNotIn("UNTRUSTED", plan.json())
        self.assertEqual(plan.after.sheet.coinpurse, self.pc.sheet.coinpurse)
        self.assertEqual(plan.after.sheet.slots["1"], 1)
        self.assertEqual(plan.after.hp, 21)
        self.assertEqual(plan.after.sheet.temp_hp, 3)
        self.assertEqual(plan.after.sheet.counters[0].value, 2)
        self.assertIn("Proficiency • +2 → +3", plan.diff)
        self.assertIn("Casting DC / attack / modifier • 10 / 2 / 0 → 13 / 5 / 2", plan.diff)

    def test_required_casting_facts_allow_only_explicit_nulls(self):
        source = self.pc.sheet.beyond.dict()
        source.update(dc=None, sab=None, spell_mod=None)
        self.assertIsNone(Beyond(**source).dc)
        for field in ("dc", "sab", "spell_mod"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                Beyond(**{k: v for k, v in source.items() if k != field})
            data = deepcopy(self.export)
            del data["spellbook"][field]
            with self.subTest(export=field), self.assertRaises(KeyError):
                self.candidate(data)

    def test_counter_identity_required_at_binding_and_projection(self):
        source = self.pc.sheet.beyond.dict()
        for value in (
            None,
            False,
            1,
            "",
            "None-2",
            "1-None",
            "null-null",
            "1",
            "0-2",
            "1-0",
            "-1-2",
            "01-2",
            "1-02",
            "1-2-3",
            "1--2",
            "1-2\n",
            " 1-2",
            "1-２",
            "1-" + "9" * 21,
        ):
            source["counter_ids"] = {"Spark": value}
            with self.subTest(binding=value), self.assertRaises(ValidationError):
                Beyond(**source)
            data = deepcopy(self.export)
            data["consumables"][0]["live_id"] = value
            with self.subTest(export=value), self.assertRaises(ValidationError):
                self.candidate(data)
        for bad in ({"Spark": "1-2", "Other": "1-2"}, [["Spark", "1-2"], ["Spark", "3-4"]]):
            source["counter_ids"] = bad
            with self.assertRaises(ValidationError):
                Beyond(**source)

    def test_multiword_counter_label_never_expands_mechanics_identifiers(self):
        data = self.pc.dict()
        data["sheet"]["counters"][0]["name"] = "Arcane Recovery"
        data["sheet"]["beyond"]["counter_ids"] = {"Arcane Recovery": "1-2"}
        pc = Character(**data)
        export = deepcopy(self.export)
        export["consumables"][0]["name"] = "Arcane Recovery"
        candidate = self.candidate(export, counter_gains={"Arcane Recovery": 1}, playable=["fireball"])
        plan = review(self.campaign, pc, candidate, 123)
        self.assertIn("Counter Arcane Recovery • 1/2 → 2/3", plan.diff)
        with self.assertRaises(ValidationError):
            Cost(resource_id="counter:Arcane Recovery", amount=1)
        for label in (
            " Arcane Recovery",
            "Arcane Recovery ",
            "Arcane  Recovery",
            "Arcane\tRecovery",
            "Arcane.Recovery",
            "$name",
            "Arcane\nRecovery",
            "@everyone",
            "a" * 129,
        ):
            with self.subTest(label=label), self.assertRaises(ValidationError):
                Counter(name=label, maximum=2, value=1)

    def test_level_and_resource_conflicts(self):
        for fields in (
            dict(hp_gain=6),
            dict(slot_gains={}),
            dict(counter_gains={}),
            dict(version=1),
            dict(previous_version=0),
        ):
            with self.subTest(fields=fields), self.assertRaises((ConflictError, Denied)):
                review(self.campaign, self.pc, self.candidate(**fields), 123)
        for fields in (dict(scope=B), dict(level_cap=4), dict(operators=())):
            with self.assertRaises((ConflictError, Denied)):
                review(self.campaign.copy(update=fields), self.pc, self.candidate(), 123)
        with self.assertRaises(ConflictError):
            review(self.campaign, self.pc.copy(update={"hp": 0}), self.candidate(), 123)
        self.export["consumables"][0]["live_id"] = "2-2"
        with self.assertRaises(ConflictError):
            review(self.campaign, self.pc, self.candidate(), 123)

    def test_multiclass_and_preparation_are_explicit(self):
        self.export["levels"]["classes"] = {"Wizard": 4, "Fighter": 1}
        self.export["spellbook"]["spells"][0]["prepared"] = False
        with self.assertRaises(ValueError):
            self.candidate()
        candidate = self.candidate(playable=[])
        with self.assertRaises(ConflictError):
            review(self.campaign, self.pc, candidate, 123)
        plan = review(self.campaign.copy(update={"allow_multiclass": True}), self.pc, candidate, 123)
        self.assertIn("Classes • Wizard 4 → Fighter 1, Wizard 4", plan.diff)
        self.assertIn("unprepared", " ".join(plan.diff))
        self.assertFalse(plan.after.sheet.beyond.playable)

    def test_same_level_changes_cannot_regrant_capacity(self):
        first = review(self.campaign, self.pc, self.candidate(), 123)
        self.export["spellbook"]["spells"][0]["prepared"] = False
        second = self.candidate(previous_version=2, version=3, hp_gain=0, counter_gains={}, slot_gains={}, playable=[])
        next_plan = review(self.campaign, first.after, second, 124)
        self.assertIn("Playable fireball • yes → —", next_plan.diff)
        self.assertEqual(next_plan.after.sheet.slots, first.after.sheet.slots)
        self.assertEqual(next_plan.after.sheet.counters, first.after.sheet.counters)
        self.assertEqual(next_plan.after.hp, first.after.hp)
