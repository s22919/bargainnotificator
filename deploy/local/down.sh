#!/usr/bin/env bash
# Deletes the local kind cluster with the bot, Prometheus and Grafana (including the bot's state in the cluster).
set -euo pipefail
kind delete cluster --name "${CLUSTER:-bargainnotificator}"
