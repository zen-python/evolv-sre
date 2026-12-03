#!/usr/bin/env bash
# Minikube profile with Calico: the default CNI does not enforce NetworkPolicy,
# so scenario 06 (default-deny) would be undetectable.
set -euo pipefail
PROFILE="${PROFILE:-agent-lab}"
MEMORY="${MEMORY:-8g}"
CPUS="${CPUS:-4}"
# The driver refuses to start when the host cannot give the node its memory
# (a WSL host capped at 8G cannot host an 8G node): set MEMORY to fit.
minikube start -p "$PROFILE" --driver=docker --cni=calico --nodes=1 \
  --cpus="$CPUS" --memory="$MEMORY" --wait=all
minikube -p "$PROFILE" kubectl -- apply -f "$(dirname "$0")/../rbac/reader.yaml"
