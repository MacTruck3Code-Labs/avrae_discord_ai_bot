# M5.1 · Import and select a synthetic adventure

Refs #25. This headless workflow saves the exact approved template, starting
chapter, entry location and ordered party for a campaign. It creates no world
instance, characters, encounter, items, map or gameplay events. The
`/avrae-dm` command cannot administer adventures. Selection alone supplies
no [player context](M5_CAMPAIGN_CONTEXT.md).
See [M5.2 play and recovery](M5_WORLD.md) for starting a saved world through `/avrae-dm`.

## Operator walkthrough

1. [Reserve and configure the campaign](M4_SETUP.md#prepare-a-channel) in its
   own channel. Use edition `2014` and party `11,22` for this example. An
   empty book manifest works. Existing [book selections](M4_RELEASES.md),
   including exclusions, remain independent. Use the current host account
   that owns the upload. Delegates cannot review or select templates.
2. Open **Adventures** in `/avrae-setup` or use
   `/avrae-setup instruction:show adventures` for private status.
   Save the JSON below as `tower.json` outside the checkout. For a negative
   test first change the door's `destination` to `missing`.
3. Attach the file with
   `/avrae-setup instruction:stage 2014 adventure tower local-processing host-record`.
   Substitute opaque source and rights references. Only submit original
   synthetic content you can process and share with Discord. The host must
   keep evidence privately. The declaration cannot verify rights or recall
   an attachment. For local staging use the [host stdin path](M4_INGESTION.md#large-or-local-only-input)
   with format `adventure`, exact scope and SHA-256, then check **Library**.
   The review will still display metadata and IDs privately through setup.
4. Copy the 32-character job ID into `/avrae-setup instruction:review adventure JOB`.
   A missing destination produces `door.destination → missing · missing Location`
   without an approval control. Correct it to `study`, repeat staging and
   review the new job. The previous original and selection stay intact.
   Identical bytes and declaration in the same host library return the same job.
5. Compare the source reference, edition, byte count, original SHA-256,
   chapter IDs and all dependencies to your file. Use
   `/avrae-setup instruction:review adventure JOB page 2` and subsequent pages
   as indicated. Details show up to six problems or validated links per page.
   No prose, rights evidence, coordinates or file paths are displayed.
   Return to page 1 and press **Approve template** to attest to the synthetic
   content and record that exact version. Save the full 64-character version
   from the receipt. It binds the normalized graph to the complete scoped
   job, including the original hash and rights record. Approval leaves the
   current selection unchanged.
6. Use `/avrae-setup instruction:activate adventure VERSION search 11,22`.
   Compare the proposed version, job, chapter `search`, entry `study`, party
   order and retained book manifest. Press **Activate template** or **Cancel**.
   Only distinct members of the current roster fit, one per available spawn
   in order. For `arrival` in this example select just one member. An adventure
   selection never grants access or changes the roster. Clear or change the
   selection before removing a selected member from campaign settings.
7. Reopen **Adventures** to verify the selection after restart or a lost reply.
   Repeating a current selection or approved review shows its status without
   another write. Confirmations expire after two minutes. A restart, role or
   revision change invalidates outstanding controls. Resolve outstanding
   actions and held reactions before switching. Keep the same host, guild,
   channel and campaign throughout. Repeat staging and approval separately
   for each campaign.

## Synthetic example

```json
{
  "version": "adventure-v1",
  "edition": "2014",
  "chapters": [{"id":"arrival","start":"hall"},{"id":"search","start":"study"}],
  "locations": [
    {"id":"hall","chapter":"arrival","width":4,"height":4,"spawns":[[0,0]],"terrain":[]},
    {"id":"study","chapter":"search","width":5,"height":4,"spawns":[[0,1],[0,2]],
     "terrain":[
       {"cell":[2,1],"kind":"low","label":"Overturned desk in study","visibility":"party"},
       {"cell":[4,3],"kind":"wall","label":"Hidden panel","visibility":"hidden"}
     ]}
  ],
  "edges": [{"id":"door","source":"hall","destination":"study"}],
  "creatures": [{"id":"lookout","hp":8,"ac":12}],
  "encounters": [{"id":"watch","trigger":"entry","creature":"lookout","cell":[4,1]}],
  "checks": [{"id":"inspect","location":"study","skill":"investigation","target":"Desk","dc":14}],
  "triggers": [
    {"id":"entry","location":"study","event":"enter","check":null,"objective":"find"},
    {"id":"open","location":"study","event":"success","check":"inspect","objective":"find"}
  ],
  "objectives": [{"id":"find","text":"Recover the chart."}],
  "secrets": [{"id":"clue","trigger":"open","text":"A brass key lies beneath the blotter."}],
  "rewards": [{"id":"prize","trigger":"open","label":"Ivory token","quantity":2}]
}
```

## Format and limits

- Use format `adventure`, UTF-8 JSON, up to 65,536 bytes, MIME
  `application/json` and a lowercase `.json` extension. All example fields
  and arrays are required. Use empty arrays for unused categories.
  [Intake](../ai_dm/ingestion.py) rejects malformed JSON, duplicate keys,
  unknown fields, incorrect types, excess depth (over six levels) and
  excessive structural punctuation. Edition must match the declared
  campaign edition (`2014` or `2024`). Use a new file for corrections.
  M4 paged JSON, PDF and prose extraction cannot produce this graph.
- The [schema and reference checks](../ai_dm/adventure.py) accept up to
  64 nodes across all categories, including 1–8 chapters. IDs begin with
  a lowercase ASCII letter followed by up to 23 lowercase letters, digits
  or hyphens. They are unique across the graph. Text and labels begin with
  a letter and allow up to 120 ASCII letters, digits, spaces and the
  punctuation `'.!?,-`. Labels are inert. Only exact local IDs can satisfy
  a reference. Names, other jobs, a default latest version and external
  book references cannot supply missing nodes.
- Chapters start in a member location. Edges are directed. The five-foot
  [ground-v1 grid](../ai_dm/spatial.py) uses zero-based cells and 1–64
  squares on each axis. Each location has 1–12 party spawns and up to 256
  terrain cells of kind `low`, `high`, `wall`, `glass`, `smoke` or `rough`,
  labelled `party` or `hidden`. All possible occupants together must fit
  the 24-piece grid limit without collisions, impassable or out-of-bounds
  placements. Visibility metadata never publishes a map.
- An encounter places one local creature (1–999 HP and 1–30 AC) at the
  trigger's location. Every trigger names an objective and location.
  Entry uses a null check. Success requires an Investigation or Perception
  check in that room with DC 1–30. Secrets and descriptive rewards
  (quantity 1–100) name their trigger. Validation checks references and
  placements only. It cannot prove that a route or objective is playable.
  [M5.2](M5_WORLD.md#example-changes) adds elapsed triggers and limited play. Setup does not execute triggers or grant rewards.

## Recovery and storage

Use `/avrae-setup instruction:clear adventure VERSION` and **Clear selection**
to return to no template. To restore an earlier selection, activate its exact
approved version, chapter and ordered party again. Record these privately
before switching. Clearing requires the current version and remains possible
if an original is unavailable. Reactivation requires the protected original
and unchanged declaration. Stop using content if rights lapse. Restore the
database and protected volume together. Never repair a version by editing a
digest, replaying a pending interaction or copying a graph between campaigns.

The [service](../ai_dm/database/adventures.py) reopens and verifies original
bytes outside transactions. It compares the scoped job and immutable approval
again inside the transaction. The [additive v1 indexes](../ai_dm/database/schema.py)
protect `dm_adventure_templates` and `dm_adventure_changes`. Existing campaigns
default to no selection. Each switch updates only `dm_campaigns.adventure` and
the revision, with a compare-and-swap and an append-only audit in the same
transaction. Keep receipts, switches, original jobs and protected bytes.
Clear the selection before reverting to older code that cannot read the new
field. An older strict reader also requires a compatible backup or reviewed
migration of the additive fields and adventure jobs. No cleanup or destructive
downgrade is provided.

The immutable template and selection remain separate from [mutable world state](M5_WORLD.md).
After play starts, reactivation of that version requires the same chapter
and ordered party. Clearing preserves progress. Live Discord and production
recovery remain unverified.

## Evidence

| Criteria | Automated checks |
| --- | --- |
| T26, A01 | [Graph and attachment tests](../tests/unit/managed_adventure_test.py) cover strict parsing, edition, reference types, missing and ambiguous IDs, collisions, half cover, immutable records and old campaign reads. |
| T26, A01, S01, S04 | [Registered setup scenario](../tests/selfhost/persistence.py#L6024) imports the example, rejects a dangling edge, corrects by restaging, approves and confirms the exact start. It exercises other hosts, delegates, players, matching same-guild channels, stale controls, altered rights, missing originals, concurrent retries and transaction failure. |
| T26, A01, S07, S08 | [Mixed-pack scenario](../tests/selfhost/persistence.py#L6511) compares actual M4 manifests, spell and item pins, equipment, quantities, charges, journals and sheets. It repeats private counts, blocks switching during a pending reaction, restarts and clears and restores the same start. |

With the [repository Python 3.10 environment and disposable local services](M1_PERSISTENCE.md#reproduction-and-evidence),
run the following from the checkout. The native probe uses mocked Discord
and restarts the bot, MongoDB replica set and empty Redis.

```sh
python -m unittest tests.unit.managed_adventure_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

To reproduce the M4 release and T26–T28 scenarios on both sides of a
restart, append `--adventure` to the native command. This additional probe
uses the same registered interactions, stores and assertions. The default
command continues to run every scenario including PDF intake and CLI checks.

Use the [test guide](../tests/README.md) with isolated loopback services for
`python -m pytest -m "not gamedata" tests/`. See the draft PR for actual
results and environment limitations.
