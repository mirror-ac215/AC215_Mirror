"""mirror-cv-retrain: the Vertex AI job. Pull the data, retrain, score on FER+, store the result.

Runs inside the GPU image (Dockerfile). Cloud Storage is mounted at /gcs/<bucket> by Vertex AI
(Cloud Storage FUSE), so the served model is read and the run's files are written as plain files.

0. Stop at once if no GPU is visible: training ViT-B/16 on the CPU would run for many hours on
   a paid GPU machine without ever using the GPU (it happened once, Dec 3, 2026).
1. `dvc pull` the datasets pinned by the .dvc files baked into the image (the data version).
2. Fine-tune the model named in models/cv/serving.json (full), or train a deliberately weak
   model from random weights (smoke, to show the gate blocking it).
3. Score the candidate with the FER+ release check (pipelines/cv-eval, D-005).
4. Write report.json and result.json to models/cv/retrain/<run_id>/, plus model.pth when the
   release check passed. Promotion is not done here: the gate (gate.py) decides afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mirror_cv_retrain import data_versions, load_params

MODES = ("full", "smoke")
RUN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")


def train_arguments(
    mode: str,
    params: dict[str, Any],
    recipe: Path,
    data_root: Path,
    init_checkpoint: Path,
    output: Path,
    run_id: str,
) -> list[str]:
    """The mirror-cv-train command line for this run."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    argv = [
        "--params",
        str(recipe),
        "--data-root",
        str(data_root),
        "--output",
        str(output),
        "--set",
        f"model.version={run_id}",
        "--epochs",
        str(params[mode]["epochs"]),
    ]
    if mode == "full":
        return [*argv, "--init-checkpoint", str(init_checkpoint)]
    # smoke: random weights, a few batches: a model the gate must refuse.
    return [*argv, "--max-batches", str(params["smoke"]["max_batches"]), "--no-pretrained"]


def make_result(
    run_id: str,
    mode: str,
    code_revision: str,
    data: dict[str, str],
    serving: dict[str, Any],
    report: dict[str, Any],
    stored_object: str | None,
) -> dict[str, Any]:
    """What the run produced, in the form gate.py reads."""
    return {
        "run_id": run_id,
        "mode": mode,
        "code_revision": code_revision,
        "data": data,
        "base": {
            "version": serving["version"],
            "ferplus_macro_f1": serving.get("ferplus_macro_f1"),
        },
        "candidate": {
            "version": report["identity"]["model_version"],
            "ferplus_macro_f1": report["metrics"]["macro_f1"],
            "checkpoint_sha256": report["release_check"]["checkpoint_sha256"],
            "release_check_passed": report["release_check"]["passed"],
            "object": stored_object,
        },
    }


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description="M5-13 retraining job (runs on Vertex AI)")
    command.add_argument("--params", type=Path, required=True)
    command.add_argument("--run-id", required=True)
    command.add_argument("--code-revision", required=True)
    command.add_argument("--mode", choices=MODES, default="full")
    command.add_argument("--dvc-dir", type=Path, default=Path("/app/dvc"))
    command.add_argument("--mount", type=Path, default=Path("/gcs"), help="Cloud Storage FUSE root")
    command.add_argument("--work", type=Path, default=Path("/tmp/retrain"))
    return command


def require_gpu() -> str:
    """The GPU's name, or stop: the job must never fall back to training on the CPU."""
    import torch

    if not torch.cuda.is_available():
        raise SystemExit(
            "No GPU visible to PyTorch: stopping instead of training on the CPU. "
            "Check the image's NVIDIA_VISIBLE_DEVICES / NVIDIA_DRIVER_CAPABILITIES and the job's "
            "accelerator."
        )
    name = torch.cuda.get_device_name(0)
    print(f"GPU: {name}, torch {torch.__version__}, CUDA {torch.version.cuda}", flush=True)
    return name


def run(args: argparse.Namespace) -> dict[str, Any]:
    if not RUN_ID.match(args.run_id):
        raise SystemExit(f"--run-id must match {RUN_ID.pattern}")
    require_gpu()
    params = load_params(args.params)
    bucket = args.mount / params["bucket"]
    # Files only: DVC's own config directory is also called .dvc, and glob matches it.
    dvc_files = sorted(path for path in args.dvc_dir.glob("*.dvc") if path.is_file())
    if not dvc_files:
        raise SystemExit(f"no .dvc files in {args.dvc_dir}")
    versions = data_versions(dvc_files)  # read before training, so a bad file fails in a minute
    subprocess.run(["dvc", "pull", "--jobs", "16"], cwd=args.dvc_dir, check=True)

    serving = json.loads((bucket / params["serving_pointer"]).read_text(encoding="utf-8"))
    args.work.mkdir(parents=True, exist_ok=True)
    candidate = args.work / "model.pth"
    data_root = args.dvc_dir / "data" / "processed"

    from mirror_cv_eval import release_check
    from mirror_cv_train import cli as train_cli

    train_cli.main(
        train_arguments(
            args.mode,
            params,
            args.params.parent / params["recipe"],
            data_root,
            bucket / serving["object"],
            candidate,
            args.run_id,
        )
    )
    report_path = args.work / "report.json"
    release_check.main(
        [
            "--data-dir",
            str(data_root / "ferplus" / "v2"),
            "--checkpoint",
            str(candidate),
            "--output",
            str(report_path),
            "--code-revision",
            args.code_revision,
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    run_dir = f"{params['runs_prefix']}/{args.run_id}"
    out = bucket / run_dir
    out.mkdir(parents=True, exist_ok=True)
    stored = None
    if report["release_check"]["passed"]:  # only a model that could be promoted is kept
        shutil.copyfile(candidate, out / "model.pth")
        stored = f"{run_dir}/model.pth"
    result = make_result(
        args.run_id,
        args.mode,
        args.code_revision,
        versions,
        serving,
        report,
        stored,
    )
    shutil.copyfile(report_path, out / "report.json")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    run(parser().parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
