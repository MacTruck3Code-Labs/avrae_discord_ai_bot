# M5.AI.2 · Scoped gameplay tools

[GameplayTools](../ai_dm/gameplay_tools.py) binds the [offline provider](M5_TOOL_PROVIDER.md)
to one linked player in one private exchange. The registered commands remain
`/avrae-dm` and `/avrae-setup`. The [offline coordinator](M5_ACTION_COORDINATOR.md) now binds these tools
when explicitly injected. This change adds no endpoint, command, dependency, migration or
deployment step.

## Caller contract

The coordinator must obtain the actor from the interaction, authorize gameplay,
check that this is a new interaction and bind a fresh registry. Supply a
disclosure-safe, versioned request and an authorized transport. Use this
pattern for an action proposal.

```python
from ai_dm.gameplay_payloads import Proposal
from ai_dm.gameplay_tools import GameplayTools
from ai_dm.permissions import Actor, authorize

actor = Actor.from_interaction(interaction)
grant = await authorize(store.authority, actor, "dm")
registry = await GameplayTools.bind(store, actor, grant, interaction.id)
proposal = await provider.complete_with_tools(
    request, tools=registry.tools, lookup=registry.lookup, final=Proposal
)
candidate = await registry.validate_proposal(proposal)
```

The model gets closed [wire objects](../ai_dm/gameplay_payloads.py).
It has no input for identity, scope, release, revision, audience, database
selectors, flags, DCs, balances or outcomes. Results carry owner audience,
source, revision, edition and an opaque release reference. References stay
stable within this registry only. Listings return at most eight entries.
Pass `next_offset` as `offset` to continue a paged read. A missing source
returns `unavailable`. A search with no visible matches returns an empty page.

The [store](../ai_dm/database/store.py) reads the linked PC and player view
in an idle campaign snapshot. It verifies the release and denies pending or
journaled interactions. Each lookup and final validation checks the snapshot
and current grant again. Inventory and map reads also recheck afterward.
Only local readers run inside database transactions. Treat titles, names
and discoveries as data. Discard a stale or failed exchange, including its
references. Handle denial and provider errors privately without replay or
logging payloads. Propagate cancellation.

## Available reads

| Tool | Evidence and disclosure limits |
| --- | --- |
| `character` | Current linked sheet name, HP, temporary HP, maximum HP and AC. |
| `inventory` | Validated owned instances, kind, quantity, equipment, charges and origin pin. Active gear links to visible content only on a verified match. No unclaimed loot. |
| `spellbook` | Current slot balances and capacities. Reviewed sheet spells, or supported prepared encounter spells. With slots alone, spell names are unavailable. |
| `location` | Opaque scene or encounter reference, subject references and player labels for positively visible subjects. Fixed distance if present. Grid subjects require sight. |
| `combat` | Own turn and budgets from the encounter. Other seats' budgets stay private. |
| `positions` | Only tokens authorized by the existing shared party map and linked roster checks. No fallback to the mechanical grid. |
| `rules` | Exact ID or title words over player catalog citations. Host-only, excluded and hidden instance-specific references stay out. No resolution graph or DC. |
| `content` | Enabled, player-cited spell and item metadata bound to visible subjects. No candidate prose, sentries, private packages or setup records. |
| `history` | Earned owner clues on visible subjects in the current exploration scene. No journal dump or DM clues. |
| `context`, `terrain` | [Focused subject context and shared terrain](M5_CAMPAIGN_CONTEXT.md) from issued location references. |
| `adventure`, `memory` | A [saved visit](M5_WORLD.md) supplies current room observations. General owner memory is unavailable. |
| `legal_actions` | Exact-instance checks, aimed attacks, spells, charged items and charted movement. Use `group="world"` for saved room options and their costs. |

The selected adventure start is setup data. Only a current verified
[world instance](M5_WORLD.md) supplies a visit. It cannot supply future
scenes, loot or NPC knowledge. Legacy manifests without
player citations cannot supply catalog or imported content reads.

## Named exploration objects

A trusted, player-scoped scene can supply [SceneObject](../ai_dm/rules.py)
records. Each has `target="object"`, a required player-facing `label`,
a unique `instance_id`, visibility, eligibility, distance and discretionary
policy. Only positively visible labels enter `location`. The registry never
derives labels from private identifiers. Legacy subjects retain their stored
shape and use their existing typed public kind as the label.

A new object needs an applicable player-visible exploration definition in
the verified campaign catalog for a proposal. A general rule can apply to
several instances. A specific rule must match the exact instance. The
[shared preflight](../ai_dm/exploration.py) checks precedence, conflicts,
geometry, prerequisites, timing and discoveries without resolving the check.
Static scenes still require trusted provisioning. A saved world instead
projects visible terrain and uniquely bound authored checks from the
selected approved graph. Its projection is discarded after the read.

For exploration, `legal_actions` checks the same page of visible subjects
as `location`, even if some or all have no legal option. Continue with
`next_offset` when present. Join `target_ref` to the location entry's `ref`.
Labels may repeat. The model selects only an issued `action_ref`. The
server binds it to one exact instance and rule. A coordinator must still
clarify ambiguous player intent.

## Proposal boundary and handoff

Only an `action_ref` previously listed by this registry can be proposed.
The server rechecks visibility and reruns preflight for that instance.
The internal candidate retains the original interaction, grant, rules and
full review. `ExploreInstance` and server-aimed combat requests can reach
execution only through a confirmed review. The registry itself never
rolls, spends, reserves an interaction or commits.

Use `group="movement"` on `legal_actions` for the separate page of
charted routes. Other options use the default `group="actions"`.
Charged item options carry an `item_ref` for the matching owned inventory
entry. See [mechanical execution](M5_MECHANICAL_EXECUTION.md) for exact
NPC targeting, player confirmation, supported profiles and recovery.

The [coordinator](M5_ACTION_COORDINATOR.md) must bind the ordinary action text, handle
read-only answers, ambiguity and unsupported requests, and verify the
player's intended action. Before any execution, deterministic services
must recheck identity, release, revision, exact target, rule, resources,
interruptions and idempotency. Reauthorize and filter again before
delivery. Never forward raw candidates, tool transcripts or private
answers to a channel. Drop the registry call site to revert the integration.

## Evidence

[Offline cases](../tests/unit/managed_gameplay_tools_test.py) exercise T07,
T08 and T29 with the real provider, store readers, catalog, map projection,
detached Avrae adapter and preparation services. Chat transport, database
rows, transactions and Discord are simulated. With the same request and
mock transport, changing scene labels and distances selects the Fluted
Aeolipile in one campaign and the Amber Clepsydra in another. A separate
case selects each of two identically labelled Quartz Prisms by reference.
The mock uses the nearest visible distance. This checks data flow and
binding, without testing natural-language inference. Two synthetic editions
and renamed spells also drive dependent tool rounds. Tests cover overlapping owners,
revocation, stale proposals, duplicate labels, hidden facts, missing
resources, unchanged rows and no dice. The registered callback checks the
existing private inventory path. See the coordinator tests for injected routing.

```sh
python -m unittest tests.unit.managed_gameplay_tools_test tests.unit.managed_tool_provider_test tests.unit.managed_commands_test tests.unit.managed_inventory_test tests.unit.managed_persistence_test tests.unit.managed_rules_test tests.unit.managed_catalog_test tests.unit.managed_exploration_test tests.unit.managed_combat_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```

These checks do not establish replica-set behavior, real-model understanding
or live Discord delivery. Operator-only testing remains separate.
