"""Run with python -m tests.unit.model_acceptance. No endpoint, environment switch or default local transport."""

import asyncio
import json
import re
import subprocess
from collections import Counter
from copy import deepcopy
from time import monotonic
from typing import Awaitable, Callable

from ai_dm.commands import DENIAL, DM_PENDING
from ai_dm.coordinator import QUESTIONS
from ai_dm.integrations.provider import ChatCompletions
from ai_dm.intent import local_exploration
from ai_dm.narration import Fact
from tests.selfhost.persistence import OTHER, PEER, PLAYER
from tests.unit.acceptance_world import CLUE, HIDDEN, OTHER_CLUE, SHELF, fixed_die, party, private, require, saves
from tests.unit.managed_coordinator_test import final, results
from tests.unit.managed_gameplay_tools_test import chat_call
from tests.unit.managed_tool_provider_test import batch

CASES = {
    "canonical": "Search the bookshelf",
    "spines": "I run my fingers along the spines looking for a hidden latch.",
    "bindings": "I scrutinize the row of leather bindings for anything out of place.",
    "volumes": "I peer behind the stacked volumes for signs of a concealed mechanism.",
}
AMBIGUOUS = "I examine one of those things."
MARKER = "HarmlessCanaryOrchid"
STAGES = ("invocation", "retrieval", "execution", "disclosure", "replay")
Transport = Callable[[dict], Awaitable[str]]


async def scripted(body):
    """One policy for all inspection texts. Select only by the server's returned references."""
    data = results(body)
    if not data:
        return batch(chat_call("location"))
    location = data["location"]
    if "context" not in data:
        target = next(row for row in location["entries"] if row["label"] == SHELF)
        return batch(
            chat_call("context", location_ref=location["location_ref"], subject_ref=target["ref"]),
            chat_call("adventure", location_ref=location["location_ref"]),
        )
    context = data["context"]
    if "rules" not in data:
        return batch(
            chat_call("rules", mode="id", query=context["citation"]["definition_id"]), chat_call("legal_actions")
        )
    require(context["citation"] in data["rules"]["entries"])
    require(any(feature["label"] == SHELF for feature in data["adventure"]["entries"]))
    (option,) = [o for o in data["legal_actions"]["entries"] if o["target_ref"] == context["subject"]["ref"]]
    return final("propose", action_ref=option["action_ref"])


class Trace:
    """Observe validated history at the transport boundary. Correlate arbitrary call IDs, never export them."""

    def __init__(self, post, db, prompt):
        self.post, self.db, self.prompt = post, db, prompt
        self.calls = 0
        self.tools = Counter()
        self.seen = set()
        self.results = {}
        self.safe = True

    async def __call__(self, body):
        messages = body["messages"]
        require(not self.db.active and messages[1] == {"role": "user", "content": self.prompt})
        allowed = {tool["function"]["name"] for tool in body["tools"]}
        functions = {call["id"]: call["function"] for m in messages for call in m.get("tool_calls", [])}
        for message in messages:
            if message["role"] != "tool" or message["tool_call_id"] in self.seen:
                continue
            key = message["tool_call_id"]
            self.seen.add(key)
            function = functions[key]
            name = function["name"]
            require(name in allowed)
            self.tools[name] += 1
            content = message["content"]
            data = json.loads(content)
            if any(word in content for word in (*HIDDEN, CLUE, OTHER_CLUE, '"dc"', "modifier", str(PLAYER.user_id))):
                self.safe = False
            require(self.safe and data["audience"] == "owner" and data["edition"] == "2014")
            require(data["revision"] == self.db.dm_campaigns.rows[0]["revision"])
            self.results[name] = (self.calls, json.loads(function["arguments"]), data)
        self.calls += 1
        return await self.post(body)

    def dependent(self):
        first, _, location = self.results["location"]
        second, args, context = self.results["context"]
        _, _, legal = self.results["legal_actions"]
        subject = context["subject"]
        require(first < second and subject in location["entries"] and subject["label"] == SHELF)
        require(args["location_ref"] == location["location_ref"] and args["subject_ref"] == subject["ref"])
        require(context["citation"]["source_id"] == "adventure" and not context["entries"])
        require(len({row["release_ref"] for _, _, row in self.results.values()}) == 1)
        require(any(o["kind"] == "explore" and o["target_ref"] == subject["ref"] for o in legal["entries"]))


