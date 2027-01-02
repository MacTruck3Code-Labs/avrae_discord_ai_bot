"""Stateless completion boundary. No default client, credentials or endpoint."""

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol

from ai_dm.integrations import tool_calls as tc


@dataclass(frozen=True)
class Request:
    version: str
    system: str
    action: str
    max_tokens: int


class TransientError(Exception):
    """Only explicitly transient transport failures are retryable."""


class Provider(Protocol):
    async def complete(self, request: Request) -> str:
        """Return one untrusted JSON document. Honor cancellation and token limits."""


class ToolProvider(Provider, Protocol):
    async def complete_with_tools(
        self,
        request: Request,
        *,
        tools: tuple[tc.ToolDefinition, ...],
        lookup: tc.Lookup,
        final: type[tc.Final],
        limits: tc.ToolLimits = tc.ToolLimits(),
    ) -> tc.Final:
        """Return a validated proposal or raise ToolError. Caller cancellation propagates."""


def unique_object(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def invalid_constant(value: str):
    raise ValueError("invalid JSON constant")


def document(raw: str, limit: int) -> dict:
    if type(raw) is not str or len(raw) > limit or len(raw.encode()) > limit:
        raise ValueError("invalid completion size")
    obj = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if type(obj) is not dict:
        raise ValueError("expected object")
    return obj


class ChatCompletions:
    """OpenAI-compatible wire mapping. Operator supplies a bounded async transport."""

    def __init__(self, model: str, post: Callable[[dict], Awaitable[str]]):
        self._model = model
        self._post = post

    def _body(self, request: Request) -> dict:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.action},
            ],
            "max_tokens": request.max_tokens,
            "stream": False,
            "n": 1,
        }

    async def complete(self, request: Request) -> str:
        raw = await self._post(self._body(request))
        choice = _choice(document(raw, 8192))
        message = choice["message"]
        if (
            choice["finish_reason"] != "stop"
            or message.keys() - {"role", "content"}
            or type(message["content"]) is not str
        ):
            raise ValueError("invalid assistant message")
        return message["content"]

    async def complete_with_tools(
        self,
        request: Request,
        *,
        tools: tuple[tc.ToolDefinition, ...],
        lookup: tc.Lookup,
        final: type[tc.Final],
        limits: tc.ToolLimits = tc.ToolLimits(),
    ) -> tc.Final:
        try:
            if type(limits) is not tc.ToolLimits:
                raise ValueError("invalid limits")
            deadline = asyncio.get_running_loop().time() + limits.timeout_seconds
            return await asyncio.wait_for(
                self._exchange(request, tools, lookup, final, limits, deadline), limits.timeout_seconds
            )
        except Exception:
            # Transport, lookup and validation errors may contain private inputs.
            # Raise outside the handler to discard their exception context.
            pass
        raise tc.ToolError("tool completion unavailable")

    async def _exchange(
        self,
        request: Request,
        tools: tuple[tc.ToolDefinition, ...],
        lookup: tc.Lookup,
        final: type[tc.Final],
        limits: tc.ToolLimits,
        deadline: float,
    ) -> tc.Final:
        if type(request.max_tokens) is not int or not 1 <= request.max_tokens <= 8192:
            raise ValueError("invalid completion budget")
        for field in (self._model, request.system, request.action):
            if type(field) is not str or len(field) > limits.max_input_bytes or not field.strip():
                raise ValueError("invalid input")

        body = self._body(request)
        body["tools"] = tc.describe(tools)
        body["tool_choice"] = "auto"
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "final", "schema": tc.schema(final)}}
        definitions = {tool.name: tool for tool in tools}
        seen_ids = set()
        seen_calls = set()
        input_left = limits.max_input_bytes
        output_left = limits.max_output_bytes
        tokens_left = limits.max_total_tokens
        completion_left = request.max_tokens

        for round_number in range(1, limits.max_rounds + 1):
            body["max_tokens"] = min(completion_left, tokens_left)
            encoded = tc.encode(body)
            input_left -= len(encoded.encode())
            if input_left < 0:
                raise ValueError("input budget exceeded")
            # Give the transport a detached snapshot of exactly the charged body.
            _check_deadline(deadline)
            raw = await self._post(json.loads(encoded))
            _check_deadline(deadline)
            response = document(raw, min(output_left, 16384))
            output_left -= len(raw.encode())
            choice = _choice(response)
            _check_metadata(response, choice)
            total, completion = _usage(response["usage"])
            tokens_left -= total
            completion_left -= completion
            if tokens_left < 0 or completion_left < 0:
                raise ValueError("token budget exceeded")

            message = choice["message"]
            if choice["finish_reason"] == "stop" and message.keys() == {"role", "content"}:
                proposal = tc.validate(final, document(message["content"], 4096))
                _check_deadline(deadline)
                return proposal
            if (
                choice["finish_reason"] != "tool_calls"
                or message.keys() - {"role", "content", "tool_calls"}
                or message.get("content") is not None
                or round_number == limits.max_rounds
                or min(completion_left, tokens_left, input_left, output_left) <= 0
            ):
                raise ValueError("invalid or exhausted tool round")

            # Validate the entire batch before even the first read. No retries.
            calls = _calls(message["tool_calls"], definitions, seen_ids, seen_calls, limits.max_calls)
            body["messages"].append(message)
            for call in calls:
                _check_deadline(deadline)
                result = await lookup(call)
                _check_deadline(deadline)
                body["messages"].append(tc.result_message(call, result, definitions[call.name].result))
        raise ValueError("no final answer")


