"""One reviewed Avrae export, bound to one associated campaign PC and rules release."""

from typing import Literal

from pydantic import StrictBool, conint, constr, validator

from ai_dm.database.models import (
    Beyond,
    CampaignState,
    Character,
    Counter,
    CounterName,
    DiscordId,
    Entry,
    Identifier,
    Label,
    Level,
    LocalSheet,
    Phase,
    Quantity,
    Record,
    Revision,
    Rules,
    SheetName,
    SlotCount,
    SlotLevel,
    SourceId,
    Stats,
)
from ai_dm.inventory import Owner
from ai_dm.permissions import Denied, OperatorRole


Digest = constr(strict=True, regex=r"^[0-9a-f]{64}\Z")


class Approval(Owner):
    """Trusted host review, supplied separately from untrusted player bytes."""

    rules: Rules
    upstream: SourceId
    previous_version: Revision
    version: Revision
    sha256: Digest
    rights_ref: Identifier
    progression_rule: Identifier
    hp_gain: Quantity
    slot_gains: dict[SlotLevel, SlotCount]
    counter_gains: dict[CounterName, Quantity]
    features: tuple[Label, ...]
    playable: tuple[Literal["fireball", "spark_lance"], ...]

    @validator("slot_gains", "counter_gains", pre=True)
    def gains(cls, value):
        if not isinstance(value, dict) or len(value) > 32 or not all(value.values()):
            raise ValueError("Only explicit positive gains")
        return value


class Definition(Record):
    beyond: Beyond
    name: SheetName
    stats: Stats
    proficiencies: tuple[Identifier, ...]
    ac: conint(strict=True, ge=0, le=100)
    max_hp: conint(strict=True, ge=1, lt=2**31)
    max_slots: dict[SlotLevel, SlotCount]
    maxima: dict[CounterName, Quantity]


class Candidate(Record):
    approval: Approval
    host_id: DiscordId
    format: Literal["avrae-beyond-v19"]
    definition: Definition


class Review(Record):
    level_cap: Level
    allow_multiclass: StrictBool
    candidate: Candidate
    before: Character
    after: Character
    revision: Revision
    preview_id: DiscordId
    diff: tuple[str, ...]


class RefreshEntry(Entry):
    review: Review


class ConflictError(ValueError):
    """Safe, fixed messages only. Never include validation exceptions or source prose."""


def gains(old: dict, new: dict) -> dict:
    return {
        key: new.get(key, 0) - old.get(key, 0) for key in old.keys() | new.keys() if new.get(key, 0) != old.get(key, 0)
    }


def reconcile(campaign: CampaignState, pc: Character, candidate: Candidate) -> Character:
    from ai_dm.integrations.avrae import import_local

    a, definition = candidate.approval, candidate.definition
    sheet = pc.sheet
    old = sheet and sheet.beyond
    new = definition.beyond
    if (
        not old
        or campaign.pending
        or campaign.role(candidate.host_id) != OperatorRole.HOST
        or (a.scope, a.owner_id, a.character_id) != (campaign.scope, pc.owner_id, pc.character_id)
        or not campaign.rules == a.rules == old.rules == new.rules
        or not old.upstream == a.upstream == new.upstream
        or old.version != a.previous_version
        or not old.version < a.version == new.version
        or new.features != a.features
        or new.playable != a.playable
    ):
        raise Denied()
    if (
        new.level > campaign.level_cap
        or new.level - old.level not in (0, 1)
        or any(new.classes.get(key, 0) < level for key, level in old.classes.items())
        or (not campaign.allow_multiclass and len(new.classes) > 1 and new.classes.keys() != old.classes.keys())
    ):
        raise ConflictError("Class change or level exceeds campaign policy.")
    if not pc.hp or sheet.fails == 3 or definition.name != sheet.name:
        raise ConflictError("Resolve the character identity or health conflict before refreshing.")
    maxima = {c.name: c.maximum for c in sheet.counters}
    if old.counter_ids != new.counter_ids or maxima.keys() != definition.maxima.keys():
        raise ConflictError("Added, removed or remapped counters require separate resolution.")
    # No implicit level table. Require the host's exact per-level deltas for this export and release.
    if (
        definition.max_hp - sheet.max_hp != a.hp_gain
        or gains(sheet.max_slots, definition.max_slots) != a.slot_gains
        or gains(maxima, definition.maxima) != a.counter_gains
        or (old.level == new.level and (a.hp_gain or a.slot_gains or a.counter_gains))
        or (new.level > old.level and not a.hp_gain)
    ):
        raise ConflictError("HP, slot or counter capacity conflicts with the approved progression rule.")
    slots = {k: sheet.slots.get(k, 0) + a.slot_gains.get(k, 0) for k in definition.max_slots}
    counters = [
        Counter(name=c.name, maximum=definition.maxima[c.name], value=c.value + a.counter_gains.get(c.name, 0))
        for c in sheet.counters
    ]
    updated = LocalSheet(
        **{**sheet.dict(), **definition.dict(exclude={"maxima"}), "slots": slots, "counters": counters}
    )
    staged = Character(character_id=pc.character_id, owner_id=pc.owner_id, hp=pc.hp + a.hp_gain, staged=updated)
    return import_local(staged)


