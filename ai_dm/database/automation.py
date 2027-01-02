"""Inventory participation in the existing campaign transaction. No standalone spend or recharge."""

from ai_dm.automation import Balance, Conduit
from ai_dm.database.inventory import owned_with_history
from ai_dm.database.schema import Conflict
from ai_dm.inventory import Item, Owner, Spend, update_item
from ai_dm.permissions import Denied


async def conduits(db, campaign, pc, release, session):
    """Only a recipe enabled both at acquisition and now can spend or restore charges."""
    from ai_dm.database.releases import published_version

    owner = Owner(scope=campaign.scope, character_id=pc.character_id, owner_id=pc.owner_id)
    items, history = await owned_with_history(db, owner, campaign, session)
    recipes = {r.candidate.candidate_id: r for r in release.enabled if isinstance(r.effect, Conduit)}
    eligible, verified = {}, set()
    for item in items.values():
        recipe = recipes.get(item.definition_id)
        if not recipe or not release.matches(recipe, item):
            continue
        if item.rules != campaign.rules:
            origin = history[item.rules]
            if origin == "empty" or not origin.automation:
                continue
            book = origin.automation
            if book.package != item.version or recipe.candidate.section in book.exclude:
                continue
            if item.rules not in verified:
                publication = await published_version(db, campaign, origin.host, book.version, session)
                if not publication or publication.approval.payload.package != release.package:
                    raise Denied()
                verified.add(item.rules)
        eligible[item.instance_id] = item
    return eligible


async def payment(db, campaign, engine, session) -> Balance | None:
    release = engine.scene.automation
    recipe = release.lookup(engine.root.request)
    if not recipe or not isinstance(recipe.effect, Conduit):
        return None
    pc = engine.players[engine.root.character_id].character
    items = await conduits(db, campaign, pc, release, session)
    return payment_for(recipe, tuple(items.values()))


def payment_for(recipe, items: tuple[Item, ...]) -> Balance | None:
    """Use the same validated eligible pack for preview and transactional payment."""
    candidates = [i for i in items if i.definition_id == recipe.candidate.candidate_id and i.equipped]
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
    for recipe in release.enabled:
        effect = recipe.effect
        if not isinstance(effect, Conduit) or effect.recharge not in engine.progress.expired:
            continue
        if effect.recharge.character_id != pc.character_id or effect.recharge.round_num != engine.scene.turns.round_num:
            raise Denied()
        if items is None:
            items = await conduits(db, campaign, pc, release, session)
        for item in items.values():
            if item.definition_id == recipe.candidate.candidate_id and item.charges < item.max_charges:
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
    items = await conduits(db, campaign, pc, engine.scene.automation, session)
    for change in engine.balances:
        if items.get(change.after.instance_id) != change.after:
            raise Denied()
