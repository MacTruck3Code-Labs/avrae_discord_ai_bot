# M1.2 managed Discord command boundary

[M1.4](M1_AVRAE.md) extends this contract with one-time private association of an owned, staged PC through `/avrae-dm`.

## Current contract (M2.3a, #43)

After M1, the owner replaced the shared command hierarchy on 2026-12-31.
Evidence for #3 and checks through M2.3 used the former names
`/avrae-ai dm` and `/avrae-ai setup` (historical only). Current
instructions and reruns of T03, G01 and S01 use exactly two standalone
guild slash commands without aliases or subcommands.

- `/avrae-dm action:<natural-language text>` requires a string and allows authorized non-admin players.
- `/avrae-setup` opens a private operator menu with optional instruction and attachment inputs.

The authority contract resolves current grants using the Discord interaction's
guild, channel and actor IDs, never command text, native active-character
fallback or global Discord admin permissions. DM requires an actor-owned
character; setup requires a server-owned operator grant. The grant binds the
campaign and revision, and the service re-resolves it before returning a
response. A private setup menu offers a read-only status callback; it is bound
to the actor, scope and grant revision, reauthorized before use, single-use
and expires after 120 seconds. No state is changed by this menu. Supplied
instructions or attachments are not read, echoed or used before ingestion work.

The default backend denies every request. [M1.3](M1_PERSISTENCE.md) binds the
Mongo authority only after successful headless migration. A current persisted role or
owned PC is required for the corresponding command. Synthetic grants in tests are not production enrollment.
No model, mechanics, persisted campaign, operator enrollment, or sourcebook
ingestion is implemented in M1.2.

Self-host mode does not load legacy cogs or the legacy prefix help command.
Its message and legacy interaction handlers return before alias, inline,
button, DM cache, telemetry or logging paths. Existing upstream compatibility
mode remains separate (no managed authority or campaign access); do not use
it with an eventual managed-state database. Headless bootstrap asserts the
actual registered surface before serving readiness. Private responses use
ephemeral Discord response/followup only; a failed send is not retried publicly.
[M2.6](M2_NARRATION.md) independently posts observable actions and consequences
to the originating campaign channel by default while keeping mechanics ephemeral.
No live Discord login is performed or authorized: the image still starts the
headless M1.1 readiness entrypoint. Managed gameplay remains gated.

## Verification

`python -m unittest tests.unit.managed_commands_test -v` runs real disnake
registration and synthetic interaction tests, covering expected player/operator
grants, denied guild/channel/character ownership, missing binding, changed
campaign, revoked or replayed setup callback, and private send failure. The
existing upstream regression suite remains unchanged. The existing self-host CI
smoke checks registration at headless boot. The persistence suite invokes both
registered commands with synthetic interactions and checks a stale operator
button after a campaign revision. Actual Discord gateway tests remain gated.
