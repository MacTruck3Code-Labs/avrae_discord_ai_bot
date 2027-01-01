# Edition and house rules in headless campaigns

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

**M4.6 update.** [Private host review](M4_REVIEW.md) now connects extracted synthetic jobs to corrections and explicit approval through `/avrae-setup`. The milestone evidence below describes the earlier scope. Publication and activation remain separate.

[Refs #22](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/22).
The examples use labelled **synthetic** releases in the disposable harness.
Normal startup has no grants or catalogs. [Campaign setup](M4_SETUP.md)
still creates an empty edition-specific manifest. A [staged original](M4_INGESTION.md)
or [extraction report](M4_EXTRACTION.md) cannot change the rules.

## Look up a rule privately

In the campaign channel, an associated player can use either form.

- `/avrae-dm action:Look up rule ID search` returns the exact case-sensitive
  definition ID in that campaign. An unknown ID never becomes a title search.
- `/avrae-dm action:Find rules about silver shelf` matches all supplied whole
  words in a title, ignoring ASCII case and word order. Use letters, digits
  and spaces, starting with a letter, up to 64 characters. Several matches
  return titles and IDs to disambiguate. Above six matches, narrow the query.

One match gives the edition, release, title, layer, definition ID and version,
source ID, revision and one-based page. A citation identifies a rule. It does
not authorize a cast, grant gear or disclose a DC. The player view omits
excluded sources and host-only definitions before matching. No search of
book bodies, raw jobs, other campaigns, older releases or global compendiums.

The catalog's current host can use the same phrases as an instruction, for
example `/avrae-setup instruction:Look up rule ID gate`. This private review
also shows excluded and host-only entries. A single match includes status
and, where applicable, the approving host and decision ID. A delegate cannot
perform this review. A host playing a PC gets only the player view through
`/avrae-dm`. Neither lookup accepts an approval or override.

The [reader](../ai_dm/database/store.py) checks grants, campaign revision,
scope, player association or host role, and exact catalog binding. The
[command](../ai_dm/commands.py) repeats that read and checks the interaction
route just before sending. A change or failed check withholds the answer.
No model call, roll, game write or public fallback. Discord cannot recall a
reply if access changes after the final check.

## Which rule applies

The [catalog](../ai_dm/rules.py) extends the existing scene manifest. Each
of up to 16 sources declares an ID, revision, locators, inclusion or exclusion,
and compatibility with exactly the chosen edition. All sources and up to 64
definitions share the same edition and release. Each definition requires a
unique ID, version and matching source revision and locator. The source origin
must be synthetic. The bounded [title search](../ai_dm/catalog.py) scans that
single authorized snapshot in memory after the indexed Mongo scope read.
There is no new text index, cache, provider or vector service.

The planner matches the target, instance when specified and exact spell or
attack key. A matching excluded or host-only entry blocks resolution even if
a different source could supply an answer. For eligible rules the order is

1. Approved house rule scoped to this campaign.
2. Applicable specific rule for the instance.
3. Edition general rule.
4. Approved compatible supplement.
5. Recorded discretionary ruling for a permitted instance. It cannot supply
   a missing cast or attack. Any discretionary check needs an approved DC.

A tie at the winning layer, unknown mandatory fact or unsupported profile
stops resolution before rolling or spending. The existing combat admission
record can still reserve a denied interaction against reuse. The private
journal records the winning definition, citation and pre-roll evidence.
[Imported automation](M4_AUTOMATION.md) additionally requires the exact
approved package, original hash as source ID, package digest as revision,
candidate ID, title, page, target and closed mechanics. An excluded package
cannot supply a sentry, event or recharge. A different winning rule cannot
rewrite a compiled effect. The attack or cast stops instead. The supported
house example changes an exploration DC.

In channels 711 and 712 the same player searches the same bookshelf.
A total of 12 succeeds against the 2014 campaign's approved house DC 10
and fails against the 2024 campaign's specific DC 16. Both fixtures author
a visible glow for that outcome. Only the originating party sees the action
and glow. Rolls, HP, costs, inventory and private facts stay off that channel.
The excluded gate rule blocks the door action in both campaigns.

## Authority, recovery and limits

Only the [trusted test bootstrap](../tests/selfhost/persistence.py#L3943)
supplies an independent catalog digest at insert-only provisioning. The
campaign stores it alongside the existing release and optional automation
pin. A house or supplemental definition also needs an explicit approved
decision with scope, current host, unique decision ID, timestamp and hash of
the full definition excluding the audit itself. The catalog digest covers
that decision and all exclusions. Hashes check consistency. They confer no
authority. The fixture decisions model prior human review only.

Keep the campaign, scenes, combat state, inventory, action journal and outbox
together in the [backup set](M1_PERSISTENCE.md). No index, migration, service
or dependency change. Ordinary older scenes keep their previous shape and
reaction digests. Legacy preview-only house or supplement IDs cannot authorize
persisted play. On a mismatch, pause and reconcile the original scoped pins
and host access privately. Never edit a digest, substitute a newer definition
or retry a committed action under a new ID. Use [reaction recovery](M3_REACTIONS.md#persistence-and-recovery)
and the [delivery procedure](M2_NARRATION.md#recovery).

- [#23](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/23)
  adds candidate validation and simulations, rights and dependency review,
  corrections, partial selection and idempotent host approval of immutable hashes.
- [#24](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/24)
  adds [publication, explicit campaign activation, exclusions and rollback](M4_RELEASES.md),
  including pending locks and protected retention.

## Publisher provenance before any distribution

The following is publisher metadata supplied for this task. No book was
fetched, imported, copied into fixtures or bundled. The test outcomes above
are synthetic and establish no SRD coverage.

| Campaign edition | Exact publisher PDF | Attribution review before bundling |
| --- | --- | --- |
| 2014 | [SRD 5.1, 403 pages](https://media.dndbeyond.com/compendium-images/srd/5.1/SRD_CC_v5.1.pdf#page=1) | Verify and retain the 5.1 attribution statement from page 1 of this exact file. |
| 2024 | [SRD 5.2.1, 364 pages](https://media.dndbeyond.com/compendium-images/srd/5.2/SRD_CC_v5.2.1.pdf#page=1) | Verify and retain the distinct 5.2.1 attribution statement from page 1 of this exact file. |

Both page 1 notices identify [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
For each version separately, review the exact file, rights, source and page
mapping, carry its own attribution and license link, and indicate modifications.
Obtain review before distributing material. Neither full PDF fits the 256-page
limit. [ADR 0005](decisions/0005-pdf-intake.md) and the isolated pypdf 7.4.2
profile remain unchanged.

## Evidence

Run the [authenticated disposable checks](M1_PERSISTENCE.md#reproduction-and-evidence)
with Python 3.10. Discord and providers are mocked. No live guild or publisher
data is required.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Scope | Automated evidence |
| --- | --- |
| T21 | [Catalog tests](../tests/unit/managed_catalog_test.py) check decision tampering, compatibility, all precedence layers, ties, exclusions, missing keys and imported profile drift. [Detached simulations](../tests/unit/managed_automation_test.py) compare the graphs with Avrae. |
| T23, scoped S05 | [Registered lookups and actions](../tests/selfhost/persistence.py#L4073) cover host review, delegate and player denial, wrong grants, late revocation, forged DC, missing mechanics, excluded gate and unchanged state. [Imported campaigns](../tests/selfhost/persistence.py#L4188) block an excluded competing source and a specific tie without draws or spending. |
| T24, scoped S06 | The same callbacks check identical IDs and names, different editions, source revisions, pages and decisions, exact and title matches, mismatched pins and durable receipts across restart. No release switch or rollback claim. |
| T14, T16, T25, T36, T37 | Channels 701–704 retain Counterspell, Shield, charge and counter accounting, NPC turns, scoped refresh and maps. The [full probe](../tests/selfhost/persistence.py#L7036) also runs the existing delivery, reaction, inventory and isolation regressions. |
