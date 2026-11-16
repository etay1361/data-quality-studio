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
- PNG chart export through Plotly and Kaleido (proposed). Kaleido's runtime and browser requirements and its compatibility with Streamlit Community Cloud must be verified before chart export is considered complete.

### Development and Quality

- pytest.
- Git.
- GitHub.
- GitHub Actions.
- VS Code.
- Claude Code as an implementation assistant.

### Deployment

- Streamlit Community Cloud.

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
- Registering the six application pages.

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

`ui/` contains reusable presentation components and styling. `ui/charts.py` holds the shared Plotly styling; `ui/profiling.py` and `ui/quality.py` hold the presentation pieces of those pages.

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

### 7.1 Operation Contracts

Each cleaning step should be represented as structured data.

A cleaning operation contains:

- Operation type.
- Target columns.
- Validated parameters.
- Relevant execution metadata.

Use typed structures or dataclasses where appropriate.

Avoid storing arbitrary executable Python code as cleaning steps.

### 7.2 Preview Isolation

Preview execution must operate on isolated data.

The preview must not mutate:

- Original.
- The active Cleaned dataset.
- The applied-step history.
- Saved analysis artifacts.

### 7.3 Atomic Commit

When the user confirms a preview:

1. Verify the preview is based on the current source version.
2. Validate the operation.
3. Execute it safely.
4. Commit the resulting Cleaned dataset and history together.
5. Increment the Cleaned version.
6. Update dependent artifact freshness.

If execution fails, managed state must remain unchanged.

### 7.4 Replay and Revert

The cleaning pipeline must support deterministic replay.

Reverting to a selected step rebuilds Cleaned from Original using the retained prefix of the applied pipeline.

Resetting Cleaned restores the Original content and clears the applied steps.

Revert and reset require confirmation.

### 7.5 Versioning

Cleaned versions must increase monotonically for each committed state transition.

A reverted dataset must receive a new version identifier rather than reusing an older version.

This prevents previously saved artifacts from appearing current incorrectly.

## 8. Analysis Workspace Architecture

Analysis must be separated from managed source datasets.

### 8.1 Supported Sources

Analysis may use:

- Original.
- Cleaned.
- Compatible saved analysis tables.
- Supported temporary or enriched workspace datasets.

Cleaned is the default source.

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

- The Analysis page may quick-export the current compatible table result to CSV/XLSX.
- The Export page offers managed datasets and saved artifacts only.
- Temporary analysis results must be saved as named artifacts before they appear on the Export page.
- Chart underlying data is exportable as CSV/XLSX.
- Exports contain the full selected data, not the displayed preview.
- Exports of Outdated artifacts carry a visible warning.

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

- Import and replace datasets.
- Access managed Original and Cleaned.
- Apply confirmed cleaning transitions.
- Manage dataset versions.
- Coordinate cleaning history.
- Provide read-only access to the selected source (Original or Cleaned) together with its dataset identifier and version (`get_source`), so results can record what they were computed from.

### `quality_manager.py`

- Save, edit, and delete custom quality rule definitions.
- Run automatic quality checks and custom rules on request, against the selected source.
- Store the latest results per source, with the dataset identifier, source version, rule revisions, and run time, plus short summaries of earlier runs in the session.
- Report result freshness (current or Outdated) and rule validity.
- Store review statuses (Reviewed, Ignored) per source by finding identity with the evidence they were set against, apply them to later runs only when both match, and refuse review changes on Outdated results.
- Keep all rules, results, and review statuses under dataset-scoped session keys, so a confirmed dataset replacement clears them.
- Custom rules: keep definitions in creation order with a stable ID and a revision that increases with each edit; refuse duplicate names; run one rule (enabled or not) or all enabled rules; keep the latest result per rule and source with its run time; report Outdated when the source version or the rule revision changed. Column information for the rule builder and rule validity are cached per source version, so page reruns do not re-infer column types.

### `workspace_manager.py`

- Manage analysis workspaces.
- Save and retrieve analysis tables.
- Save and retrieve charts.
- Track artifact dependencies.
- Update artifact freshness.
- Coordinate dependency-aware deletion.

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
- Evaluate memory implications of saved snapshots.
- Benchmark representative operations.
- Document limitations discovered during testing.

Performance optimization must not compromise data correctness or reversibility.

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

### Performance Tests

Benchmark representative workloads and detect significant regressions where practical.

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
