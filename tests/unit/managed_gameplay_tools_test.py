"""T07/T08/T29. Real Store readers, synthetic rows and an in-process chat transport."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from ai_dm.combat import Encounter
from ai_dm.database.models import CampaignState, Character
from ai_dm.database.store import Store
from ai_dm.exploration import Scene, prepare
from ai_dm.gameplay_payloads import Empty, Page, Proposal
from ai_dm.gameplay_tools import GameplayTools
from ai_dm.integrations.avrae import import_local
from ai_dm.integrations.provider import ChatCompletions, Request
from ai_dm.integrations.tool_calls import ToolCall, ToolError, result_message
from ai_dm.inventory import Item
from ai_dm.permissions import Actor, Denied, authorize
from tests.selfhost.persistence import (
    A,
    B,
    HOST,
    OTHER,
    PEER,
    PLAYER,
    RULES,
    beyond_pc,
    cited_encounter,
    cited_scene,
    exploration_scene,
    imported_fixture,
    local_pc,
    mapped_desk,
)
from tests.unit.managed_commands_test import interaction, invoke, registered_cog
from tests.unit.managed_tool_provider_test import answer, batch, call


def object_scene(scope, labels, distances):
    """Two visible instances and a closer, undisclosed one. All mechanics come from the catalog."""
    subjects, definitions = [], []
    for index, (label, distance) in enumerate(zip((*labels, "Veiled Reliquary"), (*distances, 1), strict=True)):
        instance = f"internal-{index}"
        subjects.append(
            dict(
                target="object",
                label=label,
                instance_id=instance,
                distance=distance,
                eligible=True,
                visible=index != 2,
                discretionary_allowed=False,
            )
        )
        definitions.append(
            dict(
                rules=RULES,
                definition_id=f"examine-{index}",
                version="v1",
                source_id="folio",
                locator="study",
                layer="specific",
                target="object",
                instance_id=instance,
                max_distance=5,
                timing="action",
                resolution=dict(
                    kind="check", skill="perception", dc=dict(value=12, origin="authored", record_id="silent")
                ),
                interrupts=(),
                title=f"Examine {label}",
                page=index + 1,
                source_revision="r1",
                visibility="player",
                audit=None,
            )
        )
    return Scene(
        scene_id="private-study",
        effects=(),
        discovered=(),
        clues=[
            dict(
                clue_id="secret",
                instance_id="internal-0",
                definition_id="examine-0",
                visibility="owner",
                text="The trellis conceals a passage.",
            )
        ],
        facts=dict(
            owner_id=PLAYER.user_id,
            character_id="same",
            subjects=subjects,
            can_act=True,
            turn="outside_combat",
            action_available=True,
            interrupts=(),
            manifest=dict(
                scope=scope,
                rules=RULES,
                host=HOST.user_id,
                definitions=definitions,
                sources=[
                    dict(
                        rules=RULES,
                        source_id="folio",
                        revision="r1",
                        compatible_with=RULES.edition,
                        origin="synthetic",
                        locators=("study",),
                        excluded=False,
                    )
                ],
            ),
        ),
    )


class Rows:
    """Only the predicates used by this slice. There are no write methods or connections."""

    def __init__(self):
        self.rows = []

    async def find(self, query, projection, *, session):
        assert session.active
        for row in self.rows:
            if self.matches(row, query):
                yield deepcopy(row)

    @classmethod
    def matches(cls, row, query):
        for key, value in query.items():
            if key == "$or":
                if not any(cls.matches(row, branch) for branch in value):
                    return False
            elif key == "others":
                if not any(cls.matches(view, value["$elemMatch"]) for view in row["others"]):
                    return False
            else:
                actual = row
                for field in key.split("."):
                    actual = actual[field]
                if actual != value:
                    return False
        return True

    async def find_one(self, *args, **kwargs):
        return await anext(self.find(*args, **kwargs), None)


@asynccontextmanager
async def transaction(db):
    assert not db.active
    db.active = True
    try:
        yield db
    finally:
        db.active = False


def chat_call(name, **args):
    return call(name, name, json.dumps(args))


async def read(registry, name, **args):
    tool = next(tool for tool in registry.tools if tool.name == name)
    request = ToolCall("read", name, tool.arguments(**args))
    result = await registry.lookup(request)
    result_message(request, result, tool.result)
    return result.content


class GameplayFixture(IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(
            active=False,
            dm_campaigns=Rows(),
            dm_character_state=Rows(),
            dm_scenes=Rows(),
            dm_combat_state=Rows(),
            dm_combat_submissions=Rows(),
            dm_action_journal=Rows(),
            dm_inventory=Rows(),
        )
        self.store = Store(self.db)
        tx = patch("ai_dm.database.store.transaction", transaction)
        tx.start()
        self.addCleanup(tx.stop)
        dice = patch("d20.expression.random.randrange", side_effect=AssertionError("unexpected roll"))
        self.addCleanup(dice.stop)
        self.addCleanup(dice.start().assert_not_called)

    def add(self, scene=None, *, scope=A, pc=None):
        catalog = scene.facts.manifest if scene else None
        if scene:
            scope = catalog.scope
            table = self.db.dm_combat_state if isinstance(scene, Encounter) else self.db.dm_scenes
            table.rows.append(scene.dict())
        campaign = CampaignState(
            scope=scope,
            revision=2,
            rules=catalog.rules if catalog else RULES,
            operators=[dict(user_id=HOST.user_id, role="host")],
            catalog_digest=getattr(catalog, "digest", None),
            automation_digest=(
                scene.automation.active_digest if isinstance(scene, Encounter) and scene.automation else None
            ),
        )
        self.db.dm_campaigns.rows.append(campaign.dict())
        for who, character in ((PLAYER, "same"), (PEER, "friend")):
            row = (pc or local_pc(1)).dict()
            row.update(owner_id=who.user_id, character_id=character)
            if not pc:
                row["staged"].update(
                    name="Yalven" if who == PLAYER else "SecretPeer", slots={"3": 1}, max_slots={"3": 2}
                )
            linked = import_local(Character.parse_obj(row))
            self.db.dm_character_state.rows.append(dict(linked.dict(), scope=scope.dict()))
        return replace(PLAYER, channel_id=scope.channel_id)

    async def bind(self, actor=PLAYER):
        grant = await authorize(self.store.authority, actor, "dm")
        return await GameplayTools.bind(self.store, actor, grant, 777)


class GameplayRegistryTests(GameplayFixture):
    async def test_provider_rounds_depend_on_active_data_and_do_not_execute(self):
        for channel, title in ((701, "Violet Loom"), (702, "Ashen Vane")):
            scene, _ = imported_fixture(channel)
            # Change only synthetic source data, then bind fresh fixture approval and catalog pins.
            package = scene.automation.package.dict()
            package["recipes"][0]["candidate"]["name"] = title
            package = type(scene.automation.package).parse_obj(package)
            row = scene.dict()
            row["automation"].update(package=package, approved_digest=package.digest, active_digest=package.digest)
            row["facts"]["prepared"] = (package.recipes[0].key,)
            actor = self.add(cited_encounter(Encounter.parse_obj(row)))
            before = deepcopy(self.db)
            registry = await self.bind(actor)
            transcript = []
            action = "Could I light up the far side without catching us in it?"

            async def transport(body):
                self.assertFalse(self.db.active)
                transcript.append(body)
                messages = body["messages"]
                self.assertEqual(messages[1]["content"], action)
                if len(transcript) == 1:
                    return batch(chat_call("spellbook"), chat_call("content"), chat_call("location"))
                data = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
                (spell,) = data["spellbook"]["entries"]
                self.assertEqual(spell["name"], title)
                self.assertEqual(spell["ref"], data["content"]["entries"][0]["ref"])
                if len(transcript) == 2:
                    return batch(chat_call("rules", mode="title", query=spell["name"]), chat_call("legal_actions"))
                self.assertEqual(data["rules"]["entries"][0]["title"], spell["name"])
                (option,) = data["legal_actions"]["entries"]
                self.assertEqual(option["target_ref"], data["location"]["entries"][0]["ref"])
                self.assertEqual(option["label"], spell["name"])
                return answer(json.dumps({"action_ref": option["action_ref"]}))

            proposal = await ChatCompletions("offline", transport).complete_with_tools(
                Request("test", "Propose one option.", action, 500),
                tools=registry.tools,
                lookup=registry.lookup,
                final=Proposal,
            )
            candidate = await registry.validate_proposal(proposal)
            self.assertEqual(candidate.request.key, package.recipes[0].key)
            self.assertEqual(candidate.subject_id, "aim")
            self.assertEqual(candidate.rules, package.rules)
            self.assertEqual(len(transcript), 3)
            for hidden in (
                "Reed Goblin",
                "SecretPeer",
                "Watches the crossing",
                "friend",
                "dex_save",
                "candidate_id",
                "approval_id",
                "hazard",
                str(PLAYER.user_id),
                package.scope.campaign_id,
            ):
                self.assertNotIn(hidden, json.dumps(transcript))
            for key, table in vars(before).items():
                if isinstance(table, Rows):
                    self.assertEqual(table.rows, getattr(self.db, key).rows)

    async def test_private_pack_real_registered_callback_and_paging(self):
        self.add()
        self.add(scope=B)
        for scope, owner, pc, qty, offered in (
            (A, PLAYER, "same", 13, False),
            (B, OTHER, "same", 91, False),
            (A, PEER, "friend", 79, False),
            (A, PLAYER, "same", 67, True),
        ):
            item = Item(
                scope=scope,
                rules=RULES,
                owner_id=owner.user_id,
                character_id=pc,
                instance_id=f"stack-{qty}",
                definition_id="pin",
                version="v1",
                kind="arrows",
                offered=offered,
                quantity=qty,
            )
            self.db.dm_inventory.rows.append(item.dict())
        tools = await self.bind()
        inventory = await read(tools, "inventory")
        self.assertEqual([i.quantity for i in inventory.entries], [13])
        self.assertEqual(inventory, await read(tools, "inventory"))
        self.assertEqual([i.quantity for i in (await read(await self.bind(OTHER), "inventory")).entries], [91])
        cog = registered_cog(self, self.store.authority)
        cog.service.inventory_count = self.store.inventory_count
        inter = interaction(PLAYER)
        await invoke(cog, "avrae-dm", inter, action="How many arrows do I have?")
        inter.followup.send.assert_awaited_once_with("Arrows: 13", ephemeral=True)
        inter.channel.send.assert_not_awaited()
        for i in range(8):
            self.db.dm_inventory.rows.append(dict(self.db.dm_inventory.rows[0], instance_id=f"more-{i}"))
        tools = await self.bind()
        first = await read(tools, "inventory")
        last = await read(tools, "inventory", offset=first.next_offset)
        self.assertEqual(first.next_offset, 8)
        self.assertIsNone(last.next_offset)
        self.assertEqual(len({item.ref for item in first.entries + last.entries}), 9)
        with patch.object(self.store, "owned_items", return_value=(item.copy(update={"offered": False, "scope": B}),)):
            with self.assertRaises(Denied):
                await read(tools, "inventory")

    async def test_owner_history_and_hidden_subjects_filtered_before_next_post(self):
        scene = exploration_scene(A, 13, "The pennant is ochre.")
        raw = scene.dict()
        raw["discovered"] = ("mark",)
        raw["facts"]["subjects"][1]["visible"] = None
        self.add(type(scene).parse_obj(raw))
        tools = await self.bind()
        post = AsyncMock(
            side_effect=[
                batch(chat_call("history"), chat_call("location"), chat_call("legal_actions")),
                answer(json.dumps({"action_ref": "0" * 24})),
            ]
        )
        proposal = await ChatCompletions("offline", post).complete_with_tools(
            Request("test", "Read.", "Anything familiar?", 100), tools=tools.tools, lookup=tools.lookup, final=Proposal
        )
        history = json.dumps(post.await_args.args[0]["messages"])
        self.assertIn("The pennant is ochre.", history)
        for hidden in ("warden", "wire", "door", "trap", "effect", "mist", "approval", "study"):
            self.assertNotIn(hidden, history)
        for message in post.await_args.args[0]["messages"]:
            if message["role"] == "tool":
                self.assertNotIn('"dc"', message["content"])
        with self.assertRaises(Denied):
            await tools.validate_proposal(proposal)

    async def test_overlapping_owners_scoped_actions_and_catalog(self):
        left = self.add(cited_scene(711))
        right = self.add(cited_scene(712))
        a, b = await self.bind(left), await self.bind(right)
        for registry, edition, page in ((a, "2014", 8), (b, "2024", 9)):
            result = await read(registry, "rules", mode="id", query="search")
            self.assertEqual((result.edition, result.entries[0].page), (edition, page))
            self.assertNotIn("resolution", result.json())
            for query in ("gate", "hidden", "absent"):
                self.assertFalse((await read(registry, "rules", mode="id", query=query)).entries)
        (option,) = (await read(a, "legal_actions")).entries
        (other,) = (await read(b, "legal_actions")).entries
        self.assertNotEqual(option.action_ref, other.action_ref)
        proposal = Proposal(action_ref=option.action_ref)
        self.assertEqual((await a.validate_proposal(proposal)).definition_id, "local")
        for registry in (b, await self.bind(left)):
            with self.assertRaises(Denied):
                await registry.validate_proposal(proposal)
        with self.assertRaises(Denied):
            await GameplayTools.bind(self.store, left, await authorize(self.store.authority, right, "dm"), 777)
        self.db.dm_scenes.rows[0] = self.db.dm_scenes.rows[1]
        with self.assertRaises(Denied):
            await read(a, "location")

    async def test_shared_map_and_turn_only(self):
        self.add(mapped_desk(A))
        registry = await self.bind()
        self.assertEqual((await read(registry, "character")).name, "Yalven")
        combat = await read(registry, "combat")
        self.assertTrue(combat.own_turn)
        self.assertEqual((combat.round_number, combat.movement_ft), (1, 20))
        positions = await read(registry, "positions")
        self.assertEqual([t.cell for t in positions.entries], [(2, 6), (1, 12), (6, 6)])
        self.assertEqual(positions.entries[-1].ref, (await read(registry, "location")).entries[0].ref)
        self.assertNotIn("hidden", positions.json())
        self.db.dm_combat_state.rows[0]["public_result"] = False
        with self.assertRaises(Denied):
            await read(registry, "positions")
        self.assertEqual((await read(await self.bind(), "positions")).status, "unavailable")

    async def test_missing_sources_and_sheet_only_spells(self):
        data = beyond_pc().dict()
        data["staged"]["beyond"]["spells"] = [dict(name="Ebon Tracery", strict=False, prepared=False)]
        self.add(pc=Character.parse_obj(data))
        registry = await self.bind()
        book = await read(registry, "spellbook")
        self.assertNotIn("beyond-123", book.json())
        self.assertEqual((book.entries[0].name, book.entries[0].prepared), ("Ebon Tracery", False))
        for name in ("combat", "content", "history", "legal_actions", "location", "positions", "rules"):
            args = dict(mode="title", query="Lost") if name == "rules" else {}
            self.assertEqual((await read(registry, name, **args)).status, "unavailable")

    async def test_recheck_before_every_read_and_proposal(self):
        self.add(exploration_scene(A, 10, "Mauve."))
        registry = await self.bind()
        option = (await read(registry, "legal_actions")).entries[0]
        proposal = Proposal(action_ref=option.action_ref)
        for table, changes in (
            (self.db.dm_campaigns, dict(revision=3)),
            (self.db.dm_campaigns, dict(pending=dict(action_id="other", phase_id="pause"))),
            (self.db.dm_campaigns, dict(rules=dict(edition="2024", release_id="other"))),
            (self.db.dm_character_state, dict(character_id="replacement")),
            (self.db.dm_character_state, dict(owner_id=42)),
            (self.db.dm_character_state, dict(sheet=None)),
        ):
            old = table.rows[0]
            table.rows[0] = dict(old, **changes)
            with self.subTest(changes=changes):
                with self.assertRaises(Denied):
                    await read(registry, "character")
                with self.assertRaises(Denied):
                    await registry.validate_proposal(proposal)
            table.rows[0] = old
        self.db.dm_action_journal.rows.append(dict(scope=A.dict(), interaction_id=777))
        with self.assertRaises(Denied):
            await registry.validate_proposal(proposal)

    async def test_unauthorized_and_invalid_model_arguments(self):
        self.add()
        for actor in (HOST, replace(PLAYER, guild_id=7), Actor(1, 2, 3)):
            with self.assertRaises(Denied):
                await self.bind(actor)
        registry = await self.bind()
        for request in (ToolCall("x", "write", Empty()), ToolCall("y", "character", Page())):
            with self.assertRaises(Denied):
                await registry.lookup(request)
        for key in ("owner", "guild", "campaign", "channel", "edition", "revision", "query", "actor", "flags", "roll"):
            with self.assertRaises(ValidationError):
                Proposal(action_ref="1" * 24, **{key: 9})
            post = AsyncMock(return_value=batch(chat_call("inventory", **{key: 9})))
            with self.assertRaises(ToolError):
                await ChatCompletions("offline", post).complete_with_tools(
                    Request("test", "Private.", "What do I have?", 100),
                    tools=registry.tools,
                    lookup=registry.lookup,
                    final=Proposal,
                )
            post.assert_awaited_once()

    async def test_legacy_subjects_keep_typed_labels_and_require_applicable_rules(self):
        scene = exploration_scene(A, 12, "A lantern.")
        row = scene.dict()
        row["facts"]["subjects"] += (dict(row["facts"]["subjects"][0], instance_id="other-shelf"),)
        self.add(type(scene).parse_obj(row))
        registry = await self.bind()
        subjects = (await read(registry, "location")).entries
        self.assertEqual([s.label for s in subjects], ["bookshelf", "door", "bookshelf"])
        self.assertNotEqual(subjects[0].ref, subjects[2].ref)
        options = (await read(registry, "legal_actions")).entries
        self.assertEqual([o.target_ref for o in options], [s.ref for s in subjects[:2]])
        with self.assertRaises(Denied):
            await registry.validate_proposal(Proposal(action_ref=subjects[0].ref))

    async def test_gear_link_requires_ownership_and_catalog_visibility(self):
        scene, gear = imported_fixture(701)
        actor = self.add(cited_encounter(scene))
        self.db.dm_inventory.rows.append(dict(gear.dict(), offered=False))
        registry = await self.bind(actor)
        (item,) = (await read(registry, "inventory")).entries
        self.assertEqual(item.charges, 2)
        self.assertEqual(item.content_ref, (await read(registry, "content")).entries[1].ref)
        self.db.dm_combat_state.rows[0]["facts"]["subjects"][1]["visible"] = False
        restricted = await self.bind(actor)
        self.assertIsNone((await read(restricted, "inventory")).entries[0].content_ref)
        for name in ("rules", "content", "location"):
            args = dict(mode="title", query="Reed") if name == "rules" else {}
            result = await read(restricted, name, **args)
            self.assertNotIn("Reed Rod", result.json())
            self.assertNotIn("partner", result.json())
        self.db.dm_campaigns.rows[0]["operators"] = ()
        with self.assertRaises(Denied):
            await read(restricted, "content")

    async def test_authority_change_during_lookup_aborts_before_transport(self):
        self.add()
        registry = await self.bind()
        original = self.store.owned_items

        async def transfer(*args):
            rows = await original(*args)
            self.db.dm_character_state.rows[0]["owner_id"] = 42
            return rows

        post = AsyncMock(return_value=batch(chat_call("character"), chat_call("inventory")))
        with patch.object(self.store, "owned_items", side_effect=transfer), self.assertRaises(ToolError):
            await ChatCompletions("offline", post).complete_with_tools(
                Request("test", "Private.", "What did I bring?", 100),
                tools=registry.tools,
                lookup=registry.lookup,
                final=Proposal,
            )
        post.assert_awaited_once()
        self.assertNotIn("Yalven", json.dumps(post.await_args.args))

    async def test_missing_slot_and_spent_action_options_are_withheld(self):
        scene = cited_encounter(imported_fixture(701)[0])
        actor = self.add(scene)
        registry = await self.bind(actor)
        (option,) = (await read(registry, "legal_actions")).entries
        slots = self.db.dm_character_state.rows[0]["sheet"]["slots"]
        slots["3"] = 0
        with self.assertRaises(Denied):
            await registry.validate_proposal(Proposal(action_ref=option.action_ref))
        self.assertFalse((await read(await self.bind(actor), "legal_actions")).entries)
        slots["3"] = 1
        self.db.dm_combat_state.rows[0]["turns"]["action"] = False
        self.assertFalse((await read(await self.bind(actor), "legal_actions")).entries)

    async def test_second_seat_uses_own_view_and_never_gets_active_players_budgets(self):
        scene = mapped_desk(A).dict()
        other = scene["others"][0]["facts"]
        other["prepared"] = ()
        other["subjects"][0]["visible"] = False
        self.add(Encounter.parse_obj(scene))
        primary, peer = await self.bind(), await self.bind(PEER)
        self.assertTrue((await read(primary, "location")).entries)
        self.assertFalse((await read(peer, "location")).entries)
        self.assertFalse((await read(peer, "legal_actions")).entries)
        self.assertEqual((await read(peer, "spellbook")).status, "unavailable")
        self.assertNotIn("Goblin", (await read(peer, "positions")).json())
        budget = await read(peer, "combat")
        self.assertFalse(budget.own_turn)
        self.assertIsNone(budget.movement_ft)
        self.assertIsNone(budget.action_remaining)

    async def test_party_revocation_without_revision_change(self):
        self.add()
        campaign = self.db.dm_campaigns.rows[0]
        campaign.update(
            rules=dict(edition="2014", release_id="empty-2014-v1"),
            settings=dict(party=[PLAYER.user_id, PEER.user_id], auto_decline_seconds=None, manifest="empty"),
        )
        tools = await self.bind()
        self.assertEqual((await read(tools, "character")).name, "Yalven")
        campaign["settings"]["party"] = [PEER.user_id]
        with self.assertRaises(Denied):
            await read(tools, "character")

    async def test_data_only_objects_through_location_options_and_proposal(self):
        request = Request("test", "Propose a visible option.", "Let me get a closer look at the nearest one.", 500)
        for scope, labels, distances in (
            (A, ("Cobalt Orrery", "Fluted Aeolipile"), (5, 2)),
            (B, ("Amber Clepsydra", "Verdigris Armillary"), (3, 4)),
        ):
            scene = object_scene(scope, labels, distances)
            actor = self.add(scene)
            before = deepcopy(vars(self.db))
            registry = await self.bind(actor)
            posts = []

            async def transport(body):
                self.assertFalse(self.db.active)
                posts.append(body)
                results = {m["tool_call_id"]: json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"}
                if not results:
                    return batch(chat_call("location"))
                visible = results["location"]["entries"]
                self.assertEqual([s["label"] for s in visible], list(labels))
                self.assertEqual(len({s["ref"] for s in visible}), 2)
                nearest = min(visible, key=lambda s: s["distance_ft"])
                if "legal_actions" not in results:
                    return batch(chat_call("legal_actions"), chat_call("rules", mode="title", query="Examine"))
                self.assertEqual(len(results["rules"]["entries"]), 2)
                options = results["legal_actions"]["entries"]
                self.assertEqual(len({o["action_ref"] for o in options}), 2)
                self.assertEqual(
                    {o["target_ref"]: o["target_label"] for o in options}, {s["ref"]: s["label"] for s in visible}
                )
                (chosen,) = (o for o in options if o["target_ref"] == nearest["ref"])
                return answer(json.dumps({"action_ref": chosen["action_ref"]}))

            proposal = await ChatCompletions("offline", transport).complete_with_tools(
                request, tools=registry.tools, lookup=registry.lookup, final=Proposal
            )
            candidate = await registry.validate_proposal(proposal)
            index = distances.index(min(distances))
            self.assertEqual(candidate.subject_id, f"internal-{index}")
            self.assertEqual(candidate.request.instance_id, candidate.subject_id)
            self.assertEqual(candidate.definition_id, f"examine-{index}")
            self.assertEqual(candidate.scope, scope)
            self.assertEqual(len(posts), 3)
            for withheld in (
                "internal-",
                "Veiled",
                "examine-2",
                "trellis",
                "silent",
                "private-study",
                "bookshelf",
                "door",
                "goblin",
            ):
                self.assertNotIn(withheld, json.dumps(posts))
            for key, table in before.items():
                if isinstance(table, Rows):
                    self.assertEqual(table.rows, getattr(self.db, key).rows)
            state, _ = await self.store.read_gameplay(actor, candidate.grant, 777)
            with self.assertRaises(Denied):
                prepare(state, scene, candidate.request, 777)

    async def test_same_display_label_exact_rule_and_visibility_recheck(self):
        scene = object_scene(A, ("Quartz Prism", "Quartz Prism"), (2, 2))
        self.add(scene)
        registry = await self.bind()
        entries = (await read(registry, "legal_actions")).entries
        self.assertEqual([e.target_label for e in entries], ["Quartz Prism", "Quartz Prism"])
        self.assertNotEqual(entries[0].target_ref, entries[1].target_ref)
        for index, option in enumerate(entries):
            proposal = Proposal(action_ref=option.action_ref)
            self.assertEqual((await registry.validate_proposal(proposal)).subject_id, f"internal-{index}")
        self.db.dm_scenes.rows[0]["facts"]["subjects"][1]["visible"] = False
        with self.assertRaises(Denied):
            await registry.validate_proposal(proposal)
        self.assertEqual(len((await read(await self.bind(), "legal_actions")).entries), 1)

    async def test_new_objects_require_labels_current_citations_and_legal_geometry(self):
        raw = object_scene(A, ("Quiet Gyre", "Sable Astrolabe"), (6, 3)).dict()
        facts = raw["facts"]
        first = facts["subjects"][0]
        del first["label"]
        with self.assertRaises(ValidationError):
            Scene.parse_obj(raw)
        first["label"] = "Quiet Gyre"
        second_rule = facts["manifest"]["definitions"][1]
        second_rule["visibility"] = "host"
        scene = Scene.parse_obj(raw)
        self.add(scene)
        registry = await self.bind()
        self.assertEqual(len((await read(registry, "location")).entries), 2)
        self.assertFalse((await read(registry, "legal_actions")).entries)
        self.db.dm_scenes.rows[0]["facts"]["manifest"]["definitions"][1]["visibility"] = "player"
        with self.assertRaises(Denied):
            await self.bind()

    async def test_paging_counts_only_visible_instances_and_can_reach_later_options(self):
        raw = object_scene(A, ("Jade Disc", "Jade Disc"), (2, 2)).dict()
        subjects = raw["facts"]["subjects"]
        raw["facts"]["subjects"] = (*subjects, *(dict(subjects[0], instance_id=f"disc-{i}") for i in range(7)))
        rule = raw["facts"]["manifest"]["definitions"][0]
        rule.update(layer="general", instance_id=None)
        self.add(Scene.parse_obj(raw))
        registry = await self.bind()
        first = await read(registry, "legal_actions")
        self.assertEqual(first.next_offset, 8)
        last = await read(registry, "legal_actions", offset=first.next_offset)
        self.assertIsNone(last.next_offset)
        (option,) = last.entries
        self.assertEqual(option.target_ref, (await read(registry, "location", offset=8)).entries[0].ref)
        candidate = await registry.validate_proposal(Proposal(action_ref=option.action_ref))
        self.assertEqual((candidate.subject_id, candidate.definition_id), ("disc-6", "examine-0"))
