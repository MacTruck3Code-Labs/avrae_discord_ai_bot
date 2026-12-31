"""Disclosure boundary for explicitly public, committed combat facts."""

import asyncio
from dataclasses import dataclass
from enum import Enum

from ai_dm import prompts
from ai_dm.integrations.provider import Provider, Request, document


class Fact(Enum):
    FIREBALL = "Fireball cast."
    HIT = "Spark Lance: hit."
    CRITICAL = "Spark Lance: critical hit."
    MISS = "Spark Lance: miss."


@dataclass(frozen=True)
class PublicOutcome:
    fact: Fact
    replayed: bool


# No completion text, IDs, player input or encounter fields are interpolated.
NARRATIVE = {
    Fact.FIREBALL: "A Fireball erupts at the point of aim.",
    Fact.HIT: "The Spark Lance strikes its target.",
    Fact.CRITICAL: "The Spark Lance lands a critical hit.",
    Fact.MISS: "The Spark Lance misses its mark.",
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
    if provider is not None and not outcome.replayed:
        request = Request(prompts.NARRATION_VERSION, prompts.NARRATION_SYSTEM, fact.value, 16)
        try:
            raw = await asyncio.wait_for(provider.complete(request), ATTEMPT_SECONDS)
            if document(raw, 128) == {"style": "narrative"}:
                return Narration(fact, descriptive=True)
        except Exception:
            # Provider errors may contain prompts or private data. Never echo or retry them.
            pass
    return Narration(fact)
