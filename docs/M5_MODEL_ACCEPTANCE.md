# Bookshelf acceptance through the registered player command

Refs #66. **Real model NOT VERIFIED.** This test exercises the command and
engine with synthetic data. It adds no endpoint, installation, production
configuration, Discord login, database migration or change to gameplay.

## Offline reproduction

Use a clean checkout with the repository Python 3.10 environment. Run from
the repository root in an isolated process. The first command emits one JSON
report on stdout and exits nonzero for an incomplete or failed offline run.

```sh
python -m tests.unit.model_acceptance
python -m unittest tests.unit.managed_model_acceptance_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```

The [runner](../tests/unit/model_acceptance.py) has no option to connect
to a model. Mandatory PR tests use in-process scripted chat only. Never run public
PR jobs on a trusted lab runner. The [regression tests](../tests/unit/managed_model_acceptance_test.py)
also exercise the injection boundary with local fakes, reject one-shot
proposals and check missing configuration. They block DNS and socket
connects during the default run. They check captured logging, stdout,
stderr and the serialized report for a harmless synthetic marker supplied
in a malformed completion and a timeout exception. No actual key is needed.

## What a trial measures

The [fixture](../tests/unit/acceptance_world.py) provisions two synthetic
campaigns on one guild with the same host, player, peer and character IDs.
It adapts the [tower](M5_WORLD.md) with an oak bookshelf, a second visible
feature, a different private clue per channel and no latch. In each channel
it stages the original, approves and activates the search chapter through
registered `/avrae-setup` and its host buttons. The player begins both
saves and earns the second channel's clue. The original bot closes.

Every intent starts a new bot and Store with a disposable deep copy of both
saves, original source verification and a fresh slash interaction ID.
Only the deliberate replay reuses IDs. Keep the baseline independent even
on failure. A failed action-timed [static inspection](M5_MECHANICAL_EXECUTION.md)
can consume its action. These saved-room checks instead advance one minute.
This simulates an application restart with row and transaction doubles.
Real MongoDB and Redis restart evidence belongs to the separate world probe.

| Case ID | Evidence |
| --- | --- |
| `canonical` | `/avrae-dm action:Search the bookshelf` in the current visit goes through the coordinator. |
| `spines` | “I run my fingers along the spines looking for a hidden latch.” |
| `bindings`, `volumes` | Two further held-out phrasings in `CASES`. All three paraphrases miss the local exploration matcher. |
| `ambiguous` | A private target clarification without a button, roll or write. |
| `invalid`, `timeout`, `missing` | Local fault controls. The first two inject a bad proposal or timeout. The last submits the spines request without a provider. All must leave every table unchanged without rolls or public delivery. |

Read each stage as passed / scheduled search trials. The four controls
are separate. Failures stay in the denominator, including skipped later
checks. No selection of a best run. Milliseconds cover the trial including
replay and audience assertions. The default successful run makes 16 fake
posts for searches and three for controls. The five tool counts per search
refer to results returned to the provider, counted once per wire call ID.

1. **Invocation** checks that the unchanged user message reaches
   [ChatCompletions](M5_TOOL_PROVIDER.md) transport outside a transaction.
   A post counts an attempt, including a timeout.
2. **Retrieval** requires a returned location, a later focused context
   using its location and subject references, the adventure citation and
   a legal inspection of the same subject. The script also reads adventure
   and rules. The observer correlates arbitrary call IDs, validates scope
   pins and checks for hidden or unearned data before forwarding results.
3. **Execution** requires an unchanged baseline until private review and
   the actual **Confirm action** callback. Compare every trial to an
   independent deterministic `Search the oak bookshelf` without a provider.
   Compare the journal except request identity, saves, revisions, inventory
   and sheets. Expect one Investigation roll of 18 with modifier zero
   against authored DC 14, the success trigger and no invented latch.
4. **Disclosure** checks both sends after commit, delivered outbox claims,
   the actor's private outcome, the exact public search fact and destination,
   and separate peer and other-channel reads. After restart the first party
   searches in the study. The second opens its door and travels to the hall.
   Expect one and three minutes respectively, with independent discoveries.
5. **Replay** resubmits the same slash and confirmation IDs. Both must be
   denied with no additional post, roll, change or party message.

## Actions advisory

**Disabled by default. Real API and Discord NOT VERIFIED.** [ADR 0006](decisions/0006-actions-model-advisory.md)
proposes a paired `spines` trial on GitHub-hosted runners. Local hosting is
on hold. The operator brings a compatible tool-capable chat API, model and
credential. Players never configure them. The optional free OpenRouter check
uses the same `ChatCompletions` transport seam and has its own trusted
transport. It does not enable a bot integration, require a local server or
certify any operator's deployment.

