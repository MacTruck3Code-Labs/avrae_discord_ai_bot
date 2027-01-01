# M3.2 · Ground movement and targeting (#13)

[M3.4](M3_READY.md) extends this baseline with opt-in sparring, Ready and opportunity attacks in both editions.

In a provisioned headless encounter, use `/avrae-dm action:I move 15 feet northeast.`
or `/avrae-dm action:Walk 5 feet north, then 10 feet west.` Choose one
to twelve legs in five-foot increments, using feet or ft and the eight compass
directions. Use the exact verb `move` or `walk`, optionally preceded by
`I`, followed by a space and the complete route. Separate legs with `then`
or `, then`. A final period is optional. Questions, negations, malformed
verbs and compound actions cannot reserve or spend movement. For example,
`Move? 5 feet north` and `move/attack 5 feet north` are rejected. Use a
fresh action for an attack or spell. Claims about cover or target distances
cannot set game facts. Players still have one command and operators have only the
private `/avrae-setup`. Setup does not yet author encounters.

## The overturned desk

[desk_encounter](../tests/selfhost/persistence.py) is an original synthetic
2014 encounter. Two campaigns start with the same player, PC, ordinary
Spark Lance attack, one action, one charge and 20 feet of movement.
The goblin occupies (6, 6). An overturned desk occupies (5, 6).
The controlled attack roll is 11 plus 4 in each campaign.

| Origin | Distance to goblin | Obstacle on shot | Effective AC | Result of 15 | Movement left |
| --- | --- | --- | --- | --- | --- |
| Front (2, 6) | 20 ft | Desk, half cover | 16 | Miss | 20 ft |
| Flank (5, 3) | 15 ft | None | 14 | Hit for 7 | 5 ft |

The flank route enters (3, 5), (4, 4) and (5, 3). A restart separates
movement from the attack. Each shot spends that campaign's one action and
charge. The NPC's stored AC stays 14. These values are test evidence.
The party sees only the movement and the observable hit or miss. The actor
gets their own rolls and costs privately. Neither message exposes NPC stats.

## World state and rules

[Grid](../ai_dm/spatial.py) is the authoritative world component embedded
in the existing scoped encounter document. Its identity comes from the
encounter, manifest, linked initiative seats and campaign revision.
The trusted fixture supplies a complete `ground-v1` grid, up to 64 by 64
cells, zero-based (x, y) increasing east and south. Each linked PC and each
NPC occupies one distinct cell. Up to 256 terrain cells override open ground.
A hostile NPC also requires a reach and reaction availability record.
Missing positions, incomplete terrain or unknown threats require private
clarification before movement, rolling or spending. Malformed or contradictory
records fail closed. Only the trusted encounter can supply corrected facts.

[Combat preflight](../ai_dm/combat.py) requires a 2014 initiative encounter
for grid play. Set legacy subject distances, NPC offsets, clear-path and
area-complete flags to null in every view. A grid cannot coexist with
those scalar sources. Existing fixed M2 and M3.1 fixtures keep their
pinned single-aim behavior and cannot move. There is no guessed conversion,
schema migration, new index, external service or change to ADRs 0001–0004.

* Distance and range use five times the larger absolute coordinate difference.
  Every cardinal or diagonal step costs five feet, or ten into rough ground.
  Reject the whole path on insufficient movement, out-of-bounds steps,
  occupied cells (including allies), or crossing an impassable corner.
  Returning to the starting cell still costs movement.
* The bounded grid uses a conservative center-to-center ray. Count every
  touched intervening cell, including both sides of exact corner contacts.
  Endpoints do not grant intervening cover. Apply only the strongest cover.
  This is a documented grid approximation for the synthetic release.
* The ordinary ranged Spark Lance uses the selected definition's maximum
  distance (60 feet here). The direct aim must be known, eligible, visible,
  within range and free of total cover. Unseen attacks and close-range
  disadvantage are unsupported and blocked. The detached Avrae target gets
  any temporary AC adjustment. The journal keeps the line and base stats.
* For Fireball, the target marks the origin after the same direct-aim checks
  (150 feet here). Include every NPC in the 20-foot footprint reachable
  from the origin, including undisclosed NPCs. The pinned `fireball-v1`
  spreading exception uses connected cells inside the radius, wraps around
  corners, cannot cross sealed barriers and grants no cover bonus there.
  A separate synthetic, explicitly approved house definition
  `straight-burst-v1` exercises ordinary Dexterity saves. It measures cover
  from the burst origin, excludes total cover and adds +2 or +5 on detached
  saves. Neither effect changes the NPC's stored modifier.
* Every linked view must identify the same unique blast aim. An unknown
  position or ambiguous match prompts clarification. Any linked PC at
  20 feet or closer blocks the entire spell even behind a barrier or if
  hidden. PC damage is unsupported. Do not omit an unsupported target.
