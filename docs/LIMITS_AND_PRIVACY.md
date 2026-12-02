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

- **Session only.** Data lives in server memory for the browser session that imported it. There is no database, no file storage, no user accounts, and no persistence between sessions: a reload, a new tab, or a server restart starts afresh.
- **Session isolation.** Each session has its own data and work; no cache shared between sessions holds data values.
- **No telemetry.** Streamlit's usage statistics are turned off (`.streamlit/config.toml`). The application makes no network requests with your data. Server-side PNG export runs a local headless browser with the plotly.js bundled with Plotly, so nothing is downloaded; the font used in the dark theme is loaded from Google Fonts by your browser.
- **Logs.** Failures are logged with their exception types and code locations only, never exception messages, cell values, file contents, or names you typed. Log messages carry identifiers (an export's kind and ID, a cleaning operation's type), not names. Server-side PNG timings are logged. Libraries outside the application keep their own logging settings.
- **Exports.** Files contain what you export, without provenance rows. The PDF report contains names, counts, and rates only, never data rows or cell values.

## Security

This is a single-user analysis tool without authentication. It makes **no security guarantees**; do not upload data you are not allowed to process on the machine or service that runs it.

What it does to reduce risk:

- **Untrusted text is displayed literally.** File, sheet, and column names and cell values are escaped before they are shown, so they are never interpreted as Markdown, HTML, or links.
- **Spreadsheet formulas are never executed or created.** XLSX formulas are read as their saved values and never calculated. Exported CSV text that a spreadsheet could run as a formula is prefixed with an apostrophe, and exported XLSX text is always literal.
- **Workbooks are checked before they are read** (archive and part sizes, member count, shared text, worksheet grid, damaged, encrypted, or malformed archives and XML, and XML with a document type declaration). A high compression ratio alone is not refused.
- **Calculated columns are built with a guided builder only;** nothing you type is executed as code.

## Known limitations

- **Server-side PNG downloads (unresolved).** In the real-browser tests of Milestone 6.5, a server-side PNG download twice produced no file within 60 seconds (about 2 in 16 runs). After the changes of Milestone 6.6 it was not reproduced in six runs, and its cause is not established. Once, under a suspended overnight session, Kaleido reported that it could not close its browser, and the process did not exit afterwards; the 30-second limits now bound such a failure, but that behavior was not reproduced. The chart's own PNG button on the Analysis page draws in the browser and does not depend on the server.
- **Extreme CSV files.** CSV imports have no cell limit. A 20 MB CSV of very short cells could reach about 10 million cells and use much more memory than the measured workloads; this was not measured.
- **Memory across sessions.** The cleaning and analysis budgets apply per session and are estimates. There is no limit across sessions, so several large sessions on one server can together exceed its memory.
- **Cloud performance not verified.** All measurements are local (see [ARCHITECTURE.md](ARCHITECTURE.md), section 12). Memory limits, speed, Chromium, fonts, and the python-bidi wheel on Streamlit Community Cloud are verified only at deployment ([DEPLOYMENT.md](DEPLOYMENT.md)).
- **Text in reports.** The PDF report shapes no scripts: Arabic and Indic scripts are marked as unsupported, and characters the server's font cannot draw are marked `[?]`, with counts in the report.
- **Session-scoped work.** No project save or load, no export history, no collaboration, and no background jobs (see the product scope in [PRODUCT_SPEC.md](PRODUCT_SPEC.md), section 14).
- **Formats.** CSV must be UTF-8 and comma-separated; XLS, ODS, JSON, and databases are not supported.
- **Timing variance.** Local benchmarks varied by up to about two times between sessions on the same machine; they are indicative, not guarantees.
