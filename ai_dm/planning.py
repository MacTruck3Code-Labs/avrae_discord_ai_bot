"""Read-only preflight. Plans are immutable evidence, never permission to spend or roll."""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Literal

from pydantic import StrictBool, conint, root_validator

from ai_dm.database.models import DiscordId, Identifier, PlayerState, Record, Revision, Scope
from ai_dm.intent import AimedAction, AimedInvocation, CombatAction, Explore
from ai_dm.permissions import Actor, Denied, Grant, authorize
from ai_dm.rules import (
    Cast,
    Catalog,
    Check,
    Definition,
    Manifest,
    Save,
    SceneNPC,
    SceneObject,
    Step,
    Subject,
    Target,
    select,
)


if TYPE_CHECKING:
    from ai_dm.database.store import Store


class CastRequest(Record):
    """Internal synthetic probe only. Not a provider proposal."""

    spell_id: Identifier
    target: Target


class ExploreInstance(Record):
    """Exact server-side selection. Execution requires a confirmed review."""

    instance_id: Identifier


class SceneFacts(Record):
    """Scoped, disclosable candidates and server-only prerequisites."""

    manifest: Catalog | Manifest
    character_id: Identifier
    owner_id: DiscordId
    subjects: tuple[Subject | SceneObject | SceneNPC, ...]
    can_act: StrictBool
    turn: Literal["outside_combat", "own", "other", "initiative"]
    action_available: StrictBool
    interrupts: tuple[Step, ...] | None
    prepared: tuple[Identifier, ...] = ()
    components_available: StrictBool = False

    @root_validator(skip_on_failure=True)
    def distinct_subjects(cls, values):
        subjects = values["subjects"]
        if len({item.instance_id for item in subjects}) != len(subjects):
            raise ValueError("Conflicting facts for one target")
        return values


class Frame(SceneFacts):
    """Explicit, revision-bound facts supplied by a trusted local harness only."""

    revision: Revision


class Block(Enum):
    EFFECT = "unsupported_effect"
    DISCOVERED = "already_discovered"
    RULE = "missing_or_conflicting_rule"
    TARGET = "ambiguous_target"
    GEOMETRY = "unknown_geometry"
    PREREQUISITE = "unmet_prerequisite"
    TIMING = "invalid_timing"
    INTERRUPT = "unsupported_interrupt"


class Stage(Record):
    """Future checkpoint boundary. Test triggers before advancing or applying a cost."""

    step: Step
    slot_level: conint(strict=True, ge=1, le=9) | None = None

    @root_validator(skip_on_failure=True)
    def slot_timing(cls, values):
        if (values["step"] == "pre_cast") != (values["slot_level"] is not None):
            raise ValueError("Only synthetic pre-cast stages budget a slot")
        return values


@dataclass(frozen=True)
class Plan:
    scope: Scope
    revision: int
    character_id: str
    owner_id: int
    interaction_id: int
    instance_id: str
    definition: Definition  # Includes the edition, release, source, version and pre-roll DC.
    modifier: int | None
    stages: tuple[Stage, ...]


