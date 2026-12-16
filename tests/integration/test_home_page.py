"""The Home page (Version 1.1.0): the default landing page, its content, its two actions,
the walkthrough video, and that visiting it never changes the session's work."""

from collections.abc import Callable
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.chart_types import ChartConfig, ChartType
from core.common.data_types import DatasetSource, ImportOptions
from core.common.quality_types import QualityConfig
from core.common.rule_types import RuleType, UniqueParams
from core.common.version import APP_VERSION, VERIFIED_TESTS_PASSED
from core.ingestion.file_reader import SourceFile, read_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    quality_manager,
    session_manager,
    workspace_manager,
)
from views import cleaning_builder, home_page

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "sample_data" / "ecommerce_sample.csv"
HEADLINE = "From Raw Data to Trusted Insights."
WORKFLOW_PAGES = {
    "Import": "views/import_page.py",
    "Profiling": "views/profiling_page.py",
    "Quality": "views/quality_page.py",
    "Cleaning": "views/cleaning_page.py",
    "Analysis": "views/analysis_page.py",
    "Export": "views/export_page.py",
}
HOME = "views/home_page.py"
CONFIRM = "import.confirm"
ORDERS_CSV = b"order_id,amount\nA-1,10\nA-2,20\n"


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def markdown(app: AppTest) -> list[str]:
    return [element.value for element in app.main.markdown]


def captions(app: AppTest) -> list[str]:
    return [element.value for element in app.main.caption]


def titles(app: AppTest) -> list[str]:
    return [element.value for element in app.title]


def active(app: AppTest) -> dataset_manager.ManagedDataset | None:
    return app.session_state[session_manager.ACTIVE_DATASET_KEY]


def video(app: AppTest):
    videos = app.get("video")
    assert len(videos) == 1
    return videos[0].proto


@pytest.fixture
def app(make_app: Callable[[], AppTest]) -> AppTest:
    return check(make_app().run())


# --- Landing page ----------------------------------------------------------------------


def test_a_new_session_opens_on_home_without_a_dataset(app: AppTest) -> None:
    assert titles(app) == [HEADLINE]
    assert active(app) is None
    sidebar = "\n".join(element.value for element in app.sidebar.markdown)
    assert "No dataset loaded" in sidebar
    # Home is not a data-processing stage: it never asks for a dataset.
    assert not any("works on an imported dataset" in text for text in markdown(app))


def test_home_shows_the_approved_sections_in_order(app: AppTest) -> None:
    shown = markdown(app)
    assert shown[0] == ":blue[**DATA QUALITY & ANALYSIS STUDIO**]"
    assert shown[1] == (
        "Profile, validate, clean, analyze and visualize your data — "
        "all in one integrated workspace."
    )
    assert [header.value for header in app.header] == [
        "See the Studio in Action",
        "One Complete Data Workflow",
    ]
    buttons = {button.label: button for button in app.button}
    assert list(buttons) == ["Get Started", "Try Sample Dataset"]
    assert buttons["Get Started"].proto.type == "primary"
    assert buttons["Try Sample Dataset"].proto.type == "secondary"
    assert "Developed by Itay Nahum" in captions(app)


def test_the_workflow_overview_lists_the_six_stages_with_their_page_icons(app: AppTest) -> None:
    shown = markdown(app)
    stages = [text for text in shown if text.startswith(":material/") and "**" in text]
    assert stages == [
        ":material/upload_file: **Import**",
        ":material/query_stats: **Profiling**",
        ":material/fact_check: **Quality**",
        ":material/cleaning_services: **Cleaning**",
        ":material/analytics: **Analysis**",
        ":material/download: **Export**",
    ]
    for description in (
        "Load CSV and Excel datasets.",
        "Understand dataset structure and distributions.",
        "Identify data quality issues and validate rules.",
        "Preview and apply reversible transformations.",
        "Explore, aggregate and visualize your data.",
        "Export datasets, charts and professional reports.",
    ):
        assert description in captions(app)
    # The overview is information only: the page's only buttons are its two actions.
    assert len(app.button) == 2


def test_the_metrics_come_from_the_implementation(app: AppTest) -> None:
    metrics = [(metric.label, metric.value) for metric in app.metric]
    assert metrics == [
        ("Cleaning actions", str(len(cleaning_builder.CATALOG))),
        ("Chart types", str(len(ChartType))),
        ("Tests passed", f"{VERIFIED_TESTS_PASSED:,}"),
    ]
    assert len(cleaning_builder.CATALOG) == 11 and len(ChartType) == 6
    assert VERIFIED_TESTS_PASSED > 2540  # above the v1.0.0 baseline: Home's tests are new


def test_the_footer_links_the_repository_and_its_documentation(app: AppTest) -> None:
    assert (
        "[:material/code: GitHub repository](https://github.com/etay1361/data-quality-studio)"
        " · [:material/menu_book: Documentation]"
        "(https://github.com/etay1361/data-quality-studio#documentation)"
    ) in markdown(app)


# --- Walkthrough video -----------------------------------------------------------------


