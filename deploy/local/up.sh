#!/usr/bin/env bash
# Runs Bargainnotificator in a local Kubernetes cluster (kind, inside Docker) with Prometheus and Grafana.
# Everything runs on this computer, so it costs nothing. Windows: use up.ps1 instead.
#
# Requires: Docker, kind, kubectl, helm, and config.ini in the repository root.
#   ./deploy/local/up.sh                         # create the cluster (first time) and deploy; run again after changes
#   CONFIG=/path/to/config.ini ./deploy/local/up.sh
#   ./deploy/local/down.sh                       # delete the cluster
set -euo pipefail

CLUSTER="${CLUSTER:-bargainnotificator}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CONFIG="${CONFIG:-$ROOT/config.ini}"
IMAGE=bargainnotificator:local
NAMESPACE=bargainnotificator

for tool in docker kind kubectl helm; do
  command -v "$tool" >/dev/null || { echo "Missing $tool - see 'Kubernetes (local)' in docs/REFERENCE.md." >&2; exit 1; }
done
[ -f "$CONFIG" ] || { echo "Missing $CONFIG - copy config.example.ini and fill in webhook_url." >&2; exit 1; }

echo "== Cluster: kind ($CLUSTER)"
grep -qx "$CLUSTER" <<<"$(kind get clusters 2>/dev/null)" || kind create cluster --name "$CLUSTER" --wait 2m
kubectl config use-context "kind-$CLUSTER" >/dev/null

echo "== Image: $IMAGE"
docker build -t "$IMAGE" "$ROOT"
kind load docker-image "$IMAGE" --name "$CLUSTER"

echo "== Monitoring: kube-prometheus-stack (Prometheus Operator, Prometheus, Grafana)"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update prometheus-community >/dev/null
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --namespace monitoring --create-namespace \
  --values "$ROOT/deploy/monitoring/kube-prometheus-stack-values.yaml" \
  --set grafana.adminPassword=admin --wait --timeout 10m

echo "== App: config secret, manifests, alert rules"
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" create secret generic bargainnotificator-config \
  --from-file=config.ini="$CONFIG" --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -k "$ROOT/deploy"
# alert rules: deploy/monitoring/prometheus/alerts.yml (shared with Docker Compose) wrapped in a PrometheusRule
{
  printf 'apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata:\n  name: bargainnotificator\n  namespace: %s\nspec:\n' "$NAMESPACE"
  grep -v '^#' "$ROOT/deploy/monitoring/prometheus/alerts.yml" | sed 's/^/  /'
} | kubectl apply -f -
# the tag stays "local", so restart to pick up the image that was just loaded
kubectl -n "$NAMESPACE" rollout restart deployment/bargainnotificator
kubectl -n "$NAMESPACE" rollout status deployment/bargainnotificator --timeout=5m

cat <<EOF

Done. The bot runs in the local cluster kind-$CLUSTER.
  Logs:        kubectl -n $NAMESPACE logs deploy/bargainnotificator -f
  Grafana:     kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80        -> http://localhost:3000 (admin / admin)
  Prometheus:  kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090  -> http://localhost:9090
  Remove:      ./deploy/local/down.sh
EOF