def validate(
    state: PlayerState,
    frame: Frame,
    request: Explore | ExploreInstance | CastRequest | CombatAction,
    interaction_id: int,
    *,
    window: Step | None = None
) -> Plan | Block:
    pc = state.character
    if (
        frame.manifest.scope != state.scope
        or frame.manifest.rules != state.rules
        or frame.revision != state.revision
        or frame.owner_id != pc.owner_id
        or frame.character_id != pc.character_id
    ):
        raise Denied()
    if state.pending or not pc.sheet or not pc.hp or pc.sheet.fails == 3 or not frame.can_act:
        return Block.PREREQUISITE
    if frame.turn in ("other", "initiative"):
        return Block.TIMING
    if isinstance(request, (AimedAction, AimedInvocation)):
        subjects = [s for s in frame.subjects if s.instance_id == request.instance_id and s.target == request.target]
    elif isinstance(request, ExploreInstance):
        subjects = [item for item in frame.subjects if item.instance_id == request.instance_id]
    else:
        subjects = [item for item in frame.subjects if item.target == request.target]
    if not subjects:
        return Block.TARGET if isinstance(request, (Explore, ExploreInstance)) else Block.PREREQUISITE
    if len(subjects) != 1:
        return Block.TARGET
    subject = subjects[0]
    if isinstance(subject, (SceneObject, SceneNPC)) and not isinstance(frame.manifest, Catalog):
        return Block.RULE
    spell_id = request.spell_id if isinstance(request, (CastRequest, CombatAction)) else None
    attack_id = request.attack_id if isinstance(request, CombatAction) else None
    rule = select(frame.manifest, subject, spell_id, attack_id)
    if rule is None:
        return Block.RULE
    if rule.interrupts != ((window,) if window else ()) or frame.interrupts != ():
        return Block.INTERRUPT
    if rule.timing == "action" and not frame.action_available:
        return Block.TIMING
    if not subject.eligible or subject.visible is False:
        return Block.PREREQUISITE
    if subject.visible is None or subject.distance is None:
        return Block.GEOMETRY
    if subject.distance > rule.max_distance:
        return Block.PREREQUISITE

    source = pc.sheet.beyond
    if source and source.rules != state.rules:
        return Block.RULE
    if source and attack_id and attack_id not in source.playable:
        return Block.PREREQUISITE
    result = rule.resolution
    modifier = None
    stages = [Stage(step="pre_action")]
    if isinstance(result, Cast):
        if (
            result.spell_id not in (source.playable if source else frame.prepared)
            or not frame.components_available
            or not pc.sheet.slots.get(str(result.level))
        ):
            return Block.PREREQUISITE
        stages.append(Stage(step=result.cost_at, slot_level=result.level))
    elif not isinstance(request, CombatAction):
        from ai_dm.integrations.avrae import Detached

        # Unsupported sheet data must also block automatic discoveries.
        stage = Detached(state)
        if isinstance(result, (Check, Save)):
            modifier = (
                stage.check_modifier(result.skill) if isinstance(result, Check) else stage.save_modifier(result.ability)
            )
            stages.append(Stage(step="roll"))
    if isinstance(request, CombatAction):
        stages.append(Stage(step="roll"))
        if attack_id:
            stages.append(Stage(step="hit"))
        stages.append(Stage(step="damage"))
    stages.append(Stage(step="post_action"))
    return Plan(
        state.scope,
        state.revision,
        pc.character_id,
        pc.owner_id,
        interaction_id,
        subject.instance_id,
        rule,
        modifier,
        tuple(stages),
    )


class Planner:
    def __init__(self, store: "Store", frames: tuple[Frame, ...]):
        self._store = store
        self._frames = tuple(Frame.parse_obj(frame.dict()) for frame in frames)
        manifests = {}
        for frame in self._frames:
            manifest = frame.manifest
            key = (manifest.scope, manifest.rules)
            if manifests.setdefault(key, manifest) != manifest:
                raise ValueError("Conflicting manifests for one campaign pin")

    async def preview(
        self, actor: Actor, expected: Grant, request: Explore | CastRequest, interaction_id: int
    ) -> Plan | Block:
        grant = await authorize(self._store.authority, actor, "dm")
        if grant != expected or type(interaction_id) is not int or not 0 < interaction_id < 2**63:
            raise Denied()
        if type(request) not in (Explore, CastRequest):
            raise Denied()
        request = type(request).parse_obj(request.dict())
        scope = Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id)
        state = await self._store.read_for_plan(actor, scope, interaction_id)
        pc = state.character
        if (
            state.scope != scope
            or state.revision != grant.revision
            or pc.character_id != grant.character_id
            or pc.owner_id != actor.user_id
        ):
            raise Denied()
        matches = [
            frame
            for frame in self._frames
            if frame.manifest.scope == scope
            and frame.manifest.rules == state.rules
            and frame.revision == state.revision
            and frame.character_id == pc.character_id
            and frame.owner_id == pc.owner_id
        ]
        if len(matches) != 1:
            return Block.RULE
        return validate(state, matches[0], request, interaction_id)
