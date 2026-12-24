"""One sample a day of edi's dev branch, with the numbers of the known failing tests."""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import collect
from test_collect import FAKE_TOOL, source_file

NOW = datetime.now(timezone.utc)
PIN = "b" * 40


def listed(*names, expires="2027-01-15"):
    return "".join(f'[[test]]\nnodeid = "tests/{name}"\nexpires = {expires}\n' for name in names)


class Dev(unittest.TestCase):
    def setUp(self):
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        started = mock.patch.object(collect, "LISTS_STARTED", (NOW - timedelta(days=60)).date())
        started.start()
        self.addCleanup(started.stop)
        self.root, self.tool = Path(temporary.name, "edi"), Path(temporary.name, "bca")
        self.root.mkdir()
        self.tool.write_text(FAKE_TOOL)
        self.tool.chmod(0o755)
        (self.tool.parent / "records.json").write_text(json.dumps([source_file("core/src/a.cpp", [(1, 1)])]))
        (self.tool.parent / "notes.txt").write_text("")
        self.git("init", "--quiet", "--initial-branch=dev")
        self.write("core/src/a.cpp", "int a();\n")
        self.write("pyproject.toml", "[tool.edi.coverage]\ncpp_lines_min = 70\n")
        self.write("pixi.toml", f'[activation.env]\nCRYSTA_COMMIT = "{PIN}"\n')
        self.write("tools/ci/known-reds.toml", listed("a", "b", "c"))
        self.old = self.commit(20)
        self.write("tools/ci/known-reds.toml", listed("a", "secret") + '[[check]]\ncheck = "audit"\nexpires = 2027-01-09\n')
        self.write("tools/ci/crysta-known-reds.toml", listed("private_name", expires="2027-01-19"))
        self.head = self.commit(1)

    def git(self, *command, **env):
        return subprocess.check_output(["git", *command], cwd=self.root, text=True, env=os.environ | env).strip()

    def write(self, name, text):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_text(text)

    def commit(self, days):
        date = (NOW - timedelta(days=days)).isoformat()
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "--quiet", "-m", "Work",
                 GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date)
        return self.git("rev-parse", "HEAD")

    def collect(self, previous=(), receipts=()):
        return collect.collect_dev(previous, receipts, self.root, str(self.tool), docs=False, from_github=False)

    def receipt(self, sha, run_id=7):
        return {"repo": "edi", "sha": sha, "sdk_sha": PIN, "run_id": run_id, "branch": "dev", "checks": {},
                "coverage": {"covered": 3, "total": 4}}

    def test_numbers_of_the_lists_and_the_change_of_a_week(self):
        rows = self.collect()
        self.assertEqual(rows[-1]["sha"], self.head)
        self.assertEqual(rows[-1]["known_failing"], {
            "edi": {"count": 3, "next_expiry": "2027-01-09", "came": 2, "went": 2},
            "crysta": {"count": 1, "next_expiry": "2027-01-19"},
        })
        self.assertEqual(rows[-1]["static"]["functions"], 1)
        # The first sample brings the two weeks before it.
        self.assertEqual(len(rows), 15)
        self.assertEqual((rows[0]["sha"], rows[0]["known_failing"]), (self.old, {"edi": {"count": 3, "next_expiry": "2027-01-15"}}))
        self.assertNotRegex(json.dumps(rows), "secret|private_name|tests/")

    def test_start_of_the_lists_is_no_wave_of_new_failures(self):
        self.git("reset", "--quiet", "--hard", self.old)
        start = [f"known{n}" for n in range(100)]
        for days, names in ((2, start), (1, [*start[1:], "broken"])):
            self.write("tools/ci/known-reds.toml", listed(*names))
            self.write("tools/ci/crysta-known-reds.toml", listed(*start))
            self.commit(days)
        with mock.patch.object(collect, "LISTS_STARTED", collect.day_of({"date": (NOW - timedelta(days=2)).isoformat()})):
            rows = self.collect()
        self.assertEqual([row["known_failing"]["edi"]["count"] for row in rows], [100, 100, 100], "the trend begins with the lists")
        expected = {"count": 100, "next_expiry": "2027-01-15"}
        self.assertEqual(rows[-1]["known_failing"], {"edi": expected | {"came": 1, "went": 1}, "crysta": expected | {"came": 0, "went": 0}})

    def test_unreadable_list_leaves_out_only_its_numbers(self):
        self.write("tools/ci/known-reds.toml", "[[test]\n")
        self.commit(0)
        sample = self.collect()[-1]
        self.assertNotIn("known_failing", sample)
        self.assertEqual(sample["static"]["functions"], 1)

    def test_measured_commit_is_the_sample_of_the_day(self):
        measured, later = self.head, None
        self.write("core/src/a.cpp", "int b();\n")
        later = self.commit(0)
        rows = self.collect()
        self.assertEqual(rows[-1]["sha"], later)
        again = self.collect(rows, [self.receipt(measured)])
        self.assertEqual((again[-1]["sha"], again[-1]["measurement_run"], again[-1]["coverage"]),
                         (measured, 7, {"covered": 3, "total": 4, "target": 70}))
        self.assertEqual(len(again), len(rows), "one sample a day")
        # The same receipt stays available for days and must not start a new sample.
        self.assertEqual(self.collect(again, [self.receipt(measured)]), again)

    def test_day_without_a_measurement(self):
        def choose(hours, receipts=()):
            samples = [{"date": (NOW - timedelta(hours=hours)).isoformat(), "measurement_run": 7}]
            return collect.next_dev_commit(samples, receipts, "head", NOW)
        self.assertEqual(choose(20), (None, None))
        self.assertEqual(choose(28), ("head", None))
        self.assertEqual(choose(20, [self.receipt("a" * 40, 8), self.receipt("c" * 40, 9)]), ("c" * 40, 9))
        self.assertEqual(choose(20, [self.receipt("a" * 40, 7), self.receipt("../x", 9), self.receipt("c" * 40, 9) | {"branch": "main"}]),
                         (None, None))

    def test_past_days_stay_small(self):
        full = self.collect()[-1]
        full["coverage"] = {"covered": 3, "total": 4, "files": [{"name": f"core/src/{n}.cpp", "covered": 0, "total": 9} for n in range(30)]}
        rows = [{**full, "date": (NOW - timedelta(days=days)).isoformat()} for days in range(120, 0, -1)]
        kept = self.collect(rows)
        self.assertEqual(len(kept), 90)
        self.assertEqual(kept[0]["coverage"], {"covered": 3, "total": 4})
        self.assertLess(max(len(json.dumps(row)) for row in kept[:-1]), 700)

    def test_branch_that_cannot_be_read_keeps_its_samples(self):
        rows = self.collect()
        self.git("branch", "-m", "dev", "other")
        self.assertEqual(self.collect(rows), rows)
        self.assertEqual(self.collect(), [])

    def test_any_fault_in_a_dev_sample_keeps_the_earlier_ones(self):
        rows = [{**self.collect()[-1], "date": (NOW - timedelta(days=2)).isoformat()}]
        for fault in (KeyError("x"), AttributeError(), subprocess.CalledProcessError(1, "git")):
            with mock.patch.object(collect, "collect_historical", side_effect=fault):
                self.assertEqual(self.collect(rows), rows)

    def test_analyzers_come_from_the_complete_run(self):
        def step(name, conclusion):
            return {"name": name, "conclusion": conclusion}
        jobs = {9: [step("Ruff lint", "success"), step("clang-tidy", "skipped")], 8: [step("clang-tidy", "failure")], 7: [step("Ruff", "failure")]}
        runs = [{"databaseId": number, "conclusion": "success", "event": event, "url": f"run/{number}"}
                for number, event in ((9, "push"), (8, "workflow_dispatch"), (7, "pull_request"))]
        with mock.patch.object(collect, "capture", return_value=json.dumps(runs)), \
                mock.patch.object(collect, "run_jobs", lambda repo, number: [{"steps": jobs[number]}]):
            self.assertEqual(collect.dev_results(self.head), ({"Ruff": "Passed", "Clang static analysis": "Failed"}, "run/8"))


