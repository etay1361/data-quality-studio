# Data Quality & Analysis Studio

A Streamlit application for importing, profiling, validating, cleaning, analyzing, visualizing, and exporting tabular data.

**Status:** Phase 1 — Foundation. The application shell, navigation, design system, and test infrastructure are in place. Data features are delivered from Phase 2 onwards; see [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md).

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
| `pages/` | The six pages: Import, Profiling, Quality, Cleaning, Analysis, Export |
| `ui/` | Reusable components, sidebar, and design tokens |
| `state/` | Session and dataset state management |
| `core/` | Streamlit-independent data processing |
| `tests/` | Unit and integration tests |
| `docs/` | Approved product, architecture, design, and development documents |
| `.streamlit/config.toml` | Dark theme matching the design system |

## Documentation

- [Product specification](docs/PRODUCT_SPEC.md)
- [Technical architecture](docs/ARCHITECTURE.md)
- [Design system](docs/DESIGN_SYSTEM.md)
- [Development plan](docs/DEVELOPMENT_PLAN.md)
