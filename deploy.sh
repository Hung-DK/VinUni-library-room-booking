#!/usr/bin/env bash
# Put the last commit of main online, on Railway. The setup is described in docs/online.md.
#
#   ./deploy.sh app         the web app. The data stays as it is
#   ./deploy.sh database    MySQL with new sample data. DELETES everything that was entered online
set -euo pipefail
cd "$(dirname "$0")"

if [[ "${1:-}" != app && "${1:-}" != database ]]; then
    sed -n '4,5s/^# *//p' "$0"
    exit 1
fi

# Upload a copy of main. So private files like .env and other branches stay on this computer
copy="$(mktemp -d)"
trap 'rm -rf "$copy"' EXIT
git archive main | tar -x -C "$copy"

if [[ "$1" == app ]]; then
    railway up "$copy" --path-as-root --service app --ci
else
    # The sample data is made around the current time. The demo accounts get the private password.
    DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' online.env | tr -d '\r')"
    [[ -n "$DEMO_PASSWORD" ]] || { echo "DEMO_PASSWORD is missing in online.env" >&2; exit 1; }
    export DEMO_PASSWORD
    python=.venv/bin/python
    [[ -x "$python" ]] || python=.venv/Scripts/python     # Windows
    "$python" "$copy/database/generate_seed.py"
    railway up "$copy/database" --path-as-root --service mysql --ci
fi
echo "Uploaded. The new version starts within about a minute."
