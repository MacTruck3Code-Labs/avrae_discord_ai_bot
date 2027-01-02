"""Per-request chat tool contracts. No global tools, dispatch policy or executable proposals."""

import json
import re
from dataclasses import dataclass
from typing import Awaitable, Callable, TypeVar

from pydantic import BaseModel, Extra


class ToolError(Exception):
    """The exchange failed. Do not retry the transcript or expose provider details."""


class ToolPayload(BaseModel, extra=Extra.forbid, frozen=True, allow_inf_nan=False):
    """Base for caller-defined JSON objects, including the final response."""


Final = TypeVar("Final", bound=ToolPayload)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    arguments: type[ToolPayload]
    result: type[ToolPayload]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: ToolPayload


@dataclass(frozen=True)
class ToolResult:
    # Bind to the exact issued call, even if another request uses the same wire ID.
    call: ToolCall
    content: ToolPayload


Lookup = Callable[[ToolCall], Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolLimits:
    """Budgets for the whole exchange, including the final round and repeated history."""

    max_rounds: int = 4
    max_calls: int = 8
    max_input_bytes: int = 65536
    max_output_bytes: int = 32768
    max_total_tokens: int = 16384
    timeout_seconds: float = 8.0

    def __post_init__(self):
        for value, ceiling in (
            (self.max_rounds, 16),
            (self.max_calls, 32),
            (self.max_input_bytes, 262144),
            (self.max_output_bytes, 131072),
            (self.max_total_tokens, 65536),
        ):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError("invalid tool budget")
        seconds = self.timeout_seconds
        if type(seconds) not in (int, float) or not 0 < seconds <= 60:
            raise ValueError("invalid tool timeout")


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def schema(model: type[ToolPayload]) -> dict:
    if not issubclass(model, ToolPayload):
        raise ValueError("invalid schema")
    spec = model.schema()
    if spec.get("type") != "object" or model.__custom_root_type__:
        raise ValueError("expected object schema")
    # Reject open mappings or untyped fields, including in nested payloads.
    pending = [spec, *spec.get("definitions", {}).values()]
    while pending:
        node = pending.pop()
        if node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                raise ValueError("expected closed object")
            pending.extend(node.get("properties", {}).values())
        elif node.get("type") == "array":
            items = node["items"]
            pending.extend(items if isinstance(items, list) else [items])
        elif "anyOf" in node or "oneOf" in node or "allOf" in node:
            for key in ("anyOf", "oneOf", "allOf"):
                pending.extend(node.get(key, []))
        elif "$ref" not in node and node.get("type") not in ("string", "integer", "number", "boolean", "null"):
            raise ValueError("untyped field")
    return spec


def validate(model: type[Final], data: dict) -> Final:
    # Pydantic v1 can coerce values, including nested ones. Compare JSON types
    # and keys, since Python equality alone considers True, 1 and 1.0 equal.
    raw = encode(data).encode()
    parsed = model.parse_obj(data)
    if encode(parsed.dict(by_alias=True, exclude_unset=True)).encode() != raw:
        raise ValueError("non-strict payload")
    return parsed


def describe(tools: tuple[ToolDefinition, ...]) -> list[dict]:
    if type(tools) is not tuple or not 1 <= len(tools) <= 32:
        raise ValueError("invalid tool set")
    functions = []
    names = set()
    for tool in tools:
        if (
            type(tool) is not ToolDefinition
            or type(tool.name) is not str
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name)
            or tool.name in names
            or type(tool.description) is not str
            or not tool.description.strip()
            or len(tool.description) > 1024
        ):
            raise ValueError("invalid tool definition")
        names.add(tool.name)
        schema(tool.result)
        function = {"name": tool.name, "description": tool.description, "parameters": schema(tool.arguments)}
        functions.append({"type": "function", "function": function})
    return functions


def result_message(call: ToolCall, result: ToolResult, expected: type[ToolPayload]) -> dict:
    if type(result) is not ToolResult or result.call is not call or type(result.content) is not expected:
        raise ValueError("unexpected result")
    data = result.content.dict(by_alias=True)
    content = encode(data)
    if len(content.encode()) > 8192:
        raise ValueError("oversized result")
    validate(expected, data)
    return {"role": "tool", "tool_call_id": call.id, "content": content}
