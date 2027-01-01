"""Deterministic checks on detached values. No random draws, activation pins, scenes or I/O."""

from typing import Literal

from ai_dm.automation import Balance, Burst, Conduit, Package, Recipe, Sentry
from ai_dm.combat import CombatEntry, Target, costs
from ai_dm.database.models import Record
from ai_dm.exploration import ExplorationEntry
from ai_dm.intent import Invocation
from ai_dm.inventory import Item, Spend, update_item
from ai_dm.rules import Definition, Subject


class Trial(Record):
    outcome: Literal["saved", "hit", "survived", "defeated", "passed", "failed"]
    amount: int
    remaining: int | None = None


def _checkpoint(scope, definition, total):
    return dict(
        scope=scope,
        rules=definition.rules,
        revision=0,
        committed_revision=1,
        actor_id=1,
        interaction_id=1,
        character_id="same",
        phase=dict(action_id="simulation", phase_id="result"),
        waiting=False,
        hp=30,
        definition=definition,
        subject=Subject(
            target=definition.target,
            instance_id=definition.instance_id or "shelf",
            eligible=True,
            visible=True,
            distance=5,
            discretionary_allowed=False,
        ),
        rolls=total,
    )


def check_trial(scope, definition: Definition) -> Trial:
    result = ExplorationEntry(
        **_checkpoint(scope, definition, [dict(roll_id="investigation", total=12)]),
        costs=(),
        scene_id="study",
        faces=(10,),
        modifier=2,
        effects=(),
        discoveries=(),
    )
    return Trial(outcome="passed" if result.success else "failed", amount=12)


def _charge(package, recipe):
    effect, row = recipe.effect, recipe.candidate
    before = Item(
        scope=package.scope,
        rules=package.rules,
        character_id="same",
        owner_id=1,
        definition_id=row.candidate_id,
        version=package.digest,
        instance_id="test",
        quantity=1,
        kind="gear",
        slot=effect.slot,
        equipped=True,
        offered=False,
        attunable=effect.attunement,
        attuned=effect.attunement,
        charges=row.facts.charges,
        max_charges=row.facts.charges,
    )
    spent = update_item(before, Spend(kind="use_charge", amount=1, instance_id="test"))
    Balance(before=before, after=spent, event=None)
    restored = min(before.max_charges, spent.charges + effect.restore)
    Balance(before=spent, after=Item(**dict(spent.dict(), charges=restored)), event=effect.recharge)
    return spent.charges


def effect_trial(package: Package, recipe: Recipe) -> Trial:
    """Exercise real receipt validation with fixed faces, and real detached HP or inventory transitions."""
    if isinstance(recipe.effect, Sentry):
        from ai_dm.integrations.avrae import PatrolActor

        actor = PatrolActor(recipe.creature())
        actor.take_damage(6, "piercing", False, None)
        if actor.hp != max(0, recipe.candidate.facts.hp - 6):
            raise ValueError("Unexpected patrol damage")
        return Trial(outcome="survived" if actor.hp else "defeated", amount=6, remaining=actor.hp)

    definition = package.definition(recipe)
    casting = isinstance(recipe.effect, Burst)
    request = Invocation(kind="import_spell" if casting else "import_item", key=recipe.key, target=definition.target)
    target = Target(
        instance_id=definition.instance_id,
        hp=30,
        ac=14,
        dex_save=2,
        from_center=0,
        eligible=True,
        resist=(),
        effects=(),
    )
    if casting:
        rolls = [dict(roll_id="fire", total=24), dict(roll_id="save:0", total=15)]
        faces = ((3,) * 8, (13,))
        damage, outcome = 12, "saved"
    else:
        rolls = [dict(roll_id="attack", total=16), dict(roll_id="lightning", total=6)]
        faces = ((11,), (6,))
        damage, outcome = 6, "hit"
    result = CombatEntry(
        **_checkpoint(package.scope, definition, rolls),
        encounter_id=package.encounter_id,
        request=request,
        affected=(target,),
        faces=faces,
        dc_or_bonus=15 if casting else 5,
        costs=costs(definition),
        impacts=[dict(instance_id=target.instance_id, damage=damage, outcome=outcome, hp=target.hp - damage)],
    )
    remaining = _charge(package, recipe) if isinstance(recipe.effect, Conduit) else result.impacts[0].hp
    return Trial(outcome=outcome, amount=result.impacts[0].damage, remaining=remaining)
