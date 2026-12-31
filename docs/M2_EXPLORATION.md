# M2.4 · Headless exploration, checks and saves (#9)

An associated player in a provisioned synthetic scene can use
`/avrae-dm action:I carefully search the bookshelf.` or
`/avrae-dm action:Inspect the door`. A check of 14 against an authored DC
of 14 in the [fixture](../tests/selfhost/persistence.py) returns
`Investigation 14. Success. A blue seal.` privately. The same check against
DC 15 in another channel returns `Investigation 14. Failure.` No DC, source,
DM clue, other target or other PC data goes to Discord or the provider.
[M2.6](M2_NARRATION.md) separately shares the action and any verified
visible effect in the originating channel by default. A private discovery
alone never creates a public message.

The [local interpreter](../ai_dm/intent.py) accepts a small set of English
requests about a bookshelf or door. An unresolved reference or alternatives
prompt a target question. Resubmit the complete action. Unknown distance
or visibility prompts clarification. Only trusted state can establish these
facts. Missing rules or scene require confirmation. Conflicts, absent approvals,
invalid sheets, incapacitation, ineligible targets, range, timing, pending
phases and unknown or required interrupts prevent execution.

[Headless binding](../scripts/selfhost/bootstrap.py) enables execution with
no provider. An injected mock may suggest the same grounded intent. The
[service](../ai_dm/commands.py) also checks the complete phrase before
execution. An explicitly injected M2.2 planner keeps preview mode read-only.
There are no new command options or setup features.

## Authority and durability

* Trusted local provisioning accepts [scenes](../ai_dm/exploration.py) at
  campaign creation only. The additive v1 [index](../ai_dm/database/schema.py)
  binds each `dm_scenes` row to guild, channel, campaign, owner and character
  through its facts. Startup seeds none. Each PC has one static, filtered view
  with known subjects, synthetic distances, status, passive effects and clues.
  All views share a pinned manifest. Only the discovered IDs change.
* [Store.explore](../ai_dm/database/store.py) rechecks authority and reads the
  current linked character, campaign and scene in one snapshot transaction.
  [Preflight](../ai_dm/planning.py) applies [rule precedence](M2_RULES.md),
  edition and release, eligibility and geometry at this revision. A specific
  or general authored rule can select a check, save, automatic or impossible
  result. Discretion needs an eligible instance, recorded ruling and explicitly
  approved DC for a roll. IDs attest trusted fixture decisions only.
* The shared revision compare-and-set and unique journal and outbox inserts
  reserve the interaction before dice. The journal includes the subject,
  winning definition, DC and record ID when applicable, base sheet modifier
  and matching effects. The [detached adapter](../ai_dm/integrations/avrae.py)
  uses Avrae checks for Investigation or Perception and saves for six ability
  abbreviations. Synthetic passive bonuses and advantage or disadvantage
  use a temporary combatant with no native persistence. There is no actual
  combat, effect ticking or spending. Automatic and impossible actions draw
  no dice. A success earns only owner clues for this instance and winning
  definition. An already discovered instance needs no new roll.
* Both d20 faces when applicable, the total and earned IDs finalize the journal
  in the same transaction as the world discovery, revision and private outbox.
  A matching visible effect also queues a separate party delivery.
  An abort exposes no partial result. Never retry an uncertain commit with
  a different interaction ID. A distinct request after a failed check is a
  fresh attempt in this static fixture.
* After commit, only an exclusive queued-to-sending claim and current PC
  authorization allow a private summary. Replaying the same scoped interaction
  and target can recover a queued result without rolling. Inspect
  `recorded(actor, scope, Phase(action_id="explore:<interaction>", phase_id="resolve"))`
  and `outstanding` after interruption. Delivered, sending and uncertain rows
  cannot be claimed again. Follow [M1 reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery).
  There is no public fallback, background sender or exactly-once Discord guarantee.

## Evidence

Use Python 3.10 and the [authenticated disposable prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Coverage | Reproducible evidence |
| --- | --- |
| T10, G04 bookshelf slice | [ExplorationTests and CommandTests](../tests/unit/managed_exploration_test.py) cover no-roll outcomes, applicable rules, trusted bonuses, advantage cancellation, missing facts, invalid results, forbidden fields and revocation. [exploration_checks](../tests/selfhost/persistence.py) invokes the registered command with controlled dice, failed and successful DCs and an approved save. |
| T28 discovery only | The same replica-set scenario forces rollback after dice, races duplicate callbacks, checks earned IDs once, restarts the headless process and recovers queued delivery without retrying an uncertain send. |
| T29 disclosure only | Same player, PC, scene, clue and interaction IDs in three channels of one guild. The tests check distinct outcomes, another PC, wrong routes, hidden clues, private clue delivery and mock provider input. |

This slice follows ADRs 0001–0004. Later work owns movement and
full geometry, combat budgets and interrupts (M3), import and approval (M4),
adventure instances, deviations, triggers, rewards, NPC knowledge and full
visibility-aware retrieval (M5). Full G04 and T28/T29 remain open. No live
Discord or model, deployed service or production adventure was tested.
