"""Reusable presentation components (DESIGN_SYSTEM.md, sections 6 and 11).

Components receive everything they display as explicit arguments and do not read
or mutate session state.
"""

from collections.abc import Sequence

import streamlit as st

from ui.styles import STATUS_BADGE_COLORS


def page_header(title: str, description: str) -> None:
    """Render a page title with a short supporting description."""
    st.title(title)
    st.caption(description)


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
            "Import a CSV or XLSX file on the **Import** page once dataset import is available."
        )


def planned_capabilities(items: Sequence[str]) -> None:
    """List the capabilities a page will provide, clearly labelled as planned."""
    st.subheader("Planned capabilities")
    st.markdown("\n".join(f"- {item}" for item in items))
