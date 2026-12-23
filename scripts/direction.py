#!/usr/bin/env python3
"""Print which way four numbers moved between the two newest edi releases, for edi and its pinned crysta."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def over_reference(sample, key):
    counts = [part.get(key) for language in ("static", "python_static")
              for part in sample.get(language, {}).get("components", [])]
    # A snapshot taken before these counts were collected has no number here, which is not zero.
    return sum(counts) if counts and all(type(count) is int for count in counts) else None


def share(report):
    return 100 * report["covered"] / report["total"] if report and report.get("total") else None


# Label, the sign of a change for the better, unit, and how to read the number from a snapshot.
NUMBERS = (
    ("Functions over complexity 10", -1, "", lambda sample: over_reference(sample, "over_complexity")),
    ("Functions over 50 lines", -1, "", lambda sample: over_reference(sample, "over_length")),
    ("C++ line coverage", 1, "%", lambda sample: share(sample.get("coverage"))),
    ("Python coverage", 1, "%", lambda sample: share(sample.get("python"))),
)


def shown(value, unit):
    return "-" if value is None else f"{value:.1f}%" if unit else f"{value:,}"


def direction(data):
    """Return the two release tags and one row per project and number."""
    projects = data["projects"]
    measured = [row for row in projects["edi"].get("releases", []) if not row["sample"].get("unavailable")]
    if len(measured) < 2:
        return None, []
    older, newer = sorted(measured, key=lambda row: (row["published_at"], row["id"]))[-2:]
    pins = projects["crysta"].get("pins", {})
    rows = []
    for project in ("crysta", "edi"):
        before, now = (release["sample"] if project == "edi" else pins.get(release["sample"].get("crysta_pin"), {})
                       for release in (older, newer))
        for label, better, unit, read in NUMBERS:
            earlier, current = read(before), read(now)
            change, verdict = "-", "no report" if current is None else "no earlier value"
            if current is not None and earlier is not None:
                # The change is taken from the rounded values, so it agrees with the two numbers beside it.
                difference = round(round(current, 1) - round(earlier, 1), 1)
                change = ("0" if difference == 0 else f"{difference:+,g}") + (" pp" if unit else "")
                verdict = "unchanged" if difference == 0 else "better" if difference * better > 0 else "worse"
            rows.append((project, label, shown(earlier, unit), shown(current, unit), change, verdict))
    return (older["tag"], newer["tag"]), rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "demo.json")
    args = parser.parse_args()
    tags, rows = direction(json.loads(args.data.read_text(encoding="utf-8")))
    if not rows:
        print("Fewer than two measured edi releases, so there is no direction to report.")
        return
    table = [("Project", "Number", *tags, "Change", "Direction"), *rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(table[0]))]
    for row in table:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        # This report informs and is no gate: a file it cannot read must not stop the workflow that calls it.
        print(f"No direction report ({type(error).__name__})")
