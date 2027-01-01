"""Local policy for the synthetic patrol. The chooser never receives the scene or a sheet."""

from typing import Literal

from pydantic import StrictBool

from ai_dm.database.models import Identifier, Record
from ai_dm.initiative import Order
from ai_dm.intent import Leg, Move
from ai_dm.permissions import Denied
from ai_dm.spatial import DIRECTIONS, Board, Line, Route, distance

Option = Literal["attack", "step", "opportunity", "pass"]


class Observation(Record):
    goal: Literal["press", "guard", "withdraw"]
    tactic: Literal["aggressive", "cautious"]
    wounded: StrictBool
    options: tuple[Option, ...]


def propose(view: Observation) -> str:
    """Single local choice. Never call an external provider in a transaction."""
    if view.tactic == "cautious" and view.wounded and view.goal != "withdraw":
        return "pass"
    if "opportunity" in view.options:
        return "opportunity"
    if view.goal == "withdraw":
        return "step" if "step" in view.options else "pass"
    if "attack" in view.options:
        return "attack"
    return "step" if view.goal == "press" and "step" in view.options else "pass"


def select(view: Observation) -> Option:
    try:
        choice = propose(view)
    except Exception:
        return "pass"
    return choice if type(choice) is str and choice in view.options else "pass"


def target(scene, npc):
    return next(t for t in scene.targets if t.instance_id == npc)


def threat(scene, npc):
    return next(t for t in scene.grid.threats if t.npc == npc)


class Plan(Record):
    """Server-only binding. The policy cannot name an actor, destination or target."""

    npc: Identifier
    opponent: Identifier
    line: Line
    view: Observation
    move: Move | None


def plan(scene, players, order: Order, *, moved=False, exit_to=None) -> Plan | None:
    """One known opponent and one straight step. Never search around a hidden obstruction."""
    if not scene.board() or order not in scene.turns.reactions.orders or order.npc in players:
        raise Denied()
    npc, pc = order.npc, order.opponent
    if scene.turns.active.character_id != (pc if exit_to is not None else order.after):
        raise Denied()
    actor = target(scene, npc)
    seat = scene.turns.member(players[pc].character.owner_id, pc)
    if not (actor.hp and actor.eligible and order.aware and seat.visible and players[pc].character.hp):
        return None
    # The patrol knows the ground and its observed opponent. Other pieces
    # cannot change its options, even through cover, occupancy or triggers.
    pieces = tuple(p for p in scene.grid.pieces if p.actor in (npc, pc))
    board = Board(scene.grid.copy(update={"pieces": pieces, "threats": ()}), set())
    origin, aim = board.grid.locate(npc), board.grid.locate(pc)
    line = board.line(origin, aim)
    if not line.direct:
        return None
    weapon = threat(scene, npc)
    options = []
    move = None
    if exit_to is not None:
        if not weapon.reaction or not line.feet <= weapon.reach < distance(origin, exit_to):
            return None
        options.append("opportunity")
    else:
        if line.feet <= weapon.reach:
            options.append("attack")
        if not moved and order.speed and order.goal != "guard":
            sign = -1 if order.goal == "withdraw" else 1
            delta = tuple(sign * ((b > a) - (b < a)) for a, b in zip(origin, aim))
            direction = next(key for key, vector in DIRECTIONS.items() if vector == delta)
            step = Move(kind="move", path=(Leg(direction=direction, feet=5),))
            if isinstance(board.route(npc, step, order.speed), Route):
                options.append("step")
                move = step
    if not options:
        return None
    return Plan(
        npc=npc,
        opponent=pc,
        line=line,
        view=Observation(goal=order.goal, tactic=order.tactic, wounded=actor.hp <= 5, options=(*options, "pass")),
        move=move,
    )
