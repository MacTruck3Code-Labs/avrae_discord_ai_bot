# M3.5 · Autonomous NPC turns and reactions

In a provisioned headless patrol, use `/avrae-dm action:I end my turn.`
The scheduled NPCs act in order. A visible goblin can move, strike or
withdraw. Leaving its reach on your own turn can provoke an attack.
Use `/avrae-dm action:Check my reaction` in the same channel for your
current private choices and receipt. A reaction can interrupt the NPC
before movement, after a step or after a hit. Play pauses at the first
player choice. No new commands or setup controls are required.

## Trusted encounter

The [patrol fixture](../tests/selfhost/persistence.py) opts into
`turns.reactions.profile = patrol-v1` under `reactions-v1`. Use the
[complete ground grid](M3_SPATIAL.md), [sparring rules](M3_READY.md)
and a single 2014 or 2024 campaign and manifest pin. These are synthetic
encounter rules for both pins. Existing profiles retain their behavior.

* The [initiative profile](../ai_dm/initiative.py) has up to four linked
  PCs and one to four NPC orders. Each encounter target has exactly one
  order. IDs must be disjoint from the PC roster. Each order names its
  NPC, the PC it follows (`after`), its sole PC opponent, individual
  awareness, goal, tactic and speed of 0, 5 or 10 feet. Ties use list order.
  NPC HP and AC remain in encounter targets. Positions and NPC reaction
  availability remain on the grid. NPCs have no Discord grant or PC sheet.
* The [policy](../ai_dm/npc.py) needs a living, eligible NPC, its own
  affirmative awareness of the opponent, a visible living opponent and
  a direct line. It never borrows a PC view or another NPC's knowledge.
  The local chooser sees only goal, tactic, its own wound flag and
  candidate names. The engine binds the opponent, weapon, line and path,
  and recomputes the plan before execution. Missing options, exceptions,
  malformed output and unoffered choices yield a pass without retries.
  There is no remote or in-transaction model call.
* A guard stays in place. A pressing NPC attacks if in reach or takes
  one straight step toward its opponent and reassesses. A withdrawing NPC
  tries one step away. A cautious NPC at five HP or less passes unless
  withdrawing. The synthetic patrol knows the ground layout and terrain
  costs. Its planning grid includes only itself and its observed opponent.
  Other pieces cannot change proposed steps, cover or triggers in that view.
  After selection the engine validates movement on the complete grid before
  opening an exit window. Only an otherwise valid, affordable step into an
  occupied cell ends that NPC's attempt as a pass. The coordinator continues
  to the next activation or PC handoff. The NPC stays put, spends no movement
  and gets no retry or alternate attack. There is no movement trigger, map
  change or public collision notice for that step. Prior effects and player
  decisions settle once, and any earlier visible movement still updates the
  final map. Missing geometry, invalid plans and failed revalidation still
  block resolution. Player movement into an occupied cell remains illegal.
* One five-foot step costs five feet on open ground or ten on rough
  ground. Each activation allows at most one action attack. The grid
  threat grants reach and one reaction, refreshed at the NPC's start.
  Zero reach disables melee. A voluntary PC exit checks PC responders in
  seat order, then aware NPCs in order before displacement. Disengage and
  exemptions still apply. NPCs are allies to one another. PCs need an
  explicit duelist opponent and a unique visible, eligible goblin subject
  to attack that NPC on an exit, guard entry or readied step.
* Each PC assigned an NPC opponent must have an unambiguous matching
  subject with explicit visibility. True permits the normal reach, sight
  and eligibility checks. False rules out that sight-based reaction.
  Unknown, absent or ambiguous facts block the action before a roll or
  wait. The roster check includes later responders and repeats on
  continuation and dispatch. Restore the pinned facts before requesting
  fresh controls. Rejected interaction IDs remain reserved against replay.
