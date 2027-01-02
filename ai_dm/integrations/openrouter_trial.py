"""Explicit one-exchange profile for the protected synthetic trial. No default route or gameplay policy."""

import json
import re
from decimal import Decimal
from time import monotonic

from ai_dm.integrations import chat_api, provider
from ai_dm.integrations.tool_calls import ToolLimits, encode

ROOT = "https://openrouter.ai/api/v1"
MODEL = "z-ai/glm-5.3:free"
TAG = "decart/fp4"
PROVIDER = "Decart"
PARAMETERS = {"tools", "tool_choice", "structured_outputs", "response_format", "max_tokens", "reasoning"}
ROUTING = {
    "only": [TAG],
    "order": [TAG],
    "allow_fallbacks": False,
    "require_parameters": True,
    "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0, "audio": 0},
}


def require(ok):
    if not ok:
        raise ValueError("trial unavailable")


def _decode(raw):
    # A tiny nonzero cost must never underflow to a float zero.
    value = json.loads(
        raw, object_pairs_hook=provider.unique_object, parse_constant=provider.invalid_constant, parse_float=Decimal
    )
    require(type(value) is dict and "error" not in value)
    return value


def _zero(value):
    return type(value) in (int, Decimal) and value == 0


def _check_key(key):
    require(key["is_free_tier"] is True)
    require(all(_zero(key[k]) for k in ("usage", "usage_daily", "byok_usage", "byok_usage_daily")))


def _check_route(route):
    require(route["id"] == MODEL and type(route["endpoints"]) is list)
    # A response may name only the provider. Reject ambiguous tags, variants or regional siblings.
    (row,) = [
        r
        for r in route["endpoints"]
        if r["provider_name"] == PROVIDER or r["tag"] == TAG or r["tag"].startswith(TAG + "/")
    ]
    require(row["tag"] == TAG and row["provider_name"] == PROVIDER and row.get("model_id", MODEL) == MODEL)
    require(type(row["status"]) is int and row["status"] == 0 and row["quantization"] == "fp4")
    params = row["supported_parameters"]
    require(type(params) is list and PARAMETERS <= set(params))
    require(type(row["context_length"]) is int and row["context_length"] >= 16384)
    for name, minimum in (("max_completion_tokens", 1024), ("max_prompt_tokens", 15360)):
        if row.get(name) is not None:
            require(type(row[name]) is int and row[name] >= minimum)
    prices = row["pricing"]
    require({"prompt", "completion", "request"} <= prices.keys())
    require(all(_zero(v) or (type(v) is str and re.fullmatch(r"0(?:\.0+)?", v)) for v in prices.values()))


def _accounting(data):
    require(data.pop("is_byok") is False and _zero(data.pop("cost")))
    details = data.pop("cost_details", {})
    require(
        details.keys()
        <= {
            "upstream_inference_cost",
            "upstream_inference_prompt_cost",
            "upstream_inference_completions_cost",
            "server_tool_cost",
        }
    )
    for name, value in details.items():
        require(_zero(value) or (name in {"upstream_inference_cost", "server_tool_cost"} and value is None))
    for group in ("prompt", "completion"):
        counts = data.get(group + "_tokens_details", {})
        # These counters are OpenRouter-only for their respective sides of a text exchange.
        extra = counts.pop("video_tokens" if group == "prompt" else "image_tokens", 0)
        require(type(extra) is int and extra == 0)
        for field, value in counts.items():
            require(type(value) is int and 0 <= value <= data[group + "_tokens"])
            if field in {"audio_tokens", "image_tokens"}:
                require(value == 0)
    return provider._usage(data)


