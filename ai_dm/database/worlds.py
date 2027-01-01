"""Adventure play shares the campaign revision, action journal, inventory and audience-specific outbox."""

import asyncio
from typing import TYPE_CHECKING

from ai_dm import campaign_context, exploration, mechanics, world, world_scene
from ai_dm.content_review import digest
from ai_dm.database import inventory
from ai_dm.database.models import AdventureStart, CampaignState, Character, Delivery, Phase, PlayerState, Scope
from ai_dm.database.schema import Conflict, transaction
from ai_dm.inventory import Owner, Request, Spend
from ai_dm.planning import Block, ExploreInstance
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole, authorize

if TYPE_CHECKING:
    from ai_dm.database.store import Store


def _key(start: AdventureStart) -> dict:
    return {**{f"start.{key}": val for key, val in start.scope.query().items()}, "start.version": start.version}


async def saved(db, start: AdventureStart, revision: int, session) -> world.World | None:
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
    if (
        snapshot.start != start
        or entry.start != start
        or entry.world_digest != digest(snapshot)
        or entry.committed_revision > revision
        or entry.location != snapshot.location
        or entry.minutes != snapshot.minutes
        or snapshot.characters[start.party.index(entry.actor_id)] != entry.character_id
    ):
        raise Denied()
    return snapshot


async def _template(db, campaign, actor, session):
    from ai_dm.database.adventures import Change, approved_template

    change = Change.parse_obj(
        await db.dm_adventure_changes.find_one(
            campaign.scope.query(), {"_id": 0}, sort=[("campaign_revision", -1)], session=session
        )
    )
    if change.after != campaign.adventure or change.campaign_revision > campaign.revision:
        raise Denied()
    return await approved_template(db, campaign, actor, session, activated_at=change.campaign_revision)


async def _verified(store, actor, scope, grant):
    from ai_dm.database.adventures import verified_graph

    async with transaction(store._db) as session:
        campaign, pc = await store._player(actor, scope, session)
        if campaign.pending or campaign.revision != grant.revision or pc.character_id != grant.character_id:
            raise Denied()
        template = await _template(store._db, campaign, actor, session)
    await asyncio.to_thread(verified_graph, template)
    return template


async def _clear(db, scope, session):
    # A static scene or encounter has its own visibility, action economy and pending decisions.
    query = {f"facts.manifest.{key}": value for key, value in scope.query().items()}
    for collection in (db.dm_combat_state, db.dm_scenes):
        if await collection.find_one(query, {"_id": 1}, session=session):
            raise Denied()


async def _project(db, campaign, state, template, current, number, session):
    from ai_dm.database.releases import active_projection

    books = await active_projection(db, campaign, session)
    scene = world_scene.project(state, template.graph, current, books.catalog)
    if not scene.facts.can_act:
        return scene
    ration = await _ration(db, campaign, state, session)
    options = []
    for action in world.ROOM_OPTIONS:
        try:
            prepared = world.prepare(state, template.graph, current, action, number, ration=ration)
        except Denied:
            continue
        if isinstance(prepared, world.Attempt):
            options.append(prepared)
    return scene.copy(update={"options": tuple(options)})


async def context(store, actor, grant, number, campaign, state):
    """Read an independently journaled visit. Selection alone cannot supply scene or terrain."""
    db, start = store._db, campaign.adventure
    template = await _verified(store, actor, campaign.scope, grant)
    async with transaction(db) as session:
        live, player = await store._idle_player(actor, campaign.scope, number, session)
        if live != campaign or player != state or await _template(db, live, actor, session) != template:
            raise Denied()
        await store._check_submission(state, number, session)
        await _clear(db, campaign.scope, session)
        current = await saved(db, start, campaign.revision, session)
        if not current:
            return campaign_context.Snapshot(state, None, start)
        if current.characters != await _party(db, start, session):
            raise Denied()
        scene = await _project(db, campaign, state, template, current, number, session)
        if scene.visit.pin != campaign_context.Pin.current(state, scene, start):
            raise Denied()
        return campaign_context.Snapshot(state, scene, start, visit=scene.visit)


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


async def _ration(db, campaign, state, session):
    owner = Owner(scope=state.scope, character_id=state.character.character_id, owner_id=state.character.owner_id)
    pack = await inventory.owned(db, owner, campaign, session)
    choices = [
        i
        for i in pack.values()
        if i.kind == "consumable"
        and i.definition_id == "ration"
        and i.rules == state.rules
        and not i.equipped
        and not i.attuned
        and i.quantity > 0
    ]
    return choices[0] if len(choices) == 1 else None


