"""Only committed, observable consequences cross the party disclosure boundary."""

import asyncio
from dataclasses import dataclass
from enum import Enum

from ai_dm import prompts
from ai_dm.integrations.provider import Provider, Request, document


class Fact(Enum):
    ARRIVE = "The party arrives in the opening room."
    OPEN = "A party member opens the door."
    CROSS = "The party passes through the open door."
    SEARCH = "A party member examines a visible feature."
    OFFER = "A party member leaves a peace offering."
    WAIT = "The party waits for ten minutes."
    MOVE = "A party member moves."
    END = "A party member ends their turn."
    SIGNAL = "A party member gives the signal."
    BRACE = "A party member braces in response to the signal."
    FOOTWORK = "A party member practices footwork."
    FIREBALL = "A party member casts Fireball. The blast catches the targeted goblin."
    HIT = "A party member fires a Spark Lance. It hits the goblin."
    MISS = "A party member fires a Spark Lance. It misses the goblin."
    SHELF = "A party member examines the bookshelf. The shelf briefly glows."
    DOOR = "A party member examines the door. A light flashes on the door."


@dataclass(frozen=True)
class PublicOutcome:
    fact: Fact
    replayed: bool


# No completion text, IDs, player input or encounter fields are interpolated.
NARRATIVE = {
    Fact.FIREBALL: "A party member casts Fireball, catching the targeted goblin in the blast.",
    Fact.HIT: "A party member fires a Spark Lance and strikes the goblin.",
    Fact.MISS: "A party member fires a Spark Lance, but the shot misses the goblin.",
    Fact.SHELF: "As a party member examines the bookshelf, the shelf briefly glows.",
    Fact.DOOR: "A light flashes on the door as a party member examines it.",
}
ATTEMPT_SECONDS = 2.0


@dataclass(frozen=True)
class Narration:
    fact: Fact
    descriptive: bool = False

    def render(self) -> str:
        return NARRATIVE[self.fact] if self.descriptive else self.fact.value


async def narrate(outcome: PublicOutcome, provider: Provider | None) -> Narration:
    """One bounded style choice. Recovery uses the same committed fact without another call."""
    fact = outcome.fact
    if provider is not None and not outcome.replayed and fact in NARRATIVE:
        request = Request(prompts.NARRATION_VERSION, prompts.NARRATION_SYSTEM, fact.value, 16)
        try:
            raw = await asyncio.wait_for(provider.complete(request), ATTEMPT_SECONDS)
            if document(raw, 128) == {"style": "narrative"}:
                return Narration(fact, descriptive=True)
        except Exception:
            # Provider errors may contain prompts or private data. Never echo or retry them.
            pass
    return Narration(fact)
