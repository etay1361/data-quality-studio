# Data Quality & Analysis Studio
## Product Specification — MVP v1.1

- **Status:** Approved — MVP v1.1
- **Product:** Data Quality & Analysis Studio
- **Platform:** Streamlit Web Application
- **Language:** English
- **Primary Audience:** Data analysts, students, and professionals working with tabular datasets
- **Technical Architecture:** ARCHITECTURE.md v1.2 — Approved
- **Design System:** DESIGN_SYSTEM.md v1.1 — Approved
- **Development Plan:** DEVELOPMENT_PLAN.md v1.1 — Approved

---

## 1. Product Vision

Data Quality & Analysis Studio is a professional, interactive web application that allows users to import, understand, validate, clean, analyze, visualize, and export tabular data.

The application combines essential data quality and exploratory analysis capabilities into a single, transparent workflow.

The product should demonstrate practical data engineering, data analysis, and software development skills while remaining useful as a standalone tool.

### Primary Objectives

- Simplify the initial exploration of unfamiliar datasets.
- Identify common data quality issues.
- Enable controlled, reversible cleaning operations.
- Provide flexible analytical capabilities without requiring users to write code.
- Generate reusable tables, visualizations, and reports.
- Preserve transparency around data transformations and dependencies.

## 2. Target Users

The MVP is intended for:

- Junior and intermediate data analysts.
- Data analytics students.
- Professionals exploring CSV and Excel datasets.
- Users who need basic data quality assessment without writing Python.

The interface must remain understandable to non-programmers while supporting meaningful analytical workflows.

## 3. Product Scope

The application contains seven pages: Home (added in Version 1.1.0) and the six primary pages of the data workflow, in this navigation order:

1. Home
2. Import
3. Profiling
4. Quality
5. Cleaning
6. Analysis
7. Export

Version 1.0.0 had only the six workflow pages, and opened on Import.

### Home (Version 1.1.0)

Home is the default page: a new session opens on it, at the app's root address. It introduces the product and is not a workflow stage: it needs no dataset, changes no data, and going to Home and back keeps all session state (the dataset and its versions, the cleaning history, quality results and review statuses, custom rules and their results, and analysis results). From top to bottom it shows:

- The product identity, the headline "From Raw Data to Trusted Insights.", and a one-line summary.
- **Get Started**, which opens Import, and **Try Sample Dataset**, which opens Import with the sample dataset chosen as the source. Nothing is imported from Home: the import's preview, confirmation, and replacement of an active dataset work exactly as on Import. When a dataset is active, Home says so and that the sample replaces it only after that confirmation.
- The product walkthrough (about 6 minutes), embedded from YouTube with Streamlit's video element: 16:9, sized to the page up to 880 px wide, with the player's controls and full screen, and no autoplay. A link opens it on YouTube. A note states that the walkthrough shows Version 1.0.0. The video is not stored in the repository; its privacy implications are described in LIMITS_AND_PRIVACY.md.
- "One Complete Data Workflow": the six stages with their icons and one-line descriptions. It is informational; navigation stays in the sidebar.
- Three figures: the number of cleaning actions and of chart types (counted from the implementation), and the number of tests that passed in the full automated suite for this version (a recorded result, updated at each release).
- A footer naming the developer, with links to the GitHub repository and its documentation.

The MVP supports one active dataset per session.

All processing occurs within the active Streamlit session. Persistent user accounts, databases, and project storage are outside the MVP scope.

## 4. Import

### Supported Formats

- CSV
- XLSX

### Import Capabilities

- Upload files up to 20 MB.
- Select an Excel worksheet when applicable.
- Select the row containing column headers.
- Preview the first 10 data rows before confirming the import.
- Preserve values exactly: only empty cells are missing values, and text such as `N/A` stays text (reported in the preview).
- Read CSV values as exact text and convert a column to numbers or booleans only when no value changes. Columns with leading zeros (`007`), more than 15 significant digits, or spaces around numbers stay text. Dates are not converted on import.
- Let the user review CSV column types: keep any column as text, or convert a numeric-looking column to numbers. A conversion that changes values shows what changes, with examples, and requires explicit acceptance. Columns that contain non-numeric values cannot be converted on import, because those values would become missing.
- XLSX cells keep the types stored in the workbook.
- XLSX formulas are read as the values they had when the workbook was last calculated (their cached results). Formula cells without a saved result (a workbook written by a program that does not calculate formulas) are imported as empty cells, and the preview warns how many there are in the imported rows (the header row and below) and how to keep their values (open the workbook in Excel or LibreOffice, let it recalculate, and save it). Formulas are never calculated, and never imported as their text.
- XLSX workbooks are checked before they are read (Milestone 6.6), so a workbook that would exhaust memory is refused with the reason and what to do (remove unused rows and columns, split the data, or save it as CSV), never truncated: at most 3,000,000 cells in the worksheet's effective grid (its last row with a value × its last column with a value, however sparse), at most 3,000,000 shared text entries, size limits on the archive and on each part, and no damaged, encrypted, or malformed archives or XML, nor XML with a document type declaration. A high compression ratio alone is not a reason to refuse.
- Display basic file and dataset metadata.
- Detect and explain invalid or unsupported inputs.
- Confirm before replacing an existing active dataset.

### Sample Dataset

Provide a synthetic e-commerce dataset containing approximately 1,000 rows and 12–15 columns.

The sample should include realistic data quality issues for demonstrating the application's capabilities.

### Dataset Lifecycle

Importing a new dataset establishes:

- A protected Original dataset.
- An initial Cleaned dataset.
- Dataset identity and import metadata.
- The initial version state.

Replacing the active dataset clears dependent session work after user confirmation.

### Dataset Explorer

The Import and Cleaning pages include a Dataset Explorer: a read-only, collapsible table (open by default) for browsing the actual dataset page by page.

- It states the dataset shown with its version, its total rows and columns, and the rows on screen (for example "Rows 41–50 of 105").
- Pages hold 5, 10 (the default), 20, 50, or 100 rows, with numbered page buttons and previous and next arrows. Wide tables scroll horizontally.
- Rows are numbered by position, from 1 and continuously across pages, in a Row column (labelled Row position when the dataset has its own Row column). The dataset's own row labels are not shown.
- Values are shown as stored: identifiers keep leading zeros, nothing is rounded or converted, and mixed-type columns are shown as text. Cells cannot be edited.
- On Import it shows the active dataset's Original, below the import workflow, whatever step the workflow is at; with no active dataset it says so. It is separate from the preview of a file being configured.
- On Cleaning it comes before New action and shows Cleaned (the default) or Original at its current version, so each Apply (and later Restore or Reset) is reflected at once. The page is kept when the data changes or the source is switched, moved to the last page when there are fewer rows, and the first visible row stays on screen when the page size changes.
- Importing another dataset starts the explorer afresh (first page, Cleaned).

## 5. Profiling

### Source Dataset

- Profiling uses the current Cleaned dataset by default.
- Users can explicitly switch to Original.
- Results identify the selected dataset and its version.
- Switching sources must not mutate either dataset.

### Dataset Overview

Display:

- Total row count.
- Total column count.
- Missing-value count and percentage.
- Exact duplicate-row count.
- Column data-type summary.

### Column-Level Profiling

Provide:

- Column name and inferred type.
- Missing-value count and percentage.
- Unique-value count.
- Numeric descriptive statistics where applicable.
- Top five categorical values where applicable.
- Date range and distribution where applicable.

### Stored and Semantic Types

Profiling distinguishes the stored data type (how a column is held) from the likely semantic type inferred from its values:

- A text column whose values are mostly numbers or mostly dates is reported as Likely Numeric or Likely Date, with the recognition percentage.
- Values that do not match the likely type are counted, explained by reason (for example "not a number", "different date format", or "ambiguous day/month order"), and shown with a short preview. Every mismatching value can be inspected in a paginated list with its row number (counted from 1), its index label when that differs, the original value, and the reason. Missing values are never counted as mismatches.
- Identifiers and codes are protected from numeric treatment: values with leading zeros (for example `007`) or more than 15 significant digits, unique integer columns named like identifiers, and text columns named like identifiers whose values are mostly codes (for example `ORD-100001`) are reported as Likely Identifier. Uncertain cases keep their previous type.
- Likely Identifier columns show an identifier summary instead of statistics or a frequency chart: distinct identifiers, uniqueness percentage, identifiers that appear more than once, repeat occurrences, and a preview of the most repeated identifiers. Identifiers may legitimately repeat, and a repeated identifier is not a duplicate row.
- Columns without a dominant type are reported as Mixed; columns with too few values are not inferred.
- Statistics for Likely Numeric and Likely Date columns use the recognized values only, and state how many values were included and excluded.
- An ambiguous day/month order is reported; no date statistics are computed from a guess.
- Profiling never converts or changes values. For Likely Numeric and Likely Date columns it shows an informational recommendation (for example "Convert to Date") for the Cleaning page. The recommendation states how many values would convert and why the others would not. For dates it separates values in another recognizable format, ambiguous day/month values that need the user's interpretation (never converted automatically), and values that are not dates. For numbers, values that would not convert are never treated as zero or missing.

### Numeric Distributions

- Histograms offer a Full Range view (the default, every value) and a Focused Range view between the 1st and 99th percentiles.
- The focused view is display-only: it never changes the data or the statistics. It states its boundaries and how many values fall below and above it.
- The focused view is unavailable, with the reason shown, when it would not be meaningful: fewer than 20 values, all values equal, nearly all values the same, or no values outside the range. Integer columns with few distinct values show every value as its own bar and need no focused view.

Leading zeros are preserved by CSV import (section 4), so such codes reach Profiling intact. Known limitation: in XLSX workbooks, a number cell that only displays leading zeros through its number format holds the plain number, so those zeros are not part of the imported value.

### User Interface

