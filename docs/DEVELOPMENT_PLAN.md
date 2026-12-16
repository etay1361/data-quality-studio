# Data Quality & Analysis Studio
## Development Plan — v1.1

- **Status:** Approved — v1.1
- **Product Specification:** PRODUCT_SPEC.md v1.1 — Approved
- **Technical Architecture:** ARCHITECTURE.md v1.2 — Approved
- **Design System:** DESIGN_SYSTEM.md v1.1 — Approved

**Development approach:** Incremental, test-driven where practical, review-gated implementation.

---

## 1. Development Objectives

Build a complete, reliable, portfolio-ready MVP of Data Quality & Analysis Studio.

Development must follow the approved product specification, architecture, and design system.

The project should demonstrate professional Python engineering, data analysis, modular design, automated testing, Git version control, and deployment.

The priority is correctness and maintainability rather than implementation speed.

## 2. Development Principles

1. Implement one approved task at a time.
2. Keep tasks small enough to understand, test, and review.
3. Do not implement features from future phases prematurely.
4. Separate application logic from Streamlit presentation.
5. Write focused tests for important processing behavior.
6. Validate user-facing functionality manually when relevant.
7. Explain every new module and its responsibilities.
8. Do not introduce major architectural changes without approval.
9. Never commit, push, or deploy without explicit authorization.
10. Finish each task with a clear report of changes and test results.

### Standard Task Workflow

Every implementation task follows:

**Plan → Code → Test → Review → Fix → Commit**

- **Plan:** Define the scope, affected files, expected behavior, and tests.
- **Code:** Implement only the approved scope.
- **Test:** Run relevant automated and manual checks.
- **Review:** Inspect the code, behavior, and architecture compliance.
- **Fix:** Correct defects identified during review.
- **Commit:** Create a focused Git commit only after approval.

A task is not complete merely because the code runs without an exception.

## 3. Phase 1 — Project Foundation

### Goal

Establish a clean, reproducible Python/Streamlit development environment and a minimal working application shell.

### Tasks

**1.1 — Local Environment**

- Verify Python 3.13.
- Create and activate `.venv`.
- Configure the VS Code Python interpreter.
- Verify Git availability.

**1.2 — Git Initialization**

- Create `.gitignore`.
- Initialize the local Git repository on `main`.
- Verify that `.venv` and secrets are ignored.

**1.3 — Project Documentation**

- Create `docs/`.
- Add the four approved Markdown documents.
- Verify file contents and names.
- Ensure the documents are consistent.

**1.4 — Dependency Setup**

- Define runtime dependencies in `requirements.txt`.
- Define development dependencies in `requirements-dev.txt`.
- Add appropriate `pyproject.toml` configuration.
- Install dependencies inside `.venv`.
- Verify package imports and versions.

**1.5 — Project Structure**

- Create only the approved package directories.
- Add required `__init__.py` files.
- Do not create feature modules or placeholder implementations of future features; they are added in the phase that implements them.
- Verify Python imports.

**1.6 — Streamlit Application Shell**

- Create `app.py`.
- Register six pages with `st.navigation` and `st.Page`.
- Create minimal page entry points.
- Configure page titles and basic empty states.
- Confirm navigation works.

**1.7 — Initial Design System**

- Configure the dark Streamlit theme.
- Implement the basic application layout.
- Create reusable UI helpers only where immediately needed.
- Verify consistent English, left-to-right presentation.

**1.8 — Testing Foundation**

- Configure pytest.
- Create an initial smoke test.
- Add the GitHub Actions test workflow.
- Confirm local tests pass.

### Phase 1 Acceptance Criteria

- The project runs from the selected virtual environment.
- Git tracks the project without tracking `.venv` or secrets.
- The approved documentation exists in `docs/`.
- All six pages are accessible.
- The basic dark theme and navigation work.
- pytest runs successfully.
- The initial CI configuration is valid.
- No future-phase business logic has been implemented.

### Current Progress

As of December 8, 2026: development, stabilization, production verification, and manual acceptance of Version 1.0.0 are complete. Open verification items are carried forward as known limitations ([LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md), [DEPLOYMENT.md](DEPLOYMENT.md)). The entries below are the record of each phase and milestone at the time it was completed.

- **Phase 1 — Project Foundation:** completed and committed (`feat: complete phase 1 foundation`).
  - Python 3.13 environment, Git repository, and a GitHub repository (private until the Version 1.0.0 public release).
  - The four approved documents in `docs/`.
  - Dependencies, `pyproject.toml`, and GitHub Actions CI.
  - Six-page application shell, dark theme, and design tokens.
  - pytest and Ruff checks.
- **Phase 2 — Import:** completed, reviewed, and accepted after manual user acceptance testing.
  - CSV and XLSX import with the 20 MB limit enforced on the server.
  - Worksheet selection and header-row selection.
  - Preview of the first 10 data rows, with file and dataset metadata.
  - Synthetic e-commerce sample dataset with documented quality issues.
  - Protected Original and initial Cleaned datasets.
  - Confirmation before replacing an active dataset.
  - Session persistence across reruns and page navigation.
  - Clear handling of invalid, malformed, and unsupported files.
  - Page modules moved from `pages/` to `views/` to avoid Streamlit's legacy multipage routing (ARCHITECTURE.md, section 3).
  - Data-integrity fix, completed and approved after manual review: CSV values are read as exact text and converted only without loss, so leading zeros (`007`) and long numeric codes are preserved. Only empty cells are missing values; markers such as `N/A` stay text and are reported. CSV column types can be reviewed on the Import page: any column can be kept as text, and a conversion that changes values shows before → after examples directly below the type table and requires explicit acceptance before importing.
- **Phase 3 — Profiling & Quality:** completed and committed (`feat: complete custom quality rules phase`).
  - Milestone 1 — Profiling: completed and approved after manual review. Dataset overview, column overview with search and sorting, column details with statistics and charts, stored versus likely semantic types (including identifier detection for codes such as `ORD-100001`), recognition percentages, paginated access to every mismatching value, informational conversion recommendations, a Focused Range histogram view, Original/Cleaned selection, and caching per dataset version.
  - Milestone 2 — Automatic Quality Checks: completed, approved after manual QA, and committed (`feat: complete quality analysis and issue review workflow`). Six checks, the Quality Score, the run engine with failure isolation, results per source and version with Outdated detection, the Quality page (overview, check results, Issue Explorer with persistent multi-selection), and review statuses with content-based identity.
  - Milestone 3 — Custom Quality Rules: completed in four steps (rule engine, rule state, Quality page section and rule builder, final QA and documentation), accepted, and committed. Six rule types with semantic column compatibility, Invalid rules with reasons and no redirection, rule revisions, one-rule and enabled-rule runs (including explicit runs of disabled rules), results per source with run time and Outdated detection, failure reasons and paginated failing rows, all separate from the Quality Score.
