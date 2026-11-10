"""Quality page (PRODUCT_SPEC.md, section 6). Functionality arrives in Phase 3."""

from typing import Final

import streamlit as st

from state import session_manager
from ui import components

TITLE: Final = "Quality"
ICON: Final = ":material/fact_check:"
URL_PATH: Final = "quality"
DESCRIPTION: Final = "Detect data quality issues and validate the dataset against your own rules."

PLANNED_CAPABILITIES: Final = (
    "Six automatic checks: missing values, exact duplicate rows, mixed data types, "
    "inconsistent text formatting, IQR numeric outliers, and completely empty columns.",
    "Custom rules: Required, Unique, Range, Allowed Values, Date, and Text.",
    "Rule results reported as Checked, Passed, Failed, or Not Evaluated.",
    "Findings that distinguish the number of issues from affected rows and cells.",
    "Results tied to the dataset and version they were produced from.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if not session_manager.has_active_dataset(st.session_state):
        components.dataset_required(TITLE)
    components.not_yet_available(
        feature="Quality checks and custom rules",
        phase=3,
        explanation="Automatic checks and custom rules are scheduled for Phase 3.",
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
