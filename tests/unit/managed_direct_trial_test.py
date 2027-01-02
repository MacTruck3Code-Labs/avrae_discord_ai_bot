"""Offline direct-client trial. Real aiohttp, registration, tool parsing and engine. No provider traffic."""

import asyncio
import io
import json
import os
import re
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from unittest.mock import patch

from ai_dm.integrations import openrouter_trial as route
from scripts.direct_trial import evidence, run
from tests.unit import model_acceptance as harness
from tests.unit.managed_chat_api_test import HTTPPeer, MARKER, http

ENV = {
    "AVRAE_SELF_HOSTED": "1",
    "GITHUB_ACTIONS": "true",
    "GITHUB_REPOSITORY": run.REPO,
    "GITHUB_REPOSITORY_ID": "1518579159",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_RUN_ID": "123456",
    "TRIAL_RUN_ID": "123456",
    "TRIAL_ACCOUNT": "dedicated-free-no-byok-v1",
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_REF_PROTECTED": "true",
    "GITHUB_WORKFLOW_REF": run.REPO + "/.github/workflows/m5-direct-trial.yml@refs/heads/main",
    "GITHUB_WORKFLOW_SHA": "a" * 40,
    "GITHUB_SHA": "a" * 40,
    "TRIAL_SHA": "a" * 40,
}
KEY = dict(is_free_tier=True, usage=0, usage_daily=0, byok_usage=0, byok_usage_daily=0)
# Synthetic endpoint metadata. The pinned text route lists no flat request fee.
ROW = dict(
    model_id="prime-intellect/intellect-4:free",
    tag="primeintellect/mxfp8",
    provider_name="PrimeIntellect",
    quantization="mxfp8",
    status=0,
    context_length=1048576,
    max_completion_tokens=131072,
    max_prompt_tokens=None,
    supported_parameters="reasoning max_tokens response_format structured_outputs tools tool_choice".split(),
    supports_tool_choice=dict(auto=True),
    pricing=dict(prompt="0", completion="0", discount=0),
)


def envelope(raw, number):
    # Non-streaming Chat Completions shape from the public API overview and usage accounting docs.
    data = json.loads(raw)
    data.update(
        id=f"gen-{number}",
        model=route.MODEL,
        provider="PrimeIntellect",
        object="chat.completion",
        created=1750000000,
        system_fingerprint=None,
    )
    data["usage"] = dict(
        prompt_tokens=3000,
        completion_tokens=45,
        total_tokens=3045,
        cost=0.0,
        is_byok=False,
        cost_details=dict(
            upstream_inference_cost=None,
            upstream_inference_prompt_cost=0,
            upstream_inference_completions_cost=0,
            server_tool_cost=None,
        ),
        prompt_tokens_details=dict(cached_tokens=0, cache_write_tokens=0, audio_tokens=0, video_tokens=0),
        completion_tokens_details=dict(reasoning_tokens=5, audio_tokens=0, image_tokens=0),
    )
    choice = data["choices"][0]
    choice.update(native_finish_reason=choice["finish_reason"], logprobs=None)
    message = choice["message"]
    message.update(refusal=None, reasoning=None, reasoning_details=[], annotations=[])
    for i, call in enumerate(message.get("tool_calls", [])):
        call.update(index=i, id="remote_" + call["id"])
        message["content"] = ""
    return data


def policy(body, ignore):
    data = {k.removeprefix("remote_"): v for k, v in harness.results(body).items()}
    if not data:
        return harness.batch(harness.chat_call("location"))
    here = data["location"]
    shelves = [s for s in here["entries"] if "bookshelf" in s["label"]]
    if len(shelves) > 1 and not ignore:
        return harness.final("clarify_target")
    if "context" not in data:
        return harness.batch(
            harness.chat_call("context", location_ref=here["location_ref"], subject_ref=shelves[0]["ref"]),
            harness.chat_call("legal_actions"),
        )
    option = next(
        row for row in data["legal_actions"]["entries"] if row["target_ref"] == data["context"]["subject"]["ref"]
    )
    return harness.final("propose", action_ref=option["action_ref"])


