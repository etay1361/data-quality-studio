"""Analysis page (PRODUCT_SPEC.md, sections 8 and 9). Functionality arrives in Phase 5."""

from typing import Final

import streamlit as st

from state import session_manager
from ui import components

TITLE: Final = "Analysis"
ICON: Final = ":material/analytics:"
URL_PATH: Final = "analysis"
DESCRIPTION: Final = "Filter, aggregate, enrich, and visualize the data."

PLANNED_CAPABILITIES: Final = (
    "Five work areas: Filters & Sorting, Group By & Aggregations, Calculated Columns, "
    "Trend Analysis, and Visualizations.",
    "Six chart types: Bar, Line, Scatter, Histogram, Box, and Donut.",
    "Saved tables and charts that keep historical snapshots and are marked Outdated "
    "when their source changes.",
    "Quick CSV/XLSX export of the current table result.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if not session_manager.has_active_dataset(st.session_state):
        components.dataset_required(TITLE)
    components.not_yet_available(
        feature="Analysis and visualizations",
        phase=5,
        explanation="The analysis work areas and charts are scheduled for Phase 5.",
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
