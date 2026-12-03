"""M5-13: the whole job on a fake bucket, with training and scoring replaced (no GPU, no data)."""

import json
import shutil
import sys
import types
from pathlib import Path

import pytest
from mirror_cv_retrain import job

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A fake /gcs mount with serving.json, a dvc dir with the real .dvc files, fake train/eval."""
    mount = tmp_path / "gcs"
    bucket = mount / "mirror-ac215-data"
    (bucket / "models/cv/v4").mkdir(parents=True)
    (bucket / "models/cv/v4/vit_b16_v4.pth").write_bytes(b"served model")
    (bucket / "models/cv/serving.json").write_text(
        json.dumps(
            {
                "version": "cv-vit-b16-v4",
                "object": "models/cv/v4/vit_b16_v4.pth",
                "ferplus_macro_f1": 0.72,
            }
        )
    )
    dvc_dir = tmp_path / "dvc"
    dvc_dir.mkdir()
    for dvc_file in REPO.glob("processed-*.dvc"):
        shutil.copy(dvc_file, dvc_dir)
    # As in the image: DVC's own config directory sits next to the .dvc files (Dec 3 crash).
    (dvc_dir / ".dvc").mkdir()
    (dvc_dir / ".dvc" / "config").write_text("[core]\n    remote = gcs\n")

    calls: dict = {}
    monkeypatch.setattr(job, "require_gpu", lambda: calls.setdefault("gpu", "NVIDIA L4"))
    monkeypatch.setattr(
        job.subprocess, "run", lambda cmd, **kw: calls.setdefault("pull", (cmd, kw))
    )

    def train_main(argv):
        calls["train"] = argv
        Path(argv[argv.index("--output") + 1]).write_bytes(b"candidate")
        return 0

    def check_main(argv, score: float):
        output = Path(argv[argv.index("--output") + 1])
        output.write_text(
            json.dumps(
                {
                    "identity": {"model_version": "cv-vit-b16-r5-abc"},
                    "metrics": {"macro_f1": score},
                    "release_check": {"checkpoint_sha256": "c" * 64, "passed": score >= 0.609},
                }
            )
        )
        calls["check"] = argv
        return 0 if score >= 0.609 else 1

    def install(score: float) -> None:
        train_pkg = types.ModuleType("mirror_cv_train")
        train_pkg.cli = types.SimpleNamespace(main=train_main)
        eval_pkg = types.ModuleType("mirror_cv_eval")
        eval_pkg.release_check = types.SimpleNamespace(main=lambda argv: check_main(argv, score))
        monkeypatch.setitem(sys.modules, "mirror_cv_train", train_pkg)
        monkeypatch.setitem(sys.modules, "mirror_cv_eval", eval_pkg)

    def run(mode: str, score: float) -> dict:
        install(score)
        return job.run(
            job.parser().parse_args(
                [
                    "--params",
                    str(HERE / "params.yaml"),
                    "--run-id",
                    "r5-abc",
                    "--code-revision",
                    SHA,
                    "--mode",
                    mode,
                    "--dvc-dir",
                    str(dvc_dir),
                    "--mount",
                    str(mount),
                    "--work",
                    str(tmp_path / "work"),
                ]
            )
        )

    return types.SimpleNamespace(run=run, calls=calls, bucket=bucket, dvc_dir=dvc_dir)


def test_a_passing_run_pulls_the_data_trains_from_the_served_model_and_stores_it(setup) -> None:
    result = setup.run("full", 0.731)
    command, options = setup.calls["pull"]
    assert command[:2] == ["dvc", "pull"]
    assert options["cwd"] == setup.dvc_dir
    train = setup.calls["train"]
    assert Path(train[train.index("--init-checkpoint") + 1]).read_bytes() == b"served model"
    check = setup.calls["check"]
    assert Path(check[check.index("--data-dir") + 1]).parts[-2:] == ("ferplus", "v2")
    run_dir = setup.bucket / "models/cv/retrain/r5-abc"
    assert (run_dir / "model.pth").read_bytes() == b"candidate"
    assert json.loads((run_dir / "result.json").read_text()) == result
    assert result["candidate"]["object"] == "models/cv/retrain/r5-abc/model.pth"
    assert set(result["data"]) == {"data/processed/affwild2/v1", "data/processed/ferplus/v2"}


def test_a_failing_run_keeps_its_report_but_not_its_model(setup) -> None:
    result = setup.run("smoke", 0.214)
    run_dir = setup.bucket / "models/cv/retrain/r5-abc"
    assert not (run_dir / "model.pth").exists()
    assert (run_dir / "report.json").exists()
    assert result["candidate"]["object"] is None
    assert "--no-pretrained" in setup.calls["train"]


def test_the_job_refuses_to_run_without_dvc_files(setup, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match=r"\.dvc files"):
        job.main(
            [
                "--params",
                str(HERE / "params.yaml"),
                "--run-id",
                "r5-abc",
                "--code-revision",
                SHA,
                "--dvc-dir",
                str(empty),
            ]
        )


def fake_torch(monkeypatch: pytest.MonkeyPatch, available: bool) -> None:
    torch = types.ModuleType("torch")
    torch.__version__ = "2.14.1+cu126"
    torch.version = types.SimpleNamespace(cuda="12.6")
    torch.cuda = types.SimpleNamespace(
        is_available=lambda: available, get_device_name=lambda i: "NVIDIA L4"
    )
    monkeypatch.setitem(sys.modules, "torch", torch)


def test_require_gpu_names_the_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_torch(monkeypatch, available=True)
    assert job.require_gpu() == "NVIDIA L4"


def test_require_gpu_stops_instead_of_training_on_the_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_torch(monkeypatch, available=False)
    with pytest.raises(SystemExit, match="No GPU visible"):
        job.require_gpu()


def test_no_gpu_stops_the_job_before_any_data_is_pulled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_torch(monkeypatch, available=False)
    pulled = []
    monkeypatch.setattr(job.subprocess, "run", lambda cmd, **kw: pulled.append(cmd))
    args = job.parser().parse_args(
        [
            "--params",
            str(HERE / "params.yaml"),
            "--run-id",
            "r5-abc",
            "--code-revision",
            SHA,
            "--dvc-dir",
            str(tmp_path),
            "--mount",
            str(tmp_path),
            "--work",
            str(tmp_path / "w"),
        ]
    )
    with pytest.raises(SystemExit, match="No GPU visible"):
        job.run(args)
    assert pulled == []


def test_image_asks_the_nvidia_runtime_for_the_gpu() -> None:
    dockerfile = (HERE / "Dockerfile").read_text(encoding="utf-8")
    assert "NVIDIA_VISIBLE_DEVICES=all" in dockerfile
    assert "NVIDIA_DRIVER_CAPABILITIES=compute,utility" in dockerfile
    assert "/usr/local/nvidia/lib64" in dockerfile  # where Vertex AI mounts the driver


def test_a_bad_dvc_file_stops_the_job_before_any_data_is_pulled(setup) -> None:
    (setup.dvc_dir / "processed-ferplus-v2.dvc").write_text("not: a dvc file\n")
    with pytest.raises(KeyError):
        setup.run("full", 0.731)
    assert "pull" not in setup.calls and "train" not in setup.calls
