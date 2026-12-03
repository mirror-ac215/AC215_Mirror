"""M5-10 scaling demo assets (no cluster needed).

Run with:
    python3 infra/tests/test_m5_10_scaling_assets.py
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "infra" / "k8s" / "scaling-demo.sh"


class M510ScalingAssetTests(unittest.TestCase):
    def test_demo_scales_stateless_services_up_and_back_down(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('scale deployment/cv-service --replicas="$UP_CV"', script)
        self.assertIn('scale deployment/frontend --replicas="$UP_FRONTEND"', script)
        self.assertIn("scale deployment/cv-service --replicas=1", script)
        self.assertIn("scale deployment/frontend --replicas=2", script)

    def test_demo_never_scales_the_stateful_gateway_or_the_gpu_service(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")
        for name in ("api-gateway", "llm-service", "statefulset/db"):
            self.assertNotIn(f"scale deployment/{name}", script)
            self.assertNotIn(f"scale {name}", script)

    def test_demo_runs_under_real_load_and_logs_everything(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("locust -f locustfile.py --headless", script)
        self.assertIn('exec > >(tee "$log")', script)
        self.assertIn("top pods", script)

    def test_demo_password_is_read_from_the_secrets_file_not_printed(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("grep '^MIRROR_DEMO_PASSWORD=' \"$RUNTIME_ENV\"", script)
        self.assertNotIn('echo "$MIRROR_DEMO_PASSWORD', script)
        self.assertNotIn("set -x", script)

    def test_local_outputs_stay_out_of_git_and_the_doc_explains_the_limits(self) -> None:
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8")
        doc = (REPO / "docs" / "scaling.md").read_text(encoding="utf-8")
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("infra/k8s/scaling-demo-*.log", ignored)
        self.assertIn("infra/k8s/scaling-load_*", ignored)
        self.assertIn("in the process", doc)
        self.assertIn("GPUS_ALL_REGIONS", doc)
        self.assertIn("Mostafa alone", doc)
        self.assertIn("stopped-state confirmation", doc)
        self.assertNotIn("pip install", script)


if __name__ == "__main__":
    unittest.main()
