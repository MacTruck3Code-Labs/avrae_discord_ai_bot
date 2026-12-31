"""Closed synthetic encounters. No turn advancement, reaction decisions or active initiative."""

from typing import Literal

from pydantic import Field, StrictBool, conint, root_validator

from ai_dm.database.models import Cost, Entry, Identifier, Phase, PlayerState, Quantity, Record, Roll
from ai_dm.intent import CombatAction
from ai_dm.narration import Fact
from ai_dm.permissions import Denied
from ai_dm.planning import Block, Frame, SceneFacts, validate
from ai_dm.rules import Attack, Cast, Definition, Subject, select


class Target(Record):
    """One detached NPC. Distances are measured from the single aim point in feet."""

    instance_id: Identifier
    from_center: Quantity | None = Field(...)
    eligible: StrictBool
    hp: Quantity
    ac: conint(strict=True, ge=1, le=100)
    dex_save: conint(strict=True, ge=-10, le=30)
    resist: tuple[Literal["fire", "lightning"], ...]
    effects: tuple[Identifier, ...]


class Encounter(Record):
    encounter_id: Identifier
    public_result: StrictBool | None = True
    facts: SceneFacts
    known_attacks: tuple[Identifier, ...]
    caster_effects: tuple[Identifier, ...]
    clear_path: StrictBool | None = Field(...)
    area_complete: StrictBool | None = Field(...)
    targets: tuple[Target, ...]

    @root_validator(skip_on_failure=True)
    def distinct(cls, values):
        targets = values["targets"]
        if not 1 <= len(targets) <= 8 or len({t.instance_id for t in targets}) != len(targets):
            raise ValueError("Invalid NPC roster")
        return values


class Attempt(Entry):
    encounter_id: Identifier
    public_result: StrictBool = False
    request: CombatAction
    definition: Definition
    subject: Subject
    affected: tuple[Target, ...]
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
        casting = values["request"].kind == "fireball"
        if (
            not supported(values["definition"], values["request"])
            or not targets
            or len(targets) != len(impacts)
            or len(rolls) != len(faces)
            or values["waiting"]
            or values["committed_revision"] != values["revision"] + 1
            or values["definition"].rules != values["rules"]
            or values["costs"] != costs(values["definition"])
        ):
            raise ValueError("Incomplete combat result")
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
            total = face + (target.dex_save if casting else values["dc_or_bonus"])
            if rolls[idx] != Roll(roll_id=f"save:{i}" if casting else "attack", total=total):
                raise ValueError("Invalid d20")
            if casting:
                outcome = "saved" if total >= values["dc_or_bonus"] else "failed"
                damage = rolls[0].total // (2 if outcome == "saved" else 1)
                kind = "fire"
            else:
                outcome = "critical" if face == 20 else "hit" if face != 1 and total >= target.ac else "miss"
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
            if kind in target.resist:
                damage //= 2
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
            or self.subject not in facts.subjects
            or self.subject.target != self.request.target
            or self.definition != select(facts.manifest, self.subject, self.request.spell_id, self.request.attack_id)
        ):
            raise Denied()

    def summary(self, encounter: Encounter) -> str:
        self.validate_scene(encounter)
        if self.request.spell_id:
            return f"You rolled {self.rolls[0].total} fire damage and spent one level 3 spell slot."
        outcome = self.impacts[0].outcome
        damage = f" Lightning damage roll: {self.rolls[1].total}." if len(self.rolls) == 2 else ""
        return f"Spark Lance: {outcome}. Attack roll: {self.rolls[0].total}.{damage} One charge spent."

    def observable(self, encounter: Encounter) -> Fact | None:
        # Only the disclosed aim subject can be identified. The area roster is DM-only.
        if not self.public_result or encounter.public_result is not True or self.subject.visible is not True:
            return None
        aim = next((impact for impact in self.impacts if impact.instance_id == self.subject.instance_id), None)
        if aim is None or self.subject.target != "goblin" or self.subject not in encounter.facts.subjects:
            return None
        if self.request.spell_id:
            return Fact.FIREBALL
        return Fact.MISS if aim.outcome == "miss" else Fact.HIT


def supported(rule: Definition, request: CombatAction) -> bool:
    effect = rule.resolution
    if rule.rules.edition != "2014" or rule.target != request.target or rule.interrupts:
        return False
    if isinstance(effect, Cast):
        return effect.spell_id == request.spell_id and effect.effect_id == "fireball-v1" and effect.level == 3
    return (
        isinstance(effect, Attack)
        and effect.attack_id == request.attack_id
        and effect.effect_id == "spark-lance-v1"
        and len(effect.counter) <= 120
    )


def costs(rule: Definition) -> tuple[Cost, ...]:
    result = rule.resolution
    if isinstance(result, Cast):
        resource = f"slot:{result.level}"
    elif isinstance(result, Attack):
        resource = f"counter:{result.counter}"
    else:
        raise Denied()
    return (Cost(resource_id="action", amount=1), Cost(resource_id=resource, amount=1))


def prepare(state: PlayerState, encounter: Encounter, request: CombatAction, interaction_id: int) -> Attempt | Block:
    from ai_dm.integrations.avrae import Detached

    facts = encounter.facts
    frame = Frame(**facts.dict(), revision=state.revision)
    plan = validate(state, frame, request, interaction_id)
    if isinstance(plan, Block):
        return plan
    rule = plan.definition
    effect = rule.resolution
    aim = next(s for s in facts.subjects if s.instance_id == plan.instance_id)
    center = next((npc for npc in encounter.targets if npc.instance_id == aim.instance_id), None)
    if not center or center.from_center != 0 or encounter.clear_path is None:
        return Block.GEOMETRY
    if not encounter.clear_path or not center.hp or not center.eligible:
        return Block.PREREQUISITE
    if encounter.caster_effects or not supported(rule, request):
        return Block.EFFECT
    if isinstance(effect, Cast):
        if encounter.area_complete is not True or any(t.from_center is None for t in encounter.targets):
            return Block.GEOMETRY
        if aim.distance <= 20:
            return Block.EFFECT  # Would also require PC damage.
        affected = tuple(t for t in encounter.targets if t.from_center <= 20)
    elif isinstance(effect, Attack):
        source = state.character.sheet.beyond
        if effect.attack_id not in (source.playable if source else encounter.known_attacks) or not any(
            c.name == effect.counter and c.value > 0 for c in state.character.sheet.counters
        ):
            return Block.PREREQUISITE
        affected = (center,)
    else:
        return Block.EFFECT
    if any(not t.eligible or not t.hp or t.effects for t in affected):
        return Block.EFFECT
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
        costs=costs(rule),
        encounter_id=encounter.encounter_id,
        public_result=encounter.public_result is True,
        request=request,
        definition=rule,
        subject=aim,
        affected=affected,
        dc_or_bonus=Detached(state).combat_modifier(effect),
    )
