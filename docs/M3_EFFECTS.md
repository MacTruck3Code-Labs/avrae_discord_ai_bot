# M3.6 · Conditions, concentration and death saves

In a provisioned headless encounter, use `/avrae-dm action:I end my turn.`
A turn can pause for Shield, Counterspell, an opportunity attack or a held action.
Use `/avrae-dm action:Check my reaction` in the same channel to reopen your private
controls or recover your own current receipt. A PC at zero HP still owns their turn.
The engine resolves mandatory saves and waits for the owner to end that turn.
No one spends a PC resource by scheduling an effect.

## Trusted encounter

Use the [patrol](M3_NPC.md) roster, linked PC sheets, complete ground grid, one
2014 or 2024 campaign and release, and `turns.reactions.version = reactions-v1`.
Select `profile = effects-v1` during trusted provisioning. The first active PC must
have positive HP because the opening start boundary has already passed.
Older profiles retain their zero-HP stop. There is no in-place conversion of
running encounters or new setup command.

[Turns](../ai_dm/initiative.py) accepts at most 32 reviewed events.
Each specifies a unique `event_id`, PC `character_id`, `round_num`, `boundary`
(start or end), and distinct priority within that boundary (0–100, lowest first).
A passive applies until its place in that order. Duplicate instances of the same
passive do not stack. A pulse fires once. Supply one record per scheduled occurrence.

| Event kind | Effect |
| --- | --- |
| `resist`, `immune`, `vulnerable` | Also specify `element` as fire, lightning, piercing or force. Immunity prevents damage. Otherwise halve and round down for resistance, then double for vulnerability. |
| `focus` | Add two to supported saves and Perception checks, including death saves and Constitution rolls. |
| `poisoned` | Disadvantage on attacks and the supported Perception check. |
| `incapacitated` | This synthetic condition blocks actions, reactions and movement. A simultaneous held action is invalid. |
| `fire`, `hazard` | Deal the approved fire amount. For a hazard, an able conscious PC avoids it on a DC 12 Perception check. |
| `heal`, `buffer` | Restore HP up to maximum or grant temporary HP only to an unbuffered recipient. Neither revives a dead PC. |

All four pulse kinds require an integer `amount` from 1 to 200. Existing markers
and extra Lance grants keep their timing. NPC targets in the detached damage graph
can use `immune_fire`, `immune_lightning`, `vulnerable_fire` or
`vulnerable_lightning` in `effects` alongside the existing `resist` list.
A successful blast save halves damage before defenses. The graph rejects simultaneous
NPC resistance and vulnerability to the same type because Avrae would round in a
different order. Unknown effects, ambiguous priorities, unsupported reaction phases
and inconsistent facts block resolution. Have the operator verify the pinned fixture
before another attempt. Never clear a hold or edit a pending journal to force progress.

## Resolution and recovery

1. The [adapter](../ai_dm/integrations/avrae.py) uses detached Avrae combatants,
   initiative effects, check and save helpers, resistances, HP, death saves and
   counters. Spark Lance spends its counter before the attack, including on a miss.
   Melee deals piercing damage, Arc Bolt force, and Spark Lance lightning.
2. [Damage](../ai_dm/effects.py) consumes temporary HP before ordinary HP.
   Each positive source tests a held Arc Bolt with a Constitution save against
   the greater of 10 and half the adjusted damage rounded down, capped at 30
   in the 2024 profile. Temporary absorption does not lower that DC.
   Failure removes the hold. Reaching zero removes any hold without a save.
   Expiry, loss and release never refund the original cost.
3. [Patrol resolution](../ai_dm/patrol.py) checks native expiry, resolves the
   outgoing boundary, then runs the scheduled NPCs. A human decision persists
   the outgoing effects with the existing [reaction checkpoint](M3_REACTIONS.md).
   The PC cursor stays put. Only after all decisions settle does the incoming
   turn reset reactions, expire holds, resolve start events and check for a death save.
4. At zero HP a living unstable PC rolls once. A natural 1 adds two failures.
   A natural 20 restores one HP. Otherwise a total of 10 succeeds. Three successes
   mark stability using Avrae's three-success sentinel and clear failures.
   Healing clears both tracks. Damage at zero breaks stability and adds one
   failure, two on a critical hit. Three failures or excess damage at least
   equal to maximum HP means death. No automatic resurrection or turn skipping.
