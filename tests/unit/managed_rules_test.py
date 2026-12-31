"""T07/T09/T10. Synthetic preflight only, no published rules or gameplay effects."""

import json
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.commands import BLOCKED, DENIAL, GEOMETRY, QUESTIONS, UNSUPPORTED, VALIDATED
from ai_dm.database.models import Rules
from ai_dm.intent import Explore
from ai_dm.permissions import Denied
from ai_dm.planning import Block, CastRequest, Frame, Plan, Planner, Stage
from ai_dm.rules import Definition, Manifest, Source, Subject
from tests.unit.managed_avrae_test import sheet, state
from tests.unit.managed_commands_test import ACTOR, PLAYER, interaction, invoke, registered_cog

PIN = Rules(edition="2014", release_id="fixture")
OTHER = Rules(edition="2024", release_id="fixture")
GRANT = replace(PLAYER, campaign_id="campaign-2", character_id="pc")
SEARCH = Explore(kind="explore", target="bookshelf")
SPELL = CastRequest(spell_id="spark", target="bookshelf")
DC = dict(value=13, origin="authored", record_id="scene-v1")
CHECK = dict(kind="check", skill="investigation", dc=DC)
CAST = dict(kind="cast", spell_id="spark", level=1, cost_at="pre_cast")


def rule(layer="general", **changes):
    fields = dict(
        rules=PIN,
        definition_id=layer,
        version="v1",
        source_id="book",
        locator="row-1",
        layer=layer,
        target="bookshelf",
        timing="action",
        max_distance=5,
        resolution=CHECK,
        interrupts=(),
    )
    if layer in ("house", "supplement"):
        fields.update(approval_id="approval")
    if layer in ("specific", "discretionary"):
        fields.update(instance_id="shelf")
    if layer == "discretionary":
        fields.update(ruling_id="ruling", resolution=dict(CHECK, dc=dict(DC, origin="approved")))
    return Definition(**{**fields, **changes})


def subject(**changes):
    fields = dict(
        target="bookshelf", instance_id="shelf", eligible=True, distance=5, visible=True, discretionary_allowed=False
    )
    return Subject(**{**fields, **changes})


def frame(*rules, **changes):
    source = Source(rules=PIN, source_id="book", origin="synthetic", locators=("row-1",))
    manifest = Manifest(scope=state().scope, rules=PIN, sources=(source,), definitions=rules)
    fields = dict(
        manifest=manifest,
        revision=1,
        character_id="pc",
        owner_id=3,
        subjects=(subject(),),
        can_act=True,
        turn="own",
        action_available=True,
        interrupts=(),
    )
    return Frame(**{**fields, **changes})


