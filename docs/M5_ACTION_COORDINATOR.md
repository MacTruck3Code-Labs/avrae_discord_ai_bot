# M5.AI.3 · Offline action coordinator

Refs #74. The two commands remain `/avrae-dm` and `/avrae-setup`.
The [headless bootstrap](../scripts/selfhost/bootstrap.py) accepts an explicit
in-process provider for tests. With an initialized test bot and synthetic
async chat transport, bind it before invoking the registered command.

```python
from ai_dm.integrations.provider import ChatCompletions
from scripts.selfhost.bootstrap import bind_store

store = await bind_store(bot, tool_provider=ChatCompletions("offline", post))
```

The normal bootstrap still calls `bind_store(bot)`. That keeps the existing
local commands and pending response for unmatched requests. No endpoint,
environment variable, dependency, credential, database migration or new
service is required. Omit the injection and restart to revert. Do not
connect a provider or Discord without separate operator approval.

## Player flow

* In a [saved adventure](M5_WORLD.md), begin explicitly and use a private
  review for a visible inspection or a room action. `legal_actions` accepts
  `group="world"` for travel, waiting and the supported offering.
* Enter one action or question. Association, refresh, reaction checks,
  maps, exact citation and quantity requests and complete deterministic
  gameplay commands keep their existing handlers. An imported command
  must match an enabled recipe. Unrecognized wording, including incomplete
  cast or movement phrases, can use the coordinator without a vocabulary
  check. No fallback parser executes after an exchange.
* Questions can return a private rendering of one verified read or a
  preflight preview. Arrow and torch totals use the complete owned pack
  even when the tool page contains only some stacks. An unclear request
  gets a private prompt to submit a more specific action. Equal visible
  labels always require clarification, even across pages. A model choice
  alone cannot establish which instance the player meant.
* A supported action proposal shows the action, target and cost privately.
  Check these before pressing **Confirm action**. Cancel, ignore or let
  the control expire after two minutes if the proposal is wrong, including
  when a question was misclassified. A review cannot roll or spend on its
  own. Controls are single-use and expire on restart. A blocked private
  review has no public fallback.
* A confirmed cast may pause for a player reaction. Use
  `/avrae-dm action:Check my reaction` for authorized recovery. Existing
  reaction policy and player controls own the decision. During a pending
  checkpoint, ordinary exchanges are unavailable.

## Trust and recovery

[ActionCoordinator](../ai_dm/coordinator.py) binds a fresh
[GameplayTools](M5_GAMEPLAY_TOOLS.md) to the interaction, current grant,
linked character, idle campaign and release. It rejects journaled and
reserved combat IDs. The [action-v4 prompt](../ai_dm/prompts.py) receives
up to 512 printable characters. The [provider](M5_TOOL_PROVIDER.md) uses
its default cumulative budgets, including four rounds, eight tool calls,
eight seconds and 16,384 total tokens, with 1,024 completion tokens for
the whole exchange. No automatic retries. A timeout, invalid response,
unissued reference or stale scope fails privately. No payload logging.

The final choice can reference a tool call for a private read, select an
issued legal action for preview or review, request a fixed clarification,
or report unsupported intent. Reads are rechecked before rendering.
The model never supplies text to send, roll results, prices or approval.
The server retains the full preflight attempt outside the wire response.
Transport checks the actor, channel, grant and control again on click.

The [gameplay service](../ai_dm/gameplay.py) reserves the original slash
interaction and confirmation ID together. [Store.play](../ai_dm/database/store.py) compares the full
fresh attempt, including instance, definition, geometry, costs and
affected targets, to the confirmed one inside the execution transaction.
Existing mechanics own interruptions, dice, revision checks, journal and
outbox. Model and Discord I/O stay outside transactions. Existing delivery
checks distinguish the original submission from the component interaction
and filter public facts separately. A failed private result never moves
to the channel. Reconcile uncertain deliveries using the
[existing records](M1_PERSISTENCE.md) before submitting another action.
Do not retry mechanics. Read-only exchanges and unconfirmed reviews have
no durable record. A repeated request before reservation can repeat reads
but the same submission cannot spend twice.

## Handoff and evidence

The [mechanical execution bridge](M5_MECHANICAL_EXECUTION.md) now
executes reviewed exact-instance checks, aimed attacks, supported spells,
charged item actions and charted movement. It uses the existing rule,
cost, reaction and delivery services. Named objects and NPCs need a
verified scene and catalog. No new narration layer.

[Callback tests](../tests/unit/managed_coordinator_test.py) cover portions
of G01–G03, G06, G09, A04 and O02. They invoke the registered command,
then the actual button callbacks, with real provider parsing, tools,
store, reaction engine and detached Avrae mechanics. Synthetic chat
responses use earlier tool data to choose a citation or action. Discord,
database rows, transactions and randomness are simulated. These tests
establish routing, validation and effects. They cannot establish language
understanding, live delivery or replica-set behavior. Real-model testing
remains the separate operator gate.

```sh
python -m unittest tests.unit.managed_coordinator_test
python -m unittest discover -s tests/unit -t . -p 'managed*_test.py'
python -m unittest discover -s tests/selfhost
black --check .
```
