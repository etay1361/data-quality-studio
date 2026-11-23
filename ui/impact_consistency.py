"""Consistency dimension of Quality Impact (PRODUCT_SPEC.md, section 7).

Compares formatting inconsistencies (the Inconsistent Text check) and type mismatches
(the Mixed Types check) per column, from Issue findings only
(``core.cleaning.impact_checks``). A metric is compared for a column only when the same
check measured that column in both datasets; every other column keeps the check's
reason ("not measured"), never 0, and the cards' totals cover only the compared columns,
so a column that was removed or is no longer measured cannot make a total drop.
Nothing is scored, and the two metrics are never added together.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.impact_types import (
    ColumnCheck,
    ColumnConsistencyChange,
    ConsistencyComparability,
    ConsistencyMetric,
)
from ui import charts
from ui.impact import ABSENT, CHART_LIMIT, NAMES, change_text, comparison_card, plural

NOT_MEASURED: Final = "not measured"
SUFFIXES: Final = {
    ConsistencyComparability.BOTH: "",
    ConsistencyComparability.ORIGINAL_ONLY: " · not measured in Cleaned",
    ConsistencyComparability.CLEANED_ONLY: " · not measured in Original",
    ConsistencyComparability.NEITHER: " · not measured in either",
    ConsistencyComparability.NOT_IN_CLEANED: " · not in Cleaned",
    ConsistencyComparability.ONLY_IN_CLEANED: " · only in Cleaned",
}
FEWER: Final = {
    ConsistencyMetric.FORMATTING: "standardized, or removed with rows.",
    ConsistencyMetric.TYPE_MISMATCHES: "corrected, made missing, or removed with rows.",
}
MORE: Final = {
    ConsistencyMetric.FORMATTING: "values now differ only by case or spacing.",
    ConsistencyMetric.TYPE_MISMATCHES: "values no longer fit their column's type.",
}


def compared(changes: Sequence[ColumnConsistencyChange], metric: ConsistencyMetric) -> list:
    """Columns that the metric's check measured in both datasets."""
    return [c for c in changes if c.comparability(metric) is ConsistencyComparability.BOTH]


def totals(changes: Sequence[ColumnConsistencyChange], metric: ConsistencyMetric) -> tuple:
    """Original and Cleaned cells of ``metric`` over the compared columns only."""
    both = compared(changes, metric)
    return (
        sum(c.original.check(metric).cells for c in both),
        sum(c.cleaned.check(metric).cells for c in both),
    )


def not_comparable(changes: Sequence[ColumnConsistencyChange]) -> list[ColumnConsistencyChange]:
    """Columns measured on one side by some check, but compared by neither metric."""
    return [
        c
        for c in changes
        if not any(c.comparability(m) is ConsistencyComparability.BOTH for m in ConsistencyMetric)
        and any(_measured_anywhere(c, m) for m in ConsistencyMetric)
    ]


def chart_columns(
    changes: Sequence[ColumnConsistencyChange], metric: ConsistencyMetric
) -> list[ColumnConsistencyChange]:
    """Columns with affected cells, or measured on one side only, most cells first."""
    shown = [
        c
        for c in changes
        if _largest(c, metric) > 0
        or (
            _measured_anywhere(c, metric)
            and c.comparability(metric) is not ConsistencyComparability.BOTH
        )
    ]
    return sorted(shown, key=lambda c: _largest(c, metric), reverse=True)


def consistency_table(changes: Sequence[ColumnConsistencyChange]) -> pd.DataFrame:
    """One row per column and measured metric; columns neither check measured get one row."""
    rows = []
    for change in changes:
        metrics = [m for m in ConsistencyMetric if _measured_anywhere(change, m)]
        for metric in metrics:
            before, after = change.side(metric, False), change.side(metric, True)
            difference = change.difference(metric)
            rows.append(
                (
                    change.name,
                    metric.label,
                    _cells(before),
                    _cells(after),
                    ABSENT if difference is None else (f"{difference:+,}" if difference else "0"),
                    _extra_spaces(change) if metric is ConsistencyMetric.FORMATTING else ABSENT,
                    change.comparability(metric).value,
                    _note(before, after),
                )
            )
        if not metrics:
            rows.append(
                (
                    change.name,
                    ABSENT,
                    NOT_MEASURED if change.original else ABSENT,
                    NOT_MEASURED if change.cleaned else ABSENT,
                    ABSENT,
                    ABSENT,
                    change.comparability(ConsistencyMetric.FORMATTING).value,
                    reasons_by_check(change),
                )
            )
    return pd.DataFrame(
        rows,
        columns=[
            "Column",
            "Measure",
            "Original",
            "Cleaned",
            "Difference",
            "Extra spaces only",
            "Status",
            "Note",
        ],
    )


