"""Checks of the direction report between the two newest releases."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import direction

OLD_PIN, NEW_PIN = "a" * 40, "b" * 40


def sample(over_complexity, over_length, covered, python, pin=None):
    parts = [{"name": "Engine", "lines": 900, "over_complexity": over_complexity, "over_length": over_length}]
    return {
        "static": {"components": parts},
        "python_static": {"components": [{"name": "Python package", "lines": 90, "over_complexity": 1, "over_length": 0}]},
        "coverage": {"covered": covered, "total": 1000}, "python": {"covered": python, "total": 1000}, "crysta_pin": pin,
    }


def release(tag, day, content):
    return {"id": tag, "tag": tag, "published_at": f"2026-01-{day:02}T00:00:00Z", "sample": content}


def snapshots(*releases):
    pins = {OLD_PIN: sample(7, 3, 800, 500), NEW_PIN: sample(7, 3, 800, 500)}
    return {"projects": {"edi": {"releases": list(releases)}, "crysta": {"pins": pins}}}


class DirectionTest(unittest.TestCase):
    def test_better_worse_and_unchanged(self):
        tags, rows = direction.direction(snapshots(
            release("v2", 2, sample(8, 6, 500, 904, NEW_PIN)), release("v1", 1, sample(9, 5, 500, 911, OLD_PIN)),
        ))
        self.assertEqual(tags, ("v1", "v2"))
        self.assertEqual(rows[4:], [
            ("edi", "Functions over complexity 10", "10", "9", "-1", "better"),
            ("edi", "Functions over 50 lines", "5", "6", "+1", "worse"),
            ("edi", "C++ line coverage", "50.0%", "50.0%", "0 pp", "unchanged"),
            ("edi", "Python coverage", "91.1%", "90.4%", "-0.7 pp", "worse"),
        ])

    def test_crysta_is_read_through_the_pins(self):
        data = snapshots(release("v1", 1, sample(9, 5, 500, 900, OLD_PIN)), release("v2", 2, sample(9, 5, 500, 900, NEW_PIN)))
        data["projects"]["crysta"]["pins"][NEW_PIN] = sample(4, 3, 850, 500)
        _, rows = direction.direction(data)
        self.assertEqual(rows[:3], [
            ("crysta", "Functions over complexity 10", "8", "5", "-3", "better"),
            ("crysta", "Functions over 50 lines", "3", "3", "0", "unchanged"),
            ("crysta", "C++ line coverage", "80.0%", "85.0%", "+5 pp", "better"),
        ])

    def test_older_snapshot_without_the_counts(self):
        old = sample(9, 5, 500, 900, OLD_PIN)
        old["static"]["components"] = [{"name": "Engine", "lines": 900}]
        _, rows = direction.direction(snapshots(release("v1", 1, old), release("v2", 2, sample(9, 5, 500, 900, NEW_PIN))))
        self.assertEqual(rows[4], ("edi", "Functions over complexity 10", "-", "10", "-", "no earlier value"))

    def test_unmeasured_release_is_skipped(self):
        unavailable = release("v3", 3, {"sha": "c" * 40, "unavailable": True})
        tags, _ = direction.direction(snapshots(
            release("v1", 1, sample(9, 5, 500, 900, OLD_PIN)), release("v2", 2, sample(9, 5, 500, 900, NEW_PIN)), unavailable,
        ))
        self.assertEqual(tags, ("v1", "v2"))

    def test_one_release_gives_no_rows(self):
        self.assertEqual(direction.direction(snapshots(release("v1", 1, sample(9, 5, 500, 900, OLD_PIN)))), (None, []))

    def test_unreadable_file_still_exits_with_zero(self):
        script = Path(direction.__file__)
        result = subprocess.run([sys.executable, str(script), "--data", str(script.parent / "missing.json")],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (0, "No direction report (FileNotFoundError)\n"))


if __name__ == "__main__":
    unittest.main()
