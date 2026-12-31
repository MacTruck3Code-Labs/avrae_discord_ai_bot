"""T10 and scoped T28/T29. Synthetic facts, native detached Avrae rolls, no network."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.commands import DENIAL, UNSUPPORTED
from ai_dm.gameplay import GameplayService
from ai_dm.exploration import ExplorationEntry, Scene, prepare, resolve
from ai_dm.narration import Fact
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from tests.unit.managed_avrae_test import state
from tests.unit.managed_commands_test import ACTOR, interaction, invoke, registered_cog
from tests.unit.managed_rules_test import CHECK, DC, GRANT, SEARCH, frame, rule, subject


def scene(*definitions, effects=(), clues=(), **facts):
    data = frame(*definitions, **{"turn": "outside_combat", **facts}).dict(exclude={"revision"})
    return Scene(scene_id="study", facts=data, effects=effects, clues=clues, discovered=())


EFFECT = dict(effect_id="lens", applies_to="perception", bonus=2, advantage=True, disadvantage=False)
CLUE = dict(clue_id="mark", instance_id="shelf", definition_id="general", visibility="owner", text="A notch.")
SAVE = dict(kind="save", ability="wis", dc=dict(DC, origin="approved"))


class ExplorationTests(TestCase):
    def test_only_a_pinned_visible_effect_can_be_shared(self):
        original = scene(rule(resolution=dict(kind="automatic")), clues=(CLUE,))
        cue = dict(instance_id="shelf", definition_id="general", success=True, cue="shelf_glow")
        for invalid in (
            [cue, cue],
            [dict(cue, cue="door_light")],
            [dict(cue, instance_id="other")],
            [dict(cue, definition_id="other")],
            [dict(cue, text="Invented treasure")],
        ):
            with self.assertRaises(ValidationError):
                Scene.parse_obj(dict(original.dict(), visible_effects=invalid))
        shared = Scene.parse_obj(dict(original.dict(), visible_effects=[cue]))
        entry = resolve(state(), prepare(state(), shared, SEARCH, 1), shared)
        self.assertEqual(entry.observable(shared), Fact.SHELF)
        self.assertEqual(entry.discoveries, ("mark",))
        self.assertIsNone(entry.observable(original))
        for policy in (None, False):
            private = shared.copy(update={"public_result": policy})
            self.assertIsNone(entry.observable(private))
            prior = resolve(state(), prepare(state(), private, SEARCH, 1), private)
            self.assertIsNone(prior.observable(shared))
        legacy = ExplorationEntry.parse_obj(entry.dict(exclude={"visible_effect"}))
        self.assertIsNone(legacy.observable(shared))

    def test_trusted_dc_passives_and_visibility_only(self):
        for invalid in (dict(dc=DC), dict(dc=None), dict(ability="death"), dict(modifier=20)):
            with self.assertRaises(ValidationError):
                rule("discretionary", resolution=dict(SAVE, **invalid))
        for invalid in (dict(bonus=True), dict(bonus="1d6"), dict(advantage=1), dict(applies_to="all"), dict(roll=18)):
            with self.assertRaises(ValidationError):
                scene(rule(), effects=(dict(EFFECT, **invalid),))
        for invalid in (
            dict(effects=(EFFECT, EFFECT)),
            dict(clues=(CLUE, CLUE)),
            dict(clues=(dict(CLUE, text="@everyone"),)),
            dict(clues=(dict(CLUE, instance_id="unknown"),)),
            dict(clues=(dict(CLUE, visibility="public"),)),
            dict(clues=(dict(CLUE, definition_id="other"),)),
        ):
            with self.assertRaises(ValidationError):
                scene(rule(), **invalid)

    def test_unknown_context_ineligible_pc_interrupts_and_ambiguous_facts(self):
        scenarios = [
            (Block.GEOMETRY, scene(rule(), subjects=(subject(visible=None),))),
            (Block.TARGET, scene(rule(), subjects=())),
            (Block.TARGET, scene(rule(), subjects=(subject(), subject(instance_id="second")))),
            (Block.RULE, scene()),
            (Block.RULE, scene(rule(), rule(definition_id="also"))),
            (Block.RULE, scene(rule("discretionary", resolution=SAVE))),
            (Block.TIMING, scene(rule(), turn="own")),
            (Block.TIMING, scene(rule(), action_available=False)),
            (Block.PREREQUISITE, scene(rule(), subjects=(subject(distance=6),))),
            (Block.PREREQUISITE, scene(rule(), subjects=(subject(eligible=False),))),
            (Block.INTERRUPT, scene(rule(), interrupts=None)),
            (Block.INTERRUPT, scene(rule(interrupts=("post_action",)))),
        ]
        with patch("d20.expression.random.randrange") as dice:
            for reason, fixture in scenarios:
                self.assertIs(prepare(state(), fixture, SEARCH, 1), reason)
            pc = state().character
            for invalid in (dict(hp=0), dict(sheet=None), dict(sheet=pc.sheet.copy(update={"fails": 3}))):
                invalid_state = state().copy(update={"character": pc.copy(update=invalid)})
                self.assertIs(prepare(invalid_state, scene(rule()), SEARCH, 1), Block.PREREQUISITE)
            for invalid in (dict(character_id="other"), dict(owner_id=4)):
                with self.assertRaises(Denied):
                    prepare(state(), scene(rule(), **invalid), SEARCH, 1)
            dice.assert_not_called()

    def test_perception_and_save_use_actual_modifiers_effects_and_advantage_cancellation(self):
        for test, key, modifier in ((dict(CHECK, skill="perception"), "perception", -1), (SAVE, "wis", 1)):
            for advantage, disadvantage, faces, kept in (
                (True, False, (3, 15), 15),
                (False, True, (3, 15), 3),
                (True, True, (3,), 3),
                (False, False, (3,), 3),
            ):
                effect = dict(EFFECT, applies_to=key, advantage=advantage, disadvantage=disadvantage)
                ignored = dict(EFFECT, effect_id="other", applies_to="dex")
                fixture = scene(rule(resolution=test), effects=(effect, ignored), clues=(CLUE,))
                attempt = prepare(state(), fixture, SEARCH, 1)
                self.assertEqual((attempt.modifier, attempt.definition.resolution.dc.value), (modifier, 13))
                self.assertEqual([e.effect_id for e in attempt.effects], ["lens"])
                with patch("d20.expression.random.randrange", side_effect=[2, 14]) as dice:
                    entry = resolve(state(), attempt, fixture)
                    self.assertEqual(dice.call_count, len(faces))
                self.assertEqual((entry.faces, entry.rolls[0].total), (faces, kept + modifier + 2))
                self.assertEqual(entry.discoveries, ("mark",) if kept == 15 else ())

    def test_invalid_recorded_dice_are_not_replayable(self):
        fixture = scene(rule())
        with patch("d20.expression.random.randrange", return_value=9):
            entry = resolve(state(), prepare(state(), fixture, SEARCH, 1), fixture)
        for changes in (dict(faces=()), dict(faces=(10, 10)), dict(faces=(11,)), dict(rolls=()), dict(modifier=1)):
            with self.assertRaises(ValidationError):
                ExplorationEntry.parse_obj({**entry.dict(), **changes})

    def test_only_winning_instance_earned_private_clues_can_be_rendered(self):
        subjects = (subject(), subject(target="door", instance_id="door"))
        clues = (
            CLUE,
            dict(CLUE, clue_id="secret", definition_id="specific", visibility="dm", text="Hidden."),
            dict(CLUE, clue_id="door", definition_id="lock", instance_id="door", text="Later."),
            dict(CLUE, clue_id="earned", definition_id="specific", text="A seal."),
        )
        fixture = scene(
            rule(),
            rule("specific", resolution=dict(kind="automatic")),
            rule(target="door", definition_id="lock"),
            subjects=subjects,
            clues=clues,
        )
        with patch("d20.expression.random.randrange") as dice:
            entry = resolve(state(), prepare(state(), fixture, SEARCH, 1), fixture)
            dice.assert_not_called()
        known = fixture.copy(update={"discovered": entry.discoveries})
        self.assertEqual(entry.summary(known), "No check needed. A seal.")
        self.assertEqual(entry.discoveries, ("earned",))
        with self.assertRaises(Denied):
            entry.summary(fixture)
        with self.assertRaises(Denied):
            entry.copy(update={"actor_id": 4}).summary(known)
        with self.assertRaises(Denied):
            entry.copy(update={"discoveries": ("secret",)}).summary(known)


class CommandTests(IsolatedAsyncioTestCase):
    async def test_reject_untrusted_fields_ambiguous_actions_and_revocation(self):
        authority = SimpleNamespace(resolve=AsyncMock(return_value=GRANT))
        cog = registered_cog(self, authority)
        store = SimpleNamespace(play=AsyncMock(), authority=authority, transition=AsyncMock())
        cog.service.gameplay = GameplayService(store)
        complete = AsyncMock()
        cog.service.provider = SimpleNamespace(complete=complete)

        async def request(action, expected=UNSUPPORTED):
            inter = interaction()
            inter.id = 11
            await invoke(cog, "avrae-dm", inter, action=action)
            inter.followup.send.assert_awaited_once_with(expected, ephemeral=True)
            inter.channel.send.assert_not_awaited()

        for key in (
            "dc",
            "advantage",
            "effects",
            "modifier",
            "faces",
            "roll",
            "discoveries",
            "scene_id",
            "ability",
            "owner_id",
        ):
            complete.return_value = json.dumps({**SEARCH.dict(), key: 1})
            await request("Search the bookshelf")
        complete.return_value = SEARCH.json()
        for action in (
            "Search the door",
            "Search the bookshelf or door",
            "I search the bookshelf -adv",
            "Can I search the bookshelf?",
        ):
            await request(action)
        store.play.assert_not_awaited()
        fixture = scene(rule(resolution=dict(kind="automatic")), clues=(CLUE,))
        entry = resolve(state(), prepare(state(), fixture, SEARCH, 11), fixture)
        store.play.return_value = (entry, "A private seal.", None)
        store.transition.return_value = SimpleNamespace(
            scope=entry.scope,
            phase=entry.phase,
            actor_id=entry.actor_id,
            character_id=entry.character_id,
            status="sending",
            public_result=False,
        )
        authority.resolve.side_effect = [GRANT, GRANT, GRANT, replace(GRANT, character_id="other")]
        await request("Search the bookshelf", DENIAL)
        store.play.assert_awaited_once_with(ACTOR, GRANT, SEARCH, 11)
        self.assertNotIn("seal", repr(complete.await_args_list))
