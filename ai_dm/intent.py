"""Read-only interpretation. A proposal has no executable arguments or authority."""

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Extra, parse_obj_as

from ai_dm import prompts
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
    target: Literal["goblin"]

    @property
    def spell_id(self) -> str | None:
        return self.kind if self.kind == "fireball" else None

    @property
    def attack_id(self) -> str | None:
        return "spark_lance" if self.kind in ("spark_lance", "extra_lance") else None


def local_combat(action: str) -> CombatAction | Clarify | Unsupported | None:
    text = action.strip().lower()
    if not re.match(r"(?:i )?(?:cast|attack)\b", text):
        return None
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
    return Unsupported(kind="unsupported")
