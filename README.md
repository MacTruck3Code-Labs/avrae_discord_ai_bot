# Discord AI Dungeon Master (Avrae-based)

## M5 AI orchestration target (proposed; not implemented evidence)

Ordinary `/avrae-dm action:<natural-language text>` requests must reach a bounded LLM coordinator, not require a local phrase match. The model iteratively requests typed, authorized campaign and Avrae tools, clarifies ambiguity, proposes actions, and narrates committed results. Server-derived identity, campaign scope, edition, revision and audience remain authoritative. Deterministic services validate legality, roll dice, spend resources and commit state/journal/outbox atomically. No arbitrary database queries, executable model output, raw Avrae flags or model-selected credentials. Filter data before model exposure and again before delivery; separate NPC/DM knowledge from player narration. Pending player reactions suspend execution until authorized choice or deterministic timeout; never let the model choose for a player. Private delivery failure must not become public disclosure.

Implementation sequence: #72 provider, #73 registry, #74 coordinator, #75 context, #76 execution, #77 narration, #78 reactions, #79 NPC decisions, #80 delivery, #81 acceptance. #66 remains the operator-approved real-model gate; #33/#34 require integrated evidence. Preserve existing offline fixtures and deterministic services; no live calls or deployment without separate authorization. Human approval and merge required.

See [LLM orchestration decision](docs/decisions/llm-orchestration.md) for details.


