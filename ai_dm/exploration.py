"""One static, synthetic scene per linked PC. No adventure retrieval or combat execution."""

from typing import Literal

from pydantic import Field, StrictBool, StrictInt, conint, constr, root_validator

from ai_dm.database.models import Cost, Entry, Identifier, Phase, PlayerState, Record
from ai_dm.intent import Explore
from ai_dm.narration import Fact
from ai_dm.permissions import Denied
from ai_dm.planning import Block, ExploreInstance, Frame, Plan, SceneFacts, validate
from ai_dm.rules import Check, CitedDefinition, Definition, NoRoll, Passive, Save, SceneObject, Subject, select


ClueText = constr(strict=True, regex=r"^[A-Za-z][a-zA-Z0-9 ,.'!?-]{0,239}\Z")


class Clue(Record):
    clue_id: Identifier
    instance_id: Identifier
    definition_id: Identifier
    visibility: Literal["owner", "dm"]
    text: ClueText


class VisibleEffect(Record):
    """Trusted synthetic scene cue bound to a particular resolution, independent of owner clues."""

    instance_id: Identifier
    definition_id: Identifier
    success: StrictBool
    cue: Literal["shelf_glow", "door_light"]


class Scene(Record):
    public_result: StrictBool | None = True
    visible_effects: tuple[VisibleEffect, ...] = ()
    scene_id: Identifier
    facts: SceneFacts
    effects: tuple[Passive, ...]
    clues: tuple[Clue, ...]
    discovered: tuple[Identifier, ...]

    @root_validator(skip_on_failure=True)
    def references(cls, values):
        facts, effects, clues = values["facts"], values["effects"], values["clues"]
        if len(effects) > 8 or len({e.effect_id.casefold() for e in effects}) != len(effects):
            raise ValueError("Invalid passive effects")
        subjects = {item.instance_id: item for item in facts.subjects}
        definitions = {rule.definition_id: rule for rule in facts.manifest.definitions}
        if len(clues) > 8 or len({c.clue_id for c in clues}) != len(clues):
            raise ValueError("Invalid clue count or duplicate clue")
        for clue in clues:
            rule = definitions.get(clue.definition_id)
            subject = subjects.get(clue.instance_id)
            if (
                not rule
                or not subject
                or rule.target != subject.target
                or rule.instance_id not in (None, clue.instance_id)
            ):
                raise ValueError("Unbound clue")
        cues = values["visible_effects"]
        if len(cues) > 8 or len({(c.instance_id, c.definition_id, c.success) for c in cues}) != len(cues):
            raise ValueError("Ambiguous visible effects")
        for cue in cues:
            subject = subjects.get(cue.instance_id)
            rule = definitions.get(cue.definition_id)
            target = "bookshelf" if cue.cue == "shelf_glow" else "door"
            if (
                not subject
                or not rule
                or subject.target != target
                or rule.target != target
                or rule.instance_id not in (None, cue.instance_id)
            ):
                raise ValueError("Unbound visible effect")
        known = values["discovered"]
        if len(known) != len(set(known)) or not set(known) <= {c.clue_id for c in clues if c.visibility == "owner"}:
            raise ValueError("Invalid discovery")
        return values


class Attempt(Entry):
    """Reserve the scoped interaction with full pre-roll evidence inside the transaction."""

    scene_id: Identifier
    subject: Subject | SceneObject
    definition: CitedDefinition | Definition
    modifier: StrictInt | None = Field(...)
    effects: tuple[Passive, ...]


