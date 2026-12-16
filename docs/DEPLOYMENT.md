# Deployment

**Status: deployed.** The app runs on the free tier of [Streamlit Community Cloud](https://streamlit.io/cloud) at <https://data-quality-studio.streamlit.app>, deployed from the `main` branch of the public GitHub repository `etay1361/data-quality-studio`. The repository was private until the Version 1.0.0 public release; the steps that applied to the private repository are kept under [History](#history-the-private-repository-milestone-68). What was and was not verified on the platform is listed under [Production verification](#production-verification); some checks remain open and are known limitations. The application can also run on any server with Python 3.13.

**Releasing changes.** Every push to `main` redeploys the public app. Changes are therefore prepared on a branch, checked by CI on a pull request, and merged only after that run passes and the change is approved. A release tag is created only with explicit approval, on the merged commit. After a merge, check that the app runs the new code (see *Rollback* for a stale app).

## Prerequisites

| Requirement | Where it is declared | Why |
|---|---|---|
| Python 3.13 | `pyproject.toml` (`>=3.13,<3.14`); chosen in the platform's settings | The supported and tested runtime. |
| Python packages | `requirements.txt` (compatible-release pins with `~=`, which allow patch updates only) | Streamlit, pandas, NumPy, Plotly, openpyxl, ReportLab, python-bidi, Kaleido. |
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
- **Repository and app visibility are separate permissions.** The repository's visibility is a GitHub setting; who can open the app is a Community Cloud setting (*Settings → Sharing*) ([Share your app](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)). Check the app's *Sharing* setting after creating it or after changing the repository's visibility.

Measured locally, the application process peaked at about 0.4 to 0.5 GiB for the largest workloads and Chromium at about 0.63 to 0.82 GiB while a PNG is drawn ([ARCHITECTURE.md](ARCHITECTURE.md), section 12). The workloads tested on the platform completed (see *Production verification*), but the app's exact memory and CPU use there has not been measured.

### Sleep and cold starts

On the free tier, an app without traffic for 12 hours goes to sleep. The next visitor sees a page with a button to wake it, and the app then starts again: the platform restores the environment (system packages such as Chromium, and the Python packages) and runs `app.py`. Such a cold start takes noticeably longer than opening an awake app; its duration was not measured systematically and depends on the platform. A reboot from *Manage app* also restarts the app.

Because uploaded data and application state are held only in server memory, scoped to each user's Streamlit session, a sleep, reboot, or redeploy ends every open session: work that was not exported is lost, and visitors start again from the first page (Home from Version 1.1.0, Import in Version 1.0.0).

Keeping the app awake (a keep-alive mechanism) or moving to other hosting is tracked as INFRA-003 and deferred until after the Version 1.0.0 public release; no keep-alive is implemented.

### Steps

**1. Push and check CI.** Merge into `main` through a pull request whose CI run (`.github/workflows/tests.yml`: the Ruff checks and the test suite) passed; deploy only from such a commit.

**2. Create the app.** Signing in and the settings below are done by the repository's owner:

1. Sign in at [share.streamlit.io](https://share.streamlit.io) with GitHub.
2. *Create app* → deploy from a GitHub repository:
   - Repository: `etay1361/data-quality-studio`
   - Branch: `main`
   - Main file path: `app.py`
   - App URL: optionally a custom subdomain (it can be changed later).
3. *Advanced settings*: **Python 3.13**. No secrets.
4. *Deploy*, and watch the build log: apt should install `chromium` and `fonts-dejavu-core`, pip should install `requirements.txt` (python-bidi and Kaleido included), and the app should start. Note the installed Chromium version.
5. In *Settings → Sharing*, check who can view the app (*This app is public and searchable* for the public app).

**3. Verify.** In a private browser window signed in to neither GitHub nor Streamlit, open the app's address: it must load without signing in and show the expected version in the sidebar. Then work through the sample workflow. Because the version label does not change between commits of the same release, confirm the deployed code by a behavior that only the new commit has. If a check fails, see *Rollback*.

### Rollback

The app follows the `main` branch, so a pushed commit is deployed automatically.

- **A faulty change:** revert it with `git revert` and push; the app redeploys from the corrected `main`. History is never rewritten.
- **An app stuck, over its resource limits, or running stale code:** reboot it from *Manage app*. After the stabilization merge of Version 1.0.0, the Cleaning page failed with an import error on the deployed app while CI passed for the same commit; after a reboot the page worked. The suspected cause is that the running process combined newly deployed files with modules it had already loaded; this was not confirmed. If a page fails right after a deployment while CI passed for the same commit, reboot first.
- **Withdraw public access to the app:** set *Settings → Sharing* back to *Only specific people can view this app*.
- **Emergency stop:** delete the app; it can be created again later from the same repository and, if it had one, the same custom subdomain.

Release tags are created only with explicit approval, on a verified commit of `main`.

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

## Production verification

These are the checks made on the deployed app, and those still open. Only what is listed as verified was verified; nothing here is an audit, and no absolute privacy or security guarantee is made.

**Verified on Streamlit Community Cloud (Milestone 6.8)**

- [x] **Sample workflow:** the sample dataset through the application's pages.
- [x] **Tabular exports:** CSV and XLSX downloads; filtered CSV and XLSX exports were compared against their expected results.
- [x] **Charts:** a chart's underlying data export and a chart image export.
- [x] **PDF reports:** English reports, and a report with Hebrew column names.
- [x] **Large dataset:** a 100,000-row × 20-column dataset; its PDF report matched the expected row, duplicate, and missing-cell counts.

**Verified on Streamlit Community Cloud (Version 1.0.0 stabilization, December 8, 2026)**

After the stabilization merge (`90f02e7`) and a reboot of the app, in a fresh browser session that was not signed in, with the sample dataset:

- [x] **Access and identity:** the app loads without signing in, shows *Version 1.0.0*, and lists all six pages; the merged code was confirmed by behavior that only it has, not by the version label.
- [x] **Rule editing:** a rule's editor opens in its own panel, filled in from the saved rule; saving a change creates revision 2.
- [x] **Mixed-format dates:** *Detect automatically* refuses to guess ambiguous slash dates and asks for the day/month order; with *Month first*, all 988 dates of `order_date` convert.
- [x] **Committed cleaning result:** after *Apply*, the panel shows the committed result (988 rows and cells changed in one column) with the rows now and before.
- [x] **Trend Analysis and chart:** the converted date column is chosen automatically on Cleaned and disabled with guidance on Original; a monthly trend (12 periods, 12 rows without a date) is charted from its existing values.

The owner then completed the manual acceptance checks of Version 1.0.0 (20 of 20 passed).

**Not verified (open)**

- [ ] **Image export path:** the chart image export was tested, but whether the file came from the server-side PNG export (Kaleido and Chromium, 2,400 × 1,400 pixels) or from the browser's own PNG button, and so its original format and size, has not been conclusively established.
- [ ] **Concurrent sessions:** isolation between sessions working at the same time on the platform.
- [ ] **Resources:** the app's exact memory and CPU use on the platform.
- [ ] **Largest CSV files:** behavior with a CSV close to the 20 MB upload limit.
- [ ] **Dependency versions:** the exact package versions installed by CI (and on the platform) are not recorded. `requirements.txt` uses compatible-release pins (`~=`), which fix the major and minor version of each direct dependency but allow newer patch releases; dependencies of dependencies are not pinned.
- [ ] **Cold-start time:** how long the app takes to wake from sleep was not measured.

The Milestone 6.8 check that no source code was reachable anonymously from the public app was never completed while the repository was private. It no longer applies: the source is public with the Version 1.0.0 release.

The open checks are carried forward as known limitations ([LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md)). If the server-side PNG turns out to fail on the platform (no browser found, drawings over the 30-second limit, or memory over the platform's limit), the options (keeping it as documented, disabling it with its stated reason by removing `chromium`, or changing its limits) are decided first; none is applied without approval.

## History: the private repository (Milestone 6.8)

From Milestone 6.8 until the Version 1.0.0 public release, the repository was private and only the app was public (decision B). The app was first created as a private app, with Streamlit authorized to read private repositories, verified privately, and then made public in *Settings → Sharing* without changing the repository's visibility. The planned follow-up, an anonymous check that the public app exposed no source code or repository content, was not completed (see *Production verification*). For the public release the owner decided to make the repository public, with no open-source license granted (see the README's *Copyright and usage*).
