"""Profiling page (PRODUCT_SPEC.md, section 5; DESIGN_SYSTEM.md, section 12).

Profiles the selected dataset (Cleaned by default, or Original) automatically. Results
are cached per dataset identity, source, and version under a dataset-scoped session
key, so they are computed once per version and cleared when the dataset is replaced.
Profiling reads a copy of the data and never changes Original or Cleaned.
"""

import logging
from typing import Final

import streamlit as st

from core.common.data_types import DatasetProfile
from core.common.diagnostics import log_failure
from core.profiling import profiler
from state import dataset_manager, session_manager
from state.dataset_manager import SourceData
from ui import components
from ui import profiling as profiling_ui

TITLE: Final = "Profiling"
ICON: Final = ":material/query_stats:"
URL_PATH: Final = "profiling"
DESCRIPTION: Final = "Understand the structure and content of the active dataset."

SOURCE_KEY: Final = "profiling.source"
SEARCH_KEY: Final = "profiling.search"
CACHE_KEY: Final = session_manager.dataset_scoped_key("profiling.cache")

logger = logging.getLogger(__name__)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if dataset_manager.get_metadata(st.session_state) is None:
        components.dataset_required(TITLE)
        return

    source = components.dataset_source_selector(key=SOURCE_KEY)
    selected = dataset_manager.get_source(st.session_state, source)
    components.source_caption(selected.label, len(selected.data), len(selected.data.columns))

    profile = _profile(selected)
    if profile is None:
        return

    st.subheader("Overview")
    profiling_ui.overview(profile)

    st.subheader("Column overview")
    query = st.text_input(
        "Search columns",
        key=SEARCH_KEY,
        placeholder="Filter by column name",
        help="Shows columns whose name contains the text. Sort by clicking a column header.",
    )
    visible = profiling_ui.filter_columns(profile.columns, query)
    st.caption(f"Showing {len(visible):,} of {len(profile.columns):,} columns.")
    if visible:
        profiling_ui.column_overview(visible)
    else:
        st.markdown("No column name contains that text.")

    st.subheader("Column details")
    if not profile.columns:
        st.markdown("The dataset has no columns.")
        return
    scope = f"{selected.dataset_id}.{selected.source}.{selected.version}"
    position = st.selectbox(
        "Column",
        options=range(len(profile.columns)),
        format_func=lambda index: _column_option(profile, index),
        key=f"profiling.column.{scope}",
        help="Choose a column to see its statistics and distribution.",
    )
    profiling_ui.column_details(
        profile.columns[position], key=f"profiling.details.{scope}.{position}"
    )


def _profile(selected: SourceData) -> DatasetProfile | None:
    """Return the cached profile for this dataset, source, and version, computing it once."""
    cache = st.session_state.setdefault(CACHE_KEY, {})
    key = (selected.dataset_id, selected.source, selected.version)
    entry = cache.get(selected.source)
    if entry is not None and entry[0] == key:
        return entry[1]
    try:
        with st.spinner(f"Profiling {selected.label}…"):
            profile = profiler.profile_dataset(selected.data)
    except Exception as error:  # an unexpected failure must not crash the page
        log_failure(logger, "Profiling failed for %s", selected.label, error=error)
        st.error(
            "Profiling failed because of an unexpected error. The dataset was not changed.",
            icon=":material/error:",
        )
        return None
    cache[selected.source] = (key, profile)
    return profile


def _column_option(profile: DatasetProfile, index: int) -> str:
    column = profile.columns[index]
    return f"{column.position}. {column.name} — {column.semantic.label}"


if __name__ == "__main__":
    render()
