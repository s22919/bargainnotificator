# Runs Bargainnotificator in a local Kubernetes cluster (kind, inside Docker Desktop) with Prometheus and Grafana.
# Everything runs on this computer, so it costs nothing.
#
# Requires: Docker Desktop (running), kind, kubectl, helm, and config.ini in the repository root.
#   powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1              # first time and after every change
#   powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Config D:\my\config.ini
#   powershell -ExecutionPolicy Bypass -File deploy\local\down.ps1            # delete the cluster
param(
    [string]$Config = (Join-Path $PSScriptRoot '..\..\config.ini'),
    [string]$Cluster = 'bargainnotificator'
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Image = 'bargainnotificator:local'
$Namespace = 'bargainnotificator'

function Assert-Ok([string]$What) {
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}

foreach ($tool in 'docker', 'kind', 'kubectl', 'helm') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Missing $tool - install it with: winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm"
    }
}
if (-not (Test-Path $Config)) { throw "Missing $Config - copy config.example.ini to config.ini and fill in webhook_url." }
$Config = (Resolve-Path $Config).Path

Write-Host "== Cluster: kind ($Cluster)"
$clusters = @(kind get clusters)
if ($clusters -notcontains $Cluster) {
    kind create cluster --name $Cluster --wait 2m; Assert-Ok 'kind create cluster'
}
kubectl config use-context "kind-$Cluster" | Out-Null; Assert-Ok 'kubectl config use-context'

Write-Host "== Image: $Image"
docker build -t $Image $Root; Assert-Ok 'docker build'
kind load docker-image $Image --name $Cluster; Assert-Ok 'kind load docker-image'

Write-Host '== Monitoring: kube-prometheus-stack (Prometheus Operator, Prometheus, Grafana)'
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts | Out-Null
helm repo update prometheus-community | Out-Null; Assert-Ok 'helm repo update'
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack `
    --namespace monitoring --create-namespace `
    --values (Join-Path $Root 'deploy\monitoring\kube-prometheus-stack-values.yaml') `
    --set grafana.adminPassword=admin --wait --timeout 10m
Assert-Ok 'helm upgrade'

Write-Host '== App: config secret, manifests, alert rules'
kubectl create namespace $Namespace --dry-run=client -o yaml | kubectl apply -f -; Assert-Ok 'namespace'
kubectl -n $Namespace create secret generic bargainnotificator-config "--from-file=config.ini=$Config" `
    --dry-run=client -o yaml | kubectl apply -f -
Assert-Ok 'config secret'
kubectl apply -k (Join-Path $Root 'deploy'); Assert-Ok 'kubectl apply -k deploy'
# alert rules: deploy/monitoring/prometheus/alerts.yml (shared with Docker Compose) wrapped in a PrometheusRule
$rules = Get-Content (Join-Path $Root 'deploy\monitoring\prometheus\alerts.yml') -Encoding UTF8 |
    Where-Object { $_ -notmatch '^#' } | ForEach-Object { "  $_" }
$header = 'apiVersion: monitoring.coreos.com/v1', 'kind: PrometheusRule', 'metadata:', '  name: bargainnotificator',
    "  namespace: $Namespace", 'spec:'
(@($header) + @($rules)) -join "`n" | kubectl apply -f -; Assert-Ok 'PrometheusRule'
# the tag stays "local", so restart to pick up the image that was just loaded
kubectl -n $Namespace rollout restart deployment/bargainnotificator; Assert-Ok 'rollout restart'
kubectl -n $Namespace rollout status deployment/bargainnotificator --timeout=5m; Assert-Ok 'rollout status'

Write-Host @"

Done. The bot runs in the local cluster kind-$Cluster.
  Logs:        kubectl -n $Namespace logs deploy/bargainnotificator -f
  Grafana:     kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80        -> http://localhost:3000 (admin / admin)
  Prometheus:  kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090  -> http://localhost:9090
  Remove:      powershell -ExecutionPolicy Bypass -File deploy\local\down.ps1
"@
