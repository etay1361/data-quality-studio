"""Duplicates and Structure dimensions of Quality Impact (PRODUCT_SPEC.md, section 7).

Both are whole-dataset views. Duplicates compares whole rows (every column equal,
missing equals missing): there is no per-column duplicate measure. Structure compares
row and column counts and every column's name and stored type; columns are matched by
exact name, and a column whose type changed is one change, never removed plus added.
Neither is a quality score: structural changes are neutral, and fewer duplicates can
also come from removing rows or columns.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.impact_types import ColumnChange, ColumnStructureChange, DuplicateCounts
from ui import charts
from ui.impact import ABSENT, ABSENT_TEXT, NAMES, change_text, comparison_card, plural

DUPLICATE_MEASURES: Final = (
    (
        "Repeated rows",
        "Rows that repeat an earlier identical row: removing duplicates deletes these.",
    ),
    ("Duplicate groups", "Sets of two or more identical rows."),
    ("Rows in duplicate groups", "Every row of those sets, first occurrences included."),
)
MORE_DUPLICATES: Final = (
    "rows became identical, for example after trimming, changing case, filling, or "
    "deleting a column."
)
FEWER_DUPLICATES: Final = (
    "removed, or no longer identical. Removing rows or columns can also change this."
)


# --- Duplicates ----------------------------------------------------------------------


def duplicate_values(counts: DuplicateCounts) -> tuple[int, int, int]:
    """Repeated rows, groups, and rows in groups, in ``DUPLICATE_MEASURES`` order."""
    return counts.repeated_rows, counts.groups, counts.rows_in_groups


def duplicate_table(original: DuplicateCounts, cleaned: DuplicateCounts) -> pd.DataFrame:
    rows = [
        (label, f"{before:,}", f"{after:,}", _signed(after - before))
        for (label, _), before, after in zip(
            DUPLICATE_MEASURES, duplicate_values(original), duplicate_values(cleaned), strict=True
        )
    ]
    return pd.DataFrame(rows, columns=["Measure", "Original", "Cleaned", "Difference"])


def duplicates(original: DuplicateCounts, cleaned: DuplicateCounts) -> None:
    before, after = duplicate_values(original), duplicate_values(cleaned)
    for column, (label, meaning), old, new in zip(
        st.columns(len(DUPLICATE_MEASURES)), DUPLICATE_MEASURES, before, after, strict=True
    ):
        word = "group" if label == "Duplicate groups" else "row"
        comparison_card(
            column,
            label,
            old,
            new,
            meaning,
            change_text(new - old, word, fewer=FEWER_DUPLICATES, more=MORE_DUPLICATES),
        )
    if not any(before) and not any(after):
        st.info("Neither dataset has duplicate rows.", icon=":material/info:")
    else:
        figure = charts.paired_bar_chart(
            [label for label, _ in DUPLICATE_MEASURES],
            before,
            after,
            names=NAMES,
            value_title="Rows or groups",
            absent_text=ABSENT_TEXT,
        )
        charts.show(
            figure,
            alt="Bar chart of duplicate rows and groups in Original and in Cleaned.",
            key="cleaning.impact.duplicates_chart",
        )
    st.dataframe(duplicate_table(original, cleaned), hide_index=True)
    st.caption(
        "Whole rows are compared: every column must be equal, and missing equals "
        "missing. There is no per-column duplicate measure. Counts follow Profiling."
    )


# --- Structure -----------------------------------------------------------------------


def change_counts(changes: Sequence[ColumnStructureChange]) -> dict[ColumnChange, int]:
    """How many columns have each status (every status listed, in order)."""
    counts = dict.fromkeys(ColumnChange, 0)
    for change in changes:
        counts[change.change] += 1
    return counts


def structure_table(changes: Sequence[ColumnStructureChange]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            (
                change.name,
                change.original_type or ABSENT,
                change.cleaned_type or ABSENT,
                change.change.value,
            )
            for change in changes
        ],
        columns=["Column", "Original type", "Cleaned type", "Status"],
    )


def structure(
    changes: Sequence[ColumnStructureChange],
    rows: tuple[int, int],
    columns: tuple[int, int],
) -> None:
    counts = change_counts(changes)
    cards = st.columns(5)
    comparison_card(
        cards[0],
        "Rows",
        *rows,
        change_text(rows[1] - rows[0], "row", fewer="removed.", more="added."),
    )
    comparison_card(
        cards[1],
        "Columns",
        *columns,
        change_text(columns[1] - columns[0], "column", fewer="removed.", more="added."),
    )
    for card, (label, status, meaning) in zip(
        cards[2:],
        (
            ("Columns removed", ColumnChange.NOT_IN_CLEANED, "Deleted, or renamed."),
            ("Columns added", ColumnChange.ONLY_IN_CLEANED, "New names, for example renamed."),
            ("Type changed", ColumnChange.TYPE_CHANGED, "Same name, another stored type."),
        ),
        strict=True,
    ):
        card.metric(label, f"{counts[status]:,}", border=True)
        card.caption(meaning)
    shown = [(status, count) for status, count in counts.items() if count]
    if shown:
        total = sum(count for _, count in shown)
        figure = charts.ranked_bar_chart(
            [status.value for status, _ in shown],
            [count for _, count in shown],
            [100 * count / total for _, count in shown],
            category_title="Column status",
        )
        charts.show(
            figure,
            alt="Bar chart of columns by status: unchanged, type changed, not in Cleaned, "
            "only in Cleaned.",
            key="cleaning.impact.structure_chart",
        )
        st.caption(
            f"{total:,} column {plural(total, 'name')} in Original or Cleaned, by status; "
            "hover a bar for its exact count."
        )
    with st.expander(f"All columns ({len(changes):,})"):
        st.dataframe(structure_table(changes), hide_index=True)
    st.caption(
        "Columns are matched by exact name: a renamed column appears as Not in Cleaned and "
        "Only in Cleaned. A changed type is one change. Types are the stored (pandas) "
        f'types; "{ABSENT}" means the column does not exist there. Changes of structure are '
        "neither better nor worse in themselves."
    )


def _signed(value: int) -> str:
    return f"{value:+,}" if value else "0"
