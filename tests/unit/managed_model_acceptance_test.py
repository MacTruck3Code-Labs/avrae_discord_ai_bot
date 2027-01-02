"""Offline only. All registered commands use mocked Discord and disposable campaign rows."""

import asyncio
import io
import json
import logging
import socket
from contextlib import redirect_stderr, redirect_stdout
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from tests.selfhost.persistence import PLAYER
from tests.unit import model_acceptance as harness
from tests.unit.acceptance_world import CLUE, OTHER_CLUE, Game, saves
from tests.unit.managed_coordinator_test import final


class ModelAcceptanceTests(IsolatedAsyncioTestCase):
    async def test_registered_offline_trials_and_diagnostics(self):
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        submissions = []
        slash = Game.slash

        async def record(game, actor, text, **kwargs):
            inter = await slash(game, actor, text, **kwargs)
            if text in harness.CASES.values() and "number" not in kwargs:
                submissions.append(inter.id)
            return inter

        with (
            patch.object(Game, "slash", record),
            patch.object(socket.socket, "connect", side_effect=AssertionError) as network,
            patch("socket.getaddrinfo", side_effect=AssertionError) as dns,
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            report = await harness.offline()
        network.assert_not_called()
        dns.assert_not_called()
        self.assertTrue(harness.checks_passed(report))
        self.assertEqual(report["lane"], "offline")
        self.assertEqual(report["real_model"], "NOT VERIFIED")
        self.assertEqual(report["provider_posts"], 19)
        self.assertEqual(len(submissions), 7)  # Four searches plus invalid, timeout and unconfigured.
        self.assertEqual(len(set(submissions)), len(submissions))
        self.assertEqual(list(harness.CASES), [trial["case"] for trial in report["trials"]])
        for trial in report["trials"]:
            self.assertEqual(trial["posts"], 4)
            self.assertEqual(trial["tools"], dict(location=1, context=1, adventure=1, rules=1, legal_actions=1))
        for total in report["totals"].values():
            self.assertEqual(total, dict(passed=4, total=4))
        combined = output.getvalue() + json.dumps(report)
        for field in (
            harness.MARKER,
            *harness.CASES.values(),
            harness.AMBIGUOUS,
            CLUE,
            OTHER_CLUE,
            str(PLAYER.user_id),
            "action_ref",
            "tool_call_id",
            "Authorization",
            "://",
            "messages",
            "choices",
        ):
            self.assertFalse(field in combined, "unsafe diagnostic or report")

    async def test_unconfigured_and_one_shot_cannot_pass(self):
        absent = await harness.operator("", None)
        self.assertEqual(absent["provider_posts"], 0)
        self.assertFalse(harness.checks_passed(absent))
        self.assertEqual(absent["real_model"], "NOT VERIFIED")

        async def one_shot(body):
            return final("propose", action_ref="a" * 24)

        report = await harness.operator(harness.MARKER, one_shot, repeats=2)
        self.assertFalse(harness.checks_passed(report))
        self.assertEqual(report["real_model"], "NOT VERIFIED")
        self.assertEqual(report["provider_posts"], 9)
        self.assertEqual(report["totals"]["invocation"], dict(passed=8, total=8))
        for stage in harness.STAGES[1:]:
            self.assertEqual(report["totals"][stage], dict(passed=0, total=8))
        self.assertFalse(harness.MARKER in json.dumps(report))

    async def test_injected_transport_failures_do_not_change_next_trial(self):
        async def timeout(body):
            raise asyncio.TimeoutError(harness.MARKER)

        async with saves() as restart:
            expected = await harness.reference(restart)
            for post in (timeout, harness.scripted):
                async with restart() as game:
                    row = await harness.trial(game, "synthetic", post, "spines", expected)
                    self.assertTrue(row["checks"]["invocation"])
                    self.assertEqual(row["checks"]["execution"], post is harness.scripted)