- Searchable and sortable column overview.
- Individual column details.
- Suitable charts and tables.
- Clear handling of unsupported or incompatible column types.
- Explicit distinction between displayed previews and underlying full results.

## 6. Quality

### Source Dataset

- Quality evaluation uses the current Cleaned dataset by default.
- Users can explicitly switch to Original.
- Results identify the selected dataset and its version.
- Switching sources must not mutate either dataset.

### Automatic Quality Checks

Implement six automatic checks:

1. Missing values.
2. Exact duplicate rows.
3. Mixed data types.
4. Inconsistent text formatting, including whitespace and case.
5. Numeric outliers using the interquartile range (IQR) method.
6. Completely empty columns.

Checks run only when the user clicks **Run Quality Checks**; all six are selected by
default and can be deselected. Quality only reads the data: it never changes Original
or Cleaned, and it does not convert values.

Check details:

- **Missing Values:** actual missing cells are Issues. Text that often means "missing"
  (`N/A`, `NULL`, `unknown`, and the other markers Import reports) and blank text are
  Review findings; they keep their text and are not counted as missing.
- **Duplicate Rows:** rows identical in every column (missing values compare equal), as
  groups with the first occurrence and its repeats. Optionally, the user chooses key
  columns (suggested: likely identifiers); rows that repeat a key value are Review
  findings, and repeats fully explained by identical rows are not reported twice.
- **Mixed Types:** uses the Profiling type inference. Values that are not numbers in a
  Likely Numeric column, or not dates in a Likely Date column, are Issues. Valid dates
  in another format and dates with an ambiguous day/month order are Review findings, and
  so are columns without a dominant type. Identifiers and plain text columns are not
  type-checked; storing a column as text does not exempt it.
- **Inconsistent Text:** the same value written with different case or spacing, or with
  surrounding or repeated spaces, is an Issue, with the most frequent spelling as the
  suggested standard. Possible misspellings found by conservative, bounded fuzzy
  matching are Review findings; skipped comparisons are disclosed.
- **Outliers:** values outside `Q1 − 1.5 × IQR` and `Q3 + 1.5 × IQR` in suitable numeric
  columns (not identifiers, at least 20 values, IQR above 0) are Review findings.
- **Empty Columns:** columns without any value are Issues.

Each check ends as Passed, Findings Detected, Not Applicable (with the reason), or
Failed. A failed check never shows as Passed, is excluded from the score, and does not
stop the other checks. Skipped columns and limitations are listed with reasons.

### Reporting Requirements

- Display individual findings.
- Distinguish the number of findings from affected rows and cells.
- Explain the meaning of each issue.
- Summarize results with the Quality Score defined below; no other overall score is shown.
- Do not silently discard or hide problematic data.

### Results and Review

The Quality page shows three levels:

1. **Quality Overview:** Quality Score with its coverage, Checks Run, Issues Found
   (findings: issues and findings to review), and Affected Rows (distinct rows named by a
   finding), with the number of affected columns (distinct dataset columns named by any
   finding, each counted once; exact duplicate rows concern whole rows and add no
   column), plus how the score is calculated.
2. **Check Results:** each check's outcome, findings, issues and findings to review,
   affected rows and cells, score, and its checked and skipped columns.
3. **Issue Explorer:** every finding, with search and filters by check, severity, column,
   and review status applied to all findings before pagination (25 per page). A finding
   can be inspected: explanation, evidence (Affected Rows, Affected Cells, and Total
   Dataset Rows, with 1-based row numbers), suggested handling (text only), and the
   affected rows with every column.

Severity (Issue or Review) is separate from the user's review status (Open, Reviewed,
Ignored). Findings can be marked Reviewed, Ignored, or reopened one at a time, or as a
selection or all filtered findings after confirmation. A selection can span pages and
lasts until it is cleared, confirmed, or the results change (new run, other source,
dataset replacement, or Outdated); findings hidden by a filter change are deselected,
and a pending confirmation is cancelled when the filters or the selection change, so an
action never reaches a finding that is not listed. Review statuses never change the
data or the score. A status is kept for a later run only when the same finding is
identified by its content and the data behind it is unchanged; otherwise the finding
is Open again and marked as changed since review. Original and Cleaned have separate
results and statuses. Results of an older version are marked Outdated: they stay
visible, but cannot be reviewed and show no row details.

### Quality Score

The Quality Overview shows a transparent Quality Score from 0 to 100. It summarizes
detected irregularities; it does not certify that the data is correct for a purpose.

For each check that was selected, completed, applies to the dataset, and has something
to measure:

`check score = 100 × (1 − affected units / relevant units)`

The Quality Score is the arithmetic mean of these check scores. All checks weigh the
same, and finding severity does not weight the score.

| Check | Unit | Relevant units | Affected units |
|---|---|---|---|
| Missing Values | cell | cells in columns that are not completely empty | missing cells in those columns |
| Duplicate Rows | row | all rows | rows that repeat an earlier identical row (the first occurrence is kept) |
| Mixed Types | cell | non-missing cells in columns with an established inferred type (Likely Numeric, or Likely Date with one format), excluding suspected missing markers and blank text | cells that do not match that type or format, each counted once |
| Inconsistent Text | cell | non-missing text cells in the text columns checked, excluding suspected missing markers and blank text | cells with case or spacing variants, or surrounding or repeated spaces, each counted once |
| Outliers | value | finite numeric values in columns where the IQR method applies | values outside the IQR bounds |
| Empty Columns | column | all columns | columns with no non-missing values |

Rules:

