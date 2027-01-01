# Private content review and approval

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

Refs #23. This headless workflow accepts **synthetic fixtures only**. Approval
records a host decision. It leaves the campaign, empty manifest, gameplay,
inventory and player delivery untouched. Publication, activation, exclusions
and rollback use [separate setup confirmations](M4_RELEASES.md). No new role, provider, dependency or service.

## Review through /avrae-setup

1. In the [configured campaign channel](M4_SETUP.md), use the existing host
   account that [staged the job](M4_INGESTION.md). Check the exact original,
   rights and retention record privately. Run [extract on the host](M4_EXTRACTION.md)
   with the original declaration. Record the job ID from **Import status**.
   An extraction or a digest alone gives no authority.
2. Only use data you may process locally **and share with Discord**. The
   `synthetic` instruction is your explicit declaration. The bot checks the
   stored local-processing attestation and edition. It cannot independently
   verify authorship or rights. Keep local-only jobs off this path. Stop
   if rights lapse. Never paste a book, private evidence or source instructions
   into the command.
3. Run `/avrae-setup instruction:review synthetic JOB` with the 32-character
   job ID. Inspect up to five sections per page. For the next page append
   `page 2`. Compare section number, page, starting line, safe title and facts
   with the private CLI. Missing numbers show as `?`. The response omits body
   text, unsafe names, file paths, private rights references and raw errors.
   It shows up to three warning codes per row and counts any additional ones.
4. Propose the exact set with **one explicit profile per section**, including
   every direct and indirect requirement. For example, if section 1 is a spell,
   2 an item and 4 a rule requiring that item, enter
   `/avrae-setup instruction:review synthetic JOB 1=burst/8d6/pre_cast 2=conduit/1d8/hit 4=house/1d20/action`.
   Check the source SHA-256, revision, complete selection, dependency section
   numbers, mechanics, simulation outcomes and decision SHA-256. The profiles
   below define all fixed parameters. A different set or profile needs its own
   review. Keep the instruction and hashes in your private operator records.
5. Select **Approve selection** within two minutes or **Cancel**. A successful
   receipt says **Approved · not active**. Repeat the same instruction to
   retrieve that receipt. Neither typing an approval nor submitting a hash
   can replace the button. No content control exists on `/avrae-dm`.

**Unselected** means no host profile was requested for a potentially usable
row. **Unsupported** covers unknown source fields, unavailable kinds or
mechanics. **Rejected** includes incomplete facts, conflicts, unsafe dice,
wrong timing, failed simulations and missing dependencies. **Validated**
means the profile passed isolated checks. A mixed request can show successful
trials but has no approval button. Submit a smaller valid set explicitly.
A new same-name extraction can block a pending review. Resolve provenance
privately. No automatic winner or silent exclusion.

## Correct a number

For revision 0, `/avrae-setup instruction:correct synthetic JOB 0 2.charges=3`
proposes a change to section 2. Verify the old and new values and choose
**Save correction**. Reopen review for revision 1. This creates a new
hash linked to the previous revision. It grants no approval and invalidates
earlier controls. The original bytes, extraction, source positions, candidate
IDs, original facts, earlier corrections and earlier decisions stay intact.
The extraction CLI continues to show original values.

