"""Campaign CAS, recovery and delivery for the closed reaction profile."""

import time

from pymongo import ReturnDocument

from ai_dm import mechanics, reactions, tactics
from ai_dm.rules import verify_catalog
from ai_dm.sparring import Sparring
from ai_dm.intent import EndTurn, Invocation, Stance
from ai_dm.initiative import Patrol
from ai_dm.patrol import PatrolEngine
from ai_dm.party_map import PartyMap
from ai_dm.database import automation
from ai_dm.database.models import Delivery, Phase, PlayerState
from ai_dm.database.schema import Conflict, content_fence, transaction
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole, authorize
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, Journal, Response, Ticket


def validate_release(campaign, scene):
    verify_catalog(campaign, scene.facts.manifest)
    active = scene.automation
    if campaign.automation_digest != (active.active_digest if active else None):
        raise Denied()
    if active:
        if campaign.role(active.package.host) != OperatorRole.HOST or (
            active.origin != (campaign.settings.manifest if campaign.settings else "synthetic-fixture-v1")
        ):
            raise Denied()
        active.validate_scene(scene)
        active.extend(scene.facts.manifest)


def _clock() -> int:
    return time.time_ns() // 1_000_000


def _expired(entry: Journal) -> bool:
    return entry.deadline is not None and _clock() >= entry.deadline


def _number(number: int) -> None:
    if type(number) is not int or not 0 < number < 2**63:
        raise Denied()


def _engine(scene, roster, root, *, settled=False):
    cls = Coordinator
    if isinstance(root, tactics.Maneuver):
        cls = PatrolEngine if isinstance(scene.turns.reactions, Patrol) else Sparring
    return cls(scene, roster, root, settled=settled)


async def begin(
    store, campaign, state, scene, request, number: int, session, *, review=None, deadline=None
) -> Ticket | Block:
    if scene.turns.active.character_id != state.character.character_id:
        return Block.TIMING
    roster = await store._roster(state, scene.turns, session)
    if isinstance(request, (Stance, EndTurn)):
        root = tactics.prepare(state, scene, request, number)
    else:
        root = mechanics.prepare_interrupt(state, scene, request, number, roster)
    if isinstance(root, Block):
        return root
    engine = _engine(scene, roster, root)
    payment = None
    if isinstance(request, Invocation) and request.attack_id:
        payment = await automation.payment(store._db, campaign, engine, session)
        if not payment:
            return Block.PREREQUISITE
        engine.balances = (payment,)
    if review:
        review.verify(state, scene, root, roster=roster, payment=payment)
    entry = await _advance(store, campaign, engine, number, None, session, deadline=deadline)
    return reactions.project(entry, root.character_id, root.actor_id, False)


