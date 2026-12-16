"""Application entry point: page configuration, navigation, and session setup.

Business logic does not belong here (ARCHITECTURE.md, section 4.1).
Run with: streamlit run app.py
"""

import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import streamlit as st

from state import dataset_manager, session_manager
from ui import sidebar
from views import (
    analysis_page,
    cleaning_page,
    export_page,
    home_page,
    import_page,
    profiling_page,
    quality_page,
)

# Navigation order follows PRODUCT_SPEC.md, section 3: Home, then the six workflow stages.
PAGE_MODULES: Sequence[ModuleType] = (
    home_page,
    import_page,
    profiling_page,
    quality_page,
    cleaning_page,
    analysis_page,
    export_page,
)

PROJECT_ROOT = Path(__file__).resolve().parent
APP_PACKAGES = ("core", "state", "ui", "views")
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging() -> None:
    """Send the application's warnings and errors, and the chart images' timings, to the
    server log (stderr), once per process (Milestone 6.6). Messages carry no user data
    (``core.common.diagnostics``); other libraries keep their own settings."""
    handler_name = "dqs"
    for package in APP_PACKAGES:
        logger = logging.getLogger(package)
        if not any(h.get_name() == handler_name for h in logger.handlers):
            handler = logging.StreamHandler(sys.stderr)
            handler.set_name(handler_name)
            handler.setFormatter(logging.Formatter(LOG_FORMAT))
            logger.addHandler(handler)
            logger.setLevel(logging.WARNING)  # propagates as usual (test log capture)
    logging.getLogger("core.exporting.chart_export").setLevel(logging.INFO)  # timings


def page_script(module: ModuleType) -> str:
    """Return a page module's script path relative to the project root."""
    return Path(module.__file__).resolve().relative_to(PROJECT_ROOT).as_posix()


def build_pages() -> list[st.Page]:
    """Create the seven navigation pages. Home is the default page."""
    return [
        st.Page(
            page_script(module),
            title=module.TITLE,
            icon=module.ICON,
            url_path=module.URL_PATH or None,
            default=module is home_page,
        )
        for module in PAGE_MODULES
    ]


def main() -> None:
    configure_logging()
    st.set_page_config(
        page_title=sidebar.APP_NAME,
        page_icon=":material/insights:",
        layout="wide",
        # "auto" keeps the sidebar open on desktop but collapsed on small screens,
        # where an expanded sidebar would cover most of the page.
        initial_sidebar_state="auto",
    )
    session_manager.initialize_session(st.session_state)
    navigation = st.navigation(build_pages(), position="sidebar")
    metadata = dataset_manager.get_metadata(st.session_state)
    sidebar.render_sidebar(
        has_active_dataset=session_manager.has_active_dataset(st.session_state),
        dataset_name=metadata.source_name if metadata else None,
    )
    navigation.run()


# Streamlit runs this file as __main__; importing it (for example in tests) has no side effects.
if __name__ == "__main__":
    main()
