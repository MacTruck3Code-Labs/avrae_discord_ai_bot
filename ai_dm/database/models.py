"""Server-owned storage contracts. Never parse command text or provider output here."""

from typing import Literal

from pydantic import BaseModel, StrictBool, conint, constr, root_validator, validator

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


SheetName = constr(strict=True, regex=r"^[A-Za-z][A-Za-z '-]{0,63}\Z")
Score = conint(strict=True, ge=1, le=30)
SlotCount = conint(strict=True, ge=0, le=99)
SlotLevel = constr(strict=True, regex=r"^[1-9]\Z")


class Stats(Record):
    prof_bonus: conint(strict=True, ge=2, le=6)
    strength: Score
    dexterity: Score
    constitution: Score
    intelligence: Score
    wisdom: Score
    charisma: Score


class Coins(Record):
    pp: Quantity
    gp: Quantity
    ep: Quantity
    sp: Quantity
    cp: Quantity


class Counter(Record):
    name: Identifier
    maximum: Quantity
    value: Quantity

    @validator("value")
    def within_limit(cls, value, values):
        if value > values.get("maximum", -1):
            raise ValueError("Counter exceeds maximum")
        return value


class LocalSheet(Record):
    """Allowlisted Avrae data only. HP and identity stay on the enclosing PC."""

    name: SheetName
    stats: Stats
    proficiencies: tuple[Identifier, ...] = ()
    ac: conint(strict=True, ge=0, le=100)
    max_hp: conint(strict=True, ge=1, lt=2**31)
    temp_hp: Quantity
    coinpurse: Coins
    max_slots: dict[SlotLevel, SlotCount]
    slots: dict[SlotLevel, SlotCount]
    counters: tuple[Counter, ...]
    successes: conint(strict=True, ge=0, le=3) = 0
    fails: conint(strict=True, ge=0, le=3) = 0

    @validator("proficiencies")
    def unique_proficiencies(cls, names):
        if len(names) > 32 or len(set(names)) != len(names):
            raise ValueError("Invalid proficiency list")
        return tuple(sorted(names))

    @validator("stats", "coinpurse", pre=True)
    def object_only(cls, value, field):
        if not isinstance(value, (dict, field.type_)):
            raise ValueError("Expected object")
        return value

    @validator("max_slots", "slots", pre=True)
    def slot_map(cls, value):
        if not isinstance(value, dict) or len(value) > 9:
            raise ValueError("Expected slot map")
        return value

    @validator("slots")
    def available_slots(cls, slots, values):
        limits = values.get("max_slots", {})
        if slots.keys() != limits.keys() or any(count > limits[level] for level, count in slots.items()):
            raise ValueError("Invalid slot balance")
        return slots

    @validator("counters", pre=True)
    def counter_list(cls, value):
        if (
            not isinstance(value, (list, tuple))
            or len(value) > 32
            or any(not isinstance(item, (dict, Counter)) for item in value)
        ):
            raise ValueError("Invalid counter list")
        return value

    @validator("counters")
    def unique_names(cls, counters):
        if len({cc.name.casefold() for cc in counters}) != len(counters):
            raise ValueError("Ambiguous counters")
        return counters


class Character(Record):
    """One owned PC. Association moves a prepared snapshot without copying its balances."""

    character_id: Identifier
    owner_id: DiscordId
    hp: Quantity
    staged: LocalSheet | None = None
    sheet: LocalSheet | None = None

    @validator("staged", "sheet", pre=True)
    def sheet_object(cls, value):
        if value is not None and not isinstance(value, (dict, LocalSheet)):
            raise ValueError("Expected sheet object")
        return value

    @root_validator(skip_on_failure=True)
    def single_sheet(cls, values):
        if values["staged"] and values["sheet"]:
            raise ValueError("Cannot stage a refresh")
        sheet = values["staged"] or values["sheet"]
        if sheet and values["hp"] > sheet.max_hp:
            raise ValueError("HP exceeds maximum")
        return values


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
    public_result: StrictBool = False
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
