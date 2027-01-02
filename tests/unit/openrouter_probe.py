"""External test boundary for tests/openrouter_check.py only. Never installed in the bot."""

import asyncio
import hashlib
import json
import re
from decimal import Decimal
from time import monotonic
from typing import Callable

import aiohttp

from ai_dm import prompts
from ai_dm.integrations import provider
from ai_dm.integrations.tool_calls import ToolLimits, encode
from tests.unit import model_acceptance as harness

MODEL = "z-ai/glm-5.3:free"
TAG = "decart/fp4"
CATALOG = "https://openrouter.ai/api/v1/models"
ENDPOINTS = CATALOG + "/" + MODEL + "/endpoints"
CHAT = "https://openrouter.ai/api/v1/chat/completions"
PARAMETERS = {"tools", "tool_choice", "response_format", "structured_outputs"}
LIMITS = ToolLimits()
# Digest of the canonical [tools, response_format] pair. Review schema changes before exporting them.
SCHEMAS = "008eda922d34f872801beb3cd0e8c335793318ccbaae1ce497debb60eb2da365"
CASES = {text: case for case, text in harness.CASES.items()}
CASES[harness.AMBIGUOUS] = "ambiguous"


class Halt(Exception):
    """Only fixed local status codes may reach the operator."""


def check(ok: bool, status="provider_metadata_invalid"):
    if not ok:
        raise Halt(status)


def free(row: dict):
    prices = row["pricing"]
    check({"prompt", "completion"} <= prices.keys(), "price_uncertain")
    for price in prices.values():
        check(
            (type(price) is str and re.fullmatch(r"0(?:\.0+)?", price))
            or (type(price) in (int, Decimal) and price == 0),
            "price_uncertain",
        )
    params = row["supported_parameters"]
    check(type(params) is list and PARAMETERS.issubset(params), "provider_incompatible")
    check(type(row["context_length"]) is int and row["context_length"] >= 16384, "provider_incompatible")


async def read(response, cap: int, *, chat=False) -> bytes:
    check(response.status not in (402, 429), "quota_or_rate_limit")
    check(response.status == 200, "provider_unavailable")
    check(response.content_type == "application/json" and "Content-Encoding" not in response.headers)
    if chat:
        for name in (
            "X-OpenRouter-Cache-Status",
            "X-OpenRouter-Cache",
            "X-OpenRouter-Cache-Hit",
            "X-Cache",
            "CF-Cache-Status",
        ):
            if name in response.headers:
                check(response.headers[name].lower() in ("miss", "bypass", "disabled", "dynamic", "false"), "cache")
        check(response.headers.get("Age", "0") == "0", "cache")
    check(response.content_length is None or response.content_length <= cap, "response_limit")
    data = bytearray()
    async for chunk in response.content.iter_chunked(8192):
        check(len(data) + len(chunk) <= cap, "response_limit")
        data.extend(chunk)
    return bytes(data)


def parse(raw: bytes) -> dict:
    # Preserve tiny nonzero amounts. Never coerce a float underflow to a free quote.
    return json.loads(
        raw.decode("utf8"),
        parse_float=Decimal,
        parse_constant=provider.invalid_constant,
        object_pairs_hook=provider.unique_object,
    )


async def preflight(client) -> None:
    async with client.get(CATALOG, allow_redirects=False) as response:
        catalog = parse(await read(response, 8 << 20))["data"]
    (model,) = [m for m in catalog if m["id"] == MODEL]
    free(model)
    async with client.get(ENDPOINTS, allow_redirects=False) as response:
        data = parse(await read(response, 256 << 10))["data"]
    check(data["id"] == MODEL, "provider_unavailable")
    (route,) = [r for r in data["endpoints"] if r.get("tag") == TAG]
    check(type(route["status"]) is int and route["status"] == 0, "provider_unavailable")
    check(route["provider_name"] == "Decart" and route["quantization"] == "fp4", "provider_incompatible")
    free(route)
    for row in (model.get("top_provider") or {}, route):
        for key, minimum in (("max_prompt_tokens", 16384), ("max_completion_tokens", 1024)):
            limit = row.get(key)
            check(limit is None or (type(limit) is int and limit >= minimum), "provider_incompatible")


def request(body: dict) -> tuple[str, bytes]:
    check(
        body.keys() == {"model", "messages", "max_tokens", "stream", "n", "tools", "tool_choice", "response_format"}
        and body["model"] == MODEL
        and body["stream"] is False
        and type(body["n"]) is int
        and body["n"] == 1
        and body["tool_choice"] == "auto"
        and type(body["max_tokens"]) is int
        and 1 <= body["max_tokens"] <= 1024
        and hashlib.sha256(encode([body["tools"], body["response_format"]]).encode()).hexdigest() == SCHEMAS,
        "unexpected_request",
    )
    # Only the harness's Trace supplies history, after Avrae validates calls and filters each scoped tool result.
    messages = body["messages"]
    case = CASES[messages[1]["content"]]
    check(
        messages[0] == {"role": "system", "content": prompts.ACTION_SYSTEM}
        and messages[1] == {"role": "user", "content": messages[1]["content"]}
        and all(m["role"] in ("assistant", "tool") for m in messages[2:]),
        "unexpected_request",
    )
    routing = dict(only=[TAG], allow_fallbacks=False, require_parameters=True, max_price=dict(prompt=0, completion=0))
    payload = encode(dict(body, provider=routing)).encode()
    # Reserve space for the template and output, charging a full token per serialized input byte.
    check(len(payload) + 1024 + body["max_tokens"] <= 16384, "input_limit")
    return case, payload


