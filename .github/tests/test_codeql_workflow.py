"""Static checks for CodeQL coverage and the gated deployment workflow."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPLOY_WORKFLOW = ROOT / ".github/workflows/opcenter-file-deployment.yml"
CODEQL_WORKFLOW = ROOT / ".github/workflows/codeql.yml"


class CodeQLWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.deploy_workflow = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        cls.codeql_workflow = CODEQL_WORKFLOW.read_text(encoding="utf-8")

    def test_codeql_scans_application_languages_and_uploads_alerts(self):
        for language in ("csharp", "javascript-typescript", "python"):
            self.assertIn(language, self.deploy_workflow)
        self.assertIn("github/codeql-action/init@v4", self.deploy_workflow)
        self.assertIn("github/codeql-action/analyze@v4", self.deploy_workflow)
        self.assertIn("security-events: write", self.deploy_workflow)

    def test_deployment_waits_for_successful_codeql_scan(self):
        self.assertNotIn("sonar", self.deploy_workflow.lower())
        self.assertIn("needs: codeql-analysis", self.deploy_workflow)
        self.assertIn("if: needs.codeql-analysis.result == 'success'", self.deploy_workflow)

    def test_standalone_codeql_runs_on_pull_requests_and_weekly(self):
        self.assertIn("  pull_request:", self.codeql_workflow)
        self.assertIn("  schedule:", self.codeql_workflow)


if __name__ == "__main__":
    unittest.main()