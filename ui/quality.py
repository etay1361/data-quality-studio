"""Quality page presentation (PRODUCT_SPEC.md, section 6; DESIGN_SYSTEM.md, section 12).

Functions receive runs, statuses, and data as arguments and never read session state.
Finding titles, explanations, column names, and cell values come from user data: they
are shown in tables (plain text) or through ``components.literal`` and
``components.inline_code``, never as raw Markdown.
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Final

import numpy as np
import pandas as pd
import streamlit as st

from core.common.quality_types import (
    CheckId,
    CheckOutcome,
    Finding,
    FindingScope,
    Freshness,
    KeyColumnSuggestion,
    QualityConfig,
    QualityRun,
    ReviewStatus,
    Severity,
    TrackedFinding,
)
from ui import components
from ui.profiling import page_bounds, page_count

__all__ = ["page_bounds", "page_count"]
from ui.styles import STATUS_BADGE_COLORS

FINDINGS_PER_PAGE: Final = 25
ROWS_PER_PAGE: Final = 25
GRID_ROW_HEIGHT_PX: Final = 35  # Streamlit's default table row height
CHARACTER_WIDTH_PX: Final = 8  # a generous average for the table font
CELL_PADDING_PX: Final = 28
MAX_NAME_WIDTH_PX: Final = 260
SEVERITY_BADGES: Final = {
    Severity.ISSUE: (":material/error:", "warning"),
    Severity.REVIEW: (":material/search:", "info"),
}
OUTCOME_ICONS: Final = {
    CheckOutcome.PASSED: ":material/check_circle:",
    CheckOutcome.FINDINGS_DETECTED: ":material/report:",
    CheckOutcome.NOT_APPLICABLE: ":material/remove_circle:",
    CheckOutcome.FAILED: ":material/error:",
}
DETAIL_LABELS: Final = {
    "first_row": "First occurrence (row)",
    "repeated_rows": "Repeated rows",
    "group_size": "Identical rows",
    "key_values": "Key value",
    "distinct_rows": "Distinct row contents",
}
ROW_NUMBER_DETAILS: Final = frozenset({"first_row", "repeated_rows"})
CHECK_HELP: Final = {
    CheckId.MISSING_VALUES: "Missing cells, and text such as N/A that may mean missing.",
    CheckId.DUPLICATE_ROWS: "Rows identical in every column; optionally, repeated key values.",
    CheckId.MIXED_TYPES: "Values that do not fit their column's number or date type.",
    CheckId.INCONSISTENT_TEXT: "Text that differs only in case or spacing; possible misspellings.",
    CheckId.OUTLIERS: "Numbers far outside the middle half of their column (IQR × 1.5).",
    CheckId.EMPTY_COLUMNS: "Columns without any value.",
}


# --- Pure helpers --------------------------------------------------------------------


def filter_findings(
    table: pd.DataFrame,
    statuses: Sequence[str],
    *,
    search: str = "",
    checks: Sequence[str] = (),
    severities: Sequence[str] = (),
    columns: Sequence[str] = (),
    review: Sequence[str] = (),
) -> np.ndarray:
    """Positions (in run order) of all findings matching every filter.

    Filters apply to the complete set of findings, before any pagination. Empty filters
    match everything. Search is case-insensitive and matches the finding title, its
    columns, and its check.
    """
    mask = np.ones(len(table), dtype=bool)
    needle = search.strip().casefold()
    if needle:
        mask &= table["search"].str.contains(needle, regex=False).to_numpy(dtype=bool)
    if checks:
        mask &= table["check"].isin(list(checks)).to_numpy(dtype=bool)
    if severities:
        mask &= table["severity"].isin(list(severities)).to_numpy(dtype=bool)
    if columns:
        keys = table["column_keys"]
        any_column = np.zeros(len(table), dtype=bool)
        for column in columns:
            any_column |= keys.str.contains(f"\x1f{column}\x1f", regex=False).to_numpy(dtype=bool)
        mask &= any_column
    if review:
        mask &= np.isin(np.asarray(statuses, dtype=object), list(review))
    return np.flatnonzero(mask)


def merge_selection(
    selected: Collection[str], page_ids: Sequence[str], ticked: Sequence[bool]
) -> frozenset[str]:
    """The selection after the Select boxes of one page were read.

    Findings on the page take the state of their box; selected findings on other pages
    are kept unchanged. Ticking one finding therefore never clears another.
    """
    on_page = set(page_ids)
    kept = {finding_id for finding_id in selected if finding_id not in on_page}
    return frozenset(kept | {fid for fid, tick in zip(page_ids, ticked, strict=True) if tick})


def prune_selection(
    selected: Collection[str], matching_ids: Collection[str]
) -> tuple[frozenset[str], int]:
    """Keep only selected findings that match the current filters.

    Returns the kept selection and how many were dropped, so a review action can never
    reach a finding the user cannot see in the filtered list.
    """
    matching = set(matching_ids)
    kept = frozenset(finding_id for finding_id in selected if finding_id in matching)
    return kept, len(selected) - len(kept)


def finding_columns(table: pd.DataFrame) -> list[str]:
    """Every column named by a finding, in first-mention order."""
    seen: dict[str, None] = {}
    for keys in table["column_keys"]:
        for column in keys.split("\x1f"):
            if column:
                seen.setdefault(column, None)
    return list(seen)


def check_results_frame(run: QualityRun) -> pd.DataFrame:
    rows = []
    for result in run.results:
        score = next(
            (item.display for item in run.score.checks if item.check is result.check), None
        )
        rows.append(
            {
                "Check": result.check.label,
                "Outcome": result.outcome.value,
                "Findings": result.finding_count,
                "Issues": result.issue_count,
                "To review": result.review_count,
                "Affected rows": result.affected_rows,
                "Affected cells": result.affected_cells,
                "Score": score,
            }
        )
    return pd.DataFrame(rows)


def score_breakdown_frame(run: QualityRun) -> pd.DataFrame:
    """Each check's numbers, or why it is not part of the score."""
    rows = [
        {
            "Check": item.check.label,
            "Counted": item.unit.plural(2),
            "Relevant": item.relevant_units,
            "Affected": item.affected_units,
            "Score": item.display,
            "Included": "Yes",
        }
        for item in run.score.checks
    ]
    rows += [
        {
            "Check": item.check.label,
            "Counted": None,
            "Relevant": None,
            "Affected": None,
            "Score": None,
            "Included": f"No: {item.reason}",
        }
        for item in run.score.excluded
    ]
    order = {check.label: index for index, check in enumerate(CheckId)}
    return (
        pd.DataFrame(rows).sort_values("Check", key=lambda s: s.map(order)).reset_index(drop=True)
    )


