"""Presentation of the Quality Impact section (PRODUCT_SPEC.md, section 7).

Shows results computed by ``core.cleaning.impact``: the Overview (four counts with their
difference) and Missing values (by column, as a chart and a full table); Duplicates and
Structure are in ``ui.impact_structure``. Nothing is scored. Differences use a neutral
colour, and each one is explained in words, because a lower count is not by itself
better data: rows or columns may have been removed with their missing cells or repeats.
A column absent from one dataset has no count there ("–"), which is never shown as 0.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.impact_types import (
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
SHOW_CHANGED: Final = "changed"
SHOW_ALL: Final = "all"
SHOW_LABELS: Final = {SHOW_CHANGED: "Changed columns", SHOW_ALL: "All columns with missing cells"}
NEUTRAL_HELP: Final = "Cleaned, and its difference from Original (Cleaned minus Original)."


# --- Shared --------------------------------------------------------------------------


def comparison_card(container, label: str, original: int, cleaned: int, *notes: str) -> None:
    """A card with Cleaned, its neutral difference from Original, and explanations."""
    change = cleaned - original
    container.metric(
        label,
        f"{cleaned:,}",
        delta=f"{change:+,}" if change else None,
        delta_color="off",
        border=True,
        help=NEUTRAL_HELP,
    )
    container.caption(f"Original: {original:,}")
    for note in notes:
        container.caption(note)


def change_text(change: int, word: str, *, fewer: str, more: str) -> str:
    """``No change.``, or how many fewer or more ``word`` there are and why that may be."""
    if change == 0:
        return "No change."
    count = abs(change)
    return f"{count:,} {'fewer' if change < 0 else 'more'} {plural(count, word)}: " + (
        fewer if change < 0 else more
    )


def share(count: int | None, total: int) -> str:
    """``count`` as a percentage of ``total`` ("–" when absent or undefined)."""
    if count is None or total == 0:
        return ABSENT
    if count == 0:
        return "0%"
    percent = 100 * count / total
    return "<0.1%" if percent < 0.1 else f"{percent:,.1f}%"


def plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


# --- Overview ------------------------------------------------------------------------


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
                f"{count:,} more missing {plural(count, 'cell')}, for example placeholder "
                "text replaced with real missing values."
            )
        text = f"{count:,} fewer missing {plural(count, 'cell')}: filled, or removed."
        if structural:
            text += " Rows or columns were removed, so part of the drop may come from them."
        return text
    if metric is QualityMetric.DUPLICATE_ROWS:
        if change > 0:
            return (
                f"{count:,} more repeated {plural(count, 'row')}: rows became identical, "
                "for example after trimming, changing case, or deleting a column."
            )
        return f"{count:,} fewer repeated {plural(count, 'row')}: removed, or no longer identical."
    word = plural(count, "row" if metric is QualityMetric.ROWS else "column")
    what = f"{count:,} {word} removed" if change < 0 else f"{count:,} more {word}"
    return f"{what}: a change of structure, not a quality measure."


def metric_cards(impact: QualityImpact) -> None:
    """One card per count: Cleaned, its difference from Original (neutral), and why."""
    for column, metric in zip(st.columns(len(QualityMetric)), QualityMetric, strict=True):
        comparison_card(
            column,
            metric.label,
            impact.original.value(metric),
            impact.cleaned.value(metric),
            direction_text(metric, impact),
        )


def overview(impact: QualityImpact) -> None:
    if all(impact.difference(metric) == 0 for metric in QualityMetric):
        st.info("These counts are the same in Original and Cleaned.", icon=":material/info:")
    metric_cards(impact)
    st.caption(
        "Choose a dimension above to see the details behind these counts. Missing cells "
        "are actual missing values (placeholder text such as N/A is not counted); "
        "duplicate rows repeat an earlier identical row."
    )


# --- Missing values ------------------------------------------------------------------


def chart_columns(impact: QualityImpact) -> list[ColumnMissingChange]:
    """Columns with missing cells in either dataset, most first (ties keep their order)."""
    shown = [column for column in impact.columns if _largest(column) > 0]
    return sorted(shown, key=_largest, reverse=True)


def changed_columns(impact: QualityImpact) -> list[ColumnMissingChange]:
    """Columns whose missing cells changed, most first: a different count, or missing
    cells in a column that exists in only one dataset."""
    return [
        column
        for column in chart_columns(impact)
        if column.difference is None or column.difference != 0
    ]


def missing_table(impact: QualityImpact) -> pd.DataFrame:
    """Every column with its missing cells on each side ("–" where it does not exist)."""
    rows_before, rows_after = impact.original.rows, impact.cleaned.rows
    return pd.DataFrame(
        [
            (
                column.name,
                _count(column.original),
                share(column.original, rows_before),
                _count(column.cleaned),
                share(column.cleaned, rows_after),
                _difference(column.difference),
                column.presence.value,
            )
            for column in impact.columns
        ],
        columns=[
            "Column",
            "Original",
            "Original % of rows",
            "Cleaned",
            "Cleaned % of rows",
            "Difference",
            "Status",
        ],
    )


def missing_values(impact: QualityImpact, *, key: str) -> None:
    """Missing values: cards, the filters, the chart of the chosen columns, the table."""
    _missing_cards(impact)
    if not impact.columns:
        st.caption("Neither dataset has columns, so there are no missing cells to compare.")
        return
    show = st.segmented_control(
        "Show",
        (SHOW_CHANGED, SHOW_ALL),
        format_func=SHOW_LABELS.get,
        default=SHOW_CHANGED,
        required=True,
        key=f"{key}.show",
    )
    pool = changed_columns(impact) if show != SHOW_ALL else chart_columns(impact)
    if not chart_columns(impact):
        st.caption("No column has missing cells in Original or Cleaned.")
    elif not pool:
        st.info(
            "No column's missing cells changed between Original and Cleaned. Choose "
            f'"{SHOW_LABELS[SHOW_ALL]}" to compare them anyway.',
            icon=":material/info:",
        )
    else:
        focus = _focus(pool, key=f"{key}.focus")
        _missing_chart(impact, [column for column in pool if column.name in focus] or pool)
    with st.expander(f"All columns ({len(impact.columns):,})"):
        st.dataframe(missing_table(impact), hide_index=True)
        st.caption(
            "Columns are matched by exact name: a renamed column appears once as not in "
            'Cleaned and once as only in Cleaned. "–" means the column does not exist '
            "there. Percentages are of each dataset's own rows, so removing rows changes "
            "them too."
        )


def _missing_cards(impact: QualityImpact) -> None:
    original, cleaned = impact.original, impact.cleaned
    total, columns, changed = st.columns(3)
    comparison_card(
        total,
        "Missing cells",
        original.missing_cells,
        cleaned.missing_cells,
        f"Share of all cells: {share(original.missing_cells, original.rows * original.columns)}"
        f" → {share(cleaned.missing_cells, cleaned.rows * cleaned.columns)}",
        direction_text(QualityMetric.MISSING_CELLS, impact),
    )
    with_missing = [
        sum(count > 0 for _, count in counts.missing_by_column) for counts in (original, cleaned)
    ]
    comparison_card(
        columns,
        "Columns with missing cells",
        *with_missing,
        "Counted among each dataset's own columns.",
    )
    changed.metric(
        "Columns whose missing cells changed",
        f"{len(changed_columns(impact)):,}",
        border=True,
        help="Including columns with missing cells that exist in only one dataset.",
    )
    changed.caption("Including columns that exist in only one dataset.")


def _focus(pool: Sequence[ColumnMissingChange], *, key: str) -> list[str]:
    """The columns chosen to compare alone; choices no longer offered are dropped."""
    names = [column.name for column in pool]
    if key in st.session_state:
        st.session_state[key] = [name for name in st.session_state[key] if name in names]
    return st.multiselect(
        "Focus on columns",
        names,
        key=key,
        placeholder="All shown columns",
        help="Compare only these columns. The chart's scale fits them, so a column with "
        "many missing cells no longer hides smaller differences.",
    )


def _missing_chart(impact: QualityImpact, columns: Sequence[ColumnMissingChange]) -> None:
    shown = list(columns)[:CHART_LIMIT]
    figure = charts.paired_bar_chart(
        [column.name for column in shown],
        [column.original for column in shown],
        [column.cleaned for column in shown],
        names=NAMES,
        value_title="Missing cells",
        absent_text=ABSENT_TEXT,
        details=(
            [f" ({share(column.original, impact.original.rows)} of rows)" for column in shown],
            [f" ({share(column.cleaned, impact.cleaned.rows)} of rows)" for column in shown],
        ),
        suffixes=[SUFFIXES[column.presence] for column in shown],
    )
    charts.show(
        figure,
        alt="Bar chart of missing cells per column in Original and in Cleaned.",
        key="cleaning.impact.missing_chart",
    )
    note = "Most missing cells first; hover a bar for its exact count."
    if len(columns) > CHART_LIMIT:
        note = (
            f"Showing {CHART_LIMIT} of {len(columns):,} columns, most missing cells first; "
            "focus on columns to choose others. The table lists every column."
        )
    if impact.cleaned.rows == 0:
        note += " Cleaned has no rows, so it has no missing cells."
    st.caption(
        note + ' A column that exists in only one dataset is labelled "not in" the other '
        "and has no bar there; it is not a column with zero missing cells."
    )


def _largest(column: ColumnMissingChange) -> int:
    return max(column.original or 0, column.cleaned or 0)


def _difference(value: int | None) -> str:
    if value is None:
        return ABSENT
    return f"{value:+,}" if value else "0"


def _count(value: int | None) -> str:
    return ABSENT if value is None else f"{value:,}"
