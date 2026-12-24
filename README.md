# Enhantica code quality

A code quality dashboard for edi and the crysta SDK it uses. The picker lists **dev** and **main** first, then published edi releases newest first. It opens at dev, the branch that changes from day to day; main holds the last released state. Every card shows edi and the crysta commit pinned by that edi version, with C++ and Python side by side.

## Preview

Run the two build commands from the repository root and open `dist/index.html` in a browser. Both pages are self-contained and use clearly labeled illustrative data by default. The illustrative data holds two releases, so the picker and the changes between releases can be reviewed.

```sh
python3 scripts/render.py
python3 scripts/render.py --trends --output dist/trends.html
```

## The dev branch

edi dev has one sample a day. It is the commit of the day's measurement, so all its numbers belong to one commit. Without a measurement for 26 hours, the newest commit is taken and its test coverage reads **No report**.

The crysta commit that dev pins is measured like that of a release. Only the newest such commit is kept in full.

### Known failing tests

edi's CI accepts the failures listed in [known-reds.toml](https://github.com/enhantica/edi/blob/dev/tools/ci/known-reds.toml) and [crysta-known-reds.toml](https://github.com/enhantica/edi/blob/dev/tools/ci/crysta-known-reds.toml), each until a date. The page shows for each project the number of entries, how many came and went in seven days, and the first date on which one expires. That date is amber in the last seven days before it, and red after it. Only these numbers are stored, never the name of a test. The lists were started on 21 and 22 December 2026 with tests that no run had judged before. The trend therefore begins on 22 December, and nothing listed by the end of that day counts as new.

## Collection and publishing

The dashboard refreshes daily at 08:25 Stockholm time, on pushes to this repo’s main branch, and on dispatch. At 25 minutes past each other hour it looks for a new edi release or a changed edi main SDK pin, and refreshes if the last refresh is more than 36 hours old. The edi measurement workflow looks for work five times each morning and also triggers a dashboard refresh after a successful run. Enable GitHub Actions as the Pages source. Until live publication is enabled, deploys contain only the demo.

The footer gives the date of the last refresh. After two days without one it reads **Not refreshed since** in red.

The collector requests read access to Actions and Contents for both product repositories. It uses the existing Enhantica app configuration by default. The repository variable `QUALITY_APP_ID` and secret `QUALITY_APP_KEY` can point it to a different app.

Run the workflow manually with `collect_only=true` to download the `quality-dashboard-report` Actions artifact. Open `index.html` from the extracted archive. The same run saves its machine-readable metrics as `quality-snapshots`. Set `QUALITY_PUBLISH_LIVE` to `true` to publish live aggregates once the Pages audience is confirmed. The current Pages site is public.

The workflow checks out edi main and reads each selected edi commit's `CRYSTA_COMMIT` in `pixi.toml`. It measures or reuses the exact pinned crysta commit. BCA reads the declared production C++ and Python source roots. Metrics include physical code lines, logical lines, file and function counts, median file Visual Studio MI for files with measured Halstead volume, documentation lines, and nearest-rank 90th percentiles across functions for cyclomatic complexity, cognitive complexity, physical code lines, arguments, and exits. Each component also carries its file and function counts, its own 90th percentile of cyclomatic complexity, and the number of functions above the references of 10 for cyclomatic complexity and 50 physical code lines. Older main samples hold only the lines of each component. Reports contain aggregates and public edi function links. The crysta report omits function names and source paths. C++ line coverage is kept for each edi file. For crysta the report keeps only how many files and lines fall into three bands of line coverage: below 50%, 50% to below 80%, and 80% or higher. The analyzers suppress diagnostics that could quote source in Actions logs.

Doxygen counts the documented declarations it extracts from public headers, excluding private members and the `detail` namespace. Python docstring coverage counts handwritten modules, public classes, and their public functions and methods. The API documentation card shows those percentages alongside BCA's count of documentation lines across the measured source. The test coverage card includes crysta's compiled Python binding coverage, measured over public API entries.

Clang, sanitizer and docs results come from completed push runs for the measured commit. Unit test coverage uses an exact-commit coverage artifact or normalized edi receipt. The dashboard also accepts a verified artifact when both coverage steps and its upload passed before a later workflow step failed. For historical releases without a matching report, CI metrics show **No report**.

