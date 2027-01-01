# M4.4 imported automation in headless encounters

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

**M4.6 update.** [Private host review](M4_REVIEW.md) now connects extracted synthetic jobs to corrections and explicit approval through `/avrae-setup`. The milestone evidence below describes the earlier scope. Publication and activation remain separate.

[Refs #21](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/21).
Only the original M4.4 scenarios below use bootstrap approvals. Normal startup has none.
The [host library](M4_INGESTION.md) and [extraction CLI](M4_EXTRACTION.md) supply the separate M4.6 review path. Do not edit Mongo to activate a job. Use [separate publication and activation](M4_RELEASES.md).

## Play the synthetic examples

Use the registered `/avrae-dm` in the corresponding campaign channel.
The [test harness](../tests/selfhost/persistence.py#L4188) provides the party,
ground grid, initiative, preparation, opposition and separate inventory grant.
The four playable campaigns share a guild, player, PC IDs, item instance and interaction
numbers. Each starts independently.

| Example | What happens |
| --- | --- |
| `I cast Reed Flare at the goblin.` | In 701 the responder declines and the blast deals 24 damage to the goblin. In 702 Counterspell interrupts the casting and the caster retains the reserved slot. |
| `I use my Reed Rod on my sparring partner.` | In 703 Shield turns a hit into a miss. In 704 declining permits six lightning damage. Both uses spend the action, a charge and the separately specified Spark counter before the attack roll. |
| `Check my reaction` | The eligible owner gets a private decision and Decline. Others cannot operate those controls. Reopen here after restart or view expiry. The actor can read the current private result and resource costs. |
| `I end my turn.` | The Reed Goblin can move and attack autonomously. Its preplaced snare checks Perception at the next PC's start. After that PC ends their turn the spring marker restores the rod at the first PC's second turn start. |
| `I cast River Veil at the goblin.` | An unknown automation field leaves the candidate unsupported. The player gets a private refusal and spends nothing. |

Visible actions and outcomes go only to the originating party channel.
The single neutral waiting notice hides the responder. Party messages describe
the visible burst or bolt without revealing inventory or source names, HP,
rolls, decisions or costs. Private policy, uncertain sight and stale claims
suppress delivery. The service rechecks the scene and authority at claim and
before sending. A change after that final check cannot recall a message.
[Maps](M3_MAPS.md) accompany eligible settled movements.

## Approval boundary

The [fixture](../tests/selfhost/persistence.py#L3790) uses real intake checks
and the [M4.3 preparation function](../ai_dm/database/extraction.py) on labelled
synthetic Markdown and a synthetic job record. This fixture combines selected
typed candidates with independently authored, closed mechanical profiles.
Six fixed test digests stand in for the later approval and activation decisions.
No gameplay code opens a staged file, searches candidate records, interprets
descriptions, evaluates a script, runs an alias or asks a provider to supply facts.

[M4.5](M4_RULES.md) additionally checks a separate scoped catalog pin and tests
refusals in 705 and 706. The [package](../ai_dm/automation.py) binds the scoped host, original SHA-256,
source reference, job ID, complete job binding hash, parser version, candidate
IDs and page, line and section, edition, release, encounter and mechanics.
The candidate ID is rederived from the scoped original. The approval and
activation digests must match the canonical package. The trusted insert-only
bootstrap also pins the digest on the campaign. A digest checks consistency.
Only a trusted fixture supplies authority. The fixture exposes no signing, approval, grant or activation operation. Keep this fixture limited to synthetic
content. The job binding preserves the original declaration by hash. Live rights
reassessment, competing jobs and dependency closure belong at the later
review boundary.

## Playable profiles

Every profile requires an explicit 2014 or 2024 pin and a complete
[effects-v1 patrol](M3_EFFECTS.md). At most eight independent recipes per
package. Each has a clean candidate with page and line, a distinct name
of one to three ASCII words of at most 20 letters each and no dependency.
The name selects a lookup key only. Preparation or trained attack, linked
owner, ability to act, initiative, range, sight, cover, eligible target,
interrupt windows and costs are checked separately. A conflicting winning
rule blocks use. The adapter uses detached Avrae state with the same graphs
and checkpoints as the corresponding M3 actions.

| Candidate and required authored profile | Executable mechanics |
| --- | --- |
| Spell with level 3, 150 feet and a burst profile | Named, prepared local cast with components. Pre-cast Counterspell, 20-foot area, shared 8d6 fire, Intelligence-based DC, Dexterity save for half before defenses. The 2014 graph spreads and pays up front. The 2024 graph uses direct burst and cover, reserves the slot, and settles according to the [edition-specific reaction rules](M3_REACTIONS.md). No linked PC in the area. |
| Positive-charge item with a conduit profile | One equipped, owned gear instance with matching definition, version, slot, attunement policy and maximum charges. A required attunement must be active. One charge plus one independently named Avrae counter if specified. An explicit null counter means charge only. Proficient Dexterity attack within 60 feet against the approved sparring PC. On hit, offer Shield before d8 lightning damage, doubled dice on a critical. |
| Creature with HP, AC and a sentry profile | Construct a fresh patrol target using those stats, explicit Dexterity save, defenses, order and five-foot reach. The [patrol policy](M3_NPC.md) uses its own awareness and a proficient finesse attack. Optional authored start-boundary effects include an existing resistance, immunity or vulnerability with timed expiry, and an independent snare with a DC 12 Perception check to avoid fixed fire damage. The trap remains after the creature falls. |

[Inventory](../ai_dm/database/automation.py) owns charges. Only the matching
recorded marker at the specified PC's turn start can recharge that PC's owned
matching instances, including unequipped gear. The approved amount is capped at
capacity. At most 32 changed instances per event transaction. The separate
sheet counter never recharges from this event. Turn progression consumes the
marker even at full capacity. No wall clock, player recharge request or
restart changes a balance.

Other classes of records, unlabelled prose, descriptive Pack items, partial,
conflicting or unsupported candidates, arbitrary dice, nested imported spells,
nonmatching editions and unspecified mechanics remain reference only or are
rejected. No arbitrary targets, generic bestiary, new casting classes,
upcasting or new trigger types. Imported casts and item attacks require local
PCs. [Beyond refresh](M2_REFRESH.md) retains its existing playable allowlist.

## Recovery and storage

The existing transaction commits the campaign revision, scene, linked sheets,
inventory, reaction journal and eligible outbox together. No new service,
index, schema migration, dependency or environment variable. The optional
campaign digest, encounter package, journal package and before/after balances
are private. Older encounters without imports retain their previous checkpoint
digest. Include these records, all release evidence and protected originals in
the existing backup set.

After a restart follow [reaction recovery](M3_REACTIONS.md#persistence-and-recovery).
Use only the latest cumulative checkpoint. The root records proposed costs.
Top-level rolls, costs, changes, impacts and balances record what happened.
A pending attack rechecks the exact post-spend item and ownership. A pending
decision blocks turn advance and refresh. Investigate pin or ownership drift
privately. Never clear a pending pointer, replay the action under another ID
or manually refill a balance. Follow [outbox reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery)
for sending or uncertain rows. No exactly-once Discord guarantee.

## Evidence

Run with Python 3.10 and [disposable authenticated services](M1_PERSISTENCE.md#reproduction-and-evidence).
Discord and providers are mocked. The native harness runs both sides of the restart.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Acceptance | Evidence |
| --- | --- |
| T21 | [Detached simulations](../tests/unit/managed_automation_test.py) reject unsafe fields, conflicts, unsupported profiles, scope and edition drift, absent approval, stale events and rule overrides. Compare controlled saves, damage, costs, misses, critical hits and unchanged originals with the Avrae primitives. |
| T25, S07 | [Registered command scenarios](../tests/selfhost/persistence.py#L4188) verify spending, owner and equipment checks, depleted charges and counters, unchanged state on invalid actions, rollback after a draw, recorded replenishment, duplicate denial and imported creature behavior. |
| T14, T16, S07 | The same four campaigns pause across restart, reject foreign and stale responses, exercise Counterspell, Shield and declines, protect post-cost state and suppress a public result on late revocation. [Nested windows](M3_REACTIONS.md#evidence) remain covered separately. |
| T36, T37 regressions | A separate associated owner in 703 can refresh only after resolution. The imported inventory, other PC and combat history remain unchanged. The sentry step delivers an updated map. The [broader effects scenarios](M3_EFFECTS.md#evidence) also run on both boots. |

This evidence covers the headless fixture only. No live guild, provider,
real sourcebook, production data, release management, restore or deployment
was exercised.
