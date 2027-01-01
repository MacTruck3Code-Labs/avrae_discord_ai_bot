# M5.AI.1 · Offline tool-capable provider

[ChatCompletions](../ai_dm/integrations/provider.py) now supports
`ToolProvider.complete_with_tools`. Its only I/O comes from the injected
async transport and read-only lookup callback. The provider has no endpoint,
credentials, database handle, game vocabulary or default tools.

The [existing interpreter](M2_INTENT.md) and narrator still use
`Provider.complete(Request) -> str`. Existing mocks only need that method.
The registered `/avrae-dm` command has **no new gameplay behavior** in this
change. The [orchestration decision](decisions/llm-orchestration.md) remains
proposed. There are no configuration, dependency or migration changes.

## Integration contract

The [offline test](../tests/unit/managed_tool_provider_test.py) is a runnable
example. The transport uses an index result to request a particular entry,
then builds the final suggestion from that entry. Both lookups are synthetic.

```python
provider = ChatCompletions("synthetic", post)
proposal = await provider.complete_with_tools(
    request,
    tools=(INDEX, READ),
    lookup=lookup,
    final=Answer,
    limits=ToolLimits(max_rounds=3, max_calls=2),
)
```

* The registry in #73 should build a fresh tuple of
  [ToolDefinition](../ai_dm/integrations/tool_calls.py) objects for the
  authorized request. Each has a unique function name, a description and
  argument and result classes derived from `ToolPayload` (Pydantic v1).
  Use closed, bounded JSON objects, including for nested records. Keep
  descriptions, schema metadata and defaults safe for model exposure.
  The final response also uses a caller-supplied `ToolPayload` class.
* Bind `async lookup(call: ToolCall) -> ToolResult` to server-derived scope,
  edition, revision and audience. Check authorization again on every read,
  reuse scoped services and return `ToolResult(call, filtered_payload)`
  with the original call object. Include provenance and revision in the
  result schema where needed. Treat retrieved text as data. Never pass
  arbitrary queries, raw flags, executable output or mutation handlers.
* The coordinator in #74 should authenticate first and pass a versioned,
  disclosure-safe system prompt and action in `Request`. Run the exchange
  outside transactions. Validate the final proposal against current scope
  and deterministic rules before any mechanics. Wire IDs correlate reads
  within one exchange only. Durable idempotency, stale revision checks,
  dice, costs and commits remain with the coordinator and existing services.
* Handle `ToolError` with a fixed private fallback. Let caller cancellation
  propagate. There is no automatic retry, persistent history, payload
  logging, delivery or execution. Never send a raw proposal to a player.
  Drop the new call site to revert to the original provider contract.

## Wire profile and limits

`post(body) -> str` receives a detached chat completions dictionary for one
non-streaming choice. It includes function tools with argument schemas,
automatic tool selection and a JSON schema response format. A
`tool_calls` finish requires an assistant message with absent or null
content and a nonempty batch of function calls. Each has an ID, name and
JSON **string** of arguments. The provider validates the whole batch before
any lookup, then appends the assistant message followed by one `tool`
message per call in order. Each carries the original `tool_call_id` and
validated JSON content. A `stop` finish requires a single final JSON object
in assistant content. Mixed messages and truncated choices fail closed.

On both tool and stop turns, the adapter accepts optional assistant
`refusal` only as JSON null and `annotations` only as an empty array.
It discards both before reusing the message in history. This also applies
to single-response `complete`. The tool exchange accepts choice `index` 0
and `logprobs` null alongside these fields. The full envelope still counts
toward response byte limits.

Checks reject duplicate JSON keys, type coercion, unknown tools or fields,
repeated IDs or equivalent calls under fresh IDs, and wrong, copied or
reused result bindings. Every round requires positive integer
`usage.prompt_tokens`, `completion_tokens` and their sum `total_tokens`.
Missing or inconsistent usage aborts before any further lookup or response.
Optional `prompt_tokens_details` and `completion_tokens_details` objects
accept nonnegative integer counts. Both allow `audio_tokens` and `text_tokens`.
Prompt details also allow `cached_tokens`, `cache_write_tokens` and `image_tokens`.
Completion details also allow `reasoning_tokens`,
`accepted_prediction_tokens` and `rejected_prediction_tokens`. Unknown fields
fail validation. Only the three required counters determine token budgets.
The provider discards breakdowns without logging or adding them to history.
The raw response byte limit still covers the entire envelope.

| Whole-exchange budget | Default | Maximum |
| --- | ---: | ---: |
| Model requests including final | 4 | 16 |
| Individual tool calls across all batches | 8 | 32 |
| Compact UTF-8 request bytes including repeated schemas and history | 65,536 | 262,144 |
| Raw UTF-8 response bytes | 32,768 | 131,072 |
| Reported prompt and completion tokens combined | 16,384 | 65,536 |
| Completion tokens across all rounds | `Request.max_tokens` | 8,192 |
| Seconds including lookups | 8 | 60 |

Each request advertises the remaining completion allowance capped by
remaining total tokens. Input bytes are checked before each post. Actual
model token usage is checked when the reply arrives. The adapter also
limits each envelope to 16,384 bytes, each argument document and final
proposal to 4,096 bytes, and each result to 8,192 bytes. Up to 32 definitions
can be offered. One deadline covers the entire exchange.

For #66, verify that the operator’s pinned runtime accepts `tools`,
`tool_choice="auto"` and a final JSON schema `response_format` together
before drawing conclusions about model behavior.

A future approved transport must enforce model-specific prompt and token
limits before inference, cap bytes while reading, honor cancellation and
avoid logging payloads. Lookup code must also cooperate with cancellation.
Offline checks cannot establish provider accounting or compatibility with
a real endpoint. Operator approval is required for real-model or Discord
testing. No live acceptance, gameplay integration or deployment is implied.

## Evidence

```sh
python -m unittest tests.unit.managed_tool_provider_test
python -m unittest tests.unit.managed_intent_test tests.unit.managed_narration_test tests.unit.managed_commands_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
```

The [provider suite](../tests/unit/managed_tool_provider_test.py) covers the
T07 and T11 portions of O02 for dependent reads, malformed responses,
correlation, limits, cancellation and failure without replay. Existing
[registered callback tests](../tests/unit/managed_intent_test.py) exercise
the single-response path with mocked Discord. Integrated gameplay, recovery
and real-model evidence remain separate gates.
