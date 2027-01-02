"""One protected, synthetic direct-client check. Never accepts a prompt, provider or model argument."""

import asyncio
import json
import os
import re
from unittest.mock import patch

from ai_dm.commands import DENIAL, verify_managed_registration
from ai_dm.integrations.openrouter_trial import MODEL, ROOT, Trial, require
from ai_dm.narration import Fact
from scripts.selfhost import bootstrap
from tests.unit import acceptance_world as world, model_acceptance as harness

REPO = "MacTruck3Code-Labs/avrae_discord_ai_bot"
PROMPT = harness.CASES["spines"]
TOOLS = {"location", "context", "adventure", "rules", "legal_actions"}


def guard(env):
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REPOSITORY_ID"] == "1518579159")
    require(env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["GITHUB_REF"] == "refs/heads/main")
    require(env["GITHUB_WORKFLOW_REF"] == f"{REPO}/.github/workflows/m5-direct-trial.yml@refs/heads/main")
    require(env["GITHUB_RUN_ATTEMPT"] == "1" and env["GITHUB_REF_PROTECTED"] == "true")
    require(re.fullmatch("[0-9a-f]{40}", env["GITHUB_SHA"]))
    require(env["GITHUB_SHA"] == env["GITHUB_WORKFLOW_SHA"] == env["TRIAL_SHA"])
    require(re.fullmatch("[1-9][0-9]*", env["GITHUB_RUN_ID"]) and env["GITHUB_RUN_ID"] == env["TRIAL_RUN_ID"])
    require(env["TRIAL_ACCOUNT"] == "dedicated-free-no-byok-v1")


async def submit(game, trial, case, evidence):
    def observe(post):
        async def checked(body):
            # Trace has correlated each new result with its issued call and checked audience,
            # edition, revision, private sentinels and the submitted text before this point.
            require(trace.tools.keys() <= TOOLS and all(n == 1 for n in trace.tools.values()))
            if "rules" in trace.results:
                _, args, _ = trace.results["rules"]
                citation = trace.results["context"][2]["citation"]
                require(args["mode"] == "id" and args["query"] == citation["definition_id"])
            if "location" in trace.results:
                labels = [e["label"] for e in trace.results["location"][2]["entries"]]
                require(labels == [world.SHELF, "Painted astrolabe" if case == "one" else "Pine bookshelf"])
            response = await post(body)
            evidence["tools"] = dict(trace.tools)
            return response

        nonlocal trace
        trace = harness.Trace(checked, game.db, PROMPT)
        return trace

    trace = None
    with patch.object(world.Store, "open", return_value=world.Store(game.db)):
        await bootstrap.bind_runtime(game.cog.bot, trial=trial, observe=observe)
    verify_managed_registration(game.cog.bot)
    require(trace is not None)
    before = harness.snapshot(game.db)
    with world.fixed_die() as dice:
        inter = await game.slash(world.PLAYER, PROMPT)
        require(not dice.called and before == harness.snapshot(game.db) and not inter.channel.send.await_count)
        require(trial.phase == "final" and trace.calls == trial.attempts == trial.validated)
        require(trace.safe and "location" in trace.results)
        text, view = world.private(inter)
        if case == "two":
            require(trial.decision == {"kind": "clarify_target"})
            require(view is None and text == harness.QUESTIONS["clarify_target"])
            return

        trace.dependent()
        require(view is not None and "Investigation check" in text and world.SHELF in text)
        require(trial.decision == {"kind": "propose", "action_ref": view.candidate.option.action_ref})
        require(
            "latch" not in text.lower()
            and all(word not in text for word in (*world.HIDDEN, world.CLUE, world.OTHER_CLUE))
        )
        delivered = []

        def committed(*args, **kwargs):
            harness.outcome(game.db, inter.id)
            delivered.append(not game.db.active)

        click = await game.click(world.PLAYER, view, "Confirm action", observe=committed)
        require(delivered == [True, True] and dice.call_count == 1)
        world.party(click, world.PLAYER, Fact.SEARCH)
        after = harness.snapshot(game.db)
        require(len(after["dm_action_journal"]) == len(before["dm_action_journal"]) + 1)
        replay = await game.slash(world.PLAYER, PROMPT, number=inter.id)
        duplicate = await game.click(world.PLAYER, view, "Confirm action", number=click.id)
        for repeat in (replay, duplicate):
            require(world.private(repeat) == (DENIAL, None) and not repeat.channel.send.await_count)
        require(harness.snapshot(game.db) == after and trace.calls == trial.attempts)
        await harness.audiences(game, click)
        require(dice.call_count == 1)


async def run():
    report = {"status": "NOT TESTED", "phase": "setup", "cases": {}}
    trial = None
    try:
        guard(os.environ)
        for case in ("one", "two"):
            trial = Trial(world.A)
            evidence = report["cases"][case] = {"tools": {}, "passed": False}
            active = world.world_adventure()
            feature = active["locations"][1]["terrain"][-1]
            require(feature["label"] == "Painted astrolabe")
            if case == "two":
                feature["label"] = "Pine bookshelf"
            try:
                with patch.object(world, "world_adventure", side_effect=[active, world.world_adventure()]):
                    async with world.saves() as restart, restart() as game:
                        await submit(game, trial, case, evidence)
                evidence["passed"] = True
            finally:
                evidence.update(posts=trial.attempts, replies=trial.validated, metadata=trial.metadata, ms=trial.ms)
        report.update(status="PASS", phase="complete")
    except Exception:
        # Never forward exceptions or model fields to the runner.
        if trial is not None:
            report["phase"] = trial.phase
            if trial.failure is not None:
                report["failure"] = trial.failure
            if trial.rejection:
                report["rejection"] = trial.rejection
            if trial.phase in {"model", "ready", "final"} and trial.attempts:
                report["status"] = "FAIL"
    return report


async def main():
    os.environ.update(
        AVRAE_LLM_MODE="approved-synthetic",
        AVRAE_LLM_ENDPOINT=ROOT + "/chat/completions",
        AVRAE_LLM_MODEL=MODEL,
        AVRAE_LLM_SCOPES=f"{world.A.guild_id}/{world.A.channel_id}/{world.A.campaign_id}",
    )
    return await run()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), sort_keys=True))
