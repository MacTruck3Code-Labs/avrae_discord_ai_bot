"""Authorization contract; the persistent authority is supplied in M1.3."""

from dataclasses import dataclass
from typing import Optional, Protocol
from enum import Enum


class Denied(Exception):
    """No authority or stale/invalid scope."""


@dataclass(frozen=True)
class Actor:
    guild_id: int
    channel_id: int
    user_id: int

    @classmethod
    def from_interaction(cls, interaction):
        values = (interaction.guild_id, interaction.channel_id, interaction.author.id)
        if any(type(value) is not int or value <= 0 for value in values):
            raise Denied()
        return cls(*values)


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
    try:
        grant = await authority.resolve(actor)
    except Exception:
        raise Denied() from None
    if (
        not isinstance(grant, Grant)
        or grant.actor != actor
        or not grant.campaign_id
        or type(grant.revision) is not int
        or grant.revision < 0
    ):
        raise Denied()
    if operation == "dm":
        if not grant.character_id or grant.character_owner_id != actor.user_id:
            raise Denied()
    elif operation == "setup":
        if grant.operator_role not in (OperatorRole.HOST, OperatorRole.DELEGATED):
            raise Denied()
    else:
        raise Denied()
    return grant