async def _advance(
    store, campaign, engine: Coordinator, number: int, response: Response | None, session, *, deadline=None
) -> Journal:
    """Claim the revision and interaction before the first draw, including continuation saves."""
    db, scope = store._db, campaign.scope
    if campaign.settings:
        await content_fence(db, scope, session)
    before = engine.scene
    previous = campaign.pending
    key = {
        **scope.query(),
        "revision": campaign.revision,
        "rules": campaign.rules.dict(),
        "pending": previous.dict() if previous else None,
    }
    changed = await db.dm_campaigns.update_one(key, {"$inc": {"revision": 1}}, session=session)
    if changed.modified_count != 1:
        raise Conflict()
    reservation = {
        "scope": scope.dict(),
        "interaction_id": number,
        "committed_revision": campaign.revision + 1,
        "previous_phase_id": previous.phase_id if previous else None,
        "phase": dict(action_id=engine.root.phase.action_id, phase_id="reserved"),
    }
    if campaign.catalog_digest:
        reservation["root"] = engine.root.dict()
    reserved = await db.dm_action_journal.insert_one(reservation, session=session)
    mechanics.check_deadline(deadline)
    old = engine.players.copy()
    if response:
        engine.respond(response)
    else:
        engine.start()
    await engine.advance()
    if engine.scene.automation and engine.outcome == "ended":
        engine.balances = await automation.recharge(db, campaign, engine, session)
        await automation.write(db, engine.balances, session)
    elif not previous and engine.balances:
        await automation.write(db, engine.balances, session)
    entry = engine.checkpoint(campaign.revision, number, previous, response, _clock(), settings=campaign.settings)
    if entry.waiting or previous:
        changed = await db.dm_campaigns.update_one(
            {**scope.query(), "revision": entry.committed_revision},
            {"$set": {"pending": entry.phase.dict() if entry.waiting else None}},
            session=session,
        )
        if changed.modified_count != 1:
            raise Conflict()
    for name, state in engine.players.items():
        pc = state.character
        if pc != old[name].character:
            changed = await db.dm_character_state.update_one(
                {**scope.query(), "owner_id": pc.owner_id, "character_id": name},
                {"$set": {"hp": pc.hp, "sheet": pc.sheet.dict()}},
                session=session,
            )
            if changed.modified_count != 1:
                raise Conflict()
    if before != engine.scene:
        await store._write_turns(
            {f"facts.manifest.{k}": v for k, v in scope.query().items()},
            before,
            engine.scene.turns,
            {"targets": [t.dict() for t in engine.scene.targets], "grid": engine.scene.grid.dict()},
            session,
        )
    written = await db.dm_action_journal.replace_one({"_id": reserved.inserted_id}, entry.dict(), session=session)
    if written.matched_count != 1:
        raise Conflict()
    if reactions.party(entry, engine.scene):
        delivery = Delivery(
            scope=scope,
            actor_id=entry.root.actor_id,
            character_id=entry.root.character_id,
            phase=_destination(entry),
            status="queued",
            public_result=True,
        )
        await db.dm_outbox.insert_one(delivery.dict(), session=session)
    return entry


def _destination(entry: Journal) -> Phase:
    return Phase(action_id=entry.phase.action_id, phase_id=f"notice:{entry.committed_revision}")


