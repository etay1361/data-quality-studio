# Data Quality & Analysis Studio

A Streamlit application for importing, profiling, validating, cleaning, analyzing, visualizing, and exporting tabular data.

**Status:** Phase 3 — Profiling & Quality, in progress. Datasets can be imported from CSV and XLSX files or from a synthetic sample, profiled, and checked for quality issues with automatic checks and custom rules. Cleaning, analysis, and export follow; see [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md).

## Requirements

- Python 3.13

## Local setup

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

macOS / Linux:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

`requirements.txt` holds the runtime dependencies; `requirements-dev.txt` adds the test and lint tools.

## Run the app

```bash
streamlit run app.py
```

## Importing data

The **Import** page reads one dataset per session:

1. **Choose a source.** Upload a `.csv` or `.xlsx` file of up to 20 MB, or choose the synthetic sample dataset.
2. **Configure.** For XLSX, select the worksheet. Select the header row: the row that contains the column names. Rows above it are not imported. Expand **File rows as stored** to see the rows with their numbers.
3. **Preview.** Check the first 10 data rows, the row and column counts, and the column types. For CSV files, **Column types** lets you keep any column as text or convert a numeric-looking column to numbers; a conversion that changes values (for example removing leading zeros) shows examples and must be accepted before importing.
4. **Confirm.** Nothing is imported until you confirm. Replacing an active dataset needs an extra confirmation and clears all work based on it.

Reading rules:

- CSV files must be UTF-8 encoded (with or without a byte-order mark) and comma-separated. Other encodings are rejected with an explanation rather than guessed.
- Malformed quoting, and rows with more values than the header row, are reported as errors. Rows with fewer values are completed with empty cells. Each adjustment is listed under **How the file was read**.
- Blank rows below the header, and columns with neither a header nor values, are skipped and reported. Empty header cells get generated names (`Column 3`), and duplicate names get a number (`price (2)`).
- Only empty cells are missing values. Text such as `NA`, `N/A`, or `null` is kept as text and reported under **How the file was read**.
- CSV values are read as the exact text in the file. A column becomes numbers only when nothing changes: no leading zeros (`007`), at most 15 significant digits, and no spaces around the numbers. Otherwise it stays text, so codes such as `007`, `02134`, or `4111111111111111` keep their exact form. Columns of `True`/`False` become booleans. Dates are never converted on import.
- XLSX cells keep the types stored in the workbook. Text cells such as `007` stay exactly as written; a number cell that only displays leading zeros through its number format holds the plain number.
- Formulas in XLSX files are read as their last calculated values.

## Profiling

The **Profiling** page summarizes the active dataset. It uses the Cleaned dataset by default; switch to Original to profile the data as imported. Results name the dataset and its version (for example "Cleaned · v1"), and each version is profiled once per session.

- **Overview:** rows, columns, missing cells, exact duplicate rows, and the number of columns of each stored and likely type.
- **Column overview:** every column with its stored type, likely type, recognition percentage, missing values, and distinct values. Search by name; sort by any column.
- **Column details:** statistics and a chart that fit the column: numeric statistics with a histogram (Full Range, or a Focused Range between the 1st and 99th percentiles that states how many values lie outside it), a date range with the record count per day, month, or year, an identifier summary (uniqueness and repeats), or the five most frequent values.

Likely types are inferred from the values without changing them. A text column is Likely Numeric or Likely Date when at least 90% of its non-missing values are numbers, or dates in one format (YYYY-MM-DD, DD/MM/YYYY, MM/DD/YYYY, and others). Values that do not match are listed with a reason; the full list is available page by page. Numbers with leading zeros, and code-like text in columns named like identifiers (for example `order_id` holding `ORD-100001`), are treated as identifiers, not measurements. Statistics for inferred columns use the recognized values only and state how many were excluded. Profiling recommends conversions for the Cleaning page but never converts anything itself.

## Quality

The **Quality** page runs six automatic checks when you click **Run Quality Checks**: Missing Values, Duplicate Rows, Mixed Types, Inconsistent Text, Outliers, and Empty Columns. All six are selected by default; Cleaned is checked unless you switch to Original. Quality only reads the data.

- **Quality Score (0–100):** each check scores `100 × (1 − affected ÷ relevant)` in its own unit (cells, rows, values, or columns), and the score is the average of the checks that completed and apply. The page shows which checks it covers and how each was calculated. Review statuses never change it.
- **Findings** are Issues (definite problems) or Review findings (may be fine, such as statistical outliers or possible misspellings). The Issue Explorer lists every finding with search, filters, and 25 findings per page; each can be inspected with its affected rows.
- **Review:** mark findings Reviewed or Ignored, one at a time or in confirmed bulk actions. A status stays on later runs only while the finding and the data behind it are unchanged.
- **Outdated:** when the checked data changes, earlier results are marked Outdated; run the checks again for current results.
- **Custom rules:** define your own expectations for single columns: Required, Unique, Range, Allowed Values, Date, and Text. Rules run only when you ask (one rule, or all enabled rules), on Original or Cleaned, and report Checked, Passed, Failed, and Not Evaluated values with the failing rows. A rule whose column is missing or unsuitable is marked Invalid with the reason and is never moved to another column; results are marked Outdated after the data or the rule changes. Custom rules never change the Quality Score.

## Sample dataset

[`sample_data/ecommerce_sample.csv`](sample_data/ecommerce_sample.csv) is a synthetic e-commerce dataset: 1,000 rows and 15 columns with documented, intentional data quality issues. See [`sample_data/README.md`](sample_data/README.md). Regenerate it with:

```bash
python scripts/generate_sample_data.py
```

## Tests and code quality

```bash
python -m pytest          # unit and integration tests
ruff check .              # lint
ruff format --check .     # formatting check (use `ruff format .` to apply)
```

The same checks run in GitHub Actions on every push to `main` and on pull requests (`.github/workflows/tests.yml`).

Real-browser end-to-end tests are opt-in: they start the app on Streamlit's server and drive an installed Chrome or Chromium (through `choreographer`, installed with Kaleido), with real uploads, navigation, and downloads. They take about a minute and are skipped otherwise.

```bash
DQS_BROWSER_TESTS=1 python -m pytest tests/browser
```

Performance and memory are measured by hand with `python scripts/benchmark.py` (every scenario, each in a fresh process; `--help` lists them). It generates its input files in the system's temporary folder and reports time, process and Chromium memory, and retained data per stage (docs/ARCHITECTURE.md, section 12).

## Project structure

| Path | Purpose |
|---|---|
| `app.py` | Entry point: page configuration, navigation, session setup |
| `views/` | The six pages: Import, Profiling, Quality, Cleaning, Analysis, Export |
| `ui/` | Reusable components, sidebar, and design tokens |
| `state/` | Session and dataset state management |
| `core/` | Streamlit-independent data processing |
| `sample_data/` | Synthetic sample dataset and its documentation |
| `scripts/` | Development tools, such as the sample data generator |
| `tests/` | Unit and integration tests |
| `docs/` | Approved product, architecture, design, and development documents |
| `.streamlit/config.toml` | Dark theme matching the design system, and the 20 MB upload limit |

## Documentation

- [Product specification](docs/PRODUCT_SPEC.md)
- [Technical architecture](docs/ARCHITECTURE.md)
- [Design system](docs/DESIGN_SYSTEM.md)
- [Development plan](docs/DEVELOPMENT_PLAN.md)