def test_the_walkthrough_is_the_official_youtube_video_without_autoplay(app: AppTest) -> None:
    proto = video(app)
    assert proto.type == proto.Type.YOUTUBE_IFRAME
    assert proto.url == "https://www.youtube.com/embed/FFuIBNGJGZ8"
    assert not proto.autoplay and not proto.muted and not proto.loop
    assert proto.width_config.pixel_width == home_page.VIDEO_MAX_WIDTH_PX
    assert "Product Walkthrough · 6 min" in captions(app)


def test_a_visible_link_opens_the_video_on_youtube(app: AppTest) -> None:
    link = "[:material/open_in_new: Watch on YouTube](https://www.youtube.com/watch?v=FFuIBNGJGZ8)"
    assert link in markdown(app)


def test_the_video_note_names_the_version_it_shows(app: AppTest) -> None:
    assert (
        "This walkthrough demonstrates version 1.0.0. The current version includes a new Home page."
    ) in captions(app)
    sidebar = [caption.value for caption in app.sidebar.caption]
    assert f"Version {APP_VERSION}" in sidebar and APP_VERSION == "1.1.0"


# --- Actions ---------------------------------------------------------------------------


def test_get_started_opens_import_and_imports_nothing(app: AppTest) -> None:
    check(app.button(key=home_page.GET_STARTED_KEY).click().run())
    assert titles(app) == ["Import"]
    assert app.radio(key="import.source").value == "upload"
    assert active(app) is None


def test_try_sample_opens_import_with_the_sample_chosen_and_waits_for_confirmation(
    app: AppTest,
) -> None:
    check(app.button(key=home_page.TRY_SAMPLE_KEY).click().run())
    assert titles(app) == ["Import"]
    assert app.radio(key="import.source").value == "sample"
    assert active(app) is None  # nothing is imported from Home
    assert not app.button(key=CONFIRM).disabled

    check(app.button(key=CONFIRM).click().run())
    assert active(app).metadata.source_name == "ecommerce_sample.csv"
    assert active(app).metadata.row_count == 1000


def test_try_sample_never_replaces_the_active_dataset_without_confirmation(
    make_app: Callable[[], AppTest],
) -> None:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile("orders.csv", ORDERS_CSV), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    check(app.run())
    first_id = active(app).metadata.dataset_id

    assert titles(app) == [HEADLINE]
    assert any("A dataset is loaded (` orders.csv `)" in text for text in captions(app))
    check(app.button(key=home_page.TRY_SAMPLE_KEY).click().run())
    assert titles(app) == ["Import"]
    assert app.button(key=CONFIRM).label == "Replace and import"
    assert app.button(key=CONFIRM).disabled  # the existing replacement safeguard
    assert active(app).metadata.dataset_id == first_id

    check(app.checkbox[0].check().run())
    check(app.button(key=CONFIRM).click().run())
    assert active(app).metadata.source_name == "ecommerce_sample.csv"


# --- Session state ---------------------------------------------------------------------


def worked_session() -> dict:
    """A session with real work in every stage: the sample imported, a cleaning step
    applied, quality checks and a custom rule run, and a saved table and chart."""
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(SAMPLE.name, SAMPLE.read_bytes()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    preview = cleaning_manager.create_preview(store, RemoveDuplicateRows())
    cleaning_manager.apply_preview(store, preview)
    quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams())
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    group = GroupConfig(
        ("country",), (Measure(AggFunction.ROW_COUNT, None, "Orders"),), InputChoice.SOURCE
    )
    workspace_manager.run_group_by(store, SourceRef.cleaned(), group)
    workspace_manager.save_table(store, WorkArea.GROUP_BY, "Orders by country")
    bar = ChartConfig(
        ChartType.BAR, category="country", measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    workspace_manager.run_chart(store, SourceRef.cleaned(), bar)
    workspace_manager.save_chart(store, "Orders chart")
    return store


def summary(store) -> dict:
    """What the user's work consists of, read through the managers."""
    data = {key: value for key, value in store.items()}
    dataset = dataset_manager.get_dataset(data)
    return {
        "dataset": dataset.metadata.dataset_id,
        "cleaned_version": dataset_manager.get_versions(data).cleaned,
        "history": [step.step_id for step in cleaning_manager.get_history(data)],
        "quality_run": quality_manager.get_run(data, DatasetSource.CLEANED).run_id,
        "rules": [rule.rule_id for rule in quality_manager.list_rules(data)],
        "artifacts": [item.artifact_id for item in workspace_manager.get_artifacts(data)],
    }


def test_going_home_and_back_keeps_every_kind_of_work(make_app: Callable[[], AppTest]) -> None:
    store = worked_session()
    before = summary(store)
    assert len(before["history"]) >= 1 and before["rules"] and len(before["artifacts"]) == 2

    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    check(app.run())
    assert titles(app) == [HEADLINE]
    for title, path in WORKFLOW_PAGES.items():
        check(app.switch_page(path).run())
        assert title in titles(app)
        check(app.switch_page(HOME).run())
        assert titles(app) == [HEADLINE]
        assert summary(app.session_state) == before, title
    sidebar = "\n".join(element.value for element in app.sidebar.markdown)
    assert "Dataset loaded" in sidebar and "` ecommerce_sample.csv `" in sidebar
