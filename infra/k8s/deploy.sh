#!/usr/bin/env bash
# M4-06/M5-09: deploy one main commit to the running GKE cluster, with automatic rollback.
# Used by gke-up.sh (first deploy) and by .github/workflows/deploy-gke.yml (started by hand,
# approved through the gke-production environment). Needs gcloud and kubectl credentials for the cluster.
#
#   TAG=<40-char main SHA> ./deploy.sh
#
# Exit codes: 0 deployed (or nothing to do: no cluster, or paused with no nodes),
#             1 a rollout failed and was rolled back.
set -euo pipefail

PROJECT=mirror-ac215
CLUSTER=mirror
BUCKET=mirror-ac215-data
IP_NAME=mirror-ip
REGISTRY=us-central1-docker.pkg.dev
REPOSITORY=${PROJECT}/mirror
CV_GSA=mirror-cv-runtime@${PROJECT}.iam.gserviceaccount.com
WORKLOADS=(statefulset/db deployment/frontend deployment/api-gateway deployment/cv-service deployment/llm-service)
TAG=${TAG:?set TAG to the main commit SHA to deploy}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

step() { printf '\n== %s\n' "$*"; }

ZONE=${ZONE:-$(gcloud container clusters list --project "$PROJECT" \
  --filter="name=$CLUSTER" --format='value(location)')}
if [[ -z "$ZONE" ]]; then
  echo "No GKE cluster '$CLUSTER' (it is deleted between demos): nothing to deploy."
  exit 0
fi
if [[ "$(kubectl get nodes --no-headers 2>/dev/null | wc -l)" -eq 0 ]]; then
  echo "Cluster '$CLUSTER' is paused (no nodes): nothing to deploy. gke-up.sh resumes it."
  exit 0
fi

step "Images for $TAG"
for image in api-gateway cv-service llm-service frontend db; do
  gcloud artifacts docker images describe "$REGISTRY/$REPOSITORY/mirror-$image:$TAG" \
    --format='value(image_summary.digest)' >/dev/null \
    || { echo "Missing mirror-$image:$TAG (has the publish workflow finished?)" >&2; exit 1; }
done

step "Inputs from the cloud: GPU type, public address, served CV model"
GPU=$(gcloud container node-pools describe gpu --cluster "$CLUSTER" --zone "$ZONE" \
  --project "$PROJECT" --format='value(config.accelerators[0].acceleratorType)')
IP=$(gcloud compute addresses describe "$IP_NAME" --global --project "$PROJECT" --format='value(address)')
serving=$(gcloud storage cat "gs://$BUCKET/models/cv/serving.json")
field() { python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])" <<<"$serving"; }
export MIRROR_IMAGE_REGISTRY=$REGISTRY MIRROR_IMAGE_REPOSITORY=$REPOSITORY MIRROR_IMAGE_TAG=$TAG
export MIRROR_DOMAIN="$IP.nip.io" MIRROR_CV_GSA=$CV_GSA MIRROR_CV_MODEL_BUCKET=$BUCKET
export MIRROR_GPU_ACCELERATOR=$GPU MIRROR_STATIC_IP_NAME=$IP_NAME
MIRROR_CV_MODEL_OBJECT=$(field object)
MIRROR_CV_MODEL_VERSION=$(field version)
export MIRROR_CV_MODEL_OBJECT MIRROR_CV_MODEL_VERSION
echo "zone=$ZONE gpu=$GPU url=https://$MIRROR_DOMAIN cv_model=$MIRROR_CV_MODEL_VERSION"

step "Render and apply"
OUTPUT="$here/mirror-gke-rendered.yaml" "$here/render.sh"
kubectl apply -f "$here/mirror-gke-rendered.yaml"

step "Wait for every rollout (the LLM can take up to 10 minutes to load)"
failed=()
for workload in "${WORKLOADS[@]}"; do
  kubectl -n mirror rollout status "$workload" --timeout=15m || failed+=("$workload")
done
if (( ${#failed[@]} )); then
  step "Rollback: ${failed[*]} did not become ready; returning them to the previous version"
  for workload in "${failed[@]}"; do
    kubectl -n mirror rollout undo "$workload" || true
    kubectl -n mirror rollout status "$workload" --timeout=15m || true
  done
  kubectl -n mirror get pods -o wide
  exit 1
fi

step "Health through the load balancer"
for attempt in $(seq 1 60); do  # a new load balancer takes several minutes
  if curl -fsS -H "Host: $MIRROR_DOMAIN" "http://$IP/api/health"; then
    echo
    break
  fi
  [[ $attempt -eq 60 ]] && { echo "The load balancer did not answer /api/health" >&2; exit 1; }
  sleep 10
done
kubectl -n mirror get pods -o wide
echo "Deployed $TAG to https://$MIRROR_DOMAIN"
