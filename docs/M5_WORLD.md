# M5.2 · Play and resume a synthetic adventure

Refs #26. A selected player starts play with `/avrae-dm action:Begin the adventure`.
The first use creates a shared world for that campaign and approved version.
Subsequent uses privately show the current room, time and that character's
discoveries. The host can check the pinned starting point via
`/avrae-setup instruction:show adventures`. It stays fixed when players travel.

## Prepare two headless campaigns

1. Use the [reservation and setup procedure](M4_SETUP.md#prepare-a-channel)
   twice with the same guild and host but **distinct channel and campaign IDs**.
   Confirm each campaign with edition `2014`, party `11,22`, timeout `pause`
   and manifest `empty`. Book [activation and rollback](M4_RELEASES.md)
   remain independent. For the example below select `22,11` so the second
   member of the roster gets the first spawn.
2. Use the [tower example](M5_ADVENTURES.md#synthetic-example) with the
   changes below. Save it outside Git. In **each** channel, stage the same
   synthetic JSON with `/avrae-setup instruction:stage 2014 adventure tower local-processing host-record`,
   review `review adventure JOB` including all pages, and press **Approve template**.
   Use only material you may process locally and share with Discord. Compare the
   original hash and take the exact version from that channel's receipt.
   The jobs and approvals are scoped, so the two versions differ.
3. Run `/avrae-setup instruction:activate adventure VERSION search 22,11`.
   Check `study`, party order and book selection before pressing **Activate template**.
   This selects a start without moving the party, creating characters or granting items.
4. Trusted local test setup must supply an owned, staged Avrae sheet for each player
   in the campaign. Each owner then uses `/avrae-dm action:associate my character`.
   All selected owners must associate before play. An unselected owner cannot enter
   this world. Use a campaign without a separately provisioned static scene or combat.
   A pending action also blocks world play and switching.
5. For the offering, the acting PC needs one owned stack of kind `consumable` with
   definition `ration` pinned to the current book selection. The [registered probe](../tests/selfhost/persistence.py#L6358)
   demonstrates trusted `_insert_play_state` staging and internal `change_inventory`
   claims using three rations, 17 arrows and a partially charged lamp. It also
   supplies an unselected owner and activates an approved M4 supplement before
   staging gear. These fixtures supply no adventure approval, selection, world
   state or player decisions. Reservations, sheets, gear and initial claims have
   no new Discord provisioning path.

### Example changes

In the tower JSON replace the hall's `spawns` with `[[0,0],[0,1]]`.
Append the following objects to the named arrays. Leave the existing entries
intact. The [exact combined example](../tests/selfhost/persistence.py#L6211)
is also available as `world_adventure()`.

| Array | Additional object |
| --- | --- |
| Hall `terrain` | `{"cell":[1,0],"kind":"low","label":"Copper disc","visibility":"party"}` |
| Study `terrain` | `{"cell":[3,2],"kind":"low","label":"Painted astrolabe","visibility":"party"}` |
| `edges` | `{"id":"stairs","source":"study","destination":"hall"}` |
| `triggers` | `{"id":"bell","location":"study","event":"elapsed","minute":10,"check":null,"objective":"depart"}` |
| `objectives` | `{"id":"depart","text":"Leave before dusk."}` |
| `secrets` | `{"id":"sound","trigger":"bell","text":"You hear the distant bell."}` |

## Play through the registered command

### With the offline tool provider

Use the existing [coordinator injection](M5_ACTION_COORDINATOR.md#player-flow)
with a synthetic chat transport. After starting, describe one request to
`/avrae-dm`. For example, “I follow the tool marks on whatever is closest to
my feet.” The [registered test](../tests/selfhost/persistence.py#L6228)
scripts a nearest-subject policy. A different request can use the same
tools. The server never interprets that text as an object ID.

1. `location` lists visible subjects and distances in the current saved room.
   `adventure` accepts its opaque location reference and returns observable
   labels and cells, elapsed minutes and the status of a single door when
   known. No destination, other room, hidden terrain or template ID is sent.
2. `context` uses an issued subject reference. `history` and focused
   context can include up to eight current, earned inspection clues for
   this character. The complete discovery ledger stays in the save.
3. `rules` searches the scoped player catalog by ID or title words.
   The exact offline lookup `Find rules about investigation` uses the same
   visibility boundary. A citation with source `adventure` is the approved
   **scene check**, scoped to one visible cell and skill. Page 1 denotes
   the single JSON original. The room version derives from the scoped
   approval and location. The approved DC, internal IDs and resolution
   stay server-side. Game rules come separately from the selected M4
   publications, checked against the campaign manifest and catalog digest.
   Their exclusions, visibility, target kinds and precedence still apply.
   M4 currently imports host-only shelf checks. They cannot authorize or
   override an arbitrary object inspection. There is no new general rule
   importer or discretionary ruling mechanism here.
4. `legal_actions` offers exact inspections after Avrae preflight.
   `group="world"` lists available room operations with their costs.
   The offering refers to the same eligible stack as `inventory`. Only
   issued references in the current exchange can reach review. Read the
   private target and cost, then use **Confirm action** or **Cancel**.
   A review expires after two minutes or restart. Preview and questions
   cannot spend. On a failed private review, submit a fresh request.

The [room projection](../ai_dm/world_scene.py) is built from the verified
save each time. No world copy is inserted into `dm_scenes`. Version 1
uses short text targets. An approved check must identify a unique party
feature in that room by a case-insensitive, space-delimited whole phrase
of its label. A hidden namesake blocks the binding too. Prefer the entire label. The feature must have a direct
sight line from the PC's assigned spawn. Multiple bindings, unmatched
targets or no applicable check give no option. With a visible ambiguous
target, clarify the request or correct the module before proceeding.
Visual inspection is free of combat action costs and consumes one world
minute. The supported skills are Investigation and Perception. No reach,
tool use or other physical interaction is inferred.

### Default offline commands

The normal bootstrap has no provider. Use these exact `action` examples
for manual synthetic checks. An optional prefix `I ` and final period work.
With the coordinator injected, begin remains explicit. Other room requests
can use ordinary language and require confirmation for mutations.

| Player action | Result |
| --- | --- |
| `Begin the adventure` | Enter the selected chapter's starting room once at minute zero. The party uses spawn cells in the selected order. Later calls resume privately. |
| `Look around` | Read the room ID, elapsed minutes, your spawn, door state, party terrain and your own discoveries. No roll or write. |
| `Leave a ration as a peace offering` | Spend exactly one owned ration. Record this choice and mark the current encounter contacts as having received an offering. Once per room. |
| `Search the desk` or `Inspect the desk` | The entire target after `Search the` or `Inspect the` must match the authored check target. The same exact-instance preflight and detached Avrae roll apply. Legacy bookshelf and door commands retain their static handlers offline. A failed check can be tried again. A success is final for this world. |
| `Wait ten minutes` | Advance the world clock ten minutes. In the study, crossing minute ten triggers the example bell and adds the departure objective. |
| `Open the door` | Open the room's single directed exit. Opening it again changes nothing. |
| `Go through the door` | Travel as a party through that open exit. The destination must have enough spawns. The return edge has its own door. |

In the first channel leave the offering, inspect the desk, wait, open the door
and travel. In the second, begin and open the door only. Restart and use
`Look around` in both. Expect the hall and the study respectively, different
clocks and different ration balances. Only the successful searcher knows the
brass key clue. Return via the hall door and wait again. No second bell event,
fresh reward, new lookout or automatic resource recovery occurs.

Opening, crossing, searching and leaving an offering each take one in-world
minute. No wall-clock time accrues. An `elapsed` trigger requires a null
check and an integer `minute` from 1 through 525600. It fires on the first
committed action ending in its room at or past that absolute minute, including
late entry. Entry, elapsed and check-success triggers each fire once by ID.
They activate objective IDs, record triggered encounters and their NPC
relationships, reserve descriptive loot quantities and assign discoveries
to the acting character. There is no automated dialogue, initiative, combat
spawn, item grant, objective completion, arbitrary deviation or script interpreter.

The actor gets a private mechanical result. A separate fixed description of
the observable action goes to the originating guild channel. No roll, private
clue, hidden feature, relationship, resource balance or reward text goes there.
Read-only views label prior discoveries separately. Long room reports omit
excess lines. This is room travel and visual inspection only. It does not
implement free movement, branch selection among multiple exits, locks or
a new battle map.

## Switching, reset and recovery

- Clearing with `clear adventure VERSION` suspends play. Reselect the **exact**
  version, starting chapter and ordered party to resume. After the first
  successful start, an incompatible start for that version is refused.
  A different approved version has separate progress. Restoring the first
  version restores its world. Character sheets and inventory remain shared
  across versions of the same campaign.
- There is no in-place reset, scripted respawn, balance refund or implicit
  migration. For a clean replay, use a new reserved campaign and separately
  approve the original there. M4 rollback changes book availability. An
  earlier item pin permits private counts but can block consumption until
  the corresponding selection is restored.
- [Persistence](../ai_dm/database/worlds.py) uses an additive [v1 index](../ai_dm/database/schema.py)
  for one `dm_worlds` record per guild, channel, campaign and template version.
  The latest matching action journal digest must agree with the save. A
  missing save with surviving history blocks play. Existing template hashes
  remain unchanged. No backfill is needed.
- Keep the original volume, jobs, approvals, switches, world records, sheets,
  inventory, journal and outbox together. Restore consistent backups only.
  The campaign revision, recorded roll or cost, save and two delivery claims
  commit in one transaction. A duplicate interaction cannot spend or roll
  again. For a confirmed proposal, the submission and confirmation IDs
  are separately reserved before execution and stay consumed even on
  transaction abort. Only committed results have journal and delivery
  rows. Use `Look around` after a lost reply. Reconcile uncertain delivery
  privately as in [M2 delivery recovery](M2_NARRATION.md). Never delete a
  save or alter its digest to recover. Older code cannot interpret the new
  journal or elapsed-trigger records. Use a compatible snapshot for rollback.
  Production recovery and live Discord remain unverified.

## Evidence

| Criteria | Reproducible checks |
| --- | --- |
| T27, A02 | [Registered two-channel scenario](../tests/selfhost/persistence.py#L6358) compares separate approved versions, ordered spawns, room, NPC relationship, loot, minutes, decisions and inventory before and after a real restart. |
| T28, A03 | [World unit tests](../tests/unit/managed_world_test.py) cover strict elapsed triggers, geometry, ambiguous exits, failed and successful checks, exact thresholds and re-entry. The registered scenario also checks duplicate and concurrent submissions, aborted writes, source selection, clear, switching and rollback. |
| T27, T28, T29 | [Registered provider transcript assertions](../tests/selfhost/persistence.py#L6228) cover revisions, owner-only reads, hidden and unearned fields, action references and stale controls. The same code runs with a sextant and Perception, then a geode and Investigation in separately approved variants. |
| T31, scoped | The [world scenario](../tests/selfhost/persistence.py#L6358) covers JSON approval, setup, association, private arrows, desk discovery, offering, clock and restart. [M4 mixed-pack checks](../tests/selfhost/persistence.py#L6792) exercise the separate spell, charged item and human reaction fixtures. These are separate campaigns. The full integrated scenario, NPC play, actual reward grants and live verification remain downstream. |

The offline test checks the following request and result sequence without
logging messages or identifiers.

| Provider request | Tool results already received | Next decision |
| --- | --- | --- |
| 1 | None | Ask for location. |
| 2 | Location | Use the nearest reference for focused context and the location reference for adventure. |
| 3 | Location, adventure, context | Request the cited rule ID and the legal action page. |
| 4 | Location, adventure, context, rules, legal actions | Join citation, observed label and target reference, then propose the matching issued option or clarify. |

The player clicks the registered control. Only then can the server claim
the revision, record the approved check, draw once and commit. A failed
transaction after drawing leaves the save unchanged. A committed success
survives switching and restart. These tests verify data flow, authority
and persistence. They establish no real model understanding, external
provider authorization or live Discord behavior.

From the checkout, use the [isolated Python 3.10 harness](M1_PERSISTENCE.md#reproduction-and-evidence).
The focused command uses real MongoDB and Redis processes, a protected temporary
volume, registered disnake callbacks and mocked Discord transport. Remove
`--adventure` for the full probe, which also requires the pinned PDF reader.

```sh
python -m unittest tests.unit.managed_world_test tests.unit.managed_adventure_test
python -m tests.selfhost.native_smoke --adventure --mongod /path/to/mongod --redis-server /path/to/redis-server
```
