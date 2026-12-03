# Mirror's GKE infrastructure as code (Pulumi, M5-09)

This Pulumi program in Python declares what Mirror runs on in Google Cloud:

| Resource | What it is |
|---|---|
| `mirror` (GKE cluster) | Zonal cluster with Workload Identity, on the regular release channel |
| `default-pool` | 1 to 4 `e2-standard-4` CPU nodes (autoscaling), starting at 2 |
| `gpu` | One GPU node for `llm-service`: a T4 on `n1-standard-4` (default) or an L4 on `g2-standard-4`; GKE installs the driver |
| `mirror-cv-runtime` | Service account that `cv-service` uses through Workload Identity, with read access to `gs://mirror-ac215-data` (the served model) |

It deliberately does **not** manage:
- **the app:** `infra/k8s/deploy.sh` deploys it, the same script the deploy workflow uses;
- **the static IP `mirror-ip`:** gcloud creates it, so `pulumi destroy` never changes the public URL.

## How it runs

Don't run Pulumi by hand: `infra/k8s/gke-up.sh` runs it, and `gke-down.sh delete` destroys it. The scripts set:
- the state backend, `PULUMI_BACKEND_URL=gs://mirror-ac215-data/pulumi`, so the state is shared and needs no Pulumi account;
- the stack, `prod`;
- the stack config `zone` and `gpu`, from the scripts' `ZONE` and `GPU` variables.

The stack holds no secrets, so the passphrase is empty. The runtime secrets go into a Kubernetes Secret, not into Pulumi.

If Pulumi isn't available or fails, run `INFRA=gcloud ./gke-up.sh`. It creates the same resources with gcloud commands, reusing anything Pulumi has already made.

### One-time setup in Cloud Shell

```bash
command -v pulumi || curl -fsSL https://get.pulumi.com | sh   # official installer
export PATH="$HOME/.pulumi/bin:$PATH"
command -v uv || echo "install uv with its official standalone installer"
```

Pulumi uses uv to install this project's dependencies (`pyproject.toml`, `uv.lock`). In Cloud Shell, the Google provider uses your login. Elsewhere, run `gcloud auth application-default login` first.

## Tests (no cloud)

```bash
uv run --directory infra/pulumi pytest -q
```

`tests/test_program.py` runs the program against Pulumi's mocks. It checks the cluster, both pools, the T4 and L4 choices, Workload Identity, and that the static IP is never managed here. CI runs the same tests on every pull request.
