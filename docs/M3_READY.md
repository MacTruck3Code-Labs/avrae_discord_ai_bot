# M3.4 · Ready and opportunity attacks (#15)

This headless slice adds an opt-in sparring encounter to the
[reaction coordinator](M3_REACTIONS.md). It uses the existing managed commands,
initiative, private controls, map allowlist and transaction journal. No setup
command provisions it. [arena](../tests/selfhost/persistence.py) is the trusted
synthetic example for each edition.

## Player flow

Use one action at a time in the originating campaign channel.

| Example | Result |
| --- | --- |
| `/avrae-dm action:I ready a melee attack when my sparring partner takes a step.` | Spend the action now. After a visible step, a legal melee attack can be released for a reaction. |
| `/avrae-dm action:I ready Arc Bolt when my sparring partner takes a step.` | Cast now using the action and a level 1 slot. Hold the spell with concentration. A legal release spends only the reaction. |
| `/avrae-dm action:I disengage.` | Spend the action to prevent movement-based opportunity attacks for this turn. A readied action can still trigger. |
| `/avrae-dm action:I move 15 feet south.` | Validate the full route, then resolve each boundary in order. |
| `/avrae-dm action:Check my reaction` | Open current private controls or recover your own mechanics at the current revision. Check again after a nested decision. |

**Opportunity** makes one attack. **Release** uses the held effect.
**Decline** passes just this trigger. A later step can qualify again.
Using a reaction prevents another until the start of that PC's next turn.
Holding an action does not reserve the reaction. The hold expires as that
next turn starts, before another step can trigger it. Neither declining nor
expiry refunds a cost. There is no automatic PC choice.

An observable opening can post a neutral wait. Only the eligible PC sees the
choice. On settlement the original channel gets a verified movement or
stance and visible hit or miss by default. Private policy or insufficient
visibility suppresses disclosure. Rolls, HP, resources, raw inputs, private
inventory and hidden identities never go to the party. A [party map](M3_MAPS.md)
can accompany a terminal movement only if the filtered endpoint changed.
An intermediate checkpoint cannot publish a map, including on a private
map request. The service checks the snapshot again after rendering.

## Trusted profile and phases

Use `turns.reactions.version = reactions-v1` with `profile = sparring-v1`,
one pinned campaign edition (2014 or 2024), matching release and manifests,
and a complete [ground grid](M3_SPATIAL.md). Supply `duelists` in initiative
order, one per PC, up to four. Each specifies `pc`, an explicit `opponent`
or null, weapon `reach` of 0, 5, 10 or 15 feet, `guard_entry`, `guard_disengage` and `exempt`.
The directed opponent must match that observer's sole eligible
`partner` subject for an attack. No automatic hostility among PCs. Zero
reach disables melee. The profile grants a proficient finesse weapon with
one d8 plus Dexterity damage. Arc Bolt is an original one-action spell
with an Intelligence spell attack, a 30-foot limit and one d8 damage.
Both double damage dice on a critical hit and use the grid's cover bonus.
This fixture does not implement general weapon or spell selection.

1. [Preflight](../ai_dm/tactics.py) checks active ownership, eligibility,
   whole-route costs, terrain and occupancy. Only voluntary walking is
   executable. Forced movement and teleport requests cannot become walks.
   A trusted `exempt` mover or active Disengage suppresses opportunity
   attacks on movement. The optional 2024-only synthetic `guard_disengage`
   rule offers an attack immediately after a visible opponent within five
   feet and in reach takes Disengage, even if they never move. An exempt
   opponent still cannot provoke it. An unresolved NPC opportunity blocks the whole route before
   spending. NPC choice policy is outside #15.
2. [Movement](../ai_dm/sparring.py) checks opponents in initiative order
   immediately **before** crossing from inside reach to outside it.
   The observer needs an available reaction, a visible mover, a clear
   line and a legal attack. Resolve the attack and any Shield or nested
   Counterspell at the old cell. If the mover drops, discard the remaining
   route and keep only previously entered cells and their cost.
3. After a surviving step, charge its actual terrain cost and move the
   piece. Only the explicit synthetic `guard_entry` exception can provoke
   on entering reach. Then test the held visible-step trigger against
   the new position, sight, action eligibility, range and reaction budget.
   No offer carries a player-supplied modifier. Repeat for the next step.
4. Ready casts require a prepared local `arc_bolt`, components and slot.
   Counterspell applies to the original casting, never to the release.
   The [edition rules](M3_REACTIONS.md#provisioning-and-timing) charge
   before the casting window in 2014 and on successful settlement in 2024.
   An interrupted 2024 cast preserves its slot. The profile tracks
   slot use for the current turn, also across separate movement requests.
   Damage from a supported attack requires a Constitution save to maintain
   concentration, DC 10 or half the damage rounded down, whichever is higher.
   Failure or reaching zero HP removes the hold. Other ongoing effects,
   replacing concentration, death saves, unmodeled conditions, arbitrary
   trigger prose and additional special attacks are unsupported.

## Recovery and compatibility

No new collection, index, service, environment variable or migration.
Earlier rows without the profile retain their previous behavior and
checkpoint digest. Preserve the existing [backup set](M3_REACTIONS.md#persistence-and-recovery).
The scoped combat row keeps the hold, originating action, trigger, effect,
costs, rules, concentration and next-start round. The reaction journal keeps
the original validated path, completed step count, cost so far, strike lines,
roll indexes, outcomes and active stack. Read the latest cumulative phase.
Never sum checkpoints, rerun an attack or resubmit the remaining path.
The campaign, sheets, grid, budget, phase and delivery commit atomically.
Character refresh is blocked while a hold or decision is outstanding.

Default pause is indefinite. A two-minute view timeout only expires the
controls. After restart or failed delivery, use **Check my reaction** in
the same channel. The [existing skip and timeout policy](M3_REACTIONS.md#at-the-table)
still applies. A changed owner, policy, sheet, board or observer view
invalidates continuation. Reconcile privately with the original checkpoint
and pinned facts. Do not clear the pending pointer or force a decline.
Reconcile uncertain Discord delivery separately. No exactly-once external
send guarantee, live Discord, paid provider, production deployment or ADR
change is part of this slice.

## Evidence

Use the [authenticated native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence)
and Python 3.10. Discord and providers are mocked.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Slice | Reproduction |
| --- | --- |
| T15 / G07 | [SparringTests](../tests/unit/managed_sparring_test.py) checks both pins, exit timing, rough ground, interruption at zero HP, entry and post-Disengage exceptions, exemptions, sight, reach, repeated triggers, Counterspell, concentration loss, start expiry, Shield and one budget. |
| T17 / G09 | [sparring_checks](../tests/selfhost/persistence.py) invokes registered slash and scheduled component callbacks across five campaigns with overlapping users and IDs. It tests default pause, expired views, forged and cross-channel clicks, fresh controls after process restart, concurrent responses, stale and duplicate inputs, rollback and nested rolls. [M3.3](M3_REACTIONS.md#evidence) retains explicit skip and configured timeout coverage. |
| T36 / T37 | The same native scenarios reject stale refresh and allow fresh confirmation after settlement. They verify no pending map, terminal party-safe PNG coordinates, private override and revocation after map projection. [Existing map regressions](M3_MAPS.md#t37-evidence) check hidden-only changes. |
