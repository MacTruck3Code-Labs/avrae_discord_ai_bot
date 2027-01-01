"""Read-only, single-exchange player tools. Only wire payloads leave this boundary."""

from dataclasses import dataclass
from secrets import token_hex
from typing import Protocol

from ai_dm import combat, exploration, gameplay_payloads as wire
from ai_dm.automation import Burst, Conduit
from ai_dm.catalog import Lookup, references
from ai_dm.database.models import PlayerState, Rules, Scope
from ai_dm.integrations.tool_calls import ToolCall, ToolDefinition, ToolResult, validate
from ai_dm.intent import CombatAction, Invocation
from ai_dm.inventory import Item
from ai_dm.party_map import Snapshot
from ai_dm.permissions import Actor, Authority, Denied, Grant, authorize
from ai_dm.planning import Block, ExploreInstance
from ai_dm.rules import Catalog, NoRoll, SceneObject, Subject

Scene = combat.Encounter | exploration.Scene
Request = ExploreInstance | CombatAction | Invocation


class Reader(Protocol):
    authority: Authority

    async def read_gameplay(
        self, actor: Actor, expected: Grant, interaction_id: int
    ) -> tuple[PlayerState, Scene | None]:
        """Read the linked PC and its scoped view in an idle campaign."""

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
    definition_id: str
    request: Request
    option: wire.Option
    ambiguous: bool
    attempt: combat.Attempt | None


def _visible(scene: Scene) -> tuple[Subject | SceneObject, ...]:
    subjects = (s for s in scene.facts.subjects if s.visible is True)
    if isinstance(scene, exploration.Scene):
        return tuple(subjects)
    allowed = {("goblin", t.instance_id) for t in scene.targets}
    if scene.turns:
        allowed.update(("partner", s.character_id) for s in scene.turns.order if s.visible is True)
    board = scene.board()
    if scene.grid and not board:
        return ()
    return tuple(
        s
        for s in subjects
        if (s.target, s.instance_id) in allowed
        and (
            not board or board.line(scene.grid.locate(scene.facts.character_id), scene.grid.locate(s.instance_id)).sight
        )
    )


def _content(scene: Scene | None):
    """An active recipe alone has no player disclosure policy. Require the player citation too."""
    if not isinstance(scene, combat.Encounter) or not scene.automation:
        return
    catalog = scene.facts.manifest
    if not isinstance(catalog, Catalog):
        return
    visible = {s.instance_id for s in _visible(scene)}
    for recipe in scene.automation.enabled:
        if isinstance(recipe.effect, (Burst, Conduit)):
            row = scene.automation.bound_definition(recipe, catalog)
            if catalog.available(row) and row.instance_id in visible:
                yield recipe, row


def _combat_requests(scene: combat.Encounter, subject: Subject):
    """Compatibility with the existing kind-targeted, NPC-only combat preflight."""
    if subject.target == "goblin":
        yield "cast", "Fireball", CombatAction(kind="fireball", target=subject.target)
        yield "attack", "Spark Lance", CombatAction(kind="spark_lance", target=subject.target)
        for recipe, row in _content(scene):
            if isinstance(recipe.effect, Burst) and row.instance_id == subject.instance_id:
                yield "cast", row.title, Invocation(kind="import_spell", key=recipe.key, target=subject.target)


def _preflight(state: PlayerState, scene: Scene, subject: Subject | SceneObject, interaction_id: int):
    if isinstance(scene, exploration.Scene):
        request = ExploreInstance(instance_id=subject.instance_id)
        plan = exploration.preflight(state, scene, request, interaction_id)
        if isinstance(plan, Block) or plan.instance_id != subject.instance_id:
            return
        result = plan.definition.resolution
        if isinstance(result, NoRoll) and result.kind == "impossible":
            return
        yield "explore", "Explore", request, plan.definition, None
    elif isinstance(subject, Subject):
        for kind, label, request in _combat_requests(scene, subject):
            attempt = combat.prepare(state, scene, request, interaction_id)
            if not isinstance(attempt, Block) and attempt.subject == subject:
                yield kind, label, request, attempt.definition, attempt


