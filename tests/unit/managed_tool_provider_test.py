"""T07/T11. Synthetic chat completions, read-only lookups and untrusted JSON."""

import asyncio
import json
import unittest
from dataclasses import replace
from typing import Literal
from unittest.mock import AsyncMock

from pydantic import conint, constr

from ai_dm.integrations.provider import ChatCompletions, Request, ToolProvider, TransientError
from ai_dm.integrations.tool_calls import ToolCall, ToolDefinition, ToolError, ToolLimits, ToolPayload, ToolResult


class Query(ToolPayload):
    text: constr(strict=True, min_length=1, max_length=24)


class Reference(ToolPayload):
    # Deliberately allow v1 coercion here to test the provider's independent check.
    number: conint(ge=1, le=100)


class Fact(ToolPayload):
    label: str
    revision: int


class OpenFields(ToolPayload):
    fields: dict


class Answer(ToolPayload):
    kind: Literal["suggest"]
    label: str


REQUEST = Request("synthetic-v1", "synthetic-v1: Return a JSON suggestion.", "Which entry fits this description?", 100)
INDEX = ToolDefinition("index", "Find a reference.", Query, Reference)
READ = ToolDefinition("read", "Read the matching entry.", Reference, Fact)
TOOLS = (INDEX, READ)
USAGE = dict(prompt_tokens=20, completion_tokens=10, total_tokens=30)


def call(identifier="first", name="index", args='{"text":"north"}'):
    return {"id": identifier, "type": "function", "function": {"name": name, "arguments": args}}


def response(message, reason="tool_calls", usage=USAGE):
    choice = {"index": 0, "message": {"role": "assistant", **message}, "finish_reason": reason}
    return json.dumps({"choices": [choice], "usage": usage})


def full_response(reason, **fields):
    message = {"role": "assistant", "refusal": None, "annotations": [], **fields}
    return json.dumps({
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "synthetic",
        "service_tier": "default",
        "system_fingerprint": None,
        "choices": [{"index": 0, "logprobs": None, "message": message, "finish_reason": reason}],
        "usage": dict(
            USAGE, prompt_tokens_details={"cached_tokens": 0}, completion_tokens_details={"reasoning_tokens": 2}
        ),
    })


def batch(*calls):
    return response({"content": None, "tool_calls": calls})


def answer(content='{"kind":"suggest","label":"blue"}'):
    return response({"content": content}, "stop")


async def lookup(request: ToolCall) -> ToolResult:
    if request.name == "index" and isinstance(request.arguments, Query):
        return ToolResult(request, Reference(number={"north": 37, "south": 55}[request.arguments.text]))
    if request.name == "read" and isinstance(request.arguments, Reference):
        return ToolResult(request, Fact(label={37: "blue", 55: "gray"}[request.arguments.number], revision=3))
    raise AssertionError("unexpected lookup")


