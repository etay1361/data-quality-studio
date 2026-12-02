"""Saved-chart PNG export through the export manager (Milestone 6.2)."""

import dataclasses
import threading

import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import SourceRef
from core.common.chart_types import ChartConfig, ChartType
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisSourceError, ExportError
from core.exporting import chart_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    export_manager,
    session_manager,
    workspace_manager,
)
from ui.visualizations import export_figure

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO2,Rome,20\nO3,Oslo,5\n"
BAR = ChartConfig(ChartType.BAR, category="city", measure=Measure(AggFunction.ROW_COUNT, None, "n"))
requires_browser = pytest.mark.skipif(
    not chart_export.png_status().available,
    reason="Kaleido or a Chrome/Chromium browser is not available here",
)


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    workspace_manager.run_chart(session, SourceRef.cleaned(), BAR)
    session["chart"] = workspace_manager.save_chart(session, "Orders by city")
    return session


@pytest.fixture
def available(monkeypatch):
    """PNG export reported as available, whatever this machine has."""
    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))


def key(store: dict) -> str:
    return f"artifact:{store['chart'].artifact_id}"


class Spy:
    """A renderer that records what it draws from (instead of drawing it)."""

    def __init__(self) -> None:
        self.calls: list = []

    def __call__(self, settings, data, details):
        self.calls.append((settings, data, details))
        return export_figure(settings, data, details)


def test_saved_charts_offer_an_image_named_after_them(store: dict) -> None:
    item = next(i for i in export_manager.list_exports(store) if i.key == key(store))
    assert (item.kind, item.name, item.image_name) == (
        "Chart data",
        "Orders by city chart data",
        "Orders by city",
    )
    assert item.artifact_name == "Orders by city"  # the Export page's title for it
    tables = [i for i in export_manager.list_exports(store) if i.kind != "Chart data"]
    assert all(i.image_name is None for i in tables)  # only saved charts have images
    assert all(i.artifact_name is None for i in tables if i.kind == "Dataset")


@requires_browser
def test_the_image_is_drawn_from_the_saved_snapshot_never_recomputed(store, monkeypatch) -> None:
    from core.analysis import charts

    spy = Spy()
    build = export_manager.png_downloader(store, key(store), spy)
    saved = store["chart"]
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )  # the data changes underneath: the image still shows the chart as saved

    def never(*_args, **_kwargs):
        raise AssertionError("a saved chart was recalculated")

    monkeypatch.setattr(charts, "chart_data", never)
    image = build()
    assert image.startswith(b"\x89PNG")
    ((settings, data, details),) = spy.calls
    assert settings == ChartConfig.from_config(saved.config["settings"])
    assert data.equals(saved.data) and details == dict(saved.config["details"])
    assert dict(zip(data["Category"], data["n"], strict=True))["Rome"] == 2  # as saved


def test_outdated_charts_are_named_so(store, available) -> None:
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    checked = export_manager.png_check(store, key(store))
    assert checked.problems == () and checked.preflight.file_name == "Orders_by_city_Outdated.png"
    assert "never recalculated" in checked.preflight.notes[0]


def test_a_missing_runtime_is_explained_and_never_offered(store, monkeypatch) -> None:
    reason = "No Chrome or Chromium browser was found on the server."
    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(False, reason))
    checked = export_manager.png_check(store, key(store))
    assert (
        checked.problems[0].startswith(reason)
        and "PNG button on the chart itself" in checked.problems[0]
    )
    with pytest.raises(ExportError, match="No Chrome or Chromium"):
        export_manager.png_downloader(store, key(store), export_figure)
    csv = export_manager.downloader(store, key(store), "csv")()  # the chart data still is
    assert csv.decode("utf-8-sig").startswith("Category,Category kind,n")


def test_unreadable_settings_and_empty_charts_are_refused(store, available) -> None:
    workspace = store[workspace_manager.WORKSPACE_KEY]
    (artifact,) = workspace.artifacts
    broken = dataclasses.replace(
        artifact, config={"settings": {"chart_type": "pie"}, "details": {}}
    )
    store[workspace_manager.WORKSPACE_KEY] = dataclasses.replace(workspace, artifacts=(broken,))
    checked = export_manager.png_check(store, key(store))
    assert "settings cannot be read" in checked.problems[0]
    with pytest.raises(ExportError, match="settings cannot be read"):
        export_manager.png_downloader(store, key(store), export_figure)
    empty = dataclasses.replace(artifact, data=artifact.data.iloc[:0])
    store[workspace_manager.WORKSPACE_KEY] = dataclasses.replace(workspace, artifacts=(empty,))
    assert "nothing to draw" in export_manager.png_check(store, key(store)).problems[0]


def test_deleted_charts_and_replaced_datasets_are_gone(store, available) -> None:
    chart_key = key(store)
    build = export_manager.png_downloader(store, chart_key, lambda *_: {"data": [], "layout": {}})
    workspace_manager.delete_artifact(store, store["chart"].artifact_id)
    with pytest.raises(AnalysisSourceError, match="no longer available"):
        export_manager.png_check(store, chart_key)  # as for tabular exports
    with pytest.raises(AnalysisSourceError, match="no longer available"):
        export_manager.png_downloader(store, chart_key, export_figure)
    assert build is not None  # a button already shown keeps its snapshot until the next run
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert [i.image_name for i in export_manager.list_exports(store)] == [None, None]
    with pytest.raises(AnalysisSourceError):
        export_manager.png_downloader(store, chart_key, export_figure)


def test_repeated_and_concurrent_requests_and_failures(
    store, monkeypatch, available, caplog
) -> None:
    drawn: list = []
    monkeypatch.setattr(
        chart_export, "to_png", lambda figure: drawn.append(figure) or b"\x89PNG-ok"
    )
    build = export_manager.png_downloader(store, key(store), export_figure)
    results: list = []
    threads = [threading.Thread(target=lambda: results.append(build())) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [b"\x89PNG-ok"] * 5 and len(drawn) == 5

    def broken(figure):
        raise ExportError("Kaleido timed out")

    monkeypatch.setattr(chart_export, "to_png", broken)
    with pytest.raises(ExportError, match="The chart image could not be generated."):
        build()  # the browser reports that the file could not be generated
    assert "Generating the PNG download of artifact:" in caplog.text
    assert "ExportError at" in caplog.text and "timed out" not in caplog.text  # no message
    assert "Orders by city" not in caplog.text  # nor the chart's name