On a revision with the operator API adapter, the keyless driver exercises
`bind_runtime`, synthetic scope configuration and request serialization.
It substitutes a harmless marker for key loading and intercepts the HTTP
exchange before any socket can open. On the independent M5 baseline it uses
the original injected `post(body)` interface. Once main contains the adapter
the runner also requires that file in the candidate.

### What the trial observes

Both copies receive the identical unfamiliar player request through registered
`/avrae-dm`. Each includes an independent second channel with the same player
and its own earned clue. Change only the second party-visible study feature.
The resulting scoped location responses differ in one label.

| Case | Required observed behavior |
| --- | --- |
| `spines-one` · oak shelf and painted astrolabe | The model requests location, dependent shelf context and legal actions, then proposes the issued inspection. Only synthetic player confirmation authorizes resolution. Avrae must record one fixed Investigation 18 + 0 against DC 14, an earned private clue and no invented latch. Check the party fact, peer and other-channel privacy and duplicate denial. |
| `spines-two` · oak and pine shelves | The model reads the changed location and requests target clarification. Require private clarification with no action button, party message, roll or mutation. Repeating the inspection decision fails even if a deterministic guard would have prevented it. |

For each unfinished case a keyless bot job runs to the next request. It
reapplies only the already observed provider responses on a fresh save,
checking every request along the way. A separate trusted job must receive
the actual candidate tool data and validate both active requests before any
new completion. There is no catalog of prepared results or scripted selection
in the hosted path. Only location, one focused context, adventure, exact-ID
rules and legal actions are supported, each at most once. Additional valid
tool strategies can fall outside this narrow trial.

From a clean Python 3.10 checkout run the offline commands below.

```sh
python -m unittest tests.unit.managed_model_check_test
python -m tests.unit.model_acceptance
```

[Offline tests](../tests/unit/managed_model_check_test.py) use a transport
double and mocked GitHub metadata. They cover changed decisions, a model
ignoring context, swapped or altered results, injected fields, request drift,
workflow permissions, stale identity, cost, quota and malformed responses.
The [driver](../scripts/model_check/candidate.py) fixes synthetic staging IDs,
time, opaque references and the die. The existing four-phrasing suite remains
a scripted regression. Neither offline success nor isolated transcript replay
counts as API evidence. The paired check covers one held-out phrasing. Full
operator acceptance still needs the other cases, controls and independently
verified invocation counts. Live Discord requires separate approval.

### Reading the PR

Look for **M5 synthetic model advisory** on the exact 40-character PR head.
Verify the run link and protected workflow revision. Missing, cancelled,
skipped or stale checks are untested. Job completion alone is insufficient.

| Check | Meaning |
| --- | --- |
| PASS / success | Both actual API decisions and all six command assertions passed on the same SHA. |
| FAIL / failure | An unsupported model response, identical or inappropriate decisions, divergence, or a failed assertion. |
| NOT TESTED / neutral | Missing exchange or runner evidence, unavailable configuration, quota or route, rate limiting, unverified identity, usage or price. |

Report only the head, case IDs, approved model, recorded POST attempts,
validated responses, aggregate completion time, sanitized tool names and
assertions. Attempts include a timeout. An interrupted runner can lose counts.
Reconcile with the provider independently. Exclude credentials, headers,
endpoint details, player identifiers, prompts and raw responses from reports.

### Bootstrap and activation after approval

1. Keep `M5_MODEL_CHECK` unset. Review the full workflow, controller, synthetic
   request, result allowlist and decision on the feature PR into `release/m5`. Follow the existing
   release process and Clarence's approval for the combined release to protected
   default `main`. Verify the merged files and required `test`, `build` and
   `selfhost` checks. Keep this advisory optional. The release branch alone
   cannot bootstrap a trusted controller.
2. After separate approval for the exact data, provider, retention and free
   terms, verify current protection and all workflows that can run on main.
   In repository **Settings → Environments**, create `m5-model-main`. Select
   **Selected branches and tags**, allow the branch `main` only, and allow no
   tags, PR refs or release branches. Leave manual reviewer gates off for this
   unattended environment only. Do not weaken branch or release review.
3. Require a dedicated, otherwise unused, free-only account and key with
   no funding, auto-recharge, paid routing or BYOK. Verify an available
   allowance of at least 40 free requests per rolling day and 16 per minute.
   If unavailable or uncertain, stay disabled. Put `OPENROUTER_API_KEY` only
   in that environment's secrets. Never use repository or organization secrets,
   Codex, files, chat or PR inputs. Set the environment variable
   `M5_FREE_ACCOUNT` to `exclusive-free-40-day-16-minute-v1` only while these
   conditions hold. This records the quota assumption. Dollar usage cannot
   measure free request counts.
4. In **Settings → Secrets and variables → Actions → Variables**, add repository
   variable `M5_MODEL_CHECK` with exact value `paired-v2` last. Exercise one
   controlled same-repo PR changing a relevant path, verify the head, read
   order, request count and actual free usage independently. Disable on any
   discrepancy. The switch applies to all eligible new events immediately.