class Contracts(TestCase):
    def test_pins_source_closure_and_versions(self):
        for invalid in (
            dict(rules=OTHER),
            dict(rules=dict(edition="2014", release_id="old")),
            dict(source_id="unknown"),
            dict(locator="row-2"),
            dict(version=""),
            dict(modifier=7),
            dict(roll=20),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                frame(rule(**invalid))
        for bad in ({"release_id": "v1"}, {"release_id": "v1", "edition": 2014}):
            with self.assertRaises(ValidationError):
                Rules(**bad)
        with self.assertRaises(ValidationError):
            frame(rule(), rule(version="v2"))
        old = frame(rule())
        with self.assertRaises(ValueError):
            Planner(None, (old, frame(rule(version="v2"), revision=2)))
        manifest = old.manifest.dict()
        manifest["sources"][0]["rules"] = OTHER
        with self.assertRaises(ValidationError):
            Manifest(**manifest)

    def test_conflicting_target_and_unsupported_cost_timing(self):
        with self.assertRaises(ValidationError):
            frame(rule(), subjects=(subject(), subject(visible=False)))
        for stage in (dict(step="pre_cast"), dict(step="damage", slot_level=1), dict(step="unsupported")):
            with self.assertRaises(ValidationError):
                Stage(**stage)

    def test_missing_approval_or_dc_and_untrusted_fields(self):
        for layer, changes in (
            ("house", dict(approval_id=None)),
            ("supplement", dict(approval_id=None)),
            ("specific", dict(instance_id=None)),
            ("discretionary", dict(ruling_id=None)),
            ("discretionary", dict(resolution=CHECK)),
            ("general", dict(resolution=dict(CHECK, dc=None))),
            ("general", dict(resolution=dict(CHECK, modifier=15))),
            ("general", dict(resolution=dict(CAST, cost_at="post_action"))),
        ):
            with self.subTest(layer=layer, changes=changes), self.assertRaises(ValidationError):
                rule(layer, **changes)
        for change in (dict(origin="proposed"), dict(record_id=""), dict(value=True), dict(value="12"), dict(roll=19)):
            with self.assertRaises(ValidationError):
                rule(resolution=dict(CHECK, dc=dict(DC, **change)))


class Preflight(IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = state()
        self.authority = SimpleNamespace(resolve=AsyncMock(return_value=GRANT))
        self.store = SimpleNamespace(authority=self.authority, read_for_plan=AsyncMock(return_value=self.state))
        for name in ("d20.expression.random.randrange", "ai_dm.integrations.avrae.Detached.use_slot"):
            guard = patch(name, side_effect=AssertionError(name))
            blocked = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(blocked.assert_not_called)

    async def preview(self, fixture, request=SEARCH):
        return await Planner(self.store, (fixture,)).preview(ACTOR, GRANT, request, 41)

    async def test_precedence_applicability_and_mandatory_gaps(self):
        subjects = (subject(discretionary_allowed=True),)
        layers = ["house", "specific", "general", "supplement", "discretionary"]
        while layers:
            plan = await self.preview(frame(*(rule(name) for name in reversed(layers)), subjects=subjects))
            self.assertEqual(plan.definition.layer, layers.pop(0))
        for fixture in (
            frame(),
            frame(rule("discretionary")),
            frame(rule("specific", instance_id="different")),
            frame(rule("house"), rule("house", definition_id="second"), rule()),
            frame(rule(target="door")),
        ):
            self.assertIs(await self.preview(fixture), Block.RULE)
        plan = await self.preview(frame(rule("specific", instance_id="different"), rule()))
        self.assertEqual(plan.definition.layer, "general")
        self.assertIs(await self.preview(frame(rule("house", interrupts=("damage",)), rule())), Block.INTERRUPT)

    async def test_t10_fixed_dc_sheet_modifier_and_no_roll_paths(self):
        pc = self.state.character.copy(update={"sheet": sheet(proficiencies=["investigation"])})
        self.store.read_for_plan.return_value = self.state.copy(update={"character": pc})
        plan = await self.preview(frame(rule()))
        self.assertIsInstance(plan, Plan)
        self.assertEqual((plan.character_id, plan.owner_id, plan.interaction_id, plan.revision), ("pc", 3, 41, 1))
        self.assertEqual((plan.scope, plan.instance_id, plan.definition.rules), (self.state.scope, "shelf", PIN))
        self.assertEqual((plan.definition.version, plan.definition.locator, plan.modifier), ("v1", "row-1", 2))
        self.assertEqual(plan.definition.resolution.dc.dict(), DC)
        with self.assertRaises(TypeError):
            plan.definition.resolution.dc.value = 2
        with self.assertRaises(FrozenInstanceError):
            plan.modifier = 10
        self.assertEqual([stage.step for stage in plan.stages], ["pre_action", "roll", "post_action"])
        for kind in ("automatic", "impossible"):
            plan = await self.preview(frame(rule(resolution=dict(kind=kind))))
            self.assertIsNone(plan.modifier)
            self.assertEqual([stage.step for stage in plan.stages], ["pre_action", "post_action"])

    async def test_t09_cast_prerequisites_and_phase_boundaries(self):
        def casting(**changes):
            facts = dict(prepared=("spark",), components_available=True)
            return frame(rule(resolution=CAST), **{**facts, **changes})

        plan = await self.preview(casting(), SPELL)
        self.assertEqual([step.step for step in plan.stages], ["pre_action", "pre_cast", "post_action"])
        self.assertEqual(plan.stages[1].slot_level, 1)
        for values in (
            dict(prepared=("unrelated",)),
            dict(components_available=False),
            dict(subjects=(subject(distance=6),)),
            dict(subjects=(subject(visible=False),)),
            dict(subjects=(subject(eligible=False),)),
            dict(can_act=False),
        ):
            self.assertIs(await self.preview(casting(**values), SPELL), Block.PREREQUISITE)
        for values in (dict(turn="other"), dict(action_available=False)):
            self.assertIs(await self.preview(casting(**values), SPELL), Block.TIMING)
        for windows in (None, ("pre_cast",), ("roll", "hit"), ("movement",), ("post_action",)):
            self.assertIs(await self.preview(casting(interrupts=windows), SPELL), Block.INTERRUPT)
        self.assertIs(await self.preview(casting()), Block.RULE)
        self.assertIs(await self.preview(frame(rule()), SPELL), Block.RULE)
        self.assertEqual(self.state.character.sheet.slots, {"1": 1})
        for changes in (dict(hp=0), dict(sheet=None), dict(sheet=sheet(slots={"1": 0}))):
            pc = self.state.character.copy(update=changes)
            self.store.read_for_plan.return_value = self.state.copy(update={"character": pc})
            self.assertIs(await self.preview(casting(), SPELL), Block.PREREQUISITE)

    async def test_recheck_grant_pc_scope_revision_and_pin(self):
        for values in (
            dict(scope=state(channel=7).scope),
            dict(character=self.state.character.copy(update={"owner_id": 4})),
            dict(character=self.state.character.copy(update={"character_id": "wrong"})),
            dict(revision=2),
        ):
            self.store.read_for_plan.return_value = self.state.copy(update=values)
            with self.assertRaises(Denied):
                await self.preview(frame(rule()))
        self.store.read_for_plan.return_value = self.state
        for values in (dict(revision=0), dict(character_id="wrong"), dict(owner_id=4)):
            self.assertIs(await self.preview(frame(rule(), **values)), Block.RULE)
        for pin in (OTHER, Rules(edition="2014", release_id="different")):
            self.store.read_for_plan.return_value = self.state.copy(update={"rules": pin})
            self.assertIs(await self.preview(frame(rule())), Block.RULE)
        # Same owner, character, edition, release and revision. Only the channel and campaign change.
        self.store.read_for_plan.return_value = state(channel=7)
        actor = replace(ACTOR, channel_id=7)
        grant = replace(GRANT, actor=actor, campaign_id="campaign-7")
        self.authority.resolve.return_value = grant
        self.assertIs(await Planner(self.store, (frame(rule()),)).preview(actor, grant, SEARCH, 41), Block.RULE)
        self.authority.resolve.return_value = replace(GRANT, revision=2)
        with self.assertRaises(Denied):
            await self.preview(frame(rule()))

    async def test_t07_private_managed_callback_and_stale_delivery(self):
        cog = registered_cog(self, self.authority)
        complete = AsyncMock(return_value=SEARCH.json())
        cog.service.provider = SimpleNamespace(complete=complete)

        async def command(expected, fixture):
            cog.service.planner = Planner(self.store, (fixture,))
            inter = interaction()
            inter.id = 41
            await invoke(cog, "avrae-dm", inter, action="I search the bookshelf")
            inter.response.defer.assert_awaited_once_with(ephemeral=True)
            inter.followup.send.assert_awaited_once_with(expected, ephemeral=True)
            inter.channel.send.assert_not_awaited()

        for key in ("modifier", "dc", "dice", "character_id", "rules", "definition_id", "stats"):
            complete.return_value = json.dumps({**SEARCH.dict(), key: 12})
            await command(UNSUPPORTED, frame(rule()))
        self.store.read_for_plan.assert_not_awaited()
        complete.return_value = SEARCH.json()
        await command(VALIDATED, frame(rule()))
        self.store.read_for_plan.assert_awaited_once_with(ACTOR, self.state.scope, 41)
        await command(BLOCKED, frame())
        await command(BLOCKED, frame(rule(), interrupts=("pre_action",)))
        await command(GEOMETRY, frame(rule(), subjects=(subject(distance=None),)))
        await command(QUESTIONS["target"], frame(rule(), subjects=(subject(), subject(instance_id="other"))))
        self.authority.resolve.side_effect = [GRANT] * 4 + [replace(GRANT, revision=2)]
        await command(DENIAL, frame(rule()))
        self.assertEqual(len({call.args[0] for call in complete.await_args_list}), 1)
