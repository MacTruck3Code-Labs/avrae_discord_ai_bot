"""Read-only, single-exchange player tools. Only wire payloads leave this boundary."""

from dataclasses import dataclass
from secrets import token_hex
from typing import Protocol

from ai_dm import campaign_context, combat, exploration, gameplay_payloads as wire, mechanics
from ai_dm.automation import Burst, Conduit
from ai_dm.campaign_context import Scene, player_references, visible
from ai_dm.catalog import Lookup
from ai_dm.database.automation import payment_for
from ai_dm.database.models import PlayerState, Rules, Scope
from ai_dm.integrations.tool_calls import ToolCall, ToolDefinition, ToolResult, validate
from ai_dm.intent import AimedAction, AimedInvocation, Move
from ai_dm.inventory import Item
from ai_dm import world, world_scene
from ai_dm.party_map import KEY, Snapshot
from ai_dm.permissions import Actor, Authority, Denied, Grant, authorize
from ai_dm.planning import Block, ExploreInstance
from ai_dm.rules import Catalog, NoRoll, SceneNPC, SceneObject, Subject, select


class Reader(Protocol):
    authority: Authority

    async def read_context(self, actor: Actor, expected: Grant, interaction_id: int) -> campaign_context.Snapshot:
        """Read the linked PC and its scoped view in an idle campaign."""

    async def read_participants(
        self, actor: Actor, expected: Grant, interaction_id: int, scene: combat.Encounter
    ) -> mechanics.Participants:
        """Read active seat evidence for movement or reaction preflight. Never sent to the provider."""

    async def owned_items(self, actor: Actor, expected: Grant) -> tuple[Item, ...]:
        """Read only validated possessions of the linked PC."""

    async def map_snapshot(self, actor: Actor, grant: Grant) -> Snapshot | None:
        """Return only the verified party projection."""


@dataclass(frozen=True)
class Candidate:
    """Server-only preflight evidence. Not a checkpoint or permission to execute."""

    grant: Grant
    scope: Scope
    interaction_id: int
    rules: Rules
    subject_id: str
    definition_id: str | None
    request: mechanics.Request
    option: wire.Option
    ambiguous: bool
    review: mechanics.Review


def _content(scene: Scene | None):
    """An active recipe alone has no player disclosure policy. Require the player citation too."""
    if not isinstance(scene, combat.Encounter) or not scene.automation:
        return
    catalog = scene.facts.manifest
    if not isinstance(catalog, Catalog):
        return
    allowed = {(s.target, s.instance_id) for s in visible(scene)}
    for recipe in scene.automation.enabled:
        if isinstance(recipe.effect, (Burst, Conduit)):
            row = scene.automation.bound_definition(recipe, catalog)
            if catalog.available(row) and (row.target, row.instance_id) in allowed:
                yield recipe, row


def _combat_requests(scene, subject, participants):
    target = dict(target=subject.target, instance_id=subject.instance_id)
    if subject.target != "partner":
        yield "cast", "Fireball", AimedAction(kind="fireball", **target), None
    yield "attack", "Spark Lance", AimedAction(kind="spark_lance", **target), None
    for recipe, row in _content(scene):
        if row.instance_id != subject.instance_id or row.target != subject.target:
            continue
        if isinstance(recipe.effect, Burst):
            yield "cast", row.title, AimedInvocation(kind="import_spell", key=recipe.key, **target), None
        elif payment := payment_for(recipe, participants.gear):
            yield "item", row.title, AimedInvocation(kind="import_item", key=recipe.key, **target), payment


