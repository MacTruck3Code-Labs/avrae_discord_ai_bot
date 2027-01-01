# M3.3 · Player reactions and pending actions (#14)

[M3.4](M3_READY.md) extends this baseline with opt-in sparring, Ready and opportunity attacks in both editions.

The headless bot can pause a Fireball cast or a Spark Lance hit in an
explicitly provisioned synthetic grid encounter. Startup provisions none.

## At the table

1. The active player uses `/avrae-dm action:I cast Fireball at the goblin.`
   or `/avrae-dm action:I attack my sparring partner with my Spark Lance.`
   The second phrase requires an authored sparring target. It can damage
   that PC. The original goblin attack remains available in legacy encounters.
2. For an observable action the campaign channel gets one neutral waiting
   notice. It names no responder, spell, cost, roll or target. There are no
   public buttons or per-interrupt updates. During a private encounter,
   players must check privately without a channel prompt.
3. Use `/avrae-dm action:Check my reaction` in that channel. Only the PC
   currently offered a choice gets private **Shield** or **Counterspell**
   and **Decline** buttons. The actor can check again for the private
   outcome. A player who has spent resources can inspect their own costs.
   Check again if a nested decision is outstanding. These are fresh,
   authorized reads while the checkpoint is current. Controls expire after
   two minutes. Reopen them the same way after expiry, delivery failure or
   bot restart. Expiring a view never spends a resource.
4. The default pause is indefinite. A scoped operator can use
   `/avrae-setup instruction:skip pending reaction` and confirm **Skip**
   privately. This passes only the current offer and records the operator.
   The operator cannot select a spell for a PC. An optional campaign
   `auto_decline_seconds` of 1–86400 gives each new offer an absolute
   deadline in UTC milliseconds. Expired buttons fail. The next authorized
   reaction check or skip lookup applies the elapsed decline and records
   the triggering user and affected PC. There is no background timer.
5. After resolution the party sees the verified observable action and
   consequence. The actor can read their rolls and costs with the same
   check until the next campaign revision. The bot never sends private
   details to the channel if an ephemeral reply fails.

## Provisioning and timing

Use [reaction_scene and reaction_checks](../tests/selfhost/persistence.py)
as the trusted bootstrap example. Use one campaign release, consistent
per-player manifests, fully linked seats, a complete [grid](M3_SPATIAL.md)
and `turns.reactions` with version `reactions-v1` and an explicit
`auto_decline_seconds` (null by default). This fixed profile binds the
reaction rules to the campaign edition. Only ordinary local casters with
explicit preparation, available components, sufficient slots, eligibility
and an unused reaction qualify. An offline Beyond sheet can initiate a
reviewed base action. Beyond reaction spells are unsupported.
No provider proposal, player-supplied modifier or generic “cast” request
can select a reaction. Unknown or additional mandatory windows block
before any roll or expenditure.

| Window | Conditions and resolution |
| --- | --- |
| Pre-cast | A Fireball definition must specify only `pre_cast`, level 3 and 150 feet. The 2014 effect uses `fireball-v1` with spreading. The 2024 fixture uses `fireball-2024-v1` with direct burst and Dexterity cover. Linked PCs within 20 feet still block the cast. Check for Counterspell before damage or saves. |
| Hit | A `partner` subject and `spark-lance-v1` definition must specify only `hit` and 60 feet. Spend the action and charge, then record the attack die. Only a hit against that linked PC can offer Shield. Recheck the same roll against cover and +5 AC if the spell survives. Natural 20 still crits. Roll damage only on a final hit. Shield persists until the beneficiary's next turn starts. |
| Nested cast | Shield uses level 1, Counterspell level 3. Each is itself interruptible by another eligible caster with a direct visible line within 60 feet. The supported spells all use components. Each decision to cast spends that PC's reaction. Decline, skip and elapsed timeout spend none. |
| Post-action | Commit the final impacts or cancellation, clear the pending pointer and queue the authorized party result. No supported post-action reaction in this version. Never auto-advance the turn. |

The [coordinator](../ai_dm/reactions.py) uses the approved initiative
order for simultaneous offers and resolves the stack last-in, first-out.
Declining applies to one trigger. A failed interrupt can leave other
responders eligible for the original cast. The profile accepts at most
four seats. With one reaction per PC the stack cannot exceed five frames
including the triggering action.

