"""Bounded, deterministic progression of one approved adventure. No setup, grants or encounter execution."""

from typing import Literal

from pydantic import Field, StrictInt, conint, root_validator

from ai_dm import exploration
from ai_dm.adventure import Check, Feature, Graph
from ai_dm.database.models import (
    AdventureId,
    AdventureStart,
    Cost,
    Entry,
    Identifier,
    Phase,
    PlayerState,
    Record,
    ReleaseDigest,
    Revision,
)
from ai_dm.inventory import Item
from ai_dm.narration import Fact
from ai_dm.permissions import Denied
from ai_dm.rules import CitedDefinition, SceneObject
from ai_dm.spatial import Board

Action = Literal["begin", "look", "open", "cross", "search", "offer", "wait"]
PHRASES = {
    "begin the adventure": "begin",
    "look around": "look",
    "open the door": "open",
    "go through the door": "cross",
    "leave a ration as a peace offering": "offer",
    "wait ten minutes": "wait",
}
OBSERVABLE = {
    "begin": Fact.ARRIVE,
    "open": Fact.OPEN,
    "cross": Fact.CROSS,
    "search": Fact.SEARCH,
    "offer": Fact.OFFER,
    "wait": Fact.WAIT,
}


def parse(text: str) -> Action | None:
    if not text.isascii() or len(text) > 128:
        return None
    return PHRASES.get(text.strip().lower().removeprefix("i ").removesuffix("."))


def local_target(text: str) -> str | None:
    """Offline compatibility only. The whole remainder must equal one approved target."""
    if not text.isascii() or len(text) > 140:
        return None
    phrase = text.strip().casefold().removeprefix("i ").removesuffix(".")
    for prefix in ("search the ", "inspect the "):
        if phrase.startswith(prefix):
            return phrase.removeprefix(prefix) or None
    return None


class Operation(Record):
    """Internal binding for a server-issued room option. Never accepted as a provider payload."""

    action: Literal["open", "cross", "wait", "offer"]
    location: AdventureId
    version: ReleaseDigest


ROOM_OPTIONS = {
    "open": ("Open door", "One minute"),
    "cross": ("Move the party through the door", "One minute"),
    "wait": ("Wait", "Ten minutes"),
    "offer": ("Leave a peace offering", "One ration and one minute"),
}


class Discovery(Record):
    secret: AdventureId
    character: Identifier


class Contact(Record):
    encounter: AdventureId
    creature: AdventureId
    location: AdventureId
    relationship: Literal["neutral", "offering_left"]


class Loot(Record):
    reward: AdventureId
    remaining: conint(strict=True, ge=0, le=100)


class Offering(Record):
    location: AdventureId
    character: Identifier


class World(Record):
    start: AdventureStart
    characters: tuple[Identifier, ...]
    location: AdventureId
    visited: tuple[AdventureId, ...]
    minutes: Revision = 0
    opened: tuple[AdventureId, ...] = ()
    searched: tuple[AdventureId, ...] = ()
    fired: tuple[AdventureId, ...] = ()
    discoveries: tuple[Discovery, ...] = ()
    objectives: tuple[AdventureId, ...] = ()
    encounters: tuple[Contact, ...] = ()
    loot: tuple[Loot, ...] = ()
    deviations: tuple[Offering, ...] = ()

    @root_validator(skip_on_failure=True)
    def scoped(cls, v):
        party = set(v["characters"])
        visited = v["visited"]
        if (
            len(party) != len(v["characters"])
            or len(party) != len(v["start"].party)
            or not visited
            or visited[0] != v["start"].location
            or v["location"] not in visited
            or any(d.character not in party for d in (*v["deviations"], *v["discoveries"]))
            or any(d.location not in visited for d in (*v["deviations"], *v["encounters"]))
        ):
            raise ValueError("Invalid party or room history")
        return v

    def room(self, graph: Graph):
        return next(room for room in graph.locations if room.id == self.location)

    def exits(self, graph: Graph):
        return tuple(edge for edge in graph.edges if edge.source == self.location)

    def observed(self, graph: Graph, character: str) -> tuple[Feature, ...]:
        room = self.room(graph)
        origin = room.spawns[self.characters.index(character)]
        board = Board(room.grid(()), set())
        return tuple(f for f in room.terrain if f.visibility == "party" and board.line(origin, f.cell).direct)

    def describe(self, graph: Graph, character: str, *, fired: tuple[str, ...] | None = None) -> str:
        """Bound disclosure to current party terrain and this character's earned secrets."""
        room = self.room(graph)
        spawn = room.spawns[self.characters.index(character)]
        duration = "1 minute" if self.minutes == 1 else f"{self.minutes} minutes"
        lines = [f"Room {room.id} · {duration} elapsed · your position {spawn}."]
        exits = self.exits(graph)
        if len(exits) == 1:
            lines.append("The door is open." if exits[0].id in self.opened else "The door is closed.")
        earned = {d.secret for d in self.discoveries if d.character == character}
        if fired is None and earned:
            lines.append("Your discoveries so far")
        lines.extend(
            secret.text
            for secret in graph.secrets
            if secret.id in earned and (fired is None or secret.trigger in fired)
        )
        lines.extend(f"{t.label} ({t.kind}, {t.cell})" for t in self.observed(graph, character))
        text = "\n".join(lines)
        if len(text) > 1750:
            return text[:1750].rsplit("\n", 1)[0] + "\nAdditional details omitted."
        return text


