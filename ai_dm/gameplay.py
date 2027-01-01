"""Post-commit disclosure and independent delivery claims for exploration and combat."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ai_dm import mechanics, world, world_scene
from ai_dm.database import worlds
from ai_dm.gameplay_tools import Candidate
from ai_dm.database.models import Delivery, Phase, Scope
from ai_dm.integrations.provider import Provider
from ai_dm.intent import CombatAction, Drill, EndTurn, Explore, Move, Stance
from ai_dm.narration import Narration, narrate
from ai_dm.party_map import Snapshot
from ai_dm.permissions import Actor, Denied, Grant, authorize
from ai_dm.planning import Block
from ai_dm.reactions import Ticket

if TYPE_CHECKING:
    from ai_dm.database.store import Store


@dataclass(frozen=True)
class Replies:
    scope: Scope
    phase: Phase
    private: str
    party: Narration | None


@dataclass(frozen=True)
class GameplayResult:
    delivery: Delivery
    message: str | Narration


class GameplayService:
    def __init__(self, store: "Store", narrator: Provider | None = None):
        self._store = store
        self._narrator = narrator

    @property
    def decisions(self):
        return self._store.decisions

    async def reserve_combat(
        self, actor: Actor, grant: Grant, request: CombatAction | EndTurn | Drill | Move | Stance, interaction_id: int
    ) -> None:
        await self._store.reserve_combat(actor, grant, request, interaction_id)

    async def execute(
        self,
        actor: Actor,
        grant: Grant,
        request: Explore | CombatAction | Drill | EndTurn | Move | Stance,
        interaction_id: int,
    ) -> Replies | Block | Ticket:
        result = await self._store.play(actor, grant, request, interaction_id)
        return await self._replies(result)

    async def confirm(
        self, actor: Actor, grant: Grant, candidate: Candidate, confirmation_id: int, deadline: float
    ) -> Replies | Block | Ticket:
        mechanics.check_deadline(deadline)
        if (
            candidate.ambiguous
            or candidate.grant != grant
            or await authorize(self._store.authority, actor, "dm") != grant
        ):
            raise Denied()
        number = candidate.interaction_id
        await self._store.reserve_combat(actor, grant, candidate.request, number, confirmation_id=confirmation_id)
        if isinstance(candidate.review.scene, world_scene.RoomScene):
            return await self.adventure(
                actor,
                grant,
                candidate.request.action if isinstance(candidate.request, world.Operation) else "search",
                number,
                request=candidate.request,
                review=candidate.review,
                confirmation_id=confirmation_id,
                deadline=deadline,
            )
        result = await self._store.play(
            actor,
            grant,
            candidate.request,
            number,
            confirmed=candidate.review,
            confirmation_id=confirmation_id,
            deadline=deadline,
        )
        return await self._replies(result)

    async def _replies(self, result) -> Replies | Block | Ticket:
        if isinstance(result, (Block, Ticket)):
            return result
        entry, private, observable = result
        party = await narrate(observable, self._narrator) if observable else None
        return Replies(entry.scope, entry.phase, private, party)

    async def adventure(
        self, actor: Actor, grant: Grant, action: world.Action, interaction_id: int, **options
    ) -> Replies | str:
        result = await worlds.play(self._store, actor, grant, action, interaction_id, **options)
        if isinstance(result, str):
            if await authorize(self._store.authority, actor, "dm") != grant:
                raise Denied()
            return result
        entry, private = result
        return Replies(entry.scope, entry.phase, private, Narration(world.OBSERVABLE[entry.action]))

    async def claim(self, actor: Actor, grant: Grant, replies: Replies, *, public: bool) -> GameplayResult:
        message = replies.party if public else replies.private
        if public != isinstance(message, Narration):
            raise Denied()
        phase = Phase(action_id=replies.phase.action_id, phase_id="party") if public else replies.phase
        delivery = await self._store.transition(
            actor, replies.scope, phase, "sending", public_fact=message.fact if public else None
        )
        current = await authorize(self._store.authority, actor, "dm")
        if (
            delivery.scope != replies.scope
            or delivery.phase != phase
            or delivery.actor_id != actor.user_id
            or delivery.character_id != grant.character_id
            or delivery.status != "sending"
            or delivery.public_result != public
            or current.campaign_id != grant.campaign_id
            or current.character_id != grant.character_id
        ):
            raise Denied()
        if not public and phase.action_id.startswith("explore:"):
            if await self._store.exploration_dispatch(actor, delivery) != message:
                raise Denied()
        return GameplayResult(delivery, message)

    async def validate_public_dispatch(self, actor: Actor, result: GameplayResult) -> None:
        fact = await self._store.public_dispatch(actor, result.delivery)
        if not isinstance(result.message, Narration) or result.message.fact is not fact:
            raise Denied()

    async def finish(self, actor: Actor, delivery: Delivery, sent: bool) -> None:
        await self._store.transition(actor, delivery.scope, delivery.phase, "delivered" if sent else "uncertain")

    async def map_snapshot(self, actor: Actor, grant: Grant, **context) -> Snapshot | None:
        return await self._store.map_snapshot(actor, grant, **context)

    async def claim_map(self, actor: Actor, grant: Grant, snapshot: Snapshot) -> Delivery:
        return await self._store.claim_map(actor, grant, snapshot)

    async def movement_map(self, actor: Actor, delivery: Delivery) -> tuple[Grant, Snapshot | None]:
        grant = await authorize(self._store.authority, actor, "dm")
        return grant, await self.map_snapshot(actor, grant, movement=delivery)
