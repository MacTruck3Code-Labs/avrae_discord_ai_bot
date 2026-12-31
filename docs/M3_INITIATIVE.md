# M3.1 · Initiative and action economy (#12)

In a provisioned 2014 synthetic encounter, use `/avrae-dm action:I end my turn.`
to pass play to the next PC. The current player may leave actions unused.
No administrative permissions are needed. The only other managed command
remains the operator-only `/avrae-setup`. Neither command creates encounters.

## Supported actions

| Player text in `action` | Required timing and cost |
| --- | --- |
| I cast Fireball at the goblin. | Own turn, one action and a level 3 slot. Existing [spell gates](M2_COMBAT.md) still apply. |
| I attack the goblin with my Spark Lance. | Own turn, one action and one Spark charge, including on a miss. |
| I attack the goblin with my Spark Lance using my extra action. | Own turn, one matching synthetic grant and one charge. The ordinary action stays available if unused. |
| I give the signal. | Own turn, one bonus action in a drill. |
| I practice footwork. | Own turn, 10 feet of movement in a stationary drill. No change of position. |
| I brace on the signal. | Another PC's turn, one reaction after a visible drill signal on that turn. |
| I end my turn. | Own turn only. No automatic expenditure or implicit decline. |

The three drill phrases exercise budgets only for seats with `drills=True`.
Bracing is an optional, nonblocking synthetic response. It has no defensive
effect and cannot answer a pending reaction. The player must explicitly choose
an extra action or reaction. A provider proposal alone never executes one.

[Delivery](M2_NARRATION.md) uses the originating campaign channel for verified
visible events by default. The party learns that a party member ended a turn,
without learning the roster, initiative, round, next actor or expired effects.
The actor gets the round or mechanical costs privately. Private policy, hidden
actors and uncertain visibility suppress public delivery. No public fallback
on failures. No player text, denial, grant ID, hidden target or cost in narration.

A public attack or spell requires every linked view to identify the same
visible target instance unambiguously. The engine checks before creating
the party result and checks again at claim and immediately before sending.
A peer losing visibility suppresses the party post while preserving the
actor's private mechanics. A later visibility grant cannot publish a result
that was private when committed.

For Fireball, every linked PC needs a known distance to the same aim point.
A missing or ambiguous match or unknown distance blocks the cast. At 20 feet
or closer, any PC would require unsupported PC damage, so the engine stops
before rolling or spending. For fixed M3.1 fixtures these checks use the existing distances. [M3.2 grid encounters](M3_SPATIAL.md) derive distances from positions.
They do not infer a movement path or new positions.

## Provisioning and timing

The trusted [fixture](../tests/selfhost/persistence.py) in `initiative_encounter`
shows the complete input to `Store.provision`. Each seat binds one unique PC
and owner to an approved initiative total, speed in feet and visibility.
The primary view and `others` provide individual prerequisites and known targets
under the same scoped manifest. All views set `turn="initiative"` and
`action_available=False`. The engine derives timing from the shared
[Turns](../ai_dm/initiative.py) record. Old M2 fixtures without initiative keep
their single-action behavior. A missing cursor on an initiative view fails closed.

* Start at round 1, index 0 in descending initiative. The host supplies the
  resolved order of ties. No reroll or reordering on sheet refresh.
* A campaign checkpoint blocks actions, turn changes and refresh, including
  when another PC owns it. A missing or nonempty scene interrupt list in
  any view also blocks. Unsupported turn effects and required death saves
  cannot be skipped by advancing.
* Stage outgoing end events, advance the detached Avrae combat once and
  check expirations against incoming start events. Each boundary uses ascending
  approved priority. Reject ambiguous priorities, stale events and mismatched
  Avrae results. Only inert markers and single-use Spark Lance grants are
  supported. A grant applies on its holder's specified round and turn only.
  Use the lowest priority number first. Unused grants expire at that turn's end.
* The incoming PC gets one action, one bonus action, their full speed and
  their reaction back. All other spent reactions persist across the round
  boundary until their own turns start. The last seat wraps to the first.
  A turn change never restores HP, slots or counters.

