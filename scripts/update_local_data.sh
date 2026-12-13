#!/usr/bin/env bash
# Monthly refresh of the local data: OpenStreetMap extracts and store, then the candidate sites of every
# tile. Run by cron on the host (see README, "Aggiornamento mensile"), never in the container.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$ROOT/cache/update_local_data.log"
PY="$ROOT/.venv/bin/python"
cd "$ROOT" || exit 1

exec 9> "$ROOT/cache/update_local_data.lock"
flock -n 9 || { echo "aggiornamento già in corso" >&2; exit 1; }

status=0
{
    echo "=== $(date -Is) inizio"
    # with no new extracts the old store stays in use, and only the tiles due are built
    timeout 8h nice -n 15 "$PY" -u -m mcplan.osm_local || { status=1; echo "archivio OSM non aggiornato"; }
    timeout 4h nice -n 15 "$PY" -u -m mcplan.prepare || { status=1; echo "alcuni riquadri non sono pronti"; }
    echo "=== $(date -Is) fine, esito $status"
} >> "$LOG" 2>&1
tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit $status
