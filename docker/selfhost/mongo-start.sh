#!/bin/bash
set -euo pipefail
# Mongo's keyfile must be owned by the image's mongodb account and not group/world-readable.
install -m 0400 -o mongodb -g mongodb /run/secrets/mongo_key /run/mongo-key/replica.key
exec /usr/local/bin/docker-entrypoint.sh mongod --bind_ip_all --replSet avrae-rs --keyFile /run/mongo-key/replica.key