- **Phase 4 — Cleaning & State:** in progress.
  - Milestone 1 — Cleaning Foundation: completed in six reviewed steps (contracts, snapshots and memory accounting, history, pipeline, dataset and state integration, final audit), approved, and committed (`feat: complete phase 4 cleaning foundation`). It provides no cleaning action or page by itself. Operation contract, isolated execution, previews with full-result fingerprints, verified atomic Apply, snapshot history with Restore, Reset, and released restore points, history limits, monotonic Cleaned versions, and freshness of Profiling and Quality results (ARCHITECTURE.md, section 7).
  - Milestone 2 — Missing Values & Duplicates: completed, approved, and committed (`feat: implement cleaning missing values and duplicates`). Fill with a fixed value, the mean, median, or mode, or by forward or backward fill; dropping rows with missing values; and exact duplicate-row removal (keep first). Type-preserving and exact, with deterministic results and recorded settings (ARCHITECTURE.md, section 7.6; PRODUCT_SPEC.md, section 7). No Cleaning page yet.
  - Milestone 3 — Text Cleaning & Data Types: completed, approved, and committed (`feat: implement text cleaning and type conversion`). Trimming (optionally collapsing repeated spaces), lower and upper case, whole-value and literal within-text replacement (including replacing with a missing value), and all-or-nothing conversion to Integer, Decimal, Boolean, Date/time (explicit or unambiguous format, optional time zone), and Text, using Import's and Profiling's parsing rules (ARCHITECTURE.md, section 7.6; PRODUCT_SPEC.md, section 7). No Cleaning page yet.
  - Milestone 4 — Numeric Cleaning & Columns: completed, approved, and committed (`feat: implement numeric cleaning and column operations`). Column renaming and deletion, plus the approved numeric rounding (ties half away from zero, on the decimal value) and scaling (exact; integer results must be whole; decimal approximations are warned about in the preview; overflow and precision loss below the normal range are refused). With Milestone 4, every operation listed in task 4.1 has a backend implementation.
  - Milestone 5 — Action Builder & Preview/Apply UI: completed, approved, and committed (`feat(cleaning): complete milestone 5 action builder and preview apply UI`). The Cleaning page offers all eleven actions in six categories with type-filtered columns and typed inputs, previews through the pipeline (change summary, warnings, before/after samples with the affected columns highlighted, settings used), refreshes the preview when its settings change, applies the current preview exactly once, and then shows the success message and a read-only result of the last applied action next to the workflow.
  - Milestone 6 — Applied Steps, Restore/Reset, and Quality Impact: in progress. 6A (Applied Steps history) completed, approved, and committed with the Dataset Explorer (`619b879`, `feat(cleaning): add applied steps history and dataset explorer`): the Cleaning page lists Original and every applied step with its action, columns, versions, changes, warnings, and settings, marking the current step and released restore points. 6B (Restore and Reset) completed, approved after manual testing, and committed (`feat(cleaning): add restore and reset with confirmation`): Restore on earlier restorable steps and Reset to Original, each after an inline confirmation listing the steps it discards, cancelled safely when the history changes first. 6C (Quality Impact) completed, approved after manual acceptance testing, and committed (`feat(cleaning): add quality impact comparison`): the Cleaning page compares Original with the current Cleaned data (missing cells, duplicate rows, rows, and columns, with neutral differences and explanations, and missing cells by column as a chart and a full table, matched by exact name), cached per version.
  - Interactive Quality Dimensions (enhancement of Quality Impact). Phase 1 implemented, automated tests passed, partial manual acceptance (main flows checked; full acceptance pending): a dimension selector with Overview (the default, the four 6C counts), Missing values (changed or all columns, focus on columns, shares of rows), Duplicates (repeated rows, duplicate groups, rows in groups), and Structure (rows, columns, removed, added, and type-changed columns), each with cards, a chart, and a table; results are computed per dimension when first needed and cached per version. Phase 2 (Validity) implemented, awaiting acceptance: the enabled custom rules evaluated with the Quality rule engine on Original and Cleaned, rows failed of checked per rule, rules that cannot be evaluated shown with their reason (never as zero), cached per version and rule revision. Phase 3 (Consistency) implemented, awaiting acceptance: formatting inconsistencies and type mismatches per column from the Inconsistent Text and Mixed Types checks (Issue findings only, fuzzy matching off, each cell counted once), compared only where the same check measured a column in both datasets, with reasons for every other column; computed lazily and cached per version.
  - Dataset Explorer (intermediate feature, before 6B): completed, approved, and committed (`619b879`). A shared, read-only, paginated table (`ui/explorer.py`) shows the active dataset's Original on Import and Original or Cleaned (default) on Cleaning, with 5 to 100 rows per page, continuous Row positions, and pages kept or clamped as the data changes; `SourceData.rows` reads only the visible rows.
