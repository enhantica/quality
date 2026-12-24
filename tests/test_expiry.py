"""The page says how long the known failing tests are still accepted."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Expiry(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_days_until_the_first_expiry(self):
        page = (ROOT / "src" / "card-layouts.html").read_text(encoding="utf-8")
        function = re.search(r"^function expiry\(.*?^}$", page, re.M | re.S)
        self.assertIsNotNone(function, "the page has no expiry")
        script = (f"{function[0]}\nconst now = new Date('2026-12-24T09:00:00Z');console.log(JSON.stringify("
                  "['2027-01-15', '2026-12-31', '2026-12-25', '2026-12-24', undefined].map(date => expiry(date, now))));")
        self.assertEqual(json.loads(subprocess.check_output(["node", "-e", script], text=True)), [
            {"text": "22 days", "tone": ""}, {"text": "7 days", "tone": "review"}, {"text": "1 day", "tone": "review"},
            {"text": "expired", "tone": "fail"}, {"text": "–", "tone": ""},
        ])


if __name__ == "__main__":
    unittest.main()
