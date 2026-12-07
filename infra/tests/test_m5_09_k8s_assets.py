"""M5-09 repository assets for a Mostafa-operated GKE deployment.

Run with:
    python3 infra/tests/test_m5_09_k8s_assets.py
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
K8S = REPO / "infra" / "k8s"


class M509KubernetesAssetTests(unittest.TestCase):
    """Protect the local repository handoff, without contacting GKE."""

    def test_kustomization_declares_the_namespace_and_all_runtime_services(self) -> None:
        content = (K8S / "kustomization.yaml").read_text(encoding="utf-8")
        self.assertIn("namespace: mirror", content)
        for resource in (
            "namespace.yaml",
            "db.yaml",
            "api-gateway.yaml",
            "cv-service.yaml",
            "llm-service.yaml",
            "frontend.yaml",
            "ingress.yaml",
        ):
            self.assertIn(f"- {resource}", content)

    def test_gateway_is_single_replica_and_strips_api_prefix_before_upstream(self) -> None:
        gateway = (K8S / "api-gateway.yaml").read_text(encoding="utf-8")
        self.assertIn("replicas: 1", gateway)
        self.assertIn("handle_path /api/*", gateway)
        self.assertIn("reverse_proxy 127.0.0.1:8000", gateway)
        self.assertIn("route {", gateway)
        metrics = gateway.index("@metrics path /api/metrics*")
        proxy = gateway.index("handle_path /api/*")
        self.assertLess(metrics, proxy)
        self.assertIn("respond @metrics 404", gateway)
        self.assertIn("path: /api/health", gateway)
        self.assertIn("port: 8080", gateway)

    def test_database_is_stateful_and_persists_postgres_data(self) -> None:
        db = (K8S / "db.yaml").read_text(encoding="utf-8")
        self.assertIn("kind: StatefulSet", db)
        self.assertIn("volumeClaimTemplates:", db)
        self.assertIn("mountPath: /var/lib/postgresql/data", db)
        self.assertIn("- name: PGDATA", db)
        self.assertIn("value: /var/lib/postgresql/data/pgdata", db)

    def test_generated_operator_bundle_is_ignored_and_assets_are_ci_gated(self) -> None:
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8")
        workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("infra/k8s/mirror-gke-rendered.yaml", ignored)
        self.assertIn("python3 infra/tests/test_m5_09_k8s_assets.py", workflow)

    def test_gke_managed_certificate_is_rendered_for_the_ingress(self) -> None:
        ingress = (K8S / "ingress.yaml").read_text(encoding="utf-8")
        certificate = (K8S / "managed-certificate.yaml").read_text(encoding="utf-8")
        kustomization = (K8S / "kustomization.yaml").read_text(encoding="utf-8")
        self.assertIn("networking.gke.io/managed-certificates: mirror-managed", ingress)
        self.assertNotIn("secretName: mirror-tls", ingress)
        self.assertIn("kind: ManagedCertificate", certificate)
        self.assertIn("${MIRROR_DOMAIN}", certificate)
        self.assertIn("- managed-certificate.yaml", kustomization)

    def test_operator_handoff_names_all_runtime_secrets_and_proxy_boundary(self) -> None:
        handoff = (K8S / "README.md").read_text(encoding="utf-8")
        for key in (
            "POSTGRES_PASSWORD",
            "MIRROR_DEMO_PASSWORD",
            "DATABASE_URL",
            "JWT_SIGNING_KEY",
            "TRUSTED_PROXY_IPS",
        ):
            self.assertIn(key, handoff)
        self.assertIn("127.0.0.1/32", handoff)
        self.assertIn("ManagedCertificate", handoff)

    def test_model_services_have_long_startup_probes_and_cv_identity_handoff(self) -> None:
        cv = (K8S / "cv-service.yaml").read_text(encoding="utf-8")
        llm = (K8S / "llm-service.yaml").read_text(encoding="utf-8")
        for content in (cv, llm):
            self.assertIn("startupProbe:", content)
            self.assertIn("failureThreshold: 120", content)
        self.assertIn("serviceAccountName: mirror-cv-service", cv)
        self.assertIn("MODEL_BUCKET", cv)
        self.assertIn("MODEL_OBJECT", cv)
        self.assertIn("MODEL_VERSION", cv)
        self.assertIn("iam.gke.io/gcp-service-account", cv)

    def test_render_script_supplies_image_and_nonsecret_runtime_coordinates(self) -> None:
        script = (K8S / "render.sh").read_text(encoding="utf-8")
        self.assertIn("MIRROR_IMAGE_REGISTRY", script)
        self.assertIn("MIRROR_IMAGE_REPOSITORY", script)
        self.assertIn("MIRROR_IMAGE_TAG", script)
        self.assertIn("MIRROR_DOMAIN", script)
        self.assertIn("MIRROR_CV_GSA", script)
        self.assertIn("kustomize build", script)

    def test_llm_deployment_is_the_only_gpu_scheduled_workload(self) -> None:
        llm = (K8S / "llm-service.yaml").read_text(encoding="utf-8")
        self.assertIn("nvidia.com/gpu", llm)
        self.assertIn("cloud.google.com/gke-accelerator", llm)
        for name in ("api-gateway.yaml", "cv-service.yaml", "frontend.yaml"):
            self.assertNotIn("nvidia.com/gpu", (K8S / name).read_text(encoding="utf-8"))

    def test_llm_finds_the_gke_gpu_driver_and_never_waits_on_its_own_gpu(self) -> None:
        llm = (K8S / "llm-service.yaml").read_text(encoding="utf-8")
        self.assertIn("strategy: { type: Recreate }", llm)
        self.assertIn("name: LD_LIBRARY_PATH, value: /usr/local/nvidia/lib64", llm)
        self.assertIn('name: VLLM_USE_FLASHINFER_SAMPLER, value: "0"', llm)

    def test_images_are_immutable_and_never_embed_registry_credentials(self) -> None:
        for name in ("api-gateway.yaml", "cv-service.yaml", "llm-service.yaml", "frontend.yaml"):
            content = (K8S / name).read_text(encoding="utf-8")
            self.assertIn("${MIRROR_IMAGE_TAG}", content)
            self.assertNotIn("password:", content.lower())
            self.assertNotIn("service-account.json", content.lower())

    def test_operator_handoff_forbids_paid_cloud_execution_by_owen(self) -> None:
        handoff = (K8S / "README.md").read_text(encoding="utf-8")
        self.assertIn("Mostafa", handoff)
        self.assertIn("must not", handoff.lower())
        self.assertIn("stopped-state confirmation", handoff)

    def test_gpu_type_and_static_ip_are_rendered_inputs(self) -> None:
        llm = (K8S / "llm-service.yaml").read_text(encoding="utf-8")
        ingress = (K8S / "ingress.yaml").read_text(encoding="utf-8")
        script = (K8S / "render.sh").read_text(encoding="utf-8")
        self.assertIn("cloud.google.com/gke-accelerator: ${MIRROR_GPU_ACCELERATOR}", llm)
        self.assertIn(
            "kubernetes.io/ingress.global-static-ip-name: ${MIRROR_STATIC_IP_NAME}", ingress
        )
        self.assertIn("MIRROR_GPU_ACCELERATOR", script)
        self.assertIn("MIRROR_STATIC_IP_NAME", script)
        self.assertIn("nvidia-(tesla-t4|l4)", script)

    def test_bring_up_never_prints_or_commits_runtime_secrets(self) -> None:
        up = (K8S / "gke-up.sh").read_text(encoding="utf-8")
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8")
        example = (K8S / "runtime.env.example").read_text(encoding="utf-8")
        self.assertIn("infra/k8s/runtime.env", ignored)
        self.assertIn("--from-env-file", up)
        self.assertIn("--dry-run=client -o yaml | kubectl apply -f - >/dev/null", up)
        self.assertNotIn("get secret", up)
        for key in (
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "MIRROR_DEMO_PASSWORD",
            "DATABASE_URL",
            "JWT_SIGNING_KEY",
            "TRUSTED_PROXY_IPS",
        ):
            self.assertIn(f"{key}=", example)
        self.assertIn('TRUSTED_PROXY_IPS=["127.0.0.1/32"]', example)

    def test_bring_up_serves_the_model_the_retraining_gate_promoted(self) -> None:
        up = (K8S / "gke-up.sh").read_text(encoding="utf-8")
        self.assertIn("models/cv/serving.json", (K8S / "deploy.sh").read_text(encoding="utf-8"))
        self.assertIn("workloadIdentityUser", up)
        self.assertIn("mirror/mirror-cv-service", up)
        self.assertIn("roles/storage.objectViewer", up)

    def test_shutdown_stops_every_node_and_keeps_the_public_ip(self) -> None:
        down = (K8S / "gke-down.sh").read_text(encoding="utf-8")
        self.assertIn("--node-pool gpu --num-nodes 0", down)
        self.assertIn("--node-pool default-pool --num-nodes 0", down)
        self.assertIn("clusters delete", down)
        self.assertNotIn("addresses delete", down)
        self.assertIn("Stopped-state check", down)

    def test_every_merge_deploys_but_never_starts_paid_infrastructure(self) -> None:
        workflow = (REPO / ".github" / "workflows" / "deploy-gke.yml").read_text(encoding="utf-8")
        deploy = (K8S / "deploy.sh").read_text(encoding="utf-8")
        # MS5: deploy on merge to main (after the images exist), plus a promoted model, plus by hand.
        self.assertIn("workflow_run:", workflow)
        self.assertIn('"Publish immutable Artifact Registry images"', workflow)
        self.assertIn('"CV retraining (M5-13)"', workflow)
        self.assertIn("branches: [main]", workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn("github.event.workflow_run.event == 'push'", workflow)
        self.assertIn("github.event.workflow_run.head_sha", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("environment: gke-production", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("bash infra/k8s/deploy.sh", workflow)
        # It never creates or resumes anything: no cluster or no nodes means nothing to deploy.
        for creates in ("clusters create", "node-pools create", "clusters resize", "--num-nodes"):
            self.assertNotIn(creates, workflow)
            self.assertNotIn(creates, deploy)
        self.assertIn("nothing to deploy", deploy)
        self.assertIn("rollout undo", deploy)
        self.assertIn("models/cv/serving.json", deploy)

    def test_bring_up_and_continuous_deployment_share_one_deploy_script(self) -> None:
        up = (K8S / "gke-up.sh").read_text(encoding="utf-8")
        self.assertIn('"$here/deploy.sh"', up)
        self.assertNotIn('kubectl apply -f "$here/mirror-gke-rendered.yaml"', up)

    def test_bring_up_uses_pulumi_and_keeps_gcloud_as_the_fallback(self) -> None:
        up = (K8S / "gke-up.sh").read_text(encoding="utf-8")
        program = (REPO / "infra" / "pulumi" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("INFRA=${INFRA:-pulumi}", up)
        self.assertIn('pulumi -C "$pulumi_dir" up --yes', up)
        self.assertIn('PULUMI_BACKEND_URL="gs://$BUCKET/pulumi"', up)
        self.assertIn("gcloud container clusters create", up)  # the INFRA=gcloud path
        self.assertIn("rerun with INFRA=gcloud", up)
        # The static IP outlives the cluster: gcloud makes it, Pulumi never owns it.
        self.assertIn("gcloud compute addresses create", up)
        self.assertNotIn("GlobalAddress", program)
        self.assertIn("deletion_protection=False", program)
        self.assertIn('CV_KSA = "mirror-cv-service"', program)

    def test_shutdown_destroys_the_pulumi_stack_then_any_gcloud_cluster(self) -> None:
        down = (K8S / "gke-down.sh").read_text(encoding="utf-8")
        destroy = down.index("destroy --yes")
        delete = down.index("clusters delete")
        self.assertLess(destroy, delete)
        self.assertNotIn("pulumi stack rm", down)  # keep the stack history


if __name__ == "__main__":
    unittest.main()
