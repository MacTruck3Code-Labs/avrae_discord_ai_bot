"""GitHub-hosted, default-branch controller. Execute with python3 -I -S."""

import http.client
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

if __package__:
    from . import broker
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import broker

REPO = "MacTruck3Code-Labs/avrae_discord_ai_bot"
ID = 1518579159
WORKFLOW = "m5-model-check.yml"
CHECK = "M5 synthetic model advisory"
ACCOUNT = "exclusive-free-40-day-16-minute-v1"
RELEVANT = (
    "ai_dm/",
    "cogs5e/",
    "utils/",
    "gamedata/",
    "scripts/selfhost/",
    "scripts/model_check/",
    "tests/unit/",
    "tests/selfhost/",
    "docker/selfhost/",
    "requirements.txt",
    "Dockerfile.selfhost",
    ".github/workflows/" + WORKFLOW,
)
require = broker.require


def send(host, path, token, body=None, limit=1048576):
    # No proxy settings, redirects, retries, response logging or caller-supplied origins.
    require(token and "\n" not in token and "\r" not in token)
    headers = {"User-Agent": "avrae-advisory", "Authorization": "Bearer " + token, "Content-Type": "application/json"}
    client = http.client.HTTPSConnection(host, timeout=15)
    try:
        if body is None:
            client.request("GET", path, headers=headers)
        else:
            client.request("POST", path, broker.encode(body).encode(), headers)
        response = client.getresponse()
        require(response.status in (200, 201))
        data = response.read(limit + 1)
        require(0 < len(data) <= limit)
        return broker.decode(data)
    finally:
        client.close()


def github(path, body=None):
    return send("api.github.com", f"/repos/{REPO}/{path}", os.environ["GH_TOKEN"], body, 4 << 20)


def openrouter(path, body=None):
    return send("openrouter.ai", "/api/v1" + path, os.environ["OPENROUTER_API_KEY"], body, 16384 if body else 262144)


def repository(repo):
    return repo["id"] == ID and repo["full_name"] == REPO and repo["fork"] is False


