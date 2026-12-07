# Mirror CV retraining with a deployment gate (M5-13)

New data or new training code retrains the facial-expression model on **Vertex AI**. A model reaches users only if it passes the gate.

```
new data version (processed-*.dvc)  ┐
or training code on main            ┴─> GitHub Actions (.github/workflows/cv-retrain.yml)
                                          │ build the GPU image, tagged with the commit
                                          v
                              Vertex AI custom job, one L4 GPU (mirror-cv-retrain)
                                dvc pull the pinned data version
                                fine-tune the served model (recipe.yaml = v4's run C3)
                                score it on FER+ test (cv-eval release check, D-005)
                                write models/cv/retrain/<run_id>/{result,report}.json (+ model.pth)
                                          │
                                          v
                              Deployment gate (mirror-cv-retrain-gate)
                         pass ─> models/cv/serving.json names the new model ─> deploy (M5-09/M5-10)
                         fail ─> BLOCKED, the served model is unchanged
```

## Triggers

The workflow runs on a push to `main` that changes any of:

| What changed | Files |
|---|---|
| A data version | `processed-ferplus-v2.dvc`, `processed-affwild2-v1.dvc` (DVC hashes; the data is in `gs://mirror-ac215-data/dvc`) |
| The training code or its locked packages | `pipelines/cv-train/src/**`, `pipelines/cv-train/uv.lock` |
| The retraining job, its recipe or settings | `pipelines/cv-retrain/src/**`, `recipe.yaml`, `params.yaml`, `Dockerfile` |

It can also be started by hand: **Actions → CV retraining (M5-13) → Run workflow**, with `full` or `smoke`.

## The gate: metrics and thresholds

| Check | Threshold | Why |
|---|---|---|
| FER+ test macro-F1 (6,722 photos, 10-annotator labels) | **≥ 0.609** | D-005 (`docs/decisions.md`): the score of v3, the model v4 replaced. The same number `pipelines/cv-eval` enforces; a test keeps them equal |
| Compared with the served model | **no more than 0.01 below it** | A retrain must not make the live model worse beyond run-to-run noise |
| Run type | `full` only | A `smoke` run exists to be refused |
| The served model during the run | unchanged | Stops a slow run from overwriting a newer promotion |

Every run keeps its `report.json` (the full cv-eval report, with the checkpoint SHA-256 and code revision) and `result.json` (data versions, base model, candidate, decision). Only a model that passed the release check is stored as `model.pth`. The record it replaced is kept in `models/cv/serving-history/` for rollback.

## The two runs to show

| Run | What it trains | Expected |
|---|---|---|
| `smoke` | Random weights, 1 epoch of 30 batches | FER+ macro-F1 near chance → **BLOCKED**, v4 stays |
| `full` | v4 fine-tuned for 2 epochs on the current data versions | About v4's 0.720 → **PROMOTE** if within 0.01 |

## Run the pieces locally

```bash
cd pipelines/cv-retrain
uv sync
uv run pytest                                   # gate, job, spec and workflow checks (no GPU, no cloud)
uv run mirror-cv-retrain-gate --params params.yaml --result result.json --serving serving.json --output new.json
```

The image builds from the repository root:

```bash
docker build -f pipelines/cv-retrain/Dockerfile --build-arg GIT_SHA=$(git rev-parse HEAD) .
```

It installs the same package versions as `pipelines/cv-train/uv.lock`, with the CUDA 12.6 build of PyTorch instead of the CPU build.

The base image is not an NVIDIA one, so the Dockerfile sets what NVIDIA images set (`NVIDIA_VISIBLE_DEVICES`, `NVIDIA_DRIVER_CAPABILITIES`, and `LD_LIBRARY_PATH` to `/usr/local/nvidia`, where Vertex AI mounts the driver). The job also checks for a GPU before doing anything else, prints its name, and stops if there is none. Without that check, the first full run (Dec 3, 2026) trained on the CPU for 90 minutes with the L4 idle until it was cancelled.

## One-time cloud setup (Mostafa)

1. Upload the data versions: `dvc push processed-ferplus-v2.dvc processed-affwild2-v1.dvc`.
2. Create the job's service account `mirror-cv-retrain`, with `roles/storage.objectAdmin` on the bucket.
3. Give the GitHub Actions service account `roles/aiplatform.user`, `roles/storage.objectAdmin` on the bucket, and `roles/iam.serviceAccountUser` on `mirror-cv-retrain`.
4. Write the first `models/cv/serving.json` for v4.

The exact commands are in the PR description. No keys are created: GitHub signs in with Workload Identity Federation, and the Vertex job uses its own service account.

## When no L4 is free

L4s in `us-central1` are often out of stock: Vertex AI then gives up after about 30 minutes ("Resources are insufficient in region"), and nothing is charged. Run the workflow by hand with **gpu = `t4-spot`** instead: one T4 on an `n1-standard-8`, as **spot** (spare) capacity, with a 3-hour limit because a T4 is 2-3 times slower for ViT-B/16. Spot is used because the project's Vertex quota in `us-central1` is 1 on-demand L4, **0 on-demand T4** and 1 spot T4. Google can take a spot machine back mid-run; the run then fails, nothing is promoted, and you run it again.

## Cost

One `g2-standard-8` with one L4 costs about $1 an hour in `us-central1`. A smoke run takes a few minutes of GPU time; a full run (2 epochs of about 32,000 images: every 5th Aff-Wild2 frame plus FER+) is expected to take well under an hour.
