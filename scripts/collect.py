#!/usr/bin/env python3
"""Collect commit-specific, publishable code metrics for crysta and edi."""
import argparse
import ast
import base64
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

SCOPES = {
    "crysta": {
        "include/crysta": "Public headers",
        "src/core": "Engine",
        "src/bindings": "Bindings",
        "src/cli": "Native CLI",
        "lib/crysta": "Python bootstrap",
    },
    "edi": {
        "core/include": "Core & headers",
        "core/src": "Core & headers",
        "lib/src": "Bindings",
        "cli": "Native CLI",
        "app/src": "Desktop app",
        "assistant/native": "Assistant native",
        "lib/edi": "Python package",
        "lib/easydiffraction": "Python import alias",
    },
}
HEADERS = {"crysta": "include/crysta", "edi": "core/include/edi"}
CXX_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
CHECKS = {
    "Clang static analysis": re.compile(r"^clang-tidy\b", re.I),
    "Ruff": re.compile(r"^ruff\b", re.I),
    "Sanitizer tests": re.compile(r"addresssanitizer|threadsanitizer|asan|ubsan|sanitized", re.I),
    "Docs build": re.compile(r"docs.build|mkdocs", re.I),
}
DECIDED = {"Passed", "Failed"}
# Per-function references from the README. A function above one of them is counted for its component.
COMPLEXITY_REFERENCE = 10
LENGTH_REFERENCE = 50
# Line coverage of a file falls in one of three bands: below 50 %, 50 % to below 80 %, 80 % and above.
COVERAGE_BANDS = (50, 80)
# A receipt lists every file. A snapshot keeps only the files with the most uncovered lines,
# because each main sample is stored and both pages embed the whole history.
KEPT_COVERAGE_FILES = 30
# edi's lists of the tests whose failure its CI knows and accepts until a date. Only their numbers are kept.
KNOWN_FAILING = {"edi": "tools/ci/known-reds.toml", "crysta": "tools/ci/crysta-known-reds.toml"}
# The lists were started on 21 and 22 December 2026 with tests that no run had judged before. These tests did not
# break then, so the trend begins on the second day and only what comes after it counts as new.
LISTS_STARTED = date(2026, 12, 22)
EDI_SOURCE = "https://github.com/enhantica/edi.git"
STOCKHOLM = ZoneInfo("Europe/Stockholm")
# What reading a damaged report can raise. One such report is left out, and everything else is still published.
UNREADABLE = (AttributeError, KeyError, OSError, TypeError, ValueError)


def capture(*command, cwd=None):
    return subprocess.check_output(command, cwd=cwd, text=True)


