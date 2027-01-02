"""Only trusted services prepare mutations. Discord receives the read-only authority."""

import asyncio
from typing import TYPE_CHECKING, Literal

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument
from pymongo.read_concern import ReadConcern
from pydantic import ValidationError

from ai_dm import campaign_context, combat, exploration, initiative, mechanics, reactions, refresh
from ai_dm.database import automation, inventory, interrupts, worlds
from ai_dm.world import Operation, WorldEntry
from ai_dm.catalog import Lookup, Reference, references
from ai_dm.rules import Catalog, verify_catalog
from ai_dm.reactions import Ticket
from ai_dm.database.models import (
    Campaign,
    CampaignState,
    Character,
    Checkpoint,
    Delivery,
    Entry,
    LocalSheet,
    Operator,
    Phase,
    PlayerState,
    Reservation,
    Scope,
)
from ai_dm.database.schema import Conflict, content_fence, migrate, transaction
from ai_dm.intent import AimedAction, AimedInvocation, CombatAction, Drill, EndTurn, Explore, Invocation, Move, Stance
from ai_dm.narration import Fact, PublicOutcome
from ai_dm.party_map import Snapshot, project
from ai_dm.planning import Block, ExploreInstance
from ai_dm.inventory import InventoryEntry, Item, Owner, Request
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole, authorize


if TYPE_CHECKING:
    from ai_dm.database.adventures import Template


def _scene(row: dict | None, fighting: bool) -> combat.Encounter | exploration.Scene:
    # Provisioning writes the new default explicitly. An absent stored policy is legacy/unknown.
    if row is None:
        raise Denied()
    row = {"public_result": False, **row}
    return combat.Encounter.parse_obj(row) if fighting else exploration.Scene.parse_obj(row)


def _scene_query(scope: Scope, owner_id: int, character_id: str, fighting: bool) -> dict:
    query = {f"facts.manifest.{k}": v for k, v in scope.query().items()}
    binding = {"facts.owner_id": owner_id, "facts.character_id": character_id}
    if fighting:
        query["$or"] = [binding, {"others": {"$elemMatch": binding}}]
    else:
        query.update(binding)
    return query


def _summaries(
    entry: combat.CombatEntry | combat.TurnEntry | exploration.ExplorationEntry,
    scene: combat.Encounter | exploration.Scene,
    *,
    replayed: bool,
) -> tuple[combat.CombatEntry | combat.TurnEntry | exploration.ExplorationEntry, str, PublicOutcome | None]:
    private = entry.summary(scene)
    fact = entry.observable(scene)
    return entry, private, PublicOutcome(fact, replayed) if fact is not None else None


# Only the existing deterministic commands and internally bound, reviewed requests can reach play.
_EXACT = (ExploreInstance, AimedAction, AimedInvocation)
_RESERVABLE = (*_EXACT, CombatAction, Invocation, EndTurn, Drill, Move, Stance)


def _request_key(request: Operation | ExploreInstance | CombatAction | Drill | EndTurn | Move | Stance) -> dict:
    if isinstance(request, Operation):
        return {"kind": "world", **request.dict()}
    # Other closed actions have one legal subject per kind. A movement kind alone could authorize another route.
    if isinstance(request, ExploreInstance):
        return {"kind": "explore", "instance_id": request.instance_id}
    if isinstance(request, Move):
        return {"kind": request.kind, "path": [leg.dict() for leg in request.path]}
    if isinstance(request, CombatAction):
        return request.dict()
    return {"kind": request.kind}


def _route(actor: Actor) -> dict:
    if not isinstance(actor, Actor) or not actor.valid():
        raise Denied()
    return {"scope.guild_id": actor.guild_id, "scope.channel_id": actor.channel_id}


async def _campaign(db, actor: Actor, session) -> CampaignState | Reservation:
    document = await db.dm_campaigns.find_one(_route(actor), {"_id": 0}, session=session)
    if document is None or not isinstance(document.get("scope"), dict):
        raise Denied()
    model = Reservation if "awaiting_setup" in document else CampaignState
    campaign = model.parse_obj(document)
    if campaign.scope.guild_id != actor.guild_id or campaign.scope.channel_id != actor.channel_id:
        raise Denied()
    return campaign


async def _binding(db, actor: Actor, session, *, allow_reservation=False):
    campaign = await _campaign(db, actor, session)
    if isinstance(campaign, Reservation):
        if not allow_reservation or campaign.role(actor.user_id) != OperatorRole.HOST:
            raise Denied()
        return campaign, None
    row = await db.dm_character_state.find_one(
        {**campaign.scope.query(), "owner_id": actor.user_id}, {"_id": 0}, session=session
    )
    if row is None:
        return campaign, None
    if campaign.settings and actor.user_id not in campaign.settings.party:
        raise Denied()
    # Dotted Mongo predicates can match arrays and numerically equal floats.
    scope = row.pop("scope", None)
    if not isinstance(scope, dict) or Scope.parse_obj(scope) != campaign.scope:
        raise Denied()
    return campaign, Character.parse_obj(row)


class MongoAuthority:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db

    async def resolve(self, actor: Actor) -> Grant | None:
        async with transaction(self._db) as session:
            campaign, pc = await _binding(self._db, actor, session, allow_reservation=True)
            role = campaign.role(actor.user_id)
            if pc is None and role is None:
                return None
            # PyMongo returns bson.Int64 for Discord snowflakes. Normalize only after strict validation.
            return Grant(
                actor,
                campaign.scope.campaign_id,
                int(campaign.revision),
                pc.character_id if pc else None,
                int(pc.owner_id) if pc else None,
                role,
            )