The [metrics-history branch](https://github.com/enhantica/quality/tree/metrics-history) keeps only normalized aggregates. Each publication adds a Git revision. The dashboard carries the latest 90 snapshots of edi main, the latest 90 days of edi dev, and every collected edi release, whose crysta snapshots are indexed by SDK commit. A past day of dev keeps only what the trends show, about 1 kB for both projects. Captured CI evidence stays with its commit after the original artifact expires.

To sample local committed sources, install BCA 2.6.0 and optionally Doxygen, then run:

```sh
python3 scripts/collect.py --crysta /path/to/crysta --edi /path/to/edi --dev --output /tmp/quality.json
python3 scripts/render.py --data /tmp/quality.json
python3 scripts/render.py --data /tmp/quality.json --trends --output dist/trends.html
```

The tests need Python and Git, and Node for the two that read the page. They run for every pull request and every push to main:

```sh
python3 -m unittest discover -s tests
```

### Dashboard colors

Hover over, focus, or tap a card heading or value to see its definition and color bands. Select the source link to open the recommendation, dashboard policy, or the CI setting at the measured commit. Green marks a passed check or a value within its reference. Amber flags a value for review. Red flags a failed check or a value that warrants attention. Blue marks measurements without a target. Gray marks unavailable results.

- BCA's median file maintainability index is a score on the 0–100 scale. This view uses the [Visual Studio reference](https://learn.microsoft.com/en-us/visualstudio/code-quality/code-metrics-maintainability-index-range-and-meaning), with green at 20 or higher, amber from 10 to below 20, and red below 10.
- Test coverage uses each producer's declared CI target. It is green at or above the target and red below it.
- Function P90 is green at or below its reference and amber above it. The dashboard uses **10** for cyclomatic complexity from [NIST SP 500-235, §2.5](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication500-235.pdf#page=35), **25 for C++ and 15 for Python** cognitive complexity from [SonarSource S3776](https://community.sonarsource.com/t/cognitive-complexity-for-python-vs-c/45303), and **5 arguments and 5 explicit exits** from the [BCA 2.6.0 defaults](https://github.com/dekobon/big-code-analysis/blob/v2.6.0/big-code-analysis-cli/src/default_thresholds.rs). These published per-function references are applied to BCA’s 90th-percentile summaries.

#### API documentation

The dashboard uses advisory coverage bands. Green is 80% or higher, amber is 50% to below 80%, and red is below 50%. The adjacent documentation-line count is blue.

#### Function length

The dashboard uses 50 physical code lines as its P90 reference. Green is at or below 50 and amber is above it.

#### Functions per file

The dashboard marks increases of at most 10% from the previous ratio as green and larger increases as amber. It uses blue when there is no prior positive ratio for the same project and language. The function and file counts are blue.

### Where to improve first

Below the cards, the page shows where the selected version needs work. For each project a table lists every component with its lines, its functions, and the functions above the references of 10 for cyclomatic complexity and 50 physical code lines. Each of the two counts is followed by its change against the previous release in the picker. For edi dev and main that is the newest release, or the one before it while main is still the released commit. A release without measurements is skipped. A stored release without these counts is measured again once. **no earlier value** means that this was not possible.

For edi the section lists the 15 files with the most uncovered C++ lines. A snapshot keeps the 30 such files of a measurement. The full list stays in the measurement's artifact. It also names the C++ components without any coverage measurement, since edi's C++ coverage comes from the unit tier of its core. For crysta it shows only how many files and lines fall into each of the three coverage bands.

**Direction since the previous release** compares four numbers with that release: functions above the complexity reference, functions above the length reference, C++ line coverage, and Python coverage. Green marks a change for the better and amber a change for the worse. An unchanged number has no color.

The same four numbers for the two newest measured releases are available as text. The command only informs and always exits with 0.

```sh
python3 scripts/direction.py --data /tmp/quality.json
```

### edi measurement workflow

**edi coverage and static checks** measures one commit of edi dev a day, and edi main once after it has changed. It starts at a quarter past 3, 5, 7, 9 or 11, at the first of these times when no Linux job of edi waits for a runner, because both repositories share the organisation's runners. dev and main each get at most one attempt a day, so a failed measurement of dev does not hold back main.

For dev it takes a commit that edi's own CI has built and builds neither the SDK nor edi's native code again. Only the instrumented build for the C++ coverage is its own, since edi's CI makes none. It takes the commit of a complete run from the last 36 hours if there is one, otherwise the newest push. The clang-tidy and Ruff results of dev are read from edi's own runs. Clang-tidy runs only in the complete ones, and without one it reads **No report**.

The dashboard queues the newest published edi release when coverage is missing and no measurement has been attempted for that commit. To retry a release manually, dispatch the workflow with its full edi commit SHA. Each run uses the exact crysta pin from that edi commit and reuses the qualified Linux SDK and the native build from edi’s own CI when available. The SDK, source checkout, and compiler logs stay on the runner. A verified coverage result for either language is published independently and refreshes Pages.

The C++ figure uses edi's instrumented core unit tier. Python uses the unit tier's statement coverage. A completed suite with failures displays its observed coverage in red and explains the failure count in the tooltip. For C++, this requires a complete doctest summary and a profile that LLVM can read. The product's coverage gate still fails. The Linux clang-tidy result covers the core, CLI, and bindings compilation database. Ruff uses edi's existing style task. The collector matches each receipt to both the edi commit and its crysta pin, and keeps previous verified measurements for either language on that same commit. A receipt also lists the covered and total lines of each C++ file. The collector refuses a receipt whose files do not add up to its totals. A receipt that is refused or cannot be read is left out, and everything else is still published.

### crysta SDK measurement workflow

The dashboard queues **crysta SDK measurements** for newly observed pins and for the active edi dev, main and latest release pins when their recorded checks or coverage are incomplete. After uploading a receipt, the measurement workflow dispatches a dashboard refresh. An Actions dispatch can also measure any full crysta SHA already recorded as a pin in edi's snapshot history. Nothing is queued while a Linux job of edi waits for a runner. When only Python coverage is missing, the retry keeps the earlier check and C++ results.

The workflow uses the pinned crysta commit's Linux clang-tidy, Ruff lint and format, LLVM C++ unit coverage, and narrow Python public API coverage tasks. Its private checkout, test output, and compiler logs stay on the ephemeral runner. The edi commit that uses the pin is checked out beside it, because the Python tests check it too. The sole uploaded receipt contains the commit, the run ID, two check outcomes, available aggregate coverage counts, and the files and lines in each of the three C++ coverage bands. It names no file.