class Decisions:
    def __init__(self, store):
        self.store = store
        self.db = store._db

    async def _current(self, actor, grant, operator, session):
        from ai_dm.database.store import _binding, _scene, _scene_query

        campaign, pc = await _binding(self.db, actor, session)
        scope = campaign.scope
        if grant.actor != actor or campaign.revision != grant.revision or scope.campaign_id != grant.campaign_id:
            raise Denied()
        if operator:
            if not grant.operator_role or campaign.role(actor.user_id) != grant.operator_role:
                raise Denied()
        elif not pc or not pc.sheet or pc.character_id != grant.character_id or pc.owner_id != actor.user_id:
            raise Denied()
        row = await self.db.dm_action_journal.find_one(
            {**scope.query(), "committed_revision": campaign.revision, "version": "reactions-v1"},
            {"_id": 0},
            session=session,
        )
        if not row:
            raise Denied()
        entry = Journal.parse_obj(row)
        root = entry.root
        if (
            entry.scope != scope
            or entry.rules != campaign.rules
            or entry.committed_revision != campaign.revision
            or entry.phase.action_id != f"combat:{root.interaction_id}"
            or campaign.pending != (entry.phase if entry.waiting else None)
        ):
            raise Denied()
        owner = Actor(int(scope.guild_id), int(scope.channel_id), int(root.actor_id))
        _, source = await self.store._player(owner, scope, session)
        if source.character_id != root.character_id:
            raise Denied()
        row = await self.db.dm_combat_state.find_one(
            _scene_query(scope, owner.user_id, source.character_id, True), {"_id": 0}, session=session
        )
        scene = _scene(row, True).for_player(owner.user_id, source.character_id)
        state = PlayerState(
            scope=scope, rules=campaign.rules, revision=campaign.revision, character=source, pending=None
        )
        settled = entry.outcome == "ended" and not entry.waiting
        roster = await self.store._roster(state, scene.turns, session, settled=settled)
        engine = _engine(scene, roster, root, settled=settled)
        engine.restore(entry)
        validate_release(campaign, scene)
        await automation.recheck(self.db, campaign, engine, session)
        if not operator and grant.character_id not in engine.players:
            raise Denied()
        return campaign, entry, engine

    async def check(
        self,
        actor: Actor,
        expected: Grant,
        number: int,
        *,
        operator: bool = False,
        ticket: Ticket | None = None,
        choice: reactions.Choice | None = None,
    ) -> Ticket:
        _number(number)
        grant = await authorize(self.store.authority, actor, "setup" if operator else "dm")
        if grant != expected:
            raise Denied()
        async with transaction(self.db) as session:
            campaign, entry, engine = await self._current(actor, grant, operator, session)
            current = reactions.project(entry, grant.character_id, actor.user_id, operator)
            if choice is not None:
                if not entry.waiting or current != ticket or choice not in current.choices or _expired(entry):
                    raise Denied()
            elif entry.waiting and _expired(entry):
                choice = "timeout"
            else:
                return current
            # A component cannot recycle a reserved combat submission, even one that was denied.
            await self.db.dm_combat_submissions.insert_one(
                {
                    "_id": {"scope": campaign.scope.dict(), "interaction_id": number},
                    "kind": "reaction",
                    "actor_id": actor.user_id,
                    "revision": campaign.revision,
                },
                session=session,
            )
            response = Response(by=actor.user_id, pc=entry.eligible[0], choice=choice)
            result = await _advance(self.store, campaign, engine, number, response, session)
            return reactions.project(result, grant.character_id, actor.user_id, operator)

    async def dispatch(
        self, actor: Actor, ticket: Ticket, *, public: bool = False, claim: bool = False, board: bool = False
    ) -> Grant | Delivery | str | PartyMap | None:
        """Reproject at the live revision both on claim and immediately before Discord I/O."""
        grant = await authorize(self.store.authority, actor, "setup" if ticket.operator else "dm")
        if grant.revision != ticket.revision:
            raise Denied()
        async with transaction(self.db) as session:
            campaign, entry, engine = await self._current(actor, grant, ticket.operator, session)
            if reactions.project(entry, grant.character_id, actor.user_id, ticket.operator) != ticket or _expired(
                entry
            ):
                raise Denied()
            if not public:
                return grant
            text = reactions.party(entry, engine.scene)
            if not text:
                return None
            phase = _destination(entry)
            key = {
                **campaign.scope.query(),
                **phase.query(),
                "actor_id": entry.root.actor_id,
                "character_id": entry.root.character_id,
                "public_result": True,
            }
            if claim:
                row = await self.db.dm_outbox.find_one_and_update(
                    {**key, "status": "queued"},
                    {"$set": {"status": "sending"}},
                    projection={"_id": 0},
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )
                return Delivery.parse_obj(row) if row else None
            row = await self.db.dm_outbox.find_one({**key, "status": "sending"}, {"_id": 0}, session=session)
            if not row or Delivery.parse_obj(row) != Delivery(
                scope=campaign.scope,
                phase=phase,
                actor_id=entry.root.actor_id,
                character_id=entry.root.character_id,
                status="sending",
                public_result=True,
            ):
                raise Denied()
            return tactics.map_change(entry, engine.scene) if board else text

    async def finish(self, delivery: Delivery, sent: bool) -> None:
        if not delivery.public_result or not delivery.phase.phase_id.startswith("notice:"):
            raise Denied()
        await self.db.dm_outbox.update_one(
            {
                **delivery.scope.query(),
                **delivery.phase.query(),
                "status": "sending",
                "public_result": True,
                "actor_id": delivery.actor_id,
                "character_id": delivery.character_id,
            },
            {"$set": {"status": "delivered" if sent else "uncertain"}},
        )
