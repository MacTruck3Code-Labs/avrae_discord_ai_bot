# M1.4 local character association and Avrae adapter

[Issue #5](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/5) exercises
[ADR 0001](decisions/0001-runtime-and-avrae.md) and [ADR 0002](decisions/0002-authority-and-persistence.md)
in the headless profile. No live login, operator enrollment, external sheet access or gameplay is enabled.

## Associate once through `/avrae-dm`

1. Trusted, insert-only [provisioning](../ai_dm/database/store.py) assigns a PC ID and owner to a
   guild/channel/campaign under an explicit rules pin. The optional `Character.staged` field holds a
   local [LocalSheet](../ai_dm/database/models.py). See [local_pc](../tests/selfhost/persistence.py)
   for the synthetic input. Normal startup creates none. Existing M1.3 records without this field retain
   their grants and HP, and cannot be associated until a trusted snapshot exists.
2. The player uses `/avrae-dm action:associate my character` or `import my character`.
   These are exact phrases after case folding and trimming. No IDs, URL, file, modifiers or raw Avrae
   arguments are accepted. Other actions keep the existing unavailable response. An operator grant
   alone cannot claim a PC. The handler defers privately and the [service](../ai_dm/association.py)
   checks current ownership, scope and revision before converting the staged data outside Mongo transactions.
3. The [M1.3 transaction](M1_PERSISTENCE.md) checks the PC, pin, pending pointer, revision, HP and
   staged snapshot. It moves `staged` to `sheet` in the same PC row and records the revision, terminal
   journal phase and private outbox entry together. Action ID is `associate:<interaction ID>`, phase
   is `associate`. The interaction ID comes from Discord. No dice or costs. No extra collection,
   migration, dependency or environment variable. HP remains solely in the existing PC field.
4. A claimed delivery is acknowledged privately. An ambiguous send remains uncertain, and a failed
   acknowledgement can leave it sending. Follow the [reconciliation procedure](M1_PERSISTENCE.md#commit-deduplication-and-recovery).
   Repeating the request reports current association status without replaying the delivery or resetting
   state. Manual refresh, replacement, reassignments, sync in either direction and global active-character
   lookup are unsupported. Never edit a managed balance by reimporting.

## Supported mechanics

The [adapter](../ai_dm/integrations/avrae.py) targets Avrae commit
[ed67f417](https://github.com/avrae/avrae/tree/ed67f41739733b07e75e592bf87f44bce19b6b2f).
It uses [Character.from_dict and to_dict](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/cogs5e/models/character.py)
on fresh data. Native activation and live integration are disabled before construction. The managed
record stores only the supported fields and rejects lossy native round trips. It covers a bounded name,
six abilities, proficiency bonus, optional single proficiency by exact skill or save key, AC, HP,
temporary HP, death save counts, five coin denominations, normal slots and numeric counters.
No full native export, cvars, overrides, attacks, sheet options, expertise, spells, pact slots or
scripted resets. Unsupported keys or invalid balances fail closed.

[checkutils](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/cogs5e/utils/checkutils.py)
uses empty parsed arguments and an in-memory embed. Only typed roll totals leave the adapter.
[Automation.run](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/cogs5e/models/automation/__init__.py)
is limited to one built-in synthetic self-target temporary-HP roll with an allowed die and no Discord
context. No supplied automation, private-message effects, command wrappers or nested spell lookup.

The combat probe covers one PC before turn advancement, with initiative and an optional synthetic
two-round +2 save effect. The stored combat shape omits PC balances. Restoration checks scope,
pin, revision and the complete supported native shape before loading a combat header with no combatants.
[PlayerCombatant.from_character](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/cogs5e/initiative/combatant.py)
binds the same staged Character. Native player deserialization would access the global cache or DB.
Effects load against this new combat and PC. No upstream patch was required.

Only association persists here. Mechanics operate on detached copies for verification. Durable combat,
gameplay resource commits, rule legality, reactions, effect timing, damage types and arbitrary
automation remain outside this slice. No edition-specific legality or interruption support is implied.

## Reproduction and evidence

Use Python 3.10 and the [disposable self-host prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest tests.unit.managed_avrae_test tests.unit.managed_commands_test tests.unit.managed_persistence_test
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Evidence | Assertions |
| --- | --- |
| [T02, G01 and O01](../tests/selfhost/persistence.py) | Registered dm callback with mocked Discord, denied operator, missing snapshot, forged flags, failed outbox rollback, same player and PC ID in two campaigns, independent gold and HP across headless restart, no refresh or native writes, private timeout reconciliation. Also runs in [Compose CI](../.github/workflows/m1-selfhost.yml). |
| [T02 and T05, G10](../tests/unit/managed_avrae_test.py) | Character and Combat round trips, shared staged PC, forged scope and linkage rejection, controlled check/save/d20 parity, passive save effect, bounded automation, coins, slots and counters. Guards against network, native lookup, commit, send and sync. |

These are partial G01/G10/O01 checks. General intent interpretation, full combat and backup/restore
remain assigned to their original milestones.
