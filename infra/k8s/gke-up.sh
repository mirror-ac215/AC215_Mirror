#!/usr/bin/env bash
# M5-09: bring Mirror up on GKE. Mostafa runs this from Cloud Shell (paid cloud actions).
# Safe to re-run: every step reuses what already exists. Tear down with gke-down.sh.
#
# Inputs (environment variables):
#   RUNTIME_ENV  path to the runtime secrets file (see runtime.env.example); never committed
#   ZONE         default us-east1-d; any zone with GPU capacity
#   GPU          nvidia-tesla-t4 (default) or nvidia-l4
#   TAG          image tag = a full main commit SHA with published images (default: origin/main)
#   INFRA        pulumi (default): the cluster, node pools and cv-service identity come from
#                infra/pulumi (infrastructure as code, state in gs://mirror-ac215-data/pulumi).
#                gcloud: the same resources with gcloud commands. Use it if Pulumi is not
#                installed or fails; it reuses anything Pulumi already created.
set -euo pipefail

PROJECT=mirror-ac215
CLUSTER=mirror
BUCKET=mirror-ac215-data
IP_NAME=mirror-ip
ZONE=${ZONE:-us-east1-d}
GPU=${GPU:-nvidia-tesla-t4}
INFRA=${INFRA:-pulumi}
RUNTIME_ENV=${RUNTIME_ENV:?set RUNTIME_ENV to your runtime.env file (see runtime.env.example)}
CV_GSA=mirror-cv-runtime@${PROJECT}.iam.gserviceaccount.com
REGISTRY=us-central1-docker.pkg.dev
REPOSITORY=${PROJECT}/mirror

case "$GPU" in
  nvidia-tesla-t4) GPU_MACHINE=n1-standard-4 ;;
  nvidia-l4) GPU_MACHINE=g2-standard-4 ;;
  *) echo "GPU must be nvidia-tesla-t4 or nvidia-l4" >&2; exit 2 ;;
esac
case "$INFRA" in
  pulumi)
    command -v pulumi >/dev/null && command -v uv >/dev/null || {
      echo "INFRA=pulumi needs the pulumi and uv CLIs (see infra/pulumi/README.md)," >&2
      echo "or rerun with INFRA=gcloud." >&2
      exit 2
    } ;;
  gcloud) ;;
  *) echo "INFRA must be pulumi or gcloud" >&2; exit 2 ;;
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

if [[ "$INFRA" == pulumi ]]; then
  step "Cluster, node pools and cv-service identity with Pulumi (infra/pulumi, stack prod)"
  pulumi_dir="$here/../pulumi"
  export PULUMI_BACKEND_URL="gs://$BUCKET/pulumi"
  export PULUMI_CONFIG_PASSPHRASE=${PULUMI_CONFIG_PASSPHRASE-}  # the stack holds no secrets
  pulumi -C "$pulumi_dir" stack select prod --create --non-interactive
  # Pulumi cannot adopt a cluster the gcloud path made; that one stays on the gcloud path.
  if gcloud container clusters describe "$CLUSTER" --zone "$ZONE" >/dev/null 2>&1 \
    && ! pulumi -C "$pulumi_dir" stack --show-urns --non-interactive \
      | grep -q 'container/cluster:Cluster'; then
    echo "Cluster $CLUSTER exists but was made with gcloud: rerun with INFRA=gcloud." >&2
    exit 1
  fi
  pulumi -C "$pulumi_dir" config set zone "$ZONE" --non-interactive
  pulumi -C "$pulumi_dir" config set gpu "$GPU" --non-interactive
  pulumi -C "$pulumi_dir" up --yes --non-interactive
else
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

  step "cv-service identity: reads the served model from the bucket (Workload Identity, no keys)"
  gcloud iam service-accounts describe "$CV_GSA" >/dev/null 2>&1 \
    || gcloud iam service-accounts create mirror-cv-runtime --display-name "Mirror cv-service on GKE"
  gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member "serviceAccount:$CV_GSA" --role roles/storage.objectViewer >/dev/null
  gcloud iam service-accounts add-iam-policy-binding "$CV_GSA" --role roles/iam.workloadIdentityUser \
    --member "serviceAccount:$PROJECT.svc.id.goog[mirror/mirror-cv-service]" >/dev/null
fi

step "Nodes on (resumes a cluster that gke-down.sh paused; no-op on a new one)"
gcloud container clusters update "$CLUSTER" --zone "$ZONE" --node-pool default-pool   --enable-autoscaling --min-nodes 1 --max-nodes 4 --quiet
gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool default-pool --num-nodes 2 --quiet
gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool gpu --num-nodes 1 --quiet
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE"

step "Runtime secret (values are read from $RUNTIME_ENV, never printed)"
kubectl apply -f "$here/namespace.yaml"
kubectl -n mirror create secret generic mirror-runtime --from-env-file="$RUNTIME_ENV" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
echo "mirror-runtime applied"

step "Deploy $TAG (render, apply, wait, roll back on failure)"
TAG=$TAG ZONE=$ZONE "$here/deploy.sh"

step "Done"
echo "URL: https://$DOMAIN"
echo "HTTPS certificate (Active after 15-60 minutes):"
kubectl -n mirror get managedcertificate mirror-managed -o jsonpath='{.status.certificateStatus}{"\n"}'
echo "Stop paying when done: ZONE=$ZONE ./gke-down.sh"
