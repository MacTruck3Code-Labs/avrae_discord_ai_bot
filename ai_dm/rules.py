"""Trusted synthetic manifests. No model, compendium, mutable "latest" lookup or content import."""

from hashlib import sha256
from typing import Literal

from pydantic import Field, StrictBool, conint, constr, root_validator

from ai_dm.database.models import (
    AdventureLabel,
    CampaignState,
    DiscordId,
    Identifier,
    Label,
    Record,
    ReleaseDigest,
    Rules,
    Scope,
)
from ai_dm.permissions import Denied, OperatorRole

Layer = Literal["house", "specific", "general", "supplement", "discretionary"]
PRECEDENCE = ("house", "specific", "general", "supplement", "discretionary")
Step = Literal["pre_action", "pre_cast", "roll", "hit", "damage", "movement", "post_action", "end_turn", "start_turn"]
Target = Literal["bookshelf", "door", "goblin", "partner"]


class Source(Record):
    rules: Rules
    source_id: Identifier
    origin: Literal["synthetic"]
    locators: tuple[Identifier, ...]


class Difficulty(Record):
    value: conint(strict=True, ge=1, le=100)
    origin: Literal["authored", "approved"]
    record_id: Identifier


class Check(Record):
    kind: Literal["check"]
    skill: Literal["investigation", "perception"]
    dc: Difficulty


class Save(Record):
    kind: Literal["save"]
    ability: Literal["str", "dex", "con", "int", "wis", "cha"]
    dc: Difficulty


class Passive(Record):
    """One trusted synthetic effect, scoped to a particular check or save."""

    effect_id: Identifier
    applies_to: Literal["investigation", "perception", "str", "dex", "con", "int", "wis", "cha"]
    bonus: conint(strict=True, ge=0, le=10)
    advantage: StrictBool
    disadvantage: StrictBool


class NoRoll(Record):
    kind: Literal["automatic", "impossible"]


class Cast(Record):
    """Legacy previews have no executable effect pin."""

    kind: Literal["cast"]
    spell_id: Identifier
    level: conint(strict=True, ge=1, le=9)
    cost_at: Literal["pre_cast"]
    effect_id: Identifier | None = None


class Attack(Record):
    kind: Literal["attack"]
    attack_id: Identifier
    effect_id: Identifier
    counter: Identifier
    cost_at: Literal["pre_action"]


class Definition(Record):
    rules: Rules
    definition_id: Identifier
    version: Identifier
    source_id: Identifier
    locator: Identifier
    layer: Layer
    approval_id: Identifier | None = None
    ruling_id: Identifier | None = None
    target: Target | Literal["object", "npc"]
    instance_id: Identifier | None = None
    max_distance: conint(strict=True, ge=1, le=1000)
    timing: Literal["free", "action"]
    resolution: Check | Save | NoRoll | Cast | Attack
    interrupts: tuple[Step, ...]

    @root_validator(skip_on_failure=True)
    def evidence(cls, values):
        layer = values["layer"]
        if layer in ("house", "supplement") and values["approval_id"] is None:
            raise ValueError("Missing scoped approval")
        if layer == "specific" and values["instance_id"] is None:
            raise ValueError("Specific rule needs an instance")
        result = values["resolution"]
        if values["target"] == "object" and not isinstance(result, (Check, Save, NoRoll)):
            raise ValueError("Only exploration rules apply to scene objects")
        if values["target"] == "npc" and not isinstance(result, (Cast, Attack)):
            raise ValueError("Only combat effects apply to NPCs")
        if layer == "discretionary":
            if values["ruling_id"] is None or values["instance_id"] is None:
                raise ValueError("Missing recorded ruling")
            if isinstance(result, (Check, Save)) and result.dc.origin != "approved":
                raise ValueError("Discretionary DC needs approval")
        if isinstance(result, (Cast, Attack)) and values["timing"] != "action":
            raise ValueError("Unsupported action timing")
        return values


class Manifest(Record):
    scope: Scope
    rules: Rules
    sources: tuple[Source, ...]
    definitions: tuple[Definition, ...]

    @root_validator(skip_on_failure=True)
    def pinned(cls, values):
        sources, definitions = values["sources"], values["definitions"]
        if any(row.rules != values["rules"] for row in (*sources, *definitions)):
            raise ValueError("Edition or release mismatch")
        locations = {row.source_id: row.locators for row in sources}
        if len(locations) != len(sources) or any(
            row.locator not in locations.get(row.source_id, ()) for row in definitions
        ):
            raise ValueError("Missing or conflicting source")
        if len({row.definition_id for row in definitions}) != len(definitions):
            raise ValueError("Multiple versions of one canonical definition")
        return values


class EditionSource(Source):
    revision: Identifier
    compatible_with: Literal["2014", "2024"]
    excluded: StrictBool


