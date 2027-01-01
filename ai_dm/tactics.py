"""Pinned, synthetic sparring rules. No text, proposed modifiers or invented positions."""

from typing import Literal

from pydantic import StrictBool

from ai_dm import effects
from ai_dm.database.models import Entry, Identifier, Phase, Quantity, Record
from ai_dm.initiative import Effects, Event, Feet, Patrol, Round, Tactics, authorize_turn, spend
from ai_dm.intent import EndTurn, Move, Stance
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.spatial import Cell, Line, distance


class Maneuver(Entry):
    encounter_id: Identifier
    round_num: Round
    request: Move | Stance | EndTurn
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


class DirectedStrike(Strike):
    timing: Literal["exit", "enter", "release", "disengage", "attack"]
    target: Identifier


class Progress(Record):
    completed: Quantity = 0
    spent: Feet = 0
    strikes: tuple[DirectedStrike | Strike, ...] = ()


class Activation(Record):
    npc: Identifier
    path: tuple[Cell, ...] = ()
    spent: Feet = 0
    attacked: StrictBool = False
    move_index: Quantity = 0


class PatrolProgress(Progress):
    activations: tuple[Activation, ...]
    expired: tuple[Event, ...] = ()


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
    # Ending a turn remains the owner's decision, even at zero HP.
    ending = isinstance(request, EndTurn)
    if not (ending and isinstance(profile, Effects)) and (
        not pc.hp or pc.sheet.fails == 3 or turns.has(key, "incapacitated") or (not facts.can_act and not ending)
    ):
        return Block.PREREQUISITE
    if scene.blocked() or any(t.defenses() is None for t in scene.targets):
        return Block.INTERRUPT
    duelist = profile.duelist(key)
    path = ()
    if isinstance(request, EndTurn):
        if not isinstance(profile, Patrol):
            return Block.TIMING
    elif isinstance(request, Move):
        route = board.route(key, request, turns.movement)
        if isinstance(route, Block):
            return route
        if route.triggers and not (isinstance(profile, Patrol) or duelist.exempt or profile.disengaged):
            return Block.INTERRUPT  # No NPC policy. Never silently pass an unsupported window.
        path = route.cells
    else:
        if isinstance(spend(state, turns, request.kind), Block) or profile.ready(key):
            return Block.TIMING
        if request.kind != "disengage":
            partner = opponent(scene, key, duelist.opponent)
            if not partner or not partner.eligible or not partner.visible or not visible_opponent(scene, key, partner):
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
    if any(t.instance_id == target for t in scene.targets):
        named = next((s for s in view.facts.subjects if s.target == "npc" and s.instance_id == target), None)
        if named:
            return named
        kind = "goblin"
    else:
        kind = "partner"
    matches = [s for s in view.facts.subjects if s.target == kind]
    if len(matches) == 1 and matches[0].instance_id == target:
        return matches[0]
    return None


def visible_opponent(scene, pc, subject):
    if subject.target in ("goblin", "npc"):
        grid = scene.grid
        return any(t.instance_id == subject.instance_id and t.hp and t.eligible for t in scene.targets) and (
            scene.board().line(grid.locate(pc), grid.locate(subject.instance_id)).sight
        )
    return any(s.visible and s.character_id == subject.instance_id for s in scene.turns.order)


def candidates(scene, players, root, progress, window):
    """Exit precedes displacement. Entry and the visible step are separate post-step events."""
    turns, grid = scene.turns, scene.grid
    profile = turns.reactions
    mover = window.caster
    cell = grid.locate(mover)
    if isinstance(root.request, EndTurn):
        activation = progress.activations[-1]
        path, step = activation.path, int(bool(activation.spent))
        if activation.npc != mover or cell != path[step]:
            raise Denied()
        if not any(t.instance_id == mover and t.hp and t.eligible for t in scene.targets):
            return
    else:
        path, step = root.path, progress.completed
        if (
            mover != root.character_id
            or (path and cell != path[step])
            or turns.movement != root.budget - progress.spent
        ):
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
        if turns.has(pc, "incapacitated"):
            continue
        if d.opponent != mover or pc in turns.reacted or pc in window.passed or not actor.hp or actor.sheet.fails == 3:
            continue
        view = scene.for_player(actor.owner_id, pc)
        target = opponent(view, pc, mover)
        if target is None or target.visible is None:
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
            if not line.feet <= d.reach < distance(origin, path[step + 1]):
                continue
        elif not d.guard_entry or not line.feet <= d.reach < distance(origin, path[step - 1]):
            continue
        yield pc


