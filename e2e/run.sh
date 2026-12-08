#!/usr/bin/env bash
# Runs kwait against real failures on a throwaway kind cluster.
# Not yet run. Needs docker, kind and kubectl on the PATH.
set -u
cd "$(dirname "$0")/.."
CLUSTER=kwait-e2e
OUT=docs/e2e-output.txt
NS=kwait-e2e

kind create cluster --name "$CLUSTER" --wait 120s
trap 'kind delete cluster --name "$CLUSTER"' EXIT
kubectl create namespace "$NS"

# A quota that allows only one pod, so the "quota" case can exceed it.
kubectl -n "$NS" create quota tiny --hard=pods=1
kubectl create namespace "$NS-free"

mkdep() { # name image extra-yaml
  cat <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: {name: $1}
spec:
  replicas: ${REPLICAS:-1}
  selector: {matchLabels: {app: $1}}
  template:
    metadata: {labels: {app: $1}}
    spec:
      containers:
      - name: app
        image: $2
$3
EOF
}

: > "$OUT"
record() { # title namespace deployment [kwait args]
  title=$1; ns=$2; dep=$3; shift 3
  echo "## $title" >> "$OUT"
  python -m kwait "deployment/$dep" -n "$ns" --stall 10 "$@" >> "$OUT" 2>&1
  echo "(exit code $?)" >> "$OUT"
  echo >> "$OUT"
}

mkdep healthy nginx:1.27 "" | kubectl -n "$NS-free" apply -f -
record "Healthy" "$NS-free" healthy --timeout 120

mkdep badimage nginx:does-not-exist "" | kubectl -n "$NS-free" apply -f -
record "Bad image" "$NS-free" badimage --timeout 40

mkdep toobig nginx:1.27 "        resources: {requests: {cpu: '1000'}}" | kubectl -n "$NS-free" apply -f -
record "Unschedulable (CPU)" "$NS-free" toobig --timeout 40

mkdep badprobe nginx:1.27 "        readinessProbe: {httpGet: {path: /nope, port: 80}, periodSeconds: 3}" | kubectl -n "$NS-free" apply -f -
record "Failing readiness probe" "$NS-free" badprobe --timeout 60

REPLICAS=3 mkdep overquota nginx:1.27 "        resources: {requests: {cpu: 10m}}" | kubectl -n "$NS" apply -f -
record "Quota exceeded" "$NS" overquota --timeout 40

cat "$OUT"