def _project(response):
    # This is the only adaptation. Keep the actual IDs, argument strings, call order and decision intact.
    choice = response["choices"][0]
    finish = choice["finish_reason"]
    require(finish in ("stop", "tool_calls") and choice.pop("native_finish_reason") == finish)
    provider._choice(response)
    message = choice["message"]
    require(message.pop("reasoning", None) in (None, "") and message.pop("reasoning_details", None) in (None, []))
    if finish == "tool_calls":
        require(message["content"] in ("", None))
        message["content"] = None
        for index, call in enumerate(message["tool_calls"]):
            position = call.pop("index", index)
            require(type(position) is int and position == index)
    else:
        require(type(message["content"]) is str and message.keys() == {"role", "content"})
        return provider.document(message["content"], 4096)["choice"]


class Trial:
    """One synthetic submission only. No retries, even after a partially successful exchange."""

    limits = ToolLimits(timeout_seconds=60)

    def __init__(self, scope):
        self.scope = scope
        self.attempts = self.validated = self.metadata = self.ms = 0
        self.phase = "setup"
        self.decision = None
        self._seen = set()
        self._input = self._output = self._tokens = 0

    def check_config(self, environ, endpoint, model, scopes):
        require(self.phase == "setup" and scopes == {self.scope})
        require(model == MODEL and endpoint == ROOT + "/chat/completions")
        require(environ.get("GITHUB_ACTIONS") == "true" and environ.get("GITHUB_REF_PROTECTED") == "true")
        require(
            environ.get("GITHUB_RUN_ATTEMPT") == "1" and environ.get("TRIAL_ACCOUNT") == "dedicated-free-no-byok-v1"
        )
        self.phase = "ready"

    async def exchange(self, body, key):
        require(self.phase == "ready" and self.attempts < self.limits.max_rounds)
        self.phase = "preflight"
        require(
            body.keys() == {"model", "n", "stream", "max_tokens", "messages", "tools", "tool_choice", "response_format"}
        )
        require(body["tool_choice"] == "auto" and body["response_format"]["type"] == "json_schema")
        wire = encode({**body, "provider": ROUTING, "reasoning": {"exclude": True}}).encode()
        self._input += len(wire)
        require(self._input <= self.limits.max_input_bytes)
        self.metadata += 1
        info = _decode(await chat_api._exchange(ROOT + "/key", key, None, timeout=5))
        _check_key(info["data"])
        self.metadata += 1
        endpoints = _decode(await chat_api._exchange(ROOT + "/models/" + MODEL + "/endpoints", key, None, timeout=5))
        _check_route(endpoints["data"])

        self.phase = "transport"
        self.attempts += 1
        start = monotonic()
        try:
            raw = await chat_api._exchange(ROOT + "/chat/completions", key, wire, timeout=18)
        finally:
            self.ms += round(1000 * (monotonic() - start))
        self._output += len(raw.encode())
        require(self._output <= self.limits.max_output_bytes)
        response = _decode(raw)
        require(response.pop("provider") == PROVIDER and response.pop("provider_tag", TAG) == TAG)
        require(response["model"] == MODEL and response["object"] == "chat.completion")
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", response["id"]) and response["id"] not in self._seen)
        self._seen.add(response["id"])
        require(type(response["created"]) is int and response["created"] > 0)
        total, completion = _accounting(response["usage"])
        self._tokens += total
        require(completion <= body["max_tokens"] and self._tokens <= self.limits.max_total_tokens)
        require(type(response["choices"]) is list)
        (choice,) = response["choices"]
        require(choice.keys() <= {"message", "index", "logprobs", "finish_reason", "native_finish_reason"})
        require("index" in choice and choice["finish_reason"] != "error" and "native_finish_reason" in choice)
        provider._check_metadata(response, choice)
        require(choice["message"]["role"] == "assistant" and "error" not in choice["message"])
        self.phase = "model"
        self.decision = _project(response)
        if choice["finish_reason"] == "stop":
            require(type(self.decision) is dict)
        self.validated += 1
        self.phase = "ready" if self.decision is None else "final"
        # The unchanged provider validates full batches, argument and decision schemas, correlation and totals.
        return encode(response)
