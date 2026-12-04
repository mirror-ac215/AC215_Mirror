"""M5-09: run the Pulumi program on Pulumi's mocks (no cloud, no CLI); check what it declares."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pulumi
import pytest

HERE = Path(__file__).resolve().parents[1]


class Mocks(pulumi.runtime.Mocks):
    def __init__(self) -> None:
        self.resources: dict[str, tuple[str, dict]] = {}

    def new_resource(self, args: pulumi.runtime.MockResourceArgs):
        self.resources[args.name] = (args.typ, dict(args.inputs))
        outputs = dict(args.inputs)
        if args.typ == "gcp:serviceaccount/account:Account":
            outputs["email"] = f"{args.inputs['accountId']}@mirror-ac215.iam.gserviceaccount.com"
            outputs["name"] = f"projects/mirror-ac215/serviceAccounts/{outputs['email']}"
        return [f"{args.name}_id", outputs]

    def call(self, args: pulumi.runtime.MockCallArgs):
        return {}


def load(config: dict[str, str] | None = None) -> dict[str, tuple[str, dict]]:
    """Run __main__.py with this stack config and return every declared resource by name."""
    mocks = Mocks()
    pulumi.runtime.set_mocks(mocks, project="mirror-gke", stack="prod", preview=False)
    pulumi.runtime.set_all_config({f"mirror-gke:{k}": v for k, v in (config or {}).items()})

    def run_program() -> None:
        spec = importlib.util.spec_from_file_location("mirror_gke_program", HERE / "__main__.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

    # pulumi.runtime.test waits until every resource the program declares is registered.
    pulumi.runtime.test(run_program)()
    return mocks.resources


def pools(resources) -> dict[str, dict]:
    _, cluster = resources["mirror"]
    return {pool["name"]: pool for pool in cluster["nodePools"]}


def test_the_cluster_matches_what_gke_up_creates_with_gcloud() -> None:
    resources = load()
    typ, cluster = resources["mirror"]
    assert typ == "gcp:container/cluster:Cluster"
    assert cluster["name"] == "mirror"
    assert cluster["location"] == "us-east1-d"
    assert cluster["workloadIdentityConfig"] == {"workloadPool": "mirror-ac215.svc.id.goog"}
    assert cluster["releaseChannel"] == {"channel": "REGULAR"}
    assert cluster["deletionProtection"] is False  # gke-down.sh delete must work
    cpu = pools(resources)["default-pool"]
    assert cpu["initialNodeCount"] == 2
    assert cpu["autoscaling"] == {"minNodeCount": 1, "maxNodeCount": 4}
    assert cpu["nodeConfig"]["machineType"] == "e2-standard-4"
    assert cpu["nodeConfig"]["workloadMetadataConfig"] == {"mode": "GKE_METADATA"}


def test_the_default_gpu_pool_is_one_t4() -> None:
    gpu = pools(load())["gpu"]
    assert gpu["initialNodeCount"] == 1
    assert gpu["nodeConfig"]["machineType"] == "n1-standard-4"
    [accelerator] = gpu["nodeConfig"]["guestAccelerators"]
    assert accelerator["type"] == "nvidia-tesla-t4" and accelerator["count"] == 1


def test_an_l4_and_another_zone_come_from_the_stack_config() -> None:
    resources = load({"zone": "us-central1-a", "gpu": "nvidia-l4"})
    assert resources["mirror"][1]["location"] == "us-central1-a"
    gpu = pools(resources)["gpu"]
    assert gpu["nodeConfig"]["machineType"] == "g2-standard-4"
    assert gpu["nodeConfig"]["guestAccelerators"][0]["type"] == "nvidia-l4"


def test_an_unknown_gpu_is_refused() -> None:
    with pytest.raises(ValueError, match="gpu must be one of"):
        load({"gpu": "nvidia-a100"})


def test_cv_service_reads_the_bucket_through_workload_identity() -> None:
    resources = load()
    typ, account = resources["cv-runtime"]
    assert typ == "gcp:serviceaccount/account:Account"
    assert account["accountId"] == "mirror-cv-runtime"
    _, bucket = resources["cv-runtime-reads-models"]
    assert bucket["bucket"] == "mirror-ac215-data"
    assert bucket["role"] == "roles/storage.objectViewer"
    _, binding = resources["cv-runtime-workload-identity"]
    assert binding["role"] == "roles/iam.workloadIdentityUser"
    assert binding["member"] == "serviceAccount:mirror-ac215.svc.id.goog[mirror/mirror-cv-service]"


def test_the_static_ip_is_never_managed_by_pulumi() -> None:
    """pulumi destroy must not take the public address with it."""
    types = {typ for typ, _ in load().values()}
    assert not any("compute/globalAddress" in typ or "compute/address" in typ for typ in types)
