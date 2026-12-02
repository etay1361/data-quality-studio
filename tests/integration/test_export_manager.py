"""Tabular exports through the export manager (Milestone 6.1): sources, identity, and
the reliability of deferred downloads."""

import threading

import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import SourceRef, WorkArea
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.chart_types import ChartConfig, ChartType
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisSourceError, ExportError
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.exporting import tabular_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    export_manager,
    session_manager,
    workspace_manager,
)

ROWS = 3_000  # beyond every preview
CSV = (
    "order_id,city,amount\n"
    + "".join(f"O{i},{('Paris', 'Rome', 'Oslo')[i % 3]},{i % 50}\n" for i in range(ROWS))
    + "O0,Paris,0\n"
)  # one repeated row: removing duplicates changes Cleaned
CLEANED = SourceRef.cleaned()
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    return session


def saved(store: dict) -> dict:
    """A saved filtered table, the Enriched workspace, and a saved chart."""
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    table = workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    workspace_manager.create_enriched(store, CLEANED)
    double = Calculation(Operation.MULTIPLY, (Operand(column="amount"), Operand(value="2")))
    workspace_manager.add_calculated_column(store, "Double", double)
    chart = ChartConfig(
        ChartType.BAR, category="city", measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    workspace_manager.run_chart(store, CLEANED, chart)
    return {"table": table, "chart": workspace_manager.save_chart(store, "Orders by city")}


def lines(data: bytes) -> list[str]:
    return data.decode("utf-8-sig").rstrip("\r\n").split("\r\n")


def by_key(store: dict) -> dict:
    return {item.key: item for item in export_manager.list_exports(store)}


def test_every_managed_dataset_and_saved_artifact_is_listed_never_temporary_results(store) -> None:
    artifacts = saved(store)
    items = by_key(store)
    assert list(items) == [
        "original",
        "cleaned",
        "enriched",
        f"artifact:{artifacts['table'].artifact_id}",
        f"artifact:{artifacts['chart'].artifact_id}",
    ]
    assert [items[k].kind for k in items] == [
        "Dataset",
        "Dataset",
        "Enriched data",
        "Saved table",
        "Chart data",
    ]
    assert items["original"].file_name == "orders Original v1"
    assert all(not k.startswith("result:") for k in items)  # temporary results: not listed
    with pytest.raises(AnalysisSourceError):
        export_manager.downloader(store, "artifact:missing", "csv")


def test_exports_are_complete_beyond_previews(store) -> None:
    artifacts = saved(store)
    original = export_manager.downloader(store, "original", "csv")()
    assert len(lines(original)) == ROWS + 2  # the header, every row, and the repeated row
    table = export_manager.downloader(store, f"artifact:{artifacts['table'].artifact_id}", "csv")()
    assert len(lines(table)) == 1 + 2 * ROWS // 3 + 1  # Paris and Rome, and the repeat
    enriched = lines(export_manager.downloader(store, "enriched", "csv")())
    assert enriched[0] == "order_id,city,amount,Double" and len(enriched) == ROWS + 2
    chart = lines(
        export_manager.downloader(store, f"artifact:{artifacts['chart'].artifact_id}", "csv")()
    )
    assert chart[0] == "Category,Category kind,n"
    assert export_manager.downloader(store, "cleaned", "xlsx")()[:2] == b"PK"


def test_a_download_matches_the_identity_it_was_offered_with(store) -> None:
    before = export_manager.downloader(store, "cleaned", "csv")  # offered at Cleaned v1
    offered = by_key(store)["cleaned"].file_name
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    assert (
        offered == "orders Cleaned v1" and by_key(store)["cleaned"].file_name == "orders Cleaned v2"
    )
    assert len(lines(before())) == ROWS + 2  # still exactly v1, as offered
    assert len(lines(export_manager.downloader(store, "cleaned", "csv")())) == ROWS + 1  # v2


def test_outdated_items_are_flagged_and_named(store) -> None:
    artifacts = saved(store)
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )
    items = by_key(store)
    table = items[f"artifact:{artifacts['table'].artifact_id}"]
    assert not table.freshness.is_current and table.file_name == "Not Oslo (Outdated)"
    assert items["enriched"].file_name.endswith("(Outdated)")
    checked = export_manager.check(store, table.key, "csv")
    assert checked.preflight.file_name == "Not_Oslo_Outdated.csv"
    assert items["cleaned"].freshness.is_current


