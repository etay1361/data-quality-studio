# Data Quality & Analysis Studio

A Streamlit application that takes a tabular dataset from a raw CSV or Excel file to trustworthy results: import it without losing values, profile it, measure its quality, clean it with a reversible history, analyze it, and export the data, charts, and a PDF quality report.

The guiding principle is **transparency**: every result states which dataset and version it was computed from, nothing is recalculated or discarded behind your back, and results whose inputs changed are marked *Outdated* instead of being silently rebuilt.

**Status:** Version 1.0.0. Deployed on Streamlit Community Cloud at <https://data-quality-studio.streamlit.app> (the app is public; the source repository is private). Some production checks are still open; see [Deployment](docs/DEPLOYMENT.md#production-verification-milestone-68) and the [development plan](docs/DEVELOPMENT_PLAN.md).

## What it does

| Page | Capabilities |
|---|---|
| **Import** | CSV (UTF-8) and XLSX up to 20 MB, or a synthetic sample. Worksheet and header-row selection, a preview, and CSV column types you can review. Values are preserved exactly: codes such as `007` stay text, `N/A` stays text, and nothing is converted that would change a value. Workbooks are checked for size and integrity before they are read. |
| **Profiling** | Overview, per-column statistics and charts, stored and *likely* types (for example text that is 90% dates), and the values that do not fit. |
| **Quality** | Six automatic checks (missing values, duplicate rows, mixed types, inconsistent text, outliers, empty columns), a transparent Quality Score, an issue explorer with review statuses, and custom rules (Required, Unique, Range, Allowed Values, Date, Text). |
| **Cleaning** | Eleven actions (fill or remove missing values, remove duplicates, trim and change case, replace values, convert types, round, scale, rename and delete columns), each previewed before it is applied. Original is never changed; every change creates a new Cleaned version with restore and reset, and a Quality Impact comparison. |
| **Analysis** | Filters and sorting, Group By with exact aggregations, calculated columns in an Enriched workspace, trend analysis by period, and six chart types (Bar, Line, Scatter, Histogram, Box, Donut), with saved tables and charts that track their lineage and freshness. |
| **Export** | Datasets, saved tables, and chart data as CSV or XLSX; chart images as PNG; and a configurable seven-section PDF quality report. Files are complete, never previews, and refused rather than truncated when a format cannot hold them. |

The [user guide](docs/USER_GUIDE.md) describes every page and walks through a complete example with the sample dataset.

## Technology

Python 3.13 · [Streamlit](https://streamlit.io) 1.67 · pandas 3.1 and NumPy 2.5 · Plotly 7.1 · openpyxl · ReportLab (PDF) with python-bidi (right-to-left text) · Kaleido (server-side PNG) · pytest and Ruff · GitHub Actions.

## Architecture

```text
app.py      entry point: page configuration, navigation, session setup
views/      the six pages (Streamlit)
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

Streamlit opens the app at <http://localhost:8501>. Choose **Sample dataset (synthetic)** on the Import page to try it without a file. `requirements.txt` holds the runtime dependencies; `requirements-dev.txt` adds pytest and Ruff.

On Linux, install a Unicode font such as `fonts-dejavu-core` for the PDF report's non-Latin names. Common problems are covered in the [troubleshooting table](docs/USER_GUIDE.md#troubleshooting).

## Tests and code quality

```bash
python -m pytest          # unit and integration tests (AppTest page tests included)
ruff check .              # lint
ruff format --check .     # formatting
```

At Milestone 6.6: **2,452 tests passed** and 2 were skipped (the opt-in browser tests), in about 3.5 minutes locally. GitHub Actions runs the same three checks on every push to `main` and on pull requests.

- **End-to-end tests** (`tests/integration/test_end_to_end.py`) run complete workflows through all six pages with the sample, problematic workbooks, edge cases, and a 50,000-row dataset, and check every export against its source.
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
- The application keeps data in the browser session's state on the server: no accounts, no database, and no persistence between sessions. Its own code makes no network requests with your data and its own log messages exclude data values; Streamlit, the hosting platform, and third-party libraries follow their own behavior (Streamlit Community Cloud, for example, turns usage statistics on and hosts apps in the United States). These are design statements checked by tests, not an independent audit.
- Known open issues include occasional server-side PNG download failures (cause not established), no cell limit for CSV files (dense files close to 20 MB were measured, without establishing a general bound), no memory limit across sessions, and, on Streamlit Community Cloud, unmeasured resource use, unverified concurrent-session isolation, and an unconfirmed image export path (see [Deployment](docs/DEPLOYMENT.md#production-verification-milestone-68)).

Full details: [docs/LIMITS_AND_PRIVACY.md](docs/LIMITS_AND_PRIVACY.md).

## Deployment

Deployed on Streamlit Community Cloud from `main`, with `requirements.txt` and `packages.txt` (Chromium and a Unicode font). No secrets are needed. Every push to `main` redeploys the app, so changes go through a branch and a pull request whose CI run passed. Prerequisites, what was verified, and what is still open are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Project structure

| Path | Purpose |
|---|---|
| `app.py` | Entry point |
| `views/`, `ui/`, `state/`, `core/` | Pages, presentation, state managers, processing (see *Architecture*) |
| `sample_data/` | The synthetic sample dataset and its documented issues |
| `scripts/` | `generate_sample_data.py` (regenerates the sample) and `benchmark.py` (performance and memory) |
| `tests/` | Unit, integration, end-to-end, and opt-in browser tests |
| `docs/` | User guide, limits, deployment, and the approved product, architecture, design, and development documents |
| `.streamlit/config.toml` | Theme and the 20 MB upload limit |
| `requirements*.txt`, `packages.txt` | Python and system dependencies |

## License

No license has been chosen yet, so no license is granted to use, copy, or distribute this code.

## Documentation

| Document | For |
|---|---|
| [User guide](docs/USER_GUIDE.md) | Using the six pages, an example workflow, troubleshooting |
| [Limits, privacy, and known limitations](docs/LIMITS_AND_PRIVACY.md) | What the application enforces, how it handles data, what is not done |
| [Deployment](docs/DEPLOYMENT.md) | The deployed app, releasing changes, verified and open checks |
| [Architecture](docs/ARCHITECTURE.md) | Technical design: state, data integrity, analysis, exports, testing, performance |
| [Product specification](docs/PRODUCT_SPEC.md) | The approved requirements and their implemented behavior |
| [Design system](docs/DESIGN_SYSTEM.md) | Visual and interaction rules |
| [Development plan](docs/DEVELOPMENT_PLAN.md) | Phases, milestones, and their verification records |
| [Sample data](sample_data/README.md) | The sample dataset's columns and intentional issues |
