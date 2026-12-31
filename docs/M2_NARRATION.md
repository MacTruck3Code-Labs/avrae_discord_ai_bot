# M2.6 · Outcome narration and delivery (#11)

For play by post, new synthetic encounters and scenes **share observable
actions and their visible consequences by default** in the originating
campaign channel. The actor gets a separate ephemeral mechanical result.
Everyone with channel access can read the party message. Players continue
to use only `/avrae-dm action:<natural-language text>`. Operator-only
`/avrae-setup`, denials, clarifications, association and inventory stay private.

These are actual [registered callback examples](../tests/selfhost/persistence.py)
with mocked Discord, controlled dice and no manual opt-in.

| Action | Party channel | Acting player only |
| --- | --- | --- |
| I cast Fireball at the goblin. | A party member casts Fireball. The blast catches the targeted goblin. | You rolled 27 fire damage and spent one level 3 spell slot. |
| I attack the goblin with my Spark Lance. | A party member fires a Spark Lance and strikes the goblin. | Spark Lance: hit. Attack roll: 14. Lightning damage roll: 7. One charge spent. |
| I carefully search the bookshelf. | As a party member examines the bookshelf, the shelf briefly glows. | Investigation 14. Success. A blue seal. |
| How many arrows do I have? | No message | The current owned count, with no dice or writes. |

## What counts as observable

- [Combat](../ai_dm/combat.py) requires the trusted, disclosed aim subject
  with `visible=True` and its own matching committed impact. The example
  confirms one targeted goblin. The blast also affects a hidden NPC. Neither
  the roster nor its size is public. HP, AC, saves, resistance, costs, exact
  rolls and critical-hit mechanics stay out of party messages. No assertion
  about who is standing or a character's public name is available.
- [Exploration](../ai_dm/exploration.py) requires a visible subject and an
  authored `VisibleEffect` for that instance, winning definition and success
  or failure branch. The synthetic effects are a shelf briefly glowing or a
  light flashing on a door. They are transient events recorded with the
  resolution. An owner clue alone supplies no visible event. A missing,
  withdrawn or mismatched effect cannot be narrated. Owner discoveries
  stay ephemeral and DM-only or unearned clues are never sent.
- Trusted provisioning writes `public_result=True` by default. Set it to
  `False` for private scenes or encounters, including actor-only views.
  Use `None` for unknown disclosure. Both suppress party delivery. Missing
  policy on stored legacy fixtures is treated as private. No command text
  or model output changes this policy.

## Commit and dispatch

1. [Store.play](../ai_dm/database/store.py) commits state, rolls, costs,
   discoveries, the pinned journal and outbox together. The existing scoped
   phase index separates the private `resolve` row and the optional public
   `party` row for the same action. Only `resolve` is a mechanics phase.
   The second delivery never advances the campaign revision.
2. Only after commit, [GameplayService](../ai_dm/gameplay.py) can pass a
   fixed observable fact to the optional narrator. The [v2 prompt](../ai_dm/prompts.py)
   requests one style, with a two-second timeout, 16-token budget and
   128-byte response limit. [Server templates](../ai_dm/narration.py)
   supply all wording. A missing provider, timeout, malformed or extra
   fields, or replay selects the plain factual sentence. No player input,
   identifiers, private result, scene text, model prose or game tools cross
   this boundary. The headless profile provisions no campaigns or provider.
3. [Discord transport](../ai_dm/commands.py) defers privately. The two
   destinations claim, send and acknowledge independently. A private send
   failure cannot change or expand the separately authorized party message.
   A public failure never substitutes a receipt for the player's mechanics.
4. At public claim and again immediately before channel dispatch, recheck
   the owning actor, scope, exact claim, committed result and definition.
   Read the audience and visible facts last, outside the previous snapshot.
   No unrelated asynchronous work intervenes before `channel.send`. Mentions
   are disabled. Revocation or uncertainty at that last check blocks the post.

MongoDB and Discord cannot make dispatch atomic. Changes after the last
reads can race the send. Once initiated, it cannot reliably be cancelled
or recalled.

## Recovery

Inspect `recorded(actor, scope, Phase(action_id=..., phase_id="resolve"))`
and `outstanding(actor, scope)` for the original action. Follow
[M1 reconciliation](M1_PERSISTENCE.md#commit-deduplication-and-recovery).

- Replaying the same authorized interaction and intent can claim **only
  queued destinations**. It never creates a missing party row, repeats
  narration, rolls or spends again. A competing callback can claim one or
  both queued results while the first narrator is waiting.
- A confirmed send becomes `delivered`. A failed send or failed final guard
  becomes `uncertain` when acknowledgement is possible. An interrupted
  acknowledgement can leave `sending`. Never automatically resend these
  states. Inspect each destination independently. Use independent evidence
  to reconcile ambiguity. Never recover by issuing a new action ID.
- This is additive v1 storage with no new indexes. Existing private rows
  remain private, even if the current policy permits sharing. A previous
  draft's public-only `resolve` row requires manual reconciliation. It cannot
  be repurposed as private or automatically promoted to a new party row.

## Evidence

Use Python 3.10 and the [authenticated disposable prerequisites](M1_PERSISTENCE.md#reproduction-and-evidence).
The native smoke starts a fresh loopback replica set and Redis, rejects
anonymous access and restarts the headless bot. The [Compose check](../.github/workflows/m1-selfhost.yml)
runs the same assertions.

```sh
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server
```

| ID | Reproducible check |
| --- | --- |
| T11 | [NarrationTests](../tests/unit/managed_narration_test.py) covers fixed facts, injection, timeout, unknown policy and wrong routes. [ExplorationTests](../tests/unit/managed_exploration_test.py) rejects unbound cues and retroactive publication. |
| G01, G02 and scoped T31 | [Registration](../tests/unit/managed_commands_test.py) and [narration_checks](../tests/selfhost/persistence.py) exercise the registered callback across 19 channels reusing the same guild, owner, PC and interaction IDs. Full snapshots and dice traps guard private counts. The model observes only a safe sentence after both queued rows and mechanics are committed. |
| Scoped T33 and O02 | The same harness interrupts each claim separately, fails each send independently, loses an acknowledgement, races a duplicate, and replays legacy private data and partial deliveries across restart. The `after_claim` tests revoke combat and exploration disclosure during the final authority lookup. Only private mechanics arrive. Restoring sharing cannot reopen the uncertain party row. |

ADRs 0001–0004 remain unchanged. Tests use synthetic fixtures and mocked
interactions. Live Discord, external providers, expired-token recovery,
exactly-once external delivery, M3 reactions, imports, full adventure and
full T31/T33/O02, backup restore and deployment are outside this evidence.
