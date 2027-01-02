"""Shared stdlib wire checks. The trusted controller imports no application or candidate code."""

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path
from time import monotonic

MODEL = "z-ai/glm-5.3:free"
TAG = "decart/fp4"
PROVIDER = "Decart"
REVIEWED = "3e33095594b2e08db8eb6e7f3135af6ebd76964fa4105233210d2cfaa212a810"
PARAMETERS = {"tools", "tool_choice", "structured_outputs", "response_format"}
ROUTE = {
    "only": [TAG],
    "order": [TAG],
    "allow_fallbacks": False,
    "require_parameters": True,
    "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0, "audio": 0},
}


def require(ok):
    if not ok:
        raise ValueError("unverified")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def decode(raw):
    def unique(items):
        require(len(dict(items)) == len(items))
        return dict(items)

    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: require(False), parse_float=Decimal)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def zero(value):
    return (type(value) in (int, Decimal) and value == 0) or (
        type(value) is str and re.fullmatch(r"0(?:\.0+)?", value) is not None
    )


def preflight(request):
    key = request("/key")["data"]
    require(key["is_free_tier"] is True and zero(key["usage_daily"]) and zero(key["byok_usage_daily"]))
    route = request(f"/models/{MODEL}/endpoints")["data"]
    require(route["id"] == MODEL)
    (endpoint,) = [row for row in route["endpoints"] if row["tag"] == TAG]
    require(endpoint["provider_name"] == PROVIDER and type(endpoint["status"]) is int and endpoint["status"] == 0)
    require(type(endpoint["supported_parameters"]) is list and PARAMETERS <= set(endpoint["supported_parameters"]))
    # Provider name alone in a completion is meaningful only for a unique endpoint.
    require(sum(row["provider_name"] == PROVIDER for row in route["endpoints"]) == 1)
    require(endpoint.get("model_id") == MODEL and endpoint.get("quantization") == "fp4")
    prices = endpoint["pricing"]
    # On this pinned route only, an omitted flat fee adds no charge. Never default a token rate.
    allowed = {"prompt", "completion", "request", "discount", "internal_reasoning"}
    require(type(prices) is dict and {"prompt", "completion"} <= prices.keys() <= allowed)
    require(all(map(zero, prices.values())))


