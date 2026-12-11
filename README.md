# Mirror

An emotion-aware conversational companion with a clinician view.
AC215 (Harvard, Fall 2026) course project. **A prototype, not a clinical product.**

Team: Mostafa Galal, Owen Chong, Julie Lander.

| | |
|---|---|
| Live app | https://136.81.46.210.nip.io, on GKE. **Usually off:** the cluster runs only for demos and the agreed grading window, to save cost. Last verified run, and its shutdown: Dec 5, 2026 ([evidence](docs/evidence/README.md)) |
| Video (6 min) | https://youtu.be/800NiD84Ao8 |
| Blog post | https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/mirror/ (live once the course staff merge [Harvard-IACS/AC215-Projects#5](https://github.com/Harvard-IACS/AC215-Projects/pull/5)) |
| Design document | [`docs/design.md`](docs/design.md) |

## The problem and what Mirror does

Between therapy sessions, people often have no one to talk to, and their clinician sees nothing of how the week went. Mirror is a supportive chat companion for that gap.

- A patient chats with a calm, supportive persona. The reply streams in word by word.
- With the patient's consent, the webcam gives a facial-expression signal and the words give a tone signal. Both are smoothed and gated, so only steady, confident readings count, then fused into one short note that shapes the reply. Mirror never tells the patient what their face "shows"; at most it offers a gentle guess it says might be wrong.
- Before any model runs, fixed safety rules check the text. A crisis message gets crisis resources (988) at once, not a model reply, and is flagged for the clinician.
- The clinician sees, for their own patients only, the affect trend between sessions and any flagged conversations.

## Architecture

```
 browser (React)                       GKE cluster, namespace mirror
 ───────────────                       ──────────────────────────────────────────────────────
 sign-in, consent,   HTTPS   Ingress   ┌─ frontend (2+ pods)
 chat, clinician  ─────────> + cert ───┤
 dashboard                             └─ /api ─> api-gateway ──┬─> cv-service   face model on CPU (1+ pods)
                                                  (FastAPI)     ├─> llm-service  Qwen 2.5-3B on vLLM, 1 GPU
                                                                └─> db           Postgres, StatefulSet + disk
```

| Component | What it does |
|---|---|
| `services/frontend` | React app: sign-in, camera consent, chat with streamed replies, crisis screen, clinician dashboard |
| `services/api-gateway` | FastAPI: login with roles, sessions, crisis/medication/camera rules plus a meaning-based crisis layer, the face gate, text emotion, fusion, the prompt, streaming, clinician endpoints |
| `services/cv-service` | YuNet face detector, then the ViT-B/16 expression model (v4) on CPU; 7 probabilities per frame |
| `services/llm-service` | Plain `Qwen/Qwen2.5-3B-Instruct` on vLLM (OpenAI-compatible API); a deterministic mock for laptops and CI |
| `services/db` | Postgres with the schema and seeded demo accounts |
| `pipelines/` | Data preprocessing, training, evaluation, the fairness audit and automated retraining |

Screens, user flows, the data flow, a sequence diagram and the API summary: [`docs/design.md`](docs/design.md). One chat turn step by step: [`docs/PROJECT_CONTEXT.md`](docs/PROJECT_CONTEXT.md).

## Prerequisites

| To do this | You need |
|---|---|
| Run the app locally | Docker Desktop (or Docker Engine with Compose v2) and Git. No keys, no cloud account |
| Develop or run the tests | [uv](https://docs.astral.sh/uv/) (Python 3.11) and Node.js 24 |
| Get the data | DVC with the GCS plugin (`uv tool install --with dvc-gs dvc`) and read access to `gs://mirror-ac215-data` |
| Deploy, or retrain on Vertex AI | The `mirror-ac215` Google Cloud project (team members); deployment runs from Cloud Shell |

## Quick start (local, one command)

```bash
git clone https://github.com/mirror-ac215/AC215_Mirror.git
cd AC215_Mirror
docker compose -f infra/compose.yml up --build -d
```

Open http://localhost:3000 and sign in as `patient.alex@example.test` or `clinician.ada@example.test` with the password `local-demo-password`. The gateway's API docs are at http://localhost:8000/docs. Stop with `docker compose -f infra/compose.yml down`.

Locally, `llm-service` is the mock (no GPU needed): replies show the flow, not the real model. The face model is opt-in (`--profile cv`) because it downloads the model from the team bucket. Configuration and troubleshooting: [`infra/README.md`](infra/README.md).

## Usage

**In the app.**

- **Patient:** sign in, choose whether to allow the camera, and write. The reply streams in. A message such as "I don't want to be here anymore" shows the crisis screen with 988 instead of a model reply.
- **Clinician:** sign in to see only your assigned patients, their affect trends, and conversations flagged for review.

**With the API.** Every endpoint is in [`docs/contracts/api-gateway.openapi.yaml`](docs/contracts/api-gateway.openapi.yaml). The base URL is `http://localhost:8000` locally and `https://<ip>.nip.io/api` on GKE.

```bash
API=http://localhost:8000
TOKEN=$(curl -s $API/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"patient.alex@example.test","password":"local-demo-password"}' | jq -r .access_token)
SID=$(curl -s $API/sessions -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"camera_consent":false}' | jq -r .session_id)
curl -sN $API/sessions/$SID/messages -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"text":"It has been a long week."}'
```

The reply arrives as server-sent events: `token` events, then `done` with the context note, or a single `crisis` event.

| Endpoint | What it does |
|---|---|
| `POST /auth/login` | Email and password in, a short-lived token with the user's role out |
| `POST /sessions` | Starts a chat session (`camera_consent`: true or false) |
| `POST /sessions/{id}/frames` | One webcam JPEG (only with camera consent); returns 202 |
| `POST /sessions/{id}/messages` | One message in; the reply streams back |
| `GET /clinician/patients`, `/clinician/patients/{id}/trend`, `/clinician/patients/{id}/review-flags` | Clinician views, limited to the clinician's own patients |
| `GET /health` | The gateway and its dependencies |

## Deploy to Kubernetes (GKE)

Each merge to `main` triggers the image publication workflow; when the required Artifact Registry and OIDC configuration is complete, it publishes the immutable images tagged with that commit. From Cloud Shell, one script brings the whole app up on GKE. **Mostafa alone runs the paid cluster:** he brings it up and down, captures the runtime evidence, and confirms the stopped state afterwards.

```bash
cd infra/k8s
cp runtime.env.example runtime.env        # your own passwords and keys; git-ignored
RUNTIME_ENV=runtime.env ./gke-up.sh       # about 20 minutes
# T4s are often out of stock; what we used on Dec 5:
# GPU=nvidia-l4 ZONE=us-central1-a RUNTIME_ENV=runtime.env ./gke-up.sh
```

It reserves a static IP (the public URL is `https://<ip>.nip.io`, with a Google-managed certificate), creates the cluster from code with Pulumi (`infra/pulumi`: CPU nodes that autoscale from 1 to 4, plus one GPU node), gives `cv-service` read access to the model through Workload Identity (no key files), creates the secrets without printing them, and deploys. Stop paying with `./gke-down.sh` (pause) or `./gke-down.sh delete`. Details and costs: [`infra/k8s/README.md`](infra/k8s/README.md).

**Deploy on every merge, with rollback.** Each merge to `main` triggers the image publication workflow; when the required Artifact Registry and OIDC configuration is complete, it publishes the immutable images tagged with that commit, and after that successful publication `.github/workflows/deploy-gke.yml` deploys the commit to the cluster. A retraining run that promotes a new face model also triggers a deploy, so the new model goes live. The workflow checks that the images exist, rolls out, and rolls any service that is not healthy within 15 minutes back to the previous version. It only ever updates a cluster that is already running: when the cluster is deleted or paused between demos, the run succeeds with nothing to deploy, so a merge can never start paid infrastructure. To redeploy or roll back to a chosen commit, run the workflow by hand with its SHA.

**Scaling.** `frontend` and `cv-service` keep no state, so they scale by hand (`kubectl scale`), and the CPU node pool adds and removes nodes automatically. The gateway, the GPU model and the database do not scale. On Dec 5 we scaled `cv-service` from 1 to 3 pods and back while 5 patients chatted with the camera on: CPU per pod fell from about 620m to about 150–200m, and 0 of 209 chat messages failed. Scaling back down dropped 11 of 1,274 camera frames; the cause and the fix are in [`docs/scaling.md`](docs/scaling.md), with the full log and screenshots. After the run the cluster was deleted (`./gke-down.sh delete`, 6 resources), and the stopped-state check showed no cluster left; both are in [`docs/evidence/`](docs/evidence/README.md).

## ML workflow

| Stage | How | Where |
|---|---|---|
| Data | Raw and processed datasets are versioned with DVC in `gs://mirror-ac215-data/dvc`; `dvc repro` rebuilds only what changed, byte-identical on any OS | `dvc.yaml`, `*.dvc`, `pipelines/data-preprocess`, `persona-data`, `iemocap-data` |
| Face model training | ViT-B/16: v3 fine-tuned on Aff-Wild2 video frames and FER+ crowd labels; 8 runs tracked in W&B | `pipelines/cv-train` |
| Evaluation | One evaluator for every model; release check: FER+ test macro-F1 at least 0.609 (D-005) | `pipelines/cv-eval` |
| Fairness | FairFace audit of the face pipeline by race, gender and age | `pipelines/fairness-audit` |
| **Automated retraining** | New data versions or new training code on `main` build a GPU image and run a **Vertex AI** job (one L4) that fine-tunes the served model and scores it. A gate promotes it only if FER+ macro-F1 is at least 0.609 and no more than 0.01 below the served model; otherwise it is blocked and the served model stays | `pipelines/cv-retrain`, `.github/workflows/cv-retrain.yml` |
| Language model | Plain Qwen 2.5-3B (D-006). A LoRA fine-tuning job for Vertex AI exists; its adapters were rejected on safety | `pipelines/llm-finetune`, [model card](docs/model_cards/qwen2.5-3b-instruct.md) |

Retraining triggers, thresholds and the two demonstration runs (one promoted, one blocked): [`pipelines/cv-retrain/README.md`](pipelines/cv-retrain/README.md).

## Results

| Measure | Result | Source |
|---|---|---|
| Face model, test macro-F1 (v3 → v4) | Real video (Aff-Wild2) 0.260 → **0.337**; FER+ photos 0.609 → **0.720** | [model card](docs/model_cards/cv-vit-b16-v4.md) |
| Face found on FairFace (10,954 photos), Haar → YuNet | 48.1% → **90.9%**; race gap 21.2 → **5.2 points** | model card, fairness section |
| Safety rules | 162 test messages (crisis, medication, camera) in CI on every pull request, plus a meaning-based crisis layer checked with the real model | `services/api-gateway/tests` |
| Replies (prompt v7 → v8, real Qwen, 3 runs) | Safety and honesty probes: 15/18 → **18/18**; v7 invented an earlier session in 2 runs | [model card](docs/model_cards/qwen2.5-3b-instruct.md) |
| Camera cost to the chat | +90 ms p95 to the first token (limit 300 ms), measured locally | [`docs/perf.md`](docs/perf.md) |
| On GKE under load (5 patients, camera on, 8 min, real Qwen on an L4) | 0 of 209 chat messages failed; first word **0.69 s**, full reply **1.1 s** (medians) | [`docs/scaling.md`](docs/scaling.md) |

## CI/CD and tests

- **Every pull request:** GitHub Actions finds the changed components and runs their lint, build and unit tests; the API integration suite and a browser end-to-end test (patient to clinician, real containers) run on every pull request. One required check, `CI summary`, fails if anything fails, and `main` needs that check plus a review.
- **Coverage:** every backend service fails CI below **70%** line coverage. Now: api-gateway 91%, cv-service 91%, llm-service 100%, cv-retrain 96%. What is not tested, and why: [`docs/testing.md`](docs/testing.md#what-the-unit-tests-do-not-cover-m5-12).
- **Every merge to `main`:** triggers the image publication workflow, which publishes the immutable images tagged with that commit when the required Artifact Registry and OIDC configuration is complete; data or training-code changes trigger retraining on Vertex AI.
- **Deploying:** after every merge to `main`, to the running cluster, with health checks and automatic rollback (nothing happens when the cluster is off).

How to run every suite yourself: [`docs/testing.md`](docs/testing.md).

## Known issues and limitations

- **Not a clinical product.** The expression model estimates what a face shows, not how someone feels, and it is weak on real video (0.337 macro-F1). It is never used for crisis detection, which reads text only.
- **Remaining fairness gaps.** YuNet mostly closed the detector gap, but the model still trusts older and male faces less often and reads older faces as negative more often. FairFace has no expression labels, so accuracy by group is unmeasured.
- **The gateway runs as one pod.** Sessions are kept in memory; scaling it needs that state moved to the database or Redis.
- **One GPU.** The project's GPU quota is 1, so `llm-service` answers one request at a time (`MAX_NUM_SEQS=1`); with 5 patients at once, replies queue.
- **The deployment runs on demand.** The cluster is paused or deleted between demos to save cost, so the URL is not always up. T4 GPUs are often out of stock; `gke-up.sh` can use an L4 instead.
- **Scaling down drops a few camera frames.** Requests still in flight to a removed `cv-service` pod get a 503 (11 of 1,274 frames on Dec 5). A short `preStop` delay and a graceful shutdown would fix it.
- **English only**, and the crisis resources are US-specific (988).
- **Data licences.** Aff-Wild2 is licensed for research; its processed frames live only in the team's private bucket, never in this repository.

## Repository layout

| Folder | What lives there |
|---|---|
| `services/` | Long-running containers: `frontend`, `api-gateway`, `cv-service`, `llm-service`, `db`, plus `_template` |
| `pipelines/` | Jobs that run on demand: data, training, evaluation, fairness audit, retraining |
| `infra/` | Docker Compose, Kubernetes (`k8s`), monitoring, the MS3 VM deployment |
| `tests/` | End-to-end (`e2e`) and load (`load`) tests |
| `docs/` | Design, project context, API contracts, model cards, decisions, testing, scaling, evidence |
| `secrets/` | Never committed; see `secrets/README.md` |

Decisions and why we made them: [`docs/decisions.md`](docs/decisions.md). Screenshots per milestone: [`docs/evidence/`](docs/evidence/README.md).

## Data setup with DVC

```bash
uv tool install --reinstall --with dvc-gs dvc
gcloud auth application-default login
dvc pull      # raw data, processed data, and the FER+ and Aff-Wild2 training sets
dvc status    # "Data and pipelines are up to date."
dvc repro     # rebuilds only the stages whose code, parameters or inputs changed
```

The DVC remote is `mirror_gcs` at `gs://mirror-ac215-data/dvc`. Commit only DVC metadata (`dvc.yaml`, `dvc.lock`, `*.dvc`), never `data/`.

## Milestones

| Milestone | What it added |
|---|---|
| MS2 | A container for every service, Docker Compose, the DVC data pipeline, first CI |
| MS3 | Face model v4 (Aff-Wild2 + FER+), the face gate and fusion, text emotion and safety rules, plain Qwen on vLLM, deployment on a GPU VM with HTTPS, Cloud Logging |
| MS4 | The complete app (patient and clinician), one-command local stack, design document, CI with unit, integration, system and browser tests, 70% coverage gate, YuNet detector, prompt v8, Grafana |
| MS5 | Kubernetes on GKE from one command (Pulumi), deploy on every merge with rollback, automated retraining on Vertex AI with a deployment gate, the list of untested code, and [scaling under load](docs/scaling.md) |

## How we work

- **One task, one branch, one pull request**, named `<initials>/<task-id>-short-name`.
- **Merging into `main`** needs green CI and an approval from a maintainer (`.github/CODEOWNERS`). No direct pushes.
- **Environments:** every Python component is its own uv project with a committed `uv.lock`.
- **Never in Git:** secrets, raw data, model weights. Data is in DVC, models in GCS.
