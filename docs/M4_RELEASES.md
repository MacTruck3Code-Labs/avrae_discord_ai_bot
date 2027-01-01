# M4.7 · Publish and switch synthetic content

Refs #24. Headless only. The operator uses `/avrae-setup` privately in the
reserved campaign channel. Players use `/avrae-dm`. Only the current host
who owns the jobs can publish, inspect or switch their releases. Use original
synthetic material that you have permission to process locally and share
with Discord and the campaign. Confirm the evidence privately each time.
The service checks the recorded attestation and exact bytes. It cannot verify
legal rights or detect a change outside these records. Stop if rights lapse.

## Operator walkthrough

1. [Reserve the channel and create the campaign](M4_SETUP.md#prepare-a-channel).
   Choose 2014 or 2024, the party, timeout and `empty`. Keep the existing
   manifest label when editing settings later. A delegate can change only
   the timeout. Repeat setup, staging and approval independently in every
   other campaign, including channels on the same server.
2. Use [private staging](M4_INGESTION.md#setup-and-status). For the example
   below attach a UTF-8 file called `marsh.md` with
   `/avrae-setup instruction:stage 2014 md marsh local-processing host-record`.
   Replace the test rights reference with the appropriate opaque identifier.
   Copy the job ID and run [host extraction](M4_EXTRACTION.md#run-from-the-private-host-shell)
   using that job, host, scope and exact declaration. Compare the original,
   extraction and section numbers. Never include the Markdown fences.

```text
Spell: Ember Wake
Level: 3
Range-ft: 150
Text: A ribbon of light curls through the rushes.
Item: Hollow Reed
Id: rod
Charges: 2
Text: A sealed brass stem.
Rule: Silt
Id: silt
Requires: rod
DC: 15
Text: Watermark.
Rule: Rain
Requires: silt
DC: 10
Text: Silver rain.
```

3. Use `/avrae-setup instruction:review synthetic JOB`. Replace JOB with
   the 32-character ID. For this exact sample, use the following two
   instructions in sequence, each in its own setup interaction.

```text
review synthetic JOB 1=burst/8d6/pre_cast 2=conduit/1d8/hit 3=general/1d20/action 4=house/1d20/action
publish synthetic JOB 1=burst/8d6/pre_cast 2=conduit/1d8/hit 3=general/1d20/action 4=house/1d20/action
```

4. On review, check [the fixed mechanics](M4_REVIEW.md#closed-synthetic-profiles),
   source hash, revision, dependencies, trials and decision digest. Press
   **Approve selection**. On the second instruction compare those same
   identifiers and profiles before pressing **Publish release**. Save the
   full 64-character published version. This is the approval digest. The
   immutable publication includes the complete approval. Neither operation
   changes the active manifest.
5. Use `/avrae-setup instruction:activate synthetic VERSION=none`, substituting
   the exact version. Each instruction replaces the **whole** selection.
   Use `VERSION=1` to exclude the spell or `VERSION=2,3,4` to exclude the
   rod and both dependent checks. Excluding just 2 would leave a broken
   dependency and is refused. To add an independent published book, include
   both arguments, for example `activate synthetic VERSION=1 OTHER=none`.
   Keep all versions and section numbers in your private records.
6. Compare campaign, edition, revision, current and proposed versions,
   exclusions and compatibility warnings. **Activate and retain pins**
   explicitly keeps existing sheet and item versions. **Cancel** discards
   the proposal. Controls expire after two minutes. Confirmation authorizes
   players to use eligible spell and item mechanics and privately look up
   their synthetic citations. Rule checks stay host-only. Approval details,
   raw text, rights references, gear and sheet data never go to the party.
   Inspect a check privately with `/avrae-setup instruction:Find rules about Rain`.
7. Reopen `/avrae-setup instruction:releases synthetic` for the active
   selection, five recent publications and five recent changes. Keep the
   **campaign revision** of each switch. To restore its exact selection,
   use `/avrae-setup instruction:rollback synthetic REV` and **Roll back and
   retain pins**. Use 0 for the original empty state. A rollback is a new
   revision. It never rewinds HP, turn budgets, items, charge expenditure,
   recharge events, character updates, dice or history.

## Reaching playable state

Creation and activation alone leave a new campaign without PCs, equipment
or an encounter. **There is no general operator enrollment, encounter or
item grant command.** To exercise the playable example use the disposable
native probe below. Its [registered scenario](../tests/selfhost/persistence.py#L5975)
performs the steps above in channels 63001 and 63002, then a
[trusted fixture](../tests/selfhost/persistence.py#L5896) reads the active
publication back. It uses the same insert-only checks as campaign bootstrap
to supply local PC ownership, preparation, training, a patrol, grid, schedule
and loot offers. It stages a reserve Beyond owner in 63001. No release, approval
or campaign pin comes from that fixture.

The owners use `/avrae-dm action:associate my character`. The harness separately
claims, equips and attunes the offered rod via the existing inventory service.
Only then does the player cast `I cast Ember Wake at the goblin.` in 63001 or
use `I use my Hollow Reed on my sparring partner.` in 63002 through
`/avrae-dm action:`. After restart the responder uses `Check my reaction`
and declines Counterspell or accepts Shield. Only observable outcomes and
a neutral waiting notice go to the originating party. The existing delivery
path rechecks scope and visibility. The owners receive mechanics privately.
Ending both turns in 63002 consumes the round-two spring marker and restores
one charge. Reopening a manifest never recreates that marker.

[Refresh](M2_REFRESH.md) requires the exact rules pin. Every switch
invalidates earlier controls. A mismatched export or sheet stays blocked
until its original compatible manifest is restored and the owner reviews
again. A gear instance retains its original activation and package version.
Only an enabled matching recipe can spend or recharge it. Generic inventory
updates cannot change a historical pin.

### Checking a mixed pack

Ask `/avrae-dm action:How many arrows do I have?` or
`/avrae-dm action:Count my torches` before and after a switch. The private
answer includes owned stacks inside nested containers. Unclaimed offers,
other owners and other channels are excluded. No roll or journal entry is
needed. The [inventory reader](../ai_dm/database/inventory.py) checks each
distinct earlier rules pin against the same campaign's activation history,
including a recorded transition from the initial empty manifest. Missing
history or an invalid container graph blocks the read. Keep the audit with
the inventory and investigate those records together. Never rewrite a pin
or reissue an item to recover a count.

The [mixed-pack probe](../tests/selfhost/persistence.py#L6075) uses the
existing internal inventory service to claim, pack, transfer and consume
ordinary items alongside the equipped rod. After those operations the first
owner has 12 arrows and 3 torches in channel 63001, and 17 arrows and 5
torches in 63002. The second owner has 2 arrows and no torches in each.
The harness checks those values through restart, exclusions and rollback.
There is no general container browser or player inventory editor.

The [charge checks](../ai_dm/database/automation.py) separately require the
original published package and an enabled matching conduit both when acquired
and now. Excluding only the spell keeps the rod usable. Excluding the rod or
switching to a different package with the same rod name leaves it in the
pack without permission to spend or recharge. In 63002 the first shot leaves
one charge, the scheduled turn restores one and a second shot leaves one.
Retries and rollback preserve that last balance and the consumed turn.

### Reading the gear warning

The private switch preview and the saved `migration.incompatible_gear`
flag use the same campaign check. An item counts as imported gear only when
its package version and definition ID identify a conduit enabled under its
original activation. An ordinary tool can have charges and an equipment slot
without triggering the warning. Excluding a spell while keeping the rod
enabled also leaves the flag clear.

The warning appears if the proposed manifest omits an imported conduit,
excludes it or substitutes a different package. Rolling back to empty
therefore warns when the campaign has an imported rod. Reinstating its
compatible package clears the warning for that switch. Earlier audits,
ownership and balances stay unchanged. The warning concerns content
compatibility only. Equipment, attunement and payment checks still apply.

## Authority, limits and recovery

- The [release service](../ai_dm/database/releases.py) uses the same
  [review snapshot](../ai_dm/database/review.py) for preview and commit.
  It reopens protected bytes before the transaction, reproduces extraction,
  and checks the stored job, index, conflicts, corrections, selection and
  approval inside it. Same-name conflicts within an edition remain blocked.
  Different editions never share lookup, approvals or versions. A correction
  supersedes an approval for new switches, including rollback. It cannot
  rewrite an existing publication or change the running manifest implicitly.
- The [projection](../ai_dm/releases.py) accepts up to three distinct
  sources from this host and scope, with at most one enabled automation
  package and one check per layer. The latter limits reflect the existing
  single meadow encounter and shelf target. Use 512 ASCII characters or
  fewer. No cross-job dependencies. Every retained section needs its full
  dependency closure. Omit a book to disable it. No partial empty book,
  default latest version, edition conversion or imported NPC migration.
  A switch cannot substitute a sentry in an existing encounter.
- [Additive v1 indexes](../ai_dm/database/schema.py) protect
  `dm_content_releases` and `dm_content_changes`. A campaign content
  fence serializes publication with extraction, decisions and interruptions.
  Activation and rollback compare the campaign revision, require no pending
  or held action, and update the manifest, scene views, turn rules and
  append-only audit in one snapshot transaction. The audit includes host,
  both interactions, time, before and after, revision and explicit retention
  decision. Each checkpoint retains its own rules pin. Resolve outstanding
  [reactions](M3_REACTIONS.md) before making changes.
- After a lost reply or competing update, check status. Repeating the exact
  publication or current activation returns its state without another write.
  Restart drops outstanding controls. Reopen the preview after a conflict.
  Do not edit hashes, clear a pending pointer or replay an action. Recheck
  delivery using [outbox recovery](M1_PERSISTENCE.md#commit-deduplication-and-recovery).
  A final authorization check cannot recall a Discord send already in flight.
- Use `retention synthetic VERSION` for a private check of activation
  references, matching instances and automation checkpoints. Published
  versions remain protected even at zero counts. Keep decisions, publications,
  activation history, journals, inventory, sheets, original bytes, indexes
  and extraction records together in [protected backups](M4_INGESTION.md#durability-and-recovery).
  Only retain-or-cancel is supported. Incompatible pins need a separate
  authorized migration before they can be repointed. No destructive migration,
  deletion, automatic cleanup, restore verification or real user data.

## Evidence

| Criteria | Reproducible checks |
| --- | --- |
| T08, G02, T24, T25, S07, S08 | [Mixed packs](#checking-a-mixed-pack) cover private counts, multiple owners, compatible payment and recharge, restart, duplicate actions and two rollbacks. [Unit regressions](../tests/unit/managed_releases_test.py) reject invalid scope, missing audit, orphaned contents and recharge under excluded or incompatible recipes. |
| T23, T24, S05, S08 | [Registered previews and audits](../tests/selfhost/persistence.py#L6111) compare the warning with each saved flag for a [local tool alone](../tests/selfhost/persistence.py#L6231), mixed packs, exclusions, incompatible packages, empty rollback and reinstatement. [Identity checks](../tests/unit/managed_releases_test.py#L171) cover partial matches and originally excluded recipes. |
| T22, S04 | [Registered setup](../tests/selfhost/persistence.py#L5975) covers duplicate staging, missing approval and publication, stale originals, superseded corrections, lost replies, duplicate controls and failure of the final audit insert. [Earlier review tests](M4_REVIEW.md#evidence) cover rights drift and extraction consistency. |
| T23, S05 | [Release policy](../tests/unit/managed_releases_test.py) and the same probe check host ownership, forged and cross-channel controls, undelivered and copied reviews, exclusion closure, two enabled books, concurrent confirmations and pending locks. |
| T24, S06, S08 | Both editions use identical names, player and instance IDs. The probe verifies independent versions, blocked superseded rollback, protected references, explicit retention, empty rollback, original bytes and unchanged journals, budgets and balances. |
| T14, T16, T25, S07, T36, T37 | The same registered path covers private choices, blast and miss, exact costs, scheduled recharge, map delivery, refresh denial and recovery. [Existing reactions](M3_REACTIONS.md#evidence), [maps](M3_MAPS.md#t37-evidence) and [import scenarios](M4_AUTOMATION.md#evidence) include visibility changes and revocation. |

Run with the repository Python 3.10 environment and disposable authenticated
[local services](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

See the draft PR for exact revisions, checks and skips. Discord and providers
are mocked. No dependency, parser isolation, credential, deployment, rights
policy or adventure change. ADRs 0001–0005 retain their existing scope.
