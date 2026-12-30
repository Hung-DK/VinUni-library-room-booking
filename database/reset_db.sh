#!/usr/bin/env bash
# Rebuild the database from scratch: drop it, create it, then load the SQL
# files in order. For local development only: this DELETES the database
# named by DB_NAME in .env. See database/README.md.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-$SCRIPT_DIR/../.env}"

# Load order matters: seed data goes in before triggers exist (see README).
FILES=(schema.sql seed.sql procedures.sql views.sql security.sql)

die() { echo "error: $*" >&2; exit 1; }

command -v mysql > /dev/null \
    || die "mysql command not found. Add MySQL's bin folder to PATH (see database/README.md)."
[[ -f "$ENV_FILE" || -n "${DB_NAME:-}" ]] \
    || die "$ENV_FILE not found. Copy .env.example to .env and fill it in."

# Read KEY=value from the env file without executing it as shell code.
# Online there is no .env file: the host passes the settings as environment variables.
env_value() {
    if [[ ! -f "$ENV_FILE" ]]; then printenv "$1" || true; return; fi
    grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- | tr -d '\r' \
        | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/" || true
}

DB_HOST="$(env_value DB_HOST)"
DB_USER="$(env_value DB_USER)"
DB_PASSWORD="$(env_value DB_PASSWORD)"
DB_NAME="$(env_value DB_NAME)"
PASSWORD_KEY="$(env_value PASSWORD_KEY)"
DB_ADMIN_PASSWORD="$(env_value DB_ADMIN_PASSWORD)"
DB_MEMBER_PASSWORD="$(env_value DB_MEMBER_PASSWORD)"
DB_LIBRARIAN_PASSWORD="$(env_value DB_LIBRARIAN_PASSWORD)"
DB_REPORT_PASSWORD="$(env_value DB_REPORT_PASSWORD)"
# From where the four accounts may connect. Online the app runs on another computer than
# MySQL, so there it is % (from anywhere). MySQL itself is not open to the internet there.
ACCOUNT_HOST="$(env_value DB_ACCOUNT_HOST)"
ACCOUNT_HOST="${ACCOUNT_HOST:-localhost}"

[[ -n "$DB_HOST" && -n "$DB_USER" && -n "$DB_NAME" ]] \
    || die "DB_HOST, DB_USER and DB_NAME must be set in $ENV_FILE"
[[ "$DB_NAME" =~ ^[A-Za-z0-9_]+$ ]] \
    || die "DB_NAME may only contain letters, digits and underscores"
[[ "$ACCOUNT_HOST" == localhost || "$ACCOUNT_HOST" == % ]] \
    || die "DB_ACCOUNT_HOST must be localhost or %"
for name in PASSWORD_KEY DB_ADMIN_PASSWORD DB_MEMBER_PASSWORD DB_LIBRARIAN_PASSWORD DB_REPORT_PASSWORD; do
    [[ -n "${!name}" ]] || die "$name must be set in $ENV_FILE (see database/README.md)"
done
[[ -f "$SCRIPT_DIR/schema.sql" ]] || die "schema.sql not found; nothing to build"

# Pass credentials through a private temp file, not the command line.
CNF="$(mktemp)"
trap 'rm -f "$CNF"' EXIT
chmod 600 "$CNF"
pw="${DB_PASSWORD//\\/\\\\}"
pw="${pw//\"/\\\"}"
printf '[client]\nhost=%s\nuser=%s\npassword="%s"\n' "$DB_HOST" "$DB_USER" "$pw" > "$CNF"

# Use Vietnam time. The no-show event keeps the time zone it is created with.
run_mysql() {
    mysql --defaults-extra-file="$CNF" --init-command="SET time_zone='+07:00'" "$@"
}

# Print "SET @name = value;". The value is sent as hex, so no character in it
# needs escaping.
set_variable() {
    printf "SET @%s = X'%s'; " "$1" "$(printf '%s' "$2" | od -An -v -tx1 | tr -d ' \n')"
}

# A variable only lasts for one connection, so each file is sent together with
# the variables it needs.
load_seed() {
    { set_variable password_key "$PASSWORD_KEY"
      cat "$SCRIPT_DIR/seed.sql"; } | run_mysql "$DB_NAME"
}

load_security() {
    { set_variable admin_password "$DB_ADMIN_PASSWORD"
      set_variable member_password "$DB_MEMBER_PASSWORD"
      set_variable librarian_password "$DB_LIBRARIAN_PASSWORD"
      set_variable report_password "$DB_REPORT_PASSWORD"
      sed "s/'localhost'/'$ACCOUNT_HOST'/g" "$SCRIPT_DIR/security.sql"; } | run_mysql "$DB_NAME"
}

echo "Recreating database '$DB_NAME' on $DB_HOST"
run_mysql -e "DROP DATABASE IF EXISTS \`$DB_NAME\`;
              CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"

for f in "${FILES[@]}"; do
    if [[ ! -f "$SCRIPT_DIR/$f" ]]; then
        echo "warning: $f not found, skipping"
        continue
    fi
    echo "Loading $f"
    if [[ "$f" == seed.sql ]]; then
        load_seed
    elif [[ "$f" == security.sql ]]; then
        load_security
    else
        run_mysql "$DB_NAME" < "$SCRIPT_DIR/$f"
    fi
done

# The no-show EVENT only runs when the event scheduler is on.
if [[ "$(run_mysql -N -B -e 'SELECT @@GLOBAL.event_scheduler')" != "ON" ]]; then
    echo "warning: event_scheduler is OFF, so scheduled events will not run."
    echo "         An admin can enable it with: SET GLOBAL event_scheduler = ON;"
fi

echo "Done."
