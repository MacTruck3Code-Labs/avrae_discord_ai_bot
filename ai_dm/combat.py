"""Closed synthetic encounters with optional scoped initiative."""

from typing import Literal

from pydantic import Field, StrictBool, ValidationError, conint, root_validator, validator

from ai_dm.automation import Approved, Conduit
from ai_dm.database.models import Character, Cost, Entry, Identifier, Phase, PlayerState, Quantity, Record, Roll
from ai_dm.initiative import Effects, Patrol, Round, Tactics, Timed, Turns, authorize_turn, end_turn, spend
from ai_dm.intent import AimedAction, AimedInvocation, CombatAction, Drill, EndTurn, Invocation, Move
from ai_dm.narration import Fact
from ai_dm.party_map import Chart
from ai_dm.permissions import Denied
from ai_dm.planning import Block, Frame, SceneFacts, validate
from ai_dm.spatial import BONUS, Board, Cell, Grid, Line, distance, steps
from ai_dm.rules import Attack, Cast, CitedDefinition, Definition, SceneNPC, Subject, select


class Target(Record):
    """One detached NPC. Only legacy fixed encounters store a distance from the aim point."""

    instance_id: Identifier
    from_center: Quantity | None = Field(...)
    eligible: StrictBool
    hp: Quantity
    ac: conint(strict=True, ge=1, le=100)
    dex_save: conint(strict=True, ge=-10, le=30)
    resist: tuple[Literal["fire", "lightning"], ...]
    effects: tuple[Identifier, ...]

    def defenses(self):
        # Only these reviewed passive IDs may enter the detached graph.
        allowed = {"immune_fire", "immune_lightning", "vulnerable_fire", "vulnerable_lightning"}
        if not set(self.effects) <= allowed or any(f"vulnerable_{k}" in self.effects for k in self.resist):
            return None
        return {
            "resist": self.resist,
            "immune": tuple(k for k in ("fire", "lightning") if f"immune_{k}" in self.effects),
            "vuln": tuple(k for k in ("fire", "lightning") if f"vulnerable_{k}" in self.effects),
        }


class View(Record):
    facts: SceneFacts
    known_attacks: tuple[Identifier, ...]
    caster_effects: tuple[Identifier, ...]
    clear_path: StrictBool | None = Field(...)
    area_complete: StrictBool | None = Field(...)

    def permits_actor(self, character_id: str) -> bool | None:
        """A PC subject can restrict seat visibility. No subject means no additional restriction."""
        for subject in self.facts.subjects:
            if subject.instance_id == character_id:
                return subject.visible if subject.target == "partner" else None
        return True

    def match(self, aim: Subject | SceneNPC) -> Subject | SceneNPC | None:
        if isinstance(aim, SceneNPC):
            return next(
                (s for s in self.facts.subjects if isinstance(s, SceneNPC) and s.instance_id == aim.instance_id), None
            )
        candidates = [s for s in self.facts.subjects if s.target == aim.target]
        if len(candidates) == 1 and candidates[0].instance_id == aim.instance_id:
            return candidates[0]
        return None


