"""Closed wire objects for one private player exchange. No storage or execution contracts."""

from typing import Literal

from pydantic import StrictBool, conint, constr, root_validator

from ai_dm.adventure import Label as FeatureLabel
from ai_dm.database.models import Identifier, Label, Quantity, Revision, SheetName, SlotCount
from ai_dm.exploration import ClueText
from ai_dm.integrations.tool_calls import ToolPayload
from ai_dm.party_map import Label as Marker
from ai_dm.rules import Layer, RuleTitle
from ai_dm.spatial import Cell

Ref = constr(strict=True, min_length=24, max_length=24, regex=r"^[0-9a-f]{24}$")
Offset = conint(strict=True, ge=0, le=65535)


class Empty(ToolPayload):
    pass


class Page(ToolPayload):
    offset: Offset = 0


class Actions(Page):
    group: Literal["actions", "movement", "world"] = "actions"


class Search(Page):
    mode: Literal["id", "title"]
    query: Identifier | RuleTitle


class Proposal(ToolPayload):
    """Select a whole option returned by legal_actions. No additional parameters."""

    action_ref: Ref


class Result(ToolPayload):
    audience: Literal["owner"] = "owner"
    revision: Revision
    edition: Literal["2014", "2024"]
    release_ref: Ref
    status: Literal["ok", "unavailable"] = "ok"


class Listing(Result):
    next_offset: Offset | None = None

    @root_validator(skip_on_failure=True)
    def bounded(cls, values):
        if len(values["entries"]) > 8:
            raise ValueError("oversized page")
        return values


class Character(Result):
    source: Literal["sheet"] = "sheet"
    name: SheetName
    hp: Quantity
    max_hp: Quantity
    temp_hp: Quantity
    ac: Quantity


class Item(ToolPayload):
    ref: Ref
    content_ref: Ref | None
    kind: Literal["arrows", "torches", "consumable", "container", "gear"]
    quantity: Quantity
    equipped: StrictBool
    charges: Quantity
    release_ref: Ref


class Inventory(Listing):
    source: Literal["owned_inventory"] = "owned_inventory"
    entries: tuple[Item, ...]


class Slots(ToolPayload):
    level: conint(strict=True, ge=1, le=9)
    remaining: SlotCount
    maximum: SlotCount


class Spell(ToolPayload):
    ref: Ref
    name: Label
    prepared: StrictBool
    level: conint(strict=True, ge=0, le=9) | None


class Spellbook(Listing):
    source: Literal["sheet", "encounter", "slots_only"]
    slots: tuple[Slots, ...]
    entries: tuple[Spell, ...]


class Subject(ToolPayload):
    ref: Ref
    label: Label | FeatureLabel
    distance_ft: Quantity | None


class Location(Listing):
    source: Literal["scene", "encounter", "none"]
    location_ref: Ref | None
    entries: tuple[Subject, ...]


class Combat(Result):
    source: Literal["encounter"] = "encounter"
    own_turn: StrictBool | None = None
    round_number: Quantity | None = None
    action_remaining: StrictBool | None = None
    bonus_remaining: StrictBool | None = None
    movement_ft: Quantity | None = None


class Position(ToolPayload):
    ref: Ref
    label: Marker
    cell: Cell


class Positions(Listing):
    source: Literal["party_map"] = "party_map"
    entries: tuple[Position, ...]


class Citation(ToolPayload):
    definition_id: Identifier
    version: Identifier
    title: RuleTitle
    source_id: Identifier
    source_revision: Identifier
    page: Quantity
    layer: Layer


class Rules(Listing):
    source: Literal["player_catalog"] = "player_catalog"
    entries: tuple[Citation, ...]


class ContentEntry(ToolPayload):
    ref: Ref
    kind: Literal["spell", "item"]
    title: RuleTitle
    definition_id: Identifier
    page: Quantity


class Content(Listing):
    source: Literal["active_catalog"] = "active_catalog"
    entries: tuple[ContentEntry, ...]


class Discovery(ToolPayload):
    ref: Ref
    text: ClueText


class History(Listing):
    source: Literal["owner_discoveries"] = "owner_discoveries"
    entries: tuple[Discovery, ...]


class Here(ToolPayload):
    location_ref: Ref


class Focus(Here):
    subject_ref: Ref


class Context(Listing):
    source: Literal["scene", "encounter"]
    location_ref: Ref
    subject: Subject
    citation: Citation | None
    entries: tuple[Discovery, ...]


class Area(Here, Page):
    pass


class Feature(ToolPayload):
    label: FeatureLabel
    cell: Cell


class Features(Listing):
    source: Literal["party_map", "adventure"]
    location_ref: Ref
    version_ref: Ref | None
    entries: tuple[Feature, ...]
    elapsed_minutes: Revision | None = None
    door_open: StrictBool | None = None


class Memory(Result):
    source: Literal["owner_memory"] = "owner_memory"
    location_ref: Ref
    version_ref: Ref | None
    text: ClueText | None


class Option(Proposal):
    kind: Literal["explore", "cast", "attack", "item", "move"]
    label: Label
    target_ref: Ref
    target_label: Label | FeatureLabel
    item_ref: Ref | None = None


class RoomOption(Option):
    kind: Literal["world"]
    cost: Label


class LegalActions(Listing):
    source: Literal["preflight"] = "preflight"
    entries: tuple[Option | RoomOption, ...]
