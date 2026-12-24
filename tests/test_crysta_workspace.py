"""crysta's Python suite reads the edi checkout from the workspace of the job."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import crysta_measure


class Workspace(unittest.TestCase):
    def workspace(self, phase):
        with TemporaryDirectory() as temporary, contextlib.redirect_stdout(io.StringIO()):
            root = Path(temporary, "inputs", "crysta")
            here = {"RUNNER_TEMP": temporary, "GITHUB_WORKSPACE": "/quality"}
            with mock.patch.dict(os.environ, here), \
                    mock.patch.object(crysta_measure.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as run:
                crysta_measure.measure(phase, root)
            return run.call_args.kwargs["env"]["GITHUB_WORKSPACE"].replace(temporary, "")

    def test_only_the_python_suite_runs_in_the_edi_workspace(self):
        self.assertEqual(self.workspace("python"), "/inputs/edi")
        self.assertEqual(self.workspace("ruff"), "/quality")


if __name__ == "__main__":
    unittest.main()
