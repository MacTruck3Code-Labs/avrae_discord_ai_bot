"""Operator-only transport for the bounded ChatCompletions exchange."""

import asyncio
import os
import re
import socket
import stat
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from typing import Awaitable, Callable, Mapping

import aiohttp

from ai_dm.database.models import Scope
from ai_dm.integrations.tool_calls import ToolError, encode

_MAX_RESPONSE = 16384
_SETTINGS = {"AVRAE_LLM_MODE", "AVRAE_LLM_ENDPOINT", "AVRAE_LLM_MODEL", "AVRAE_LLM_SCOPES"}


@dataclass(frozen=True, repr=False)
class ChatAPI:
    model: str
    scopes: frozenset[Scope]
    post: Callable[[dict], Awaitable[str]]


def _check_endpoint(endpoint: str) -> None:
    # Exact URL. No base-URL joining, custom port, userinfo, escapes, query or fragment.
    match = re.fullmatch(r"https://([a-z0-9.-]{1,253})(?:/[a-zA-Z0-9_-]{1,64}){0,4}/chat/completions", endpoint)
    if not match:
        raise ValueError()
    labels = match[1].split(".")
    if len(labels) < 2 or not re.fullmatch("[a-z]{2,63}", labels[-1]) or labels[-1] in {"localhost", "local"}:
        raise ValueError()
    if any(not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        raise ValueError()


class _PublicResolver(aiohttp.ThreadedResolver):
    """Check the actual addresses returned to the connector, with no second resolution."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        answers = await super().resolve(host, port, family)
        for answer in answers:
            address = IPv4Address(answer["host"])
            if not address.is_global or address.is_multicast or address.is_reserved:
                raise OSError("unavailable destination")
        return answers


def _read_key(directory: Path) -> str:
    if not directory.is_absolute() or directory.resolve(strict=True) != directory:
        raise ValueError()
    parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
            raise ValueError()
        fd = os.open("llm_api_key", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
            ):
                raise ValueError()
            raw = source.read(514)
            if not re.fullmatch(rb"[A-Za-z0-9._~+/-]{8,512}\n?", raw):
                raise ValueError()
            return raw.rstrip(b"\n").decode("ascii")
    finally:
        os.close(parent)


async def _once(request, handler):
    # aiohttp retries idempotent requests on a disconnect, even with a fresh session.
    try:
        return await handler(request)
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError):
        raise ValueError("request unavailable") from None


async def _exchange(
    endpoint: str,
    key: str,
    data: bytes | None,
    *,
    timeout=4,
    on_status: Callable[[int], None] | None = None,
    on_bad_request: Callable[[str], None] | None = None,
) -> str:
    # One isolated, authenticated request. Never share cookies, proxy configuration or history.
    limit = _MAX_RESPONSE if data is not None else 262144
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "Authorization": "Bearer " + key,
    }
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=_PublicResolver(), family=socket.AF_INET, force_close=True),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        auto_decompress=False,
        middlewares=(_once,),
        timeout=aiohttp.ClientTimeout(total=timeout, connect=2 if timeout == 4 else 4, ceil_threshold=60),
        read_bufsize=4096,
        max_headers=64,
    ) as session:
        request = session.get if data is None else session.post
        async with request(endpoint, data=data, headers=headers, allow_redirects=False, ssl=True) as response:
            if on_status is not None:
                on_status(response.status)
            # Only the opt-in trial inspects a bounded JSON rejection. It can never become a reply.
            if response.status != 200:
                if response.status != 400 or data is None or on_bad_request is None:
                    raise ValueError()
                limit = 4096
                if len(response.headers.getall("Content-Type", [])) != 1:
                    raise ValueError()
            if (
                response.content_type != "application/json"
                or "Content-Encoding" in response.headers
                or (response.content_length or 0) > limit
            ):
                raise ValueError()
            raw = bytearray()
            async for chunk in response.content.iter_chunked(4096):
                if len(raw) + len(chunk) > limit:
                    raise ValueError()
                raw.extend(chunk)
            if response.status != 200:
                on_bad_request(raw.decode("utf-8"))
                raise ValueError()
            return raw.decode("utf-8")


def _transport(endpoint: str, model: str, key: str, trial=None) -> Callable[[dict], Awaitable[str]]:
    async def post(body: dict) -> str:
        try:
            if (
                body["model"] != model
                or body["stream"] is not False
                or body["n"] != 1
                or type(body["max_tokens"]) is not int
                or not 1 <= body["max_tokens"] <= 1024
            ):
                raise ValueError()
            if trial is not None:
                return await trial.exchange(body, key)
            data = encode(body).encode("utf-8")
            if len(data) > 65536:
                raise ValueError()
            return await _exchange(endpoint, key, data)
        except Exception:
            # Discard HTTP errors, payloads and chained exceptions. Cancellation propagates.
            pass
        raise ToolError("chat API unavailable")

    return post


def _scopes(value: str) -> frozenset[Scope]:
    if len(value) > 350 or value.count(",") > 1:
        raise ValueError()
    scopes = set()
    for item in value.split(","):
        guild, channel, campaign = item.split("/")
        if not all(re.fullmatch("[1-9][0-9]{0,18}", field) for field in (guild, channel)):
            raise ValueError()
        scope = Scope(guild_id=int(guild), channel_id=int(channel), campaign_id=campaign)
        if scope in scopes:
            raise ValueError()
        scopes.add(scope)
    return frozenset(scopes)


async def configured_api(environ: Mapping[str, str], secret_dir: Path, *, trial=None) -> ChatAPI | None:
    """Load once at headless startup. Absence is offline. Partial or invalid opt-in aborts startup."""
    settings = {k: v for k, v in environ.items() if k.startswith("AVRAE_LLM_")}
    if not settings or settings == {"AVRAE_LLM_MODE": "off"}:
        return None
    try:
        if (
            settings.keys() != _SETTINGS
            or settings["AVRAE_LLM_MODE"] != "approved-synthetic"
            or environ.get("AVRAE_SELF_HOSTED") != "1"
            or environ.get("DISCORD_BOT_TOKEN")
            or (
                "GITHUB_ACTIONS" in environ
                and (
                    environ.get("GITHUB_REF") != "refs/heads/main"
                    or environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
                )
            )
        ):
            raise ValueError()
        endpoint = settings["AVRAE_LLM_ENDPOINT"]
        _check_endpoint(endpoint)
        model = settings["AVRAE_LLM_MODEL"]
        if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", model):
            raise ValueError()
        scopes = _scopes(settings["AVRAE_LLM_SCOPES"])
        if trial is not None:
            from ai_dm.integrations.openrouter_trial import Trial

            if type(trial) is not Trial:
                raise ValueError()
            trial.check_config(environ, endpoint, model, scopes)
        key = await asyncio.to_thread(_read_key, secret_dir)
        return ChatAPI(model, scopes, _transport(endpoint, model, key, trial))
    except Exception:
        pass
    raise ValueError("invalid operator chat API configuration")