def _check_deadline(deadline: float):
    # Also guard synchronous validation and late returns from cooperative I/O.
    if asyncio.get_running_loop().time() >= deadline:
        raise asyncio.TimeoutError()


def _choice(response: dict) -> dict:
    choices = response.get("choices")
    if type(choices) is not list or len(choices) != 1 or "error" in response:
        raise ValueError("invalid response")
    choice = choices[0]
    if type(choice) is not dict or choice.keys() - {"message", "finish_reason", "index", "logprobs"}:
        raise ValueError("unexpected choice fields")
    message = choice.get("message")
    if type(message) is not dict or message.get("role") != "assistant":
        raise ValueError("invalid assistant message")
    # Strip only empty response metadata before validating or reusing the message.
    if message.pop("refusal", None) is not None or message.pop("annotations", []) != []:
        raise ValueError("unexpected assistant metadata")
    return choice


def _check_metadata(response: dict, choice: dict) -> None:
    if response.keys() - {"choices", "usage", "id", "object", "created", "model", "system_fingerprint", "service_tier"}:
        raise ValueError("unexpected response fields")
    if response.get("object", "chat.completion") != "chat.completion" or type(response.get("created", 0)) is not int:
        raise ValueError("invalid completion metadata")
    for key in ("id", "model", "system_fingerprint", "service_tier"):
        if key in response and type(response[key]) is not str:
            if key not in ("system_fingerprint", "service_tier") or response[key] is not None:
                raise ValueError("invalid completion metadata")
    index = choice.get("index", 0)
    if type(index) is not int or index != 0 or choice.get("logprobs") is not None:
        raise ValueError("invalid choice metadata")


def _usage(usage: dict) -> tuple[int, int]:
    required = {"prompt_tokens", "completion_tokens", "total_tokens"}
    details = {
        "prompt_tokens_details": {"audio_tokens", "cached_tokens", "cache_write_tokens", "image_tokens", "text_tokens"},
        "completion_tokens_details": {
            "audio_tokens",
            "reasoning_tokens",
            "text_tokens",
            "accepted_prediction_tokens",
            "rejected_prediction_tokens",
        },
    }
    if type(usage) is not dict or not required <= usage.keys() <= required | details.keys():
        raise ValueError("invalid usage fields")
    # Breakdowns describe tokens already included in the authoritative counters.
    for key, allowed in details.items():
        counts = usage.get(key, {})
        if type(counts) is not dict or counts.keys() - allowed:
            raise ValueError("invalid token details")
        if any(type(count) is not int or count < 0 for count in counts.values()):
            raise ValueError("invalid token detail count")
    if any(type(usage[key]) is not int or usage[key] < 1 for key in required):
        raise ValueError("invalid token count")
    if usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]:
        raise ValueError("invalid token total")
    return usage["total_tokens"], usage["completion_tokens"]


def _calls(
    batch: list, definitions: dict[str, tc.ToolDefinition], seen_ids: set, seen_calls: set, max_calls: int
) -> list[tc.ToolCall]:
    if type(batch) is not list or not 1 <= len(batch) <= max_calls - len(seen_ids):
        raise ValueError("invalid call count")
    calls = []
    for item in batch:
        if type(item) is not dict or item.keys() != {"type", "id", "function"} or item["type"] != "function":
            raise ValueError("invalid tool call")
        call_id = item["id"]
        if type(call_id) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", call_id) or call_id in seen_ids:
            raise ValueError("invalid call ID")
        function = item["function"]
        if type(function) is not dict or function.keys() != {"name", "arguments"}:
            raise ValueError("invalid function")
        name = function["name"]
        if type(name) is not str or name not in definitions:
            raise ValueError("unknown tool")
        data = document(function["arguments"], 4096)
        arguments = tc.validate(definitions[name].arguments, data)
        key = (name, tc.encode(arguments.dict(by_alias=True)))
        if key in seen_calls:
            raise ValueError("duplicate call")
        seen_ids.add(call_id)
        seen_calls.add(key)
        calls.append(tc.ToolCall(call_id, name, arguments))
    return calls
