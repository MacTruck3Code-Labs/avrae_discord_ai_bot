"""Inventory participation in the existing campaign transaction. No standalone spend or recharge."""

from ai_dm.automation import Balance, Conduit
from ai_dm.database.inventory import owned
from ai_dm.database.schema import Conflict
from ai_dm.inventory import Item, Owner, Spend, update_item
from ai_dm.permissions import Denied


async def _pack(db, campaign, pc, session):
    owner = Owner(scope=campaign.scope, character_id=pc.character_id, owner_id=pc.owner_id)
    return await owned(db, owner, campaign, session)


async def payment(db, campaign, engine, session) -> Balance | None:
    release = engine.scene.automation
    recipe = release.lookup(engine.root.request)
    pc = engine.players[engine.root.character_id].character
    items = await _pack(db, campaign, pc, session)
    candidates = [i for i in items.values() if release.matches(recipe, i) and i.equipped]
    if len(candidates) != 1:
        return None
    item = candidates[0]
    if not item.charges or (recipe.effect.attunement and not item.attuned):
        return None
    after = update_item(item, Spend(kind="use_charge", amount=1, instance_id=item.instance_id))
    return Balance(before=item, after=after, event=None)


async def recharge(db, campaign, engine, session) -> tuple[Balance, ...]:
    # Only a verified handoff consumes a scheduled start marker. A paused NPC activation cannot fire it.
    release = engine.scene.automation
    pc = engine.players[engine.scene.turns.active.character_id].character
    items = None
    changes = []
    for recipe in release.package.recipes:
        effect = recipe.effect
        if not isinstance(effect, Conduit) or effect.recharge not in engine.progress.expired:
            continue
        if effect.recharge.character_id != pc.character_id or effect.recharge.round_num != engine.scene.turns.round_num:
            raise Denied()
        if items is None:
            items = await _pack(db, campaign, pc, session)
        for item in items.values():
            if release.matches(recipe, item) and item.charges < item.max_charges:
                if len(changes) >= 32:
                    raise Denied()
                charges = min(item.max_charges, item.charges + effect.restore)
                after = Item(**{**item.dict(), "charges": charges})
                changes.append(Balance(before=item, after=after, event=effect.recharge))
    return tuple(changes)


async def write(db, changes: tuple[Balance, ...], session) -> None:
    for change in changes:
        result = await db.dm_inventory.update_one(
            change.before.dict(), {"$set": {"charges": change.after.charges}}, session=session
        )
        if result.modified_count != 1:
            raise Conflict()


async def recheck(db, campaign, engine, session) -> None:
    if not engine.balances:
        return
    pc = engine.players[engine.balances[0].after.character_id].character
    items = await _pack(db, campaign, pc, session)
    for change in engine.balances:
        if items.get(change.after.instance_id) != change.after:
            raise Denied()
