"""One damaged report is left out, and everything else is still published."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect
import crysta_sync

EDI, PIN, OTHER = "a" * 40, "b" * 40, "c" * 40


class UnreadableReports(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def receipt(self, run_id, folder=None, **fields):
        path = self.root / str(folder or run_id) / "edi.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"repo": "edi", "sha": EDI, "run_id": run_id, **fields}))
        return path

    def test_damaged_receipts_are_left_out(self):
        paths = [self.receipt(7), self.receipt(8, folder=9), self.receipt("x"), self.root / "missing" / "edi.json"]
        paths[2].write_text("{")
        self.assertEqual([receipt["run_id"] for receipt in collect.read_receipts(paths, by_run=True)], [7])

    def test_invalid_receipt_leaves_the_sample_as_it_was(self):
        sample = {"sha": EDI, "crysta_pin": PIN, "coverage": {"covered": 1, "total": 2}}
        before = json.dumps(sample)
        good = {"repo": "edi", "sha": EDI, "sdk_sha": PIN, "run_id": 7, "checks": {}, "coverage": {"covered": 3, "total": 4}}
        for damage in ({"sdk_sha": OTHER}, {"coverage": {"covered": 5, "total": 4}}, {"coverage": []}, {"checks": []},
                       {"coverage": {"covered": 3, "total": 4, "files": []}}):
            collect.merge_receipt(collect.merge_edi_measurements, sample, good | damage)
            self.assertEqual(json.dumps(sample), before)
        collect.merge_receipt(collect.merge_edi_measurements, sample, good)
        self.assertEqual(sample["coverage"], {"covered": 3, "total": 4})

    def test_server_error_for_one_run_keeps_the_other_receipts(self):
        # Run 9 cannot be read. The older run 8 of the same commit and run 7 of another one can.
        runs = [{"databaseId": run_id, "displayTitle": f"crysta SDK {pin}", "conclusion": "success"}
                for run_id, pin in ((9, PIN), (8, PIN), (7, OTHER))]

        def answer(*command, cwd=None):
            if command[1] == "api":
                run_id = int(command[2].split("/")[-2])
                if run_id == 9:
                    raise subprocess.CalledProcessError(1, command)
                pin = PIN if run_id == 8 else OTHER
                return json.dumps({"artifacts": [{"name": f"crysta-measurements-{pin}", "expired": False}]})
            target = Path(command[command.index("--dir") + 1])
            target.mkdir()
            (target / "crysta.json").write_text(json.dumps({"sha": target.name, "run_id": int(command[3])}))
            return ""
        with mock.patch.object(crysta_sync, "workflow_runs", return_value=runs), \
                mock.patch.object(crysta_sync, "capture", answer):
            crysta_sync.download("quality", {PIN: {}, OTHER: {}}, self.root)
        self.assertEqual({path.parent.name: json.loads(path.read_text())["run_id"] for path in self.root.glob("*/crysta.json")},
                         {PIN: 8, OTHER: 7})

    def test_server_error_for_a_coverage_run_leaves_only_its_link(self):
        def answer(*command, cwd=None):
            if command[1] == "run":
                return '[{"databaseId": 7, "conclusion": "success", "url": "https://example.org/7"}]'
            raise subprocess.CalledProcessError(1, command)
        with mock.patch.object(collect, "capture", answer):
            self.assertEqual(collect.coverage_results("edi", EDI), {"coverage_url": "https://example.org/7"})

    def test_stored_release_that_cannot_be_fetched_stays(self):
        old = {"sha": EDI, "static": {"components": [{"name": "Core & headers", "lines": 1}]}}
        before = json.dumps(old)
        with mock.patch.object(collect, "fetch_commits", side_effect=RuntimeError):
            collect.add_component_counts("edi", [old], "bca")
        self.assertEqual(json.dumps(old), before)


if __name__ == "__main__":
    unittest.main()
