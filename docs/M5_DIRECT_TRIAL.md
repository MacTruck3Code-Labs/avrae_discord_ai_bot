# One manual API trial on protected main

Refs #66 and Refs #81. **Disabled. Real API and Discord NOT VERIFIED.**
Merging does not run the [workflow](../.github/workflows/m5-direct-trial.yml).
The [normal API](M5_CHAT_API.md) remains operator-selected and independent
of OpenRouter. This narrow demonstration is independent of the PR advisory.

## Reproduce without a key

From the repository root with the Python 3.10 test environment, run

```sh
python -m unittest tests.unit.managed_direct_trial_test tests.unit.managed_direct_workflow_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
bash -n scripts/direct_trial/launch.sh
```

The [client tests](../tests/unit/managed_direct_trial_test.py) replace DNS
and the socket with an in-memory HTTP peer. They cover rejected raw vendor
envelopes, typed calls and final answers, an incorrect unchanged decision,
cost, route drift and failures. The [workflow tests](../tests/unit/managed_direct_workflow_test.py)
check the trigger, permissions, shell, cleanup and output filter with local
stand-ins. No real routing, TLS handshake, quota, runner approval or
language understanding follows from an offline pass.

## Request format

The trial uses [Chat Completions](https://openrouter.ai/docs/api/reference/overview)
with `messages`, function tools, automatic tool choice, a JSON Schema final
answer and reasoning excluded. The initial POST contains a system message
and the synthetic player action. Later requests include the correlated
assistant tool calls and filtered tool results. The quickstart's Responses
example uses a different request format.

On the outgoing copy only, the two `rules.query` patterns use `$` in place
of Python's `\Z`. [JSON Schema patterns](https://json-schema.org/understanding-json-schema/reference/regular_expressions)
use ECMAScript syntax. In Unicode mode the original escape is invalid,
and in legacy mode it matches a literal Z. The bot retains the original
Pydantic checks. This portability issue does not establish the cause of
the earlier HTTP 400. Compatibility of the combined options still needs a
separately approved trial.

## After review and separate approval only

1. Follow normal M5 integration and Clarence's release approval. Record
   the full reviewed **current main** commit. Check protection, green
   `test`, `build` and `selfhost`, the workflow, pinned checkout, image,
   [self-host lock](../docker/selfhost/requirements.lock), imports and every
   workflow eligible to use the environment. The reviewed application and
   dependencies run together with access to the mounted file. Stop if that
   trust boundary is unacceptable. No PR code, artifacts or shared caches.
2. Obtain explicit approval for this revision, the two synthetic requests,
   tool projections, provider processing and retention and **zero spend**.
   Use an isolated, otherwise unused free account. Verify no balance or
   funding, auto-recharge, BYOK integrations, paid fallback, account routing
   overrides or extra plugins. Reserve eight free requests in both the
   minute and day allowance. Keep other trials off. Use only a new restricted,
   short-lived inference key. If any condition is uncertain, stay disabled.
3. In repository **Settings → Environments**, create `m5-direct-main`.
   Allow only the selected branch `main`, no tags. Require an independent
   reviewer, prevent self-review and disable administrator bypass. Use native
   rules compatible with [deployment tracking disabled](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idenvironment).
   Set the environment variable `M5_DIRECT_FREE_ACCOUNT` to
   `dedicated-free-no-byok-v1` only after verifying step 2. Keep the key
   and run ID unset. Check there are no inherited or repository secrets
   or variables with the same names. Keep runner and step debug off.
4. Set repository Actions variable `M5_DIRECT_TRIAL_SHA` to that exact
   40-character SHA. Under **Actions → M5 direct API trial → Run workflow**,
   select `main` once. There are no inputs. Check the run is waiting for
   approval on the reviewed SHA, first attempt only. Cancel any other
   pending runs. Leave the SHA switch in place until this run finishes.
5. Before approving, set **environment** variable `M5_DIRECT_TRIAL_RUN_ID`
   to the numeric ID of this run. Put the key only in **environment secret**
   `M5_DIRECT_OPENROUTER_KEY`. Never send it to Codex, a PR, workflow input,
   repository secret, prompt or log. The independent reviewer verifies
   the exact run and current main before approving once. Missing gates,
   mismatched IDs, moved main or unavailable controls mean stop.

## What runs

The [launcher](../scripts/direct_trial/launch.sh) uses a fresh GitHub-hosted
runner and the reviewed self-host image built without credentials or cache.
Only the final step receives the key. It mounts a temporary owner-only file
read-only into a non-root container. The [runner](../scripts/direct_trial/run.py)
binds the configured client and submits the same spines action through
registered `/avrae-dm` on separate synthetic saves. The model chooses its
own calls and decision using actual scoped results. No prescribed answers,
history replay or provider-selected destination. Only location, focused
context, adventure, exact citation lookup and legal actions can be sent
back, once each. Other strategies can fail this narrow trial.

| Case | Required evidence |
| --- | --- |
| `spines-one` | Oak shelf and painted astrolabe. Location, dependent shelf context, legal actions and the issued inspection proposal. Private confirmation, one fixed Investigation roll, private clue, public search only and replay denied. |
| `spines-two` | Replace only the astrolabe label with Pine bookshelf. Read the changed location, choose target clarification and deliver it privately. No button, roll or writes. |

The [direct profile](../ai_dm/integrations/openrouter_trial.py) pins
`prime-intellect/intellect-4:free` to PrimeIntellect's `primeintellect/mxfp8`
route. This replaces the previous pin for this trial alone. Keep the
separate advisory disabled. Availability and capacity are unknown.
Before **each** inference, check [key metadata](https://openrouter.ai/docs/api-reference/limits)
and the [model endpoints](https://openrouter.ai/docs/api/api-reference/endpoints/list-all-endpoints-for-a-model)
for a free account, no recorded spending, a unique active matching route,
zero prices and the required parameters. Require explicit
`supports_tool_choice.auto` support as well as `tool_choice` in the parameter
list. Require [exact routing](https://openrouter.ai/docs/guides/routing/provider-selection)
with fallback disabled, parameter support and zero price caps.
Check the returned provider, model, usage, non-BYOK flag and zero cost.

**Pricing interpretation requires human review before acceptance.**
For this pinned text route, require the exact endpoint model ID and MXFP8
quantization. The [pricing guide](https://openrouter.ai/docs/guides/overview/models#pricing)
and [routing caps](https://openrouter.ai/docs/guides/routing/provider-selection#max-price)
distinguish an absent flat `request` fee from token charges. Accept that
omission only with explicit zero `prompt` and `completion` rates. If listed,
`request`, `discount` and `internal_reasoning` must also be zero. Reject
unknown fields, tiers, overrides and malformed rates. Never infer that
another missing price is free. Keep independent zero caps on every POST,
repeat preflight and verify actual zero cost after each reply. Authenticated
metadata and inference remain unverified.

Require one nonstreaming [chat response](https://openrouter.ai/docs/api_reference/overview)
with a normalized finish reason and a native reason. For `stop`, accept only
`stop`, `completed` or JSON null as the native reason. For `tool_calls`, accept
only `tool_calls` or JSON null. A null native reason still requires a complete,
unambiguous message of the normalized type. Missing or contradictory
reasons, truncation and filtering stop the trial.

The [chat schema](https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion.md)
allows null token and cost breakdowns and certain null completion counters.
These convey no detail. Require positive, consistent token totals, numeric
zero cost and explicit non-BYOK on every reply, even without breakdowns.
Reject unknown counters and nonzero charges, including per-request fees.
Request [reasoning exclusion](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)
and reject nonempty reasoning, refusals, errors or unexpected data.
The strict provider validates ordered batches and final schemas before use.

Allow at most eight POST attempts and sixteen metadata GETs across both
cases. Per case, four rounds, eight tool calls, 1,024 completion tokens,
16,384 reported total tokens and 60 seconds including checks. Metadata
gets five seconds per request and inference gets 18. The ordinary 4-second
POST and 8-second exchange limits remain unchanged. No retries or redirects.

## Evidence and stop procedure

Read the [filtered summary](../scripts/direct_trial/evidence.py) for the
exact SHA. It reports attempts including failures, accepted envelopes,
metadata attempts, POST time in milliseconds, tool counts and assertions.
Reconcile with independent provider records. No raw transcript, headers,
endpoint, key, model reasoning or player IDs belong in shared evidence.

**PASS** requires both observed behaviors. **FAIL** means an invalid
model decision, invalid tool arguments or a failed command assertion.
**NOT TESTED** covers unverified setup, route or cost, HTTP errors,
unsupported response formats and missing or incomplete evidence. Missing, skipped,
cancelled or stale runs count as untested even if the UI is green.
Stop on the first failure. Never rerun or switch providers automatically.

**HTTP 400** and **HTTP 429** identify the actual status on a metadata GET
(`preflight`) or inference POST (`transport`). Both count as **NOT TESTED**.
Ignore retry instructions. A new trial requires separate approval.

Only a POST returning HTTP 400 can add diagnostic labels. The client checks
at most 4,096 bytes of uncompressed JSON with integer `error.code` equal
to 400. It reports recognized [Chat Completions error types](https://openrouter.ai/docs/api_reference/errors-and-debugging#typed-error-codes)
from `error.metadata.error_type` and known `error.metadata.provider_code`
values. A `field` label requires an exact top-level request name supplied
by `error.param`, `error.metadata.param` or `error.metadata.field`. These
optional hints can be absent. Conflicting or nested paths cannot supply
the field. Never infer a field from a message or a raw upstream error.
The host independently checks every label. Unknown labels are omitted by
the client and invalidate the report if they reach the host. A malformed
or oversized body leaves only the observed status. Neither the status
alone nor a missing label identifies the cause of rejection.

Other HTTP failures use `http-3xx`, `http-4xx`, `http-5xx` or `http-other`.
For a POST, `no-status` means no status was observed. A rejected HTTP 200
reports the last check reached, one of `body-200`, `schema-200`,
`identity-200` or `accounting-200`. These fixed labels convey no response
text. Earlier summaries without a label cannot establish which check failed.

Cancel on doubt, revoke the key immediately and remove the environment
secret, run ID, account attestation and any remaining SHA switch. Confirm
no outstanding runs or charges. The launcher removes its temporary files
and container on exit. A cancelled runner can lose counts. Keep only
approved evidence. Live Discord, other phrasings and full M5 acceptance
still need separate verification.
