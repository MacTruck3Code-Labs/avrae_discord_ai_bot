"""Stdlib host-side allowlist. Never emit container stdout, error text or untrusted strings."""

import json
import os
import re
import sys

# Independent of the application and provider. Accept only fixed labels for the last failed request.
HTTP_FAILURES = {"http-3xx", "http-4xx", "http-400", "http-429", "http-5xx", "http-other"}
HTTP_LABELS = {"http-400": "HTTP 400", "http-429": "HTTP 429"}
BAD_REQUEST_TYPES = {
    "invalid_request",
    "invalid_prompt",
    "context_length_exceeded",
    "max_tokens_exceeded",
    "token_limit_exceeded",
    "string_too_long",
}
REJECTION_LABELS = {
    "error_type": BAD_REQUEST_TYPES,
    "provider_code": BAD_REQUEST_TYPES
    | {
        "400",
        "invalid_request_error",
        "invalid_function_parameters",
        "invalid_json_schema",
        "invalid_type",
        "invalid_value",
        "unsupported_parameter",
        "unsupported_value",
    },
    "field": {
        "model",
        "messages",
        "max_tokens",
        "n",
        "stream",
        "tools",
        "tool_choice",
        "response_format",
        "reasoning",
        "provider",
    },
}
TRANSPORT_FAILURES = {
    *HTTP_FAILURES,
    "no-status",
    "body-200",
    "schema-200",
    "identity-200",
    "accounting-200",
}


def check(valid):
    if not valid:
        raise ValueError("invalid report")


def unique_object(items):
    check(len(dict(items)) == len(items))
    return dict(items)


def summary(sha, raw):
    check(len(raw) <= 4096 and re.fullmatch("[0-9a-f]{40}", sha))
    result = json.loads(raw, object_pairs_hook=unique_object)
    fields = {"status", "phase", "cases"}
    if result.get("phase") == "transport" or (result.get("phase") == "preflight" and "failure" in result):
        fields.add("failure")
    if result.get("phase") == "transport" and result.get("failure") == "http-400" and "rejection" in result:
        fields.add("rejection")
    check(result.keys() == fields)
    status, phase, cases = result["status"], result["phase"], result["cases"]
    check(status in {"PASS", "FAIL", "NOT TESTED"})
    check(phase in {"setup", "preflight", "transport", "ready", "model", "final", "complete"})
    check(type(cases) is dict and list(cases) in ([], ["one"], ["one", "two"]))
    lines = [f"Direct synthetic API trial · {status} · {phase} · {sha}"]
    if "failure" in result:
        failure = result["failure"]
        allowed = HTTP_FAILURES if phase == "preflight" else TRANSPORT_FAILURES
        check(status == "NOT TESTED" and cases and type(failure) is str and failure in allowed)
        lines[0] += " · " + HTTP_LABELS.get(failure, failure)
    if "rejection" in result:
        details = result["rejection"]
        check(type(details) is dict and details and details.keys() <= REJECTION_LABELS.keys())
        for key, allowed in REJECTION_LABELS.items():
            if key in details:
                check(type(details[key]) is str and details[key] in allowed)
                lines[0] += f" · {key}={details[key]}"
    for case, row in cases.items():
        check(row.keys() == {"passed", "posts", "replies", "metadata", "ms", "tools"})
        posts, replies, metadata, ms = (row[k] for k in ("posts", "replies", "metadata", "ms"))
        check(all(type(n) is int for n in (posts, replies, metadata, ms)))
        check(0 <= replies <= posts <= 4 and 2 * posts <= metadata <= 8 and 0 <= ms <= 120000)
        tools = row["tools"]
        check(tools.keys() <= {"location", "context", "legal_actions", "rules", "adventure"})
        check(all(type(count) is int and count == 1 for count in tools.values()))
        check(type(row["passed"]) is bool)
        if "failure" in result:
            if case == next(reversed(cases)):
                check(not row["passed"])
                if phase == "transport":
                    check(posts == replies + 1 and metadata == 2 * posts)
                else:
                    check(posts == replies and metadata - 2 * posts in (1, 2))
            else:
                check(row["passed"])
        assertion = "unverified"
        if row["passed"]:
            check(posts == replies and metadata == 2 * posts and "location" in tools and posts >= 2)
            if case == "one":
                check({"context", "legal_actions"} <= tools.keys() and posts >= 3)
                assertion = "one confirmed roll, replay denied, private clue and public search verified"
            else:
                assertion = "private clarification, zero rolls and writes"
        lines.append(
            f"spines-{case} · {posts} POST attempts · {replies} envelopes · "
            f"{metadata} metadata attempts · {ms} ms · "
            f"tools used once each [{', '.join(sorted(tools))}] · {assertion}"
        )
    complete = len(cases) == 2 and all(r["passed"] for r in cases.values())
    check((status == "PASS") == (phase == "complete") == complete)
    return "\n\n".join(lines), complete


if __name__ == "__main__":
    try:
        output, passed = summary(os.environ["GITHUB_SHA"], sys.stdin.buffer.read(4097))
    except Exception:
        output, passed = "Direct synthetic API trial · NOT TESTED · invalid or missing evidence", False
    print(output)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        print(output, file=stream)
    raise SystemExit(0 if passed else 1)
