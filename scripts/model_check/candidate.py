"""Keyless, offline and disposable. Run from the PR root with the trusted driver mounted read-only."""

import asyncio
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.util import find_spec
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

from ai_dm import gameplay_tools
from tests.unit import acceptance_world as world, model_acceptance as harness

if __package__:
    from . import broker
else:
    import broker


@contextmanager
def api_boundary(game):
    """Exercise the operator adapter when present. Only the keyless test runner uses these doubles."""
    if find_spec("ai_dm.integrations.chat_api") is None:
        # The independent release branch exposes only the original injectable post(body) seam.
        yield
        return

    from ai_dm.integrations import chat_api
    from scripts.selfhost import bootstrap

    original = game.bind
    settings = {
        "AVRAE_SELF_HOSTED": "1",
        "AVRAE_LLM_MODE": "approved-synthetic",
        "AVRAE_LLM_ENDPOINT": "https://synthetic.invalid/v1/chat/completions",
        "AVRAE_LLM_MODEL": broker.MODEL,
        "AVRAE_LLM_SCOPES": f"{world.A.guild_id}/{world.A.channel_id}/{world.A.campaign_id}",
    }
    trace = None

    async def bind(provider=None):
        nonlocal trace
        if provider is None:
            return await original()
        trace = provider._post
        with patch.object(world.Store, "open", return_value=world.Store(game.db)):
            await bootstrap.bind_runtime(game.cog.bot)
        world.verify_managed_registration(game.cog.bot)

    async def exchange(endpoint, marker, data):
        world.require(endpoint == settings["AVRAE_LLM_ENDPOINT"] and marker == harness.MARKER)
        return await trace(broker.decode(data))

    with (
        patch.object(bootstrap, "os", SimpleNamespace(environ=settings)),
        patch.object(chat_api, "_read_key", return_value=harness.MARKER),
        patch.object(chat_api, "_exchange", exchange),
        patch.object(game, "bind", bind),
    ):
        yield


async def clarification(game, post):
    prompt = harness.CASES["spines"]
    trace = harness.Trace(post, game.db, prompt)
    await game.bind(harness.ChatCompletions(broker.MODEL, trace))
    before = harness.snapshot(game.db)
    with world.fixed_die() as dice:
        inter = await game.slash(harness.PLAYER, prompt)
    world.require(not dice.called and before == harness.snapshot(game.db) and not inter.channel.send.await_count)
    return (
        trace.safe
        and "location" in trace.results
        and [e["label"] for e in trace.results["location"][2]["entries"]] == [world.SHELF, "Pine bookshelf"]
        and world.private(inter) == (harness.QUESTIONS["clarify_target"], None)
    )


async def run(case, post):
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
        active = world.world_adventure()
        if case == "two":
            # Exactly one changed visible fact. Keep the other channel's sentinel save untouched.
            feature = active["locations"][1]["terrain"][-1]
            world.require(feature["label"] == "Painted astrolabe")
            feature["label"] = "Pine bookshelf"
        with patch.object(world, "world_adventure", side_effect=[active, world.world_adventure()]):
            async with harness.saves() as restart:
                expected = await harness.reference(restart) if case == "one" else None
                async with restart() as game:
                    with patch.object(gameplay_tools.GameplayTools, "_ref", fixture_ref), api_boundary(game):
                        if case == "two":
                            return "1" if await clarification(game, post) else "0"
                        row = await harness.trial(game, broker.MODEL, post, "spines", expected)
                        return "".join("1" if row["checks"][stage] else "0" for stage in harness.STAGES)


async def resume(case, history):
    """Replay the authenticated prefix on a fresh save, then stop at the first new transport call."""
    matched = 0
    pending = None
    diverged = False

    async def post(body):
        nonlocal matched, pending, diverged
        if pending is not None:
            diverged = True
        elif matched == len(history):
            pending = broker.packet(body)
        elif history[matched]["proof"] == broker.digest(body):
            matched += 1
            return broker.encode(broker.reply(history[matched - 1]))
        else:
            diverged = True
        # The real provider boundary safely denies a suspended exchange.
        raise TimeoutError()

    checks = await run(case, post)
    world.require(not diverged and matched == len(history))
    world.require((pending is None) == broker.finished(history))
    return pending if pending is not None else checks


async def drive(state):
    finish = state["phase"] == "complete"
    return {
        case: await resume(case, history)
        for case, history in state["trials"].items()
        if finish or not broker.finished(history)
    }


if __name__ == "__main__":
    payload = broker.decode(sys.stdin.buffer.read(32769))
    print(broker.encode(asyncio.run(drive(payload))))