class ExplorationEntry(Attempt):
    visible_effect: VisibleEffect | None = None
    faces: tuple[conint(strict=True, ge=1, le=20), ...]
    discoveries: tuple[Identifier, ...]

    @root_validator(skip_on_failure=True)
    def consistent_result(cls, values):
        """Fail closed on incomplete reservations or inconsistent stored Avrae dice."""
        test = values["definition"].resolution
        rolls, faces = values["rolls"], values["faces"]
        modifier, effects = values["modifier"], values["effects"]
        expected = action_cost(values["subject"], values["definition"])
        if values["waiting"] or values["costs"] != expected or values["committed_revision"] != values["revision"] + 1:
            raise ValueError("Invalid terminal exploration checkpoint")
        if isinstance(test, NoRoll):
            if rolls or faces or effects or modifier is not None:
                raise ValueError("Unexpected dice for automatic or impossible action")
        elif isinstance(test, (Check, Save)):
            key = test.skill if isinstance(test, Check) else test.ability
            adv = any(effect.advantage for effect in effects)
            dis = any(effect.disadvantage for effect in effects)
            if (
                len(rolls) != 1
                or rolls[0].roll_id != key
                or modifier is None
                or any(effect.applies_to != key for effect in effects)
                or len(faces) != (2 if adv != dis else 1)
            ):
                raise ValueError("Invalid roll evidence")
            kept = max(faces) if adv else min(faces)
            if rolls[0].total != kept + modifier + sum(effect.bonus for effect in effects):
                raise ValueError("Inconsistent roll total")
        else:
            raise ValueError("Unsupported exploration resolution")
        return values

    @property
    def success(self) -> bool:
        test = self.definition.resolution
        if isinstance(test, NoRoll):
            return test.kind == "automatic"
        return self.rolls[0].total >= test.dc.value

    def validate_scene(self, scene: Scene) -> None:
        """Recheck the pin, owner, winning definition and earned IDs even for queued recovery."""
        facts = scene.facts
        if (
            self.scene_id != scene.scene_id
            or self.scope != facts.manifest.scope
            or self.rules != facts.manifest.rules
            or self.actor_id != facts.owner_id
            or self.character_id != facts.character_id
            or self.subject.visible is not True
            or self.subject not in facts.subjects
            or select(facts.manifest, self.subject, None) != self.definition
            or not set(self.discoveries) <= set(scene.discovered)
            or self.discoveries != self.earned(scene)
        ):
            raise Denied()

    def summary(self, scene: Scene) -> str:
        self.validate_scene(scene)
        test = self.definition.resolution
        if isinstance(test, NoRoll):
            message = "No check needed." if self.success else "That is impossible here."
        else:
            (roll,) = self.rolls
            label = test.skill.capitalize() if isinstance(test, Check) else f"{test.ability.upper()} save"
            message = f"{label} {roll.total}. " + ("Success." if self.success else "Failure.")
        if self.costs:
            message += " Action spent."
        return " ".join([message, *(clue.text for clue in scene.clues if clue.clue_id in self.discoveries)])

    def effect(self, scene: Scene) -> VisibleEffect | None:
        if (
            scene.public_result is not True
            or self.subject.visible is not True
            or self.subject not in scene.facts.subjects
        ):
            return None
        return next(
            (
                cue
                for cue in scene.visible_effects
                if cue.instance_id == self.subject.instance_id
                and cue.definition_id == self.definition.definition_id
                and cue.success == self.success
            ),
            None,
        )

    def observable(self, scene: Scene) -> Fact | None:
        if self.visible_effect is None or self.visible_effect != self.effect(scene):
            return None
        return Fact.SHELF if self.visible_effect.cue == "shelf_glow" else Fact.DOOR

    def earned(self, scene: Scene) -> tuple[str, ...]:
        if not self.success:
            return ()
        return tuple(
            clue.clue_id
            for clue in scene.clues
            if clue.visibility == "owner"
            and clue.instance_id == self.subject.instance_id
            and clue.definition_id == self.definition.definition_id
        )


def preflight(
    state: PlayerState, scene: Scene, request: Explore | ExploreInstance, interaction_id: int
) -> Plan | Block:
    """Shared checks for local commands and exact server-issued proposals."""
    frame = Frame(**scene.facts.dict(), revision=state.revision)
    if frame.turn != "outside_combat":
        return Block.TIMING
    plan = validate(state, frame, request, interaction_id)
    if isinstance(plan, Block):
        return plan
    test = plan.definition.resolution
    if not isinstance(test, (Check, Save, NoRoll)):
        raise Denied()
    if any(c.instance_id == plan.instance_id and c.clue_id in scene.discovered for c in scene.clues):
        return Block.DISCOVERED
    return plan


def action_cost(subject, definition) -> tuple[Cost, ...]:
    # Named scene objects use the provisioned scene action. Legacy static fixtures
    # model independent checks and have no consumable turn budget.
    if isinstance(subject, SceneObject) and definition.timing == "action":
        return (Cost(resource_id="action", amount=1),)
    return ()


def prepare(state: PlayerState, scene: Scene, request: Explore, interaction_id: int) -> Attempt | Block:
    if type(request) is not Explore:
        raise Denied()
    return prepare_instance(state, scene, request, interaction_id)


def prepare_instance(
    state: PlayerState, scene: Scene, request: Explore | ExploreInstance, interaction_id: int
) -> Attempt | Block:
    if type(request) not in (Explore, ExploreInstance):
        raise Denied()
    plan = preflight(state, scene, request, interaction_id)
    if isinstance(plan, Block):
        return plan
    test = plan.definition.resolution
    key = test.skill if isinstance(test, Check) else test.ability if isinstance(test, Save) else None
    subject = next(s for s in scene.facts.subjects if s.instance_id == plan.instance_id)
    return Attempt(
        scope=plan.scope,
        rules=state.rules,
        revision=plan.revision,
        committed_revision=plan.revision + 1,
        actor_id=plan.owner_id,
        character_id=plan.character_id,
        interaction_id=interaction_id,
        phase=Phase(action_id=f"explore:{interaction_id}", phase_id="resolve"),
        waiting=False,
        hp=state.character.hp,
        rolls=(),
        costs=action_cost(subject, plan.definition),
        scene_id=scene.scene_id,
        subject=subject,
        definition=plan.definition,
        modifier=plan.modifier,
        effects=tuple(e for e in scene.effects if e.applies_to == key),
    )


def resolve(state: PlayerState, attempt: Attempt, scene: Scene) -> ExplorationEntry:
    """Purely local. The store has already reserved the revision, DC and interaction."""
    from ai_dm.integrations.avrae import Detached

    test = attempt.definition.resolution
    rolls, faces = (), ()
    if isinstance(test, (Check, Save)):
        roll, faces = Detached(state).exploration(test, attempt.effects)
        rolls = (roll,)
    entry = ExplorationEntry(**attempt.dict(exclude={"rolls"}), rolls=rolls, faces=faces, discoveries=())
    return entry.copy(update={"discoveries": entry.earned(scene), "visible_effect": entry.effect(scene)})
