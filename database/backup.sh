#!/usr/bin/env bash
# Back up the database named by DB_NAME in .env, or bring a backup back.
#
#   ./database/backup.sh                   writes backups/<database>_<date>_<time>.sql
#   ./database/backup.sh restore <file>    DELETES the database and loads the backup instead
#
# A backup holds names, emails and password hashes: keep it as private as .env.
# See "Back up and restore" in database/README.md.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-$SCRIPT_DIR/../.env}"
BACKUP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)/backups"

# The first line of every backup. We restore only files that start with it: a dump
# from another program can contain USE, and would then change another database.
FIRST_LINE="-- Written by database/backup.sh"

die() { echo "error: $*" >&2; exit 1; }

if [[ $# -ne 0 && ! ($# -eq 2 && "$1" == restore) ]]; then
    sed -n '4,5s/^# *//p' "$0"
    exit 1
fi

for program in mysql mysqldump; do
    command -v "$program" > /dev/null \
        || die "$program command not found. Add MySQL's bin folder to PATH (see database/README.md)."
done
[[ -f "$ENV_FILE" || -n "${DB_NAME:-}" ]] \
    || die "$ENV_FILE not found. Copy .env.example to .env and fill it in."

# Read KEY=value from the env file without executing it, as in reset_db.sh.
env_value() {
    if [[ ! -f "$ENV_FILE" ]]; then printenv "$1" || true; return; fi
    grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- | tr -d '\r' \
        | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/" || true
}

DB_HOST="$(env_value DB_HOST)"
DB_USER="$(env_value DB_USER)"
DB_PASSWORD="$(env_value DB_PASSWORD)"
DB_NAME="$(env_value DB_NAME)"

[[ -n "$DB_HOST" && -n "$DB_USER" && -n "$DB_NAME" ]] \
    || die "DB_HOST, DB_USER and DB_NAME must be set in $ENV_FILE"
[[ "$DB_NAME" =~ ^[A-Za-z0-9_]+$ ]] \
    || die "DB_NAME may only contain letters, digits and underscores"

# Only you can read the files that this script writes.
umask 077

# Pass credentials through a private temp file, not the command line.
CNF="$(mktemp)"
DUMP="$(mktemp)"        # the backup, before it is finished
trap 'rm -f "$CNF" "$DUMP"' EXIT
chmod 600 "$CNF" "$DUMP"
pw="${DB_PASSWORD//\\/\\\\}"
pw="${pw//\"/\\\"}"
printf '[client]\nhost=%s\nuser=%s\npassword="%s"\n' "$DB_HOST" "$DB_USER" "$pw" > "$CNF"

run_mysql() {
    mysql --defaults-extra-file="$CNF" --default-character-set=utf8mb4 \
        --init-command="SET time_zone='+07:00'" "$@"
}

# Every row has its own INSERT, so the lines of a backup can be counted.
contents() {
    echo "$(grep -c '^CREATE TABLE `' "$1") tables, $(grep -c '^INSERT INTO `' "$1") rows"
}

backup() {
    local file="$BACKUP_DIR/${DB_NAME}_$(date +%Y-%m-%d_%H-%M-%S).sql"
    echo "Backing up database '$DB_NAME' on $DB_HOST"

    # --single-transaction: every table as it was at the same moment, while the app keeps running.
    # --hex-blob: password_hash and password_iv are bytes, not text.
    # --skip-extended-insert, --no-autocommit: one INSERT for each row, one COMMIT for each table.
    # --no-tablespaces, --set-gtid-purged=OFF: nothing that needs special rights or fits only this server.
    # --result-file: on Windows, > would change the line ends.
    mysqldump --defaults-extra-file="$CNF" --default-character-set=utf8mb4 \
        --single-transaction --routines --triggers --events --hex-blob \
        --skip-extended-insert --no-autocommit --no-tablespaces --set-gtid-purged=OFF \
        --result-file="$DUMP" "$DB_NAME"

    # Leave out who created the procedures, triggers, views and the event (DEFINER). That account may
    # not exist on another server. Now they belong to whoever restores them, as after reset_db.sh.
    mkdir -p "$BACKUP_DIR"
    { echo "$FIRST_LINE"
      sed '/^INSERT INTO `/!s/DEFINER=`[^`]*`@`[^`]*`//' "$DUMP"; } > "$file"

    echo "Wrote $file"
    echo "It has $(contents "$file"), and personal data: do not share it."
}

restore() {
    local file="$1" answer
    [[ -f "$file" && -s "$file" ]] || die "$file is missing or empty. Nothing was deleted."
    # mysqldump writes its last line only when everything worked.
    [[ "$(head -n 1 "$file")" == "$FIRST_LINE" && "$(tail -n 1 "$file")" == "-- Dump completed"* ]] \
        || die "$file is not a complete backup from this script. Nothing was deleted."

    echo "This DELETES the database '$DB_NAME' on $DB_HOST and loads this backup instead:"
    echo "$file ($(contents "$file"))"
    echo "Type the name of the database to continue:"
    read -r answer || true
    [[ "$answer" == "$DB_NAME" ]] || die "that is not '$DB_NAME'. Nothing was deleted."

    # The same character set as in reset_db.sh. The backup itself sets the time zones: the
    # no-show event gets back the one it was created with.
    run_mysql -e "DROP DATABASE IF EXISTS \`$DB_NAME\`;
                  CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
    run_mysql "$DB_NAME" < "$file" \
        || die "the backup was not loaded completely. Restore again, or run reset_db.sh."

    if [[ "$(run_mysql -N -B -e 'SELECT @@GLOBAL.event_scheduler')" != "ON" ]]; then
        echo "warning: event_scheduler is OFF, so scheduled events will not run."
        echo "         An admin can enable it with: SET GLOBAL event_scheduler = ON;"
    fi
    echo "Done."
}

if [[ $# -eq 0 ]]; then backup; else restore "$2"; fi