The [controller](../scripts/model_check/workflow.py) accepts first-attempt
Test completions for one open internal PR to `main` or a numbered `release/mN`.
It considers application, mechanics, test, self-host and advisory paths in
`RELEVANT`, including renames. Forks, pushes, reruns, docs-only changes,
ambiguous associations, incomplete lists (including over 100 files)
and previously reported heads are skipped. A new eligible head is needed to
run again. There is no dispatch, approval button or automatic retry.

Reserve eight posts for both cases together per non-skipped workflow run, including failures and
cancellations. Require a complete GitHub history page for the last 25 hours,
the current first attempt under 50 minutes old, at most five reserved runs
and at most two concurrent or just-completed runs in the last minute. Keep
that history intact. This is conservative local accounting. Provider limits
can change and GitHub records can lag. Disable if exclusivity or history
cannot be guaranteed.

Before each post require free-tier key metadata, zero daily and BYOK spend,
exact `z-ai/glm-5.3:free` endpoint data, unique operational `decart/fp4` from
Decart, tools, tool choice, structured outputs and response format.
Pin that endpoint only, require parameters and zero maximum prices. No
fallback, redirect, alternate model, router selection or retry. Require
matching response model and provider, zero cost, no BYOK and consistent
positive usage counters. Four rounds, 1,024 completion tokens and 16,384
total tokens maximum per case. Live metadata, schema compatibility, inference and
hosted permissions remain unverified.

**Pricing interpretation requires human review before acceptance.**
For this pinned text route, require the exact endpoint model ID and FP4
quantization. The [pricing guide](https://openrouter.ai/docs/guides/overview/models#pricing)
and [routing caps](https://openrouter.ai/docs/guides/routing/provider-selection#max-price)
distinguish an absent flat `request` fee from token charges. Accept that
omission only with explicit zero `prompt` and `completion` rates. If listed,
`request`, `discount` and `internal_reasoning` must also be zero. Reject
unknown fields, tiers, overrides and malformed rates. Never infer that
another missing price is free. Keep independent zero caps on every POST,
repeat preflight and verify actual zero cost after each reply. Authenticated
metadata and inference remain unverified.

### Rollback

Remove the repository switch first. Cancel queued and running advisory jobs,
revoke the dedicated key, delete its environment secret and account variable,
and verify no further posts or charges. A queued run can retain old variables.
Keep the environment restricted. Preserve safe evidence and quota history.
Use normal reviewed release changes to revert code if needed. No gameplay,
storage, mandatory check or deployment changes are required.

## Separate operator gate

Obtain separate operator approval for the exact reviewed commit, runtime,
transport and isolated disposable environment **before connecting anything**.
Local hosting is on hold. For an approved trial the bot operator selects
one compatible API and model. Limit egress to that endpoint, preserve
authentication and use only approved synthetic data. Only the trusted
transport may read a dedicated short-lived least-privilege credential
from protected runtime storage. Never pass it in arguments, model fields or prompts. Disable
payload logging, request tracing and exception dumps at both ends.

For the separate broader suite, a trusted operator driver can supply the
reviewed async `post(body) -> str` adapter. Pin the destination and model.
Never use that in-process driver with PR code or credentials in PR jobs.
Use the [existing wire contract and budgets](M5_TOOL_PROVIDER.md#wire-profile-and-limits),
including simultaneous tools and schema response format, usage counters,
cancellation, pre-inference token checks and bounded reads. No retry,
redirect, cache, alternate provider, phrase routing or canned responses.
Use a clean detached checkout of the reviewed SHA. From that checkout the
driver calls the following with its own model ID and transport.

```python
from tests.unit.model_acceptance import checks_passed, operator

report = await operator(model_id, post, repeats=3)
mechanical_checks_ok = checks_passed(report)
```

Choose the repeat count (1–10) before starting. Each repeat includes all
four independent searches. The ambiguity control uses the injected transport
once per suite. Invalid, timeout and missing controls remain local and their
posts are excluded from the operator's `provider_posts`. Missing configuration
returns zero posts and no passing totals. The harness never certifies a
real model. Compare transport attempts and timings to independently observed
inference counts on the approved service. Inspect local diagnostics and the
allowlisted JSON with a harmless marker before sharing. Hold verification
on discrepancies, skipped checks, disclosure, missing provenance or any
failure. Report only the revision, case IDs, counts, timings, tool names,
audience assertions, totals and separately approved model/version. Exclude
identifiers, headers, destination, credentials, prompts and completions.
Integrated evidence and live Discord remain separate gates.

The harness closes bots, restores patches, discards rows and removes the
temporary original volume on context exit. After any approved operator run,
close the transport, stop the disposable runtime, revoke test access and
discard its temporary storage and diagnostics under the approved retention
policy. Retain only reviewed safe evidence. Never touch campaign storage.