class Store:
    def __init__(self, db: AsyncIOMotorDatabase, *, sources: campaign_context.Sources | None = None):
        self._sources = sources
        self._db = db
        self.authority = MongoAuthority(db)
        self.decisions = interrupts.Decisions(self)

    @classmethod
    async def open(cls, db: AsyncIOMotorDatabase) -> "Store":
        await migrate(db)
        return cls(db)

    async def reserve_setup(self, scope: Scope, operators: tuple[Operator, ...]) -> None:
        """Trusted insert-only bootstrap, never exposed to Discord or providers."""
        reservation = Reservation(scope=scope, operators=operators, awaiting_setup=True, revision=0)
        if not any(op.role == "host" for op in reservation.operators):
            raise Denied()
        async with transaction(self._db) as session:
            await self._db.dm_campaigns.insert_one(reservation.dict(), session=session)

    async def provision(
        self,
        campaign: Campaign,
        characters: tuple[Character, ...],
        *,
        loot: tuple[Item, ...] = (),
        scenes: tuple[exploration.Scene, ...] = (),
        encounter: combat.Encounter | None = None,
        catalog_digest: str | None = None,
    ) -> None:
        """Trusted bootstrap only. Insert-only, no enrollment command or role update API."""
        initial = CampaignState(
            **campaign.dict(),
            revision=0,
            catalog_digest=catalog_digest,
            automation_digest=encounter.automation.active_digest if encounter and encounter.automation else None,
        )
        if catalog_digest and not (scenes or encounter):
            raise Denied()
        async with transaction(self._db) as session:
            await self._db.dm_campaigns.insert_one(initial.dict(), session=session)
            await self._insert_play_state(initial, characters, loot, scenes, encounter, session)

    async def _insert_play_state(self, initial, characters, loot, scenes, encounter, session):
        """Trusted insert-only fixture boundary. No campaign, release, grant or association writes."""
        if initial.pending or (
            initial.settings and any(pc.owner_id not in initial.settings.party for pc in characters)
        ):
            raise Denied()
        records = []
        for item in characters:
            pc = Character.parse_obj(item.dict())
            if pc.staged and pc.staged.beyond and pc.staged.beyond.rules != initial.rules:
                raise Denied()
            if pc.sheet is not None:
                raise Denied()  # Association requires the owning player's dm interaction.
            # Omit only absent top-level sheets. A noncaster's required casting facts are explicit nulls.
            record = {key: value for key, value in pc.dict().items() if value is not None}
            records.append({**record, "scope": initial.scope.dict()})
        for record in records:
            await self._db.dm_character_state.insert_one(record, session=session)

        manifest = None
        for fixture in scenes:
            scene = exploration.Scene.parse_obj(fixture.dict())
            facts = scene.facts
            if (
                facts.manifest.scope != initial.scope
                or facts.manifest.rules != initial.rules
                or (manifest is not None and manifest != facts.manifest)
                or scene.discovered
                or not any(pc.character_id == facts.character_id and pc.owner_id == facts.owner_id for pc in characters)
            ):
                raise Denied()
            verify_catalog(initial, facts.manifest)
            manifest = facts.manifest
            await self._db.dm_scenes.insert_one(scene.dict(), session=session)

        if encounter is not None:
            # One closed encounter replaces static exploration views in this fixture.
            encounter = combat.Encounter.parse_obj(encounter.dict())
            facts = encounter.facts
            if (
                scenes
                or facts.manifest.scope != initial.scope
                or facts.manifest.rules != initial.rules
                or not any(pc.character_id == facts.character_id and pc.owner_id == facts.owner_id for pc in characters)
                or {npc.instance_id for npc in encounter.targets}.intersection(pc.character_id for pc in characters)
            ):
                raise Denied()
            turns = encounter.turns
            if turns and (
                turns.current
                or turns.round_num != 1
                or turns.reacted
                # Provisioning starts after the opening boundary, with no recorded death save.
                or (
                    isinstance(turns.reactions, initiative.Effects)
                    and any(pc.character_id == turns.active.character_id and not pc.hp for pc in characters)
                )
                or (
                    isinstance(turns.reactions, initiative.Tactics)
                    and (turns.reactions.held or turns.reactions.disengaged or turns.reactions.slot_users)
                )
                or not turns.action
                or not turns.bonus
                or turns.movement != turns.active.speed
                or not {(s.owner_id, s.character_id) for s in turns.order}
                <= {(pc.owner_id, pc.character_id) for pc in characters if pc.staged}
            ):
                raise Denied()
            interrupts.validate_release(initial, encounter)
            if encounter.automation:
                encounter.automation.validate_scene(encounter, opening=True)
            await self._db.dm_combat_state.insert_one(encounter.dict(), session=session)

        for allocation in loot:
            item = Item.parse_obj(allocation.dict())
            if (
                item.scope != initial.scope
                or item.rules != initial.rules
                or not item.offered
                or item.instance_id.startswith("split:")
                or not any(pc.character_id == item.character_id and pc.owner_id == item.owner_id for pc in characters)
            ):
                raise Denied()
            await self._db.dm_inventory.insert_one(item.dict(), session=session)

    async def _player(self, actor: Actor, scope: Scope, session) -> tuple[CampaignState, Character]:
        campaign, pc = await _binding(self._db, actor, session)
        if campaign.scope != scope or pc is None or pc.owner_id != actor.user_id:
            raise Denied()
        return campaign, pc

    async def lookup_rules(
        self, actor: Actor, expected: Grant, request: Lookup, *, review: bool = False, interaction_id: int | None = None
    ) -> tuple[Reference, ...]:
        if type(review) is not bool or await authorize(self.authority, actor, "setup" if review else "dm") != expected:
            raise Denied()
        request = Lookup.parse_obj(request.dict())
        async with transaction(self._db) as session:
            campaign, pc = await _binding(self._db, actor, session)
            if campaign.scope.campaign_id != expected.campaign_id or campaign.revision != expected.revision:
                raise Denied()
            if review:
                if campaign.role(actor.user_id) != OperatorRole.HOST:
                    raise Denied()
            elif not pc or pc.character_id != expected.character_id or pc.owner_id != actor.user_id or not pc.sheet:
                raise Denied()
            world_read = (
                not review
                and campaign.adventure
                and actor.user_id in campaign.adventure.party
                and interaction_id is not None
            )
            if not campaign.catalog_digest and not world_read:
                return ()
            query = {f"facts.manifest.{k}": v for k, v in campaign.scope.query().items()}
            for fighting, collection in ((True, self._db.dm_combat_state), (False, self._db.dm_scenes)):
                route = query if review else _scene_query(campaign.scope, actor.user_id, pc.character_id, fighting)
                row = await collection.find_one(route, {"_id": 0}, session=session)
                if not row:
                    continue
                scene = _scene(row, fighting)
                if fighting:
                    interrupts.validate_release(campaign, scene)
                    if not review:
                        scene = scene.for_player(actor.user_id, pc.character_id)
                facts = scene.facts
                if not review and (facts.owner_id != actor.user_id or facts.character_id != pc.character_id):
                    raise Denied()
                catalog = facts.manifest
                verify_catalog(campaign, catalog)
                if not isinstance(catalog, Catalog) or (review and actor.user_id != catalog.host):
                    raise Denied()
                if review:
                    return references(catalog, request, review=True)
                return campaign_context.player_references(scene, request)
            if review and campaign.settings:
                # A newly configured campaign can have a manifest without any playable scene.
                from ai_dm.database.releases import installed

                current = await installed(self._db, campaign, expected, session)
                return references(current.catalog, request, review=True)
            if not world_read:
                raise Denied()
        snapshot = await self.read_context(actor, expected, interaction_id)
        if not snapshot.visit:
            return ()
        return campaign_context.player_references(snapshot.scene, request)

    async def read(self, actor: Actor, scope: Scope) -> PlayerState:
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            pending = campaign.pending
            if pending and not await self._db.dm_action_journal.find_one(
                {
                    **campaign.scope.query(),
                    **pending.query(),
                    "actor_id": actor.user_id,
                    "character_id": pc.character_id,
                },
                {"_id": 1},
                session=session,
            ):
                pending = None
            return PlayerState(
                scope=campaign.scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=pending
            )

    async def read_for_plan(self, actor: Actor, scope: Scope, interaction_id: int) -> PlayerState:
        """Require a new interaction and idle campaign without revealing another PC's pending phase."""
        async with transaction(self._db) as session:
            _, state = await self._idle_player(actor, scope, interaction_id, session)
            return state

    async def _idle_player(self, actor: Actor, scope: Scope, interaction_id: int, session):
        if type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        campaign, pc = await self._player(actor, scope, session)
        if campaign.pending or await self._db.dm_action_journal.find_one(
            {**scope.query(), "interaction_id": interaction_id}, {"_id": 1}, session=session
        ):
            raise Denied()
        return campaign, PlayerState(
            scope=campaign.scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=None
        )

    async def read_gameplay(
        self, actor: Actor, expected: Grant, interaction_id: int
    ) -> tuple[PlayerState, combat.Encounter | exploration.Scene | None]:
        _, state, scene = await self._gameplay(actor, expected, interaction_id)
        return state, scene

    async def _gameplay(
        self, actor: Actor, expected: Grant, interaction_id: int, *, template: "Template | None" = None
    ) -> tuple[CampaignState, PlayerState, campaign_context.Scene | None]:
        """Server-only planning evidence. Never return this snapshot to a provider or transport."""
        if await authorize(self.authority, actor, "dm") != expected:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=expected.campaign_id)
        async with transaction(self._db) as session:
            campaign, state = await self._idle_player(actor, scope, interaction_id, session)
            key = {"scope": scope.dict(), "interaction_id": interaction_id}
            if await self._db.dm_combat_submissions.find_one({"_id": key}, {"_id": 1}, session=session):
                raise Denied()
            pc = state.character
            if (
                state.revision != expected.revision
                or pc.character_id != expected.character_id
                or not pc.sheet
                or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules)
            ):
                raise Denied()
            if template is not None:
                from ai_dm.database.adventures import approved_template

                # The selection, approval and job must survive the original-file read unchanged.
                if await approved_template(self._db, campaign, actor, session) != template:
                    raise Denied()
            for fighting, collection in ((True, self._db.dm_combat_state), (False, self._db.dm_scenes)):
                query = _scene_query(scope, pc.owner_id, pc.character_id, fighting)
                row = await collection.find_one(query, {"_id": 0}, session=session)
                if row is None:
                    continue
                scene = _scene(row, fighting)
                if fighting:
                    interrupts.validate_release(campaign, scene)
                    scene = scene.for_player(pc.owner_id, pc.character_id)
                else:
                    verify_catalog(campaign, scene.facts.manifest)
                if scene.facts.owner_id != actor.user_id or scene.facts.character_id != pc.character_id:
                    raise Denied()
                return campaign, state, scene
            return campaign, state, None

    async def read_participants(
        self, actor: Actor, expected: Grant, interaction_id: int, scene: combat.Encounter
    ) -> mechanics.Participants:
        """Server-only roster and eligible gear for movement and interrupt preflight."""
        if await authorize(self.authority, actor, "dm") != expected:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=expected.campaign_id)
        async with transaction(self._db) as session:
            campaign, state = await self._idle_player(actor, scope, interaction_id, session)
            pc = state.character
            if state.revision != expected.revision or pc.character_id != expected.character_id or not pc.sheet:
                raise Denied()
            query = _scene_query(scope, pc.owner_id, pc.character_id, True)
            row = await self._db.dm_combat_state.find_one(query, {"_id": 0}, session=session)
            current = _scene(row, True).for_player(pc.owner_id, pc.character_id)
            interrupts.validate_release(campaign, current)
            if current != scene or not current.turns:
                raise Denied()
            roster = await self._roster(state, current.turns, session)
            if current.turns.reactions:
                reactions.validate_roster(current, roster)
            gear = ()
            if current.automation:
                items = await automation.conduits(self._db, campaign, pc, current.automation, session)
                gear = tuple(items[k] for k in sorted(items))
            return mechanics.Participants(roster, gear)

    async def read_context(self, actor: Actor, expected: Grant, interaction_id: int) -> campaign_context.Snapshot:
        campaign, state, scene = await self._gameplay(actor, expected, interaction_id)
        start = campaign.adventure
        if start and actor.user_id not in start.party:
            start = None
        if start and not scene:
            return await worlds.context(self, actor, expected, interaction_id, campaign, state)
        if not scene or self._sources is None:
            return campaign_context.Snapshot(state, scene, start)

        pin = campaign_context.Pin.current(state, scene, start)
        memory = await self._sources.owner_memory(pin)
        if memory is not None:
            memory = campaign_context.Memory.parse_obj(memory.dict())
            if memory.pin != pin:
                raise Denied()
        template = None
        visit = await self._sources.current_visit(pin) if start else None
        if visit is not None:
            from ai_dm.database.adventures import approved_template, verified_graph

            visit = campaign_context.Visit.parse_obj(visit.dict())
            if visit.pin != pin:
                raise Denied()
            async with transaction(self._db) as session:
                current, player = await self._idle_player(actor, state.scope, interaction_id, session)
                if current != campaign or player != state:
                    raise Denied()
                template = await approved_template(self._db, current, actor, session)
            graph = await asyncio.to_thread(verified_graph, template)
            room = next((room for room in graph.locations if room.id == visit.location), None)
            if not room:
                raise Denied()
            # Both the approved graph and the current observation must authorize this exact feature.
            observed = set(visit.observed)
            visible = tuple(f for f in room.terrain if f.visibility == "party" and f in observed)
            visit = visit.copy(update={"observed": visible})
        if (campaign, state, scene) != await self._gameplay(actor, expected, interaction_id, template=template):
            raise Denied()
        return campaign_context.Snapshot(state, scene, start, visit, memory)

    async def stage_refresh(self, actor: Actor, expected: Grant, candidate: refresh.Candidate) -> None:
        """Private local host only. Never accept Discord options as an approval or file."""
        grant = await authorize(self.authority, actor, "setup")
        candidate = refresh.Candidate.parse_obj(candidate.dict())
        a = candidate.approval
        if (
            grant != expected
            or grant.operator_role != OperatorRole.HOST
            or actor.user_id != candidate.host_id
            or (actor.guild_id, actor.channel_id, grant.campaign_id)
            != (a.scope.guild_id, a.scope.channel_id, a.scope.campaign_id)
        ):
            raise Denied()
        async with transaction(self._db) as session:
            campaign, _ = await _binding(self._db, actor, session)
            if (
                campaign.scope != a.scope
                or campaign.role(actor.user_id) != OperatorRole.HOST
                or campaign.revision != grant.revision
            ):
                raise Denied()
            row = await self._db.dm_character_state.find_one(a.query(), {"_id": 0}, session=session)
            if not row or Scope.parse_obj(row.pop("scope")) != a.scope:
                raise Denied()
            refresh.reconcile(campaign, Character.parse_obj(row), candidate)
            key = {f"approval.{k}": v for k, v in a.query().items()}
            # A stale staging job cannot replace a newer review. The unique key resolves racing inserts.
            await self._db.dm_refresh.replace_one(
                {**key, "approval.version": {"$lt": a.version}}, candidate.dict(), upsert=True, session=session
            )

    async def refresh_character(
        self, actor: Actor, expected: Grant, interaction_id: int, approved: refresh.Review | None = None
    ) -> refresh.Review | refresh.RefreshEntry:
        grant = await authorize(self.authority, actor, "dm")
        if grant != expected or type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        owner = Owner(scope=scope, owner_id=actor.user_id, character_id=grant.character_id)
        preview_id = approved.preview_id if approved else interaction_id
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if (
                campaign.revision != grant.revision
                or pc.character_id != grant.character_id
                or campaign.pending
                or not pc.sheet
                or not pc.sheet.beyond
                or (approved and preview_id == interaction_id)
            ):
                raise Denied()
            if await self._db.dm_action_journal.find_one(
                {
                    **scope.query(),
                    "$or": [
                        {"interaction_id": {"$in": [preview_id, interaction_id]}},
                        {"phase.action_id": f"refresh:{preview_id}"},
                    ],
                },
                {"_id": 1},
                session=session,
            ):
                raise Denied()
            # The campaign CAS serializes refresh with every turn. Never replace a suspended definition.
            combat_row = await self._db.dm_combat_state.find_one(
                {f"facts.manifest.{k}": v for k, v in scope.query().items()},
                {"_id": 0},
                session=session,
            )
            if combat_row is not None:
                encounter = _scene(combat_row, True)
                interrupts.validate_release(campaign, encounter)
                if (
                    encounter.facts.manifest.scope != scope
                    or encounter.facts.manifest.rules != campaign.rules
                    or encounter.blocked()
                    or (
                        encounter.turns
                        and isinstance(encounter.turns.reactions, initiative.Tactics)
                        and encounter.turns.reactions.held
                    )
                ):
                    raise Denied()
            key = {f"approval.{k}": v for k, v in owner.query().items()}
            row = await self._db.dm_refresh.find_one(key, {"_id": 0}, session=session)
            if row is None:
                raise refresh.ConflictError(
                    "No reviewed update is staged. Ask your host for an authorized Avrae export."
                )
            candidate = refresh.Candidate.parse_obj(row)
            plan = refresh.review(campaign, pc, candidate, preview_id)
            if approved is None:
                return plan
            if approved != plan:
                raise Denied()
            entry = refresh.receipt(plan, interaction_id)
            await self._record(entry, session)
            written = await self._db.dm_character_state.update_one(
                owner.query(), {"$set": {"sheet": plan.after.sheet.dict(), "hp": entry.hp}}, session=session
            )
            removed = await self._db.dm_refresh.delete_one(key, session=session)
            if written.modified_count != 1 or removed.deleted_count != 1:
                raise Conflict()
        return entry

    async def inventory_count(self, actor: Actor, expected: Grant, item: Literal["arrows", "torches"]) -> int:
        if item not in ("arrows", "torches"):
            raise Denied()
        pack = await self.owned_items(actor, expected)
        return sum(instance.quantity for instance in pack if instance.kind == item)

    async def owned_items(self, actor: Actor, expected: Grant) -> tuple[Item, ...]:
        grant = await authorize(self.authority, actor, "dm")
        if grant != expected:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if not pc.sheet or pc.character_id != grant.character_id or campaign.revision != grant.revision:
                raise Denied()
            owner = Owner(scope=scope, character_id=pc.character_id, owner_id=actor.user_id)
            pack = await inventory.owned(self._db, owner, campaign, session)
            return tuple(pack.values())

    async def change_inventory(self, actor: Actor, request: Request) -> InventoryEntry:
        """Internal validated decisions only. Never accept a replacement inventory or a proposed balance."""
        request = Request.parse_obj(request.dict())
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, request.scope, session)
            if not pc.sheet or request.character_id != pc.character_id or request.owner_id != pc.owner_id:
                raise Denied()
            if campaign.pending or campaign.rules != request.rules or campaign.revision != request.revision:
                raise Conflict()
            entry = await inventory.apply(self._db, request, campaign, pc, session)
            await self._record(entry, session)
        return entry

    async def explore(
        self, actor: Actor, expected: Grant, request: Explore, interaction_id: int
    ) -> tuple[exploration.ExplorationEntry, str] | Block:
        if type(request) is not Explore:
            raise Denied()
        result = await self.play(actor, expected, request, interaction_id)
        return result if isinstance(result, Block) else result[:2]

    async def reserve_combat(
        self,
        actor: Actor,
        grant: Grant,
        request: Operation | ExploreInstance | CombatAction | EndTurn | Drill | Move | Stance,
        interaction_id: int,
        *,
        confirmation_id: int | None = None,
    ) -> None:
        """Reserve a scoped submission independently of the outcome. Only committed delivery can replay."""
        if (
            grant.actor != actor
            or type(request) not in (*_RESERVABLE, Operation)
            or (type(request) in (*_EXACT, Operation) and confirmation_id is None)
            or type(interaction_id) is not int
            or not 0 < interaction_id < 2**63
        ):
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        request = type(request).parse_obj(request.dict())
        key = {"scope": scope.dict(), "interaction_id": interaction_id}
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if pc.character_id != grant.character_id or grant.character_owner_id != actor.user_id:
                raise Denied()
            binding = {"actor_id": actor.user_id, "character_id": pc.character_id}
            # The journal owns committed results, including those from before submission tracking.
            if await self._db.dm_action_journal.find_one(
                {**scope.query(), **binding, "interaction_id": interaction_id}, {"_id": 1}, session=session
            ):
                if confirmation_id is not None:
                    raise Denied()
                return
            if confirmation_id is not None:
                if (
                    type(confirmation_id) is not int
                    or not 0 < confirmation_id < 2**63
                    or confirmation_id == interaction_id
                    or await self._db.dm_action_journal.find_one(
                        {**scope.query(), "interaction_id": confirmation_id}, {"_id": 1}, session=session
                    )
                ):
                    raise Denied()
                # The private component and original slash must each be fresh, including after rollback.
                await self._db.dm_combat_submissions.insert_one(
                    {
                        "_id": {"scope": scope.dict(), "interaction_id": confirmation_id},
                        **binding,
                        "kind": "confirmation",
                        "submission": interaction_id,
                    },
                    session=session,
                )
                binding["confirmation_id"] = confirmation_id
            # Separate transaction and collection. A denial or failed acknowledgement cannot free this ID.
            await self._db.dm_combat_submissions.insert_one(
                {
                    "_id": key,
                    **binding,
                    "revision": grant.revision,
                    **_request_key(request),
                },
                session=session,
            )
        if campaign.revision != grant.revision or campaign.pending:
            raise Denied()

    async def _check_submission(self, state, number, session, *, request=None, confirmation_id=None):
        """A reserved ID cannot authorize another action, PC or turn, even after a rollback."""
        key = {"scope": state.scope.dict(), "interaction_id": number}
        submission = await self._db.dm_combat_submissions.find_one({"_id": key}, None, session=session)
        expected = None
        if request is not None:
            expected = {
                "_id": key,
                "actor_id": state.character.owner_id,
                "character_id": state.character.character_id,
                "revision": state.revision,
                **({"confirmation_id": confirmation_id} if confirmation_id is not None else {}),
                **_request_key(request),
            }
        if submission != expected:
            raise Denied()

    async def play(
        self,
        actor: Actor,
        expected: Grant,
        request: Explore | ExploreInstance | CombatAction | Drill | EndTurn | Move | Stance,
        interaction_id: int,
        *,
        confirmed: mechanics.Review | None = None,
        confirmation_id: int | None = None,
        deadline: float | None = None,
    ) -> (
        tuple[exploration.ExplorationEntry | combat.CombatEntry | combat.TurnEntry, str, PublicOutcome | None]
        | Block
        | Ticket
    ):
        grant = await authorize(self.authority, actor, "dm")
        if (
            grant != expected
            or type(request) not in (*_RESERVABLE, Explore)
            or (type(request) in _EXACT and not confirmed)
            or (confirmed and type(request) not in (*_EXACT, Move))
            or (confirmed is not None and (deadline is None or type(confirmation_id) is not int))
            or (confirmed is None and confirmation_id is not None)
            or type(interaction_id) is not int
            or not 0 < interaction_id < 2**63
        ):
            raise Denied()
        request = type(request).parse_obj(request.dict())
        mechanics.check_deadline(deadline)
        fighting = not isinstance(request, (Explore, ExploreInstance))
        collection = self._db.dm_combat_state if fighting else self._db.dm_scenes
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if (
                campaign.pending
                or campaign.revision != grant.revision
                or pc.character_id != grant.character_id
                or not pc.sheet
            ):
                raise Denied()
            query = _scene_query(scope, pc.owner_id, pc.character_id, fighting)
            row = await collection.find_one(query, {"_id": 0}, session=session)
            if row is None:
                return Block.RULE
            try:
                scene = _scene(row, fighting)
            except ValidationError as exc:
                if fighting and all(e["loc"][0] == "grid" and e["type"] == "value_error.missing" for e in exc.errors()):
                    return Block.GEOMETRY
                raise
            if fighting:
                scene = scene.for_player(pc.owner_id, pc.character_id)
            if (
                scene.facts.manifest.scope != scope
                or scene.facts.manifest.rules != campaign.rules
                or scene.facts.owner_id != actor.user_id
                or scene.facts.character_id != pc.character_id
            ):
                raise Denied()
            if fighting:
                interrupts.validate_release(campaign, scene)
            else:
                verify_catalog(campaign, scene.facts.manifest)
            # Reuse only a matching result. The outbox still requires an exclusive queued claim.
            previous = await self._db.dm_action_journal.find_one(
                {
                    **scope.query(),
                    "interaction_id": interaction_id,
                    "actor_id": actor.user_id,
                    "character_id": pc.character_id,
                },
                {"_id": 0},
                session=session,
            )
            if previous is not None:
                if confirmed is not None:
                    raise Denied()
                entry = combat.receipt(previous) if fighting else exploration.ExplorationEntry.parse_obj(previous)
                prefix = "combat" if fighting else "explore"
                if (
                    entry.scope != scope
                    or entry.character_id != pc.character_id
                    or entry.actor_id != actor.user_id
                    or entry.interaction_id != interaction_id
                    or (not fighting and entry.subject.target != request.target)
                    or (fighting and entry.request != request)
                    or entry.phase != Phase(action_id=f"{prefix}:{interaction_id}", phase_id="resolve")
                ):
                    raise Denied()
                return _summaries(entry, scene, replayed=True)
            state = PlayerState(
                scope=scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=None
            )
            await self._check_submission(
                state,
                interaction_id,
                session,
                request=request if fighting or confirmed else None,
                confirmation_id=confirmation_id,
            )
            if isinstance(request, Invocation) and not scene.automation:
                return Block.EFFECT
            tactical = fighting and scene.turns and isinstance(scene.turns.reactions, initiative.Tactics)
            if isinstance(request, Stance) and not tactical:
                return Block.EFFECT
            if tactical and isinstance(request, Drill):
                return Block.EFFECT
            if (
                fighting
                and scene.turns
                and scene.turns.reactions
                and (
                    isinstance(request, CombatAction)
                    or (tactical and isinstance(request, (Move, Stance)))
                    or (isinstance(request, EndTurn) and isinstance(scene.turns.reactions, initiative.Patrol))
                )
            ):
                return await interrupts.begin(
                    self, campaign, state, scene, request, interaction_id, session, review=confirmed, deadline=deadline
                )
            if isinstance(request, (EndTurn, Drill, Move)):
                roster = ()
                if scene.turns and isinstance(request, EndTurn):
                    if initiative.authorize_turn(state, scene.turns) != scene.turns.active:
                        return Block.TIMING
                    roster = await self._roster(state, scene.turns, session)
                result = combat.prepare_turn(state, scene, request, interaction_id, roster)
                if isinstance(result, Block):
                    return result
                attempt, updated = result
            elif isinstance(request, ExploreInstance):
                if await self._db.dm_combat_state.find_one(
                    _scene_query(scope, pc.owner_id, pc.character_id, True), {"_id": 1}, session=session
                ):
                    raise Denied()
                attempt = exploration.prepare_instance(state, scene, request, interaction_id)
            else:
                prepare = combat.prepare if fighting else exploration.prepare
                attempt = prepare(state, scene, request, interaction_id)
            if isinstance(attempt, Block):
                return attempt
            if confirmed:
                roster = await self._roster(state, scene.turns, session) if isinstance(request, Move) else ()
                confirmed.verify(state, scene, attempt, roster=roster)
            # Claim the campaign revision and unique interaction BEFORE drawing any dice.
            # The provisional journal row and outbox are never visible outside this transaction.
            await self._record(attempt, session)
            mechanics.check_deadline(deadline)
            if isinstance(attempt, combat.TurnEntry):
                entry = attempt
                changes = {}
                if entry.path:
                    grid = scene.grid.moved(pc.character_id, entry.path[-1])
                    changes["grid"] = grid.dict()
                await self._write_turns(query, scene, updated, changes, session)
                if entry.path:
                    scene = scene.copy(update={"grid": grid, "turns": updated})
            elif fighting:
                entry = await self._resolve_combat(state, attempt, scene, query, session)
            else:
                entry = exploration.resolve(state, attempt, scene)
            if not fighting and (entry.discoveries or entry.costs):
                changes = {}
                if entry.discoveries:
                    changes["$addToSet"] = {"discovered": {"$each": list(entry.discoveries)}}
                if entry.costs:
                    query["facts.action_available"] = True
                    changes["$set"] = {"facts.action_available": False}
                changed = await self._db.dm_scenes.update_one(query, changes, session=session)
                if changed.modified_count != 1:
                    raise Conflict()
                scene = scene.copy(update={"discovered": scene.discovered + entry.discoveries})
            written = await self._db.dm_action_journal.replace_one(
                {**scope.query(), **entry.phase.query()}, entry.dict(), session=session
            )
            if written.matched_count != 1:
                raise Conflict()
            if entry.observable(scene) is not None:
                # The private resolve row was reserved before rolling. A distinct audience has its own CAS.
                party = Delivery(
                    scope=entry.scope,
                    actor_id=entry.actor_id,
                    character_id=entry.character_id,
                    phase=Phase(action_id=entry.phase.action_id, phase_id="party"),
                    status="queued",
                    public_result=True,
                )
                await self._db.dm_outbox.insert_one(party.dict(), session=session)
        return _summaries(entry, scene, replayed=False)

    async def _roster(
        self, state: PlayerState, turns: initiative.Turns, session, *, settled=False
    ) -> tuple[PlayerState, ...]:
        # Preserve only linked local PC data, in the approved order. No native/global character lookup.
        if initiative.authorize_turn(state, turns) != turns.active and not settled:
            raise Denied()
        bindings = [{"owner_id": seat.owner_id, "character_id": seat.character_id} for seat in turns.order]
        rows = self._db.dm_character_state.find({**state.scope.query(), "$or": bindings}, {"_id": 0}, session=session)
        roster = {}
        async for row in rows:
            if Scope.parse_obj(row.pop("scope")) != state.scope:
                raise Denied()
            pc = Character.parse_obj(row)
            if not pc.sheet:
                raise Denied()
            roster[turns.member(pc.owner_id, pc.character_id)] = state.copy(update={"character": pc})
        if len(roster) != len(turns.order):
            raise Denied()
        return tuple(roster[seat] for seat in turns.order)

    async def _write_turns(self, query, scene: combat.Encounter, turns: initiative.Turns, changes: dict, session):
        result = await self._db.dm_combat_state.update_one(
            {
                **query,
                "encounter_id": scene.encounter_id,
                # Old v1 documents predate the optional reactions field.
                "turns": (
                    scene.turns.dict()
                    if scene.turns.reactions
                    else {"$in": [scene.turns.dict(), scene.turns.dict(exclude={"reactions"})]}
                ),
                "grid": scene.grid.dict() if scene.grid else None,
            },
            {"$set": {**changes, "turns": turns.dict()}},
            session=session,
        )
        if result.modified_count != 1:
            raise Conflict()

    async def _resolve_combat(
        self, state: PlayerState, attempt: combat.Attempt, encounter: combat.Encounter, query: dict, session
    ) -> combat.CombatEntry:
        from ai_dm.integrations.avrae import Detached

        stage = Detached(state)
        entry = await stage.automate(attempt)
        sheet = stage.character().sheet
        pc = state.character
        updated = await self._db.dm_character_state.update_one(
            {**state.scope.query(), "owner_id": pc.owner_id, "character_id": pc.character_id},
            {"$set": {"sheet": sheet.dict()}},
            session=session,
        )
        if updated.modified_count != 1:
            raise Conflict()
        hp = {impact.instance_id: impact.hp for impact in entry.impacts}
        changes = {
            f"targets.{i}.hp": hp[npc.instance_id] for i, npc in enumerate(encounter.targets) if npc.instance_id in hp
        }
        if encounter.turns:
            spent = initiative.spend(state, encounter.turns, attempt.request.kind)
            if isinstance(spent, Block) or spent[1] != entry.costs[0]:
                raise Conflict()
            await self._write_turns(query, encounter, spent[0], changes, session)
            return entry
        updated = await self._db.dm_combat_state.update_one(
            {**query, "encounter_id": encounter.encounter_id, "facts.action_available": True},
            {"$set": {**changes, "facts.action_available": False}},
            session=session,
        )
        if updated.modified_count != 1:
            raise Conflict()
        return entry

    async def commit(self, actor: Actor, prepared: Checkpoint) -> Entry:
        return await self._commit(actor, prepared)

    async def associate(self, actor: Actor, state: PlayerState, interaction_id: int, sheet: LocalSheet) -> Entry:
        """Consume exactly the preassigned snapshot in a single terminal checkpoint."""
        prepared = Checkpoint(
            scope=state.scope,
            rules=state.rules,
            revision=state.revision,
            character_id=state.character.character_id,
            interaction_id=interaction_id,
            phase=Phase(action_id=f"associate:{interaction_id}", phase_id="associate"),
            waiting=False,
            hp=state.character.hp,
            rolls=(),
            costs=(),
        )
        return await self._commit(actor, prepared, LocalSheet.parse_obj(sheet.dict()))

    async def _commit(self, actor: Actor, prepared: Checkpoint, association: LocalSheet | None = None) -> Entry:
        result = Checkpoint.parse_obj(prepared.dict())
        _route(actor)
        entry = Entry(**result.dict(), actor_id=actor.user_id, committed_revision=result.revision + 1)
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, result.scope, session)
            if result.character_id != pc.character_id:
                raise Denied()
            if result.rules != campaign.rules or result.revision != campaign.revision:
                raise Conflict()
            changes = {"$set": {"hp": result.hp}}
            if association is not None:
                if pc.staged != association or pc.hp != result.hp:
                    raise Conflict()
                changes = {"$unset": {"staged": ""}, "$set": {"sheet": association.dict()}}
            elif pc.sheet or pc.staged:
                # Preserve the same HP invariant on every checkpoint, including legacy HP-only updates.
                Character.parse_obj({**pc.dict(), "hp": result.hp})
            if result.previous_phase_id is None:
                if campaign.pending is not None:
                    raise Conflict()
            else:
                previous = Phase(action_id=result.phase.action_id, phase_id=result.previous_phase_id)
                if campaign.pending != previous or not await self._db.dm_action_journal.find_one(
                    {
                        **result.scope.query(),
                        **previous.query(),
                        "actor_id": actor.user_id,
                        "character_id": pc.character_id,
                        "committed_revision": result.revision,
                        "waiting": True,
                        "rules": result.rules.dict(),
                    },
                    {"_id": 1},
                    session=session,
                ):
                    raise Conflict()
            updated = await self._db.dm_character_state.update_one(
                {**result.scope.query(), "owner_id": actor.user_id, "character_id": pc.character_id},
                changes,
                session=session,
            )
            if updated.matched_count != 1:
                raise Conflict()
            await self._record(entry, session)
        return entry

    async def _record(self, entry: Entry, session) -> None:
        """All campaign changes share one revision, journal and outbox transaction."""
        if entry.waiting:
            await content_fence(self._db, entry.scope, session)
        delivery = Delivery(
            scope=entry.scope,
            actor_id=entry.actor_id,
            character_id=entry.character_id,
            phase=entry.phase,
            status="queued",
        )
        changed = await self._db.dm_campaigns.update_one(
            {**entry.scope.query(), "revision": entry.revision, "rules": entry.rules.dict()},
            {"$inc": {"revision": 1}, "$set": {"pending": entry.phase.dict() if entry.waiting else None}},
            session=session,
        )
        if changed.matched_count != 1:
            raise Conflict()
        await self._db.dm_action_journal.insert_one(entry.dict(), session=session)
        await self._db.dm_outbox.insert_one(delivery.dict(), session=session)

    async def recorded(self, actor: Actor, scope: Scope, phase: Phase) -> Entry | None:
        """Use after restart or uncertain commit. No recalculation or implicit delivery."""
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            doc = await self._db.dm_action_journal.find_one(
                {
                    **campaign.scope.query(),
                    **Phase.parse_obj(phase.dict()).query(),
                    "actor_id": actor.user_id,
                    "character_id": pc.character_id,
                },
                {"_id": 0},
                session=session,
            )
            if doc and "world_digest" in doc:
                return WorldEntry.parse_obj(doc)
            if doc and "review" in doc:
                return refresh.RefreshEntry.parse_obj(doc)
            if doc and "encounter_id" in doc:
                return combat.receipt(doc)
            if doc and "scene_id" in doc:
                return exploration.ExplorationEntry.parse_obj(doc)
            if doc and "change" in doc:
                return InventoryEntry.parse_obj(doc)
            return Entry.parse_obj(doc) if doc else None

    async def outstanding(self, actor: Actor, scope: Scope) -> list[Delivery]:
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            cursor = self._db.dm_outbox.find(
                {
                    **campaign.scope.query(),
                    "actor_id": actor.user_id,
                    "character_id": pc.character_id,
                    "status": {"$in": ["queued", "sending", "uncertain"]},
                },
                {"_id": 0},
                session=session,
            )
            return [Delivery.parse_obj(row) async for row in cursor]

    async def transition(
        self,
        actor: Actor,
        scope: Scope,
        phase: Phase,
        target: Literal["sending", "delivered", "uncertain"],
        *,
        public_fact: Fact | None = None,
    ) -> Delivery:
        """Claim once before I/O. Never automatically requeue an ambiguous send."""
        if target not in ("sending", "delivered", "uncertain"):
            raise Conflict()
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            row = await self._db.dm_outbox.find_one_and_update(
                {
                    **campaign.scope.query(),
                    **Phase.parse_obj(phase.dict()).query(),
                    "actor_id": actor.user_id,
                    "character_id": pc.character_id,
                    "status": "queued" if target == "sending" else "sending",
                },
                {"$set": {"status": target}},
                projection={"_id": 0},
                return_document=ReturnDocument.AFTER,
                session=session,
            )
            if row is None:
                raise Conflict()
            delivery = Delivery.parse_obj(row)
            if target == "sending" and delivery.public_result != (public_fact is not None):
                raise Denied()
            if target == "sending" and phase.action_id.startswith("world:"):
                fact = await worlds.validate_delivery(self._db, campaign, pc, delivery, session)
                if delivery.public_result and fact is not public_fact:
                    raise Denied()
            elif target == "sending" and public_fact is not None:
                entry = await self._party_entry(campaign, pc, delivery, session)
                if await self._public_fact(campaign, entry, session) is not public_fact:
                    raise Denied()
            return delivery

    async def exploration_dispatch(self, actor: Actor, delivery: Delivery) -> str:
        """Rebuild the private result from the journal and current earned owner evidence."""
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, delivery.scope, session)
            key = {
                **campaign.scope.query(),
                **delivery.phase.query(),
                "actor_id": actor.user_id,
                "character_id": pc.character_id,
            }
            row = await self._db.dm_action_journal.find_one(key, {"_id": 0}, session=session)
            entry = exploration.ExplorationEntry.parse_obj(row)
            if (
                entry.phase != Phase(action_id=f"explore:{entry.interaction_id}", phase_id="resolve")
                or entry.committed_revision > campaign.revision
                or not pc.sheet
            ):
                raise Denied()
            query = _scene_query(campaign.scope, actor.user_id, pc.character_id, False)
            scene = _scene(await self._db.dm_scenes.find_one(query, {"_id": 0}, session=session), False)
            verify_catalog(campaign, scene.facts.manifest)
            return entry.summary(scene)

    async def _party_entry(
        self, campaign: CampaignState, pc: Character, delivery: Delivery, session
    ) -> combat.CombatEntry | combat.TurnEntry | exploration.ExplorationEntry:
        if (
            delivery.scope != campaign.scope
            or delivery.actor_id != pc.owner_id
            or delivery.character_id != pc.character_id
            or delivery.status != "sending"
            or delivery.phase.phase_id != "party"
            or not delivery.public_result
            or not pc.sheet
        ):
            raise Denied()
        phase = Phase(action_id=delivery.phase.action_id, phase_id="resolve")
        key = {
            **campaign.scope.query(),
            **phase.query(),
            "actor_id": pc.owner_id,
            "character_id": pc.character_id,
        }
        record = await self._db.dm_action_journal.find_one(key, {"_id": 0}, session=session)
        fighting = phase.action_id.startswith("combat:")
        entry = combat.receipt(record) if fighting else exploration.ExplorationEntry.parse_obj(record)
        prefix = "combat" if fighting else "explore"
        if (
            entry.scope != campaign.scope
            or entry.phase != phase
            or phase.action_id != f"{prefix}:{entry.interaction_id}"
            or entry.actor_id != pc.owner_id
            or entry.character_id != pc.character_id
            or entry.rules != campaign.rules
            or entry.committed_revision > campaign.revision
            or (fighting and entry.spatial and entry.committed_revision != campaign.revision)
        ):
            raise Denied()
        return entry

    async def _public_fact(
        self,
        campaign: CampaignState,
        entry: combat.CombatEntry | combat.TurnEntry | exploration.ExplorationEntry,
        session,
    ) -> Fact:
        fighting = isinstance(entry, combat.CombatEntry | combat.TurnEntry)
        collection = self._db.dm_combat_state if fighting else self._db.dm_scenes
        query = _scene_query(entry.scope, entry.actor_id, entry.character_id, fighting)
        if session is None and (campaign.catalog_digest or (fighting and entry.spatial)):
            # Final dispatch needs one fresh snapshot of both visibility and revision. A turn can
            # commit after the outbox check even when it leaves every position unchanged.
            rows = (
                await collection.with_options(read_concern=ReadConcern("snapshot"))
                .aggregate([
                    {"$match": query},
                    {
                        "$lookup": {
                            "from": "dm_campaigns",
                            "pipeline": [{"$match": entry.scope.query()}, {"$project": {"_id": 0}}],
                            "as": "_audience_campaign",
                        }
                    },
                    {"$project": {"_id": 0}},
                ])
                .to_list(length=2)
            )
            if len(rows) != 1 or len(rows[0]["_audience_campaign"]) != 1:
                raise Denied()
            current = rows[0]
            campaign = CampaignState.parse_obj(current.pop("_audience_campaign")[0])
            if (
                campaign.scope != entry.scope
                or campaign.rules != entry.rules
                or (fighting and entry.spatial and campaign.revision != entry.committed_revision)
            ):
                raise Denied()
        else:
            current = await collection.find_one(query, {"_id": 0}, session=session)
        scene = _scene(current, fighting)
        verify_catalog(campaign, scene.facts.manifest)
        if fighting:
            scene = scene.for_player(entry.actor_id, entry.character_id)
        entry.validate_scene(scene)
        fact = entry.observable(scene)
        if fact is None:
            raise Denied()
        return fact

    async def public_dispatch(self, actor: Actor, delivery: Delivery) -> Fact:
        """Recheck the owned PC, exact live claim and committed result before public I/O."""
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, delivery.scope, session)
            key = {
                **campaign.scope.query(),
                **delivery.phase.query(),
                "actor_id": actor.user_id,
                "character_id": pc.character_id,
            }
            row = await self._db.dm_outbox.find_one(key, {"_id": 0}, session=session)
            if Delivery.parse_obj(row) != delivery:
                raise Denied()
            if delivery.phase.action_id.startswith("world:"):
                if not delivery.public_result:
                    raise Denied()
                return await worlds.validate_delivery(self._db, campaign, pc, delivery, session)
            entry = await self._party_entry(campaign, pc, delivery, session)
        # Read the audience last, outside the earlier snapshot, to see revocation during the checks above.
        return await self._public_fact(campaign, entry, session=None)

    async def map_snapshot(
        self,
        actor: Actor,
        grant: Grant,
        *,
        movement: Delivery | None = None,
        opening: Delivery | None = None,
        claim: Delivery | None = None,
    ) -> Snapshot | None:
        """One consistent read of the current owner, policy, board, initiative and any live claim."""
        if await authorize(self.authority, actor, "dm") != grant:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if (
                campaign.pending
                or campaign.revision != grant.revision
                or not pc.sheet
                or pc.character_id != grant.character_id
            ):
                raise Denied()
            row = await self._db.dm_combat_state.find_one(
                _scene_query(scope, actor.user_id, pc.character_id, True), {"_id": 0}, session=session
            )
            if not row or not row.get("party_map"):
                return None
            scene = _scene(row, True).for_player(actor.user_id, pc.character_id)
            if scene.facts.manifest.scope != scope or scene.facts.manifest.rules != campaign.rules:
                raise Denied()
            verify_catalog(campaign, scene.facts.manifest)
            view = project(scene)
            if view is None:
                return None
            # An encounter opens when all its linked seats are associated, regardless of turn order.
            for seat in scene.turns.order:
                owner = Actor(actor.guild_id, actor.channel_id, int(seat.owner_id))
                _, linked = await self._player(owner, scope, session)
                if linked.character_id != seat.character_id or not linked.sheet:
                    return None
            if opening:
                record = await self._db.dm_action_journal.find_one(
                    {**scope.query(), **opening.phase.query()}, {"_id": 0}, session=session
                )
                entry = Entry.parse_obj(record)
                if (
                    opening.scope != scope
                    or opening.actor_id != actor.user_id
                    or opening.character_id != pc.character_id
                    or entry.scope != scope
                    or entry.actor_id != actor.user_id
                    or entry.character_id != pc.character_id
                    or entry.phase != opening.phase
                    or entry.committed_revision != campaign.revision
                    or entry.phase != Phase(action_id=f"associate:{entry.interaction_id}", phase_id="associate")
                ):
                    raise Denied()
            if movement:
                entry = await self._party_entry(campaign, pc, movement, session)
                if not isinstance(entry, combat.TurnEntry) or entry.observable(scene) is not Fact.MOVE:
                    raise Denied()
                entry.validate_scene(scene)
                # Compare the two committed endpoints. A loop or an off-chart move needs only its normal narration.
                prior = scene.grid.moved(pc.character_id, entry.path[0])
                if project(scene.copy(update={"grid": prior})) == view:
                    return None
            if movement or claim:
                delivery = movement or claim
                current = await self._db.dm_outbox.find_one(
                    {**scope.query(), **delivery.phase.query()}, {"_id": 0}, session=session
                )
                if Delivery.parse_obj(current) != delivery or delivery.status != "sending":
                    raise Denied()
            return Snapshot(
                scope=scope,
                rules=campaign.rules,
                revision=campaign.revision,
                encounter_id=scene.encounter_id,
                view=view,
            )

    async def claim_map(self, actor: Actor, grant: Grant, snapshot: Snapshot) -> Delivery:
        """One standalone party send per encounter revision, using the existing unique outbox index."""
        if await self.map_snapshot(actor, grant) != snapshot:
            raise Denied()
        claim = Delivery(
            scope=snapshot.scope,
            actor_id=actor.user_id,
            character_id=grant.character_id,
            phase=Phase(action_id=f"map:{snapshot.revision}", phase_id=snapshot.encounter_id),
            public_result=True,
            status="sending",
        )
        async with transaction(self._db) as session:
            await self._db.dm_outbox.insert_one(claim.dict(), session=session)
        return claim
