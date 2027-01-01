"""Registered /avrae-dm, real service and adapter, disposable rows and chat/Discord doubles."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from ai_dm.commands import DENIAL, DM_PENDING, verify_managed_registration
from ai_dm.database.models import Character
from ai_dm.database.store import Store
from ai_dm.integrations.provider import ChatCompletions
from ai_dm.integrations.tool_calls import ToolLimits
from ai_dm.inventory import Item
from scripts.selfhost.bootstrap import bind_store
from tests.selfhost.persistence import (
    A,
    B,
    OTHER,
    PEER,
    PLAYER,
    RULES,
    beyond_pc,
    combat_encounter,
    imported_fixture,
    initiative_encounter,
    reaction_scene,
)
from tests.unit.managed_commands_test import interaction, invoke, registered_cog
from tests.unit.managed_gameplay_tools_test import GameplayFixture, Rows, chat_call, object_scene, transaction
from tests.unit.managed_tool_provider_test import answer, batch


class WritableRows(Rows):
    """Small Mongo stand-in covering the updates used by combat and delivery."""

    async def find_one(self, query, projection=None, *, session):
        if session is None:
            # The final public visibility read is independent of the earlier transaction.
            return deepcopy(next((row for row in self.rows if self.matches(row, query)), None))
        return await super().find_one(query, projection, session=session)

    async def insert_one(self, row, *, session):
        assert session.active
        if "_id" in row and any(r["_id"] == row["_id"] for r in self.rows):
            raise ValueError("duplicate submission")
        self.rows.append(deepcopy(row))
        return SimpleNamespace(inserted_id=len(self.rows))

    async def replace_one(self, query, row, *, session):
        assert session.active
        if "_id" in query:
            index = query["_id"] - 1
        else:
            index = next(i for i, r in enumerate(self.rows) if self.matches(r, query))
        self.rows[index] = deepcopy(row)
        return SimpleNamespace(matched_count=1)

    async def find_one_and_update(self, query, update, *, session, **kwargs):
        assert session.active
        for row in self.rows:
            if self.matches(row, query):
                for key, value in update.get("$inc", {}).items():
                    row[key] += value
                for key, value in update.get("$set", {}).items():
                    path = key.split(".")
                    obj = row
                    for field in path[:-1]:
                        obj = obj[int(field) if field.isdigit() else field]
                    obj[path[-1]] = deepcopy(value)
                return deepcopy(row)

    async def update_one(self, *args, **kwargs):
        matched = int(await self.find_one_and_update(*args, **kwargs) is not None)
        return SimpleNamespace(matched_count=matched, modified_count=matched)


def final(kind, **fields):
    return answer(json.dumps({"choice": {"kind": kind, **fields}}))


def results(body):
    return {m["tool_call_id"]: json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"}


def answer_from(tool):
    def respond(body):
        if not results(body):
            return batch(chat_call(tool))
        return final("read", call_id=tool)

    return respond


def propose(body, kind="propose"):
    data = results(body)
    if not data:
        return batch(chat_call("location"), chat_call("spellbook"))
    if "legal_actions" not in data:
        return batch(chat_call("legal_actions"))
    target = data["location"]["entries"][0]["ref"]
    option = next(o for o in data["legal_actions"]["entries"] if o["target_ref"] == target)
    return final(kind, action_ref=option["action_ref"])


ACTION = "Let the little raider be the epicentre of my blazing sphere!"


class CoordinatorFixture(GameplayFixture):
    async def asyncSetUp(self):
        for table in (*vars(self.db), "dm_outbox", "dm_sourcebooks"):
            if table.startswith("dm_"):
                setattr(self.db, table, WritableRows())
        self.cog = registered_cog(self)
        self.cog.bot.mdb = self.db
        self.posts = []
        self.component_id = 300
        self.respond = propose
        self.open = patch.object(Store, "open", return_value=self.store)
        self.open.start()
        self.addCleanup(self.open.stop)
        tx = patch("ai_dm.database.interrupts.transaction", transaction)
        tx.start()
        self.addCleanup(tx.stop)
        await bind_store(self.cog.bot, tool_provider=ChatCompletions("offline", self.post))
        verify_managed_registration(self.cog.bot)

    async def post(self, body):
        self.assertFalse(self.db.active)
        self.posts.append(body)
        return self.respond(body)

    async def submit(self, text=ACTION, *, actor=PLAYER, number=101, fail=False):
        inter = interaction(actor)
        inter.id = number
        if fail:
            inter.followup.send.side_effect = RuntimeError("private failure")
        await invoke(self.cog, "avrae-dm", inter, action=text)
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        inter.channel.send.assert_not_awaited()
        args = inter.followup.send.await_args
        self.assertTrue(args.kwargs["ephemeral"])
        return args.args[0], args.kwargs.get("view")

    async def click(self, view, actor=PLAYER, *, index=0, forged=False, fail=False):
        inter = interaction(actor)
        self.component_id += 1
        inter.id = self.component_id
        button = view.children[index]
        inter.data = SimpleNamespace(custom_id="different" if forged else button.custom_id)
        if fail:
            inter.followup.send.side_effect = RuntimeError("private failure")
        await button.callback(inter)
        self.assertTrue(inter.followup.send.await_args.kwargs["ephemeral"])
        return inter

    def assert_idle(self):
        self.assertEqual(self.db.dm_campaigns.rows[0]["revision"], 2)
        self.assertFalse(self.db.dm_action_journal.rows)
        self.assertFalse(self.db.dm_outbox.rows)
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["slots"]["3"], 1)


class CoordinatorTests(CoordinatorFixture):
    async def test_question_and_spend_use_same_tools_but_only_confirmation_runs_avrae_once(self):
        self.add(combat_encounter(A).copy(update={"public_result": False}))
        self.respond = lambda body: propose(body, "preview")
        text, view = await self.submit("Would a blast centred there cost me anything?", number=100)
        self.assertIn("level 3 slot", text)
        self.assertIsNone(view)
        self.assert_idle()
        self.respond = propose
        text, view = await self.submit()
        self.assertIn("Fireball", text)
        self.assertEqual(self.posts[-1]["messages"][1]["content"], ACTION)
        self.assertEqual(len(self.posts), 6)
        for secret in ("dex_save", "hidden", "SecretPeer", "instance_id", "max_distance", "character_id"):
            self.assertNotIn(secret, json.dumps(self.posts))
        for actor in (PEER, OTHER):
            self.assertEqual((await self.click(view, actor)).followup.send.await_args.args[0], DENIAL)
        await self.click(view, forged=True)
        self.assert_idle()
        self.assertFalse(self.db.dm_combat_submissions.rows)
        with patch("d20.expression.random.randrange", side_effect=[1] * 8 + [10, 15]) as dice:
            inter = await self.click(view)
            self.assertIn("rolled 16 fire damage", inter.followup.send.await_args.args[0])
            inter.channel.send.assert_not_awaited()
            await self.click(view)
            self.assertEqual(await self.submit(), (DENIAL, None))
            self.assertEqual(dice.call_count, 10)
        self.assertEqual(len(self.posts), 6)
        self.assertEqual(self.db.dm_character_state.rows[0]["sheet"]["slots"]["3"], 0)
        self.assertEqual(self.db.dm_campaigns.rows[0]["revision"], 3)
        self.assertEqual([t["hp"] for t in self.db.dm_combat_state.rows[0]["targets"]], [32, 36, 40])
        (entry,) = self.db.dm_action_journal.rows
        self.assertEqual((entry["interaction_id"], entry["subject"]["instance_id"]), (101, "aim"))
        self.assertEqual([r["status"] for r in self.db.dm_outbox.rows], ["delivered"])

    async def test_dynamic_private_count_cross_scope_and_no_provider(self):
        self.add()
        self.add(scope=B)
        for scope, actor, quantity in ((A, PLAYER, 7), (A, PLAYER, 8), (B, OTHER, 91)):
            item = Item(
                scope=scope,
                rules=RULES,
                owner_id=actor.user_id,
                character_id="same",
                instance_id=f"stack-{quantity}",
                definition_id="pin",
                version="v1",
                kind="arrows",
                offered=False,
                quantity=quantity,
            )
            self.db.dm_inventory.rows.append(item.dict())

        def count(body):
            data = results(body)
            if not data:
                return batch(chat_call("character"), chat_call("inventory"))
            kind = data["inventory"]["entries"][0]["kind"]
            return final("read", call_id="inventory", count=kind)

        self.respond = count
        action = "How well stocked am I for another volley?"
        for who, total in ((PLAYER, 15), (OTHER, 91)):
            self.assertEqual(await self.submit(action, actor=who), (f"Arrows: {total}", None))
        self.assertNotIn('"quantity": 91', json.dumps(self.posts[:2]))
        self.assertEqual(await self.submit("How many arrows do I have?"), ("Arrows: 15", None))
        await self.submit(action, fail=True)
        await bind_store(self.cog.bot)
        self.assertEqual(await self.submit(action), (DM_PENDING, None))
        self.assertEqual(len(self.posts), 6)
        self.assert_idle()

    async def test_equal_labels_and_exact_instance_preflight_never_guess_a_noun(self):
        self.add(object_scene(A, ("Pale Lens", "Pale Lens"), (2, 2)))
        self.add(object_scene(B, ("Crimson Lens", "Pale Lens"), (3, 2)))
        text, view = await self.submit("Use my loupe on that pale glass")
        self.assertIn("Which target", text)
        self.assertIsNone(view)
        text, view = await self.submit("I'd like to learn what the red glass hides", actor=OTHER)
        self.assertIn("Crimson Lens", text)
        self.assertIn("Confirm this action", text)
        self.assertIsNotNone(view)
        for secret in ("Veiled Reliquary", "internal-", "trellis"):
            self.assertNotIn(secret, json.dumps(self.posts))
        self.assert_idle()

    async def test_failure_budget_unsupported_and_unissued_references(self):
        self.add(combat_encounter(A))
        for payload in (
            answer("success"),
            final("propose", action_ref="a" * 24),
            final("read", call_id="inventory"),
            final("propose", action_ref="a" * 24, approved=True),
        ):
            self.respond = lambda body: payload
            self.assertEqual(await self.submit(), (DENIAL, None))
        self.respond = lambda body: final("unsupported")
        self.assertIn("can’t resolve", (await self.submit())[0])
        self.respond = lambda body: batch(chat_call("location"), chat_call("spellbook"))
        service = self.cog.service
        service.coordinator = replace(service.coordinator, limits=ToolLimits(max_calls=1))
        self.assertEqual(await self.submit(), (DENIAL, None))
        self.assertEqual(len(self.posts), 6)

        async def slow(body):
            await asyncio.sleep(1)
            return final("unsupported")

        for post in (slow, AsyncMock(side_effect=RuntimeError("private transport detail"))):
            service.coordinator = replace(
                service.coordinator, provider=ChatCompletions("offline", post), limits=ToolLimits(timeout_seconds=0.02)
            )
            self.assertEqual(await self.submit(), (DENIAL, None))
        self.assert_idle()

    async def test_stale_at_delivery_or_confirmation_and_changed_rule_or_target(self):
        self.add(combat_encounter(A))
        campaign = self.db.dm_campaigns.rows[0]

        def stale(body):
            if results(body):
                campaign["revision"] += 1
                return final("read", call_id="character")
            return batch(chat_call("character"))

        self.respond = stale
        self.assertEqual(await self.submit(), (DENIAL, None))
        campaign["revision"] = 2
        self.respond = propose
        _, view = await self.submit()
        campaign["revision"] = 3
        self.assertEqual((await self.click(view)).followup.send.await_args.args[0], DENIAL)
        campaign["revision"] = 2
        _, view = await self.submit()
        old = self.db.dm_character_state.rows.pop(0)
        self.assertEqual((await self.click(view)).followup.send.await_args.args[0], DENIAL)
        self.assertEqual(await self.submit(), (DENIAL, None))
        self.db.dm_character_state.rows.insert(0, old)
        self.assertFalse(self.db.dm_combat_submissions.rows)

        for n, change in enumerate(("rule", "target", "slots"), 110):
            _, view = await self.submit(number=n)
            encounter = self.db.dm_combat_state.rows[0]
            sheet = old["sheet"]
            if change == "rule":
                encounter["facts"]["manifest"]["definitions"][0]["max_distance"] = 149
            elif change == "target":
                encounter["facts"]["subjects"][0]["instance_id"] = "replacement"
                encounter["targets"][0]["instance_id"] = "replacement"
            else:
                sheet["slots"]["3"] = 0
            self.assertEqual((await self.click(view)).followup.send.await_args.args[0], DENIAL)
            sheet["slots"]["3"] = 1
            self.assert_idle()
        self.assertEqual(len(self.db.dm_combat_submissions.rows), 6)
        before = len(self.posts)
        self.assertEqual(await self.submit(number=110), (DENIAL, None))
        self.assertEqual(len(self.posts), before)

    async def test_failed_private_review_cancel_expiry_and_uncertain_delivery(self):
        self.add(combat_encounter(A).copy(update={"public_result": False}))
        _, failed = await self.submit(fail=True)
        await self.click(failed)
        _, expired = await self.submit(number=102)
        expired.deadline = 0
        await self.click(expired)
        preview, controls = await self.submit("Could I clear the field without hurting anyone?", number=103)
        self.assertIn("Nothing was spent", preview)
        self.assertIsNone(controls)
        _, cancelled = await self.submit(number=105)
        await self.click(cancelled, index=1)
        await self.click(cancelled)
        self.assert_idle()
        self.assertFalse(self.db.dm_combat_submissions.rows)
        _, active = await self.submit(number=104)
        with patch("d20.expression.random.randrange", side_effect=[1] * 8 + [10, 15]):
            inter = await self.click(active, fail=True)
        inter.channel.send.assert_not_awaited()
        self.assertEqual(self.db.dm_outbox.rows[0]["status"], "uncertain")
        self.assertEqual(await self.submit(number=104), (DENIAL, None))
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)

    async def test_pending_reaction_stops_exchange_until_responder_chooses(self):
        self.add(reaction_scene(A, "2014", public=False))
        _, review = await self.submit()
        self.assertIsNotNone(review)
        inter = await self.click(review)
        self.assertNotEqual(inter.followup.send.await_args.args[0], DENIAL)
        self.assertIsNotNone(self.db.dm_campaigns.rows[0]["pending"])
        (entry,) = self.db.dm_action_journal.rows
        self.assertTrue(entry["waiting"])
        self.assertFalse(entry["rolls"])
        self.assertEqual(await self.submit(number=102), (DENIAL, None))
        _, controls = await self.submit("Check my reaction", actor=PEER, number=103)
        self.assertIn("Counterspell", [b.label for b in controls.children])
        self.assertEqual(len(self.posts), 3)
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)

    async def test_rules_query_depends_on_live_location_and_hides_unearned_facts(self):
        def citation(body):
            data = results(body)
            if not data:
                return batch(chat_call("location"), chat_call("history"))
            if "rules" not in data:
                nearest = min(data["location"]["entries"], key=lambda r: r["distance_ft"])
                return batch(chat_call("rules", mode="title", query=nearest["label"]))
            return final("read", call_id="rules")

        self.respond = citation
        action = "Which passage applies to the closest curiosity?"
        for scope, distances, label in ((A, (3, 5), "Ivory Iris"), (B, (4, 2), "Paper Orrery")):
            actor = self.add(object_scene(scope, ("Ivory Iris", "Paper Orrery"), distances))
            text, view = await self.submit(action, actor=actor)
            self.assertIsNone(view)
            self.assertIn(f"Examine {label}", text)
            self.assertIn("specific rule", text)
            self.assertIn("folio r1", text)
            self.assertNotIn("trellis", json.dumps(self.posts))
            self.assertNotIn("Veiled", json.dumps(self.posts))
        self.assertEqual(len(self.posts), 6)
        self.assert_idle()

    async def test_public_result_uses_original_submission_and_never_discloses_private_rolls(self):
        self.add(combat_encounter(A).copy(update={"public_result": True}))
        _, review = await self.submit()
        with patch("d20.expression.random.randrange", side_effect=[1] * 8 + [10, 15]):
            inter = await self.click(review)
        inter.channel.send.assert_awaited_once()
        public = inter.channel.send.await_args.args[0]
        self.assertIn("Fireball", public)
        for protected in ("16", "slot", ACTION, "hidden"):
            self.assertNotIn(protected, public)
        self.assertEqual([r["status"] for r in self.db.dm_outbox.rows], ["delivered", "delivered"])

    async def test_exact_combat_command_keeps_legacy_admission_and_skips_provider(self):
        self.add(combat_encounter(A).copy(update={"public_result": False}))
        with patch("d20.expression.random.randrange", side_effect=[1] * 8 + [10, 15]):
            text, view = await self.submit("I cast Fireball at the goblin.")
        self.assertIn("rolled 16 fire damage", text)
        self.assertIsNone(view)
        self.assertFalse(self.posts)
        self.assertEqual(len(self.db.dm_action_journal.rows), 1)

    async def test_import_grammar_cannot_swallow_an_unfamiliar_paraphrase(self):
        self.add(combat_encounter(A))
        text, view = await self.submit("Cast a fiery sphere at the goblin")
        self.assertIn("Fireball", text)
        self.assertIsNotNone(view)
        self.assert_idle()
        self.assertFalse(self.db.dm_combat_submissions.rows)
        scene, _ = imported_fixture(701)
        actor = self.add(scene.copy(update={"public_result": False}))
        text, _ = await self.submit("Cast Reed Flare at the goblin", actor=actor, number=102)
        self.assertNotEqual(text, DENIAL)
        self.assertEqual(len(self.posts), 3)
        (entry,) = self.db.dm_action_journal.rows
        self.assertEqual(entry["root"]["request"]["kind"], "import_spell")

    async def test_revocation_during_tool_round_stops_disclosure_and_cancellation_propagates(self):
        self.add(combat_encounter(A))
        before = deepcopy(self.db.dm_character_state.rows)

        def revoke(body):
            self.db.dm_character_state.rows.pop(0)
            return batch(chat_call("character"))

        self.respond = revoke
        self.assertEqual(await self.submit(), (DENIAL, None))
        self.assertEqual(len(self.posts), 1)
        self.assertNotIn("Yalven", json.dumps(self.posts))
        self.db.dm_character_state.rows = before

        def cancel(body):
            raise asyncio.CancelledError()

        self.respond = cancel
        # disnake catches cancellation from the callback and flags the invocation.
        inter = interaction(PLAYER)
        await invoke(self.cog, "avrae-dm", inter, action=ACTION)
        self.assertTrue(inter.command_failed)
        inter.followup.send.assert_not_awaited()
        inter.channel.send.assert_not_awaited()
        self.assert_idle()

    async def test_movement_and_bonus_questions_report_current_budgets(self):
        self.add(initiative_encounter(A))
        self.respond = answer_from("combat")
        self.assertEqual(
            await self.submit("How much farther can I get this turn?"),
            ("Round 1. Your turn. Action available. Bonus action available. Movement 20 ft remaining.", None),
        )
        self.db.dm_combat_state.rows[0]["turns"].update(action=False, bonus=False, movement=0, round_num=4, events=())
        self.assertEqual(
            await self.submit("Did I already use my bonus action?", number=102),
            ("Round 4. Your turn. Action spent. Bonus action spent. Movement 0 ft remaining.", None),
        )
        self.assert_idle()

    async def test_partial_combat_read_keeps_unknown_budgets_distinct_from_spent(self):
        self.add(combat_encounter(A))
        self.respond = answer_from("combat")
        self.assertEqual(
            await self.submit("Can I still move or use a bonus action?"),
            ("Round unknown. Your turn. Action available. Bonus action unknown. Movement unknown.", None),
        )
        self.assert_idle()

    async def test_off_turn_read_hides_active_seat_budgets_from_player_and_model(self):
        self.add(initiative_encounter(A))
        self.respond = answer_from("combat")
        self.assertEqual(
            await self.submit("How much movement and bonus action time do I have?", actor=PEER),
            ("Round 1. It isn’t your turn.", None),
        )
        data = results(self.posts[-1])["combat"]
        self.assertIs(data["own_turn"], False)
        for field in ("movement_ft", "action_remaining", "bonus_remaining"):
            self.assertIsNone(data[field])
        self.assert_idle()

    async def test_private_gear_read_shows_equipment_and_remaining_charges(self):
        self.add()
        for key, equipped, charges, actor in (("a", True, 3, PLAYER), ("b", False, 0, PLAYER), ("c", True, 17, PEER)):
            item = Item(
                scope=A,
                rules=RULES,
                owner_id=actor.user_id,
                character_id="same" if actor == PLAYER else "friend",
                instance_id=f"private-{key}",
                definition_id="internal-pin",
                version="v1",
                kind="gear",
                quantity=1,
                slot="hand",
                equipped=equipped,
                offered=False,
                max_charges=20,
                charges=charges,
            )
            self.db.dm_inventory.rows.append(item.dict())
        self.respond = answer_from("inventory")
        before = deepcopy(self.db.dm_inventory.rows)
        question = "Which gear is equipped and how many charges remain?"
        self.assertEqual(
            await self.submit(question),
            ("Gear × 1 • equipped • charges remaining 3\nGear × 1 • unequipped • charges remaining 0", None),
        )
        data = results(self.posts[-1])["inventory"]
        self.assertEqual([item["charges"] for item in data["entries"]], [3, 0])
        for hidden in ("private-", "internal-pin", "friend"):
            self.assertNotIn(hidden, json.dumps(self.posts))
        await self.submit(question, number=102, fail=True)
        self.assertEqual(before, self.db.dm_inventory.rows)
        self.assert_idle()

    async def test_private_spellbook_distinguishes_zero_and_unknown_levels_and_preparation(self):
        row = beyond_pc().dict()
        row["staged"]["beyond"]["spells"] = [
            dict(name="Paper Wing", strict=False, prepared=True, level=0),
            dict(name="Silver Mist", strict=False, prepared=False, level=2),
            dict(name="Ebon Tracery", strict=False, prepared=True),
        ]
        self.add(pc=Character.parse_obj(row))
        self.respond = answer_from("spellbook")
        text, view = await self.submit("Which spells are prepared and what levels are they?")
        self.assertIsNone(view)
        self.assertEqual(
            text.splitlines(),
            [
                "Level 1 slots 1/4",
                "Level 2 slots 0/3",
                "Paper Wing • level 0 • prepared",
                "Silver Mist • level 2 • not prepared",
                "Ebon Tracery • level unknown • prepared",
            ],
        )
        self.assertNotIn("beyond-123", json.dumps(self.posts))
        self.assertFalse(self.db.dm_action_journal.rows)

    async def test_legal_action_read_describes_types_without_references(self):
        self.add(combat_encounter(A))
        self.respond = answer_from("legal_actions")
        text, view = await self.submit("What are my options here?")
        self.assertIsNone(view)
        self.assertEqual(
            text.splitlines(), ["Preview • Cast • Fireball — goblin", "Preview • Attack • Spark Lance — goblin"]
        )
        self.assert_idle()

    async def test_location_read_reports_unknown_distance_without_hidden_subjects(self):
        self.add(object_scene(A, ("Paper Lens", "Iron Orb"), (None, 0)))
        self.respond = answer_from("location")
        text, view = await self.submit("How far away are the things I can see?")
        self.assertIsNone(view)
        self.assertEqual(text.splitlines(), ["Paper Lens (distance unknown)", "Iron Orb (0 ft)"])
        self.assert_idle()
