"""Local attachment assembly and Discord delivery for party-safe snapshots only."""

import asyncio
from io import BytesIO

import disnake

from ai_dm.database.models import Delivery
from ai_dm.gameplay import GameplayService
from ai_dm.party_map import PartyMap, Snapshot
from ai_dm.permissions import Actor, Denied, Grant

UNAVAILABLE = "A verified party map is unavailable right now."


async def attachment(view: PartyMap) -> dict:
    try:
        from ai_dm.map_png import render

        png = await asyncio.wait_for(asyncio.to_thread(render, view), timeout=3)
        return {"file": disnake.File(BytesIO(png), filename="battle-map.png", description=view.description())}
    except Exception:
        # The accessible description still requires the same final authorization as the pixels.
        return {}


def routed(interaction, actor: Actor, number: int) -> bool:
    return (
        type(number) is int
        and 0 < number < 2**63
        and interaction.id == number
        and Actor.from_interaction(interaction) == actor
        and interaction.channel.id == actor.channel_id
        and interaction.channel.guild.id == actor.guild_id
    )


async def requested(interaction, actor: Actor, grant: Grant, number: int, service: GameplayService):
    """A fresh private read. No provider, journal, combat reservation, outbox mutation or public retry."""
    try:
        snapshot = await service.map_snapshot(actor, grant)
        if not snapshot:
            raise Denied()
        options = await attachment(snapshot.view)
        if await service.map_snapshot(actor, grant) != snapshot or not routed(interaction, actor, number):
            raise Denied()
        content = snapshot.view.description()
    except Exception:
        content, options = UNAVAILABLE, {}
    try:
        await interaction.followup.send(content, ephemeral=True, **options)
    except Exception:
        pass


async def standalone(
    interaction,
    actor: Actor,
    grant: Grant,
    number: int,
    service: GameplayService,
    *,
    opening: Delivery | None = None,
    previous: Snapshot | None = None,
):
    """Opening or trusted post-commit spatial event. No send based on an internal revision bump alone."""
    claim = None
    sent = False
    try:
        if not routed(interaction, actor, number) or (opening is None) == (previous is None):
            return
        if opening and opening.phase.action_id != f"associate:{number}":
            return
        snapshot = await service.map_snapshot(actor, grant, opening=opening)
        if not snapshot or (previous and not snapshot.changed_since(previous)):
            return
        claim = await service.claim_map(actor, grant, snapshot)
        options = await attachment(snapshot.view)
        if await service.map_snapshot(actor, grant, opening=opening, claim=claim) != snapshot:
            return
        if not routed(interaction, actor, number):
            return
        await interaction.channel.send(
            snapshot.view.description(), allowed_mentions=disnake.AllowedMentions.none(), **options
        )
        sent = True
    except Exception:
        # A failed or uncertain map cannot change the private receipt or retry a game action.
        return
    finally:
        if claim:
            try:
                await service.finish(actor, claim, sent)
            except Exception:
                pass  # Leave sending for reconciliation.
