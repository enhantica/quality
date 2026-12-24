"""Choose the edi commit to measure and reuse what edi's own CI already built for it."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

from collect import capture, run_jobs

EDI = "enhantica/edi"
SDK_ARTIFACTS = ("edi-crysta-sdk-linux-64", "crysta-sdk-linux-64")
SDK_JOBS = {"crysta-sdk / resolve", "crysta-sdk / crysta SDK · linux-64"}
NATIVE_ARTIFACT = "edi-native-linux-64"
# edi starts these jobs one after the other, so they stay queued while there are free runners.
ONE_BY_ONE = "avx512"
ZONE = ZoneInfo("Europe/Stockholm")


def api(path):
    return json.loads(capture("gh", "api", path))


def edi_waits(now):
    """Whether a Linux job of edi waits for a runner. The organisation shares its runners, so edi goes first."""
    try:
        for status in ("queued", "in_progress"):
            for run in api(f"repos/{EDI}/actions/runs?status={status}&per_page=50")["workflow_runs"]:
                # A run that GitHub lost stays queued for weeks and waits for nothing.
                if now - datetime.fromisoformat(run["created_at"]) > timedelta(hours=12):
                    continue
                jobs = run_jobs("edi", run["id"])
                if jobs is None or any(job["status"] == "queued" and any(label.startswith("ubuntu") for label in job["labels"])
                                       and ONE_BY_ONE not in job["name"] for job in jobs):
                    return True
    except subprocess.CalledProcessError:
        print("edi's waiting jobs could not be read")
        return True
    return False


def holds(run_id, name):
    artifacts = api(f"repos/{EDI}/actions/runs/{run_id}/artifacts?name={name}")["artifacts"]
    return any(not artifact["expired"] for artifact in artifacts)


def dev_commit(runs, measured, now, holds=holds):
    """The dev commit to measure next: one whose Linux build edi's CI still holds, or None.

    A complete run of the last 36 hours goes first, because only such a run has the results of the analyzers too.
    """
    fresh = []
    for run in runs:
        if run["headSha"] == measured:
            break
        if run["event"] in {"push", "workflow_dispatch"}:
            fresh.append(run)

    def partial(run):
        return not (run["event"] == "workflow_dispatch" and run["conclusion"] in {"success", "failure"}
                    and now - datetime.fromisoformat(run["createdAt"]) < timedelta(hours=36))

    for run in sorted(fresh, key=partial):
        if holds(run["databaseId"], NATIVE_ARTIFACT) and holds(run["databaseId"], SDK_ARTIFACTS[0]):
            return run["headSha"]
    return None


def tried_today(runs, own_run, now):
    """The branches that earlier runs of the day measured, whatever came of it. One attempt a day is enough for each."""
    tried = set()
    for run in runs:
        if run["databaseId"] == own_run or datetime.fromisoformat(run["createdAt"]).astimezone(ZONE).date() != now.astimezone(ZONE).date():
            continue
        jobs = run_jobs("quality", run["databaseId"])
        if jobs is None:
            return {"dev", "main"}
        for job in jobs:
            if job["name"] == "measure" and job["conclusion"] != "skipped":
                # The first step of the job names the branch. A job that ended before it counts for both.
                names = {step["name"] for step in job["steps"]}
                tried |= {branch for branch in ("dev", "main") if f"Measure edi {branch}" in names} or {"dev", "main"}
    return tried


def plan(edi, repo, own_run, now):
    """Return the commit to measure and its branch, or two empty strings."""
    fields = "databaseId,headSha,event,status,conclusion,createdAt"
    own = json.loads(capture("gh", "run", "list", "--repo", repo, "--workflow", "edi-measurements.yml", "--event", "schedule",
                             "--limit", "10", "--json", fields))
    tried = tried_today(own, own_run, now)
    if tried == {"dev", "main"}:
        print("dev and main had their attempt today")
        return "", ""
    if edi_waits(now):
        print("edi's own jobs wait for a runner, so this measurement leaves them the place")
        return "", ""
    measured = next((row for row in reversed(edi.get("dev", [])) if row.get("measurement_run")), {})
    today = now.astimezone(ZONE).date()
    if "dev" not in tried and (not measured or datetime.fromisoformat(measured["date"]).astimezone(ZONE).date() != today):
        runs = json.loads(capture("gh", "run", "list", "--repo", EDI, "--workflow", "ci.yml", "--branch", "dev",
                                  "--limit", "60", "--json", fields))
        if sha := dev_commit(runs, measured.get("sha"), now):
            return sha, "dev"
        print("No new dev commit with a finished Linux build")
    if "main" in tried:
        print("edi main had its attempt today")
        return "", ""
    main = api(f"repos/{EDI}/commits/main")["sha"]
    known = [*edi["samples"], *(release["sample"] for release in edi["releases"])]
    if not any(row.get("sha") == main and row.get("coverage") and row.get("python") for row in known):
        return main, "main"
    print("edi main is measured already")
    return "", ""


def take_sdk(run_id, name, pin, target):
    """The SDK archive of one run, or None if its checksum does not hold."""
    target.mkdir(parents=True)
    capture("gh", "run", "download", str(run_id), "--repo", EDI, "--name", name, "--dir", str(target))
    archive = target / f"crysta-sdk-{pin}-linux-64.tar.gz"
    if not archive.is_file():
        return None
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    checksum = archive.with_name(archive.name + ".sha256").read_text()
    return target if checksum == f"{digest}  {archive.name}\n" else None


def reuse(sha, pin, edi, scratch):
    """Download the SDK and the native build that edi's CI made for this commit. Return what the measurement needs to know."""
    found = {}
    runs = json.loads(capture("gh", "run", "list", "--repo", EDI, "--workflow", "ci.yml", "--commit", sha,
                              "--limit", "10", "--json", "databaseId"))
    for run_id in (run["databaseId"] for run in runs):
        try:
            if "EDI_QUALIFIED_SDK" not in found:
                name = next((name for name in SDK_ARTIFACTS if holds(run_id, name)), None)
                if not name or not any(job["name"] in SDK_JOBS and job["conclusion"] == "success"
                                       for job in run_jobs("edi", run_id) or []):
                    continue
                if not (sdk := take_sdk(run_id, name, pin, scratch / f"edi-sdk-{run_id}")):
                    print(f"The SDK of edi run {run_id} is not the pinned one")
                    continue
                found["EDI_QUALIFIED_SDK"] = str(sdk)
                print(f"Using the qualified Linux SDK of edi run {run_id}")
            if holds(run_id, NATIVE_ARTIFACT):
                capture("gh", "run", "download", str(run_id), "--repo", EDI, "--name", NATIVE_ARTIFACT,
                        "--dir", str(edi / "build" / "edi-native-artifact"))
                found["EDI_NATIVE_RUN"] = str(run_id)
                print(f"Using the native Linux build of edi run {run_id}")
                break
        except (subprocess.CalledProcessError, OSError):
            print(f"The build of edi run {run_id} could not be read")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "reuse"])
    parser.add_argument("--history", type=Path)
    parser.add_argument("--sha", default="")
    parser.add_argument("--pin")
    parser.add_argument("--edi", type=Path)
    args = parser.parse_args()
    if args.sha and not re.fullmatch("[0-9a-f]{40}", args.sha):
        parser.error("expected a full edi commit SHA")
    if args.action == "plan":
        sha, branch = (args.sha, "") if args.sha else plan(
            json.loads(args.history.read_text())["projects"]["edi"], os.environ["GITHUB_REPOSITORY"],
            int(os.environ["GITHUB_RUN_ID"]), datetime.now(timezone.utc),
        )
        output, lines = "GITHUB_OUTPUT", {"sha": sha, "branch": branch}
        print(f"Commit to measure: {sha or 'none'} {branch}")
    else:
        output, lines = "GITHUB_ENV", reuse(args.sha, args.pin, args.edi, Path(os.environ["RUNNER_TEMP"]))
    with open(os.environ[output], "a", encoding="utf-8") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in lines.items())


if __name__ == "__main__":
    main()