class Encounter(View):
    encounter_id: Identifier
    public_result: StrictBool | None = True
    targets: tuple[Target, ...]
    others: tuple[View, ...] = ()
    turns: Turns | None = None
    grid: Grid | None = None
    party_map: Chart | None = None
    automation: Approved | None = None

    @validator("party_map", pre=True)
    def optional_chart(cls, value):
        # A malformed optional display must never disable otherwise legal mechanics.
        if isinstance(value, dict):
            try:
                return Chart.parse_obj(value)
            except ValidationError:
                return None
        return value if isinstance(value, Chart) else None

    def board(self) -> Board | None:
        grid = self.grid
        npcs = {t.instance_id for t in self.targets}
        if (
            not grid
            or not grid.complete
            or not self.turns
            or any(p.cell is None for p in grid.pieces)
            or {p.actor for p in grid.pieces} != npcs.union(s.character_id for s in self.turns.order)
            or {t.npc for t in grid.threats} != npcs
        ):
            return None
        return Board(grid, {t.instance_id for t in self.targets if t.hp})

    def for_player(self, owner_id: int, character_id: str) -> "Encounter":
        for view in (self, *self.others):
            if (view.facts.owner_id, view.facts.character_id) == (owner_id, character_id):
                if view is self:
                    return self
                original = View(**self.dict(include=set(View.__fields__)))
                others = tuple(original if item is view else item for item in self.others)
                return self.copy(update={**{key: getattr(view, key) for key in View.__fields__}, "others": others})
        raise Denied()

    def shared_target(self, aim: Subject | SceneNPC) -> bool:
        # The party sentence names the target. Knowing the same label or another goblin is insufficient.
        board = self.board()
        for view in (self, *self.others):
            if self.grid and (
                not board
                or not board.line(self.grid.locate(view.facts.character_id), self.grid.locate(aim.instance_id)).sight
            ):
                return False
            subject = view.match(aim)
            if subject is None or subject.visible is not True:
                return False
        return self.observable_actor()

    def observable_actor(self, path: tuple[Cell, ...] = ()) -> bool:
        if self.public_result is not True:
            return False
        if not self.turns:
            return True
        actor = self.facts.character_id
        if self.turns.member(self.facts.owner_id, actor).visible is not True:
            return False
        if any(view.permits_actor(actor) is not True for view in (self, *self.others)):
            return False
        if not self.grid:
            return True
        board = self.board()
        if not board:
            return False
        cells = path or (self.grid.locate(self.facts.character_id),)
        return all(
            board.line(self.grid.locate(view.facts.character_id), cell).sight for view in self.others for cell in cells
        )

    def blocked(self) -> bool:
        return any(f.interrupts != () for f in (self.facts, *(v.facts for v in self.others)))

    @root_validator(skip_on_failure=True)
    def distinct(cls, values):
        targets = values["targets"]
        if not 1 <= len(targets) <= 8 or len({t.instance_id for t in targets}) != len(targets):
            raise ValueError("Invalid NPC roster")
        turns = values["turns"]
        primary = values["facts"]
        views = [primary, *(v.facts for v in values["others"])]
        if not turns:
            if len(views) != 1 or primary.turn == "initiative":
                raise ValueError("Missing initiative")
        elif (
            turns.scope != primary.manifest.scope
            or turns.rules != primary.manifest.rules
            or turns.encounter_id != values["encounter_id"]
            or len(views) != len(turns.order)
            or {(s.owner_id, s.character_id) for s in turns.order} != {(v.owner_id, v.character_id) for v in views}
            or any(v.manifest != primary.manifest or v.turn != "initiative" or v.action_available for v in views)
        ):
            raise ValueError("Unbound initiative")
        if turns and isinstance(turns.reactions, Patrol):
            if {o.npc for o in turns.reactions.orders} != {t.instance_id for t in targets}:
                raise ValueError("Each NPC needs one approved order")
        if turns and turns.reactions and not values["grid"]:
            raise ValueError("Reactions require grid geometry")
        if values["grid"] and (
            not turns
            or {t.instance_id for t in targets}.intersection(s.character_id for s in turns.order)
            or any(s.distance is not None for v in views for s in v.subjects)
            or any(t.from_center is not None for t in targets)
            or any(v.clear_path is not None or v.area_complete is not None for v in values["others"])
            or values["clear_path"] is not None
            or values["area_complete"] is not None
        ):
            raise ValueError("Grid encounters require initiative and one source of geometry")
        return values


class Geometry(Record):
    """Journal evidence in affected-target order, never a modifier on the persistent NPC."""

    aim: Line
    lines: tuple[Line, ...]

    def bonus(self, rule: Definition, index: int) -> int:
        # Specific spreading effect. The approved straight-burst fixture uses ordinary Dex cover.
        if rule.resolution.effect_id == "fireball-v1":
            return 0
        return BONUS[self.lines[index].cover]