def consistency(changes: Sequence[ColumnConsistencyChange], *, key: str) -> None:
    """Cards, the metric selector and chart, the table, and how it is counted."""
    if not any(_measured_anywhere(c, m) for c in changes for m in ConsistencyMetric):
        st.info(
            "Neither check measured any column in Original or Cleaned. Formatting is checked "
            "in text columns, and type mismatches in text columns that hold numbers or "
            "dates; stored numbers, dates, identifiers, and empty columns are not checked.",
            icon=":material/info:",
        )
        _table(changes)
        return
    _cards(changes)
    found = any(_largest(c, m) > 0 for c in changes for m in ConsistencyMetric)
    if not found:
        st.info(
            "No formatting inconsistencies or type mismatches in either dataset.",
            icon=":material/info:",
        )
    else:
        metric = ConsistencyMetric(
            st.segmented_control(
                "Measure",
                tuple(ConsistencyMetric),
                format_func=lambda option: ConsistencyMetric(option).label,
                default=ConsistencyMetric.FORMATTING,
                required=True,
                key=f"{key}.metric",
            )
            or ConsistencyMetric.FORMATTING
        )
        _chart(changes, metric)
    _table(changes)
    st.caption(
        "Counted with the Quality page's Inconsistent Text and Mixed Types checks, from "
        "their issues only: a cell named by several findings counts once. Each dataset's "
        "most frequent spelling is its own standard. A metric is compared for a column only "
        "when the same check measured it in both datasets. Not detected: synonyms and "
        "abbreviations (NYC and New York), wrong but well-formatted values, and "
        "consistency between columns. Possible spelling variants, dates in another format, "
        "and columns without a dominant type are reviews on the Quality page."
    )


def _cards(changes: Sequence[ColumnConsistencyChange]) -> None:
    cards = st.columns(4)
    for card, metric in zip(cards[:2], ConsistencyMetric, strict=False):
        before, after = totals(changes, metric)
        count = len(compared(changes, metric))
        comparison_card(
            card,
            metric.label,
            before,
            after,
            f"Only the {count:,} {plural(count, 'column')} that {metric.check_label} measured "
            "in both datasets.",
            change_text(after - before, "cell", fewer=FEWER[metric], more=MORE[metric]),
        )
    both = sum(
        any(c.comparability(m) is ConsistencyComparability.BOTH for m in ConsistencyMetric)
        for c in changes
    )
    cards[2].metric("Columns compared", f"{both:,}", border=True)
    cards[2].caption("Measured by the same check in both datasets.")
    excluded = len(not_comparable(changes))
    cards[3].metric("Columns not comparable", f"{excluded:,}", border=True)
    cards[3].caption(
        "Measured on one side only (removed, renamed, converted, or classified "
        "differently): not in the totals."
    )


def _chart(changes: Sequence[ColumnConsistencyChange], metric: ConsistencyMetric) -> None:
    columns = chart_columns(changes, metric)
    if not columns:
        st.caption(f"No column has {metric.label.lower()} in Original or Cleaned.")
        return
    shown = columns[:CHART_LIMIT]
    figure = charts.paired_bar_chart(
        [c.name for c in shown],
        [_value(c.side(metric, False)) for c in shown],
        [_value(c.side(metric, True)) for c in shown],
        names=NAMES,
        value_title=f"Cells ({metric.check_label})",
        absent_text=(NOT_MEASURED, NOT_MEASURED),
        suffixes=[SUFFIXES[c.comparability(metric)] for c in shown],
    )
    charts.show(
        figure,
        alt=f"Bar chart of {metric.label.lower()} per column in Original and in Cleaned.",
        key="cleaning.impact.consistency_chart",
    )
    note = "Most affected cells first; hover a bar for its exact count."
    if len(columns) > CHART_LIMIT:
        note = (
            f"Showing {CHART_LIMIT} of {len(columns):,} columns, most affected cells first; "
            "the table lists every column."
        )
    st.caption(
        note + ' A column not measured on one side is labelled "not measured" there and has '
        "no bar; it is not a column with zero issues."
    )


def _table(changes: Sequence[ColumnConsistencyChange]) -> None:
    with st.expander(f"All columns ({len(changes):,})"):
        st.dataframe(consistency_table(changes), hide_index=True)


def _measured_anywhere(change: ColumnConsistencyChange, metric: ConsistencyMetric) -> bool:
    sides = (change.side(metric, False), change.side(metric, True))
    return any(side is not None and side.measured for side in sides)


def _largest(change: ColumnConsistencyChange, metric: ConsistencyMetric) -> int:
    sides = (change.side(metric, False), change.side(metric, True))
    return max((side.cells for side in sides if side is not None and side.measured), default=0)


def _value(check: ColumnCheck | None) -> int | None:
    return None if check is None else check.cells


def _cells(check: ColumnCheck | None) -> str:
    if check is None:
        return ABSENT
    return NOT_MEASURED if not check.measured else f"{check.cells:,}"


def _extra_spaces(change: ColumnConsistencyChange) -> str:
    sides = []
    for column in (change.original, change.cleaned):
        measured = column is not None and column.formatting.measured
        sides.append(f"{column.extra_space_cells:,}" if measured else ABSENT)
    return " → ".join(sides)


def _note(before: ColumnCheck | None, after: ColumnCheck | None) -> str:
    parts = [
        f"{name}: {check.reason}"
        for name, check in zip(NAMES, (before, after), strict=True)
        if check is not None and not check.measured and check.reason
    ]
    return " ".join(parts)


def reasons_by_check(change: ColumnConsistencyChange) -> str:
    """Why each check did not measure the column, named by check (for a column neither
    check measured). A reason shared by both datasets is given once; otherwise each
    dataset is named. A dataset without the column gives no reason."""
    parts = []
    for metric in ConsistencyMetric:
        sides = [
            (name, check.reason)
            for name, check in zip(
                NAMES, (change.side(metric, False), change.side(metric, True)), strict=True
            )
            if check is not None and not check.measured and check.reason
        ]
        if not sides:
            continue
        if len(sides) == 2 and sides[0][1] == sides[1][1]:
            text = sides[0][1]
        else:
            text = " ".join(f"{name}: {reason}" for name, reason in sides)
        parts.append(f"{metric.check_label}: {text}")
    return " ".join(parts)
