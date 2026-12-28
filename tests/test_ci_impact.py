import subprocess
import unittest
from unittest.mock import patch

from ci.impact import ALL, classify, select, verify


class ImpactTests(unittest.TestCase):
    def test_dependencies(self):
        for paths, expected in [
            (["README.zh-CN.md", "docs/SECURITY.md", "LICENSE"], set()),
            (["aicore/runtime.py", "tests/test_search.py"], {"container", "package", "windows"}),
            (["compose.yml"], {"container"}),
            (["examples/private_sdk.py"], {"package", "windows"}),
            (["tests/test_private_sdk.py"], {"package", "windows"}),
            (["ci/distributions.py"], {"package", "windows"}),
            (["tests/test_distributions.py"], {"package", "windows"}),
            (["clients/typescript/client.ts"], {"typescript"}),
            (["contracts/search/v2/cases.jsonl"], ALL),
            (["contracts/image/v1/tool.json"], ALL),
            (["aicore/images.py"], {"container", "package", "windows"}),
            (["contracts/profile/v1/profile.schema.json"], ALL),
            (["aicore/llm.py"], ALL),
            (["aicore/profiles.py"], {"container", "package", "windows"}),
            (["aicore/openapi.py"], ALL), (["aicore/search_evidence.py"], ALL),
            (["Package.swift", "clients/swift/SearchHarness/Runner.swift"], {"swift"}),
            (["clients/kotlin/AICoreClient.kt"], {"kotlin"}),
            (["clients/typescript/client.ts", "aicore/store.py"], {"typescript", "container", "package", "windows"}),
            ([".github/workflows/ci.yml"], ALL), (["ci/impact.py"], ALL),
            (["pyproject.toml"], {"container", "package", "windows"}),
            # MITNC migration #7 included Python package metadata and badge tests.
            (["LICENSE", "README.md", "README.zh-CN.md", "pyproject.toml",
              "tests/test_release_contract.py"], {"container", "package", "windows"}),
            (["unknown"], ALL), ([], ALL),
        ]:
            with self.subTest(paths=paths):
                self.assertEqual(classify(paths), expected)

    @patch("ci.impact.subprocess.check_output")
    def test_ranges_and_fallback(self, diff):
        for event in ("workflow_dispatch", "schedule"):
            self.assertEqual(select(event, "", "", ""), ALL)
        self.assertEqual(select("push", "a", "b", "chore(release): v2.0.0"), ALL)
        self.assertEqual(select("push", "0000", "b", ""), ALL)
        diff.assert_not_called()
        diff.return_value = b"docs/renamed\nfile.md\0" * 400 + b"clients/swift/old.swift\0"
        for event, span in (("push", "a..b"), ("pull_request", "a...b")):
            self.assertEqual(select(event, "a", "b", ""), {"swift"})
            self.assertIn(span, diff.call_args.args[0])
            self.assertIn("--no-renames", diff.call_args.args[0])
        diff.side_effect = subprocess.CalledProcessError(1, "git")
        self.assertEqual(select("push", "a", "b", ""), ALL)

    def test_gate(self):
        plan = {name: "false" for name in ALL}
        results = {name: "skipped" for name in ALL}
        verify(plan, results)
        plan["swift"] = "true"
        for status in ("failure", "cancelled", "skipped", None):
            with self.assertRaises(SystemExit):
                verify(plan, dict(results, swift=status))
        verify(plan, dict(results, swift="success"))
        with self.assertRaises(SystemExit):
            verify({}, results)

    @patch("ci.impact.subprocess.check_output", return_value=b"README.md\0")
    def test_release_requires_full_quality_even_for_docs(self, diff):
        from pathlib import Path

        jobs = select("push", "abc", "def", "chore(release): v2.0.0")
        self.assertEqual(jobs, {"container", "typescript", "swift", "kotlin", "package", "windows"})
        diff.assert_not_called()
        plan = {job: "true" for job in jobs}
        passed = {job: "success" for job in jobs}
        verify(plan, passed)
        for job in jobs:
            for status in ("failure", "cancelled", "skipped"):
                with self.subTest(job=job, status=status), self.assertRaises(SystemExit):
                    verify(plan, {**passed, job: status})

        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
        release = workflow.read_text().split("\n  release:\n", 1)[1]
        self.assertIn("needs: [gate, quality, typescript, swift, kotlin, container, package, windows]", release)
        condition = release.split("if: >-", 1)[1].split("permissions:", 1)[0]
        self.assertIn("github.event_name == 'push'", condition)
        self.assertIn("github.ref == 'refs/heads/main'", condition)
        self.assertNotRegex(condition, r"(always|cancelled|failure)\(")
