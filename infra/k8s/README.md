# M5-09: Kubernetes/GKE repository handoff

These files are **repository preparation only**. They must be rendered with immutable Artifact Registry image coordinates and reviewed before any cluster action.

## Operator boundary

Owen prepares manifests and local tests only. Owen must not create, scale, deploy to, or validate a GKE cluster. Mostafa alone performs every paid-cloud action: creating the GKE cluster and GPU node pool, configuring Workload Identity and Secret Manager access, applying the rendered manifests, runtime/health validation, and stopped-state confirmation after paid use.

## Required operator-supplied inputs

- `MIRROR_IMAGE_REGISTRY`, `MIRROR_IMAGE_REPOSITORY`, `MIRROR_IMAGE_TAG` (a 40-character accepted-main SHA)
- `MIRROR_DOMAIN` in a public DNS zone that Mostafa can point to the GKE Ingress address during the operator-owned TLS handoff
- `MIRROR_CV_GSA` (the non-secret Google service-account email bound by Mostafa to the Kubernetes service account)
- `MIRROR_CV_MODEL_BUCKET`, `MIRROR_CV_MODEL_OBJECT`, and `MIRROR_CV_MODEL_VERSION` (non-secret coordinates of the Mostafa-approved serving artifact)
- `MIRROR_GPU_ACCELERATOR` (`nvidia-tesla-t4` or `nvidia-l4`) and a GKE cluster with a dedicated one-GPU node pool of that type for `llm-service`
- `MIRROR_STATIC_IP_NAME`, a reserved global IP the Ingress uses, so the public URL survives redeploys
- a `mirror-runtime` Kubernetes Secret populated through the approved Secret Manager and Workload Identity process, never committed to this repository. It must contain these keys, with operator-supplied values only: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `MIRROR_DEMO_PASSWORD`, `DATABASE_URL`, `JWT_SIGNING_KEY`, and `TRUSTED_PROXY_IPS`. `TRUSTED_PROXY_IPS` must be a JSON array that includes `127.0.0.1/32`, because the in-pod Caddy sidecar is the gateway's immediate peer; otherwise all client-address attribution collapses to an untrusted proxy address.

## Render-only handoff

The raw manifests intentionally contain only non-secret placeholders. Kustomize does not expand shell `${...}` syntax itself, so render the files using the checked-in helper after exporting the required non-secret values:

```bash
cd infra/k8s
chmod +x render.sh
./render.sh
```

The helper validates the immutable SHA-tag format, replaces only the documented non-secret values in a temporary directory, and runs `kustomize build` to write `mirror-gke-rendered.yaml`. It does **not** call `kubectl`, `gcloud`, Secret Manager, or a cloud API. Inspect that generated bundle before Mostafa performs any separately approved cluster operation.

The gateway remains deliberately at one replica because session history and frame windows are currently in process memory. Its in-pod Caddy proxy mirrors the current `/api` stripping behavior and returns 404 for `/api/metrics` and any descendant path; do not scale it before session state is externalized or explicit affinity is accepted. The Caddy sidecar exposes a readiness endpoint at `/api/health`, so the GKE backend health check reaches the serving path rather than its default 404 root. The database is a single-replica StatefulSet with a PVC and initializes `PGDATA` below the mount root so a fresh disk's `lost+found` directory cannot block PostgreSQL initialization. CV and LLM startup probes allow up to ten minutes for dependency/model initialization.

## TLS handoff

The rendered bundle includes a GKE `ManagedCertificate` named `mirror-managed` and attaches it to the GCE Ingress. Mostafa alone applies the rendered manifest, verifies that the required public DNS record resolves to the Ingress address, waits for the managed certificate to become active, validates HTTPS routing, and records the non-sensitive result and stopped-state confirmation. `render.sh` and the manifests never create a cluster, issue a certificate or change DNS; only Mostafa's bring-up script below does, when he runs it.

This initial foundation does not prove deployment, TLS issuance, GPU availability, Workload Identity binding, model access, or runtime health. Mostafa alone performs those paid-cloud steps and records stopped-state confirmation after paid use.

## Bring-up and shutdown (M5-09, Mostafa)

`gke-up.sh` and `gke-down.sh` run the paid steps above in one go. Run them from **Cloud Shell**
(Linux), in a checkout of this repository; Windows shells break them (CRLF, no `python3`).

