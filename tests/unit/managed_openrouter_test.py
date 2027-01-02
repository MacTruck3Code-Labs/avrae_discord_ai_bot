"""Offline, including the opt-in path. Never read a key, resolve a host or open a connection."""

import asyncio
import io
import json
import socket
import subprocess
import sys
import termios
from contextlib import asynccontextmanager, nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from tests import openrouter_check as cli
from tests.unit import model_acceptance as harness, openrouter_probe as probe
from tests.unit.acceptance_world import CLUE, HIDDEN, OTHER_CLUE


class Response:
    status = 200
    content_type = "application/json"
    content_length = None

    def __init__(self, data):
        self.content = self
        self.headers = {}
        self.data = json.dumps(data).encode()

    async def iter_chunked(self, size):
        for i in range(0, len(self.data), size):
            end = i + size
            yield self.data[i:end]


def envelope(text, number=1):
    response = json.loads(text)
    response.update(id=f"gen-{number}", provider="Decart", model=probe.MODEL, object="chat.completion", created=1)
    response["usage"].update(
        cost=0,
        is_byok=False,
        cost_details={"upstream_inference_cost": 0},
        prompt_tokens_details={"cached_tokens": 0},
        completion_tokens_details={"reasoning_tokens": 1, "image_tokens": 0},
    )
    choice = response["choices"][0]
    choice.update(native_finish_reason=choice["finish_reason"])
    choice["message"].update(reasoning=harness.MARKER, reasoning_details=[{"text": harness.MARKER}], refusal=None)
    return response


class Client:
    def __init__(self):
        self.model = dict(
            id=probe.MODEL,
            pricing=dict(prompt="0", completion="0"),
            context_length=100000,
            supported_parameters=sorted(probe.PARAMETERS),
        )
        self.route = dict(self.model, tag=probe.TAG, provider_name="Decart", quantization="fp4", status=0)
        self.gets = []
        self.posts = []
        self.failure = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    @asynccontextmanager
    async def get(self, url, **options):
        self.gets.append((url, options))
        if url == probe.CATALOG:
            yield Response(dict(data=[self.model]))
        else:
            yield Response(dict(data=dict(id=probe.MODEL, endpoints=[self.route])))

    @asynccontextmanager
    async def post(self, url, *, data, headers, allow_redirects):
        body = json.loads(data)
        self.posts.append((url, body, allow_redirects, headers.get("Authorization") == "Bearer " + harness.MARKER))
        if isinstance(self.failure, Exception):
            raise self.failure
        if self.failure:
            yield self.failure
            return
        if body["messages"][1]["content"] == harness.AMBIGUOUS:
            text = harness.final("clarify_target")
        else:
            text = await harness.scripted(body)
        yield Response(envelope(text, len(self.posts)))


