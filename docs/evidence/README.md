# MS5 evidence: Kubernetes on GKE, and scaling under load

Recorded on **Dec 5, 2026** in Cloud Shell, on GKE in `us-central1-a`, with every service on images built from commit `0f5c0cc`. The Cloud Shell username and the account photo are blanked out. The scaling log ends while the cluster is still running; the shutdown afterwards is recorded in its own two screenshots (last two rows).

| File | What it proves |
|---|---|
| `m5_09_gke_up_one_command.png` | **One command creates and deploys everything:** `./gke-up.sh` checks the images exist, Pulumi creates the cluster, node pools and the cv-service identity (6 resources, about 8 minutes), then it creates the secret without printing it and deploys, with rollback on failure |
| `m5_09_pods_services_ingress_nodes.png` | All pods running, the five services, the HTTPS ingress at `136.81.46.210.nip.io`, and the nodes, one with the `nvidia-l4` GPU |
| `m5_10_gke_workloads.png` | The GKE Workloads page: all five workloads OK |
| `m5_10_scaling_run.png` · `m5_10_scaling.log` | **Scaling by hand under load:** `cv-service` 1 → 3 → 1 and `frontend` 2 → 4 → 2 while 5 patients chat with the camera on. CPU per `cv-service` pod falls from about 620m to about 150–200m with 3 pods |
| `m5_10_scaling_load_stats.csv` · `m5_10_scaling_load_failures.csv` | The load: 1,911 requests; 0 of 209 chat messages failed (first word 0.69 s, full reply 1.1 s, medians); 11 camera frames failed, all just after scaling down. Explained in [scaling](../scaling.md) |
| `m5_10_gke_down_deleted.png` | **Stopped state, part 1:** Mostafa ran `./gke-down.sh delete` later on Dec 5. Pulumi deleted all 6 resources, including the cluster `mirror` (8m52s) |
| `m5_10_stopped_state_check.png` | **Stopped state, part 2:** right after, `gcloud container clusters list` returns no clusters, and the only VMs are the two old MS3 ones, both `TERMINATED` |

# MS4 evidence: the application, end to end

Screenshots taken on **Nov 25, 2026** on a Windows 11 PC running the stack locally with Docker Compose. Each line below claims only what its screenshot shows. Camera previews are blurred.

**Supporting evidence not in the screenshots:** that one command starts the stack with no setup, and that the frontend reaches the API, are both checked by CI on every pull request. The *Compose stack smoke test* and the *End-to-end patient to clinician smoke test* jobs are in the #114 run below, and their commands are in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml).

