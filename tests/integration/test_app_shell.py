"""End-to-end checks of the application shell using Streamlit's AppTest harness."""

from collections.abc import Callable

import pytest
from streamlit.testing.v1 import AppTest

from state import session_manager

# Pages that are still placeholders: (page script, title, planned phase) per
# DEVELOPMENT_PLAN.md. Import is implemented in Phase 2 (tests/integration/test_import_page.py).
PLACEHOLDER_PAGES = [
    ("views/profiling_page.py", "Profiling", 3),
    ("views/quality_page.py", "Quality", 3),
    ("views/cleaning_page.py", "Cleaning", 4),
    ("views/analysis_page.py", "Analysis", 5),
    ("views/export_page.py", "Export", 6),
]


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


def import_sample(app: AppTest) -> AppTest:
    app.run()
    app.radio(key="import.source").set_value("sample").run()
    app.button(key="import.confirm").click().run()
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


def test_sidebar_persists_across_reruns(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    app.run()
    assert "Data Quality & Analysis Studio" in sidebar_markdown(app)


def test_session_is_initialized_on_first_run(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert app.session_state[session_manager.SESSION_INITIALIZED_KEY] is True
    assert app.session_state[session_manager.ACTIVE_DATASET_KEY] is None


@pytest.mark.parametrize(("script", "title", "phase"), PLACEHOLDER_PAGES)
def test_placeholder_pages_load_with_honest_status(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    assert [element.value for element in app.title] == [title]
    content = main_markdown(app)
    assert f"Planned · Phase {phase}" in content
    assert "not available in this build" in content
    assert [element.value for element in app.subheader] == ["Planned capabilities"]


@pytest.mark.parametrize(("script", "title", "phase"), PLACEHOLDER_PAGES)
def test_placeholder_pages_show_no_fabricated_results(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    assert len(app.metric) == 0
    assert len(app.dataframe) == 0
    assert len(app.success) == 0


@pytest.mark.parametrize(("script", "title", "phase"), PLACEHOLDER_PAGES)
def test_dataset_pages_explain_missing_dataset(
    make_app: Callable[[], AppTest], script: str, title: str, phase: int
) -> None:
    app = open_page(make_app(), script)
    content = main_markdown(app)
    assert f"{title} works on an imported dataset" in content
    assert "load the sample dataset" in content


def test_import_page_does_not_require_a_dataset(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert "works on an imported dataset" not in main_markdown(app)


def test_status_reflects_an_imported_dataset(make_app: Callable[[], AppTest]) -> None:
    app = import_sample(make_app())
    app.switch_page("views/profiling_page.py").run()
    assert not app.exception
    assert "Dataset loaded" in sidebar_markdown(app)
    assert "No dataset loaded" not in sidebar_markdown(app)
    assert "` ecommerce_sample.csv `" in sidebar_markdown(app)
    assert "works on an imported dataset" not in main_markdown(app)
    # Later phases are still honest about what is not implemented yet.
    assert "not available in this build" in main_markdown(app)
