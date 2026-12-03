# Scaling on Kubernetes (M5-10)

MS5 asks us to show basic scaling on the cluster: raise and lower the number of replicas by hand
while the app is under load, and keep the commands and their output. This page explains what can
scale and why, gives the commands, and links the evidence from the run on GKE.

## What scales, and what deliberately does not

| Workload | Replicas | Scales? | Why |
|---|---|---|---|
| `frontend` | 2 | **Yes**, horizontally | Static files plus a health route; no state |
| `cv-service` | 1 | **Yes**, horizontally | Each request is one frame in, 7 probabilities out; nothing is kept between requests. Each pod loads the served model (`serving.json`) at start-up |
| `api-gateway` | 1 | No, on purpose | Session history and the 10-second frame window are held in the process. Two pods would split a patient's session. Scaling it needs that state in Postgres or Redis first, or session affinity (see `infra/k8s/README.md`) |
| `llm-service` | 1 | No | One GPU: the project's GPU quota is 1 (`GPUS_ALL_REGIONS`). With more quota, the GPU node pool and this Deployment scale the same way as `cv-service` |
| `db` | 1 | No | A single Postgres StatefulSet with its own disk |
| Nodes (CPU pool) | 1 to 4 | **Yes**, automatically | GKE's cluster autoscaler adds an `e2-standard-4` node when pods do not fit, and removes it when idle |

The load test (`tests/load`, M4-07) drives exactly the path that scales: 5 patients chat with the
camera on, so every patient's browser sends a frame every 1.5 seconds. Each frame goes through the
gateway to `cv-service`, which runs the ViT-B/16 face model on CPU. One `cv-service` pod carries
all of that; with 3 pods, the Kubernetes Service spreads the same frames across them.

## The commands

**Operator boundary:** Mostafa alone may run this Cloud Shell/GKE scaling demonstration, capture
its evidence, scale or stop paid resources, and provide the final stopped-state confirmation.
Merging these repository assets does not authorize another contributor to operate GKE.

From Cloud Shell, with the cluster up (`infra/k8s/gke-up.sh`), Mostafa runs:

```bash
cd infra/k8s
RUNTIME_ENV=runtime.env ./scaling-demo.sh
```

`scaling-demo.sh` runs these steps and writes everything to `scaling-demo-<time>.log`:

```bash
# 1. baseline
kubectl -n mirror get deployments -o wide
kubectl -n mirror get pods -o wide
kubectl -n mirror top pods
kubectl get nodes

# 2. load on: the M4-07 Locust test against the public URL, 8 minutes
uv run locust -f locustfile.py --headless -u 5 -r 5 -t 480s --host https://<ip>.nip.io/api

# 3. scale up by hand, under load
kubectl -n mirror scale deployment/cv-service --replicas=3
kubectl -n mirror scale deployment/frontend --replicas=4
kubectl -n mirror rollout status deployment/cv-service

# 4. scale down by hand, still under load
kubectl -n mirror scale deployment/cv-service --replicas=1
kubectl -n mirror scale deployment/frontend --replicas=2

# 5. load off; the same snapshot after each step
```

## Evidence

| What | Where |
|---|---|
| Full log of the run (every command and its output, with times) | `docs/evidence/m5-10-scaling.log` |
| Locust request statistics during the run | `docs/evidence/m5-10-scaling-load_stats.csv` |
| Screenshots: GKE Workloads page at 1 and 3 `cv-service` pods; `kubectl top pods` before and after | `docs/evidence/m5-10-*.png` |

### Results

*Filled in from the log after the run.*

| Step | cv-service pods | frontend pods | cv-service CPU (per pod) | Nodes |
|---|---|---|---|---|
| Baseline, no load | 1 | 2 | | |
| Load, before scaling | 1 | 2 | | |
| Load, scaled up | 3 | 4 | | |
| Load, scaled down | 1 | 2 | | |
