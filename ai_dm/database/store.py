"""Only trusted services prepare mutations. Discord receives the read-only authority."""

from typing import Literal

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from ai_dm.database import inventory
from ai_dm.database.models import (
    Campaign,
    CampaignState,
    Character,
    Checkpoint,
    Delivery,
    Entry,
    LocalSheet,
    Phase,
    PlayerState,
    Scope,
)
from ai_dm.database.schema import Conflict, migrate, transaction
from ai_dm.inventory import InventoryEntry, Item, Owner, Request
from ai_dm.permissions import Actor, Denied, Grant, authorize


def _route(actor: Actor) -> dict:
    if not isinstance(actor, Actor) or not actor.valid():
        raise Denied()
    return {"scope.guild_id": actor.guild_id, "scope.channel_id": actor.channel_id}


async def _binding(db, actor: Actor, session) -> tuple[CampaignState, Character | None]:
    document = await db.dm_campaigns.find_one(_route(actor), {"_id": 0}, session=session)
    if document is None or not isinstance(document.get("scope"), dict):
        raise Denied()
    campaign = CampaignState.parse_obj(document)
    if campaign.scope.guild_id != actor.guild_id or campaign.scope.channel_id != actor.channel_id:
        raise Denied()
    row = await db.dm_character_state.find_one(
        {**campaign.scope.query(), "owner_id": actor.user_id}, {"_id": 0}, session=session
    )
    if row is None:
        return campaign, None
    # Dotted Mongo predicates can match arrays and numerically equal floats.
    # Validate the actual stored binding before granting access to this PC.
    scope = row.pop("scope", None)
    if not isinstance(scope, dict) or Scope.parse_obj(scope) != campaign.scope:
        raise Denied()
    return campaign, Character.parse_obj(row)


class MongoAuthority:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db

    async def resolve(self, actor: Actor) -> Grant | None:
        async with transaction(self._db) as session:
            campaign, pc = await _binding(self._db, actor, session)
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
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self.authority = MongoAuthority(db)

    @classmethod
    async def open(cls, db: AsyncIOMotorDatabase) -> "Store":
        await migrate(db)
        return cls(db)

    async def provision(
        self, campaign: Campaign, characters: tuple[Character, ...], *, loot: tuple[Item, ...] = ()
    ) -> None:
        """Trusted bootstrap only. Insert-only, no enrollment command or role update API."""
        initial = CampaignState(**campaign.dict(), revision=0)
        records = []
        for item in characters:
            pc = Character.parse_obj(item.dict())
            if pc.sheet is not None:
                raise Denied()  # Association requires the owning player's dm interaction.
            records.append({**pc.dict(exclude_none=True), "scope": initial.scope.dict()})
        async with transaction(self._db) as session:
            await self._db.dm_campaigns.insert_one(initial.dict(), session=session)
            for record in records:
                await self._db.dm_character_state.insert_one(record, session=session)

            for allocation in loot:
                item = Item.parse_obj(allocation.dict())
                if (
                    item.scope != initial.scope
                    or item.rules != initial.rules
                    or not item.offered
                    or item.instance_id.startswith("split:")
                    or not any(
                        pc.character_id == item.character_id and pc.owner_id == item.owner_id for pc in characters
                    )
                ):
                    raise Denied()
                await self._db.dm_inventory.insert_one(item.dict(), session=session)

    async def _player(self, actor: Actor, scope: Scope, session) -> tuple[CampaignState, Character]:
        campaign, pc = await _binding(self._db, actor, session)
        if campaign.scope != scope or pc is None or pc.owner_id != actor.user_id:
            raise Denied()
        return campaign, pc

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
        if type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if campaign.pending or await self._db.dm_action_journal.find_one(
                {**scope.query(), "interaction_id": interaction_id}, {"_id": 1}, session=session
            ):
                raise Denied()
            return PlayerState(
                scope=campaign.scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=None
            )

    async def inventory_count(self, actor: Actor, expected: Grant, item: Literal["arrows", "torches"]) -> int:
        grant = await authorize(self.authority, actor, "dm")
        if grant != expected or item not in ("arrows", "torches"):
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        async with transaction(self._db) as session:
            campaign, pc = await self._player(actor, scope, session)
            if not pc.sheet or pc.character_id != grant.character_id or campaign.revision != grant.revision:
                raise Denied()
            owner = Owner(scope=scope, character_id=pc.character_id, owner_id=actor.user_id)
            pack = await inventory.owned(self._db, owner, campaign, session)
            return sum(instance.quantity for instance in pack.values() if instance.kind == item)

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
        self, actor: Actor, scope: Scope, phase: Phase, target: Literal["sending", "delivered", "uncertain"]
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
            return Delivery.parse_obj(row)