| File | What it shows |
|---|---|
| `ms4_01_sign_in.png` | The Mirror sign-in page, filled in with a demo account (`patient.alex@example.test`) |
| `ms4_02_chat.png` | **Frontend and API working together:** a patient's messages and Mirror's replies in the chat screen |
| `ms4_03_camera_expression.png` | Camera on: the predicted-expression panel shows the top readings with percentages and the note that it is an estimate, next to the chat |
| `ms4_04_error_state.png` | **Error state:** the camera is off and the app says "Camera frames are not being sent; messages remain text-only", while the chat stays open for messages |
| `ms4_05_crisis.png` | The crisis screen: 988 and 911 resources and the notice that the clinician has been notified |
| `ms4_06_fixed_replies.png` | Mirror's reply to "Can you see me?": it only reads messages, the camera gives a rough expression estimate, and no video or images are stored |
| `ms4_07_clinician_patients.png` | The clinician's patient list, with patients marked for review |
| `ms4_08_clinician_detail.png` | One patient's review queue and day-by-day trends, with confidence shown |
| `ms4_09_stack_healthy.png` | Docker Compose output: five containers (frontend, db, api-gateway, cv-service, llm-service) reported Healthy |
| `ms4_10_ci_green.png` | **CI on a pull request:** the checks of [#114](https://github.com/mirror-ac215/AC215_Mirror/pull/114) at commit `630e7c2`, Actions run [44878040756](https://github.com/mirror-ac215/AC215_Mirror/actions/runs/44878040756). Gateway tests, the real-model safety gate, the Compose smoke test and the browser end-to-end test pass; jobs for unchanged components are skipped |
| `ms4_11_coverage.png` | **Coverage in CI:** the api-gateway coverage report from that same run, total 89% (job [136767035927](https://github.com/mirror-ac215/AC215_Mirror/actions/runs/44878040756/job/136767035927); the gate is 70%, the course asks for 50%) |
| `ms4_12_api_docs.png` | The API's own documentation page (`/docs`) |

The Grafana dashboard is in `m4_08_grafana_dashboard.png`.

# MS3 evidence: the deployed system

Recorded on **Nov 11, 2026** on a GPU VM in GCP (one NVIDIA L4) running commit `0a7bb81`. Camera previews are blurred. The site address, the VM's name and user folder, its location, and log and request IDs are redacted.

| File | What it proves |
|---|---|
| `ms3_01_api_health.png` | **The deployed service answers a request:** `curl https://<VM>.nip.io/api/health` returns ok for the gateway, cv-service, llm-service and the database |
| `ms3_02_live_chat.png` | The live site: a patient logged in, a streamed reply from Qwen, and the camera's expression reading in the side panel |
| `ms3_03_crisis_screen.png` | The crisis path on the live site: 988 and 911 resources, the clinician flagged, no model reply |
| `ms3_04_cloud_logging.png` | **Monitoring:** that crisis hit in Cloud Logging as `safety_hit kind=crisis rule=end-life`, with the rule name and never the message text (see [monitoring](../monitoring.md)) |
| `ms3_05_vm_services.png` | All six services healthy on the VM, running images tagged with the commit SHA. The frontend was rebuilt on the VM from the same commit, because the published image lacked its build settings; this PR fixes the workflow |
| `ms3_06_vm_gpu.png` | vLLM serving Qwen on the L4 GPU |

W&B experiment tracking: see `07_wandb_eval_run.png` below and the 8 v4 runs listed in [`pipelines/cv-train/README.md`](../../pipelines/cv-train/README.md).

# MS2 evidence: it runs, end to end

Recorded on **Oct 16, 2026** on a Windows 11 laptop from `main` plus this PR's changes (Docker Desktop, the full stack including the opt-in `cv` profile). Each file shows one claim from the MS2 deliverables.

| # | File | What it proves |
|---|---|---|
| 1 | `01_compose_ps.txt` · `01_docker_desktop.png` | **One command starts the whole system:** `docker compose -f infra/compose.yml --profile cv up --build -d` → 5 containers, all healthy (db, llm-service, cv-service, api-gateway, frontend) |
| 2 | `02_health.json` · `02_cv_health.json` | The gateway sees every dependency (`cv-service`, `llm-service`, `db`: ok); cv-service is healthy and reports model version `cv-vit-b16-v3`. The model source it is configured to download at start-up (`gs://mirror-ac215-data/models/cv/inherited-v3/vit_b16_v3_best.pth`) is documented in [services/cv-service/README.md](../../services/cv-service/README.md), and the download path is covered by `tests/test_model_runtime.py`. |
| 3 | `03_chat_sample.txt` · `03_app_chat.png` | **Sample input → output:** a patient message goes in and the reply streams back word by word (Server-Sent Events), ending with the context object. The screenshot shows the same flow in the web app, served by the frontend container and talking to the real gateway. |
| 3 | `03_cv_predict_sample.txt` | **Camera model input → output:** a 48×48 FER-2013 test face finds no face (`face_found: false`); the same face at webcam size is read correctly (*happy* 0.66, not uncertain). This is the "dataset photo vs live webcam" gap the MS3 retrain on video frames addresses. |
| 4 | `04_frame_guards.txt` | The gateway's rules hold in the running system: 202 valid frame · 401 no login · 403 another patient's session · 409 no camera consent · 415 not a JPEG · 413 over 1 MB |
| 5 | `05_dvc_reproducibility.txt` | **Data versioning:** on a fresh clone, `dvc status` is up to date. Rebuilding the persona data from raw gives the same output fingerprint (`md5: 62c01999…`), so `dvc.lock` is unchanged. |
| 6 | `06_cv_train_smoke.txt` | The new baseline training job (`pipelines/cv-train`) runs on the real DVC dataset, end to end: data → augmentation → focal loss → validation → test → checkpoint. This is a seeded CPU smoke test (1 epoch, 2 batches) that checks the code path, not model quality; a full re-run is expected to land near the 0.6445 baseline, not to match it exactly (see `pipelines/cv-train/README.md`). |
| 7 | `07_wandb_eval_run.png` | **Experiment tracking:** the baseline evaluation in W&B: macro-F1 0.6445 on 7,178 test images, per-class F1 identical to the original training notebook ([run](https://wandb.ai/mog941-harvard-university/mirror/runs/vqa4ulfz)) |
| 7 | `07_ci_green.png` | CI on a pull request: only the changed components are tested, and the required `CI summary` check passes |

**Not in this folder, on purpose:** no data, images, model weights, tokens or passwords. The demo login token stayed in a shell variable; FER-2013 images are not redistributed.

**Reproduce it yourself:** follow the [README](../../README.md) quick start; **no setup is needed** for the default local stack, which starts without an `.env` file. Then run `dvc pull`. cv-service additionally needs `CV_GOOGLE_APPLICATION_CREDENTIALS` in `infra/.env` pointing at your Google application-default credentials, which are mounted read-only and never copied into the image (see [infra/README.md](../../infra/README.md)).
