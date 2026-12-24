"""The page compares a version with an earlier release that is another commit."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class EarlierRelease(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_same_commit_and_unmeasured_releases_are_skipped(self):
        page = (ROOT / "src" / "card-layouts.html").read_text(encoding="utf-8")
        function = re.search(r"^function earlierRelease\(.*?^}$", page, re.M | re.S)
        self.assertIsNotNone(function, "the page has no choice of the earlier release")
        # The picker lists dev and main first, then the releases from the newest to the oldest.
        branches = [{"tag": tag, "branch": True, "sample": {"sha": sha}} for tag, sha in (("dev", "f"), ("main", "e"))]
        entries = json.dumps([*branches, *({"tag": tag, "sample": sample} for tag, sample in (
            ("v4", {"sha": "d"}), ("v3", {"sha": "c", "unavailable": True}), ("v2", {"sha": "b"}), ("v1", {"sha": "a"})))])
        script = (f"{function[0]}\nconst entries = {entries};"
                  "const tag = (at, sha) => earlierRelease(entries, entries[at], {sha})?.tag ?? null;"
                  "console.log(JSON.stringify([tag(0, 'f'), tag(1, 'e'), tag(1, 'd'), tag(2, 'd'), tag(5, 'a'), tag(2)]));")
        self.assertEqual(json.loads(subprocess.check_output(["node", "-e", script], text=True)), ["v4", "v4", "v2", "v2", None, "v2"])


if __name__ == "__main__":
    unittest.main()
