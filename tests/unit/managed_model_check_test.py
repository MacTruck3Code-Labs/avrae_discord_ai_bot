"""Offline Actions protocol, fail-closed controls and paired registered commands. No credentials."""

import asyncio
import json
import os
import re
import socket
import subprocess
import tempfile
from contextvars import Context, ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

import yaml

from scripts.model_check import broker, candidate, workflow
from tests.unit import model_acceptance as harness

HEAD = "b" * 40
BASE = "a" * 40
FIXTURE = json.loads(Path("scripts/model_check/bookshelf.spec.json").read_text())
FLOW = Path(".github/workflows") / workflow.WORKFLOW


class Stub:
    """Only this test double chooses scripted calls. It sees the candidate's wire messages."""

    def __init__(self, *, ignore=False, extra=False):
        self.ignore, self.extra = ignore, extra
        self.posts = []
        self.key = dict(is_free_tier=True, usage_daily=0, byok_usage_daily=0)
        # Synthetic endpoint metadata without a flat request fee.
        self.endpoint = dict(
            model_id="z-ai/glm-5.3:free",
            tag="decart/fp4",
            provider_name="Decart",
            quantization="fp4",
            status=0,
            context_length=1048576,
            max_completion_tokens=943718,
            max_prompt_tokens=None,
            supported_parameters=(
                "reasoning include_reasoning temperature top_p top_k min_p frequency_penalty presence_penalty "
                "repetition_penalty stop seed max_tokens response_format structured_outputs tools "
                "tool_choice reasoning_effort"
            ).split(),
            pricing=dict(prompt="0", completion="0", discount=0),
        )
        self.route = dict(id=broker.MODEL, endpoints=[self.endpoint])
        self.response = dict(
            provider=broker.PROVIDER,
            model=broker.MODEL,
            usage=dict(cost=0, is_byok=False, total_tokens=3030, prompt_tokens=3000, completion_tokens=30),
        )

    def __call__(self, path, body=None):
        if path == "/key":
            return {"data": self.key}
        if path == f"/models/{broker.MODEL}/endpoints":
            return {"data": self.route}
        if path != "/chat/completions":
            raise AssertionError()
        self.posts.append(deepcopy(body))
        data = harness.results(body)
        if "location" not in data:
            raw = harness.batch(harness.chat_call("location"))
        elif not self.ignore and sum("bookshelf" in row["label"] for row in data["location"]["entries"]) > 1:
            raw = harness.final("clarify_target")
        elif self.extra:
            raw = extended_reads(data)
        elif "context" not in data:
            location = data["location"]
            raw = harness.batch(
                harness.chat_call("legal_actions", offset=0, group="actions"),
                harness.chat_call(
                    "context", location_ref=location["location_ref"], subject_ref=location["entries"][0]["ref"]
                ),
            )
        else:
            raw = harness.final("propose", action_ref=data["legal_actions"]["entries"][0]["action_ref"])
        choice = json.loads(raw)["choices"][0]
        choice["message"]["reasoning"] = harness.MARKER
        for call in choice["message"].get("tool_calls", []):
            call["id"] = "raw_" + call["id"]
        return {"choices": [choice], **self.response}


def extended_reads(data):
    if "context" not in data:
        location = data["location"]
        return harness.batch(
            harness.chat_call(
                "context", location_ref=location["location_ref"], subject_ref=location["entries"][0]["ref"]
            ),
            harness.chat_call("adventure", location_ref=location["location_ref"]),
        )
    if "rules" not in data:
        return harness.batch(
            harness.chat_call("rules", mode="id", query=data["context"]["citation"]["definition_id"]),
            harness.chat_call("legal_actions"),
        )
    return harness.final("propose", action_ref=data["legal_actions"]["entries"][0]["action_ref"])


def offline_guard(attempt):
    # Block all calls, but keep unrelated runner threads out of the advisory's counters.
    active = ContextVar("advisory_active", default=False)
    active.set(True)

    def blocked(*args, **kwargs):
        if active.get():
            attempt()
        raise OSError("offline test")

    return blocked