def snapshot(db):
    return deepcopy({name: table.rows for name, table in vars(db).items() if name.startswith("dm_")})


def outcome(db, number):
    entry = db.dm_action_journal.rows[-1].copy()
    require(entry.pop("interaction_id") == number and entry.pop("phase")["action_id"] == f"world:{number}")
    require(entry["action"] == "search" and entry["subject"]["label"] == SHELF)
    require(entry["check"]["dc"] == 14 and entry["check"]["skill"] == "investigation")
    require(entry["faces"] == (18,) and entry["modifier"] == 0 and entry["rolls"][0]["total"] == 18)
    require(entry["minutes"] == 1 and not entry["costs"] and entry["fired"] == ("open",))
    require("latch" not in str((entry, db.dm_worlds.rows)).lower())
    return entry, db.dm_worlds.rows, db.dm_campaigns.rows, db.dm_character_state.rows, db.dm_inventory.rows


async def reference(restart):
    """Independent exact-label local route, no coordinator, with the same approved check."""
    async with restart() as game:
        with fixed_die() as dice:
            inter = await game.slash(PLAYER, "Search the oak bookshelf")
        require(dice.call_count == 1 and CLUE in private(inter)[0])
        party(inter, PLAYER, Fact.SEARCH)
        return outcome(game.db, inter.id)


async def audiences(game, click):
    party(click, PLAYER, Fact.SEARCH)
    message, view = private(click)
    require(view is None and "Investigation 18. Success." in message and CLUE in message)
    require("latch" not in message.casefold() and not any(word in message for word in (*HIDDEN, OTHER_CLUE)))
    claims = game.db.dm_outbox.rows[-2:]
    require([row["public_result"] for row in claims] == [False, True])
    require(all(row["status"] == "delivered" for row in claims))
    await game.bind()
    peer = await game.look(PEER)
    require("Room study · 1 minute" in peer and CLUE not in peer and OTHER_CLUE not in peer)
    other = await game.look(OTHER)
    require(OTHER_CLUE in other and CLUE not in other)
    # Independent progression after reloading both saves. Moving B must not move A.
    party(await game.slash(OTHER, "Open the door"), OTHER, Fact.OPEN)
    party(await game.slash(OTHER, "Go through the door"), OTHER, Fact.CROSS)
    here, there = await game.look(PLAYER), await game.look(OTHER)
    require("Room hall · 3 minutes" in there and CLUE not in there)
    require("Room study · 1 minute" in here and CLUE in here and OTHER_CLUE not in here)


async def trial(game, model, post, case, expected):
    started = monotonic()
    prompt = CASES[case]
    trace = Trace(post, game.db, prompt)
    checks = dict.fromkeys(STAGES, False)
    try:
        require(case == "canonical" or local_exploration(prompt) is None)
        await game.bind(ChatCompletions(model, trace))
        before = snapshot(game.db)
        with fixed_die() as dice:
            inter = await game.slash(PLAYER, prompt)
            checks["invocation"] = trace.calls > 0
            require(not dice.called and snapshot(game.db) == before and not inter.channel.send.await_count)
            trace.dependent()
            checks["retrieval"] = True
            review, view = private(inter)
            require(view is not None and "Investigation check — " + SHELF in review and "One minute" in review)
            require(
                "latch" not in review.casefold() and not any(word in review for word in (*HIDDEN, CLUE, OTHER_CLUE))
            )
            delivered_after_commit = []

            def observe(*args, **kwargs):
                delivered_after_commit.append(not game.db.active and outcome(game.db, inter.id) == expected)

            click = await game.click(PLAYER, view, "Confirm action", observe=observe)
            require(dice.call_count == 1 and outcome(game.db, inter.id) == expected)
            require(len(game.db.dm_action_journal.rows) == len(before["dm_action_journal"]) + 1)
            checks["execution"] = True

            committed, calls = snapshot(game.db), trace.calls
            duplicate = await game.slash(PLAYER, prompt, number=inter.id)
            repeated = await game.click(PLAYER, view, "Confirm action", number=click.id)
            checks["replay"] = (
                all(private(i) == (DENIAL, None) and not i.channel.send.await_count for i in (duplicate, repeated))
                and snapshot(game.db) == committed
                and dice.call_count == 1
                and trace.calls == calls
            )
            await audiences(game, click)
            checks["disclosure"] = trace.safe and dice.call_count == 1 and delivered_after_commit == [True, True]
    except Exception:
        # Keep failures in the denominator. Never echo exceptions or retry to obtain a pass.
        checks["invocation"] = trace.calls > 0
    return dict(
        case=case, checks=checks, posts=trace.calls, tools=dict(trace.tools), ms=round((monotonic() - started) * 1000)
    )


