"""Protected-main only. Stdlib, no imports from the application or PR. One synthetic scenario."""

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

MODEL = "z-ai/glm-5.3:free"
TAG = "decart/fp4"
PROVIDER = "Decart"
REVIEWED = "ad4728553f7c0e8e7060f32f6aa5789de97cbef4ea0a026ed51a405257909442"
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
    prices = endpoint["pricing"]
    require({"prompt", "completion", "request"} <= prices.keys() and all(map(zero, prices.values())))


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


def fixture():
    data = decode(Path(__file__).with_name("bookshelf.spec.json").read_bytes())
    require(digest(data) == REVIEWED)
    return data


def proposal(reads):
    action = reads["legal_actions"]["result"]["entries"][0]["action_ref"]
    return {"choice": {"kind": "propose", "action_ref": action}}


def reply(reads, names, counts):
    # Only tool names, counts and request digests need to cross job boundaries.
    if names:
        calls = [
            {"type": "function", "id": name, "function": {"name": name, "arguments": encode(reads[name]["arguments"])}}
            for name in names
        ]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
    else:
        message = {"role": "assistant", "content": encode(proposal(reads))}
    choice = {"message": message, "finish_reason": "tool_calls" if names else "stop"}
    return {"choices": [choice], "usage": counts}


def project(response, reads, seen, ids):
    """Rebuild from the finite catalog. No raw strings from a completion enter subsequent requests or jobs."""
    (choice,) = response["choices"]
    require(type(choice["index"]) is int and choice["index"] == 0 and "error" not in choice)
    message = choice["message"]
    require(message["role"] == "assistant" and message.get("refusal") is None)
    if choice["finish_reason"] == "stop":
        require("legal_actions" in seen and not message.get("tool_calls"))
        require(decode(message["content"]) == proposal(reads))
        return []

    require(choice["finish_reason"] == "tool_calls" and message.get("content") in (None, ""))
    names = []
    for item in message["tool_calls"]:
        require(
            item["type"] == "function" and re.fullmatch("[A-Za-z0-9_-]{1,128}", item["id"]) and item["id"] not in ids
        )
        require(item.keys() == {"type", "id", "function"} and item["function"].keys() == {"name", "arguments"})
        ids.add(item["id"])
        function = item["function"]
        name = function["name"]
        require(name in reads and name not in seen and name not in names)
        if name in ("context", "adventure"):
            require("location" in seen)
        if name == "rules":
            require("context" in seen)
        args = decode(function["arguments"])
        if name != "context" and type(args.get("offset")) is int and args["offset"] == 0:
            del args["offset"]
        if name == "legal_actions" and args.get("group") == "actions":
            del args["group"]
        require(args == reads[name]["arguments"])
        names.append(name)
    require(names)
    return names


class Exchange:
    def __init__(self):
        self.attempts = 0
        self.tools = []
        self.turns = []
        self.reason = "preflight"

    def run(self, probe, request, current):
        require(probe == REVIEWED)
        data = fixture()
        body, reads = data["initial"], data["reads"]
        require(body["model"] == MODEL and body["max_tokens"] == 1024)
        seen, ids = set(), set()
        tokens, inputs = 16384, 65536
        for _ in range(4):
            inputs -= len(encode(body).encode())
            require(inputs >= 0 and body["max_tokens"] > 0)
            self.reason = "preflight"
            current()
            preflight(request)
            current()
            self.reason = "route"
            self.attempts += 1
            response = request("/chat/completions", {**body, "provider": ROUTE})
            counts = usage(response)
            self.reason = "model"
            tokens -= counts["total_tokens"]
            left = body["max_tokens"] - counts["completion_tokens"]
            require(min(tokens, left) >= 0)
            names = project(response, reads, seen, ids)
            self.turns.append([digest(body), names, counts])
            if not names:
                self.reason = "proposal"
                return
            self.tools.extend(names)
            seen.update(names)
            body["messages"].append(reply(reads, names, counts)["choices"][0]["message"])
            for name in names:
                body["messages"].append(
                    {"role": "tool", "tool_call_id": name, "content": encode(reads[name]["result"])}
                )
            body["max_tokens"] = min(left, tokens)
        raise ValueError("round limit")
