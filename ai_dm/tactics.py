"""Pinned, synthetic sparring rules. No text, proposed modifiers or invented positions."""

from typing import Literal

from pydantic import StrictBool

from ai_dm.database.models import Entry, Identifier, Phase, Quantity, Record
from ai_dm.initiative import Feet, Round, Tactics, authorize_turn, spend
from ai_dm.intent import Move, Stance
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.spatial import Cell, Line, distance


class Maneuver(Entry):
    encounter_id: Identifier
    round_num: Round
    request: Move | Stance
    public_result: StrictBool
    path: tuple[Cell, ...]
    budget: Feet


class Strike(Record):
    pc: Identifier
    timing: Literal["disengage", "exit", "enter", "release"]
    step: Quantity
    line: Line
    spell: StrictBool
    shared: StrictBool
    roll_index: Quantity


class Progress(Record):
    completed: Quantity = 0
    spent: Feet = 0
    strikes: tuple[Strike, ...] = ()


def prepare(state, scene, request, number):
    turns = scene.turns
    profile = turns.reactions
    if not isinstance(profile, Tactics) or authorize_turn(state, turns) != turns.active:
        return Block.TIMING
    board = scene.board()
    if not board:
        return Block.GEOMETRY
    pc = state.character
    key = pc.character_id
    facts = scene.facts
    if facts.character_id != key or facts.owner_id != pc.owner_id:
        raise Denied()
    if not facts.can_act or not pc.hp or pc.sheet.fails == 3:
        return Block.PREREQUISITE
    if scene.blocked() or any(t.effects for t in scene.targets):
        return Block.INTERRUPT
    duelist = profile.duelist(key)
    path = ()
    if isinstance(request, Move):
        route = board.route(key, request, turns.movement)
        if isinstance(route, Block):
            return route
        if route.triggers and not (duelist.exempt or profile.disengaged):
            return Block.INTERRUPT  # No NPC policy. Never silently pass an unsupported window.
        path = route.cells
    else:
        if isinstance(spend(state, turns, request.kind), Block) or profile.ready(key):
            return Block.TIMING
        if request.kind != "disengage":
            partner = opponent(scene, key, duelist.opponent)
            if (
                not partner
                or not partner.eligible
                or not partner.visible
                or not next(s.visible for s in turns.order if s.character_id == duelist.opponent)
            ):
                return Block.TARGET
            if request.kind == "ready_melee" and not duelist.reach:
                return Block.PREREQUISITE
            if request.kind == "ready_arc" and (
                pc.sheet.beyond
                or not pc.sheet.slots.get("1")
                or "arc_bolt" not in facts.prepared
                or not facts.components_available
                or (state.rules.edition == "2024" and key in profile.slot_users)
            ):
                return Block.PREREQUISITE
    return Maneuver(
        scope=state.scope,
        rules=state.rules,
        revision=state.revision,
        committed_revision=state.revision + 1,
        actor_id=pc.owner_id,
        character_id=key,
        encounter_id=scene.encounter_id,
        round_num=turns.round_num,
        request=request,
        interaction_id=number,
        phase=Phase(action_id=f"combat:{number}", phase_id="resolve"),
        public_result=scene.observable_actor(path),
        path=path,
        budget=turns.movement,
        hp=pc.hp,
        rolls=(),
        costs=(),
        waiting=False,
    )


def opponent(scene, pc, target):
    view = next(v for v in (scene, *scene.others) if v.facts.character_id == pc)
    matches = [s for s in view.facts.subjects if s.target == "partner"]
    if len(matches) == 1 and matches[0].instance_id == target:
        return matches[0]
    return None


def candidates(scene, players, root, progress, window):
    """Exit precedes displacement. Entry and the visible step are separate post-step events."""
    turns, grid = scene.turns, scene.grid
    profile = turns.reactions
    mover = root.character_id
    step = progress.completed
    cell = grid.locate(mover)
    if (root.path and cell != root.path[step]) or turns.movement != root.budget - progress.spent:
        raise Denied()
    if not players[mover].character.hp or not turns.active.visible:
        return
    if window.kind == "disengage" and (root.request.kind != "disengage" or not profile.disengaged):
        raise Denied()
    if window.kind != "release" and profile.duelist(mover).exempt:
        return
    if window.kind in ("exit", "enter") and profile.disengaged:
        return
    board = scene.board()
    for d in profile.duelists:
        pc = d.pc
        actor = players[pc].character
        if d.opponent != mover or pc in turns.reacted or pc in window.passed or not actor.hp or actor.sheet.fails == 3:
            continue
        view = scene.for_player(actor.owner_id, pc)
        target = opponent(view, pc, mover)
        if not target:
            raise Denied()
        origin = grid.locate(pc)
        line = board.line(origin, cell)
        if not view.facts.can_act or not target.eligible or not target.visible or not line.direct:
            continue
        if window.kind == "release":
            held = profile.ready(pc)
            if not held or held.opponent != mover:
                continue
            if held.concentrating:
                # Arc Bolt is a single-target synthetic spell attack with a 30-foot reach.
                if line.feet > 30 or "arc_bolt" not in view.facts.prepared or actor.sheet.beyond:
                    continue
            elif line.feet > d.reach:
                continue
        elif window.kind == "disengage":
            # A specific post-action trigger, independent of crossing reach.
            if not d.guard_disengage or line.feet > min(5, d.reach):
                continue
        elif window.kind == "exit":
            if not line.feet <= d.reach < distance(origin, root.path[step + 1]):
                continue
        elif not d.guard_entry or not line.feet <= d.reach < distance(origin, root.path[step - 1]):
            continue
        yield pc


def public(entry, scene):
    root = entry.root
    progress = entry.progress
    if not root.public_result or not scene.observable_actor(root.path[: progress.completed + 1]):
        return None
    if entry.waiting:
        return "Play is paused for a decision. Check privately with `/avrae-dm action:Check my reaction`."
    if entry.outcome == "ready":
        return "A party member readies a spell." if root.request.kind == "ready_arc" else "A party member stands ready."
    if entry.outcome == "countered":
        return "A party member begins casting. The spell dissipates."
    if entry.outcome == "disengaged":
        text = "A party member disengages."
    else:
        text = "A party member moves." if progress.completed else "A party member starts to move."
    for strike, impact in zip(progress.strikes, entry.impacts, strict=True):
        view = scene.for_player(next(s.owner_id for s in scene.turns.order if s.character_id == strike.pc), strike.pc)
        if not strike.shared or not view.observable_actor():
            return None
        attack = "readied attack" if strike.timing == "release" else "opportunity attack"
        result = "misses" if impact.outcome == "miss" else "hits"
        text += f" The {attack} {result}."
    if entry.outcome == "stopped":
        text += " The movement stops."
    return text


def map_change(entry, scene):
    from ai_dm.party_map import project

    if not isinstance(entry.root, Maneuver) or entry.waiting or not entry.progress.completed:
        return None
    prior = scene.grid.moved(entry.root.character_id, entry.root.path[0])
    current = project(scene)
    return current if current != project(scene.copy(update={"grid": prior})) else None


def summary(entry):
    return {
        "waiting": "Waiting for a decision. Use `/avrae-dm action:Check my reaction` for the outcome.",
        "ready": "Ready until your next turn starts."
        + (" Concentrating on Arc Bolt." if entry.root.request.kind == "ready_arc" else ""),
        "countered": "Arc Bolt was interrupted.",
        "disengaged": "Disengaged for this turn.",
        "moved": "Movement complete.",
        "stopped": "Movement interrupted.",
    }[entry.outcome]