def details_frame(finding: Finding, total_rows: int) -> pd.DataFrame:
    """The finding's evidence as text, one row per detail.

    Every finding lists the same leading details, so counts are never ambiguous:
    Columns, Affected Rows, Affected Cells (cell-level findings only), and Total Dataset
    Rows. Row numbers are 1-based, as in the row table and finding titles.
    """
    items = [("Columns", ", ".join(finding.columns) or "All columns")]
    if finding.scope is FindingScope.COLUMN:
        items.append(("Affected Rows", "Whole column (no individual rows)"))
    else:
        items.append(("Affected Rows", f"{finding.row_count:,}"))
    if finding.scope is FindingScope.CELLS:
        items.append(("Affected Cells", f"{finding.cell_count:,}"))
    items.append(("Total Dataset Rows", f"{total_rows:,}"))
    for key, value in finding.details.items():
        label = DETAIL_LABELS.get(key, key.replace("_", " ").capitalize())
        if key in ROW_NUMBER_DETAILS:
            value = _row_numbers(value)
        items.append((label, _detail_text(value)))
    return pd.DataFrame(items, columns=["Detail", "Value"])


def _row_numbers(value: object) -> object:
    """Convert 0-based row positions to the 1-based row numbers shown to the user."""
    if isinstance(value, tuple):
        return tuple(int(position) + 1 for position in value)
    return int(value) + 1


def row_context_frame(data: pd.DataFrame, positions: np.ndarray) -> pd.DataFrame:
    """The given rows with every column, numbered from 1, ready to display."""
    rows = components.display_frame(data.iloc[positions]).reset_index(drop=True)
    rows.insert(0, "Row", positions + 1)
    return rows


