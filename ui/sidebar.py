"""Sidebar content shown below the native page navigation (DESIGN_SYSTEM.md, section 5)."""

import streamlit as st

from ui.components import inline_code
from ui.styles import STATUS_BADGE_COLORS

APP_NAME = "Data Quality & Analysis Studio"
BUILD_LABEL = "Development build · Phase 6 Export & Deployment"


def render_sidebar(*, has_active_dataset: bool, dataset_name: str | None = None) -> None:
    """Render the application identity and the active dataset status."""
    with st.sidebar:
        st.markdown(f"**{APP_NAME}**")
        if has_active_dataset:
            st.badge(
                "Dataset loaded",
                icon=":material/dataset:",
                color=STATUS_BADGE_COLORS["success"],
            )
            if dataset_name:
                st.markdown(inline_code(dataset_name))
        else:
            st.badge(
                "No dataset loaded",
                icon=":material/dataset:",
                color=STATUS_BADGE_COLORS["neutral"],
            )
        st.caption(BUILD_LABEL)