- **Phase 5 — Analysis & Visualizations:** completed and approved (Milestones 5.1 to 5.8). Final verification: 2,302 tests passed; Ruff lint, Ruff format check, and git diff --check passed. Remaining limitations recorded under Milestones 5.2 to 5.8 carry over to Phase 6 (Export Center, chart export, and deployment checks).
  - Milestone 5.1 — Analysis Sources and Workspace: implemented, awaiting review. Analysis contracts with deep-frozen configurations; source references and resolution (Cleaned by default, Original, saved tables, the Enriched workspace, temporary results); provenance with durable lineage and derived, transitive freshness guarded against cycles and missing references; workspace state with one latest result per work area, the saved-artifact and Enriched-workspace foundations (explicit, validated regeneration that keeps the previous workspace on failure), a separate configurable analysis memory budget that refuses rather than evicts, and clearing on dataset replacement; the Analysis page's source selector and context, five collapsible work areas with honest empty states, and Saved results. Quick export moved to 5.2.
  - Milestone 5.2 — Filters & Sorting: implemented, awaiting review. Typed conditions by stored column type (the approved operator table), one global AND/OR, explicit missing and blank handling, date semantics in the column's time zone, deterministic multi-column sorting; draft versus applied settings with reset, clear, and confirmed removal; applied filters consumed downstream only for the selected source and only while current; paged results with input, result, and excluded rows; named table saving; quick CSV and XLSX export (formula-safe, Excel limits refused) prepared on request for the exact result. Final review fixes applied, awaiting approval: formula protection and XLSX text checks by value in every column that can hold text (category included); typed decimals kept exactly (`Decimal`) and compared exactly with whole-number and exact-decimal columns; the time zone of date/time object columns recognized, with mixed zones refused; unexpected Run and Save failures logged and shown plainly, keeping the previous result; saved tables listed as sources at once; exact decimals beyond 15 significant digits written to XLSX as text with a note. Deferred, to be addressed later (review findings 5, 6, 8): accessible labels for the icon-only buttons (remove, move up, move down), which now rely on their tooltips; prepared export files are not counted in the analysis memory budget, and the download button registers their bytes again on every rerun (bounded to two files for the current result); additional CSV formula-injection defence in depth (full-width = and +, and | or % prefixes). For Milestone 5.3 (review recommendation): Group By must store its `InputChoice` (SOURCE or APPLIED_FILTERS) in its own configuration, so changing between them is recognized as a settings change.
  - Milestone 5.3 — Group By & Aggregations: implemented and approved. One or more grouping columns (missing values as their own group, ordered like an ascending sort), measures with the nine approved functions by stored column type (several per column under unique output names), explicit input choice (the selected source or its current applied filters, stored with the settings, never a fallback), defined missing-value semantics (Row, Non-null, and Distinct counts distinct; a group with no value gives a missing result, never 0; sample standard deviation, missing below two values), exact whole-number and Decimal arithmetic, draft versus applied settings with reset and clear, paged results, named table saving, and quick CSV and XLSX export through save and export sections now shared with Filters & Sorting. Deferred, to be addressed later (final review findings): Average, Median, and Standard deviation of whole numbers beyond 2^53 use floating point (only Sum is exact); the column-type cache drops a filter result's entry on any other cache write, so its columns are re-read (correct, slower); columns mixing exact decimals with whole numbers or floats are Mixed and get counts only (column-type rules); category columns group in value order, not category order (as Filters & Sorting sorts); working memory while grouping is not counted in the analysis memory budget (only results are); no page tests yet for paging through many groups, the unordered-groups note, or XLSX output of exact decimal and very large whole-number results.
  - Milestone 5.4 — Calculated Columns: implemented and approved. One explicit Enriched workspace per dataset (Original, Cleaned, or an eligible saved table), offered as a source at once without switching the selected source; a guided builder (number, text, and date operations, including power and modulo; typed operands and constants; no expression execution); explicit previews bound to their settings and the workspace revision; names unique ignoring case; dependencies derived from operands, with edits recomputing dependents, renames followed, breaking edits refused, and confirmed cascade removal; adding and editing refused while the workspace is Outdated, with explicit, all-or-nothing regeneration; every change a new revision (results read from earlier revisions become Outdated) built atomically within the memory budget; saving the Enriched data as a named table recording its exact revision; quick CSV and XLSX export. Deferred, to be addressed later: conditional (if/else) calculations; per-column freshness (any change makes every reader of the workspace Outdated); an exact-decimal column with no value is stored as a float column; an object column of the base with only missing values is Empty and offers no calculations, and Filters & Sorting still classifies a calculated column with no value as Empty; dates are limited to years 1 to 9999 (1678 to 2261 for nanosecond columns); float rounding, writing numbers and dates as text for Combine, and exact whole-number and decimal arithmetic run value by value (slower on large columns: Combine of a number and a date column takes about 7 seconds per million rows); a new revision copies masked-integer, time-zone, and categorical columns again (only NumPy buffers are shared), so memory during a change can briefly hold those columns twice.
  - Milestone 5.5 — Trend Analysis: implemented and approved. A Date/time column by stored type; day, ISO week, month, quarter, and year periods in the column's own time zone; the Group By measures per period (computed by Group By); every period between the first and last listed (No data periods: counts 0, other measures missing); partial first and last periods marked; rows without a date counted; period-over-period change and percentage change (divided by the absolute previous value; missing for a zero base, counted); trailing moving averages of 2 to 366 periods, missing until the window is complete or when a value in it is missing; the selected source or its applied filters (Enriched and saved tables included); draft and applied settings, provenance, freshness, paged results, saving, and quick CSV and XLSX export. Verification: 2,240 tests passed (33 new); Ruff lint, Ruff format check, and git diff --check passed. Deferred, to be addressed later: forecasting (not part of the MVP); partial periods are judged from the data's first and last dates only (no user-supplied coverage dates, and gaps inside the data are No data periods, not partial ones); weeks follow ISO 8601 only (no Sunday-start weeks or fiscal calendars); changes compare consecutive periods only (no same-period-last-year comparison); moving averages of whole numbers beyond 2^53 use floating point; at most 100,000 periods.
  - Milestone 5.6 — Visualizations: completed and approved. Bar, Line (date periods or numbers), Scatter, Histogram, Box, and Donut charts from bounded chart data; an independent chart source (the selected source, its applied filters, the latest Group By or Trend Analysis result, or a saved table), never a fallback; columns by stored type; Group By measures; category windows with Other recomputed from rows or left out (always disclosed); real values distinguished from synthetic groups; series and slice limits with Other; reproducible scatter sampling (10,000 points) and outlier sampling (1,000); explicit generation with draft and applied settings; chart data paging and CSV/XLSX export; named saved charts with their exact chart data, settings, and lineage, drawn again from the snapshot; browser-side PNG download; the generic placeholder panel removed. Verification: 2,274 tests passed (34 new); Ruff lint, Ruff format check, and git diff --check passed. Deferred, to be addressed later: deleting, renaming, and managing saved charts (5.7); server-side PNG export with Kaleido and its Streamlit Community Cloud verification (6.2); the browser PNG download is configured and tested through the chart's settings only, not yet exercised in a real browser; histogram bins, box statistics, and plotted values use floating point (the chart data keeps the measures exact); a Line chart is limited to 20,000 points; no colour choice, log scales, or chart annotations; values of Mixed and Other columns are labelled as text.
  - Milestone 5.7 — Saved Analysis Artifacts: completed and approved. One place to manage saved tables and charts on the Analysis page: memory usage against the budget; search by name and filters by type, freshness, and work area; details with freshness reasons, dependencies as recorded and as they are now, steps, and transitive dependents; historical snapshots and charts drawn again from their stored data; CSV, XLSX, and browser PNG export; rename keeping identity, snapshot, and lineage (names unique ignoring case); deletion after a confirmation naming every dependent result, saved result, and the Enriched workspace and the memory freed, deleting only that result and never cascading, recomputing, or relinking. Verification: 2,286 tests passed (12 new); Ruff lint, Ruff format check, and git diff --check passed. Deferred, to be addressed later: deleting several results at once; undo; renaming changes no recorded names in dependents (shown with the current name in details); the memory figure is an estimate of retained analysis data, not process memory.
  - Milestone 5.8 — Analysis Integration & Testing: completed and approved. End-to-end workflow and page tests across Import, Cleaning, every work area, saved results, and dataset replacement; precision fixes: exact Decimal sums and medians, statistics, trends, calculations, and charts of whole numbers beyond floating point (previously OverflowError), and, in a final numeric pass, floating-point statistics without intermediate overflow (results beyond the range, or of infinite values, missing by policy), exact statistics and moving averages of whole numbers above 2^53, independent exactly rounded changes and percentage changes, exact donut shares, and a warning for Bar and Line values that cannot be drawn. Checked: Reset and Restore give new Cleaned versions, so nothing becomes Current again; dependents through temporary results and Enriched revisions are found; the app server starts headless and serves the page. Verification: 2,302 tests passed; Ruff lint, Ruff format check, and git diff --check passed. Remaining, by severity (to be addressed in the pre-deployment milestones of Phase 6). Medium: the browser workflow and the PNG download are not exercised in a real browser (no browser automation here); prepared export files are not counted in the analysis memory budget; transient peak memory while building results, revisions, and exports is not limited (only retained memory is); Streamlit Community Cloud is unverified until deployment. Low: floating-point columns are computed in floating point (exactly only where it would overflow or lose whole numbers); a Group By float result beyond the range is missing by policy; huge whole numbers that cannot be drawn are left out of figures with a warning (counted); recorded names in dependents after a rename; no bulk deletion or undo.
