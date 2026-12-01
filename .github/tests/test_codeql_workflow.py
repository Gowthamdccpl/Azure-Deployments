"""Static regression checks for CodeQL analysis and the file deployment gate."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPLOY_WORKFLOW = ROOT / ".github/workflows/opcenter-file-deployment.yml"
CODEQL_WORKFLOW = ROOT / ".github/workflows/codeql.yml"
CODEQL_CONFIG = ROOT / ".github/codeql/codeql-config.yml"
INFRA_WORKFLOW = ROOT / ".github/workflows/deploy-helm-charts.yml"


class CodeQLWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.deploy_workflow = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        cls.codeql_workflow = CODEQL_WORKFLOW.read_text(encoding="utf-8")
        cls.infra_workflow = INFRA_WORKFLOW.read_text(encoding="utf-8")

    def test_deployment_pipeline_scans_and_gates_deployment(self):
        self.assertIn("github/codeql-action/init@v4", self.deploy_workflow)
        self.assertIn("github/codeql-action/analyze@v4", self.deploy_workflow)
        self.assertIn("security-events: write", self.deploy_workflow)
        self.assertIn("needs: codeql-analysis", self.deploy_workflow)
        self.assertIn(
            "if: needs.codeql-analysis.result == 'success'", self.deploy_workflow
        )
        self.assertNotIn("sonar", self.deploy_workflow.lower())

    def test_codeql_scans_supported_repo_languages(self):
        languages = "languages: csharp, javascript-typescript, python"
        self.assertIn(languages, self.deploy_workflow)
        self.assertIn(languages, self.codeql_workflow)
        self.assertIn("build-mode: none", self.codeql_workflow)
        self.assertIn("config-file: ./.github/codeql/codeql-config.yml", self.codeql_workflow)
        self.assertTrue(CODEQL_CONFIG.is_file())

    def test_standalone_codeql_workflow_scans_pull_requests_and_weekly(self):
        self.assertIn("  push:", self.codeql_workflow)
        self.assertIn("  pull_request:", self.codeql_workflow)
        self.assertIn("  schedule:", self.codeql_workflow)
        self.assertIn("  workflow_dispatch:", self.codeql_workflow)

    def test_opcenter_file_pushes_do_not_trigger_infrastructure_deployment(self):
        self.assertRegex(
            self.deploy_workflow,
            r"(?ms)^on:\s*\n\s+push:\s*\n\s+branches:\s*\n\s+- master\s*\n\s+paths:\s*\n\s+- opcenter-files/\*\*",
        )
        self.assertRegex(
            self.infra_workflow,
            r"(?ms)^  push:\s*\n\s+branches: \[master\]\s*\n\s+paths-ignore:\s*\n\s+- opcenter-files/\*\*",
        )


if __name__ == "__main__":
    unittest.main()
