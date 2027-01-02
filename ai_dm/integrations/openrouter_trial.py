"""Explicit one-exchange profile for the protected synthetic trial. No default route or gameplay policy."""

import json
import re
from copy import deepcopy
from decimal import Decimal
from time import monotonic

from ai_dm.integrations import chat_api, provider
from ai_dm.integrations.tool_calls import ToolLimits, encode

ROOT = "https://openrouter.ai/api/v1"
MODEL = "prime-intellect/intellect-4:free"
TAG = "primeintellect/mxfp8"
PROVIDER = "PrimeIntellect"
PARAMETERS = {"tools", "tool_choice", "structured_outputs", "response_format", "max_tokens", "reasoning"}
ROUTING = {
    "only": [TAG],
    "order": [TAG],
    "allow_fallbacks": False,
    "require_parameters": True,
    "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0, "audio": 0},
}

BAD_REQUEST_TYPES = {
    "invalid_request",
    "invalid_prompt",
    "context_length_exceeded",
    "max_tokens_exceeded",
    "token_limit_exceeded",
    "string_too_long",
}
PROVIDER_CODES = BAD_REQUEST_TYPES | {
    "400",
    "invalid_request_error",
    "invalid_function_parameters",
    "invalid_json_schema",
    "invalid_type",
    "invalid_value",
    "unsupported_parameter",
    "unsupported_value",
}
REQUEST_FIELDS = {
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
}


def require(ok):
    if not ok:
        raise ValueError("trial unavailable")


def _wire_tools(tools):
    # JSON Schema uses ECMA-262. Translate only the two known Python end anchors on a detached copy.
    tools = deepcopy(tools)
    for tool in tools:
        function = tool["function"]
        if function["name"] == "rules":
            variants = function["parameters"]["properties"]["query"]["anyOf"]
            require(
                [variant["pattern"] for variant in variants]
                == [r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}\Z", r"^[A-Za-z][A-Za-z0-9 ]{0,63}\Z"]
            )
            for variant in variants:
                variant["pattern"] = variant["pattern"][:-2] + "$"
    return tools


def _rejection(raw):
    # Select constants only. Never search message text, metadata.raw, headers or arbitrary paths.
    data = provider.document(raw, 4096)
    require(data.keys() <= {"error", "id", "user_id", "openrouter_metadata"})
    error = data["error"]
    require(type(error) is dict and type(error["code"]) is int and error["code"] == 400)
    require(type(error["message"]) is str)
    metadata = error.get("metadata")
    if metadata is None:
        metadata = {}
    require(type(metadata) is dict)
    result = {}
    for key, allowed in (("error_type", BAD_REQUEST_TYPES), ("provider_code", PROVIDER_CODES)):
        value = metadata.get(key)
        require(value is None or type(value) is str)
        if value in allowed:
            result[key] = value
    params = [v for v in (error.get("param"), metadata.get("param"), metadata.get("field")) if v is not None]
    require(all(type(v) is str for v in params))
    if params and len(set(params)) == 1 and params[0] in REQUEST_FIELDS:
        result["field"] = params[0]
    return result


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
    require(row["tag"] == TAG and row["provider_name"] == PROVIDER and row.get("model_id") == MODEL)
    require(type(row["status"]) is int and row["status"] == 0 and row["quantization"] == "mxfp8")
    params = row["supported_parameters"]
    require(type(params) is list and all(type(p) is str for p in params) and PARAMETERS <= set(params))
    require(row["supports_tool_choice"]["auto"] is True)
    require(type(row["context_length"]) is int and row["context_length"] >= 16384)
    for name, minimum in (("max_completion_tokens", 1024), ("max_prompt_tokens", 15360)):
        if row.get(name) is not None:
            require(type(row[name]) is int and row[name] >= minimum)
    prices = row["pricing"]
    # On this pinned route only, an omitted flat fee adds no charge. Never default a token rate.
    allowed = {"prompt", "completion", "request", "discount", "internal_reasoning"}
    require(type(prices) is dict and {"prompt", "completion"} <= prices.keys() <= allowed)
    require(all(_zero(v) or (type(v) is str and re.fullmatch(r"0(?:\.0+)?", v)) for v in prices.values()))


def _accounting(data):
    require(data.pop("is_byok") is False and _zero(data.pop("cost")))
    details = data.pop("cost_details", None)
    if details is not None:
        require(
            {"upstream_inference_prompt_cost", "upstream_inference_completions_cost"}
            <= details.keys()
            <= {
                "upstream_inference_cost",
                "upstream_inference_prompt_cost",
                "upstream_inference_completions_cost",
                "upstream_inference_request_cost",
                "server_tool_cost",
            }
        )
        for name, value in details.items():
            require(_zero(value) or (name in {"upstream_inference_cost", "server_tool_cost"} and value is None))
    for group in ("prompt", "completion"):
        # Optional breakdowns may be unavailable. Never default authoritative counters to zero.
        key = group + "_tokens_details"
        counts = data.get(key)
        if counts is None:
            data.pop(key, None)
            continue
        require(type(counts) is dict)
        if group == "completion":
            for field in (
                "audio_tokens",
                "reasoning_tokens",
                "accepted_prediction_tokens",
                "rejected_prediction_tokens",
            ):
                if counts.get(field) is None:
                    counts.pop(field, None)
        # These counters are OpenRouter-only for their respective sides of a text exchange.
        extra = counts.pop("video_tokens" if group == "prompt" else "image_tokens", 0)
        require(type(extra) is int and extra == 0)
        for field, value in counts.items():
            require(type(value) is int and 0 <= value <= data[group + "_tokens"])
            if field in {"audio_tokens", "image_tokens"}:
                require(value == 0)
    return provider._usage(data)


