# M2.1 · Private action interpretation (#6)

[M2.4](M2_EXPLORATION.md) resolves scoped exploration in the bound headless service.
[M2.3](M2_INVENTORY.md) now resolves private inventory counts in the bound headless service. The original preview behavior below still applies without a count service.

Only the [managed /avrae-dm callback](../ai_dm/commands.py) can request interpretation.
By default there is no provider and the existing pending reply remains.
The two exact M1 [association phrases](M1_AVRAE.md) still bypass the interpreter.
Setup, attachments, unauthorized requests and callbacks never enter it.

With an injected provider, try these synthetic inputs through `/avrae-dm`.

| Action | Permitted private response |
| --- | --- |
| How many arrows do I have? | Inventory query recognized, no quantity lookup |
| I carefully search the bookshelf | Exploration recognized, no check |
| End my turn | Request recognized, no turn change |
| Inspect the bookshelf or door | Ask which target |
| Count them | Ask which item |

[Intent v1](../ai_dm/intent.py) uses a limited English vocabulary and cross-checks
the proposal against action terms. Arrows, torches, bookshelf and door are category
labels only. There is no entity resolution, inventory access, rules decision, roll,
narration or gameplay execution. Unknown words, conflicts and ungrounded proposals
fail closed. Only explicit alternatives or unresolved references can elicit a fixed
question. Resubmit a complete action to clarify. No chat history is retained.
Word checks do not establish semantic correctness or legal actions.

## Provider and failure boundary

Inject a [Provider](../ai_dm/integrations/provider.py) into
`CommandService(authority, associations, provider=...)` in a trusted harness.
The optional `ChatCompletions(model, post)` adapter maps to a single non-streaming
OpenAI-compatible chat request. Its async callable receives a dictionary and returns
raw JSON text. No URL, connection, SDK, token or environment setting is installed.
A future approved LAN transport must pin its destination, enforce byte limits while
reading, respect cancellation and token budgets, and avoid logging payloads.
Only synthetic mock transport has been tested. Review processing rights and privacy
before connecting any endpoint. No dependency, migration or ADR change.

* The [versioned system prompt](../ai_dm/prompts.py) and current action (at most
  512 ASCII characters after trimming) are the entire prompt. No Discord IDs,
  campaign data, database handle, permissions, secrets or global PC lookup.
  The server binds the proposal to the current grant and rechecks the actor,
  channel, campaign, PC ownership and revision after the await.
* Each invocation permits two attempts of two seconds each with cooperative
  cancellation, one retry for timeout or explicit transient failure only,
  64 requested output tokens per attempt, 8192 UTF-8 bytes per chat envelope
  and 256 per proposal. These are per-request limits, with no paid backend.
* Malformed JSON, duplicate keys, extra proposal fields, unknown tools, truncated
  messages and fabricated authority or mechanics yield a fixed private fallback.
  Diagnostics contain only version and attempt count. Delivery failure has no
  public fallback or automatic replay. Repeating a request can classify again.
  There is no durable interpretation or mechanics to replay.

## Evidence

Run with the existing Python 3.10 environment and disposable binaries as in
[the M1 persistence guide](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest tests.unit.managed_intent_test tests.unit.managed_commands_test tests.unit.managed_persistence_test tests.unit.managed_avrae_test
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Coverage | Evidence |
| --- | --- |
| T07, G01, S01 | [Mock Discord and provider](../tests/unit/managed_intent_test.py) exercise typed previews, stale grants, setup separation, injection, ambiguity and local wire mapping. |
| T11, O02 | Same suite exercises deadlines, cancellation, retries, redaction and failed private delivery. [Replica-set checks](../tests/selfhost/persistence.py) compare all managed records and native character/combat collections across failures and repeated callbacks in two channels and with a second player, before and after restart. |

Coverage is limited to interpretation. Actual Discord, model compatibility, later
mechanics, post-commit narration fallback, import and approval remain unverified.