def test_builders_run_outside_the_session_and_never_change_data(store) -> None:
    artifacts = saved(store)
    keys = [i.key for i in export_manager.list_exports(store)]
    stored = {
        "original": fingerprint(dataset_manager.get_dataset(store).original),
        "table": fingerprint(
            workspace_manager.get_artifact(store, artifacts["table"].artifact_id).data
        ),
        "enriched": fingerprint(workspace_manager.get_enriched(store).data),
    }
    builders = {
        (k, fmt): export_manager.downloader(store, k, fmt) for k in keys for fmt in ("csv", "xlsx")
    }
    expected = {k: export_manager.downloader(store, k, "csv")() for k in keys}
    usage = workspace_manager.get_usage(store).retained_bytes
    session_keys = set(store)
    # Repeated and concurrent downloads on server threads, without the session at all.
    results: dict = {}

    def click(key: str, n: int) -> None:
        results[(key, n)] = builders[(key, "csv")]()  # only what the button holds

    store_copy = dict(store)
    store.clear()  # the builders hold no reference to the session
    threads = [threading.Thread(target=click, args=(k, n)) for k in keys for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    store.update(store_copy)
    assert all(results[(k, n)] == expected[k] for k in keys for n in range(3))
    assert fingerprint(dataset_manager.get_dataset(store).original) == stored["original"]
    assert (
        fingerprint(workspace_manager.get_artifact(store, artifacts["table"].artifact_id).data)
        == stored["table"]
    )
    assert fingerprint(workspace_manager.get_enriched(store).data) == stored["enriched"]
    assert workspace_manager.get_usage(store).retained_bytes == usage  # nothing retained
    assert set(store) == session_keys  # no export bytes or keys were added
    assert all(builders[(k, "xlsx")]()[:2] == b"PK" for k in keys)


def test_refused_exports_are_never_offered(store, monkeypatch) -> None:
    monkeypatch.setattr(tabular_export, "MAX_XLSX_CELLS", 10)
    checked = export_manager.check(store, "original", "xlsx")
    assert "limited to 10 cells" in checked.problems[0]
    with pytest.raises(ExportError, match="limited to 10 cells"):
        export_manager.downloader(store, "original", "xlsx")
    assert export_manager.check(store, "original", "csv").problems == ()


def test_failures_inside_a_builder_are_logged_and_raised(store, monkeypatch, caplog) -> None:
    build = export_manager.downloader(store, "original", "csv")

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(tabular_export, "build", broken)
    with pytest.raises(ExportError, match="The file could not be generated.") as raised:
        build()  # Streamlit reports "Failed to generate file for download"
    assert raised.value.__cause__ is None and raised.value.__suppress_context__  # nothing quoted
    assert "Generating the csv download of original" in caplog.text
    assert "builtins.RuntimeError at" in caplog.text and "disk full" not in caplog.text


def test_deletion_and_replacement_remove_items_and_cached_checks(store) -> None:
    artifacts = saved(store)
    key = f"artifact:{artifacts['table'].artifact_id}"
    export_manager.check(store, key, "csv")
    workspace_manager.delete_artifact(store, artifacts["table"].artifact_id)
    assert key not in by_key(store)
    with pytest.raises(AnalysisSourceError):
        export_manager.check(store, key, "csv")
    export_manager.check(store, "cleaned", "xlsx")
    assert all(
        k[0] != f"artifact:{artifacts['table'].artifact_id}:Not Oslo"
        for k in store[export_manager.CHECK_KEY]
    )
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert export_manager.CHECK_KEY not in store
    assert [i.key for i in export_manager.list_exports(store)] == ["original", "cleaned"]


def test_quick_export_reaches_temporary_results_only_through_their_key(store) -> None:
    with pytest.raises(AnalysisSourceError, match="run it first"):
        export_manager.check(store, export_manager.result_key(WorkArea.FILTERS), "csv")
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    key = export_manager.result_key(WorkArea.FILTERS)
    data = export_manager.downloader(store, key, "csv", file_name="Filtered Cleaned · v1")()
    assert len(lines(data)) == 1 + 2 * ROWS // 3 + 1
    assert export_manager.check(
        store, key, "csv", file_name="Filtered Cleaned · v1"
    ).preflight.file_name == ("Filtered_Cleaned_v1.csv")


# --- Large builds at the same time (Milestone 6.6) -------------------------------------


def test_at_most_two_large_files_are_built_at_once(store, monkeypatch) -> None:
    import threading
    import time

    running = {"xlsx": 0, "most xlsx": 0, "csv": 0, "most csv": 0}
    guard = threading.Lock()
    real = tabular_export.build

    def counting(data, name, fmt, **kwargs):
        with guard:
            running[fmt] += 1
            running[f"most {fmt}"] = max(running[f"most {fmt}"], running[fmt])
        time.sleep(0.1)
        with guard:
            running[fmt] -= 1
        return real(data, name, fmt, **kwargs)

    monkeypatch.setattr(tabular_export, "build", counting)
    builders = [export_manager.downloader(store, "original", "xlsx") for _ in range(5)]
    builders += [export_manager.downloader(store, "original", "csv") for _ in range(4)]
    results: list[bytes] = []
    threads = [threading.Thread(target=lambda b=b: results.append(b())) for b in builders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 9 and all(results)  # every file was built
    assert running["most xlsx"] == export_manager.HEAVY_EXPORTS  # two at a time, no more
    assert running["most csv"] > export_manager.HEAVY_EXPORTS  # CSV is never queued


def test_a_large_build_waits_a_bounded_time(store, monkeypatch, caplog) -> None:
    monkeypatch.setattr(export_manager, "HEAVY_WAIT_SECONDS", 0.2)
    taken = [export_manager._HEAVY.acquire(timeout=5) for _ in range(export_manager.HEAVY_EXPORTS)]
    try:
        assert all(taken)
        with pytest.raises(ExportError, match="could not be generated"):
            export_manager.downloader(store, "original", "xlsx")()
        assert "no slot for an XLSX file" in caplog.text
        assert export_manager.downloader(store, "original", "csv")()  # CSV is not queued
    finally:
        for _ in taken:
            export_manager._HEAVY.release()
    assert export_manager.downloader(store, "original", "xlsx")()[:2] == b"PK"