class PinnedByDev(unittest.TestCase):
    def pins(self, previous, dev_pin, fetch=None):
        edi = {"samples": [{"date": "2026-12-24", "crysta_pin": "a"}], "releases": [],
               "dev": [{"date": "2026-12-23", "crysta_pin": "old"}, {"date": "2026-12-24", "crysta_pin": dev_pin}]}

        def measured(repo, sha, *rest, **options):
            return {"sha": sha, "static": {"mi": 1, "p90": 2, "components": []}}
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(collect, "fetch_commits", side_effect=fetch), \
                mock.patch.object(collect, "collect_historical", measured):
            return collect.collect_crysta_pins(edi, previous, None, "bca", False, False, [])

    def test_only_the_newest_pin_of_dev_is_kept_and_queued(self):
        previous = {"pins": {"a": {"sha": "a"}, "old": {"sha": "old", "static": {"mi": 9, "components": []}}}, "pending_measurements": ["old"]}
        crysta = self.pins(previous, "new")
        self.assertEqual(sorted(crysta["pins"]), ["a", "new"])
        self.assertEqual(crysta["pending_measurements"], ["a", "new"])
        self.assertEqual(crysta["dev"][0], {"sha": "old", "static": {"mi": 9}, "date": "2026-12-23"})
        self.assertEqual(crysta["dev"][1]["static"]["components"], [])
        # A day later the old pin is gone, and its row is carried over.
        self.assertEqual(self.pins(crysta, "new")["dev"][0], crysta["dev"][0])

    def test_pin_that_cannot_be_fetched_stops_nothing(self):
        for fault in (RuntimeError, KeyError):
            crysta = self.pins({"pins": {"a": {"sha": "a"}}}, "new", fetch=fault)
            self.assertEqual((sorted(crysta["pins"]), crysta["pending_measurements"]), (["a"], ["a"]))
            self.assertEqual(crysta["dev"][1], {"date": "2026-12-24"})


if __name__ == "__main__":
    unittest.main()
