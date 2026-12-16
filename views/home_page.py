"""Home page (Version 1.1.0): what the studio is, the product walkthrough, and the way into
the six-stage workflow.

Home is the default landing page. It is not a data-processing stage: it needs no dataset,
changes no managed state, and leaves the workflow pages exactly as they were.

- **Get Started** opens Import.
- **Try Sample Dataset** opens Import with the sample chosen as the source
  (``import_page.select_sample_source``). The sample is read and imported only after the
  user confirms there, so the Import page's preview, confirmation, and
  replace-the-active-dataset safeguards all apply. Home never loads data itself.

The walkthrough is the official YouTube video, embedded with Streamlit's native video
element (no autoplay; YouTube's own controls and fullscreen). A visible link opens it on
YouTube, and nothing else on the page depends on it, so Home stays usable when YouTube is
unavailable or blocked. Loading Home makes the visitor's browser contact YouTube
(docs/LIMITS_AND_PRIVACY.md).
"""

from pathlib import Path
from typing import Final

import streamlit as st

from core.common.chart_types import ChartType
from core.common.version import APP_NAME, VERIFIED_TESTS_PASSED
from state import dataset_manager
from ui import components
from views import (
    analysis_page,
    cleaning_builder,
    cleaning_page,
    export_page,
    import_page,
    profiling_page,
    quality_page,
)

TITLE: Final = "Home"
ICON: Final = ":material/home:"
# Home is the default page; Streamlit always serves the default page at the root URL.
URL_PATH: Final = ""
DESCRIPTION: Final = "What the studio does, a walkthrough, and where to start."

HEADLINE: Final = "From Raw Data to Trusted Insights."
TAGLINE: Final = (
    "Profile, validate, clean, analyze and visualize your data — all in one integrated workspace."
)
GET_STARTED: Final = "Get Started"
TRY_SAMPLE: Final = "Try Sample Dataset"
GET_STARTED_KEY: Final = "home.get_started"
TRY_SAMPLE_KEY: Final = "home.try_sample"

# The official product walkthrough (owner-approved). It shows the released 1.0.0 interface.
VIDEO_ID: Final = "FFuIBNGJGZ8"
VIDEO_URL: Final = f"https://www.youtube.com/watch?v={VIDEO_ID}"
WALKTHROUGH_VERSION: Final = "1.0.0"
VIDEO_LABEL: Final = "Product Walkthrough · 6 min"
# Wide enough to read the app inside the video; narrower screens use their full width.
VIDEO_MAX_WIDTH_PX: Final = 880

REPOSITORY_URL: Final = "https://github.com/etay1361/data-quality-studio"
DOCUMENTATION_URL: Final = f"{REPOSITORY_URL}#documentation"  # the README's documentation index
DEVELOPER: Final = "Itay Nahum"

# The six workflow stages, in navigation order, with each page's own icon and title.
WORKFLOW: Final = (
    (import_page, "Load CSV and Excel datasets."),
    (profiling_page, "Understand dataset structure and distributions."),
    (quality_page, "Identify data quality issues and validate rules."),
    (cleaning_page, "Preview and apply reversible transformations."),
    (analysis_page, "Explore, aggregate and visualize your data."),
    (export_page, "Export datasets, charts and professional reports."),
)
WORKFLOW_COLUMNS: Final = 3


def page_path(module: object) -> str:
    """The script path ``st.switch_page`` expects for a page module (relative to app.py)."""
    return f"views/{Path(module.__file__).name}"


def product_metrics() -> tuple[tuple[str, str], ...]:
    """Value and label of each product metric, read from the implementation itself."""
    return (
        (str(len(cleaning_builder.CATALOG)), "Cleaning actions"),
        (str(len(ChartType)), "Chart types"),
        (f"{VERIFIED_TESTS_PASSED:,}", "Tests passed"),
    )


def walkthrough_note() -> str:
    return (
        f"This walkthrough demonstrates version {WALKTHROUGH_VERSION}. "
        "The current version includes a new Home page."
    )


def render() -> None:
    _render_hero()
    st.space("medium")
    _render_walkthrough()
    st.space("medium")
    _render_workflow()
    st.space("small")
    _render_metrics()
    _render_footer()


def _render_hero() -> None:
    st.markdown(f":blue[**{APP_NAME.upper()}**]")
    st.title(HEADLINE)
    st.markdown(TAGLINE)
    with st.container(horizontal=True, gap="small"):
        get_started = st.button(
            GET_STARTED, key=GET_STARTED_KEY, type="primary", icon=import_page.ICON
        )
        try_sample = st.button(TRY_SAMPLE, key=TRY_SAMPLE_KEY, icon=":material/dataset:")
    active = dataset_manager.get_metadata(st.session_state)
    if active is not None:
        st.caption(
            f"A dataset is loaded ({components.inline_code(active.source_name)}). "
            "The sample replaces it only if you confirm the replacement on the Import page."
        )
    if get_started:
        st.switch_page(page_path(import_page))
    if try_sample:
        import_page.select_sample_source()
        st.switch_page(page_path(import_page))


def _render_walkthrough() -> None:
    st.header("See the Studio in Action")
    st.markdown(
        "Watch the complete walkthrough and discover how to turn raw datasets into "
        "meaningful, reliable results."
    )
    st.caption(VIDEO_LABEL)
    st.video(VIDEO_URL, width=VIDEO_MAX_WIDTH_PX)
    st.markdown(f"[:material/open_in_new: Watch on YouTube]({VIDEO_URL})")
    st.caption(walkthrough_note())


def _render_workflow() -> None:
    st.header("One Complete Data Workflow")
    for start in range(0, len(WORKFLOW), WORKFLOW_COLUMNS):
        row = WORKFLOW[start : start + WORKFLOW_COLUMNS]
        for column, (module, description) in zip(st.columns(WORKFLOW_COLUMNS), row, strict=True):
            with column, st.container(border=True, height="stretch"):
                st.markdown(f"{module.ICON} **{module.TITLE}**")
                st.caption(description)


def _render_metrics() -> None:
    with st.container(horizontal=True, gap="small"):
        for value, label in product_metrics():
            st.metric(label, value, border=True)


def _render_footer() -> None:
    st.divider()
    st.caption(f"Developed by {DEVELOPER}")
    st.markdown(
        f"[:material/code: GitHub repository]({REPOSITORY_URL}) · "
        f"[:material/menu_book: Documentation]({DOCUMENTATION_URL})"
    )


if __name__ == "__main__":
    render()