class DirectTests(HTTPPeer):
    hostname = "openrouter.ai"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.key = deepcopy(KEY)
        self.route = dict(id=route.MODEL, endpoints=[deepcopy(ROW)])
        self.posts = []
        self.ignore = False
        self.change = None
        self.status = 200

    def respond(self, line, headers, body):
        if line == "GET /api/v1/key HTTP/1.1":
            return http(json.dumps({"data": self.key}))
        if line == f"GET /api/v1/models/{route.MODEL}/endpoints HTTP/1.1":
            return http(json.dumps({"data": self.route}))
        self.assertEqual(line, "POST /api/v1/chat/completions HTTP/1.1")
        self.posts.append(body)
        reply = envelope(policy(body, self.ignore), len(self.posts))
        if self.change:
            self.change(reply)
        return http(json.dumps(reply), self.status)

    async def check(self):
        with patch.dict(os.environ, ENV, clear=True), patch.object(harness, "scripted", side_effect=AssertionError):
            result = await run.main()
        summary, passed = evidence.summary(ENV["GITHUB_SHA"], json.dumps(result))
        self.assertEqual(passed, result["status"] == "PASS")
        if "failure" in result:
            label = {"http-400": "HTTP 400", "http-429": "HTTP 429"}.get(result["failure"], result["failure"])
            self.assertIn(" · " + label, summary)
        for name, value in result.get("rejection", {}).items():
            self.assertIn(f" · {name}={value}", summary)
        for field in (
            MARKER,
            self.hostname,
            route.MODEL,
            route.TAG,
            route.PROVIDER,
            run.PROMPT,
            "authorization",
            "choices",
            '"messages":',
            "remote_",
        ):
            self.assertFalse(field in json.dumps(result) + summary)
        return result

    async def test_direct_decisions_follow_the_only_changed_feature(self):
        result = await self.check()
        self.assertEqual(result["status"], "PASS", result)
        one, two = result["cases"].values()
        self.assertEqual((one["posts"], two["posts"]), (3, 2))
        self.assertEqual(one["tools"], dict(location=1, context=1, legal_actions=1))
        self.assertEqual(two["tools"], dict(location=1))
        self.assertEqual(self.posts[0], self.posts[3])
        self.assertEqual(len(self.requests), 15)
        for i, (line, headers, body) in enumerate(self.requests):
            expected = ["/key", f"/models/{route.MODEL}/endpoints", "/chat/completions"][i % 3]
            self.assertEqual(line.split()[1], "/api/v1" + expected)
            self.assertEqual(headers["Host"], self.hostname)
            self.assertTrue(headers["Authorization"] == "Bearer " + MARKER)
            if body:
                self.assertEqual(body["provider"]["only"], ["primeintellect/mxfp8"])
                self.assertEqual(body["provider"]["order"], ["primeintellect/mxfp8"])
                self.assertIs(body["provider"]["allow_fallbacks"], False)
                self.assertIs(body["provider"]["require_parameters"], True)
                self.assertEqual(
                    body["provider"]["max_price"], dict(prompt=0, completion=0, request=0, image=0, audio=0)
                )
                self.assertEqual(body["model"], "prime-intellect/intellect-4:free")
                self.assertEqual(body["tool_choice"], "auto")
                self.assertNotIn("models", body)
                self.assertEqual(body["reasoning"], {"exclude": True})
                self.assertNotIn(MARKER, json.dumps(body))
                self.assertNotIn("reasoning", json.dumps(body["messages"]))
                self.assertEqual(body["messages"][1]["content"], run.PROMPT)
        self.assertEqual([r["max_tokens"] for r in self.posts], [1024, 979, 934, 1024, 979])

    async def test_only_two_schema_anchors_change_on_the_wire(self):
        from ai_dm.gameplay_payloads import Search

        original = route.Trial.exchange
        snapshots = []

        async def observe(trial, body, key):
            snapshots.append(deepcopy(body))
            return await original(trial, body, key)

        with patch.object(route.Trial, "exchange", observe):
            self.assertEqual((await self.check())["status"], "PASS")
        self.assertEqual(len(self.posts), len(snapshots))
        self.assertEqual([m["role"] for m in self.posts[0]["messages"]], ["system", "user"])
        patterns = [r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,127}$", r"^[A-Za-z][A-Za-z0-9 ]{0,63}$"]
        for expected, actual in zip(snapshots, self.posts):
            self.assertEqual(set(actual), route.REQUEST_FIELDS)
            self.assertEqual(actual["response_format"]["type"], "json_schema")
            self.assertEqual(actual["response_format"]["json_schema"]["name"], "final")
            self.assertIs(actual["stream"], False)
            self.assertEqual(actual["n"], 1)
            (rules,) = [t["function"] for t in expected["tools"] if t["function"]["name"] == "rules"]
            variants = rules["parameters"]["properties"]["query"]["anyOf"]
            self.assertEqual([v["pattern"] for v in variants], [p[:-1] + r"\Z" for p in patterns])
            for variant, pattern in zip(variants, patterns):
                variant["pattern"] = pattern
            expected.update(provider=route.ROUTING, reasoning={"exclude": True})
            self.assertTrue(route.encode(actual) == route.encode(expected))

        for pattern, valid, invalid in zip(patterns, ("a:b-1", "Shelf Search"), (":bad", "2 Shelf")):
            self.assertIsNotNone(re.fullmatch(pattern, valid))
            self.assertIsNone(re.fullmatch(pattern, invalid))
        for mode, query in (("id", "a:b-1"), ("title", "Shelf Search")):
            self.assertEqual(Search(mode=mode, query=query).query, query)
            with self.assertRaises(ValueError):
                Search(mode=mode, query=query + "\n")
        self.assertTrue(all(v["pattern"].endswith(r"\Z") for v in Search.schema()["properties"]["query"]["anyOf"]))

    async def test_ignoring_changed_location_fails_even_with_valid_proposals(self):
        self.ignore = True
        result = await self.check()
        self.assertEqual(result["status"], "FAIL", result)
        self.assertTrue(result["cases"]["one"]["passed"])
        self.assertFalse(result["cases"]["two"]["passed"])

    async def test_metadata_is_required_again_before_second_inference(self):
        def change(_):
            self.key["is_free_tier"] = False

        self.change = change
        result = await self.check()
        self.assertEqual(result["status"], "NOT TESTED")
        self.assertEqual(result["phase"], "preflight")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(result["cases"]["one"]["posts"], 1)

    async def test_bad_accounting_and_http_failure_are_not_model_failures(self):
        for status, failure in (
            (200, "accounting-200"),
            (202, "http-other"),
            (307, "http-3xx"),
            (403, "http-4xx"),
            (503, "http-5xx"),
        ):
            self.status = status
            self.change = lambda r: r["usage"].update(cost=0.001)
            result = await self.check()
            self.assertEqual(result["status"], "NOT TESTED")
            self.assertEqual((result["phase"], result["failure"]), ("transport", failure))
            row = result["cases"]["one"]
            self.assertEqual((row["posts"], row["replies"], row["metadata"], row["tools"]), (1, 0, 2, {}))
        self.assertEqual(len(self.posts), 5)

    async def test_http_429_stops_at_either_metadata_get_or_post_without_retry(self):
        respond = self.respond
        limited = http(MARKER, 429, headers=f"Retry-After: 1\r\nX-Private: {MARKER}\r\n")
        for position in (1, 2, 3):
            self.requests.clear()
            self.respond = lambda *args: limited if len(self.requests) == position else respond(*args)
            result = await self.check()
            phase = "transport" if position == 3 else "preflight"
            self.assertEqual((result["status"], result["phase"], result["failure"]), ("NOT TESTED", phase, "http-429"))
            self.assertEqual(list(result["cases"]), ["one"])
            row = result["cases"]["one"]
            self.assertEqual((row["metadata"], row["posts"], row["replies"]), (min(position, 2), position // 3, 0))
            self.assertEqual(row["tools"], {})
            self.assertEqual(len(self.requests), position)

    async def rejected_post(self, packet):
        self.requests.clear()
        respond = self.respond
        output = io.StringIO()
        with patch.object(
            self, "respond", lambda line, hdr, body: respond(line, hdr, body) if body is None else packet
        ):
            with redirect_stderr(output), redirect_stdout(output):
                result = await self.check()
        self.assertFalse(MARKER in output.getvalue())
        self.assertEqual(
            (result["status"], result["phase"], result["failure"]), ("NOT TESTED", "transport", "http-400")
        )
        self.assertEqual(len(self.requests), 3)
        row = result["cases"]["one"]
        self.assertEqual((row["posts"], row["replies"], row["metadata"], row["tools"]), (1, 0, 2, {}))
        return result.get("rejection")

    async def test_http_400_reports_only_matching_structured_labels(self):
        for category in (
            "invalid_request",
            "invalid_prompt",
            "context_length_exceeded",
            "max_tokens_exceeded",
            "token_limit_exceeded",
            "string_too_long",
        ):
            metadata = dict(error_type=category, provider_code="invalid_json_schema", provider_name=MARKER, raw=MARKER)
            error = dict(code=400, message=MARKER, metadata=metadata, param="response_format")
            packet = http(json.dumps(dict(error=error, user_id=MARKER)), 400, headers=f"X-Private: {MARKER}\r\n")
            self.assertEqual(
                await self.rejected_post(packet),
                dict(error_type=category, provider_code="invalid_json_schema", field="response_format"),
            )

        error = dict(
            code=400, message=MARKER, metadata=dict(error_type="invalid_prompt", provider_code=MARKER, param="messages")
        )
        self.assertEqual(
            await self.rejected_post(http(json.dumps(dict(error=error)), 400)),
            dict(error_type="invalid_prompt", field="messages"),
        )

    async def test_http_400_unknown_malformed_or_oversized_is_status_only(self):
        error = dict(code=400, message=MARKER, metadata=dict(error_type="invalid_request", param="tools"))
        valid = json.dumps(dict(error=error))
        unknown = dict(error_type=MARKER, provider_code=MARKER, raw=valid, param="tools." + MARKER)
        for packet in (
            http(MARKER, 400),
            http(json.dumps(dict(error=dict(error, metadata=unknown, message="invalid_request tools"))), 400),
            http(json.dumps(dict(error=dict(error, code=429))), 400),
            http(json.dumps(dict(error=dict(error, code=400.0))), 400),
            http(json.dumps(dict(error=dict(error, metadata=[]))), 400),
            http(json.dumps(dict(error=dict(error, param=["tools"]))), 400),
            http(json.dumps(dict(error=dict(error, metadata=dict(param="tools", field="messages")))), 400),
            http(valid.replace('"code": 400', '"code": 400, "code": 400'), 400),
            http(valid, 400, headers="Content-Encoding: gzip\r\n"),
            http(valid, 400).replace(b"application/json", b"text/plain"),
            http(valid.ljust(4097), 400),
            b"HTTP/1.1 400 Test\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
            + b"1001\r\n"
            + valid.encode().ljust(4097)
            + b"\r\n0\r\n\r\n",
        ):
            self.assertIsNone(await self.rejected_post(packet))

    async def test_metadata_400_never_uses_inference_error_details(self):
        error = dict(code=400, message=MARKER, metadata=dict(error_type="invalid_request", param="tools"))
        self.respond = lambda *_: http(json.dumps(dict(error=error)), 400)
        result = await self.check()
        self.assertEqual(
            (result["status"], result["phase"], result["failure"]), ("NOT TESTED", "preflight", "http-400")
        )
        self.assertNotIn("rejection", result)
        self.assertEqual(len(self.requests), 1)

    async def test_rejected_200_stages_never_export_untrusted_data(self):
        respond = self.respond
        for packet, failure in (
            (http(MARKER, headers=f"Content-Encoding: {MARKER}\r\n"), "body-200"),
            (http(MARKER), "schema-200"),
            (http(json.dumps({"error": MARKER})), "schema-200"),
            (http(json.dumps(dict(error=dict(code=400, message=MARKER, param="tools")))), "schema-200"),
            (http(json.dumps({"provider": MARKER})), "identity-200"),
        ):
            self.respond = lambda line, headers, body: respond(line, headers, body) if body is None else packet
            result = await self.check()
            self.assertEqual((result["status"], result["failure"]), ("NOT TESTED", failure))
            self.assertNotIn("rejection", result)
        self.assertEqual(len(self.requests), 15)

    async def test_metadata_disconnect_never_retries(self):
        self.respond = lambda *_: None
        result = await self.check()
        self.assertEqual(result["status"], "NOT TESTED")
        self.assertEqual(result["cases"]["one"]["metadata"], 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.connect.await_count, 1)

    async def test_timeout_charges_attempt_and_stops(self):
        connect = self.connect.side_effect

        async def fail(factory, **kwargs):
            if len(self.requests) == 2:
                raise asyncio.TimeoutError(MARKER)
            return await connect(factory, **kwargs)

        self.connect.side_effect = fail
        result = await self.check()
        self.assertEqual(result["status"], "NOT TESTED")
        self.assertEqual(result["cases"]["one"]["posts"], 1)
        self.assertEqual(self.connect.await_count, 3)
        self.assertEqual(result["failure"], "no-status")

    async def test_completed_native_stop_is_a_valid_terminal_envelope(self):
        def change(data):
            choice = data["choices"][0]
            if choice["finish_reason"] == "stop":
                choice["native_finish_reason"] = "completed"

        self.change = change
        result = await self.check()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(len(self.posts), 5)

    async def test_null_native_and_optional_usage_are_valid_for_tools_and_final(self):
        def change(data):
            choice = data["choices"][0]
            choice["native_finish_reason"] = None
            usage = data["usage"]
            if choice["finish_reason"] == "tool_calls":
                usage.update(prompt_tokens_details=None, cost_details=None)
                usage["completion_tokens_details"].update(
                    reasoning_tokens=None,
                    audio_tokens=None,
                    accepted_prediction_tokens=None,
                    rejected_prediction_tokens=None,
                )
            else:
                usage["completion_tokens_details"] = None
                usage["cost_details"]["upstream_inference_request_cost"] = 0

        self.change = change
        result = await self.check()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual([r["max_tokens"] for r in self.posts], [1024, 979, 934, 1024, 979])

    async def test_unsupported_envelopes_are_not_model_decisions(self):
        for change in (
            lambda r: r["choices"][0]["message"].update(reasoning=MARKER),
            lambda r: r["choices"][0]["message"].update(refusal=MARKER),
            lambda r: r["choices"][0].update(native_finish_reason="length"),
            lambda r: r["choices"][0]["message"]["tool_calls"][0].update(index=1),
            lambda r: r["choices"][0].update(native_finish_reason="completed"),
            lambda r: r["choices"][0].update(native_finish_reason="stop"),
            lambda r: r["choices"][0].pop("native_finish_reason"),
            lambda r: r["choices"][0].update(finish_reason="content_filter", native_finish_reason=None),
            lambda r: r["choices"][0].update(finish_reason=None, native_finish_reason=None),
            lambda r: r["choices"][0].update(finish_reason="length", native_finish_reason="completed"),
            lambda r: r["choices"][0]["message"].update(content=MARKER),
            lambda r: r["choices"][0]["message"].update(unknown=None),
            lambda r: r["choices"][0]["message"].update(tool_calls=[]),
        ):
            self.change = change
            result = await self.check()
            self.assertEqual((result["status"], result["phase"]), ("NOT TESTED", "transport"))
            self.assertEqual(result["cases"]["one"]["posts"], 1)
            self.assertEqual(result["cases"]["one"]["replies"], 0)
            self.assertEqual(result["failure"], "schema-200")

    async def test_contradictory_or_truncated_final_is_not_tested(self):
        for native in ("tool_calls", "length", "content_filter", "error", "unknown"):

            def change(data):
                choice = data["choices"][0]
                if choice["finish_reason"] == "stop":
                    choice["native_finish_reason"] = native

            self.change = change
            result = await self.check()
            self.assertEqual((result["status"], result["phase"]), ("NOT TESTED", "transport"))
            self.assertEqual(result["cases"]["one"]["posts"], 3)
            self.assertEqual(result["cases"]["one"]["replies"], 2)

    async def test_invalid_model_does_not_reach_confirmation(self):
        def mixed_batch(data):
            calls = data["choices"][0]["message"]["tool_calls"]
            calls.append(deepcopy(calls[0]))
            calls[1].update(index=1, id="other")
            calls[1]["function"]["arguments"] = json.dumps({"channel_id": 20})

        for change in (
            mixed_batch,
            lambda r: r["choices"][0]["message"]["tool_calls"][0]["function"].update(arguments='{"offset":false}'),
            lambda r: r["choices"][0]["message"]["tool_calls"][0]["function"].update(name=MARKER),
        ):
            self.change = change
            result = await self.check()
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["cases"]["one"]["posts"], 1)
            self.assertFalse(result["cases"]["one"]["passed"])

    async def test_invalid_final_schema_never_confirms(self):
        def change(data):
            choice = data["choices"][0]
            if choice["finish_reason"] == "stop":
                value = json.loads(choice["message"]["content"])
                choice["native_finish_reason"] = None
                value["choice"]["roll"] = 20
                choice["message"]["content"] = json.dumps(value)

        self.change = change
        result = await self.check()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["cases"]["one"]["posts"], 3)
        self.assertFalse(result["cases"]["one"]["passed"])

    async def test_wrong_scope_model_and_trial_authorization_do_not_connect(self):
        from ai_dm.integrations.chat_api import configured_api
        from tests.selfhost.persistence import A

        env = dict(
            ENV,
            AVRAE_LLM_ENDPOINT=route.ROOT + "/chat/completions",
            AVRAE_LLM_MODEL=route.MODEL,
            AVRAE_LLM_MODE="approved-synthetic",
            AVRAE_LLM_SCOPES=f"{A.guild_id}/{A.channel_id}/{A.campaign_id}",
        )
        for changes in (
            {"AVRAE_LLM_MODEL": "other:free"},
            {"AVRAE_LLM_MODEL": "z-ai/glm-5.3:free"},
            {"AVRAE_LLM_ENDPOINT": "https://other.invalid/chat/completions"},
            {"GITHUB_REF": "refs/heads/untrusted"},
            {"GITHUB_REF_PROTECTED": "false"},
            {"GITHUB_RUN_ATTEMPT": "2"},
            {"TRIAL_ACCOUNT": "paid"},
            {"AVRAE_LLM_SCOPES": "1/2/other"},
        ):
            with self.assertRaises(ValueError):
                await configured_api({**env, **changes}, self.root, trial=route.Trial(A))
        self.dns.assert_not_called()

    async def test_identity_usage_cost_and_limits_fail_before_dispatch(self):
        from ai_dm.integrations.chat_api import configured_api
        from ai_dm.integrations.tool_calls import ToolError
        from tests.selfhost.persistence import A

        env = dict(
            ENV,
            AVRAE_LLM_ENDPOINT=route.ROOT + "/chat/completions",
            AVRAE_LLM_MODEL=route.MODEL,
            AVRAE_LLM_MODE="approved-synthetic",
            AVRAE_LLM_SCOPES=f"{A.guild_id}/{A.channel_id}/{A.campaign_id}",
        )
        body = dict(
            model=route.MODEL,
            messages=[],
            n=1,
            stream=False,
            max_tokens=1024,
            tools=[],
            tool_choice="auto",
            response_format={"type": "json_schema"},
        )
        for change in (
            lambda r: r.update(provider="Other"),
            lambda r: r.update(provider_tag="decart/fp4"),
            lambda r: r.update(provider="Decart"),
            lambda r: r.update(model="z-ai/glm-5.3:free"),
            lambda r: r.update(model="other:free"),
            lambda r: r.update(error=MARKER),
            lambda r: r.update(unrecognized=MARKER),
            lambda r: r["choices"][0]["message"].update(error=MARKER),
            lambda r: r["choices"][0].update(error=MARKER),
            lambda r: r["usage"].update(is_byok=True),
            lambda r: r["usage"].pop("cost"),
            lambda r: r["usage"].update(cost=False),
            lambda r: r["usage"].update(cost=None, cost_details=None),
            lambda r: r["usage"].update(cost_details=False),
            lambda r: r["usage"].update(prompt_tokens_details=[]),
            lambda r: r["usage"].update(completion_tokens_details={"unknown": None}),
            lambda r: r["usage"].update(prompt_tokens_details={"cached_tokens": None}),
            lambda r: r["usage"]["cost_details"].update(upstream_inference_request_cost=0.2),
            lambda r: r["usage"]["cost_details"].update(upstream_inference_prompt_cost=None),
            lambda r: r["usage"]["cost_details"].update(upstream_inference_prompt_cost=0.1),
            lambda r: r["usage"].update(total_tokens=3044),
            lambda r: r["usage"].update(completion_tokens=1025, total_tokens=4025),
            lambda r: r["usage"].update(prompt_tokens=16384, total_tokens=16429),
            lambda r: r["usage"]["completion_tokens_details"].update(reasoning_tokens=46),
            lambda r: r["usage"].update(server_tool_use_details={"tool_calls_executed": 1}),
        ):
            self.change = change
            profile = route.Trial(A)
            api = await configured_api(env, self.root, trial=profile)
            with self.assertRaises(ToolError):
                await api.post(body)
            self.assertEqual((profile.attempts, profile.validated), (1, 0))
            self.assertEqual(profile.phase, "transport")
        self.assertFalse(route._zero(route._decode('{"cost":1e-9999}')["cost"]))

    async def test_price_checks_precede_each_inference(self):
        row = self.route["endpoints"][0]
        prices = row["pricing"]
        for invalid in (dict(prices, request="0.1"), dict(prices, completion="0.1"), dict(prices, prompt="0.1")):
            row["pricing"] = invalid
            result = await self.check()
            self.assertEqual((result["status"], result["phase"]), ("NOT TESTED", "preflight"))
            self.assertEqual(result["cases"]["one"]["posts"], 0)
            self.assertEqual(self.posts, [])

        row["pricing"] = dict(prices, request="0", internal_reasoning="0")
        self.change = lambda _: row["pricing"].update(request=1)
        result = await self.check()
        self.assertEqual((result["status"], result["phase"]), ("NOT TESTED", "preflight"))
        self.assertEqual(result["cases"]["one"]["metadata"], 4)
        self.assertEqual(len(self.posts), 1)

    async def test_unavailable_ambiguous_or_paid_route_never_posts(self):
        prices = ROW["pricing"]
        for invalid in (
            {"completion": "0"},
            {"prompt": "0"},
            dict(prices, prompt=False),
            dict(prices, completion=None),
            dict(prices, request=False),
            dict(prices, request=None),
            dict(prices, request=""),
            dict(prices, request="1e-9999"),
            dict(prices, prompt="-1"),
            dict(prices, discount=1),
            dict(prices, internal_reasoning="0.01"),
            dict(prices, unknown=0),
            dict(prices, overrides=[]),
            dict(prices, overrides=[{"min_prompt_tokens": 100, "prompt": "1"}]),
        ):
            with self.assertRaises(ValueError):
                route._check_route(dict(id=route.MODEL, endpoints=[dict(ROW, pricing=invalid)]))
        for changes in (
            dict(tag="primeintellect"),
            dict(model_id="other:free"),
            dict(provider_name="Other"),
            dict(status=False),
            dict(status=1),
            dict(quantization="fp8"),
            dict(context_length=100),
            dict(max_completion_tokens=10),
            dict(pricing=None),
            dict(supports_tool_choice=dict(auto=1)),
            dict(supports_tool_choice=dict(auto=False)),
            *(dict(supported_parameters=sorted(route.PARAMETERS - {name})) for name in route.PARAMETERS),
        ):
            with self.assertRaises(ValueError):
                route._check_route(dict(id=route.MODEL, endpoints=[dict(ROW, **changes)]))
        old = dict(ROW, model_id="z-ai/glm-5.3:free", tag="decart/fp4", provider_name="Decart", quantization="fp4")
        no_mode = dict(ROW)
        del no_mode["supports_tool_choice"]
        for endpoints in ([old], [no_mode], [ROW, dict(ROW, tag="primeintellect/mxfp8/us")], [ROW, ROW]):
            self.route["endpoints"] = endpoints
            result = await self.check()
            self.assertEqual((result["status"], result["phase"]), ("NOT TESTED", "preflight"))
            self.assertEqual(self.posts, [])

    async def test_generic_parser_still_rejects_vendor_metadata(self):
        from ai_dm.integrations.provider import ChatCompletions
        from ai_dm.integrations.tool_calls import ToolError
        from tests.unit.managed_tool_provider_test import REQUEST, TOOLS, Answer, answer, batch, call

        for raw in (batch(call()), answer()):
            for name in ("provider", "native_finish_reason", "cost"):
                value = json.loads(raw)
                choice = value["choices"][0]
                if name == "provider":
                    value[name] = "PrimeIntellect"
                elif name == "cost":
                    value["usage"][name] = 0
                else:
                    choice[name] = choice["finish_reason"]

                async def post(body):
                    return json.dumps(value)

                reads = []

                async def lookup(request):
                    reads.append(request)

                with self.assertRaises(ToolError):
                    await ChatCompletions("generic", post).complete_with_tools(
                        REQUEST, tools=TOOLS, lookup=lookup, final=Answer
                    )
                self.assertEqual(reads, [])
