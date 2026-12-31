"""Owner-only association and private review of host-verified updates."""

from ai_dm.refresh import ConflictError, Review, fields
from ai_dm.database.models import Delivery, Scope
from ai_dm.database.store import Store
from ai_dm.integrations.avrae import import_local
from ai_dm.permissions import Actor, Denied, Grant, authorize


class AssociationService:
    def __init__(self, store: Store):
        self._store = store

    async def associate(self, actor: Actor, expected: Grant, interaction_id: int) -> Delivery | None:
        grant = await authorize(self._store.authority, actor, "dm")
        if grant != expected or type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        state = await self._store.read(actor, scope)
        if state.revision != grant.revision or state.character.character_id != grant.character_id:
            raise Denied()
        if state.character.sheet is not None:
            return None  # Read-only status. Never refresh or retry delivery.
        if state.character.staged is None or state.pending:
            raise Denied()
        pc = import_local(state.character)
        entry = await self._store.associate(actor, state, interaction_id, pc.sheet)
        return await self._store.transition(actor, scope, entry.phase, "sending")

    async def finish(self, actor: Actor, delivery: Delivery, sent: bool) -> None:
        await self._store.transition(actor, delivery.scope, delivery.phase, "delivered" if sent else "uncertain")

    async def preview(self, actor: Actor, grant: Grant, interaction_id: int) -> Review | str:
        try:
            return await self._store.refresh_character(actor, grant, interaction_id)
        except ConflictError as error:
            return str(error)

    async def status(self, actor: Actor, grant: Grant) -> str:
        if await authorize(self._store.authority, actor, "dm") != grant:
            raise Denied()
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        state = await self._store.read(actor, scope)
        pc = state.character
        if (
            not pc.sheet
            or not pc.sheet.beyond
            or state.revision != grant.revision
            or pc.character_id != grant.character_id
        ):
            raise Denied()
        source = pc.sheet.beyond
        return f"Current character v{source.version} • {fields(pc)['Classes']} • campaign revision {state.revision}."

    async def confirm(self, actor: Actor, grant: Grant, interaction_id: int, plan: Review) -> Delivery:
        entry = await self._store.refresh_character(actor, grant, interaction_id, plan)
        delivery = await self._store.transition(actor, entry.scope, entry.phase, "sending")
        current = await authorize(self._store.authority, actor, "dm")
        if (
            current.campaign_id != grant.campaign_id
            or current.character_id != grant.character_id
            or delivery.actor_id != actor.user_id
            or delivery.scope != entry.scope
            or delivery.character_id != grant.character_id
            or delivery.phase != entry.phase
            or delivery.public_result
        ):
            raise Denied()
        return delivery
