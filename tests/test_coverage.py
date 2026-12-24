"""Checks of coverage by file: the llvm-cov table, and the receipts of both products."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect
import crysta_measure

EDI, PIN = "a" * 40, "b" * 40
FILES = [
    {"name": "src/core/a.cpp", "covered": 90, "total": 100},
    {"name": "src/core/b.cpp", "covered": 10, "total": 40},
    {"name": "src/core/with space.hpp", "covered": 5, "total": 10},
    {"name": "src/cli/main.cpp", "covered": 40, "total": 50},
]
# b.cpp is below 50 %. The header sits exactly on 50 % and main.cpp exactly on 80 %.
DISTRIBUTION = [{"files": 1, "lines": 40}, {"files": 1, "lines": 10}, {"files": 2, "lines": 150}]


def row(name, lines, missed):
    # parse_coverage reads field 7 as the lines and field 8 as the missed lines.
    return f"{name}   4   1  75.00%   2   0 100.00%   {lines}   {missed}  50.00%   0   0       -"


def table(files):
    return "\n".join([
        "Filename   Regions   Missed Regions   Cover   Functions   Missed Functions   Executed"
        "   Lines   Missed Lines   Cover   Branches   Missed Branches   Cover",
        "-" * 80,
        *(row(file["name"], file["total"], file["total"] - file["covered"]) for file in files),
        "",
        "Files which contain no functions:",
        row("src/core/empty.hpp", 0, 0),
        "-" * 80,
        row("TOTAL", 200, 55),
    ]) + "\n"


class ParseCoverageTest(unittest.TestCase):
    def parse(self, repo, files=FILES):
        with TemporaryDirectory() as temporary:
            Path(temporary, "coverage-report.txt").write_text(table(files))
            return collect.parse_coverage(repo, Path(temporary))

    def test_edi_keeps_every_file_row(self):
        self.assertEqual(self.parse("edi"), {"coverage": {"covered": 145, "total": 200, "files": FILES}})

    def test_crysta_keeps_only_the_distribution(self):
        report = self.parse("crysta")
        self.assertEqual(report, {"coverage": {"covered": 145, "total": 200, "distribution": DISTRIBUTION}})
        self.assertNotIn("src/", json.dumps(report))

    def test_rows_that_do_not_add_up_are_left_out(self):
        for repo in ("edi", "crysta"):
            self.assertEqual(self.parse(repo, FILES[1:]), {"coverage": {"covered": 145, "total": 200}})


class RepositoryNamesTest(unittest.TestCase):
    TRACKED = {"core/src/json.cpp", "core/src/json.hpp", "core/src/io/json.cpp", "core/include/edi/json.hpp",
               "core/src/names.cpp"}

    def names(self, *shown):
        files = [{"name": name, "covered": 1, "total": 2} for name in shown]
        return [file["name"] for file in collect.repository_names(files, self.TRACKED)]

    def test_shared_folder_is_put_back(self):
        # llvm-cov lists core/src/json.cpp as "json.cpp" when every listed file is in core/src.
        self.assertEqual(self.names("json.cpp", "names.cpp"), ["core/src/json.cpp", "core/src/names.cpp"])
        self.assertEqual(self.names("src/json.cpp", "include/edi/json.hpp"),
                         ["core/src/json.cpp", "core/include/edi/json.hpp"])

    def test_full_and_unknown_names_stay(self):
        self.assertEqual(self.names("core/src/json.cpp"), ["core/src/json.cpp"])
        self.assertEqual(self.names("json.cpp", "gone.cpp"), ["json.cpp", "gone.cpp"])
        self.assertEqual(self.names("son.cpp"), ["son.cpp"])
        self.assertEqual(self.names(), [])


class EdiReceiptTest(unittest.TestCase):
    def merge(self, files):
        sample = {"sha": EDI, "crysta_pin": PIN}
        collect.merge_edi_measurements(sample, {
            "repo": "edi", "sha": EDI, "sdk_sha": PIN, "run_id": 7, "checks": {},
            "coverage": {"covered": 145, "total": 200, "files": files},
        })
        return sample

    def test_good_receipt_is_stored_with_the_least_covered_files_first(self):
        by_uncovered = [FILES[1], FILES[3], FILES[0], FILES[2]]
        self.assertEqual(self.merge(FILES)["coverage"], {"covered": 145, "total": 200, "files": by_uncovered})

    def test_only_the_files_with_the_most_uncovered_lines_are_kept(self):
        many = [{"name": f"src/core/f{n:02}.cpp", "covered": n, "total": 50} for n in range(40)]
        covered = sum(file["covered"] for file in many)
        sample = {"sha": EDI, "crysta_pin": PIN}
        collect.merge_edi_measurements(sample, {
            "repo": "edi", "sha": EDI, "sdk_sha": PIN, "run_id": 7, "checks": {},
            "coverage": {"covered": covered, "total": 2000, "files": many},
        })
        self.assertEqual(sample["coverage"]["files"], many[:collect.KEPT_COVERAGE_FILES])

    def test_files_that_do_not_add_up_are_refused(self):
        with self.assertRaisesRegex(ValueError, "coverage by file"):
            self.merge(FILES[1:])

    def test_file_with_more_covered_than_total_is_refused(self):
        impossible = [{"name": "src/core/a.cpp", "covered": 101, "total": 100}, {"name": "src/core/b.cpp", "covered": 44, "total": 100}]
        with self.assertRaisesRegex(ValueError, "coverage by file"):
            self.merge(impossible)

    def test_file_without_a_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, "coverage by file"):
            self.merge([{**FILES[0], "name": 7}, *FILES[1:]])


class CrystaReceiptTest(unittest.TestCase):
    def merge(self, distribution):
        sample = {"sha": PIN}
        collect.merge_crysta_measurements(sample, {
            "repo": "crysta", "sha": PIN, "run_id": 7, "checks": {},
            "coverage": {"covered": 145, "total": 200, "distribution": distribution},
        })
        return sample

    def test_good_receipt_is_stored(self):
        self.assertEqual(self.merge(DISTRIBUTION)["coverage"], {"covered": 145, "total": 200, "distribution": DISTRIBUTION})

    def test_anything_beside_the_counts_is_dropped(self):
        named = [{**band, "name": "src/core/b.cpp"} for band in DISTRIBUTION]
        self.assertEqual(self.merge(named)["coverage"]["distribution"], DISTRIBUTION)

    def test_lines_that_do_not_add_up_are_refused(self):
        with self.assertRaisesRegex(ValueError, "distribution"):
            self.merge([DISTRIBUTION[0], DISTRIBUTION[1], {"files": 2, "lines": 151}])

    def test_other_than_three_bands_is_refused(self):
        with self.assertRaisesRegex(ValueError, "distribution"):
            self.merge([{"files": 2, "lines": 50}, {"files": 2, "lines": 150}])

    def test_assembled_receipt_carries_the_distribution(self):
        with TemporaryDirectory() as temporary, contextlib.chdir(temporary), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "7"}):
            part = {"covered": 145, "total": 200, "distribution": DISTRIBUTION, "files": FILES}
            Path("coverage.json").write_text(json.dumps(part))
            crysta_measure.assemble(Path("."), PIN)
            receipt = json.loads(Path("measurement", "crysta.json").read_text())
        self.assertEqual(receipt["coverage"], {"covered": 145, "total": 200, "distribution": DISTRIBUTION})


if __name__ == "__main__":
    unittest.main()
