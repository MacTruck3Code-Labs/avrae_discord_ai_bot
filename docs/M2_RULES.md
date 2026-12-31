# M2.2 · Deterministic action previews (#7)

[M2.5](M2_COMBAT.md) executes pinned attacks and spells in dedicated synthetic encounters.
[M2.4](M2_EXPLORATION.md) resolves scoped exploration in the bound headless service.
[M2.3](M2_INVENTORY.md) now resolves private inventory counts in the bound headless service. The original preview behavior below still applies without a count service.

An authorized player can try `/avrae-dm action:Search the bookshelf` in the
[synthetic harness](../tests/selfhost/persistence.py). Inject a mock provider and
`Planner(store, frames)` into [CommandService](../ai_dm/commands.py). A private
acknowledgement means the rules were checked. It grants no outcome. Missing or
conflicting rules block the preview. Multiple known targets or unknown geometry
yield a fixed question. Player statements cannot establish distance or visibility.

Default startup supplies neither a provider nor a planner. The [intent-v1
contract](M2_INTENT.md) is unchanged. With only a provider, responses remain
interpretation previews. Inventory and end-turn requests bypass the planner.
No new slash command, setup route, migration, dependency or ADR change.

## Trust and resolution

1. The provider receives only the bounded M2.1 request. The server reauthorizes
   after interpretation, at planning and before delivery. A [snapshot read](../ai_dm/database/store.py)
   verifies guild, channel, campaign and owner and refuses **any** pending campaign
   phase or already journaled interaction without disclosing another player's data.
   The planner requires the exact character, revision, edition and release.
2. A trusted harness supplies immutable [synthetic manifests](../ai_dm/rules.py)
   and revision-specific [frames](../ai_dm/planning.py). No lookup by display
   name or fallback to global data. Every definition has a canonical ID, one
   version per manifest and a locator in a source on the same pin. Conflicting
   manifests for one campaign pin are rejected. Approval and ruling IDs attest
   to decisions in this trusted fixture. No approval workflow or external record
   verification exists here. Never build frames from provider or player input.
3. Match the known target category, instance when specified, and exact spell ID
   for an internal cast probe. Resolve approved house, applicable specific,
   edition general, approved supplement, then recorded discretionary rule.
   Ties at the winning layer block. Missing mandatory rules block. Discretion
   requires explicit permission for a known instance, a recorded ruling and
   approval of any check DC. It cannot supply a missing spell.
4. Verify the linked conscious PC, capability, timing, action availability,
   eligibility, visibility and distance in synthetic units. Frames contain only
   disclosable candidates. No world lookup, effects, real combat budget or
   geometry engine exists. A check fixes the authored or approved DC and record
   ID together with the detached [Avrae sheet modifier](../ai_dm/integrations/avrae.py)
   before the roll stage. Only base investigation and perception are supported.
   Automatic and impossible resolutions have no roll stage.
5. The immutable plan binds the interaction, owner, PC, scope, revision, target,
   winning definition and stages. Pre-action and post-action bracket any check
   roll or synthetic pre-cast slot cost. The internal cast probe checks preparation,
   components, range and slot balance. No dice, spending, execution, journal entry
   or delivery of DCs, sources, modifiers or target facts. Retrying can only
   repeat validation. Restart requires reinjection of trusted fixtures.

Any required or unknown interrupt window blocks. The stage vocabulary also
reserves hit, damage and movement for M3. A future executor must revalidate,
record evidence and DC before rolling, check triggers at phase boundaries,
checkpoint rolls and costs exactly once and resume from the same phase under
[ADR 0002](decisions/0002-authority-and-persistence.md). A preview cannot
authorize execution. No durable plans, reaction handling or replay guarantee.

## Evidence

Use Python 3.10 and the [isolated smoke prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Coverage | Evidence and boundary |
| --- | --- |
| T07, G01 | [Managed callback tests](../tests/unit/managed_rules_test.py) exercise the real /avrae-dm callback with mocked interactions, injected fields, stale grants, clarification and private replies. No live Discord or model. |
| T09, G03 partial | [Synthetic cast preflight](../tests/unit/managed_rules_test.py) checks timing, slots, preparation, prerequisites and interrupt refusal. No fireball, area, saves, damage or cost execution. |
| T10, G04 partial | [Check plans](../tests/unit/managed_rules_test.py) verify precedence, strict DC evidence, trusted bonus, ambiguity, range and no-roll paths. No exploration, discovery or secret disclosure. |
| S06 partial | [Manifest tests](../tests/unit/managed_rules_test.py) reject edition, release, source and version conflicts. [Replica-set callback tests](../tests/selfhost/persistence.py) compare the same owner, PC and definition ID across two channels with distinct pins and DCs before and after restart. No M4 activation, rollback or T24 claim. |
