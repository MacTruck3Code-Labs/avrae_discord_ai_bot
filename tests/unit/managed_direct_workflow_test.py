"""Offline activation, shell, cleanup and host-side disclosure checks for the manual trial."""

import json
import os
import subprocess
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import yaml

from scripts.direct_trial import evidence, run
from tests.unit.managed_direct_trial_test import ENV

FLOW = Path(".github/workflows/m5-direct-trial.yml")
LAUNCH = "scripts/direct_trial/launch.sh"
RESULT = {
    "status": "PASS",
    "phase": "complete",
    "cases": {
        "one": dict(
            passed=True, posts=3, replies=3, metadata=6, ms=42, tools=dict(location=1, context=1, legal_actions=1)
        ),
        "two": dict(passed=True, posts=2, replies=2, metadata=4, ms=10, tools=dict(location=1)),
    },
}


class WorkflowTests(TestCase):
    def test_only_pinned_protected_manual_main_uses_the_secret_once(self):
        data = yaml.load(FLOW.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(data["on"], {"workflow_dispatch": ""})
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertEqual(data["concurrency"]["cancel-in-progress"], "false")
        (job,) = data["jobs"].values()
        self.assertEqual(job["environment"], dict(name="m5-direct-main", deployment="false"))
        self.assertEqual(job["runs-on"], "ubuntu-24.04")
        for field in (
            "github.ref_protected",
            "github.repository_id == '1518579159'",
            "github.run_attempt == '1'",
            "github.ref == 'refs/heads/main'",
            "vars.M5_DIRECT_TRIAL_SHA == github.sha",
        ):
            self.assertIn(field, job["if"])
        checkout, build, trial = job["steps"]
        self.assertRegex(checkout["uses"], r"^actions/checkout@[0-9a-f]{40}$")
        self.assertEqual(checkout["with"], {"ref": "${{ github.sha }}", "persist-credentials": "false"})
        self.assertIn("docker build --no-cache", build["run"])
        self.assertEqual(trial["env"], dict(TRIAL_KEY="${{ secrets.M5_DIRECT_OPENROUTER_KEY }}"))
        self.assertEqual(FLOW.read_text().count("secrets."), 1)
        self.assertEqual(trial["run"], "bash " + LAUNCH)
        for step in (build, trial):
            self.assertNotIn("${{", step["run"])
            subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        subprocess.run(["bash", "-n", LAUNCH], check=True)

    def test_reject_dispatch_drift(self):
        run.guard(ENV)
        for field in (
            "GITHUB_REPOSITORY",
            "GITHUB_REPOSITORY_ID",
            "GITHUB_RUN_ID",
            "TRIAL_RUN_ID",
            "TRIAL_SHA",
            "GITHUB_SHA",
            "TRIAL_ACCOUNT",
            "GITHUB_EVENT_NAME",
            "GITHUB_REF",
            "GITHUB_REF_PROTECTED",
            "GITHUB_RUN_ATTEMPT",
            "GITHUB_WORKFLOW_REF",
            "GITHUB_WORKFLOW_SHA",
        ):
            with self.assertRaises(ValueError):
                run.guard({**ENV, field: "different"})

    def test_report_cannot_export_free_text_or_pass_incomplete_evidence(self):
        with self.assertRaises(ValueError):
            evidence.summary(ENV["GITHUB_SHA"], '{"status":"FAIL",' + json.dumps(RESULT)[1:])
        for change in (
            lambda r: r.update(message="canary"),
            lambda r: r.update(status="canary"),
            lambda r: r["cases"].pop("two"),
            lambda r: r["cases"]["one"].update(passed=False),
            lambda r: r["cases"]["one"]["tools"].update(canary=1),
            lambda r: r["cases"]["one"].update(posts=9),
            lambda r: r["cases"]["two"].update(replies=1),
            lambda r: r["cases"]["two"].update(ms=True),
        ):
            copy = deepcopy(RESULT)
            change(copy)
            with self.assertRaises(ValueError):
                evidence.summary(ENV["GITHUB_SHA"], json.dumps(copy))

    def test_transport_label_is_closed_and_bound_to_a_failed_attempt(self):
        rejected = deepcopy(RESULT)
        rejected.update(status="NOT TESTED", phase="transport", failure="http-4xx")
        row = rejected["cases"]["two"]
        row.update(passed=False, replies=1)
        text, passed = evidence.summary(ENV["GITHUB_SHA"], json.dumps(rejected))
        self.assertFalse(passed)
        self.assertIn("http-4xx", text)
        for invalid in (
            dict(RESULT, failure="http-4xx"),
            dict(rejected, status="FAIL"),
            dict(rejected, phase="preflight"),
            dict(rejected, cases={}),
            dict(rejected, failure="http-418"),
            dict(rejected, failure="http-429\nCanary"),
            dict(rejected, failure="http-4xx\nCanary"),
            dict(rejected, failure=["http-4xx"]),
            dict(rejected, failure=None),
        ):
            with self.assertRaises(ValueError):
                evidence.summary(ENV["GITHUB_SHA"], json.dumps(invalid))
        row.update(replies=2)
        with self.assertRaises(ValueError):
            evidence.summary(ENV["GITHUB_SHA"], json.dumps(rejected))
        rejected.update(phase="preflight", failure="http-429")
        with self.assertRaises(ValueError):
            evidence.summary(ENV["GITHUB_SHA"], json.dumps(rejected))
        row.update(metadata=5)
        text, passed = evidence.summary(ENV["GITHUB_SHA"], json.dumps(rejected))
        self.assertFalse(passed)
        self.assertIn("HTTP 429", text)
        with self.assertRaises(ValueError):
            evidence.summary(ENV["GITHUB_SHA"], json.dumps(dict(rejected, failure="schema-200")))

    def test_rejection_labels_must_match_a_failed_400_post(self):
        details = dict(error_type="invalid_request", provider_code="invalid_json_schema", field="response_format")
        rejected = dict(deepcopy(RESULT), status="NOT TESTED", phase="transport", failure="http-400", rejection=details)
        rejected["cases"]["two"].update(passed=False, replies=1)
        for invalid in (
            dict(RESULT, rejection=details),
            dict(rejected, failure="http-429"),
            dict(rejected, phase="preflight"),
            dict(rejected, rejection={}),
            dict(rejected, rejection=dict(details, field="tools.0.Canary")),
            dict(rejected, rejection=dict(details, error_type="invalid_request\nCanary")),
            dict(rejected, rejection=dict(details, provider_code=400)),
            dict(rejected, rejection=dict(details, provider_code="Canary")),
            dict(rejected, rejection=dict(details, raw="Canary")),
        ):
            with self.assertRaises(ValueError):
                evidence.summary(ENV["GITHUB_SHA"], json.dumps(invalid))

    def test_keyless_shell_rehearsal(self):
        # Stand-ins are first on the path. No GitHub access, Docker invocation or actual key.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "trial-image").write_text("sha256:" + "a" * 64)
            (root / "git").write_text(
                '#!/bin/bash\nset -eu\n[[ -z "${TRIAL_KEY:-}" ]]\n'
                'case "$1" in\n'
                'rev-parse) echo "$TRIAL_SHA";;\n'
                "status) exit 0;;\n"
                'ls-remote) printf "%s\\trefs/heads/main\\n" "$TRIAL_SHA";;\n'
                "*) exit 1;;\nesac\n"
            )
            (root / "docker").write_text(
                '#!/bin/bash\nset -eu\n[[ "$1" == rm ]] && exit 0\n'
                '[[ "$1" == run && -z "${TRIAL_KEY:-}" && "$*" != *Canary* ]]\n'
                '[[ "$*" == *--read-only* && "$*" == *--pull=never* && "$*" == *--log-driver* ]]\n'
                '[[ "$*" == *dst=/run/secrets,readonly* && "$*" == *scripts.direct_trial.run* ]]\n'
                '[[ "$(stat -c %a "$RUNNER_TEMP"/avrae.*/key/llm_api_key)" == 400 ]]\n'
                'printf "%s" "$FAKE_RESULT"\n'
            )
            for name in ("git", "docker"):
                (root / name).chmod(0o700)
            stop = deepcopy(RESULT)
            stop.update(status="NOT TESTED", phase="transport", failure="http-429")
            stop["cases"]["two"].update(passed=False, replies=1)
            details = dict(error_type="invalid_request", provider_code="invalid_json_schema", field="response_format")
            bad = dict(stop, failure="http-400", rejection=details)
            for result, expected, label in (
                (json.dumps(RESULT), 0, "one confirmed roll"),
                (json.dumps(stop), 1, "HTTP 429"),
                (
                    json.dumps(bad),
                    1,
                    "HTTP 400 · error_type=invalid_request · provider_code=invalid_json_schema"
                    " · field=response_format",
                ),
                (json.dumps(dict(bad, rejection={"field": "Canary"})), 1, "invalid or missing evidence"),
                (json.dumps(dict(stop, failure="Canary")), 1, "invalid or missing evidence"),
                ("Canary", 1, "invalid or missing evidence"),
            ):
                env = dict(
                    ENV,
                    PATH=tmp + ":" + os.defpath,
                    TRIAL_KEY="Canary",
                    RUNNER_ENVIRONMENT="github-hosted",
                    RUNNER_TEMP=tmp,
                    GITHUB_STEP_SUMMARY=str(root / "summary"),
                    FAKE_RESULT=result,
                )
                (root / "summary").write_text("")
                proc = subprocess.run(["bash", LAUNCH], env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected)
                self.assertFalse(list(root.glob("avrae.*")))
                self.assertNotIn("Canary", proc.stdout + proc.stderr + (root / "summary").read_text())
                self.assertIn(label, proc.stdout)
                self.assertIn(label, (root / "summary").read_text())
                if expected:
                    self.assertIn("NOT TESTED", proc.stdout)
