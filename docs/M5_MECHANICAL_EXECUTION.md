# M5.AI.5 · Confirmed mechanical execution

Refs #76. The [offline coordinator](M5_ACTION_COORDINATOR.md) accepts a
[tool provider](M5_TOOL_PROVIDER.md) through the existing `bind_store`
injection. The normal bootstrap has no provider. The managed commands
remain `/avrae-dm` and `/avrae-setup`. No model endpoint, dependency,
configuration, migration or new service is needed.

## Player flow

Describe one action to `/avrae-dm`. In a provisioned gallery the example
request is “I trace the workmanship on whichever of these is closest.”
The [registry](M5_GAMEPLAY_TOOLS.md) can supply a location, focused
context, a player-visible rule citation and legal options. The provider
can select only an opaque action reference issued during this exchange.
The server binds its own exact instance and definition. No noun in the
example is a routing key.

Read the private action, target and cost. Press **Confirm action** to
authorize that specific attempt, or **Cancel**. An unconfirmed proposal
expires in two minutes or on restart. Reads and previews have no controls.
Question marks force a preview even if the provider proposes an action.
Ambiguous visible labels across pages require clarification. Use a
distinct player-facing label in the trusted scene to distinguish repeated
objects. A model cannot authorize a cost, set a DC, supply dice, award a
discovery or answer a reaction.

Use `/avrae-dm action:Check my reaction` when a decision is pending.
Current reaction policy controls the available private choices and
deadlines. The coordinator cannot proceed through a pending decision.
Existing complete deterministic commands retain their own handlers.

## Supported boundaries

| Request | Source and execution limits |
| --- | --- |
| Exploration | A current linked scene with a visible eligible subject in range. Named objects need a player-visible winning catalog definition. Investigation, Perception, the existing saves, passives and automatic outcomes use M2 preflight. Impossible actions are withheld. Only successful attempts earn matching owner clues. |
| Attack | The supported Spark Lance graph requires a known attack, action and counter. Aimed NPC attacks use existing non-interrupt 2014 encounters. Supported sparring attacks use the partner seat and hit window. |
| Spell | Existing level-three Fireball and activated cited burst recipes use the prepared spell, components, slots, edition, geometry, affected roster and verified defenses. Existing 2014 and 2024 interruption profiles retain their own spending phases. No unsupported PC area damage. |
| Inventory | Counts and owned stacks stay private and read-only. A cited active conduit uses the existing M4 partner hit window. Only one matching eligible equipped item may pay, with attunement, charge, historical version and any extra counter checked. No generic transfer, equip, loot or payment proposals. |
| Movement | Ask `legal_actions` with `group="movement"`. Pages contain straight routes starting at the linked token on the authorized party chart. Every traversed cell and diagonal corner must be mapped. The board checks terrain, occupancy, movement budget and interruption support. The review shows maximum cost. Tactical movement can pause before a step. No model-supplied path, turns or reactions. |

The [new NPC subject](../ai_dm/rules.py) uses `target="npc"`, a
player-facing label and an instance ID matching a detached target.
It requires an applicable catalog rule of the same target kind.
An imported burst must match the exact approved recipe, effect, instance
and catalog citation. Existing activation and setup formats are unchanged.
These scenes require trusted provisioning. Legacy actor-specific party
templates do not describe named NPCs, so those results stay private.
The existing party chart still has its original marker vocabulary.

A named object's `timing="action"` consumes its available scene action
on either success or failure. A free definition has no such cost.
There is no automatic replenishment in a static scene. Legacy bookshelf
and door fixtures keep their independent checks. The static bridge keeps its scene discoveries.
[M5.2](M5_WORLD.md) reuses the same inspection preflight and Avrae
resolver for a saved room. Its transaction updates the world, journal
and outbox. General memory remains separate.

## Transaction and recovery

[GameplayService](../ai_dm/gameplay.py) reauthorizes the private click.
[Store](../ai_dm/database/store.py) reserves the original interaction and
component ID together in the existing submission collection. This separate
reservation survives a later aborted transaction. Under the campaign
transaction the server reloads the player, scene, catalog and applicable
roster, repeats preflight, compares the review and exact item payment,
claims the revision and journals the attempt before drawing. The
[reaction service](../ai_dm/database/interrupts.py) owns any interruption.
Only detached mechanics roll. Model and Discord calls run outside the
transaction.

A rollback leaves no committed spend, discovery, damage, journal event
or outbox delivery for that action. A duplicate submission or confirmation
cannot roll again. After an uncertain acknowledgement, reconcile the
[private journal and outbox](M1_PERSISTENCE.md) before submitting anything
new. A committed exploration delivery rechecks the current owner, scene,
catalog, visibility and earned clues. Failed private delivery never falls
back to a public message. Removing the injection and restarting disables
new proposals. Preserve journals, reservations and pending actions.
Older strict readers cannot parse the new subject and aimed request shapes.

## Evidence

[Registered callback tests](../tests/unit/managed_mechanics_test.py) cover
parts of G01–G07, G09, S07, A04 and O02. They use the real provider
parser, command, private controls, tools, store, preflight, reaction
engine and detached Avrae adapter with synthetic chat, mocked Discord,
controlled randomness and disposable row and transaction doubles.

The same wording and policy follow `location` → `context` and `rules` →
`legal_actions` → proposal. The nearest instance changes between two
channels. A face of 11, sheet modifier of −1 and passive bonus of 2 give
12. DC 10 earns a private clue. DC 14 earns none. Both consume one
scene action. A subsequent read sees only the earned clue. Other tests
exercise cover, area saves, item replacement, a 2024 Counterspell
decision, Shield, an opportunity attack, failure after drawing,
duplicate IDs, stale facts and withdrawal of disclosure before delivery.

Run offline from the checkout with the repository's Python environment.

```sh
python -m unittest tests.unit.managed_mechanics_test tests.unit.managed_coordinator_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```

The default [self-host persistence probe](../tests/selfhost/persistence.py)
includes `bridge_checks` for the same gallery fixtures with a real
transaction, forced abort, retry denial and post-restart journal check.
It needs the existing isolated replica-set and Redis harness. Unit
discovery alone does not run that probe. Mock responses exercise tool
dependencies and authorization. They cannot establish real language
understanding, provider compatibility or live Discord delivery. The
operator-only gate remains separate.