- [Offline bookshelf acceptance](docs/M5_MODEL_ACCEPTANCE.md) tests the registered command with scripted chat and independently saved campaigns. Real-model behavior remains unverified.
- M5.2 adds [persistent synthetic adventure play](docs/M5_WORLD.md). Selected players use `/avrae-dm action:Begin the adventure` to start or resume.
- M5.AI.5 connects [private action confirmation to deterministic mechanics](docs/M5_MECHANICAL_EXECUTION.md) for scoped exploration, combat, charged gear and charted movement with an injected offline provider.
- M5.AI.4 adds [private scene context](docs/M5_CAMPAIGN_CONTEXT.md) for visible subjects, earned clues, citations and shared terrain. See M5.2 for saved visits. Broader memory remains separate.
- M5.AI.3 adds an [opt-in offline action coordinator](docs/M5_ACTION_COORDINATOR.md) for private tool reads and player-confirmed combat proposals. The default bootstrap has no provider.
- M5.1 adds [private synthetic adventure import and chapter selection](docs/M5_ADVENTURES.md). Use `/avrae-setup instruction:show adventures` to inspect the current start.
- M4.7 adds [immutable synthetic releases and rollback](docs/M4_RELEASES.md). Hosts can inspect the current selection with `/avrae-setup instruction:releases synthetic`.
- M4.6 adds [private host review and approval](docs/M4_REVIEW.md) for extracted synthetic jobs. Approval leaves all content inactive.
- M4.5 adds [edition and house rules](docs/M4_RULES.md) with private citations and scoped, approved synthetic rules. Try `/avrae-dm action:Find rules about silver shelf` in the test campaign.
- M4.4 [imported automation](docs/M4_AUTOMATION.md) exercises approved synthetic spells, charged gear and patrol creatures through the headless player command.
- M4.3 [private candidate extraction](docs/M4_EXTRACTION.md) lets hosts inspect labelled staged records, conflicts and missing values through the local CLI.
- M4.2 [private sourcebook staging](docs/M4_INGESTION.md) supports bounded prose, paged JSON, manual entries and descriptive Pack items. The [text PDF profile](docs/M4_INGESTION.md#text-pdf-profile) uses an isolated Linux worker.
- M4.1 [private campaign setup](docs/M4_SETUP.md) lets a preauthorized host create a campaign and delegates review or change its reaction timeout.
- M3.6 [effects and death saves](docs/M3_EFFECTS.md) resolves conditions, damage, concentration and turn effects in opted-in headless patrols.
- M3.5 [autonomous NPC turns](docs/M3_NPC.md) adds bounded movement, attacks and reactions in synthetic patrols. End your turn through `/avrae-dm` and check private reactions there.
- M3.4 [Ready and opportunity attacks](docs/M3_READY.md) adds private decisions for voluntary movement and visible steps in synthetic sparring encounters.
- M3.3 [player reactions](docs/M3_REACTIONS.md) pause supported casts and hits. Use `/avrae-dm action:Check my reaction` for private choices and recovery.
- M3.2a [local battle maps](docs/M3_MAPS.md) accompany visible movement in opted-in encounters. Use `/avrae-dm action:Show the battle map` for a private copy.
- M3.2 [movement and targeting](docs/M3_SPATIAL.md) derives distance, cover and area targets from a provisioned 2014 grid. Try `/avrae-dm action:I move 15 feet northeast.`
- M3.1 [scoped initiative](docs/M3_INITIATIVE.md) tracks PC turns and action budgets in provisioned headless encounters. Use `/avrae-dm action:I end my turn.` to advance when no decision is pending.
- M2.7 [private D&D Beyond refresh](docs/M2_REFRESH.md) applies host-reviewed offline Avrae exports after player confirmation.
- M2.6 [outcome narration and delivery](docs/M2_NARRATION.md) shares observable combat and exploration outcomes in the campaign channel by default and sends mechanics privately to the actor.
- M2.5 [headless combat](docs/M2_COMBAT.md) resolves synthetic Fireball and Spark Lance actions with private, recoverable results.
- M2.4 [headless exploration](docs/M2_EXPLORATION.md) resolves synthetic bookshelf checks, saving throws and private discoveries.
- M2.3a [standalone managed commands](docs/M1_COMMANDS.md) replace the M1 command hierarchy in headless mode.
- M2.3 [character inventory](docs/M2_INVENTORY.md) answers private arrow and torch counts and tests transactional item changes in the headless harness.
- M2.2 [deterministic rules previews](docs/M2_RULES.md) check synthetic actions without rolling or writing state.
- M2.1 [typed action interpretation](docs/M2_INTENT.md) supports private previews with an injected mock provider. No endpoint is enabled.
- M1.4 [local character association and detached Avrae mechanics](docs/M1_AVRAE.md) covers one-time import through the headless dm callback.
- M1.3 [managed Mongo persistence](docs/M1_PERSISTENCE.md) includes scoped grants, transactional checkpoints and delivery recovery.
- M1.2 [managed command boundary](docs/M1_COMMANDS.md): authorization contracts and private command registration; no production campaign authority or Discord login.
- M1.1 headless self-host validation: [isolated Docker guide](docs/M1_SELFHOST.md). No live Discord deployment.

**M1.4 adds one-time local character association in headless mode.** Operator enrollment, live Discord and AI gameplay remain gated. This is not a functioning AI Dungeon Master. The goal is a self-hosted Discord DM with natural-language gameplay, autonomous NPCs and operator-managed adventures and sourcebooks. Upstream Avrae provides dice, character sheets, combat tracking and automation. See [original upstream README at the baseline](https://github.com/avrae/avrae/blob/ed67f41739733b07e75e592bf87f44bce19b6b2f/README.md), [upstream Docker notes](README-docker.md), [assessment](docs/REPOSITORY_ASSESSMENT.md), [agent instructions](AGENTS.md) and [implementation plan](docs/IMPLEMENTATION_PLAN.md).

| Capability | Status |
| --- | --- |
| Dice, checks/saves, attacks, spellbook, initiative, effects, counters, coinpurse | Selected detached primitives tested with synthetic data |
| Sheet imports and bestiary/tome/pack support | Existing code; external availability conditional |
| /avrae-dm and /avrae-setup | Headless registration and permission contract; deny without current persisted authority |
| Campaign persistence | Scoped PC snapshots, checkpoint journal and outbox |
| Player reactions | Headless Shield, Counterspell, Ready and opportunity attacks in provisioned 2014 and 2024 grids |
| NPC autonomy | Headless synthetic patrols with private player interrupts |
| Imported automation | Explicitly activated synthetic releases in fixture-provisioned play. Staged records remain inert |
| Sourcebook review | Private extraction via CLI, host corrections, approval, publication, activation and rollback via setup |
| Production Docker, backup/restore and integrated gameplay | Not validated |

V1 aims at complete play of a supported adventure, not every D&D mechanic, graphical VTT, OCR, commercial download or unrestricted prose-to-code conversion. Unsupported mechanics must be clearly reported.

## Proposed architecture

```mermaid
flowchart TD
  P["Player /avrae-dm"] --> D["Discord gateway"]
  O["Operator /avrae-setup"] --> D
  D --> Auth["Authorization and campaign routing"]
  Auth --> I["Typed intent / LLM provider"]
  Auth --> S["Setup and import"]
  I --> R["Rules and action coordinator"]
  R --> Q["Reaction coordinator"]
  R --> V["Avrae adapter"]
  R --> W["World and adventure"]
  S --> C["Versioned content and retrieval"]
  C --> R
  C --> W
  V --> J["Transactional repository / journal"]
  Q --> J
  W --> J
  S --> J
  J --> M[("MongoDB")]
  S --> F[("Protected document volume")]
  J --> N["Filtered outcome / narrator"]
  N --> D
  D -. "Upstream coordination" .-> Redis[("Redis")]
```

```mermaid
stateDiagram-v2
  [*] --> Proposed
  Proposed --> Rejected: invalid
  Proposed --> Validated
  Validated --> Checkpoint
  Checkpoint --> Waiting: eligible human
  Waiting --> Checkpoint: verified response or configured decline
  Checkpoint --> Checkpoint: legal NPC or nested trigger
  Checkpoint --> Committed: execute and persist
  Committed --> Delivered: filtered narration or summary
  Committed --> Committed: retry delivery only
  Rejected --> [*]
  Delivered --> [*]
```

Single Python process using disnake, Avrae d20 and automation, Pydantic v1, Motor/PyMongo, MongoDB and Redis. LLM provider remains configurable; no paid provider chosen. Proposed local replica set for atomic commits; no PostgreSQL or extra vector database. Campaign-scoped snapshots reuse Avrae models; separate inventory, world, reaction and content records avoid global state and bypass. See [ADRs](docs/decisions/).

## Repository layout

Existing: dbot.py (bot), cogs5e/ (mechanics/cogs), gamedata/ (compendium), aliasing/ (legacy customization), ddb/ (external integration), utils/ (config/services), scripts/ (indexes), tests/ (unit, mocked Discord E2E and gamedata), docs/ (upstream Sphinx plus M0 docs), Dockerfile and Compose files. M1.2 adds ai_dm/commands.py and permissions.py. M1.3 adds ai_dm/database for managed storage and its typed records. M1.4 adds ai_dm/association.py and ai_dm/integrations/avrae.py. M2 adds typed intent, prompts, scoped rules, read-only planning and campaign inventory. M4 adds private setup and sourcebook staging. M5 adds scoped adventure selections and saved room progression.

## Installation and configuration

Verified from manifests, not a successful boot: Dockerfile uses linux/amd64 Python 3.10, pip, Git dependencies (Draconic master and automation-common v4.4.0), and downloads an AWS CA bundle. Compose requires Docker/Compose, builds bot, and starts MongoDB, Redis 7 and mongo-express. Native development uses Python 3.10, Git, pip, MongoDB and Redis. A real Discord test application/token is required for live bot use, not mocked tests. Upstream README's older minimum versions are not a tested compatibility matrix. Production readiness requires pinned DB images and dependency revisions, verified no-private-service startup and lawful game data.

For source inspection/development only:

```sh
git clone https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot.git
cd avrae_discord_ai_bot
python3.10 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r tests/requirements.txt
```

Do not run the existing Compose stack on an exposed host: it publishes database/admin/cache ports, uses sample root credentials and copies the build context. No .dockerignore was present in the baseline; M1 must exclude secrets and private files from images, not merely Git. Existing Docker instructions are upstream development notes only; never use down -v on campaign storage. For an authorized isolated development environment after reviewing these issues, the existing commands are docker compose config --quiet and docker compose up --build with docker/env supplied privately. No AI command will become available by running them. Do not start against production data. M1 will provide a safe self-host profile, example config, health checks, local data bootstrap, no-op external clients, and a verified start/stop procedure; M6 will validate deployment and restore.

| Existing environment variable | Meaning / caveat |
| --- | --- |
| DISCORD_BOT_TOKEN | Own bot token for live connection; never commit |
| TESTING, ENVIRONMENT | Existing dev mode / environment; TESTING uses presence/truthiness, not string false |
| MONGO_URL, MONGODB_DB_NAME | Mongo URI (localhost default), database (avrae default) |
| REDIS_URL, REDIS_DB_NUM | Redis endpoint/db; localhost default |
| NO_DICECLOUD, NO_DICECLOUDV2, DCV2_NO_AUTH | External integration controls; verify startup behavior |
| DICECLOUD_USER/PASS/TOKEN, DICECLOUDV2_USER/PASS | Conditional external sheet integration |
| GOOGLE_SERVICE_ACCOUNT | Conditional Google service account JSON; fallback avrae-google.json |
| DDB_AUTH_SERVICE_URL, DDB_AUTH_SECRET, DDB_AUTH_WATERDEEP_SECRET, CHARACTER_COMPUTATION_ENDPOINT | Hosted DDB services, not required target functionality |
| LAUNCHDARKLY_SDK_KEY, KAFKA_BOOTSTRAP_SERVER, KAFKA_API_KEY/SECRET, DD_SERVICE | Hosted flag, analytics and telemetry integrations; disable in self-host profile |
| DRACONIC_SIGNATURE_SECRET, DEFAULT_PREFIX, NUM_CLUSTERS, NUM_SHARDS, RELOAD_INTERVAL, HEALTHCHECK_PORT | Upstream signing, command, cluster, data reload and health settings; review before use |
| DISCORD_OWNER_USER_ID | Upstream test/owner setup, not a substitute for scoped operator authorization |

See utils/config.py for exact names/defaults and upstream README for remaining hosted knobs. Planned configuration (names not finalized): operator IDs/roles, guild and campaign scope, LLM endpoint/model/credential/budgets, protected content directory/limits, explicit edition, timeout and data retention policies. No new variables are implemented in M0.

## Managed commands (headless)

Only two standalone guild commands are registered. There are no aliases or subcommands. Existing upstream commands remain isolated.

| Command | Access | Options |
| --- | --- | --- |
| `/avrae-dm` | Authorized players | Required natural-language `action` text |
| `/avrae-setup` | Authorized operators only | [Private campaign setup](docs/M4_SETUP.md), optional instruction and [host attachment](docs/M4_INGESTION.md#setup-and-status) |

Observable actions and verified consequences go to the originating campaign channel by default. Rolls, costs, inventory and earned private clues go only to the acting player. Explicitly private scenes and unknown visibility suppress party delivery. See [routing and recovery](docs/M2_NARRATION.md).

Authorized players need no administrator privileges. Setup checks current operator scope at dispatch, service and callback.

## Intended workflows (partially implemented)

Players use `/avrae-dm action:<natural-language text>` for all gameplay. In headless tests, `/avrae-dm action:associate my character` associates a staged character. `/avrae-dm action:How many arrows do I have?` returns a private count without rolling. For a bound D&D Beyond PC, [stage an authorized Avrae export](docs/M2_REFRESH.md) and use `/avrae-dm action:Refresh my character` for a private review.

In a provisioned headless encounter, `/avrae-dm action:I cast Fireball at the goblin.` spends a slot only after validation. Unknown or unsupported interruptions block execution. In a provisioned headless scene, `/avrae-dm action:Search the bookshelf` uses the scoped rule and rolls only when required. In an opted-in grid, supported reactions pause play and offer private controls through `/avrae-dm`. In a provisioned patrol, NPCs take their scheduled turns and react to movement.

In headless tests a host can open `/avrae-setup` in a [reserved channel](docs/M4_SETUP.md#prepare-a-channel), choose edition, party, reaction timeout and an empty manifest, then review and confirm privately. A delegated operator can inspect that campaign and update the timeout. Hosts can [stage authorized originals](docs/M4_INGESTION.md) by attachment or private CLI. After private extraction, use `/avrae-setup instruction:review synthetic JOB` to inspect and [approve an exact selection](docs/M4_REVIEW.md). Then [publish and activate](docs/M4_RELEASES.md) separately. Rollback preserves history and pinned items. Play still requires independently supplied ownership, encounters and gear. Hosts can separately [approve and select an adventure template](docs/M5_ADVENTURES.md). Selected players can [explore a saved world](docs/M5_WORLD.md) with independently staged characters. OCR and paid-book downloads are out of scope.

## Testing

Existing [test guide](tests/README.md) describes pytest unit, mocked Discord E2E and gamedata simulations. Use dedicated disposable Mongo/Redis, install tests/requirements.txt, set NO_DICECLOUD=1, DISCORD_OWNER_USER_ID to a test ID, MONGO_URL and REDIS_URL to isolated services, TESTING=1. Existing CI command: pytest -m "not gamedata" tests/. Fixture-only simulations require TEST_GAMEDATA_BASE_PATH and TEST_SIMULATION_BASE_PATH as needed; don't run privileged gamedata workflow or use private data. Existing docker-compose.ci.yml uses separate test image but sample credentials and published ports: isolate it and never point at gameplay DB. No tests executed or claimed passed in M0. See plan for proposed test IDs.

## Persistence, backup and security

The [M1.3 store](docs/M1_PERSISTENCE.md) uses a Mongo replica set for revisioned campaign state, an action journal and an outbox. Redis is ephemeral. Include the protected sourcebook volume alongside Mongo. Restore verification remains planned. Backup procedure to validate: pause writes/imports, take consistent authenticated DB backup and document-volume snapshot, record schema/release/checksum manifest, encrypt and restrict backup; restore into isolated DB/storage, verify hashes and migrations, reconcile outbox and pending reactions before allowing play. Never delete named volumes casually. Exact production commands and recovery objectives are M6 deliverables, not verified here.

Security: deny untrusted callers at transport and services, revalidate interactions, scope all queries/cache keys, prevent legacy bypass, no raw model code/DB operations, filter secrets before model and send, redact logs and disable unnecessary analytics/sync, restrict network and admin tools. Use private content only with processing rights; no public fallback on private delivery failures. Retain GPLv3 license and upstream notices; content licenses separate. See [assessment](docs/REPOSITORY_ASSESSMENT.md) for blockers: empty compendium bootstrap, external service dependencies, non-atomic upstream commits, legacy bypass and untested self-host startup.

## Roadmap

M0 assessment/docs → M1 runtime/state → M2 natural-language gameplay → M3 interruptions/NPCs → M4 setup/import → M5 adventure → M6 integrated validation. Feature PRs target their phase branch (`release/mN`). Clarence approves the combined phase PR to `main`. See [milestone integration](docs/IMPLEMENTATION_PLAN.md#milestone-integration) and [acceptance tests](docs/IMPLEMENTATION_PLAN.md#mandatory-acceptance-traceability).
