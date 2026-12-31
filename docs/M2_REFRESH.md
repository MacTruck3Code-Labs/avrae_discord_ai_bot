# M2.7 — Private D&D Beyond refresh

[Issue #42](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/42) adds T36 to
the headless profile. It uses the existing [standalone commands](M1_COMMANDS.md), detached
adapter and authenticated Mongo transactions. ADRs 0001–0004 remain unchanged.

## Player flow

1. Use your current, authorized D&D Beyond character in an Avrae installation that already
   has an updated sheet. Obtain a private v19 export from its administrator and give it to
   your campaign host outside Discord. The host verifies the exact export and stages it
   privately for **one** associated campaign PC. See the procedure below.
2. In that campaign channel, use `/avrae-dm action:Refresh my character` or
   `/avrae-dm action:Update my character from D&D Beyond`. Review the ephemeral changes,
   including the carried-over HP and remaining uses. Only changed fields appear.
   A dash means absent. Unmatched or unknown spells are reference only.
3. Choose **Confirm refresh** within two minutes or **Cancel**. Cancellation and timeout
   leave the staged update available for a fresh review. Another action, a different export
   or a restart can invalidate the buttons. Request a new review in that case.
4. If the receipt was lost, use `/avrae-dm action:Check my refresh` to check the current
   version, classes and campaign revision. Repeating association never refreshes a PC.

No additional slash command, attachment option, URL, token, player-selected ID, auto-sync,
model or public delivery participates. The host cannot press the button for another player.
Normal visible gameplay still uses [M2.6 routing](M2_NARRATION.md).

## What can be acquired offline

At [upstream ed67f417](https://github.com/avrae/avrae/tree/ed67f41739733b07e75e592bf87f44bce19b6b2f),
[SheetManager](../cogs5e/sheetManager.py) extracts a numeric ID and calls
[`BeyondSheetParser(charId).load_character(ctx, args)`](../cogs5e/sheets/beyond.py).
Its async `_get_character()` calls the configured computation service and may use an
authenticated DDB account. Upstream update starts from the active character and commits
to native storage. None of those calls are made by managed refresh.
[`Character.to_dict()`](../cogs5e/models/character.py) serializes the resulting
[`SHEET_VERSION = 19`](../cogs5e/sheets/abc.py) record with string Discord owner,
`beyond-<digits>`, `sheet_type="beyond"`, levels, stats, spellbook, actions and counters.
The native import command sets `options_v2.version`. This is an Avrae export, with no
assumption that the hosted bot offers a public export endpoint.

An authorized administrator with an existing offline Avrae database copy can produce
the UTF-8 input below. Use an explicitly authorized read-only PyMongo database handle
`archive` and a private output stream. Supply the verified owner and exact source ID
from the player's association. Do not use an active flag or a cached lookup.

```python
import json

def export_sheet(archive, owner_id, source_id, output):
    key = {"owner": str(owner_id), "upstream": source_id, "sheet_type": "beyond", "import_version": 19}
    rows = list(archive.characters.find(key, {"_id": 0}).limit(2))
    if len(rows) != 1 or any(rows[0][k] != v for k, v in key.items()):
        raise ValueError("Expected one exact match")
    output.write(json.dumps(rows[0], allow_nan=False).encode("utf-8"))
```

An existing authorized `Character` instance can instead supply the same JSON via
`json.dumps(character.to_dict(), allow_nan=False).encode("utf-8")`. No raw DDB service
response, PDF, scraped website or hosted login is accepted. Without an authorized
export this path is unavailable.

## Host review and staging

The [M1 trusted bootstrap](M1_AVRAE.md) provisions the original `LocalSheet.beyond`
binding. See [beyond_pc](../tests/selfhost/persistence.py) for a complete example.
It includes the exact upstream ID, local version, edition/release, classes, known spells,
casting values, attack/action and feature names, counter name to live ID mapping and
approved executable IDs. The player associates once. Local-only legacy PCs lack proof
of identity and stay ineligible. No inferred association or automatic migration.
Campaign provisioning accepts `level_cap` (default 20) and `allow_multiclass` (default false).

A noncaster still needs explicit `null` values for `dc`, `sab` and `spell_mod` in the
original binding and the exported spellbook. Provisioning preserves these values.
A missing field blocks association or staging. A record written by an earlier draft
with omitted fields or invalid counter IDs needs host review against the original
authorized source. Never infer missing values or reimport balances.

For each counter, the [v19 importer](../cogs5e/sheets/beyond.py) builds `live_id`
from the limited-use ID and type ID. The [native consumer](../cogs5e/models/ddbsync.py)
splits the pair and converts both parts to integers. Managed play accepts a narrower
canonical representation. Each part must be a positive ASCII decimal of at most
20 digits, without leading zeros, separated by one hyphen. Both initial binding
and refresh reject missing IDs, sentinels such as `None-2`, duplicate IDs and
malformed pairs. The exact name-to-ID map must survive refresh unchanged.

For example, a binding can include `"counter_ids":{"Arcane Recovery":"123-456"}`.
Use the same display name in the local counter and any approved `counter_gains`.
Names allow up to 128 characters, with single spaces between words. Each word
starts with an ASCII letter or digit and can also contain underscores, colons
and hyphens. Display names grant no new actions. Rule and cost identifiers
remain whitespace-free.

The offline trust boundary is the local host shell with self-host secret access. Restrict
it to the host. The CLI checks the named operator's persisted host role and campaign
twice. A Discord ID alone cannot authenticate a shell user. Never give this shell to a
player or accept a player-supplied review header.

- Verify ownership and processing rights independently. Avrae's owner field identifies
  the Discord importer, and public or transferred sheets may belong to someone else.
  Verify edition, freshness, class choices, features, prepared flags and any overrides
  against the authorized sheet. Decline ambiguous data, including forced preparation.
  Record evidence under a private `rights_ref`. A hash binds the bytes and provides no
  proof of ownership on its own.
- Review the progression rule for the pinned release. Record its ID and **positive
  capacity deltas** independently. For a same-level update use zero HP gain and empty
  maps. Supply verified feat/feature names separately because the pinned parser retains
  only some features as actions. Approve executable IDs only for exact matches to the
  closed campaign rules. Use empty lists where appropriate.
- Write one host-authored JSON line ending in a newline (at most 8192 bytes) to
  `review.jsonl`. Replace the sample digest with the SHA-256 of the exact private export
  from `sha256sum sheet.json`. Version numbers are monotone local review numbers.
  Keep both files outside Git, shell history, logs and build contexts.

```json
{"scope":{"guild_id":100000000000000001,"channel_id":95,"campaign_id":"refresh"},"owner_id":100000000000000003,"character_id":"same","rules":{"edition":"2014","release_id":"synthetic-v1"},"upstream":"beyond-123","previous_version":1,"version":2,"sha256":"0000000000000000000000000000000000000000000000000000000000000000","rights_ref":"owner-approved","progression_rule":"synthetic-level-five","hp_gain":5,"slot_gains":{"3":2},"counter_gains":{"Spark":1},"features":["Warding","Focus"],"playable":["fireball","spark_lance"]}
```

From the configured self-host project, with a trusted host ID and private paths:

```sh
cat "$PRIVATE/review.jsonl" "$PRIVATE/sheet.json" |
  docker compose -f docker-compose.selfhost.yml exec -T bot python -m ai_dm.stage_refresh "$HOST_ID"
```

[The CLI](../ai_dm/stage_refresh.py) reads through stdin and stages only a validated
projection. It does not save original bytes. Apply the host's protected retention policy
to originals, permissions evidence, backups and journal. A higher review version can
supersede a staged one. A corrected review still references the current applied version.

## Safety and coverage

- The [v19 reader](../ai_dm/integrations/beyond.py) bounds the export at 256 KiB, rejects
  duplicate keys, compares skills and saves against reconstructed Avrae values and
  discards native balances, active flags, sync, snippets, cvars and automation. It accepts
  bounded names, simple proficiencies and normal slots. Expertise, bonus/advantage
  overrides, resistances, pact slots, scripted counters, missing stable counter IDs,
  manual spell/attack overrides, ambiguous names and incompatible formats fail closed.
- The [review](../ai_dm/refresh.py) compares class maps, level, six scores and modifiers,
  proficiency, AC, HP, casting, known/prepared spells, slot and counter capacities,
  attack/action names, host-verified features and playable bindings. Oversized diffs
  fail closed. Names alone cannot grant execution. Only the existing 2014 synthetic
  Fireball (verified prepared level 3 with matching INT casting values) and Spark Lance
  (DEX and campaign counter) can be explicitly mapped. The current binding replaces
  legacy encounter preparation and known-attack lists for bound PCs. The manifest,
  geometry, turn, conditions, interrupts, components and costs still gate each action.
  Other content is reference only. No imported automation executes.
- Same-level choices or one level at a time. No class losses, unapproved multiclass,
  capacity decreases, renamed/remapped/new/deleted counters, zero HP or unresolved
  checkpoints. Proficiency must match total level. Each increase must match the
  reviewed rule exactly. Remaining HP, slots and counter values increase only by that
  capacity delta. Example: 16/18 becomes 21/23, and 1/2 becomes 2/3. Temp HP, death
  saves and coins stay local. Inventory, equipment, effects, discoveries, action economy
  and earlier journal rows are untouched.
- [Store](../ai_dm/database/store.py) adds one scoped unique index for `dm_refresh`
  through repeatable v1 initialization. Preview reads only. Confirmation recomputes the
  review, checks the actor, host, scope, version, campaign revision and pending state,
  then consumes the candidate and writes the PC, journal and private outbox atomically.
  `refresh:<preview interaction ID>/confirm` records both interactions, host, rights,
  hash, policy, release, versions, exact diff and reconciliation. Follow
  [outbox reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery) for
  uncertain delivery. No automatic resend, reroll or second application.

## Evidence

With Python 3.10 and [disposable prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence):

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

[T36 unit checks](../tests/unit/managed_refresh_test.py) exercise the pinned parser with
synthetic input at the network boundary, malformed facts, unsupported data, class policy,
same-level unpreparation and resource conservation. [T36 refresh_checks](../tests/selfhost/persistence.py)
runs the host intake and registered command with mocked Discord, simultaneous confirmations,
a racing inventory spend, rollback, private send failure, pending state, supersession,
cross-channel isolation, restart, preserved discoveries and a newly prepared cast.
The same harness runs `noncaster_checks` through Fighter association, a private
level-up and Spark Lance across restart. It removes a required casting field, feeds
the actual parser null IDs, then checks that a corrupt saved mapping blocks play
before dice or writes. With a valid mapping the attack spends only Spark and leaves
Second Wind unchanged. Unit cases also cover Arcane Recovery and invalid labels.
This extends T02/T05/T08/T09/T12 and part of T31. It does not validate real Discord,
external providers, production data, deployment or the full adventure scenario.
