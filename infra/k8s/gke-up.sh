#!/usr/bin/env bash
# M5-09: bring Mirror up on GKE. Mostafa runs this from Cloud Shell (paid cloud actions).
# Safe to re-run: every step reuses what already exists. Tear down with gke-down.sh.
#
# Inputs (environment variables):
#   RUNTIME_ENV  path to the runtime secrets file (see runtime.env.example); never committed
#   ZONE         default us-east1-d; any zone with GPU capacity
#   GPU          nvidia-tesla-t4 (default) or nvidia-l4
#   TAG          image tag = a full main commit SHA with published images (default: origin/main)
set -euo pipefail

PROJECT=mirror-ac215
CLUSTER=mirror
BUCKET=mirror-ac215-data
IP_NAME=mirror-ip
ZONE=${ZONE:-us-east1-d}
GPU=${GPU:-nvidia-tesla-t4}
RUNTIME_ENV=${RUNTIME_ENV:?set RUNTIME_ENV to your runtime.env file (see runtime.env.example)}
CV_GSA=mirror-cv-runtime@${PROJECT}.iam.gserviceaccount.com
REGISTRY=us-central1-docker.pkg.dev
REPOSITORY=${PROJECT}/mirror

case "$GPU" in
  nvidia-tesla-t4) GPU_MACHINE=n1-standard-4 ;;
  nvidia-l4) GPU_MACHINE=g2-standard-4 ;;
  *) echo "GPU must be nvidia-tesla-t4 or nvidia-l4" >&2; exit 2 ;;
esac
[[ -f "$RUNTIME_ENV" ]] || { echo "No such file: $RUNTIME_ENV" >&2; exit 2; }
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
TAG=${TAG:-$(git -C "$here" rev-parse origin/main)}
gcloud config set project "$PROJECT" >/dev/null

step() { printf '\n== %s\n' "$*"; }

step "Images for $TAG exist in Artifact Registry"
for image in api-gateway cv-service llm-service frontend db; do
  gcloud artifacts docker images describe "$REGISTRY/$REPOSITORY/mirror-$image:$TAG" \
    --format='value(image_summary.digest)' >/dev/null \
    || { echo "Missing mirror-$image:$TAG. Use a main commit whose publish workflow passed." >&2; exit 1; }
done

step "APIs"
gcloud services enable container.googleapis.com

step "Static IP and public address"
gcloud compute addresses describe "$IP_NAME" --global >/dev/null 2>&1 \
  || gcloud compute addresses create "$IP_NAME" --global
IP=$(gcloud compute addresses describe "$IP_NAME" --global --format='value(address)')
DOMAIN="$IP.nip.io"
echo "https://$DOMAIN"

step "Cluster $CLUSTER in $ZONE (CPU pool: 1 to 4 e2-standard-4 nodes)"
gcloud container clusters describe "$CLUSTER" --zone "$ZONE" >/dev/null 2>&1 \
  || gcloud container clusters create "$CLUSTER" --zone "$ZONE" \
    --machine-type e2-standard-4 --num-nodes 2 --disk-size 50 \
    --enable-autoscaling --min-nodes 1 --max-nodes 4 \
    --workload-pool "$PROJECT.svc.id.goog" --release-channel regular

step "GPU pool: one $GPU on $GPU_MACHINE"
gcloud container node-pools describe gpu --cluster "$CLUSTER" --zone "$ZONE" >/dev/null 2>&1 \
  || gcloud container node-pools create gpu --cluster "$CLUSTER" --zone "$ZONE" \
    --machine-type "$GPU_MACHINE" --num-nodes 1 --disk-size 100 \
    --accelerator "type=$GPU,count=1,gpu-driver-version=default"

step "Nodes on (resumes a cluster that gke-down.sh paused; no-op on a new one)"
gcloud container clusters update "$CLUSTER" --zone "$ZONE" --node-pool default-pool   --enable-autoscaling --min-nodes 1 --max-nodes 4 --quiet
gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool default-pool --num-nodes 2 --quiet
gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool gpu --num-nodes 1 --quiet
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE"

step "cv-service identity: reads the served model from the bucket (Workload Identity, no keys)"
gcloud iam service-accounts describe "$CV_GSA" >/dev/null 2>&1 \
  || gcloud iam service-accounts create mirror-cv-runtime --display-name "Mirror cv-service on GKE"
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:$CV_GSA" --role roles/storage.objectViewer >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$CV_GSA" --role roles/iam.workloadIdentityUser \
  --member "serviceAccount:$PROJECT.svc.id.goog[mirror/mirror-cv-service]" >/dev/null

step "Runtime secret (values are read from $RUNTIME_ENV, never printed)"
kubectl apply -f "$here/namespace.yaml"
kubectl -n mirror create secret generic mirror-runtime --from-env-file="$RUNTIME_ENV" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
echo "mirror-runtime applied"

step "Render and apply the manifests (the CV model comes from models/cv/serving.json)"
serving=$(gcloud storage cat "gs://$BUCKET/models/cv/serving.json")
export MIRROR_IMAGE_REGISTRY=$REGISTRY MIRROR_IMAGE_REPOSITORY=$REPOSITORY MIRROR_IMAGE_TAG=$TAG
export MIRROR_DOMAIN=$DOMAIN MIRROR_CV_GSA=$CV_GSA MIRROR_CV_MODEL_BUCKET=$BUCKET
export MIRROR_GPU_ACCELERATOR=$GPU MIRROR_STATIC_IP_NAME=$IP_NAME
MIRROR_CV_MODEL_OBJECT=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["object"])' <<<"$serving")
MIRROR_CV_MODEL_VERSION=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' <<<"$serving")
export MIRROR_CV_MODEL_OBJECT MIRROR_CV_MODEL_VERSION
OUTPUT="$here/mirror-gke-rendered.yaml" "$here/render.sh"
kubectl apply -f "$here/mirror-gke-rendered.yaml"

step "Waiting for the services (the LLM downloads Qwen on first start: up to 10 minutes)"
for workload in statefulset/db deployment/frontend deployment/api-gateway deployment/cv-service deployment/llm-service; do
  kubectl -n mirror rollout status "$workload" --timeout=15m
done
kubectl -n mirror get pods -o wide

step "Done"
echo "URL: https://$DOMAIN"
echo "HTTPS certificate (Active after 15-60 minutes):"
kubectl -n mirror get managedcertificate mirror-managed -o jsonpath='{.status.certificateStatus}{"\n"}'
echo "Stop paying when done: ZONE=$ZONE ./gke-down.sh"