class ToolProviderTests(unittest.IsolatedAsyncioTestCase):
    async def complete(self, post, *, reader=lookup, tools=TOOLS, request=REQUEST, **budgets):
        provider: ToolProvider = ChatCompletions("synthetic", post)
        return await provider.complete_with_tools(
            request, tools=tools, final=Answer, lookup=reader, limits=ToolLimits(**budgets)
        )

    async def test_two_distinct_lookups_feed_later_requests(self):
        async def transport(body):
            messages = body["messages"]
            if len(messages) == 2:
                return batch(call())
            # The second arguments and final proposal come from actual tool messages.
            data = json.loads(messages[-1]["content"])
            if len(messages) == 4:
                return batch(call("second", "read", json.dumps({"number": data["number"]})))
            return answer(json.dumps({"kind": "suggest", "label": data["label"]}))

        post = AsyncMock(side_effect=transport)
        reader = AsyncMock(side_effect=lookup)
        proposal = await self.complete(post, reader=reader, max_calls=2, max_rounds=3)
        self.assertIs(type(proposal), Answer)
        self.assertEqual(proposal.label, "blue")
        self.assertEqual(
            [args.args[0] for args in reader.await_args_list],
            [ToolCall("first", "index", Query(text="north")), ToolCall("second", "read", Reference(number=37))],
        )
        first, second, third = [args.args[0] for args in post.await_args_list]
        self.assertEqual(
            first,
            {
                "model": "synthetic",
                "messages": [
                    {"role": "system", "content": REQUEST.system},
                    {"role": "user", "content": REQUEST.action},
                ],
                "tools": [
                    {
                        "type": "function",
                        "function": {"name": t.name, "description": t.description, "parameters": t.arguments.schema()},
                    }
                    for t in TOOLS
                ],
                "tool_choice": "auto",
                "response_format": {"type": "json_schema", "json_schema": {"name": "final", "schema": Answer.schema()}},
                "max_tokens": 100,
                "n": 1,
                "stream": False,
            },
        )
        self.assertEqual([second["max_tokens"], third["max_tokens"]], [90, 80])
        self.assertEqual(
            second["messages"],
            first["messages"]
            + [
                {"role": "assistant", "content": None, "tool_calls": [call()]},
                {"role": "tool", "tool_call_id": "first", "content": '{"number":37}'},
            ],
        )
        self.assertEqual(
            third["messages"],
            second["messages"]
            + [
                {"role": "assistant", "content": None, "tool_calls": [call("second", "read", '{"number": 37}')]},
                {"role": "tool", "tool_call_id": "second", "content": '{"label":"blue","revision":3}'},
            ],
        )

    async def test_batch_order_and_no_history_between_invocations(self):
        calls = [call(), call("other", args='{"text":"south"}')]
        post = AsyncMock(side_effect=[batch(*calls), answer(), answer()])
        provider = ChatCompletions("synthetic", post)
        for tools in (TOOLS, (READ,)):
            await provider.complete_with_tools(REQUEST, tools=tools, lookup=lookup, final=Answer)
        first, second, third = [args.args[0] for args in post.await_args_list]
        self.assertEqual(second["messages"][2]["tool_calls"], calls)
        self.assertEqual([m["tool_call_id"] for m in second["messages"][3:]], ["first", "other"])
        self.assertEqual(third["messages"], first["messages"])
        self.assertEqual(third["tools"], first["tools"][1:])

    async def test_invalid_definitions_and_limits_never_reach_transport(self):
        post = AsyncMock()
        for tools in (
            (),
            (INDEX, INDEX),
            (replace(INDEX, name="bad name"),),
            (replace(INDEX, result=dict),),
            (replace(INDEX, arguments=OpenFields),),
            (replace(INDEX, result=OpenFields),),
        ):
            with self.subTest(tools=tools), self.assertRaises(ToolError):
                await self.complete(post, tools=tools)
        for tokens in (False, 0, 8193, 1.5):
            with self.subTest(tokens=tokens), self.assertRaises(ToolError):
                await self.complete(post, request=replace(REQUEST, max_tokens=tokens))
        for kwargs in (dict(max_rounds=0), dict(max_calls=True), dict(timeout_seconds=float("nan"))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ToolLimits(**kwargs)
        post.assert_not_awaited()

    async def test_validate_whole_batch_before_first_lookup(self):
        invalid = [
            call("first", "read", '{"number":37}'),
            call("second", args=' { "text" : "north" }'),
            call("second", "unknown"),
            call("second", args=r'{"text":"\ud800"}'),
            call(""),
            call("x" * 129),
            call(True),
            dict(call("later"), type="other"),
            dict(call("later"), extra=0),
            dict(call("later"), function={"name": "read", "arguments": '{"number":37}', "extra": 0}),
        ]
        for args in (
            None,
            {},
            "null",
            "{}",
            "[]",
            '{"number":1}{}',
            '{"number":1,"number":2}',
            '{"number":1,"extra":2}',
            '{"number":true}',
            '{"number":1.0}',
            '{"number":"37"}',
            '{"number":101}',
            '{"number":NaN}',
            '{"number":1}' + " " * 4096,
        ):
            invalid.append(call("second", "read", args))
        reader = AsyncMock()
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ToolError):
                await self.complete(AsyncMock(return_value=batch(call(), item)), reader=reader)
        reader.assert_not_awaited()

    async def test_reject_unknown_or_unavailable_tools_in_this_scope(self):
        reader = AsyncMock()
        with self.assertRaises(ToolError):
            await self.complete(AsyncMock(return_value=batch(call())), tools=(READ,), reader=reader)
        reader.assert_not_awaited()

    async def test_replayed_id_or_arguments_across_rounds(self):
        for stale in (call("first", "read", '{"number":37}'), call("fresh")):
            reader = AsyncMock(side_effect=lookup)
            post = AsyncMock(side_effect=[batch(call()), batch(stale)])
            with self.subTest(stale=stale), self.assertRaises(ToolError):
                await self.complete(post, reader=reader)
            reader.assert_awaited_once()
            self.assertEqual(post.await_count, 2)

    async def test_wrong_or_malformed_result_not_forwarded(self):
        for invalid in (
            lambda c: None,
            lambda c: ToolResult(replace(c, id="other"), Reference(number=37)),
            lambda c: ToolResult(replace(c, name="read"), Reference(number=37)),
            lambda c: ToolResult(replace(c), Reference(number=37)),
            lambda c: ToolResult(c, Query(text="north")),
            lambda c: ToolResult(c, Reference.construct(number=True)),
            lambda c: ToolResult(c, Reference.construct(number=1, extra="hidden")),
            lambda c: [ToolResult(c, Reference(number=37))] * 2,
        ):
            post = AsyncMock(return_value=batch(call()))
            with self.subTest(invalid=invalid), self.assertRaises(ToolError):
                await self.complete(post, reader=AsyncMock(side_effect=invalid))
            post.assert_awaited_once()

    async def test_duplicate_result_for_a_different_call_not_reused(self):
        previous = None

        async def repeat(c):
            nonlocal previous
            if previous is None:
                previous = await lookup(c)
            return previous

        post = AsyncMock(return_value=batch(call(), call("other", args='{"text":"south"}')))
        with self.assertRaises(ToolError):
            await self.complete(post, reader=repeat)
        post.assert_awaited_once()

    async def test_bad_envelopes_or_final_proposals(self):
        reader = AsyncMock()
        invalid = [
            None,
            b"{}",
            "{",
            "{}",
            '{"choices":[],"choices":[]}',
            '{"choices":[]}',
            answer() * 2,
            answer() + " " * 16384,
            answer("[]"),
            answer(None),
            answer('{"kind":"suggest","label":5}'),
            answer('{"kind":"other","label":"blue"}'),
            answer('{"kind":"suggest","label":"blue","role":"other"}'),
            answer('{"kind":"suggest","label":"blue","label":"gray"}'),
            batch(),
            response({"role": "user", "tool_calls": [call()]}),
            response({"content": "mixed", "tool_calls": [call()]}),
            response({"tool_calls": [call()]}, "stop"),
            response({"tool_calls": [call()]}, "length"),
            response({"tool_calls": [call()], "extra": True}),
        ]
        valid = json.loads(batch(call()))
        for extra in ({"error": None}, {"unknown": 0}, {"model": {}}, {"object": "other"}, {"created": False}):
            invalid.append(json.dumps({**valid, **extra}))
        for choice in ({"index": True}, {"index": 1}, {"logprobs": {}}, {"extra": None}):
            invalid.append(json.dumps({**valid, "choices": [{**valid["choices"][0], **choice}]}))
        for usage in (
            None,
            {},
            dict(USAGE, total_tokens=29),
            dict(USAGE, completion_tokens=True),
            dict(USAGE, extra=0),
        ):
            invalid.append(response({"tool_calls": [call()]}, usage=usage))
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ToolError):
                await self.complete(AsyncMock(return_value=raw), reader=reader)
        reader.assert_not_awaited()

    async def test_batch_over_call_limit_has_no_partial_reads(self):
        reader = AsyncMock(side_effect=lookup)
        post = AsyncMock(return_value=batch(call(), call("second", "read", '{"number":37}')))
        with self.assertRaises(ToolError):
            await self.complete(post, reader=reader, max_calls=1)
        reader.assert_not_awaited()

    async def test_cumulative_round_call_and_token_limits(self):
        first = batch(call())
        second = batch(call("second", "read", '{"number":37}'))
        # Each limit is enforced before the next lookup or transport call.
        for limits, reads, posts in (
            (dict(max_rounds=1), 0, 1),
            (dict(max_rounds=2), 1, 2),
            (dict(max_calls=1), 1, 2),
            (dict(max_total_tokens=29), 0, 1),
            (dict(max_total_tokens=60), 1, 2),
            (dict(request=replace(REQUEST, max_tokens=10)), 0, 1),
            (dict(request=replace(REQUEST, max_tokens=19)), 1, 2),
            (dict(request=replace(REQUEST, max_tokens=29)), 2, 3),
            (dict(max_total_tokens=89), 2, 3),
        ):
            reader = AsyncMock(side_effect=lookup)
            post = AsyncMock(side_effect=[first, second, answer()])
            with self.subTest(limits=limits), self.assertRaises(ToolError):
                await self.complete(post, reader=reader, **limits)
            self.assertEqual((reader.await_count, post.await_count), (reads, posts))
        post = AsyncMock(side_effect=[first, answer()])
        await self.complete(post, max_total_tokens=60)
        self.assertEqual([args.args[0]["max_tokens"] for args in post.await_args_list], [60, 30])

    async def test_cumulative_utf8_budgets_include_history_and_definitions(self):
        raw = [batch(call()), answer().replace("blue", "銀")]
        request = replace(REQUEST, action="Quelle entrée ?")
        post = AsyncMock(side_effect=raw)
        await self.complete(post, request=request)
        sizes = [
            len(json.dumps(args.args[0], ensure_ascii=False, separators=(",", ":")).encode())
            for args in post.await_args_list
        ]
        output_size = sum(len(item.encode()) for item in raw)
        for limits, posts in (
            (dict(max_input_bytes=sizes[0] - 1), 0),
            (dict(max_input_bytes=sum(sizes) - 1), 1),
            (dict(max_output_bytes=output_size - 1), 2),
        ):
            post = AsyncMock(side_effect=raw)
            with self.subTest(limits=limits), self.assertRaises(ToolError):
                await self.complete(post, request=request, **limits)
            self.assertEqual(post.await_count, posts)
        proposal = await self.complete(
            AsyncMock(side_effect=raw), request=request, max_input_bytes=sum(sizes), max_output_bytes=output_size
        )
        self.assertEqual(proposal.label, "銀")

    async def test_oversized_result_cannot_enter_history(self):
        post = AsyncMock(return_value=batch(call("second", "read", '{"number":37}')))
        reader = AsyncMock(side_effect=lambda c: ToolResult(c, Fact(label="銀" * 3000, revision=1)))
        with self.assertRaises(ToolError):
            await self.complete(post, reader=reader)
        post.assert_awaited_once()

    async def test_transport_and_lookup_errors_redacted_without_retries(self):
        for fail_lookup in (False, True):
            error = TransientError("synthetic diagnostic")
            reader = AsyncMock(side_effect=error if fail_lookup else lookup)
            post = AsyncMock(side_effect=[batch(call()), error])
            with self.assertRaises(ToolError) as raised:
                await self.complete(post, reader=reader)
            self.assertIsNone(raised.exception.__context__)
            self.assertNotIn("synthetic", str(raised.exception))
            reader.assert_awaited_once()
            self.assertEqual(post.await_count, 1 if fail_lookup else 2)

    async def test_deadline_cancels_transport_or_lookup_without_retry(self):
        for fail_lookup in (False, True):
            cancelled = asyncio.Event()

            async def hang(_):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            post = AsyncMock(side_effect=[batch(call())] if fail_lookup else hang)
            reader = AsyncMock(side_effect=hang)
            with self.subTest(fail_lookup=fail_lookup), self.assertRaises(ToolError):
                await asyncio.wait_for(self.complete(post, reader=reader, timeout_seconds=0.05), 2)
            self.assertTrue(cancelled.is_set())
            post.assert_awaited_once()
            self.assertEqual(reader.await_count, int(fail_lookup))

    async def test_late_return_from_transport_cannot_start_a_lookup(self):
        async def late(_):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return batch(call())

        reader = AsyncMock(side_effect=lookup)
        with self.assertRaises(ToolError):
            await asyncio.wait_for(self.complete(late, reader=reader, timeout_seconds=0.05), 2)
        reader.assert_not_awaited()

    async def test_caller_cancellation_propagates_and_stops_the_batch(self):
        entered = asyncio.Event()

        async def wait(_):
            entered.set()
            await asyncio.Event().wait()

        post = AsyncMock(return_value=batch(call(), call("other", args='{"text":"south"}')))
        reader = AsyncMock(side_effect=wait)
        work = asyncio.create_task(self.complete(post, reader=reader))
        await asyncio.wait_for(entered.wait(), 2)
        work.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await work
        post.assert_awaited_once()
        reader.assert_awaited_once()

    async def test_usage_details_do_not_change_history_or_token_budgets(self):
        details = dict(
            prompt_tokens_details={
                "cached_tokens": 7,
                "audio_tokens": 0,
                "cache_write_tokens": 2,
                "image_tokens": 3,
                "text_tokens": 17,
            },
            completion_tokens_details={
                "reasoning_tokens": 2,
                "text_tokens": 8,
                "audio_tokens": 0,
                "accepted_prediction_tokens": 1,
                "rejected_prediction_tokens": 0,
            },
        )
        usage = dict(USAGE, **details)
        replies = [
            response({"tool_calls": [call()]}, usage=usage),
            response({"content": '{"kind":"suggest","label":"blue"}'}, "stop", usage),
        ]
        post = AsyncMock(side_effect=replies)
        with self.assertNoLogs("ai_dm.integrations", level="DEBUG"):
            proposal = await self.complete(post, request=replace(REQUEST, max_tokens=20), max_total_tokens=60)
        self.assertEqual(proposal.label, "blue")
        self.assertEqual([item.args[0]["max_tokens"] for item in post.await_args_list], [20, 10])
        self.assertNotIn("tokens_details", json.dumps(post.await_args.args[0]))
        for tokens, total in ((19, 60), (20, 59)):
            post = AsyncMock(side_effect=replies)
            with self.assertRaises(ToolError):
                await self.complete(post, request=replace(REQUEST, max_tokens=tokens), max_total_tokens=total)
            self.assertEqual(post.await_count, 2)

    async def test_usage_details_cannot_replace_counters_or_introduce_unknown_fields(self):
        reader = AsyncMock()
        usage = dict(USAGE, prompt_tokens_details={"cached_tokens": 0})
        for invalid in (
            {key: value for key, value in usage.items() if key != "prompt_tokens"},
            dict(usage, completion_tokens=True),
            dict(usage, total_tokens=31),
            dict(usage, other_details={}),
            dict(usage, completion_tokens_details=[]),
            dict(usage, prompt_tokens_details={"reasoning_tokens": 1}),
            dict(usage, completion_tokens_details={"unknown": 1}),
            dict(usage, completion_tokens_details={"reasoning_tokens": -1}),
            dict(usage, prompt_tokens_details={"cached_tokens": False}),
            dict(usage, prompt_tokens_details={"cached_tokens": 1.5}),
            dict(usage, prompt_tokens_details={"cache_write_tokens": -1}),
            dict(usage, prompt_tokens_details={"image_tokens": True}),
            dict(usage, prompt_tokens_details={"text_tokens": 1.5}),
            dict(usage, completion_tokens_details={"text_tokens": "8"}),
            dict(usage, completion_tokens_details={"image_tokens": 1}),
        ):
            post = AsyncMock(return_value=response({"tool_calls": [call()]}, usage=invalid))
            with self.subTest(usage=invalid), self.assertRaises(ToolError):
                await self.complete(post, reader=reader)
        reader.assert_not_awaited()

    async def test_full_envelope_tool_and_stop_metadata_stays_out_of_history(self):
        post = AsyncMock(
            side_effect=[
                full_response("tool_calls", content=None, tool_calls=[call()]),
                full_response("stop", content='{"kind":"suggest","label":"blue"}'),
            ]
        )
        self.assertEqual((await self.complete(post, max_total_tokens=60)).label, "blue")
        first, second = [item.args[0] for item in post.await_args_list]
        self.assertEqual(
            second,
            dict(
                first,
                max_tokens=30,
                messages=first["messages"]
                + [
                    {"role": "assistant", "content": None, "tool_calls": [call()]},
                    {"role": "tool", "tool_call_id": "first", "content": '{"number":37}'},
                ],
            ),
        )

    async def test_full_envelope_direct_stop_and_legacy_complete(self):
        content = '{"kind":"suggest","label":"blue"}'
        post = AsyncMock(return_value=full_response("stop", content=content))
        self.assertEqual((await self.complete(post)).label, "blue")
        self.assertEqual(await ChatCompletions("synthetic", post).complete(REQUEST), content)

    async def test_full_envelope_invalid_messages_fail_before_lookup(self):
        reader = AsyncMock()
        for extra in (
            {"refusal": "declined"},
            {"refusal": ""},
            {"refusal": False},
            {"annotations": [{"type": "citation"}]},
            {"annotations": None},
            {"annotations": {}},
            {"annotations": ""},
            {"unknown": None},
        ):
            for raw in (
                full_response("tool_calls", content=None, tool_calls=[call()], **extra),
                full_response("stop", content='{"kind":"suggest","label":"blue"}', **extra),
            ):
                with self.subTest(extra=extra), self.assertRaises(ToolError):
                    await self.complete(AsyncMock(return_value=raw), reader=reader)
        for raw in (
            full_response("tool_calls", content="mixed", tool_calls=[call()]),
            full_response("tool_calls", content=None, tool_calls=[call(), call("other", args="[]")]),
            full_response("stop", content='{"kind":"suggest","label":"blue"}', tool_calls=[call()]),
        ):
            with self.assertRaises(ToolError):
                await self.complete(AsyncMock(return_value=raw), reader=reader)
        reader.assert_not_awaited()
