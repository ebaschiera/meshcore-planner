#!/usr/bin/env bash
# Copies terraform.tfvars of an environment to Secret Manager, where GitHub Actions reads it for the plan
# (envs/prod/github.tf). Run it after every change of the file, or the plan on GitHub works with the old
# values.
#
#   ./push_tfvars.sh prod
#   ./push_tfvars.sh dev
#
# The older versions are destroyed: kept, each one would count against the free versions of the account,
# and one of them may hold an address removed on purpose.
set -euo pipefail

ENV="${1:-}"
PROJECT="${2:-meshcore-planner}" # the secrets of both environments are in prod
[[ "$ENV" == prod || "$ENV" == dev ]] || { echo "uso: $0 prod|dev [PROGETTO]" >&2; exit 2; }

FILE="$(cd "$(dirname "$0")" && pwd)/envs/$ENV/terraform.tfvars"
SECRET="tfvars-$ENV"
[[ -s "$FILE" ]] || { echo "manca $FILE" >&2; exit 1; }

new="$(gcloud secrets versions add "$SECRET" --project="$PROJECT" --data-file="$FILE" --format='value(name)')"
new="${new##*/}"

for v in $(gcloud secrets versions list "$SECRET" --project="$PROJECT" --filter='state!=DESTROYED' --format='value(name)'); do
    v="${v##*/}"
    [[ "$v" == "$new" ]] && continue
    gcloud secrets versions destroy "$v" --secret="$SECRET" --project="$PROJECT" --quiet > /dev/null
    echo "versione $v distrutta"
done
echo "$SECRET: versione $new in uso"