def usage(response):
    require("error" not in response and response["model"] == MODEL and response["provider"] == PROVIDER)
    require(response.get("provider_tag", TAG) == TAG)
    data = response["usage"]
    require(data["is_byok"] is False and zero(data["cost"]))
    require(all(map(zero, data.get("cost_details", {}).values())))
    counts = {name: data[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens")}
    require(all(type(value) is int and value > 0 for value in counts.values()))
    require(counts["total_tokens"] == counts["prompt_tokens"] + counts["completion_tokens"])
    return counts


CASES = ("one", "two")


def start():
    return dict(phase="continue", attempts=0, ms=0, trials={case: [] for case in CASES})


def finished(history):
    return bool(history and history[-1]["decision"])


def tools(history):
    return [name for turn in history for name, _ in turn["calls"]]


def reply(turn):
    """Re-encode only a provider's previously validated decision or typed calls."""
    if turn["decision"]:
        message = dict(role="assistant", content=encode({"choice": turn["decision"]}))
    else:
        calls = [
            dict(id=name, type="function", function=dict(name=name, arguments=encode(args)))
            for name, args in turn["calls"]
        ]
        message = dict(role="assistant", content=None, tool_calls=calls)
    choice = dict(message=message, finish_reason="stop" if turn["decision"] else "tool_calls")
    return dict(choices=[choice], usage=turn["usage"])


def packet(body):
    # Keep prompts and full requests out of runner outputs. Forward actual tool bytes, never a result lookup key.
    return dict(proof=digest(body), results=[m["content"] for m in body["messages"] if m["role"] == "tool"])


def validate(state, packets, step):
    """Run on the container's host AND again on the protected runner before any external request."""
    require(state["phase"] == "continue" and 1 <= step <= 4)
    active = {case for case in CASES if not finished(state["trials"][case])}
    require(active and packets.keys() == active)
    requests = {}
    for case in active:
        spec = decode(Path(__file__).with_name("bookshelf.spec.json").read_bytes())
        require(digest(spec) == REVIEWED)
        body = spec["initial"]
        history = state["trials"][case]
        require(len(history) == step - 1 and body["model"] == MODEL)
        data = packets[case]
        require(data.keys() == {"proof", "results"} and type(data["results"]) is list)
        require(len(data["results"]) == len(tools(history)))
        results = iter(data["results"])
        reads = {}
        tokens, inputs = 16384, 65536
        for turn in history:
            require(turn["proof"] == digest(body) and not turn["decision"])
            inputs -= len(encode(body).encode())
            tokens -= turn["usage"]["total_tokens"]
            body["max_tokens"] = min(body["max_tokens"] - turn["usage"]["completion_tokens"], tokens)
            body["messages"].append(reply(turn)["choices"][0]["message"])
            for name, args in turn["calls"]:
                content = next(results)
                key = name
                if name == "context" and args["subject_ref"] == reads["location"]["entries"][1]["ref"]:
                    key = "other"
                require(hashlib.sha256(content.encode()).hexdigest() == spec["result_sha256"][case][key])
                reads[name] = decode(content)
                body["messages"].append(dict(role="tool", tool_call_id=name, content=content))
        require(inputs >= len(encode(body).encode()) and body["max_tokens"] > 0)
        require(digest(body) == data["proof"])
        requests[case] = body, reads
    return requests


def check_arguments(name, args, reads):
    require(type(args) is dict)
    args = args.copy()
    if name in ("location", "adventure", "rules", "legal_actions"):
        offset = args.get("offset", 0)
        require(type(offset) is int and offset == 0)
        args.pop("offset", None)
    if name == "legal_actions":
        require(args.pop("group", "actions") == "actions")
    if name in ("location", "legal_actions"):
        require(not args)
    elif name in ("context", "adventure"):
        require("location" in reads)
        location = reads["location"]
        if name == "context":
            require(args.pop("subject_ref") in [row["ref"] for row in location["entries"]])
        require(args == {"location_ref": location["location_ref"]})
    elif name == "rules":
        require(args == {"mode": "id", "query": reads["context"]["citation"]["definition_id"]})
    else:
        raise ValueError("unreviewed tool")


def project(response, history, body, reads, counts):
    """Do not choose tools or actions on behalf of the model."""
    (choice,) = response["choices"]
    require(type(choice["index"]) is int and choice["index"] == 0 and "error" not in choice)
    message = choice["message"]
    require(message["role"] == "assistant" and message.get("refusal") is None)
    turn = dict(proof=digest(body), usage=counts, calls=[], ids=[], decision=None)
    if choice["finish_reason"] == "stop":
        require(not message.get("tool_calls") and "location" in reads)
        final = decode(message["content"])
        require(final.keys() == {"choice"})
        decision = final["choice"]
        if decision != {"kind": "clarify_target"}:
            require("legal_actions" in reads)
            require(
                decision
                in [dict(kind="propose", action_ref=o["action_ref"]) for o in reads["legal_actions"]["entries"]]
            )
        turn["decision"] = decision
        return turn

    require(choice["finish_reason"] == "tool_calls" and message.get("content") in (None, "") and len(history) < 3)
    seen = set(reads)
    ids = {identifier for prior in history for identifier in prior["ids"]}
    for item in message["tool_calls"]:
        require(item.keys() == {"type", "id", "function"} and item["type"] == "function")
        require(re.fullmatch("[A-Za-z0-9_-]{1,128}", item["id"]) and digest(item["id"]) not in ids)
        ids.add(digest(item["id"]))
        turn["ids"].append(digest(item["id"]))
        function = item["function"]
        require(function.keys() == {"name", "arguments"} and len(function["arguments"].encode()) <= 4096)
        name, args = function["name"], decode(function["arguments"])
        require(name not in seen)
        check_arguments(name, args, reads)
        seen.add(name)
        turn["calls"].append([name, args])
    require(turn["calls"])
    return turn


def paired(trials):
    single, double = trials["one"], trials["two"]
    return (
        all(finished(h) and "location" in tools(h) for h in (single, double))
        and {"context", "legal_actions"} <= set(tools(single))
        and single[-1]["decision"]["kind"] == "propose"
        and double[-1]["decision"]["kind"] == "clarify_target"
    )


def advance(state, packets, step, request, current):
    """At most one new completion per unfinished trial. Only prior protected jobs supply history."""
    requests = validate(state, packets, step)
    for case in CASES:
        if case not in requests:
            continue
        history = state["trials"][case]
        body, reads = requests[case]
        state["phase"] = "preflight"
        current()
        preflight(request)
        current()
        state["phase"] = "route"
        state["attempts"] += 1
        started = monotonic()
        try:
            response = request("/chat/completions", {**body, "provider": ROUTE})
        finally:
            state["ms"] += round((monotonic() - started) * 1000)
        counts = usage(response)
        state["phase"] = "model"
        require(counts["completion_tokens"] <= body["max_tokens"])
        require(sum(row["usage"]["total_tokens"] for row in history) + counts["total_tokens"] <= 16384)
        history.append(project(response, history, body, reads, counts))
    if all(map(finished, state["trials"].values())):
        state["phase"] = "complete" if paired(state["trials"]) else "model"
    else:
        state["phase"] = "continue"
