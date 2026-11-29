"""Presentation pieces of the Analysis page (PRODUCT_SPEC.md, sections 8 and 9).

Everything here displays state computed elsewhere (``state.workspace_manager``,
``core.analysis.sources``); nothing reads or changes session data. Names and labels can
come from user files or user input, so text is shown with ``components.literal``.

A result is never shown as current when it is not: an Outdated result shows the
reasons in a warning, a result computed from another input than the one selected
names that input, and changed settings that were not run are pointed out. These three
facts are shown separately.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.analysis_types import (
    AnalysisUsage,
    ArtifactSummary,
    FreshnessStatus,
    ResultStatus,
    WorkArea,
)
from ui import components
from ui.styles import STATUS_BADGE_COLORS


def freshness_badge(status: FreshnessStatus) -> None:
    if status.is_current:
        st.badge("Current", icon=":material/check_circle:", color=STATUS_BADGE_COLORS["success"])
    else:
        st.badge("Outdated", icon=":material/update:", color=STATUS_BADGE_COLORS["warning"])


def outdated_warning(status: FreshnessStatus, *, what: str) -> None:
    """A warning listing why ``what`` is Outdated (nothing when it is current)."""
    if status.is_current:
        return
    reasons = "\n".join(f"- {components.literal(reason)}" for reason in status.reasons)
    st.warning(
        f"**{what} is Outdated.** It is kept as it was and is not recalculated.\n\n{reasons}",
        icon=":material/update:",
    )


def source_context(label: str, rows: int, columns: int, status: FreshnessStatus) -> None:
    """The selected source: its name and version, size, and freshness."""
    components.source_caption(label, rows, columns)
    freshness_badge(status)
    outdated_warning(status, what="This source")


def work_area_intro(area: WorkArea) -> None:
    st.caption(area.description)


def saved_results_frame(
    artifacts: Sequence[ArtifactSummary],
    statuses: Sequence[FreshnessStatus],
    sources: Sequence[str],
) -> pd.DataFrame:
    """One row per saved result: name, kind, origin, size, and freshness."""
    rows = [
        (
            artifact.name,
            artifact.kind.value.title(),
            artifact.area.label,
            source,
            f"{artifact.rows:,} × {artifact.columns:,}",
            status.freshness.value,
            f"{artifact.created_at:%Y-%m-%d %H:%M}",
        )
        for artifact, status, source in zip(artifacts, statuses, sources, strict=True)
    ]
    return pd.DataFrame(
        rows,
        columns=[
            "Name",
            "Type",
            "Work area",
            "Computed from",
            "Rows × columns",
            "Freshness",
            "Saved (UTC)",
        ],
    )


def memory_usage(usage: AnalysisUsage) -> None:
    """The analysis memory estimate against its budget, and what it holds."""
    share = usage.retained_bytes / usage.max_retained_bytes if usage.max_retained_bytes else 0
    st.progress(
        min(1.0, share),
        text=f"Analysis memory: about {components.format_file_size(usage.retained_bytes)} of "
        f"{components.format_file_size(usage.max_retained_bytes)} "
        f"({share:.0%}) · {usage.results:,} temporary "
        + ("result" if usage.results == 1 else "results")
        + f" · {usage.artifacts:,} saved · Enriched workspace: "
        + ("yes" if usage.enriched else "none"),
    )
    st.caption(
        "An estimate of the memory analysis keeps beyond Original and Cleaned, each shared "
        "piece counted once; deleting a saved result frees only what nothing else shares."
    )


def saved_results(
    artifacts: Sequence[ArtifactSummary],
    statuses: Sequence[FreshnessStatus],
    sources: Sequence[str],
) -> None:
    if not artifacts:
        st.info(
            "No saved results yet. Named tables and charts you save from the work areas "
            "appear here, with where they came from and whether they are still current.",
            icon=":material/bookmarks:",
        )
        return
    st.dataframe(saved_results_frame(artifacts, statuses, sources), hide_index=True)
    outdated = sum(not status.is_current for status in statuses)
    if outdated:
        st.caption(
            f"{outdated:,} saved {'result is' if outdated == 1 else 'results are'} Outdated: "
            "kept as saved, never recalculated."
        )


# --- Filters & Sorting results -------------------------------------------------------


def excluded_text(input_rows: int, result_rows: int) -> str:
    """For example "1,234 (12.3%)"; no percentage when there were no input rows."""
    excluded = input_rows - result_rows
    if input_rows == 0:
        return "0 (no input rows)"
    return f"{excluded:,} ({100 * excluded / input_rows:.1f}%)"


def filter_counts(input_rows: int, result_rows: int) -> None:
    """Input rows, result rows, and the rows the filters excluded."""
    before, after, excluded = st.columns(3)
    before.metric("Input rows", f"{input_rows:,}", border=True)
    after.metric("Result rows", f"{result_rows:,}", border=True)
    excluded.metric("Excluded rows", excluded_text(input_rows, result_rows), border=True)


def status_notes(
    status: ResultStatus, input_label: str, *, draft_valid: bool, action: str = "the filters"
) -> None:
    """Outdated data, another input, and unrun settings, each said separately.

    ``action`` names what to run again, for example "the filters" or "Group By"."""
    freshness_badge(status.freshness)
    outdated_warning(status.freshness, what="This result")
    if status.other_input:
        st.info(
            f"This result was computed from {components.literal(input_label)}, not from the "
            f"source selected now. Run {action} again to use the selected source.",
            icon=":material/swap_horiz:",
        )
    if not draft_valid:
        st.info(
            "The settings above are incomplete; the result below is from the last run.",
            icon=":material/edit:",
        )
    elif status.settings_changed:
        st.info(
            f"The settings changed since this result was computed. Run {action} to apply "
            "them; until then, this result uses the earlier settings.",
            icon=":material/edit:",
        )


# --- Group By & Aggregations results -------------------------------------------------

AGGREGATION_NOTES: Final = (
    "Missing grouping values form their own group. Every function except Row count skips "
    "missing cells; a group with no value has a missing result, never 0. Standard "
    "deviation is the sample standard deviation (divisor n − 1) and is missing with "
    "fewer than two values. Text is never read as numbers: convert its type on the "
    "Cleaning page first."
)


def group_counts(input_rows: int, groups: int) -> None:
    """Input rows and the groups they form."""
    before, after = st.columns(2)
    before.metric("Input rows", f"{input_rows:,}", border=True)
    after.metric("Groups", f"{groups:,}", border=True)


# --- Trend Analysis ------------------------------------------------------------------

TREND_NOTES: Final = (
    "Periods follow the date column's own time zone; weeks are ISO weeks (Monday to "
    "Sunday) and quarters start in January. Every period between the first and last date "
    "is listed: one with no rows says No data (counts 0, other measures missing), and the "
    "first or last says Partial when the data begins or ends inside it. Rows without a "
    "date are in no period. Percentage change divides by the absolute previous value and "
    "is missing when that is 0. A moving average of N periods covers this period and the "
    "N − 1 before it, and is missing until N values are available or when one is missing."
)


def trend_counts(input_rows: int, periods: int, empty: int, undated: int) -> None:
    """Input rows, periods, periods without data, and rows without a date."""
    cells = st.columns(4)
    cells[0].metric("Input rows", f"{input_rows:,}", border=True)
    cells[1].metric("Periods", f"{periods:,}", border=True)
    cells[2].metric("Periods with no data", f"{empty:,}", border=True)
    cells[3].metric("Rows without a date", f"{undated:,}", border=True)


# --- Calculated Columns --------------------------------------------------------------

CALCULATION_NOTES: Final = (
    "Original and Cleaned never change: calculated columns live in the Enriched "
    "workspace. A missing value in a column used gives a missing result; division by "
    "zero and results that are not finite numbers are missing too, never infinity. Text "
    "is never read as numbers: convert its type on the Cleaning page first."
)


def enriched_counts(rows: int, columns: int, calculated: int) -> None:
    """The Enriched data's rows, columns, and calculated columns."""
    first, second, third = st.columns(3)
    first.metric("Rows", f"{rows:,}", border=True)
    second.metric("Columns", f"{columns:,}", border=True)
    third.metric("Calculated columns", f"{calculated:,}", border=True)


def affected_text(results: Sequence[str], tables: Sequence[str]) -> str:
    """What a change to the Enriched workspace makes Outdated, in one sentence."""
    items = [f"the {components.literal(label)} result" for label in results]
    items += [f"the saved table “{components.literal(name)}”" for name in tables]
    if not items:
        return (
            "Nothing computed from the Enriched workspace is current now, so nothing else "
            "becomes Outdated."
        )
    return "These become Outdated (saved tables keep their data): " + "; ".join(items) + "."


def export_notes(notes: Sequence[str]) -> None:
    for note in notes:
        st.caption(components.literal(note))
