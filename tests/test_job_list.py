"""One unreadable job list must not stop the whole dashboard."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import collect


class UnreadableJobs(unittest.TestCase):
    def test_server_error_leaves_the_checks_without_a_report(self):
        def answer(*command, cwd=None):
            if command[1] == "run":
                return '[{"databaseId": 7, "conclusion": "success", "url": "https://example.org/7"}]'
            raise subprocess.CalledProcessError(1, command)
        with mock.patch.object(collect, "capture", answer):
            self.assertEqual(collect.test_results("edi", "a" * 40), ({}, None))

    def test_earlier_checks_of_the_commit_are_kept(self):
        sample = {"checks": {}, "ci_url": None}
        collect.exact_evidence(sample, {"checks": {"Ruff": "Passed"}, "ci_url": "https://example.org/6"})
        self.assertEqual(sample["checks"], {"Ruff": "Passed"})
        self.assertEqual(sample["ci_url"], "https://example.org/6")


if __name__ == "__main__":
    unittest.main()
