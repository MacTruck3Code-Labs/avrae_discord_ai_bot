"""Read-only interpretation. A proposal has no executable arguments or authority."""

import asyncio
from hashlib import sha256
import logging
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Extra, conint, constr, parse_obj_as, validator

from ai_dm import prompts
from ai_dm.database.models import Identifier
from ai_dm.integrations.provider import Provider, Request, TransientError, document
from ai_dm.permissions import Grant

log = logging.getLogger(__name__)
ATTEMPT_SECONDS = 2.0


class Proposal(BaseModel, extra=Extra.forbid, frozen=True):
    pass


class Inventory(Proposal):
    kind: Literal["inspect_inventory"]
    item: Literal["arrows", "torches"]


def local_inventory(action: str) -> Inventory | None:
    """Exact private count requests for the headless profile without a provider."""
    question = action.strip().casefold().removesuffix("?")
    for item in ("arrows", "torches"):
        if question in (
            f"how many {item} do i have",
            f"how many {item} do i have left",
            f"i check how many {item} i have",
            f"count my {item}",
        ):
            return Inventory(kind="inspect_inventory", item=item)
    return None


class Explore(Proposal):
    kind: Literal["explore"]
    target: Literal["bookshelf", "door"]


class EndTurn(Proposal):
    kind: Literal["end_turn"]


class Clarify(Proposal):
    kind: Literal["clarify"]
    missing: Literal["item", "target"]


def local_exploration(action: str) -> Explore | Clarify | None:
    """Require a single affirmative request even when a provider proposes execution."""
    match = re.fullmatch(
        r"(?:i )?(?:carefully )?(?:look at|inspect|examine|search|study|investigate) "
        r"(?:the )?(bookshelf|door|it|bookshelf or (?:the )?door|door or (?:the )?bookshelf)(?: carefully)?[.!?]?",
        action.strip().lower(),
    )
    if not match:
        return None
    if match[1] not in ("bookshelf", "door"):
        return Clarify(kind="clarify", missing="target")
    return Explore(kind="explore", target=match[1])


class Unsupported(Proposal):
    kind: Literal["unsupported"]


Intent = Inventory | Explore | EndTurn | Clarify | Unsupported


@dataclass(frozen=True)
class Interpretation:
    grant: Grant
    intent: Intent
    version: str = prompts.VERSION


# Deliberately small English vocabulary until scoped entity resolution exists.
# No user/model strings are passed through as identifiers or executable arguments.
WORDS = frozenset(
    """a an the i my me for please can could you would like to do have left remaining in on at
    how many what number of are there any count check tell inventory pack quiver arrows torches
    look inspect examine search study investigate around closely carefully bookshelf door
    or it them those that end finish turn now""".split()
)


def grounded(action: str, intent: Intent) -> bool:
    words = action.lower().rstrip("?.!").split()
    terms = set(words)
    items = terms & {"arrows", "torches"}
    targets = terms & {"bookshelf", "door"}
    inventory = bool(terms & {"many", "number", "count", "have", "inventory", "remaining", "left"})
    explore = bool(terms & {"look", "inspect", "examine", "search", "study", "investigate"})
    ending = bool(terms & {"end", "finish", "turn"})
    if sum((inventory, explore, ending)) != 1:
        return False
    if ending:
        return (
            isinstance(intent, EndTurn)
            and "turn" in terms
            and bool(terms & {"end", "finish"})
            and not (items or targets or "or" in terms)
        )
    if (inventory and targets) or (explore and items):
        return False
    subjects = items if inventory else targets
    if isinstance(intent, Clarify):
        missing = "item" if inventory else "target"
        ambiguous = False
        if len(subjects) > 1 and words.count("or") == 1:
            split = words.index("or")
            ambiguous = bool(subjects.intersection(words[:split]) and subjects.intersection(words[split:]))
        unresolved = not subjects and bool(terms & {"it", "them", "those", "that"})
        return intent.missing == missing and (ambiguous or unresolved)
    if "or" in terms or len(subjects) != 1:
        return False
    if inventory:
        return isinstance(intent, Inventory) and intent.item in subjects
    return isinstance(intent, Explore) and intent.target in subjects


async def interpret(provider: Provider, grant: Grant, action: str) -> Interpretation:
    fallback = Interpretation(grant, Unsupported(kind="unsupported"))
    if len(action) > 512 or not re.fullmatch(r"[a-zA-Z ]+[?!.]?", action):
        return fallback
    terms = set(action.lower().rstrip("?.!").split())
    if not terms or not terms <= WORDS:
        return fallback
    request = Request(prompts.VERSION, prompts.SYSTEM, action, 64)
    for attempt in range(2):
        try:
            raw = await asyncio.wait_for(provider.complete(request), ATTEMPT_SECONDS)
            intent = parse_obj_as(Intent, document(raw, 256))
            if grounded(action, intent):
                return Interpretation(grant, intent)
            return fallback
        except (asyncio.TimeoutError, TransientError):
            if not attempt:
                continue
        except Exception:
            # Provider exceptions and validation errors may contain raw prompts or secrets.
            pass
        log.warning("Intent unavailable version=%s attempts=%d", request.version, attempt + 1)
        break
    return fallback


class Drill(Proposal):
    kind: Literal["signal", "footwork", "brace"]


