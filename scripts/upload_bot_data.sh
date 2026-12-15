#!/usr/bin/env bash
# Send the extract of the bot database (mcplan/botextract.py) to the cloud planner. Run by cron on the host
# once a day: after 7 days without news no repeater counts as verified by the bot.
#
#   scripts/upload_bot_data.sh gs://BUCKET
#
# gcloud uses the account logged in on the host, or the service account named in
# CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT, which can write under bot/ only (infra/modules/planner/uploader.tf).
set -uo pipefail

BUCKET="${1:-}"
[[ "$BUCKET" == gs://?* && $# -eq 1 ]] || { echo "uso: $0 gs://BUCKET" >&2; exit 2; }

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$ROOT/cache/upload_bot_data.log"
cd "$ROOT" || exit 1
TMP="$(mktemp -d)" || exit 1
trap 'rm -rf "$TMP"' EXIT

status=0
{
    echo "=== $(date -Is) inizio"
    # if the extract fails the one in the bucket stays: the planner warns when it gets old
    if .venv/bin/python -m mcplan.botextract "$TMP/observed.db"; then
        timeout 10m gcloud storage cp "$TMP/observed.db" "${BUCKET%/}/bot/observed.db" < /dev/null \
            || { status=1; echo "estratto non caricato"; }
    else
        status=1
    fi
    echo "=== $(date -Is) fine, esito $status"
} >> "$LOG" 2>&1
tail -n 1000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit $status
