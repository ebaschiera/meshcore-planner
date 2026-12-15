#!/usr/bin/env bash
# Copy the local map data to the cache bucket of the cloud planner. update_local_data.sh runs it after
# every monthly refresh (prepared sites expire after 35 days); by hand the first time, or after a failure.
#
#   scripts/upload_cloud_cache.sh gs://BUCKET --dry-run    list what would be copied
#   scripts/upload_cloud_cache.sh gs://BUCKET              copy; interrupted, it goes on where it was
#
# Only what a calculation reads: not the OpenStreetMap extracts (osm_pbf), the Overpass answers (osm, they
# expire after 30 days), the analyzer samples, or nodes.json, which the cloud downloads by itself.
# Not solar either: its file names hold exact coordinates, also of the arrivals chosen at home, and a
# monthly copy would bring back what the bucket deletes. Nothing is deleted from the bucket.
#
# gcloud uses the account logged in on the host, or the service account named in
# CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT, which can write to this bucket only (infra/modules/planner/uploader.tf).
set -euo pipefail

BUCKET="${1:-}"
DRY=()
[[ "$BUCKET" == gs://?* && $# -le 2 && "${2:---dry-run}" == "--dry-run" ]] || {
    echo "uso: $0 gs://BUCKET [--dry-run]" >&2; exit 2; }
[[ $# -eq 2 ]] && DRY=(--dry-run)
BUCKET="${BUCKET%/}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# never while the monthly refresh is rewriting the same files
exec 9> cache/update_local_data.lock
flock -n 9 || { echo "aggiornamento mensile in corso: riprovare quando ha finito" >&2; exit 1; }

# only the version of the prepared sites that the code reads
SITES="$(.venv/bin/python -c 'from mcplan import tilestore
print(f"sites/{tilestore.SITES_FOLDER}")')"

for dir in "$SITES" dem landcover osm_local dem_fine; do
    [[ -d "cache/$dir" ]] || { echo "manca cache/$dir" >&2; exit 1; }
    echo "== $dir ($(du -sh "cache/$dir" | cut -f1))"
    gcloud storage rsync -r "${DRY[@]}" --exclude='.*\.(part|tmp)$|^meta\.json$' "cache/$dir" "$BUCKET/$dir"
done

# last: meta.json says which area the store covers, and a tile missing from the store counts as empty.
# Uploaded first, it would make a calculation started meanwhile see no roads at all
echo "== osm_local/meta.json"
if [[ ${#DRY[@]} -eq 0 ]]; then
    gcloud storage cp cache/osm_local/meta.json "$BUCKET/osm_local/meta.json"
fi
echo "finito"