def _detail_text(value: object) -> str:
    if isinstance(value, float):
        return components.format_number(value)
    if isinstance(value, tuple):
        return ", ".join(_detail_text(item) for item in value)
    return str(value)


# --- Settings ------------------------------------------------------------------------


def check_selection(
    *,
    key_prefix: str,
    column_names: Sequence[str],
    suggest: Callable[[], Sequence[KeyColumnSuggestion]],
) -> QualityConfig:
    """Checkboxes for the six checks (all selected by default) and optional key columns.

    ``suggest`` is called only when the optional repeated-key check is turned on, so
    opening the page does no analysis.
    """
    selected = []
    left, right = st.columns(2)
    for index, check in enumerate(CheckId):
        target = left if index % 2 == 0 else right
        if target.checkbox(
            check.label, value=True, key=f"{key_prefix}.{check.value}", help=CHECK_HELP[check]
        ):
            selected.append(check)
    keys: list[str] = []
    if CheckId.DUPLICATE_ROWS in selected:
        enabled = st.toggle(
            "Also check repeated keys (optional)",
            key=f"{key_prefix}.keys_enabled",
            help="List rows that repeat a value in columns that should identify a record. "
            "Listed for review only; they do not change the score.",
        )
        if enabled:
            suggestions = suggest()
            if suggestions:
                st.caption(
                    "Suggested: " + ", ".join(components.inline_code(s.column) for s in suggestions)
                )
            keys = st.multiselect(
                "Key columns",
                list(column_names),
                default=[s.column for s in suggestions[:1]],
                key=f"{key_prefix}.key_columns",
                placeholder="Choose one or more columns",
            )
    return QualityConfig(checks=frozenset(selected), key_columns=tuple(keys))


# --- Results -------------------------------------------------------------------------


def run_header(run: QualityRun, freshness: Freshness, current_label: str) -> None:
    st.caption(
        f"Results for **{run.identity.label}** · {run.row_count:,} rows × "
        f"{run.column_count:,} columns · run at {run.started_at:%H:%M:%S} UTC "
        f"({run.duration_s:.1f} s)"
    )
    if freshness is Freshness.OUTDATED:
        st.warning(
            f"**Outdated.** These results were produced from {run.identity.label}; the data "
            f"is now {current_label}. They are kept for reference, but row details and "
            "review actions are unavailable. Run the checks again for current results.",
            icon=":material/history:",
        )


def overview(run: QualityRun) -> None:
    score = run.score
    selected = len(run.results)
    failed = sum(r.outcome is CheckOutcome.FAILED for r in run.results)
    not_applicable = sum(r.outcome is CheckOutcome.NOT_APPLICABLE for r in run.results)
    value, checks, findings, rows = st.columns(4)
    value.metric(
        "Quality Score",
        score.display if score.display is not None else "–",
        border=True,
        help="The average of the check scores; each check scores 100 × (1 − affected ÷ "
        "relevant). Review statuses never change it. See How the score is calculated.",
    )
    checks.metric(
        "Checks Run",
        f"{selected} of {len(CheckId)}",
        border=True,
        help=f"{selected - failed - not_applicable} completed, {not_applicable} not "
        f"applicable, {failed} failed.",
    )
    findings.metric(
        "Issues Found",
        f"{run.finding_count:,}",
        border=True,
        help="Number of findings. Issues are definite problems; findings to review may "
        "well be fine.",
    )
    rows.metric(
        "Affected Rows",
        f"{run.affected_rows:,}",
        border=True,
        help="Distinct rows named by at least one finding, each counted once. Whole-column "
        "findings (empty columns) name no individual rows.",
    )
    affected_columns = len(run.affected_columns)
    notes = [
        f"{run.issue_count:,} issues · {run.review_count:,} to review",
        f"{affected_columns:,} of {run.column_count:,} columns affected",
        score.coverage,
    ]
    st.caption(" · ".join(notes))
    st.caption(
        "Affected columns: distinct columns named by at least one finding, each counted "
        "once. Exact duplicate rows concern whole rows and add no columns."
    )
    if score.rounded_to_100:
        st.caption(
            f"The score is shown rounded: the exact value is {score.value:.4f}, because "
            "some units are affected."
        )
    gaps = [item for item in score.excluded if item.reason != "Not selected."]
    if gaps:
        st.warning(
            "**Partial coverage.** The score does not include: "
            + "; ".join(f"{item.check.label} ({components.literal(item.reason)})" for item in gaps),
            icon=":material/info:",
        )
    for result in run.results:
        if result.outcome is CheckOutcome.FAILED:
            st.error(f"**{result.check.label} failed.** {result.error}", icon=":material/error:")


