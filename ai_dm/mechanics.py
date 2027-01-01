"""Private preflight evidence for a single player review. Never a provider contract."""

from dataclasses import dataclass
from time import monotonic
from typing import Iterator

from ai_dm import combat, exploration, tactics, world
from ai_dm.automation import Balance
from ai_dm.campaign_context import Scene, visible
from ai_dm.database.models import PlayerState
from ai_dm.initiative import Tactics
from ai_dm.intent import AimedAction, AimedInvocation, CombatAction, Leg, Move
from ai_dm.inventory import Item
from ai_dm.party_map import PartyMap
from ai_dm.permissions import Denied
from ai_dm.planning import Block, ExploreInstance
from ai_dm.spatial import DIRECTIONS, crossed

Request = world.Operation | ExploreInstance | AimedAction | AimedInvocation | Move
Attempt = world.Attempt | exploration.Attempt | combat.Attempt | combat.TurnEntry | tactics.Maneuver


@dataclass(frozen=True)
class Participants:
    roster: tuple[PlayerState, ...] = ()
    gear: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Review:
    state: PlayerState
    scene: Scene
    attempt: Attempt
    participants: Participants
    payment: Balance | None = None

    def verify(self, state, scene, attempt, *, roster=(), payment=None):
        if (
            self.state != state
            or self.scene != scene
            or type(self.attempt) is not type(attempt)
            or self.attempt != attempt
            or self.participants.roster != roster
            or self.payment != payment
        ):
            raise Denied()
        if isinstance(attempt, (combat.Attempt, exploration.Attempt)):
            label = attempt.subject.label.strip().casefold()
            if sum(s.label.strip().casefold() == label for s in visible(scene)) != 1:
                raise Denied()


def check_deadline(deadline: float | None):
    if deadline is not None and not monotonic() < deadline:
        raise Denied()


def prepare_interrupt(
    state: PlayerState,
    scene: combat.Encounter,
    request: CombatAction | Move,
    number: int,
    roster: tuple[PlayerState, ...],
) -> combat.Attempt | tactics.Maneuver | Block:
    """Shared by the registry and the reaction transaction, including exact partner lookup."""
    if isinstance(request, Move):
        return tactics.prepare(state, scene, request, number)
    partners = {s.instance_id for s in scene.facts.subjects if s.target == "partner"}
    if isinstance(request, (AimedAction, AimedInvocation)):
        partners.intersection_update((request.instance_id,))
    partner = next((s.character for s in roster if s.character.character_id in partners), None)
    return combat.prepare(state, scene, request, number, partner=partner)


def routes(
    state: PlayerState, scene: combat.Encounter, view: PartyMap, number: int
) -> Iterator[tuple[Move, tactics.Maneuver | combat.TurnEntry]]:
    """Only offer straight routes wholly within the authorized party chart, including diagonal corners."""
    start = scene.grid.locate(state.character.character_id)
    if not any(token.cell == start for token in view.tokens):
        return
    x, y = view.origin
    known = {(x + i, y + j) for j, row in enumerate(view.rows) for i, tile in enumerate(row) if tile != " "}
    board = scene.board()
    if not board:
        return
    for length in range(1, max(len(view.rows), len(view.rows[0]))):
        if length * 5 > scene.turns.movement:
            break
        for direction, (dx, dy) in DIRECTIONS.items():
            end = start[0] + dx * length, start[1] + dy * length
            if end not in known or not known.issuperset(crossed(start, end)):
                continue
            request = Move(kind="move", path=(Leg(direction=direction, feet=length * 5),))
            if isinstance(scene.turns.reactions, Tactics):
                attempt = tactics.prepare(state, scene, request, number)
                if isinstance(attempt, Block):
                    continue
            else:
                prepared = combat.prepare_turn(state, scene, request, number, ())
                if isinstance(prepared, Block):
                    continue
                attempt, _ = prepared
            yield request, attempt


def movement_cost(scene: combat.Encounter, attempt: tactics.Maneuver | combat.TurnEntry) -> int:
    board = scene.board()
    return sum(board.step_cost(cell) for cell in attempt.path[1:])
