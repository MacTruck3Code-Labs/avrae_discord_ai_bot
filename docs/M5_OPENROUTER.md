# Optional OpenRouter bookshelf check on Mac

**External experiment only.** [ADR 0006](decisions/0006-synthetic-openrouter.md)
is proposed. This leaves the [local acceptance gate](M5_MODEL_ACCEPTANCE.md)
and all gameplay unchanged. Never use this runner with a live bot or data.
No real model behavior has been verified.

## Run from a private Mac terminal

Use a disposable, isolated, detached checkout of the exact reviewed commit.
Use a trusted Python 3.10 virtual environment **outside** that directory
with the repository and test requirements already available, including
aiohttp 3.14.3. Use Git, working system TLS roots and a local terminal
without recording, tracing, inherited application secrets or debugging.
No database, bot account, lab runner, source material or key is needed
for the default check. From the checkout root run

```sh
git rev-parse HEAD
python -I -B tests/openrouter_check.py
```

Compare the SHA to the reviewed commit. Expect `offline_ok`, zero
`http_attempts` and four of four passes at each stage. The scripted
harness counts 19 simulated posts including controls. A dirty checkout
(including ignored files such as bytecode) or attached branch fails
before fixture imports. Use a fresh checkout if necessary.

Only after approving that revision and external processing, check that
the dedicated account has available free quota, paid use disabled, no
provider keys, plugins, presets or response caching. Do not buy credits
or enable fallback. If those conditions cannot be established, stop.
Use one dedicated short-lived inference key and no concurrent users.
Never give it to Codex, GitHub, CI or a shell command. Run

```sh
python -I -B tests/openrouter_check.py --send-free
```

Confirm the displayed revision by typing the displayed phrase. The
[entry point](../tests/openrouter_check.py) requires a local Mac TTY
and refuses CI. It requests the key only after the public checks pass
and terminal echo is off. Enter it within 60 seconds at that hidden
prompt only. Cancel with Ctrl-C. Revoke the key afterward even on
failure. Check account activity privately for unexpected usage, cache
hits, routing or costs before interpreting the result. Never publish a
raw transcript, dashboard, generation ID or diagnostic dump.

## What leaves the Mac

The [transport](../tests/unit/openrouter_probe.py) reads only the two
public HTTPS catalogs at OpenRouter under `/api/v1/models` and
`/api/v1/models/z-ai/glm-5.3:free/endpoints`. It requires the exact
free model and `decart/fp4` endpoint, status 0, explicit zero input
and output prices, no other quoted charges and advertised tools,
tool choice, response format and structured outputs at both levels.
Missing, changed or incompatible listings stop the run.

Only `https://openrouter.ai/api/v1/chat/completions` receives the
authorization header. Each POST pins that model, Decart route, zero
prompt and completion price caps, required parameters and no fallback.
No alternate URL, plugin, redirect, retry, proxy or model selection.
Only existing synthetic bookshelf requests, coordinator instructions,
schemas, validated assistant tool calls and filtered synthetic results
are sent. No fixture uploads, attachments, operator text or real saves.
Assume both services may retain submitted data.

One [registered command suite](M5_MODEL_ACCEPTANCE.md#what-a-trial-measures)
runs four independent searches and one ambiguity control. Invalid,
timeout and missing controls stay local. Mock Discord, disposable rows
and fixed dice remain in use. The [wire limits](M5_TOOL_PROVIDER.md#wire-profile-and-limits)
still apply, including the eight-second exchange deadline and 1,024
completion tokens. The adapter checks the serialized request plus an
estimated template allowance against a 16,384-token context, charges
raw bytes before discarding reasoning and enforces the original usage
counters. Actual template size and tokenization remain provider-dependent.
A maximum of 20 POST attempts covers the entire suite. A one-byte lock
in `~/Library/Caches/avrae-openrouter.cooldown` uses modification time
to enforce a further 60-second pause between runs for the same Mac user.

## Interpret the JSON

| Status or field | Interpretation |
| --- | --- |
| `http_attempts`, `requests` | Actual transport attempts, elapsed milliseconds, byte counts and validated usage, cost and refusal flags when available. Harness posts count attempted calls even after sends stop. |
| `suite_passed` | All registered command checks and controls passed for this single suite. Inspect tool counts, retrieval, execution, disclosure and replay for each case. |
| `behavior_checks_failed` | Replies arrived but the command checks failed. Missing dependent reads, malformed proposals and ambiguous choices can all cause failure. |
| Provider, quota, cache, cost, timeout or other errors | Inconclusive. Stop. Never switch providers, pay, retry for a pass or treat later skipped calls as model evidence. |

A nonzero exit invalidates the run. Declared response cache hits and
repeated generation IDs stop the suite. Cached prompt token counts
describe input reuse. Independent inference and billing cannot be
attested by this client. Keep `real_model` at `NOT VERIFIED`. Review
only safe counts and revision evidence, then discard the checkout.

For offline regression coverage in a separate development checkout use
`python -m unittest tests.unit.managed_openrouter_test`. The
[tests](../tests/unit/managed_openrouter_test.py) replace HTTP and the
key prompt in process. They exercise the registered command, dependent
tools, private confirmation, replay, budget and reporting failures.
