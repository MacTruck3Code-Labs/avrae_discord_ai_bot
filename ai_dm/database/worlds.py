"""Adventure play shares the campaign revision, action journal, inventory and audience-specific outbox."""

from typing import TYPE_CHECKING

from ai_dm import world
from ai_dm.content_review import digest
from ai_dm.database import inventory
from ai_dm.database.library import Library
from ai_dm.database.models import AdventureStart, CampaignState, Character, Cost, Delivery, Phase, PlayerState, Scope
from ai_dm.database.schema import Conflict, transaction
from ai_dm.inventory import Owner, Request, Spend
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole, authorize

if TYPE_CHECKING:
    from ai_dm.database.store import Store


def _key(start: AdventureStart) -> dict:
    return {**{f"start.{key}": val for key, val in start.scope.query().items()}, "start.version": start.version}


async def saved(db, start: AdventureStart, session) -> world.World | None:
    """One continuation per scoped version. A missing save with history is never a fresh start."""
    key = _key(start)
    row = await db.dm_worlds.find_one(key, {"_id": 0}, session=session)
    last = await db.dm_action_journal.find_one(
        {**start.scope.query(), "start.version": start.version},
        {"_id": 0},
        sort=[("committed_revision", -1)],
        session=session,
    )
    if row is None and last is None:
        return None
    snapshot = world.World.parse_obj(row)
    entry = world.WorldEntry.parse_obj(last)
    if snapshot.start != start or entry.start != start or entry.world_digest != digest(snapshot):
        raise Denied()
    return snapshot


async def _graph(db, campaign: CampaignState, session):
    from ai_dm.database.adventures import Approval, Change

    start = campaign.adventure
    key = campaign.scope.query()
    change = Change.parse_obj(
        await db.dm_adventure_changes.find_one(key, {"_id": 0}, sort=[("campaign_revision", -1)], session=session)
    )
    approval = Approval.parse_obj(
        await db.dm_adventure_templates.find_one(
            {**key, "owner_id": start.owner_id, "version": start.version}, {"_id": 0}, session=session
        )
    )
    template = approval.template
    job = await db.dm_sourcebooks.find_one(
        {**key, "owner_id": start.owner_id, "_id": template.job_id}, {"_id": 0}, session=session
    )
    graph = template.graph
    if (
        change.after != start
        or not approval.campaign_revision < change.campaign_revision <= campaign.revision
        or (approval.scope, approval.owner_id, approval.version) != (start.scope, start.owner_id, start.version)
        or graph.edition != start.edition
        or not job
        or Library._check(job, start.scope, start.owner_id) != template.job
        or not any(c.id == start.chapter and c.start == start.location for c in graph.chapters)
        or not any(r.id == start.location and len(r.spawns) >= len(start.party) for r in graph.locations)
    ):
        raise Denied()
    return graph


async def _party(db, start: AdventureStart, session) -> tuple[str, ...]:
    roster = {}
    async for row in db.dm_character_state.find(
        {**start.scope.query(), "owner_id": {"$in": start.party}}, {"_id": 0}, session=session
    ):
        if Scope.parse_obj(row.pop("scope")) != start.scope:
            raise Denied()
        pc = Character.parse_obj(row)
        if not pc.sheet or pc.owner_id not in start.party or pc.owner_id in roster:
            raise Denied()
        roster[pc.owner_id] = pc.character_id
    if set(roster) != set(start.party):
        raise Denied()
    return tuple(roster[owner] for owner in start.party)


async def _offer(db, campaign, attempt, session):
    owner = Owner(scope=attempt.scope, character_id=attempt.character_id, owner_id=attempt.actor_id)
    pack = await inventory.owned(db, owner, campaign, session)
    choices = [i for i in pack.values() if i.kind == "consumable" and i.definition_id == "ration"]
    if len(choices) != 1:
        raise Denied()
    item = choices[0]
    request = Request(
        **owner.dict(),
        rules=attempt.rules,
        revision=attempt.revision,
        interaction_id=attempt.interaction_id,
        change=Spend(kind="consume", instance_id=item.instance_id, amount=1),
    )
    original = await inventory.item_change(db, request, campaign, session)
    return attempt.copy(update={"original": original, "costs": (Cost(resource_id=item.instance_id, amount=1),)})