async def _offer(db, campaign, attempt, session):
    owner = Owner(scope=attempt.scope, character_id=attempt.character_id, owner_id=attempt.actor_id)
    item = attempt.original
    request = Request(
        **owner.dict(),
        rules=attempt.rules,
        revision=attempt.revision,
        interaction_id=attempt.interaction_id,
        change=Spend(kind="consume", instance_id=item.instance_id, amount=1),
    )
    original = await inventory.item_change(db, request, campaign, session)
    if original != item:
        raise Denied()


async def play(
    store: "Store",
    actor: Actor,
    grant: Grant,
    action: world.Action,
    number: int,
    *,
    target: str | None = None,
    request: ExploreInstance | world.Operation | None = None,
    review: mechanics.Review | None = None,
    confirmation_id: int | None = None,
    deadline: float | None = None,
) -> tuple[world.WorldEntry, str] | str:
    if (
        await authorize(store.authority, actor, "dm") != grant
        or type(action) is not str
        or action not in (*world.PHRASES.values(), "search")
        or (action == "search") != (target is not None or type(request) is ExploreInstance)
        or (
            request is not None
            and (
                type(request) not in (ExploreInstance, world.Operation)
                or target is not None
                or not review
                or type(confirmation_id) is not int
                or deadline is None
            )
        )
        or (request is None and (review is not None or confirmation_id is not None))
        or type(number) is not int
        or not 0 < number < 2**63
    ):
        raise Denied()
    db = store._db
    scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
    template = await _verified(store, actor, scope, grant)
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
        await _clear(db, scope, session)
        if template != await _template(db, campaign, actor, session):
            raise Denied()
        graph = template.graph
        state = PlayerState(scope=scope, rules=campaign.rules, revision=campaign.revision, character=pc, pending=None)
        await store._check_submission(state, number, session, request=request, confirmation_id=confirmation_id)
        characters = await _party(db, start, session)
        current = await saved(db, start, campaign.revision, session)
        if current and current.characters != characters:
            raise Denied()
        previous = await db.dm_action_journal.find_one(
            {**scope.query(), "interaction_id": number}, {"_id": 0}, session=session
        )
        if previous:
            entry = world.WorldEntry.parse_obj(previous)
            if (
                review is not None
                or entry.start != start
                or entry.actor_id != pc.owner_id
                or entry.character_id != pc.character_id
                or entry.action != action
                or (target is not None and (not entry.check or entry.check.target.casefold() != target))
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
        inspection = check = None
        if action == "search":
            scene = await _project(db, campaign, state, template, current, number, session)
            request = request or scene.local(target)
            if not request:
                return "I need one visible target with an approved check here."
            check = scene.bound(request.instance_id)
            if check.id in current.searched:
                return "That feature has already been searched successfully."
            inspection = exploration.prepare_instance(state, scene, request, number)
            if isinstance(inspection, Block):
                raise Denied()
            if review:
                review.verify(state, scene, inspection)
            mechanics.check_deadline(deadline)
        ration = await _ration(db, campaign, state, session) if action == "offer" else None
        attempt = world.prepare(
            state, graph, current, action, number, inspection=inspection, check=check, ration=ration
        )
        if isinstance(request, world.Operation):
            if (request.action, request.location, request.version) != (action, current.location, start.version):
                raise Denied()
            scene = await _project(db, campaign, state, template, current, number, session)
            if attempt not in scene.options:
                raise Denied()
            review.verify(state, scene, attempt)
            mechanics.check_deadline(deadline)
        if isinstance(attempt, str):
            return attempt
        # Reserve the interaction, campaign revision, authored DC and modifier before any die or cost.
        await store._record(attempt, session)
        mechanics.check_deadline(deadline)
        faces = ()
        if inspection:
            resolved = exploration.resolve(state, inspection, scene)
            faces = resolved.faces
            attempt = attempt.copy(update={"rolls": resolved.rolls})
        if action == "offer":
            await _offer(db, campaign, attempt, session)
        updated = world.advance(graph, current, attempt)
        prior_events = len(current.fired)
        entry = world.WorldEntry(
            **attempt.dict(),
            faces=faces,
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
        actor = Actor(campaign.scope.guild_id, campaign.scope.channel_id, pc.owner_id)
        await _template(db, campaign, actor, session)
        current = await saved(db, start, campaign.revision, session)
        if (
            not current
            or entry.world_digest != digest(current)
            or current.characters != await _party(db, start, session)
        ):
            raise Denied()
    return world.OBSERVABLE[entry.action]
