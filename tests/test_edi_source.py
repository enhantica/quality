"""Which edi commit is measured, and what is reused from edi's own CI."""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import crysta_sync
import edi_measure
import edi_source

NOW = datetime(2026, 12, 24, 3, 15, tzinfo=timezone.utc)
PIN = "b" * 40


def run(number, sha, event="push", conclusion="success", hours=1):
    return {"databaseId": number, "headSha": sha, "event": event, "status": "completed" if conclusion else "in_progress",
            "conclusion": conclusion, "createdAt": (NOW - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")}


class Quiet(unittest.TestCase):
    def setUp(self):
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)


class Plan(Quiet):
    def choose(self, runs, measured=None, built=range(100)):
        return edi_source.dev_commit(runs, measured, NOW, holds=lambda run_id, name: run_id in built)

    def test_complete_run_goes_before_a_newer_push(self):
        runs = [run(9, "new"), run(8, "night", "workflow_dispatch", "failure", 20), run(7, "old")]
        self.assertEqual(self.choose(runs), "night")

    def test_cancelled_running_or_old_complete_runs_do_not(self):
        for other in (run(8, "night", "workflow_dispatch", "cancelled"), run(8, "night", "workflow_dispatch", ""),
                      run(8, "night", "workflow_dispatch", hours=40)):
            self.assertEqual(self.choose([run(9, "new"), other]), "new")

    def test_only_a_newer_commit_with_a_finished_build(self):
        runs = [run(9, "building"), run(8, "pull", "pull_request"), run(7, "built"), run(6, "done"), run(5, "older")]
        self.assertEqual(self.choose(runs, "done", built={8, 7, 6, 5}), "built")
        self.assertIsNone(self.choose(runs, "done", built={6, 5}))

    def plan(self, edi, own=(), waits=False, main="m" * 40, jobs=()):
        answers = {"edi-measurements.yml": list(own), "ci.yml": [run(9, "new")]}

        def answer(*command, cwd=None):
            return json.dumps(answers[command[command.index("--workflow") + 1]])
        with mock.patch.object(edi_source, "capture", answer), mock.patch.object(edi_source, "edi_waits", return_value=waits), \
                mock.patch.object(edi_source, "holds", return_value=True), \
                mock.patch.object(edi_source, "run_jobs", lambda repo, number: jobs), \
                mock.patch.object(edi_source, "dev_commit", lambda runs, measured, now: None if measured == "new" else "new"), \
                mock.patch.object(edi_source, "api", return_value={"sha": main}):
            return edi_source.plan(edi, "enhantica/quality", 50, NOW)

    def test_dev_once_a_day_then_main_only_when_it_is_new(self):
        done = {"coverage": {"total": 1}, "python": {"total": 1}}
        edi = {"samples": [{"sha": "m" * 40}], "releases": []}
        self.assertEqual(self.plan(edi), ("new", "dev"))
        edi["dev"] = [{"sha": "x", "date": NOW.isoformat(), "measurement_run": 4}]
        self.assertEqual(self.plan(edi), ("m" * 40, "main"))
        edi["samples"][0].update(done)
        self.assertEqual(self.plan(edi), ("", ""))
        edi["dev"][0]["date"] = (NOW - timedelta(days=1)).isoformat()
        self.assertEqual(self.plan(edi), ("new", "dev"))

    def test_one_attempt_a_day_for_each_branch(self):
        def job(*steps, conclusion="failure"):
            return {"name": "measure", "conclusion": conclusion, "steps": [{"name": name} for name in steps]}
        edi, main = {"samples": [], "releases": []}, ("m" * 40, "main")
        own = [run(50, "s", conclusion=""), run(49, "s", conclusion="failure")]
        for jobs, chosen in (([job("Measure edi dev")], main), ([job("Measure edi dev", conclusion="cancelled")], main),
                             ([job("Measure edi main", conclusion="success")], ("new", "dev")),
                             ([job("Measure edi dev"), job("Measure edi main")], ("", "")), ([job()], ("", "")), (None, ("", "")),
                             ([job(conclusion="skipped")], ("new", "dev")), ([{"name": "plan", "conclusion": "failure", "steps": []}], ("new", "dev"))):
            self.assertEqual(self.plan(edi, own=own, jobs=jobs), chosen, jobs)
        self.assertEqual(self.plan(edi, own=[run(49, "s", conclusion="failure", hours=20)], jobs=None), ("new", "dev"))

    def test_nothing_starts_while_edi_waits(self):
        edi = {"samples": [], "releases": []}
        self.assertEqual(self.plan(edi, waits=True), ("", ""))

    def test_edi_waits_only_for_linux_runners(self):
        def job(status, label, name="native"):
            return {"status": status, "labels": [label], "name": name}
        for jobs, waits, hours in (([job("queued", "macos-15"), job("in_progress", "ubuntu-24.04")], False, 1),
                                   ([job("queued", "ubuntu-24.04")], True, 1), ([job("queued", "ubuntu-24.04")], False, 400),
                                   ([job("queued", "ubuntu-22.04", "crysta / avx512 · Linux · 2/6")], False, 1), (None, True, 1)):
            runs = {"workflow_runs": [{"id": 1, "created_at": (NOW - timedelta(hours=hours)).isoformat()}]}
            with mock.patch.object(edi_source, "api", return_value=runs), mock.patch.object(edi_source, "run_jobs", return_value=jobs):
                self.assertEqual(edi_source.edi_waits(NOW), waits, jobs)


    def test_sdk_measurements_leave_edi_the_runners_too(self):
        for waits, started in ((True, 0), (False, 1)):
            with mock.patch.object(crysta_sync, "edi_waits", return_value=waits), mock.patch.object(crysta_sync, "capture") as start, \
                    mock.patch.object(crysta_sync, "workflow_runs", return_value=[]):
                crysta_sync.queue("enhantica/quality", [PIN], {PIN: {}})
            self.assertEqual(start.call_count, started)


class Reuse(Quiet):
    def reuse(self, artifacts, checksum=None, job="crysta-sdk / resolve"):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)

        def answer(*command, cwd=None):
            if command[2] == "list":
                return json.dumps([{"databaseId": number} for number in artifacts])
            if command[2] == "download":
                target = Path(command[command.index("--dir") + 1])
                target.mkdir(parents=True, exist_ok=True)
                name = f"crysta-sdk-{PIN}-linux-64.tar.gz"
                (target / name).write_bytes(b"sdk")
                (target / (name + ".sha256")).write_text(f"{checksum or hashlib.sha256(b'sdk').hexdigest()}  {name}\n")
                return ""
            raise subprocess.CalledProcessError(1, command)
        with mock.patch.object(edi_source, "capture", answer), \
                mock.patch.object(edi_source, "holds", lambda run_id, name: name in artifacts[run_id]), \
                mock.patch.object(edi_source, "run_jobs", return_value=[{"name": job, "conclusion": "success"}]):
            found = edi_source.reuse("a" * 40, PIN, root / "edi", root)
        return {key: value.replace(str(root), "") for key, value in found.items()}

    def test_builds_of_the_same_commit(self):
        sdk, native = edi_source.SDK_ARTIFACTS[0], edi_source.NATIVE_ARTIFACT
        self.assertEqual(self.reuse({9: [], 8: [sdk, native], 7: [sdk]}), {"EDI_QUALIFIED_SDK": "/edi-sdk-8", "EDI_NATIVE_RUN": "8"})
        self.assertEqual(self.reuse({8: [sdk]}), {"EDI_QUALIFIED_SDK": "/edi-sdk-8"})
        self.assertEqual(self.reuse({8: [native]}), {}, "a native build is of no use without its SDK")

    def test_older_names_still_count(self):
        self.assertEqual(self.reuse({8: ["crysta-sdk-linux-64"]}, job="crysta-sdk / crysta SDK · linux-64"),
                         {"EDI_QUALIFIED_SDK": "/edi-sdk-8"})

    def test_unproven_sdk_is_not_used(self):
        self.assertEqual(self.reuse({8: [edi_source.SDK_ARTIFACTS[0]]}, checksum="0" * 64), {})
        self.assertEqual(self.reuse({8: [edi_source.SDK_ARTIFACTS[0]]}, job="lint"), {})


class NativeBuild(Quiet):
    def runs(self, restored):
        """Run the Python tier with a stand-in that writes a report only with a build it can use."""
        with TemporaryDirectory() as temporary, mock.patch.dict(edi_measure.os.environ, {"EDI_NATIVE_RUN": "8"}):
            scratch, calls = Path(temporary), []

            def run_edi(_label, _command, filename, env):
                calls.append(env.get("EDI_NATIVE_PRODUCER_RUN_ID"))
                if restored or not calls[-1]:
                    (scratch / filename).write_text("TOTAL  10  2  80%\n")
                    (scratch / "pytest.xml").write_text('<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0"/></testsuites>')
                    return 0
                return 1
            report, status, counts = edi_measure.python_coverage(None, scratch, run_edi)
        self.assertEqual((report, status, counts["tests"]), ({"covered": 8, "total": 10}, 0, 3))
        return calls

    def test_build_of_edi_is_restored_and_made_only_if_it_cannot_be_used(self):
        self.assertEqual(self.runs(restored=True), ["8"])
        self.assertEqual(self.runs(restored=False), ["8", None])


if __name__ == "__main__":
    unittest.main()
