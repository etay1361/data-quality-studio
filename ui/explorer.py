"""Dataset Explorer: browse a dataset page by page, read-only (Import and Cleaning).

The pages decide which dataset is shown; this module only displays it. It never reads
session data by itself: the caller passes the dataset's label and size and a function
that returns an isolated copy of a range of rows (``SourceData.rows``), so only the rows
of the visible page are ever read, copied, or rendered.

Rows are numbered by position, from 1, continuously across pages, in a Row column made
from the table's index: the dataset's own columns and values are never changed, and a
dataset column that is itself called "Row" keeps its name (the position column is then
labelled differently). Values are shown as ``components.display_frame`` shows them
everywhere else: mixed-type columns as text, nothing rounded or converted.

Pagination state is the first visible row, kept under ``position_key`` (a plain value,
which the caller scopes to the dataset). The page is derived from it, so changing the
page size keeps the first visible row on screen and a smaller dataset (after rows were
removed) lands on its last page. The page widget's key includes the page size and the
number of pages, so a change in either creates a fresh widget starting at the corrected
page; no widget value is ever written by code. Widget keys start with ``key``, which the
caller makes unique per page and dataset, so widgets never carry over to another one.
"""

from collections.abc import Callable, Collection
from typing import Final

import pandas as pd
import streamlit as st

from ui import components
from ui.profiling import page_bounds, page_count

TITLE: Final = "Dataset Explorer"
PAGE_SIZES: Final = (5, 10, 20, 50, 100)
DEFAULT_PAGE_SIZE: Final = 10
ROW_LABEL: Final = "Row"


def section(key: str):
    """The collapsible container of an explorer, open by default."""
    return st.expander(TITLE, expanded=True, key=f"{key}.section", icon=":material/table_view:")


def page_for_row(first_row: int, total: int, size: int) -> int:
    """The 1-based page that shows ``first_row`` (0-based), clamped to the valid pages."""
    return min(max(1, first_row // size + 1), page_count(total, size))


def position_label(columns: Collection[object]) -> str:
    """The position column's label: "Row", unless the dataset has a column of that name."""
    names = {str(name) for name in columns}
    label = ROW_LABEL
    while label in names:
        label = "Row position" if label == ROW_LABEL else f"{label} #"
    return label


def page_frame(rows: pd.DataFrame, start: int) -> pd.DataFrame:
    """``rows`` ready to display, indexed by 1-based position (``rows`` is not changed)."""
    shown = components.display_frame(rows)  # a copy: its index can be replaced
    shown.index = pd.RangeIndex(start + 1, start + 1 + len(shown))
    return shown


def dataset_explorer(
    *,
    label: str,
    row_count: int,
    column_count: int,
    read_rows: Callable[[int, int], pd.DataFrame],
    key: str,
    position_key: str,
) -> None:
    """Show one page of a dataset with its size, the rows shown, and page controls."""
    components.source_caption(label, row_count, column_count)
    if column_count == 0:
        st.info("This dataset has no columns, so there is nothing to show.", icon=":material/info:")
        return
    size = st.segmented_control(
        "Rows per page",
        PAGE_SIZES,
        default=DEFAULT_PAGE_SIZE,
        required=True,
        key=f"{key}.size",
    )
    size = size or DEFAULT_PAGE_SIZE
    pages = page_count(row_count, size)
    page = page_for_row(st.session_state.get(position_key, 0), row_count, size)
    table = st.container()
    if pages > 1:
        page = st.pagination(pages, default=page, key=f"{key}.page.{size}.{pages}")
    start, end = page_bounds(row_count, page, size)
    st.session_state[position_key] = start
    rows = read_rows(start, end)
    with table:
        if row_count == 0:
            st.caption("No rows.")
        else:
            st.caption(f"Rows {start + 1:,}–{end:,} of {row_count:,}")
        st.dataframe(
            page_frame(rows, start),
            column_config={"_index": st.column_config.Column(position_label(rows.columns))},
        )