class Attempt(Entry):
    encounter_id: Identifier
    public_result: StrictBool = False
    request: AimedInvocation | AimedAction | Invocation | CombatAction
    grant: Timed | None = None
    round_num: Round | None = None
    definition: CitedDefinition | Definition
    subject: Subject | SceneNPC
    affected: tuple[Target, ...]
    geometry: Geometry | None = None
    dc_or_bonus: conint(strict=True, ge=-10, le=40)


class Impact(Record):
    instance_id: Identifier
    outcome: Literal["saved", "failed", "hit", "critical", "miss"]
    damage: Quantity
    hp: Quantity


class CombatEntry(Attempt):
    faces: tuple[tuple[conint(strict=True, ge=1, le=20), ...], ...]
    impacts: tuple[Impact, ...]

    @root_validator(skip_on_failure=True)
    def consistent(cls, values):
        targets, impacts = values["affected"], values["impacts"]
        rolls, faces = values["rolls"], values["faces"]
        casting = bool(values["request"].spell_id)
        if (
            not supported(values["definition"], values["request"])
            or (
                isinstance(values["request"], (AimedAction, AimedInvocation))
                and values["request"].instance_id != values["subject"].instance_id
            )
            or not targets
            or len(targets) != len(impacts)
            or len(rolls) != len(faces)
            or values["waiting"]
            or values["committed_revision"] != values["revision"] + 1
            or values["definition"].rules != values["rules"]
            or (values["request"].kind == "extra_lance") != bool(values["grant"])
            or (
                values["grant"]
                and (
                    values["grant"].kind != "extra_lance"
                    or values["grant"].character_id != values["character_id"]
                    or values["grant"].round_num != values["round_num"]
                )
            )
            or values["costs"] != costs(values["definition"], values["grant"])
        ):
            raise ValueError("Incomplete combat result")
        geometry = values["geometry"]
        if geometry:
            if (
                not geometry.aim.direct
                or geometry.aim.feet > values["definition"].max_distance
                or len(geometry.lines) != len(targets)
                or (not casting and geometry.lines != (geometry.aim,))
                or (casting and any(line.origin != geometry.aim.target or line.feet > 20 for line in geometry.lines))
                or (
                    values["definition"].resolution.effect_id != "fireball-v1"
                    and any(line.cover == "total" for line in geometry.lines)
                )
            ):
                raise ValueError("Invalid geometry evidence")
        elif values["subject"].distance is None:
            raise ValueError("Missing aim geometry")
        if casting:
            if len(rolls) != len(targets) + 1 or len(faces[0]) != 8 or max(faces[0]) > 6:
                raise ValueError("Invalid shared damage")
            if rolls[0] != Roll(roll_id="fire", total=sum(faces[0])):
                raise ValueError("Invalid fire roll")
        elif len(targets) != 1 or len(rolls) not in (1, 2):
            raise ValueError("Invalid attack")
        for i, (target, impact) in enumerate(zip(targets, impacts)):
            idx = i + 1 if casting else 0
            (face,) = faces[idx]
            bonus = geometry.bonus(values["definition"], i) if geometry else 0
            total = face + (target.dex_save + bonus if casting else values["dc_or_bonus"])
            if rolls[idx] != Roll(roll_id=f"save:{i}" if casting else "attack", total=total):
                raise ValueError("Invalid d20")
            if casting:
                outcome = "saved" if total >= values["dc_or_bonus"] else "failed"
                damage = rolls[0].total // (2 if outcome == "saved" else 1)
                kind = "fire"
            else:
                outcome = "critical" if face == 20 else "hit" if face != 1 and total >= target.ac + bonus else "miss"
                if len(rolls) != (1 if outcome == "miss" else 2):
                    raise ValueError("Unexpected damage rolls")
                kind = "lightning"
                damage = 0
                if outcome != "miss":
                    damage = sum(faces[1])
                    if (
                        len(faces[1]) != (2 if outcome == "critical" else 1)
                        or max(faces[1]) > 8
                        or rolls[1] != Roll(roll_id=kind, total=damage)
                    ):
                        raise ValueError("Invalid attack damage")
            defenses = target.defenses()
            if defenses is None:
                raise ValueError("Unsupported defense")
            if kind in defenses["immune"]:
                damage = 0
            elif kind in defenses["resist"]:
                damage //= 2
            elif kind in defenses["vuln"]:
                damage *= 2
            if impact != Impact(
                instance_id=target.instance_id, outcome=outcome, damage=damage, hp=max(0, target.hp - damage)
            ):
                raise ValueError("Inconsistent damage or result")
        return values

    def validate_scene(self, encounter: Encounter) -> None:
        facts = encounter.facts
        if (
            self.scope != facts.manifest.scope
            or self.rules != facts.manifest.rules
            or self.actor_id != facts.owner_id
            or self.character_id != facts.character_id
            or self.encounter_id != encounter.encounter_id
            or bool(self.round_num) != bool(encounter.turns)
            or self.subject not in facts.subjects
            or self.subject.target != self.request.target
            or self.definition != select(facts.manifest, self.subject, self.request.spell_id, self.request.attack_id)
        ):
            raise Denied()

    def summary(self, encounter: Encounter) -> str:
        self.validate_scene(encounter)
        budget = ""
        if self.round_num is not None:
            budget = " Extra action spent." if self.grant else " Action spent."
        if self.request.spell_id:
            return f"You rolled {self.rolls[0].total} fire damage and spent one level 3 spell slot.{budget}"
        outcome = self.impacts[0].outcome
        damage = f" Lightning damage roll: {self.rolls[1].total}." if len(self.rolls) == 2 else ""
        return f"Spark Lance: {outcome}. Attack roll: {self.rolls[0].total}.{damage} One charge spent.{budget}"

    @property
    def spatial(self) -> bool:
        return self.geometry is not None

    def observable(self, encounter: Encounter) -> Fact | None:
        # Never let a missing grid switch a committed shot or burst to fixed-scene disclosure.
        if self.spatial and not encounter.board():
            return None
        # Only the disclosed aim subject can be identified. The area roster is DM-only.
        if not self.public_result or not encounter.shared_target(self.subject) or self.subject.visible is not True:
            return None
        aim = next((impact for impact in self.impacts if impact.instance_id == self.subject.instance_id), None)
        if aim is None or self.subject.target != "goblin" or self.subject not in encounter.facts.subjects:
            return None
        if self.request.spell_id:
            return Fact.FIREBALL
        return Fact.MISS if aim.outcome == "miss" else Fact.HIT


