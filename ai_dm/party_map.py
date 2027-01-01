"""Party disclosure boundary. The mechanical grid is never a display policy."""

from typing import TYPE_CHECKING, Literal

from pydantic import constr, root_validator

from ai_dm.database.models import Identifier, Record, Revision, Rules, Scope
from ai_dm.spatial import Cell, crossed

if TYPE_CHECKING:
    from ai_dm.combat import Encounter, View

# A space is undisclosed. A dot explicitly authorizes open ground.
KINDS = {".": None, "D": "low", "L": "low", "H": "high", "#": "wall", "=": "glass", "~": "smoke", "^": "rough"}
KEY = {
    "D": "Overturned desk",
    "L": "Low obstacle",
    "H": "High obstacle",
    "#": "Wall",
    "=": "Glass",
    "~": "Smoke",
    "^": "Rough ground",
}
Row = constr(strict=True, regex=r"^[ .DLH#=~^]{1,10}\Z")
Label = Literal["Attacker", "Ally", "Goblin"]


class Marker(Record):
    actor: Identifier
    label: Label


class Chart(Record):
    """Trusted, scoped publication allowlist. Never constructed from a player or provider request."""

    version: Literal["party-v1"]
    origin: Cell
    rows: tuple[Row, ...]
    markers: tuple[Marker, ...]

    @root_validator(skip_on_failure=True)
    def bounded(cls, values):
        rows, markers = values["rows"], values["markers"]
        if (
            not 1 <= len(rows) <= 13
            or len({len(row) for row in rows}) != 1
            or not "".join(rows).strip()
            or len(markers) > 24
            or len({m.actor for m in markers}) != len(markers)
        ):
            raise ValueError("Invalid party chart")
        return values


class Token(Record):
    cell: Cell
    label: Label


class PartyMap(Record):
    """Complete renderer input. No identities, revisions, private geometry or arbitrary text."""

    origin: Cell
    rows: tuple[Row, ...]
    tokens: tuple[Token, ...]

    def features(self):
        x, y = self.origin
        for j, row in enumerate(self.rows):
            for i, symbol in enumerate(row):
                if symbol in KEY:
                    yield symbol, (x + i, y + j)

    def legend(self):
        for i, token in enumerate(self.tokens):
            yield chr(65 + i), token.label, token.cell
        for symbol in dict.fromkeys(s for s, _ in self.features()):
            yield symbol, KEY[symbol], None

    def description(self) -> str:
        x, y = self.origin
        lines = [
            f"North up. 5 ft per square. X {x}-{x + len(self.rows[0]) - 1} east, Y {y}-{y + len(self.rows) - 1} south."
        ]
        for symbol, label, cell in self.legend():
            if cell:
                lines.append(f"{symbol} {label} {cell}.")
            else:
                cells = [c for s, c in self.features() if s == symbol]
                suffix = "" if len(cells) <= 4 else f" and {len(cells)-4} more"
                lines.append(f"{label} {', '.join(map(str, cells[:4]))}{suffix}.")
        if " " in "".join(self.rows):
            lines.append("Dark squares are unmapped.")
        return " ".join(lines)


def _known_goblin(view: "View", actor: str) -> bool:
    matches = [s for s in view.facts.subjects if s.target == "goblin" or s.instance_id == actor]
    return (
        len(matches) == 1
        and matches[0].target == "goblin"
        and matches[0].instance_id == actor
        and matches[0].visible is True
    )


def project(scene: "Encounter") -> PartyMap | None:
    chart = scene.party_map
    if chart is None or scene.public_result is not True:
        return None
    board = scene.board()
    if board is None:
        return None
    x, y = chart.origin
    if x + len(chart.rows[0]) > scene.grid.width or y + len(chart.rows) > scene.grid.height:
        return None
    known = set()
    for j, row in enumerate(chart.rows):
        for i, symbol in enumerate(row):
            cell = x + i, y + j
            if symbol == " ":
                continue
            if board.terrain.get(cell) != KINDS[symbol]:
                return None
            known.add(cell)

    # Every linked PC is a required observer. Dropping a hidden observer would
    # weaken the sight check. Using its location would leak private movement.
    terrain = PartyMap(origin=chart.origin, rows=chart.rows, tokens=())
    seats = {seat.character_id: seat for seat in scene.turns.order}
    listed = {marker.actor for marker in chart.markers if marker.label != "Goblin"}
    if (
        not seats.keys() <= listed
        or any(seat.visible is not True for seat in seats.values())
        or any(view.permits_actor(pc) is not True for view in (scene, *scene.others) for pc in seats)
    ):
        return terrain
    origins = tuple(scene.grid.locate(pc) for pc in seats)
    if not known.issuperset(origins):
        return terrain

    def shared_sight(target: Cell) -> bool:
        # Include both sides of a corner contact. Never probe a masked ray,
        # even to decide whether to omit a marker.
        return (
            target in known
            and all(known.issuperset(crossed(origin, target)) for origin in origins)
            and all(board.line(origin, target).sight for origin in origins)
        )

    # An observer whose position cannot itself be published must not change
    # another token's visibility. Keep the verified tiles in that case.
    if not all(shared_sight(origin) for origin in origins):
        return terrain
    npcs = {npc.instance_id for npc in scene.targets}
    tokens = []
    for marker in chart.markers:
        actor = marker.actor
        if marker.label == "Goblin":
            if actor not in npcs:
                continue
            # Require the same unambiguous, positively visible subject in every linked view.
            if not all(_known_goblin(v, actor) for v in (scene, *scene.others)):
                continue
            if not shared_sight(scene.grid.locate(actor)):
                continue
        elif actor not in seats:
            continue
        tokens.append(Token(cell=scene.grid.locate(actor), label=marker.label))
    if len(tokens) > 8:
        return None
    return PartyMap(origin=chart.origin, rows=chart.rows, tokens=tuple(tokens))


class Snapshot(Record):
    """Dispatch envelope. Never passed to the renderer or serialized into an attachment."""

    scope: Scope
    encounter_id: Identifier
    revision: Revision
    rules: Rules
    view: PartyMap

    def changed_since(self, previous: "Snapshot") -> bool:
        return (
            previous.scope == self.scope
            and previous.encounter_id == self.encounter_id
            and previous.rules == self.rules
            and previous.revision + 1 == self.revision
            and previous.view != self.view
        )
