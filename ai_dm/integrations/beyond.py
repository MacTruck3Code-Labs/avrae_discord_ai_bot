"""Project the pinned Character.to_dict() format. Never load untrusted native models or automation."""

from hashlib import sha256
import json
import re

from ai_dm.database.models import Beyond, Character, Coins, Counter, KnownSpell, LocalSheet, Stats
from ai_dm.integrations.avrae import _load
from ai_dm.integrations.provider import document
from ai_dm.refresh import Approval, Candidate, Definition
from cogs5e.sheets.abc import SHEET_VERSION

LIMIT = 256 * 1024


def require(valid):
    if not valid:
        raise ValueError("Unsupported or ambiguous Avrae export")


def objects(values):
    require(type(values) is list and len(values) <= 128 and all(type(v) is dict for v in values))
    return values


def project(approval: Approval, host_id: int, raw: bytes) -> Candidate:
    require(len(raw) <= LIMIT and sha256(raw).hexdigest() == approval.sha256)
    data = document(raw.decode("utf-8"), LIMIT)
    require(
        data["owner"] == str(approval.owner_id)
        and data["upstream"] == approval.upstream
        and data["sheet_type"] == "beyond"
        and type(data["import_version"]) is int
        and data["import_version"] == SHEET_VERSION == 19
        and data["options_v2"]["version"] == approval.rules.edition
        and data["overrides"]["attacks"] == []
        and data["overrides"]["spells"] == []
        and data["resistances"] == dict(resist=[], immune=[], vuln=[], neutral=[])
    )
    levels = data["levels"]
    book = data["spellbook"]
    require(
        type(levels["classes"]) is dict
        and type(book["max_slots"]) is dict
        and set(book["max_slots"]) == set("123456789")
        and all(book[k] is None for k in ("pact_slot_level", "num_pact_slots", "max_pact_slots"))
    )
    maxima, ids = {}, {}
    for c in objects(data["consumables"]):
        require(
            c["name"] not in maxima
            and c["minv"] == "0"
            and re.fullmatch("[1-9][0-9]{0,8}", c["maxv"])
            and c["reset_to"] is None
            and c["reset_by"] is None
        )
        maxima[c["name"]] = int(c["maxv"])
        ids[c["name"]] = c["live_id"]
    source = Beyond(
        upstream=approval.upstream,
        version=approval.version,
        rules=approval.rules,
        classes=levels["classes"],
        dc=book["dc"],
        sab=book["sab"],
        spell_mod=book["spell_mod"],
        spells=[KnownSpell(**s) for s in objects(book["spells"])],
        attacks=[a["name"] for a in objects(data["attacks"])],
        actions=[a["name"] for a in objects(data["actions"])],
        counter_ids=ids,
        features=approval.features,
        playable=approval.playable,
    )
    require(
        type(levels["total_level"]) is int
        and type(book["caster_level"]) is int
        and source.level == levels["total_level"] == book["caster_level"]
    )
    require(type(data["stats"]) is dict)
    definition = Definition(
        beyond=source,
        name=data["name"],
        stats=Stats(**data["stats"]),
        ac=data["ac"],
        max_hp=data["max_hp"],
        max_slots=book["max_slots"],
        maxima=maxima,
        proficiencies=[k for group in ("skills", "saves") for k, skill in data[group].items() if skill.get("prof")],
    )
    # Reconstruct every supported proficiency from scores. Reject expertise, bonuses, advantage,
    # missing keys, bool-as-int and unsupported overrides instead of losing them on conversion.
    neutral = LocalSheet(
        **definition.dict(exclude={"maxima"}),
        temp_hp=0,
        coinpurse=Coins(cp=0, sp=0, ep=0, gp=0, pp=0),
        slots=dict.fromkeys(definition.max_slots, 0),
        counters=[Counter(name=k, maximum=v, value=0) for k, v in maxima.items()]
    )
    pc = Character(character_id=approval.character_id, owner_id=approval.owner_id, hp=1, sheet=neutral)
    normalized = _load(pc, neutral).to_dict()
    # Native metadata and balances may be present, but never cross the projection.
    require(data.keys() <= normalized.keys())
    for key in ("skills", "saves"):
        require(json.dumps(normalized[key], sort_keys=True) == json.dumps(data[key], sort_keys=True))
    return Candidate(approval=approval, host_id=host_id, format="avrae-beyond-v19", definition=definition)
