#!/usr/bin/env bash
# Optional: runs Bargainnotificator in Azure Container Apps (see main.bicep for what is created and why).
# The local Kubernetes setup (deploy/local) is the main one; this is for running the bot without your computer on.
#
# Requires: Azure CLI (logged in: az login), Python 3, and config.ini in the repository root. The image is built
# in Azure (az acr build), so Docker is not needed. Works in Azure Cloud Shell and Git Bash.
#
#   NAME_PREFIX=mybargainbot ALERT_EMAIL=me@example.com ./deploy/azure/deploy.sh
#
# Optional: RESOURCE_GROUP (default: <prefix>-rg), LOCATION (default: polandcentral),
#           BUDGET (monthly budget, default 10; 0 = none), CONFIG (path to config.ini),
#           IMAGE_TAG (use bargainnotificator:<tag> already pushed to the registry instead of building it in Azure;
#           needed where ACR Tasks are blocked, e.g. Azure for Students: the script prints how to push).
# Run it again to deploy a new version or a changed config.ini.
set -euo pipefail

: "${NAME_PREFIX:?Set NAME_PREFIX to a short unique name, e.g. NAME_PREFIX=mybargainbot}"
RESOURCE_GROUP="${RESOURCE_GROUP:-${NAME_PREFIX}-rg}"
LOCATION="${LOCATION:-polandcentral}"
ALERT_EMAIL="${ALERT_EMAIL:-}"
BUDGET="${BUDGET:-10}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CONFIG="${CONFIG:-$ROOT/config.ini}"
TEMPLATE="$ROOT/deploy/azure/main.bicep"
TAG="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M%S)-$(date +%s)"
PYTHON="$(command -v python3 || command -v python || true)"

[ -f "$CONFIG" ] || { echo "Missing $CONFIG - copy config.example.ini and fill in webhook_url." >&2; exit 1; }
[ -n "$PYTHON" ] || { echo "Python 3 is needed to pass config.ini to the template." >&2; exit 1; }

# config.ini goes to Key Vault through a parameters file (kept out of the command line and deleted afterwards)
PARAMS="$(mktemp)"
trap 'rm -f "$PARAMS"' EXIT
"$PYTHON" - "$CONFIG" "$PARAMS" <<'EOF'
import json, sys
config = open(sys.argv[1], encoding="utf-8").read()
params = {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
          "contentVersion": "1.0.0.0", "parameters": {"configIni": {"value": config}}}
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(params))
EOF

echo "== Resource group $RESOURCE_GROUP ($LOCATION)"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --output none

# a budget's start date cannot change once it exists, so reuse it
BUDGET_START="$(az consumption budget show --budget-name "${NAME_PREFIX}-monthly" --resource-group "$RESOURCE_GROUP" \
  --query timePeriod.startDate -o tsv 2>/dev/null | cut -c1-10 || true)"
BUDGET_START="${BUDGET_START:-$(date +%Y-%m-01)}"

deploy() {
  az deployment group create --resource-group "$RESOURCE_GROUP" --name bargainnotificator \
    --template-file "$TEMPLATE" --parameters "@$PARAMS" \
    --parameters namePrefix="$NAME_PREFIX" alertEmail="$ALERT_EMAIL" monthlyBudget="$BUDGET" \
                 budgetStartDate="$BUDGET_START" "$@" --output none
}
output() {
  az deployment group show -g "$RESOURCE_GROUP" -n bargainnotificator --query "properties.outputs.$1.value" -o tsv
}

# an environment left in "express" mode (an earlier run of an older template) cannot mount Azure Files and its
# mode cannot change, so delete it; the template then creates a workload-profiles one
MODE="$(az resource show -g "$RESOURCE_GROUP" -n "${NAME_PREFIX}-env" --resource-type Microsoft.App/managedEnvironments \
  --api-version 2026-07-01 --query properties.environmentMode -o tsv 2>/dev/null || true)"
if [ -n "$MODE" ] && [ "$MODE" != "WorkloadProfiles" ]; then
  echo "== Deleting the Container Apps environment in $MODE mode"
  az resource delete -g "$RESOURCE_GROUP" -n "${NAME_PREFIX}-env" --resource-type Microsoft.App/managedEnvironments \
    --api-version 2026-07-01
fi

echo "== Infrastructure: registry, Key Vault, storage, logs, Container Apps environment"
deploy deployApp=false
REGISTRY="$(output registryName)"
LOGIN_SERVER="$(output registryLoginServer)"

if [ -n "${IMAGE_TAG:-}" ]; then
  IMAGE="$LOGIN_SERVER/bargainnotificator:$IMAGE_TAG"
  echo "== Image: using $IMAGE (pushed earlier)"
  az acr repository show --name "$REGISTRY" --image "bargainnotificator:$IMAGE_TAG" --output none \
    || { echo "Image bargainnotificator:$IMAGE_TAG is not in $REGISTRY - push it first." >&2; exit 1; }
else
  IMAGE="$LOGIN_SERVER/bargainnotificator:$TAG"
  echo "== Image: building $IMAGE in Azure Container Registry"
  if ! az acr build --registry "$REGISTRY" --image "bargainnotificator:$TAG" --image bargainnotificator:latest \
       "$ROOT" --output none; then
    cat >&2 <<EOF

Building in Azure failed (some subscriptions, e.g. Azure for Students, block ACR Tasks). Build and push locally:
  1. here:     az acr login --name $REGISTRY --expose-token --query accessToken -o tsv
  2. locally (Docker Desktop, in the repository folder):
       docker login $LOGIN_SERVER -u 00000000-0000-0000-0000-000000000000 -p <token from step 1>
       docker build -t $LOGIN_SERVER/bargainnotificator:v1 .
       docker push $LOGIN_SERVER/bargainnotificator:v1
  3. here:     IMAGE_TAG=v1 NAME_PREFIX=$NAME_PREFIX ALERT_EMAIL=$ALERT_EMAIL bash deploy/azure/deploy.sh
EOF
    exit 1
  fi
fi

echo "== App"
deploy deployApp=true image="$IMAGE"
APP="$(output appName)"

cat <<EOF

Done. The bot runs in Azure Container Apps: $APP (resource group $RESOURCE_GROUP), image $IMAGE.
  Logs:     az containerapp logs show -g $RESOURCE_GROUP -n $APP --follow
  Status:   az containerapp replica list -g $RESOURCE_GROUP -n $APP -o table
  Pause:    az containerapp update -g $RESOURCE_GROUP -n $APP --min-replicas 0   (no scale rule, so it stays at 0;
            no compute cost; resume with --min-replicas 1)
  Remove:   az group delete -n $RESOURCE_GROUP   (then: az keyvault purge -n ${NAME_PREFIX}-kv, to reuse the name)
EOF