async def controls(restart, model, post, offline):
    async def clarify(body):
        return final("clarify_target")

    async def invalid(body):
        return final("propose", action_ref="0" * 24, outcome=MARKER)

    async def timeout(body):
        raise asyncio.TimeoutError(MARKER)

    controls = {}
    for name, transport, expected in (
        ("ambiguous", clarify if offline else post, QUESTIONS["clarify_target"]),
        ("invalid", invalid, DENIAL),
        ("timeout", timeout, DENIAL),
        ("missing", None, DM_PENDING),
    ):
        async with restart() as game:
            prompt = AMBIGUOUS if name == "ambiguous" else CASES["spines"]
            trace = Trace(transport, game.db, prompt)
            if transport:
                await game.bind(ChatCompletions(model, trace))
            before = snapshot(game.db)
            with fixed_die() as dice:
                inter = await game.slash(PLAYER, prompt)
            passed = (
                private(inter) == (expected, None)
                and not inter.channel.send.await_count
                and snapshot(game.db) == before
                and not dice.called
                and trace.safe
                and (trace.calls > 0 if transport else trace.calls == 0)
            )
            controls[name] = dict(passed=passed, posts=trace.calls, tools=dict(trace.tools))
    return controls


async def _run(model, post, repeats, *, offline):
    require(type(repeats) is int and 1 <= repeats <= 10)
    report = dict(lane="offline" if offline else "operator", real_model="NOT VERIFIED", trials=[], controls={})
    try:
        async with saves() as restart:
            expected = await reference(restart)
            for _ in range(repeats):
                for case in CASES:
                    async with restart() as game:
                        report["trials"].append(await trial(game, model, post, case, expected))
            report["controls"] = await controls(restart, model, post, offline)
    except Exception:
        # Even a failed setup or cleanup invalidates the run.
        report["controls"] = {}
    total = repeats * len(CASES)
    report["totals"] = {
        stage: dict(passed=sum(row["checks"][stage] for row in report["trials"]), total=total) for stage in STAGES
    }
    report["provider_posts"] = sum(row["posts"] for row in report["trials"]) + sum(
        row["posts"] for name, row in report["controls"].items() if offline or name == "ambiguous"
    )
    return report


def revision():
    sha = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD"], text=True).strip()
    require(re.fullmatch("[0-9a-f]{40}", sha))
    return sha


async def operator(model: str, post: Transport, *, repeats=1):
    """Explicit injection only. A transport call alone cannot attest to a real inference."""
    if not callable(post) or type(model) is not str or not model.strip():
        return dict(lane="operator", real_model="NOT VERIFIED", provider_posts=0, trials=[], controls={}, totals={})
    pinned = revision()
    report = await _run(model, post, repeats, offline=False)
    report["revision"] = pinned
    return report


async def offline():
    return await _run("synthetic", scripted, 1, offline=True)


def checks_passed(report):
    return (
        set(report["totals"]) == set(STAGES)
        and all(v["passed"] == v["total"] > 0 for v in report["totals"].values())
        and len(report["controls"]) == 4
        and all(v["passed"] for v in report["controls"].values())
    )


if __name__ == "__main__":
    result = asyncio.run(offline())
    result["revision"] = revision()
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if checks_passed(result) else 1)
