"""End-to-end checks of the application shell using Streamlit's AppTest harness."""

from collections.abc import Callable

import pytest
from streamlit.testing.v1 import AppTest

from state import session_manager

# (page script, title, planned phase) per DEVELOPMENT_PLAN.md.
PAGES = [
    ("pages/import_page.py", "Import", 2),
    ("pages/profiling_page.py", "Profiling", 3),
    ("pages/quality_page.py", "Quality", 3),
    ("pages/cleaning_page.py", "Cleaning", 4),
    ("pages/analysis_page.py", "Analysis", 5),
    ("pages/export_page.py", "Export", 6),
]
DATASET_PAGES = [page for page in PAGES if page[1] != "Import"]


def main_markdown(app: AppTest) -> str:
    return "\n".join(element.value for element in app.main.markdown)


def sidebar_markdown(app: AppTest) -> str:
    return "\n".join(element.value for element in app.sidebar.markdown)


def open_page(app: AppTest, script: str) -> AppTest:
    app.run()
    app.switch_page(script)
    app.run()
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def test_app_starts_on_import_page(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert not app.exception
    assert [title.value for title in app.title] == ["Import"]


def test_sidebar_shows_identity_and_empty_dataset_status(
    make_app: Callable[[], AppTest],
) -> None:
    app = make_app().run()
    sidebar = sidebar_markdown(app)
    assert "Data Quality & Analysis Studio" in sidebar
    assert "No dataset loaded" in sidebar
    assert "Development build" in "\n".join(caption.value for caption in app.sidebar.caption)


def test_session_is_initialized_on_first_run(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert app.session_state[session_manager.SESSION_INITIALIZED_KEY] is True
    assert app.session_state[session_manager.ACTIVE_DATASET_KEY] is None


@pytest.mark.parametrize(("script", "title", "phase"), PAGES)
def test_each_page_loads_with_honest_status(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    assert [element.value for element in app.title] == [title]
    content = main_markdown(app)
    assert f"Planned · Phase {phase}" in content
    assert "not available in this build" in content
    assert [element.value for element in app.subheader] == ["Planned capabilities"]


@pytest.mark.parametrize(("script", "title", "phase"), PAGES)
def test_pages_show_no_fabricated_results(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    assert len(app.metric) == 0
    assert len(app.dataframe) == 0
    assert len(app.success) == 0


@pytest.mark.parametrize(("script", "title", "phase"), DATASET_PAGES)
def test_dataset_pages_explain_missing_dataset(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    assert f"{title} works on an imported dataset" in main_markdown(app)


def test_import_page_does_not_require_a_dataset(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert "works on an imported dataset" not in main_markdown(app)


def test_status_reflects_an_active_dataset(make_app: Callable[[], AppTest]) -> None:
    app = make_app()
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = "placeholder-dataset"
    open_page(app, "pages/profiling_page.py")
    assert "Dataset loaded" in sidebar_markdown(app)
    assert "No dataset loaded" not in sidebar_markdown(app)
    assert "works on an imported dataset" not in main_markdown(app)
