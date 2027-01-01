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
to a model. PR tests use in-process scripted chat only. Never run public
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

## Separate operator gate

Obtain separate operator approval for the exact reviewed commit, runtime,
transport and isolated disposable environment **before connecting anything**.
Use a dedicated local process without an external route or real key. Keep
shared authentication enabled. If required, only an approved transport
may read a dedicated short-lived least-privilege credential from a protected
runtime file. Never pass it in arguments, model fields or prompts. Disable
payload logging, request tracing and exception dumps at both ends.

A future operator supplies a separately reviewed async `post(body) -> str`
in a private driver outside Git. Pin the local destination and model there.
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
inference counts on the pinned process. Inspect local diagnostics and the
allowlisted JSON with a harmless marker before sharing. Hold verification
on discrepancies, skipped checks, disclosure, missing provenance or any
failure. Report only the revision, case IDs, counts, timings, tool names,
audience assertions, totals and separately approved model/version. Exclude
identifiers, headers, destination, credentials, prompts and completions.
Integrated evidence and live Discord remain separate gates.

The harness closes bots, restores patches, discards rows and removes the
temporary original volume on context exit. After any approved operator run,
close the transport, stop the disposable process, revoke test access and
discard its temporary storage and diagnostics under the approved retention
policy. Retain only reviewed safe evidence. Never touch campaign storage.
