# M1.3 managed persistence

[M1.4](M1_AVRAE.md) extends this contract with one-time private association of an owned, staged PC through `/avrae-dm`.

[Issue #4](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/4) implements
the Mongo boundary of [ADR 0002](decisions/0002-authority-and-persistence.md) and the persisted grant
contract from [M1.2](M1_COMMANDS.md). Headless only. No Discord login, gameplay,
operator enrollment command, sheet import, adapter, content activation or message sender.

## Startup and field ownership

Use the [isolated self-host instructions](M1_SELFHOST.md). No new credentials or services.
Before readiness, the existing Motor client (retryWrites disabled) verifies the writable
authenticated avrae-rs primary. [Migration v1](../ai_dm/database/schema.py) creates the
managed collections with compound indexes and records the schema version and
transaction health together using snapshot reads and majority writes. Repeated runs reuse
the same indexes. Unknown schema versions, duplicate rows, incompatible indexes or
transaction failures block startup. Preserve the database and investigate the conflict.
Rerun initialization after correction. Do not drop indexes, rewrite history or fall back
to standalone writes. Stop for human ADR review if the transaction approach fails.

The [typed records](../ai_dm/database/models.py) use exact guild, channel and campaign scope.
Trusted bootstrap may provision a campaign and its PCs in one insert-only transaction.
[M4.1](M4_SETUP.md#persistence-and-recovery) also supports reserving a channel and its
operator roles for private campaign creation with a separate setup audit. Normal startup
provisions none. No authority comes from text, Discord admin
status, Redis, an active global PC or an unverified user ID.

| Collection | Sole responsibility in this slice |
| --- | --- |
| dm_campaigns | One channel binding per campaign within a guild, one campaign per guild/channel. Explicit host and delegated operators, required 2014 or 2024 edition and immutable release ID, campaign revision and pending phase pointer. |
| dm_character_state | One character per owner per scope, unique scoped PC ID, owner and current HP. Only this minimal synthetic PC state is implemented. |
| dm_action_journal | Append-only checkpoint history including actor, PC, pin, before/after revisions, interaction, action, phase, predecessor, resulting HP, recorded rolls and costs. Historical values never supply another mutable balance. |
| dm_outbox | One reference per scoped action/phase. [M2.6](M2_NARRATION.md) tracks private mechanics and optional party delivery separately. No text, token, attachment or provider response. |

Managed command dispatch, service and setup callbacks resolve current bindings using a
consistent snapshot. These paths receive only the read authority. Absent, malformed,
unavailable or stale grants deny access. Setup privileges alone confer no PC control.
Redis remains a readiness dependency and holds no authoritative campaign or delivery state.

Future detached character snapshots own slots, stats, coins, counters and death saves in
the PC record. Combat owns NPC HP, effects and initiative and must reference the same PC.
Inventory owns items and charges, world owns geometry and discoveries, engine owns action
economy and reaction decisions. These fields and services remain unimplemented. Never
write native character/combat collections or auto-sync a sheet for managed play.

## Commit, deduplication and recovery

1. A trusted service reads the scoped state and prepares a validated checkpoint outside
   the transaction. Retain the same server-issued interaction, action and phase IDs on
   retries. The [store](../ai_dm/database/store.py) accepts prepared facts only. It does
   no dice generation, model calls, Discord I/O, Redis work or human waiting.
2. Commit rechecks the actor's PC, scope, edition, release and expected revision. A
   compare-and-set advances the campaign revision once. The PC update, pending pointer,
   journal entry and outbox insert commit together. Unique scoped indexes enforce one
   initial entry per action, one entry per action/phase, interaction and committed revision.
   A continuation needs the exact current waiting predecessor, actor, PC and pin, and a
   fresh interaction and phase. Other actions cannot overtake a pending checkpoint.
3. On conflict, timeout, lost acknowledgement or restart, read the same scope and use
   `recorded(actor, scope, phase)` to check the original IDs. Reuse the committed result.
   Do not reroll, repay, blindly retry a transaction or assign a replacement action ID.
   If the outcome remains uncertain, pause and reconcile. A known aborted attempt needs
   fresh authorization and revision validation. An existing waiting phase remains paused
   until an authorized continuation. Nested reactions and timeout policy belong to M3.
4. Inspect `outstanding` for that actor and scope. Only a successful `queued` to `sending`
   claim allows a sender to attempt that destination outside the transaction.
   Record confirmed success as `delivered`. Treat interrupted `sending` and ambiguous
   `uncertain` records as requiring reconciliation against independent delivery evidence.
   Neither state can be claimed again. No automatic resend, public fallback or exactly-once
   delivery guarantee. Manual resolution tooling, backups and full restore tests remain open.

## Reproduction and evidence

Run the [offline checks](../tests/unit/managed_persistence_test.py) with Python 3.10 and the
project dependencies. The [native smoke](../tests/selfhost/native_smoke.py) starts disposable
authenticated loopback services and runs the same [integration assertions](../tests/selfhost/persistence.py)
before and after restarting the headless process. Use verified MongoDB 7.0 and Redis 7.4 executables.

```sh
python -m unittest tests.unit.managed_commands_test tests.unit.managed_persistence_test
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

The [PR smoke](../.github/workflows/m1-selfhost.yml) uses the isolated Compose stack.
The persistence assertions insert synthetic records and intentionally force a duplicate
key. Only run them on a fresh disposable test database. They never belong in startup.

| Evidence | Coverage |
| --- | --- |
| T04, G09 | before_restart checks pinned scope, forged ownership, same player in independent campaigns, failed final insert rollback, competing writers, duplicate action/phase/interaction. |
| T06, O03 | verify checks stable indexes and schema on both boots. MigrationTests rejects the wrong replica set and unsupported schema. |
| G09, O01, O02 | after_restart checks the same linked PC, waiting phase, roll and cost, single continuation, queued, interrupted and completed deliveries. |

Local development passed the offline tests and both native stages on MongoDB 7.0.50 and
Redis 7.4.12 using generated credentials and synthetic data. The local Docker build and
Compose initialization ran out of disk space. See the PR for the separate hosted Compose
result. This evidence covers persistence only. Live Discord, model, import, backup,
high availability, nested interrupts and production deployment remain unverified.
