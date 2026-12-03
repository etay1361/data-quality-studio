# Deployment

**Status: deployed.** The app runs on [Streamlit Community Cloud](https://streamlit.io/cloud) at <https://data-quality-studio.streamlit.app>, deployed from the `main` branch of a **private** GitHub repository. The app is public; the repository stays private. What was and was not verified on the platform is listed under [Production verification](#production-verification-milestone-68); some checks are still open. The application can also run on any server with Python 3.13.

**Releasing changes.** Every push to `main` redeploys the public app. Changes are therefore prepared on a branch (for v1.0.0, `release/v1.0.0`), checked by CI on a pull request, and merged only after that run passes and the change is approved. A release tag (`v1.0.0`) is created only with explicit approval, on the merged commit.

## Prerequisites

| Requirement | Where it is declared | Why |
|---|---|---|
| Python 3.13 | `pyproject.toml` (`>=3.13,<3.14`); chosen in the platform's settings | The supported and tested runtime. |
| Python packages | `requirements.txt` (patch-level pins with `~=`) | Streamlit, pandas, NumPy, Plotly, openpyxl, ReportLab, python-bidi, Kaleido. |
| Chrome or Chromium | `packages.txt`: `chromium` (system package) | Kaleido draws server-side PNG images in a headless browser. Without one, the PNG download is disabled with the reason; everything else works. |
| A Unicode font | `packages.txt`: `fonts-dejavu-core` | The PDF report uses DejaVu Sans (or Arial, Liberation Sans, or Segoe UI where present). Without one, it falls back to a Latin-only font and prints other characters as `[?]`. |
| Streamlit configuration | `.streamlit/config.toml` | The dark theme and the 20 MB upload limit; usage statistics off when run locally (Community Cloud turns them on, see below). |
| Secrets | none | The application uses no API keys, credentials, or secrets. Do not commit `.streamlit/secrets.toml` or environment files. |

`requirements-dev.txt` (pytest and Ruff) is not needed at run time.

## Streamlit Community Cloud

### What the platform provides

From Streamlit's documentation (it can change without notice; check the linked pages when deploying):

- **Operating system:** Debian 11 ("bullseye"); system packages are installed from `packages.txt` with apt ([App dependencies](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies), [Status and limitations](https://docs.streamlit.io/deploy/streamlit-community-cloud/status)). `chromium` and `fonts-dejavu-core` are Debian package names.
- **Python:** chosen in *Advanced settings* when the app is created; the default is 3.12. **It cannot be changed afterwards** except by deleting and redeploying the app ([Upgrade Python](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app/upgrade-python)).
- **Resources:** memory between 690 MB and 2.7 GB and CPU between 0.078 and 2 cores per app; an app over its limits slows down or stops until it is rebooted. Apps without traffic for 12 hours go to sleep and wake when opened ([Manage your app](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)).
- **Settings the platform replaces:** `browser.gatherUsageStats = true`, `server.enableXsrfProtection = false`, `client.showErrorDetails = false`, and others; `server.maxUploadSize` is not replaced, so the 20 MB limit applies ([Status and limitations](https://docs.streamlit.io/deploy/streamlit-community-cloud/status)). The privacy consequences are in [LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md#running-locally-compared-with-streamlit-community-cloud).
- **Hosting:** in the United States.
- **Private repositories:** an app deployed from a private repository is private (it inherits the repository's permissions); developers can later make it public in *Settings → Sharing* or with *Share*. One private app is allowed at a time; a public app, or deleting it, frees that place ([Share your app](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)).
- **Repository and app visibility are separate permissions.** The repository's visibility is a GitHub setting; the app's is a Community Cloud setting (*Sharing*). Changing the app's sharing setting is not documented to change the repository's visibility, and the documentation does not say whether a public app shows a link to, or the contents of, its source. Both are therefore verified anonymously right after the app is made public (step 5).

Measured locally, the application process peaked at about 0.4 to 0.5 GiB for the largest workloads and Chromium at about 0.63 to 0.82 GiB while a PNG is drawn ([ARCHITECTURE.md](ARCHITECTURE.md), section 12). The workloads tested on the platform completed (see *Production verification*), but the app's exact memory and CPU use there has not been measured.

### Steps

**1. Push and check CI.** Push `main` to the private repository. The CI workflow (`.github/workflows/tests.yml`) runs the Ruff checks and the test suite; deploy only from a commit whose run passed.

**2. Create the app (private).** Signing in and the settings below are done by the repository's owner:

1. Sign in at [share.streamlit.io](https://share.streamlit.io) with GitHub, and authorize Streamlit to read private repositories when asked.
2. *Create app* → deploy from a GitHub repository:
   - Repository: `etay1361/data-quality-studio`
   - Branch: `main`
   - Main file path: `app.py`
   - App URL: optionally a custom subdomain (it can be changed later).
3. *Advanced settings*: **Python 3.13**. No secrets.
4. *Deploy*, and watch the build log: apt should install `chromium` and `fonts-dejavu-core`, pip should install `requirements.txt` (python-bidi and Kaleido included), and the app should start. Note the installed Chromium version.

According to Streamlit's documentation, the app is then private: only its developers, and viewers they invite by email, can open it.

**3. Verify privately.** Work through the checklist below. If a check fails, fix it before going further (see *Rollback*).

**4. Note what the app shows about its source.** While the app is still private, signed in as a developer, note every link to source code or GitHub in the app's toolbar and menus.

**5. Make only the app public, then verify immediately and anonymously.** In the app's *Settings → Sharing*, set *Who can view this app* to *This app is public and searchable* (or *Share → Make this app public*). Do not change the GitHub repository's visibility. Then, at once, in a private browser window that is signed in to neither GitHub nor Streamlit:

1. Open the app's address: it loads without signing in.
2. Check the app's toolbar and menus: no source code is shown; follow every GitHub or source link noted in step 4: each must lead to a page that is not found or requires signing in.
3. Open `https://github.com/etay1361/data-quality-studio` and `https://github.com/etay1361/data-quality-studio/blob/main/app.py`: both must be *not found* (404).
4. Signed in to GitHub as the owner, the repository's settings still show it as *Private*.

**If any source code or repository content is reachable anonymously, immediately set the app's *Sharing* back to *Only specific people can view this app*** (see *Rollback*), confirm the exposure is gone in the anonymous window, and decide how to proceed before making it public again.

### Rollback

The app follows the `main` branch, so a pushed commit is deployed automatically.

- **A faulty change:** revert it with `git revert` and push; the app redeploys from the corrected `main`. History is never rewritten.
- **An app stuck or over its resource limits:** reboot it from *Manage app*.
- **Withdraw public access:** set *Settings → Sharing* back to *Only specific people can view this app*.
- **Emergency stop:** delete the app; it can be created again later from the same repository and, if it had one, the same custom subdomain.

After verification, and only with explicit approval, the deployed commit is tagged `v1.0.0`.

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

## Production verification (Milestone 6.8)

These are the checks made on the deployed app, and those still open. Only what is listed as verified was verified; nothing here is an audit, and no absolute privacy or security guarantee is made.

**Verified on Streamlit Community Cloud**

- [x] **Sample workflow:** the sample dataset through the application's pages.
- [x] **Tabular exports:** CSV and XLSX downloads; filtered CSV and XLSX exports were compared against their expected results.
- [x] **Charts:** a chart's underlying data export and a chart image export.
- [x] **PDF reports:** English reports, and a report with Hebrew column names.
- [x] **Large dataset:** a 100,000-row × 20-column dataset; its PDF report matched the expected row, duplicate, and missing-cell counts.

**Not verified (open)**

- [ ] **Image export path:** the chart image export was tested, but whether the file came from the server-side PNG export (Kaleido and Chromium, 2,400 × 1,400 pixels) or from the browser's own PNG button, and so its original format and size, has not been conclusively established.
- [ ] **Concurrent sessions:** isolation between sessions working at the same time on the platform.
- [ ] **Source not exposed:** the anonymous checks of step 5 (no source code or repository content reachable without signing in) after the app was made public.
- [ ] **Resources:** the app's exact memory and CPU use on the platform.
- [ ] **Largest CSV files:** behavior with a CSV close to the 20 MB upload limit.
- [ ] **Dependency versions:** the exact package versions installed by CI (and on the platform) are not recorded; `requirements.txt` sets lower bounds, not pinned versions.

The open checks are carried forward as known limitations ([LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md)). If the server-side PNG turns out to fail on the platform (no browser found, drawings over the 30-second limit, or memory over the platform's limit), the options (keeping it as documented, disabling it with its stated reason by removing `chromium`, or changing its limits) are decided first; none is applied without approval.
