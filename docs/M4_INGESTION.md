# Private sourcebook staging

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

**M4.6 update.** [Private host review](M4_REVIEW.md) now connects extracted synthetic jobs to corrections and explicit approval through `/avrae-setup`. The milestone evidence below describes the earlier scope. Publication and activation remain separate.

[Refs #19](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/19).
Headless staging only. Hosts can separately [extract candidates](M4_EXTRACTION.md) from a staged job. The two commands and [M4.1 grants](M4_SETUP.md) are unchanged.
Create a campaign in its reserved channel first. Only its current host can import
or inspect their own jobs. Another host, a delegate, a player or a host in another
channel cannot read them. A pending decision locks intake. Externally provisioned
campaigns and reservations remain read-only for this feature.

## Before uploading

Verify your rights to store and process the exact bytes locally for this campaign
and edition. Keep the evidence and retention policy in private host records.
Use opaque references of 1–128 ASCII letters, digits, underscores, hyphens or
colons beginning with a letter or digit. Do not include personal data, links
or secrets. The declaration records the host's attestation. It cannot establish
ownership independently. Never submit material without permission. No provider,
downloader for book links, extraction model or gameplay engine receives the file.

For the headless Discord path, use only fixtures that may also be shared with
Discord. Discord receives an attachment before the bot can validate it. A private
response cannot undo that upload. For local-only material use the host CLI.

## Setup and status

In the campaign channel open `/avrae-setup` and choose **Library** or **Import status**.
The private display lists the latest eight staged job IDs, formats and sizes.
The equivalent instruction is `show library`. To submit an attachment, set the
instruction to `stage 2014 md tides local-processing host-record` and attach
`tides.md`. Replace the edition, format, source reference and rights reference.
An explicit rights declaration and matching edition are required before reading.
The source edition must match the campaign. No filename, signed URL, prose, hash,
path or rights evidence appears in the reply.

The [adapter](../ai_dm/source_upload.py) accepts up to 1 MiB with a single
ASCII filename stem (1–96 letters, digits, hyphens or underscores) and a lowercase
extension. It requires the same channel and attachment ID on Discord's HTTPS
CDN, matching MIME and length, identity encoding, no redirects and a 15-second
timeout. The isolated Compose network has no external access. Tests mock transport.
There is no live Discord login or verified live CDN compatibility.

## Large or local-only input

Use the [M2 host-shell boundary](M2_REFRESH.md). Restrict the configured self-host
shell, bot container and secret mounts to the trusted host. Possession of a
Discord ID does not authenticate a person. Use only a **host-authored** header,
never one supplied with an untrusted file. The named host must already hold
the persisted host role for the exact guild, channel and campaign. No new
operator, token or grant can be created through this interface.

Prepare one UTF-8 line ending in a newline (4096 bytes total maximum) in
`header.jsonl`. Replace the synthetic values and the placeholder digest with
the SHA-256 of the exact original bytes. Keep both files outside Git and build
contexts. Keep the trusted header and original separate until piping them.

```json
{"host_id":301,"scope":{"guild_id":101,"channel_id":201,"campaign_id":"north"},"edition":"2014","format":"txt","source_ref":"tides","rights":"local-processing","rights_ref":"host-record","sha256":"0000000000000000000000000000000000000000000000000000000000000000"}
```

```sh
cat "$PRIVATE/header.jsonl" "$PRIVATE/tides.txt" |
  docker compose -f docker-compose.selfhost.yml exec -T bot python -m ai_dm.stage_source
```

The [CLI](../ai_dm/stage_source.py) uses the existing self-host configuration
and authenticated application connection. It reads at most the format cap plus
one byte after authorization. It takes no URL, filename, identity or secret on
the command line. It gives a generic acknowledgement. Inspect private status
after a lost reply or an uncertain commit.

## Accepted fixtures and limits

The [validator](../ai_dm/ingestion.py) accepts nonempty UTF-8 without BOM.
These formats are inert and deliberately narrow.

| Format | CLI limit | Accepted content |
| --- | --- | --- |
| pdf | 32 MiB | [Text PDF profile](#text-pdf-profile), .pdf with application/pdf, 1–256 pages |
| txt, md | 32 MiB | Plain prose or Markdown prose, up to 2,048 nonempty pages delimited by form feeds. References start at 1. Discord uses .txt with text/plain or .md with text/markdown or text/plain |
| manual | 16 KiB | One manually authored prose entry on stdin, one page |
| json | 1 MiB | .json with application/json, e.g. `{"pages":[{"page":9,"text":"High tide."}]}`. Up to 2,048 strictly increasing page numbers from 1 to 999999 |
| pack | 1 MiB | .json with application/json, e.g. `{"name":"Fog","items":[{"name":"Fog Bell","desc":"A pale bell."}]}`. Avrae Pack content subset with 1–256 descriptive items. No page numbers, container metadata, sharing, effects, images or scripts |
| adventure | 64 KiB | [Synthetic adventure-v1 JSON](M5_ADVENTURES.md#format-and-limits) uses a separate six-level profile and private template review. No book extraction. |

Paged JSON and Pack input have a three-level nesting limit, a conservative punctuation budget,
unique keys and closed fields. Prose excludes controls, active markup, code
fences, alias syntax and common script forms. This rejects some legitimate
prose and cannot recognize every program disguised as text. The bytes must
always be treated as untrusted data. At intake nothing executes, renders or resolves references. No archives, OCR, generic homebrew, typed spell or item
normalization, review, approval, release or activation.

## Text PDF profile

Attach `tides.pdf` with `stage 2014 pdf tides local-processing host-record`
or set the private CLI header format to `pdf` and pipe the original PDF
after the header. Calculate the digest over the entire PDF. The Discord
limit remains 1 MiB. As with other formats, use only authorized material.

[ADR 0005](decisions/0005-pdf-intake.md) pins pypdf 7.4.2. PDF intake requires
Linux x86-64, /proc and permission to install a further seccomp filter.
A fresh interpreter with no application credentials or network access runs
the parser. If it cannot establish the restrictions, intake fails. Do not
disable the sandbox to make a file work.

Use simple text-only documents with standard Type 1 fonts, a classic
cross-reference table, plain or Flate-compressed streams and extractable
text on every page. The worker permits text, placement, graphics state and
color operators. Even valid documents with other operators, resource
layouts, annotations, forms, links, embedded fonts, files, actions, images,
object streams, additional filters or incremental updates can be rejected.
Encrypted files, including those opening with an empty password, and
image-only or blank pages are unsupported. This is a conservative ingestion
profile. It cannot establish general validity or safe rendering.

The worker limits cross-reference entries to 4,096, object visits to 65,536,
operations per page to 20,000 and graphics state depth to 64. It caps
each expanded stream at 2 MiB and document expansion and referenced content
at 8 MiB each. Extracted UTF-8 text must fit 64 KiB per page and 1 MiB
overall. The worker has 256 MiB address space, four CPU seconds and an
eight-second parent deadline. Only the page count returns. The job records
one-based physical page references. It omits printed labels and extracted
text. Keep originals private even after successful inspection.

## Durability and recovery

[ADR 0002](decisions/0002-authority-and-persistence.md) and
[ADR 0003](decisions/0003-content-and-rules.md) place originals on a protected
volume with Mongo metadata. The self-host bot mounts a named `sourcebooks`
volume at `/var/lib/avrae-sourcebooks`, owned by the bot (0700). Use a fresh
volume or verify ownership and permissions offline. The [writer](../ai_dm/source_volume.py)
requires a private POSIX directory, uses 0600 files, fsync and a non-overwriting
hard link. Its opaque key binds the guild, channel, campaign, host and checksum.
The volume and Mongo must stay private. File modes do not provide encryption.
Avoid deleting the volume when stopping the project.

The [additive migration](../ai_dm/database/schema.py) indexes `dm_sourcebooks`.
Each [job](../ai_dm/database/library.py) stores scope, host, revision, origin,
interaction if present, time, declaration, digest, size, object key, page references,
visibility, retention and staged state. The commit follows durable publication.
There is no background processing or Redis queue. Only a committed job counts
as accepted. Repeating identical bytes and metadata returns the same job.
Conflicting provenance fails closed. No campaign, manifest or gameplay write occurs.

Before acceptance an interrupted upload may need resubmission. A crash between
file publication and Mongo commit can leave private unreferenced files.
Retry the same authorized input to verify and reuse the original. A mismatched
existing file stops intake. Pause imports before backup, reconciliation or restore.
Snapshot Mongo and the volume together, restrict and encrypt backups, and verify
all references, sizes and hashes offline before reopening. Reconcile temporary
and unreferenced files under host retention policy only after checking backups
and all references. No automatic deletion, repair or tested restore yet.

## Evidence

| Acceptance | Checks |
| --- | --- |
| T20, S02 PDF | [Worker tests](../tests/unit/managed_pdf_test.py) cover raw and compressed text, image-only and encrypted files, actions, embedded payloads, malformed input, bounds, denial of file and socket access, memory exhaustion, CPU termination and wall timeout |
| T20, T22, S04, O01 PDF | [Registered setup](../tests/selfhost/persistence.py) uses mocked HTTP and two channels. [CLI restart](../tests/selfhost/native_smoke.py) submits a distinct three-page original through the module entry point and checks exact bytes, unchanged campaign, duplicate identity and rejection before and after restart |
| T20, S02 intake | [Format and volume cases](../tests/unit/managed_ingestion_test.py) include Pack.from_dict parity, bounds, malformed pages, script, archive and PDF rejection, and a mocked bounded HTTP stream |
| T20, T22, S01, S04 staging | [Registered setup_checks](../tests/selfhost/persistence.py) exercise controls, duplicate races, channel and owner isolation, revocation, rights, failed writes, conflict and unchanged active campaign |
| T22, O01 restart | [Native smoke](../tests/selfhost/native_smoke.py) exercises the module entry point with synthetic stdin and local bootstrap paths, restarts the bot, authenticated replica set and empty Redis, and repeats scoped checks |

Run the [M4 setup commands](M4_SETUP.md#evidence) and
`python -m unittest tests.unit.managed_ingestion_test tests.unit.managed_pdf_test`. The PR records local
results. T25 typed definitions, duplicate approval and T32 backup restore
remain unverified. No live guild, private book or real login is required.
