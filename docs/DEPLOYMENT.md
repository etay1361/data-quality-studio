# Deployment

The application is designed for [Streamlit Community Cloud](https://streamlit.io/cloud) and can run on any server with Python 3.13. **It has not been deployed yet:** deployment and its verification are Milestone 6.8 ([DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)). This page lists what a deployment needs and what must be verified before it is considered working.

## Prerequisites

| Requirement | Where it is declared | Why |
|---|---|---|
| Python 3.13 | `pyproject.toml` (`>=3.13,<3.14`); choose 3.13 in the platform's settings | The supported runtime. |
| Python packages | `requirements.txt` (patch-level pins with `~=`) | Streamlit, pandas, NumPy, Plotly, openpyxl, ReportLab, python-bidi, Kaleido. |
| Chrome or Chromium | `packages.txt`: `chromium` (system package) | Kaleido draws server-side PNG images in a headless browser. Without one, the PNG download is disabled with the reason; everything else works. |
| A Unicode font | `packages.txt`: `fonts-dejavu-core` | The PDF report uses DejaVu Sans (or Arial, Liberation Sans, or Segoe UI where present). Without one, it falls back to a Latin-only font and prints other characters as `[?]`. |
| Streamlit configuration | `.streamlit/config.toml` | The dark theme, the 20 MB upload limit, and usage statistics turned off. |
| Secrets | none | The application uses no API keys, credentials, or secrets. Do not commit `.streamlit/secrets.toml` or environment files. |

`requirements-dev.txt` (pytest and Ruff) is not needed at run time.

## Streamlit Community Cloud

1. Push the repository to GitHub (the CI workflow in `.github/workflows/tests.yml` runs Ruff and the test suite on every push to `main` and on pull requests).
2. Create an app from the repository: branch `main`, main file `app.py`, Python 3.13 in the advanced settings.
3. The platform installs `packages.txt` with the system package manager and `requirements.txt` with pip.

The resources of a Community Cloud app (memory, CPU) are set by the platform and are not documented here; they must be checked against the measured workloads.

## Other servers

On Debian or Ubuntu:

```bash
sudo apt-get install chromium fonts-dejavu-core   # package names vary between distributions
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py --server.headless true
```

Streamlit listens on all network interfaces by default; put it behind a reverse proxy with HTTPS, or use `--server.address 127.0.0.1` for local use only. The application has no authentication (see [LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md)).

## Verification required before the deployment is considered working (Milestone 6.8)

None of these has been verified yet:

- [ ] Dependencies install in a clean environment on the platform, including the python-bidi binary wheel and Kaleido.
- [ ] `chromium` from `packages.txt` is found by Kaleido, and saved charts download as PNG from the Export page (the reliability issue in [LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md) is watched for).
- [ ] `fonts-dejavu-core` is found, and a PDF report with Hebrew names prints them without `[?]` markers.
- [ ] All six pages and the representative workflow of the [user guide](USER_GUIDE.md#example-workflow-with-the-sample-dataset) work in the deployed application, including CSV, XLSX, PNG, and PDF downloads in a real browser.
- [ ] Memory and time of the target workload (100,000 rows × 20 columns) and of a file close to 20 MB fit the platform's resources. Local measurements: a peak of about 0.4 to 0.5 GiB for the application process, plus about 0.65 GiB for Chromium while a PNG is drawn ([ARCHITECTURE.md](ARCHITECTURE.md), section 12).
- [ ] The application's warnings, errors, and PNG timings appear in the platform's log, without data values.
- [ ] No secrets or local environment files are in the repository.