def shared(scene, key, path=()):
    for seat in scene.turns.order:
        if seat.character_id == key:
            return scene.for_player(seat.owner_id, key).observable_actor(path)
    matches = [s for s in scene.facts.subjects if s.instance_id == key and s.target == "goblin"]
    if len(matches) != 1 or not scene.shared_target(matches[0]):
        return False
    return all(
        scene.board().line(scene.grid.locate(seat.character_id), cell).sight
        for seat in scene.turns.order
        for cell in path
    )


def public(entry, scene):
    root = entry.root
    progress = entry.progress
    if not root.public_result or not scene.observable_actor(root.path[: progress.completed + 1]):
        return None
    patrol = isinstance(progress, PatrolProgress)
    if patrol:
        for turn in progress.activations:
            if turn.spent and not shared(scene, turn.npc, turn.path):
                return None
        if entry.waiting and entry.stack[-1].caster not in {s.character_id for s in scene.turns.order}:
            if not shared(scene, entry.stack[-1].caster):
                return None
    for strike in progress.strikes:
        if not strike.shared or not shared(scene, strike.pc):
            return None
        if isinstance(strike, DirectedStrike) and not shared(scene, strike.target):
            return None
    if entry.waiting:
        return "Play is paused for a decision. Check privately with `/avrae-dm action:Check my reaction`."
    if entry.outcome == "ready":
        return "A party member readies a spell." if root.request.kind == "ready_arc" else "A party member stands ready."
    if entry.outcome == "countered":
        return "A party member begins casting. The spell dissipates."
    if patrol:
        text = "A party member ends their turn." if entry.outcome == "ended" else "Turn progression stops."
    elif entry.outcome == "disengaged":
        text = "A party member disengages."
    else:
        text = "A party member moves." if progress.completed else "A party member starts to move."
    # The journal already pins ordered expiries, PC changes and strike outcomes.
    # Match by source only for pulses. Event IDs may also be weapon names.
    ending = {e.event_id for e in progress.expired if e.boundary == "end"} if patrol else set()
    outgoing, incoming, damage = [], [], []
    for change in entry.changes:
        if change.kind in ("force", "piercing"):
            damage.append(change)
        elif change.kind != "death" and change.source in ending:
            outgoing.append(change)
        else:
            incoming.append(change)
    text += effects.observable(outgoing, scene)
    events = []
    pcs = {seat.character_id for seat in scene.turns.order}
    hits = iter(damage)
    for strike, impact in zip(progress.strikes, entry.impacts, strict=True):
        attack = {"release": "readied attack", "attack": "attack"}.get(strike.timing, "opportunity attack")
        result = "misses" if impact.outcome == "miss" else "hits"
        actor = "A goblin's" if any(t.instance_id == strike.pc for t in scene.targets) else "The"
        event = f" {actor} {attack} {result}."
        if isinstance(scene.turns.reactions, Effects) and impact.instance_id in pcs and impact.outcome != "miss":
            change = next(hits, None)
            if not change or change.pc != impact.instance_id:
                raise Denied()
            event += effects.observable((change,), scene)
        events.append(event)
    if next(hits, None):
        raise Denied()
    if patrol:
        for turn in reversed(progress.activations):
            if turn.spent:
                events.insert(turn.move_index, " A goblin moves.")
    text += "".join(events) + effects.observable(incoming, scene)
    if entry.outcome == "stopped" and not patrol:
        text += " The movement stops."
    return text


def map_change(entry, scene):
    from ai_dm.party_map import project

    if not isinstance(entry.root, Maneuver) or entry.waiting:
        return None
    if isinstance(entry.progress, PatrolProgress):
        prior = scene.grid
        for turn in reversed(entry.progress.activations):
            if turn.spent:
                prior = prior.moved(turn.npc, turn.path[0])
    elif entry.progress.completed:
        prior = scene.grid.moved(entry.root.character_id, entry.root.path[0])
    else:
        return None
    current = project(scene)
    return current if current != project(scene.copy(update={"grid": prior})) else None


def summary(entry):
    if isinstance(entry.progress, PatrolProgress):
        if entry.outcome == "ended":
            return f"You ended your turn in round {entry.root.round_num}."
        if entry.outcome == "stopped":
            return "Turn progression stopped."
    return {
        "waiting": "Waiting for a decision. Use `/avrae-dm action:Check my reaction` for the outcome.",
        "ready": "Ready until your next turn starts."
        + (" Concentrating on Arc Bolt." if entry.root.request.kind == "ready_arc" else ""),
        "countered": "Arc Bolt was interrupted.",
        "disengaged": "Disengaged for this turn.",
        "moved": "Movement complete.",
        "stopped": "Movement interrupted.",
    }[entry.outcome]
