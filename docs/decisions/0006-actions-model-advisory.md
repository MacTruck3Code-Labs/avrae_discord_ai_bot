# ADR 0006 — Paired synthetic API trial in GitHub Actions

**Proposed. Human review and separate approval for external processing are required.**
Merging leaves the advisory disabled. The [runbook](../M5_MODEL_ACCEPTANCE.md#actions-advisory)
covers activation and rollback. The bot operator chooses a compatible tool-capable
API. Local hosting is on hold. OpenRouter is one optional free trial route,
isolated from the application.

## Decision

Use the completion of Test as a notification. The [workflow](../../.github/workflows/m5-model-check.yml)
comes from protected default branch `main`. Treat the triggering workflow, its
results, PR code and provider as untrusted. Resolve a single current internal PR
using GitHub metadata. Check the workflow ID and path, repository ID and name,
branch protection, default revision, event, base and head. Only keyless selection
reads the changed paths. Pin every checkout to a commit. Use separate disposable
GitHub-hosted jobs in one workflow run.

Submit the same held-out action in two independent copies of a saved study.
The only change to the scenario is the second visible feature, a painted
astrolabe or a pine bookshelf. The oak bookshelf remains. The player has not
identified a specific shelf. Require a model-selected inspection in the first
case and a model-selected target clarification in the second. The model can
choose the order and grouping of reads. Neither the bot nor the broker supplies
a prescribed next tool, result, decision or narration.

1. **Keyless bot job.** Build the self-host image from main. Run the actual PR
   application with main's harness in a non-root container without network,
   credentials, capabilities, Docker socket, runner command files or a writable
   checkout. Start from the same disposable save on each turn. Reapply only
   previous provider responses after matching every earlier request digest.
   Stop at the next transport call. Emit the complete request digest and the
   actual filtered tool result strings from Avrae. Discard stderr. Validate
   bounded stdout outside the container before emitting a job output.
2. **Protected API job.** A fresh main-only runner receives prior validated
   decisions directly from the preceding API job, independently of the bot.
   The [stdlib broker](../../scripts/model_check/broker.py) validates both
   active requests before calling either provider turn. The [reviewed file](../../scripts/model_check/bookshelf.spec.json)
   holds the immutable first request and exact SHA-256 allowlists for synthetic
   results. It contains no tool result bodies. Check the case, tool, issued
   references, canonical result bytes, call sequence, budget, prior and current
   request digests. Assemble the matching wire body with the supplied results
   and add only the fixed provider policy. Missing, modified or crossed results
   prevent the call. Only the isolated exchange step can use the environment
   key. No PR checkout, dependencies, cache, artifact or write token here.
3. **Continue.** Make at most one completion request per unfinished case per
   round. Normalize wire IDs and retain only validated typed calls or decisions,
   usage, digests and timing. Drop free text and reasoning. The next bot job
   executes those calls using the registered command. An early final decision
   stops that case. After four rounds, incomplete or identical decisions fail.
4. **Finish and report.** A fresh keyless job consumes the complete transcripts
   and checks the actual confirmation, journal, roll, private and public outputs,
   duplicate denial and no-write clarification. Replaying a transcript alone
   cannot produce a passing report. Only a main-only writer has `checks: write`.
   Revalidate identity and publish a single check bound to the original SHA
   using counts, tool names, timing, assertion flags and fixed descriptions.

## Trust and tradeoffs

A PR process with a key could read it. Prepared results would hide regressions
in candidate retrieval. Recreating the session at each boundary avoids shared
runner state while letting the next model call consume actual candidate reads.
This adds startup time. It does not exercise live conversation latency, real
Discord, deployment, or an arbitrary operator endpoint. Review any prompt,
schema or tool disclosure change and its hashes on main before activation.
Never update the allowlist automatically from PR output.

GitHub, protected main, pinned checkout, runner isolation and reviewed
dependencies are prerequisites. Audit every workflow able to target main.
Restrict the environment separately. A malicious candidate can fabricate test
observations. It cannot use this container to read the key or send arbitrary
payloads to the provider. The advisory cannot attest to candidate integrity
or prove what a model reasoned internally. A PR update can race a request.
Recheck before sending and publishing and bind evidence to the tested head.
