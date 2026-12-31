# M2.6 · Outcome narration and delivery (#11)

Players use the registered `/avrae-dm action:<natural-language text>` command.
`/avrae-setup` remains private and operator-only. The headless profile provisions
no campaigns and enables no model. The following examples require synthetic
fixtures and mocked Discord.

| Example | What the player sees |
| --- | --- |
| `How many arrows do I have?` | An ephemeral owned count, even in a public encounter. No roll, journal, outbox or game write. |
| `Search the bookshelf` | A deterministic ephemeral [exploration result](M2_EXPLORATION.md) with only earned owner clues. |
| `I cast Fireball at the goblin.` | By default the [private result](M2_COMBAT.md) includes the slot cost and shared damage roll. An explicitly public encounter announces only the cast. |
| `I attack the goblin with my Spark Lance.` | By default the player sees the outcome and charge cost privately. Public encounters announce only hit, critical hit or miss. |

## Disclosure and delivery

Trusted bootstrap can set `Encounter.public_result=True` for the two supported
[combat profiles](../ai_dm/combat.py). It authorizes the listed facts for everyone
who can read that channel. Keep the default off unless that audience is intended.
Player text, intent output and narration cannot choose the route. Missing flags
on existing encounters, combat entries and outbox rows default to private. This
is an additive v1 change with no new indexes, credentials or environment variables.

1. [Store.play](../ai_dm/database/store.py) commits the pinned journal, dice,
   costs, state and queued outbox in one transaction. The journal and outbox
   both pin the disclosure decision. A matching replay uses stored results.
2. After commit, [GameplayService](../ai_dm/gameplay.py) accepts a private
   summary or a closed public fact. Only a fresh public fact can reach the
   separately injected narrator. Its [versioned request](../ai_dm/prompts.py)
   contains one fixed fact string. No player text, IDs, sheet, target roster,
   saves, HP, clues, resources, DM context or game tools are supplied.
3. [Narration](../ai_dm/narration.py) allows a single two-second attempt with
   a 16-token request budget and a 128-byte JSON response limit. Only the
   exact narrative style object selects the other server-written sentence for
   that same fact. Plain style, missing provider, malformed or extra fields,
   timeout and failure all select the mechanical sentence. No model prose
   reaches Discord or the journal. Sensitive summaries bypass narration.
4. The service claims the outbox once and rechecks authority. A public claim
   also rechecks the current encounter, disclosure flag and definition.
5. [Discord transport](../ai_dm/commands.py) defers privately. Before a public
   send it checks the interaction and channel, then calls the
   [dispatch guard](../ai_dm/database/store.py). The guard reloads the current
   campaign and owned PC, exact `sending` claim and pinned journal entry.
   It reads the encounter last, outside that snapshot, so policy changes during
   reauthorization are visible. Only a matching public fact may reach the
   guild channel. There is no intervening asynchronous work before `channel.send`.
   Mentions are disabled. Private replies use only ephemeral delivery.

MongoDB and Discord cannot make this an atomic operation. Changes after the
last reads can race dispatch. Once the Discord send starts, revoking permission
cannot reliably cancel it or recall a message. An ambiguous delivery needs
independent evidence before reconciliation.

## Recovery

Inspect `recorded(actor, scope, phase)` and `outstanding(actor, scope)` using
the original actor, campaign and phase. Follow [M1 reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery).

- Only a queued result is eligible for delivery. Replaying the original
  authorized interaction with the same intent can claim it once. The replay
  skips narration and uses the committed mechanical result, including when
  it wins a race against the original narrator. A changed public policy
  blocks delivery. Keep the row for reconciliation.
- Revocation or a failed final check blocks the public send. The ephemeral
  receipt reports only unconfirmed delivery and contains no outcome.
  The service records `uncertain` if it can still update the claim.
- A successful send becomes `delivered`. A failed send becomes `uncertain`.
  A lost acknowledgement can leave `sending`. Never automatically resend
  any of these states or issue a new action ID to recover an old outcome.
  A private receipt failure does not reopen the public delivery.
- No interaction token or generated message is persisted. The harness
  reinvokes the callback with a synthetic interaction after process restart.
  Automatic recovery of expired Discord interactions, operator reconciliation
  tools and exactly-once external delivery remain unverified.

## Evidence

Use Python 3.10 with project and test dependencies and the
[disposable native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).
The native smoke starts a fresh authenticated loopback MongoDB replica set and
Redis, checks anonymous denial and restarts the headless bot. The
[PR smoke](../.github/workflows/m1-selfhost.yml) uses the same assertions in Compose.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| ID | Reproducible check |
| --- | --- |
| T11 | [NarrationTests](../tests/unit/managed_narration_test.py) exercises the four fixed facts, bounded timeout, invalid JSON, injection, disclosure defaults and forged routes. [narration_checks](../tests/selfhost/persistence.py) observes committed rolls, costs and queued delivery from separate reads during inference. |
| G01, G02 and scoped T31 | [Registration](../tests/unit/managed_commands_test.py) and [narration_checks](../tests/selfhost/persistence.py) exercise the registered callback, association, private arrow counts, public and private combat, and restart. Eleven channels reuse the guild, owner, PC and interaction IDs with different counts. Dice traps and full snapshots guard reads, including failed private sends. [exploration_checks](../tests/selfhost/persistence.py) covers private discoveries with the narrator installed. |
| Scoped T33 and O02 | [narration_checks](../tests/selfhost/persistence.py) injects a model error and false success, failed public and private sends, interrupted claim, lost acknowledgement, disclosure revocation and a concurrent duplicate. Before and after restart it verifies journal, outbox, resources and replay without new dice or model calls. |

The `after_claim` case changes `public_result` to false during the authority
lookup after claiming a Spark Lance miss. On the previous implementation
(`41f69de`), the registered callback attempted one public send. The regression
requires zero public sends, a status-only receipt and `uncertain` even after
opt-in is restored and the interaction is replayed across restart.
`dispatch_timeout` checks the same behavior when validation is unavailable.

ADRs 0001–0004 remain unchanged. This is a synthetic M2 slice with constrained
phrasing. It excludes live Discord and provider access, unrestricted generation,
M3 reactions and NPCs, imports, a full adventure, full T31/T33/O02, backup
restore, deployment and production readiness.
