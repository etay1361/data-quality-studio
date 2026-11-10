"""Cleaning page (PRODUCT_SPEC.md, section 7). Functionality arrives in Phase 4."""

from typing import Final

import streamlit as st

from state import session_manager
from ui import components

TITLE: Final = "Cleaning"
ICON: Final = ":material/cleaning_services:"
URL_PATH: Final = "cleaning"
DESCRIPTION: Final = "Apply controlled, reversible cleaning operations to the Cleaned dataset."

PLANNED_CAPABILITIES: Final = (
    "Missing-value handling, duplicate removal, text trimming and case normalization, "
    "type conversion, value replacement, and column renaming or deletion.",
    "A Configure → Validate → Preview → Confirm & Apply workflow for every operation.",
    "An applied-step history with confirmed revert and reset.",
    "The Original dataset always remains unchanged.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if not session_manager.has_active_dataset(st.session_state):
        components.dataset_required(TITLE)
    components.not_yet_available(
        feature="Data cleaning",
        phase=4,
        explanation="Cleaning operations and the cleaning history are scheduled for Phase 4.",
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