async def play(
    store: "Store", actor: Actor, grant: Grant, action: world.Action, number: int
) -> tuple[world.WorldEntry, str] | str:
    if (
        await authorize(store.authority, actor, "dm") != grant
        or type(action) is not str
        or action not in world.PHRASES.values()
        or type(number) is not int
        or not 0 < number < 2**63
    ):
        raise Denied()
    db = store._db
    scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
    async with transaction(db) as session:
        campaign, pc = await store._player(actor, scope, session)
        start = campaign.adventure
        if (
            not start
            or campaign.pending
            or campaign.revision != grant.revision
            or campaign.role(start.owner_id) != OperatorRole.HOST
            or pc.character_id != grant.character_id
            or not pc.sheet
            or pc.sheet.fails == 3
            or (pc.sheet.beyond and pc.sheet.beyond.rules != campaign.rules)
            or not pc.hp
            or actor.user_id not in start.party
        ):
            raise Denied()
        # Do not bypass initiative, held decisions, effects or another scene's visibility with an overworld action.
        scene = {f"facts.manifest.{key}": value for key, value in scope.query().items()}
        for collection in (db.dm_combat_state, db.dm_scenes):
            if await collection.find_one(scene, {"_id": 1}, session=session):
                raise Denied()
        graph = await _graph(db, campaign, session)
        characters = await _party(db, start, session)
        current = await saved(db, start, session)
        if current and current.characters != characters:
            raise Denied()
        previous = await db.dm_action_journal.find_one(
            {**scope.query(), "interaction_id": number}, {"_id": 0}, session=session
        )
        if previous:
            entry = world.WorldEntry.parse_obj(previous)
            if (
                entry.start != start
                or entry.actor_id != pc.owner_id
                or entry.character_id != pc.character_id
                or entry.action != action
                or entry.interaction_id != number
                or entry.rules != campaign.rules
                or entry.committed_revision != campaign.revision
                or not current
                or entry.world_digest != digest(current)
            ):
                raise Denied()
            return entry, entry.summary(graph, current)
        if current is None:
            if action != "begin":
                return "Begin the adventure first."
            current = world.World(
                start=start, characters=characters, location=start.location, visited=(start.location,)
            )
        elif action == "begin":
            return current.describe(graph, pc.character_id)
        state = PlayerState(scope=scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=None)
        attempt = world.prepare(state, graph, current, action, number)
        if isinstance(attempt, str):
            return attempt
        # Reserve the interaction, campaign revision, authored DC and modifier before any die or cost.
        await store._record(attempt, session)
        if attempt.check:
            from ai_dm.integrations.avrae import Detached

            attempt = attempt.copy(update={"rolls": (Detached(state).check(attempt.check.skill),)})
        if action == "offer":
            attempt = await _offer(db, campaign, attempt, session)
        updated = world.advance(graph, current, attempt)
        prior_events = len(current.fired)
        entry = world.WorldEntry(
            **attempt.dict(),
            location=updated.location,
            minutes=updated.minutes,
            fired=updated.fired[prior_events:],
            world_digest=digest(updated),
        )
        if action == "begin":
            await db.dm_worlds.insert_one(updated.dict(), session=session)
        else:
            result = await db.dm_worlds.replace_one(_key(start), updated.dict(), session=session)
            if result.modified_count != 1:
                raise Conflict()
        written = await db.dm_action_journal.replace_one(
            {**scope.query(), **entry.phase.query()}, entry.dict(), session=session
        )
        if written.matched_count != 1:
            raise Conflict()
        public = Delivery(
            scope=scope,
            actor_id=pc.owner_id,
            character_id=pc.character_id,
            phase=Phase(action_id=entry.phase.action_id, phase_id="party"),
            status="queued",
            public_result=True,
        )
        await db.dm_outbox.insert_one(public.dict(), session=session)
    return entry, entry.summary(graph, updated)


async def validate_delivery(db, campaign: CampaignState, pc: Character, delivery: Delivery, session):
    """Re-check the exact audience and committed action before claiming either destination and before public I/O."""
    start = campaign.adventure
    if (
        not start
        or not pc.sheet
        or campaign.role(start.owner_id) != OperatorRole.HOST
        or delivery.scope != campaign.scope
        or delivery.actor_id != pc.owner_id
        or delivery.character_id != pc.character_id
        or delivery.phase.phase_id != ("party" if delivery.public_result else "resolve")
        or delivery.status != "sending"
    ):
        raise Denied()
    phase = Phase(action_id=delivery.phase.action_id, phase_id="resolve")
    row = await db.dm_action_journal.find_one({**campaign.scope.query(), **phase.query()}, {"_id": 0}, session=session)
    entry = world.WorldEntry.parse_obj(row)
    if (
        entry.start != start
        or entry.phase != phase
        or entry.actor_id != pc.owner_id
        or entry.character_id != pc.character_id
        or entry.rules != campaign.rules
        or entry.committed_revision != campaign.revision
    ):
        raise Denied()
    if not delivery.public_result:
        # Private text can contain earned secrets. Check the source declaration and save before releasing it.
        await _graph(db, campaign, session)
        current = await saved(db, start, session)
        if not current or entry.world_digest != digest(current):
            raise Denied()
    return world.OBSERVABLE[entry.action]
