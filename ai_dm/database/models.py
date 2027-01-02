"""Server-owned storage contracts. Never parse command text or provider output here."""

from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, conint, constr, root_validator, validator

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


Level = conint(strict=True, ge=1, le=20)


class Binding(Record):
    scope: Scope
    operators: tuple[Operator, ...]

    @validator("scope", pre=True)
    def scope_object(cls, value):
        if not isinstance(value, (Scope, dict)):
            raise ValueError("Expected scope object")
        return value

    @validator("operators")
    def distinct_operators(cls, operators):
        if len({op.user_id for op in operators}) != len(operators):
            raise ValueError("Ambiguous campaign role")
        return operators

    def role(self, user_id: int) -> OperatorRole | None:
        return next((OperatorRole(op.role) for op in self.operators if op.user_id == user_id), None)


class Reservation(Binding):
    """Trusted route and roles only. No player state or implicit edition."""

    awaiting_setup: StrictBool = Field(...)
    revision: Revision

    @validator("awaiting_setup")
    def unconfigured(cls, value):
        if not value:
            raise ValueError("Expected setup reservation")
        return value


ReleaseDigest = constr(strict=True, regex=r"^[0-9a-f]{64}\Z")


class Book(Record):
    """One published selection, with explicit omissions by original section number."""

    version: ReleaseDigest
    source: ReleaseDigest
    package: ReleaseDigest | None = Field(...)
    exclude: tuple[conint(strict=True, ge=1, le=256), ...]


class Activation(Record):
    scope: Scope
    host: DiscordId
    edition: Literal["2014", "2024"]
    books: tuple[Book, ...]

    @validator("books")
    def independent(cls, books):
        if (
            not 1 <= len(books) <= 3
            or len({b.source for b in books}) != len(books)
            or sum(bool(b.package) for b in books) > 1
            or tuple(b.version for b in books) != tuple(sorted({b.version for b in books}))
            or any(b.exclude != tuple(sorted(set(b.exclude))) for b in books)
        ):
            raise ValueError("Conflicting release selection")
        return books

    @property
    def automation(self):
        return next((b for b in self.books if b.package), None)

    @property
    def rules(self):
        return Rules(edition=self.edition, release_id=sha256(self.json(sort_keys=True).encode()).hexdigest())


class Settings(Record):
    party: tuple[DiscordId, ...]
    auto_decline_seconds: conint(strict=True, ge=1, le=86400) | None = Field(...)
    manifest: Literal["empty"] | Activation

    @property
    def label(self):
        return "empty" if self.manifest == "empty" else "published"

    @validator("party")
    def distinct_party(cls, party):
        if not 1 <= len(party) <= 12 or len(set(party)) != len(party):
            raise ValueError("Expected one to twelve distinct members")
        return party


class Campaign(Binding):
    rules: Rules
    level_cap: Level = 20
    allow_multiclass: StrictBool = False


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


# Display names never become rule or cost IDs. Allow single spaces between safe words.
CounterName = constr(
    strict=True, max_length=128, regex=r"^[A-Za-z0-9][A-Za-z0-9_:-]*(?: [A-Za-z0-9][A-Za-z0-9_:-]*)*\Z"
)
# BeyondSheetParser builds live_id from the limited-use ID and type ID. Require canonical positive pairs.
BeyondCounterId = constr(strict=True, regex=r"^[1-9][0-9]{0,19}-[1-9][0-9]{0,19}\Z")


class Counter(Record):
    name: CounterName
    maximum: Quantity
    value: Quantity

    @validator("value")
    def within_limit(cls, value, values):
        if value > values.get("maximum", -1):
            raise ValueError("Counter exceeds maximum")
        return value


Modifier = conint(strict=True, ge=-10, le=40)
SourceId = constr(strict=True, regex=r"^beyond-[1-9][0-9]{0,19}\Z")
Label = constr(strict=True, regex=r"^[A-Za-z][A-Za-z0-9 '():,+/-]{0,79}\Z")


class KnownSpell(Record):
    name: Label
    strict: StrictBool
    prepared: StrictBool
    level: conint(strict=True, ge=0, le=9) | None = None
    dc: Modifier | None = None
    sab: Modifier | None = None
    mod: Modifier | None = None