class GameplayTools:
    """Bind once to an authenticated interaction. Never share references or transcripts between players."""

    @classmethod
    async def bind(cls, reader: Reader, actor: Actor, expected: Grant, interaction_id: int) -> "GameplayTools":
        grant = await authorize(reader.authority, actor, "dm")
        if grant != expected or type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        state, scene = await reader.read_gameplay(actor, grant, interaction_id)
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
        return cls(reader, grant, interaction_id, state, scene)

    def __init__(self, reader: Reader, grant: Grant, interaction_id: int, state: PlayerState, scene: Scene | None):
        self._reader = reader
        self._grant = grant
        self._interaction = interaction_id
        self._state = state
        self._scene = scene
        self._refs: dict[tuple, str] = {}
        self._issued: dict[str, Candidate] = {}
        self.tools = (
            ToolDefinition("character", "Read your linked character's health and armor.", wire.Empty, wire.Character),
            ToolDefinition("inventory", "List your owned items and quantities.", wire.Page, wire.Inventory),
            ToolDefinition("spellbook", "Read your slots and documented spells.", wire.Page, wire.Spellbook),
            ToolDefinition("location", "List visible subjects here.", wire.Page, wire.Location),
            ToolDefinition("combat", "Read your turn and remaining budgets.", wire.Empty, wire.Combat),
            ToolDefinition("positions", "Read shared map positions in five-foot cells.", wire.Empty, wire.Positions),
            ToolDefinition("rules", "Find player citations by exact ID or title words.", wire.Search, wire.Rules),
            ToolDefinition("content", "List active player spell and item references.", wire.Page, wire.Content),
            ToolDefinition("history", "Read discoveries you earned here as data.", wire.Empty, wire.History),
            ToolDefinition(
                "legal_actions",
                "List preflight options. Propose only a returned action_ref.",
                wire.Page,
                wire.LegalActions,
            ),
        )

    def _ref(self, *key) -> str:
        if key not in self._refs:
            self._refs[key] = token_hex(12)
        return self._refs[key]

    async def ensure_current(self):
        actor = self._grant.actor
        snapshot = await self._reader.read_gameplay(actor, self._grant, self._interaction)
        if (
            snapshot != (self._state, self._scene)
            or await authorize(self._reader.authority, actor, "dm") != self._grant
        ):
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
            page = self._page(_visible(scene), args.offset)
            page["entries"] = [
                wire.Subject(ref=self._ref("subject", s.instance_id), label=s.label, distance_ft=s.distance)
                for s in page["entries"]
            ]
            return dict(
                source="encounter" if fighting else "scene",
                location_ref=self._ref("location", scene.encounter_id if fighting else scene.scene_id),
                **page,
            )
        if name == "positions":
            return await self._positions()
        if name == "history" and isinstance(scene, exploration.Scene):
            return dict(
                entries=tuple(
                    wire.Discovery(ref=self._ref("clue", c.clue_id), text=c.text)
                    for c in scene.clues
                    if c.visibility == "owner" and c.clue_id in scene.discovered
                )
            )
        if name == "rules" and scene and isinstance(scene.facts.manifest, Catalog):
            catalog = scene.facts.manifest
            citations = references(catalog, Lookup(mode=args.mode, query=args.query), review=False)
            visible = {s.instance_id for s in _visible(scene)}
            allowed = {
                row.definition_id
                for row in catalog.definitions
                if row.instance_id is None or row.instance_id in visible
            }
            entries = [
                wire.Citation(**row.dict(include=set(wire.Citation.__fields__)))
                for row in citations
                if row.definition_id in allowed
            ]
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
            subjects = _visible(scene)
            if isinstance(scene, exploration.Scene):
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

    async def _positions(self):
        scene = self._scene
        if isinstance(scene, combat.Encounter) and scene.party_map:
            snapshot = await self._reader.map_snapshot(self._grant.actor, self._grant)
            await self.ensure_current()
            if snapshot:
                if (
                    snapshot.scope != self._state.scope
                    or snapshot.encounter_id != scene.encounter_id
                    or snapshot.rules != self._state.rules
                    or snapshot.revision != self._state.revision
                ):
                    raise Denied()
                actors = {p.cell: p.actor for p in scene.grid.pieces}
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

    def _options(self, subjects: tuple[Subject | SceneObject, ...]) -> dict[wire.Option, Candidate]:
        scene = self._scene
        if not scene:
            return {}
        # Include every visible subject, even across page boundaries or without a legal action.
        labels = [s.label.casefold() for s in _visible(scene)]
        options = {}
        for subject in subjects:
            for kind, label, request, definition, attempt in _preflight(self._state, scene, subject, self._interaction):
                option = wire.Option(
                    action_ref=self._ref("option", request, subject.instance_id, definition.definition_id),
                    kind=kind,
                    label=label,
                    target_ref=self._ref("subject", subject.instance_id),
                    target_label=subject.label,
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
                    labels.count(subject.label.casefold()) != 1,
                    attempt,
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
        selected = tuple(s for s in _visible(self._scene) if s.instance_id == issued.subject_id)
        for option, candidate in self._options(selected).items():
            if option.action_ref == ref and issued == candidate:
                return candidate
        raise Denied()
