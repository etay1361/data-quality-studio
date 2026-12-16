# Data Quality & Analysis Studio

A Streamlit application that takes a tabular dataset from a raw CSV or Excel file to trustworthy results: import it without losing values, profile it, measure its quality, clean it with a reversible history, analyze it, and export the data, charts, and a PDF quality report.

The guiding principle is **transparency**: every result states which dataset and version it was computed from, nothing is recalculated or discarded behind your back, and results whose inputs changed are marked *Outdated* instead of being silently rebuilt.

**Live app:** <https://data-quality-studio.streamlit.app>. Choose **Try Sample Dataset** on the Home page (or **Sample dataset (synthetic)** on the Import page) to try it without a file.

**Walkthrough video:** [Product walkthrough on YouTube](https://www.youtube.com/watch?v=FFuIBNGJGZ8) (6 minutes; it shows Version 1.0.0, before the Home page was added).

**Status:** Version 1.1.0, which adds a Home page. The deployed app runs Version 1.0.0 until Version 1.1.0 is released; it is hosted on the free tier of Streamlit Community Cloud. After 12 hours without visitors the app sleeps, and the first visit then wakes it, which takes a little while (see [Limits](#limits-privacy-and-known-limitations)). The checks made on the deployed app, and those still open, are listed in [Deployment](docs/DEPLOYMENT.md#production-verification).

## What it does

The app has seven pages: **Home**, then the six stages of the workflow, Import → Profiling → Quality → Cleaning → Analysis → Export. Home is where a new session starts. It introduces the studio, shows the walkthrough video, and leads to Import with **Get Started** or **Try Sample Dataset**. It is not a stage: it needs no dataset, and going to it and back keeps all your work.

| Workflow stage | Capabilities |
|---|---|
| **Import** | CSV (UTF-8) and XLSX up to 20 MB, or a synthetic sample. Worksheet and header-row selection, a preview, and CSV column types you can review. Values are preserved exactly: codes such as `007` stay text, `N/A` stays text, and nothing is converted that would change a value. Workbooks are checked for size and integrity before they are read. |
| **Profiling** | Overview, per-column statistics and charts, stored and *likely* types (for example text that is 90% dates), and the values that do not fit. |
| **Quality** | Six automatic checks (missing values, duplicate rows, mixed types, inconsistent text, outliers, empty columns), a transparent Quality Score, an issue explorer with review statuses, and custom rules (Required, Unique, Range, Allowed Values, Date, Text). |
| **Cleaning** | Eleven actions (fill or remove missing values, remove duplicates, trim and change case, replace values, convert types, round, scale, rename and delete columns), each previewed before it is applied, with the committed result shown after it is applied. Dates in mixed formats convert together, and a date that could be read day first or month first is never guessed. Original is never changed; every change creates a new Cleaned version with restore and reset, and a Quality Impact comparison. |
| **Analysis** | Filters and sorting, Group By with exact aggregations, calculated columns in an Enriched workspace, trend analysis by period, and six chart types (Bar, Line, Scatter, Histogram, Box, Donut), with saved tables and charts that track their lineage and freshness. |
| **Export** | Datasets, saved tables, and chart data as CSV or XLSX; chart images as PNG; and a configurable seven-section PDF quality report. Files are complete, never previews, and refused rather than truncated when a format cannot hold them. |

The [user guide](docs/USER_GUIDE.md) describes every page and walks through a complete example with the sample dataset.

## Screenshots

All screenshots show the application itself; the workflow pages are working on the synthetic sample dataset.

**Home:** the starting page, with the walkthrough video, the workflow overview, and the starting points.

![The Home page: the headline "From Raw Data to Trusted Insights.", the Get Started and Try Sample Dataset buttons, and the embedded walkthrough video](docs/images/home.png)

**Quality:** the Quality Score and the results of the six automatic checks.

![The Quality page: a Quality Score of 97.5 for the sample dataset, with a table of six checks and their findings, affected rows and cells, and per-check scores](docs/images/quality.png)

**Cleaning:** the committed result of converting `order_date` to Date/time, with the changed rows as they are now beside the same rows before.

![The Cleaning page's Last applied action panel: 988 rows and cells changed in the order_date column, its type changed from text to Date/time, and the converted dates shown beside the original text](docs/images/cleaning.png)

**Analysis:** a monthly trend of order totals, charted from the Trend Analysis result.

![The Analysis page: a line chart of the sum of order_total per month in 2025, drawn from the Trend Analysis result and marked as current](docs/images/analysis.png)

**PDF report:** the first page of the generated data quality report.

![The first page of the PDF data quality report: dataset details, the Quality Scores of the Cleaned and Original data, row and missing-cell counts, and open findings](docs/images/pdf-report.png)

## Technology

Python 3.13 · [Streamlit](https://streamlit.io) 1.67 · pandas 3.1 and NumPy 2.5 · Plotly 7.1 · openpyxl · ReportLab (PDF) with python-bidi (right-to-left text) · Kaleido (server-side PNG) · pytest and Ruff · GitHub Actions.

## Architecture

```text
app.py      entry point: page configuration, navigation, session setup
views/      the seven pages: Home and the six workflow stages (Streamlit)
ui/         reusable components, sidebar, design tokens
state/      the only layer that reads and changes session state (managers)
core/       pure, Streamlit-independent processing: ingestion, profiling, quality,
            cleaning, analysis, exporting
```

- **Layered and testable.** `core/` never imports Streamlit; `state/` managers own all session data; pages only render and call managers. An architecture test enforces the import rules.
- **Immutable snapshots and versions.** Original is stored once and never changed. Each cleaning step stores a snapshot that shares unchanged columns, so restore and reset are exact and memory is bounded by an estimated budget.
- **Provenance and freshness.** Quality runs, analysis results, saved tables and charts, and the Enriched workspace record exactly what they were computed from; dependencies are tracked transitively, and a changed input makes dependents *Outdated* with the reasons.
- **Deferred, snapshot-bound downloads.** Export files are built only when a button is clicked, from the exact snapshot shown, on Streamlit's server thread without touching session state, so a file always matches the identity shown with its button.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Getting started

Requirements: **Python 3.13**. Optional: Chrome or Chromium for server-side PNG export (the chart's own PNG button in the browser always works).

**Windows (PowerShell)**

```powershell
git clone https://github.com/etay1361/data-quality-studio.git
cd data-quality-studio
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
streamlit run app.py
```

**macOS / Linux**

```bash
git clone https://github.com/etay1361/data-quality-studio.git
cd data-quality-studio
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
streamlit run app.py
```

Streamlit opens the app at <http://localhost:8501> on the Home page. Choose **Try Sample Dataset** there (or **Sample dataset (synthetic)** on the Import page) to try it without a file. `requirements.txt` holds the runtime dependencies; `requirements-dev.txt` adds pytest and Ruff.

On Linux, install a Unicode font such as `fonts-dejavu-core` for the PDF report's non-Latin names. Common problems are covered in the [troubleshooting table](docs/USER_GUIDE.md#troubleshooting).

## Tests and code quality

```bash
python -m pytest          # unit and integration tests (AppTest page tests included)
ruff check .              # lint
ruff format --check .     # formatting
```

For Version 1.1.0, the standard suite reported **2,555 passed and 3 skipped** locally (Windows 11, Python 3.13); the 3 skipped tests are the opt-in real-browser tests, which passed when run separately. The number of passed tests shown on the Home page is this recorded result (`VERIFIED_TESTS_PASSED` in `core/common/version.py`), updated at each release; skipped and failed tests are not counted.

For Version 1.0.0 (`90f02e7`), the standard suite reported **2,540 passed and 2 skipped** in about 4 minutes on GitHub Actions. The 2 skipped tests are the opt-in real-browser tests; run separately as shown below, both passed. GitHub Actions runs the same three checks on every push to `main` and on pull requests.

- **End-to-end tests** (`tests/integration/test_end_to_end.py`) run complete workflows through all six workflow pages with the sample, problematic workbooks, edge cases, and a 50,000-row dataset, and check every export against its source.
- **Real-browser tests** (opt-in) start the app on Streamlit's server and drive an installed Chrome through real uploads, navigation, and downloads:

  ```bash
  # Linux / macOS
  DQS_BROWSER_TESTS=1 python -m pytest tests/browser
  ```

  ```powershell
  # Windows (PowerShell)
  $env:DQS_BROWSER_TESTS = "1"; python -m pytest tests/browser
  ```

## Performance

Measured locally with `python scripts/benchmark.py` (Windows 11, a 12-core laptop with 16 GiB; timings varied by up to about two times between sessions and are indicative, not guarantees). For the target workload of **100,000 rows × 20 columns**:

| Import | Profiling | All quality checks | Cleaning action | Analysis run | CSV export | XLSX export | PDF report | PNG |
|---|---|---|---|---|---|---|---|---|
| 2.0 s | 2.0 s | 2.8 s | under 1 s | under 0.1 s | 1.1 s | 25 s | 3.0 s | 1.7 s |

The application process peaked at 420 MiB, plus about 0.65 GiB for Chromium while a PNG is drawn. After the dataset is replaced, no data stays alive. Full results and method: [ARCHITECTURE.md, section 12](docs/ARCHITECTURE.md#12-performance-and-memory).

## Limits, privacy, and known limitations

- Files up to 20 MB; XLSX worksheets up to 3,000,000 cells; XLSX exports up to 2,000,000 cells (CSV has no export limit). Cleaning history and analysis results have per-session memory budgets.
- Uploaded data and all application state are held in server memory, scoped to the user's Streamlit session (your data is not stored in the browser): no accounts, no database, and no persistence between sessions. Its own code makes no network requests with your data and its own log messages exclude data values; Streamlit, the hosting platform, and third-party libraries follow their own behavior (Streamlit Community Cloud, for example, turns usage statistics on and hosts apps in the United States). These are design statements checked by tests, not an independent audit.
- On Streamlit Community Cloud's free tier, the app sleeps after 12 hours without visitors. The next visitor wakes it with a button and waits while it starts; a sleep, reboot, or redeploy ends all open sessions. No keep-alive is implemented.
- The interface font (Inter) is loaded by your browser from Google Fonts, which lets Google see your IP address; no data you import is sent.
- The walkthrough video on the Home page is embedded from YouTube. Opening Home makes your browser contact YouTube and Google servers before you press play, including Google's advertising domain `doubleclick.net`, and YouTube sets cookies in your browser; no data you import is sent. The other pages do not load the video. Details: [Third-party requests](docs/LIMITS_AND_PRIVACY.md#third-party-requests-from-your-browser).
- Known open issues include occasional server-side PNG download failures (cause not established), no cell limit for CSV files (dense files close to 20 MB were measured, without establishing a general bound), no memory limit across sessions, and, on Streamlit Community Cloud, unmeasured resource use and cold-start time, unverified concurrent-session isolation, and an unconfirmed image export path (see [Deployment](docs/DEPLOYMENT.md#production-verification)).

Full details: [docs/LIMITS_AND_PRIVACY.md](docs/LIMITS_AND_PRIVACY.md).

## Deployment

Deployed on the free tier of Streamlit Community Cloud from `main`, with `requirements.txt` and `packages.txt` (Chromium and a Unicode font). No secrets are needed. Every push to `main` redeploys the app, so changes go through a branch and a pull request whose CI run passed. Prerequisites, sleep and cold starts, what was verified, and what is still open are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

Dependencies use compatible-release pins (`~=`): each direct dependency's major and minor version is fixed and newer patch releases are allowed; Ruff is pinned exactly.

## Project structure

| Path | Purpose |
|---|---|
| `app.py` | Entry point |
| `views/`, `ui/`, `state/`, `core/` | Pages, presentation, state managers, processing (see *Architecture*) |
| `sample_data/` | The synthetic sample dataset and its documented issues |
| `scripts/` | `generate_sample_data.py` (regenerates the sample) and `benchmark.py` (performance and memory) |
| `tests/` | Unit, integration, end-to-end, and opt-in browser tests |
| `docs/` | User guide, limits, deployment, and the approved product, architecture, design, and development documents; `docs/images/` holds the README screenshots |
| `.streamlit/config.toml` | Theme and the 20 MB upload limit |
| `requirements*.txt`, `packages.txt` | Python and system dependencies |

## Copyright and usage

Copyright © 2026 Itay Nahum. All rights reserved.

This repository is publicly available for portfolio presentation and professional review. No license is granted to use, modify, redistribute, or commercially exploit the project's original code beyond rights provided by applicable law and GitHub's Terms of Service. Third-party dependencies remain subject to their respective licenses.

## Documentation

| Document | For |
|---|---|
| [User guide](docs/USER_GUIDE.md) | Using Home and the six workflow pages, an example workflow, troubleshooting |
| [Limits, privacy, and known limitations](docs/LIMITS_AND_PRIVACY.md) | What the application enforces, how it handles data, what is not done |
| [Deployment](docs/DEPLOYMENT.md) | The deployed app, releasing changes, verified and open checks |
| [Architecture](docs/ARCHITECTURE.md) | Technical design: state, data integrity, analysis, exports, testing, performance |
| [Product specification](docs/PRODUCT_SPEC.md) | The approved requirements and their implemented behavior |
| [Design system](docs/DESIGN_SYSTEM.md) | Visual and interaction rules |
| [Development plan](docs/DEVELOPMENT_PLAN.md) | Phases, milestones, and their verification records |
| [Sample data](sample_data/README.md) | The sample dataset's columns and intentional issues |
