"""Profiling page (PRODUCT_SPEC.md, section 5). Functionality arrives in Phase 3."""

from typing import Final

import streamlit as st

from state import session_manager
from ui import components

TITLE: Final = "Profiling"
ICON: Final = ":material/query_stats:"
URL_PATH: Final = "profiling"
DESCRIPTION: Final = "Understand the structure and content of the active dataset."

PLANNED_CAPABILITIES: Final = (
    "Dataset overview: row and column counts, missing values, exact duplicate rows, "
    "and a column data-type summary.",
    "Column profiles: inferred type, missing values, unique values, numeric statistics, "
    "top five categorical values, and date ranges.",
    "A searchable, sortable column overview with individual column details.",
    "Profiles of the current Cleaned dataset by default, with an explicit switch to Original.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if not session_manager.has_active_dataset(st.session_state):
        components.dataset_required(TITLE)
    components.not_yet_available(
        feature="Dataset profiling",
        phase=3,
        explanation="Profiling is scheduled for Phase 3 of the development plan.",
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
