# Data Quality & Analysis Studio

A Streamlit application for importing, profiling, validating, cleaning, analyzing, visualizing, and exporting tabular data.

**Status:** Phase 2 — Import. Datasets can be imported from CSV and XLSX files or from a synthetic sample. Profiling, quality checks, cleaning, analysis, and export follow in later phases; see [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md).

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
3. **Preview.** Check the first 10 data rows, the row and column counts, and the inferred column types.
4. **Confirm.** Nothing is imported until you confirm. Replacing an active dataset needs an extra confirmation and clears all work based on it.

Reading rules:

- CSV files must be UTF-8 encoded (with or without a byte-order mark) and comma-separated. Other encodings are rejected with an explanation rather than guessed.
- Malformed quoting, and rows with more values than the header row, are reported as errors. Rows with fewer values are completed with empty cells. Each adjustment is listed under **How the file was read**.
- Blank rows below the header, and columns with neither a header nor values, are skipped and reported. Empty header cells get generated names (`Column 3`), and duplicate names get a number (`price (2)`).
- Value types are inferred by pandas. Empty cells and standard markers such as `NA`, `N/A`, and `null` become missing values. Values are not converted otherwise. For example, a code such as `007` is read as the number 7.
- Formulas in XLSX files are read as their last calculated values.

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
