"""M5-13: retrain the face model on Vertex AI; deploy it only if it passes the gate."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def load_params(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def data_versions(dvc_files: list[Path]) -> dict[str, str]:
    """The DVC hash of each dataset used, e.g. {'data/processed/ferplus/v2': 'ab81...'}."""
    versions = {}
    for dvc_file in dvc_files:
        out = yaml.safe_load(dvc_file.read_text(encoding="utf-8"))["outs"][0]
        versions[out["path"]] = out["md5"]
    return versions
