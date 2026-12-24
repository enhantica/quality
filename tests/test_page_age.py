"""A page that is no longer refreshed has to say so."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RefreshNote(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page_states_its_age(self):
        page = (ROOT / "src" / "card-layouts.html").read_text(encoding="utf-8")
        function = re.search(r"^function refreshNote\(.*?^}$", page, re.M | re.S)
        self.assertIsNotNone(function, "the page has no refresh note")
        # The second date is the snapshot that stayed on the page from 13 to 24 December.
        dates = json.dumps(["2026-12-23T07:25:00+00:00", "2026-12-13T00:05:33.652672+00:00", None])
        script = (f"{function[0]}\nconst now = new Date('2026-12-24T00:00:00Z');"
                  f"console.log(JSON.stringify({dates}.map(date => refreshNote(date, now))));")
        self.assertEqual(json.loads(subprocess.check_output(["node", "-e", script], text=True)), [
            {"text": "Refreshed 23 Dec 2026", "stale": False},
            {"text": "Not refreshed since 13 Dec 2026", "stale": True},
            {"text": "", "stale": False},
        ])


if __name__ == "__main__":
    unittest.main()
