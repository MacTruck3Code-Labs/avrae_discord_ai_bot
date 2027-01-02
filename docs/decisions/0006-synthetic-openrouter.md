# ADR 0006 — Optional external bookshelf check

**Proposed for human review.** Existing offline scripts exercise mechanics.
The separate local model gate requires a local runtime. An operator wants
an additional observation against one externally hosted free route.

Allow only the [standalone Mac test](../M5_OPENROUTER.md) to send the
existing synthetic requests, tool definitions and filtered history to
OpenRouter and Decart after explicit per-run consent. Both services may
observe or retain this data. Review their terms, account configuration,
processing rights and the exact revision before use. No license for
campaign content or permission to connect follows from this proposal.

Keep credentials local to the operator process and authentication header.
Require free pricing on the exact route, fail closed on uncertainty and
stop on transport faults. Trust the services for reported billing and
routing. No assertion of independent inference, model quality, local
acceptance or production suitability follows. No change to the bot,
provider contract, CI, dependencies or deployment. Revoke the temporary
key and discard the checkout to retire the test.