class TrialTests(IsolatedAsyncioTestCase):
    async def test_background_and_client_network_attempts_are_both_blocked(self):
        attempt = Mock()
        blocked = offline_guard(attempt)
        with self.assertRaises(OSError):
            Context().run(blocked)
        attempt.assert_not_called()
        with self.assertRaises(OSError):
            await asyncio.to_thread(blocked)
        with self.assertRaises(OSError):
            blocked()
        self.assertEqual(attempt.call_count, 2)

    async def test_actual_interleaved_commands_and_negative_controls(self):
        state = broker.start()
        provider = Stub()
        current = Mock()
        network = Mock()
        blocked = offline_guard(network)
        with (
            patch.object(socket.socket, "connect", new=blocked),
            patch("socket.getaddrinfo", new=blocked),
            patch.object(asyncio.get_running_loop(), "getaddrinfo", new=blocked),
            patch.object(harness, "scripted", side_effect=AssertionError) as canned,
        ):
            for step in range(1, 4):
                packets = await candidate.drive(state)
                self.assertEqual(len(provider.posts), (step - 1) * 2)
                if step == 2:
                    single, double = (json.loads(packets[case]["results"][0]) for case in broker.CASES)
                    self.assertEqual(double["entries"][1]["label"], "Pine bookshelf")
                    double["entries"][1]["label"] = "Painted astrolabe"
                    self.assertEqual(single, double)
                    for attack in ("swap", "extra", "changed", "mapping", "digest"):
                        altered = deepcopy(packets)
                        if attack == "swap":
                            altered["one"] = packets["two"]
                        elif attack == "extra":
                            altered["two"]["unsafe"] = harness.MARKER
                        elif attack == "mapping":
                            altered["one"]["results"] = {packets["one"]["results"][0]: harness.MARKER}
                        elif attack == "changed":
                            altered["two"]["results"][0] += harness.MARKER
                        else:
                            altered["two"]["proof"] = "0" * 64
                        with self.assertRaises(ValueError):
                            broker.advance(state, altered, step, provider, current)
                        self.assertEqual(len(provider.posts), 2)
                previous = len(provider.posts)
                filtered = workflow.filter_candidate(state, step, broker.encode(packets))
                broker.advance(state, broker.decode(filtered), step, provider, current)
                for body, case in zip(provider.posts[previous:], packets, strict=True):
                    self.assertEqual(broker.packet({k: v for k, v in body.items() if k != "provider"}), packets[case])
            self.assertEqual(state["phase"], "complete")
            self.assertEqual(state["attempts"], 5)
            self.assertEqual(current.call_count, 10)
            self.assertEqual(broker.tools(state["trials"]["one"]), ["location", "legal_actions", "context"])
            self.assertEqual(broker.tools(state["trials"]["two"]), ["location"])
            self.assertEqual([p["max_tokens"] for p in provider.posts], [1024, 1024, 994, 994, 964])
            checks = await candidate.drive(state)
            self.assertEqual(workflow.filter_candidate(state, 5, broker.encode(checks)), "111111")
            for post in provider.posts:
                self.assertEqual(post["model"], "z-ai/glm-5.3:free")
                self.assertEqual(post["provider"]["only"], ["decart/fp4"])
                self.assertIs(post["provider"]["allow_fallbacks"], False)
                self.assertIs(post["provider"]["require_parameters"], True)
                self.assertEqual(
                    post["provider"]["max_price"], dict(prompt=0, completion=0, request=0, image=0, audio=0)
                )
            raw = broker.encode([provider.posts, state])
            for forbidden in (harness.MARKER, "raw_", harness.CLUE, harness.OTHER_CLUE, "Authorization"):
                self.assertNotIn(forbidden, raw)
            state["trials"]["one"][1]["proof"] = "0" * 64
            with self.assertRaises(AssertionError):
                await candidate.drive(state)
        network.assert_not_called()
        canned.assert_not_called()

    async def test_catalog_price_checks_precede_each_post(self):
        packets = await candidate.drive(broker.start())
        for field in ("prompt", "completion", "request"):
            state, peer = broker.start(), Stub()
            peer.endpoint["pricing"][field] = "0.1"
            with self.assertRaises(ValueError):
                broker.advance(state, packets, 1, peer, Mock())
            self.assertEqual((state["phase"], state["attempts"], peer.posts), ("preflight", 0, []))

        state, peer = broker.start(), Stub()
        peer.endpoint["pricing"]["request"] = "0"

        def drift(path, body=None):
            result = peer(path, body)
            if body is not None:
                peer.endpoint["pricing"]["request"] = 1
            return result

        with self.assertRaises(ValueError):
            broker.advance(state, packets, 1, drift, Mock())
        self.assertEqual((state["phase"], state["attempts"], len(peer.posts)), ("preflight", 1, 1))

    async def test_same_decision_despite_changed_context_fails(self):
        state, provider = broker.start(), Stub(ignore=True, extra=True)
        for step in range(1, 5):
            broker.advance(state, await candidate.drive(state), step, provider, Mock())
        self.assertEqual(state["attempts"], 8)
        self.assertEqual(state["phase"], "model")
        self.assertFalse(broker.paired(state["trials"]))
        self.assertEqual(
            workflow.report(dict(GITHUB_RUN_ID="1", STAGES="111111"), HEAD, state)["conclusion"], "failure"
        )