5. The [transaction](../ai_dm/database/interrupts.py) commits linked sheets,
   effects, cursor, journal and public outbox together. Journal `changes` records
   source, applied amount, resulting balances and loss of concentration.
   Old checkpoints without changes keep their digest. Use only the latest cumulative
   checkpoint. A rollback can discard new draws, never a committed die or cost.
   [Offline refresh](M2_REFRESH.md) is blocked during decisions and holds.
   No new collection, index, migration, dependency, configuration or ADR change.

Only verified observable actions and outcomes such as falling or regaining
consciousness can reach the originating party channel. Raw inputs, exact stats,
rolls, conditions, expenditures and private outcomes stay out of that post.
Private policy suppresses the party post. The owner can retrieve private mechanics
at the current revision. A changed map can accompany a settled move only.
Expired controls require a fresh check.

When a private receipt exceeds 2,000 characters, the first ephemeral message
contains the summary and any controls. Additional ephemeral messages contain
the owner's roll history in order. Each page requires a fresh authorization and
revision check. A failed private send stops delivery before the party post.
Use `Check my reaction` again for the current revision. It reads committed results
without rolling or spending again. A later revision supersedes the old receipt.

A pause reveals only the need for a decision. Once settled, narration places
end effects before patrol actions, each hit's visible consequence immediately
after the hit, and incoming effects and recovery last. Long public posts split
between sentences, with the map and legend together on the last page. Each
additional page rechecks visibility. A partial public send leaves the delivery
uncertain for operator reconciliation. The bot cannot recall a page already
delivered and does not automatically repeat a partial post.

This is a closed synthetic rules profile. It omits arbitrary automation, general
spell concentration, optional replacements of temporary HP, damage to downed
targets by autonomous patrols, NPC death saves, resurrection, arbitrary simultaneous
choices and live Discord validation. The two standalone commands are unchanged.

## Evidence

| Requirement | Reproducible checks |
| --- | --- |
| T12 / G10 | [EffectsTests](../tests/unit/managed_effects_test.py#L47) checks detached automation with a 27-point blast, save then defenses (26, 0, 6), temporary absorption, timed defenses, native bonuses, attack disadvantage, counter consumption and immunity. |
| T19 / G10 | [Concentration and death](../tests/unit/managed_effects_test.py#L86) compares the two edition DCs, multiple sources, hold cleanup, ordered ticks and expiry, natural faces, stabilization, massive damage, healing, incapacitation and hidden outcomes. |
| T12 / T19 / G09 / G10 | [effects_checks](../tests/selfhost/persistence.py#L4865) drives registered slash and component callbacks. Campaigns 401 and 402 pause after an end tick, Shield and nested Counterspell. The cases verify expired views, cross-scope denial, pin drift, injected late duplicate-key rollback, a single concurrent winner, prior rolls and costs, private override, death rolls and owner handoff. Campaign 404 checks one counter across restart and vulnerability after Shield decline. |
| T36 / T37 / G09 | [Campaign 403](../tests/selfhost/persistence.py#L4956) blocks unsupported timing before the outgoing tick, previews a refresh, rejects stale and pending updates, resumes an opportunity decision after restart, checks the terminal map and confirms a fresh refresh preserving damage, depleted temporary HP and active focus. |
| T19 / G09 | [Registered delivery checks](../tests/selfhost/persistence.py#L5096) exercise both editions with 32 hazards, 65 recorded rolls, Shield, interrupted private delivery, expired controls, a changed visibility pin and retry after restart. The mixed case orders falls and recovery around a patrol move and attack while keeping the incoming owner's natural 20 private. |
| G09 / G10 | [DeliveryTests](../tests/unit/managed_effects_test.py#L252) checks 1,999, 2,000 and 2,001 characters, stale and partial public delivery, map placement and a hit before an incoming pulse. |

Run with Python 3.10 and the [disposable authenticated services](M1_PERSISTENCE.md#reproduction-and-evidence).
Use synthetic fixtures with mocked Discord and providers only.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```