class IsolatedCommandTests(TestCase):
    def test_command_cases(self):
        # The shared pytest process can have background telemetry and database threads.
        # Keep every socket and DNS assertion, and isolate terminal and environment patches too.
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys, unittest; sys.path.insert(0, '.'); unittest.main(module=None)",
                "tests.unit.managed_openrouter_test.IsolatedCommandTests.CommandTests",
            ],
            cwd=cli.ROOT,
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 6 tests", result.stderr)

    class CommandTests(TestCase):
        def setUp(self):
            self.dns = self.enter_patch(patch("socket.getaddrinfo", side_effect=AssertionError))
            self.network = self.enter_patch(patch.object(socket.socket, "connect", side_effect=AssertionError))
            self.hidden_key = cli.hidden_key
            self.enter_patch(patch.object(cli, "rate_guard", return_value=nullcontext()))
            self.key = self.enter_patch(patch.object(cli, "hidden_key", return_value=harness.MARKER))
            self.client = Client()
            self.session = self.enter_patch(patch.object(probe.aiohttp, "ClientSession", return_value=self.client))
            self.consent = self.enter_patch(patch.object(cli, "confirm", return_value=True))
            self.revision = self.enter_patch(patch.object(cli, "clean_revision", return_value=harness.revision()))

        def enter_patch(self, context):
            self.addCleanup(context.stop)
            return context.start()

        def tearDown(self):
            self.network.assert_not_called()
            self.dns.assert_not_called()

        def invoke(self, args=None, ci=False):
            output = io.StringIO()
            with (
                patch.object(sys, "platform", "darwin"),
                patch.dict(cli.os.environ, {"CI": ""} if ci else {}, clear=True),
                redirect_stdout(output),
                redirect_stderr(output),
                patch.object(output, "isatty", return_value=True),
                patch.object(sys.stdin, "isatty", return_value=True),
            ):
                report = cli.main(["--send-free"] if args is None else args)
            combined = output.getvalue() + json.dumps(report)
            for field in (
                harness.MARKER,
                CLUE,
                OTHER_CLUE,
                *HIDDEN,
                *probe.CASES,
                "Authorization",
                "gen-",
                "://",
                "reasoning",
                "tool_call_id",
                "action_ref",
                "messages",
                "choices",
            ):
                self.assertNotIn(field, combined)
            return report

        def test_offline_and_guards(self):
            self.assertEqual(self.invoke([])["status"], "offline_ok")
            self.assertEqual(self.invoke(["--send-free", "extra"])["status"], "invalid_options")
            self.assertEqual(self.invoke(ci=True)["status"], "local_mac_terminal_required")
            self.consent.assert_not_called()
            self.consent.return_value = False
            self.assertEqual(self.invoke()["status"], "cancelled")
            self.revision.side_effect = ValueError(harness.MARKER)
            self.assertEqual(self.invoke()["status"], "clean_detached_checkout_required")
            self.key.assert_not_called()
            self.session.assert_not_called()

        def test_registered_operator_and_replay(self):
            result = self.invoke()
            self.assertEqual(result["status"], "suite_passed")
            self.assertEqual(result["real_model"], "NOT VERIFIED")
            self.assertEqual(
                self.client.gets, [(url, {"allow_redirects": False}) for url in (probe.CATALOG, probe.ENDPOINTS)]
            )
            self.assertFalse(self.client._retry_connection)
            self.assertFalse(self.session.call_args.kwargs["trust_env"])
            self.key.assert_called_once_with()
            self.assertEqual(result["http_attempts"], 17)
            self.assertEqual(result["harness"]["totals"]["replay"], {"passed": 4, "total": 4})
            for trial in result["harness"]["trials"]:
                self.assertEqual(trial["tools"], dict(location=1, context=1, rules=1, adventure=1, legal_actions=1))
            for row in result["requests"]:
                self.assertEqual((row["cost"], row["prompt_tokens"], row["completion_tokens"]), (0, 20, 10))
            self.assertEqual(len(self.client.posts), 17)
            for url, body, redirects, authorized in self.client.posts:
                self.assertEqual(url, "https://openrouter.ai/api/v1/chat/completions")
                self.assertFalse(redirects)
                self.assertTrue(authorized)
                self.assertEqual(body["model"], "z-ai/glm-5.3:free")
                self.assertEqual(
                    body["provider"],
                    dict(
                        only=["decart/fp4"],
                        allow_fallbacks=False,
                        require_parameters=True,
                        max_price=dict(prompt=0, completion=0),
                    ),
                )
                self.assertTrue({"plugins", "models", "route", "user"}.isdisjoint(body))
                for marker in (harness.MARKER, CLUE, OTHER_CLUE, *HIDDEN):
                    self.assertNotIn(marker, json.dumps(body))
            body.pop("provider")
            for extra in (dict(model="openrouter/auto"), dict(plugins=[]), dict(messages=[]), dict(tools=[])):
                with self.assertRaises((probe.Halt, IndexError)):
                    probe.request(dict(body, **extra))

        def test_both_catalog_checks_before_prompt(self):
            for row in (self.client.model, self.client.route):
                for change in (
                    dict(pricing=dict(prompt="0")),
                    dict(pricing=dict(prompt=0, completion="0.1")),
                    dict(pricing=dict(prompt=False, completion=0)),
                    dict(supported_parameters=["tools"]),
                ):
                    with patch.dict(row, change):
                        self.assertNotEqual(self.invoke()["status"], "suite_passed")
            for change in (dict(status=False), dict(status=1), dict(tag="decart"), dict(provider_name="Other")):
                with patch.dict(self.client.route, change):
                    self.invoke()
            with patch.dict(self.client.model, id="z-ai/glm-5.3"):
                self.invoke()
            self.key.assert_not_called()
            self.assertFalse(self.client.posts)

        def test_timeout_stops_later_posts(self):
            self.client.failure = asyncio.TimeoutError(harness.MARKER)
            result = self.invoke()
            self.assertEqual(result["status"], "provider_timeout")
            self.assertEqual(result["http_attempts"], 1)
            self.assertEqual(len(self.client.posts), 1)
            self.assertFalse(harness.checks_passed(result["harness"]))

        def test_valid_envelopes_without_tool_evidence_fail_behavior_checks(self):
            with patch.object(harness, "scripted", return_value=harness.final("clarify_target")):
                report = self.invoke()
            self.assertEqual(report["status"], "behavior_checks_failed")
            self.assertEqual(report["http_attempts"], 5)
            self.assertEqual(report["harness"]["totals"]["retrieval"]["passed"], 0)

        def test_echo_failure_never_reads(self):
            with (
                patch.object(sys, "stdin", Mock()),
                patch.object(termios, "tcsetattr") as setter,
                patch.object(termios, "tcgetattr", return_value=[0, 0, 0, termios.ECHO]),
                patch("os.read") as reader,
                self.assertRaises(ValueError),
            ):
                self.hidden_key()
            reader.assert_not_called()
            self.assertEqual(setter.call_count, 2)


