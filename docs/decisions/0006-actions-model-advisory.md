# ADR 0006 — Synthetic model advisory in GitHub Actions

**Proposed. Requires human review and separate approval for external processing.**
Merging leaves the provider disabled. The [runbook](../M5_MODEL_ACCEPTANCE.md#actions-advisory)
covers activation and rollback. The local operator gate, release approval and mandatory
CI retain their existing requirements.

## Decision

Use the completion of the existing Test workflow as a notification. The
[advisory workflow](../../.github/workflows/m5-model-check.yml) comes from protected
default branch `main`. Treat the triggering workflow, its results, files, branch
names, candidate and provider as untrusted. Resolve a single current same-repository
PR using GitHub metadata. Validate the upstream workflow ID and path, repository ID
and name, branch protection, current default revision, event, base, head and changed
paths. Use separate disposable GitHub-hosted jobs.

1. **Probe** builds the existing pinned self-host image from main. Run the exact
   PR head with main's harness and driver in a non-root container with no network,
   capabilities, credentials, runner command files, Docker socket or writable
   checkout. Its only return value is a bounded digest of the initial request and
   five read arguments and results. The scripted probe must also pass the
   registered command trial. A digest match authorizes no PR-supplied bytes.
2. **Infer** checks out only trusted main code at the triggering default SHA. Only
   its isolated Python step can use the environment key. The standard-library
   [broker](../../scripts/model_check/broker.py) verifies the digest against both
   a reviewed constant and a [committed synthetic catalog](../../scripts/model_check/bookshelf.spec.json).
   It constructs every outbound message from that catalog. The model can choose
   the order and grouping of a finite set of reads. Only exact reviewed arguments,
   with equivalent default paging and action group, and an exact issued proposal
   are supported. Normalize call IDs. Discard free text and reasoning. Repeat
   identity and route checks before completion attempts. There is no PR checkout,
   application import, package install, cache, artifact, dynamic shell or write
   token in this job.
3. **Replay** on another keyless runner passes only request digests, read names
   and usage counters to the container. A final empty read list represents the
   validated proposal. Rebuild typed responses and compare every actual candidate
   request, including prior tool results and remaining token budget, before
   releasing its response. Require exact consumption. The model requests an
   inspection by selecting an issued action. Avrae owns legality, whether a roll
   is required and the outcome after synthetic player confirmation.
4. **Report** rechecks identity and creates a single check on the exact head using
   only validated counts, names, stage flags and fixed descriptions. Only this
   main-only job receives `checks: write`. No comments or issue writes.

## Tradeoffs and trust

A key inside a PR process would be readable by candidate code and dependencies.
Replaying a finite catalog avoids sharing a runner or exposing an arbitrary
prompt relay. A changed prompt or tool shape requires separate human review
of the complete payload, source rights and digest on main. Never automatically
refresh either from a PR. Replaying after inference can spend free quota before
a later divergence is detected. Network latency and expiration during a real
conversation are outside this test.

GitHub, protected main, pinned checkout, runner isolation and trusted dependencies
remain prerequisites. Review **all** workflows able to target main and enforce
the environment's branch policy independently. Workflow conditions alone cannot
protect a repository secret. A malicious candidate can fabricate its own test
results, but cannot select an outbound payload, read the key or write a check
through its container. The check provides advisory evidence of a synthetic replay.
It cannot attest to candidate integrity. A PR update can race an HTTP request.
Recheck before sending and publishing and bind evidence to the original SHA.
