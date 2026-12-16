# Data Quality & Analysis Studio
## Technical Architecture — Blueprint v1.2

- **Status:** Approved — Blueprint v1.2
- **Product Specification:** PRODUCT_SPEC.md v1.1 — Approved
- **Design System:** DESIGN_SYSTEM.md v1.1 — Approved
- **Development Plan:** DEVELOPMENT_PLAN.md v1.1 — Approved

---

## 1. Architecture Overview

Data Quality & Analysis Studio is a modular, session-based Streamlit application for importing, profiling, validating, cleaning, analyzing, visualizing, and exporting tabular data.

The architecture must provide:

- Clear separation of concerns.
- Protected original datasets.
- Predictable, reversible cleaning.
- Independent analysis workspaces.
- Reliable saved artifact provenance.
- Explicit dependency and version tracking.
- Testable, Streamlit-independent processing logic.
- Maintainable UI components.
- Incremental implementation.

The MVP supports one active dataset per Streamlit session and does not use persistent application storage.

## 2. Technology Stack

### Application

- Python 3.13.
- Streamlit.
- Pandas.
- NumPy.

### Visualization

- Plotly.

### File Processing

- CSV support through Python/Pandas.
- XLSX support through Pandas and openpyxl.
- PDF generation through ReportLab.
- Right-to-left text in the PDF report through python-bidi 0.6 (Milestone 6.3; `python-bidi~=0.6.12`, LGPL-3.0, no dependencies; a binary wheel wrapping the Rust `unicode-bidi` crate, about 160 KB on Windows and 290 KB on Linux, published for CPython 3.10 to 3.14 including 3.13 on Windows and manylinux x86_64, so no compiler is needed). Fonts are read from the system: on Streamlit Community Cloud the `fonts-dejavu-core` package listed in `packages.txt` (DejaVu Sans 2.37, Bitstream Vera license with DejaVu changes in the public domain, embedding allowed; the package also holds the Serif and Mono families, a few MB; DejaVu Sans regular and bold are 1.4 MB, measured from the 2.37 release). On Streamlit Community Cloud a report with Hebrew column names was tested (Milestone 6.8).
- PNG chart export through Plotly and Kaleido 1.5 (Milestone 6.2; `kaleido~=1.5.2`, with `choreographer`, `logistro`, `simplejson`, and `platformdirs`, about 1.7 MB). Kaleido needs a Chrome or Chromium browser on the server: locally an installed Chrome (found through the Windows registry, `PATH`, or `BROWSER_PATH`); on Streamlit Community Cloud the `chromium` package listed in `packages.txt`. Verified locally on Windows with Chrome. On Streamlit Community Cloud a chart image export was tested, but whether it came from this server-side path has not been conclusively verified (Milestone 6.8).

### Development and Quality

- pytest.
- Git.
- GitHub.
- GitHub Actions.
- VS Code.
- Claude Code as an implementation assistant.

### Deployment

- Streamlit Community Cloud (the deployed app, releasing changes, and the verified and open checks: [DEPLOYMENT.md](DEPLOYMENT.md)).

Dependencies should be declared explicitly and versioned appropriately.

New dependencies require approval before installation.

## 3. Project Structure

The following is the target structure. It should be created incrementally rather than generating unused placeholder implementations.

```text
data-quality-studio/
│
├── app.py
│
├── views/
│   ├── __init__.py
│   ├── home_page.py              (Version 1.1.0; the default page)
│   ├── import_page.py
│   ├── profiling_page.py
│   ├── quality_page.py
│   ├── cleaning_page.py
│   ├── analysis_page.py
│   ├── export_page.py
│   ├── quality_rule_builder.py   (page-specific helper, not a page)
│   └── quality_rules.py          (Custom Rules section; helper, not a page)
│
├── ui/
│   ├── __init__.py
│   ├── sidebar.py
│   ├── components.py
│   ├── styles.py
│   ├── charts.py
│   ├── profiling.py
│   ├── quality.py
│   └── quality_rules.py
│
├── core/
│   ├── __init__.py
│   ├── common/
│   │   ├── __init__.py
│   │   ├── data_types.py
│   │   ├── quality_types.py
│   │   ├── rule_types.py         (custom rule contracts)
│   │   ├── validation.py
│   │   └── exceptions.py
│   ├── ingestion/
│   │   ├── __init__.py
│   │   ├── file_reader.py
│   │   ├── column_types.py
│   │   └── schema_detection.py
│   ├── profiling/
│   │   ├── __init__.py
│   │   ├── semantic_types.py
│   │   └── profiler.py
│   ├── quality/
│   │   ├── __init__.py
│   │   ├── automatic_checks.py   (public interface of the six checks)
│   │   ├── completeness.py       (Missing Values, Empty Columns)
│   │   ├── duplicates.py
│   │   ├── mixed_types.py
│   │   ├── text_consistency.py
│   │   ├── text_matching.py
│   │   ├── outliers.py
│   │   ├── scoring.py
│   │   ├── identity.py
│   │   ├── runner.py
│   │   ├── custom_rules.py       (public interface of custom rules)
│   │   ├── rule_validation.py    (settings, column lookup, compatibility)
│   │   ├── rule_evaluators.py    (the six rule types)
│   │   └── rule_inputs.py        (reading typed settings by column type)
│   ├── cleaning/
│   │   ├── __init__.py
│   │   ├── operations.py
│   │   └── pipeline.py
│   ├── analysis/
│   │   ├── __init__.py
│   │   ├── sources.py        (provenance and derived freshness)
│   │   ├── filters.py
│   │   ├── aggregations.py
│   │   ├── calculations.py
│   │   ├── trends.py
│   │   └── charts.py
│   └── exporting/
│       ├── __init__.py
│       ├── tabular_export.py
│       ├── chart_export.py
│       └── pdf_report.py
│
├── state/
│   ├── __init__.py
│   ├── session_manager.py
│   ├── dataset_manager.py
│   ├── quality_manager.py
│   └── workspace_manager.py
│
├── tests/
│   ├── conftest.py
│   ├── unit/
│   ├── integration/
│   └── performance/
│
├── sample_data/
│   ├── ecommerce_sample.csv
│   └── README.md
│
├── scripts/
│   └── generate_sample_data.py
│
├── docs/
│   ├── PRODUCT_SPEC.md
│   ├── ARCHITECTURE.md
│   ├── DESIGN_SYSTEM.md
│   └── DEVELOPMENT_PLAN.md
│
├── .streamlit/
│   └── config.toml
│
├── .github/
│   └── workflows/
│       └── tests.yml
│
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml
├── .gitignore
└── README.md
```

### Page Modules Directory

Page modules live in `views/`, not `pages/`. `views/` may also contain page-specific helper modules that are not registered as pages (for example `quality_rule_builder.py`). Streamlit treats a `pages/` folder next to the main script as a legacy multipage app: a freshly started server can run a page script directly (for example at `/import_page`), bypassing the navigation, sidebar, and session setup in `app.py`. Naming the folder `views/` keeps `st.navigation` in `app.py` as the only routing mechanism.

### Quality Checks

The shared quality contracts (findings, check results, runs, scores) are in `core/common/quality_types.py`, because `ui/` may import only `core/common`. `core/quality/` holds the pure checks, the score, finding identity, and the runner; it reuses the Profiling classifier and Import's missing-value markers without changing them. `state/quality_manager.py` stores runs and review statuses; `ui/quality.py` and `views/quality_page.py` present them.

Custom rules follow the same layering. Their contracts are in `core/common/rule_types.py`; `core/quality/custom_rules.py` validates and evaluates rules as pure functions, using the Profiling classifier for compatibility, so rules, Profiling, and the automatic checks agree on what a number or a date is. Engine results are deterministic and carry the rule revision and the evaluated source version; the run time is stored beside them by `state/quality_manager.py`. The Custom Rules section (`views/quality_rules.py`, `views/quality_rule_builder.py`, `ui/quality_rules.py`) is separate from the automatic checks and never changes their runs, score, or review statuses.

### Import Type Inference

`core/ingestion/column_types.py` decides how CSV columns are typed on import. It reuses the number definitions of the Profiling classifier (`core/profiling/semantic_types.py`) rather than a separate set of rules, so Import and Profiling agree on what a number, a leading zero, and a too-long digit string are. Ingestion may import from profiling; profiling imports only `schema_detection` from ingestion, so there is no cycle. The user's type choices are part of the import options and are recorded in the dataset metadata; choosing types creates no dataset version.

### XLSX Resource Safety (Milestone 6.6)

`core/ingestion/xlsx_guard.py` checks a workbook before openpyxl reads it, because a file within the 20 MB upload limit can expand to hundreds of megabytes of XML (realistic worksheet XML compresses about 13 times, measured; crafted files far more) and openpyxl and pandas hold every cell, and the whole shared-strings table, in memory.

