"""Offline Actions protocol, fail-closed controls and registered command replay. No credentials."""

import json
import os
import socket
import subprocess
import tempfile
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
    """Different orders and batch sizes from the catalog probe are intentional."""

    def __init__(self, plan=(("location", "legal_actions"), ("context",), ())):
        self.plan = iter(plan)
        self.posts = []
        self.key = dict(is_free_tier=True, usage_daily=0, byok_usage_daily=0)
        self.endpoint = dict(
            tag=broker.TAG,
            provider_name=broker.PROVIDER,
            status=0,
            supported_parameters=sorted(broker.PARAMETERS),
            pricing=dict(prompt="0", completion="0.0", request="0"),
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
        names = next(self.plan)
        message = dict(role="assistant", content=None, reasoning=harness.MARKER)
        if names:
            message["tool_calls"] = [
                dict(
                    type="function",
                    id=f"raw_{name}",
                    function=dict(name=name, arguments=json.dumps(FIXTURE["reads"][name]["arguments"])),
                )
                for name in names
            ]
        else:
            ref = FIXTURE["reads"]["legal_actions"]["result"]["entries"][0]["action_ref"]
            message["content"] = json.dumps({"choice": dict(kind="propose", action_ref=ref)})
        choice = dict(index=0, finish_reason="tool_calls" if names else "stop", message=message)
        return {"choices": [choice], **self.response}


class ReplayTests(IsolatedAsyncioTestCase):
    async def test_offline_catalog_and_model_selected_path(self):
        with (
            patch.object(socket.socket, "connect", side_effect=AssertionError) as network,
            patch("socket.getaddrinfo", side_effect=AssertionError) as dns,
        ):
            actual = await candidate.catalog()
            self.assertEqual(actual, FIXTURE)
            self.assertEqual(broker.digest(actual), broker.REVIEWED)
            provider = Stub()
            check = Mock()
            exchange = broker.Exchange()
            exchange.run(broker.digest(actual), provider, check)
            self.assertEqual(check.call_count, 6)
            self.assertEqual(exchange.tools, ["location", "legal_actions", "context"])
            self.assertEqual(exchange.reason, "proposal")
            self.assertEqual([post["max_tokens"] for post in provider.posts], [1024, 994, 964])
            for post in provider.posts:
                self.assertEqual(post["model"], "z-ai/glm-5.3:free")
                self.assertEqual(post["provider"]["only"], ["decart/fp4"])
                self.assertIs(post["provider"]["allow_fallbacks"], False)
                self.assertIs(post["provider"]["require_parameters"], True)
                self.assertEqual(set(post["provider"]["max_price"].values()), {0})
            raw = broker.encode([provider.posts, exchange.turns])
            for forbidden in (harness.MARKER, "raw_", harness.CLUE, harness.OTHER_CLUE, "Authorization"):
                self.assertNotIn(forbidden, raw)
            self.assertEqual(await candidate.replay(exchange.turns), "11111")
            exchange.turns[1][0] = "0" * 64
            self.assertEqual(await candidate.replay(exchange.turns), "mismatch")
        network.assert_not_called()
        dns.assert_not_called()

    async def test_skipping_context_cannot_pass(self):
        exchange = broker.Exchange()
        exchange.run(broker.REVIEWED, Stub((("legal_actions",), ())), Mock())
        self.assertEqual(await candidate.replay(exchange.turns), "10000")


class BoundaryTests(TestCase):
    def test_no_post_on_unverified_route_or_drift(self):
        for change in (
            lambda s: s.key.clear(),
            lambda s: s.key.update(is_free_tier=False),
            lambda s: s.key.update(usage_daily=1),
            lambda s: s.route.update(id="openrouter/free"),
            lambda s: s.route["endpoints"].append(s.endpoint),
            lambda s: s.endpoint.update(status=-1),
            lambda s: s.endpoint.update(provider_name="Other"),
            lambda s: s.endpoint.update(tag="decart"),
            lambda s: s.endpoint.update(pricing={"prompt": 0}),
            lambda s: s.endpoint["pricing"].update(request=False),
            lambda s: s.endpoint["pricing"].update(completion="1e-9999"),
            lambda s: s.endpoint["pricing"].update(internal_reasoning="0.01"),
            *(lambda s, param=p: s.endpoint["supported_parameters"].remove(param) for p in broker.PARAMETERS),
        ):
            provider = Stub()
            change(provider)
            with self.assertRaises((ValueError, KeyError)):
                broker.Exchange().run(broker.REVIEWED, provider, Mock())
            self.assertFalse(provider.posts)
        request = Mock()
        with self.assertRaises(ValueError):
            broker.Exchange().run("0" * 64, request, Mock())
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
            exchange = broker.Exchange()
            with self.assertRaises(ValueError):
                exchange.run(broker.REVIEWED, provider, Mock())
            self.assertEqual(exchange.attempts, 1)
            self.assertEqual(exchange.turns, [])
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
            provider.plan = iter([("location",)])
            exchange = broker.Exchange()
            with self.assertRaises(ValueError):
                exchange.run(broker.REVIEWED, provider, Mock())
            self.assertEqual(exchange.tools, [])
            self.assertEqual(exchange.attempts, 1)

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
            broker.Exchange().run(broker.REVIEWED, provider, Mock(side_effect=[None, ValueError()]))
        self.assertFalse(provider.posts)
        provider = Stub((("location",), ("context",), ("adventure",), ("legal_actions",), ()))
        with self.assertRaises(ValueError):
            broker.Exchange().run(broker.REVIEWED, provider, Mock())
        self.assertEqual(len(provider.posts), 4)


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
            M5_ENABLED="enabled-v1",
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
            ([self.run_row] + [dict(id=i, conclusion="failure") for i in range(10)], 11),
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
            workflow.main("select")
            self.assertEqual(outputs.read_text().strip(), "sha=" + HEAD)
            del self.api["pulls/31/files?per_page=100"]  # No PR diffs in the provider or writer jobs.
            os.environ.update(PR_HEAD=HEAD, PROBE=broker.REVIEWED, M5_ACCOUNT=workflow.ACCOUNT)
            with self.assertRaises(KeyError):
                workflow.main("infer")
            self.assertEqual(provider.posts, [])
            os.environ["OPENROUTER_API_KEY"] = harness.MARKER
            workflow.main("infer")
            values = dict(line.split("=", 1) for line in outputs.read_text().splitlines())
            self.assertNotIn(harness.MARKER, outputs.read_text())
            self.assertEqual(len(json.loads(values["turns"])), 3)
            os.environ.update({k.upper(): v for k, v in values.items()})
            os.environ.update(STAGES="11111")
            workflow.main("report")
            self.pr["head"]["sha"] = BASE
            with self.assertRaises(ValueError):
                workflow.main("report")
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0]["head_sha"], HEAD)
            self.assertEqual(writes[0]["conclusion"], "success")
            self.assertIn("18 + 0 vs DC 14", writes[0]["output"]["summary"])
            self.assertNotIn(harness.MARKER, json.dumps(writes))

    def test_no_false_green(self):
        for phase, stages, result in (
            ("route", "11111", "neutral"),
            ("preflight", "", "neutral"),
            ("proposal", "", "neutral"),
            ("model", "", "failure"),
            ("proposal", "10000", "failure"),
            ("proposal", "mismatch", "failure"),
        ):
            receipt = workflow.report(
                dict(
                    self.env,
                    PHASE=phase,
                    STAGES=stages,
                    PROBE=broker.REVIEWED,
                    ATTEMPTS="3",
                    TOOLS="location,context,legal_actions",
                ),
                HEAD,
            )
            self.assertEqual(receipt["conclusion"], result)
            self.assertNotIn("rolled", receipt["output"]["summary"])

    def test_workflow_structure(self):
        data = yaml.load(FLOW.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(data["on"], {"workflow_run": {"workflows": ["Test"], "types": ["completed"]}})
        self.assertEqual(data["permissions"], {})
        self.assertEqual(set(data["jobs"]), {"probe", "infer", "replay", "report"})
        for name, job in data["jobs"].items():
            self.assertEqual(job["runs-on"], "ubuntu-24.04")
            self.assertEqual("environment" in job, name == "infer")
            self.assertEqual("secrets." in str(job), name == "infer")
            self.assertEqual("write" in job["permissions"].values(), name == "report")
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^actions/checkout@[a-f0-9]{40}$")
                    self.assertEqual(step["with"]["persist-credentials"], "false")
                    if name in ("infer", "report"):
                        self.assertEqual(step["with"]["ref"], "${{ github.sha }}")
                if "run" in step:
                    self.assertNotIn("${{", step["run"])
        subprocess.run(["bash", "-n", "scripts/model_check/run-candidate.sh"], check=True)
