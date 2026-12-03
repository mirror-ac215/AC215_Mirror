"""mirror-cv-retrain-spec: write the Vertex AI custom job spec for one retraining run.

The workflow passes the file to `gcloud ai custom-jobs create --config`. One L4 GPU replica runs
the image built from this commit; the job's service account reads the data and the served model
and writes the run's files (no keys in the spec).
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from mirror_cv_retrain import load_params
from mirror_cv_retrain.job import MODES, RUN_ID


def job_spec(
    params: dict[str, Any], image_uri: str, run_id: str, code_revision: str, mode: str
) -> dict[str, Any]:
    if not RUN_ID.match(run_id):
        raise ValueError(f"run id must match {RUN_ID.pattern}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if len(code_revision) != 40:
        raise ValueError("code revision must be a full 40-character commit SHA")
    if not image_uri.endswith(f":{code_revision}"):
        raise ValueError("the image must be tagged with the same commit it records")
    vertex = params["vertex"]
    return {
        "workerPoolSpecs": [
            {
                "machineSpec": {
                    "machineType": vertex["machine_type"],
                    "acceleratorType": vertex["accelerator_type"],
                    "acceleratorCount": vertex["accelerator_count"],
                },
                "replicaCount": 1,
                "diskSpec": {"bootDiskType": "pd-ssd", "bootDiskSizeGb": vertex["boot_disk_gb"]},
                "containerSpec": {
                    "imageUri": image_uri,
                    "args": [
                        "--run-id",
                        run_id,
                        "--code-revision",
                        code_revision,
                        "--mode",
                        mode,
                    ],
                },
            }
        ],
        "serviceAccount": vertex["service_account"],
        "scheduling": {"timeout": f"{int(vertex['max_run_hours']) * 3600}s"},
    }


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description="Write the Vertex AI job spec for M5-13")
    command.add_argument("--params", type=Path, required=True)
    command.add_argument("--image-uri", required=True)
    command.add_argument("--run-id", required=True)
    command.add_argument("--code-revision", required=True)
    command.add_argument("--mode", choices=MODES, default="full")
    command.add_argument("--output", type=Path, required=True)
    return command


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    spec = job_spec(
        load_params(args.params), args.image_uri, args.run_id, args.code_revision, args.mode
    )
    args.output.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
