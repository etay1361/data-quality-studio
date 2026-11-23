"""Presentation of the Quality Impact section (PRODUCT_SPEC.md, section 7).

Shows a ``QualityImpact`` computed by ``core.cleaning.impact``: four counts for Original
and Cleaned with their difference, and missing cells per column as a chart and a full
table. Nothing is scored. Differences use a neutral colour, and each one is explained
in words, because a lower count is not by itself better data: rows or columns may have
been removed with their missing cells or repeats. A column absent from one dataset has
no count there ("–"), which is never shown as 0.
"""

from typing import Final

import pandas as pd
import streamlit as st

from core.common.cleaning_types import (
    ColumnMissingChange,
    ColumnPresence,
    QualityImpact,
    QualityMetric,
)
from ui import charts

CHART_LIMIT: Final = 25
ABSENT: Final = "–"
NAMES: Final = ("Original", "Cleaned")
ABSENT_TEXT: Final = ("not in Original", "not in Cleaned")
SUFFIXES: Final = {
    ColumnPresence.ORIGINAL_ONLY: " · not in Cleaned",
    ColumnPresence.CLEANED_ONLY: " · only in Cleaned",
    ColumnPresence.BOTH: "",
}


def direction_text(metric: QualityMetric, impact: QualityImpact) -> str:
    """What the difference of ``metric`` means, without calling it better or worse."""
    change = impact.difference(metric)
    if change == 0:
        return "No change."
    count = abs(change)
    structural = (
        impact.difference(QualityMetric.ROWS) < 0 or impact.difference(QualityMetric.COLUMNS) < 0
    )
    if metric is QualityMetric.MISSING_CELLS:
        if change > 0:
            return (
                f"{count:,} more missing {_plural(count, 'cell')}, for example placeholder "
                "text replaced with real missing values."
            )
        text = f"{count:,} fewer missing {_plural(count, 'cell')}: filled, or removed."
        if structural:
            text += " Rows or columns were removed, so part of the drop may come from them."
        return text
    if metric is QualityMetric.DUPLICATE_ROWS:
        if change > 0:
            return (
                f"{count:,} more repeated {_plural(count, 'row')}: rows became identical, "
                "for example after trimming, changing case, or deleting a column."
            )
        return f"{count:,} fewer repeated {_plural(count, 'row')}: removed, or no longer identical."
    word = _plural(count, "row" if metric is QualityMetric.ROWS else "column")
    what = f"{count:,} {word} removed" if change < 0 else f"{count:,} more {word}"
    return f"{what}: a change of structure, not a quality measure."


def metric_cards(impact: QualityImpact) -> None:
    """One card per count: Cleaned, its difference from Original (neutral), and why."""
    for column, metric in zip(st.columns(len(QualityMetric)), QualityMetric, strict=True):
        change = impact.difference(metric)
        column.metric(
            metric.label,
            f"{impact.cleaned.value(metric):,}",
            delta=f"{change:+,}" if change else None,
            delta_color="off",
            border=True,
            help="Cleaned, and its difference from Original (Cleaned minus Original).",
        )
        column.caption(f"Original: {impact.original.value(metric):,}")
        column.caption(direction_text(metric, impact))


def chart_columns(impact: QualityImpact) -> list[ColumnMissingChange]:
    """Columns with missing cells in either dataset, most first (ties keep their order)."""
    shown = [column for column in impact.columns if _largest(column) > 0]
    return sorted(shown, key=_largest, reverse=True)


def missing_table(impact: QualityImpact) -> pd.DataFrame:
    """Every column with its missing cells on each side ("–" where it does not exist)."""
    return pd.DataFrame(
        [
            (
                column.name,
                _count(column.original),
                _count(column.cleaned),
                _difference(column.difference),
                column.presence.value,
            )
            for column in impact.columns
        ],
        columns=["Column", "Original", "Cleaned", "Difference", "Status"],
    )


def missing_by_column(impact: QualityImpact) -> None:
    """The chart (up to ``CHART_LIMIT`` columns) and the complete table."""
    columns = chart_columns(impact)
    if not impact.columns:
        st.caption("Neither dataset has columns, so there are no missing cells to compare.")
    elif not columns:
        st.caption("No column has missing cells in Original or Cleaned.")
    else:
        shown = columns[:CHART_LIMIT]
        figure = charts.paired_bar_chart(
            [column.name + SUFFIXES[column.presence] for column in shown],
            [column.original for column in shown],
            [column.cleaned for column in shown],
            names=NAMES,
            value_title="Missing cells",
            absent_text=ABSENT_TEXT,
        )
        charts.show(
            figure,
            alt="Bar chart of missing cells per column in Original and in Cleaned.",
            key="cleaning.impact.chart",
        )
        note = "Columns with missing cells in either dataset, most first."
        if len(columns) > CHART_LIMIT:
            note = (
                f"Showing {CHART_LIMIT} of {len(columns):,} columns with missing cells, most "
                "first; the table lists every column."
            )
        if impact.cleaned.rows == 0:
            note += " Cleaned has no rows, so it has no missing cells."
        st.caption(
            note + ' A column that exists in only one dataset is labelled "not in" the other '
            "and has no bar there; it is not a column with zero missing cells."
        )
    with st.expander(f"All columns ({len(impact.columns):,})"):
        st.dataframe(missing_table(impact), hide_index=True)
        st.caption(
            "Columns are matched by exact name: a renamed column appears once as not in "
            'Cleaned and once as only in Cleaned. "–" means the column does not exist there.'
        )


def _largest(column: ColumnMissingChange) -> int:
    return max(column.original or 0, column.cleaned or 0)


def _difference(value: int | None) -> str:
    if value is None:
        return ABSENT
    return f"{value:+,}" if value else "0"


def _count(value: int | None) -> str:
    return ABSENT if value is None else f"{value:,}"


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"