def run_analyzer(tool, *arguments, cwd, input_text=None):
    # The dashboard workflow is public. Analyzer diagnostics can quote private source.
    # Callers may read the notes but must never print them.
    result = subprocess.run([tool, *arguments], cwd=cwd, input=input_text, text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise RuntimeError(f"{Path(tool).name} failed with exit code {result.returncode}")
    return result.stderr


def walk(space):
    yield space
    for child in space["spaces"]:
        yield from walk(child)


def nearest_rank_p90(values):
    return sorted(values)[math.ceil(0.9 * len(values)) - 1] if values else None


def summarize(records, scope, include_locations):
    components = {}
    hotspots = []
    file_scores = []
    function_count = logical_lines = documentation_lines = 0
    distributions = {
        "p90": [],
        "p90_cognitive": [],
        "p90_length": [],
        "p90_arguments": [],
        "p90_exits": [],
    }
    for file in records:
        name = file["name"]
        component = next(label for path, label in scope.items() if name.startswith(path + "/"))
        metrics = file["metrics"]
        physical = metrics["loc"]["ploc"]
        part = components.setdefault(component, {
            "name": component, "lines": 0, "files": 0, "functions": 0, "over_complexity": 0, "over_length": 0, "p90": [],
        })
        part["lines"] += physical
        part["files"] += 1
        part["functions"] += metrics["nom"]["functions"]
        logical_lines += metrics["loc"]["lloc"]
        documentation_lines += metrics["loc"]["dloc"]
        function_count += metrics["nom"]["functions"]
        if physical and metrics["halstead"]["volume"]:
            file_scores.append(metrics["mi"]["visual_studio"])
        for child in walk(file):
            if child["kind"] != "function" or child["metrics"]["nom"]["functions"] < 1:
                continue
            function = child["metrics"]
            complexity = function["cyclomatic"]["value"]
            distributions["p90"].append(complexity)
            distributions["p90_cognitive"].append(function["cognitive"]["value"])
            distributions["p90_length"].append(function["loc"]["ploc"])
            distributions["p90_arguments"].append(function["nargs"]["value"])
            # BCA's exit sum includes nested callable spaces. Those have their own rows.
            nested_exits = sum(space["metrics"]["nexits"]["sum"] for space in child["spaces"])
            distributions["p90_exits"].append(function["nexits"]["sum"] - nested_exits)
            part["p90"].append(complexity)
            part["over_complexity"] += complexity > COMPLEXITY_REFERENCE
            part["over_length"] += function["loc"]["ploc"] > LENGTH_REFERENCE
            row = {"score": complexity, "component": component}
            if include_locations:
                row.update(name=child["name"], path=name, line=child["start_line"])
            else:
                row["name"] = "Function in " + component
            hotspots.append(row)
    hotspots.sort(key=lambda row: (-row["score"], row.get("path", ""), row.get("line", 0)))
    return {
        "mi": statistics.median(file_scores) if file_scores else None,
        **{name: nearest_rank_p90(values) for name, values in distributions.items()},
        "files": len(records),
        "functions": function_count,
        "logical": logical_lines,
        "documentation_lines": documentation_lines,
        "components": [{**part, "p90": nearest_rank_p90(part["p90"])}
                       for part in sorted(components.values(), key=lambda part: -part["lines"])],
        "hotspots": hotspots[:6],
    }


def doxygen_counts(root, path):
    with TemporaryDirectory() as temporary:
        output = Path(temporary)
        config = f'''
INPUT = "{root / path}"
OUTPUT_DIRECTORY = "{output}"
FILE_PATTERNS = *.hpp *.h *.hxx *.hh
RECURSIVE = YES
EXTRACT_ALL = YES
EXTRACT_PRIVATE = NO
GENERATE_HTML = NO
GENERATE_LATEX = NO
GENERATE_XML = YES
QUIET = YES
'''
        run_analyzer("doxygen", "-", cwd=root, input_text=config)
        index = ET.parse(output / "xml" / "index.xml")
        symbols = {}
        for element in index.findall("compound"):
            xml = ET.parse(output / "xml" / (element.attrib["refid"] + ".xml"))
            for node in xml.findall(".//compounddef") + xml.findall(".//memberdef"):
                kind = node.get("kind")
                name = node.findtext("qualifiedname") or node.findtext("compoundname") or node.findtext("name")
                if node.get("prot", "public") != "public" or kind not in {
                    "class", "struct", "concept", "function", "typedef", "enum", "variable",
                } or not name or "detail" in name.split("::"):
                    continue
                location = node.find("location")
                if location is None:
                    continue
                file = (root / location.get("file", "")).resolve()
                if not file.is_relative_to(root / path):
                    continue
                key = (kind, name, node.findtext("argsstring"))
                descriptions = [n for n in (node.find("briefdescription"), node.find("detaileddescription")) if n is not None]
                documented = any("".join(n.itertext()).strip() for n in descriptions)
                symbols[key] = symbols.get(key, False) or documented
    if not symbols:
        raise ValueError(f"No eligible public-header symbols extracted from {path}")
    return {"covered": sum(symbols.values()), "total": len(symbols)}


def python_docs(root, files):
    symbols = []
    for file in files:
        try:
            tree = ast.parse((root / file).read_text(encoding="utf-8"))
        except SyntaxError:
            raise ValueError("Could not parse a Python source file for docstring metrics") from None
        symbols.append(tree)
        for node in tree.body:
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                symbols.append(node)
                if isinstance(node, ast.ClassDef):
                    symbols.extend(child for child in node.body
                                   if isinstance(child, (ast.AsyncFunctionDef, ast.FunctionDef))
                                   and not child.name.startswith("_"))
    return {"covered": sum(bool(ast.get_docstring(node)) for node in symbols), "total": len(symbols)}


def workflow_run(repo, sha, workflow, event):
    try:
        rows = json.loads(capture("gh", "run", "list", "--repo", f"enhantica/{repo}", "--branch", "main",
                                  "--workflow", workflow, "--commit", sha, "--event", event,
                                  "--status", "completed", "--limit", "1", "--json", "databaseId,conclusion,url"))
    except subprocess.CalledProcessError:
        print(f"{repo}: the runs of {workflow} at {sha[:12]} could not be read")
        return None
    return rows[0] if rows else None


def run_jobs(repo, run_id):
    try:
        pages = json.loads(capture("gh", "api", "--paginate", "--slurp",
                                   f"repos/enhantica/{repo}/actions/runs/{run_id}/jobs?per_page=100"))
    except subprocess.CalledProcessError:
        # GitHub can answer with a server error for the same run for days. The checks of one
        # commit then have no report, and everything else is still published.
        print(f"{repo}: the job list of run {run_id} could not be read")
        return None
    return [job for page in pages for job in page["jobs"]]


def check_results(run, jobs):
    steps = [step for job in jobs for step in job["steps"]]
    result = {}
    for label, pattern in CHECKS.items():
        conclusions = {step["conclusion"] for step in steps if pattern.search(step["name"])}
        useful = conclusions - {"skipped", None}
        if "failure" in useful:
            result[label] = "Failed"
        elif useful == {"success"}:
            # Ruff is platform-independent. The other matrix leg may skip it by design.
            result[label] = "Passed" if label == "Ruff" or "skipped" not in conclusions else "Partial"
        elif useful == {"cancelled"} or (not useful and run["conclusion"] == "cancelled"):
            result[label] = "Cancelled"
        elif useful:
            result[label] = "Partial"
        elif conclusions:
            result[label] = "Skipped"
    return result


def test_results(repo, sha):
    run = workflow_run(repo, sha, "ci.yml", "push")
    jobs = run_jobs(repo, run["databaseId"]) if run else None
    return ({}, None) if jobs is None else (check_results(run, jobs), run["url"])


def dev_results(sha):
    """The checks of a dev commit. The push run leaves out the analyzers, which run in the nightly and other full runs."""
    try:
        runs = json.loads(capture("gh", "run", "list", "--repo", "enhantica/edi", "--branch", "dev", "--workflow", "ci.yml",
                                  "--commit", sha, "--status", "completed", "--limit", "10",
                                  "--json", "databaseId,conclusion,event,url"))
    except subprocess.CalledProcessError:
        print(f"edi: the dev runs at {sha[:12]} could not be read")
        return {}, None
    result, url = {}, None
    for run in runs:
        jobs = run_jobs("edi", run["databaseId"]) if run["event"] in {"push", "workflow_dispatch"} else None
        for label, value in check_results(run, jobs or []).items():
            if label not in result or (value in DECIDED and result[label] not in DECIDED):
                result[label] = value
                if url is None or label == "Clang static analysis":
                    url = run["url"]
    return result, url


def coverage_rows(table, columns):
    # A file row has the columns of the TOTAL row. Splitting from the right keeps a name with spaces whole.
    # A file without executable lines has no coverage to show and is left out.
    rows = []
    for row in table:
        fields = row.rsplit(None, columns - 1)
        if (len(fields) == columns and fields[0] != "TOTAL" and all(fields[n].isdigit() for n in (1, 2, 4, 5, 7, 8))
                and int(fields[7])):
            rows.append({"name": fields[0], "covered": int(fields[7]) - int(fields[8]), "total": int(fields[7])})
    return rows


def coverage_distribution(files):
    bands = [{"files": 0, "lines": 0} for _ in range(len(COVERAGE_BANDS) + 1)]
    for file in files:
        band = bands[sum(100 * file["covered"] >= bound * file["total"] for bound in COVERAGE_BANDS)]
        band["files"] += 1
        band["lines"] += file["total"]
    return bands


def repository_names(files, tracked):
    # llvm-cov leaves out the folder that all listed files share. Put it back, so a row names a file of the repository.
    if not files:
        return files
    first = files[0]["name"]
    for path in sorted(tracked, key=len):
        folder = path.removesuffix(first)
        if folder + first == path and (not folder or folder.endswith("/")) and all(
                folder + file["name"] in tracked for file in files):
            return [{**file, "name": folder + file["name"]} for file in files]
    return files


def parse_coverage(repo, directory):
    results = {}
    for report in directory.rglob("coverage-report.txt"):
        table = report.read_text().splitlines()
        for row in table:
            fields = row.split()
            if len(fields) >= 10 and fields[0] == "TOTAL" and fields[7].isdigit() and fields[8].isdigit():
                total, missed = int(fields[7]), int(fields[8])
                results["coverage"] = {"covered": total-missed, "total": total}
                files = coverage_rows(table, len(fields))
                # The totals stand on their own. File rows that do not add up to them are left out.
                if (sum(file["covered"] for file in files), sum(file["total"] for file in files)) == (total-missed, total):
                    # crysta is private: its file names stop here and only the spread over three bands goes on.
                    detail = {"distribution": coverage_distribution(files)} if repo == "crysta" else {"files": files}
                    results["coverage"].update(detail)
    if repo == "crysta":
        for report in directory.rglob("python-surface-coverage.json"):
            data = json.loads(report.read_text())
            results["python"] = {"covered": data["narrow"]["exercised"], "total": data["denominator"]["total"]}
    else:
        for report in directory.rglob("py-coverage-report.txt"):
            matches = re.findall(r"^\s*TOTAL\s+(\d+)\s+(\d+)\s+[\d.]+%", report.read_text(), re.M)
            if matches:
                total, missed = map(int, matches[-1])
                results["python"] = {"covered": total-missed, "total": total}
    return results


def successful_tests(report):
    if not report.is_file():
        return False
    suites = ET.parse(report).findall(".//testsuite")
    return bool(suites) and sum(int(s.get("tests", 0)) - int(s.get("skipped", 0)) for s in suites) > 0 and all(
        int(s.get("failures", 0)) == int(s.get("errors", 0)) == 0 for s in suites
    )


def coverage_targets(repo, manifest, reports):
    config = tomllib.loads(manifest)["tool"]
    thresholds = config.get(repo, {}).get("coverage", {})
    sources = {
        "coverage": (f"tool.{repo}.coverage", "cpp_lines_min", thresholds),
        "python": (
            ("tool.crysta.coverage", "python_surface_min", thresholds) if repo == "crysta"
            else ("tool.coverage.report", "fail_under", config.get("coverage", {}).get("report", {}))
        ),
    }
    settings = {}
    for metric, (table, key, values) in sources.items():
        target = values.get(key)
        if type(target) not in (int, float):
            continue
        settings[metric] = {"target": target}
        if metric in reports:
            reports[metric]["target"] = target
        section = ""
        lines = []
        for number, raw in enumerate(manifest.splitlines(), 1):
            line = raw.partition("#")[0].strip()
            if line.startswith("["):
                section = line
            if section == f"[{table}]" and line.partition("=")[0].strip() == key:
                lines.append(number)
        if len(lines) == 1:
            settings[metric]["line"] = lines[0]
    return settings


def coverage_results(repo, sha):
    run = workflow_run(repo, sha, "coverage.yml", "workflow_dispatch")
    if not run:
        return {}
    receipt = {"coverage_url": run["url"]}
    if run["conclusion"] != "success":
        jobs = run_jobs(repo, run["databaseId"]) or []
        required = {
            "crysta": ("C++ unit coverage, gated", "Python surface coverage, gated",
                       "Upload the coverage reports + lcov export"),
            "edi": ("C++ unit coverage", "Python coverage", "Upload both reports"),
        }[repo]
        # An unrelated failure after the upload does not invalidate measurements.
        if not any(all(any(step["name"].startswith(prefix) and step["conclusion"] == "success"
                           for step in job["steps"]) for prefix in required)
                   for job in jobs):
            return receipt
    try:
        with TemporaryDirectory() as temporary:
            artifacts = json.loads(capture("gh", "api",
                                           f"repos/enhantica/{repo}/actions/runs/{run['databaseId']}/artifacts"))
            if any(a["name"] == "unit-coverage" and not a["expired"] for a in artifacts["artifacts"]):
                capture("gh", "run", "download", str(run["databaseId"]), "--repo", f"enhantica/{repo}",
                        "--name", "unit-coverage", "--dir", temporary)
                receipt.update(parse_coverage(repo, Path(temporary)))
    except (subprocess.CalledProcessError, *UNREADABLE) as error:
        print(f"{repo}: the coverage of run {run['databaseId']} could not be read ({type(error).__name__})")
    return receipt


def crysta_pin(manifest):
    pin = tomllib.loads(manifest).get("activation", {}).get("env", {}).get("CRYSTA_COMMIT")
    return pin if isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{40}", pin) else None


def edi_crysta_pin(sha, root):
    manifest = subprocess.run(
        ["git", "show", f"{sha}:pixi.toml"], cwd=root, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if manifest.returncode:
        return None
    return crysta_pin(manifest.stdout)


def listed_failures(root, sha):
    """The entries of edi's two lists at a commit, as {project: {entry: expiry date}}."""
    lists = {}
    for project, path in KNOWN_FAILING.items():
        if not capture("git", "ls-tree", "--name-only", sha, "--", path, cwd=root).strip():
            continue
        document = tomllib.loads(capture("git", "show", f"{sha}:{path}", cwd=root))
        entries = [*document.get("test", []), *document.get("check", [])]
        lists[project] = {entry.get("nodeid") or (entry["check"], entry.get("error")): entry["expires"] for entry in entries}
    return lists


def known_failing(root, sha, week_ago=None):
    """How many failures are listed for each project, when the first expires, and what changed in a week."""
    try:
        now = listed_failures(root, sha)
        before = listed_failures(root, week_ago) if week_ago else {}
        counts = {}
        for project, entries in now.items():
            counts[project] = {"count": len(entries)}
            if entries:
                counts[project]["next_expiry"] = min(entries.values()).isoformat()
            if project in before:
                counts[project].update(came=len(entries.keys() - before[project].keys()),
                                       went=len(before[project].keys() - entries.keys()))
        return counts
    except (subprocess.CalledProcessError, *UNREADABLE) as error:
        print(f"edi: the known failing tests at {sha[:12]} could not be read ({type(error).__name__})")
        return {}


def checked_files(files, covered, total):
    if type(files) is not list or not all(type(file) is dict for file in files):
        raise ValueError("Invalid coverage by file in the edi measurement receipt")
    rows = [{key: file.get(key) for key in ("name", "covered", "total")} for file in files]
    sound = all(type(row["name"]) is str and row["name"] and type(row["covered"]) is int and type(row["total"]) is int
                and 0 <= row["covered"] <= row["total"] for row in rows)
    if not sound or (sum(row["covered"] for row in rows), sum(row["total"] for row in rows)) != (covered, total):
        raise ValueError("Invalid coverage by file in the edi measurement receipt")
    return sorted(rows, key=lambda row: (row["covered"] - row["total"], row["name"]))[:KEPT_COVERAGE_FILES]


def merge_edi_measurements(sample, receipt):
    if not receipt or receipt["repo"] != "edi" or receipt["sha"] != sample["sha"]:
        return

    pin = sample.get("crysta_pin")
    run_id = receipt["run_id"]
    if not pin or receipt["sdk_sha"] != pin or type(run_id) is not int or run_id < 1:
        raise ValueError("The coverage receipt does not match edi's declared SDK or workflow run")

    reports = {}
    for key in ("coverage", "python"):
        if key not in receipt:
            continue
        covered, total = (receipt[key][field] for field in ("covered", "total"))
        if type(total) is not int or type(covered) is not int or not 0 <= covered <= total or total == 0:
            raise ValueError("Invalid coverage counts in the edi measurement receipt")
        reports[key] = {"covered": covered, "total": total}
        if "files" in receipt[key]:
            reports[key]["files"] = checked_files(receipt[key]["files"], covered, total)
        if "failed_tests" in receipt[key]:
            failures = receipt[key]["failed_tests"]
            if type(failures) is not int or failures <= 0:
                raise ValueError("Invalid test failure count in the edi measurement receipt")
            reports[key]["failed_tests"] = failures
    if not reports:
        raise ValueError("Empty edi coverage receipt")

    checks = receipt["checks"]
    if set(checks) - {"Clang static analysis", "Ruff"} or any(
        value not in {"Passed", "Failed", "No report"} for value in checks.values()
    ):
        raise ValueError("Invalid check status in the edi measurement receipt")
    sources = sample.setdefault("coverage_sources", {})
    url = f"https://github.com/enhantica/quality/actions/runs/{run_id}"
    for key, report in reports.items():
        if setting := sample.get("coverage_settings", {}).get(key):
            report["target"] = setting["target"]
        sample[key] = report
        sources[key] = url
    if checks:
        sample["checks"] = sample.get("checks", {}) | checks
        sample["checks_scope"] = {"Clang static analysis": "Linux core, CLI, and bindings compilation database"}
        sample["checks_url"] = url
    sample["coverage_url"] = url


def collect(repo, root, bca, docs, from_github, historical=False):
    scope = SCOPES[repo]
    sha = capture("git", "rev-parse", "HEAD", cwd=root).strip()
    tracked = {p for p in capture("git", "ls-files", "-z", "--", *scope, cwd=root).split("\0")
               if Path(p).suffix in CXX_SUFFIXES | {".py"}}
    if not tracked:
        raise ValueError(f"No tracked production source in {repo}")
    if capture("git", "status", "--porcelain", "--untracked-files=no", "--", *scope, cwd=root).strip():
        raise ValueError(f"{repo} production scope differs from {sha}")
    with TemporaryDirectory() as temporary:
        report = Path(temporary) / "reports.json"
        roots = [path for path in scope if (root / path).is_dir()]
        notes = run_analyzer(bca, "metrics", *roots, "--report-skipped", "-O", "json", "--output", report, cwd=root)
        files = [record for record in json.loads(report.read_text()) if record["name"] in tracked]
    # BCA leaves generated files out on purpose. Any other file it misses is still an error.
    generated = tracked & set(re.findall(r"^note: skipped \(generated\): (.+)$", notes, re.M))
    missing = tracked - generated - {record["name"] for record in files}
    if missing:
        raise ValueError(f"{repo} BCA did not report {len(missing)} tracked production source files")
    python = sorted(p for p in tracked if p.endswith(".py"))
    sample = {
        "sha": sha,
        "date": datetime.now(timezone.utc).isoformat(),
        "static": summarize([record for record in files if record["name"] not in python], scope, repo == "edi"),
        "python_static": summarize([record for record in files if record["name"] in python], scope, repo == "edi"),
        "python_docs": python_docs(root, python),
        "generated_files": len(generated),
    }
    if docs and (not historical or (root / HEADERS[repo]).is_dir()):
        sample["docs"] = doxygen_counts(root, HEADERS[repo])
    if from_github:
        sample["checks"], sample["ci_url"] = test_results(repo, sha)
        sample.update(coverage_results(repo, sha))
        report = sample.get("coverage", {})
        if "files" in report:
            report["files"] = checked_files(repository_names(report["files"], tracked), report["covered"], report["total"])
    if not historical or capture("git", "ls-tree", "--name-only", sha, "pyproject.toml", cwd=root):
        manifest = capture("git", "show", f"{sha}:pyproject.toml", cwd=root)
        sample["coverage_settings"] = coverage_targets(
            repo, manifest, {key: sample[key] for key in ("coverage", "python") if key in sample},
        )
    if repo == "edi":
        sample["crysta_pin"] = edi_crysta_pin(sha, root)
        if counts := known_failing(root, sha):
            sample["known_failing"] = counts
    return sample


def exact_evidence(sample, previous):
    """Keep aggregate evidence on the exact commit after the underlying report expires."""
    restored_coverage = not any(sample.get(key) for key in ("coverage", "python"))
    for key in ("coverage", "python", "coverage_settings"):
        if not sample.get(key) and previous.get(key):
            sample[key] = previous[key]
    if restored_coverage and previous.get("coverage_url") and any(
        sample.get(key) for key in ("coverage", "python")
    ):
        sample["coverage_url"] = previous["coverage_url"]
    if previous.get("coverage_sources"):
        sample["coverage_sources"] = previous["coverage_sources"] | sample.get("coverage_sources", {})
    if not sample.get("checks") or (
        previous.get("checks_url") and not sample.get("checks_url")
    ):
        for key in ("checks", "checks_scope", "checks_url", "ci_url"):
            if previous.get(key):
                sample[key] = previous[key]


def checked_distribution(bands, total):
    if type(bands) is not list or len(bands) != len(COVERAGE_BANDS) + 1 or not all(type(band) is dict for band in bands):
        raise ValueError("Invalid crysta coverage distribution")
    # Only the two counts of each band are copied, so nothing else in a receipt can reach the public snapshot.
    rows = [{key: band.get(key) for key in ("files", "lines")} for band in bands]
    sound = all(type(row["files"]) is int and type(row["lines"]) is int and 0 <= row["files"] <= row["lines"] for row in rows)
    if not sound or sum(row["lines"] for row in rows) != total:
        raise ValueError("Invalid crysta coverage distribution")
    return rows


def merge_crysta_measurements(sample, receipt):
    if receipt["repo"] != "crysta" or receipt["sha"] != sample["sha"]:
        raise ValueError("The coverage receipt does not match the selected crysta pin")
    run_id = receipt["run_id"]
    if type(run_id) is not int or run_id < 1:
        raise ValueError("Invalid crysta measurement run")
    if run_id <= sample.get("measurement_run", 0):
        return

    reports = {}
    for key in ("coverage", "python"):
        if key not in receipt:
            continue
        covered, total = (receipt[key][field] for field in ("covered", "total"))
        if type(total) is not int or type(covered) is not int or not 0 <= covered <= total or total == 0:
            raise ValueError("Invalid crysta coverage counts")
        reports[key] = {"covered": covered, "total": total}
        if "distribution" in receipt[key]:
            reports[key]["distribution"] = checked_distribution(receipt[key]["distribution"], total)
        if setting := sample.get("coverage_settings", {}).get(key):
            reports[key]["target"] = setting["target"]
    checks = receipt["checks"]
    if set(checks) - {"Clang static analysis", "Ruff"} or any(
        value not in {"Passed", "Failed"} for value in checks.values()
    ):
        raise ValueError("Invalid crysta analyzer outcome")
    if not checks and not reports:
        raise ValueError("Empty crysta measurement receipt")

    url = f"https://github.com/enhantica/quality/actions/runs/{run_id}"
    sample.update(reports, measurement_run=run_id)
    if checks:
        sample["checks_url"] = url
        sample["checks"] = sample.get("checks", {}) | checks
        sample["checks_scope"] = {
            "Clang static analysis": "Pinned SDK's Linux clang-tidy task",
            "Ruff": "Pinned SDK's Ruff lint and format checks",
        }
    if reports:
        sample["coverage_url"] = url
        sample["coverage_sources"] = sample.get("coverage_sources", {}) | {key: url for key in reports}


def read_receipts(paths, by_run=False):
    receipts = []
    for path in paths:
        try:
            receipt = json.loads(path.read_text())
            if type(receipt["run_id"]) is not int or type(receipt["sha"]) is not str:
                raise ValueError("A receipt without its run or commit")
            if by_run and path.parent.name != str(receipt["run_id"]):
                raise ValueError("edi receipt run ID differs from the producing run")
            receipts.append(receipt)
        except UNREADABLE as error:
            print(f"A measurement receipt could not be read and is left out ({type(error).__name__})")
    return receipts


def merge_receipt(merge, sample, receipt):
    # Both merge functions check the whole receipt before they change the sample.
    try:
        merge(sample, receipt)
    except UNREADABLE as error:
        print(f"The receipt of run {receipt['run_id']} is not valid and is left out ({type(error).__name__})")


def crysta_analyzers_measured(sample):
    return all(
        sample.get("checks", {}).get(name) in {"Passed", "Failed"} for name in ("Clang static analysis", "Ruff")
    )


def complete_crysta_measurements(sample):
    return all(sample.get(key, {}).get("total") for key in ("coverage", "python")) and crysta_analyzers_measured(sample)


def fetch_commits(repo, commits, root, local_source=None):
    if any(not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in commits):
        raise ValueError(f"Invalid {repo} commit in the dashboard plan")
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    subprocess.run(["git", "sparse-checkout", "set", "--cone", *SCOPES[repo]], cwd=root, check=True)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    args = ["git"]
    if token := env.get("GH_TOKEN"):
        encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env["QUALITY_RELEASE_AUTH"] = f"AUTHORIZATION: basic {encoded}"
        args.append("--config-env=http.extraHeader=QUALITY_RELEASE_AUTH")
    source = str(local_source) if local_source else f"https://github.com/enhantica/{repo}.git"
    result = subprocess.run(
        [*args, "fetch", "--quiet", "--depth=1", "--no-tags", source, *sorted(commits)],
        cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        raise RuntimeError(f"Could not fetch exact {repo} commits")


def collect_historical(repo, sha, root, bca, docs, from_github):
    result = subprocess.run(
        ["git", "checkout", "--quiet", "--detach", sha], cwd=root,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if result.returncode or capture("git", "rev-parse", "HEAD", cwd=root).strip() != sha:
        raise RuntimeError(f"Could not verify the {repo} checkout")
    try:
        return collect(repo, root, bca, docs, from_github, historical=True)
    except (ValueError, RuntimeError) as error:
        print(f"{repo} analysis unavailable at {sha[:12]} ({type(error).__name__})")
        return {"sha": sha, "unavailable": True}


def collect_releases(catalogue, archived, known, bca, docs, from_github):
    releases = {release["id"]: release for release in archived}
    catalogue = {row["id"]: row for row in [*archived, *catalogue]}
    commits = set(known) | {row["sha"] for row in catalogue.values()}
    missing = {sha for sha in commits if "crysta_pin" not in known.get(sha, {}) or known[sha].get("unavailable")}
    if missing:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fetch_commits("edi", missing, root)
            for sha in sorted(missing):
                previous = known.get(sha)
                if not previous or previous.get("unavailable"):
                    previous = collect_historical("edi", sha, root, bca, docs, from_github)
                known[sha] = previous if "crysta_pin" in previous else {
                    **previous, "crysta_pin": edi_crysta_pin(sha, root),
                }
    for release in catalogue.values():
        sample = known[release["sha"]]
        previous = releases.get(release["id"], {})
        if previous.get("sha") == release["sha"] and not previous["sample"].get("unavailable"):
            # Keep the original source measurements and fill in later same-commit CI evidence.
            sample = previous["sample"].copy()
            exact_evidence(sample, known[release["sha"]])
            sample["crysta_pin"] = known[release["sha"]]["crysta_pin"]
        releases[release["id"]] = {**release, "sample": sample}
    return sorted(releases.values(), key=lambda row: (row["published_at"], row["id"]))


def lacks_counts(sample):
    components = sample.get("static", {}).get("components", [])
    return bool(components) and any("over_complexity" not in part for part in components)


def add_component_counts(repo, samples, bca, local_source=None):
    """Measure the source again for snapshots stored before the counts of each component were collected."""
    old = {}
    for sample in samples:
        if lacks_counts(sample):
            old.setdefault(sample["sha"], []).append(sample)
    if not old:
        return
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        try:
            fetch_commits(repo, set(old), root, local_source)
        except RuntimeError:
            print(f"{repo}: the stored commits could not be fetched, their counts stay out until the next refresh")
            return
        for sha in sorted(old):
            fresh = collect_historical(repo, sha, root, bca, docs=False, from_github=False)
            if not fresh.get("unavailable"):
                for sample in old[sha]:
                    sample.update(static=fresh["static"], python_static=fresh["python_static"])


def collect_edi(root, previous, catalogue, edi_measurements, bca, docs, from_github):
    sample = collect("edi", root, bca, docs, from_github)
    history = previous.get("samples", [])
    archived = previous.get("releases", [])
    known = {row["sha"]: row["sample"] for row in archived}
    known.update({row["sha"]: row for row in history})
    exact_evidence(sample, known.get(sample["sha"], {}))
    known[sample["sha"]] = sample
    day = day_of(sample)
    history = [
        row for row in history
        if row["sha"] != sample["sha"] or day_of(row) != day
    ]
    releases = collect_releases(catalogue, archived, known, bca, docs, from_github)
    add_component_counts("edi", [release["sample"] for release in releases], bca)
    samples = [{**row, "crysta_pin": known[row["sha"]]["crysta_pin"]} for row in (history + [sample])[-90:]]
    receipts_by_sha = {}
    for receipt in edi_measurements:
        receipts_by_sha.setdefault(receipt["sha"], []).append(receipt)
    for row in [*samples, *(release["sample"] for release in releases)]:
        for receipt in receipts_by_sha.get(row["sha"], []):
            merge_receipt(merge_edi_measurements, row, receipt)
    return {
        "branch": "main",
        "samples": samples,
        "releases": releases,
    }


def day_of(sample):
    return datetime.fromisoformat(sample["date"]).astimezone(STOCKHOLM).date()


def trend_row(sample):
    """What the trends show of a past day. Both pages carry the whole history, so the rest is dropped."""
    row = {key: sample[key] for key in ("sha", "date", "crysta_pin", "measurement_run", "known_failing") if key in sample}
    for key, kept in {"coverage": ("covered", "total"), "docs": ("covered", "total"), "static": ("mi", "p90", "files", "functions"),
                      "python_static": ("files", "functions")}.items():
        if sample.get(key):
            row[key] = {name: sample[key][name] for name in kept if name in sample[key]}
    return row


def fetch_dev(root, source):
    """Fetch the commits of the last weeks without their files, which Git then loads one by one when they are read."""
    since = (datetime.now(timezone.utc) - timedelta(days=30)).date().isoformat()
    for command in (["init", "--quiet"], ["remote", "add", "origin", str(source)],
                    ["fetch", "--quiet", "--no-tags", "--filter=tree:0", f"--shallow-since={since}", "origin", "refs/heads/dev"]):
        if subprocess.run(["git", *command], cwd=root, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            raise RuntimeError("Could not fetch edi dev")
    return capture("git", "rev-parse", "FETCH_HEAD", cwd=root).strip()


def commit_before(root, sha, moment):
    return capture("git", "rev-list", "--first-parent", "--max-count=1", f"--before={moment.isoformat()}", sha, cwd=root).strip()


def end_of(day):
    return datetime.combine(day, time(23, 59, 59), STOCKHOLM)


def next_dev_commit(samples, receipts, head, now):
    """The commit of the day's sample and the run that measured it, or None while the last sample still stands."""
    measured = [receipt for receipt in receipts
                if receipt.get("branch") == "dev" and re.fullmatch(r"[0-9a-f]{40}", receipt["sha"])]
    newest = max(measured, key=lambda receipt: receipt["run_id"], default=None)
    if newest and newest["run_id"] > max((row.get("measurement_run", 0) for row in samples), default=0):
        return newest["sha"], newest["run_id"]
    # Without a measurement for more than a day, the source of the newest commit is still counted.
    if not samples or now - datetime.fromisoformat(samples[-1]["date"]) > timedelta(hours=26):
        return head, None
    return None, None


def collect_dev(previous, receipts, source, bca, docs, from_github):
    """Keep one sample a day of edi's dev branch: the last one complete, the earlier ones as the trends need them."""
    samples = list(previous)
    now = datetime.now(timezone.utc)
    with TemporaryDirectory() as temporary:
        history, tree = Path(temporary, "history"), Path(temporary, "tree")
        history.mkdir()
        tree.mkdir()
        try:
            head = fetch_dev(history, source)
            sha, run_id = next_dev_commit(samples, receipts, head, now)
            if sha:
                fetch_commits("edi", {sha}, tree, None if source == EDI_SOURCE else source)
                sample = collect_historical("edi", sha, tree, bca, docs, from_github=False)
                if not sample.get("unavailable"):
                    if samples and samples[-1].get("sha") == sha:
                        exact_evidence(sample, samples[-1])
                    week_ago = commit_before(history, sha, max(now - timedelta(days=7), end_of(LISTS_STARTED)))
                    if counts := known_failing(history, sha, week_ago):
                        sample["known_failing"] = counts
                    if run_id:
                        sample["measurement_run"] = run_id
                    if not samples:
                        # The lists are in Git, so their trend starts up to two weeks back.
                        for day in (day_of(sample) - timedelta(days=days) for days in range(14, 0, -1)):
                            if day >= LISTS_STARTED and (past := commit_before(history, sha, end_of(day))):
                                samples.append({"sha": past, "date": end_of(day).isoformat(),
                                                "known_failing": known_failing(history, past)})
                    samples = [row for row in samples if day_of(row) != day_of(sample)] + [sample]
        except (RuntimeError, subprocess.CalledProcessError, *UNREADABLE):
            print("edi: dev could not be read, its last sample stays")
    if not samples:
        return []
    latest = samples[-1] = dict(samples[-1])
    if from_github and latest.get("checks", {}).get("Clang static analysis") not in DECIDED:
        checks, url = dev_results(latest["sha"])
        if checks:
            latest.update(checks=checks, ci_url=url)
    for receipt in receipts:
        if receipt["sha"] == latest["sha"]:
            merge_receipt(merge_edi_measurements, latest, receipt)
    return [*(trend_row(row) for row in samples[:-1]), latest][-90:]


def collect_crysta_pins(edi, previous, local_source, bca, docs, from_github, receipts):
    releases = [row["sample"] for row in edi["releases"]]
    pins = {row["crysta_pin"] for row in [*edi["samples"], *releases] if row.get("crysta_pin")}
    known = {row["sha"]: row["sample"] for row in previous.get("releases", [])}
    known.update({row["sha"]: row for row in previous.get("samples", []) if row.get("sha")})
    known.update(previous.get("pins", {}))
    missing = {sha for sha in pins if sha not in known or known[sha].get("unavailable")}
    if missing:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fetch_commits("crysta", missing, root, local_source)
            for sha in sorted(missing):
                known[sha] = collect_historical("crysta", sha, root, bca, docs, from_github)
    dev = edi.get("dev", [])
    dev_pin = dev[-1].get("crysta_pin") if dev else None
    if dev_pin and (dev_pin not in known or known[dev_pin].get("unavailable")):
        with TemporaryDirectory() as temporary:
            try:
                fetch_commits("crysta", {dev_pin}, Path(temporary), local_source)
                known[dev_pin] = collect_historical("crysta", dev_pin, Path(temporary), bca, docs, from_github=False)
            except (RuntimeError, subprocess.CalledProcessError, *UNREADABLE):
                print("crysta: the commit pinned by dev could not be read and is tried again at the next refresh")
    if dev_pin in known:
        pins.add(dev_pin)
    compared = {row["crysta_pin"] for row in releases if row.get("crysta_pin")}
    add_component_counts("crysta", [known[sha] for sha in sorted(compared)], bca, local_source)
    latest_pin = edi["samples"][-1].get("crysta_pin")
    if from_github and latest_pin in known and latest_pin not in missing:
        previous_sample = known[latest_pin]
        checks, url = test_results("crysta", latest_pin)
        update = coverage_results("crysta", latest_pin)
        for key in ("coverage", "python"):
            setting = previous_sample.get("coverage_settings", {}).get(key)
            if key in update and setting:
                update[key]["target"] = setting["target"]
        if checks:
            update.update(checks=checks, ci_url=url)
        exact_evidence(update, previous_sample)
        known[latest_pin] = previous_sample | update
    for receipt in receipts:
        if receipt["sha"] in pins:
            merge_receipt(merge_crysta_measurements, known[receipt["sha"]], receipt)
    requested = set(previous.get("pending_measurements", [])) | (pins - previous.get("pins", {}).keys())
    requested |= {latest_pin, dev_pin}
    if releases:
        requested.add(releases[-1].get("crysta_pin"))
    return {
        "branch": "edi SDK",
        "samples": [
            {**known.get(row.get("crysta_pin"), {}), "date": row["date"]}
            for row in edi["samples"]
        ],
        "dev": dev_rows(dev, known, previous.get("dev", [])),
        "pins": {sha: known[sha] for sha in sorted(pins)},
        "pending_measurements": sorted(sha for sha in pins & requested if not complete_crysta_measurements(known[sha])),
    }


def dev_rows(dev, known, previous):
    """One row for each dev sample of edi. The pins of past days are not kept, so their rows are carried over."""
    stored = {row["date"]: row for row in previous}
    rows = []
    for index, sample in enumerate(dev):
        row = known.get(sample.get("crysta_pin")) or stored.get(sample["date"], {})
        rows.append({**(row if index == len(dev) - 1 else trend_row(row)), "date": sample["date"]})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crysta", type=Path, help="Read pinned commits from this local crysta repository")
    parser.add_argument("--edi", type=Path, required=True)
    parser.add_argument("--dev", nargs="?", const=EDI_SOURCE, help="Also sample edi's dev branch, from GitHub or this repository")
    parser.add_argument("--bca", default="bca")
    parser.add_argument("--docs", action="store_true")
    parser.add_argument("--github", action="store_true")
    parser.add_argument("--history", type=Path)
    parser.add_argument("--edi-measurements", type=Path, help="Normalized edi receipt or directory of downloaded receipts")
    parser.add_argument("--crysta-measurements", type=Path, help="Directory of normalized SDK receipts")
    parser.add_argument("--release-catalogue", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prev = json.loads(args.history.read_text()) if args.history and args.history.exists() else {}
    edi_measurements = []
    if args.edi_measurements:
        paths = ([args.edi_measurements] if args.edi_measurements.is_file()
                 else args.edi_measurements.glob("*/edi.json"))
        edi_measurements = sorted(read_receipts(paths, args.edi_measurements.is_dir()), key=lambda receipt: receipt["run_id"])
    catalogue = json.loads(args.release_catalogue.read_text()) if args.release_catalogue else {}
    receipts = read_receipts(sorted(args.crysta_measurements.glob("*/crysta.json"))) if args.crysta_measurements else []
    previous = prev.get("projects", {}) if prev.get("schema") == 1 else {}
    edi = collect_edi(
        args.edi.resolve(), previous.get("edi", {}), catalogue.get("edi", []),
        edi_measurements, args.bca, args.docs, args.github,
    )
    if args.dev:
        edi["dev"] = collect_dev(previous.get("edi", {}).get("dev", []), edi_measurements, args.dev,
                                 args.bca, args.docs, args.github)
    crysta = collect_crysta_pins(
        edi, previous.get("crysta", {}), args.crysta.resolve() if args.crysta else None,
        args.bca, args.docs, args.github, receipts,
    )
    data = {"schema": 1, "demo": False, "projects": {"crysta": crysta, "edi": edi}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
