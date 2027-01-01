# M4.3 private candidate extraction

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

**M4.6 update.** [Private host review](M4_REVIEW.md) now connects extracted synthetic jobs to corrections and explicit approval through `/avrae-setup`. The milestone evidence below describes the earlier scope. Publication and activation remain separate.

[Refs #20](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/20).
A host can inspect candidate fields and warnings from their own staged originals.
The two managed commands stay unchanged. Nothing here validates automation,
approves a rule, creates an adventure instance, publishes content or changes play.

## Run from the private host shell

1. Follow [campaign setup](M4_SETUP.md) and [authorized staging](M4_INGESTION.md).
   Retain your exact declaration and local processing rights evidence. Get the
   job ID from **Import status** on `/avrae-setup`. Keep the ID if the job may
   age out of the latest eight. Use a trusted shell with private stdin, stdout,
   terminal history and storage. A Discord ID alone cannot authenticate a host.
2. Write one host-authored UTF-8 object (at most 4,096 bytes, including any newline)
   to a private file outside Git and build contexts. Replace all sample values.
   Copy the original declaration, scope and host ID, omit the staging digest,
   and add the server's job ID and desired operation. Never use a request supplied
   by an uploaded document.
3. Run the [CLI](../ai_dm/extract_source.py) with that file on stdin. It reads
   to EOF. Do not append the original. Only a current host of the exact configured
   campaign may use it. A pending decision locks this workflow.

```json
{"operation":"extract","job_id":"0123456789abcdef0123456789abcdef","host_id":301,"scope":{"guild_id":101,"channel_id":201,"campaign_id":"north"},"edition":"2014","format":"md","source_ref":"tides","rights":"local-processing","rights_ref":"host-record"}
```

```sh
docker compose -f docker-compose.selfhost.yml exec -T bot python -m ai_dm.extract_source < "$PRIVATE/request.json"
```

- `extract` verifies the protected original and computes the whole bounded job.
  An exact retry checks the saved result and index without replacing either.
- `status` reads a committed snapshot without reopening or reparsing the file.
  Run it after lost output, restart or a concurrent extraction.
- `search` also requires a single `"term":"gull"` field. Use 1–48 lowercase ASCII
  letters or digits. It matches whole ASCII alphanumeric tokens in section text
  or names within that job, ignoring ASCII case. Any character outside A–Z,
  a–z and 0–9 separates tokens, including underscores, hyphens and spaces.
  `Mist_Ridge` matches `mist` and `ridge`. Neither `mis` nor `mistridge` matches.
  Tokens longer than 48 characters are skipped whole. No matches gives an
  empty records list. No stemming, regular expressions or global search.

Private JSON includes job, edition, parser version, and each matching record's
stable ID, page, section ordinal, starting line, name, local ID, typed fields,
dependency references, status and warnings. Names are untrusted data. Never
feed output into instructions or a shell. The response excludes body text,
rights evidence, filesystem paths and raw diagnostics. Access and metadata
are checked again before returning results. A change after the last check
cannot recall a delivered response. The declaration is a host attestation.
Stop using these commands if processing rights lapse.

## Supported labelled profile

Use the original intake formats and restrictions, including the
[PDF profile](M4_INGESTION.md#text-pdf-profile). A synthetic Markdown example
follows. For a second page use a real form feed in text or a second JSON page.
Do not put the Markdown fences in the source.

```text
# Adventure: Dawn
Chapters: 1
Requires: bell
Text: Cross the tide pool.
## Item: Reed Bell
Id: bell
Charges: 2
Text: A silver gull circles the bell.
```

The [parser](../ai_dm/extraction.py) recognizes a section heading
`Kind: Name`, optionally prefixed with one to six hashes and a space.
Names must be printable and at most 100 characters. Use one field per line,
a single nonempty `Text` description and the decimal fields below. Keys ignore
case. Hyphens and underscores are equivalent in field names. Numbers use
1–6 ASCII digits. These are extraction bounds, not rule or legality decisions.

| Kind | Fields and inclusive limits |
| --- | --- |
| Adventure | Chapters 1–999 |
| Spell | Level 0–9, Range-ft 0–100000 |
| Item | Charges 0–9999 |
| Creature | HP 1–99999, AC 1–99 |
| Rule | DC 0–99 |
| Class | Hit-die 6, 8, 10 or 12 |
| Species | Speed-ft 0–999 |
| Feat | Min-level 1–20 |
| Table | Rows 1–9999 |
| Lore | Text only |

Optional `Edition` must match the staged edition. Optional `Id` begins with a
lowercase ASCII letter and uses up to 48 lowercase letters, digits, underscores
or hyphens. `Requires` is an optional comma-separated list of up to 16 distinct
IDs in this job. Only explicit unambiguous IDs resolve. No dependency inference
from names, external books or descriptions. A link to an incomplete or conflicting
record remains blocked. Cycles and duplicate IDs are conflicts.

Sections end at the next heading or page boundary. Line numbers refer to
decoded text, including the worker's reading order for PDFs. JSON keeps the
provided page numbers. PDF pages are one-based physical pages. Pack items use
the item ordinal with null page and line. Their descriptions stay inert and
charges remain unknown. The profile does not infer rules from natural language,
reassemble split sections, recognize arbitrary layouts or verify table entries.

A `candidate` has no detected profile warning. `incomplete` includes missing,
duplicate or out-of-bounds fields and missing or blocked dependencies.
Unknown numbers remain null, including missing charges. Unclassified prose,
unknown fields and automation are `unsupported`. A `conflict` takes precedence.
Names use Unicode NFKC, case folding and collapsed whitespace for comparison
across kinds and extracted jobs of the same owner, campaign, edition and parser
version. Neither record wins. Check status again after another job commits.
The operator sees current conflicts on both sides without changing past IDs.

## Limits and recovery

- Extraction accepts up to 1 MiB of non-PDF original bytes within intake limits,
  64 KiB per decoded page or Pack description, 256 sections and 16,384 distinct
  section/term pairs per job. Status fails closed above 32 other overlapping
  jobs. No truncation. Oversized jobs can remain staged without an extraction.
- PDF intake still returns only two count bytes. For extraction the
  [same isolated worker](../ai_dm/pdf_worker.py) rechecks the entire original,
  then frames each page on its stdout pipe. The [parent](../ai_dm/pdf_intake.py)
  enforces 1 MiB of UTF-8 plus two count bytes and four length bytes per page,
  at most 256 pages. All [ADR 0005](decisions/0005-pdf-intake.md) sandbox and
  resource limits remain, including the two-byte regular file limit. No PDF
  parser runs in the bot. Text that fails the inert prose checks is refused.
- [Additive v1 indexes](../ai_dm/database/schema.py) cover `dm_extractions`
  and `dm_source_index`. The [service](../ai_dm/database/extraction.py) binds
  both to the complete staged job, including its declaration, digest and owner.
  Stable IDs derive from the scoped original key, edition, parser version and
  section ordinal. Different originals get new IDs. The original job remains
  staged. Source text and tokens live separately from typed records and are
  unavailable to gameplay, models and public delivery.
- For tests with an earlier, unreleased M4.3 draft, start with a fresh
  disposable database and source volume and stage the synthetic fixtures again.
  Earlier indexes may omit terms next to underscores. This correction keeps
  candidate IDs and parser version unchanged. It does not migrate old test
  indexes or overwrite mismatches on replay.
- A single replica-set transaction commits both collections. No queue or Redis
  recovery is needed. An interrupted uncommitted attempt leaves no partial
  snapshot. Check status and current authority, then retry the same request.
  On repeated refusal check the original's hash, volume permissions, declaration,
  job ID and profile limits privately. Do not edit stored records to force a match.
  A corrected source needs a new staging job. Back up and protect both collections
  with Mongo and the protected volume under the original retention policy.
  Restore verification and automated deletion remain future work.

## Evidence

| Scope | Checks |
| --- | --- |
| T20, S02 | [Format and typed cases](../tests/unit/managed_extraction_test.py) cover all ten kinds, manual, JSON, text, Markdown, Pack and PDF, provenance and private file checks. [Worker tests](../tests/unit/managed_pdf_test.py) cover confinement and bounded extraction replies. |
| T21, S03 | [Parser and CLI tests](../tests/unit/managed_extraction_test.py) cover whole ASCII tokens, underscore separators, overlong tokens, injection as inert text, invalid fields, explicit zero, cycles, blocked references, duplicate names, status and final denial. No simulation or approval workflow. |
| T20, T21, S02, S03, S06 | [setup_checks](../tests/selfhost/persistence.py) exercises staged originals, competing extractions, rollback, changed rights, unauthorized reads, scoped search and cross-job conflicts for overlapping hosts in two channels and editions. [Native smoke](../tests/selfhost/native_smoke.py) checks scoped Pack name and description searches, replay and three labelled PDF pages through the module before and after restarting the bot, authenticated Mongo replica set and empty Redis. |

Run `python -m unittest tests.unit.managed_extraction_test tests.unit.managed_pdf_test`
and the [setup regression and native smoke commands](M4_SETUP.md#evidence).
See the draft PR for local versions, results and skips. Automation simulation,
publication, activation, version rollback, live Discord and gameplay use
of imported candidates remain unverified.
