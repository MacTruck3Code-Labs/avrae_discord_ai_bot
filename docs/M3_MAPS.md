# M3.2a · Local battle maps (#50)

In an opted-in [ground encounter](M3_SPATIAL.md), the last linked PC to
associate opens the encounter for map display. The party gets an opening
PNG in the campaign channel. After a visible move changes the map, the
existing movement sentence carries the updated attachment. A separate
attack still requires its own action. A rejected move changes neither the
board nor the map.

Use `/avrae-dm action:Show the battle map` for a private copy of the same
party view. The exact local phrase accepts a final period. It consumes
no movement, dice, action, charge, model call or database write. A repeat
reads the current view again. There is no map editor or new command.
Administration remains on `/avrae-setup`.

## Trusted display contract

Provision the optional `Encounter.party_map` with the encounter. The
[synthetic desk fixture](../tests/selfhost/persistence.py) uses the
following explicit window in the larger 24 by 16 mechanical grid.

```python
dict(
    version="party-v1",
    origin=(0, 2),
    rows=[".........."] * 4 + [".....D...."] + [".........."] * 6,
    markers=[
        dict(actor="same", label="Attacker"),
        dict(actor="friend", label="Ally"),
        dict(actor="aim", label="Goblin"),
    ],
)
```

* The origin is the upper left. Equal-length rows explicitly bound a
  window of up to 10 columns by 13 rows. X increases east and Y south.
  One square spans five feet. No auto-fit, padding with inferred ground,
  line overlays or off-screen indicators.
* A space masks a square. A dot explicitly marks known open ground.
  Use D for an overturned desk, L for another low obstacle, H for a high
  obstacle, # for a wall, = for glass, ~ for smoke and ^ for rough ground.
  Only author verified party facts. Never encode a trap or secret door.
  A hidden cell's contents are ignored. Disagreement between a disclosed
  cell and `ground-v1`, missing geometry, invalid chart, missing public
  policy or a private override disables the map. Gameplay keeps its
  existing validation and private and public result paths.
* List approved markers in display order. Only the three labels shown
  above are supported. All linked PCs remain required observers. Each
  must have a PC marker, a positively visible seat and a charted cell.
  They must also be mutually visible along fully charted paths. When
  an observer cannot be published, the map shows verified terrain only.
  This prevents private movement from revealing itself through other
  tokens appearing, disappearing or changing letters.
* The goblin must be the same unambiguous visible subject in every view.
  For each sight check, both endpoints and every cell touched by the
  engine's ray must be known, including both sides of corner contacts.
  Only then can the engine confirm sight. Masking a square between the
  attacker and goblin can therefore hide the goblin while leaving both
  PCs visible. Changing the masked terrain cannot toggle that marker.
  Omitted pieces leave no gaps in lettering. Up to eight visible tokens
  fit the mobile layout. The grid, roster and stats stay private.
* [Projection](../ai_dm/party_map.py) returns only public bounds, tiles
  and labeled token coordinates. [Pillow](../ai_dm/map_png.py) draws
  original shapes with its bundled font on a worker thread. The file
  has a constant name, no added metadata and an accessible description
  with up to four coordinates per terrain kind plus a count of any
  remainder. No native notes, hosted assets, external renderer, cache,
  dependency, migration, index or ADR change.

## Delivery and recovery

The [store](../ai_dm/database/store.py) and [transport](../ai_dm/map_delivery.py)
verify the current campaign route, owner, associated seats, edition,
encounter, revision and filtered view again after rendering. A failed
render or three-second timeout uses the same checks for text. A revoked
or changed view cannot supply even a text fallback. If only a marker is
revoked, an independently authorized movement sentence can still post.

Movement uses the existing party outbox and committed path. A loop or
off-window step with identical party facts gets no new image. A queued
move can recover once through the matching interaction after restart.
An older revision cannot send. A private delivery failure never redirects
the private reply to the party.

M3.2 has no terrain-writing gameplay action. A trusted world writer must
capture the prior scoped `Store.map_snapshot`, commit the grid, chart and
next campaign revision together, then dispatch `party_terrain_commit` with
the originating interaction, freshly authorized grant and prior snapshot.
The registered listener compares consecutive public projections. An
internal revision, hidden move or unrevealed obstacle alone causes no
post. The synthetic harness simulates that producer. There is no polling
or automatic interpretation of arbitrary database edits.

Opening and terrain notifications claim a separate public outbox row
with action `map:<revision>` and the encounter ID as its phase. Preserve
the outbox with the other campaign collections. These optional sends
claim directly into `sending` after commit. A crash before a claim can
miss a notification. Reconcile interrupted `sending` and `uncertain`
records manually. Never replay mechanics or resend an ambiguous message.
Request a fresh private view to recover a missing image. MongoDB and
Discord cannot commit atomically. A change after the final read can still
overlap a send, and the bot cannot retract an already delivered image.

## T37 evidence

With Python 3.10, installed project requirements and
[disposable native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence),
run from the repository root.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

[MapTests](../tests/unit/managed_map_test.py) checks projection,
unmapped cells, private and unknown visibility, unsupported geometry,
terrain symbols and PNG equality. [map_checks](../tests/selfhost/persistence.py)
exercises the registered command, terrain listener and actual disnake file
bytes with mocked Discord and provider, authenticated disposable services
and a process restart. It covers duplicate, stale and uncertain sends,
late revocation, render failure, and two campaigns sharing player, PC,
encounter and interaction IDs.

[map_sight_checks](../tests/selfhost/persistence.py) changes a masked
square at (3, 6) from rough ground to a wall and relocates a private
ally from (1, 12) to (8, 12) behind a masked wall. Both changes reverse
after restart. A third scenario moves the hidden attacker through the
registered callback and retries the original interaction after restart.
Each case compares the peer's requested PNG, filename, description and
filtered view with the opening projection and checks for extra party
posts and outbox records.

At 360 pixels wide, check the A circle moving from (2, 6) to (5, 3),
B at (1, 12), the desk at (5, 6) and the C diamond at (6, 6).
The separate attack receipts confirm the engine changes from 20 feet
with half cover to 15 feet with none. No attack statistics appear in
the attachment. Live Discord, a production terrain writer, reactions,
deployment and human approval remain outside this test.
