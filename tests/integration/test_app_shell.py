"""End-to-end checks of the application shell using Streamlit's AppTest harness."""

from collections.abc import Callable

from streamlit.testing.v1 import AppTest

from state import session_manager

# Every page is implemented (Import in Phase 2, Profiling and Quality in Phase 3,
# Cleaning in Phase 4, Analysis in Phase 5, Export from Phase 6); parts still planned
# say so where they appear.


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
    app.switch_page("views/import_page.py").run()
    app.radio(key="import.source").set_value("sample").run()
    app.button(key="import.confirm").click().run()
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def test_app_starts_on_home_page(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert not app.exception
    assert [title.value for title in app.title] == ["From Raw Data to Trusted Insights."]
    assert ":blue[**DATA QUALITY & ANALYSIS STUDIO**]" in main_markdown(app)


def test_sidebar_shows_identity_and_empty_dataset_status(
    make_app: Callable[[], AppTest],
) -> None:
    app = make_app().run()
    sidebar = sidebar_markdown(app)
    assert "Data Quality & Analysis Studio" in sidebar
    assert "No dataset loaded" in sidebar
    captions = "\n".join(caption.value for caption in app.sidebar.caption)
    assert "Version 1.1.0" in captions  # the released version
    assert "Development build" not in captions


def test_sidebar_persists_across_reruns(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    app.run()
    assert "Data Quality & Analysis Studio" in sidebar_markdown(app)


def test_session_is_initialized_on_first_run(make_app: Callable[[], AppTest]) -> None:
    app = make_app().run()
    assert app.session_state[session_manager.SESSION_INITIALIZED_KEY] is True
    assert app.session_state[session_manager.ACTIVE_DATASET_KEY] is None


def test_the_export_page_needs_a_dataset_and_fabricates_nothing(
    make_app: Callable[[], AppTest],
) -> None:
    app = open_page(make_app(), "views/export_page.py")
    assert [element.value for element in app.title] == ["Export"]
    assert "Export works on an imported dataset" in main_markdown(app)
    assert "load the sample dataset" in main_markdown(app)
    assert len(app.metric) == 0 and len(app.get("download_button")) == 0


def test_import_page_does_not_require_a_dataset(make_app: Callable[[], AppTest]) -> None:
    app = open_page(make_app(), "views/import_page.py")
    assert [title.value for title in app.title] == ["Import"]
    assert "works on an imported dataset" not in main_markdown(app)


def test_status_reflects_an_imported_dataset(make_app: Callable[[], AppTest]) -> None:
    app = import_sample(make_app())
    app.switch_page("views/export_page.py").run()
    assert not app.exception
    assert "Dataset loaded" in sidebar_markdown(app)
    assert "No dataset loaded" not in sidebar_markdown(app)
    assert "` ecommerce_sample.csv `" in sidebar_markdown(app)
    assert "works on an imported dataset" not in main_markdown(app)
    # The page itself is shown for the loaded dataset: its exports and its report.
    assert [s.value for s in app.subheader] == [
        "Datasets",
        "Saved analysis tables",
        "Saved charts",
        "Data quality report",
    ]
    assert len(app.get("download_button")) >= 3  # CSV, XLSX, and the PDF report


def test_the_version_shown_is_the_packages_version() -> None:
    import tomllib
    from pathlib import Path

    from core.common.version import APP_VERSION, VERSION_LABEL

    project = tomllib.loads(
        (Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]
    assert project["version"] == APP_VERSION and f"Version {APP_VERSION}" == VERSION_LABEL
