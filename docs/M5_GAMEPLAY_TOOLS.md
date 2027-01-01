# M5.AI.2 · Scoped gameplay tools

[GameplayTools](../ai_dm/gameplay_tools.py) binds the [offline provider](M5_TOOL_PROVIDER.md)
to one linked player in one private exchange. The registered commands remain
`/avrae-dm` and `/avrae-setup`. The gameplay command still uses its existing
handlers. This change adds no endpoint, command, dependency, migration or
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
| `location` | Opaque scene or encounter reference and positively visible subjects. Fixed distance if present. Grid subjects require sight. |
| `combat` | Own turn and budgets from the encounter. Other seats' budgets stay private. |
| `positions` | Only tokens authorized by the existing shared party map and linked roster checks. No fallback to the mechanical grid. |
| `rules` | Exact ID or title words over player catalog citations. Host-only, excluded and hidden instance-specific references stay out. No resolution graph or DC. |
| `content` | Enabled, player-cited spell and item metadata bound to visible subjects. No candidate prose, sentries, private packages or setup records. |
| `history` | Earned owner clues in the current exploration scene. No journal dump or DM clues. |
| `legal_actions` | Preflight of visible M2 exploration, ordinary NPC-targeted Spark Lance, Fireball and supported approved imported bursts. |

The selected adventure start is setup data. This base has no playable
adventure instance or general history service. It cannot supply adventure
locations, future scenes, loot or NPC knowledge. Legacy manifests without
player citations cannot supply catalog or imported content reads.

## Proposal boundary and handoff

Only an `action_ref` previously listed by this registry can be proposed.
The server reruns the existing exploration or combat preparation and returns
an internal candidate pinned to the original interaction, grant, rules,
subject and definition. Existing mechanics resolve targets by kind, so
multiple subjects of the same kind remain distinct in reads and are
withheld from proposals. Unsupported options include movement, end turn,
partner attacks, charged item use and reactions. Empty options describe
only the supported subset. The registry never parses the player's words,
selects for a player, rolls, spends, reserves an interaction or commits.

The coordinator still needs to bind the ordinary action text, handle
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
rows, transactions and Discord are simulated. Two synthetic editions and
renamed spells drive dependent tool rounds. Tests cover overlapping owners,
revocation, stale proposals, duplicate labels, hidden facts, missing
resources, unchanged rows and no dice. The registered callback checks the
existing private inventory path. The registry has no Discord routing yet.

```sh
python -m unittest tests.unit.managed_gameplay_tools_test tests.unit.managed_tool_provider_test tests.unit.managed_commands_test tests.unit.managed_inventory_test tests.unit.managed_persistence_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```

These checks do not establish replica-set behavior, real-model understanding
or live Discord delivery. Operator-only testing remains separate.