Up to 32 edits per job, one numeric field at a time, within the
[extraction bounds](M4_EXTRACTION.md#supported-labelled-profile). Supported
fields are `level`, `range_ft`, `charges`, `hp`, `ac` and `dc`. A missing or
out-of-range value can be supplied. Duplicate fields, Pack entries, renames,
references, unknown automation and declarations cannot be repaired this way.
A correction may still leave other errors. It never clears an unrelated
warning. The service recomputes dependency blocks.

## Closed synthetic profiles

The host authors the mapping. Names, prose and model output supply no effect.
Use at most five sections, one per profile, in a 512-character ASCII
instruction. Dice and timing must match literally. There is no expression
evaluator, custom trigger or script. Package recipes retain the
[M4.4 restrictions](M4_AUTOMATION.md#playable-profiles), including independent
leaf candidates. The rule profiles can require other rules or recipes within
the same job. No cross-job references, cycles or unreviewed dependencies.

| Profile | Fixed mechanics and isolated evidence |
| --- | --- |
| `burst/8d6/pre_cast` | Level 3, range 150 feet, target aim, 20-foot fire burst and Dexterity half. Edition selects the 2014 or 2024 graph and slot policy. Eight threes against a successful save produce 12 damage and 18 HP remaining. |
| `conduit/1d8/hit` | Positive capacity, equipped attuned hand slot, target friend at up to 60 feet, lightning, one charge and no sheet counter. Attack 16 hits for 6. Check the remaining balance and restore one at the spring marker on same's round 2 turn start, capped at capacity. |
| `sentry/1d8/turn` | Patrol finesse attack, NPC aim after same, aware, press same aggressively, speed 10, reach 5, Dexterity save +3, no special defenses, hazard or affinity. Apply six piercing damage to a detached patrol actor and check remaining HP. |
| `general/1d20/action`, `house/1d20/action`, `supplement/1d20/action` | Named bookshelf Investigation check within five feet, DC 1–99. Check a fixed total of 12 against each DC and resolve [rule precedence](M4_RULES.md#which-rule-applies). No interrupt or discovery grant. |

The [trials](../ai_dm/rehearsal.py) validate deterministic mechanical results
using existing receipt, inventory and detached Avrae types. These are bounded
examples, not an entire encounter. The meadow profile uses symbolic test
seats `same`, `friend` and target `aim`. No character, boss, board, slot,
gear or event is provisioned. The [existing patrol scenarios](M4_AUTOMATION.md#evidence)
separately test real headless interrupt sequences. No publisher or SRD
material, new parser or external extraction. [ADR 0005](decisions/0005-pdf-intake.md)
and its pypdf 7.4.2 isolation, limits and refusal behavior remain unchanged.

## Storage and recovery

- [Validation](../ai_dm/content_review.py) binds the full staged job including
  owner, campaign, edition, declaration, original hash and parser, correction
  chain, ordered choices, original and effective records, dependency IDs,
  visibility, compiled package, rule definitions and trials. The proposal
  produces a candidate version. The decision hash covers the compiled result.
  The approval audit separately records host, campaign revision, review and
  confirmation interactions and time. Hashes are consistency checks.
- [Setup](../ai_dm/content_views.py) uses only ephemeral delivery. A delegate,
  another host, player, wrong channel, pending decision, stale grant or failed
  private delivery cannot authorize the operation. Revocation after the last
  read cannot recall a sent message. A lost response after commit may leave a
  valid decision. Reopen the exact review. Check the current revision before
  resubmitting a correction. Never edit stored digests or fabricate receipts.
- [The service](../ai_dm/database/review.py) reopens the protected bytes,
  reproduces the extraction and compares the snapshot and index. It rechecks
  current scope, ownership, conflicts, corrections and the exact review in
  a transaction. A restart drops outstanding controls. Durable decisions
  survive. The release service reuses the same snapshot checks as
  `ContentService.approved` to revalidate each full selection.
  Its package has no activation pin. `Decision.check_catalog()` derives
  host-only [M4.5 citations](M4_RULES.md) and scoped audits from the receipt.
  A stale or superseded approval remains historical and cannot pass that read.
- [Additive v1 migration](../ai_dm/database/schema.py) indexes private
  `dm_content_decisions` by scope, owner, job and digest, with unique correction
  revisions and scoped interactions. `dm_content_epochs` serializes concurrent
  setup changes, new extractions and decisions per campaign. Include both
  collections with [Mongo and protected originals](M4_INGESTION.md#durability-and-recovery).
  After a conflict or failure verify the stored status and reopen. No queue,
  automated deletion, backup restore verification or public fallback.

## Evidence

| Acceptance | Automated checks |
| --- | --- |
| T21, S03 | [Unit cases](../tests/unit/managed_content_review_test.py) cover both editions, changed scope, source and mechanics, corrections, bounds, invalid dice, timing, conflicts, simulations and valid transitive closure. |
| T22, S04 | [Registered content checks](../tests/selfhost/persistence.py#L6337) exercise real staged jobs and CLI extraction, unconfirmed and mixed reports, original preservation, conflicting writes, duplicate clicks, lost replies, stale corrections, receipt revalidation and unchanged campaigns on both boots. |
| T23, S01 | The same checks cover host ownership, another host, delegate, player, stale and forged controls, missing delivery, pending locks, changed rights, late revocation and explicit confirmation. [Command boundaries](../tests/unit/managed_commands_test.py) and [model isolation](../tests/unit/managed_intent_test.py) remain in the managed suite. |
| T14, T16, T25, T36, T37 regressions | [Full probe](../tests/selfhost/persistence.py) includes overlapping identities, private mechanics, observable actions in the originating channel, delivery checks, maps, reactions, character refresh and restart. |

Use Python 3.10 and [disposable authenticated services](M1_PERSISTENCE.md#reproduction-and-evidence).

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

See the draft PR for revision-specific results and skips. No live guild,
provider, real book, publication, activation, restore or deployment was tested.