def supported(rule: Definition, request: CombatAction) -> bool:
    effect = rule.resolution
    if request.target == "npc" and not isinstance(request, (AimedAction, AimedInvocation)):
        return False
    if rule.target != request.target:
        return False
    if isinstance(request, Invocation):
        if not rule.approval_id or rule.approval_id != rule.version or not rule.instance_id:
            return False
        if request.attack_id:
            return (
                request.target == "partner"
                and rule.interrupts == ("hit",)
                and isinstance(effect, Attack)
                and effect.attack_id == request.attack_id
                and effect.effect_id == "lightning-d8-v1"
                and rule.max_distance == 60
            )
        if rule.interrupts != ("pre_cast",):
            return False
    if rule.interrupts == ("pre_cast",):
        return (
            isinstance(effect, Cast)
            and request.target in ("goblin", "npc")
            and effect.spell_id == request.spell_id
            and effect.level == 3
            and rule.max_distance == 150
            and effect.effect_id == ("fireball-v1" if rule.rules.edition == "2014" else "fireball-2024-v1")
        )
    if rule.interrupts == ("hit",):
        return (
            request.kind == "spark_lance"
            and request.target == "partner"
            and isinstance(effect, Attack)
            and effect.attack_id == request.attack_id
            and effect.effect_id == "spark-lance-v1"
            and rule.max_distance == 60
            and len(effect.counter) <= 120
        )
    if rule.rules.edition != "2014" or rule.interrupts or request.target not in ("goblin", "npc"):
        return False
    if isinstance(effect, Cast):
        return (
            effect.spell_id == request.spell_id
            and effect.level == 3
            and (
                effect.effect_id == "fireball-v1" or (effect.effect_id == "straight-burst-v1" and rule.layer == "house")
            )
        )
    return (
        isinstance(effect, Attack)
        and effect.attack_id == request.attack_id
        and effect.effect_id == "spark-lance-v1"
        and len(effect.counter) <= 120
    )