- `check_archive` runs first, in `list_worksheets`, before any openpyxl call: the archive opens and no member is encrypted; at most 2,000 members; every member's declared size at most 512 MiB and their total at most 1 GiB; and each part openpyxl loads up front (content types, relationships, the workbook, styles, theme, shared strings) is decompressed in a stream that stops at its own limit (64 MiB, or 256 MiB and 3,000,000 entries for the shared strings), so actual sizes are checked, not only declared ones.
- `scan_worksheet` runs in `load_source`, before pandas reads the chosen worksheet: its XML is streamed (at most 512 MiB actually read) through expat with handlers only, and the scan stops as soon as the effective grid (last row × last column with a value, from the cells' own references, never the worksheet's declared dimension) exceeds 3,000,000 cells. It also counts formula cells without a cached result per row, from the XML: a cell with a formula and no `<v>` value (a cached empty string, zero, False, or error value has one).
- XML with a document type declaration is refused (Office never writes one): before the root element, only the XML declaration, processing instructions, comments, and whitespace are accepted, and the expat scan refuses a declaration anywhere. Malformed XML or a damaged archive is refused as unreadable. The scan's memory is bounded by its stream buffers (measured: about 9 MiB at most, flat from 9 to 37 MiB of XML).
- The limits (`XlsxLimits`) follow the measurements: 3,000,000 cells is the XLSX import limit approved in Milestone 6.6 (D1); a workbook of 2.77 million cells (15 MiB) imported locally with a peak of 0.4 to 0.5 GiB of process memory (section 12). The part limits are far above what a 20 MB workbook within the cell limit needs and exist to stop the expansion of crafted files. The scan costs about 10 seconds at the cell limit (about a third of the time openpyxl takes to read the same worksheet) and is negligible for small workbooks; its result is cached with the loaded file, so reruns of the Import page do not repeat it.
- The count of formula cells without a result is scoped to the imported rows (`WorksheetScan.uncached_formulas_from(header_row)`) and carried as `ParsedDataset.uncached_formula_cells`; the Import page warns in the preview and repeats it at confirmation. Cached values are imported unchanged; formulas are never calculated or converted to text.

### Failure Diagnostics (Milestone 6.6)

Unexpected failures are logged with `core/common/diagnostics.log_failure`: the exception types along their causes and the code locations they passed (file, line, function), never an exception's message, which can quote cell values, file contents, or names the user typed. Log messages carry identifiers and fixed text only (an export's kind and ID, never its name; a cleaning operation's type, never its settings). Deferred download builders raise a plain `ExportError` without the original exception (`from None`), because Streamlit logs a failed deferred download with its message. No process-wide cache keeps user values: the date-parsing cache of a conversion lives only for that conversion.

### Sample Data

- `scripts/generate_sample_data.py` deterministically generates `sample_data/ecommerce_sample.csv`.
- `sample_data/README.md` documents the intentional data quality issues in the sample dataset.
- The generator is a development tool. It is not imported by the application, and the application loads only the generated CSV.

## 4. Layered Architecture

The application is divided into four major layers.

### 4.1 Application Entry Point

`app.py` is responsible for:

- Initial Streamlit configuration.
- Application navigation.
- Initial session setup.
- Registering the seven application pages: Home (the default page, Version 1.1.0) and the six workflow pages.

Use `st.navigation` and `st.Page` for navigation.

Business logic must not be implemented in `app.py`.

### 4.2 Presentation Layer — `views/` and `ui/`

The presentation layer handles:

- Rendering pages.
- Displaying controls.
- Collecting user input.
- Presenting validation results.
- Displaying tables and charts.
- Triggering approved operations.

`views/` contains page-specific presentation logic.

`views/home_page.py` (Version 1.1.0) is the default page, served at the root address. It reads no session data except whether a dataset is active (`state.dataset_manager`, for a note beside **Try Sample Dataset**) and changes none except one widget value: **Try Sample Dataset** calls `import_page.select_sample_source`, which sets the Import page's source choice to the sample, then switches to Import, so the import's own preview, confirmation, and replacement safeguards apply unchanged. Its workflow overview takes each stage's title and icon from the page modules, and its figures count `cleaning_builder.CATALOG` and `ChartType`; the number of tests passed is `core.common.version.VERIFIED_TESTS_PASSED`, a recorded result updated at each release. The walkthrough uses `st.video` with the YouTube address; the video is not stored in the repository.

`ui/` contains reusable presentation components and styling. `ui/charts.py` holds the shared Plotly styling; `ui/profiling.py`, `ui/quality.py`, and `ui/cleaning.py` hold the presentation pieces of those pages.

`ui/explorer.py` is the Dataset Explorer shared by Import and Cleaning. It never reads session data: a page passes the dataset's label, size, and a row reader (`SourceData.rows`), so only the visible page is read, copied, and rendered. Its pagination state is the first visible row, under a dataset-scoped key; the page is derived from it and clamped, and the page widget's key includes the page size and page count, so no widget value is written by code. Widget keys include the page and the dataset ID, so they never carry over to another dataset. Positions are shown through the table's index (configured as Row, or Row position when the dataset has a Row column), so the dataset's columns are never changed.

Page modules may call pure `core/` functions for read-only previews and calculations, but managed state mutations must go through the appropriate `state/` managers.

### 4.3 Business Logic Layer — `core/`

The `core/` package contains reusable data-processing logic.

It must:

- Avoid importing Streamlit.
- Avoid directly accessing `st.session_state`.
- Accept explicit inputs.
- Return explicit outputs.
- Raise meaningful domain errors.
- Remain independently testable.

Business logic should not depend on UI components.

### 4.4 State Management Layer — `state/`

The `state/` package manages:

- The active dataset.
- Original and Cleaned versions.
- Cleaning history.
- Analysis workspace data.
- Saved artifacts.
- Dependency metadata.
- Artifact freshness.
- Custom quality rule definitions and quality evaluation results.

Only approved state-management functions should mutate managed session state.

`SourceData` (from `dataset_manager.get_source`) reads Original or Cleaned without exposing the stored frames: `data` is an isolated copy of the whole dataset, `rows(start, stop)` an isolated copy of just those positions (for paging), and `row_count` and `column_count` copy nothing.

The state layer may call core processing functions.

Core processing functions must not depend on state managers.

## 5. Dependency Direction

The intended dependency direction is:

```text
app.py -----------------> ui/
  |  \
  |   \---------------> state/   (session initialization only)
  v
views/ ----------------> ui/
  |  \
  |   \---------------> core/    (read-only, pure functions)
  v
state/
  |
  v
core/
```

Read-only operations in `views/` may call pure `core/` functions directly.

Permitted dependencies:

| Module | May import |
|---|---|
| `app.py` | `views/` (page registration), `ui/` (shell and styling), `state/` (session initialization only) |
| `views/` | `ui/`, `state/`, `core/` (read-only, pure functions) |
| `ui/` | Streamlit and `core/common/` contracts only |
| `state/` | `core/` |
| `core/` | Standard library and approved data-processing dependencies only |

`ui/` components receive the data they display as explicit arguments. For example, a page or `app.py` reads the dataset status from `state/` and passes it to the sidebar component.

The following are prohibited:

- `core/` importing Streamlit.
- `core/` importing `views/` or `ui/`.
- `ui/` importing `state/` or `views/`, or reading or mutating `st.session_state` directly.
- `state/` importing page modules or `ui/`.
- `app.py` containing business logic or mutating managed state beyond session initialization.
- Circular dependencies between packages.
- Business logic embedded in styling components.

Shared contracts, validation helpers, and domain exceptions belong in `core/common/`.

## 6. Dataset Lifecycle

### 6.1 Active Dataset

The MVP manages one active dataset at a time.

Each imported dataset receives:

- A unique dataset identifier.
- Source filename.
- File type.
- Import configuration.
- Relevant metadata.
- Original dataset content.
- Initial Cleaned dataset content.
- Version information.

### 6.2 Original Dataset

`original_df` represents the imported dataset.

It must remain logically immutable after import.

No cleaning or analysis operation may modify it.

Because Pandas DataFrames are mutable, the application must use controlled ownership and defensive copying where necessary.

### 6.3 Cleaned Dataset

`cleaned_df` is derived from Original through an ordered cleaning pipeline.

The Cleaned dataset may change only through approved operations.

Changes must be:

- Explicit.
- Validated.
- Previewed.
- Confirmed.
- Recorded.
- Reversible.

The Cleaned dataset is always the current snapshot of the dataset's cleaning history and changes only through `state/cleaning_manager.py` (section 7).

### 6.4 Dataset Replacement

Replacing an active dataset requires confirmation.

Once confirmed:

- Create a new active dataset identity.
- Initialize Original and Cleaned.
- Clear cleaning history.
- Clear analysis workspaces.
- Clear saved tables and charts.
- Clear the replaced dataset's custom quality rules and quality evaluation results from the active workspace.
- Reset relevant version and dependency metadata.

A canceled replacement must leave the existing session unchanged.

These clearing steps apply only when the active dataset is replaced by a new import. Cleaning operations, reverts, resets, and other version changes within the same dataset do not clear custom quality rules or quality results; those follow the freshness and rule-validity rules in section 9.6.

## 7. Cleaning Pipeline Architecture

The cleaning foundation (Phase 4, Milestone 1) is implemented in four layers. Each depends only on the ones before it:

| Module | Responsibility |
|---|---|
| `core/common/cleaning_types.py` | Contracts: `CleaningOperation`, `OperationResult`, `ChangeSummary`, `CleaningPreview`, `CleaningStep`, `CleaningHistory`, `HistoryEntry`, `HistoryLimits`. |
| `core/cleaning/snapshots.py` | Snapshot isolation, isolated copies for callers, retained-memory estimates, no-op detection. |
| `core/cleaning/history.py` | The pure history: start, append (with limits), restore, reset, release, usage. |
| `core/cleaning/impact.py` | Quality impact: counts, duplicate counts, and column types of a dataset by Profiling's rules, and their comparison by exact column name. |
| `core/cleaning/pipeline.py` | Safe execution, previews, result fingerprints, and verification for Apply. |
| `state/cleaning_manager.py` | Orchestration against the active dataset; the only API pages use. |

