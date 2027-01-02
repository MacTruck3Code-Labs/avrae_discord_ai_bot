# ADR 0007 — Operator-selected chat API

**Proposed for human review.** Refs #66 and Refs #81. This decision would
allow a separately approved synthetic trial. It grants no access, budget,
network change, deployment or permission to run a trial.

## Context

The [orchestration decision](llm-orchestration.md) calls for iterative
access to authorized tools. An operator should be able to bring one
compatible endpoint without installing a model. Local hosting is on hold.
The [manual demonstration](../M5_DIRECT_TRIAL.md) pins an optional OpenRouter
route. No real API has been verified.

## Proposed decision

Bind the [existing provider](../M5_TOOL_PROVIDER.md) to one authenticated
HTTPS transport during headless startup. Require explicit synthetic mode
and exact operator-approved guild, channel and campaign combinations.
No Discord configuration, player keys, model discovery or automatic
fallback. The managed bot keeps the same two slash commands. Unconfigured
campaigns retain their local behavior. A failed exchange stops privately.

Keep credentials in the trusted runtime. Only the transport reads the
fixed protected file. Scope authorization precedes sending the player
action. The existing registry returns filtered owner-visible facts. The
model can propose an issued reference or select a read. Confirmation,
deterministic resolution, the journal and audience delivery stay with the
bot. No model prose is posted. No new service, dependency, data migration,
workflow or network access is needed for offline tests.

## Consequences

An approved endpoint would see synthetic action text and potentially
private synthetic character facts, clues and citations. Review processing
rights, retention, authentication, token limits, cost and upstream routing
before approval. Scope checks cannot certify that data is synthetic.
Use isolated, reviewed fixtures and mocked Discord only. Never connect
a production database. No licensed books or personal data.

The strict wire profile excludes providers without simultaneous function
tools and structured output, compatible usage counters or a direct public
IPv4 HTTPS endpoint. A vendor SDK or automatic routing would introduce
additional code and egress decisions. A local-only requirement would
exclude the operator's preferred hosted API trial. Keep the injectable
transport for independent offline tests and [disable by removing the
settings](../M5_CHAT_API.md#disablement-and-cleanup).

## Optional direct trial

Use one environment-gated manual job on a reviewed protected main revision.
The approved checkout and its self-host dependencies are trusted together.
The only process given the key file runs that revision in a disposable
container. It exercises the client itself with the real typed provider and
mocked Discord. Unlike a PR advisory, it never executes a candidate, hands
off a transcript or replays model responses. The registered engine owns
both the action confirmation and audience delivery.

The trial-specific transport validates key and route metadata, confines
provider extensions to a checked response projection, requests no returned
reasoning and accounts for raw wire sizes. Only this opt-in path extends the
wall-clock allowance to include metadata lookups and hosted inference.
New routing, costs, wire fields or a different model require another review.
The account owner must independently enforce no funding and no BYOK.

For review, the [direct trial](../M5_DIRECT_TRIAL.md) replaces its single
route with INTELLECT-4 on PrimeIntellect. Its advertised tool and structured
output support still requires verification. Keep zero price caps, no fallback
and separate approval for a live attempt. Only fixed failure labels may
augment the existing evidence, including HTTP 429 for a rate limit.
