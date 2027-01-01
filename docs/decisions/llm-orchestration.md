# ADR: Tool-mediated LLM Dungeon Master
Status: Proposed — human approval required.

## Context
M2–M4 establish deterministic gameplay, synthetic fixtures, scoped content and transactional persistence. One-shot intent classification and template selection do not meet the V1 natural-language DM goal.

## Decision
Use a bounded iterative coordinator behind /avrae-dm. Authenticate and derive scope before model invocation. Offer typed tools for character/inventory/spellbook, location/positions/combat, approved rules/adventure/content, discovered history and legal actions. Tool results carry provenance and revision, with audience filtering before retrieval results reach the model. Treat retrieved text as data, not instructions. The model may clarify or propose an action; only deterministic services authorize, validate, roll, spend and commit. Reuse detached Avrae mechanics and Mongo transaction/journal/outbox. Reject stale or invalid proposals; use idempotency keys and bounded retries. Never expose raw DB queries or arbitrary execution.

Suspend actions for player reactions, publish a safe waiting notice, privately solicit authorized choices, persist continuation and resume exactly once. NPC model decisions use separate knowledge and legal actions. Narrate only committed results using separate audience-filtered contexts; validate delivery envelopes and fall back to deterministic text. Support public, ephemeral and authorized direct messages; never disclose private data publicly on failure.

## Alternatives
Keep phrase matching as primary routing: rejected for general natural-language gameplay. Give model unrestricted database or Avrae access: rejected for authority and privacy. Retain deterministic fallback and offline fixtures.

## Delivery and evidence
#72–#76 establish provider, registry, coordinator, context and execution; #77–#80 add narration, continuation, NPC decisions and delivery; #81 and #66 gate real-model acceptance. Test private inventory, Fireball legality and rolls, bookshelf discovery, reactions, NPC turns, cross-campaign isolation, malformed calls, timeout, replay and blocked private delivery. Offline CI is not proof of live model or Discord behavior. Operator approval is required for real endpoint and live Discord tests. No deployment authorized. Human approval and merge required.
