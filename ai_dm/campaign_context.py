"""Server-only inputs for current player context. No persistence, inference or provider payloads."""

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import StrictBool, validator

from ai_dm import combat, exploration
from ai_dm.adventure import Feature
from ai_dm.catalog import Lookup, Reference, references
from ai_dm.database.models import (
    AdventureId,
    AdventureStart,
    DiscordId,
    Identifier,
    PlayerState,
    Record,
    ReleaseDigest,
    Revision,
    Rules,
    Scope,
)
from ai_dm.rules import Catalog, SceneNPC, SceneObject, Subject

Scene = combat.Encounter | exploration.Scene


class Pin(Record):
    scope: Scope
    owner_id: DiscordId
    character_id: Identifier
    rules: Rules
    revision: Revision
    source: Literal["scene", "encounter"]
    scene_id: Identifier
    adventure_version: ReleaseDigest | None
    audience: Literal["owner"]

    @classmethod
    def current(cls, state: PlayerState, scene: Scene, start: AdventureStart | None) -> "Pin":
        fighting = isinstance(scene, combat.Encounter)
        return cls(
            scope=state.scope,
            owner_id=state.character.owner_id,
            character_id=state.character.character_id,
            rules=state.rules,
            revision=state.revision,
            source="encounter" if fighting else "scene",
            scene_id=scene.encounter_id if fighting else scene.scene_id,
            adventure_version=start.version if start else None,
            audience="owner",
        )


class Visit(Record):
    """Trusted world evidence of this PC's current room and still-observable authored features."""

    pin: Pin
    location: AdventureId
    observed: tuple[Feature, ...]
    elapsed_minutes: Revision | None = None
    door_open: StrictBool | None = None

    @validator("observed")
    def bounded(cls, features):
        if len(features) > 256 or len({f.cell for f in features}) != len(features):
            raise ValueError("Invalid observations")
        return features


class Memory(Record):
    """One already disclosure-approved, owner-only local recollection. Never a raw transcript."""

    pin: Pin
    version: ReleaseDigest
    text: exploration.ClueText


class Sources(Protocol):
    """Optional trusted readers. Saved worlds use the store directly. General memory remains unavailable."""

    async def current_visit(self, pin: Pin) -> Visit | None:
        """Return positive current presence, never a template start or a guessed ID match."""

    async def owner_memory(self, pin: Pin) -> Memory | None:
        """Return only a fact authorized for this exact actor and scene."""


@dataclass(frozen=True)
class Snapshot:
    state: PlayerState
    scene: Scene | None
    start: AdventureStart | None
    visit: Visit | None = None
    memory: Memory | None = None


def visible(scene: Scene) -> tuple[Subject | SceneObject | SceneNPC, ...]:
    subjects = (s for s in scene.facts.subjects if s.visible is True)
    if isinstance(scene, exploration.Scene):
        return tuple(subjects)
    allowed = {(kind, t.instance_id) for t in scene.targets for kind in ("goblin", "npc")}
    if scene.turns:
        allowed.update(("partner", s.character_id) for s in scene.turns.order if s.visible is True)
    board = scene.board()
    if scene.grid and not board:
        return ()
    return tuple(
        s
        for s in subjects
        if (s.target, s.instance_id) in allowed
        and (
            not board or board.line(scene.grid.locate(scene.facts.character_id), scene.grid.locate(s.instance_id)).sight
        )
    )


def player_references(scene: Scene, request: Lookup) -> tuple[Reference, ...]:
    """Apply the same instance boundary to direct player lookups and model searches."""
    catalog = scene.facts.manifest
    if not isinstance(catalog, Catalog):
        return ()
    subjects = {(s.target, s.instance_id) for s in visible(scene)}
    allowed = {
        row.definition_id
        for row in catalog.definitions
        if row.instance_id is None or (row.target, row.instance_id) in subjects
    }
    return tuple(row for row in references(catalog, request, review=False) if row.definition_id in allowed)