* [Board.route](../ai_dm/spatial.py) emits an internal opportunity event
  for a living, reaction-capable hostile that sees and can reach the mover
  immediately before a step from within reach to outside it. The event
  records the reactor, mover, both cells and cost before that step. Zero
  reach means no melee option. The entire request stops before any write
  to gameplay state or spending if a trigger exists. A movement submission
  remains reserved. There is no automatic reaction, decline, skip or retry.

| Cell | Entry | Sight | Intervening cover |
| --- | --- | --- | --- |
| Open or rough | Yes | Clear | None |
| Smoke | Yes | Blocked, including endpoints | None |
| Creature | No | Clear | Half (+2) |
| Low obstacle such as the desk | No | Clear | Half (+2) |
| High obstacle | No | Clear | Three-quarters (+5) |
| Glass barrier | No | Clear | Total |
| Wall | No | Blocked | Total |

## Delivery and recovery

[Store.play](../ai_dm/database/store.py) checks current scope, actor, owned
PC, pinned revision and exact request. Movement reservations bind normalized
legs in addition to the [initiative submission](M3_INITIATIVE.md#persistence-and-recovery).
The transaction matches prior initiative and grid, updates movement and
position together and records path, cost, journal and outbox under one
revision. Preserve all these collections together. Existing campaign
checkpoints block movement, turn changes and character refresh.

Never send the grid, path, roster or raw journal to a provider or player.
The grid contains DM-only facts. The [optional M3.2a map](M3_MAPS.md) uses a separate trusted
display policy and a filtered view. Party delivery requires shared visibility of the mover along the path,
or the acting PC and the same named aim in each view for a shot. Private
policy, unknown visibility, lost sight or late revocation suppress posting.
Spatial attacks and bursts carry their committed geometry. Movement receipts
carry the path, and new turn receipts also record whether the encounter used
a grid. A spatial receipt requires a complete current board for party delivery
even after restart. Losing the grid cannot convert it to a fixed encounter.
A genuine fixed encounter still uses the original visibility checks. A queued
private receipt can be recovered separately when a grid disappears.

Before sending, the service verifies the originating channel, current owner,
live outbox claim and journal receipt. For spatial results, a final MongoDB
snapshot reads the audience and campaign revision together. A newer committed
turn suppresses the earlier post even when all positions stay the same.
MongoDB and Discord cannot commit atomically. A revocation or turn change
after that final read can still overlap a send. Keep uncertain deliveries
for reconciliation and never widen their audience or retry mechanics.

After restart, inspect the scoped `combat:<interaction>/resolve` receipt
and outstanding deliveries. Only queued claims can send. Replaying the
same normalized request can recover delivery once. Changed requests and
rejected IDs cannot acquire another turn. Leave stale, interrupted or
uncertain sends for [reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery).

## Evidence

Use Python 3.10 and [disposable native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Slice | Reproducible evidence |
| --- | --- |
| T13 / G05 | [SpatialTests](../tests/unit/managed_spatial_test.py) checks grid bounds, sight, range, cover strength, diagonal costs, terrain, occupancy and unknown facts. [spatial_checks](../tests/selfhost/persistence.py) exercises the desk through registered callbacks with controlled rolls, mocked Discord and provider, rollback, exact path identity, duplicate and competing move/attack/end, separate campaigns, visibility loss and queued recovery. |
| T13 / G05 dispatch regressions | [spatial_dispatch_checks](../tests/selfhost/persistence.py) submits eleven invalid routes and a valid two-leg control. It removes the grid before dispatch or restart, checks private recovery and commits an end turn between the original claim check and the final read for movement, a shot and a burst. [SpatialTests](../tests/unit/managed_spatial_test.py) covers earlier movement and fixed attack receipts. |
| T15 detection only | [test_t15_pre_exit_only](../tests/unit/managed_spatial_test.py) checks the cell and cost before leaving reach, entering reach, remaining in reach, spent reactions, smoke and budget rejection. The native trigger case verifies no gameplay write. |
| G03 spatial portion | [Dexterity and spread cases](../tests/unit/managed_spatial_test.py) cover sealed areas, ordinary cover and the specific exception. [spatial_checks and shared_view_checks](../tests/selfhost/persistence.py) verify supported blast HP and slots, hidden NPC inclusion, excluded distant NPCs and linked-PC overlap with no rolls or costs. |
| T36 regression | [initiative_checks](../tests/selfhost/persistence.py) includes movement alongside attack, end and refresh denial across a peer's pending checkpoint and restart. |

Scope remains flat, single-cell, voluntary ground movement in closed synthetic
encounters. Occupied cells remain reserved even at zero HP. No climbing,
flight, squeezing, ally traversal, alternate diagonals, forced movement,
invisibility, general melee attacks, arbitrary aim points, 2024 rules,
live Discord, real provider, NPC turns or deployment.
T15 ready timing, expiry, reaction choices, nested resolution and G03
interruption handling remain open. Human review and merge are required.