```bash
cd infra/k8s
cp runtime.env.example runtime.env    # fill in real values; runtime.env is git-ignored
RUNTIME_ENV=runtime.env ./gke-up.sh   # optional: ZONE=us-central1-a GPU=nvidia-l4 TAG=<main SHA>
```

### Infrastructure as code (Pulumi), with gcloud as the fallback

The cluster, both node pools and the cv-service identity (steps 3 and 4 below) are declared in
[`infra/pulumi`](../pulumi/README.md), a Pulumi program in Python. `gke-up.sh` runs `pulumi up`
for them by default; the Pulumi state lives in `gs://mirror-ac215-data/pulumi`, so any operator
sees the same stack. The same resources can still be made with plain `gcloud` commands:

```bash
RUNTIME_ENV=runtime.env ./gke-up.sh                 # INFRA=pulumi (default)
RUNTIME_ENV=runtime.env INFRA=gcloud ./gke-up.sh    # fallback: no Pulumi needed
```

The gcloud path reuses anything Pulumi already created, so it is a safe fallback if `pulumi up`
fails halfway. The reverse is refused: Pulumi does not adopt a cluster made by gcloud.
`gke-down.sh delete` runs `pulumi destroy` and then deletes any cluster that is left. The static IP
is made by gcloud in both paths and is never destroyed, so the URL stays the same.

`gke-up.sh` is safe to re-run. It:

1. checks that all five images exist for the tag (a `main` commit whose publish workflow passed);
2. reserves the global IP `mirror-ip` and uses `<ip>.nip.io` as the public address (no DNS to buy);
3. creates (with Pulumi, or gcloud) the zonal cluster `mirror`: a CPU pool of 1 to 4 `e2-standard-4` nodes (autoscaling) and a
   GPU pool with one T4 (`n1-standard-4`) or one L4 (`g2-standard-4`), drivers installed by GKE;
4. creates `mirror-cv-runtime` with read access to the bucket and binds it to the
   `mirror-cv-service` Kubernetes service account (Workload Identity, no key files);
5. creates the `mirror-runtime` Secret from `runtime.env` without printing any value;
6. runs `deploy.sh`: renders the manifests with the CV model named in
   `gs://mirror-ac215-data/models/cv/serving.json` (the model the M5-13 gate last promoted), applies
   them, waits for every rollout, rolls back any that fails, and checks `/api/health` through the
   load balancer.

The Google-managed certificate becomes Active 15 to 60 minutes after the first apply; until then the
site answers on `http://<ip>.nip.io` only.

| Command | Effect | Cost afterwards |
|---|---|---|
| `./gke-down.sh` | Pause: both node pools to 0 nodes; the cluster, database disk and IP stay | The zonal cluster fee (covered by GKE's free tier for one zonal cluster), the disk and the IP: cents a day |
| `./gke-down.sh delete` | Delete the cluster and the database disk; the IP stays | The IP only, about $0.01/hour |

Both print a stopped-state check (no `gke-mirror` VMs). Running cost with everything up: about
$0.85/hour (two `e2-standard-4`, one `n1-standard-4` with a T4, and the load balancer).

## Continuous deployment with rollback (M4-06)

`.github/workflows/deploy-gke.yml` deploys **every merge to `main`** to the running cluster, as
MS5 asks. It only updates a cluster that is already up: when the cluster is deleted or paused
between demos, the run succeeds with "nothing to deploy". It never creates, resizes or resumes
anything, so a merge cannot start paid infrastructure; only Mostafa does that, with `gke-up.sh`
and `gke-down.sh`.

| Trigger | What goes live |
|---|---|
| A merge to `main` (after its images are published) | That commit |
| A retraining run on `main` | The latest `main` commit, with the model in `serving.json` (a promoted model goes live; a blocked one changes nothing) |
| Actions → Deploy to GKE → Run workflow | A chosen `main` SHA (empty = latest), e.g. to roll the whole app back by hand |

Runs never overlap and are never cancelled halfway. If any rollout does not become ready within
15 minutes, `deploy.sh` runs `kubectl rollout undo` for it, so the previous version keeps serving,
and the workflow fails. The job runs in the `gke-production` environment. Set it (Settings →
Environments) to allow only the `main` branch, with no required reviewer: with one, every merge
would wait for a click instead of deploying.

GitHub signs in with the existing Workload Identity Federation service account. It needs
`roles/container.developer` and `roles/compute.networkViewer` (to read the static IP) on the project.
