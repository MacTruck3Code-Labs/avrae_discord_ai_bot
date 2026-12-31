# M2.3 · Character inventory and equipment (#8)

In the headless profile, an associated player can ask
`/avrae-ai dm action:How many arrows do I have?` or `Count my torches`.
The registered [callback](../ai_dm/commands.py) defers privately and returns a
fixed ephemeral answer such as `Arrows: 9`, including zero when none are owned.
It sums owned stacks across containers. Unclaimed allocations and other PCs
are excluded. The [exact local phrases](../ai_dm/intent.py) work without a
provider. With an injected mock, the existing grounded intent-v1 proposal can
select only arrows or torches. No balances, IDs or authority come from the
proposal. The provider gets no inventory. Unsupported requests cannot execute
changes. No new command, setup path, live login, provider or external service.

[Bootstrap](../scripts/selfhost/bootstrap.py) supplies only the count method to
the command service for inventory. The server rechecks the grant after any
interpretation, at lookup and before returning the private result. The snapshot
must match the current guild, channel, campaign, owner, linked PC and revision.
No global fallback, roll, journal, outbox, write, or public retry for a query.
A changed grant or missing association denies delivery.

## Storage and trusted decisions

* [Additive v1 initialization](../ai_dm/database/schema.py) creates
  `dm_inventory` with a unique guild/channel/campaign/instance key and an
  owner/PC/offer index within that scope. Existing PCs start with no items.
  Repeat startup checks the indexes without seeding inventory. A guild can
  have multiple campaigns, each bound to its own channel.
* [Provisioning](../ai_dm/database/store.py) accepts synthetic, preassigned
  loot only at insert-only campaign creation. Each [item](../ai_dm/inventory.py)
  carries a definition ID, version, edition and release, a stable instance ID,
  PC and owner. Only that linked PC can claim the offered instance. Claims
  flip the existing row once. Consumption and transfer never create new offers.
  A later sourcebook approval or refresh cannot serve as a grant.
* The internal `Store.change_inventory(actor, request)` is for trusted local
  decisions. It accepts a scoped owner, expected revision, pin, interaction
  and a typed operation. It reloads the binding and balances inside the same
  [transaction](../ai_dm/database/inventory.py), blocks pending phases and
  uses the shared campaign compare-and-set. No player or model mutation
  interface exists. The [synthetic harness](../tests/selfhost/persistence.py)
  demonstrates construction and exercises the operations.
* Arrows, torches and consumables stack. Gear and containers are unique.
  The synthetic limits are one equipped item per declared slot and three
  attuned items. Gear with attunement requires it to spend charges. Moving
  items checks parent ownership, container type, cycles and equipment.
  Unequip and end attunement before transfer. Empty containers before giving
  them away. A whole transfer keeps the instance ID and remaining charges.
  A partial transfer creates a detached stack keyed by `split:<interaction>`
  with the original definition pin. Both require another linked PC in the
  same scope. Exact-denomination payment or transfer updates only the scoped
  Avrae sheet coinpurse. No change-making, negative balances or coin mirror.
* A successful change commits the state, revision, terminal journal entry and
  queued private outbox reference together. The entry records the decision,
  costs and prior item including its pin. On stale writes, duplicates or
  uncertain commits, [reconcile](M1_PERSISTENCE.md#commit-deduplication-and-recovery)
  using the original scope, actor, action ID `inventory:<interaction>` and
  operation kind as phase ID. Never automatically retry with a fresh key.
  There is no delivery worker. Repeating association/import is a read-only
  status check. Replacement sheets and external refresh remain disabled.
  Neither sheet serialization nor association can repopulate consumed items.

This follows ADRs [0001](decisions/0001-runtime-and-avrae.md),
[0002](decisions/0002-authority-and-persistence.md),
[0003](decisions/0003-content-and-rules.md) and [0004](decisions/0004-llm-and-privacy.md).
There is no general equipment rules engine, automated attack cost, effect
execution, weight/capacity simulation, recharge clock or release migration.

## Evidence

Run with Python 3.10 and the [disposable authenticated prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Scope | Reproducible checks and limits |
| --- | --- |
| T08, G02 | [PrivateCountTests](../tests/unit/managed_inventory_test.py) checks dice, ephemeral delivery, revocation and hostile proposals. [inventory_checks](../tests/selfhost/persistence.py) checks real sums, zero, failed delivery and unchanged managed records through the registered callback. Discord is mocked. |
| T25, S07 partial | [InventoryTests](../tests/unit/managed_inventory_test.py) and [exercise_inventory](../tests/selfhost/persistence.py) cover versioned synthetic gear, slots, attunement, charges, containment, ammunition, coins, transfer, rollback and competing spends. Legal reactions belong to M3. Imported spell/item approval, use and recharge in-world belong to M4. |
| A04 partial | [inventory_checks](../tests/selfhost/persistence.py) repeats player, PC, item and interaction IDs across channels in one guild and across guilds. Cross-PC queries, forged transfers and wrong routes fail. World secrets, NPC knowledge and adventure disclosure belong to M5. |
| T31 partial | [Native restart](../tests/selfhost/native_smoke.py) reruns private counts, repeat import, spent loot and isolation checks against persisted state. M5 owns adventure reward triggers. The full integrated scenario and authorized live smoke belong to M6. |