- Checks that were not selected, failed, are Not Applicable, or have nothing to measure
  are excluded, and the score states its coverage (for example "Based on 5 of 6
  checks"). When no check can be scored, no score is shown.
- Completely empty columns count only in Empty Columns, not in Missing Values or any
  other check.
- Suspected missing markers (such as `N/A`, `NULL`, `unknown`) and blank text are Review
  findings of Missing Values; they lower no score and are excluded from Mixed Types and
  Inconsistent Text.
- Fuzzy spelling suggestions and optional key duplicates are reported but not scored.
- Outliers are scored as statistical irregularity, although their findings are Review
  findings: an outlier is not necessarily an error.
- Marking findings Reviewed or Ignored never changes the score.
- Scores are calculated exactly and shown with one decimal, rounded half up. When a
  score below 100 is shown as 100.0 because of rounding, this is stated.

Interpretation limits: checks weigh the same although they count different units, and
scores are comparable only between runs that score the same checks.

### Custom Quality Rules

Support user-defined rules:

- Required.
- Unique.
- Range.
- Allowed Values.
- Date.
- Text.

The rule builder must use compatible inputs based on the selected column and rule type.

Users must be able to create, save, edit, delete, and execute rules.

Rule results must distinguish:

- Checked.
- Passed.
- Failed.
- Not Evaluated.

Each rule checks one column, named exactly; a rule is never applied to another column.

| Rule | Settings | A value fails when |
|---|---|---|
| Required | none | it is missing. Blank text and markers such as `N/A` are values (the automatic checks report them). |
| Unique | none | another row holds the same value. Every occurrence fails, including the first. Text compares exactly. |
| Range | minimum, maximum, or both; inclusive | it is not a number, or lies outside the bounds. |
| Allowed Values | a list of values; for text columns, optionally ignore case and surrounding spaces | it is not in the list. Comparison is type-aware: the text `1` never matches the number 1. Entries are read according to the column's type, so codes such as `007` stay text. |
| Date | a date format, or detection from the column (used only when unambiguous); optional earliest and latest dates, inclusive by calendar day | it is not a valid date in that format (a date in another supported format is reported as such), or lies outside the dates. |
| Text | at least one of: minimum and maximum length, contains, starts with, ends with (literal text, optionally ignoring case; no patterns) | it is not text, or does not meet every condition. Lengths count every character. |

Compatibility follows what values mean, as Profiling infers it: Range needs a number column or a text column that is Likely Numeric; Date needs a date column or a text or mixed column; Text needs a text or mixed column; Required, Unique, and Allowed Values accept any column. A column without any value is compatible with every rule. The rule builder offers only compatible columns and shows only the settings of the selected rule type; it warns before saving when a rule would be Invalid on the selected dataset.

Managing and running rules:

- Rules have unique names (case and surrounding spaces ignored); a rule without a name is called by its type and column, for example "Unique · order_id". Two rules of the same type on the same column are allowed when their names differ.
- Editing a rule increases its revision. **Edit** opens the selected rule's settings inside its own panel (with Save changes and Cancel, in place of its other actions), prefilled with every setting of the saved rule; saving uses the same validation as creating a rule and updates the same rule (same identity, next revision; an unchanged save keeps the revision). Cancel, or choosing another rule, closes the editor and discards what was typed; reopening it always starts from the saved rule. Only one builder (a new rule or one edit) is open at a time. Rules can be enabled or disabled; deleting a rule needs confirmation and removes its results on both datasets.
- Creating, editing, or enabling a rule never runs it. Rules run only on request: one rule, or all enabled rules. A disabled rule can be run on its own as an explicit one-off run; it stays disabled.
- Rules run on the dataset selected on the Quality page. Results are kept separately for Original and Cleaned (the latest result of each rule), with the run time, the dataset version, and the rule revision.

Results:

- Checked values were tested: Checked = Passed + Failed. Not Evaluated values were not tested: missing values (for every rule except Required), or every value when the rule could not be evaluated.
- A rule's result is Passed (values were checked and none failed), Failed (at least one checked value failed), or Not Evaluated, with the reason: the rule is Invalid, the evaluation failed unexpectedly, or there was nothing to check. A rule with nothing to check is never Passed.
- Failed values are counted by reason, and failing rows can be inspected with every column, 25 per page.
- Custom rules never change the Quality Score, automatic findings, or review statuses.

Known limitations:

- Range rules apply only to number columns and to text columns in which at least 90% of the values are numbers (with at least five values), as Profiling defines Likely Numeric. Other columns need correcting first; the Invalid reason states the share of numbers found.
- Only the date formats Profiling recognizes are supported (no two-digit years or month names). The rule builder's date pickers cover 1900–2200.
- In a mixed column, Allowed Values entries are compared as text, so cells holding numbers or dates never match; the rule builder explains this before saving.
- Only the latest result of each rule per dataset is kept.

### Rule Validity

- Saved custom rule definitions remain available after cleaning changes.
- Replacing the active dataset clears its custom rules and quality results, as part of the dependent session work cleared on replacement.
- A rule that references a missing, renamed, deleted, or incompatible column is marked Invalid, and its results are reported as Not Evaluated until the user corrects it.
- Rules must never be silently redirected to different columns.
- A Date rule without an explicit format is Invalid when the column's day/month order is ambiguous; the user chooses the format.
- Validity is judged on the dataset selected on the Quality page, so a rule can be valid on Original and Invalid on Cleaned. Every Invalid rule shows the reason.

### Result Freshness

- Quality evaluation results are tied to the source dataset and version used.
- Results from an older version must not be presented as current.
- Historical results may be preserved where appropriate, clearly marked Outdated.
- Re-running checks produces results for the current version of the selected dataset.
- A custom rule's result is also Outdated when the rule was edited after it ran. Outdated rule results keep their counts and say what changed; their failing rows are not shown.

## 7. Cleaning

### Supported Operations

- Missing-value handling.
- Duplicate-row removal.
- Text trimming.
- Text case normalization.
- Data-type conversion.
- Value replacement.
- Column renaming.
- Column deletion.
- Numeric rounding.
- Numeric scaling (multiply or divide by a factor).

A data-type conversion can be started from a Profiling recommendation, with the column and the conversion preselected.

### Missing-Value Options

Where compatible, support:

- Leave unchanged.
- Fill with a user-specified typed value.
- Mean.
- Median.
- Mode.
- Forward fill.
- Backward fill.
- Drop affected rows.

Rules (implemented in Phase 4, Milestone 2):

- Missing means a cell the dataset stores as missing (an empty CSV cell, for example). Text such as `N/A` or an empty string is a value and is never treated as missing by cleaning; Quality reports it as a suspected missing marker instead.
- One or more columns can be selected; each is handled independently. Columns without missing values stay unchanged, and an action that changes nothing is not added to the history.
- A fill never changes a column's type or alters the value it writes. A fixed value must suit the column (a number, a whole number within range for integer columns, True or False, text, a date and time with a time zone exactly when the column has one, a duration, or an existing category). A value that does not fit is refused with an explanation.
- Mean and median need numeric columns. For integer columns they must be whole numbers; a fractional mean or median is refused rather than rounded or converted, and the user can fill with a fixed value or the mode instead.
- Mode works for all column types. When several values are equally frequent, the one that appears first in the column is used.
- Forward fill copies the previous value down the rows, and backward fill copies the next value up, in the current row order. Missing values at the start (forward) or end (backward) stay missing and are reported.
- Drop affected rows removes every row that is missing a value in any selected column. Remaining rows keep their order and row labels.
- The mean, median, or mode of a column with missing values but no values at all cannot be computed and is refused.
- Each applied step records how many cells were filled, how many stay missing, and the value used per column.

### Duplicate Handling

Support removing exact duplicate rows while keeping the first occurrence.

A row is a duplicate when every value equals the value of an earlier row in the same column. Values are compared exactly, without converting them to text: in columns of mixed types, `1`, `1.0`, `True`, and `"1"` are different values. Missing values in the same column count as equal. Row labels are not compared. Remaining rows keep their order and row labels. There is no fuzzy or approximate matching.

### Text Cleaning and Value Replacement

Rules (implemented in Phase 4, Milestone 3):

- **Trim:** removes whitespace around text values. Optionally, repeated whitespace inside values is collapsed into one space, which addresses the repeated spaces that the Inconsistent Text check reports. A value of only spaces becomes empty text, never a missing value.
- **Case:** converts text to lower or upper case. Unicode rules apply, so `ß` becomes `SS`.
- **Replace a whole value:** replaces cells whose entire value equals the value to find, compared by type, so the text `1` never matches the number 1. Case and spaces count. Both values must suit the column's type. The replacement can be "missing", for example to turn the text `N/A` into a missing value before converting a column to numbers. That is refused for column types that cannot hold missing values.
- **Replace text within values:** replaces every occurrence of a literal text inside text values. The match is case-sensitive, and there are no wildcards or patterns.
- These actions change text only. In columns of mixed types, numbers, dates, and other values are left exactly as they are, never converted to text. Columns without text are refused, and so are categorical columns. Missing values stay missing.

### Data-Type Conversion

A column can be converted to Integer, Decimal, Boolean, Date/time, or Text. Conversion is all or nothing: if any value cannot be converted exactly, nothing changes, and the reason is shown with the number of affected values and examples with their row numbers. A value is never turned into a missing value, a zero, or a rounded number. Missing values stay missing.

- **Integer:** whole numbers within the 64-bit range, written as plain numbers (`1`, `+3`, `1.0`, `1e3`). Decimal values must have no fractional part.
- **Decimal:** numbers that a decimal column stores exactly, which means at most 15 significant digits for numbers written as text.
- **Boolean:** `True`, `TRUE`, `true`, `False`, `FALSE`, `false`, and the numbers 0 and 1.
- **Date/time:** text in the date formats Profiling recognizes, in one of three modes. **Detect automatically** reads each value in the one supported format it matches, so a column may mix formats (for example `2025-01-01` and `01/30/2025`). **Mixed formats** does the same with only the formats the user chooses (DD/MM/YYYY or MM/DD/YYYY, not both). **Specific format** requires every value to be in one chosen format (strict). A slash date valid in only one day/month order (`01/30/2025`) is read in that order; a slash date that reads as two different dates (`03/04/2025`) is never guessed, also when other values suggest an order: with Detect, the user chooses **Day first** or **Month first**, and slash dates valid only in the other order are then refused as invalid. Before previewing, the page shows how each column reads: the formats found with their counts, slash dates waiting for the order, ambiguous dates, invalid values (not a real calendar date, such as `2025-02-29`, separately from text in no supported format, with row numbers), missing values, and before and after examples; each value is counted once. Conversion stays all or nothing and produces a Date/time column; a value is never replaced by a missing value. An optional time zone states the zone that times without a zone are in. Times that do not exist or are ambiguous in that zone because of a daylight-saving change are refused. A column that already has a time zone is never moved to another one.
- **Text:** every value is written as text: numbers in their shortest exact form, Booleans as `True`/`False`, and dates as `YYYY-MM-DD`, or ISO 8601 with a time of day where any value has one.
- Number text is read as Profiling reads it (surrounding spaces are ignored). Values with a leading zero (`007`) are codes and are not converted. Thousands separators, currency signs, and percent signs are not numbers. Use value replacement to clean them first.
- A column that already has the target type is left unchanged. That is a no-op, and no step is added.

### Rounding and Scaling Numbers

Rules (approved and implemented in Phase 4, Milestone 4). Both actions change the stored values, not only how they are shown. They apply to integer and decimal columns only, not to True/False values. Missing values stay missing, and a column keeps its type.

- **Rounding:** rounds to a number of decimal places from -18 to 15. Zero gives whole numbers, and -2 gives hundreds. Ties go half away from zero: 2.5 becomes 3, -2.5 becomes -3, and 0.125 becomes 0.13 to two places. Rounding uses the number as it is written: 2.675 to two places is 2.68. Integer columns are already whole, so rounding them to zero or more places changes nothing. The preview states how many values change, with examples, and warns that the removed digits are lost unless an earlier step is restored.
- **Scaling:** multiplies or divides by a number other than zero. Factors that are not finite numbers are refused. Zero is refused for multiplication too, because it would erase every value. The calculation is exact.
  - **Integer columns:** every result must be a whole number within the column's range, otherwise the action is refused. A fraction is never cut off and never turns the column into decimals.
  - **Decimal columns:** results are stored as the nearest value the column can hold: about 15 to 16 significant digits for 64-bit decimals, about 6 to 7 for 32-bit decimals. The warning states the precision of the column's own type. When a result cannot be stored exactly, for example dividing by 3, the preview warns and shows how many values are affected, with examples of the exact and stored values. The step records the same warning.
- **Refused:** a result that is too large for the column, or so close to zero that it would lose its precision or become 0. Infinite values cannot be scaled.
- A result of zero is stored as 0, never as -0.
- Clipping, automatic outlier handling, and other numeric transformations are not available.

### Renaming and Deleting Columns

Rules (implemented in Phase 4, Milestone 4):

- Several columns can be renamed in one step, and two columns can swap names. A new name must be non-empty text without spaces at its start or end. Names are compared exactly, so case and spaces count. A new name cannot be used twice, and it cannot repeat the name of a column that remains. Renaming never creates duplicate column names.
- Deleting removes the selected columns. The other columns keep their order and values. A dataset keeps at least one column.
- A column is chosen by its name. When several columns share a name, the choice is ambiguous and is refused.
- Neither action changes a value or a row.
- Custom quality rules refer to columns by name. After a column is renamed or deleted, its rules are Invalid ("column not found") and are never redirected to another column. Reverting to an earlier step brings the column, and the rules' validity, back.

### Cleaning Workflow

Every cleaning operation follows:

**Configure → Validate → Preview → Confirm & Apply**

The preview must show relevant before-and-after information and quality impact.

Previewing an operation must never mutate the active dataset.

On the Cleaning page (implemented in Phase 4, Milestone 5):

- Actions are grouped as Missing values, Duplicates, Text, Values and types, Numbers, and Columns. Only the selected action's settings are shown, and column lists offer the columns that suit the action. The data is still checked when previewing.
- Typed values are read by the type of the selected columns: the number 1 in a numeric column, the text 1 in a text column, dates as YYYY-MM-DD (in the column's time zone, if it has one). Numbers are typed with digits, an optional sign, and a point; separators and symbols are refused.
- The preview names the action and states what it changes: rows removed, columns renamed, removed, or added, and values changed or made missing. It shows up to 25 affected rows before and after, every warning (rounding, values that cannot be stored exactly, with examples), and the settings used.
- In the before and after rows, the columns the action affects are shaded in a subtle blue and marked in their header (a renamed column under its old name before and its new name after; deleted columns before only), and cells whose value changes are shaded a little more strongly. Actions that only remove rows shade the removed rows instead of any column.
- Apply applies exactly the previewed action. When the settings of the previewed action change, the preview is recomputed at once with the new settings; when another action is chosen, the settings are incomplete, or the data changes, the preview is discarded and the user previews again. An action that would change nothing cannot be applied. After applying, the preview is gone, so an action is never applied twice.
- After applying, a read-only Last applied action panel appears where the preview was, with the success message directly below it. It shows the committed result, not the preview: the Cleaned version created; rows before and after, rows changed and removed, cells changed, and columns affected; a table of affected columns (values changed, type changed with the type before and now, renamed from its earlier name, removed, added; a rename is identified from the action that made it, never guessed from the data); and the changed rows as they are now in the Cleaned data beside the same rows before the action, 25 rows per page, with only the affected columns by default and changed cells shaded. Removed rows are shown from the version before. Rows are read from the committed data a page at a time, never the whole dataset. What was previewed stays available in a collapsed, labelled section. When rows cannot be matched one to one (repeated or new row labels), only the counts and the first rows of the current data are shown. The message shows once; the panel stays until a new preview is made or the Cleaned data changes in another way.
- After a confirmed Restore or Reset, a Current Cleaned data panel takes its place: what was done, the Cleaned version now current, and its first rows; it never shows the result of a step that was undone.
- The preview does not show an action's effect on quality counts; after applying, the Quality Impact section compares Original with the current Cleaned data.

### Applied Steps

Maintain an ordered cleaning history.

Users must be able to:

- Inspect applied steps.
- Revert to a selected step.
- Reset Cleaned to Original.

Revert and reset require confirmation.

On the Cleaning page, the Applied Steps section (Phase 4, Milestone 6A) lists the history, oldest first: the Original data as step 0, then each applied action as a numbered step titled with its action name and columns. A header states the current Cleaned version, the number of applied steps against the limit, and the estimated memory of the restore points. Each step opens to show its description, the Cleaned version it created and when it was applied (UTC), its columns, what it changed, its warnings, and the settings used. The current step is marked Current and open; earlier steps start closed. When the current step got a newer version on becoming current again, both versions are stated. A released step stays listed and is marked as no longer restorable.

Restore and Reset (Phase 4, Milestone 6B):

- Each earlier applied step whose restore point still exists offers Restore to this step. The current step, step 0 (Original), and released steps do not; Reset to Original returns to Original.
- Reset to Original, at the end of the section, is available while at least one step is applied.
- Nothing changes until the user confirms. The confirmation states what will happen, lists the number and names of every step that will be discarded, the Cleaned version that will result, and that Original is not changed, with Confirm and Cancel. Cancel changes nothing.
- Restore makes the data as it was right after the chosen step the Cleaned data, with a new version, and discards every later step; new actions continue from there. Reset makes the Cleaned data equal to Original and discards every applied step; the version changes only if the data changes.
- A confirmation applies only to the state it was asked for. If the history changes first (for example another action is applied or another dataset is imported), it is cancelled without changing anything and the user chooses again.
- Afterwards the section reports what was done, the pending preview and the last applied result are cleared, and the Dataset Explorer, version labels, and Applied Steps show the new state.

A failed operation must not partially modify managed data.

The history keeps the data of every step so it can be restored. It is bounded (by default 50 applied steps and about 256 MiB of earlier states, an estimate): when a limit is reached, applying is refused until the user restores an earlier step or resets to Original (the refusal says so). Releasing restore points exists in the state layer (`cleaning_manager.release_restore_points`) but is not offered on the Cleaning page. A released step stays listed but can no longer be restored. Nothing is discarded automatically.

### Quality Impact

The Cleaning page ends with a Quality Impact section (Phase 4, Milestone 6C; quality dimensions, Phases 1 to 3) comparing Original with the current Cleaned data, counted from the data itself. It gives no quality score. A selector chooses the dimension; its summary cards, chart, table, and explanations change together. Original is shown in palette slot 1 and Cleaned in slot 2, with a legend; hovering a bar shows its exact value.

- Overview (the default): four counts, each with Original, Cleaned, and the difference (Cleaned minus Original): missing cells, duplicate rows, rows, and columns. They follow Profiling's rules: a missing cell is an actual missing value (placeholder text such as N/A is not counted), and a duplicate row repeats an earlier identical row. When all four are equal, the section says so.
- Missing values: missing cells (with their share of all cells), columns with missing cells, and the number of columns whose missing cells changed. A chart of up to 25 columns shows either the changed columns (the default) or all columns with missing cells, most first; Focus on columns limits it to chosen columns, and its scale fits them, so a column with many missing cells does not hide smaller differences. The hover gives the exact count and its share of that dataset's rows. When no column changed, the section says so and offers all columns. A table lists every column with both counts and shares of rows.
- Duplicates: repeated rows (those removing duplicates would delete), duplicate groups (sets of two or more identical rows), and rows in duplicate groups (first occurrences included), with a chart and a table. Whole rows are compared, every column equal and missing equal to missing; there is no per-column duplicate measure.
- Validity: the enabled custom rules of the Quality page, each evaluated with the same rule engine and definition on Original and on Cleaned: rows failed of rows checked. Cards count the rules compared (evaluated on both), those with fewer and with more violations, and those not comparable; a chart (up to 25 rules, most failing rows first; the hover gives failed and checked rows) and a table of every rule follow. A rule that cannot be evaluated on a dataset (its column was removed or renamed, its type no longer fits, its settings are invalid, or there are no values to check) shows "Not evaluated" with the reason, has no bar and no count there, and is never shown as having zero violations; only rules evaluated on both are compared. Violations are counted per rule and never added up across rules, since one row can fail several. Disabled rules are not included, and the section says how many there are.
- Consistency: two of the Quality page's automatic checks, unchanged and from their issues only: formatting inconsistencies (Inconsistent Text: the same value written with different case or spacing, or with extra spaces) and type mismatches (Mixed Types: values that are not numbers or dates in a column that otherwise holds them). Each affected cell counts once per column, even when several findings name it. A metric is compared for a column only when the same check measured that column in both datasets; the cards' totals cover only those columns and say how many, so a removed, renamed, converted, or differently classified column cannot make a total drop. Every other column keeps the check's reason (for example "Stored as Decimal: every value already has this type" or "No dominant type"), is shown as not measured and never as zero, and is counted as not comparable. A measure selector chooses the chart (up to 25 columns, most affected cells first); a table lists every column and measure, with the extra-spaces-only cells and the reasons. Review findings (possible spelling variants, dates in another format, ambiguous dates, columns without a dominant type) are not counted, so for date columns the total can be lower than the Quality page's scored count. Not detected: synonyms and abbreviations, wrong but well-formatted values, and consistency between columns. The checks run only when Consistency is opened, once per version; on large datasets this can take several seconds.
- Structure: rows, columns, columns removed, columns added, and columns whose stored type changed, with a chart of columns by status and a table of every column's Original and Cleaned type and status. A changed type is one change, never removed plus added.
- Differences use a neutral colour and are explained in words. Fewer missing cells or duplicates are not presented as proof of better data: when rows or columns were removed, the explanation says part of the drop may come from them. Increases are explained too (for example placeholder text replaced with real missing values, or rows that became identical). Changes of rows, columns, or types are changes of structure, not a quality measure.
- Columns are matched by exact name only. A column that exists in only one dataset is labelled as such, has no bar and no count ("–") on the other side, and is never shown as having zero missing cells; a renamed column appears as not in Cleaned and only in Cleaned.
- The comparison follows every Apply, Restore, and Reset. The chosen dimension and filters start afresh for another dataset.

### Data Protection

- Original data must remain unchanged.
- Cleaning affects the managed Cleaned dataset only.
- Applied operations must be reproducible.
- Source version changes must be tracked.

## 8. Analysis

The Analysis page provides five work areas, organized using collapsible sections.

### 8.1 Filters & Sorting

- Select a compatible analysis source.
- Create multiple typed filter conditions.
- Combine conditions using global AND or OR logic.
- Apply multi-column sorting.
- Execute filters explicitly.
- Preview results.
- Save named result tables.
- Quick-export the current compatible result table to CSV or XLSX (see section 9).

#### Filters & Sorting as implemented (Phase 5, Milestone 5.2)

Operators by stored column type (approved; types come from how values are stored, not from a likely type, so text holding numbers or dates is filtered as text until Cleaning's Convert type changes it):

| Stored type | Operators |
|---|---|
| Integer, Decimal | equals, does not equal, is less than, is at most, is greater than, is at least, is between (inclusive), is one of, is not one of |
| Text | equals, does not equal, contains, does not contain, starts with, ends with, is one of, is not one of, is blank, is not blank; optional Ignore case |
| Boolean | is true, is false |
| Date/time | is on, is before, is after, is on or before, is on or after, is between (inclusive) |
| Mixed, Other | the text operators, on text cells only |
| Empty | only the two below |
| Every type | is missing, is not missing |

- Missing cells are selected only by "is missing" / "is not missing"; every other condition, positive or negative, leaves them out (so "does not equal 5" excludes missing cells). Empty text is text, not missing; "is blank" matches empty or spaces-only text.
- Text matching is exact (case and spaces kept) unless Ignore case is chosen, and literal, never a pattern. In Mixed and Other columns, text conditions look at text cells only, so numbers and other values never match them, not even "does not contain"; the builder says so.
- Values are typed: numbers as digits with an optional sign and point, kept exactly as typed (whole-number and exact-decimal columns are compared exactly; floating-point columns with the nearest value they could store, so "equals 0.1" matches a stored 0.1); text exactly as typed; dates as YYYY-MM-DD (a whole calendar day) or YYYY-MM-DD HH:MM (an exact moment), with an offset only for a column with a time zone. Unreadable values, values of the wrong type, and reversed ranges are refused with the reason.
- Dates use the column's time zone (for a column of date/time values, the zone they share; a column mixing time zones, or values with and without one, is refused for date conditions, never converted). A date means the whole day: "is on D" from the start of D up to the start of the next day; "is before D" before the start of D; "is after D" from the start of the next day; "is on or before D" up to the end of D; "is on or after D" from the start of D; "is between A and B" from the start of A to the end of B (a moment as a bound means exactly that moment, included). A day whose midnight does not exist starts at its first moment, and an ambiguous midnight is the earlier one. An explicit local time that does not exist or is ambiguous in the column's time zone is refused (enter it with its offset), as is an offset for a column without a time zone.
- One global AND or OR combines the conditions. No conditions keeps every row in source order; sorting alone works too.
- Sorting: columns in priority order, each ascending or descending; missing values always last; text ignoring case, then case-sensitive (upper case first); in a column holding different kinds of values, numbers, then text, booleans, dates, and durations; equal keys keep the source order. Values that cannot be ordered (dates with and without a time zone together, other objects) are refused with an explanation.
- Draft and applied: the settings are a draft until Run filters is clicked; editing never changes or recomputes the result. The result shows when the draft differs from its applied settings, or is incomplete. A failed run keeps the previous result and its settings; an unexpected failure of Run or Save is logged and shown as a plain message, never as internal details. Reset to applied settings restores the settings the result used; Clear all settings empties the draft only; Remove applied filters (after a confirmation) removes the result, makes results computed from it Outdated, and leaves saved tables unchanged. Settings that no longer fit the selected source (a missing column, an operator that does not apply) stay as they are and are flagged.
- Downstream work areas read either the selected source or its applied filters (no saving needed). Applied filters are used only when they were run on the selected source and are current: filters of another source, Outdated filters, or no filters are refused with what to do, never replaced silently. Filters always run on a source, never on a result, so nothing is filtered twice by accident.
- The result shows its input rows, result rows, and excluded rows with their share (no share when there were no input rows), the applied settings, provenance and freshness, and every row through paged browsing. An empty result keeps its columns and can be saved and exported.
- Saving: a name of 1 to 100 characters after trimming, unique ignoring case, never overwriting; the saved table keeps its history, appears as an analysis source at once (the selected source, the settings, and the result stay; nothing runs, and the selection does not switch to it), and counts toward the analysis memory budget. An Outdated result can be saved after a warning and stays Outdated.
- Quick export of the whole result (every row and column, without row labels), prepared on request from the exact result shown:
  - CSV: UTF-8 with a byte-order mark, CRLF line ends, empty cells for missing values, full-precision numbers, True/False, ISO 8601 dates. Text cells and column names a spreadsheet could run as formulas (starting with =, +, -, @, possibly after spaces, or with a tab or line break) get a leading apostrophe; how many is stated. Text is found by its values in every column that can hold it (text, category, mixed, and other columns), whatever the storage type. Numbers, true/false values, and dates are never changed. CSV keeps no types, so importing it again may read some columns differently (for example a 16-digit decimal stays text).
  - XLSX: text, including column names, is literal (never a formula, leading zeros kept). Tables over Excel's limits are refused, never truncated: 1,048,576 rows including the header, 16,384 columns, 32,767 characters per cell, or control characters XLSX cannot store. Whole numbers of more than 15 digits, and exact decimals of more than 15 significant digits or outside Excel's number range, are written as text so no digit is lost; other exact decimals are numbers; floating-point decimals keep Excel's 15 significant digits; category text gets the same checks as other text; dates with a time zone are ISO 8601 text with their offset; infinite numbers are text. Each such case is stated.

### 8.2 Group By & Aggregations

- Select one or more grouping dimensions.
- Select one or more measures.
- Apply compatible aggregations.

Supported aggregations:

- Row count.
- Non-null count.
- Distinct count.
- Sum.
- Average.
- Minimum.
- Maximum.
- Median.
- Standard deviation.

Display and save resulting tables.

#### Group By & Aggregations as implemented (Phase 5, Milestone 5.3)

Functions by stored column type (types come from how values are stored, as for filters, so text holding numbers is never summed until Cleaning's Convert type changes it):

| Function | Columns |
|---|---|
| Row count | none: every row of the group, missing cells included |
| Non-null count, Distinct count | every column |
| Sum, Average, Median, Standard deviation | Integer, Decimal |
| Minimum, Maximum | Integer, Decimal, Date/time |

- Input: the selected source or its applied filters, chosen explicitly and stored with the settings (switching is a settings change). Applied filters are used only when they were run on the selected source and are current; otherwise the reason is shown and Run is disabled, never replaced by another input. The result depends on that exact filter run, so re-running or removing the filters makes it Outdated.
- Groups: one or more grouping columns, in order. Missing grouping values form their own group, never dropped (every missing marker is the same missing value). Groups are listed by their grouping values like an ascending sort (missing last; text ignoring case, then case-sensitive); values that cannot be ordered keep their first-appearance order, and the result says so. In a column holding different kinds of values, true/false never shares a group with 1/0, while equal numbers (1 and 1.0) do.
- Measures: one or more, each a function, its column, and an output name (by default "Sum of amount", "Row count"); a function can be used several times on one column under different names. Output names are 1 to 100 characters, unique ignoring case, and cannot repeat a grouping column's name.
- Missing values: every function except Row count skips missing cells. Row count, Non-null count (cells with a value), and Distinct count (different non-missing values; case and spaces count; equal numbers are one value; true/false never equal 1/0) are distinct measures. A group with no value has a missing Sum, Average, Median, Minimum, Maximum, and Standard deviation, never 0.
- Standard deviation is the sample standard deviation (divisor n − 1, as Excel's STDEV.S); it is missing for fewer than two values, and 0 for equal values. The page states this.
- Precision: whole-number sums are exact and never overflow (beyond 64 bits every digit is kept); exact decimals (Decimal values) stay exact for Sum, Minimum, Maximum, and Median, and Average and Standard deviation use 28 significant digits; floating-point columns use floating point (sums correctly rounded). Averages, medians, and standard deviations of whole numbers are decimals. Minimum and Maximum of dates keep the column's time zone (dates without a time become date-times at midnight); a date column mixing time zones is refused with the reason.
- A column with no value at all (an empty input, or only missing cells) keeps its stored number or date type, so an empty input can be grouped like a full one; the result has no groups and keeps its columns.
- Draft and applied settings, Run, Reset to applied settings, Clear all settings, failure handling, the result display (input rows and groups, applied settings, provenance and freshness, paged rows), saving, and quick export work as for Filters & Sorting.

### 8.3 Calculated Columns

Provide a guided builder for:

- Numeric calculations.
- Text transformations.
- Date calculations.

Requirements:

- User-defined unique column names.
- Input validation.
- Result preview.
- An Enriched analysis workspace.
- Dependency warnings when deleting calculated columns.

Calculated columns must not modify Original or Cleaned.

The Enriched workspace retains its source version and dependency information. When an upstream source changes, dependent enriched results become Outdated and must be explicitly regenerated or recreated by the user.

#### Calculated Columns as implemented (Phase 5, Milestone 5.4)

- Workspace: one Enriched workspace per dataset, created explicitly on Original, Cleaned, or a saved table that was not computed from it (the selected source by default when eligible). It is offered as a source at once; creating it, or adding columns, never switches the selected source. It records its base's lineage and a revision that rises with every change (add, edit, remove, regenerate), so every result and saved table read from an earlier revision becomes Outdated (approved revision-based freshness; no per-column tracking). Discarding it is confirmed and names the current results and saved tables that become Outdated; saved tables keep their data.
- Outdated workspace: while its base has changed, calculations cannot be added or edited (Add, Save changes, and Edit are disabled, and the state layer refuses). Regenerate reapplies every definition to the base's current data, checking each against the columns before it, and keeps the previous workspace with the reason if anything fails (for example a column whose type changed in Cleaning). Removing columns stays possible.
- Builder (guided only; nothing the user types is executed): category (Number, Text, Date), operation, operands (a column of a fitting stored type, or a typed value where the operation allows one), options, and the new column's name (a suggested default from the description). Operations: Number: add, subtract, multiply, divide, percentage of, power, remainder (modulo), negate, absolute value, round. Text: combine (2 to 20 parts with a separator), upper, lower, and title case, trim spaces, length, first and last characters, replace text. Date: date part (year, quarter, month, day, ISO week, weekday 1 = Monday to 7 = Sunday, hour), add and subtract days, weeks, months, or years (the amount a whole-number column or value), difference between dates (days or weeks), start of day, month, or year. Every calculation reads at least one column. Conditional (if/else) calculations are deferred. A column chosen for another operation is reset to a fitting one when the operation changes.
- Preview is explicit, computes on every row, shows the first 25 rows (the columns read and the new one) with counts of missing results and of what made them missing, and changes nothing. It is shown only while the settings and the workspace revision are those it was computed for. Add column and Save changes compute again on every row.
- Names: 1 to 100 characters, no spaces around, unique ignoring case among all columns of the Enriched data. Operands name existing columns exactly; a base column whose name appears more than once cannot be used.
- Dependencies are derived from the operands (never supplied), and a column can use only base columns and calculated columns before it, so cycles cannot occur. Editing recomputes the column and every column after it; a rename is followed by the columns that use it; an edit that would break a column using it is refused as a whole, naming it. Removing a column that others use (directly or through others) asks for confirmation naming them, and removes them with it.
- Missing values and failures: a missing operand gives a missing result (Combine can treat missing parts as empty text; a row with every column part missing stays missing). Blank text is a value. Division and remainder by zero, 0 to a negative power, a fractional power of a negative number, non-finite results, and whole-number powers beyond 10^300 give missing values, never infinity; each is counted and explained.
- Number precision: whole numbers stay whole and exact for add, subtract, multiply, power with a non-negative exponent, remainder, negate, and absolute value (beyond 64 bits every digit is kept). Exact decimals (Decimal values, and decimal values typed as 1.2) stay exact for add, subtract, multiply, remainder, negate, absolute value, and round; divide, percentage, and power use 28 significant digits. Floating-point columns use floating point; dividing whole numbers, their percentage, and a negative power give floating-point decimals. Remainder takes the divisor's sign (as Excel's MOD). Round is half up on the decimal value as written (2.675 to two places is 2.68; -2.5 is -3), 0 to 15 places.
- Text: case changes use Unicode rules (title case: the first letter of each word upper case); trim removes spaces, tabs, and line breaks at both ends; length counts characters; replace is literal and case-sensitive. Combine takes Text, Integer, Decimal, and Date/time columns and writes them as Cleaning's Convert type writes text (whole floats without ".0", exact decimals as stored, dates as YYYY-MM-DD when a column has no times, else ISO date and time with the zone's offset).
- Dates are computed in the column's own time zone, which results keep; a column mixing zones is refused. Adding months keeps the day when it exists, else the month's last day (31 January 2024 + 1 month = 29 February 2024). A result whose local time does not exist (daylight-saving gap) moves forward past the gap (02:30 becomes 03:00); one that occurs twice uses the earlier moment; both are counted and stated. Differences are To minus From in calendar days of the zone (negative when To is earlier); weeks are complete weeks rounded toward zero (10 days is 1 week, -10 days is -1 week); two columns must share the zone. Supported dates are years 1 to 9999 (1678 to 2261 for nanosecond columns); results outside are missing and counted. Dates without a time are treated as midnight, so date results are date-times.
- Output types: Int64 whole numbers (exact objects beyond 64 bits), float64, Decimal objects, text, and date/time with the zone. A calculated column with no value keeps a number, text, or date type for Group By (an exact-decimal column with no value is stored as a float column).
- Data, saving, and export: the Enriched data is paged with the Dataset Explorer, can be saved as a named table that records the exact workspace and revision (Outdated after any later change; never usable as the workspace's base), and exported as CSV or XLSX, bound to that revision.

### 8.4 Trend Analysis

Support time-based analysis by:

- Day.
- Week.
- Month.
- Quarter.
- Year.

Capabilities:

- Historical aggregations.
- Period-over-period percentage change.
- Moving averages.
- Transparent handling of missing periods.
- Transparent handling of partial periods.

Forecasting is not part of the MVP.

#### Trend Analysis as implemented (Phase 5, Milestone 5.5)

- Settings: the input (the selected source, Original, Cleaned, the Enriched workspace, or a saved table, or its current applied filters, as for Group By; never a fallback), a Date/time column (by stored type; text dates must be converted on the Cleaning page first). The Date column selector is always shown: with no Date/time column in the input it is disabled and says how to get one (convert a column on the Cleaning page; date calculations also start from a Date/time column), and Run stays disabled; with exactly one it is chosen automatically; with several the user chooses. A choice is kept while it is valid; after the input changes, a choice that is no longer a date stays visible, flagged, and blocks Run until another column is chosen (it is never replaced silently), a period, one or more measures (the Group By functions, with the same column types, missing-value rules, and precision), an optional period-over-period change, and an optional moving average of 2 to 366 periods. Draft and applied settings, Run, Reset to applied settings, Clear all settings, failure handling (the previous result is kept), paged results, saving as a named table, and quick CSV and XLSX export work as for Group By.
- Calendar: periods follow the date column's own time zone (a column mixing zones is refused; dates without a time are midnight). Day: a calendar date ("2024-03-05"). Week: an ISO week, Monday to Sunday, labelled with its ISO year and number ("2025-W01", which starts on 30 December 2024). Month: "2024-03". Quarter: January to March is Q1 ("2024-Q1"). Year: "2024". Period start is local midnight of the period's first day in the zone, kept with the zone (the first moment after midnight where midnight does not exist).
- Result: one row per period from the first dated row's period to the last's, in order, with Period, Period start, and Status, then the measures, then for each measure that is a number the change, the percentage change, and the moving average. At most 100,000 periods; longer spans are refused with a suggestion to choose a longer period.
- Missing periods: a period no dated row falls in is listed with status No data; its counts are 0 and its other measures missing, never 0. Rows without a date are in no period; they are counted and reported. An input with no dated row gives no periods; the empty result keeps its columns.
- Partial periods: the first and last periods are Partial when the data begins after the first's first day or ends before the last's last day (calendar days in the zone), so they may not hold the whole period; days are never partial. Their values, and changes and averages that include them, are kept, marked in Status, and named in a warning.
- Change: this period's value minus the previous period's. Percentage change: that change divided by the absolute value of the previous period's value, times 100 (a rise is positive whatever the sign of the base); missing when the previous value is 0 (counted and reported) or either value is missing; the first period has none. Changes of whole numbers and exact decimals are exact; percentages of exact decimals use 28 significant digits; others are floating point.
- Moving average of N periods: the mean of this period's value and the N − 1 before it (trailing, periods with no data included as periods). Missing until N periods exist and whenever a value in the window is missing (a No data period's count is 0, a value; its sum is missing). Exact decimals use 28 significant digits; others are floating point.
- Minimum and Maximum of dates are measures without changes or averages. Output names are unique ignoring case among the fixed, measure, and derived columns.
- Forecasting is not provided.

### 8.5 Visualizations

Support six Plotly chart types:

1. Bar.
2. Line.
3. Scatter.
4. Histogram.
5. Box.
6. Donut.

Users can configure compatible:

- Data source.
- Category and axis fields.
- Measures and aggregations.
- Chart-specific options.

Charts must be generated through an explicit action.

Support multiple saved charts, PNG export, and access to underlying chart data.

High-cardinality categories must be handled transparently through appropriate Top N, pagination, or Other-category behavior.

Do not silently omit categories.

#### Numbers at the limits (Phase 5, Milestone 5.8)

- Exact decimals are summed with every digit kept (no 28-digit rounding), and their median is exact; Average and Standard deviation of exact decimals use 28 significant digits, as before.
- Whole numbers beyond the floating-point range (about 1.8 × 10^308): Group By's Average, Median, and Standard deviation of such a column are decimals with 28 significant digits (for every group of that column, so its type stays one); Sum, Minimum, and Maximum stay exact. Trend Analysis keeps their changes exact, divides them exactly before rounding a percentage once, and averages them as decimals. Calculated Columns divide them exactly before rounding once; a quotient too large for floating point is missing and counted. Charts keep them exactly in the chart data; values that cannot be drawn (too large for floating point) are left out of histograms, box charts, scatter charts, and number axes and counted with the reason, and donut shares are divided exactly.
- Floating-point values never overflow on the way to a result that floating point can hold: Group By's Sum, Average, Median, and Standard deviation of a group whose fast result overflowed are computed again exactly and rounded once (the average of 1e308 and 1e308 is 1e308; the sum 1e308 + 1e308 − 1e308 is 1e308 in any order). Policy: a result beyond the floating-point range (the sum 1e308 + 1e308), or of a group holding an infinite value, is missing, never infinite; Minimum and Maximum return values as stored.
- Whole numbers above 2^53 (which floating point cannot all hold exactly) get Average, Median, and Standard deviation computed exactly and rounded once, in Group By and in moving averages (the deviation of 2^62 + 1 and 2^62 + 3 is √2, not 0).
- Trend Analysis computes each change and each percentage change independently, exactly, and rounds it once: 1e307 to 2e307 is +100% and 1e308 to −1e308 is −200%, although the change −2e308 itself is beyond floating point and missing. A moving average that would overflow is computed exactly.
- Donut shares are each value divided by the exact total, rounded once: finite and correct for any finite values, even when the total exceeds floating point.
- Bar and Line values that cannot be drawn (beyond floating point) are counted in a warning under the figure; the chart data holds them exactly.

#### Visualizations as implemented (Phase 5, Milestone 5.6)

- Chart data: every chart is computed into one bounded table on the server (its chart data), which the figure is drawn from, which users see and export (CSV/XLSX) as the chart's underlying data, and which a saved chart keeps with its exact settings and counts, so a historical figure is drawn again from it, never from current data. Each row says whether a category, series, or group is a real value, the missing-value group, or Other ("Category kind", "Series kind", "Group kind"), so a real value written "Other" or "(missing)" is never taken for a synthetic group; a synthetic label equal to a real one gets " [group]" appended, and repeated real labels are numbered.
- Source: the chart's own choice of the selected source, its current applied filters, the latest Group By or Trend Analysis result, or a saved table (Original, Cleaned, and the Enriched workspace through the selected source). An unavailable choice is explained and Generate is disabled; nothing falls back. The chart depends on exactly that input, so a new Group By or Trend Analysis run, new filters, or a Cleaned change makes it Outdated. Choosing a work-area result or a saved table is not flagged as "another input".
- Columns by stored type: Bar and Donut categories and Bar series take any column; Line X takes Date/time (Trend Analysis periods: every period listed, No data and Partial marked, in the column's zone) or Integer/Decimal (ascending, each repeated x aggregated by the measure; missing and non-finite x left out and counted; at most 20,000 points per chart); Scatter X takes numbers or dates and Y numbers; Histogram and Box values take numbers; Box groups take any column. Measures are Group By measures with the same rules; Minimum and Maximum of dates are not charted as values.
- Order and windows: Bar categories and Box groups are ordered largest first (by the measure; Box by median) or by category (as an ascending sort), always with stable ties, and shown in a window of 5 to 50 (default 20) moved with Previous and Next. Categories outside the window are either combined into one "Other (k categories)" recomputed from their rows (never a sum of averages, distinct counts, or quartiles) or left out; either way the chart says how many categories and rows. Previous and Next generate again only while the chart is current and its other settings are unchanged (the same data); otherwise they change the draft and say so.
- Series: at most 8 (Bar, Line) and 3 colours (Scatter), Other included; the series with the most rows are kept, shown in category order, in the palette's fixed order (slot 1 for one series), with a legend for two or more.
- Donut: Row count, Non-null count, or Sum of a column with no negative value; 7 slices and Other, so the shares cover the whole total. A total of 0 draws no slices and says so; categories with no value to add up are reported.
- Scatter: every eligible row (x and y present and finite), up to 10,000; beyond, a reproducible random sample (fixed seed) is shown, and the chart says the sample size, eligible rows, and rows left out; the chart data holds the sampled points with each one's row number.
- Histogram: finite values only (others counted); automatic bins (Sturges or Freedman–Diaconis, whichever gives more, at most 100), 5 to 100 equal bins, or a bin width (bins aligned to multiples of the width; more than 500 bins refused). Each bin includes its lower edge; the last also its upper edge. A column of one repeated value has one bin. Values are binned as floating point.
- Box: statistics per group from every finite value: count, minimum, quartiles by linear interpolation (pandas' default, Excel's QUARTILE.INC), median, maximum, mean, whiskers at the furthest values within 1.5 × IQR, and the count of outliers beyond them; at most 1,000 outliers are drawn (a reproducible sample of all groups), the total is reported, and the drawn outliers are kept in the chart data.
- Draft and applied settings, Generate chart, Reset to applied settings, Clear all settings, failure handling (the previous chart is kept), and the status notes work as for the other work areas. A title (a descriptive default) can be set.
- Saving: any number of named charts (names unique ignoring case among saved results), each a snapshot of its chart data with its settings, counts, and lineage; saved charts are listed with the saved results, drawn again from their snapshot with their freshness, and their chart data can be exported. Deleting and managing saved artifacts is part of Saved Analysis Artifacts.
- PNG: the figure's "Download plot as a PNG" button renders it in the browser (Plotly), on the chart's background, at twice the size, named after the title. No server-side export dependency is added in this milestone; server-side export (Kaleido) for the Export page was added in Milestone 6.2.

#### Plot modes as implemented (Version 1.0.0)

- Bar, Line, and Donut charts offer **Plot existing values** and **Calculate a measure**. The default is existing values for the latest Group By and Trend Analysis results and saved tables, and a measure for datasets (the selected source and its applied filters); the default is set again only when the chart's data changes, and a restored or chosen mode is kept. Saved charts and settings from before Version 1.0.0 have no plot mode and remain measure charts, drawn as before.
- Existing values: the Y column (Integer or Decimal) is copied from each row exactly (type, precision, and missing values unchanged); nothing is aggregated. Each category, or each x value, with its series when one is chosen, must be on one row: a repeated key (missing values form one key, as in Group By) is refused with the first repeated key, how many keys repeat, and what to do (calculate a measure, or use a source with one row per key). No Other category is computed and no series are combined: categories outside the window and series beyond eight are left out and counted under the chart; a donut of existing values with more than eight categories or with negative values is refused. A date line draws the dates themselves (no periods), in date order; rows without a date are left out and counted.
- The main settings are the chart type, its data, the plot mode, and the X and Y axes; series (or colour), orientation and bar mode, order and window, bins, the measure name, and the title are under **Advanced chart settings**.
- Automatic titles and value axes name the plotted values: the column's name for existing values, the measure's name otherwise. A default measure name for a column that already holds a measure quotes it (Sum of “Sum of unit_price”). Custom titles and measure names are kept as given.

## 9. Analysis Sources and Saved Artifacts

### Sources

Users may analyze:

- Original.
- Cleaned.
- Compatible saved analysis tables.
- Supported analysis workspace datasets.

Cleaned is the default analysis source.

### Saved Artifacts

Users can save:

- Named analysis tables.
- Named charts.

Saved artifacts must retain:

- A unique identity.
- A historical snapshot.
- Source information.
- Relevant source versions.
- Dependency metadata.

### Dependency Management

When an upstream source changes:

- Dependent saved artifacts become Outdated.
- Outdated artifacts remain viewable.
- Outdated artifacts remain exportable with warnings.
- Artifacts are not automatically recalculated.
- Downstream dependencies must be tracked transitively.
- Dependent enriched workspace results also become Outdated.
- Historical snapshots are never silently rebuilt or overwritten; users must explicitly regenerate or recreate affected results.

Deleting a source or calculated column must account for dependent artifacts.

The application must never present an outdated result as current without a warning.

#### Saved results management as implemented (Phase 5, Milestone 5.7)

- The Analysis page's Saved results section manages every saved table and chart: the analysis memory estimate against its budget (with the numbers of temporary results and saved results, and whether there is an Enriched workspace), then every saved result (name, type, work area, what it was computed from as recorded, size, freshness, and when it was saved), searchable by name ignoring case and filtered by type, freshness, and work area.
- One chosen result shows its metadata and ID, its freshness with every reason, what it was computed from (each dependency as recorded and what it is now: a dataset version, a saved table by its recorded name and its current name or "deleted", the Enriched workspace revision and its current one), the steps after that input, and everything that depends on it, directly or through other saved results and the Enriched workspace. Tables show their historical snapshot (paged) and charts are drawn again from their saved chart data and settings, never recalculated; both export as CSV or XLSX, and charts also as PNG from the figure in the browser.
- Rename: a new name, unique ignoring case among saved results (a result may change the case of its own name). The result keeps its ID, snapshot, settings, and lineage, so nothing that depends on it changes or becomes Outdated; dependents keep the name they recorded, and their details show the current one.
- Delete: asks first, naming every saved result, temporary result, and the Enriched workspace that depends on it (transitively), the analysis memory it frees (only memory nothing else shares), and whether it is the page's selected source. Only that result is deleted: its dependents keep their snapshots and are never deleted, recomputed, or relinked; their freshness says which saved table was deleted, through every level. A deleted table can no longer be chosen as a source: the page's source goes back to Cleaned, a chart that read it explains it and cannot be generated, and an Enriched workspace built on it is Outdated and cannot be regenerated. The memory estimate drops by exactly the memory freed.

### Analysis Decisions (approved for Phase 5)

- Filters: one global AND or OR applies to all conditions; there are no nested groups. Draft filter settings are separate from applied filters: only running them applies them.
- Inputs: a page-wide primary source (Cleaned by default; Original, the Enriched workspace, or a saved table). Filters apply to the primary source; Group By, Trend Analysis, and Visualizations read either the primary source or the applied-filters result directly, without saving a table first, and never both, so nothing is filtered twice by accident. Visualizations may also choose a compatible temporary result or saved table without changing the primary source.
- Calculated columns live in one Enriched workspace per dataset, built on Original, Cleaned, or a compatible saved table, and offered as a source like the others. It can never be built on data that itself depends on the Enriched workspace. Regeneration is explicit: it checks every definition and dependency first and reapplies the existing definitions to the current base; if it fails, the previous workspace is kept and the failure is explained.
- Temporary results: each work area keeps its latest executed result. Switching source never discards a result or misstates where it came from. Three facts are shown separately: the result is Outdated because its upstream data changed; it was computed from another input than the one selected; its settings changed without being run. Results are never recomputed or overwritten automatically, and every result names the input it was actually computed from, as recorded then (for example Cleaned · v1 after Cleaned moved on).
- Saved results: named table saving begins with Filters & Sorting and extends to each work area as its results become available; centralized artifact and chart management, dependency-aware deletion, and historical snapshot viewing complete with Saved Analysis Artifacts. Any saved tabular result, including aggregated and trend results, can be an analysis source; compatibility depends on the operation's requirements, the available columns, and their stored types.
- Memory: analysis has its own configurable memory budget, separate from the cleaning history's, with no limit on the number of artifacts. Keeping a result that would exceed it is refused with an explanation and changes nothing; saved artifacts are never evicted. The development default is 128 MiB; it is not a validated production limit.
- Dataset replacement clears all analysis state: results, saved tables and charts, and the Enriched workspace.

### Quick Export from Analysis

- The Analysis page allows quick CSV/XLSX export of the current compatible table result. It arrives with Filters & Sorting, when the first table results exist; the Export Center is not part of Phase 5.
- Temporary analysis results must be saved as named artifacts before they become available on the Export page.

## 10. Export Center

The Export page presents available session artifacts: managed datasets and saved artifacts.

### Supported Exports

- Original dataset: CSV/XLSX.
- Cleaned dataset: CSV/XLSX.
- Enriched analysis data, where available: CSV/XLSX.
- Filtered data, where available: CSV/XLSX — through quick export on the Analysis page, or on the Export page once saved as a named analysis table.
- Saved analysis tables: CSV/XLSX.
- Saved charts: PNG.
- Underlying chart data: CSV/XLSX.
- Quality report: PDF.

Exports must preserve the full selected artifact, not merely the visible preview.

### PDF Quality Report

The report must support seven individually selectable sections:

1. Executive Summary.
2. Dataset Profile.
3. Automatic Quality Findings.
4. Custom Validation Results.
5. Cleaning History.
6. Original vs Cleaned Comparison.
7. Notes & Limitations.

Only available and relevant content should be included.

The user must be informed when an export contains an Outdated artifact.

The MVP does not require export history.

### Tabular export as implemented (Phase 6, Milestone 6.1)

- The Export page lists every managed dataset and saved artifact that holds a table, with its type, what it is or was computed from, its size, its freshness, and when it was saved: Original and Cleaned (with their versions), the Enriched workspace (with its revision), saved tables (saved filtered data included), and the chart data of saved charts. Temporary analysis results are not listed; they are exported with Quick export on the Analysis page, or saved first. Items can be searched by name and filtered by type and freshness (since Milestone 6.4, the types are separate sections, and saved tables and charts are searched and filtered within their section); the chosen one shows its freshness with every reason and offers a CSV and an XLSX download.
- Files contain the whole dataset or saved result, every row and column, never a preview, with the existing CSV and XLSX rules (formula protection, exact numbers, Excel limits refused and never truncated, notes on what was written as text). XLSX is also refused above 2,000,000 cells (rows × columns; provisional, to be benchmarked in 6.6), because the workbook is built in memory; CSV has no such limit.
- Files are built when a download button is clicked (deferred downloads, on Streamlit's server thread), from the exact snapshot the page showed: the file always matches the version, revision, or saved result named with it, even if the data changes before the click, and the button then offers the new data on the next page run. Before the click, the page shows the notes the file will carry and, when an export would be refused, the reason, and that button is disabled; an export that would be refused is never offered and nothing falls back to another file. An unexpected failure while building is logged, and the browser reports that the file could not be generated. Clicking a download does not rerun the page.
- Outdated items are exported as they are, with a warning that names every reason, and their file names end with "(Outdated)" (on the Export page and in Quick export). Files contain data only: no provenance rows or sheets.
- Quick export on the Analysis page (every work area, the Enriched data, and saved results) works the same way: no "Prepare" step; download buttons with their notes, refusals, and Outdated names.

### Chart export as implemented (Phase 6, Milestone 6.2)

- On the Export page, every saved chart offers its PNG image next to its chart data (CSV/XLSX). The image is drawn on the server with Kaleido from the chart's saved chart data and settings, exactly as saved, never recalculated: 1,200 × 700 at twice the resolution (2,400 × 1,400 pixels), in the app's chart styling with room around the title, axes, and legend. Its file name is the chart's name, ending with "(Outdated)" when the chart is Outdated.
- Where the image cannot be made (no Kaleido, no Chrome or Chromium browser on the server, unreadable saved settings, or a chart with nothing to draw), the PNG button is not offered and the reason is shown, with the chart's own PNG button on the Analysis page as the alternative; the chart data stays downloadable. An unexpected failure while drawing is logged, and the browser reports that the file could not be generated.
- Images are drawn when the button is clicked (a few seconds: each image starts a headless browser), one at a time; repeated or concurrent requests wait for each other. Nothing is kept between images.
- The browser-side PNG button on every chart (Analysis page) is unchanged.

### PDF quality report as implemented (Phase 6, Milestone 6.3)

- On the Export page, the Quality report offers the seven sections, all chosen by default and always printed in their fixed order; with no section chosen the report is not offered and the page says why. Before the download, the page says what the report will label (no quality run on Cleaned, Outdated runs, names printed in right-to-left display order or with markers). The file is named after the dataset and the Cleaned version, for example `orders_quality_report_v2.pdf`.
- The report is built when the button is clicked, from everything taken together when the page was shown (one consistent snapshot: the Original and Cleaned data, the latest quality run of each with its review statuses and freshness, every custom rule with its latest runs, and the cleaning history), never from the session at the time of the click; results of different versions are never combined. Clicking does not rerun the page, and the PDF is not kept by the application.
- Every figure is one the application computes, with its definitions: the profile as on the Profiling page, each quality run with its checks, scores, coverage ("Based on N of M checks."), findings, and review statuses, custom rule results, the cleaning steps, and the Original/Cleaned counts as in Quality Impact. Each run is labelled with the source, the version it describes, and Current or Outdated (with the source's current version). Missing information is stated ("No quality checks have been run on Cleaned."), never estimated.
- The report contains names, counts, and rates only: no data rows or cell values. Findings are described by check, kind, columns, severity, size (cells, rows, or the column), and review status. From Version 1.0.0 findings are grouped by check, kind, columns, severity, and review status, with each group's number of findings and total size, and a note that totals over overlapping findings are not counts of distinct rows or cells; duplicate rows are reported as duplicate groups, rows in duplicate groups (first occurrences included), and redundant rows (those removing duplicates would delete), in the findings, the executive summary, and the comparison. There is no per-finding appendix.
- Layout: A4 portrait, English, left to right; a title block (dataset, file, versions, data as of, generated, sections), numbered sections, KPI cards, tables whose header row repeats on every page, simple bar summaries, and a header and "Page n of N" footer on every page. Long names wrap within their table cells.
- Text: a Unicode TrueType font found on the server (DejaVu Sans, installed on Streamlit Community Cloud through `packages.txt`; otherwise Arial, Liberation Sans, or Segoe UI; otherwise ReportLab's own Bitstream Vera, Latin only). The report stays English and left to right. Right-to-left names (Hebrew), alone or mixed with English, numbers, punctuation, and brackets, are printed in display order with the Unicode Bidirectional Algorithm, line by line where a name wraps in a table cell; Hebrew points are kept on their letters. A character the font cannot draw is printed as `[?]` (with DejaVu Sans: Hebrew cantillation marks, CJK), and text in a script that needs letter shaping (Arabic, Indic scripts) as `[text in an unsupported script]`. Nothing is replaced silently: the report states how many of each, and the font used.

### Export Center as implemented (Phase 6, Milestone 6.4)

- The Export page is organized in four sections, in this order: **Datasets** (Original, Cleaned, and the Enriched workspace once built), **Saved analysis tables** (filtered data included once saved), **Saved charts** (their chart data as CSV or XLSX and their image as PNG), and the **Data quality report** (PDF). A line under the page title counts the datasets, saved tables, and saved charts.
- Each section shows an overview table (name, what it is or was computed from, rows × columns, freshness, and when it was saved or built) and one chosen item: the first, until another is chosen or it is deleted. The chosen item's card shows its name, type, provenance, size, saved time, a Current or Outdated badge, and for Outdated items a warning with every reason and a note that the files keep it as saved and are named "(Outdated)". Only the chosen item of each section is checked and offered, so no file is checked or prepared for the others.
- Empty sections say what is missing and what to do next (where on the Analysis page to save a table or a chart); the Datasets section says when the Enriched workspace has not been built. Temporary analysis results are never listed; the empty state points to Quick export on the Analysis page.
- Saved tables and saved charts can be searched by name (any case) and filtered by freshness once a section holds six or more; the page says how many are shown, and when nothing matches. Long names are shown whole in the overview table.
- The report section lists, next to the section choice, what each of the seven sections will contain from the snapshot it will be built from (for example "No custom rules are defined: the section says so.", "Latest runs: Cleaned v2 (Current), Original: not run.") and whether it is included.
- Every format keeps its rules from Milestones 6.1 to 6.3: refused formats are disabled with the reason, notes are shown before the click, and files and the report are built on click from the snapshot shown.

## 11. Session and State Management

- One active dataset per session.
- No persistent project save/load.
- No user authentication.
- No database storage.
- Original data remains protected.
- Cleaned data has explicit version tracking.
- Analysis workspaces remain separate from managed source datasets.
- Saved artifacts preserve historical snapshots.
- Quality results and enriched workspace results record the source dataset version they were produced from.
- Dependencies determine artifact freshness.
- Upstream changes do not silently recalculate saved artifacts.
- Dataset replacement clears dependent work after confirmation.

## 12. User Experience

The interface must follow the approved Design System.

### Visual Direction

**Dark Analytics + Professional Minimal**

### General Requirements

- English-only interface.
- Left-to-right layout.
- Narrow left sidebar.
- Six clear navigation pages.
- Consistent KPI cards, tables, charts, and feedback.
- Descriptive error messages.
- Explicit confirmation of destructive actions.
- Visible Outdated warnings.
- Desktop-first design.

## 13. Technical and Performance Requirements

### Core Technology

- Python 3.13.
- Streamlit.
- Pandas and NumPy.
- Plotly.
- openpyxl.
- ReportLab.
- Kaleido, for server-side Plotly PNG export (implemented in Milestone 6.2; it needs a Chrome or Chromium browser, and its compatibility with Streamlit Community Cloud is verified at deployment, Milestone 6.8).
- python-bidi, for right-to-left text in the PDF report (Milestone 6.3).
- pytest.
- Git and GitHub Actions.
- Streamlit Community Cloud.

### File and Dataset Limits

- Maximum uploaded file size: 20 MB.
- Target representative dataset size: approximately 100,000 rows × 20 columns, subject to performance benchmarking.

The application must not claim guaranteed performance without testing.

### Engineering Requirements

- Modular architecture.
- Streamlit-independent processing logic.
- Explicit validation and error handling.
- Automated unit and integration tests.
- Performance tests for representative workloads.
- Maintainable dependency management.

## 14. Out of Scope for MVP

The following are explicitly excluded:

- User accounts and authentication.
- Persistent cloud project storage.
- Direct database connections.
- Multi-user collaboration.
- Background processing jobs.
- Machine learning and anomaly detection.
- Forecasting.
- Scheduled reports.
- Automated data pipelines.
- Mobile-native application.
- Light Mode implementation.
- Export history.

These may be considered for future versions.

## 15. MVP Acceptance Criteria

The MVP is acceptable when:

1. All six pages are implemented and usable.
2. CSV and XLSX import works with the approved configuration options.
3. Dataset profiling produces correct summaries.
4. All six automatic quality checks are implemented.
5. Custom quality rules can be managed and executed.
6. Cleaning operations support preview, confirmation, history, revert, and reset.
7. Original data remains protected.
8. All five analysis work areas are functional.
9. All six supported chart types are available.
10. Saved tables and charts preserve snapshots and provenance.
11. Outdated artifacts are identified across dependency chains.
12. CSV, XLSX, PNG, and PDF exports work as specified.
13. Relevant automated tests pass.
14. The application follows the approved architecture and design system.
15. The deployed application supports the complete end-to-end workflow.

---

**Product Principle:** Every operation should help users understand their data while preserving control, transparency, and reproducibility.
