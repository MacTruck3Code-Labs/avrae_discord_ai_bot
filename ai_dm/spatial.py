"""Closed ground grid for edition-pinned encounters. Only scoped encounter state supplies terrain and creatures."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, StrictBool, conint, root_validator

from ai_dm.database.models import Identifier, Record
from ai_dm.intent import Move
from ai_dm.planning import Block

Axis = conint(strict=True, ge=0, le=63)
Cell = tuple[Axis, Axis]
Cover = Literal["none", "half", "three_quarters", "total"]
BONUS = {"none": 0, "half": 2, "three_quarters": 5}
SOLID = {"wall", "glass"}
IMPASSABLE = SOLID | {"low", "high"}
DIRECTIONS = {
    "north": (0, -1),
    "south": (0, 1),
    "west": (-1, 0),
    "east": (1, 0),
    "northeast": (1, -1),
    "northwest": (-1, -1),
    "southeast": (1, 1),
    "southwest": (-1, 1),
}


def distance(a: Cell, b: Cell) -> int:
    return 5 * max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def steps(start: Cell, move: Move):
    x, y = start
    for leg in move.path:
        dx, dy = DIRECTIONS[leg.direction]
        for _ in range(leg.feet // 5):
            x += dx
            y += dy
            yield x, y


def crossed(a: Cell, b: Cell):
    """Supercover ray between centers. Exact corner contacts include both adjoining cells."""
    x, y = a
    dx, dy = abs(b[0] - x), abs(b[1] - y)
    sx, sy = (1 if x < b[0] else -1), (1 if y < b[1] else -1)
    i = j = 0
    while i < dx or j < dy:
        delta = (2 * i + 1) * dy - (2 * j + 1) * dx
        if delta == 0:
            yield x + sx, y
            yield x, y + sy
        if delta <= 0:
            x += sx
            i += 1
        if delta >= 0:
            y += sy
            j += 1
        if (x, y) != b:
            yield x, y


class Terrain(Record):
    cell: Cell
    kind: Literal["low", "high", "wall", "glass", "smoke", "rough"]


class Piece(Record):
    actor: Identifier
    cell: Cell | None = Field(...)


class Threat(Record):
    """Standing hostile NPCs with ordinary sight. A zero reach means no melee option."""

    npc: Identifier
    reach: conint(strict=True, ge=0, le=15, multiple_of=5)
    reaction: StrictBool


class Grid(Record):
    version: Literal["ground-v1"]
    width: conint(strict=True, ge=1, le=64)
    height: conint(strict=True, ge=1, le=64)
    complete: StrictBool
    terrain: tuple[Terrain, ...]
    pieces: tuple[Piece, ...]
    threats: tuple[Threat, ...]

    @root_validator(skip_on_failure=True)
    def distinct(cls, v):
        cells = [p.cell for p in v["pieces"] if p.cell is not None]
        terrain = {t.cell: t.kind for t in v["terrain"]}
        if (
            len(v["pieces"]) > 24
            or len(v["terrain"]) > 256
            or len(terrain) != len(v["terrain"])
            or len(set(cells)) != len(cells)
            or len({p.actor for p in v["pieces"]}) != len(v["pieces"])
            or len({t.npc for t in v["threats"]}) != len(v["threats"])
            or any(x >= v["width"] or y >= v["height"] for x, y in (*cells, *terrain))
            or any(terrain.get(c) in IMPASSABLE for c in cells)
        ):
            raise ValueError("Invalid terrain or placement")
        return v

    def locate(self, actor: str) -> Cell:
        return next(p.cell for p in self.pieces if p.actor == actor)

    def moved(self, actor: str, destination: Cell) -> "Grid":
        pieces = tuple(p.copy(update={"cell": destination}) if p.actor == actor else p for p in self.pieces)
        return Grid(**{**self.dict(), "pieces": pieces})


class Line(Record):
    origin: Cell
    target: Cell
    sight: StrictBool
    cover: Cover

    @property
    def feet(self) -> int:
        return distance(self.origin, self.target)

    @property
    def direct(self) -> bool:
        return self.sight and self.cover != "total"


@dataclass(frozen=True)
class Opportunity:
    reactor: str
    mover: str
    before: Cell
    destination: Cell
    prior_cost: int


@dataclass(frozen=True)
class Route:
    cells: tuple[Cell, ...]
    cost: int
    triggers: tuple[Opportunity, ...]


@dataclass(frozen=True)
class Occupied:
    """Internal collision result. Never return occupancy details to the player or chooser."""

    cell: Cell


class Board:
    """Transient indexes rebuilt from one complete campaign snapshot."""

    def __init__(self, grid: Grid, living: set[str]):
        self.grid = grid
        self.terrain = {t.cell: t.kind for t in grid.terrain}
        self.occupied = {p.cell: p.actor for p in grid.pieces}
        self.enemies = [(t, grid.locate(t.npc)) for t in grid.threats if t.npc in living]

    def line(self, origin: Cell, target: Cell) -> Line:
        cells = set(crossed(origin, target))
        obstacles = {self.terrain.get(c) for c in cells}
        sight = not obstacles.intersection({"smoke", "wall"}) and all(
            self.terrain.get(c) != "smoke" for c in (origin, target)
        )
        cover = "none"
        if SOLID.intersection(obstacles):
            cover = "total"
        elif "high" in obstacles:
            cover = "three_quarters"
        elif "low" in obstacles or cells.intersection(self.occupied):
            cover = "half"
        return Line(origin=origin, target=target, sight=sight, cover=cover)

    def _open(self, a: Cell, b: Cell, barriers: set[str]) -> bool:
        return (
            0 <= b[0] < self.grid.width
            and 0 <= b[1] < self.grid.height
            and self.terrain.get(b) not in barriers
            and all(self.terrain.get(c) not in barriers for c in crossed(a, b))
        )

    def spread(self, center: Cell, radius: int) -> set[Cell]:
        """Fire spreads around corners within the footprint, never through sealed walls."""
        area = {center}
        pending = [center]
        while pending:
            a = pending.pop()
            for dx, dy in DIRECTIONS.values():
                b = (a[0] + dx, a[1] + dy)
                if b not in area and distance(center, b) <= radius and self._open(a, b, SOLID):
                    area.add(b)
                    pending.append(b)
        return area

    def step_cost(self, cell: Cell) -> int:
        return 10 if self.terrain.get(cell) == "rough" else 5

    def route(self, actor: str, move: Move, budget: int) -> Route | Block:
        result = self.check_route(actor, move, budget)
        return Block.PREREQUISITE if isinstance(result, Occupied) else result

    def check_route(self, actor: str, move: Move, budget: int) -> Route | Occupied | Block:
        cells = [self.grid.locate(actor)]
        cost = 0
        triggers = []
        for b in steps(cells[0], move):
            a = cells[-1]
            if not self._open(a, b, IMPASSABLE):
                return Block.PREREQUISITE
            step = self.step_cost(b)
            if cost + step > budget:
                return Block.TIMING
            if self.occupied.get(b) not in (None, actor):
                return Occupied(b)
            for enemy, origin in self.enemies:
                if (
                    enemy.reaction
                    and distance(origin, a) <= enemy.reach < distance(origin, b)
                    and self.line(origin, a).direct
                ):
                    triggers.append(Opportunity(enemy.npc, actor, a, b, cost))
            cells.append(b)
            cost += step
        return Route(tuple(cells), cost, tuple(triggers))
