"""Single post-commit private delivery path for exploration and combat."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ai_dm.database.models import Delivery
from ai_dm.intent import CombatAction, Explore
from ai_dm.permissions import Actor, Denied, Grant, authorize
from ai_dm.planning import Block

if TYPE_CHECKING:
    from ai_dm.database.store import Store


@dataclass(frozen=True)
class PrivateResult:
    delivery: Delivery
    message: str


class GameplayService:
    def __init__(self, store: "Store"):
        self._store = store

    async def execute(
        self, actor: Actor, grant: Grant, request: Explore | CombatAction, interaction_id: int
    ) -> PrivateResult | Block:
        result = await self._store.play(actor, grant, request, interaction_id)
        if isinstance(result, Block):
            return result
        entry, summary = result
        delivery = await self._store.transition(actor, entry.scope, entry.phase, "sending")
        current = await authorize(self._store.authority, actor, "dm")
        if (
            delivery.scope != entry.scope
            or delivery.phase != entry.phase
            or delivery.actor_id != actor.user_id
            or delivery.character_id != grant.character_id
            or delivery.status != "sending"
            or current.campaign_id != grant.campaign_id
            or current.character_id != grant.character_id
        ):
            raise Denied()
        return PrivateResult(delivery, summary)

    async def finish(self, actor: Actor, delivery: Delivery, sent: bool) -> None:
        await self._store.transition(actor, delivery.scope, delivery.phase, "delivered" if sent else "uncertain")
