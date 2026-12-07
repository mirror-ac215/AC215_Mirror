"""M5-13: the job's training command, its result record, and the Vertex AI job spec."""

import re
from pathlib import Path

import pytest
import yaml
from mirror_cv_retrain import data_versions, job, load_params, spec

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
PARAMS = load_params(HERE / "params.yaml")
SHA = "0123456789abcdef0123456789abcdef01234567"
IMAGE = f"us-central1-docker.pkg.dev/mirror-ac215/mirror/mirror-cv-retrain:{SHA}"


def test_a_full_run_fine_tunes_the_served_model() -> None:
    argv = job.train_arguments(
        "full",
        PARAMS,
        Path("recipe.yaml"),
        Path("data"),
        Path("/gcs/b/v4.pth"),
        Path("m.pth"),
        "r1-abc",
    )
    assert argv[argv.index("--init-checkpoint") + 1] == str(Path("/gcs/b/v4.pth"))
    assert argv[argv.index("--epochs") + 1] == "2"
    assert "--no-pretrained" not in argv
    assert "model.version=r1-abc" in argv


def test_a_smoke_run_trains_a_weak_model_from_random_weights() -> None:
    argv = job.train_arguments(
        "smoke",
        PARAMS,
        Path("recipe.yaml"),
        Path("data"),
        Path("/gcs/b/v4.pth"),
        Path("m.pth"),
        "r1-abc",
    )
    assert "--init-checkpoint" not in argv
    assert "--no-pretrained" in argv
    assert argv[argv.index("--max-batches") + 1] == "30"
    assert argv[argv.index("--epochs") + 1] == "1"


def test_an_unknown_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="mode"):
        job.train_arguments("quick", PARAMS, Path(), Path(), Path(), Path(), "r1-abc")


def test_the_result_records_data_versions_base_and_candidate() -> None:
    report = {
        "identity": {"model_version": "cv-vit-b16-r1-abc"},
        "metrics": {"macro_f1": 0.7231},
        "release_check": {"checkpoint_sha256": "e" * 64, "passed": True},
    }
    serving = {"version": "cv-vit-b16-v4", "ferplus_macro_f1": 0.72}
    result = job.make_result(
        "r1-abc",
        "full",
        SHA,
        {"data/x": "1.dir"},
        serving,
        report,
        "models/cv/retrain/r1-abc/model.pth",
    )
    assert result["base"] == {"version": "cv-vit-b16-v4", "ferplus_macro_f1": 0.72}
    assert result["candidate"]["ferplus_macro_f1"] == 0.7231
    assert result["candidate"]["object"].endswith("r1-abc/model.pth")
    assert result["data"] == {"data/x": "1.dir"}


def test_data_versions_come_from_the_committed_dvc_files() -> None:
    versions = data_versions(sorted(REPO.glob("processed-*.dvc")))
    assert set(versions) == {"data/processed/affwild2/v1", "data/processed/ferplus/v2"}
    assert all(value.endswith(".dir") for value in versions.values())


def test_the_job_refuses_a_bad_run_id() -> None:
    with pytest.raises(SystemExit, match="run-id"):
        job.main(
            ["--params", str(HERE / "params.yaml"), "--run-id", "Bad Id", "--code-revision", SHA]
        )


def test_the_job_spec_asks_for_one_l4_and_passes_the_run() -> None:
    built = spec.job_spec(PARAMS, IMAGE, "r7-0123456", SHA, "smoke")
    pool = built["workerPoolSpecs"][0]
    assert pool["machineSpec"] == {
        "machineType": "g2-standard-8",
        "acceleratorType": "NVIDIA_L4",
        "acceleratorCount": 1,
    }
    assert pool["containerSpec"]["args"] == [
        "--run-id",
        "r7-0123456",
        "--code-revision",
        SHA,
        "--mode",
        "smoke",
    ]
    assert built["serviceAccount"].startswith("mirror-cv-retrain@")