def _preflight(state: PlayerState, scene: Scene, subject, number: int, participants: mechanics.Participants):
    if isinstance(scene, exploration.Scene):
        request = ExploreInstance(instance_id=subject.instance_id)
        attempt = exploration.prepare_instance(state, scene, request, number)
        if isinstance(attempt, Block):
            return
        result = attempt.definition.resolution
        if isinstance(result, NoRoll) and result.kind == "impossible":
            return
        yield "explore", "Explore", request, mechanics.Review(state, scene, attempt, participants)
    elif isinstance(subject, (Subject, SceneNPC)):
        for kind, label, request, payment in _combat_requests(scene, subject, participants):
            if participants.roster:
                attempt = mechanics.prepare_interrupt(state, scene, request, number, participants.roster)
            else:
                attempt = combat.prepare(state, scene, request, number)
            if not isinstance(attempt, Block) and attempt.subject == subject:
                yield kind, label, request, mechanics.Review(state, scene, attempt, participants, payment)


class GameplayTools:
    """Bind once to an authenticated interaction. Never share references or transcripts between players."""

    @classmethod
    async def bind(cls, reader: Reader, actor: Actor, expected: Grant, interaction_id: int) -> "GameplayTools":
        grant = await authorize(reader.authority, actor, "dm")
        if grant != expected or type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        snapshot = await reader.read_context(actor, grant, interaction_id)
        state, scene = snapshot.state, snapshot.scene
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        pc = state.character
        if (
            state.scope != scope
            or state.revision != grant.revision
            or state.pending
            or pc.owner_id != actor.user_id
            or pc.character_id != grant.character_id
            or not pc.sheet
            or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules)
            or (
                scene
                and (
                    scene.facts.owner_id != pc.owner_id
                    or scene.facts.character_id != pc.character_id
                    or scene.facts.manifest.rules != state.rules
                    or scene.facts.manifest.scope != scope
                )
            )
        ):
            raise Denied()
        if await authorize(reader.authority, actor, "dm") != grant:
            raise Denied()
        return cls(reader, grant, interaction_id, snapshot)

    def __init__(self, reader: Reader, grant: Grant, interaction_id: int, snapshot: campaign_context.Snapshot):
        self._reader = reader
        self._grant = grant
        self._interaction = interaction_id
        self._snapshot = snapshot
        self._state = snapshot.state
        self._scene = snapshot.scene
        self._location: str | None = None
        self._subjects: dict[str, wire.Subject] = {}
        self._chart: Snapshot | None = None
        self._participants: mechanics.Participants | None = None
        self._refs: dict[tuple, str] = {}
        self._issued: dict[str, Candidate] = {}
        self.tools = (
            ToolDefinition("character", "Read your linked character's health and armor.", wire.Empty, wire.Character),
            ToolDefinition("inventory", "List your owned items and quantities.", wire.Page, wire.Inventory),
            ToolDefinition("spellbook", "Read your slots and documented spells.", wire.Page, wire.Spellbook),
            ToolDefinition("location", "List visible subjects here.", wire.Page, wire.Location),
            ToolDefinition(
                "context",
                "Use location_ref and subject_ref from location for earned clues and an exploration citation.",
                wire.Focus,
                wire.Context,
            ),
            ToolDefinition("terrain", "Read shared terrain at a location_ref from location.", wire.Area, wire.Features),
            ToolDefinition(
                "adventure",
                "Read visible adventure features and progress at a location_ref from location.",
                wire.Area,
                wire.Features,
            ),
            ToolDefinition(
                "memory",
                "Read a permitted personal recollection at a location_ref from location.",
                wire.Here,
                wire.Memory,
            ),
            ToolDefinition("combat", "Read your turn and remaining budgets.", wire.Empty, wire.Combat),
            ToolDefinition("positions", "Read shared map positions in five-foot cells.", wire.Empty, wire.Positions),
            ToolDefinition("rules", "Find player citations by exact ID or title words.", wire.Search, wire.Rules),
            ToolDefinition("content", "List active player spell and item references.", wire.Page, wire.Content),
            ToolDefinition("history", "Read discoveries you earned here as data.", wire.Empty, wire.History),
            ToolDefinition(
                "legal_actions",
                "Use group world for room actions, movement for charted routes. Propose only an issued action_ref.",
                wire.Actions,
                wire.LegalActions,
            ),
        )

    def _ref(self, *key) -> str:
        if key not in self._refs:
            self._refs[key] = token_hex(12)
        return self._refs[key]

    async def ensure_current(self):
        actor = self._grant.actor
        if self._chart is not None and await self._reader.map_snapshot(actor, self._grant) != self._chart:
            raise Denied()
        if self._participants is not None and self._participants != await self._reader.read_participants(
            actor, self._grant, self._interaction, self._scene
        ):
            raise Denied()
        snapshot = await self._reader.read_context(actor, self._grant, self._interaction)
        if snapshot != self._snapshot or await authorize(self._reader.authority, actor, "dm") != self._grant:
            raise Denied()

    def _page(self, entries, offset=0):
        end = offset + 8
        return dict(entries=entries[offset:end], next_offset=end if len(entries) > end else None)

    async def lookup(self, call: ToolCall) -> ToolResult:
        definition = next((tool for tool in self.tools if tool.name == call.name), None)
        if not definition or type(call.arguments) is not definition.arguments:
            raise Denied()
        args = validate(definition.arguments, call.arguments.dict())
        await self.ensure_current()
        data = await self._read(call.name, args)
        result = definition.result(
            revision=self._state.revision,
            edition=self._state.rules.edition,
            release_ref=self._ref("release", self._state.rules),
            **data,
        )
        return ToolResult(call, result)

    async def _read(self, name, args):
        scene, pc = self._scene, self._state.character
        sheet = pc.sheet
        if name == "character":
            return dict(name=sheet.name, hp=pc.hp, max_hp=sheet.max_hp, temp_hp=sheet.temp_hp, ac=sheet.ac)
        if name == "inventory":
            return await self._inventory(args.offset)
        if name == "spellbook":
            return self._spells(args.offset)
        if name == "combat":
            if not isinstance(scene, combat.Encounter):
                return dict(status="unavailable")
            turns = scene.turns
            if not turns:
                if scene.facts.turn not in ("own", "other"):
                    return dict(status="unavailable")
                own = scene.facts.turn == "own"
                return dict(own_turn=own, action_remaining=scene.facts.action_available if own else None)
            own = turns.active == turns.member(pc.owner_id, pc.character_id)
            return dict(
                own_turn=own,
                round_number=turns.round_num,
                action_remaining=turns.action if own else None,
                bonus_remaining=turns.bonus if own else None,
                movement_ft=turns.movement if own else None,
            )
        if name == "location":
            if not scene:
                return dict(status="unavailable", source="none", location_ref=None, entries=())
            fighting = isinstance(scene, combat.Encounter)
            page = self._page(visible(scene), args.offset)
            page["entries"] = [
                wire.Subject(ref=self._ref("subject", s.instance_id), label=s.label, distance_ft=s.distance)
                for s in page["entries"]
            ]
            self._location = self._ref("location", scene.encounter_id if fighting else scene.scene_id)
            self._subjects.update((entry.ref, entry) for entry in page["entries"])
            return dict(source="encounter" if fighting else "scene", location_ref=self._location, **page)
        if isinstance(args, wire.Here):
            if not scene or not self._location or args.location_ref != self._location:
                raise Denied()
            if name == "context":
                return self._context(args.subject_ref)
            if name == "memory":
                memory = self._snapshot.memory
                return dict(
                    location_ref=self._location,
                    status="ok" if memory else "unavailable",
                    version_ref=self._ref("memory", memory.version) if memory else None,
                    text=memory.text if memory else None,
                )
            return await self._features(name, args.offset)
        if name == "positions":
            return await self._positions()
        if name == "history" and isinstance(scene, exploration.Scene):
            return dict(entries=self._discoveries())
        if name == "rules" and scene and isinstance(scene.facts.manifest, Catalog):
            citations = player_references(scene, Lookup(mode=args.mode, query=args.query))
            entries = [wire.Citation(**row.dict(include=set(wire.Citation.__fields__))) for row in citations]
            return self._page(entries, args.offset)
        if name == "content" and isinstance(scene, combat.Encounter) and isinstance(scene.facts.manifest, Catalog):
            entries = [
                wire.ContentEntry(
                    ref=self._ref("definition", row.definition_id),
                    kind="spell" if isinstance(recipe.effect, Burst) else "item",
                    title=row.title,
                    definition_id=row.definition_id,
                    page=row.page,
                )
                for recipe, row in _content(scene)
            ]
            if entries:
                return self._page(entries, args.offset)
        if name == "legal_actions" and scene:
            subjects = visible(scene)
            if (
                isinstance(scene, combat.Encounter)
                and scene.turns
                and (scene.turns.reactions or args.group == "movement")
            ):
                if scene.turns.active.character_id != pc.character_id:
                    return dict(entries=())
                if self._participants is None:
                    self._participants = await self._reader.read_participants(
                        self._grant.actor, self._grant, self._interaction, scene
                    )
                    await self.ensure_current()
            if args.group == "world":
                choices = self._room_options()
                page = self._page(list(choices), args.offset)
            elif args.group == "movement":
                if not await self._map():
                    return dict(status="unavailable", entries=())
                choices = self._moves()
                page = self._page(list(choices), args.offset)
            elif isinstance(scene, exploration.Scene):
                # One possible exploration action per subject. Bound preflight work
                # to the same visible page as location, including ineligible rows.
                page = self._page(subjects, args.offset)
                choices = self._options(page["entries"])
                page["entries"] = tuple(choices)
            else:
                choices = self._options(subjects)
                page = self._page(list(choices), args.offset)
            for option in page["entries"]:
                self._issued[option.action_ref] = choices[option]
            return page
        return dict(status="unavailable", entries=())

    async def _inventory(self, offset):
        items = await self._reader.owned_items(self._grant.actor, self._grant)
        await self.ensure_current()
        if any(
            item.scope != self._state.scope
            or item.character_id != self._grant.character_id
            or item.owner_id != self._grant.actor.user_id
            or item.offered
            or item.rules.edition != self._state.rules.edition
            for item in items
        ):
            raise Denied()
        page = self._page(sorted(items, key=lambda i: i.instance_id), offset)
        gear = [(recipe, row) for recipe, row in _content(self._scene) if isinstance(recipe.effect, Conduit)]
        page["entries"] = [
            wire.Item(
                content_ref=next(
                    (
                        self._ref("definition", row.definition_id)
                        for recipe, row in gear
                        if self._scene.automation.matches(recipe, item)
                    ),
                    None,
                ),
                ref=self._ref("item", item.instance_id),
                kind=item.kind,
                quantity=item.quantity,
                equipped=item.equipped,
                charges=item.charges,
                release_ref=self._ref("release", item.rules),
            )
            for item in page["entries"]
        ]
        return page

    def _discoveries(self, subject_id: str | None = None):
        scene = self._scene
        if not isinstance(scene, exploration.Scene):
            return ()
        current = {s.instance_id for s in visible(scene)}
        manifest = scene.facts.manifest
        allowed = {
            row.definition_id
            for row in manifest.definitions
            if not isinstance(manifest, Catalog) or manifest.available(row)
        }
        return tuple(
            wire.Discovery(ref=self._ref("clue", c.clue_id), text=c.text)
            for c in scene.clues
            if c.visibility == "owner"
            and c.clue_id in scene.discovered
            and c.instance_id in current
            and c.definition_id in allowed
            and (subject_id is None or c.instance_id == subject_id)
        )

    def _context(self, ref: str):
        # Require disclosure on an actual location page, not just another tool's matching reference.
        if ref not in self._subjects:
            raise Denied()
        scene = self._scene
        subject = next((s for s in visible(scene) if self._refs.get(("subject", s.instance_id)) == ref), None)
        if not subject:
            raise Denied()
        citation = None
        catalog = scene.facts.manifest
        if isinstance(scene, exploration.Scene) and isinstance(catalog, Catalog):
            row = select(catalog, subject, None)
            if row and catalog.available(row):
                citation = wire.Citation(**row.dict(include=set(wire.Citation.__fields__)))
        return dict(
            location_ref=self._location,
            source="scene" if isinstance(scene, exploration.Scene) else "encounter",
            subject=self._subjects[ref],
            citation=citation,
            entries=self._discoveries(subject.instance_id),
        )

    async def _features(self, name: str, offset: int):
        version = None
        features = None
        progress = {}
        if name == "adventure":
            visit = self._snapshot.visit
            if visit:
                progress = dict(elapsed_minutes=visit.elapsed_minutes, door_open=visit.door_open)
                version = self._ref("template", visit.pin.adventure_version)
                features = [wire.Feature(label=f.label, cell=f.cell) for f in visit.observed]
        elif name == "terrain":
            chart = await self._map()
            if chart:
                features = [wire.Feature(label=KEY[symbol], cell=cell) for symbol, cell in chart.view.features()]
        else:
            raise Denied()
        return dict(
            source="adventure" if name == "adventure" else "party_map",
            location_ref=self._location,
            version_ref=version,
            **progress,
            status="ok" if features is not None else "unavailable",
            **self._page(features or [], offset),
        )

    async def _map(self) -> Snapshot | None:
        scene = self._scene
        if isinstance(scene, combat.Encounter) and scene.party_map:
            snapshot = await self._reader.map_snapshot(self._grant.actor, self._grant)
            if self._chart is not None and snapshot != self._chart:
                raise Denied()
            if snapshot:
                if (
                    snapshot.scope != self._state.scope
                    or snapshot.encounter_id != scene.encounter_id
                    or snapshot.rules != self._state.rules
                    or snapshot.revision != self._state.revision
                ):
                    raise Denied()
                self._chart = snapshot
            await self.ensure_current()
            return snapshot
        return None

    async def _positions(self):
        snapshot = await self._map()
        if snapshot:
            actors = {p.cell: p.actor for p in self._scene.grid.pieces}
            return dict(
                entries=tuple(
                    wire.Position(ref=self._ref("subject", actors[t.cell]), label=t.label, cell=t.cell)
                    for t in snapshot.view.tokens
                )
            )
        return dict(status="unavailable", entries=())

    def _spells(self, offset):
        sheet = self._state.character.sheet
        slots = tuple(
            wire.Slots(level=int(k), remaining=count, maximum=sheet.max_slots[k])
            for k, count in sorted(sheet.slots.items())
        )
        source, entries = "slots_only", []
        if sheet.beyond:
            source = "sheet"
            entries = [
                wire.Spell(ref=self._ref("spell", index), name=s.name, level=s.level, prepared=s.prepared)
                for index, s in enumerate(sheet.beyond.spells)
            ]
        elif isinstance(self._scene, combat.Encounter):
            prepared = self._scene.facts.prepared
            if "fireball" in prepared:
                entries.append(
                    wire.Spell(ref=self._ref("spell", "fireball"), name="Fireball", prepared=True, level=None)
                )
            for recipe, row in _content(self._scene):
                if isinstance(recipe.effect, Burst) and recipe.key in prepared:
                    entries.append(
                        wire.Spell(
                            ref=self._ref("definition", row.definition_id),
                            name=row.title,
                            level=row.resolution.level,
                            prepared=True,
                        )
                    )
            if entries:
                source = "encounter"
        return dict(
            source=source,
            status="unavailable" if source == "slots_only" else "ok",
            slots=slots,
            **self._page(entries, offset),
        )

    def _moves(self) -> dict[wire.Option, Candidate]:
        scene = self._scene
        if not self._chart or not isinstance(scene, combat.Encounter):
            return {}
        options = {}
        for request, attempt in mechanics.routes(self._state, scene, self._chart.view, self._interaction):
            leg = request.path[0]
            option = wire.Option(
                action_ref=self._ref("move", request),
                kind="move",
                label=f"Move {leg.feet} ft {leg.direction}",
                target_ref=self._ref("cell", attempt.path[-1]),
                target_label=f"Cell {attempt.path[-1]}",
            )
            review = mechanics.Review(self._state, scene, attempt, self._participants or mechanics.Participants())
            options[option] = Candidate(
                self._grant,
                self._state.scope,
                self._interaction,
                self._state.rules,
                attempt.character_id,
                None,
                request,
                option,
                False,
                review,
            )
        return options

    def _room_options(self) -> dict[wire.Option, Candidate]:
        scene = self._scene
        if not isinstance(scene, world_scene.RoomScene):
            return {}
        options = {}
        for attempt in scene.options:
            request = world.Operation(action=attempt.action, location=scene.scene_id, version=attempt.start.version)
            label, cost = world.ROOM_OPTIONS[attempt.action]
            option = wire.RoomOption(
                action_ref=self._ref("room", request),
                kind="world",
                label=label,
                target_ref=self._ref("location", scene.scene_id),
                target_label="Current room",
                cost=cost,
                item_ref=self._ref("item", attempt.original.instance_id) if attempt.original else None,
            )
            options[option] = Candidate(
                self._grant,
                self._state.scope,
                self._interaction,
                self._state.rules,
                scene.scene_id,
                None,
                request,
                option,
                False,
                mechanics.Review(self._state, scene, attempt, mechanics.Participants()),
            )
        return options

    def _options(self, subjects: tuple[Subject | SceneObject | SceneNPC, ...]) -> dict[wire.Option, Candidate]:
        scene = self._scene
        if not scene:
            return {}
        # Include every visible subject, even across page boundaries or without a legal action.
        labels = [s.label.strip().casefold() for s in visible(scene)]
        participants = mechanics.Participants()
        if isinstance(scene, combat.Encounter) and scene.turns and scene.turns.reactions:
            if not self._participants:
                raise Denied()
            participants = self._participants
        options = {}
        for subject in subjects:
            for kind, label, request, review in _preflight(
                self._state, scene, subject, self._interaction, participants
            ):
                definition = review.attempt.definition
                option = wire.Option(
                    action_ref=self._ref("option", request, subject.instance_id, definition.definition_id),
                    kind=kind,
                    label=label,
                    target_ref=self._ref("subject", subject.instance_id),
                    target_label=subject.label,
                    item_ref=self._ref("item", review.payment.before.instance_id) if review.payment else None,
                )
                options[option] = Candidate(
                    self._grant,
                    self._state.scope,
                    self._interaction,
                    self._state.rules,
                    subject.instance_id,
                    definition.definition_id,
                    request,
                    option,
                    labels.count(subject.label.strip().casefold()) != 1,
                    review,
                )
        return options

    async def validate_proposal(self, proposal: wire.Proposal) -> Candidate:
        """Only accept a previously disclosed option that still passes deterministic preflight."""
        if type(proposal) is not wire.Proposal:
            raise Denied()
        ref = validate(wire.Proposal, proposal.dict()).action_ref
        await self.ensure_current()
        issued = self._issued.get(ref)
        if not issued or not self._scene:
            raise Denied()
        selected = tuple(s for s in visible(self._scene) if s.instance_id == issued.subject_id)
        if isinstance(issued.request, world.Operation):
            choices = self._room_options()
        else:
            choices = self._moves() if isinstance(issued.request, Move) else self._options(selected)
        for option, candidate in choices.items():
            if option.action_ref == ref and issued == candidate:
                return candidate
        raise Denied()
