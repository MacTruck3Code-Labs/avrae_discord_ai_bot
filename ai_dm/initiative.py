"""Synthetic initiative with opt-in versioned reaction rules. Only reviewed local fixtures supply order, grants and timing."""

from typing import Literal

from pydantic import Field, StrictBool, conint, root_validator

from ai_dm.database.models import Cost, DiscordId, Identifier, PlayerState, Record, Rules, Scope
from ai_dm.permissions import Denied
from ai_dm.planning import Block

Round = conint(strict=True, ge=1, le=2**31 - 1)
Feet = conint(strict=True, ge=0, le=1000)


class Seat(Record):
    character_id: Identifier
    owner_id: DiscordId
    initiative: conint(strict=True, ge=-100, le=100)
    speed: Feet
    visible: StrictBool | None = Field(...)
    drills: StrictBool = False


class Timed(Record):
    """Preordered passive expirations. Equal priorities are not an implicit player choice."""

    event_id: Identifier
    character_id: Identifier
    round_num: Round
    boundary: Literal["start", "end"]
    priority: conint(strict=True, ge=0, le=100)
    kind: Literal["marker", "extra_lance"]

    @root_validator(skip_on_failure=True)
    def timing(cls, v):
        if v["kind"] == "extra_lance" and v["boundary"] != "end":
            raise ValueError("Extra action expires on the holder's turn end")
        return v


class Reactions(Record):
    """Opt-in, closed grid profile. The timeout is a campaign decision, never a button lifetime."""

    version: Literal["reactions-v1"]
    auto_decline_seconds: conint(strict=True, ge=1, le=86400) | None = Field(...)
    shielded: tuple[Identifier, ...] = ()


class Turns(Record):
    scope: Scope
    rules: Rules
    encounter_id: Identifier
    order: tuple[Seat, ...]
    round_num: Round
    current: conint(strict=True, ge=0, le=15)
    action: StrictBool
    bonus: StrictBool
    signal_visible: StrictBool = False
    movement: Feet
    reacted: tuple[Identifier, ...]
    events: tuple[Timed, ...]
    reactions: Reactions | None = None

    @property
    def active(self) -> Seat:
        return self.order[self.current]

    @root_validator(skip_on_failure=True)
    def checked(cls, v):
        order, current = v["order"], v["current"]
        ids = [seat.character_id for seat in order]
        if (
            (v["rules"].edition != "2014" and not v["reactions"])
            or (
                v["reactions"]
                and (
                    len(order) > 4
                    or not set(v["reactions"].shielded) <= set(v["reacted"])
                    or len(set(v["reactions"].shielded)) != len(v["reactions"].shielded)
                )
            )
            or not 1 <= len(order) <= 16
            or current >= len(order)
            or any(a.initiative < b.initiative for a, b in zip(order, order[1:]))
            or len(set(ids)) != len(ids)
            or len({s.owner_id for s in order}) != len(order)
            or (v["signal_visible"] and (v["bonus"] or not order[current].drills))
            or v["movement"] > order[current].speed
            or len(set(v["reacted"])) != len(v["reacted"])
            or not set(v["reacted"]) <= set(ids)
        ):
            raise ValueError("Invalid initiative or economy")
        events = v["events"]
        if len(events) > 32 or len({e.event_id.casefold() for e in events}) != len(events):
            raise ValueError("Invalid event roster")
        priorities = set()
        for event in events:
            turn = event.round_num, ids.index(event.character_id), event.boundary == "end"
            key = (*turn, event.priority)
            if key in priorities or turn <= (v["round_num"], current, False):
                raise ValueError("Unresolved simultaneous events or stale expiry")
            priorities.add(key)
        return v

    def member(self, owner_id: int, character_id: str) -> Seat:
        for seat in self.order:
            if (seat.owner_id, seat.character_id) == (owner_id, character_id):
                return seat
        raise Denied()

    def replace(self, **changes) -> "Turns":
        return Turns.parse_obj({**self.dict(), **changes})

    def due(self, seat: Seat, number: int, boundary: str) -> tuple[Timed, ...]:
        matches = (
            e for e in self.events if (e.character_id, e.round_num, e.boundary) == (seat.character_id, number, boundary)
        )
        return tuple(sorted(matches, key=lambda e: e.priority))


def authorize_turn(state: PlayerState, turns: Turns) -> Seat:
    pc = state.character
    if (
        state.pending
        or turns.scope != state.scope
        or turns.rules != state.rules
        or not pc.sheet
        or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules)
    ):
        raise Denied()
    return turns.member(pc.owner_id, pc.character_id)


def spend(state: PlayerState, turns: Turns, kind: str) -> tuple[Turns, Cost] | Block:
    seat = authorize_turn(state, turns)
    pc = state.character
    if not pc.hp or pc.sheet.fails == 3:
        return Block.PREREQUISITE
    if kind == "brace":
        # A voluntary response to the current visible drill signal only. Never a pending interrupt.
        if (
            not seat.drills
            or seat == turns.active
            or not turns.active.drills
            or turns.active.visible is not True
            or not turns.signal_visible
            or seat.character_id in turns.reacted
        ):
            return Block.TIMING
        return turns.replace(reacted=(*turns.reacted, seat.character_id)), Cost(resource_id="reaction", amount=1)
    if seat != turns.active:
        return Block.TIMING
    if kind in ("spark_lance", "fireball"):
        if not turns.action:
            return Block.TIMING
        return turns.replace(action=False), Cost(resource_id="action", amount=1)
    if kind == "extra_lance":
        grants = [e for e in turns.due(seat, turns.round_num, "end") if e.kind == kind]
        if not grants:
            return Block.TIMING
        grant = grants[0]
        return turns.replace(events=tuple(e for e in turns.events if e != grant)), Cost(
            resource_id=grant.event_id, amount=1
        )
    if kind == "signal" and seat.drills and turns.bonus:
        return turns.replace(bonus=False, signal_visible=seat.visible is True), Cost(resource_id="bonus", amount=1)
    if kind == "footwork" and seat.drills and turns.movement >= 10:
        return turns.replace(movement=turns.movement - 10), Cost(resource_id="movement", amount=10)
    return Block.TIMING


def end_turn(
    state: PlayerState, turns: Turns, roster: tuple[PlayerState, ...]
) -> tuple[Turns, tuple[Timed, ...]] | Block:
    from ai_dm.integrations.avrae import advance

    if authorize_turn(state, turns) != turns.active:
        return Block.TIMING
    if any(not player.character.hp or player.character.sheet.fails == 3 for player in roster):
        return Block.EFFECT  # Never skip a required death save.
    ending = turns.due(turns.active, turns.round_num, "end")
    number, index, expired = advance(state, turns, roster)
    incoming = turns.order[index]
    ordered = ending + turns.due(incoming, number, "start")
    if expired != {e.event_id for e in ordered}:
        raise Denied()
    profile = turns.reactions
    if profile:
        profile = profile.copy(update={"shielded": tuple(k for k in profile.shielded if k != incoming.character_id)})
    return (
        turns.replace(
            reactions=profile,
            round_num=number,
            current=index,
            action=True,
            bonus=True,
            signal_visible=False,
            movement=incoming.speed,
            reacted=tuple(key for key in turns.reacted if key != incoming.character_id),
            events=tuple(e for e in turns.events if e not in ordered),
        ),
        ordered,
    )