class Beyond(Record):
    """Reviewed definition only. No credentials, script, native activation or external balances."""

    upstream: SourceId
    version: Revision
    rules: Rules
    classes: dict[SheetName, Level]
    dc: Modifier | None = Field(...)
    sab: Modifier | None = Field(...)
    spell_mod: Modifier | None = Field(...)
    spells: tuple[KnownSpell, ...]
    attacks: tuple[Label, ...]
    actions: tuple[Label, ...]
    features: tuple[Label, ...]
    counter_ids: dict[CounterName, BeyondCounterId]
    playable: tuple[Literal["fireball", "spark_lance"], ...]

    @validator("counter_ids", pre=True)
    def counter_map(cls, value):
        if not isinstance(value, dict) or len(value) > 32:
            raise ValueError("Expected a bounded counter identity map")
        return value

    @property
    def level(self):
        return sum(self.classes.values())

    @root_validator(skip_on_failure=True)
    def unambiguous(cls, v):
        if not 1 <= sum(v["classes"].values()) <= 20:
            raise ValueError("Invalid class levels")
        for names in (
            v["classes"],
            v["attacks"],
            v["actions"],
            v["features"],
            v["playable"],
            v["counter_ids"].values(),
            [spell.name for spell in v["spells"]],
        ):
            if (
                len(names) > 128
                or any(n.strip() != n for n in names)
                or len({n.casefold() for n in names}) != len(names)
            ):
                raise ValueError("Ambiguous or oversized list")
        if "spark_lance" in v["playable"] and "Spark Lance" not in v["attacks"]:
            raise ValueError("Missing approved attack")
        if "fireball" in v["playable"] and not any(
            s.name == "Fireball"
            and s.prepared
            and s.level == 3
            and s.strict
            and (s.dc, s.sab, s.mod) == (v["dc"], v["sab"], v["spell_mod"])
            for s in v["spells"]
        ):
            raise ValueError("Missing verified prepared spell")
        if v["playable"] and v["rules"].edition != "2014":
            raise ValueError("Unsupported executable edition")
        return v


class LocalSheet(Record):
    """Allowlisted Avrae data only. HP and identity stay on the enclosing PC."""

    beyond: Beyond | None = None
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

    @root_validator(skip_on_failure=True)
    def verified_definition(cls, v):
        source = v["beyond"]
        if source:
            stats = v["stats"]
            if stats.prof_bonus != 2 + (source.level - 1) // 4:
                raise ValueError("Unexpected proficiency bonus")
            if set(source.counter_ids) != {c.name for c in v["counters"]}:
                raise ValueError("Missing counter identity")
            if "fireball" in source.playable:
                mod = stats.intelligence // 2 - 5
                bonus = stats.prof_bonus + mod
                if (source.dc, source.sab, source.spell_mod) != (8 + bonus, bonus, mod):
                    raise ValueError("Unsupported casting ability")
        return v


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


AdventureLabel = constr(strict=True, regex=r"^[A-Za-z][A-Za-z0-9 '.!?,-]{0,119}\Z")
AdventureId = constr(strict=True, regex=r"^[a-z][a-z0-9-]{0,23}\Z")


class AdventureStart(Record):
    scope: Scope
    edition: Literal["2014", "2024"]
    owner_id: DiscordId
    version: ReleaseDigest
    chapter: AdventureId
    location: AdventureId
    party: tuple[DiscordId, ...]

    @validator("party")
    def selected(cls, party):
        return Settings.distinct_party(party)


class CampaignState(Campaign):
    adventure: AdventureStart | None = None
    revision: Revision
    pending: Phase | None = None
    settings: Settings | None = None
    automation_digest: ReleaseDigest | None = None
    catalog_digest: ReleaseDigest | None = None

    @root_validator(skip_on_failure=True)
    def pinned_manifest(cls, values):
        rules = values["rules"]
        settings = values["settings"]
        start = values["adventure"]
        if start and (
            not settings
            or start.scope != values["scope"]
            or start.edition != rules.edition
            or not set(start.party) <= set(settings.party)
        ):
            raise ValueError("Adventure start outside campaign")
        if settings and isinstance(settings.manifest, Activation):
            active = settings.manifest
            if (
                active.scope != values["scope"]
                or rules != active.rules
                or values["automation_digest"] != (rules.release_id if active.automation else None)
                or not any(op.user_id == active.host and op.role == "host" for op in values["operators"])
            ):
                raise ValueError("Mismatched activation")
        elif settings and (
            values["automation_digest"] or values["catalog_digest"] or rules.release_id != f"empty-{rules.edition}-v1"
        ):
            raise ValueError("Unsupported setup manifest")
        return values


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