def score_explanation(run: QualityRun) -> None:
    with st.expander("How the score is calculated"):
        st.markdown(
            "Each completed check that applies scores **100 × (1 − affected ÷ relevant)**, "
            "counted in its own unit. The Quality Score is the average of those check "
            "scores; every check weighs the same and severity does not weight them. "
            "Checks that were not selected, failed, or do not apply are left out. Review "
            "statuses never change the score."
        )
        st.dataframe(
            score_breakdown_frame(run),
            hide_index=True,
            placeholder="–",
            column_config={
                "Relevant": st.column_config.NumberColumn(format="localized"),
                "Affected": st.column_config.NumberColumn(format="localized"),
            },
        )
        st.caption(
            "Outliers measure statistical irregularity, not confirmed errors. Fuzzy "
            "spelling suggestions and repeated keys are listed but not scored. Checks "
            "weigh the same although they count different units, so compare scores only "
            "between runs of the same checks."
        )


def check_results(run: QualityRun) -> None:
    st.dataframe(
        check_results_frame(run),
        hide_index=True,
        placeholder="–",
        column_config={
            "Affected rows": st.column_config.NumberColumn(format="localized"),
            "Affected cells": st.column_config.NumberColumn(format="localized"),
        },
    )
    with st.expander("Columns checked, skipped, and limitations"):
        for result in run.results:
            st.markdown(f"**{result.check.label}** · {result.outcome.value}")
            parts = []
            if result.columns_checked:
                parts.append(
                    "Checked: "
                    + ", ".join(components.inline_code(c) for c in result.columns_checked)
                )
            if result.not_scored_reason and result.outcome is not CheckOutcome.FAILED:
                parts.append(f"Not scored: {components.literal(result.not_scored_reason)}")
            if parts:
                st.markdown("  \n".join(parts))
            if result.columns_skipped:
                st.dataframe(
                    pd.DataFrame(
                        {
                            "Skipped column": [s.column for s in result.columns_skipped],
                            "Reason": [s.reason for s in result.columns_skipped],
                        }
                    ),
                    hide_index=True,
                )
            for note in result.limitations:
                st.caption(f"Limitation: {components.literal(note)}")


# --- Issue Explorer ------------------------------------------------------------------


def explorer_table(
    page: pd.DataFrame,
    statuses: Sequence[str],
    changed: Sequence[bool],
    selected: Collection[str] = frozenset(),
) -> pd.DataFrame:
    """The editable page of findings, indexed by finding ID, with a Select column.

    ``selected`` holds the IDs the user has selected; their Select boxes start ticked,
    so the selection shown always comes from the page's own record of it.
    """
    status_text = [
        f"{status} (changed since review)" if was_changed else status
        for status, was_changed in zip(statuses, changed, strict=True)
    ]
    chosen = set(selected)
    return pd.DataFrame(
        {
            "Select": [finding_id in chosen for finding_id in page["finding_id"]],
            "Severity": page["severity"].to_numpy(),
            "Check": page["check"].to_numpy(),
            "Columns": page["columns"].to_numpy(),
            "Finding": page["title"].to_numpy(),
            "Rows": page["rows"].to_numpy(),
            "Cells": page["cells"].to_numpy(),
            "Status": status_text,
        },
        index=pd.Index(page["finding_id"].to_numpy(), name="finding_id"),
    )


def text_column_width(
    values: Iterable[object],
    *,
    minimum: int,
    maximum: int,
    character_px: int = CHARACTER_WIDTH_PX,
) -> int:
    """Pixel width that shows the longest value whole, within ``minimum``–``maximum``."""
    longest = max((len(str(value)) for value in values), default=0)
    return max(minimum, min(maximum, longest * character_px + CELL_PADDING_PX))