def _project(response):
    # Keep the actual IDs, argument strings, call order and decision intact.
    choice = response["choices"][0]
    finish = choice["finish_reason"]
    # The normalized reason selects the shape. A null native reason supplies no extra signal.
    native = choice.pop("native_finish_reason")
    require(
        (finish == "stop" and native in ("stop", "completed", None))
        or (finish == "tool_calls" and native in ("tool_calls", None))
    )
    provider._choice(response)
    message = choice["message"]
    require(message.pop("reasoning", None) in (None, "") and message.pop("reasoning_details", None) in (None, []))
    if finish == "tool_calls":
        require(message.keys() == {"role", "content", "tool_calls"} and message["content"] in ("", None))
        require(type(message["tool_calls"]) is list and message["tool_calls"])
        message["content"] = None
        for index, call in enumerate(message["tool_calls"]):
            position = call.pop("index", index)
            require(type(position) is int and position == index)
            require(call.keys() == {"id", "type", "function"} and call["type"] == "function")
            require(call["function"].keys() == {"name", "arguments"})
            require(all(type(value) is str for value in (call["id"], *call["function"].values())))
    else:
        require(type(message["content"]) is str and message.keys() == {"role", "content"})


class Trial:
    """One synthetic submission only. No retries, even after a partially successful exchange."""

    limits = ToolLimits(timeout_seconds=60)

    def __init__(self, scope):
        self.scope = scope
        self.attempts = self.validated = self.metadata = self.ms = 0
        self.phase = "setup"
        self.failure = None
        self.rejection = {}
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

    def _http_status(self, status: int):
        if status == 400:
            self.failure = "http-400"
        elif status == 429:
            self.failure = "http-429"
        elif status != 200:
            self.failure = {3: "http-3xx", 4: "http-4xx", 5: "http-5xx"}.get(status // 100, "http-other")
        elif self.phase == "transport":
            self.failure = "body-200"

    def _bad_request(self, raw: str):
        self.rejection = _rejection(raw)

    async def _metadata(self, path, key):
        self.metadata += 1
        raw = await chat_api._exchange(ROOT + path, key, None, timeout=5, on_status=self._http_status)
        return _decode(raw)["data"]

    async def exchange(self, body, key):
        require(self.phase == "ready" and self.attempts < self.limits.max_rounds)
        self.phase = "preflight"
        require(
            body.keys() == {"model", "n", "stream", "max_tokens", "messages", "tools", "tool_choice", "response_format"}
        )
        require(body["tool_choice"] == "auto" and body["response_format"]["type"] == "json_schema")
        wire = encode(
            {**body, "tools": _wire_tools(body["tools"]), "provider": ROUTING, "reasoning": {"exclude": True}}
        ).encode()
        self._input += len(wire)
        require(self._input <= self.limits.max_input_bytes)
        _check_key(await self._metadata("/key", key))
        _check_route(await self._metadata("/models/" + MODEL + "/endpoints", key))

        self.failure = "no-status"
        self.phase = "transport"
        self.attempts += 1
        start = monotonic()
        try:
            raw = await chat_api._exchange(
                ROOT + "/chat/completions",
                key,
                wire,
                timeout=18,
                on_status=self._http_status,
                on_bad_request=self._bad_request,
            )
        finally:
            self.ms += round(1000 * (monotonic() - start))
        self._output += len(raw.encode())
        require(self._output <= self.limits.max_output_bytes)
        self.failure = "schema-200"
        response = _decode(raw)
        self.failure = "identity-200"
        require(response.pop("provider") == PROVIDER and response.pop("provider_tag", TAG) == TAG)
        require(response["model"] == MODEL and response["object"] == "chat.completion")
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", response["id"]) and response["id"] not in self._seen)
        self._seen.add(response["id"])
        require(type(response["created"]) is int and response["created"] > 0)
        self.failure = "accounting-200"
        total, completion = _accounting(response["usage"])
        self._tokens += total
        require(completion <= body["max_tokens"] and self._tokens <= self.limits.max_total_tokens)
        self.failure = "schema-200"
        require(type(response["choices"]) is list)
        (choice,) = response["choices"]
        required = {"message", "index", "finish_reason", "native_finish_reason"}
        require(required <= choice.keys() <= required | {"logprobs"})
        provider._check_metadata(response, choice)
        _project(response)
        # Only attribute behavior to the model once the complete provider envelope is understood.
        self.failure = None
        self.phase = "model"
        if choice["finish_reason"] == "stop":
            self.decision = provider.document(choice["message"]["content"], 4096)["choice"]
            require(type(self.decision) is dict)
        self.validated += 1
        self.phase = "ready" if self.decision is None else "final"
        # The unchanged provider validates full batches, argument and decision schemas, correlation and totals.
        return encode(response)