def fields(pc: Character) -> dict[str, str]:
    sheet = pc.sheet
    source = sheet.beyond

    def show(value):
        return "unknown" if value is None else str(value)

    result = {
        "Level": str(source.level),
        "Classes": ", ".join(f"{k} {v}" for k, v in sorted(source.classes.items())),
        "HP": f"{pc.hp}/{sheet.max_hp}",
        "AC": str(sheet.ac),
        "Proficiency": f"{sheet.stats.prof_bonus:+}",
        "Proficiencies": ", ".join(sheet.proficiencies),
        "Casting DC / attack / modifier": f"{show(source.dc)} / {show(source.sab)} / {show(source.spell_mod)}",
    }
    for key, value in sheet.stats.dict(exclude={"prof_bonus"}).items():
        result[key.title()] = f"{value} ({value // 2 - 5:+})"
    for key, maximum in sheet.max_slots.items():
        if maximum:
            result[f"Slots L{key}"] = f"{sheet.slots[key]}/{maximum}"
    for counter in sheet.counters:
        result[f"Counter {counter.name}"] = f"{counter.value}/{counter.maximum}"
    for spell in source.spells:
        status = "prepared" if spell.prepared else "unprepared"
        match = "matched" if spell.strict else "unmatched"
        result[f"Known spell {spell.name}"] = (
            f"{status}, {match}, L{show(spell.level)}, DC {show(spell.dc)}, "
            f"attack {show(spell.sab)}, mod {show(spell.mod)}"
        )
    for category, labels in (
        ("Attack", source.attacks),
        ("Action", source.actions),
        ("Feat/feature", source.features),
        ("Playable", source.playable),
    ):
        for name in labels:
            result[f"{category} {name}"] = "yes"
    return result


def review(campaign: CampaignState, pc: Character, candidate: Candidate, preview_id: int) -> Review:
    after = reconcile(campaign, pc, candidate)
    old, new = fields(pc), fields(after)
    changes = tuple(
        f"{k} • {old.get(k) or '—'} → {new.get(k) or '—'}"
        for k in sorted(old.keys() | new.keys())
        if old.get(k) != new.get(k)
    )
    if not changes:
        raise ConflictError("No supported character changes. Native resource totals are ignored.")
    if sum(len(line) + 1 for line in changes) > 8000:
        raise ConflictError("Too many changes for a complete private review. Ask the host for help.")
    return Review(
        level_cap=campaign.level_cap,
        allow_multiclass=campaign.allow_multiclass,
        candidate=candidate,
        before=pc,
        after=after,
        revision=campaign.revision,
        preview_id=preview_id,
        diff=changes,
    )


def receipt(plan: Review, interaction_id: int) -> RefreshEntry:
    pc = plan.after
    return RefreshEntry(
        scope=plan.candidate.approval.scope,
        rules=pc.sheet.beyond.rules,
        revision=plan.revision,
        committed_revision=plan.revision + 1,
        actor_id=pc.owner_id,
        character_id=pc.character_id,
        interaction_id=interaction_id,
        phase=Phase(action_id=f"refresh:{plan.preview_id}", phase_id="confirm"),
        waiting=False,
        hp=pc.hp,
        rolls=(),
        costs=(),
        review=plan,
    )
