"""Bounded synthetic inventory. Only trusted local provisioning supplies item definitions."""

from typing import Literal

from pydantic import Field, StrictBool, conint, root_validator

from ai_dm.database.models import Coins, DiscordId, Entry, Identifier, Quantity, Record, Revision, Rules, Scope
from ai_dm.permissions import Denied

Amount = conint(strict=True, gt=0, lt=2**31)


class Owner(Record):
    scope: Scope
    character_id: Identifier
    owner_id: DiscordId

    def query(self) -> dict:
        return {**self.scope.query(), "character_id": self.character_id, "owner_id": self.owner_id}


class Item(Owner):
    """One immutable definition pin per instance. Only ammunition and consumables stack."""

    instance_id: Identifier
    rules: Rules
    definition_id: Identifier
    version: Identifier
    kind: Literal["arrows", "torches", "consumable", "container", "gear"]
    quantity: Amount
    slot: Identifier | None = None
    equipped: StrictBool = False
    attunable: StrictBool = False
    attuned: StrictBool = False
    max_charges: Quantity = 0
    charges: Quantity = 0
    container_id: Identifier | None = None
    offered: StrictBool = True

    @root_validator(skip_on_failure=True)
    def consistent(cls, v):
        if v["kind"] in ("gear", "container") and v["quantity"] != 1:
            raise ValueError("Unique items cannot stack")
        if v["kind"] != "gear" and (v["slot"] or v["attunable"] or v["max_charges"]):
            raise ValueError("Only gear supports equipment, attunement and charges")
        if v["charges"] > v["max_charges"] or (v["attuned"] and not v["attunable"]):
            raise ValueError("Invalid charge or attunement state")
        if v["equipped"] and (not v["slot"] or v["container_id"]):
            raise ValueError("Invalid equipment state")
        if v["offered"] and (v["equipped"] or v["attuned"] or v["container_id"]):
            raise ValueError("Unclaimed loot cannot be in use")
        return v


class Claim(Record):
    kind: Literal["claim"]
    instance_id: Identifier


class Toggle(Record):
    kind: Literal["equip", "unequip", "attune", "unattune"]
    instance_id: Identifier


class Move(Record):
    kind: Literal["move"]
    instance_id: Identifier
    container_id: Identifier | None = Field(...)


class Spend(Record):
    kind: Literal["consume", "use_charge"]
    instance_id: Identifier
    amount: Amount


class Transfer(Record):
    kind: Literal["transfer"]
    instance_id: Identifier
    amount: Amount
    recipient: Owner


class Payment(Record):
    kind: Literal["pay"]
    denomination: Literal["pp", "gp", "ep", "sp", "cp"]
    amount: Amount
    recipient: Owner | None = None  # Absent for an exact-denomination expenditure.


Change = Claim | Toggle | Move | Spend | Transfer | Payment


class Request(Owner):
    rules: Rules
    revision: Revision
    interaction_id: DiscordId
    change: Change = Field(discriminator="kind")


class InventoryEntry(Entry):
    change: Change = Field(discriminator="kind")
    original: Item | None = Field(...)  # Historical definition, balances and ownership, even on full consumption.


def validate_pack(items: dict[str, Item]) -> None:
    """Check the whole owned graph, including after each proposed replacement."""
    slots = [item.slot for item in items.values() if item.equipped]
    if len(slots) != len(set(slots)) or sum(item.attuned for item in items.values()) > 3:
        raise Denied()
    checked = set()
    for item in items.values():
        path = {item.instance_id}
        while item.container_id is not None and item.instance_id not in checked:
            parent = items.get(item.container_id)
            if parent is None or parent.kind != "container" or parent.instance_id in path:
                raise Denied()
            path.add(parent.instance_id)
            item = parent
        checked.update(path)


def update_item(item: Item, change: Claim | Toggle | Move | Spend | Transfer) -> Item | None:
    """Replace, or remove a spent/transferred stack. Check container dependencies on the resulting pack."""
    if item.offered != isinstance(change, Claim) or item.instance_id != change.instance_id:
        raise Denied()
    data = item.dict()
    if isinstance(change, Claim):
        data["offered"] = False
    elif isinstance(change, Toggle):
        field = "equipped" if change.kind in ("equip", "unequip") else "attuned"
        data[field] = change.kind in ("equip", "attune")
    elif isinstance(change, Move):
        data["container_id"] = change.container_id
    elif isinstance(change, Spend) and change.kind == "use_charge":
        if change.amount > item.charges or (item.attunable and not item.attuned):
            raise Denied()
        data["charges"] -= change.amount
    else:
        if isinstance(change, Spend) and item.kind not in ("arrows", "torches", "consumable"):
            raise Denied()
        if item.equipped or item.attuned or change.amount > item.quantity:
            raise Denied()
        if change.amount == item.quantity:
            return None
        data["quantity"] -= change.amount
    if data == item.dict():
        raise Denied()
    return Item.parse_obj(data)


def adjust(coins: Coins, denomination: str, delta: int) -> Coins:
    data = coins.dict()
    data[denomination] += delta
    if not 0 <= data[denomination] < 2**31:
        raise Denied()
    return Coins(**data)