* [PatrolEngine](../ai_dm/patrol.py) uses the [sparring
  coordinator](../ai_dm/sparring.py) and [detached Avrae
  adapter](../ai_dm/integrations/avrae.py). NPCs use proficiency +2,
  Dexterity 14, a finesse d8 weapon, ordinary cover, natural rolls and
  critical damage. Shield, nested Counterspell, held spells, concentration
  and slot timing follow the [pinned reaction profile](M3_REACTIONS.md).
  A fallen mover loses the rest of its path. A PC at zero HP stops
  advancement for unsupported death handling. The PC cursor advances
  once through Avrae after the group settles. Passive end and next-start
  expirations are recorded at that handoff. There is no intervening PC
  action. Each NPC can make at most two turn choices. A continuation
  allows six nested frames and at most 700 window iterations, including
  up to 200 PC steps with three boundaries each.

## Delivery and recovery

Only the original campaign channel can receive verified visible actions,
hits and misses. The [renderer](../ai_dm/tactics.py) checks party visibility
of participants and movement before projection and again on dispatch.
A private override or uncertain visibility suppresses the combined post.
Rolls, costs, HP and decisions remain private to the corresponding player.
Unrelated players cannot retrieve those receipts. Only a settled change
to the [party projection](M3_MAPS.md) can attach an updated map.

The [transaction](../ai_dm/database/interrupts.py) pins the orders,
owners, sheets, rules, grid, costs, attacks, progress and stack with the
campaign revision. The reaction journal keeps cumulative checkpoints.
Resume the latest checkpoint using fresh controls after restart or view
expiry. Keep the default indefinite pause or the existing explicit
campaign timeout and audited skip rules. Do not resubmit a route, sum
checkpoints, reroll, or clear a pending pointer. Reconcile mismatches
against the original pinned state and uncertain sends separately.
[Refresh](M2_REFRESH.md) stays blocked during pending decisions and holds.

No new collection, migration, dependency, external provider, configuration
variable or ADR change. The existing backup set applies. This slice omits
general NPC spellcasting, arbitrary initiative insertion, pursuit beyond
one step per turn, adventure memory, death saves and production deployment.
Discord delivery can still be uncertain. No live guild validation.

## Evidence

| Requirement | Verification |
| --- | --- |
| T18 / G08 | [PatrolTests](../tests/unit/managed_patrol_test.py) exercises both editions, movement cost, stopped and unavailable actions, distinct NPC knowledge, illegal proposals, role and target changes, reaction reset, Ready, Shield, guard entry, handoff and rollover. |
| Scoped T30 | The same tests inspect the exact chooser input, hidden participants, per-player receipts and suppressed posts. Adventure-wide knowledge and discovery remain M5 work. |
| G08 / scoped T30 regressions | [patrol_observer_checks](../tests/selfhost/persistence.py#L4587) compares identical policy input and a conditional attack proposal across hidden placements in both editions. It verifies identical chooser input and public output across a pass and a blocked step, true, false and unknown sight on entry and exit, held releases and nested Shield recovery. Rejection checks compare campaign, combat, sheets, journal and outbox. |
| G08 / T18 / T37 collisions | [patrol_collision_checks](../tests/selfhost/persistence.py#L4731) uses both editions through restart. An exhausted PC can end a turn. A later occupied step preserves Shield, decline or configured timeout, a single attack and the verified terminal map. [Unit tests](../tests/unit/managed_patrol_test.py) check budget and stale-state failures and preserve the next NPC’s opportunity window. |
| T18 / G08 / T36 / T37 | [patrol_checks](../tests/selfhost/persistence.py) invokes registered slash and component callbacks with overlapping users and interaction IDs. Four campaigns cover an NPC attack, NPC opportunity attack, PC opportunity attack and readied release. Checks include expired and foreign controls, target drift, concurrent replay after restart, committed rolls, costs, HP, movement, private override, maps and offline refresh. |

Use Python 3.10 and the [authenticated native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).
Use disposable data only. Discord and providers are mocked.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```
