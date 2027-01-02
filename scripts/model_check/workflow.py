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
    require(env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"] and env["M5_ENABLED"] == "enabled-v1")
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
    # Reserve four attempts even for failed or cancelled runs. Include an hour
    # of margin for scheduling and execution. Never rely on a dollar balance.
    start = (now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    page = get(f"actions/workflows/{WORKFLOW}/runs?event=workflow_run&created=%3E%3D{start}&per_page=100")
    runs = page["workflow_runs"]
    require(len(runs) == page["total_count"] <= 100)
    (current,) = [r for r in runs if r["id"] == run_id]
    created = datetime.strptime(current["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    require(timedelta(0) <= now - created < timedelta(minutes=30))
    require(current["run_attempt"] == 1 and current["status"] == "in_progress")
    reserved = [r for r in runs if r["conclusion"] != "skipped" or r["run_attempt"] != 1]
    require(len(reserved) <= 10 and current in reserved)
    # Every concurrent run and any that just finished could still occupy
    # four slots in this rolling minute. Missing timestamps fail closed.
    cutoff = (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    require(sum(r["status"] != "completed" or r["updated_at"] >= cutoff for r in reserved) <= 4)


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in values.items():
            require("\n" not in str(value) and "\r" not in str(value))
            print(f"{key}={value}", file=stream)


def report(env, sha):
    phase = env.get("PHASE")
    stages = env.get("STAGES", "")
    tools = env.get("TOOLS", "")
    attempts = env.get("ATTEMPTS", "")
    require(
        not tools
        or all(name in ("location", "context", "rules", "adventure", "legal_actions") for name in tools.split(","))
    )
    require(attempts in ("", "0", "1", "2", "3", "4"))
    result, note = "NOT TESTED", "No verified provider exchange or candidate replay."
    if env.get("PROBE") != broker.REVIEWED:
        note = "Offline fixture unavailable or different from reviewed synthetic data."
    elif phase == "model":
        result, note = "FAIL", "The model did not return a supported sequence and proposal within budget."
    elif phase == "preflight":
        note = "Free route, capabilities, quota, identity or activation unverified."
    elif phase == "route":
        note = "Provider unavailable or response identity, usage or cost unverified."
    elif phase == "proposal" and attempts in ("2", "3", "4") and "legal_actions" in tools.split(","):
        note = "Model proposed the issued bookshelf inspection. Candidate replay incomplete."
        if stages == "mismatch":
            result, note = "FAIL", "Model proposed inspection. Candidate request sequence diverged."
        elif re.fullmatch("[01]{5}", stages):
            reads = tools.split(",")
            complete = "location" in reads and "context" in reads and reads.index("location") < reads.index("context")
            result = "PASS" if stages == "11111" and complete and int(attempts) >= 3 else "FAIL"
            note = "Model proposed inspection. "
            note += " · ".join(
                f"{name} {'ok' if flag == '1' else 'unverified'}"
                for name, flag in zip(
                    ("Invocation", "retrieval", "execution", "disclosure", "duplicate denial"), stages
                )
            )
            if stages[2] == "1":
                note += ". Synthetic confirmation. Avrae rolled Investigation once, fixed 18 + 0 vs DC 14, success."
    summary = (
        f"PR head `{sha}` · registered `/avrae-dm` · synthetic Discord and campaign · spines\n\n"
        f"Configured `{broker.MODEL}` / `{broker.TAG}` · POST attempts {attempts or 'unknown'} · "
        f"validated model reads in order · {tools or 'none observed'}\n\n{note}\n\n"
        "Advisory replay only. No live Discord or operator acceptance."
    )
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
    event = broker.decode(Path(env["GITHUB_EVENT_PATH"]).read_bytes())

    def current():
        sha = identity(env, event, github)
        require(sha == env["PR_HEAD"])
        return sha

    if mode == "select":
        output(sha=identity(env, event, github, select=True))
    elif mode == "infer":
        exchange = broker.Exchange()
        try:
            require(env["M5_ACCOUNT"] == ACCOUNT and env["OPENROUTER_API_KEY"])
            quota(github, int(env["GITHUB_RUN_ID"]), datetime.now(timezone.utc))
            exchange.run(env["PROBE"], openrouter, current)
        finally:
            output(
                phase=exchange.reason,
                tools=",".join(exchange.tools),
                attempts=exchange.attempts,
                turns=broker.encode(exchange.turns) if exchange.reason == "proposal" else "",
            )
    elif mode == "report":
        github("check-runs", report(env, current()))
    else:
        raise ValueError("unknown mode")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception:
        # No exception text, URLs, environment dumps, raw completions or PR-controlled annotations.
        print("Advisory stopped. No verified pass.")
        sys.exit(1 if sys.argv[1] == "report" else 0)
