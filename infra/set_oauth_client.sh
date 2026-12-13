#!/usr/bin/env bash
# Gives IAP the OAuth client that asks visitors for their Google account. Done by hand, once: in a
# project without an organization Terraform cannot create the client, and this way the secret stays
# out of its state too. Run it in a terminal: it asks for the client ID and the secret.
set -euo pipefail

PROJECT="${1:-meshcore-planner}"
REGION="${2:-europe-west1}"
SERVICE="${3:-mcplan-web}"

read -rp "ID client: " id
read -rsp "Client secret (non viene mostrato): " secret
echo
[[ "$id" =~ ^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$ ]] || {
    echo "L'ID client deve finire con .apps.googleusercontent.com" >&2; exit 1; }
[[ "$secret" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "Il secret è vuoto o contiene caratteri inattesi" >&2; exit 1; }

umask 077
file="$(mktemp --suffix=.yaml)"
trap 'rm -f "$file"' EXIT
cat > "$file" <<YAML
access_settings:
  oauth_settings:
    client_id: "$id"
    client_secret: "$secret"
YAML

# the output is dropped because it may repeat the settings
gcloud iap settings set "$file" --project="$PROJECT" --resource-type=cloud-run \
    --region="$REGION" --service="$SERVICE" > /dev/null
echo "Client OAuth collegato a $SERVICE. URI di reindirizzamento da avere nel client:"
echo "https://iap.googleapis.com/v1/oauth/clientIds/$id:handleRedirect"
