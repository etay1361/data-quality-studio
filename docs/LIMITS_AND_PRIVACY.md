# Limits, Privacy, and Known Limitations

The resource limits the application enforces, how it handles your data, and what is known not to work or not yet verified. Values are the defaults in the current code; the rationale and measurements are in [ARCHITECTURE.md](ARCHITECTURE.md) (sections on XLSX resource safety and on performance and memory).

## Resource limits

| What | Limit | When exceeded |
|---|---|---|
| Uploaded file | 20 MB (Streamlit's upload limit and a server-side check) | The upload is refused. |
| XLSX worksheet | 3,000,000 cells in its effective grid (last row × last column with a value) | The workbook is refused with the reason, before it is read. |
| XLSX archive | 2,000 parts; 512 MiB per part and 1 GiB in total (declared); shared text at most 256 MiB and 3,000,000 entries; other up-front parts 64 MiB each | Refused before it is read. |
| CSV file | the 20 MB upload limit only; no cell limit | See *Known limitations*. |
| Cleaning history | 50 applied steps and about 256 MiB of earlier states (an estimate) | Applying is refused until you restore or reset; nothing is discarded automatically. |
| Analysis results and saved artifacts | about 128 MiB per session (an estimate; a development default, not a validated production limit) | Keeping the result is refused; nothing is evicted. |
| XLSX export | Excel's limits (1,048,576 rows, 16,384 columns, 32,767 characters per cell) and 2,000,000 cells | The XLSX button is disabled with the reason; CSV has no such limit. Nothing is truncated. |
| Large exports at once (XLSX, PDF) | 2 at a time per server process; others wait up to 120 s | The download fails with a generic message after the wait. |
| Server-side PNG | one image at a time; a request waits up to 30 s for the browser, and drawing is limited to 30 s | The download fails with a generic message; the browser is closed. |
| Trend Analysis | 100,000 periods | Refused with a suggestion to choose a longer period. |
| Charts | for example 20,000 Line points, 10,000 Scatter points (a reproducible sample beyond), 1,000 drawn Box outliers, at most 100 automatic histogram bins | Stated under the chart; the chart data holds what was drawn. |

## Privacy

These statements describe what the application's own code is designed to do, and what its tests check. They have not been independently audited, and they do not cover Streamlit, the browser, the hosting platform, or third-party libraries, which behave according to their own design and settings.

What the application controls:

- **Session only.** The application keeps imported data and all work in Streamlit's session state, in server memory, for the browser session that imported it. It has no database, no file storage of its own, no user accounts, and no project persistence: a reload, a new tab, or a server restart starts a new, empty session. Streamlit keeps a built download file in its own media storage until its cleanup; how long other components keep data in memory is outside the application's control.
- **Session isolation.** Each session's data and work are held in that session's state. The application's own process-wide caches (font and browser detection) hold no data values; the date-parsing cache lives only for one conversion (reviewed in Milestone 6.6).
- **No network requests with your data from the application's code.** Server-side PNG export runs a headless browser on the server with the plotly.js bundled with Plotly, configured not to load it from the internet. Streamlit and other libraries may make their own requests (for example the platform's usage statistics on Community Cloud, below).
- **External requests from your browser: the Inter font on every page, and YouTube on the Home page.** Neither carries data you import or produce. Both are described under [Third-party requests from your browser](#third-party-requests-from-your-browser).
- **The application's logs.** The application's own log calls record failures with their exception types and code locations, not exception messages, cell values, file contents, or names you typed, and their messages carry identifiers (an export's kind and ID, a cleaning operation's type) rather than names; server-side PNG timings are logged. Streamlit, Kaleido, and other libraries log according to their own settings and may record other details.
- **Exports.** Files contain what you export, without provenance rows. The PDF report is built from names, counts, and rates and contains no data rows or cell values.

### Third-party requests from your browser

Your browser, not the application's server, makes these requests. They carry no data you import or produce, but, like any request to a third-party server, they let the operator see your IP address and browser details, and that operator's own policies apply.

- **The Inter font (every page).** `.streamlit/config.toml` sets the interface font to Inter from Google Fonts, so your browser requests its stylesheet from `fonts.googleapis.com` and its font files from `fonts.gstatic.com`, locally and on Community Cloud alike. Without access to Google Fonts, the interface falls back to a system sans-serif font.
- **The walkthrough video (Home page only, Version 1.1.0).** Home embeds the product walkthrough from YouTube with Streamlit's own video element (`st.video`), which always uses YouTube's standard embed address, `www.youtube.com/embed/...`. The player loads when Home opens, before you press play. In a measurement on 16 December 2026 (headless Chrome, a fresh profile, no Google sign-in, the embed shown and not played), it requested content from `www.youtube.com`, `i.ytimg.com` (the preview image), `www.google.com`, `www.gstatic.com`, `fonts.gstatic.com`, `jnn-pa.googleapis.com`, and Google's advertising domains `googleads.g.doubleclick.net` and `static.doubleclick.net`, and YouTube set five cookies for `.youtube.com` (`VISITOR_INFO1_LIVE`, `VISITOR_PRIVACY_METADATA`, `YSC`, `__Secure-ROLLOUT_TOKEN`, `__Secure-YNID`). Pressing play loads the video itself from YouTube; Google's [privacy policy](https://policies.google.com/privacy) applies. YouTube's player chooses its own language and content, for example its interface language from your browser and the channel name the owner set. The other six pages do not load the player. If YouTube cannot be reached, the player area shows the browser's error page (checked with YouTube's hosts made unreachable); the rest of Home, its **Get Started** and **Try Sample Dataset** buttons, and the other pages keep working, and the **Watch on YouTube** link below the player points to the video for when YouTube is reachable again.

  YouTube also offers a privacy-enhanced embed address, `www.youtube-nocookie.com`. In the same measurement it set no cookies and made no requests to `doubleclick.net`. Streamlit's video element rewrites every YouTube address to the standard one, and Streamlit's general iframe element has neither 16:9 sizing nor full-screen support, so the privacy-enhanced address is not used. Avoiding all YouTube requests until a visitor asks for the video (a "click to load" preview) would need a custom component; it is recorded as a possible change, not implemented.

### Running locally compared with Streamlit Community Cloud

The application behaves the same in both places; the platform around it does not. On Community Cloud, Streamlit (the platform operator) runs the server, and some settings of `.streamlit/config.toml` are replaced by the platform ([Status and limitations](https://docs.streamlit.io/deploy/streamlit-community-cloud/status)).

| | Running locally | Streamlit Community Cloud |
|---|---|---|
| Where data is processed | Your computer or server | Streamlit's servers in the United States |
| Streamlit usage statistics | Off (`browser.gatherUsageStats = false`) | **On**: the platform sets `gatherUsageStats = true` |
| Cross-site request forgery protection | On (Streamlit's default) | **Off**: the platform sets `server.enableXsrfProtection = false` |
| Error details shown to users | Streamlit's default | Off: the platform sets `client.showErrorDetails = false` |
| Who can open the app | Whoever can reach the server | A private app: invited viewers, after signing in; a public app: anyone with its address |
| Logs | The terminal that runs Streamlit | The app's log in *Manage app*, for the app's developers |
| Upload limit (20 MB) | `.streamlit/config.toml` | The same setting (not replaced by the platform) |

Community Cloud's own terms and privacy policy apply to data processed there. Do not upload data to a deployed app that you are not allowed to process on a third-party service in the United States.

## Security

This is a single-user analysis tool without authentication. It makes **no security guarantees** and has not had an independent security review; do not upload data you are not allowed to process on the machine or service that runs it.

What the application does to reduce risk (design measures checked by its tests):

- **Untrusted text is displayed literally.** File, sheet, and column names and cell values are escaped before the application shows them, so that they are displayed as text rather than interpreted as Markdown, HTML, or links.
- **Spreadsheet formulas are not executed or created.** XLSX formulas are read as their saved values and not calculated. Exported CSV text that a spreadsheet could run as a formula is prefixed with an apostrophe, and exported XLSX text is written as literal text.
- **Workbooks are checked before they are read** (archive and part sizes, member count, shared text, worksheet grid, damaged, encrypted, or malformed archives and XML, and XML with a document type declaration). A high compression ratio alone is not refused.
- **Calculated columns are built with a guided builder only;** what you type is not executed as code.

On Streamlit Community Cloud the platform turns off Streamlit's cross-site request forgery protection (see the table above); this is outside the application's control.

## Known limitations

- **Server-side PNG downloads (unresolved).** In the real-browser tests of Milestone 6.5, a server-side PNG download twice produced no file within 60 seconds (about 2 in 16 runs). After the changes of Milestone 6.6 it was not reproduced in six runs, and its cause is not established. Once, under a suspended overnight session, Kaleido reported that it could not close its browser, and the process did not exit afterwards; the 30-second limits now bound such a failure, but that behavior was not reproduced. The chart's own PNG button on the Analysis page draws in the browser and does not depend on the server.
- **Dense CSV files.** CSV imports have no cell limit. Two synthetic CSV files close to the 20 MB limit, each about 10 million one-character cells (50 columns), were measured locally (Milestone 6.8): imported as numbers, the process peaked at about 480 MiB and kept about 170 MiB; imported as text, profiling and all quality checks completed with a process peak of about 480 MiB. These measurements cover those specific synthetic files and steps only; they do not establish a memory bound for every CSV file, for other steps (cleaning, analysis, exports) on such files, or for Community Cloud.
- **Memory across sessions.** The cleaning and analysis budgets apply per session and are estimates. There is no limit across sessions, so several large sessions on one server can together exceed its memory. On Community Cloud all sessions share one app, whose memory is between 690 MB and 2.7 GB according to Streamlit's documentation (subject to change); measured locally, the application process peaked at about 0.4 to 0.5 GiB for one large workload, and Chromium at about 0.63 to 0.82 GiB while a server-side PNG is drawn, so one session drawing a PNG can already exceed the lower figure. An app over its resource limits slows down or stops until it is rebooted.
- **Cloud checks still open.** All measurements are local (see [ARCHITECTURE.md](ARCHITECTURE.md), section 12). On Streamlit Community Cloud the sample workflow, CSV and XLSX exports, chart data and image export, English PDF reports, a PDF with Hebrew column names, a 100,000-row × 20-column dataset, and the Version 1.0.0 stabilization fixes were tested; not verified there: whether the image export used the server-side PNG path (and so its original format), isolation between concurrent sessions, the app's exact memory and CPU use, CSV files close to the 20 MB limit, and the time a cold start takes ([DEPLOYMENT.md](DEPLOYMENT.md#production-verification)).
- **Sleep and cold starts on Community Cloud.** On the free tier the app sleeps after 12 hours without traffic; the next visitor wakes it with a button and waits for it to start again, which takes noticeably longer than opening an awake app. A sleep, reboot, or redeploy ends all open sessions, and work that was not exported is lost. No keep-alive is implemented (deferred, INFRA-003). See [DEPLOYMENT.md](DEPLOYMENT.md#sleep-and-cold-starts).
- **Cleaning results.** Converted Date/time values are shown with a midnight time (`00:00:00`) in result tables. When the rows before and after an action cannot be matched one to one (repeated or new row labels), the *Last applied action* panel shows counts only, not the rows.
- **Text in reports.** The PDF report shapes no scripts: Arabic and Indic scripts are marked as unsupported, and characters the server's font cannot draw are marked `[?]`, with counts in the report.
- **Session-scoped work.** No project save or load, no export history, no collaboration, and no background jobs (see the product scope in [PRODUCT_SPEC.md](PRODUCT_SPEC.md), section 14).
- **Formats.** CSV must be UTF-8 and comma-separated; XLS, ODS, JSON, and databases are not supported.
- **Timing variance.** Local benchmarks varied by up to about two times between sessions on the same machine; they are indicative, not guarantees.