class Attempt(Entry):
    start: AdventureStart
    action: Action
    check: Check | None = Field(...)
    modifier: StrictInt | None = Field(...)
    original: Item | None = Field(...)
    definition: CitedDefinition | None = None
    subject: SceneObject | None = None


class WorldEntry(Attempt):
    location: AdventureId
    minutes: Revision
    fired: tuple[AdventureId, ...]
    world_digest: ReleaseDigest
    faces: tuple[StrictInt, ...] = ()

    @root_validator(skip_on_failure=True)
    def evidence(cls, v):
        check, rolls, costs = v["check"], v["rolls"], v["costs"]
        if (
            v["waiting"]
            or v["action"] not in OBSERVABLE
            or v["phase"] != Phase(action_id=f"world:{v['interaction_id']}", phase_id="resolve")
            or v["committed_revision"] != v["revision"] + 1
            or v["scope"] != v["start"].scope
            or v["rules"].edition != v["start"].edition
            or v["actor_id"] not in v["start"].party
            or bool(check) != (v["action"] == "search")
            or bool(check) != (v["modifier"] is not None)
            or len(rolls) != int(bool(check))
            or (check and (rolls[0].roll_id != check.skill or not 1 <= rolls[0].total - v["modifier"] <= 20))
        ):
            raise ValueError("Invalid world checkpoint")
        definition, subject = v["definition"], v["subject"]
        if check:
            if (
                not definition
                or not subject
                or definition.rules != v["rules"]
                or definition.instance_id != subject.instance_id
                or definition.target != subject.target
                or definition.visibility != "player"
                or definition.timing != "free"
                or definition.resolution.kind != "check"
                or definition.resolution.skill != check.skill
                or definition.resolution.dc.value != check.dc
                or definition.resolution.dc.record_id != check.id
                or check.location != v["location"]
                or v["faces"] != (rolls[0].total - v["modifier"],)
            ):
                raise ValueError("Unbound check")
        elif definition or subject or v["faces"]:
            raise ValueError("Unexpected check")
        item = v["original"]
        if bool(item) != (v["action"] == "offer") or len(costs) != int(bool(item)):
            raise ValueError("Unexpected world cost")
        if item and (
            item.scope != v["scope"]
            or item.rules != v["rules"]
            or item.character_id != v["character_id"]
            or item.owner_id != v["actor_id"]
            or item.offered
            or item.kind != "consumable"
            or item.definition_id != "ration"
            or costs[0].resource_id != item.instance_id
            or costs[0].amount != 1
        ):
            raise ValueError("Invalid offering")
        return v

    def summary(self, graph: Graph, world: World) -> str:
        message = OBSERVABLE[self.action].value
        if self.check:
            total = self.rolls[0].total
            outcome = "Success." if total >= self.check.dc else "Failure."
            message = f"{self.check.skill.capitalize()} {total}. {outcome}"
        if self.original:
            message = "You leave one ration as a peace offering."
        return message + "\n" + world.describe(graph, self.character_id, fired=self.fired)


