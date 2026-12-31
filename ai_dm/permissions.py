"""Authorization contract; the persistent authority is supplied in M1.3."""

from dataclasses import dataclass
from typing import Optional, Protocol
from enum import Enum


class Denied(Exception):
    """No authority or stale/invalid scope."""


def valid_discord_id(value):
    return type(value) is int and value > 0


def valid_identifier(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Actor:
    guild_id: int
    channel_id: int
    user_id: int

    @classmethod
    def from_interaction(cls, interaction):
        actor = cls(interaction.guild_id, interaction.channel_id, interaction.author.id)
        channel = getattr(interaction, "channel", None)
        guild = getattr(channel, "guild", None)
        if (
            not actor.valid()
            or getattr(channel, "id", actor.channel_id) != actor.channel_id
            or getattr(guild, "id", actor.guild_id) != actor.guild_id
            or getattr(getattr(interaction, "guild", None), "id", actor.guild_id) != actor.guild_id
        ):
            raise Denied()
        return actor

    def valid(self):
        return all(valid_discord_id(value) for value in (self.guild_id, self.channel_id, self.user_id))


class OperatorRole(Enum):
    HOST = "host"
    DELEGATED = "delegated"


@dataclass(frozen=True)
class Grant:
    actor: Actor
    campaign_id: str
    revision: int
    character_id: Optional[str] = None
    character_owner_id: Optional[int] = None
    operator_role: Optional[OperatorRole] = None


class Authority(Protocol):
    async def resolve(self, actor: Actor) -> Optional[Grant]:
        """Return a current server-owned grant for the exact guild/channel/actor."""


class DenyAll:
    async def resolve(self, actor: Actor) -> Optional[Grant]:
        return None


async def authorize(authority: Authority, actor: Actor, operation: str) -> Grant:
    if not isinstance(actor, Actor) or not actor.valid():
        raise Denied()
    try:
        grant = await authority.resolve(actor)
    except Exception:
        raise Denied() from None
    if (
        not isinstance(grant, Grant)
        or not isinstance(grant.actor, Actor)
        or not grant.actor.valid()
        or grant.actor != actor
        or not valid_identifier(grant.campaign_id)
        or type(grant.revision) is not int
        or grant.revision < 0
    ):
        raise Denied()
    if operation == "dm":
        if (
            not valid_identifier(grant.character_id)
            or not valid_discord_id(grant.character_owner_id)
            or grant.character_owner_id != actor.user_id
        ):
            raise Denied()
    elif operation == "setup":
        if grant.operator_role not in (OperatorRole.HOST, OperatorRole.DELEGATED):
            raise Denied()
    else:
        raise Denied()
    return grant