`state/dataset_manager.py` owns the history as part of the `ManagedDataset` and commits every change through `commit_cleaning`.

### 7.1 Operation Contracts

Each cleaning action is a configured object implementing the `CleaningOperation` protocol: `operation_type` (a stable identifier), `columns` (the target columns), `describe()` (a one-line description), and `apply(data) -> OperationResult`. The state layer and the history work only with this protocol, so a new action, such as Missing Values or Duplicates handling, is added in `core/cleaning/` without changing the dataset manager or the history.

An `OperationResult` holds the result data, a `ChangeSummary` (rows and column names before and after, changed cells, cells set to missing), and the resolved settings the operation computed from the data (for example the mean used for filling).

The pipeline enforces the contract that the protocol's documentation lists:

- Results must be deterministic and structurally consistent with their input.
- A result equal to its input must report no changes.
- Cells must be immutable values.
- Resolved settings may be text-keyed mappings, tuples, and supported scalars only.
- Failures are reported as `CleaningOperationError`.

Steps store the operation type, description, columns, summary, and resolved settings, never executable code.

### 7.2 Execution, Preview Isolation, and Data Protection

`run_operation` never passes stored data to an operation. The operation receives an *isolated working copy*: every column backed by writable memory (NumPy, object pointer arrays, masked, categorical, time-zone-aware) is copied, and only immutable Arrow-backed columns (imported text) are shared. Afterwards, result columns that are still untouched copies are pointed back at the stored memory, so unchanged columns are not stored twice.

A preview (`create_preview`) runs the operation on the current Cleaned data and records:

- the dataset, Cleaned version, and current step it was computed from;
- the operation, its summary, and its resolved settings;
- whether the data changes, determined by comparing the data itself;
- a SHA-256 fingerprint of the complete result (labels, dtypes, and every value, by exact type);
- at most 25 sample rows before and after, with their original row labels.

The full result is not kept. Previewing never changes Original, Cleaned, the history, or other session work.

Isolation guarantees:

- **Callers:** the dataset accessors (`get_original`, `get_cleaned`, `get_source(...).data`) and `get_step_data` return isolated copies. No write pandas offers on them can reach Original, Cleaned, or a history snapshot, including direct array writes (`Series.array[i] = x`), NumPy views made writable, label renames, and nested `attrs`.
- **Previews:** `create_preview` and `get_preview` return copies whose samples are the caller's to change. History entries carry metadata only.
- **Boundary:** private pandas internals and memory tricks (for example ctypes) are outside these guarantees.

### 7.3 Atomic Apply

`apply_preview` changes nothing until its final step:

1. The preview's dataset, Cleaned version, and base step must all still be current (`StalePreviewError`).
2. The operation is recomputed on an isolated copy of the current Cleaned data. The result must match the preview's fingerprint, summary, and resolved settings (`PreviewMismatchError`).
3. A result that changes nothing is a no-op: no step and no new version, even at the history limits.
4. Otherwise one step is appended under the history limits (`CleaningLimitError`).
5. The history, Cleaned data, and version are installed with one assignment of a new `ManagedDataset` (`commit_cleaning`). The commit is refused if the active dataset changed in the meantime.

Any exception leaves the dataset, history, version, and stored preview exactly as they were.

### 7.4 History, Restore, and Reset

Snapshots, not replay, are the source of truth. The history starts with an initial step whose snapshot shares Original's memory. Every data-changing Apply adds one step holding an isolated snapshot of its result, and the Cleaned dataset is always the current step's snapshot.

- **Restore** makes an earlier, still-restorable step current and discards the later steps. Restoring the current step is a no-op.
- **Reset** keeps only the initial step. Resetting a history with no applied steps is a no-op.
- **Release** frees the snapshots of earlier steps to save memory, all or nothing. Released steps keep their metadata but can no longer be restored. Original and the current step can never be released, and releasing changes neither the data nor its version.

Operations are not replayed. Instead, Apply verifies their determinism against the preview, and each step records the resolved settings needed to describe or reproduce it.

Limits (`HistoryLimits`, configurable per session, defaults 256 MiB and 50 applied steps):

- The *estimated* memory retained by snapshots other than Original and the current data is counted, with shared buffers counted once and anything unidentifiable counted in full. It is an estimate, not a bound on process memory.
- An Apply that would exceed a limit is refused. History is never discarded or released automatically.
- Released steps still count toward the step limit.
- Restore, Reset, and Release stay available when a limit is reached or lowered.

### 7.5 Versioning

The Cleaned version is the highest version issued for the dataset, so the next version is always `versions.cleaned + 1`. It is never derived from history steps.

- **New version:** Apply, Restore, and a Reset that changes the data.
- **Same version:** no-ops, previews, releases, and a Reset whose data equals the current data. Such a Reset still discards the stored preview, and a kept preview fails the base-step check.
- Versions are never reused within a dataset.

Profiling, Quality runs, custom rule results, and cached column information record `(dataset_id, source, version)`. A new Cleaned version therefore makes Cleaned results Outdated without clearing anything, Original's results stay current, and custom rule definitions are kept. A dataset replacement clears the history, the preview, and all dataset-scoped work. A preview or step ID kept from before cannot act on the new dataset.

### 7.6 Implemented Operations

Operations live in `core/cleaning/` and implement `CleaningOperation` as frozen dataclasses. Their settings are validated when they are created (`CleaningConfigError`, a `CleaningOperationError`), and their data-dependent checks run when they are applied:

| Operation | Module | Settings |
|---|---|---|
| `FillMissing` | `missing_values.py` | `columns`; `method`: `value`, `mean`, `median`, `mode`, `forward_fill`, `backward_fill`; `value` for the fixed-value method. |
| `DropMissingRows` | `missing_values.py` | `columns`. A row is removed when it misses a value in any of them. |
| `RemoveDuplicateRows` | `duplicates.py` | None. Exact whole-row duplicates, keep first. |
| `TrimWhitespace` | `text.py` | `columns`; `collapse_spaces`. |
| `ChangeCase` | `text.py` | `columns`; `case`: `lower`, `upper`. |
| `ReplaceValues` | `replace.py` | `columns`; `find`; `replacement` (`None` makes the cell missing); `match`: `whole_value` (exact, by type) or `within_text` (literal substring, text cells only). |
| `RenameColumns` | `columns.py` | `renames`: current name to new name (swaps allowed; no resulting duplicate names). |
| `DeleteColumns` | `columns.py` | `columns`; at least one column must remain. |
| `RoundValues` | `numeric.py` | `columns`; `decimals` (-18 to 15). Ties half away from zero, on the decimal value. |
| `ScaleValues` | `numeric.py` | `columns`; `operation`: `multiply`, `divide`; `factor` (finite, not 0). |
| `ConvertType` | `conversion.py` | `columns`; `target`: `integer` (`Int64`), `decimal` (`float64`), `boolean` (`boolean`), `datetime` (`datetime64[us]`), `text` (`str`); `date_format` (Specific format), `date_formats` (Mixed formats), `day_order` (`day_first` or `month_first`, with Detect), and `timezone` for `datetime`; `read_dates` reports how a column reads (`DateReading`) without converting. |

Shared helpers are in `support.py`:

- `values.py` holds the type rules for setting values (`compatible_value`), shared by fills and replacement. `text.py` transforms each distinct text once, identically for every text storage type.

`resolve_columns` selects columns by name, compared as text. It refuses unknown or ambiguous names.
- `value_codes` assigns exact per-column value codes. Object columns key each cell on its type and value, so nothing is compared as text.
- `summarize` builds the `ChangeSummary`.

`cells_changed` counts changed cells only in rows that exist both before and after. Removed rows are reported only by the row counts, so the two numbers never count the same change twice.

A fill never changes a column's dtype or the value it writes:

- a fill value must fit the column (including Arrow round trips and time units);
- integer statistics are computed exactly and must be whole numbers;
- a final check refuses any change of dtype or of written values.

PRODUCT_SPEC.md, section 7, lists the user-facing rules.

### 7.7 Cleaning Page

`views/cleaning_page.py` runs Configure → Preview → Apply. The page helper `views/cleaning_builder.py` turns the selected action and settings into a frozen operation without changing anything. Settings are invalid while incomplete; configuration errors are shown inline. Preview and Apply go through `state.cleaning_manager`, and `ui/cleaning.py` displays the preview. After Apply, `cleaning_manager.get_applied_changes` compares the new step's data with the step before it (`core/cleaning/applied.py`: positions and column names only, as `AppliedChanges`), and the page reads the affected rows of the current data with `get_step_rows`, a page at a time. No transformation logic lives in the page.

A stored preview is shown only while `preview.operation` equals the operation built from the current settings (operations are frozen dataclasses) and the preview is current. When only the settings of the same action changed, the page recomputes the preview in that same rerun, so the rerun caused by leaving a field never collapses the preview area under the pointer and loses the Preview click; otherwise the preview is discarded. The Apply button is keyed by the preview's ID and applies the stored preview only if it is still the same preview. Manager operations discard the preview after applying, so reruns and repeated clicks cannot apply it twice.

