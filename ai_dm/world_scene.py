"""Ephemeral player projection of a verified save. No scene rows or second discovery ledger."""

from hashlib import sha256

from ai_dm import campaign_context, exploration, world
from ai_dm.adventure import Check, Graph
from ai_dm.database.models import PlayerState
from ai_dm.permissions import Denied
from ai_dm.planning import ExploreInstance
from ai_dm.rules import Catalog, CitedDefinition, EditionSource, Manifest, SceneObject
from ai_dm.spatial import distance


class RoomScene(exploration.Scene):
    """Server-only review pin. The visit requires independently verified presence in the saved party."""

    visit: campaign_context.Visit
    bindings: tuple[tuple[str, Check], ...]
    options: tuple[world.Attempt, ...] = ()

    def local(self, target: str) -> ExploreInstance | None:
        matches = [key for key, check in self.bindings if check.target.casefold() == target]
        return ExploreInstance(instance_id=matches[0]) if len(matches) == 1 else None

    def bound(self, instance: str) -> Check:
        for key, check in self.bindings:
            if key == instance:
                return check
        raise Denied()


def _matches(target: str, label: str) -> bool:
    # v1 has a short target label, not a cell reference. Require a unique whole phrase in the room.
    return f" {target.casefold()} " in f" {label.casefold()} "


def _definition(state, start, check, instance, room):
    # One logical page per JSON original. No private check, location, trigger or job identifiers in citations.
    version = sha256(f"{start.version}:{room.id}".encode()).hexdigest()
    return CitedDefinition(
        rules=state.rules,
        definition_id=f"inspection:{instance}",
        version=version,
        source_id="adventure",
        locator=instance,
        layer="specific",
        target="object",
        instance_id=instance,
        max_distance=max(room.width, room.height) * 5,
        timing="free",
        interrupts=(),
        resolution=dict(
            kind="check", skill=check.skill, dc=dict(value=check.dc, origin="authored", record_id=check.id)
        ),
        title=check.skill.capitalize(),
        page=1,
        source_revision=version,
        visibility="player",
        audit=None,
    )


def project(state: PlayerState, graph: Graph, current: world.World, books: Manifest) -> RoomScene:
    """Combine the independently verified book catalog with only applicable, visible authored checks."""
    pc, start = state.character, current.start
    if (
        (books.scope, books.rules) != (state.scope, state.rules)
        or start.scope != state.scope
        or graph.edition != state.rules.edition
        or start.edition != graph.edition
        or pc.owner_id not in start.party
        or current.characters[start.party.index(pc.owner_id)] != pc.character_id
    ):
        raise Denied()
    room = current.room(graph)
    origin = room.spawns[current.characters.index(pc.character_id)]
    observed = current.observed(graph, pc.character_id)
    targets = {}
    for check in graph.checks:
        if check.location == room.id:
            # Resolve against the entire approved room before filtering. A hidden namesake makes
            # the author's intent ambiguous and must never transfer its check to a visible feature.
            matches = [f for f in room.terrain if _matches(check.target, f.label)]
            if len(matches) == 1 and matches[0].visibility == "party":
                targets.setdefault(matches[0].cell, []).append(check)
    subjects, bindings, rows, clues = [], [], [], []
    earned = {d.secret for d in current.discoveries if d.character == pc.character_id}
    for feature in observed:
        key = f"cell:{feature.cell[0]}:{feature.cell[1]}"
        candidates = targets.get(feature.cell, ())
        check = candidates[0] if len(candidates) == 1 else None
        subjects.append(
            SceneObject(
                target="object",
                label=feature.label,
                instance_id=key,
                distance=distance(origin, feature.cell),
                eligible=bool(check and check.id not in current.searched),
                visible=True,
                discretionary_allowed=False,
            )
        )
        if not check:
            continue
        bindings.append((key, check))
        row = _definition(state, start, check, key, room)
        rows.append(row)
        triggers = {t.id for t in graph.triggers if t.check == check.id and t.id in current.fired}
        for secret in graph.secrets:
            if secret.id in earned and secret.trigger in triggers:
                clues.append(
                    exploration.Clue(
                        clue_id=secret.id,
                        instance_id=key,
                        definition_id=row.definition_id,
                        visibility="owner",
                        text=secret.text,
                    )
                )
    catalog = books
    if rows:
        source = EditionSource(
            rules=state.rules,
            source_id="adventure",
            origin="synthetic",
            revision=rows[0].source_revision,
            compatible_with=graph.edition,
            excluded=False,
            locators=tuple(r.locator for r in rows),
        )
        catalog = Catalog(
            scope=state.scope,
            host=start.owner_id,
            rules=state.rules,
            sources=(*books.sources, source),
            definitions=(*books.definitions, *rows),
        )
    doors = current.exits(graph)
    visit = campaign_context.Visit(
        pin=campaign_context.Pin(
            scope=state.scope,
            owner_id=pc.owner_id,
            character_id=pc.character_id,
            rules=state.rules,
            revision=state.revision,
            source="scene",
            scene_id=room.id,
            adventure_version=start.version,
            audience="owner",
        ),
        location=room.id,
        observed=observed,
        elapsed_minutes=current.minutes,
        door_open=doors[0].id in current.opened if len(doors) == 1 else None,
    )
    # History is a bounded view of already earned, current subject clues. The save retains all discoveries.
    return RoomScene(
        scene_id=room.id,
        visit=visit,
        bindings=bindings,
        public_result=False,
        facts=dict(
            manifest=catalog,
            owner_id=pc.owner_id,
            character_id=pc.character_id,
            subjects=subjects,
            can_act=bool(pc.hp and pc.sheet and pc.sheet.fails != 3),
            turn="outside_combat",
            action_available=False,
            interrupts=(),
        ),
        effects=(),
        clues=clues[:8],
        discovered=tuple(c.clue_id for c in clues[:8]),
    )
