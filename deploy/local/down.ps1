# Deletes the local kind cluster with the bot, Prometheus and Grafana (including the bot's state in the cluster).
param([string]$Cluster = 'bargainnotificator')
kind delete cluster --name $Cluster
