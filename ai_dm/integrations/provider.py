"""Stateless completion boundary. No default client, credentials or endpoint."""

import json
from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol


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

    async def complete(self, request: Request) -> str:
        raw = await self._post({
            "model": self._model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.action},
            ],
            "max_tokens": request.max_tokens,
            "stream": False,
            "n": 1,
        })
        response = document(raw, 8192)
        choices = response.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or "error" in response:
            raise ValueError("invalid response")
        choice = choices[0]
        if choice.keys() - {"message", "finish_reason", "index", "logprobs"}:
            raise ValueError("unexpected choice fields")
        message = choice["message"]
        if (
            choice["finish_reason"] != "stop"
            or message["role"] != "assistant"
            or message.keys() - {"role", "content"}
            or type(message["content"]) is not str
        ):
            raise ValueError("invalid assistant message")
        return message["content"]