- **Phase 6 — Export, Hardening & Deployment:** completed and approved (Milestones 6.1 to 6.8). The cloud checks that remained open are carried forward as known limitations.
  - Milestone 6.1 — Tabular Export: completed and approved. The Export page lists Original, Cleaned, the Enriched workspace, saved tables (saved filtered data included), and saved charts' chart data, never temporary results, with search, type and freshness filters, freshness reasons, and CSV and XLSX downloads built on click from the exact snapshot shown (D1), refused XLSX above 2,000,000 cells (D2, provisional), Outdated warnings and file names ending with (Outdated) (D3), and data-only files (D4). Analysis Quick export uses the same deferred downloads (no Prepare step; no export bytes in the session). Verification: 2,319 tests passed in 150.27 seconds (exit code 0) on a clean rerun, with no test, timeout, or implementation changes after an earlier run's load-related AppTest timeout; Ruff lint, Ruff format check, and git diff --check passed. Remaining (carried to 6.5 browser checks, 6.6 performance, and 6.8 deployment): the browser's message when a build fails is Streamlit's generic one (expected refusals are shown before the click); generated files stay in Streamlit's media storage until its cleanup on a later run, and a captured snapshot until the next run; building a file uses transient memory about its size (XLSX more), not limited beyond the cell budget, to be measured in 6.6; deferred downloads were verified with Streamlit's own media file manager and AppTest, not yet by clicking in a real browser (6.5).
  - Milestone 6.2 — Chart Export: completed and approved. Server-side PNG for saved charts on the Export page with Kaleido 1.5.2 (added to requirements.txt; `chromium` in packages.txt for Streamlit Community Cloud): drawn on click from the saved chart data and settings, never recalculated, 2,400 × 1,400 pixels in the app's styling, Outdated names, not offered (with the reason) where Kaleido or a browser is missing, one browser at a time, nothing retained; browser-side PNG and chart-data CSV/XLSX unchanged. Local feasibility (Windows, Python 3.13, Plotly 7.1, Chrome): all six chart types drawn; about 1.7 to 2.3 seconds per image (a browser per image), headless Chrome peak about 175 MiB; availability check about 0.7 seconds once per process; packages about 1.7 MB. Verification: 2,338 tests passed in 202.46 seconds (exit code 0), 19 new, no failures, errors, or skips; actual PNG images generated locally for all six chart types; Ruff lint, Ruff format check, and git diff --check passed. Remaining: Streamlit Community Cloud is not verified (chromium from packages.txt, its fonts, and memory, at deployment in 6.8); the PNG downloads are not yet clicked in a real browser (6.5); image time and memory under load are measured in 6.6; each image starts a browser (a persistent one was measured faster, about 0.15 to 0.3 seconds, but would hold its memory between exports).
  - Milestone 6.3 — PDF Quality Report: completed and approved. The Export page's Quality report: the seven sections (all by default, fixed order, none refused), built on click from one consistent snapshot taken when the page ran (never the session), with ReportLab only; identity, versions, data-as-of and generated times; each quality and rule result labelled Current or Outdated with its version; missing results stated; profile, scores, coverage, findings (sized in cells, rows, or the column) with review statuses, rule results, cleaning steps, and Original/Cleaned counts as the application computes them; no cell values; repeated table headers, header, and "Page n of N" footer. Text (final Unicode hardening): the Unicode Bidirectional Algorithm through python-bidi 0.6.12 (added to requirements.txt; levels for the whole paragraph, each wrapped line reordered and mirrored when drawn; Hebrew points kept on their letters), DejaVu Sans through `fonts-dejavu-core` (added to packages.txt, with chromium), visible and counted markers for missing glyphs and unshaped scripts; layout checked with DejaVu Sans (no words broken in table headers; Outdated shown in KPI labels). Verification: 2,394 tests passed in 193.89 seconds (exit code 0), 56 new since 6.2, no failures, errors, or skips; representative reports generated and inspected page by page with Arial, with DejaVu Sans 2.37 (as on Streamlit Community Cloud), and with the Bitstream Vera fallback (the e-commerce sample; a Unicode report with Hebrew dataset, column, and rule names, mixed Hebrew and English, numbers, brackets, points, long wrapped names, Arabic, CJK, and accents); Ruff lint, Ruff format check, and git diff --check passed. Limitations: Streamlit Community Cloud is not verified (fonts-dejavu-core and the python-bidi wheel, at deployment in 6.8); without DejaVu, Liberation, Arial, or Segoe UI the report falls back to Bitstream Vera and prints Hebrew as [?] (disclosed); no letter shaping (Arabic and Indic scripts are marked, by scope); CJK and Hebrew cantillation have no glyphs in DejaVu Sans and are marked; ReportLab does not position marks, so Hebrew points rely on the fonts' default placement (checked with DejaVu Sans and Arial); a paragraph split across pages is resolved separately on each page; the PDF download is not yet clicked in a real browser (6.5); report time and memory on large datasets are measured in 6.6.
  - Milestone 6.4 — Export Interface: completed and approved. The Export Center in four sections (Datasets with Original, Cleaned, and Enriched; Saved analysis tables; Saved charts with chart data and PNG; Data quality report), each with an overview table, the choice of one item, and a card with provenance, size, saved time, freshness, and Outdated warnings; empty states that say what to do next; search and a freshness filter from six saved items; what each report section will contain, next to the section choice; temporary results never listed. Reuses the 6.1–6.3 exports unchanged (no new dependencies or export semantics); only the chosen item of each section is checked and offered. Verification: 2,401 tests passed in 1,937.02 seconds (exit code 0; the run was about ten times slower than the previous suite, with no failures or timeouts, and the affected tests ran in their usual time on their own), 7 more than after 6.3 (old Export page tests rewritten for the new layout), no failures, errors, or skips; Ruff lint, Ruff format check, and git diff --check passed. Remaining: the page is not yet exercised in a real browser (6.5); no pagination of the overview tables (Streamlit's table scrolls); the search is by name only.
  - Milestone 6.5 — End-to-End Testing: completed and approved, with outstanding reliability issues (unresolved; their deferral to Milestone 6.6 was explicitly accepted). End-to-end tests through all six pages (`tests/integration/test_end_to_end.py`: the sample, a problematic workbook, edge-case datasets, a refused file without data rows, a 50,000-row dataset, Restore and Reset, session isolation and replacement; every export checked against its source) and opt-in real-browser tests (`tests/browser`, `DQS_BROWSER_TESTS=1`: a real headless Chrome driven through `choreographer`, already installed with Kaleido; real uploads, navigation, browser-side and server-side chart PNGs, and CSV, XLSX, PDF downloads compared with in-process exports; a Reset and the Outdated files that follow). Defect fixed: the sidebar's build label still read "Phase 3 Quality" (now "Phase 6 Export & Deployment", with a regression test). Verification: 2,409 tests passed and 2 skipped (the opt-in real-browser tests, as designed) in 254.44 seconds (exit code 0), 8 more passing tests than after 6.4, plus 2 new opt-in real-browser tests; Ruff lint, Ruff format check, and git diff --check passed. The real-browser tests were run separately (DQS_BROWSER_TESTS=1); their final run passed (2 passed in 47.43 seconds). Open: an intermittent real-browser failure is unresolved: in the sample journey, clicking the server-side "Download PNG" twice produced no file within 60 seconds (2 of about 16 runs of that journey after the test's wait for Streamlit's running state was corrected; neither occurrence was captured with the server log, added afterwards; 8 later runs with it passed). Whether the cause is the test's timing or the deferred PNG generation itself is not established; if it is the product, a user's PNG download could occasionally fail to arrive (to be examined in 6.6 with the image-export reliability work). Separately, one run's Streamlit server did not start within 60 seconds (its log was empty); it began as the stability loop was interrupted, and was not reproduced; XLSX formula cells are read as their cached values, so a workbook saved without them (generated by a script, not Excel) imports those cells as missing without a notice (a product decision is needed: warn, refuse, or keep the formula text); the browser tests are opt-in and not run in CI; Streamlit Community Cloud is verified in 6.8 and benchmarks are in 6.6.
  - Milestone 6.6 — Performance and Reliability: completed and approved, with its residual limitations accepted for this milestone only (not as deployment approval). A benchmark harness (`scripts/benchmark.py`: the sample, 50,000 rows, 100,000 × 20, a CSV and workbooks close to 20 MB, and concurrent exports; time, process and Chromium RSS, retained data, and live data after replacement) with results in docs/ARCHITECTURE.md section 12: every D4 target met for 100,000 × 20 on this machine; after a replacement the live pandas and NumPy data is 0.0 MiB (the remaining RSS is allocator retention; evidence against a leak in these scenarios, not proof that no leak exists). XLSX resource safety (`core/ingestion/xlsx_guard.py`): the archive and the parts openpyxl loads are checked before any workbook loading (member count, declared and actual sizes, shared strings, damaged, encrypted, or malformed archives and XML, document type declarations), and the chosen worksheet is scanned in a bounded stream before it is read (3,000,000-cell effective grid, D1); a high compression ratio alone is never refused. Formula cells without a cached result are counted for the imported rows and announced in the Import preview (D2; cached values unchanged, nothing calculated). PNG export: a 30 s wait for the browser and a 30 s drawing limit (D3), with failures and timings logged without chart content and the lock and browser released. At most two XLSX or PDF builds at a time (D6: concurrent exports peaked 673 MiB before, 440 MiB after). Privacy: failures logged by type and code location only (`core/common/diagnostics.py`), export identities without user names, deferred builders raising plain errors, the date-parsing cache conversion-local (D5); application warnings, errors, and PNG timings now reach the server log. Mandatory 6.5 issues: PNG downloads — five diagnostic browser runs and one final run after the changes (one harness failure while the page loaded, fixed; then every run passed, PNGs drawn in 1.6 s with no wait); the intermittent failure was not reproduced and its cause is not established (one product-side failure was seen in the benchmark: "Couldn't close or kill browser subprocess" during an overnight-suspended session, after which the benchmark process did not exit; now bounded by the 30 s limits, but the lingering process was not reproduced); the browser tests' PNG deadline now covers the whole export (90 s), and failures report the server log and the browser's download events. Browser-test server start: not reproduced in six runs; the harness now detects an early exit, waits up to 120 s, reports the exit code and log, and kills a server that does not stop; its cause is not established. Verification: 2,452 tests passed and 2 skipped (the opt-in real-browser tests) in 221.54 seconds (exit code 0), 43 more than after 6.5; the final real-browser run passed separately (2 passed in 29.53 seconds); Ruff lint, Ruff format check, and git diff --check passed. A first full run had one failure, in a new test only (it depended on the order of tests; fixed, then the suite was run once more). Remaining (unresolved): the intermittent PNG download failures and the browser that could not be closed (causes not established); Streamlit Community Cloud memory and speed, unverified (6.8); no process-wide memory budget across sessions; CSV imports have no cell limit (a 20 MB CSV of tiny cells could reach about 10 million cells; not measured, a decision for a later milestone); timings on this machine vary by up to about two times between sessions.
  - Milestone 6.7 — Documentation: completed and approved. README rewritten as the project's front page (product, capabilities, technology, architecture, setup on Windows, macOS, and Linux, tests, measured performance, limits, deployment status, documentation index); new [USER_GUIDE.md](USER_GUIDE.md) (the six pages, an example workflow with the sample dataset, troubleshooting), [LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md) (every resource limit, privacy, security posture without guarantees, and known limitations, including the unresolved PNG reliability issue, the extreme-CSV risk, memory across sessions, and unverified cloud performance), and [DEPLOYMENT.md](DEPLOYMENT.md) (prerequisites and the verification required in 6.8); ARCHITECTURE and PRODUCT_SPEC corrected where they had fallen behind the implementation (the export manager's contract, Kaleido and python-bidi no longer proposed, the deployment guide linked). No application behavior changed. Verification: every internal link and heading anchor in README, docs, and sample_data/README.md resolved (42 links), and every file path the new documents name exists; the documented commands were checked (the app started headless and answered its health check, `scripts/benchmark.py --help`, `pip check`, and test collection: 2,454 tests, matching 2,452 passed and 2 opt-in browser tests skipped at 6.6); figures and limits were checked against the code and the 6.6 measurements; Ruff lint, Ruff format check, and git diff --check passed. The application test suite was not rerun (no application code changed). Decisions at completion: the README names the repository (https://github.com/etay1361/data-quality-studio, from the Git remote); no license is added at this stage (the README says none is granted); and the cleaning history's two limit messages, which suggested releasing restore points (an action the Cleaning page does not offer), now name only Restore and Reset (`core/cleaning/history.py`; no new functionality), with focused regression tests.
  - Milestone 6.8 — Deployment: completed and approved, with its open checks carried forward as known limitations. 6.8A (pre-deployment readiness) prepared: decision B, a private GitHub repository with a publicly accessible app; Streamlit's documentation confirms that an app deployed from a private repository is private and that developers can make it public (Settings → Sharing), but does not say whether a public app links to its source, so this is checked before the app is made public. Privacy documentation now separates local behavior from Community Cloud (US hosting, platform usage statistics on, cross-site request forgery protection off, error details off, as the platform sets them); the deployment guide gives the platform's documented limits (Debian 11, Python chosen once at creation, 690 MB to 2.7 GB memory, 0.078 to 2 CPU cores, sleep after 12 hours) and exact steps: push and CI, create the private app with Python 3.13, verify privately, check the source exposure, make only the app public, rollback. Dense CSV measurements (about 10 million one-character cells close to 20 MB: process peak about 480 MiB) are documented for those synthetic files only, not as a general bound. Readiness review: all 44 runtime packages resolve as binary wheels for CPython 3.13 on glibc 2.31 (Debian 11); no secrets, credentials, local paths, personal data, or generated files in the tracked tree or in any of the 33 commits (all authored with a GitHub noreply address). Unresolved and kept: the server-side PNG reliability issue and memory across sessions; Community Cloud memory and CPU against the measured workloads (about 0.4 to 0.5 GiB for the application and 0.63 to 0.82 GiB for Chromium while drawing a PNG) are verified after deployment. 6.8B: `main` pushed to the private repository (74fcbcf, a normal fast-forward); its CI run on Linux (Python 3.13.18) failed one test of 2,454 (2,451 passed, 2 skipped): `test_paragraphs_that_split_across_pages_stay_in_logical_order`. Cause, reproduced locally with DejaVu Sans (the font of the Linux runner) and confirmed against UAX #9: a product bug in the PDF report's right-to-left text, the 6.3 limitation that a paragraph split across pages was resolved separately on each page. A part continued after a page break was reordered without the text before it, so a number starting the part ("33" continuing "...שורה 33") was drawn on the left instead of in its right-to-left run; with Arial (Windows) no part happened to start with a number, so the test passed locally. Fixed in `core/exporting/report_text.py`: the parts of a split paragraph keep the whole paragraph's text and their offset, and are reordered with the paragraph's levels; the test's assertion was correct and is kept. Regression tests choose the page break before a line that starts with a number whatever the font's metrics (system font and Bitstream Vera; two breaks over three pages); they fail without the fix. 6.8C: the fix (a441ca0) pushed to `main`; the app is deployed at <https://data-quality-studio.streamlit.app> and public, with the repository kept private. Tested on the platform: the sample, CSV and XLSX exports (filtered exports compared with expected results), chart data and image export, English PDF reports, a PDF with Hebrew column names, and a 100,000 × 20 dataset whose report matched the expected row, duplicate, and missing-cell counts. Not verified: the original PNG format and the server-side export path, concurrent-session isolation, anonymous source access after the app was made public, exact cloud resource use, and CSV files close to the size limit; the exact dependency versions of the CI run are not available. (Decision B, a private repository with a public app, applied until the Version 1.0.0 public release, below.)
- **Version 1.0.0 (branch `release/v1.0.0`):** completed and approved; merged into `main` through pull request #1 (`7deda3f`) after its CI run passed. Charts: Bar, Line, and Donut can plot existing values (the default for Group By and Trend results and saved tables) without any aggregation: exact values, repeated category or category-and-series keys refused with what to do, no Other and no combined series (left-out categories and series disclosed), donuts limited to their eight slices, and date lines on the dates themselves; series and other optional settings moved under Advanced chart settings; accurate automatic titles and measure names (Sum of “Sum of unit_price”); saved charts without a plot mode unchanged. PDF report: findings grouped by check, kind, columns, severity, and review status, with totals labelled as possibly overlapping; duplicate groups, rows in duplicate groups, and redundant rows distinguished; section and run headings kept with what follows. Branding: Version 1.0.0 in `pyproject.toml`, the sidebar, and the report's footer and metadata, from one constant checked against `pyproject.toml`. Documentation updated for the deployed status and the verified and open cloud checks. Verification: focused regression tests, Ruff lint, Ruff format check, and git diff --check; the full suite runs in the pull request's CI.
- **Version 1.0.0 stabilization (branch `fix/v1.0.0-stabilization`):** completed and approved; merged into `main` through pull request #2 (`90f02e7`) after its CI run passed (2,540 passed, 2 skipped; the two opt-in real-browser tests passed separately); no version change. From manual production acceptance testing: BUG-001, rule editing opens inside the selected rule's panel, prefilled for all six types, closed by Cancel or by choosing another rule, its inputs never carried over; UX-002, the Last applied action panel shows the committed result (counts, affected columns with types, changed rows now and before, removed rows), read page by page from the current data, and Restore and Reset show the Cleaned data now current; UX-004, Trend Analysis always shows the Date column selector (disabled with guidance when there is no Date/time column, automatic with one, explicit with several, stale choices flagged); BUG-005, date conversion in three modes (Detect automatically with mixed formats, Mixed formats, Specific format), with an explicit Day first or Month first choice for ambiguous slash dates, a per-column reading before preview, and the all-or-nothing guarantee kept; the sample's `order_date` converts, and its monthly trend is checked against an independent reading. INFRA-003 (cloud availability) was investigated only; recommendations are in the stabilization report, and nothing about the deployment changed. Production verification (December 8, 2026): right after the merge the Cleaning page of the deployed app failed with an import error, although CI passed for the same commit, and other pages still showed the previous behavior; after the owner rebooted the app from *Manage app*, the error was gone (suspected cause, not confirmed: the running process combined newly deployed files with modules it had already loaded); after the reboot, a fresh anonymous browser session on the public app confirmed the new code by behavior that only it has (the version label alone was not taken as proof) and all four fixes: the rule editor in place with revision 2 saved; Detect refusing to guess 7 ambiguous slash dates, then all 988 dates converted with Month first; the committed result panel (988 rows and cells changed in one column); the Trend date column automatic on Cleaned and disabled with guidance on Original; and a monthly trend (12 periods, 12 rows without a date) charted as existing values. The owner then completed the manual acceptance checks (20 of 20 passed).
- **Version 1.0.0 public release (branch `docs/v1.0.0-public-release`):** documentation prepared, awaiting approval. Owner decisions: the GitHub repository becomes public; no open-source license is granted (a copyright and usage notice is in the README); the app stays on the free Streamlit Community Cloud; INFRA-003 (sleep and cold starts) and any keep-alive mechanism are deferred until after publication; no further functional development for Version 1.0.0. Documentation: README for the public release (status, four screenshots of the application with the sample dataset in `docs/images/`, test figures, sleep and cold starts, copyright and usage); DEPLOYMENT.md for a public repository (the private-repository steps kept only as history); LIMITS_AND_PRIVACY.md (the Google Fonts request, sleep and cold starts, the stabilization's accepted limitations); the sample dataset's date description. No application code changed. Making the repository public and the `v1.0.0` tag and release are done only with explicit approval.

## 4. Phase 2 — Import: First Vertical Slice

### Goal

Implement a complete, testable flow from file upload to an active session dataset.

### Tasks

**2.1 — File Reader**

- Implement CSV parsing.
- Implement XLSX parsing.
- Support sheet selection.
- Support configurable header rows.
- Validate supported file types and file size.
- Handle malformed files and encoding problems.
- Preserve values exactly: only empty cells are missing, CSV values are converted only without loss, and users can review CSV column types (added after Phase 2 review).

**2.2 — Dataset Metadata**

- Capture dataset identity.
- Capture source filename and import configuration.
- Capture row and column counts.
- Inspect column names and inferred types.

**2.3 — Dataset State**

- Initialize protected `original_df`.
- Initialize `cleaned_df`.
- Track initial source versions.
- Implement confirmed dataset replacement.
- Reset dependent session state when replacing a dataset.

**2.4 — Import Interface**

- Build file upload controls.
- Build XLSX sheet and header selection.
- Display the first 10 data rows.
- Display import summary.
- Provide meaningful validation and error feedback.

**2.5 — Sample Dataset**

- Create a deterministic synthetic e-commerce CSV using `scripts/generate_sample_data.py`, written to `sample_data/ecommerce_sample.csv`.
- Include approximately 1,000 rows and 12–15 columns.
- Include intentional data quality issues, documented in `sample_data/README.md`.
- Make the sample dataset loadable through the Import page.

**2.6 — Tests**

- Test valid CSV/XLSX imports.
- Test malformed and unsupported files.
- Test sheet and header handling.
- Test dataset replacement behavior.
- Test original-data protection.

### Phase 2 Acceptance Criteria

- A user can import valid CSV and XLSX files.
- Sheet and header selection work correctly.
- File-size and format restrictions are enforced.
- Preview and metadata are correct.
- Original and cleaned datasets are initialized safely.
- Dataset replacement is confirmed and resets dependent work.
- The sample dataset can be loaded.
- Relevant tests pass.

## 5. Phase 3 — Profiling & Quality

### Goal

Help users understand datasets and identify quality problems before cleaning.

### Tasks

**3.1 — Dataset Profiling**

- Profile the current Cleaned dataset by default, with an explicit switch to Original.
- Identify the selected dataset and its version in results.
- Compute dataset-level statistics.
- Compute per-column profiles.
- Detect missing values and exact duplicates.
- Calculate numeric descriptive statistics.
- Summarize categorical values.
- Identify suitable date ranges and distributions.
- Infer semantic types (Likely Numeric, Likely Date, Likely Identifier, Mixed) with recognition percentages and explained mismatches, without converting values.
- Compute statistics for confidently inferred numeric and date columns from recognized values only, reporting included and excluded counts.
- Provide informational conversion recommendations for Cleaning, separating values that would not convert by reason (other date format, ambiguous day/month order, not a date or number).
- Summarize identifier columns by uniqueness and repeats instead of statistics.
- Provide a display-only Focused Range (P1–P99) histogram view with disclosed out-of-range counts.
- Make every mismatching value inspectable with correct row references.
- Cache profiles per dataset identity, source, and version.

**3.2 — Profiling Interface**

- Display dataset KPI cards.
- Build a searchable, sortable column overview.
- Build column detail views.
- Display suitable tables and charts.
- Handle empty or incompatible columns gracefully.

**3.3 — Automatic Quality Checks**

Implement:

1. Missing values.
2. Exact duplicates.
3. Mixed types.
4. Inconsistent text formatting.
5. IQR outliers.
6. Completely empty columns.

- Run the selected checks only on request, isolate failures, and report outcomes (Passed, Findings Detected, Not Applicable, Failed) with skipped columns and limitations.
- Separate finding severity (Issue, Review) from review status (Open, Reviewed, Ignored); keep statuses only for findings identified by content with unchanged evidence.

**3.4 — Custom Quality Rules**

- Define typed rule specifications.
- Implement Required, Unique, Range, Allowed Values, Date, and Text rules.
- Support rule configuration and validation.
- Support saving, editing, and deleting rules.
- Return Checked, Passed, Failed, and Not Evaluated results.
- Mark rules referencing missing, renamed, deleted, or incompatible columns as Invalid and report them as Not Evaluated; never redirect rules silently.

**3.5 — Quality Interface**

- Present automatic findings clearly in three levels: Quality Overview, Check Results, and an Issue Explorer with search, filters, and pagination over all findings.
- Distinguish findings from affected rows and cells.
- Support single and confirmed bulk review actions that never change the data or the score; disable them for Outdated results.
- Build custom-rule configuration controls.
- Display rule results and failure details.
- Show the transparent Quality Score defined in PRODUCT_SPEC.md, section 6, with its per-check breakdown and coverage.
- Evaluate the current Cleaned dataset by default, with an explicit switch to Original.
- Tie results to the source dataset and version used, and mark results from older versions Outdated.

**3.6 — Tests**

- Test each automatic check.
- Test custom-rule behavior.
- Test missing and incompatible values.
- Test edge cases and empty datasets.
- Test profiling accuracy.
- Test that switching source datasets does not mutate either dataset.

### Phase 3 Acceptance Criteria

- Profiling works on user-selected compatible datasets.
- All six automatic quality checks produce correct results.
- Custom rules can be configured and executed.
- Quality results distinguish relevant counts.
- Results identify the source dataset and version used.
- Results are understandable and testable.
- Relevant automated tests pass.

## 6. Phase 4 — Cleaning & State

### Goal

Provide safe, transparent, reversible data cleaning with reliable version tracking.

### Tasks

**4.1 — Cleaning Operations**

Implement:

- Missing-value handling.
- Duplicate removal.
- Text trimming and case conversion.
- Data-type conversion.
- Value replacement.
- Column renaming.
- Column deletion.
- Numeric rounding and scaling (approved during Milestone 4).

**4.2 — Cleaning Specifications**

- Define structured operation contracts.
- Validate parameters and column compatibility.
- Record deterministic operation details.
- Reject unsupported operations safely.

**4.3 — Preview Workflow**

- Preview changes without mutating active data.
- Show before/after values.
- Show affected rows and columns.
- Show relevant quality impact.
- Detect stale previews.

**4.4 — Cleaning Pipeline**

- Apply confirmed operations atomically.
- Maintain ordered applied steps.
- Keep a snapshot per applied step, so Revert and Reset never replay operations (the approved Phase 4 design); record each step's resolved settings, and verify determinism by recomputing at Apply.
- Revert to a selected step.
- Reset cleaned data to original.
- Track monotonic cleaned-source versions.

**4.5 — Cleaning Interface**

- Build operation configuration controls.
- Build preview and confirmation flow.
- Display applied-step history.
- Add revert and reset confirmations.
- Display Original versus Cleaned quality-finding comparisons.
- Allow a conversion to be started from a Profiling recommendation, with the column and conversion preselected.

**4.6 — Tests**

- Test each cleaning operation.
- Test preview isolation.
- Test failed-operation rollback.
- Test Apply verification against the preview (fingerprint, summary, settings).
- Test revert and reset.
- Test source-version changes.
- Test original-data immutability.
- Test that quality results become Outdated and affected rules become Invalid after cleaning changes.

### Phase 4 Acceptance Criteria

- Every supported cleaning operation is functional.
- Preview does not mutate managed state.
- Changes require explicit confirmation.
- Applied steps are recorded and can be reverted.
- Reset restores original content.
- Failed operations leave state unchanged.
- Original data remains protected.
- Relevant automated tests pass.

## 7. Phase 5 — Analysis & Visualizations

### Goal

Provide a flexible analytical workspace with reusable results, saved snapshots, and dependency tracking.

### Tasks

**5.1 — Analysis Sources and Workspace**

- Support Original and Cleaned sources.
- Support compatible saved tables as analysis sources.
- Maintain temporary analysis results.
- Track analysis workspace datasets and calculated columns.
- Prevent analysis operations from modifying managed source datasets.
- Record the source version of the Enriched workspace, and mark dependent enriched results Outdated when the source changes, requiring explicit regeneration.
- Quick CSV/XLSX export moved to 5.2 (approved), when actual table results first exist.

**5.2 — Filters & Sorting**

- Provide quick CSV/XLSX export of the current compatible table result (moved from 5.1).
- Save named result tables (saving then extends to each later work area; 5.7 completes artifact management).
- Implement type-aware filters.
- Support multiple conditions.
- Support global AND/OR logic.
- Support multi-column sorting.
- Provide explicit execution and preview.

**5.3 — Group By & Aggregations**

- Support multiple grouping columns.
- Support multiple measures.
- Implement all approved aggregation types.
- Validate column and operation compatibility.
- Produce reusable tabular results.

**5.4 — Calculated Columns**

- Implement guided numeric, text, and date calculations.
- Validate names and expressions.
- Preview results before adding them.
- Track dependencies between calculated columns.
- Warn before deleting dependent columns.

**5.5 — Trend Analysis**

- Support day, week, month, quarter, and year.
- Support compatible historical aggregations.
- Implement period-over-period percentage change.
- Implement moving averages.
- Handle missing and partial periods transparently.

**5.6 — Visualizations**

Implement Plotly:

- Bar.
- Line.
- Scatter.
- Histogram.
- Box.
- Donut.

Provide compatible axis and measure controls, explicit chart generation, and transparent category handling.

**5.7 — Saved Analysis Artifacts**

- Save named analysis tables.
- Save named charts.
- Track source references and versions.
- Track transitive upstream dependencies.
- Preserve historical snapshots.
- Mark dependent artifacts Outdated after upstream changes.
- Allow viewing outdated snapshots with warnings.
- Support dependency-aware deletion handling.

**5.8 — Tests**

- Test filters and sorting.
- Test all aggregation operations.
- Test calculated-column behavior.
- Test trend calculations.
- Test chart-data preparation.
- Test saved artifact provenance.
- Test transitive dependency invalidation.
- Test enriched workspace freshness.
- Test snapshot immutability.

### Phase 5 Acceptance Criteria

- All five analysis work areas function.
- Users can select compatible data sources.
- Results can be saved and reused.
- All six chart types are supported.
- Analysis does not mutate Original or Cleaned.
- Snapshot versions and dependencies are correct.
- Outdated artifacts are identified across dependency chains.
- Relevant automated tests pass.

## 8. Phase 6 — Export, Hardening & Deployment

### Goal

Complete the end-to-end workflow, verify reliability, and publish the MVP.

### Tasks

**6.1 — Tabular Export**

- Export available datasets and saved tables: Original, Cleaned, Enriched analysis data, filtered data saved as analysis tables, and saved analysis tables.
- Export underlying chart data.
- Support CSV and XLSX.
- List only managed datasets and saved artifacts; temporary analysis results must be saved first.
- Preserve complete results beyond preview limits.
- Validate filenames and output compatibility.

**6.2 — Chart Export**

- Export saved Plotly charts as PNG using Kaleido (proposed dependency).
- Verify Kaleido's runtime and browser requirements locally and on Streamlit Community Cloud; chart export is not complete until this is verified.
- Support access to underlying chart data in CSV/XLSX.
- Handle export failures clearly.

**6.3 — PDF Quality Report**

Build a configurable PDF report with seven selectable sections:

1. Executive Summary.
2. Dataset Profile.
3. Automatic Quality Findings.
4. Custom Validation Results.
5. Cleaning History.
6. Original vs Cleaned Comparison.
7. Notes & Limitations.

**6.4 — Export Interface**

- Show only available artifacts.
- Provide appropriate format choices.
- Warn when exporting Outdated snapshots.
- Display export validation and error feedback.

**6.5 — End-to-End Testing**

Verify the complete workflow:

Import → Profiling → Quality → Cleaning → Analysis → Export.

Test with:

- Sample e-commerce data.
- Small edge-case datasets.
- CSV and XLSX inputs.
- Representative larger datasets.

**6.6 — Performance and Reliability**

- Benchmark representative processing operations.
- Investigate unnecessary copies and recalculations.
- Improve error handling.
- Review resource usage.
- Verify no unsupported data truncation.

Mandatory before release (carried over from Milestone 6.5, unresolved there):

1. Investigate the intermittent server-side PNG download failures seen in the real-browser tests (no file within 60 seconds, twice in about 16 runs of the sample journey); improve their reliability and diagnostics, and distinguish browser-test timing issues from product defects.
2. Investigate the isolated browser-test failure in which the Streamlit server did not start within 60 seconds (empty server log).
3. Detect XLSX formula cells that have no cached result and show an explicit, actionable import warning. Keep the existing cached-value semantics; do not implement a formula calculation engine.
4. Preserve the existing performance, memory, resource safety, and reliability requirements.

**6.7 — Documentation**

- Complete README.
- Document installation and local execution.
- Document application features.
- Document limitations and supported formats.
- Include testing and deployment instructions.

**6.8 — Deployment**

- Prepare GitHub repository.
- Verify dependency installation in a clean environment.
- Deploy to Streamlit Community Cloud.
- Verify all six pages and representative workflows in the deployed application, including PNG chart export.

### Phase 6 Acceptance Criteria

- All required export formats work.
- The PDF report supports the seven approved sections.
- Outdated artifacts remain clearly identified during export.
- End-to-end workflows pass.
- Relevant performance tests have been evaluated.
- Documentation is complete.
- CI passes.
- The deployed application works correctly.
- No secrets or local environment files are committed.

## 9. Quality Gates

A phase may be marked complete only after:

1. Its required functionality is implemented.
2. Relevant tests pass.
3. Important edge cases are reviewed.
4. Architectural rules are respected.
5. User-facing behavior is manually checked.
6. Known limitations are documented.
7. The user approves the milestone.

Passing automated tests alone is not sufficient for milestone approval.

## 10. Git and Commit Policy

- Use `main` as the initial local branch.
- Keep commits focused and understandable.
- Review changes before staging and committing.
- Do not include virtual environments, secrets, caches, or generated temporary files.
- Use meaningful commit messages.
- Do not push to GitHub without approval.
- Do not commit automatically at the end of a Claude Code task.

Recommended commit message examples:

- `chore: initialize project foundation`
- `docs: add approved project specifications`
- `feat: implement csv and xlsx import`
- `test: cover cleaning pipeline replay`
- `fix: preserve saved artifact freshness metadata`

## 11. Claude Code Collaboration Protocol

Claude Code is the implementation assistant. Product and architecture decisions remain under user review.

For each task, Claude Code should:

1. Read the relevant approved documentation.
2. Inspect only the necessary existing files.
3. Present a short implementation plan.
4. Wait for approval before writing code when requested.
5. Implement only the authorized scope.
6. Run relevant checks.
7. Summarize created and modified files.
8. Report test outcomes and known limitations.
9. Stop and wait for review.

Claude Code must not interpret an approved phase as authorization to implement the entire phase in one step.

## 12. Change Management

If implementation reveals an ambiguity or conflict:

- Identify the affected requirement.
- Explain the problem.
- Propose one or more practical solutions.
- Describe consequences for the architecture and schedule.
- Wait for approval before changing the agreed behavior.

Approved documents must be updated when an approved decision materially changes their contents.

The product specification remains the authority for product behavior.

The architecture document remains the authority for module boundaries and state rules.

The design system remains the authority for visual presentation.

The development plan remains the authority for implementation order and quality gates.

## 13. Final MVP Definition of Done

The MVP is complete when:

- All six pages are implemented.
- The approved import, profiling, quality, cleaning, analysis, and export capabilities function.
- Original data is protected.
- Cleaning history is replayable and reversible.
- Analysis snapshots preserve correct version and dependency metadata.
- Outdated results are clearly marked.
- Automated tests and CI pass.
- The interface follows the approved design system.
- Documentation is sufficient for another developer to run the project.
- The application is deployed and verified.
- The user approves final completion.

**Final principle:** Build the smallest correct, tested, reviewable increment that moves the product toward the approved MVP.

## 14. Releases after the MVP

### Version 1.0.0 — public release

The MVP defined above, released publicly on `main` (tag `v1.0.0`). Its phases, milestones, and verification records above are kept as they were.

### Version 1.1.0 — Home page and product onboarding

**Goal:** a starting page that explains the studio and leads new users into the workflow, without changing any data processing.

**Scope:**

- `views/home_page.py`, the default page, served at the root address. Navigation becomes Home, Import, Profiling, Quality, Cleaning, Analysis, Export: seven pages, of which the last six are the workflow. Home needs no dataset and changes no session state, except that **Try Sample Dataset** chooses the sample as the Import page's source.
- The product walkthrough embedded from YouTube with `st.video` (not stored in the repository), with a link to YouTube and a note that it shows Version 1.0.0.
- A workflow overview, figures counted from the implementation, and a footer with the repository and documentation links.
- The version, `1.1.0`, set in `core/common/version.py` and `pyproject.toml`.

**Not changed:** profiling, quality scoring, cleaning, dataset versioning, analysis, export, hosting configuration, and security settings.

**Verification:** AppTest tests for Home (default page, sections, figures, video settings, fallback link, Get Started, Try Sample Dataset with and without an active dataset, and every kind of work kept after going to Home and back); the existing tests adapted to a session that opens on Home; a real-browser test of Home at three widths; real playback of the embedded video and the requests it makes, checked by hand in headless Chrome (see LIMITS_AND_PRIVACY.md); and the full suite, whose passing count is recorded in `VERIFIED_TESTS_PASSED`.