def first():
    return {case: broker.packet(FIXTURE["initial"]) for case in broker.CASES}


class BoundaryTests(TestCase):
    def test_no_post_on_unverified_route_or_drift(self):
        prices = Stub().endpoint["pricing"]
        for invalid in (
            {"completion": "0"},
            {"prompt": "0"},
            dict(prices, prompt=False),
            dict(prices, completion=None),
            dict(prices, request=False),
            dict(prices, request=None),
            dict(prices, request=""),
            dict(prices, request="1e-9999"),
            dict(prices, prompt="-1"),
            dict(prices, discount=1),
            dict(prices, internal_reasoning="0.01"),
            dict(prices, unknown=0),
            dict(prices, overrides=[]),
            dict(prices, overrides=[{"min_prompt_tokens": 100, "prompt": "1"}]),
        ):
            peer = Stub()
            peer.endpoint["pricing"] = invalid
            with self.assertRaises(ValueError):
                broker.advance(broker.start(), first(), 1, peer, Mock())
            self.assertEqual(peer.posts, [])

        for change in (
            lambda s: s.key.clear(),
            lambda s: s.key.update(is_free_tier=False),
            lambda s: s.key.update(usage_daily=1),
            lambda s: s.route.update(id="openrouter/free"),
            lambda s: s.route["endpoints"].append(s.endpoint),
            lambda s: s.endpoint.update(status=-1),
            lambda s: s.endpoint.update(provider_name="Other"),
            lambda s: s.endpoint.update(tag="decart"),
            lambda s: s.endpoint.update(model_id="other:free"),
            lambda s: s.endpoint.update(quantization="fp8"),
            lambda s: s.endpoint.update(pricing=None),
            lambda s: s.endpoint["pricing"].update(completion="1e-9999"),
            *(lambda s, param=p: s.endpoint["supported_parameters"].remove(param) for p in broker.PARAMETERS),
        ):
            provider = Stub()
            change(provider)
            with self.assertRaises((ValueError, KeyError)):
                broker.advance(broker.start(), first(), 1, provider, Mock())
            self.assertFalse(provider.posts)
        request = Mock()
        with self.assertRaises(ValueError):
            broker.advance(broker.start(), first(), 2, request, Mock())
        request.assert_not_called()

    def test_no_retry_or_untrusted_output(self):
        for change in (
            lambda s: s.response.update(model="other"),
            lambda s: s.response.update(provider="Other"),
            lambda s: s.response["usage"].update(cost=1),
            lambda s: s.response["usage"].update(cost_details=dict(upstream_inference_cost=2)),
            lambda s: s.response["usage"].update(total_tokens=0),
            lambda s: s.response.update(choices=[]),
            lambda s: s.response.update(
                choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=harness.MARKER))]
            ),
        ):
            provider = Stub()
            change(provider)
            state = broker.start()
            with self.assertRaises(ValueError):
                broker.advance(state, first(), 1, provider, Mock())
            self.assertEqual(state["attempts"], 1)
            self.assertEqual(state["trials"]["one"], [])
        with self.assertRaises(ValueError):
            broker.decode('{"cost":1,"cost":0}')
        with self.assertRaises(ValueError):
            broker.decode('{"cost":NaN}')

    def test_model_cannot_choose_roll_or_send_arbitrary_args(self):
        provider = Stub()
        for args in ({"roll": 20}, {"offset": False}, {"query": harness.MARKER}):
            call = dict(type="function", id="one", function=dict(name="location", arguments=json.dumps(args)))
            msg = dict(role="assistant", content=None, tool_calls=[call])
            provider.response.update(choices=[dict(index=0, finish_reason="tool_calls", message=msg)])
            state = broker.start()
            with self.assertRaises(ValueError):
                broker.advance(state, first(), 1, provider, Mock())
            self.assertEqual(state["trials"]["one"], [])
            self.assertEqual(state["attempts"], 1)

    def test_no_redirect_and_bounded_read(self):
        with patch("http.client.HTTPSConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 307
            with self.assertRaises(ValueError):
                workflow.send("example.invalid", "/", harness.MARKER)
            client.request.assert_called_once()
            response.status = 200
            response.read.return_value = b" " * 101
            with self.assertRaises(ValueError):
                workflow.send("example.invalid", "/", harness.MARKER, limit=100)
            response.read.assert_called_once_with(101)

    def test_stale_before_post_and_round_limit(self):
        provider = Stub()
        with self.assertRaises(ValueError):
            broker.advance(broker.start(), first(), 1, provider, Mock(side_effect=[None, ValueError()]))
        self.assertFalse(provider.posts)
        with self.assertRaises(ValueError):
            broker.advance(broker.start(), first(), 5, provider, Mock())
        self.assertFalse(provider.posts)


class WorkflowTests(TestCase):
    def setUp(self):
        self.env = dict(
            GITHUB_EVENT_NAME="workflow_run",
            GITHUB_RUN_ATTEMPT="1",
            GITHUB_REPOSITORY=workflow.REPO,
            GITHUB_REF="refs/heads/main",
            GITHUB_WORKFLOW_REF=f"{workflow.REPO}/{FLOW}@refs/heads/main",
            GITHUB_SHA=BASE,
            GITHUB_WORKFLOW_SHA=BASE,
            M5_ENABLED="paired-v2",
            GITHUB_RUN_ID="200",
        )
        repo = dict(id=workflow.ID, full_name=workflow.REPO, fork=False, default_branch="main")
        self.pr = dict(
            number=31,
            state="open",
            merged=False,
            changed_files=1,
            base=dict(ref="release/m5", sha=BASE, repo=repo),
            head=dict(ref="codex/change", sha=HEAD, repo=repo),
        )
        self.run = dict(
            event="pull_request",
            run_attempt=1,
            head_repository=repo,
            head_branch="codex/change",
            head_sha=HEAD,
            path=".github/workflows/test.yml",
            workflow_id=8,
            pull_requests=[deepcopy(self.pr)],
        )
        self.event = dict(action="completed", repository=repo, workflow_run=self.run)
        self.api = {
            "branches/main": dict(protected=True, commit=dict(sha=BASE)),
            "actions/workflows/test.yml": dict(id=8),
            "pulls/31": self.pr,
            "pulls/31/files?per_page=100": [dict(filename="ai_dm/commands.py")],
            f"commits/{HEAD}/check-runs?filter=all&check_name={workflow.quote(workflow.CHECK)}&per_page=1": dict(
                total_count=0, check_runs=[]
            ),
        }
        self.now = datetime.now(timezone.utc)
        self.run_row = dict(
            id=200,
            created_at=self.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            status="in_progress",
            run_attempt=1,
            conclusion=None,
        )

    def test_selection(self):
        def select():
            return workflow.identity(self.env, self.event, self.api.__getitem__, select=True)

        self.assertEqual(select(), HEAD)
        for target, changes in (
            (self.env, dict(M5_ENABLED="")),
            (self.env, dict(GITHUB_REF="refs/heads/release/m5")),
            (self.env, dict(GITHUB_RUN_ATTEMPT="2")),
            (self.api["branches/main"], dict(protected=False)),
            (self.run, dict(head_sha=BASE)),
            (self.run, dict(workflow_id=9)),
            (self.run, dict(event="push")),
            (self.run, dict(pull_requests=[])),
            (self.run, dict(run_attempt=2)),
            (self.run, dict(head_repository=dict(id=1))),
            (self.pr["head"], dict(sha=BASE)),
            (self.pr["head"], dict(repo=dict(self.pr["head"]["repo"], fork=True))),
            (self.pr["base"], dict(ref="nightly")),
            (self.pr["base"], dict(sha=HEAD)),
            (self.pr, dict(state="closed")),
            (self.api["pulls/31/files?per_page=100"][0], dict(filename="docs/README.md")),
            (
                self.api[
                    f"commits/{HEAD}/check-runs?filter=all&check_name={workflow.quote(workflow.CHECK)}&per_page=1"
                ],
                dict(total_count=1, check_runs=[dict(name=workflow.CHECK)]),
            ),
        ):
            with patch.dict(target, changes), self.assertRaises(ValueError):
                select()

    def test_quota(self):
        for runs, total in (
            ([], 0),
            ([self.run_row] + [dict(self.run_row, id=i) for i in range(4)], 5),
            ([self.run_row], 2),
            ([self.run_row] + [dict(id=i, conclusion="failure") for i in range(5)], 6),
        ):
            with self.assertRaises(ValueError):
                workflow.quota(lambda _: dict(total_count=total, workflow_runs=runs), 200, self.now)

    def test_offline_job_handoff(self):
        provider, writes = Stub(), []

        def github(path, body=None):
            if path.startswith("actions/workflows/m5-model-check.yml/runs?"):
                return dict(total_count=1, workflow_runs=[self.run_row])
            if path == "check-runs":
                writes.append(body)
                return
            return self.api[path]

        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(os.environ, self.env, clear=True),
            patch.object(workflow, "github", github),
            patch.object(workflow, "openrouter", provider),
        ):
            event, outputs = Path(root) / "event", Path(root) / "output"
            os.environ.update(GITHUB_EVENT_PATH=str(event), GITHUB_OUTPUT=str(outputs))
            event.write_text(json.dumps(self.event))

            def job(mode):
                outputs.write_text("")
                workflow.main(mode)
                self.assertNotIn(harness.MARKER, outputs.read_text())
                return dict(line.split("=", 1) for line in outputs.read_text().splitlines())

            selected = job("select")
            self.assertEqual(selected["sha"], HEAD)
            del self.api["pulls/31/files?per_page=100"]
            os.environ.update(
                PR_HEAD=HEAD,
                M5_ACCOUNT=workflow.ACCOUNT,
                TURN="1",
                STATE=selected["state"],
                PACKET=broker.encode(first()),
            )
            self.assertEqual(job("infer")["phase"], "preflight")
            self.assertEqual(provider.posts, [])
            os.environ["OPENROUTER_API_KEY"] = harness.MARKER
            for step in range(1, 4):
                os.environ["TURN"] = str(step)
                state = broker.decode(os.environ["STATE"])
                packets = asyncio.run(candidate.drive(state))
                os.environ["PACKET"] = workflow.filter_candidate(state, step, broker.encode(packets))
                os.environ["STATE"] = job("infer")["state"]
            state = broker.decode(os.environ["STATE"])
            self.assertEqual(state["phase"], "complete")
            os.environ["STAGES"] = workflow.filter_candidate(
                state, 5, broker.encode(asyncio.run(candidate.drive(state)))
            )
            workflow.main("report")
            self.pr["head"]["sha"] = BASE
            with self.assertRaises(ValueError):
                workflow.main("report")
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0]["head_sha"], HEAD)
            self.assertEqual(writes[0]["conclusion"], "success")
            self.assertIn("18 + 0 vs DC 14", writes[0]["output"]["summary"])
            self.assertIn("3 verified tool results · location, legal_actions, context", writes[0]["output"]["summary"])
            with self.assertRaises(ValueError):
                workflow.filter_candidate(state, 5, broker.encode(dict(one="11111", two="1", other=harness.MARKER)))
            for field in (
                harness.MARKER,
                "messages",
                "tool_calls",
                "Authorization",
                harness.CASES["spines"],
                "action_ref",
            ):
                self.assertNotIn(field, json.dumps(writes))
            for flags, result in (("111110", "failure"), ("", "neutral"), ("rejected", "failure")):
                self.assertEqual(workflow.report(dict(self.env, STAGES=flags), HEAD, state)["conclusion"], result)

    def test_unanswered_tool_calls_are_not_reported_as_reads(self):
        state = broker.start()
        broker.advance(state, first(), 1, Stub(), Mock())
        summary = workflow.report(self.env, HEAD, state)["output"]["summary"]
        self.assertEqual(summary.count("0 verified tool results"), 2)
        self.assertNotIn("location", summary)

    def test_no_false_green(self):
        for phase, result in (
            ("route", "neutral"),
            ("preflight", "neutral"),
            ("continue", "neutral"),
            ("model", "failure"),
            ("diverged", "failure"),
        ):
            state = broker.start()
            state["phase"] = phase
            receipt = workflow.report(dict(self.env, STAGES="111111"), HEAD, state)
            self.assertEqual(receipt["conclusion"], result)
            self.assertNotIn("rolled", receipt["output"]["summary"])

    def test_workflow_structure(self):
        data = yaml.load(FLOW.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(data["on"], {"workflow_run": {"workflows": ["Test"], "types": ["completed"]}})
        self.assertEqual(data["permissions"], {})
        self.assertEqual(len(data["jobs"]), 11)
        for name, job in data["jobs"].items():
            api = name.startswith("api")
            self.assertEqual(job["runs-on"], "ubuntu-24.04")
            self.assertEqual("environment" in job, api)
            self.assertEqual("secrets." in str(job), api)
            self.assertEqual("write" in job["permissions"].values(), name == "report")
            if api:
                step = int(name[-1])
                previous = f"api{step-1}" if step > 1 else "select"
                self.assertIn(f"needs.{previous}.outputs.state", job["env"]["STATE"])
                self.assertIn(f"needs.bot{step}.outputs.packet", job["env"]["PACKET"])
                self.assertEqual(job["env"]["STATE"], data["jobs"][f"bot{step}"]["env"]["STATE"])
            for dependency, key in re.findall(r"needs\.([a-z0-9]+)\.outputs\.([a-z]+)", str(job)):
                self.assertIn(dependency, job["needs"])
                self.assertIn(key, data["jobs"][dependency]["outputs"])
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^actions/checkout@[a-f0-9]{40}$")
                    self.assertEqual(step["with"]["persist-credentials"], "false")
                    if api or name in ("select", "report"):
                        self.assertEqual(step["with"]["ref"], "${{ github.sha }}")
                if "run" in step:
                    self.assertNotIn("${{", step["run"])
        subprocess.run(["bash", "-n", "scripts/model_check/run-candidate.sh"], check=True)
