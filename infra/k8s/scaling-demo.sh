#!/usr/bin/env bash
# M5-10: scaling demo on GKE. Mostafa runs it from Cloud Shell while the cluster is up.
# Puts real load on the app (the M4-07 Locust test: 5 patients chatting with the camera on),
# scales the stateless services up by hand, shows the load spreading, then scales back down.
# Everything printed is also written to scaling-demo-<UTC time>.log: commit that log as evidence.
#
#   RUNTIME_ENV=runtime.env ./scaling-demo.sh      (the demo password is read from that file)
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$here/../.." && pwd)
RUNTIME_ENV=${RUNTIME_ENV:?set RUNTIME_ENV to the runtime.env used by gke-up.sh}
UP_CV=${UP_CV:-3}
UP_FRONTEND=${UP_FRONTEND:-4}
LOAD_SECONDS=${LOAD_SECONDS:-480}
log="$here/scaling-demo-$(date -u +%Y%m%dT%H%M%SZ).log"
exec > >(tee "$log") 2>&1

k() { echo "\$ kubectl -n mirror $*"; kubectl -n mirror "$@"; }
step() { printf '\n== %s  %s\n' "$(date -u +%H:%M:%S)" "$*"; }
snapshot() {
  k get deployments -o wide
  k get pods -o wide
  k top pods || echo "(metrics not ready yet)"
  echo "\$ kubectl get nodes"
  kubectl get nodes
}

command -v uv >/dev/null || { echo "Install uv first with the official standalone installer, then rerun this script." >&2; exit 2; }
IP=$(gcloud compute addresses describe mirror-ip --global --format='value(address)')
HOST="https://$IP.nip.io/api"
MIRROR_DEMO_PASSWORD=$(grep '^MIRROR_DEMO_PASSWORD=' "$RUNTIME_ENV" | cut -d= -f2-)
export MIRROR_DEMO_PASSWORD MIRROR_CAMERA=on
echo "Scaling demo at commit $(git -C "$repo" rev-parse HEAD), target $HOST"

step "1. Baseline: 1 cv-service, 2 frontend, no load"
snapshot

step "2. Load on: 5 patients, camera on (a frame every 1.5 s each), for ${LOAD_SECONDS}s"
(cd "$repo/tests/load" && uv sync --frozen -q && uv run locust -f locustfile.py --headless \
  -u 5 -r 5 -t "${LOAD_SECONDS}s" --host "$HOST" --csv "$here/scaling-load" --only-summary) &
locust_pid=$!
sleep 90
snapshot

step "3. Scale UP by hand: cv-service 1 -> $UP_CV, frontend 2 -> $UP_FRONTEND"
k scale deployment/cv-service --replicas="$UP_CV"
k scale deployment/frontend --replicas="$UP_FRONTEND"
k rollout status deployment/cv-service --timeout=10m
k rollout status deployment/frontend --timeout=5m
sleep 90
step "   The same load, now shared by $UP_CV cv-service pods"
snapshot

step "4. Scale DOWN by hand: cv-service -> 1, frontend -> 2"
k scale deployment/cv-service --replicas=1
k scale deployment/frontend --replicas=2
k rollout status deployment/cv-service --timeout=5m
k rollout status deployment/frontend --timeout=5m
snapshot

step "5. Load off"
wait "$locust_pid" || true
echo "Locust summary: $here/scaling-load_stats.csv"
snapshot
echo
echo "Log: $log"