def costs(rule: Definition, grant: Timed | None = None) -> tuple[Cost, ...]:
    result = rule.resolution
    if isinstance(result, Cast):
        resource = f"slot:{result.level}"
    elif isinstance(result, Attack):
        resource = f"counter:{result.counter}"
    else:
        raise Denied()
    return (Cost(resource_id=grant.event_id if grant else "action", amount=1), Cost(resource_id=resource, amount=1))


def spatial_targets(
    encounter: Encounter, board: Board, aim: Subject | SceneNPC, effect: Cast | Attack, center_target: Target
):
    grid = board.grid
    origin, center = grid.locate(encounter.facts.character_id), grid.locate(aim.instance_id)
    shot = board.line(origin, center)
    if not shot.direct:
        return Block.PREREQUISITE
    if isinstance(effect, Attack):
        # Do not silently resolve a close-range disadvantage attack as a normal roll.
        if any(distance(cell, origin) <= 5 and board.line(cell, origin).sight for _, cell in board.enemies):
            return Block.EFFECT
        return (center_target,), Geometry(aim=shot, lines=(shot,))

    # Preserve the linked-PC guard even behind barriers. No PC damage graph in this slice.
    for view in (encounter, *encounter.others):
        if view.match(aim) is None:
            return Block.GEOMETRY
        if distance(grid.locate(view.facts.character_id), center) <= 20:
            return Block.EFFECT
    spreading = effect.effect_id == "fireball-v1"
    area = board.spread(center, 20) if spreading else None
    affected, lines = [], []
    for npc in encounter.targets:
        cell = grid.locate(npc.instance_id)
        line = board.line(center, cell)
        included = cell in area if area is not None else line.feet <= 20 and line.cover != "total"
        if included:
            affected.append(npc)
            lines.append(line)
    return tuple(affected), Geometry(aim=shot, lines=tuple(lines))