* In 2014 the slot is spent before a casting window opens. All supported
  spells are level 3 or below, so a successful Counterspell interrupts
  without a check. [Legacy Counterspell](https://www.dndbeyond.com/spells/2051-counterspell)
* In 2024 an open casting frame reserves its slot under the campaign
  lock. The slot is charged on settlement. The interrupted caster makes
  a Constitution save against the reacting caster's Intelligence-based
  DC. Failure cancels the spell and preserves its slot. The action or
  reaction remains spent. The Fireball caster cannot use another slot
  for a nested cast on the same turn. [Counterspell](https://www.dndbeyond.com/spells/2619072-counterspell)
  and [spellcasting rules](https://www.dndbeyond.com/sources/dnd/br-2024/spells)

## Who can see a cast

For each casting window, check the current caster, including the caster
of Shield or of another Counterspell. The observer needs a visible caster
seat and a direct line within 60 feet. A subject for that PC in the
observer's view can restrict this further. An explicit hidden subject
prevents that observer from responding even across open ground. Other
eligible PCs keep their own decisions. The legal base action can still
resolve privately. An absent PC subject leaves the seat and grid checks
in force. An explicit unknown visibility or a conflicting subject type
for a linked PC blocks the reaction profile before costs or rolls.

Public waits, outcomes and turn notices require shared actor visibility
in addition to the applicable target checks. A private or unknown PC
view also suppresses map tokens. Reopening an offer after restart
rechecks the same facts. A changed view invalidates outstanding controls
and queued dispatch. If a checkpoint created by an earlier build has
incompatible eligibility, stop and reconcile it privately without
reissuing the action or treating the mismatch as a decline.

The 2024 turn receipt accepts only a grid-bound end turn in this profile.
In either edition an open decision blocks advancement. On the next PC's
turn start their reaction resets and their Shield expires. This leaves
spent charges and slots unchanged.

## Persistence and recovery

[Transactions](../ai_dm/database/interrupts.py) use the existing v1 indexes.
There are no new collections, services, migrations, secrets or environment
variables. Older initiative rows without a reaction profile retain the
previous behavior. Keep the campaign, all linked characters, combat state,
combat submissions, journal and outbox together on backup and restore.

* Each continuation claims the campaign revision, pending predecessor and
  unique interaction before dice. A single Mongo transaction writes the
  linked character changes, combat economy, pending pointer, phase journal
  and eligible party outbox. No transaction spans a human wait or Discord
  send. A failed transaction exposes no partial result.
* Follow `dm_campaigns.pending` to the scoped `combat:<opening interaction>`
  journal row at `window:<committed revision>`. The terminal phase is
  `resolve`. The root attempt holds the plan, including proposed costs.
  Top-level costs and rolls are cumulative evidence. Never sum them across
  rows or replay the plan. Each row pins the original definition and aim,
  current stack, eligible PCs and owners, choices, decision and deadline.
  A digest binds that continuation to the exact post-cost scene and sheets.
  The service rechecks live owners, eligibility and the digest on resume.
  Concurrent callbacks lose the revision race before further rolls.
* Use the private check to recover the current phase. Investigate any
  binding, policy or snapshot mismatch before proceeding. Do not clear
  pending, overwrite pinned data, replay automation or submit a replacement
  action for an uncertain commit. Turns, movement, maps and character
  refresh are blocked while pending.
* [Discord delivery](../ai_dm/commands.py) uses one scoped public claim
  per notice and rechecks immediately before send. A queued notice can be
  claimed on a current authorized check. Older revisions cannot send.
  Reconcile sending or uncertain rows using the [M1 procedure](M1_PERSISTENCE.md#commit-deduplication-and-recovery).
  There is no exactly-once guarantee for external Discord delivery.
  Explicit private policy and unverified shared visibility suppress public
  output. No maps, IDs, mechanics, names or responder controls in notices.

## Evidence

Use the [authenticated native prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence)
with Python 3.10 and disposable loopback services.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| Acceptance slice | Reproducible evidence |
| --- | --- |
| T14, G03, G07 | [Reactions](../tests/unit/managed_reactions_test.py) checks both editions, pre-cast cancellation, successful and failed saves, multiple nested interrupts, Shield timing, criticals, expiry, blocked paths, range, resources, wrong windows and stale pins. [Combat and grid checks](M3_SPATIAL.md#evidence) cover the existing 2014 targeting and area gates. |
| T16, G06 | [reaction_checks](../tests/selfhost/persistence.py) invokes registered slash callbacks and scheduled private button callbacks with mocked Discord and provider, verifies a single neutral notice, private overrides, forged and wrong-owner/channel controls, operator revocation, suppressed maps and late disclosure revocation. |
| T17, G09 | The same checks reuse owners and IDs across six campaigns, race independent views after restart, reject replays, inject final-write rollback and delivery failure, exercise explicit skip and configured expiry, and verify the exact attack, saved costs and HP. |
| T36 | A reviewed v19 refresh and stale confirmation are blocked by the pending attack. Refresh remains blocked inside the nested Shield window and after process restart. A fresh confirmation after resolution preserves expenditure and the active Shield. |

[observer_checks](../tests/selfhost/persistence.py) adds twelve registered
callback cases across both editions for immediate Fireball and nested
Shield casts, each with visible, hidden and unknown observer facts.
These T14/T16/T17 regressions cover fresh and post-restart turns, stale
controls, revocation between projection and private send or between claim
and public send, opening map disclosure, incoming Shield expiry and
reaction reset. [Receipt tests](../tests/unit/managed_reactions_test.py)
reject 2024 movement, drill and non-grid receipts and verify that a
Counterspell against another Counterspell uses the new caster's identity.

ADRs 0001–0004 are unchanged. These synthetic headless checks cover only
the named actions and windows. No general PvP targeting, Magic Missile,
upcasting, componentless or hidden casting variants, arbitrary automation,
concentration, death saves, NPC decisions, ready or opportunity resolution.
The 2024 profile supports these actions and ending a turn only. Live Discord,
production enrollment, deployment, external model access and the full M3/M6
gates remain unverified.