class CooldownTests(TestCase):
    def test_exclusive_and_cooldown(self):
        with TemporaryDirectory() as root, patch.object(Path, "home", return_value=Path(root)):
            (Path(root) / "Library/Caches").mkdir(parents=True)
            with cli.rate_guard():
                with self.assertRaises(BlockingIOError), cli.rate_guard():
                    self.fail()
            with self.assertRaises(BlockingIOError), cli.rate_guard():
                self.fail()


class WireTests(IsolatedAsyncioTestCase):
    async def test_http_failures_and_chunk_limits(self):
        for status in (301, 307, 401, 402, 429, 502):
            response = Response({})
            response.status = status
            with self.assertRaises(probe.Halt):
                await probe.read(response, 16384, chat=True)
        for headers in ({"X-OpenRouter-Cache-Status": "HIT"}, {"Age": "1"}, {"Content-Encoding": "gzip"}):
            response = Response({})
            response.headers = headers
            with self.assertRaises(probe.Halt):
                await probe.read(response, 16384, chat=True)
        with self.assertRaises(probe.Halt):
            await probe.read(Response("x" * 16384), 16384)

    async def test_no_second_attempt_after_limit_or_quota(self):
        for count in (0, 20):
            result = dict(http_attempts=count, requests=[])
            client = Client()
            client.failure = Response({})
            client.failure.status = 429
            suite = probe._Suite(client, harness.MARKER, result)
            with patch.object(probe, "request", return_value=("canonical", b"{}")):
                for _ in range(2):
                    with self.assertRaises(probe.Halt):
                        await suite.post(dict(messages=[{}, {}]))
            self.assertEqual(len(client.posts), 0 if count else 1)
            self.assertEqual(result["status"], "post_limit" if count else "quota_or_rate_limit")

    async def test_metadata_and_no_validation_bypass(self):
        reply = envelope(harness.final("clarify_target"))

        def convert():
            return probe.normalize(json.dumps(reply).encode(), set(), {})

        for row, changes in (
            (reply, [dict(provider="Other"), dict(model="z-ai/glm-5.3"), dict(error={}), dict(unknown=True)]),
            (
                reply["usage"],
                [
                    dict(cost=0.01),
                    dict(cost=None),
                    dict(cost=False),
                    dict(is_byok=True),
                    dict(total_tokens=2),
                    dict(prompt_tokens=None),
                    dict(cost_details={"unexpected": 0}),
                ],
            ),
            (reply["choices"][0]["message"], [dict(refusal=harness.MARKER)]),
        ):
            for change in changes:
                with patch.dict(row, change), self.assertRaises((probe.Halt, ValueError)):
                    convert()
        with self.assertRaises(probe.Halt):
            probe.normalize(json.dumps(reply).encode(), {reply["id"]}, {})
        with self.assertRaises(ValueError):
            probe.parse(b'{"cost":1,"cost":0}')
        self.assertNotEqual(probe.parse(b'{"cost":1e-400}')["cost"], 0)
        reply["choices"][0]["message"]["unknown"] = 1
        self.assertIn("unknown", json.loads(convert())["choices"][0]["message"])