class Approval(Record):
    """A synthetic host decision, supplied separately from any candidate or player request."""

    scope: Scope
    host: DiscordId
    decision_id: Identifier
    approved_at_ms: conint(strict=True, gt=0, lt=2**63)
    decision: Literal["approved"]
    digest: ReleaseDigest


RuleTitle = constr(strict=True, regex=r"^[A-Za-z][A-Za-z0-9 ]{0,63}\Z")


class CitedDefinition(Definition):
    title: RuleTitle
    page: conint(strict=True, ge=1, le=999999)
    source_revision: Identifier
    visibility: Literal["player", "host"]
    audit: Approval | None = Field(...)

    @property
    def digest(self) -> str:
        return sha256(self.json(exclude={"audit"}, sort_keys=True).encode()).hexdigest()

    @root_validator(skip_on_failure=True)
    def explicit_decision(cls, values):
        if (values["layer"] in ("house", "supplement")) != bool(values["audit"]):
            raise ValueError("House and supplemental rules require separate decisions")
        return values


class Catalog(Manifest):
    """One immutable synthetic campaign snapshot. No default edition, compatibility or exclusions."""

    host: DiscordId
    sources: tuple[EditionSource, ...]
    definitions: tuple[CitedDefinition, ...]

    @property
    def digest(self) -> str:
        return sha256(self.json(sort_keys=True).encode()).hexdigest()

    @root_validator(skip_on_failure=True)
    def reviewed(cls, values):
        sources = {s.source_id: s for s in values["sources"]}
        if not 1 <= len(sources) <= 16 or not 1 <= len(values["definitions"]) <= 64:
            raise ValueError("Invalid catalog size")
        for source in sources.values():
            if (
                source.compatible_with != values["rules"].edition
                or not 1 <= len(source.locators) <= 64
                or len(set(source.locators)) != len(source.locators)
            ):
                raise ValueError("Incompatible or ambiguous source")
        decisions = set()
        for row in values["definitions"]:
            if sources[row.source_id].revision != row.source_revision:
                raise ValueError("Stale citation")
            audit = row.audit
            if audit:
                if (
                    audit.scope != values["scope"]
                    or audit.host != values["host"]
                    or audit.decision_id != row.approval_id
                    or audit.decision_id in decisions
                    or audit.digest != row.digest
                ):
                    raise ValueError("Unbound rule approval")
                decisions.add(audit.decision_id)
        return values

    def available(self, row: CitedDefinition) -> bool:
        return row.visibility == "player" and any(s.source_id == row.source_id and not s.excluded for s in self.sources)


def verify_catalog(campaign: CampaignState, manifest: Manifest) -> None:
    """Only the insert-only bootstrap can supply the independently selected campaign digest."""
    if manifest.scope != campaign.scope or manifest.rules != campaign.rules:
        raise Denied()
    if isinstance(manifest, Catalog):
        if campaign.catalog_digest != manifest.digest or campaign.role(manifest.host) != OperatorRole.HOST:
            raise Denied()
    elif campaign.catalog_digest or any(d.layer in ("house", "supplement") for d in manifest.definitions):
        # Old preview fixtures carry no durable operator approval. Never upgrade them implicitly.
        raise Denied()


class _SubjectFacts(Record):
    target: Target | Literal["object", "npc"]
    instance_id: Identifier
    eligible: StrictBool
    distance: conint(strict=True, ge=0) | None
    visible: StrictBool | None
    discretionary_allowed: StrictBool


class Subject(_SubjectFacts):
    """Legacy fixtures use the closed target kind as their player-facing label."""

    target: Target

    @property
    def label(self) -> str:
        return self.target


class SceneObject(_SubjectFacts):
    """Trusted exploration facts. The player label is independent of instance and rule identity."""

    target: Literal["object"]
    label: Label | AdventureLabel


class SceneNPC(_SubjectFacts):
    """A player-facing encounter subject, separate from the server-only defensive stats."""

    target: Literal["npc"]
    label: Label


def select(
    manifest: Manifest, subject: Subject | SceneObject | SceneNPC, spell_id: str | None, attack_id: str | None = None
) -> Definition | None:
    """Only applicable candidates compete. A tie at the winning layer never falls through."""
    candidates = [
        row
        for row in manifest.definitions
        if row.target == subject.target
        and row.instance_id in (None, subject.instance_id)
        and (row.resolution.spell_id if isinstance(row.resolution, Cast) else None) == spell_id
        and (row.resolution.attack_id if isinstance(row.resolution, Attack) else None) == attack_id
    ]
    # A withheld applicable rule is a missing fact. Dropping it could silently select another source.
    if isinstance(manifest, Catalog) and any(not manifest.available(row) for row in candidates):
        return None
    for layer in PRECEDENCE:
        matches = [row for row in candidates if row.layer == layer]
        if matches:
            if len(matches) != 1:
                return None
            if layer == "discretionary" and (
                spell_id is not None or attack_id is not None or not subject.discretionary_allowed
            ):
                return None
            return matches[0]
    return None