def explorer_height(row_count: int) -> int:
    """Editor height that shows every row of the page, so it never scrolls internally."""
    return (row_count + 1) * GRID_ROW_HEIGHT_PX + 3


def explorer_column_config(table: pd.DataFrame) -> dict:
    """Column settings for the explorer page ``table`` (from ``explorer_table``).

    Text columns are sized to their longest value on the page, within caps, so column
    names are shown whole (names longer than the cap stay readable in the finding
    details) and a typical page fits the main area of a desktop window (about 940 px).
    On narrower screens the table scrolls sideways inside its frame, never the page; the
    Select column is pinned so it stays in view.
    """
    return {
        "Select": st.column_config.CheckboxColumn(
            width=72, pinned=True, help="Select findings for a review action."
        ),
        "Severity": st.column_config.TextColumn(width=68),
        "Check": st.column_config.TextColumn(
            width=text_column_width(table["Check"], minimum=96, maximum=124, character_px=7)
        ),
        "Columns": st.column_config.TextColumn(
            width=text_column_width(table["Columns"], minimum=90, maximum=MAX_NAME_WIDTH_PX),
            help="Dataset columns named by the finding. Names longer than the column are "
            "shown in full in the finding details.",
        ),
        "Finding": st.column_config.TextColumn(
            width=text_column_width(table["Finding"], minimum=200, maximum=320, character_px=7)
        ),
        "Rows": st.column_config.NumberColumn(format="localized", width=56),
        "Cells": st.column_config.NumberColumn(format="localized", width=56),
        "Status": st.column_config.TextColumn(
            width=text_column_width(table["Status"], minimum=76, maximum=200, character_px=7)
        ),
    }


def finding_details(
    tracked: TrackedFinding,
    status: ReviewStatus,
    changed: bool,
    *,
    total_rows: int,
) -> None:
    """Title, explanation, and evidence of one finding (Suggested handling follows)."""
    finding = tracked.finding
    badges = st.container(horizontal=True, gap="small")
    icon, color = SEVERITY_BADGES[finding.severity]
    badges.badge(finding.severity.value, icon=icon, color=STATUS_BADGE_COLORS[color])
    badges.badge(
        finding.check.label, icon=":material/fact_check:", color=STATUS_BADGE_COLORS["neutral"]
    )
    badges.badge(
        f"Status: {status.value}", icon=":material/flag:", color=STATUS_BADGE_COLORS["neutral"]
    )
    st.markdown(f"**{components.literal(finding.title)}**")
    st.markdown(components.literal(finding.explanation))
    if changed:
        st.caption(
            "This finding was reviewed earlier, but the data behind it has changed, so its "
            "status was reset to Open."
        )
    if tracked.ambiguous:
        st.caption(
            "This finding cannot be identified reliably across runs, so it cannot be reviewed."
        )
    st.markdown("**Evidence**")
    st.dataframe(details_frame(finding, total_rows), hide_index=True)


def suggested_handling(finding: Finding) -> None:
    """The recommendation as its own informational callout: text, never a button."""
    if not finding.recommendation:
        return
    st.markdown("**Suggested handling**")
    st.info(components.literal(finding.recommendation), icon=":material/lightbulb:")


def row_context(
    data: pd.DataFrame | None, finding: Finding, freshness: Freshness, *, page_key: str
) -> None:
    st.markdown("**Affected rows**")
    if finding.scope is FindingScope.COLUMN:
        st.caption("This finding concerns the whole column, not individual rows.")
        return
    if freshness is Freshness.OUTDATED or data is None:
        st.caption(
            "Row details are not shown for outdated results: the data has changed since "
            "the run. Run the checks again to inspect current rows."
        )
        return
    positions = finding.row_positions
    pages = page_count(len(positions), ROWS_PER_PAGE)
    page = 1
    if pages > 1:
        page = int(
            st.number_input(
                f"Row page (of {pages:,})", min_value=1, max_value=pages, step=1, key=page_key
            )
        )
    start, end = page_bounds(len(positions), page, ROWS_PER_PAGE)
    st.caption(f"Rows {start + 1:,}–{end:,} of {len(positions):,}, with every column.")
    st.dataframe(row_context_frame(data, positions[start:end]), hide_index=True)
