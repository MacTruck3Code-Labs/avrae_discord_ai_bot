# M5.AI.4 · Private campaign context

Refs #75. The [offline coordinator](M5_ACTION_COORDINATOR.md) can answer
questions about the current scene using the existing player command. For
example, ask `/avrae-dm action:What do I already know about the closest piece of workmanship?`
The default bootstrap still has no model. The test injects
[ChatCompletions](M5_TOOL_PROVIDER.md) with an in-process transport.

## Available on this branch

The [registry](../ai_dm/gameplay_tools.py) uses the linked PC's current
exploration scene or encounter. Ask for `location` first. References are
opaque and expire with this exchange. The model cannot supply a campaign,
player, version, room ID, visibility policy or query expression.

| Read | Inputs from an issued location page | Private result |
| --- | --- | --- |
| `context` | `location_ref` and one entry's `ref` as `subject_ref` | The visible label and known distance, current owner discoveries for that subject and the selected exploration citation if verified. |
| `terrain` | `location_ref`, optional `offset` | Labels and cells from the existing roster-checked shared map. Unmapped squares and the mechanical grid stay private. |
| `adventure` | `location_ref`, optional `offset` | Only the current saved visit supplies observed features, elapsed minutes and single-door status. |
| `memory` | `location_ref` | Unavailable without an authorized owner memory reader. |

Use `history` for earned discoveries on currently visible subjects and
`rules` for exact IDs or title words. Discovery requires an owner clue in
the linked scene's discovered set. A catalog must also permit its definition.
No journal, transcript, private sheet, hidden target, check difficulty or
resolution data enters these results. `context` uses the deterministic
[rule selector](../ai_dm/rules.py) on the exact exploration instance.
Ties and withheld candidates give no winning citation. Catalog searches
return references, with no implication that a matching rule wins.
Both the exact player command and tool search filter instance-specific
citations by target kind and visibility. Host review remains separate.

The [store](../ai_dm/database/store.py) checks actor, channel, guild,
campaign, PC, revision, pending state, interaction, edition, release and
catalog digest. The registry compares fresh snapshots throughout the
exchange and rechecks any used party chart. The coordinator replays the
selected read for equality before rendering. The registered callback checks
the grant, snapshot and interaction route again before private delivery.
An edit or lost authority invalidates the exchange. Start a fresh read.
The action-v4 prompt treats all retrieved fields as data. Only a fixed
server rendering is sent, with mentions disabled and no channel fallback.

## Saved visits and remaining integrations

[Adventure selection](M5_ADVENTURES.md) records a start and party.
Even a matching scene ID proves no visit. [M5.2](M5_WORLD.md) now
supplies real visit evidence through the store when there is no static
scene or encounter. The reader verifies the selected party and linked
characters, host, approval, job, original bytes, chapter, switch,
current save and latest matching journal digest. Original parsing runs
outside transactions. The store rechecks the records before building
the current player's view. Only party features with direct sight enter
the projection. A visit never discloses a destination, private objective,
trigger, future encounter or reward. An earned inspection clue stays
bound to the owner. No extra scene record is maintained.

* Broader memory (#29) needs a trusted service that authorizes and versions
  one disclosure-safe owner fact for the pinned scene. It must do its own
  knowledge and source checks. A version alone grants no permission.
  Current M2 discoveries remain usable independently. There is no journal
  search, memory writer or transcript storage.
* Both optional inputs must match the server pin, including audience,
  owner, character, current scene, campaign revision, rules and applicable
  adventure version. Readers run outside database transactions. Missing
  inputs return unavailable. Invalid evidence fails privately.

No migration, dependency, new command, provider configuration or external
service is required. Omit the provider injection to retain deterministic
commands. Keep original bytes and approvals under the existing retention
policy. No live testing or deployment is authorized by this change.

## Evidence

[Offline tests](../tests/unit/managed_campaign_context_test.py) cover parts
of T24, T28, T29, G04, S06 and A04. The same question and transport follow
`location` → `context` → `rules` across two same-guild channels, different
editions and owners. A separate command earns a discovery via existing M2
exploration and retrieves it without a second execution. Tests substitute
a different trusted scene, change sources, revoke disclosure after rendering
and inspect the provider requests and private replies for hidden facts.

The store, catalog, party projection, provider parser and registered command
are real. Mongo rows, transactions, Discord and chat responses are doubles.
The adventure case uses a synthetic original on disk and v1 records built
in the test. Positive visit and general memory cases in that unit suite are contract tests
only. See [the registered world probe](M5_WORLD.md#evidence) for Mongo-backed visits. They do not establish world persistence, progression, model reasoning,
replica-set behavior or live delivery. Real-model evidence remains under the
separate operator gate.

```sh
python -m unittest tests.unit.managed_campaign_context_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```