After an Apply, the page keeps an `AppliedResult` (the applied preview with its small samples, the dataset ID, step ID, and version created) under a dataset-scoped key, and shows it read-only where the preview was, followed by the one-time success message. It is shown only while that step is still the current step of the same dataset at the same Cleaned version, so another Apply, a Restore, a Reset, or a new dataset hides it; a new preview replaces it.

The Applied Steps section (`views/cleaning_history.py`, Milestone 6A) reads `cleaning_manager.get_history` and `get_usage`, takes action names from the builder's catalog (`Action` values equal operation types), and renders each step through `ui/cleaning.py` (`step_title`, `step_facts`, `step_details`, reusing `change_lines`, `settings_frame`, and `approximation_frame`). A step shows the version it created; the current Cleaned version comes from the dataset, since a step made current again has a newer one. Expanders are keyed by step ID and whether the step is current, so open states survive reruns and a step that stops being current starts closed.

Restore and Reset (Milestone 6B) reuse `cleaning_manager.restore_step` and `reset_to_original` unchanged (section 7.4): no new history or storage. Asking records one `PendingChange` under a dataset-scoped key: the action, the target step, and the dataset ID, current step ID, and Cleaned version it was asked for. It is shown, and Confirm acts, only while all of those still match and the target can still be restored (`is_still_valid`); otherwise it is dropped without changes. Buttons use callbacks, so the change happens before the page reruns. After a Restore or Reset the page clears the results it names (the last-applied result and the Apply message); the managers already discard the pending preview. The Dataset Explorer needs no change: its first visible row is clamped to the new data. Reset reuses the initial step's snapshot, which shares Original's protected buffers, so it copies nothing.