def identity(env, event, get, *, select=False):
    require(env["GITHUB_EVENT_NAME"] == "workflow_run" and env["GITHUB_RUN_ATTEMPT"] == "1")
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REF"] == "refs/heads/main")
    require(env["GITHUB_WORKFLOW_REF"] == f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/main")
    require(env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"] and env["M5_ENABLED"] == "paired-v2")
    require(event["action"] == "completed" and repository(event["repository"]))
    require(event["repository"]["default_branch"] == "main")
    main = get("branches/main")
    require(main["protected"] is True and main["commit"]["sha"] == env["GITHUB_SHA"])
    run = event["workflow_run"]
    require(run["event"] == "pull_request" and run["run_attempt"] == 1 and repository(run["head_repository"]))
    require(
        run["path"] == ".github/workflows/test.yml" and run["workflow_id"] == get("actions/workflows/test.yml")["id"]
    )
    (link,) = run["pull_requests"]
    number, sha = link["number"], run["head_sha"]
    require(type(number) is int and number > 0 and re.fullmatch("[0-9a-f]{40}", sha))
    pr = get(f"pulls/{number}")
    require(pr["number"] == number and pr["state"] == "open" and pr["merged"] is False)
    require(repository(pr["base"]["repo"]) and repository(pr["head"]["repo"]))
    require(re.fullmatch(r"main|release/m[0-9]+", pr["base"]["ref"]))
    require(link["base"]["ref"] == pr["base"]["ref"] and run["head_branch"] == pr["head"]["ref"])
    require(re.fullmatch("[0-9a-f]{40}", link["base"]["sha"]) and link["base"]["sha"] == pr["base"]["sha"])
    require(sha == link["head"]["sha"] == pr["head"]["sha"])
    require(0 < pr["changed_files"] <= 100)
    if select:
        # The files API may include patches. Only the keyless selector needs it.
        files = get(f"pulls/{number}/files?per_page=100")
        require(len(files) == pr["changed_files"])
        require(
            any(row.get(key, "").startswith(RELEVANT) for row in files for key in ("filename", "previous_filename"))
        )
    existing = get(f"commits/{sha}/check-runs?filter=all&check_name={quote(CHECK)}&per_page=1")
    require(existing["total_count"] == 0 and existing["check_runs"] == [])
    return sha


def quota(get, run_id, now):
    # Reserve eight attempts even for failed or cancelled runs. Include an hour
    # of margin for scheduling and execution. Never rely on a dollar balance.
    start = (now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    page = get(f"actions/workflows/{WORKFLOW}/runs?event=workflow_run&created=%3E%3D{start}&per_page=100")
    runs = page["workflow_runs"]
    require(len(runs) == page["total_count"] <= 100)
    (current,) = [r for r in runs if r["id"] == run_id]
    created = datetime.strptime(current["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    require(timedelta(0) <= now - created < timedelta(minutes=50))
    require(current["run_attempt"] == 1 and current["status"] == "in_progress")
    reserved = [r for r in runs if r["conclusion"] != "skipped" or r["run_attempt"] != 1]
    require(len(reserved) <= 5 and current in reserved)
    # Every concurrent run and any that just finished could still occupy
    # eight slots in this rolling minute. Missing timestamps fail closed.
    cutoff = (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    require(sum(r["status"] != "completed" or r["updated_at"] >= cutoff for r in reserved) <= 2)


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in values.items():
            require("\n" not in str(value) and "\r" not in str(value))
            print(f"{key}={value}", file=stream)


def filter_candidate(state, step, raw):
    """Untrusted stdout may never become a runner command, unchecked job output or log."""
    require(0 < len(raw) <= 32768)
    data = broker.decode(raw)
    if step == 5:
        require(state["phase"] == "complete" and broker.paired(state["trials"]))
        require(data.keys() == set(broker.CASES))
        require(re.fullmatch("[01]{5}", data["one"]) and re.fullmatch("[01]", data["two"]))
        return data["one"] + data["two"]
    broker.validate(state, data, step)
    return broker.encode(data)


def report(env, sha, state):
    trials = state["trials"]
    phase, stages = state["phase"], env.get("STAGES", "")
    attempts, ms = state["attempts"], state["ms"]
    require(type(attempts) is int and 0 <= attempts <= 8 and type(ms) is int and ms >= 0)
    result = "NOT TESTED"
    notes = {
        "continue": "Missing candidate or protected step.",
        "preflight": "Free route, identity, capabilities, quota or activation unverified.",
        "route": "Provider unreachable or response identity, usage or cost unverified.",
        "model": "Unsupported decision, exhausted budget or no appropriate change between rooms.",
        "diverged": "Candidate request or disclosure did not match the approved trial.",
        "complete": "Missing candidate confirmation or audience evidence.",
    }
    note = notes[phase]
    if phase in ("diverged", "model") or stages == "rejected":
        result = "FAIL"
    elif phase == "complete" and re.fullmatch("[01]{6}", stages):
        require(broker.paired(trials) and attempts == sum(map(len, trials.values())))
        result = "PASS" if stages == "111111" else "FAIL"
        note = "One shelf · model proposed inspection. "
        note += " · ".join(
            f"{name} {'ok' if flag == '1' else 'unverified'}"
            for name, flag in zip(
                ("invocation", "retrieval", "execution", "disclosure", "duplicate denial"), stages[:5]
            )
        )
        if stages[2] == "1":
            note += ". Confirmed, one fixed Investigation 18 + 0 vs DC 14, success."
        note += "\n\nTwo shelves · model requested clarification. "
        note += "Private delivery, no roll or state change." if stages[5] == "1" else "Delivery or state unverified."
    summary = (
        f"PR head `{sha}` · registered `/avrae-dm` · synthetic Discord and campaigns · spines\n\n"
        f"Configured `{broker.MODEL}` · recorded POST attempts {attempts} · completion time {ms} ms\n\n"
    )
    for case in broker.CASES:
        # A final tool request without a validated follow-up is not evidence of a read.
        names = broker.tools(trials[case][:-1])
        require(set(names) <= {"location", "context", "rules", "adventure", "legal_actions"})
        summary += f"spines-{case} · {len(trials[case])} validated responses · {len(names)} verified tool results"
        summary += f" · {', '.join(names)}\n\n" if names else "\n\n"
    summary += note + "\n\nPaired advisory only. No live Discord or full operator acceptance."
    return {
        "name": CHECK,
        "head_sha": sha,
        "status": "completed",
        "conclusion": {"PASS": "success", "FAIL": "failure", "NOT TESTED": "neutral"}[result],
        "details_url": f"https://github.com/{REPO}/actions/runs/{int(env['GITHUB_RUN_ID'])}",
        "output": {"title": f"{result} · {sha[:12]}", "summary": summary},
    }


def main(mode):
    env = os.environ
    if mode == "filter":
        try:
            packet = filter_candidate(broker.decode(env["STATE"]), int(env["TURN"]), sys.stdin.buffer.read(32769))
        except Exception:
            packet = "rejected"
        output(packet=packet)
        return

    event = broker.decode(Path(env["GITHUB_EVENT_PATH"]).read_bytes())

    def current():
        require(identity(env, event, github) == env["PR_HEAD"])

    if mode == "select":
        output(sha=identity(env, event, github, select=True), state=broker.encode(broker.start()))
        return
    state = broker.decode(env["STATE"])
    if mode == "infer":
        try:
            require(env["M5_ACCOUNT"] == ACCOUNT and env["OPENROUTER_API_KEY"])
            quota(github, int(env["GITHUB_RUN_ID"]), datetime.now(timezone.utc))
            packets = broker.decode(env["PACKET"])
            broker.advance(state, packets, int(env["TURN"]), openrouter, current)
        except Exception:
            if state["phase"] == "continue":
                state["phase"] = "diverged" if env.get("PACKET") == "rejected" else "preflight"
        output(phase=state["phase"], state=broker.encode(state))
    elif mode == "report":
        current()
        github("check-runs", report(env, env["PR_HEAD"], state))
    else:
        raise ValueError("unknown mode")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception:
        print("Advisory stopped. No verified pass.")
        sys.exit(0 if sys.argv[1] == "select" else 1)
