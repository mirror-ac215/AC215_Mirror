#!/usr/bin/env bash
# M5-09: stop paying for the GKE deployment. Mostafa runs this from Cloud Shell.
#   ./gke-down.sh          pause: GPU pool to 0 nodes, CPU pool to 0 (the cluster and its disk stay;
#                          gke-up.sh turns the nodes back on; the database disk is kept)
#   ./gke-down.sh delete   delete the cluster (and the database disk). The static IP is kept,
#                          so the URL and the QR code still work after the next gke-up.sh.
#                          `pulumi destroy` removes what Pulumi made (if pulumi is installed);
#                          then gcloud deletes the cluster if it is still there (gcloud path).
set -euo pipefail

PROJECT=mirror-ac215
CLUSTER=mirror
BUCKET=mirror-ac215-data
ZONE=${ZONE:-us-east1-d}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
gcloud config set project "$PROJECT" >/dev/null

if [[ "${1:-pause}" == "delete" ]]; then
  if command -v pulumi >/dev/null; then
    export PULUMI_BACKEND_URL="gs://$BUCKET/pulumi"
    export PULUMI_CONFIG_PASSPHRASE=${PULUMI_CONFIG_PASSPHRASE-}
    if pulumi -C "$here/../pulumi" stack select prod --non-interactive 2>/dev/null; then
      pulumi -C "$here/../pulumi" destroy --yes --non-interactive
    fi
  fi
  if gcloud container clusters describe "$CLUSTER" --zone "$ZONE" >/dev/null 2>&1; then
    gcloud container clusters delete "$CLUSTER" --zone "$ZONE" --quiet
  fi
else
  gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool gpu --num-nodes 0 --quiet
  gcloud container clusters update "$CLUSTER" --zone "$ZONE" --node-pool default-pool \
    --enable-autoscaling --min-nodes 0 --max-nodes 4 --quiet
  gcloud container clusters resize "$CLUSTER" --zone "$ZONE" --node-pool default-pool --num-nodes 0 --quiet
fi

echo
echo "Stopped-state check (expect no GPU or node VMs; the static IP alone costs about \$0.01/hour):"
gcloud compute instances list --filter="name~gke-$CLUSTER" --format="table(name,zone.basename(),status)"
gcloud container clusters list --format="table(name,location,status,currentNodeCount)"
