# Operator chat API for headless play

Refs #66 and Refs #81. **Offline by default. Real API and live Discord
NOT VERIFIED.** [ADR 0007](decisions/0007-operator-chat-api.md) is proposed.
There is no authorization here for credentials, live calls or deployment.
For the optional OpenRouter demonstration see the [manual direct trial](M5_DIRECT_TRIAL.md).
Its profile is selected explicitly by the protected runner only.

## Reproduce offline

From the repository root with the existing Python 3.10 test environment,
run the following without configuration, services or real credentials.

```sh
python -m unittest -v tests.unit.managed_chat_api_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```

The [HTTP tests](../tests/unit/managed_chat_api_test.py) create a temporary
marker file, bind the actual runtime to synthetic rows, invoke the registered
`/avrae-dm` command and click **Confirm action**. DNS and connection
establishment are faked. The pinned aiohttp client writes and parses HTTP
bytes in memory. The provider validates the real envelopes, tool calls and
final decision. Discord, persistence, dice and model behavior are simulated.

| Coverage | Offline assertions |
| --- | --- |
| G01, G04, A02, A04 · T07, T10, T27–T29 | Same unfamiliar spines request in two campaigns with overlapping identities. Both read location then focused context. The script requests legal actions when the clue is absent (four posts) and selects the already-earned private read otherwise (three posts). No hidden or cross-campaign facts. |
| G09, O02 · T11, T33 | No action before confirmation. One roll and journal entry, private clue and public search fact. Replaying the same submission and click cannot cause more posts, rolls, commits or public delivery. |
| S01, A04, O02 · T03, T07, T29, T33 | Missing or unsafe configuration, scope mismatch, denied actor, destination injection, redirects, invalid replies, budget failures and timeout. Check diagnostics with a harmless marker and verify private failure without a new action. |

These saves also differ in visit history. The scripted branch establishes
transport and routing behavior only. A controlled comparison changing just
one relevant fact, held-out language understanding, actual inference counts
and integrated gameplay still require independent acceptance evidence.

## Runtime and compatible profile

[Headless startup](../scripts/selfhost/bootstrap.py) calls `bind_runtime(bot)`.
It loads the [transport](../ai_dm/integrations/chat_api.py) once, passes
`ChatCompletions(api.model, api.post)` and the allowed scopes to the
[coordinator](../ai_dm/coordinator.py), and leaves the offline injection
`bind_store(bot, tool_provider=...)` available. The existing command
decides whether an exact local operation applies. In an approved scope,
ordinary text reaches the coordinator without a phrase match. The server
rechecks the grant and current state. Only authorized typed tool results
enter the next round. Only the existing engine executes confirmed actions.
A failed exchange has no fallback or retry.

The bot remains headless. Starting it alone never submits an action.
The included Compose network remains isolated, with no model key mount.
No runtime or CI network configuration changes accompany this feature.

### For a separately approved synthetic trial only

1. Obtain approval for a pinned, reviewed revision, isolated disposable
   runtime, synthetic inputs, endpoint, model, processing policy and
   zero-cost limits. Use mocked interactions only. Keep all secrets out
   of Codex and PR code. On GitHub Actions, use a separately approved,
   protected main environment on a GitHub-hosted runner, with no PR code
   or artifacts. The loader rejects Actions events other than a manual
   dispatch on main. That guard cannot establish environment protection.
   Use the [manual trial runbook](M5_DIRECT_TRIAL.md) for the one reviewed free route.
2. Confirm the provider accepts the [wire profile](M5_TOOL_PROVIDER.md#wire-profile-and-limits)
   including automatic tool choice, JSON schema in the same request, and
   usage totals. Require a fixed model, no upstream fallback, no paid
   routing, and provider-side pre-inference context and token limits.
   The client bounds bytes and requested output tokens. It cannot count
   model-specific input tokens or attest to upstream behavior.
3. Only the operator supplies the settings below in the protected headless
   runtime with `AVRAE_SELF_HOSTED=1`. Never put authentication material in
   these settings, endpoint, model, arguments, source or Discord. Disable
   tracing, payload logging and exception dumps at both ends.

| Setting | Required value for an approved trial |
| --- | --- |
| `AVRAE_LLM_MODE` | Exactly `approved-synthetic`. |
| `AVRAE_LLM_ENDPOINT` | One full HTTPS URL ending in `/chat/completions`, lowercase DNS name, standard port, up to four alphanumeric, underscore or hyphen path prefixes. No userinfo, explicit port, query, fragment or escapes. |
| `AVRAE_LLM_MODEL` | One compatible model ID, up to 128 ASCII characters. |
| `AVRAE_LLM_SCOPES` | One or two distinct comma-separated `guild_id/channel_id/campaign_id` triples. Use exact synthetic identifiers. No wildcards. |
| `/run/secrets/llm_api_key` | Dedicated least-privilege, short-lived test key. Single regular file owned by the runtime UID, mode 0400 or 0600, no links. Use a trusted directory with no group or other writes. One 8–512 character bearer token using letters, digits or `._~+/-`, with optional final LF. |

4. After approval, bind a fresh headless bot with the disposable fixtures
   and submit synthetic requests through its registered command. For a
   separately reviewed harness using the same transport, the async boundary
   is `api = await configured_api(environ, secret_dir)` followed by its
   existing `model, post` parameters using `api.model, api.post`. The
   harness must enforce the reviewed scope itself when bypassing runtime
   binding. Never use injected scripts or replay as real-model evidence.
5. Record only revision, case IDs, approved model/version if shareable,
   independently verified invocation counts, timings, tool names/counts,
   audience assertions and pass/fail totals. Check a harmless marker before
   export. Exclude request and response bodies, headers, destinations,
   credentials and player identifiers. Hold verification for skipped,
   missing or inconsistent evidence.

### Limits and failures

Outside the optional direct trial, the authenticated POST uses verified TLS, public IPv4 DNS answers, no
redirect, ambient proxy, cookies or decompression, a two-second connect
limit and four seconds per call. Only HTTP 200 unencoded JSON is accepted.
Read at most 16,384 response bytes into the application buffer per round.
The coordinator budgets four rounds, eight calls to tools, eight seconds
total, 65,536 input bytes, 32,768 response bytes, 1,024 requested completion
tokens and 16,384 reported total tokens per exchange. A malformed opt-in
stops startup with a fixed error. Client errors and untrusted responses
never become Discord text.

## Disablement and cleanup

Stop the disposable process, revoke the test key, remove the mount and
all `AVRAE_LLM_*` settings, then discard the temporary data and diagnostics
per the approved retention policy. Restart without settings or with only
`AVRAE_LLM_MODE=off` and confirm the offline route. The process reads
configuration once. Removing a file alone does not clear an in-memory
credential. No database rollback is needed.
