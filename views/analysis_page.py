"""Analysis page (PRODUCT_SPEC.md, sections 8 and 9).

The page-wide primary source (Cleaned by default; Original, the Enriched workspace, or
a saved table) with its context, the five work areas as collapsible sections, and the
saved results. Each work area has its own view (``views.analysis_*``), which shows its
latest result with its input and status. All state changes go through ``state.workspace_manager``.

Widget keys include the dataset ID, so another dataset starts with Cleaned selected; a
selected saved table that no longer exists falls back to Cleaned.
"""

from typing import Final

import streamlit as st

from core.common.analysis_types import SourceRef, WorkArea
from state import dataset_manager, session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components
from views import (
    analysis_calculated,
    analysis_filters,
    analysis_group_by,
    analysis_trends,
    analysis_visualizations,
)

TITLE: Final = "Analysis"
ICON: Final = ":material/analytics:"
URL_PATH: Final = "analysis"
DESCRIPTION: Final = "Filter, aggregate, enrich, and visualize the data."
KEY_PREFIX: Final = "analysis"


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    store = st.session_state
    if not session_manager.has_active_dataset(store):
        components.dataset_required(TITLE)
        return
    key = f"{KEY_PREFIX}.{dataset_manager.get_metadata(store).dataset_id}"
    selected = _render_source(store, key)
    for area in WorkArea:
        with st.expander(area.label, key=f"{key}.area.{area.value}"):
            _render_area(store, area, selected, key)
    st.subheader("Saved results")
    _render_saved(store)


def _render_source(store, key: str) -> SourceRef:
    st.subheader("Source")
    options = workspace_manager.list_sources(store)
    refs = [option.ref for option in options]
    labels = {option.ref: option.label for option in options}
    source_key = f"{key}.source"
    if source_key in st.session_state and st.session_state[source_key] not in refs:
        st.session_state[source_key] = SourceRef.cleaned()  # its saved table was deleted
    selected = st.selectbox(
        "Analysis source",
        refs,
        format_func=labels.get,
        key=source_key,
        help="Cleaned is the default. Analysis never changes Original or Cleaned.",
    )
    summary = workspace_manager.describe_source(store, selected)
    status = workspace_manager.freshness(store, summary.provenance)
    analysis_ui.source_context(summary.label, summary.rows, summary.columns, status)
    return selected


def _render_area(store, area: WorkArea, selected: SourceRef, key: str) -> None:
    analysis_ui.work_area_intro(area)
    views = {
        WorkArea.FILTERS: analysis_filters,
        WorkArea.GROUP_BY: analysis_group_by,
        WorkArea.CALCULATED_COLUMNS: analysis_calculated,
        WorkArea.TRENDS: analysis_trends,
        WorkArea.VISUALIZATIONS: analysis_visualizations,
    }
    views[area].render(store, selected, key)


def _render_saved(store) -> None:
    artifacts = workspace_manager.list_artifact_summaries(store)  # no data is copied
    statuses = [workspace_manager.freshness(store, a.provenance) for a in artifacts]
    sources = [workspace_manager.provenance_label(a.provenance) for a in artifacts]
    analysis_ui.saved_results(artifacts, statuses, sources)


if __name__ == "__main__":
    render()
