# M4.1 private campaign setup

**M4.7 update.** See [publication, activation and rollback](M4_RELEASES.md) for the current operator steps, synthetic limits and fixture-only play prerequisites. The earlier evidence below is scoped to its original milestone.

**M4.6 update.** [Private host review](M4_REVIEW.md) now connects extracted synthetic jobs to corrections and explicit approval through `/avrae-setup`. The milestone evidence below describes the earlier scope. Publication and activation remain separate.

[Refs #18](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/18).
Headless only. The two [registered standalone commands](M1_COMMANDS.md) are unchanged.
The [setup menu](../ai_dm/setup_views.py) and [setup service](../ai_dm/database/setup.py)
implement the role and scope boundaries in ADRs 0002–0004. No new provider, permissions,
environment variables, service or external call is required.

## Prepare a channel

Trusted local bootstrap supplies a unique guild, channel and campaign ID with its
existing host and optional delegated roles. Normal startup creates no grants. For
example, in the disposable harness with an open [Store](../ai_dm/database/store.py)
and synthetic IDs, reserve a fresh channel once.

```python
from ai_dm.database.models import Operator, Scope

scope = Scope(guild_id=101, channel_id=201, campaign_id="north")
await store.reserve_setup(scope, (Operator(user_id=301, role="host"), Operator(user_id=302, role="delegated")))
```

This inserts a reservation in `dm_campaigns` under the existing unique route and
campaign indexes. It contains no rules, characters or play state. Only its host
can open setup before creation. No guild-wide host fallback, self-enrollment,
role editor or Discord administrator shortcut exists. A second channel needs its
own reservation, even for the same host. Existing provisioned campaigns retain
their explicit rules, linked PCs and encounter policies. Their menu is read-only
and the [audited reaction skip](M3_REACTIONS.md) remains available separately.

## Create and configure

1. As the reserved host, open `/avrae-setup` and select **Create campaign**.
   The optional instruction `create a campaign` also opens the menu.
2. Enter an explicit edition (`2014` or `2024`), 1–12 distinct comma-separated
   Discord user IDs for the party, `pause` or an automatic decline delay of
   1–86400 seconds, and `empty` for the content manifest. A pause waits indefinitely.
   Auto-decline uses the existing reaction deadline check on the next eligible
   interaction. It does not schedule a background job or spend a player's resources.
3. Compare **Current** and **Proposed** in the private review. Select **Confirm changes**
   to apply it or **Cancel** to discard it. Each control expires after two minutes.
   Submit a new form to correct an entry. No changes occur on opening or reviewing.
4. Reopen setup to verify the revision and values. The host can use **Configure
   campaign** to update the roster or timeout. The edition and current manifest
   stay fixed in this form. A scoped delegate can read the configuration and use **Change timeout**
   only. Both roles must review and confirm every update. Any pending action locks changes.

The roster grants neither a player binding nor an operator role. Gameplay still
requires an independently provisioned, owned PC in that exact scope. A bound owner
cannot be dropped by editing the roster. This slice does not provision playable
scenes or attach sheets to new campaigns. At creation the only selectable manifest is empty
(`empty-2014-v1` or `empty-2024-v1`, no sources or definitions). A setup instruction can now open a private content review. Only the owner's explicit confirmation can approve the reviewed selection. Nothing here activates content.

Instructions use local phrases such as `show campaign status`, `configure campaign`,
`change timeout` and `show adventures`. [M4.2 sourcebooks](M4_INGESTION.md) enables Library, Import status and declared
attachments only for hosts of configured campaigns, plus a private local CLI.
The catalog host can [inspect synthetic rule citations](M4_RULES.md#look-up-a-rule-privately) by instruction.
Hosts can use **Adventures** for [synthetic adventure import and selection](M5_ADVENTURES.md). Direct item, spell, creature and rule editing, backup and recovery remain unavailable.
Use [release management](M4_RELEASES.md) for activation, exclusions and rollback.
See [M5.2](M5_WORLD.md) for player-initiated world creation. Setup supplies no general language model, backup or restore. Keep all administrative requests away from
`/avrae-dm action:<text>`. The separate player and party delivery paths remain unchanged.

## Private delivery and revocation

Before sending a menu, campaign status or review, or presenting a prefilled form,
the bot rechecks the actor's scoped grant and compares a fresh campaign read with
the prepared display. A changed role or revision, different rules, roster, timeout,
manifest or pending state, a failed read or a mismatched interaction withholds
the display. The bot attempts only a generic ephemeral denial. Reopen setup to
get a new view if access is still valid.

The last read and Discord delivery are separate operations. A revocation after
that read cannot reliably stop an in-flight send or recall a menu or form already
shown. Opening a control or submitting a form requires fresh authorization again.
Confirmation independently checks the durable state in its write transaction.

## Persistence and recovery

[Migration v1](../ai_dm/database/schema.py) adds unique indexes to `dm_setup_audit`.
Legacy campaign documents need no rewrite. Private, short-lived reviews live in
the serving process. The service binds each immutable proposal to its original
grant and modal interaction. A different callback ID, actor, route, role or revision,
a cancelled or expired control, or a restarted process cannot authorize the write.
On confirmation the service rechecks the stored role, scope, revision, settings
and pending state in a snapshot transaction. The campaign compare-and-swap and
one audit record commit together. The record includes scope, operator ID and role,
review and confirmation interaction IDs, timestamp, rules, before and after settings
and committed revision. Unique interaction IDs across both steps prevent replay.
Keep the database private. The audit stores roster IDs, never raw instructions,
attachments, interaction tokens or provider output.

No gameplay outbox or player journal receives configuration details. If delivery
fails or commit outcome is uncertain, reopen `/avrae-setup instruction:show campaign status`
to inspect the durable revision and settings. Do not automatically retry the write.
A trusted operator can reconcile the scoped audit by committed revision. Redis
holds no authority. Restart discards outstanding reviews and preserves committed
configuration. Reopen setup and review again if a change is still needed.

## Evidence

| IDs | Automated checks | Limit |
| --- | --- | --- |
| T03, S01 | [Registration and private errors](../tests/unit/managed_commands_test.py), [SetupDelivery tests for revocation, stale data, route changes and failed reads](../tests/unit/managed_setup_test.py), [model isolation](../tests/unit/managed_intent_test.py), [registered setup_checks](../tests/selfhost/persistence.py) | Mock Discord and providers, no live guild |
| T23, S01 | [Policy tests](../tests/unit/managed_setup_test.py) and setup_checks exercise host reservation, scoped delegate, two channels with overlapping identities, forged, expired and revoked controls, pending changes, competing confirmations, rollback on duplicate audit ID, lost reply and restart | Setup only. No content approval service |
| S05 | Explicit empty edition pin, invalid alternatives rejected, separate review and confirmation, no active content changes | Selective activation and exclusions remain later M4 work |
| A01 | Private Adventures control reports unsupported, no template or start writes | See [M5.1 evidence](M5_ADVENTURES.md#evidence) for the later host workflow |

Run with the repository Python 3.10 environment and disposable local binaries.

```sh
python -m unittest tests.unit.managed_setup_test tests.unit.managed_commands_test tests.unit.managed_intent_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

The [native harness](../tests/selfhost/native_smoke.py) uses temporary authenticated
loopback services. It runs the registered commands on both sides of a bot, MongoDB
replica-set and empty Redis restart. The existing Compose CI probe runs the same
persistence assertions across a bot restart. No live credentials or private content
are needed. See the feature PR for versions, results and skips.
