"""Static regression checks for the mandatory Sonar deployment gate."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/opcenter-file-deployment.yml"
INFRA_WORKFLOW = ROOT / ".github/workflows/deploy-helm-charts.yml"
PROPERTIES = ROOT / "sonar-project.properties"


class SonarDeploymentGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_master_push_is_scoped_to_opcenter_files(self):
        self.assertRegex(self.workflow, r"(?ms)^on:\s*\n\s+push:\s*\n\s+branches:\s*\n\s+- master\s*\n\s+paths:\s*\n\s+- opcenter-files/\*\*")

    def test_quality_gate_waits_and_deployment_requires_success(self):
        self.assertIn("-Dsonar.qualitygate.wait=true", self.workflow)
        self.assertIn("-Dsonar.qualitygate.timeout=600", self.workflow)
        self.assertRegex(self.workflow, r"(?ms)^  deploy-changed-files:\s*\n\s+name:.*?\n\s+needs: sonar-analysis\s*\n\s+if: needs\.sonar-analysis\.result == 'success'")

    def test_scan_failure_paths_cannot_reach_cloud_deployment(self):
        self.assertLess(self.workflow.index("  sonar-analysis:"), self.workflow.index("  deploy-changed-files:"))
        scan_job = self.workflow.split("  deploy-changed-files:", 1)[0]
        self.assertIn("SONAR_TOKEN", scan_job)
        self.assertIn("SonarSource/sonarqube-scan-action@", scan_job)
        self.assertNotIn("configure-aws-credentials", scan_job)
        self.assertNotIn("AZURE_STORAGE_ACCOUNT_KEY", scan_job)

    def test_analysis_scope_excludes_other_repository_sources(self):
        props = PROPERTIES.read_text(encoding="utf-8")
        self.assertIn("sonar.sources=opcenter-files", props)
        self.assertIn("sonar.inclusions=opcenter-files/**/*", props)
        self.assertNotIn("sonar.coverage", props)

    def test_existing_infrastructure_workflow_is_not_modified(self):
        diff = __import__("subprocess").run(
            ["git", "diff", "--", str(INFRA_WORKFLOW.relative_to(ROOT))],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
        self.assertEqual(diff, "")


if __name__ == "__main__":
    unittest.main()
