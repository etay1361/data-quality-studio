"""Sidebar content shown below the native page navigation (DESIGN_SYSTEM.md, section 5)."""

import streamlit as st

from core.common.version import APP_NAME, VERSION_LABEL
from ui.components import inline_code
from ui.styles import STATUS_BADGE_COLORS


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
        st.caption(VERSION_LABEL)