def prepare(
    state: PlayerState,
    graph: Graph,
    world: World,
    action: Action,
    interaction_id: int,
    *,
    inspection: exploration.Attempt | None = None,
    check: Check | None = None,
    ration: Item | None = None,
) -> Attempt | str:
    """Resolve unambiguous local targets and immutable DC before reserving dice."""
    pc = state.character

    if action == "look":
        return world.describe(graph, pc.character_id)
    if action in ("open", "cross"):
        exits = world.exits(graph)
        if len(exits) != 1:
            return "I need a single route from here."
        door = exits[0]
        if action == "open" and door.id in world.opened:
            return "The door is already open."
        if action == "cross":
            if door.id not in world.opened:
                return "The door is closed."
            destination = next(room for room in graph.locations if room.id == door.destination)
            if len(destination.spawns) < len(world.characters):
                raise Denied()
    if action == "offer" and any(d.location == world.location for d in world.deviations):
        return "A peace offering has already been left here."
    if action == "offer":
        if not ration or ration.rules != state.rules or ration.character_id != pc.character_id:
            raise Denied()
    else:
        ration = None
    if action == "search" and (
        not inspection
        or not check
        or inspection.costs
        or inspection.effects
        or inspection.scene_id != world.location
        or check.location != world.location
        or check.id in world.searched
        or check not in graph.checks
        or inspection.definition.resolution.kind != "check"
        or inspection.definition.resolution.skill != check.skill
        or inspection.definition.resolution.dc.value != check.dc
        or inspection.definition.resolution.dc.record_id != check.id
    ):
        raise Denied()
    return Attempt(
        scope=state.scope,
        rules=state.rules,
        revision=state.revision,
        committed_revision=state.revision + 1,
        actor_id=pc.owner_id,
        character_id=pc.character_id,
        interaction_id=interaction_id,
        phase=Phase(action_id=f"world:{interaction_id}", phase_id="resolve"),
        waiting=False,
        hp=pc.hp,
        rolls=(),
        costs=(Cost(resource_id=ration.instance_id, amount=1),) if ration else (),
        start=world.start,
        action=action,
        check=check,
        modifier=inspection.modifier if inspection else None,
        subject=inspection.subject if inspection else None,
        definition=inspection.definition if inspection else None,
        original=ration,
    )


def advance(graph: Graph, world: World, attempt: Attempt) -> World:
    """One room action per transaction. No arrival, success or clock event ever re-arms."""
    action, character = attempt.action, attempt.character_id
    location = world.location
    changes = {}
    minutes = world.minutes + (0 if action == "begin" else 10 if action == "wait" else 1)
    if action == "open":
        changes["opened"] = world.opened + (world.exits(graph)[0].id,)
    elif action == "cross":
        location = world.exits(graph)[0].destination
        if location not in world.visited:
            changes["visited"] = world.visited + (location,)
    elif action == "offer":
        changes["deviations"] = world.deviations + (Offering(location=location, character=character),)
    success = attempt.check and attempt.rolls[0].total >= attempt.check.dc
    if success:
        changes["searched"] = world.searched + (attempt.check.id,)
    fired = [
        t
        for t in graph.triggers
        if t.location == location
        and t.id not in world.fired
        and (
            (t.event == "enter" and action in ("begin", "cross"))
            or (t.event == "success" and success and t.check == attempt.check.id)
            or (t.event == "elapsed" and minutes >= t.minute)
        )
    ]
    ids = tuple(t.id for t in fired)
    contacts = list(world.encounters)
    for encounter in graph.encounters:
        if encounter.trigger in ids:
            contacts.append(
                Contact(encounter=encounter.id, creature=encounter.creature, location=location, relationship="neutral")
            )
    if action == "offer":
        contacts = [c.copy(update={"relationship": "offering_left"}) if c.location == location else c for c in contacts]
    return World(**{
        **world.dict(),
        **changes,
        "location": location,
        "minutes": minutes,
        "fired": world.fired + ids,
        "objectives": tuple(dict.fromkeys((*world.objectives, *(t.objective for t in fired)))),
        "encounters": contacts,
        "discoveries": world.discoveries
        + tuple(Discovery(secret=s.id, character=character) for s in graph.secrets if s.trigger in ids),
        "loot": world.loot + tuple(Loot(reward=r.id, remaining=r.quantity) for r in graph.rewards if r.trigger in ids),
    })
