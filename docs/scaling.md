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

The run was on **Dec 5, 2026**, on GKE in `us-central1-a` (2 CPU nodes, 1 L4 GPU node), with every
service on images built from commit `0f5c0cc`.

| What | File |
|---|---|
| Full log of the run: every command and its output, with times | [`m5_10_scaling.log`](evidence/m5_10_scaling.log) |
| Locust statistics for the whole run, and the only failures | [`m5_10_scaling_load_stats.csv`](evidence/m5_10_scaling_load_stats.csv) · [`m5_10_scaling_load_failures.csv`](evidence/m5_10_scaling_load_failures.csv) |
| The run in Cloud Shell | [`m5_10_scaling_run.png`](evidence/m5_10_scaling_run.png) |
| The GKE Workloads page with everything healthy | [`m5_10_gke_workloads.png`](evidence/m5_10_gke_workloads.png) |
| The one-command bring-up (`gke-up.sh`: Pulumi creates the cluster, then deploys) | [`m5_09_gke_up_one_command.png`](evidence/m5_09_gke_up_one_command.png) |
| Pods, services, the HTTPS ingress and the nodes (one with the L4 GPU) | [`m5_09_pods_services_ingress_nodes.png`](evidence/m5_09_pods_services_ingress_nodes.png) |
| The shutdown after the run (`gke-down.sh delete`: 6 resources deleted) and the stopped-state check (no clusters; old VMs `TERMINATED`) | [`m5_10_gke_down_deleted.png`](evidence/m5_10_gke_down_deleted.png) · [`m5_10_stopped_state_check.png`](evidence/m5_10_stopped_state_check.png) |

### Results

| Step (time, UTC) | cv-service pods | frontend pods | cv-service CPU per pod | CPU nodes |
|---|---|---|---|---|
| Baseline, no load (10:53) | 1 | 2 | metrics not ready yet | 2 (the autoscaler was already draining one) |
| Load on, before scaling (10:55) | 1 | 2 | **622m** | 1 |
| Load on, scaled up (10:57) | 3 | 4 | **160m, 203m, 183m** | 1 |
| Load on, scaled down (10:57) | 1 | 2 | 160m (just after the change) | 1 |
| Load off (11:02) | 1 | 2 | 236m | 1 |

Load over the 8 minutes (5 patients, camera on):

| Request | Count | Failed | Median | 95th percentile |
|---|---|---|---|---|
| Chat message sent | 209 | **0** | 340 ms | 740 ms |
| Reply, first word on screen | 209 | **0** | **0.69 s** | 1.7 s |
| Reply, complete | 209 | **0** | **1.1 s** | 2.0 s |
| Camera frame | 1,274 | 11 (0.86%) | 280 ms | 740 ms |
| All requests | 1,911 | 11 (0.58%) | 350 ms | 1.4 s |

**What this shows.**

- **Scaling out works under load.** One `cv-service` pod carried all the camera frames at about
  620m CPU. With three pods, the Service spread the same frames evenly, at about 150–200m each.
  The new pods were ready in under two minutes, and no request failed while they came up.
- **Chat was not affected at any point.** All 209 messages and replies succeeded, including during
  both scaling steps.
- **Scaling in dropped 11 frames.** All 11 failures are `503` on camera frames, between 10:57:33 and
  10:57:41, right after `cv-service` went from 3 pods to 1. Requests still in flight to the removed
  pods were cut off. A dropped frame only means one missing expression estimate (the gateway uses
  the last 10 seconds of frames), and the chat kept working. The fix is a short `preStop` delay and
  a graceful shutdown in `cv-service`, so a pod finishes its requests before it stops. That is
  future work.
- **The cluster autoscaler works.** At the start there were 2 CPU nodes, one already marked
  `SchedulingDisabled`. Everything fitted on one `e2-standard-4`, so GKE removed the idle node by
  itself. The scaled-up pods still fitted on the remaining node, so no node had to be added.
- **Stopped state.** The scaling log ends while the cluster is still running. The shutdown is
  recorded separately: Mostafa ran `./gke-down.sh delete` later on Dec 5, and Pulumi deleted all
  6 resources, including the cluster, in 8m52s ([`m5_10_gke_down_deleted.png`](evidence/m5_10_gke_down_deleted.png)).
  The check right after it showed `gcloud container clusters list` returning no clusters, and
  only the two old MS3 VMs, both `TERMINATED` ([`m5_10_stopped_state_check.png`](evidence/m5_10_stopped_state_check.png)).
