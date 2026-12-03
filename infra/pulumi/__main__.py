"""M5-09: Mirror's GKE infrastructure as code.

Pulumi creates what the app runs on: the cluster, its CPU and GPU node pools, and the identity
cv-service uses to read the served model from the bucket. The app itself (Kubernetes manifests)
is deployed by infra/k8s/deploy.sh, the same script the deploy workflow uses.

Run it through infra/k8s/gke-up.sh (and gke-down.sh delete), not by hand: the scripts set the
state backend, the zone and the GPU. gke-up.sh keeps a gcloud path (INFRA=gcloud) that creates
the same resources, as a fallback.

The static IP is deliberately NOT managed here: gke-up.sh creates it with gcloud, and
`pulumi destroy` never touches it, so the public URL survives a cluster delete.
"""

from __future__ import annotations

import pulumi
import pulumi_gcp as gcp

PROJECT = "mirror-ac215"
CLUSTER = "mirror"
BUCKET = "mirror-ac215-data"
NAMESPACE = "mirror"
CV_KSA = "mirror-cv-service"  # the Kubernetes service account in cv-service.yaml

# One GPU for llm-service; the project's GPU quota is 1. Same choices as gke-up.sh.
GPU_MACHINES = {"nvidia-tesla-t4": "n1-standard-4", "nvidia-l4": "g2-standard-4"}

# gcloud's default node scopes, so both paths create identical nodes.
NODE_SCOPES = [
    "https://www.googleapis.com/auth/devstorage.read_only",
    "https://www.googleapis.com/auth/logging.write",
    "https://www.googleapis.com/auth/monitoring",
    "https://www.googleapis.com/auth/service.management.readonly",
    "https://www.googleapis.com/auth/servicecontrol",
    "https://www.googleapis.com/auth/trace.append",
]


def gpu_machine(gpu: str) -> str:
    """The machine type that carries one GPU of this kind."""
    if gpu not in GPU_MACHINES:
        raise ValueError(f"gpu must be one of {sorted(GPU_MACHINES)}, not {gpu!r}")
    return GPU_MACHINES[gpu]


def node_config(machine_type: str, disk_gb: int, gpu: str | None = None):
    accelerators = None
    if gpu:
        accelerators = [
            gcp.container.ClusterNodePoolNodeConfigGuestAcceleratorArgs(
                type=gpu,
                count=1,
                gpu_driver_installation_config=gcp.container.ClusterNodePoolNodeConfigGuestAcceleratorGpuDriverInstallationConfigArgs(
                    gpu_driver_version="DEFAULT"
                ),
            )
        ]
    return gcp.container.ClusterNodePoolNodeConfigArgs(
        machine_type=machine_type,
        disk_size_gb=disk_gb,
        oauth_scopes=NODE_SCOPES,
        guest_accelerators=accelerators,
        # Pods get Google credentials only through Workload Identity, never the node's.
        workload_metadata_config=gcp.container.ClusterNodePoolNodeConfigWorkloadMetadataConfigArgs(
            mode="GKE_METADATA"
        ),
    )


config = pulumi.Config()
zone = config.get("zone") or "us-east1-d"
gpu = config.get("gpu") or "nvidia-tesla-t4"
machine = gpu_machine(gpu)

provider = gcp.Provider("gcp", project=PROJECT, zone=zone)
on_gcp = pulumi.ResourceOptions(provider=provider)

# Both pools are declared inside the cluster, so the CPU pool keeps the name "default-pool"
# that gke-up.sh, gke-down.sh (pause) and the scaling demo use. Node counts are only the
# starting point: gke-down.sh pauses by resizing pools to 0, so later counts are ignored.
cluster = gcp.container.Cluster(
    "mirror",
    name=CLUSTER,
    location=zone,
    release_channel=gcp.container.ClusterReleaseChannelArgs(channel="REGULAR"),
    workload_identity_config=gcp.container.ClusterWorkloadIdentityConfigArgs(
        workload_pool=f"{PROJECT}.svc.id.goog"
    ),
    node_pools=[
        gcp.container.ClusterNodePoolArgs(
            name="default-pool",
            initial_node_count=2,
            autoscaling=gcp.container.ClusterNodePoolAutoscalingArgs(
                min_node_count=1, max_node_count=4
            ),
            node_config=node_config("e2-standard-4", 50),
        ),
        gcp.container.ClusterNodePoolArgs(
            name="gpu",
            initial_node_count=1,
            node_config=node_config(machine, 100, gpu),
        ),
    ],
    # gke-down.sh delete must be able to remove the cluster (Pulumi's default blocks it).
    deletion_protection=False,
    opts=pulumi.ResourceOptions(provider=provider, ignore_changes=["nodePools[*].nodeCount"]),
)

# cv-service reads models/cv/serving.json and the model it names,
# through Workload Identity (no keys).
cv_runtime = gcp.serviceaccount.Account(
    "cv-runtime",
    account_id="mirror-cv-runtime",
    display_name="Mirror cv-service on GKE",
    opts=on_gcp,
)
gcp.storage.BucketIAMMember(
    "cv-runtime-reads-models",
    bucket=BUCKET,
    role="roles/storage.objectViewer",
    member=cv_runtime.email.apply(lambda email: f"serviceAccount:{email}"),
    opts=on_gcp,
)
gcp.serviceaccount.IAMMember(
    "cv-runtime-workload-identity",
    service_account_id=cv_runtime.name,
    role="roles/iam.workloadIdentityUser",
    member=f"serviceAccount:{PROJECT}.svc.id.goog[{NAMESPACE}/{CV_KSA}]",
    # The identity pool exists only once the cluster does.
    opts=pulumi.ResourceOptions(provider=provider, depends_on=[cluster]),
)

pulumi.export("cluster", cluster.name)
pulumi.export("zone", zone)
pulumi.export("gpu", gpu)
pulumi.export("cv_runtime_service_account", cv_runtime.email)
