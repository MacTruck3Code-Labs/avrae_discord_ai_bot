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
   definition `ration` pinned to the current book selection. The [registered probe](../tests/selfhost/persistence.py#L6224)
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
| `edges` | `{"id":"stairs","source":"study","destination":"hall"}` |
| `triggers` | `{"id":"bell","location":"study","event":"elapsed","minute":10,"check":null,"objective":"depart"}` |
| `objectives` | `{"id":"depart","text":"Leave before dusk."}` |
| `secrets` | `{"id":"sound","trigger":"bell","text":"You hear the distant bell."}` |

## Play through the registered command

Use the following phrases as the `action` of `/avrae-dm`. These are local
English matches. The optional prefix `I ` and a final period are accepted.
No provider receives the graph, an outcome or a player request on this path.

| Player action | Result |
| --- | --- |
| `Begin the adventure` | Enter the selected chapter's starting room once at minute zero. The party uses spawn cells in the selected order. Later calls resume privately. |
| `Look around` | Read the room ID, elapsed minutes, your spawn, door state, party terrain and your own discoveries. No roll or write. |
| `Leave a ration as a peace offering` | Spend exactly one owned ration. Record this choice and mark the current encounter contacts as having received an offering. Once per room. |
| `Search the desk` or `Inspect the desk` | Visually inspect from your spawn. The room must have one party feature labelled with the word “desk”, a direct sight line and one authored `Desk` check. The detached Avrae sheet supplies Investigation or Perception. A failed check can be tried again. A success is final for this world. |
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
  again. Use `Look around` after a lost reply. Reconcile uncertain delivery
  privately as in [M2 delivery recovery](M2_NARRATION.md). Never delete a
  save or alter its digest to recover. Older code cannot interpret the new
  journal or elapsed-trigger records. Use a compatible snapshot for rollback.
  Production recovery and live Discord remain unverified.

## Evidence

| Criteria | Reproducible checks |
| --- | --- |
| T27, A02 | [Registered two-channel scenario](../tests/selfhost/persistence.py#L6224) compares separate approved versions, ordered spawns, room, NPC relationship, loot, minutes, decisions and inventory before and after a real restart. |
| T28, A03 | [World unit tests](../tests/unit/managed_world_test.py) cover strict elapsed triggers, geometry, ambiguous exits, failed and successful checks, exact thresholds and re-entry. The registered scenario also checks duplicate and concurrent submissions, aborted writes, source selection, clear, switching and rollback. |
| T31, scoped | The [world scenario](../tests/selfhost/persistence.py#L6224) covers JSON approval, setup, association, private arrows, desk discovery, offering, clock and restart. [M4 mixed-pack checks](../tests/selfhost/persistence.py#L6511) exercise the separate spell, charged item and human reaction fixtures. These are separate campaigns. The full integrated scenario, NPC play, actual reward grants and live verification remain downstream. |

From the checkout, use the [isolated Python 3.10 harness](M1_PERSISTENCE.md#reproduction-and-evidence).
The focused command uses real MongoDB and Redis processes, a protected temporary
volume, registered disnake callbacks and mocked Discord transport. Remove
`--adventure` for the full probe, which also requires the pinned PDF reader.

```sh
python -m unittest tests.unit.managed_world_test tests.unit.managed_adventure_test
python -m tests.selfhost.native_smoke --adventure --mongod /path/to/mongod --redis-server /path/to/redis-server
```
