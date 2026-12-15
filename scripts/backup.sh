#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
FILE="backups/barior-$(date -u +%Y%m%dT%H%M%SZ).dump"
TMP="$FILE.tmp"
trap 'rm -f "$TMP"' EXIT HUP INT TERM
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$TMP"
test -s "$TMP"
mv "$TMP" "$FILE"
echo "$FILE"