def local_turn(action: str) -> EndTurn | Drill | None:
    phrase = action.strip().lower().removesuffix(".").removesuffix("!").removeprefix("i ")
    if phrase in ("end my turn", "finish my turn", "end turn"):
        return EndTurn(kind="end_turn")
    kind = {"give the signal": "signal", "practice footwork": "footwork", "brace on the signal": "brace"}.get(phrase)
    return Drill(kind=kind) if kind else None


class CombatAction(Proposal):
    """Affirmative local requests only. Never proposed by the provider."""

    kind: Literal["fireball", "spark_lance", "extra_lance"]
    target: Literal["goblin", "partner"]

    @property
    def spell_id(self) -> str | None:
        return self.kind if self.kind == "fireball" else None

    @property
    def attack_id(self) -> str | None:
        return "spark_lance" if self.kind in ("spark_lance", "extra_lance") else None


def invocation_key(name: str) -> str:
    # Lookup only. No raw player input in the journal, provider prompt or delivery.
    return "import:" + sha256(name.lower().encode("ascii")).hexdigest()


InvocationKey = constr(strict=True, regex=r"^import:[0-9a-f]{64}\Z")


class Invocation(CombatAction):
    kind: Literal["import_spell", "import_item"]
    key: InvocationKey

    @property
    def spell_id(self):
        return self.key if self.kind == "import_spell" else None

    @property
    def attack_id(self):
        return self.key if self.kind == "import_item" else None


def local_combat(action: str) -> CombatAction | Clarify | Unsupported | None:
    text = action.strip().lower()
    if not re.match(r"(?:i )?(?:cast|attack|use)\b", text):
        return None
    if re.fullmatch(r"(?:i )?attack my sparring partner with my spark lance[.!]?", text):
        return CombatAction(kind="spark_lance", target="partner")
    for kind, phrase in (
        ("fireball", r"cast fireball(?: (?:at|on) (?:the )?(goblin|it))?"),
        ("extra_lance", r"attack (?:the )?(goblin|it) with (?:my |the )?spark lance using my extra action"),
        ("spark_lance", r"attack (?:the )?(goblin|it) with (?:my |the )?spark lance"),
    ):
        match = re.fullmatch(rf"(?:i )?{phrase}[.!]?", text)
        if match:
            if match[1] != "goblin":
                return Clarify(kind="clarify", missing="target")
            return CombatAction(kind=kind, target=match[1])
    if action.isascii():
        for kind, verb, destination, target in (
            ("import_spell", "cast", "at the goblin", "goblin"),
            ("import_item", "use my", "on my sparring partner", "partner"),
        ):
            match = re.fullmatch(rf"(?:i )?{verb} ([a-z]{{1,20}}(?: [a-z]{{1,20}}){{0,2}}) {destination}[.!]?", text)
            if match:
                return Invocation(kind=kind, key=invocation_key(match[1]), target=target)
    return Unsupported(kind="unsupported")


class AimedAction(CombatAction):
    """Only constructed from a scoped, visible encounter subject by the server."""

    target: Literal["goblin", "npc", "partner"]
    instance_id: Identifier


class AimedInvocation(Invocation):
    target: Literal["goblin", "npc", "partner"]
    instance_id: Identifier


class Leg(Proposal):
    direction: Literal["north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest"]
    feet: conint(strict=True, ge=5, le=1000, multiple_of=5)


class Move(Proposal):
    kind: Literal["move"]
    path: tuple[Leg, ...]

    @validator("path")
    def bounded(cls, path):
        if not 1 <= len(path) <= 12:
            raise ValueError("Invalid path")
        return path


def local_move(action: str) -> Move | Unsupported | None:
    phrase = action.strip().lower().removeprefix("i ")
    if not re.match(r"(move|walk)\b", phrase):
        return None
    # A word boundary routes a candidate here, but only an exact affirmative verb can authorize a route.
    verb, _, route = phrase.partition(" ")
    if len(action) > 512 or not action.isascii() or verb not in ("move", "walk"):
        return Unsupported(kind="unsupported")
    legs = []
    for segment in re.split(r",? then ", route.removesuffix(".")):
        match = re.fullmatch(r"([1-9][0-9]{0,3}) (?:feet|ft) ((?:north|south)(?:east|west)?|east|west)", segment)
        if not match or int(match[1]) % 5 or int(match[1]) > 1000 or len(legs) >= 12:
            return Unsupported(kind="unsupported")
        legs.append(Leg(direction=match[2], feet=int(match[1])))
    return Move(kind="move", path=legs)


class Stance(Proposal):
    """Only complete local requests can commit an action or cast a held spell."""

    kind: Literal["ready_melee", "ready_arc", "disengage"]


def local_stance(action: str) -> Stance | Unsupported | None:
    phrase = action.strip().lower().removeprefix("i ").removesuffix(".")
    if not re.match(r"(?:ready|disengage)\b", phrase):
        return None
    kind = {
        "ready a melee attack when my sparring partner takes a step": "ready_melee",
        "ready arc bolt when my sparring partner takes a step": "ready_arc",
        "disengage": "disengage",
    }.get(phrase)
    return Stance(kind=kind) if kind and action.isascii() else Unsupported(kind="unsupported")
