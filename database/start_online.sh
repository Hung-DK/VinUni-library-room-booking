#!/usr/bin/env bash
# Starts MySQL in the online version. Only the Dockerfile in this folder uses it. See docs/online.md.
# A normal restart keeps the database. But if the SQL files are not the ones that the database was
# built with, for example after new sample data, this DELETES the database and builds a new one.
set -euo pipefail

[[ -d /docker-entrypoint-initdb.d ]] || { echo "This only runs inside the MySQL image" >&2; exit 1; }

disk=/var/lib/mysql
version="$(cat /database/*.sql | sha256sum)"

if [[ "$(cat "$disk/version" 2> /dev/null)" != "$version" ]]; then
    echo "New SQL files: building the database again"
    find "$disk" -mindepth 1 -delete
fi

# The MySQL image runs this file only when the disk is empty. The version is saved at the end:
# if something fails, the next start tries again.
echo "bash /database/reset_db.sh && echo '$version' > $disk/version" > /docker-entrypoint-initdb.d/build.sh

exec docker-entrypoint.sh "$@"