@pytest.mark.parametrize(
    ("image", "revision", "message"),
    [
        (IMAGE, "abc", "40-character"),
        (IMAGE.replace(SHA, "latest"), SHA, "same commit"),
    ],
)
def test_the_job_spec_refuses_an_untraceable_image(image: str, revision: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        spec.job_spec(PARAMS, image, "r7-0123456", revision, "full")


def test_the_spec_cli_writes_yaml(tmp_path: Path) -> None:
    out = tmp_path / "job.yaml"
    code = spec.main(
        [
            "--params",
            str(HERE / "params.yaml"),
            "--image-uri",
            IMAGE,
            "--run-id",
            "r7-0123456",
            "--code-revision",
            SHA,
            "--output",
            str(out),
        ]
    )
    assert code == 0
    assert yaml.safe_load(out.read_text())["workerPoolSpecs"][0]["replicaCount"] == 1


def test_the_gate_threshold_is_the_release_check_threshold() -> None:
    """D-005 lives in pipelines/cv-eval/release_check.py; the two must never drift apart."""
    source = (REPO / "pipelines/cv-eval/src/mirror_cv_eval/release_check.py").read_text()
    threshold = float(re.search(r"^THRESHOLD = ([0-9.]+)", source, re.MULTILINE).group(1))
    assert PARAMS["gate"]["min_ferplus_macro_f1"] == threshold


def test_the_recipe_is_v4s_run_c3() -> None:
    """recipe.yaml = params_m3-01.yaml with run C3's --set options (cv-train README)."""
    base = yaml.safe_load((REPO / "pipelines/cv-train/params_m3-01.yaml").read_text())
    recipe = yaml.safe_load((HERE / "recipe.yaml").read_text())
    base["data"]["sources"]["fer2013"].update(dir="ferplus/v2", soft_labels=True)
    base["scheduler"]["name"] = "cosine"
    base["training"]["ema_decay"] = 0.999
    for settings in (base, recipe):  # set per run
        settings["model"].pop("version")
        settings["training"].pop("epochs")
    assert recipe == base


def test_the_workflow_uses_the_params_project_region_and_bucket() -> None:
    workflow = yaml.safe_load((REPO / ".github/workflows/cv-retrain.yml").read_text())
    env = workflow["env"]
    assert env["PROJECT"] == PARAMS["vertex"]["project"]
    assert env["REGION"] == PARAMS["vertex"]["region"]
    assert env["BUCKET"] == PARAMS["bucket"]
    assert env["IMAGE"].endswith(":${{ github.sha }}")  # the image records its own commit


def test_the_workflow_promotes_only_after_the_gate_passes() -> None:
    steps = yaml.safe_load((REPO / ".github/workflows/cv-retrain.yml").read_text())["jobs"][
        "retrain"
    ]["steps"]
    names = [step["name"] for step in steps]
    gate_step = steps[names.index("Deployment gate")]
    promote = steps[names.index("Promote the model (gate passed)")]
    assert names.index("Deployment gate") < names.index("Promote the model (gate passed)")
    assert gate_step["continue-on-error"] is True
    assert promote["if"] == "steps.gate.outcome == 'success'"
    assert "serving-history" in promote["run"]  # the replaced record is kept for rollback


def test_a_run_is_stopped_by_vertex_after_the_time_limit() -> None:
    built = spec.job_spec(PARAMS, IMAGE, "r7-0123456", SHA, "full")
    assert built["scheduling"] == {"timeout": f"{PARAMS['vertex']['max_run_hours'] * 3600}s"}
    assert PARAMS["vertex"]["max_run_hours"] <= 4


def test_the_workflow_cancels_a_job_that_waits_too_long_for_a_gpu() -> None:
    steps = yaml.safe_load((REPO / ".github/workflows/cv-retrain.yml").read_text())["jobs"][
        "retrain"
    ]["steps"]
    train = next(step for step in steps if step["name"].startswith("Train and score"))
    assert "max_wait_minutes" in train["run"]
    assert 'gcloud ai custom-jobs cancel "$job"' in train["run"]
    assert PARAMS["vertex"]["max_wait_minutes"] <= 60


def test_a_spot_t4_can_stand_in_when_no_l4_is_free() -> None:
    built = spec.job_spec(PARAMS, IMAGE, "r7-0123456", SHA, "full", gpu="t4-spot")
    assert built["workerPoolSpecs"][0]["machineSpec"] == {
        "machineType": "n1-standard-8",
        "acceleratorType": "NVIDIA_TESLA_T4",
        "acceleratorCount": 1,
    }
    t4 = PARAMS["vertex"]["gpus"]["t4-spot"]
    # Spot capacity (the project's on-demand T4 training quota is 0), with a longer time limit.
    assert built["scheduling"] == {"timeout": f"{t4['max_run_hours'] * 3600}s", "strategy": "SPOT"}
    assert PARAMS["vertex"]["max_run_hours"] < t4["max_run_hours"] <= 4
    # Everything else is the default's: same service account, same image and arguments.
    assert built["serviceAccount"] == PARAMS["vertex"]["service_account"]


def test_the_default_gpu_is_an_on_demand_l4() -> None:
    built = spec.job_spec(PARAMS, IMAGE, "r7-0123456", SHA, "full")
    assert built["workerPoolSpecs"][0]["machineSpec"]["acceleratorType"] == "NVIDIA_L4"
    assert "strategy" not in built["scheduling"]


def test_an_unknown_gpu_is_refused() -> None:
    with pytest.raises(ValueError, match="gpu must be one of"):
        spec.job_spec(PARAMS, IMAGE, "r7-0123456", SHA, "full", gpu="a100")


def test_the_workflow_offers_every_gpu_choice_and_passes_it_to_the_spec() -> None:
    workflow = yaml.safe_load((REPO / ".github/workflows/cv-retrain.yml").read_text())
    on = workflow[True]  # PyYAML reads the key "on" as True
    choice = on["workflow_dispatch"]["inputs"]["gpu"]
    assert choice["default"] == spec.DEFAULT_GPU
    assert choice["options"] == [spec.DEFAULT_GPU, *PARAMS["vertex"]["gpus"]]
    steps = workflow["jobs"]["retrain"]["steps"]
    write = next(step for step in steps if step["name"] == "Write the Vertex AI job spec")
    assert '--gpu "$GPU"' in write["run"]
