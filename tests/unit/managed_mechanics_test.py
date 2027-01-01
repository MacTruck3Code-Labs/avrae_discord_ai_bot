"""Registered commands and controls, real offline bridge, scripted chat and disposable row doubles."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import patch

from ai_dm.combat import Encounter
from ai_dm.commands import DENIAL
from tests.selfhost.persistence import (
    A,
    B,
    HOST,
    OTHER,
    PEER,
    PLAYER,
    STUDY,
    arena,
    bridge_room,
    cited_encounter,
    imported_fixture,
    inspect_nearest,
    mapped_desk,
)
from tests.unit.managed_campaign_context_test import focused
from tests.unit.managed_coordinator_test import CoordinatorFixture, WritableRows, final, results
from tests.unit.managed_gameplay_tools_test import chat_call, transaction
from tests.unit.managed_tool_provider_test import batch

DICE = "d20.expression.random.randrange"


class Table(WritableRows):
    @classmethod
    def matches(cls, row, query):
        for field, value in query.items():
            if isinstance(value, dict) and "$in" in value:
                if row[field] not in value["$in"]:
                    return False
            elif not super().matches(row, {field: value}):
                return False
        return True

    async def update_one(self, query, update, **kwargs):
        row = next((r for r in self.rows if self.matches(r, query)), None)
        result = await super().update_one(query, update, **kwargs)
        if result.modified_count and "$addToSet" in update:
            discovered = update["$addToSet"]["discovered"]["$each"]
            row["discovered"] = tuple(dict.fromkeys((*row["discovered"], *discovered)))
        return result


@asynccontextmanager
async def atomic(db):
    before = {k: deepcopy(v.rows) for k, v in vars(db).items() if isinstance(v, Table)}
    try:
        async with transaction(db) as session:
            yield session
    except BaseException:
        for name, rows in before.items():
            getattr(db, name).rows = rows
        raise


def choose(kind, index=0, direction=None):
    def respond(body):
        data = results(body)
        if not data:
            return batch(chat_call("location"), chat_call("inventory" if kind == "item" else "combat"))
        if "legal_actions" not in data:
            return batch(chat_call("legal_actions", group="movement" if direction else "actions"))
        choices = [o for o in data["legal_actions"]["entries"] if o["kind"] == kind]
        if direction:
            choices = [o for o in choices if o["label"] == f"Move 5 ft {direction}"]
        if not choices:
            return final("unsupported")
        return final("propose", action_ref=choices[index]["action_ref"])

    return respond


def sentries():
    """Two real, separate NPCs of the same kind on the existing five-foot board."""
    scene = mapped_desk(A).dict()
    scene.update(public_result=False, party_map=None)
    ids = ("opal", "umber", "distant")
    for i, key in enumerate(ids):
        scene["targets"][i]["instance_id"] = key
        scene["grid"]["pieces"][2 + i]["actor"] = key
        scene["grid"]["threats"][i]["npc"] = key
    for view in (scene, *scene["others"]):
        facts = view["facts"]
        facts["subjects"] = tuple(
            dict(facts["subjects"][0], target="npc", label=label, instance_id=key)
            for label, key in zip(("Opal Mote", "Umber Mote"), ids[:2])
        )
        catalog = facts["manifest"]
        catalog.update(host=HOST.user_id)
        for source in catalog["sources"]:
            source.update(revision="first", excluded=False, compatible_with="2014")
        for rule in catalog["definitions"]:
            rule.update(
                target="npc",
                title=rule["definition_id"],
                page=4,
                source_revision="first",
                visibility="player",
                audit=None,
            )
    return Encounter.parse_obj(scene)


class MechanicsTests(CoordinatorFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name in vars(self.db):
            if name.startswith("dm_"):
                setattr(self.db, name, Table())
        for name in ("store", "interrupts"):
            tx = patch(f"ai_dm.database.{name}.transaction", atomic)
            tx.start()
            self.addCleanup(tx.stop)

    async def test_same_words_and_policy_follow_live_citation_spend_and_read_only_earned_evidence(self):
        self.add(bridge_room(A))
        self.add(bridge_room(B, 1, 14))
        self.respond = inspect_nearest
        with patch(DICE, side_effect=[10, 10]) as dice:
            for i, (who, label, dc) in enumerate(((PLAYER, "Filigree Octant", 10), (OTHER, "Gilded Nacre", 14))):
                text, view = await self.submit(STUDY, actor=who)
                self.assertIn(label, text)
                self.assertIn("scene action", text)
                self.assertEqual(len(self.posts), 4 * (i + 1))
                self.assertEqual(dice.call_count, i)
                self.assertEqual(list(results(self.posts[-1])), ["location", "context", "rules", "legal_actions"])
                inter = await self.click(view, who)
                inter.channel.send.assert_not_awaited()
                private = inter.followup.send.await_args.args[0]
                self.assertIn("Perception 12. " + ("Failure." if i else "Success."), private)
                self.assertEqual("Three etched waves." in private, not i)
                self.assertNotIn("Unseen watcher", private)
                self.assertNotIn("hairline", private)
                entry = self.db.dm_action_journal.rows[i]
                self.assertEqual(entry["subject"]["instance_id"], f"socket-{i}")
                self.assertEqual(entry["definition"]["resolution"]["dc"]["value"], dc)
                self.assertEqual(entry["modifier"], -1)
                self.assertEqual(entry["rolls"][0]["total"], 12)
                self.assertEqual(entry["costs"], (dict(resource_id="action", amount=1),))
                self.assertEqual(entry["discoveries"], () if i else ("secret",))
                self.assertFalse(self.db.dm_scenes.rows[i]["facts"]["action_available"])
                self.assertEqual(self.db.dm_outbox.rows[i]["status"], "delivered")
                self.assertEqual((await self.click(view, who)).followup.send.await_args.args[0], DENIAL)
                self.assertEqual(await self.submit(STUDY, actor=who), (DENIAL, None))
            for secret in ("Three etched", "hairline", "Unseen watcher", "pinned-limit", "Veiled", "socket-", '"dc"'):
                self.assertNotIn(secret, json.dumps(self.posts))
            self.respond = focused
            for who in (PLAYER, OTHER):
                text, view = await self.submit("What have I learned here?", actor=who, number=102)
                self.assertEqual("Three etched waves." in text, who == PLAYER)
                self.assertIsNone(view)
                self.assertNotIn("Unseen watcher", text)
                self.assertNotIn("hairline", text)
            self.assertNotIn("Three etched", json.dumps(self.posts[-3:]))
            self.assertEqual(dice.call_count, 2)
            self.assertEqual(len(self.db.dm_action_journal.rows), 2)

    async def test_rollback_after_draw_keeps_original_submission_reserved(self):
        self.add(bridge_room(A))
        self.respond = inspect_nearest
        _, first = await self.submit(STUDY)
        _, duplicate = await self.submit(STUDY)
        before = deepcopy(self.db.dm_scenes.rows)
        with patch(DICE, side_effect=[10]) as dice, patch.object(
            self.db.dm_action_journal, "replace_one", side_effect=RuntimeError
        ) as failure:
            for review in (first, duplicate):
                inter = await self.click(review)
                self.assertEqual(inter.followup.send.await_args.args[0], DENIAL)
                inter.channel.send.assert_not_awaited()
            self.assertEqual(await self.submit(STUDY), (DENIAL, None))
            dice.assert_called_once()
            failure.assert_awaited_once()
        self.assert_idle()
        self.assertEqual(self.db.dm_scenes.rows, before)
        self.assertEqual(len(self.db.dm_combat_submissions.rows), 2)

    async def test_review_rejects_changed_effect_and_expiry_during_transaction(self):
        self.add(bridge_room(A))
        self.respond = inspect_nearest
        _, first = await self.submit(STUDY)
        self.db.dm_scenes.rows[0]["effects"][0]["bonus"] = 3
        self.assertEqual((await self.click(first)).followup.send.await_args.args[0], DENIAL)
        _, expired = await self.submit(STUDY, number=105)
        with patch("ai_dm.mechanics.monotonic", side_effect=[0, 0, expired.deadline]) as clock:
            self.assertEqual((await self.click(expired)).followup.send.await_args.args[0], DENIAL)
            self.assertEqual(clock.call_count, 3)
        self.assert_idle()

    async def test_disclosure_lost_after_commit_blocks_private_clue_and_public_fallback(self):
        self.add(bridge_room(A))
        self.respond = inspect_nearest
        _, review = await self.submit(STUDY)
        transition = self.store.transition

        async def hide(*args, **kwargs):
            delivery = await transition(*args, **kwargs)
            self.db.dm_scenes.rows[0]["facts"]["subjects"][0]["visible"] = False
            return delivery

        with patch.object(self.store, "transition", side_effect=hide), patch(DICE, return_value=10) as dice:
            inter = await self.click(review)
            self.assertEqual(inter.followup.send.await_args.args[0], DENIAL)
            inter.channel.send.assert_not_awaited()
            self.assertEqual(await self.submit(STUDY), (DENIAL, None))
            dice.assert_called_once()
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)

    async def test_named_npcs_attack_exact_second_instance_with_cover_and_spend_once(self):
        self.add(sentries())
        self.respond = choose("attack", index=1)
        text, view = await self.submit("Aim my charged weapon at the darker of those two.")
        self.assertIn("Umber Mote", text)
        self.assertNotIn("goblin", json.dumps(self.posts).lower())
        with patch(DICE, side_effect=[14, 3]) as dice:
            inter = await self.click(view)
            self.assertIn("Attack roll: 19", inter.followup.send.await_args.args[0])
            inter.channel.send.assert_not_awaited()
            await self.click(view)
            self.assertEqual(dice.call_count, 2)
        (entry,) = self.db.dm_action_journal.rows
        self.assertEqual(entry["request"]["instance_id"], "umber")
        self.assertEqual(entry["geometry"]["aim"]["cover"], "half")
        self.assertEqual([t["hp"] for t in self.db.dm_combat_state.rows[0]["targets"]], [40, 36, 40])
        self.assertFalse(self.db.dm_combat_state.rows[0]["turns"]["action"])
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["counters"][0]["value"], 0)

    async def test_named_npc_burst_uses_exact_center_and_approved_area(self):
        self.add(sentries())
        self.respond = choose("cast")
        text, view = await self.submit("Ignite the ground around the darker sentry.")
        self.assertIn("Umber Mote", text)
        with patch(DICE, side_effect=[1] * 8 + [11, 15, 2]) as dice:
            inter = await self.click(view)
            self.assertIn("rolled 16 fire damage", inter.followup.send.await_args.args[0])
            self.assertEqual(dice.call_count, 11)
        (entry,) = self.db.dm_action_journal.rows
        self.assertEqual(entry["geometry"]["aim"]["target"], (10, 6))
        self.assertEqual(len(entry["impacts"]), 3)
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["slots"]["3"], 0)

    async def test_mapped_movement_spends_rough_cost_and_rejects_changed_path(self):
        data = mapped_desk(A).dict()
        data["grid"]["terrain"] += (dict(cell=(2, 5), kind="rough"),)
        chart = data["party_map"]
        chart["rows"] = tuple("..^......." if i == 3 else row for i, row in enumerate(chart["rows"]))
        self.add(Encounter.parse_obj(data))
        self.respond = choose("move", direction="north")
        text, view = await self.submit("Take one step toward the top of the chart.")
        self.assertIn("10 ft of movement", text)
        grid = self.db.dm_combat_state.rows[0]["grid"]
        grid["terrain"][1]["kind"] = "wall"
        self.assertEqual((await self.click(view)).followup.send.await_args.args[0], DENIAL)
        self.assert_idle()
        self.assertIsNone((await self.submit("Take the same step.", number=102))[1])
        self.db.dm_combat_state.rows[0]["grid"]["terrain"][1]["kind"] = "rough"
        _, view = await self.submit("Take the same step.", number=103)
        result = await self.click(view)
        self.assertIn("moved 5 feet and spent 10", result.followup.send.await_args.args[0])
        self.assertEqual(self.db.dm_combat_state.rows[0]["turns"]["movement"], 10)
        self.assertEqual(self.db.dm_combat_state.rows[0]["grid"]["pieces"][0]["cell"], (2, 5))
        await self.click(view)
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)

    async def test_tactical_step_preserves_opportunity_choice_until_decline(self):
        self.add(arena(A, "2014"))
        self.respond = choose("move", direction="north")
        _, view = await self.submit("Back away from them toward the top edge.")
        inter = await self.click(view)
        self.assertNotEqual(inter.followup.send.await_args.args[0], DENIAL)
        self.assertTrue(self.db.dm_campaigns.rows[0]["pending"])
        self.assertEqual(self.db.dm_combat_state.rows[0]["turns"]["movement"], 20)
        _, controls = await self.submit("Check my reaction", actor=PEER, number=102)
        self.assertEqual([b.label for b in controls.children], ["Opportunity", "Decline"])
        result = await self.click(controls, PEER, index=1)
        self.assertNotEqual(result.followup.send.await_args.args[0], DENIAL)
        self.assertIsNone(self.db.dm_campaigns.rows[0]["pending"])
        self.assertEqual(self.db.dm_combat_state.rows[0]["turns"]["movement"], 15)

    async def test_only_current_equipped_attuned_conduit_can_pay_and_shield_is_preserved(self):
        scene, item = imported_fixture(701)
        actor = self.add(cited_encounter(scene).copy(update={"public_result": False}))
        self.db.dm_character_state.rows[1]["sheet"].update(slots={"1": 1}, max_slots={"1": 1})
        gear = dict(item.dict(), offered=False, equipped=True, attuned=False)
        self.db.dm_inventory.rows.append(gear)
        self.respond = choose("item")
        words = "Discharge my equipped focus at my practice opponent."
        self.assertIsNone((await self.submit(words, actor=actor))[1])
        gear["attuned"] = True
        text, review = await self.submit(words, actor=actor, number=102)
        self.assertIn("Reed Rod", text)
        self.assertIn("item charge", text)
        data = results(self.posts[-1])
        option = next(o for o in data["legal_actions"]["entries"] if o["kind"] == "item")
        self.assertEqual(option["item_ref"], data["inventory"]["entries"][0]["ref"])
        gear["instance_id"] = "replacement"
        self.assertEqual((await self.click(review, actor)).followup.send.await_args.args[0], DENIAL)
        self.assert_idle()
        _, review = await self.submit(words, actor=actor, number=103)
        with patch(DICE, side_effect=[12]) as dice:
            result = await self.click(review, actor)
            self.assertIn("Charges remaining 1/2", result.followup.send.await_args.args[0])
            self.assertEqual(self.db.dm_inventory.rows[0]["charges"], 1)
            self.assertEqual(self.db.dm_action_journal.rows[0]["choices"], ("shield", "decline"))
            self.assertEqual(self.db.dm_character_state.rows[1]["sheet"]["slots"]["1"], 1)
            await self.click(review, actor)
            self.assertEqual(await self.submit(words, actor=actor, number=103), (DENIAL, None))
            dice.assert_called_once()
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)
        self.assertEqual(self.db.dm_inventory.rows[0]["charges"], 1)

    async def test_approved_burst_on_named_npc_waits_for_player_then_resolves_once(self):
        raw = cited_encounter(imported_fixture(702)[0]).dict()
        raw.update(public_result=False, party_map=None)
        for view in (raw, *raw["others"]):
            view["facts"]["subjects"][0].update(target="npc", label="Carmine Murmuration")
            for rule in view["facts"]["manifest"]["definitions"]:
                if rule["target"] == "goblin":
                    rule["target"] = "npc"
        actor = self.add(Encounter.parse_obj(raw))
        peer = type(actor)(actor.guild_id, actor.channel_id, PEER.user_id)
        self.respond = choose("cast")
        text, view = await self.submit("Set the distant flock ablaze.", actor=actor)
        self.assertIn("Reed Flare", text)
        self.assertIn("Carmine Murmuration", text)
        self.assertNotIn("goblin", json.dumps(self.posts).lower())
        first = await self.click(view, actor)
        self.assertIn("Waiting for a decision", first.followup.send.await_args.args[0])
        self.assertTrue(self.db.dm_campaigns.rows[0]["pending"])
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["slots"]["3"], 1)
        _, buttons = await self.submit("Check my reaction", actor=peer, number=102)
        self.assertEqual([b.label for b in buttons.children], ["Counterspell", "Decline"])
        with patch(DICE, side_effect=[1] * 8 + [12]) as dice:
            inter = await self.click(buttons, peer, index=1)
            self.assertIn("Decision recorded", inter.followup.send.await_args.args[0])
            await self.click(buttons, peer, index=1)
            await self.click(view, actor)
            self.assertEqual(dice.call_count, 9)
        self.assertEqual(len(self.db.dm_action_journal.rows), 2)
        self.assertEqual(self.db.dm_action_journal.rows[-1]["outcome"], "blast")
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["slots"]["3"], 0)
        self.assertEqual(self.db.dm_character_state.rows[1]["sheet"]["slots"]["3"], 1)
        self.assertFalse(self.db.dm_campaigns.rows[0]["pending"])

    async def test_rolled_back_item_charge_and_attack_cannot_be_paid_again_by_either_interaction(self):
        scene, item = imported_fixture(701)
        actor = self.add(cited_encounter(scene).copy(update={"public_result": False}))
        self.db.dm_inventory.rows.append(dict(item.dict(), offered=False, equipped=True, attuned=True))
        self.respond = choose("item")
        text = "Strike my opponent with the focus in my hand."
        _, review = await self.submit(text, actor=actor)
        _, other = await self.submit(text, actor=actor, number=102)
        with patch(DICE, side_effect=[0]) as dice, patch.object(
            self.db.dm_action_journal, "replace_one", side_effect=RuntimeError
        ) as failure:
            self.assertEqual((await self.click(review, actor)).followup.send.await_args.args[0], DENIAL)
            failure.assert_awaited_once()
            self.component_id -= 1
            self.assertEqual((await self.click(other, actor)).followup.send.await_args.args[0], DENIAL)
            self.assertEqual(await self.submit(text, actor=actor), (DENIAL, None))
            self.assertEqual(await self.submit(text, actor=actor, number=self.component_id), (DENIAL, None))
            dice.assert_called_once()
        self.assert_idle()
        self.assertEqual(self.db.dm_inventory.rows[0]["charges"], 2)
        self.assertTrue(self.db.dm_combat_state.rows[0]["turns"]["action"])

    async def test_unsupported_or_changed_scene_and_untrusted_proposal_cannot_draw(self):
        self.add(bridge_room(A))
        for field in ("roll", "dc", "modifier", "approved", "instance_id", "costs", "choice"):

            def injected(body):
                reply = json.loads(inspect_nearest(body))
                message = reply["choices"][0]["message"]
                if "content" in message:
                    decision = json.loads(message["content"])
                    decision["choice"][field] = 12
                    message["content"] = json.dumps(decision)
                return json.dumps(reply)

            self.respond = injected
            self.assertEqual(await self.submit(STUDY), (DENIAL, None))
        self.respond = inspect_nearest
        _, view = await self.submit(STUDY)
        self.db.dm_scenes.rows[0]["facts"]["subjects"][0]["distance"] = 7
        self.assertEqual((await self.click(view)).followup.send.await_args.args[0], DENIAL)
        self.assert_idle()

    async def test_automatic_and_impossible_named_checks_cannot_roll_or_spend_an_unapproved_cost(self):
        from ai_dm.exploration import Scene

        for scope, result in ((A, "automatic"), (B, "impossible")):
            data = bridge_room(scope).dict()
            data["facts"]["manifest"]["definitions"][0].update(timing="free", resolution=dict(kind=result))
            self.add(Scene.parse_obj(data))
        self.respond = choose("explore")
        text, view = await self.submit(STUDY)
        self.assertIn("no action cost", text)
        message = await self.click(view)
        self.assertIn("No check needed. Three etched waves.", message.followup.send.await_args.args[0])
        self.assertTrue(self.db.dm_scenes.rows[0]["facts"]["action_available"])
        self.assertFalse(self.db.dm_action_journal.rows[0]["rolls"])
        self.respond = lambda body: (
            batch(chat_call("legal_actions")) if not results(body) else final("read", call_id="legal_actions")
        )
        preview, controls = await self.submit("What could I try?", actor=OTHER)
        self.assertIsNone(controls)
        self.assertNotIn("Filigree Octant", preview)
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)
