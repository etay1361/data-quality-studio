"""Export page (PRODUCT_SPEC.md, section 10). Functionality arrives in Phase 6."""

from typing import Final

import streamlit as st

from state import session_manager
from ui import components

TITLE: Final = "Export"
ICON: Final = ":material/download:"
URL_PATH: Final = "export"
DESCRIPTION: Final = "Download datasets, saved results, charts, and the quality report."

PLANNED_CAPABILITIES: Final = (
    "Original, Cleaned, Enriched, and saved analysis tables as CSV or XLSX.",
    "Saved charts as PNG, and underlying chart data as CSV or XLSX.",
    "A PDF quality report with seven selectable sections.",
    "Clear warnings when an export contains an Outdated artifact.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if not session_manager.has_active_dataset(st.session_state):
        components.dataset_required(TITLE)
    components.not_yet_available(
        feature="Export",
        phase=6,
        explanation="Dataset, chart, and report exports are scheduled for Phase 6.",
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
