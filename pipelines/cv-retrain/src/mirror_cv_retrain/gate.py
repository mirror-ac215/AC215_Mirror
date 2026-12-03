"""mirror-cv-retrain-gate: decide whether a retrained model may replace the served one.

Reads the run's result.json and the current models/cv/serving.json. A model is promoted only if:
- it came from a full run (smoke runs exist to be refused);
- its FER+ test macro-F1 is at least gate.min_ferplus_macro_f1 (D-005: 0.609);
- it is no worse than the served model by more than gate.max_drop_vs_serving;
- its checkpoint was stored, and the served model did not change while it trained.

Exit 0 and write the new serving.json when it passes; exit 1 (BLOCKED, with the reasons) when not.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mirror_cv_retrain import load_params


def problems(result: dict[str, Any], serving: dict[str, Any], gate: dict[str, Any]) -> list[str]:
    found = []
    candidate = result["candidate"]
    score = float(candidate["ferplus_macro_f1"])
    if result["mode"] != "full":
        found.append(f"{result['mode']} runs are never deployed")
    minimum = float(gate["min_ferplus_macro_f1"])
    if score < minimum:
        found.append(f"FER+ macro-F1 {score:.4f} is below the threshold {minimum}")
    served = serving.get("ferplus_macro_f1")
    if served is not None and score < float(served) - float(gate["max_drop_vs_serving"]):
        found.append(
            f"FER+ macro-F1 {score:.4f} is more than {gate['max_drop_vs_serving']} below "
            f"the served model's {float(served):.4f}"
        )
    if not candidate.get("object"):
        found.append("no checkpoint was stored for this run")
    if result["base"]["version"] != serving["version"]:
        found.append(
            f"the served model changed during the run ({result['base']['version']} -> "
            f"{serving['version']}); retrain again"
        )
    return found


def serving_record(result: dict[str, Any]) -> dict[str, Any]:
    """The new models/cv/serving.json: what cv-service loads after the next deploy."""
    candidate = result["candidate"]
    return {
        "version": candidate["version"],
        "object": candidate["object"],
        "sha256": candidate["checkpoint_sha256"],
        "ferplus_macro_f1": candidate["ferplus_macro_f1"],
        "run_id": result["run_id"],
        "code_revision": result["code_revision"],
        "data": result["data"],
        "replaces": result["base"]["version"],
    }


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description="M5-13 deployment gate for a retrained model")
    command.add_argument("--params", type=Path, required=True)
    command.add_argument("--result", type=Path, required=True, help="the run's result.json")
    command.add_argument("--serving", type=Path, required=True, help="current serving.json")
    command.add_argument("--output", type=Path, required=True, help="new serving.json if it passes")
    return command


def run(args: argparse.Namespace) -> int:
    gate = load_params(args.params)["gate"]
    result = json.loads(args.result.read_text(encoding="utf-8"))
    serving = json.loads(args.serving.read_text(encoding="utf-8"))
    found = problems(result, serving, gate)
    score = float(result["candidate"]["ferplus_macro_f1"])
    if found:
        print(f"BLOCKED: {result['candidate']['version']} (FER+ macro-F1 {score:.4f})")
        for reason in found:
            print(f"- {reason}")
        print(f"{serving['version']} stays in service.")
        return 1
    args.output.write_text(json.dumps(serving_record(result), indent=2) + "\n", encoding="utf-8")
    print(
        f"PROMOTE: {result['candidate']['version']} (FER+ macro-F1 {score:.4f}) "
        f"replaces {serving['version']}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return run(parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
