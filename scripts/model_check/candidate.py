"""Keyless, offline and disposable. Run from the PR root with the trusted driver mounted read-only."""

import asyncio
import json
import sys
from datetime import datetime, timezone
from itertools import count
from unittest.mock import patch

from ai_dm import gameplay_tools
from tests.unit import model_acceptance as harness

if __package__:
    from . import broker
else:
    import broker


async def run(post):
    # Stabilize opaque handles across restarts and different orders of requests.
    # Keep the actual registry, visibility checks, issuance and validation.
    original = gameplay_tools.GameplayTools._ref
    sequences = {
        kind: count(i * 16 + 1) for i, kind in enumerate(("release", "subject", "location", "template", "option"))
    }

    def fixture_ref(registry, kind, *key):
        def token(size):
            harness.require(size == 12)
            return f"{next(sequences[kind]):024x}"

        with patch.object(gameplay_tools, "token_hex", token):
            return original(registry, kind, *key)

    # The staged job ID and creation time contribute to the adventure citation digest.
    with patch("ai_dm.database.library.secrets") as jobs, patch("ai_dm.database.library.datetime") as clock:
        clock.now.return_value = datetime(2025, 1, 1, tzinfo=timezone.utc)
        jobs.token_hex.side_effect = ["1" * 32, "2" * 32]
        async with harness.saves() as restart:
            expected = await harness.reference(restart)
            async with restart() as game:
                with patch.object(gameplay_tools.GameplayTools, "_ref", fixture_ref):
                    return await harness.trial(game, broker.MODEL, post, "spines", expected)


async def catalog():
    """Record the full first request and the closed set of reviewed synthetic reads."""
    fixture = {"reads": {}}

    async def record(body):
        if "initial" not in fixture:
            fixture["initial"] = body
        for message in body["messages"]:
            if message["role"] == "assistant":
                for call in message["tool_calls"]:
                    name = call["id"]
                    harness.require(name == call["function"]["name"])
                    fixture["reads"][name] = {"arguments": json.loads(call["function"]["arguments"])}
            if message["role"] == "tool":
                fixture["reads"][message["tool_call_id"]]["result"] = json.loads(message["content"])
        return await harness.scripted(body)

    row = await run(record)
    harness.require(all(row["checks"].values()) and row["posts"] == 4 and len(fixture["reads"]) == 5)
    return fixture


async def replay(turns):
    """Consume every normalized response exactly once, only on the identical wire request."""
    matched = 0
    reads = broker.fixture()["reads"]

    async def post(body):
        nonlocal matched
        digest, names, counts = turns[matched]
        harness.require(broker.digest(body) == digest)
        matched += 1
        return broker.encode(broker.reply(reads, names, counts))

    row = await run(post)
    if matched != row["posts"] or matched != len(turns):
        return "mismatch"
    return "".join("1" if row["checks"][stage] else "0" for stage in harness.STAGES)


if __name__ == "__main__":
    payload = sys.stdin.buffer.read(32769)
    print(asyncio.run(replay(json.loads(payload))) if payload else broker.digest(asyncio.run(catalog())))
