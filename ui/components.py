"""Reusable presentation components (DESIGN_SYSTEM.md, sections 6 and 11).

Components receive everything they display as explicit arguments and do not read
or mutate session state.

Untrusted text. File names, worksheet names, and column names come from user files.
Never interpolate them into Markdown directly; wrap them with ``inline_code`` (which
Streamlit renders literally) or show them in a dataframe, which renders plain text.
"""

import math
import re
from collections.abc import Sequence

import pandas as pd
import streamlit as st

from core.common.data_types import DatasetSource
from ui.styles import STATUS_BADGE_COLORS

# Cleaned is listed first because it is the default (PRODUCT_SPEC.md, sections 5 and 6).
SOURCE_OPTIONS = (DatasetSource.CLEANED, DatasetSource.ORIGINAL)

_BACKTICK_RUN = re.compile(r"`+")


def inline_code(text: str) -> str:
    """Return Markdown that displays ``text`` literally, as inline code.

    Inside a code span, Markdown, HTML, LaTeX, emoji shortcodes, and Streamlit
    directives are not interpreted. The fence is longer than any backtick run in the
    text, and one space of padding on each side is removed again by the Markdown
    renderer, so leading and trailing spaces in the text are preserved.
    """
    flat = " ".join(str(text).splitlines())  # a code span cannot contain line breaks
    longest = max((len(run) for run in _BACKTICK_RUN.findall(flat)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {flat} {fence}"


_MARKDOWN_PUNCTUATION = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>$~:\"'&=^%@,;?/])")


def literal(text: object) -> str:
    """Return Markdown that displays ``text`` as plain text inside normal prose.

    Every ASCII punctuation character is backslash-escaped (CommonMark), so links,
    emphasis, HTML, LaTeX, emoji shortcodes, and Streamlit directives such as
    ``:red[...]`` or ``:material/icon:`` are not interpreted. Line breaks become spaces.
    """
    flat = " ".join(str(text).splitlines())
    return _MARKDOWN_PUNCTUATION.sub(r"\\\1", flat)


def format_file_size(size_bytes: int) -> str:
    """Format a byte count for display, using 1 KB = 1,024 bytes."""
    if size_bytes < 1024:
        return f"{size_bytes:,} bytes"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:,.1f} KB"
    return f"{size_bytes / (1024 * 1024):,.1f} MB"


def format_number(value: float | int | None, *, decimals: int = 4) -> str:
    """Format a statistic for display: thousands separators, at most ``decimals`` decimals."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")


def display_frame(data: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of ``data`` that Streamlit can display without type errors.

    Columns that hold a mix of Python types (for example numbers and text from one
    worksheet column) are shown as text. Missing values stay missing. The managed data
    is not changed.
    """
    shown = data.copy(deep=False)
    for index, dtype in enumerate(shown.dtypes):
        if pd.api.types.is_object_dtype(dtype):
            column = shown.iloc[:, index]
            shown.isetitem(index, column.astype(str).where(column.notna(), None))
    return shown


def page_header(title: str, description: str) -> None:
    """Render a page title with a short supporting description."""
    st.title(title)
    st.caption(description)


def dataset_source_selector(*, key: str) -> DatasetSource:
    """Choose Cleaned (the default) or Original for read-only analysis."""
    return st.radio(
        "Dataset",
        options=SOURCE_OPTIONS,
        format_func=lambda source: source.label,
        key=key,
        horizontal=True,
        help="Cleaned is the current working dataset. Original is the data as imported.",
    )


def source_caption(label: str, row_count: int, column_count: int) -> None:
    """Identify the dataset and version that the results below were computed from."""
    st.caption(f"Showing **{label}** · {row_count:,} rows × {column_count:,} columns")


def not_yet_available(feature: str, phase: int, explanation: str) -> None:
    """Explain that a feature is planned but not implemented in this build.

    Follows the empty-state pattern: what is missing, why, and what happens next.
    """
    with st.container(border=True):
        st.badge(
            f"Planned · Phase {phase}",
            icon=":material/schedule:",
            color=STATUS_BADGE_COLORS["info"],
        )
        st.markdown(f"**{feature}** — not available in this build.")
        st.markdown(explanation)


def dataset_required(page_name: str) -> None:
    """Explain that a page needs an imported dataset before it can be used."""
    with st.container(border=True):
        st.badge(
            "No dataset loaded",
            icon=":material/dataset:",
            color=STATUS_BADGE_COLORS["neutral"],
        )
        st.markdown(
            f"{page_name} works on an imported dataset. "
            "Import a CSV or XLSX file, or load the sample dataset, on the **Import** page."
        )


def planned_capabilities(items: Sequence[str]) -> None:
    """List the capabilities a page will provide, clearly labelled as planned."""
    st.subheader("Planned capabilities")
    st.markdown("\n".join(f"- {item}" for item in items))