def prepare(
    state: PlayerState,
    encounter: Encounter,
    request: CombatAction,
    interaction_id: int,
    *,
    partner: Character | None = None,
) -> Attempt | Block:
    from ai_dm.integrations.avrae import Detached

    facts = encounter.facts
    grant = None
    recipe = None
    if isinstance(request, Invocation):
        release = encounter.automation
        recipe = release.lookup(request) if release else None
        if not recipe or not state.character.sheet or state.character.sheet.beyond:
            return Block.EFFECT
        release.validate_scene(encounter)
        facts = facts.copy(update={"manifest": release.extend(facts.manifest)})
    if encounter.turns:
        if encounter.blocked():
            return Block.INTERRUPT
        spent = spend(state, encounter.turns, request.kind)
        if isinstance(spent, Block):
            return spent
        if request.kind == "extra_lance":
            grant = next(e for e in encounter.turns.events if e.event_id == spent[1].resource_id)
        facts = facts.copy(update={"turn": "own", "action_available": True})
    elif request.kind == "extra_lance":
        return Block.TIMING
    board = encounter.board()
    if encounter.grid:
        if not board:
            return Block.GEOMETRY
        grid = encounter.grid
        origin = grid.locate(facts.character_id)
        npc_ids = {t.instance_id for t in encounter.targets}
        if encounter.turns.reactions:
            npc_ids.update(s.character_id for s in encounter.turns.order)
        if any(s.instance_id not in npc_ids for s in facts.subjects):
            return Block.GEOMETRY
        measured = tuple(
            s.copy(update={"distance": distance(origin, grid.locate(s.instance_id))}) for s in facts.subjects
        )
        facts = facts.copy(update={"subjects": measured})
    frame = Frame(**facts.dict(), revision=state.revision)
    window = None
    if encounter.turns and encounter.turns.reactions:
        if request.spell_id:
            profile = encounter.turns.reactions
            if (
                state.rules.edition == "2024"
                and isinstance(profile, Tactics)
                and facts.character_id in profile.slot_users
            ):
                return Block.TIMING
            window = "pre_cast"
        elif request.target == "partner":
            window = "hit"
        else:
            return Block.EFFECT
    plan = validate(state, frame, request, interaction_id, window=window)
    if isinstance(plan, Block):
        return plan
    rule = plan.definition
    if recipe and rule != release.bound_definition(recipe, facts.manifest):
        return Block.RULE
    effect = rule.resolution
    aim = next(s for s in encounter.facts.subjects if s.instance_id == plan.instance_id)
    center = next((npc for npc in encounter.targets if npc.instance_id == aim.instance_id), None)
    if request.target == "partner":
        if not partner or not board or not partner.sheet or aim.instance_id != partner.character_id or not window:
            return Block.GEOMETRY
        seat = encounter.turns.member(partner.owner_id, partner.character_id)
        if seat == encounter.turns.active or seat.visible is not True or partner.sheet.fails == 3:
            return Block.PREREQUISITE
        if distance(encounter.grid.locate(aim.instance_id), origin) <= 5:
            return Block.EFFECT
        center = Target(
            instance_id=partner.character_id,
            from_center=None,
            hp=partner.hp,
            ac=partner.sheet.ac,
            eligible=True,
            dex_save=0,
            resist=(),
            effects=(),
        )
    if not center:
        return Block.GEOMETRY
    if not center.hp or not center.eligible:
        return Block.PREREQUISITE
    if encounter.caster_effects or not supported(rule, request):
        return Block.EFFECT
    geometry = None
    if board:
        resolved = spatial_targets(encounter, board, aim, effect, center)
        if isinstance(resolved, Block):
            return resolved
        affected, geometry = resolved
    else:
        if center.from_center != 0 or encounter.clear_path is None:
            return Block.GEOMETRY
        if not encounter.clear_path:
            return Block.PREREQUISITE
        affected = (center,)
        if isinstance(effect, Cast):
            if (
                effect.effect_id != "fireball-v1"
                or encounter.area_complete is not True
                or any(t.from_center is None for t in encounter.targets)
            ):
                return Block.GEOMETRY
            for view in (encounter, *encounter.others):
                subject = view.match(aim)
                if subject is None or subject.distance is None:
                    return Block.GEOMETRY
                if subject.distance <= 20:
                    return Block.EFFECT
            affected = tuple(t for t in encounter.targets if t.from_center <= 20)
    item = recipe and isinstance(recipe.effect, Conduit)
    if isinstance(effect, Attack):
        source = state.character.sheet.beyond
        if effect.attack_id not in (source.playable if source else encounter.known_attacks):
            return Block.PREREQUISITE
        if (not item or recipe.effect.counter) and not any(
            c.name == effect.counter and c.value > 0 for c in state.character.sheet.counters
        ):
            return Block.PREREQUISITE
    if any(not t.eligible or not t.hp or t.defenses() is None for t in affected):
        return Block.EFFECT
    proposed = costs(rule, grant)
    if item:
        charge = Cost(resource_id=f"charge:{rule.definition_id}", amount=1)
        proposed = (proposed[0], charge, *proposed[1:]) if recipe.effect.counter else (proposed[0], charge)
    return Attempt(
        scope=plan.scope,
        rules=state.rules,
        revision=plan.revision,
        committed_revision=plan.revision + 1,
        actor_id=plan.owner_id,
        character_id=plan.character_id,
        interaction_id=interaction_id,
        phase=Phase(action_id=f"combat:{interaction_id}", phase_id="resolve"),
        waiting=False,
        hp=state.character.hp,
        rolls=(),
        costs=proposed,
        grant=grant,
        round_num=encounter.turns.round_num if encounter.turns else None,
        encounter_id=encounter.encounter_id,
        public_result=encounter.shared_target(aim),
        request=request,
        definition=rule,
        subject=aim,
        affected=affected,
        geometry=geometry,
        dc_or_bonus=Detached(state).combat_modifier(effect),
    )


