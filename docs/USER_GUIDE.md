# User Guide

How to use Data Quality & Analysis Studio: the Home page, then the six workflow pages in order, a complete example with the sample dataset, and answers to common problems. For limits, privacy, and known limitations, see [LIMITS_AND_PRIVACY.md](LIMITS_AND_PRIVACY.md); for how it works inside, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Contents

- [Key ideas](#key-ideas)
- [Home](#home)
- [1. Import](#1-import)
- [2. Profiling](#2-profiling)
- [3. Quality](#3-quality)
- [4. Cleaning](#4-cleaning)
- [5. Analysis](#5-analysis)
- [6. Export](#6-export)
- [Example workflow with the sample dataset](#example-workflow-with-the-sample-dataset)
- [Troubleshooting](#troubleshooting)

## Key ideas

- **One dataset per session.** Importing a file creates two managed datasets: **Original**, exactly as imported and never changed, and **Cleaned**, the working copy that the Cleaning page changes. Every change to Cleaned creates a new version (Cleaned · v1, v2, ...).
- **Nothing is saved between sessions.** Uploaded data and all work are held in server memory, scoped to your Streamlit session; your data is not stored in the browser. Closing or reloading the tab, or a server restart, starts afresh; export what you want to keep.
- **Results name their source.** Profiling, quality results, analysis results, saved tables and charts, and exports state which dataset and version they were computed from.
- **Current or Outdated.** When the data a result was computed from changes, the result is not recalculated: it is kept as it was and marked **Outdated**, with the reasons, until you run it again. Outdated results can still be viewed and exported; their files say so.
- **Explicit actions.** Checks, cleaning actions, analyses, and charts run only when you click their button. Destructive actions (replacing the dataset, restoring or resetting Cleaned, deleting a saved result) ask for confirmation.

## Home

The app has seven pages: **Home** and the six stages of the workflow (Import, Profiling, Quality, Cleaning, Analysis, Export), listed in that order in the sidebar. A new session opens on Home. Home is not a stage of the workflow: it needs no dataset, and going to Home and back keeps your dataset, cleaning history, quality results, custom rules, and saved tables and charts.

- **Get Started** opens the Import page.
- **Try Sample Dataset** opens the Import page with **Sample dataset (synthetic)** already chosen. Nothing is imported until you confirm, as for any import. If a dataset is already loaded, Home says so, and the sample replaces it only if you confirm the replacement on the Import page.
- **See the Studio in Action** plays a six-minute walkthrough from YouTube, with full screen available in the player; **Watch on YouTube** opens it on YouTube. The walkthrough shows Version 1.0.0, before Home was added. The video is played from YouTube, so opening Home connects your browser to YouTube and Google (see [Third-party requests](LIMITS_AND_PRIVACY.md#third-party-requests-from-your-browser)).
- **One Complete Data Workflow** summarizes the six stages, and the figures below it give the number of cleaning actions, the number of chart types, and the number of automated tests that passed for this version.
- The footer links to the GitHub repository and this documentation.

## 1. Import

Import a dataset in four steps. Nothing is imported until you confirm.

1. **Choose a source.** Upload a `.csv` or `.xlsx` file of up to 20 MB, or choose **Sample dataset (synthetic)**.
2. **Configure.** For a workbook, select the worksheet. Select the header row (the row that holds the column names; rows above it are not imported). **File rows as stored** shows the first rows with their numbers.
3. **Preview.** Check the first 10 data rows, the row and column counts, and the inferred column types. For CSV files, **Column types** lets you keep any column as text or convert a numeric-looking column to numbers; a conversion that would change values (for example dropping leading zeros) shows examples and must be accepted.
4. **Confirm import.** Replacing an active dataset needs an extra confirmation and clears everything based on it.

How files are read:

- **CSV** must be UTF-8 (with or without a byte-order mark) and comma-separated. Other encodings are refused with an explanation, never guessed. Malformed quoting and rows with more values than the header are errors; shorter rows are completed with empty cells. Every adjustment is listed under **How the file was read**.
- **Values are preserved.** Only empty cells are missing. Text such as `NA`, `N/A`, or `null` stays text (and is reported). A CSV column becomes numbers only when no value changes, so codes such as `007` or `4111111111111111` keep their exact form. `True`/`False` columns become booleans. Dates are never converted on import.
- **XLSX** cells keep the types stored in the workbook. Formulas are read as the values they had when the workbook was last calculated. If some formula cells have no saved result (typically a workbook written by a script), the preview warns how many there are in the imported rows; they are imported as empty cells. To keep their values, open the workbook in Excel or LibreOffice, let it recalculate, save it, and upload it again.
- **Large or unusual workbooks** are checked before they are read. A worksheet whose values span more than 3,000,000 cells (counting from the first row and column to the last cell with a value, however sparse), or a damaged, encrypted, or malformed workbook, is refused with the reason and what to do.

The **Dataset Explorer** below the import steps shows the active dataset's Original, page by page.

## 2. Profiling

Profiling summarizes a dataset: Cleaned by default, or Original. Each version is profiled once per session.

- **Overview:** rows, columns, missing cells, exact duplicate rows, and the number of columns of each stored and likely type.
- **Column overview:** every column with its stored type, likely type, recognition percentage, missing and distinct values. Search by name; sort by any column.
- **Column details:** statistics and a chart that fit the column: numbers (with a histogram over the full range or the 1st to 99th percentiles, saying how many values lie outside), dates (record counts per day, month, or year), identifiers (uniqueness and repeats), or the most frequent values.

**Likely types** are inferred without changing anything: a text column is Likely Numeric or Likely Date when at least 90% of its values are numbers, or dates in one format. The values that do not match are listed with a reason. Profiling recommends conversions; the conversion itself is a Cleaning action.

## 3. Quality

**Run Quality Checks** evaluates the selected dataset (Cleaned by default) with six automatic checks: Missing Values, Duplicate Rows, Mixed Types, Inconsistent Text, Outliers, and Empty Columns. Quality only reads the data.

- **Quality Overview:** the Quality Score (0 to 100) and its coverage. Each check scores `100 × (1 − affected ÷ relevant)` in its own unit (cells, rows, values, or columns); the score is the average of the checks that completed and apply. **How the score is calculated** explains it. The score summarizes detected irregularities; it does not certify the data.
- **Check Results:** one row per check, with its outcome and counts.
- **Issue Explorer:** every finding, 25 per page, with search and filters. **Issue** findings are definite problems; **Review** findings may be fine (for example statistical outliers or possible spelling variants). Open a finding to see its evidence and affected rows.
- **Review status:** mark findings Reviewed or Ignored, one at a time or in a confirmed bulk action. A status stays on later runs while the finding and its data are unchanged. Statuses never change the score.
- **Outdated results:** after the data changes, earlier results are marked Outdated; run the checks again.

**Custom Rules** (below the Issue Explorer) test your own expectations on one column each: **Required**, **Unique**, **Range**, **Allowed Values**, **Date**, and **Text**. Rules run when you ask (one rule, or **Run enabled rules**) and report checked, passed, failed, and not evaluated values with the failing rows. A rule whose column is missing or unsuitable is **Invalid**, with the reason. Custom rules never change the Quality Score. To change a rule, choose it under **Rule** and click **Edit**: its settings open in its panel, filled in; **Save changes** updates the same rule (checked like a new one), and **Cancel** keeps it as it was.

## 4. Cleaning

Cleaning changes only the **Cleaned** dataset; Original is never changed.

Every action follows **Configure → Preview → Apply**:

1. Choose a category and an action:

   | Category | Actions |
   |---|---|
   | Missing values | Fill missing values; Remove rows with missing values |
   | Duplicates | Remove duplicate rows |
   | Text | Trim spaces; Change case |
   | Values and types | Replace values; Convert type |
   | Numbers | Round numbers; Multiply or divide |
   | Columns | Rename columns; Delete columns |

2. **Preview** shows what would change: rows removed, columns renamed, removed, or added, values changed or made missing, up to 25 affected rows before and after, and every warning. Previewing never changes the data.
3. **Apply** applies exactly the previewed action and creates a new Cleaned version. An action that would change nothing cannot be applied. The **Last applied action** panel then shows the committed result: counts of rows and cells changed or removed, the affected columns (with types before and now; a renamed column shows the name it had), and the changed rows as they are now beside the same rows before, page by page (removed rows come from the version before). What was previewed stays available below it. After **Restore** or **Reset**, the panel shows the Cleaned data now current instead.

**Converting dates.** Convert type → Date/time has three modes: **Detect automatically** (each value in the supported format it matches, so a column may mix `2025-01-01` and `01/30/2025`), **Mixed formats** (only the formats you choose), and **Specific format** (every value in one format). Before previewing, *How the values read as dates* lists each format found with its count, ambiguous and invalid values with row numbers, missing values, and examples. A slash date such as `03/04/2025` that could be 3 April or 4 March is never guessed: choose **Day first** or **Month first** under *Slash dates*. If any value cannot be converted, nothing changes.

**Applied Steps** lists the history (Original as step 0, then each action). **Restore to this step** returns Cleaned to the data right after an earlier step (as a new version) and discards later steps; **Reset to Original** discards every step. Both ask for confirmation and state exactly what will be discarded. The history keeps restore points within limits (50 steps and about 256 MiB of earlier states by default); when a limit is reached, applying is refused until you restore an earlier step or reset to Original. Nothing is discarded automatically.

**Quality Impact** compares Original with the current Cleaned data, counted from the data itself: an overview, missing values, duplicates, validity (your enabled custom rules on both), consistency, and structure. It explains differences in words and never presents fewer missing cells or duplicates as proof of better data when rows or columns were removed.

## 5. Analysis

Analysis never changes Original or Cleaned. Choose the **Analysis source** at the top: Cleaned (the default), Original, the Enriched workspace, or a saved table. Each work area runs only when you click its button; editing settings never changes a result until you run it again.

- **Filters & Sorting:** typed conditions combined with one global AND or OR, and multi-column sorting. The operators depend on the column's stored type (for example *is between* for numbers, *contains* for text, *is before* for dates; *is missing* for every type). Text stored as text is filtered as text until Cleaning converts it.
- **Group By & Aggregations:** one or more grouping columns and measures: Row count, Non-null count, Distinct count, Sum, Average, Minimum, Maximum, Median, and Standard deviation (sample). Missing values form their own group; a group with no value has a missing result, never 0.
- **Calculated Columns:** a guided builder (number, text, and date operations, such as Add, Divide, Percentage of, Round, Combine, Length, Date part, Add time, Difference between dates). Calculated columns live in one **Enriched workspace** per dataset, built on Original, Cleaned, or a saved table; preview before adding.
- **Trend Analysis:** measures per Day, ISO Week, Month, Quarter, or Year from a Date/time column (the **Date column** selector lists the input's Date/time columns; if it has none, the selector is disabled and explains how to convert a column on the Cleaning page), with optional change, percentage change, and moving average. Every period between the first and last date is listed: periods without data say No data, and incomplete first or last periods are marked Partial.
- **Visualizations:** Bar, Line, Scatter, Histogram, Box, and Donut charts from the selected source, its applied filters, the latest Group By or Trend Analysis result, or a saved table. The main settings are the chart type, its data, and the X and Y axes; series, bar orientation and order, the category window, bins, the measure name, and the title are under **Advanced chart settings**. Bar, Line, and Donut charts have two modes:
  - **Plot existing values** (the default for Group By and Trend Analysis results and saved tables) draws a number column as it is: each value is copied from its row, with its precision and missing values unchanged, and nothing is calculated. Each category (with its series, if any) or each x value must be on one row; a repeated one is refused with an explanation, because drawing it would combine rows. Categories outside the window and series beyond the first eight are left out and counted under the chart, never combined into Other; a donut of existing values with more than eight categories, or with negative values, is refused. A date line draws the dates themselves, never grouped into periods.
  - **Calculate a measure** (the default for datasets) groups rows by category, or by period for dates, and computes a measure such as Row count, Sum, or Average for each group. Large category counts are shown in windows, optionally with an Other category recomputed from the rows not shown.

  Every limit (sampling, Other, values left out) is stated under the chart. Automatic titles name the values as they are, and a measure of a column that already holds a measure is quoted (Sum of “Sum of unit_price”). The chart's **Download plot as a PNG** button saves the image from the browser.

Every work area shows its result's input, provenance, and freshness, and offers **Save as table** (charts are saved the same way, below the chart) and **Quick export** (CSV or XLSX of the whole result). **Saved results** at the bottom of the page manages every saved table and chart: search, details and dependencies, rename, and delete (with a confirmation that names everything depending on it). Saved results keep their snapshot; when their inputs change they become Outdated rather than being recalculated.

## 6. Export

The Export page has four sections. Every file holds the whole dataset or saved result, never a preview, and is built when you click its button.

1. **Datasets:** Original, Cleaned, and the Enriched workspace once built, as CSV or XLSX.
2. **Saved analysis tables:** every saved table, as CSV or XLSX.
3. **Saved charts:** each chart's data as CSV or XLSX, and its image as PNG, drawn on the server from the saved chart data and settings.
4. **Data quality report:** a PDF with any of seven sections (Executive Summary, Dataset Profile, Automatic Quality Findings, Custom Validation Results, Cleaning History, Original vs Cleaned Comparison, Notes & Limitations). A table shows what each section will contain before you download. Quality findings are grouped by check, kind, columns, severity, and review status, with each group's number of findings and its total size; findings can overlap, so totals are not counts of distinct rows or cells. Duplicate rows are reported as groups of identical rows, the rows in those groups, and the redundant rows that removing duplicates would delete.

In each section, choose an item to see its source, size, saved time, and freshness. Search and a freshness filter appear when a section holds six or more saved items. Temporary analysis results are not listed: save them first, or use Quick export on the Analysis page.

File rules:

- **CSV:** UTF-8 with a byte-order mark. Text that a spreadsheet could run as a formula gets a leading apostrophe (the notes say how many).
- **XLSX:** text is always literal. Tables over Excel's limits, or over 2,000,000 cells, are refused (the button is disabled with the reason); use CSV instead. Nothing is truncated.
- **Outdated items** are exported as they are, with a warning, and their file names end with `Outdated` (for example `Orders_chart_Outdated.png`).
- **PNG** needs a Chrome or Chromium browser on the server; when there is none, the button is disabled with the reason. The chart's own PNG button on the Analysis page always works in the browser.
- **The PDF report** contains names, counts, and rates only, never data rows or cell values. Names in right-to-left scripts such as Hebrew are printed in display order; characters the font cannot draw print as `[?]`, and scripts that need letter shaping (such as Arabic) print as `[text in an unsupported script]`. The report states how many.

## Example workflow with the sample dataset

The synthetic sample (`sample_data/ecommerce_sample.csv`, 1,000 orders × 15 columns) has documented, intentional problems: missing values, 15 repeated rows, mixed types, inconsistent text, outliers, and an empty column (see [sample_data/README.md](../sample_data/README.md)).

1. **Import:** choose **Sample dataset (synthetic)**, review the preview, and click **Import dataset**. The sidebar shows *Dataset loaded*.
2. **Profiling:** the overview shows 1,000 rows × 15 columns. In the column overview, `gift_message` is completely empty and several text columns are likely dates or numbers.
3. **Quality:** click **Run Quality Checks**. Read the Quality Score and its coverage, then open the Issue Explorer: duplicate rows, formatting variants (for example in `customer_segment`), IQR outliers, and the empty column. Optionally add a custom rule, such as **Unique** on `order_id`, and run it.
4. **Cleaning:** choose **Duplicates → Remove duplicate rows**, click **Preview** (15 rows removed), then **Apply**: Cleaned becomes version 2 with 985 rows, and the result lists the removed rows. Optionally trim spaces in `customer_segment`. To analyse trends, convert `order_date`: **Values and types → Convert type**, Date/time, `order_date`, **Detect automatically**; the reading shows 968 `YYYY-MM-DD` dates and 20 slash dates waiting for the order (7 could be read either way), so choose **Month first** under *Slash dates* (the sample's slash dates are US style), then **Preview** and **Apply**. Open **Quality Impact** to compare Original and Cleaned. Back on Quality, the earlier results are now Outdated; run the checks again.
5. **Analysis:** open **Group By & Aggregations**, group by `payment_method` with *Row count*, run it, and **Save as table**. Open **Visualizations**, choose *The Group By result* as the chart data (it plots the existing values), choose `payment_method` and the row count as the X and Y axes, generate the bar chart, and save it below the chart. With `order_date` converted, open **Trend Analysis** (Cleaned; `order_date` is chosen), keep *Month*, add *Sum* of `order_total`, and run it; then chart *The Trend Analysis result* as a line of existing values.
6. **Export:** download Cleaned as CSV or XLSX, the saved table, the saved chart's PNG and data, and the PDF quality report with all seven sections.

## Troubleshooting

| Problem | What to do |
|---|---|
| "The file is not valid UTF-8 text" | Save the CSV as *CSV UTF-8* in your spreadsheet application and upload it again. |
| A workbook is refused as too large | Remove unused rows and columns (cells far from the data count too), split the data into smaller worksheets, or save the worksheet as CSV (UTF-8). |
| Formula cells import as empty | The workbook has no saved results for them. Open it in Excel or LibreOffice, let it recalculate, save it, and upload it again. |
| A cleaning action cannot be applied because of the history limit | Restore an earlier step or reset to Original in Applied Steps. |
| Saving an analysis result is refused (memory budget) | Delete saved results you no longer need in Saved results, then save again. |
| XLSX download is disabled | The table is over Excel's limits or 2,000,000 cells. Use CSV. |
| PNG download is disabled | The server has no Chrome or Chromium browser (see [DEPLOYMENT.md](DEPLOYMENT.md)). Use the chart's PNG button on the Analysis page instead. |
| The browser says "Failed to generate file for download" | The file could not be built on the server. Try again; if it repeats, the server log records the failure's type and code location (the application's own log messages exclude data values). Large XLSX and PDF builds run two at a time, so a busy server can refuse after two minutes. |
| `[?]` in the PDF report | The server's font lacks those characters. On Linux, install `fonts-dejavu-core`. |
| Data disappeared | A reload, a new tab, or a server restart starts a new session. Nothing is stored between sessions; export your results first. |
| The deployed app shows a page about waking it up | On Streamlit Community Cloud's free tier, the app sleeps after 12 hours without visitors. Click the button to wake it and wait while it starts; this takes longer than opening an awake app. Sessions open before the app went to sleep are not restored. |
| `Activate.ps1` cannot be loaded (Windows) | Allow scripts for the current PowerShell session: `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate again. |
| Port 8501 is already in use | Run `streamlit run app.py --server.port 8502`. |
