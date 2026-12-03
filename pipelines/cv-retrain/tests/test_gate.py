"""M5-13: the deployment gate promotes only a full run that meets the thresholds."""

import json
from pathlib import Path

import pytest
from mirror_cv_retrain import gate

PARAMS = Path(__file__).resolve().parents[1] / "params.yaml"
GATE = {"min_ferplus_macro_f1": 0.609, "max_drop_vs_serving": 0.01}
SERVING = {
    "version": "cv-vit-b16-v4",
    "object": "models/cv/v4/vit_b16_v4.pth",
    "ferplus_macro_f1": 0.720,
}


def result(
    score: float = 0.72, mode: str = "full", stored: bool = True, base: str = "cv-vit-b16-v4"
):
    return {
        "run_id": "r12-abc1234",
        "mode": mode,
        "code_revision": "a" * 40,
        "data": {"data/processed/ferplus/v2": "ab81.dir"},
        "base": {"version": base, "ferplus_macro_f1": 0.720},
        "candidate": {
            "version": "cv-vit-b16-r12-abc1234",
            "ferplus_macro_f1": score,
            "checkpoint_sha256": "f" * 64,
            "release_check_passed": score >= 0.609,
            "object": "models/cv/retrain/r12-abc1234/model.pth" if stored else None,
        },
    }


def test_a_good_full_run_passes() -> None:
    assert gate.problems(result(0.725), SERVING, GATE) == []


def test_a_model_below_the_threshold_is_blocked() -> None:
    found = gate.problems(result(0.25, stored=False), SERVING, GATE)
    assert any("below the threshold 0.609" in reason for reason in found)


def test_a_model_worse_than_the_served_one_is_blocked_even_above_the_threshold() -> None:
    found = gate.problems(result(0.70), SERVING, GATE)
    assert found == ["FER+ macro-F1 0.7000 is more than 0.01 below the served model's 0.7200"]


def test_small_noise_below_the_served_model_is_allowed() -> None:
    assert gate.problems(result(0.712), SERVING, GATE) == []


def test_smoke_runs_are_never_deployed() -> None:
    assert "smoke runs are never deployed" in gate.problems(
        result(0.9, mode="smoke"), SERVING, GATE
    )


def test_a_run_without_a_stored_checkpoint_is_blocked() -> None:
    assert "no checkpoint was stored for this run" in gate.problems(
        result(0.73, stored=False), SERVING, GATE
    )


def test_a_run_started_from_an_older_served_model_is_blocked() -> None:
    found = gate.problems(result(0.73, base="cv-vit-b16-v3"), SERVING, GATE)
    assert any("served model changed" in reason for reason in found)


def test_the_new_serving_record_points_at_the_stored_checkpoint() -> None:
    record = gate.serving_record(result(0.725))
    assert record["object"] == "models/cv/retrain/r12-abc1234/model.pth"
    assert record["sha256"] == "f" * 64
    assert record["replaces"] == "cv-vit-b16-v4"
    assert record["data"] == {"data/processed/ferplus/v2": "ab81.dir"}


def write(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_the_cli_promotes_and_writes_serving_json(tmp_path: Path, capsys) -> None:
    out = tmp_path / "new.json"
    code = gate.main(
        [
            "--params",
            str(PARAMS),
            "--result",
            str(write(tmp_path / "result.json", result(0.731))),
            "--serving",
            str(write(tmp_path / "serving.json", SERVING)),
            "--output",
            str(out),
        ]
    )
    assert code == 0
    assert json.loads(out.read_text())["version"] == "cv-vit-b16-r12-abc1234"
    assert "PROMOTE" in capsys.readouterr().out


def test_the_cli_blocks_and_writes_nothing(tmp_path: Path, capsys) -> None:
    out = tmp_path / "new.json"
    code = gate.main(
        [
            "--params",
            str(PARAMS),
            "--result",
            str(write(tmp_path / "result.json", result(0.21, mode="smoke", stored=False))),
            "--serving",
            str(write(tmp_path / "serving.json", SERVING)),
            "--output",
            str(out),
        ]
    )
    printed = capsys.readouterr().out
    assert code == 1
    assert not out.exists()
    assert "BLOCKED" in printed
    assert "cv-vit-b16-v4 stays in service." in printed


@pytest.mark.parametrize("score", [0.609, 0.6090001])
def test_the_threshold_itself_passes(score: float) -> None:
    serving = {**SERVING, "ferplus_macro_f1": None}
    assert gate.problems(result(score), serving, GATE) == []