class TurnEntry(Entry):
    encounter_id: Identifier
    public_result: StrictBool = False
    request: EndTurn | Drill | Move
    path: tuple[Cell, ...] = ()
    grid_bound: StrictBool = False
    round_num: Round
    active_id: Identifier
    expired: tuple[Timed, ...]

    @root_validator(skip_on_failure=True)
    def checked(cls, v):
        kind = v["request"].kind
        cost = {"signal": "bonus", "brace": "reaction", "footwork": "movement"}.get(kind)
        expected = (Cost(resource_id=cost, amount=10 if cost == "movement" else 1),) if cost else ()
        if isinstance(v["request"], Move):
            path = v["path"]
            feet = sum(leg.feet for leg in v["request"].path)
            if (
                len(path) != feet // 5 + 1
                or tuple(steps(path[0], v["request"])) != path[1:]
                or len(v["costs"]) != 1
                or v["costs"][0].resource_id != "movement"
                or not feet <= v["costs"][0].amount <= feet * 2
                or v["costs"][0].amount % 5
            ):
                raise ValueError("Invalid movement receipt")
            expected = v["costs"]
        elif v["path"]:
            raise ValueError("Unexpected path")
        if (
            v["waiting"]
            or v["previous_phase_id"]
            or v["rolls"]
            or v["costs"] != expected
            or (
                v["rules"].edition != "2014"
                and not (v["rules"].edition == "2024" and isinstance(v["request"], EndTurn) and v["grid_bound"])
            )
            or v["committed_revision"] != v["revision"] + 1
            or v["phase"] != Phase(action_id=f'combat:{v["interaction_id"]}', phase_id="resolve")
            or (v["active_id"] == v["character_id"]) != (kind != "brace")
            or (v["expired"] and kind != "end_turn")
        ):
            raise ValueError("Invalid economy receipt")
        return v

    def validate_scene(self, encounter: Encounter) -> None:
        turns = encounter.turns
        if (
            not turns
            or self.scope != turns.scope
            or self.rules != turns.rules
            or (self.rules.edition == "2024" and (not turns.reactions or not encounter.grid))
            or self.encounter_id != turns.encounter_id
            or self.actor_id != encounter.facts.owner_id
            or self.character_id != encounter.facts.character_id
        ):
            raise Denied()

    def summary(self, encounter: Encounter) -> str:
        self.validate_scene(encounter)
        if self.path:
            return f"You moved {5 * (len(self.path) - 1)} feet and spent {self.costs[0].amount} feet of movement."
        return {
            "end_turn": f"You ended your turn in round {self.round_num}.",
            "signal": "You gave the signal and spent your bonus action.",
            "brace": "You braced and spent your reaction.",
            "footwork": "You practiced footwork and spent 10 feet of movement.",
        }[self.request.kind]

    @property
    def spatial(self) -> bool:
        # Earlier movement receipts predate grid_bound and already carry their complete path.
        return self.grid_bound or bool(self.path)

    def observable(self, encounter: Encounter) -> Fact | None:
        if self.spatial and not encounter.board():
            return None
        if not self.public_result or not encounter.observable_actor(self.path):
            return None
        if not any(s.character_id == self.active_id and s.visible is True for s in encounter.turns.order):
            return None
        if self.path:
            if encounter.grid.locate(self.character_id) != self.path[-1]:
                return None
            return Fact.MOVE
        return {"end_turn": Fact.END, "signal": Fact.SIGNAL, "brace": Fact.BRACE, "footwork": Fact.FOOTWORK}[
            self.request.kind
        ]


