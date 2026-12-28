#!/bin/sh
set -eu
cd "$(dirname "$0")"
test -t 0 || exit 1
exec 9>/tmp/tg-archiver-login.lock
flock -n 9 || exit 1
docker compose stop archiver
trap 'docker compose start archiver' EXIT
docker compose run --rm --no-deps archiver python -B -m app.login
