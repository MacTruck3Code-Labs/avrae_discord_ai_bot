#!/bin/sh
set -eu
password="$(cat /run/secrets/redis_app)"
case "$password" in
  ''|*[!a-f0-9]*) echo "Invalid Redis secret format" >&2; exit 1 ;;
esac
[ "${#password}" -eq 64 ] || { echo "Invalid Redis secret length" >&2; exit 1; }
umask 077
printf 'bind 0.0.0.0\nprotected-mode yes\nrequirepass %s\nappendonly yes\ndir /data\n' "$password" > /run/redis-config/redis.conf
unset password
chown redis:redis /run/redis-config/redis.conf
exec /usr/local/bin/docker-entrypoint.sh redis-server /run/redis-config/redis.conf