def prepare_turn(
    state: PlayerState,
    encounter: Encounter,
    request: EndTurn | Drill | Move,
    interaction_id: int,
    roster: tuple[PlayerState, ...],
) -> tuple[TurnEntry, Turns] | Block:
    turns = encounter.turns
    if not turns:
        return Block.TIMING
    if isinstance(turns.reactions, Effects):
        return Block.INTERRUPT  # Only the phased coordinator may consume boundary effects.
    if turns.rules.edition == "2024" and not isinstance(request, EndTurn):
        return Block.EFFECT
    if encounter.blocked() or state.pending:
        return Block.INTERRUPT
    if (state.character.character_id, state.character.owner_id) != (
        encounter.facts.character_id,
        encounter.facts.owner_id,
    ):
        raise Denied()
    if encounter.caster_effects or any(v.caster_effects for v in encounter.others):
        return Block.EFFECT
    path = ()
    if isinstance(request, Move):
        if authorize_turn(state, turns) != turns.active:
            return Block.TIMING
        if not encounter.facts.can_act or not state.character.hp or state.character.sheet.fails == 3:
            return Block.PREREQUISITE
        board = encounter.board()
        if not board:
            return Block.GEOMETRY
        if any(npc.effects for npc in encounter.targets):
            return Block.EFFECT
        route = board.route(state.character.character_id, request, turns.movement)
        if isinstance(route, Block):
            return route
        if route.triggers:
            return Block.INTERRUPT
        path = route.cells
        updated = turns.replace(movement=turns.movement - route.cost)
        costs, expired = (Cost(resource_id="movement", amount=route.cost),), ()
    elif isinstance(request, EndTurn):
        change = end_turn(state, turns, roster)
        if isinstance(change, Block):
            return change
        updated, expired = change
        costs = ()
    else:
        if not encounter.facts.can_act:
            return Block.PREREQUISITE
        if request.kind == "brace" and encounter.public_result is not True:
            return Block.TIMING
        change = spend(state, turns, request.kind)
        if isinstance(change, Block):
            return change
        updated, cost = change
        if request.kind == "signal" and not encounter.observable_actor():
            updated = updated.replace(signal_visible=False)
        costs, expired = (cost,), ()
    entry = TurnEntry(
        scope=state.scope,
        rules=state.rules,
        revision=state.revision,
        committed_revision=state.revision + 1,
        actor_id=state.character.owner_id,
        character_id=state.character.character_id,
        interaction_id=interaction_id,
        phase=Phase(action_id=f"combat:{interaction_id}", phase_id="resolve"),
        waiting=False,
        hp=state.character.hp,
        rolls=(),
        costs=costs,
        request=request,
        encounter_id=encounter.encounter_id,
        public_result=encounter.observable_actor(path) and turns.active.visible is True,
        round_num=turns.round_num,
        active_id=turns.active.character_id,
        expired=expired,
        path=path,
        grid_bound=encounter.grid is not None,
    )
    return entry, updated


def receipt(row: dict) -> CombatEntry | TurnEntry:
    return TurnEntry.parse_obj(row) if "active_id" in row else CombatEntry.parse_obj(row)
