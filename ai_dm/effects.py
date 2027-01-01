"""Ordered, mandatory effects for the synthetic patrol. No optional spending or targeting."""

from typing import Literal

from pydantic import StrictBool, conint

from ai_dm.database.models import Identifier, Quantity, Record
from ai_dm.initiative import Effects, Pulse, Tactics
from ai_dm.permissions import Denied


class Change(Record):
    pc: Identifier
    source: Identifier
    kind: Literal["fire", "piercing", "force", "lightning", "heal", "buffer", "death"]
    amount: Quantity
    hp: Quantity
    temp_hp: Quantity
    successes: conint(strict=True, ge=0, le=3)
    fails: conint(strict=True, ge=0, le=3)
    lost: StrictBool
    visible: Literal["fell", "revived", "died"] | None


def record(engine, before, source, kind, amount, lost=False):
    pc = before.character_id
    after = engine.players[pc].character
    sheet = after.sheet
    visible = None
    if before.hp and sheet.fails == 3:
        visible = "died"
    elif before.hp and not after.hp:
        visible = "fell"
    elif not before.hp and after.hp:
        visible = "revived"
    engine.changes.append(
        Change(
            pc=pc,
            source=source,
            kind=kind,
            amount=amount,
            hp=after.hp,
            temp_hp=sheet.temp_hp,
            successes=sheet.successes,
            fails=sheet.fails,
            lost=lost,
            visible=visible,
        )
    )


def damage(engine, pc, raw, element, critical, source, turns):
    stage = engine.stage(pc)
    before = engine.players[pc].character if pc in engine.players else None
    amount = stage.take_damage(raw, element, critical, turns)
    engine.save(pc, stage)
    if before is None:
        return amount
    profile = engine.scene.turns.reactions
    held = profile.ready(pc) if isinstance(profile, Tactics) else None
    lost = False
    if held and amount:
        dropped = not engine.players[pc].character.hp
        if not dropped and held.concentrating:
            dc = max(10, amount // 2)
            if engine.modern:
                dc = min(30, dc)
            dropped = engine.test(pc, "concentration", dc, turns) < dc
        if dropped:
            engine.drop_ready(pc)
            lost = held.concentrating
    if isinstance(profile, Effects):
        record(engine, before, source, element, amount, lost)
    return amount


def boundary(engine, due, *, incoming):
    """Expire in priority order. Later pulses see the results of earlier ones."""
    turns = engine.scene.turns
    pc = turns.active.character_id
    # Avrae has already expired the incoming effects at cursor handoff. Reconstruct
    # their within-boundary order locally, never persisting a stale start event.
    if incoming:
        turns = turns.copy(update={"events": (*turns.events, *due)})
    for event in due:
        if event.character_id != pc:
            raise Denied()
        turns = turns.copy(update={"events": tuple(e for e in turns.events if e != event)})
        before = engine.players[pc].character
        if not isinstance(event, Pulse) or before.sheet.fails == 3:
            continue
        if event.kind in ("buffer", "heal"):
            stage = engine.stage(pc)
            stage.restore_hp(event.amount, temporary=event.kind == "buffer")
            engine.save(pc, stage)
            after = engine.players[pc].character
            amount = after.hp - before.hp + after.sheet.temp_hp - before.sheet.temp_hp
            record(engine, before, event.event_id, event.kind, amount)
        else:
            if event.kind == "hazard" and before.hp and not turns.has(pc, "incapacitated"):
                if engine.test(pc, "perception", 12, turns) >= 12:
                    continue
            damage(engine, pc, event.amount, "fire", False, event.event_id, turns)
    if not incoming:
        engine.turns(events=turns.events)
        return
    before = engine.players[pc].character
    if not before.hp and before.sheet.fails < 3 and before.sheet.successes < 3:
        engine.test(pc, "death", 10, turns)
        record(engine, before, "start", "death", 0)


def observable(entry, scene):
    from ai_dm.tactics import shared

    messages = {
        "fell": " A party member falls unconscious.",
        "revived": " A party member regains consciousness.",
        "died": " A party member falls still.",
    }
    # A failed save while already unconscious has no public mechanical tell.
    return "".join(messages[c.visible] for c in entry.changes if c.visible and shared(scene, c.pc))


def receipt(entry, pc):
    mine = [c for c in entry.changes if c.pc == pc]
    if not mine:
        return ""
    last = mine[-1]
    damage = sum(c.amount for c in mine if c.kind in ("fire", "lightning", "piercing", "force"))
    text = f" You took {damage} damage." if damage else ""
    text += f" You have {last.hp} HP and {last.temp_hp} temporary HP."
    if not last.hp:
        if last.fails == 3:
            text += " You died."
        elif last.successes == 3:
            text += " You are stable."
        else:
            text += f" Death saves with {last.successes} successes and {last.fails} failures."
    if any(c.lost and not c.hp for c in mine):
        text += " You lost concentration."
    return text
