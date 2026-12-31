# M1.1 isolated self-host readiness environment

[M1.3](M1_PERSISTENCE.md) adds mandatory managed schema initialization and a transaction
check before readiness. The native and PR smoke tests now also exercise campaign recovery.

Refs [Issue #2](https://github.com/MacTruck3Code-Labs/avrae_discord_ai_bot/issues/2), T01, T34,
O03. This path establishes **headless readiness only**. It does not authenticate to Discord, process
player commands, install the production bot, or prove later campaign action transactions. The inherited
Docker Compose configuration is retained as an upstream reference, not an approved self-hosted environment.
Do not run the inherited stack for this milestone: it publishes database ports and uses sample credentials.

Headless readiness checks registration of only `/avrae-dm` and `/avrae-setup`. No command-name configuration or Discord token is needed. See the [managed command contract](M1_COMMANDS.md).

## Scope and prerequisites

Use a disposable Docker Engine/Compose v2 workspace with no live workload data or private credentials.
Initial base images are pinned to the publisher's manifest digests, resolved for Python 3.10 slim
Bookworm, MongoDB 7.0 and Redis 7.4. The dependency lock pins all 67 Python runtime packages and both
Avrae Git revisions. The retained Motor 3.4/PyMongo 4.7 baseline supports MongoDB 7.0 but not MongoDB 8.0
per the [Motor compatibility matrix](https://motor.readthedocs.io/en/stable/requirements.html).
Motor critical support ends May 14, 2027; selecting PyMongo Async and proving broader Avrae compatibility
is a separate reviewed dependency decision, not silently part of this pull request.

The Python build uses a temporary build stage with system Git/compiler packages from Debian; the runtime
does not include them. Version pins are not a full reproducible system-package or artifact-signature audit.
The image is not released or deployed. The base images are third-party software under their published
licenses; keep upstream GPL notices. No D&D commercial content or production sourcebook is included in
the bootstrap. The only seeded content is an original, synthetic source metadata record with no game rules.
No license is asserted for inherited test compendium content, which the dedicated build excludes.

## Run in a disposable workspace

From the reviewed revision, use the separate Compose file. Ensure the repository path is accessible
to your container runtime and no other project shares these volumes. The setup generates distinct
random local credentials and refuses an existing target directory. Protect the containing directory
(mode 0700); individual files are read-only for Compose bind mounts. Do not put real credentials into
the smoke environment or commit the generated files.

```sh
python3 scripts/selfhost/generate_secrets.py
docker compose -f docker-compose.selfhost.yml -p avrae-m1 config --quiet
docker compose -f docker-compose.selfhost.yml -p avrae-m1 up --build --wait --wait-timeout 300
docker compose -f docker-compose.selfhost.yml -p avrae-m1 ps -a
docker compose -f docker-compose.selfhost.yml -p avrae-m1 exec -T bot python -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/ready').read().decode())"
```

Expected: MongoDB starts on an internal-only network, the one-shot init establishes a single-node
replica set plus a database-scoped readWrite app account, Redis requires its own password, the actual
inherited Avrae bot object and cogs initialize without Discord login, and readiness verifies authenticated
write/read access to Mongo and Redis. Startup seeds one synthetic source and reloads it through the
inherited compendium. The app is a non-root, read-only container with no capabilities, no host ports
and no route to external services. Mongo and Redis use their official image entrypoints to drop privileges;
their data volumes are writable, and the Mongo keyfile is copied to a restricted temporary location.
An internal network is a containment measure, not a substitute for a future adversarial isolation review.

The root Mongo credential is mounted only for Mongo initialization; the app receives only the scoped
Mongo and Redis credentials. The initialization container verifies existing replica-set membership and
app user roles, and refuses inconsistent credentials rather than silently rotating or resetting them.
The smoke does not require private Avrae, AWS, Discord, analytics, Google, Dicecloud or LLM credentials.
The self-host path explicitly rejects external credential configuration before importing the upstream bot,
uses the disabled/local Beyond client and offline LaunchDarkly, skips DDB game-log connection, and does
not call Discord login. The upstream default remains unchanged outside this path.

To test restart, restart only the isolated bot, check readiness again, and confirm the existing fixture
was not replaced. To stop, use `docker compose -f docker-compose.selfhost.yml -p avrae-m1 down`.
This preserves named volumes and secrets. Do not remove volumes, overwrite secrets, or reuse the project
against another deployment. Recovery after secret mismatch is a separate deliberate action; do not reset
credentials on a populated database. To create another disposable test, choose a unique project and
separate secret directory using `AVRAE_SECRETS_DIR`; use a hidden ignored directory name.

## Evidence and limits

Local development receipt on baseline `0663b6e`: Python 3.10.22 resolved and installed all 67 locked
runtime packages; dependency check passed. Docker Compose v5.8.1 validated the configuration and rendered
four services on an internal network with zero published host ports. Ten offline tests passed. Native
MongoDB 7.0.50 and Redis 7.4.12 binaries were extracted from digest-verified publisher image layers;
the inherited bot booted with authenticated loopback databases twice, returned readiness, loaded the
synthetic source, and shut down cleanly. Anonymous reads and app admin access were denied, and the
fixture remained unique on restart. The first local native attempt encountered a restricted Unix socket;
using TCP loopback only resolved it. The local runtime has no Docker daemon, so the actual image build
and Compose boot are not yet verified. No live Discord login or paid model was used.


- Offline checks: `python -m unittest discover -s tests/selfhost -v` with PyYAML installed. They test
  config rejection, secret generation, internal network/image pins, app permissions and fixture behavior.
- Local native diagnostic: `python -m tests.selfhost.native_smoke --mongod /path/to/mongod --redis-server /path/to/redis-server`.
  Only use verified local executables; it starts disposable loopback-only databases and stops them.
  This does not prove Compose image boot, entrypoint permissions or actual network isolation.
- T01 and T34: do not mark passed until the actual Compose smoke completes, with no private credentials
  and no published ports. A clean restart and negative authorization checks remain part of validation.
- O03: operational documentation is implemented for this headless path only; full deployment,
  migrations, restore, security and Discord gameplay remain gated by later work.

No runtime authorization is granted by these instructions. Human owner authorizes any live deployment.

## CI and inherited workflow boundary

Owner approved disabling the inherited privileged gamedata test and corresponding PR-comment approval
workflows on December 30, 2026. Their unchanged upstream definitions are preserved in
[docs/upstream-workflows](upstream-workflows/README.md), outside the executable workflow directory.
Ordinary upstream test and lint retain their checks with unnecessary OIDC permission removed.
The new M1 self-host smoke runs as a pull request check with contents read only. It uses an isolated
runner project, checks the actual container boot, authenticated and anonymous access, and restart of the
bot before deleting only its disposable CI data volumes. No private sourcebook repository or secrets are
used. Do not trigger inherited deploy, rollback, or private data approval workflows.
