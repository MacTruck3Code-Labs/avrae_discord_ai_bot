"""Server-owned storage contracts. Never parse command text or provider output here."""

from typing import Literal

from pydantic import BaseModel, StrictBool, conint, constr, validator

from ai_dm.permissions import OperatorRole

DiscordId = conint(strict=True, gt=0, le=2**63 - 1)
Identifier = constr(strict=True, regex=r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}\Z")
Revision = conint(strict=True, ge=0, lt=2**63 - 1)
Quantity = conint(strict=True, ge=0, le=2**31 - 1)


class Record(BaseModel):
    class Config:
        frozen = True
        extra = "forbid"


class Scope(Record):
    guild_id: DiscordId
    channel_id: DiscordId
    campaign_id: Identifier

    def query(self) -> dict:
        return {f"scope.{key}": value for key, value in self.dict().items()}


class Rules(Record):
    edition: Literal["2014", "2024"]
    release_id: Identifier


class Operator(Record):
    user_id: DiscordId
    role: Literal["host", "delegated"]


class Campaign(Record):
    scope: Scope
    rules: Rules
    operators: tuple[Operator, ...]

    @validator("operators")
    def distinct_operators(cls, operators):
        if len({op.user_id for op in operators}) != len(operators):
            raise ValueError("Ambiguous campaign role")
        return operators

    def role(self, user_id: int) -> OperatorRole | None:
        return next((OperatorRole(op.role) for op in self.operators if op.user_id == user_id), None)


class Character(Record):
    """Minimal PC state for the storage boundary. No native lookup or sheet sync."""

    character_id: Identifier
    owner_id: DiscordId
    hp: Quantity


class Phase(Record):
    action_id: Identifier
    phase_id: Identifier

    def query(self) -> dict:
        return {"phase.action_id": self.action_id, "phase.phase_id": self.phase_id}


class CampaignState(Campaign):
    revision: Revision
    pending: Phase | None = None


class Roll(Record):
    roll_id: Identifier
    total: conint(strict=True, ge=-(2**31), lt=2**31)


class Cost(Record):
    resource_id: Identifier
    amount: conint(strict=True, gt=0, lt=2**31)


class Checkpoint(Record):
    """A prepared result, with the expected (pre-commit) revision and causal predecessor."""

    scope: Scope
    rules: Rules
    revision: Revision
    character_id: Identifier
    interaction_id: DiscordId
    phase: Phase
    previous_phase_id: Identifier | None = None
    waiting: StrictBool
    hp: Quantity
    rolls: tuple[Roll, ...]
    costs: tuple[Cost, ...]


class Entry(Checkpoint):
    actor_id: DiscordId
    committed_revision: Revision


class Delivery(Record):
    scope: Scope
    actor_id: DiscordId
    character_id: Identifier
    phase: Phase
    status: Literal["queued", "sending", "uncertain", "delivered"]


class PlayerState(Record):
    scope: Scope
    rules: Rules
    revision: Revision
    character: Character
    pending: Phase | None