Quality Impact (Milestone 6C; quality dimensions, Phases 1 to 3): `core/cleaning/impact.py` computes compact results of one dataset: `quality_counts` (rows, columns, missing cells in total and per column, duplicate rows), `duplicate_counts` (repeated rows and rows in duplicate groups, by the profiler's shared `count_duplicate_rows` and `count_duplicate_group_rows`, which `profile_dataset` also uses), and `column_types` (names and stored types). `compare` and `structure_changes` match two of them by exact column name; an absent column has `None`, never 0, and a changed type is one change. The contracts (`QualityDimension`, `QualityMetric`, `QualityCounts`, `ColumnMissingChange`, `QualityImpact`, `DuplicateCounts`, `ColumnStructureChange`, and their enums) live in `core/common/impact_types.py`. `views/cleaning_impact.py` shows one dimension at a time (Overview by default), chosen with a segmented control whose key, like the Missing values filters', includes the dataset ID. Its cache keeps one entry per source under a dataset-scoped key, labelled with the dataset ID, source, and version, whose parts (counts, duplicates, types) are computed only when a dimension first needs them; only compact results are kept, and versions change with every change of the Cleaned data, so an entry is never stale and is replaced when the version changes. It reads the page's isolated Cleaned copy and copies Original only when a part of it is missing. `ui/impact.py` (Overview, Missing values, shared cards) and `ui/impact_structure.py` (Duplicates, Structure) show neutral differences with explanations; `ui/charts.paired_bar_chart` draws Original and Cleaned (palette slots 1 and 2, with a legend, hover details), writing "not in …" instead of a bar for an absent value and "0" for a real zero, and Structure reuses `ranked_bar_chart`.

Validity (Phase 2): `core/cleaning/impact_checks.py` evaluates each enabled custom rule with the Quality page's engine (`custom_rules.evaluate_rule`, unchanged) and keeps a compact `RuleCheck` (rows checked and failed, or why it was not evaluated: the validity reason such as "column not found", or the not-evaluated reason), never the failing rows. `compare_rules` pairs the checks of each rule into `RuleComparison`s, which compare violations only for rules evaluated on both datasets (`RuleComparability`). The view caches rule checks inside each source's version entry, keyed by rule ID and revision: only rules not yet evaluated on that version are evaluated, an edited rule (a new revision) is evaluated again, and checks of edited or deleted rules are dropped. Rule definitions and the Quality page's stored rule runs are only read, never written. `ui/impact_validity.py` shows the cards, the chart, and the table; `paired_bar_chart` takes label suffixes that are never shortened, so a status such as "not evaluated in Cleaned" is always visible.

Consistency (Phase 3): `core/cleaning/impact_checks.consistency_counts` runs `check_inconsistent_text` (fuzzy matching off) and `check_mixed_types` unchanged, sharing one column classification as the Quality runner does, and keeps a compact `ColumnConsistency` per column: per check, the distinct rows of its Issue findings (`affected_cells`, a union of row positions, matching the checks' own `affected_units` semantics) or the check's reason for not measuring the column. Skipped columns keep the skip reason; Mixed Types columns that only got a column-level review finding (`no_dominant_type`, `ambiguous_date_order`, `mixed_value_kinds`) are not measured, since they have no type expectation. `compare_consistency` matches columns by exact name, and `ColumnConsistencyChange` compares a metric only when the same check measured the column in both datasets. The result is a lazy `"consistency"` part of the per-version cache, computed with a spinner only when Consistency is shown. Measured provisionally at about 6.7 s for both checks on a 10 MB, 220,000-row dataset (roughly linear), so the first view of a large dataset can take several seconds per side; there is no per-column reuse across versions. `ui/impact_consistency.py` scopes its card totals to the compared columns.

`ui/cleaning.py` highlights the samples with a pandas Styler: affected columns get `HIGHLIGHT_BACKGROUNDS["info"]` (the theme blue at the usual highlight opacity), changed cells `EMPHASIS_BACKGROUNDS["info"]` (the same blue, stronger), and affected column headers a mark through `column_config`, because `st.dataframe` cannot shade headers. Samples with repeated row or column labels are shown unshaded.

### 7.8 Known Limitations

- The memory limit is an estimate of retained snapshot memory, not of process memory.
- Isolation does not extend to private pandas internals.
- Reading `.data` copies the non-Arrow columns once per selection, bounded by the 20 MB import limit.
- Fingerprints treat the same time zone from different libraries (pytz and zoneinfo) as different, and `0.0` and `-0.0` as different values.
- Resolved settings cannot contain lists or sets, only tuples and frozensets. A frozenset is fingerprinted in sorted order, so its order is not recorded.
- Preview sample rows are chosen heuristically, for display only.
- The operation object of a preview remains the caller's: changing its configuration after the preview makes Apply fail safely rather than apply the change.
- Quality review records are kept per finding until the dataset is replaced, so they can accumulate across many Cleaned versions.
- CSV columns of whole numbers that contain missing cells are imported as decimals. Their mean or median can therefore be fractional, which is correct for that column type.
- Duplicate detection treats `0.0` and `-0.0` as equal, and a tuple containing `NaN` as different from an equal-looking tuple.
- Mean and median support numeric columns only, not dates or durations.
- Type conversion accepts one date format per column. It does not read text with time-zone offsets, two-digit years, or month names. Number text with separators, currency, or percent signs must be cleaned by value replacement first.
- A conversion's `cells_changed` counts every non-missing cell of a converted column, because each value changes type. Text actions count only cells whose text changed.
- Changing case can merge values that differed only in case; Quality's Inconsistent Text check reports such variants beforehand.
- Columns that share a name cannot be selected by any action, so they cannot be renamed or deleted individually. Import does not create such columns.
- Numeric actions compute exactly in decimal arithmetic on each value's shortest decimal form. Decimal columns store the nearest float. Approximations are reported in the resolved settings (`approximated`, `approximation_examples`, `warnings`); results below the type's smallest normal value or above its largest value are refused. Clipping and outlier handling are not implemented, and outliers remain Quality Review findings.
- Preview warnings are carried in the resolved settings (`warnings`), so they are verified at Apply and kept in the history; there is no separate warnings field in `CleaningPreview`.

## 8. Analysis Workspace Architecture

Analysis must be separated from managed source datasets.

### 8.1 Supported Sources

Analysis may use:

- Original.
- Cleaned.
- Compatible saved analysis tables.
- Supported temporary or enriched workspace datasets.

Cleaned is the default source.

### 8.1a Workspace Foundation (Phase 5, Milestone 5.1)

- Contracts (`core/common/analysis_types.py`): `SourceRef` (Original, Cleaned, a saved table, the Enriched workspace, or a temporary result), `Provenance` (the input, its direct dependencies with the identity each had, and the transformation steps), `AnalysisTable`, `AnalysisResult`, `SavedArtifact`, `EnrichedWorkspace`, `CalculatedColumn`, `AnalysisLimits`, and `ResultStatus`. Configurations are deep-frozen (`frozen_config`): mappings become read-only, lists become tuples, and other mutable values are refused, because a frozen dataclass does not protect nested data.
- Dependencies: `DatasetDependency` (a `SourceIdentity`), `ArtifactDependency`, `EnrichedDependency` (workspace ID and revision), and `ResultDependency` (a temporary result, such as the applied filters). A result also keeps its lineage: the same provenance with every temporary-result dependency replaced by that result's own lineage, so it names only durable dependencies. Saving stores the lineage, so a saved table stays a correct historical record after the results it came from are replaced.
- Freshness (`core/analysis/sources.py`, pure) is derived, never stored: a result is Current only while every dependency still has the identity it recorded, followed transitively through saved artifacts, the Enriched workspace, and temporary results, memoized and guarded against cycles. Missing references (deleted tables, replaced results, a removed workspace) are Outdated reasons, never errors. Re-applying the filters creates a new result ID, so downstream results that read the earlier filters become Outdated. Labels name the input as recorded (`workspace_manager.provenance_label`).
- State (`state/workspace_manager.py`) is one frozen `AnalysisWorkspace` under a dataset-scoped key, replaced as a whole on each change, so a refused change leaves it unchanged and a dataset replacement clears it. Data is stored with `make_snapshot` and handed out with `isolated_copy` (`core/cleaning/snapshots.py`); Original and Cleaned are read through `dataset_manager.get_source` and never stored in the workspace. Memory is estimated as the allocations analysis keeps alive beyond the managed datasets, each counted once (a saved table shares its result's snapshot), against `AnalysisLimits` (128 MiB development default); exceeding it raises `AnalysisLimitError` and changes nothing.
- The Enriched workspace's base cannot depend on the Enriched workspace (`depends_on_enriched`). Regeneration resolves the base's current data, checks the definitions (`column_definition_problems`: unique new names, dependencies only on base columns or earlier calculated columns, so no cycles), runs the builder, and commits a new revision only if everything succeeds.
- The page (`views/analysis_page.py`, `ui/analysis.py`) shows the page-wide source selector (Cleaned by default; a selected saved table that disappears falls back to Cleaned) with the source's label, size, and freshness, the five work areas as collapsible sections, and the saved results. A work area that cannot run yet says so and computes nothing.
- Effective input: whether a result was computed from another input than the selected source is decided by the input of its lineage, recorded when it ran (`effective_input`). A Group By on the applied filters of Cleaned was computed from Cleaned; a result read from a saved table or the Enriched workspace keeps that source and is not followed back to Original or Cleaned. No lookup is involved, so replaced or missing results and cycles cannot affect it. Freshness, other input, and changed settings stay independent.
- Reading without copying: `get_result_summary` and `list_artifact_summaries` return metadata (label, size, provenance, settings) without data, and `get_result_preview` / `get_artifact_preview` return isolated copies of the requested first rows only. Full data is still handed out only as isolated copies (`get_result`, `get_artifacts`, `resolve_source`).
- Configuration policy (`frozen_config`): keys must be text at every level, so they are refused rather than converted and can never collide; numbers must be finite (NaN, infinities, and NaT are refused, since a value unequal to itself would make unchanged settings look changed). A missing value is written as None, and missing-value conditions are named operations.
- Deferred (review of Milestone 5.1): the snapshot of a new result is made before the budget check, and resolved data is copied again when stored, so storing a large result can briefly use about twice its size (peak-memory optimization); memory shared with older Cleaned snapshots that the cleaning history keeps is counted by both budgets (conservative); the generic snapshot helpers still live in `core/cleaning/snapshots.py`; and resolving the applied filters of the selected source, with protection against filtering twice, belongs to Milestone 5.2.

### 8.1b Filters & Sorting (Phase 5, Milestone 5.2)

- Contracts (`core/common/filter_types.py`): `FilterLogic`, `FilterOperator` (with its number of operands), the approved `OPERATORS` table by stored `ColumnKind`, `ColumnInfo` (name, kind, time zone), `FilterCondition`, `SortKey`, and `FilterConfig` (one global AND/OR, conditions, sort keys in priority order; `to_config` / `from_config` to and from the frozen settings stored with the result; `describe`). Values are validated by the configuration policy (finite, immutable).
- Engine (`core/analysis/filters.py`, pure): `column_infos` (stored kinds via `detect_column_kind`; the time zone of a typed column, or the one zone shared by a column of date/time objects, otherwise none and date conditions are refused), `parse_value` / `parse_values` (typed input; a whole number is an `int` and a decimal an exact `Decimal`, compared exactly with integer and `Decimal` values and as the nearest float with floating-point values; a date-only text is a `date`, a time makes it a `datetime`), `config_problems` (checked against column information, without data), `apply_filters` (vectorized masks, one AND/OR; text operators on text cells; dates resolved in the column's time zone as specified), and `sort_order` (dense ranks per key with `np.lexsort`, missing last, a final key on position so ties keep the source order).
- Export (`core/exporting/tabular_export.py`, pure, for the Export Center later): `csv_export`, `xlsx_export` (openpyxl write-only; text cells forced to string type; exact decimals that an Excel number cannot hold written as text with a note), `xlsx_problems` (both check text by value in every column that is not numeric, boolean, date/time, or duration, so category text is escaped and validated too), `needs_formula_escape`, and `ExportFile` (bytes, file name, media type, notes).
- State (`state/workspace_manager.py`): `run_filters` (refuses a temporary-result source; resolves the source, filters, and stores the result with `details` of input and result rows through `set_result`, atomically), `remove_applied_filters`, `get_result_rows` (an isolated page), and `resolve_analysis_input(store, selected, InputChoice)`: SOURCE gives the selected source; APPLIED_FILTERS gives the Filters result only if its effective input is the selected source and it is current, otherwise `AnalysisSourceError`. Results read through it depend on that exact filter run (`ResultDependency`), so re-running or removing the filters makes them Outdated. `source_columns` and `distinct_values` read stored data in place (never copied) and are cached under a dataset-scoped key per source version (Original and Cleaned by version, saved tables by ID, the Enriched workspace by revision), pruned of other versions and removed sources; distinct values are kept only up to 200 (else None).
- Page (`views/analysis_filters.py`): the draft rows are stable IDs under a dataset-scoped key (adding, removing, or reordering never moves another row's widgets); callbacks set widget values before widgets are drawn, and widgets get no defaults. The status of the result uses `get_result_status` with the draft configuration. Exports are prepared on request from the result (an isolated copy) and cached under a dataset-scoped key bound to the result ID, so other reruns build nothing, errors are shown, and a file is never offered for another result. The result's rows are browsed with the Dataset Explorer component, reading one page at a time. Run and Save catch unexpected exceptions (logged, a plain message, the previous result kept), as the Cleaning page does; after a save the page is drawn again (`st.rerun`) with the success message kept under a dataset-scoped key, so the source selector above lists the new table at once. Group By (5.3) will store its `InputChoice` in its own configuration, so changing between the source and the applied filters is a settings change.

### 8.1c Group By & Aggregations (Phase 5, Milestone 5.3)

- Contracts (`core/common/aggregation_types.py`): `AggFunction` (the nine functions, with labels and default output names), `FUNCTIONS` (the column types each accepts, by stored `ColumnKind`), `Measure` (function, column or none for Row count, output name), and `GroupConfig` (grouping columns, measures, and the `InputChoice`, which is part of the stored settings; `to_config` / `from_config`; `describe`).
- Engine (`core/analysis/aggregations.py`, pure): `aggregation_columns` (as `column_infos`, but a column with no value keeps its stored number or date type), `config_problems` and `name_problems`, and `group_by`. Rows get integer group numbers from per-column codes (`pd.factorize`; object columns through a key that keeps true/false apart from 1/0, missing values one code) combined with `np.unique`; groups are ordered with `sort_order` (falling back to first appearance when values cannot be ordered). Typed columns are aggregated with vectorized pandas group operations (`sum(min_count=1)`, sample `std`); integer sums whose magnitude could reach 2^62 and object columns (Decimal values, Python integers) are aggregated exactly value by value with Python numbers and `statistics`. The input is only read.
- State (`state/workspace_manager.py`): `analysis_input_ref` decides what a downstream work area reads (the selected source, or the current applied filters of that source as a result reference) without reading data; `resolve_analysis_input` uses it. `run_group_by` refuses a temporary-result source, resolves the input through it, groups, and stores the result with `details` (input rows, groups, whether the order is first appearance) through `set_result`, so its provenance records that exact input and freshness follows it transitively. `aggregation_source_columns` is cached like `source_columns`.
- Pages: `views/analysis_group_by.py` (input choice, grouping columns, measure rows with stable IDs, Run, Reset, Clear, result) and `views/analysis_outputs.py`, the save and quick-export sections shared by Filters & Sorting and Group By (one implementation of the rerun after saving, the export bound to the result ID, and the unexpected-failure handling).

### 8.1d Calculated Columns (Phase 5, Milestone 5.4)

- Contracts (`core/common/calculation_types.py`): `Operation` (the approved catalogue, each with an `OperationSpec`: category, typed operand `Slot`s by stored `ColumnKind` with the constant type each allows, `OptionSpec`s, and whether its one slot repeats), `Operand` (a column named exactly, or a constant as typed text), and `Calculation` (operation, operands, options; `references`, `describe`, `default_name`, `to_config` / `from_config`, which refuses anything unknown). A stored `CalculatedColumn` is made with `calculations.calculated_column`, so `depends_on` is always derived from the operands; `definition_of` refuses a column whose metadata does not match its definition.
- Engine (`core/analysis/calculations.py`, pure): `calculation_problems`, `name_problems`, `compute` (one column and per-reason counts: missing operands, division by zero, invalid or non-finite, out-of-range dates, daylight-saving gaps and repeats), `extend` / `build` (columns computed in order, each checked against the columns before it), `dependents`, and `rename_references`. There is no expression language: operations are a fixed dispatch to vectorized NumPy and pandas code (whole numbers in int64 while magnitudes stay below 2^62, otherwise exact Python integers; exact decimals with `decimal` contexts; text through pandas string methods and Cleaning's `to_text`; dates on local wall-clock values with NumPy calendar arithmetic, then localized with explicit gap and repeat rules). A unit test checks that the engine and its contracts call no `eval`, `exec`, `compile`, `getattr`, `setattr`, `__import__`, or pandas `eval` / `query`. The input is only read. `aggregation_columns` also keeps the text type and time zone of a column with no value.
- State (`state/workspace_manager.py`): `add_calculated_column`, `update_calculated_column` (recomputes the edited column and every later column; renames follow; a broken dependent refuses the whole change with `AnalysisDependencyError`), `remove_calculated_columns` (refuses when other columns use it unless confirmed, then removes them together), `preview_calculation` (reads the stored data in place and returns an isolated 25-row frame; changes nothing), `regenerate_enriched` (default builder: `calculations.build`), `save_enriched_table` (a saved table whose provenance is the workspace at its exact revision), `enriched_users` (current results and saved tables that read it, for warnings), `enriched_base_options`, `enriched_columns` (cached per revision), `get_enriched_rows`, and `get_enriched_summary` (no data copied). Adding and editing require a current workspace. Every change builds the next revision completely, snapshots it with `make_snapshot` sharing NumPy buffers already owned by the previous revision (other storage is copied, as for any snapshot), and installs it through `_commit` (memory budget), so a failure changes nothing. `column_definition_problems` compares names ignoring case.
- Pages: `views/analysis_calculated.py` (create, status with Regenerate and confirmed Discard, the column list with Edit and confirmed Remove, the builder with an explicit preview bound to its settings and the revision, and the data with save and export through `views/analysis_outputs.py`, which now accepts a save function and a data loader bound to an identity, used for the Enriched revision).

### 8.1e Trend Analysis (Phase 5, Milestone 5.5)

- Contracts (`core/common/trend_types.py`): `Period`, `PeriodStatus`, and `TrendConfig` (date column, period, Group By `Measure`s, change on or off, moving-average window, and the `InputChoice`; `derived_names`, `describe`, `to_config` / `from_config`).
- Engine (`core/analysis/trends.py`, pure): `trend_problems` and `trend`. Dates are read with `as_datetimes` and taken as local calendar days; each dated row gets a consecutive period number (NumPy calendar arithmetic; weeks counted from a Monday), and the measures are computed by `group_by` on that number, so every Group By rule applies unchanged. The periods between the first and last are filled (counts 0, other measures missing), labels and starts are derived from the period numbers, and changes and moving averages are computed per measure (exact for whole numbers and decimals, `rolling(min_periods=N)` otherwise). An object column with no value among the dated rows keeps its number or date type. The input is only read.
- State (`state/workspace_manager.py`): `run_trend` refuses a temporary-result source, resolves the input with `resolve_analysis_input`, computes the trend, and keeps it with `details` (input rows, rows without a date, periods, periods without data, partial periods, zero denominators, time zone) through `set_result`, so provenance, freshness, the memory budget, and saving work as for the other work areas.
- Pages: `views/analysis_trends.py`, and `views/analysis_measures.py`, the measure rows now shared by Group By and Trend Analysis (stable row IDs under each area's dataset-scoped draft key; the widget keys are unchanged).

### 8.1f Visualizations (Phase 5, Milestone 5.6)

- Contracts (`core/common/chart_types.py`): `ChartType`, `ChartSource` (`SourceChoice` and a saved table's ID), the option enums, and `ChartConfig` (every setting of a chart; `to_config` / `from_config`, `default_title`), with the limits (series, slices, scatter points, outliers, windows, bins).
- Engine (`core/analysis/charts.py`, pure): `chart_problems` and `chart_data`, giving a bounded chart data table and its details (counts of rows left out, windows, Other, sampling, outliers, periods). Categories and series are grouped with `aggregations.group_ids` (now public; one key uses a 1-D unique, also speeding up Group By), measures and Other with `group_by` on group codes, date lines with `trends.trend`, sampling with a seeded NumPy generator, and statistics with NumPy. The input is only read. Version 1.0.0 adds `PlotMode.VALUES` (`ChartConfig.plot`, default `MEASURE` so earlier saved settings load unchanged): `_values_bar`, `_values_line`, and `_values_donut` copy the Y column's values by row position (no arithmetic), refuse a repeated category, x, or category-and-series key found with `group_ids` (`_refuse_repeats`), select categories with the same window but never an Other, and keep at most eight series, counting the rest (`series_left_out`). The view sets the default plot mode from the chart's source (`_default_plot`).
- State (`state/workspace_manager.py`): `chart_source_ref` (what a chart reads, without data; no fallback), `chart_status_input` (what its "another input" note compares with), `run_chart` (through `set_result`, so provenance, lineage, freshness, and the memory budget apply to the chart data and its details), `save_chart` (a `SavedArtifact` of kind chart: the result's snapshot, settings, details, and lineage), and `list_saved_charts`.
- Presentation: `ui/visualizations.py` draws each type from its chart data with the shared Plotly styling and gives the browser-side PNG configuration; `views/analysis_visualizations.py` is the work area (builder, actions, result, window controls, chart data, saving, export, and the saved charts). Every work area now has its own view, so the page's generic placeholder panel (`ui.analysis.result_panel` and `not_available`) was removed.

### 8.1g Saved Analysis Artifacts (Phase 5, Milestone 5.7)

- State (`state/workspace_manager.py`): `rename_artifact` (replaces the artifact's name only; `_new_name` skips the artifact being renamed), `artifact_users` (a fixed-point walk over saved artifacts' provenance, the Enriched workspace's base and lineage, and results' lineage, by artifact ID and Enriched workspace ID), `deletion_impact` (those users and the memory released: the retained estimate with and without the artifact, so shared buffers are not counted as freed), `delete_artifact` (removes that artifact only), `get_artifact_rows` (an isolated page of a snapshot), and `dependency_label` (a dependency as recorded with what it is now). Freshness already follows saved artifacts by ID and reports a missing one as deleted, so rename and deletion need no change to provenance or to the evaluator.
- Pages: `views/analysis_artifacts.py` (memory usage, overview with search and filters, details, rename, confirmed delete, snapshot or chart, and export through `views/analysis_outputs.py`), drawing charts with `views.analysis_visualizations.draw`; `ui.analysis.memory_usage` shows the estimate.

### 8.1h Analysis integration (Phase 5, Milestone 5.8)

- End-to-end tests (`tests/integration/test_analysis_end_to_end.py`) run one realistic workflow through the managers (Import, Cleaning, Enriched columns feeding Filters, Group By, Trend Analysis, and Visualizations, saving, renaming, exporting, Reset, regeneration, deletion, replacement) and render the whole Analysis page with all of it in place; `tests/unit/test_analysis_precision.py` covers numbers at the limits across the engines.
- Exact decimal sums and medians in `aggregations._reduce` use an unlimited-precision context; statistics of whole numbers beyond floating point switch the column to decimals. `trends`, `calculations`, and `charts` convert to floating point only where it cannot overflow, or treat overflow as a missing, counted value.

### 8.2 Temporary Results

Filters, aggregations, calculated columns, and trends may create temporary analysis results.

Temporary results must not mutate Original or Cleaned.

### 8.3 Enriched Workspace

Calculated columns belong to an analysis workspace.

The workspace must preserve the source relationship and relevant dependencies.

Calculated columns may depend on compatible existing workspace columns.

Deleting a calculated column requires checking downstream dependencies.

The Enriched workspace must never mutate Original or Cleaned. It records the source version it was built from. When that source changes, dependent enriched results become Outdated. They are not silently rebuilt or overwritten, and the user must explicitly regenerate or recreate them.

### 8.4 Saved Tables

Saved analysis tables must include:

- Unique identifier.
- User-defined name.
- Data snapshot.
- Source reference.
- Source version.
- Dependency metadata.
- Freshness status.

Compatible saved tables may serve as sources for additional analyses.

### 8.5 Saved Charts

Saved charts must include:

- Unique identifier.
- User-defined name.
- Chart type.
- Chart configuration.
- Required data snapshot or equivalent reproducible historical data.
- Source and version references.
- Dependency metadata.
- Freshness status.

Historical charts must remain viewable even when upstream data changes.

### 8.6 Exports

- The Analysis page may quick-export the current compatible table result to CSV/XLSX (from Milestone 5.2, when table results first exist).
- The Export page offers managed datasets and saved artifacts only.
- Temporary analysis results must be saved as named artifacts before they appear on the Export page.
- Chart underlying data is exportable as CSV/XLSX.
- Exports contain the full selected data, not the displayed preview.
- Exports of Outdated artifacts carry a visible warning.
- Deferred downloads (Milestone 6.1): `state/export_manager.py` lists the exportable items (no data copied), checks an export before it is offered (`check`: `tabular_export.preflight`, cached per identity and format under a dataset-scoped key), and returns the download button's callable (`downloader`). The callable holds only the stored immutable snapshot (`dataset_manager.get_dataset` frames, `workspace_manager.stored_data`), the file name, and the format, and calls `tabular_export.build`; it never reads or changes session state, so it is safe on Streamlit's server thread, and repeated or concurrent clicks build identical files. `tabular_export.preflight` counts with the same classifier the writers use (`_xlsx_value`; typed columns counted at once), so a file's notes always match the notes shown before it.
- Chart image reliability (Milestone 6.6): a request waits at most `LOCK_WAIT_SECONDS` (30 s) for the browser and a drawing takes at most `TIMEOUT_SECONDS` (30 s, previously 90 s); either failure, or any error while drawing, is logged with its duration and wait (never the chart's content), the lock is released, Kaleido closes its browser, and the download fails with a plain message. Timings of every drawing are logged at INFO.
- Chart images (Milestone 6.2): `core/exporting/chart_export.py` draws a Plotly figure as a PNG with Kaleido (`to_png`) after `png_status` has found Kaleido and a browser (once per process). Each image starts and closes its own headless browser under a lock, so at most one runs (about 175 MiB measured locally) and nothing is retained between images; the page uses the plotly.js bundled with the installed Plotly and no MathJax, so nothing is downloaded. `export_manager.png_check` and `png_downloader` read a saved chart's settings, details, and stored chart data (never recomputed); the page passes `ui.visualizations.export_figure` (the same figure as on the Analysis page, laid out for a file), so the state layer never imports the UI. The download callable holds only that snapshot.
- PDF quality report (Milestone 6.3): `core/common/report_types.py` defines the seven `ReportSection`s. `state/export_manager.report_inputs` takes one consistent snapshot on the script thread (`ReportInputs`: the stored Original and Cleaned frames, not copied; the latest quality run of each source with its freshness and review statuses; every rule with its validity and latest runs; the cleaning history); `report_check` gives the file name, refusals, and notes; `report_downloader` returns the deferred callable, which only reads that snapshot. `core/exporting/pdf_report.build_report` is pure: it recomputes the profile (`profile_dataset`) and the Original/Cleaned counts (`core.cleaning.impact`) from the snapshot and lays the report out with ReportLab Platypus (A4, repeated table headers, a numbered canvas for "Page n of N"). `core/exporting/report_text.py` registers a system TrueType font at run time (never bundled; DejaVu Sans first, found in the usual folders or anywhere under `/usr/share/fonts`, then Arial, Liberation Sans, Segoe UI, else ReportLab's Bitstream Vera) and marks, never drops, what cannot be printed (`Printable`). Text stays in reading order in the report's content; `bidi_paragraph` (a ReportLab `Paragraph`) draws it in display order: python-bidi resolves the embedding levels of the whole paragraph (UAX #9 X1 to I2, read from its documented debug output, one level per UTF-8 byte), and after ReportLab has wrapped the paragraph, each line is reordered (L1, L2) and mirrored (L4) only while it is drawn, so wrapping, measuring, and splitting across pages keep the logical text. A part continued after a page break keeps the whole paragraph's text and its offset in it (`split`), so its lines are reordered with the paragraph's levels, as UAX #9 requires (a page break does not end a paragraph); lines in mixed styles are resolved one line at a time. L3 is not applied: ReportLab does not position marks and Hebrew fonts draw a zero-width point onto the following glyph, so points stay just before their letters in display order. Single-line text (bar labels, the page header) uses `visual`.
- Export Center (Milestone 6.4): `views/export_page.py` groups `export_manager.list_exports` by kind into four sections and reuses `analysis_outputs.render_downloads` (CSV/XLSX), the PNG and PDF buttons, and their checks unchanged; each section checks and registers downloads for its chosen item only. `ExportItem.artifact_name` is a saved artifact's own name (the page's title for a saved chart); `export_manager.report_contents` says what each report section will contain, from the same `ReportInputs` snapshot as the PDF.
- Memory (deferred downloads): no export bytes are kept in session state. Streamlit keeps each button's callable, and through it a reference to an already retained immutable snapshot, while the page shows that button, and drops it at the next run's cleanup; a snapshot deleted in the meantime stays alive until then. A click builds the file in memory (transient: the output, plus the writer's working memory, about the workbook's size for XLSX) and Streamlit's media storage keeps the bytes until its cleanup on a later run; identical files are stored once. Buttons use `on_click="ignore"`, so a click does not rerun the page and cannot race that cleanup.

## 9. Dependency and Freshness Tracking

### 9.1 Provenance

Every saved analysis artifact must identify the source data and transformations on which it depends.

### 9.2 Transitive Dependencies

Dependencies may form chains.

Example:

```text
Cleaned Dataset
      |
      v
Saved Table A
      |
      v
Saved Table B
      |
      v
Saved Chart C
```

When Cleaned changes, all dependent artifacts in the chain must become Outdated.

### 9.3 Outdated Artifacts

Outdated artifacts:

- Remain available as historical snapshots.
- Must display a visible warning.
- May be exported with an appropriate warning.
- Must not be silently recalculated.
- Must not be presented as current.

### 9.4 Analysis from Outdated Sources

If the user explicitly creates a new analysis from an outdated saved artifact, the new result must retain that historical provenance.

It must not be treated as current simply because it was created recently.

### 9.5 Deletion

Deleting an artifact or calculated column must account for dependent artifacts.

The application must warn about consequences and avoid leaving invalid references without clear handling.

### 9.6 Quality Results and Rules

- Profiling and Quality use the current Cleaned dataset by default; users can explicitly switch to Original. Switching sources must not mutate either dataset.
- Quality evaluation results record the source dataset and version used.
- Results from an older version must not be presented as current. Historical results may be preserved where appropriate, marked Outdated.
- Re-running checks produces results for the current version of the selected dataset.
- Custom rule definitions persist across cleaning changes. Rules that reference missing, renamed, deleted, or incompatible columns are marked Invalid and report Not Evaluated until corrected. Rules are never silently redirected to different columns.
- Replacing the active dataset clears its custom rules and quality results (section 6.4).

## 10. State Management Contracts

State managers should expose explicit operations rather than allowing arbitrary page-level changes.

Suggested responsibilities:

### `session_manager.py`

- Initialize session state.
- Reset relevant session state.
- Coordinate session-level lifecycle.

### `dataset_manager.py`

- Import and replace datasets; each import starts the dataset's cleaning history.
- Access managed Original and Cleaned (isolated copies, section 7.2).
- Install cleaning transitions atomically (`commit_cleaning`) and manage dataset versions (section 7.5).
- Provide read-only access to the selected source (Original or Cleaned) together with its dataset identifier and version (`get_source`), so results can record what they were computed from.

### `quality_manager.py`

- Save, edit, and delete custom quality rule definitions.
- Run automatic quality checks and custom rules on request, against the selected source.
- Store the latest results per source, with the dataset identifier, source version, rule revisions, and run time, plus short summaries of earlier runs in the session.
- Report result freshness (current or Outdated) and rule validity.
- Store review statuses (Reviewed, Ignored) per source by finding identity with the evidence they were set against, apply them to later runs only when both match, and refuse review changes on Outdated results.
- Keep all rules, results, and review statuses under dataset-scoped session keys, so a confirmed dataset replacement clears them.
- Custom rules: keep definitions in creation order with a stable ID and a revision that increases with each edit; refuse duplicate names; run one rule (enabled or not) or all enabled rules; keep the latest result per rule and source with its run time; report Outdated when the source version or the rule revision changed. Column information for the rule builder and rule validity are cached per source version, so page reruns do not re-infer column types.

### `cleaning_manager.py`

- Create, store, return, and discard the cleaning preview (one at a time, dataset-scoped).
- Apply a preview atomically after checking its base and verifying the recomputed result (section 7.3).
- Restore an earlier step, reset to Original, and release restore points (section 7.4).
- Report the history (metadata only), step data (isolated copies), usage, and limits.
- Work with operations only through the `CleaningOperation` protocol.

### `workspace_manager.py`

- Manage analysis workspaces.
- Save and retrieve analysis tables.
- Save and retrieve charts.
- Track artifact dependencies.
- Update artifact freshness.
- Coordinate dependency-aware deletion.

### `export_manager.py`

- List the exportable datasets and saved artifacts without copying data (never temporary results; the Analysis page's quick export reaches those by key).
- Check each export before it is offered (format limits, notes), cached per identity.
- Return deferred download callables bound to the exact snapshot shown, which never read session state: tabular files, saved charts' PNG images, and the PDF report from one consistent snapshot (`report_inputs`).
- Limit large XLSX and PDF builds to two at a time and log failures without user data (sections 8.6 and 12).

The exact public APIs should be designed incrementally during implementation.

Avoid creating unnecessary abstractions before their use cases exist.

## 11. Error Handling and Validation

Use shared domain exceptions and validation helpers.

Validation must cover:

- Unsupported file types.
- File-size limits.
- Invalid worksheets or header rows.
- Incompatible data types.
- Invalid cleaning parameters.
- Invalid analysis configurations.
- Missing source references.
- Stale cleaning previews.
- Custom rules referencing missing, renamed, deleted, or incompatible columns.
- Broken or outdated dependencies.
- Unsupported export operations.

The UI should translate technical errors into understandable English messages.

Do not expose unnecessary stack traces to end users.

Unexpected errors should remain diagnosable during development.

## 12. Performance and Memory

The MVP upload limit is 20 MB.

The target representative workload is approximately 100,000 rows and 20 columns, subject to benchmarking.

Guidelines:

- Prefer vectorized Pandas operations.
- Avoid unnecessary full-data copies.
- Copy data defensively where ownership boundaries require it.
- Avoid recalculating expensive profiles unnecessarily. Profiling results are cached per dataset identifier, source, and version under a dataset-scoped session key: each version is profiled once, and replacing the dataset clears the cache.
- Keep previews bounded without truncating underlying results. For example, the cached profile keeps every value that does not match a column's likely type, and the Profiling page renders that list one page at a time.
- Evaluate memory implications of saved snapshots. Cleaning snapshots share unchanged columns with each other and with Original; the retained memory of earlier states is estimated and bounded by the history limits (section 7.4).
- Benchmark representative operations.
- Document limitations discovered during testing.

Performance optimization must not compromise data correctness or reversibility.

### Measured (Milestone 6.6)

`scripts/benchmark.py` (run by hand; no new dependency) runs the whole workflow (import, profiling, quality checks and three rules, cleaning with a restore, Enriched data, filters, Group By, trend, chart, and CSV, XLSX, PNG, and PDF exports, then replacing the dataset) in a fresh process per scenario. It records the time and the operating system's resident memory (RSS) of the process during and after each stage, the RSS of its child processes (Chromium), the application's own estimates of retained data, and, after the replacement, the pandas and NumPy data still alive. Refusals (an export over a limit) are recorded, never bypassed.

Measured locally (Windows 11, Python 3.13, a 12-core laptop with 16 GiB). Timings varied between sessions by a factor of up to about two for unchanged code (the machine's power and thermal state), so they are indicative; the faster session is quoted. For the target workload, 100,000 rows × 20 columns (13 MiB CSV):

| Stage | Time | Target (D4) |
|---|---|---|
| CSV import | 2.0 s | 5 s |
| Profiling | 2.0 s | 5 s |
| All quality checks | 2.8 s | 20 s |
| Each cleaning action | 0.7 to 0.8 s | 5 s |
| Each analysis run | under 0.1 s | 3 s |
| CSV export | 1.1 s | 5 s |
| XLSX export (2,000,000 cells) | 25 s | 60 s |
| PDF report (all sections) | 3.0 s | 15 s |
| PNG image | 1.7 s | 5 s |

- Memory, 100,000 × 20: the process peaked at 420 MiB (during the import); about 70 MiB of retained data (datasets 44 MiB, cleaning history 2 MiB, analysis 26 MiB). Chromium's process tree, only while a PNG is drawn, peaked at 627 to 647 MiB (820 MiB once, under load), so the whole peak stays near 1.1 GiB, below the provisional 1.5 GiB threshold. A CSV close to 20 MB (136,350 × 20) peaked at 0.5 GiB.
- After the dataset is replaced, RSS stays 29 to 67% above the starting baseline, but the live pandas and NumPy data is 0.0 MiB in every scenario: memory kept by the allocator for reuse, not data retained by the application (the provisional 15% threshold is therefore not a leak criterion).
- XLSX import: a workbook of 2.77 million cells (15 MiB) imports with a peak of 0.4 GiB in 35 s plus about 10 s for the guard's scan (twice that in a slower session). A 19.5 MB workbook of 3.7 million cells is refused by the guard (3,000,000-cell limit) after scanning about 3 million of its cells (28 s in the slower session, peak 0.2 GiB); before the guard, its import ran (peak 0.5 GiB) and took hours in a session that was suspended overnight, so its time is not comparable.
- Concurrent exports (4 XLSX and 2 PDF of 100,000 × 20, and a PNG, at once): before the limit on large builds, the process rose by 430 MiB (peak 673 MiB) and took 266 s; with at most two XLSX or PDF builds at a time (`export_manager.HEAVY_EXPORTS`, waiting at most 120 s), it rose by 197 MiB (peak 440 MiB) and took 101 s, every export succeeding.
- Dense CSV (Milestone 6.8, planning measurement): two synthetic files of 19 MiB, 199,229 rows × 50 columns (about 10 million one-character cells). As numbers: imported in 7.0 s, process peak 478 MiB, about 170 MiB kept afterwards. As text: imported in 5.4 s (stage peak 398 MiB), profiled in 7.0 s (291 MiB), all quality checks in 13.3 s (292 MiB), process peak 479 MiB. These cover those files and steps only and do not establish a general memory bound; cleaning, analysis, and exports of such files were not measured.
- Not measured here: Streamlit Community Cloud (workloads up to 100,000 × 20 were tested there, but its memory and CPU use were not measured), and many simultaneous sessions (budgets are per session; there is no process-wide budget).

## 13. Testing Architecture

Use pytest.

### Unit Tests

Test isolated core functions, including:

- File parsing.
- Profiling calculations.
- Automatic quality checks.
- Custom validation rules.
- Cleaning operations.
- Filters and aggregations.
- Calculated columns.
- Trend calculations.
- Export preparation.

### Integration Tests

Test workflows involving state and multiple modules, including:

- Import and dataset initialization.
- Dataset replacement.
- Cleaning preview and commit.
- Pipeline replay and revert.
- Saved artifact creation.
- Transitive dependency invalidation.
- Outdated artifact behavior.
- Quality result freshness and invalid rule handling after cleaning changes.

### End-to-End Tests (Milestone 6.5)

- `tests/integration/test_end_to_end.py`: Import → Profiling → Quality → Cleaning → Analysis → Export through the real managers, with all six workflow pages and Home rendered (AppTest) on the resulting state and the same dataset and versions checked on each. Covers the sample, a problematic workbook (title rows above the header, mixed kinds, text that looks like a formula, Hebrew and Greek, an empty column, duplicates), one-cell and all-missing datasets, a file without data rows (refused with its reason), a 50,000-row dataset (correctness only), Restore and Reset, and session isolation and replacement. CSV, XLSX, PNG, and PDF outputs are checked against their source data or saved snapshots.
- `tests/browser/test_real_browser.py` (opt-in: `DQS_BROWSER_TESTS=1`; skipped without Chrome or Chromium): the application on Streamlit's own server, driven in a real headless Chrome through the DevTools protocol (`choreographer`, a Kaleido dependency): from Home (Try Sample Dataset), the sample through all six workflow pages (Import, Profiling, Quality Score, a Cleaning action, a generated chart with Plotly's browser-side PNG download, saving it), real downloads of CSV, XLSX, the server-side PNG, chart data, and the PDF compared with the same exports made in-process, a Cleaning Reset and the Outdated files that follow; CSV and XLSX uploads from Home (Get Started) through the file input, replacement with confirmation, and their downloads; and Home itself (the seven navigation links in order, its sections, the video's embed address, full screen, 16:9 shape and fallback link, no horizontal overflow at 1440, 820, and 390 px wide, Get Started by keyboard, and an active dataset kept after going to Home and back).
- `tests/integration/test_home_page.py` (AppTest, Version 1.1.0): Home as the default page without a dataset, its sections in order, the workflow items and figures from the implementation, the video settings and fallback link, the version note, Get Started and Try Sample Dataset (nothing imported until confirmed; an active dataset replaced only after the replacement is confirmed), and every kind of work (dataset and version, cleaning history, quality run, custom rules, saved tables and charts) kept after going from each page to Home and back.

### Performance Tests

Benchmark representative workloads and detect significant regressions where practical. `scripts/benchmark.py` is run by hand (section 12); the test suite checks the bounds that matter for safety (the XLSX guard's limits and its bounded memory, the PNG lock and timeouts, the limit on large builds) rather than timings, which vary between machines.

### CI

Use GitHub Actions to install dependencies and run the approved automated test suite.

Tests must not require a running Streamlit server for core processing behavior.

## 14. Implementation and Collaboration Rules

The project must be implemented incrementally.

Claude Code must:

1. Read relevant approved documentation before implementation.
2. Work only within the explicitly authorized task scope.
3. Explain planned files and changes before major implementation work.
4. Avoid implementing future phases prematurely.
5. Avoid inventing new product requirements.
6. Avoid adding dependencies without approval.
7. Keep UI and core processing separated.
8. Add relevant tests.
9. Report changed files and executed commands.
10. Stop for review after each approved task.
11. Never commit, push, or deploy without explicit authorization.

Do not create every target module as an empty placeholder merely to match the directory tree. Phase 1 creates only the package directories and their `__init__.py` files; feature modules are added in the phase that implements them.

## 15. Architecture Acceptance Criteria

The architecture is correctly implemented when:

1. The six-page application structure is clear.
2. Core processing logic is independent of Streamlit.
3. Presentation and state responsibilities are separated.
4. Original data is protected.
5. Cleaning previews are isolated.
6. Cleaning commits are atomic.
7. Cleaning history can be replayed and reverted.
8. Cleaned versioning remains monotonic.
9. Analysis workspaces do not mutate managed datasets.
10. Saved tables and charts preserve historical snapshots.
11. Artifact provenance and transitive dependencies are tracked.
12. Outdated artifacts remain viewable with warnings.
13. Dataset replacement safely resets dependent session state.
14. Automated tests cover critical processing and state behavior.
15. The application can be maintained and extended without major structural rewrites.

---

**Architecture Principle:** Keep data processing pure, state transitions explicit, historical artifacts trustworthy, and presentation responsibilities separate.
