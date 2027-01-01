"""Inventory reads and writes within the caller's authenticated campaign transaction."""

from typing import Literal

from ai_dm.database.models import Activation, CampaignState, Character, Cost, Phase, Rules, Scope
from ai_dm.database.schema import Conflict
from ai_dm.inventory import (
    Claim,
    InventoryEntry,
    Item,
    Owner,
    Payment,
    Request,
    Spend,
    Transfer,
    adjust,
    update_item,
    validate_pack,
)
from ai_dm.permissions import Denied


Origin = Activation | Literal["empty"]


async def _origin(db, campaign: CampaignState, rules: Rules, session) -> Origin:
    """Prove the exact earlier campaign pin, including the empty manifest before first activation."""
    from ai_dm.database.releases import Change

    if not campaign.settings or rules.edition != campaign.rules.edition:
        raise Denied()
    empty = rules.release_id == f"empty-{rules.edition}-v1"
    match = {"before": "empty"} if empty else {"release_id": rules.release_id}
    row = await db.dm_content_changes.find_one({**campaign.scope.query(), **match}, {"_id": 0}, session=session)
    if not row:
        raise Denied()
    audit = Change.parse_obj(row)
    if audit.scope != campaign.scope or audit.campaign_revision > campaign.revision or audit.after == "empty":
        raise Denied()
    if empty:
        if audit.before != "empty" or audit.after.edition != rules.edition:
            raise Denied()
        return "empty"
    if audit.after.rules != rules:
        raise Denied()
    return audit.after


async def owned_with_history(
    db, owner: Owner, campaign: CampaignState, session
) -> tuple[dict[str, Item], dict[Rules, Origin]]:
    """Validate the whole container graph. An old rules pin proves custody, never permission to use a recipe."""
    if owner.scope != campaign.scope:
        raise Denied()
    items, history = {}, {}
    cursor = db.dm_inventory.find({**owner.query(), "offered": False}, {"_id": 0}, session=session)
    async for row in cursor:
        item = Item.parse_obj(row)
        if item.scope != campaign.scope or item.offered or item.instance_id in items:
            raise Denied()
        if item.owner_id != owner.owner_id or item.character_id != owner.character_id:
            raise Denied()
        if item.rules != campaign.rules and item.rules not in history:
            history[item.rules] = await _origin(db, campaign, item.rules, session)
        items[item.instance_id] = item
    validate_pack(items)
    return items, history


async def owned(db, owner: Owner, campaign: CampaignState, session) -> dict[str, Item]:
    items, _ = await owned_with_history(db, owner, campaign, session)
    return items


async def recipient_pc(db, request: Request, recipient: Owner, session) -> Character:
    if recipient.scope != request.scope or recipient.character_id == request.character_id:
        raise Denied()
    row = await db.dm_character_state.find_one(recipient.query(), {"_id": 0}, session=session)
    if not row or Scope.parse_obj(row.pop("scope")) != request.scope:
        raise Denied()
    pc = Character.parse_obj(row)
    if not pc.sheet or pc.owner_id != recipient.owner_id or pc.character_id != recipient.character_id:
        raise Denied()
    return pc


async def payment(db, request: Request, pc: Character, change: Payment, session) -> None:
    changes = [(request, pc, -change.amount)]
    if change.recipient:
        other = await recipient_pc(db, request, change.recipient, session)
        changes.append((change.recipient, other, change.amount))
    for owner, character, delta in changes:
        coins = adjust(character.sheet.coinpurse, change.denomination, delta)
        result = await db.dm_character_state.update_one(
            owner.query(), {"$set": {"sheet.coinpurse": coins.dict()}}, session=session
        )
        if result.matched_count != 1:
            raise Conflict()


async def item_change(db, request: Request, campaign: CampaignState, session) -> Item:
    change = request.change
    items = await owned(db, request, campaign, session)
    query = {**request.query(), "instance_id": change.instance_id, "offered": isinstance(change, Claim)}
    if isinstance(change, Claim):
        row = await db.dm_inventory.find_one(query, {"_id": 0}, session=session)
        if not row:
            raise Denied()
        original = Item.parse_obj(row)
        if original.scope != request.scope or original.rules != request.rules or original.query() != request.query():
            raise Denied()
    else:
        original = items.pop(change.instance_id, None)
        if original is None:
            raise Denied()
    if original.rules != request.rules:
        raise Denied()  # A generic inventory edit cannot migrate an old pin.
    replacement = update_item(original, change)
    if replacement:
        items[replacement.instance_id] = replacement
    validate_pack(items)
    if isinstance(change, Transfer):
        await recipient_pc(db, request, change.recipient, session)
        # Preserve identity on whole transfers. A split is a fresh, deterministic instance.
        moved = Item.parse_obj({
            **original.dict(),
            **change.recipient.dict(),
            "instance_id": f"split:{request.interaction_id}" if replacement else original.instance_id,
            "quantity": change.amount,
            "container_id": None,
        })
        if replacement:
            await db.dm_inventory.insert_one(moved.dict(), session=session)
        else:
            replacement = moved
    if replacement:
        result = await db.dm_inventory.replace_one(query, replacement.dict(), session=session)
        if result.matched_count != 1:
            raise Conflict()
    else:
        result = await db.dm_inventory.delete_one(query, session=session)
        if result.deleted_count != 1:
            raise Conflict()
    return original


async def apply(db, request: Request, campaign: CampaignState, pc: Character, session) -> InventoryEntry:
    change = request.change
    original = None
    costs = ()
    if isinstance(change, Payment):
        await payment(db, request, pc, change, session)
        costs = (Cost(resource_id=change.denomination, amount=change.amount),)
    else:
        original = await item_change(db, request, campaign, session)
        if isinstance(change, (Spend, Transfer)):
            costs = (Cost(resource_id=original.instance_id, amount=change.amount),)
    return InventoryEntry(
        scope=campaign.scope,
        rules=campaign.rules,
        revision=campaign.revision,
        committed_revision=campaign.revision + 1,
        character_id=pc.character_id,
        actor_id=pc.owner_id,
        interaction_id=request.interaction_id,
        phase=Phase(action_id=f"inventory:{request.interaction_id}", phase_id=change.kind),
        waiting=False,
        hp=pc.hp,
        rolls=(),
        costs=costs,
        change=change,
        original=original,
    )
