"""Post-commit disclosure and delivery claims for exploration and combat."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ai_dm.combat import CombatEntry
from ai_dm.database.models import Delivery
from ai_dm.integrations.provider import Provider
from ai_dm.intent import CombatAction, Explore
from ai_dm.narration import Narration, PublicOutcome, narrate
from ai_dm.permissions import Actor, Denied, Grant, authorize
from ai_dm.planning import Block

if TYPE_CHECKING:
    from ai_dm.database.store import Store


@dataclass(frozen=True)
class GameplayResult:
    delivery: Delivery
    message: str | Narration


class GameplayService:
    def __init__(self, store: "Store", narrator: Provider | None = None):
        self._store = store
        self._narrator = narrator

    async def execute(
        self, actor: Actor, grant: Grant, request: Explore | CombatAction, interaction_id: int
    ) -> GameplayResult | Block:
        result = await self._store.play(actor, grant, request, interaction_id)
        if isinstance(result, Block):
            return result
        entry, summary = result
        public = isinstance(summary, PublicOutcome)
        if public:
            if not isinstance(entry, CombatEntry) or not entry.public_result:
                raise Denied()
            # Leave the outbox queued during inference. Only the winner of the subsequent claim may send.
            message = await narrate(summary, self._narrator)
        else:
            message = summary
        delivery = await self._store.transition(
            actor, entry.scope, entry.phase, "sending", public_entry=entry if public else None
        )
        current = await authorize(self._store.authority, actor, "dm")
        if (
            delivery.scope != entry.scope
            or delivery.phase != entry.phase
            or delivery.actor_id != actor.user_id
            or delivery.character_id != grant.character_id
            or delivery.status != "sending"
            or delivery.public_result != public
            or current.campaign_id != grant.campaign_id
            or current.character_id != grant.character_id
        ):
            raise Denied()
        return GameplayResult(delivery, message)

    async def validate_public_dispatch(self, actor: Actor, result: GameplayResult) -> None:
        outcome = await self._store.public_dispatch(actor, result.delivery)
        if not isinstance(result.message, Narration) or result.message.fact is not outcome.fact:
            raise Denied()

    async def finish(self, actor: Actor, delivery: Delivery, sent: bool) -> None:
        await self._store.transition(actor, delivery.scope, delivery.phase, "delivered" if sent else "uncertain")
