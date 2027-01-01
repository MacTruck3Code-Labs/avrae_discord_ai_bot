"""Trusted synthetic manifests. No model, compendium, mutable "latest" lookup or content import."""

from typing import Literal

from pydantic import StrictBool, conint, root_validator

from ai_dm.database.models import Identifier, Record, Rules, Scope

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
    target: Target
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


class Subject(Record):
    """Already filtered to known, disclosable candidates by the trusted fixture."""

    target: Target
    instance_id: Identifier
    eligible: StrictBool
    distance: conint(strict=True, ge=0) | None
    visible: StrictBool | None
    discretionary_allowed: StrictBool


def select(
    manifest: Manifest, subject: Subject, spell_id: str | None, attack_id: str | None = None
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
