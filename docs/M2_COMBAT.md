# M2.5 · Headless attack and spell automation (#10)

For multi-PC turn order and budgets, see [M3.1](M3_INITIATIVE.md). This page describes the earlier single-action fixture.

An associated player in a [provisioned synthetic encounter](../tests/selfhost/persistence.py)
can submit either of these actions through the registered player command.

* `/avrae-dm action:I cast Fireball at the goblin.`
* `/avrae-dm action:I attack the goblin with my Spark Lance.`

[M2.6](M2_NARRATION.md) shares the action and its verified impact on the
visible aim target by default. The actor separately receives the fire damage
roll and slot cost, or the attack result, rolls and charge cost privately. The player sees no target list, HP, AC, save
values, resistances or hidden IDs. [Local interpretation](../ai_dm/intent.py)
requires a complete affirmative phrase. An unresolved aim gets a question.
Unsupported spells, attacks and effects get an explicit refusal. Commands,
flags, extra actions and provider data cannot supply execution parameters.
Combat interpretation bypasses the provider. Post-commit narration is optional. The M2.2 injected
planner remains preview-only. Operator access stays on `/avrae-setup`.

## Fixture contract

Startup provisions no encounters. Trusted local bootstrap may pass one
[Encounter](../ai_dm/combat.py) to [Store.provision](../ai_dm/database/store.py)
instead of static exploration scenes. The additive v1 [index](../ai_dm/database/schema.py)
allows one `dm_combat_state` row per guild, channel and campaign. Its facts
bind one acting character and owner. Other enrolled PCs are outside this
encounter. Only the linked Avrae sheet owns PC slots and counters. Only the
encounter owns NPC HP and the single available action. There is no reset or
turn advance in this fixture.

The [preflight](../ai_dm/planning.py) runs inside the campaign snapshot at
the authorized revision. It applies [rule precedence](M2_RULES.md) to
the exact ability and target, checks the conscious owner’s PC, timing,
action budget, eligibility, visibility and range. A clear path attests no
obstructions or cover modifiers. The operator fixture supplies distances in
feet, a complete area roster, current capabilities and explicit interrupts.
Missing geometry requires confirmation. Player replies cannot establish it.
Any pending phase, unknown or required interruption, unsupported caster or
affected target effect, or unresolved rule blocks resolution before dice or spend.

Both profiles are original synthetic 2014 fixtures. They require a matching
manifest edition, release, definition ID, version, source, locator and
allowlisted effect. No global spell lookup or commercial data is used.

| Profile | Trusted requirements and resolution |
| --- | --- |
| Fireball (`fireball-v1`) | Prepared `fireball`, components available as a single attested prerequisite, level 3 slot, visible aim point within the authored 150 feet. Spend the slot at pre-cast. Use all NPCs within 20 feet of the aim point, including the boundary. Block incomplete areas or overlap with the caster. One 8d6 roll, DEX save per target against 8 + proficiency + INT modifier. Halve on success, then apply fire resistance. |
| Spark Lance (`spark-lance-v1`) | Known `spark_lance`, one eligible target within the authored 60 feet and a positive pinned Spark counter. Spend a charge before attacking. Roll against AC with proficiency and DEX modifier. A miss spends the charge and deals no damage. A hit rolls 1d8 lightning, doubled dice on a critical hit. Apply lightning resistance. |

## Commit and recovery

[Store.play](../ai_dm/database/store.py) shares the existing exploration
transaction and [delivery service](../ai_dm/gameplay.py). The campaign
revision update, scoped interaction reservation, provisional journal with
winning definition, DC or bonus, costs and targets, and private outbox insert
precede the first roll. The [adapter](../ai_dm/integrations/avrae.py) stages
slot or counter use on a detached Character and runs fixed Avrae Automation
graphs on temporary StatBlocks with empty arguments. Only typed results
leave the adapter. The same transaction writes the serialized sheet, action
budget, affected HP and final journal with faces, totals and individual outcomes.
A verified observable result adds an independent party outbox row in that transaction.
A failed write aborts the transaction. A legal save or miss still commits its costs.

After restart or an ambiguous commit, inspect `recorded(actor, scope,
Phase(action_id="combat:<interaction>", phase_id="resolve"))` and
`outstanding(actor, scope)`. Replaying the same authorized interaction and
intent may claim a queued result once. The service rechecks the pin and
ownership before delivery to each audience. Never resubmit with a fresh ID to recover
an uncertain outcome. Follow [M1 reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery)
for sending or uncertain rows. There is no automatic resend or public fallback.

## Evidence

Run with Python 3.10 and the [authenticated disposable prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Scope | Evidence |
| --- | --- |
| T09 and G03 Fireball slice | [CombatTests](../tests/unit/managed_combat_test.py) and [combat_checks](../tests/selfhost/persistence.py) exercise shared 27 damage against DC 10. Saves of 9 and 10 leave 13 and 34 HP from 40. The NPC at 21 feet stays at 40. Level 3 slots go from 2 to 1, level 1 stays at 1. A second scenario has two successful saves and still spends a slot. Illegal requests leave state unchanged. |
| T12 and G10 damage and counter slice | The same tests check Avrae critical hits, resistance, hit and miss costs, exact counter 1 to 0 with unchanged slots, unsupported effects, dice evidence and stale or foreign adapter inputs. |
| T14 gate only | [test_t14_no_implicit_decline](../tests/unit/managed_combat_test.py) rejects unknown and required windows including pre-cast, hit, damage and post-action. No Shield, Counterspell or human decision is simulated. |
| Atomicity and privacy | [combat_checks](../tests/selfhost/persistence.py) invokes the registered slash callback with mocked Discord, rolls back a failed final write, races duplicated and distinct interactions, and verifies private recovery across headless process restart. Four channels reuse a player, character ID and NPC IDs in one guild. A second owner cannot read or spend the first PC’s resources. |

ADRs 0001–0004 remain unchanged. The fixture supports one aim point and up
to eight ordinary NPCs. No 2024 profile, arbitrary attacks or spells, upcasting,
priced components, conditional resistances, PC targets, ongoing effects,
concentration, death saves, active initiative or reaction handling. M3 owns
full G03/G10 and T14. Content import, production enrollment, live Discord,
provider access, deployment and exactly-once external delivery remain unverified.