The [adapter](../ai_dm/integrations/avrae.py) reconstructs the supported
`Combat` cursor, linked `PlayerCombatant` objects and `InitiativeEffect`
expiries using the pinned [Avrae implementation](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/cogs5e/initiative/combat.py#L441-L469).
Only campaign-local sheets are used. The adapter never calls native loaders
for PCs, global active lookups, summary sends or upstream commits.

## Persistence and recovery

[Store.play](../ai_dm/database/store.py) uses the existing v1 scoped combat
document, campaign revision, interaction uniqueness, journal and outbox.
An initiative write also matches the prior cursor and economy. One transaction commits
the action, costs, HP, effects, remaining budgets and each permitted delivery.
A conflict aborts that attempt. No external I/O or waiting inside the transaction.

The registered callback starts the ephemeral Discord acknowledgement
immediately and captures actor, route and interaction ID before yielding.
It rejects inconsistent channel or guild IDs. In the single managed process,
a per-channel lock orders initial combat authorization and reservation. The
lock is released before waiting for acknowledgement to finish. The first
authorized campaign revision pins turn and eligibility. The service checks
identity and revision again before execution. A delayed end, brace or attack
cannot acquire a later revision by waiting for another player.

For each authenticated combat submission, `Store.reserve_combat` inserts
a separate `dm_combat_submissions` record before gameplay. Its built-in
unique `_id` holds scope and interaction ID. Other fields hold the actor,
PC, revision and allowlisted action kind. No player text or Discord token
is stored. A fresh combat execution requires that binding in `Store.play`.
Rejected or interrupted attempts retain their reservation without changing
game state, journal or outbox. A fresh decision needs a fresh interaction.
Preserve this collection with campaign backups. There is no automatic expiry
or backfill for earlier denials. Only the existing journal allows delivery
recovery, including for older committed interactions.

After restart, inspect `recorded` for `combat:<interaction>/resolve` and
`outstanding` for the owned PC. Replay the same interaction and intent for
queued delivery only. Reconcile sending or uncertain claims using the
[M1 procedure](M1_PERSISTENCE.md#commit-deduplication-and-recovery).
Never use a new interaction to recover an ambiguous commit. [Character
refresh](M2_REFRESH.md) requires a new review after a revision change and
leaves the initiative order, spent economy and timed events intact.

## Evidence

Use the [native disposable prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence)
with Python 3.10 and synthetic fixtures.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Acceptance slice | Reproducible checks |
| --- | --- |
| T13 / G05 economy | [InitiativeTests](../tests/unit/managed_initiative_test.py) checks three tied PCs, all four budgets, off-turn spending, wrong actors, missing authority, expiry, malformed state, explicit grants and one-PC wrap. |
| T19 / G10 turns and effect timing | [InitiativeTests](../tests/unit/managed_initiative_test.py) checks Avrae advancement, ordered start and end expiry, round wrap, rejected zero HP and disabled native lookup. [initiative_checks](../tests/selfhost/persistence.py) verifies recorded expiry order, spent charges and slots across turns. |
| Submission and replay | [submission_checks](../tests/selfhost/persistence.py) delays acknowledgement across a signal and a turn change, checks channel and identity mismatch, and replays denied IDs before and after restart. [ManagedCommandsTests](../tests/unit/managed_commands_test.py) checks that acknowledgement starts during a stalled lookup and while a second submission is waiting. |
| Shared visibility and blast safety | [shared_view_checks](../tests/selfhost/persistence.py) covers hidden, unknown and different peer targets, revocation during narration and after claim, private result delivery, zero draws and unchanged state for unsupported PC overlap, and a legal cast at 21 feet. |
| T36 and recovery | [initiative_checks](../tests/selfhost/persistence.py) invokes registered callbacks with mocked Discord and provider, deterministic dice, authenticated replica set and Redis, and a process restart. Covers three channels for one player, a peer's pending checkpoint across restart, subsequent confirmed refresh and cast, hidden actors, failed delivery, rollback, racing attack and turn change, duplicate and concurrent ends. |

This slice covers 1–16 linked PCs and up to 32 timed events. NPC targets
remain passive. M3.1 alone has no 2024 execution, spatial model or movement triggers (#13),
decision prompts or nested responses (#14), ready or opportunity attacks
(#15), autonomous turns (#16), concentration or death-save resolution.
T13/G05 and T19/G10 remain partial until those integrations are tested.
The native checks exercise headless processes. Live Discord, external
providers and deployment are outside this evidence. ADRs 0001–0004 are unchanged.
