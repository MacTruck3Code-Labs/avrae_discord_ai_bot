"""Inert adventure-v1 templates. References are typed, local to one original and never resolved by name."""

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, conint, constr, root_validator, validator

from ai_dm.database.models import AdventureId, Record
from ai_dm.spatial import Cell, Grid, Piece, Terrain

Label = constr(strict=True, regex=r"^[A-Za-z][A-Za-z0-9 '.!?,-]{0,119}\Z")


class Node(Record):
    id: AdventureId


class Chapter(Node):
    start: AdventureId


class Feature(Terrain):
    label: Label
    visibility: Literal["party", "hidden"]


class Location(Node):
    chapter: AdventureId
    width: conint(strict=True, ge=1, le=64)
    height: conint(strict=True, ge=1, le=64)
    terrain: tuple[Feature, ...]
    spawns: tuple[Cell, ...]

    @validator("terrain", pre=True)
    def features(cls, value):
        if (
            not isinstance(value, (tuple, list))
            or len(value) > 256
            or any(not isinstance(t, (Feature, dict)) for t in value)
        ):
            raise ValueError("Invalid terrain")
        return value

    @validator("spawns")
    def capacity(cls, value):
        if not 1 <= len(value) <= 12:
            raise ValueError("Expected party placements")
        return value

    def grid(self, encounters) -> Grid:
        # Validate even hidden terrain and all possible placements. This grid is never a party projection.
        pieces = [Piece(actor=f"party:{i}", cell=cell) for i, cell in enumerate(self.spawns)]
        pieces.extend(Piece(actor=e.id, cell=e.cell) for e in encounters)
        return Grid(
            version="ground-v1",
            complete=True,
            width=self.width,
            height=self.height,
            terrain=tuple(Terrain(kind=t.kind, cell=t.cell) for t in self.terrain),
            pieces=pieces,
            threats=(),
        )


class Edge(Node):
    source: AdventureId
    destination: AdventureId


class Creature(Node):
    hp: conint(strict=True, ge=1, le=999)
    ac: conint(strict=True, ge=1, le=30)


class Encounter(Node):
    trigger: AdventureId
    creature: AdventureId
    cell: Cell


class Check(Node):
    location: AdventureId
    target: Label
    skill: Literal["investigation", "perception"]
    dc: conint(strict=True, ge=1, le=30)


class Trigger(Node):
    location: AdventureId
    event: Literal["enter", "success"]
    check: AdventureId | None = Field(...)
    objective: AdventureId

    @root_validator(skip_on_failure=True)
    def event_source(cls, values):
        if (values["event"] == "success") != (values["check"] is not None):
            raise ValueError("Check required only for success")
        return values


class ElapsedTrigger(Trigger):
    """A separate shape keeps the serialized bytes of pre-clock approvals unchanged."""

    event: Literal["elapsed"]
    minute: conint(strict=True, ge=1, le=525600)


class Objective(Node):
    text: Label


class Secret(Node):
    trigger: AdventureId
    text: Label


class Reward(Node):
    trigger: AdventureId
    label: Label
    quantity: conint(strict=True, ge=1, le=100)


@dataclass(frozen=True)
class Report:
    links: tuple[str, ...]
    problems: tuple[str, ...]


class Graph(Record):
    version: Literal["adventure-v1"]
    edition: Literal["2014", "2024"]
    chapters: tuple[Chapter, ...]
    locations: tuple[Location, ...]
    edges: tuple[Edge, ...]
    creatures: tuple[Creature, ...]
    encounters: tuple[Encounter, ...]
    checks: tuple[Check, ...]
    triggers: tuple[Trigger | ElapsedTrigger, ...]
    objectives: tuple[Objective, ...]
    secrets: tuple[Secret, ...]
    rewards: tuple[Reward, ...]

    @root_validator(pre=True)
    def bounded(cls, values):
        count = 0
        for field in cls.__fields__.keys() - {"version", "edition"}:
            rows = values.get(field)
            if not isinstance(rows, (list, tuple)) or any(not isinstance(row, (dict, Node)) for row in rows):
                raise ValueError("Expected node objects")
            count += len(rows)
        if count > 64 or not 1 <= len(values["chapters"]) <= 8 or not values["locations"]:
            raise ValueError("Invalid adventure size")
        return values

    def review(self) -> Report:
        nodes = [node for field, rows in self if field not in ("version", "edition") for node in rows]
        counts = Counter(n.id for n in nodes)
        unique = {n.id: n for n in nodes if counts[n.id] == 1}
        problems = [f"ambiguous ID {key}" for key, count in counts.items() if count > 1]
        links = []

        def resolve(node, field, kind):
            key = getattr(node, field)
            link = f"{node.id}.{field} → {key}"
            links.append(link)
            if not isinstance(unique.get(key), kind):
                reason = "ambiguous" if counts[key] > 1 else "wrong type" if counts[key] else "missing"
                problems.append(f"{link} · {reason} {kind.__name__}")
                return None
            return unique[key]

        for chapter in self.chapters:
            start = resolve(chapter, "start", Location)
            if start and start.chapter != chapter.id:
                problems.append(f"{chapter.id}.start outside chapter")
        for edge in self.edges:
            resolve(edge, "source", Location)
            resolve(edge, "destination", Location)
        for check in self.checks:
            resolve(check, "location", Location)
        for trigger in self.triggers:
            resolve(trigger, "location", Location)
            resolve(trigger, "objective", Objective)
            if trigger.check:
                check = resolve(trigger, "check", Check)
                if check and check.location != trigger.location:
                    problems.append(f"{trigger.id}.check outside location")
        placements = {}
        for encounter in self.encounters:
            resolve(encounter, "creature", Creature)
            trigger = resolve(encounter, "trigger", Trigger)
            if trigger:
                placements.setdefault(trigger.location, []).append(encounter)
        for node in (*self.secrets, *self.rewards):
            resolve(node, "trigger", Trigger)
        for location in self.locations:
            resolve(location, "chapter", Chapter)
            try:
                location.grid(placements.get(location.id, ()))
            except ValueError:
                problems.append(f"{location.id} · invalid grid or spawn")
        return Report(tuple(links), tuple(problems))