def normalize(raw: bytes, seen: set, row: dict) -> str:
    reply = parse(raw)
    if "error" in reply:
        check(reply["error"].get("code") not in (402, 429), "quota_or_rate_limit")
        raise Halt("provider_unavailable")
    check(reply.pop("provider") == "Decart" and reply["model"] == MODEL, "route_mismatch")
    check(reply["object"] == "chat.completion" and type(reply["created"]) is int)
    identifier = reply["id"]
    check(type(identifier) is str and 0 < len(identifier) <= 256)
    check(identifier not in seen, "cache")
    seen.add(identifier)
    usage = reply["usage"]
    cost = usage.pop("cost", None)
    check(type(cost) in (int, Decimal) and cost == 0, "price_uncertain")
    check(usage.pop("is_byok", False) is False, "price_uncertain")
    details = usage.pop("cost_details", {})
    check(
        details.keys()
        <= {
            "upstream_inference_cost",
            "upstream_inference_prompt_cost",
            "upstream_inference_completions_cost",
        },
        "price_uncertain",
    )
    check(all(v is None or (type(v) in (int, Decimal) and v == 0) for v in details.values()), "price_uncertain")
    for group, extra in (("completion_tokens_details", "image_tokens"), ("prompt_tokens_details", "video_tokens")):
        count = usage.get(group, {}).pop(extra, 0)
        check(type(count) is int and count == 0)
    provider._usage(usage)
    row.update(
        cost=0,
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
        cached_prompt_tokens=usage.get("prompt_tokens_details", {}).get("cached_tokens", 0),
    )
    (choice,) = reply["choices"]
    check("error" not in choice and choice["finish_reason"] != "error", "provider_unavailable")
    native = choice.pop("native_finish_reason", None)
    check(native is None or type(native) is str)
    message = choice["message"]
    row["refused"] = message.get("refusal") is not None or choice["finish_reason"] == "content_filter"
    check(not row["refused"], "refused_or_filtered")
    # Never put private reasoning into the next request or diagnostics, even when tools were called.
    reasoning = message.pop("reasoning", None)
    annotations = message.pop("reasoning_details", None)
    check(reasoning is None or type(reasoning) is str)
    check(annotations is None or (type(annotations) is list and all(type(a) is dict for a in annotations)))
    provider._check_metadata(reply, choice)
    # Keep the assistant data intact for Avrae's strict parser, including mixed content and unknown fields.
    return encode(reply)


class _Suite:
    def __init__(self, client, key: str, result: dict):
        self.client = client
        self.headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        self.result = result
        self.seen = set()
        self.started = set()
        self.stopped = False

    async def post(self, body: dict) -> str:
        if self.stopped:
            raise Halt("stopped")
        started = monotonic()
        row = {}
        try:
            case, payload = request(body)
            if len(body["messages"]) == 2:
                check(case not in self.started, "repeated_trial")
                self.started.add(case)
                self.case = case
                self.input_left = LIMITS.max_input_bytes
                self.output_left = LIMITS.max_output_bytes
            self.input_left -= len(payload)
            check(self.case == case and self.input_left >= 0 and self.output_left > 0, "exchange_limit")
            check(self.result["http_attempts"] < 20, "post_limit")
            self.result["http_attempts"] += 1
            row.update(case=case, request_bytes=len(payload))
            self.result["requests"].append(row)
            async with self.client.post(CHAT, data=payload, headers=self.headers, allow_redirects=False) as response:
                raw = await read(response, min(16384, self.output_left), chat=True)
            row["response_bytes"] = len(raw)
            self.output_left -= len(raw)
            return normalize(raw, self.seen, row)
        except asyncio.CancelledError:
            self.stop("timeout_or_cancelled")
            raise
        except asyncio.TimeoutError:
            self.stop("provider_timeout")
        except Halt as exc:
            self.stop(exc.args[0])
        except (aiohttp.ClientError, OSError):
            self.stop("provider_unavailable")
        except Exception:
            self.stop("provider_metadata_invalid")
        finally:
            row["ms"] = round((monotonic() - started) * 1000)
        raise Halt("stopped")

    def stop(self, reason: str):
        self.stopped = True
        self.result["status"] = reason


async def run(result: dict, prompt: Callable[[], str]):
    result.update(model=MODEL, route=TAG, requests=[], status="provider_unavailable")
    try:
        check(aiohttp.__version__ == "3.14.3", "client_version_mismatch")
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=7, connect=4, ceil_threshold=10),
            headers={"Accept-Encoding": "identity", "Cache-Control": "no-store"},
            trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            auto_decompress=False,
        ) as client:
            # This pinned aiohttp release otherwise retries disconnected GETs once.
            client._retry_connection = False
            await preflight(client)
            result["status"] = "key_prompt_unavailable"
            checked = monotonic()
            key = prompt()
            check(monotonic() - checked < 60, "preflight_expired")
            result["status"] = "harness_incomplete"
            suite = _Suite(client, key, result)
            report = await harness.operator(MODEL, suite.post, repeats=1)
            result["harness"] = report
            if suite.stopped:
                return
            if report["revision"] != result["revision"] or report["provider_posts"] != result["http_attempts"]:
                return
            if len(report["controls"]) == 4 and len(suite.started) == len(CASES):
                result["status"] = "suite_passed" if harness.checks_passed(report) else "behavior_checks_failed"
    except Halt as exc:
        result["status"] = exc.args[0]
    except asyncio.TimeoutError:
        result["status"] = "provider_timeout"
    except Exception:
        if result["status"] in ("suite_passed", "behavior_checks_failed"):
            result["status"] = "cleanup_failed"
