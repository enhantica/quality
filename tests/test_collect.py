"""Checks of the collector that need no network, no BCA and no remote."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect

SCOPE = {"src/core": "Engine", "src/cli": "Native CLI"}
# Stands in for BCA: it copies the records and notes the test left beside it.
FAKE_TOOL = f"""#!{sys.executable}
from pathlib import Path
import sys
here = Path(__file__).parent
Path(sys.argv[sys.argv.index("--output") + 1]).write_text((here / "records.json").read_text())
sys.stderr.write((here / "notes.txt").read_text())
"""


def space(kind, name, complexity=0, lines=0, functions=0, spaces=()):
    """One BCA record with only the fields the collector reads."""
    return {
        "kind": kind, "name": name, "start_line": 1, "spaces": list(spaces),
        "metrics": {
            "loc": {"ploc": lines, "lloc": lines, "dloc": 1},
            "nom": {"functions": functions},
            "halstead": {"volume": 10.0},
            "mi": {"visual_studio": 50.0},
            "cyclomatic": {"value": complexity},
            "cognitive": {"value": complexity},
            "nargs": {"value": 1},
            "nexits": {"sum": 1},
        },
    }


def source_file(name, functions):
    """A file whose functions are given as (cyclomatic complexity, physical lines)."""
    children = [space("function", f"f{index}", complexity, lines, 1)
                for index, (complexity, lines) in enumerate(functions)]
    return space("unit", name, lines=sum(lines for _, lines in functions), functions=len(functions), spaces=children)


class SummarizeTest(unittest.TestCase):
    def setUp(self):
        self.summary = collect.summarize([
            source_file("src/core/a.cpp", [(1, 5), (10, 50), (11, 51), (30, 8)]),
            source_file("src/core/b.cpp", [(2, 60)]),
            source_file("src/cli/main.cpp", [(3, 4)]),
        ], SCOPE, include_locations=False)

    def test_numbers_per_component(self):
        self.assertEqual(self.summary["components"], [
            {"name": "Engine", "lines": 174, "files": 2, "functions": 5, "over_complexity": 2, "over_length": 2, "p90": 30},
            {"name": "Native CLI", "lines": 4, "files": 1, "functions": 1, "over_complexity": 0, "over_length": 0, "p90": 3},
        ])

    def test_totals(self):
        self.assertEqual(self.summary["files"], 3)
        self.assertEqual(self.summary["functions"], 6)
        self.assertEqual(self.summary["logical"], 178)
        self.assertEqual(self.summary["documentation_lines"], 3)
        self.assertEqual(self.summary["mi"], 50.0)
        self.assertEqual((self.summary["p90"], self.summary["p90_length"]), (30, 60))
        self.assertEqual([row["score"] for row in self.summary["hotspots"]], [30, 11, 10, 3, 2, 1])

    def test_private_names_stay_out(self):
        self.assertNotIn("a.cpp", json.dumps(self.summary))
        self.assertEqual(self.summary["hotspots"][0]["name"], "Function in Engine")

    def test_component_without_functions(self):
        summary = collect.summarize([source_file("src/cli/empty.cpp", [])], SCOPE, include_locations=False)
        self.assertEqual(summary["components"], [
            {"name": "Native CLI", "lines": 0, "files": 1, "functions": 0, "over_complexity": 0, "over_length": 0, "p90": None},
        ])


class CollectTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "edi"
        self.tool = Path(temporary.name) / "bca"
        self.tool.write_text(FAKE_TOOL)
        self.tool.chmod(0o755)
        sources = {
            "core/src/a.cpp": "int a() { return 1; }\n",
            "core/src/table.cpp": "int table[] = {1, 2};\n",
            "lib/edi/a.py": '"""Module."""\n',
            "pyproject.toml": "[tool.edi.coverage]\ncpp_lines_min = 70\n",
        }
        for name, text in sources.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)
        for command in (["init", "--quiet"], ["add", "."],
                        ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "--quiet", "-m", "Sources"]):
            subprocess.run(["git", *command], cwd=self.root, check=True)
        records = [source_file("core/src/a.cpp", [(1, 1)]), source_file("lib/edi/a.py", [])]
        (self.tool.parent / "records.json").write_text(json.dumps(records))

    def collect(self, notes):
        (self.tool.parent / "notes.txt").write_text(notes)
        return collect.collect("edi", self.root, str(self.tool), docs=False, from_github=False)

    def test_generated_file_is_accepted(self):
        sample = self.collect("note: skipped (generated): core/src/table.cpp\n")
        self.assertEqual(sample["generated_files"], 1)
        self.assertEqual(sample["static"]["files"], 1)
        self.assertEqual(sample["static"]["components"][0]["functions"], 1)
        self.assertEqual(sample["python_static"]["components"][0]["name"], "Python package")

    def test_stored_release_gets_the_counts(self):
        (self.tool.parent / "notes.txt").write_text("note: skipped (generated): core/src/table.cpp\n")
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()
        old = {"sha": sha, "date": "2026-12-01", "static": {"components": [{"name": "Core & headers", "lines": 1}]}}
        unavailable = {"sha": "b" * 40, "unavailable": True}
        with mock.patch.object(collect, "fetch_commits", wraps=collect.fetch_commits) as fetch:
            for _ in range(2):
                collect.add_component_counts("edi", [old, unavailable], str(self.tool), self.root)
        self.assertEqual(old["static"]["components"][0]["functions"], 1)
        self.assertEqual(old["python_static"]["components"][0]["name"], "Python package")
        self.assertEqual(old["date"], "2026-12-01")
        self.assertEqual(unavailable, {"sha": "b" * 40, "unavailable": True})
        self.assertEqual(fetch.call_count, 1, "a release is measured again only once")

    def test_release_that_could_not_be_measured_is_tried_again(self):
        (self.tool.parent / "notes.txt").write_text("note: skipped (generated): core/src/table.cpp\n")
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()
        failed = {"sha": sha, "unavailable": True, "crysta_pin": None}
        stored = {"id": 1, "tag": "v1", "sha": sha, "published_at": "2026-12-12", "sample": failed}
        fetch = collect.fetch_commits
        with mock.patch.object(collect, "fetch_commits", lambda repo, shas, root: fetch(repo, shas, root, self.root)):
            release, = collect.collect_releases([], [stored], {sha: failed}, str(self.tool), False, False)
        self.assertNotIn("unavailable", release["sample"])
        self.assertEqual(release["sample"]["static"]["files"], 1)

    def test_report_of_edi_itself_keeps_the_least_covered_files_by_their_path(self):
        (self.tool.parent / "notes.txt").write_text("note: skipped (generated): core/src/table.cpp\n")
        # Forty files, of which edi's own coverage run lists every one without the folder they share.
        for n in range(40):
            (self.root / f"core/src/f{n:02}.cpp").write_text("int f();\n")
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "--quiet", "-m", "More"],
                       cwd=self.root, check=True)
        names = ["core/src/a.cpp", *(f"core/src/f{n:02}.cpp" for n in range(40))]
        records = [*(source_file(name, []) for name in names), source_file("lib/edi/a.py", [])]
        (self.tool.parent / "records.json").write_text(json.dumps(records))
        files = [{"name": f"f{n:02}.cpp", "covered": n, "total": 50} for n in range(40)]
        report = {"coverage": {"covered": 780, "total": 2000, "files": files}}
        with mock.patch.object(collect, "test_results", return_value=({}, None)), \
                mock.patch.object(collect, "coverage_results", return_value=report):
            sample = collect.collect("edi", self.root, str(self.tool), docs=False, from_github=True)
        self.assertEqual([file["name"] for file in sample["coverage"]["files"]], [f"core/src/f{n:02}.cpp" for n in range(30)])

    def test_other_missing_file_is_refused(self):
        with self.assertRaisesRegex(ValueError, "did not report 1 tracked"):
            self.collect("")


if __name__ == "__main__":
    unittest.main()
