"""Analysis end to end: Import, Cleaning, every work area, saved results, and replacement.

One realistic workflow through the real managers (Milestone 5.8): calculated columns
feed Filters, Group By, Trend Analysis, and Visualizations; results are saved, renamed,
exported, and deleted; Cleaning changes, Reset, and regeneration move freshness through
every level; replacing the dataset clears it all. A final page test renders the whole
Analysis page with all of it in place.
"""

from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.conversion import ConvertType
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import AnalysisLimits, InputChoice, SourceRef, WorkArea
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.chart_types import ChartConfig, ChartSource, ChartType, SourceChoice
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisError
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.common.trend_types import Period, TrendConfig
from core.exporting import tabular_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = (
    "order_id,city,day,amount\n"
    "O1,Paris,2024-01-05,10.50\n"
    "O2,Rome,2024-01-20,20\n"
    "O2,Rome,2024-01-20,20\n"
    "O3,Paris,2024-03-02,30\n"
    "O4,Oslo,2024-03-15,5\n"
    "O5,Rome,,7\n"
)
CLEANED, ENRICHED = SourceRef.cleaned(), SourceRef.enriched()
F = AggFunction
WITH_TAX = Calculation(Operation.MULTIPLY, (Operand(column="amount"), Operand(value="1.2")))
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)
REVENUE = GroupConfig(
    ("city",), (Measure(F.SUM, "With tax", "Revenue"),), InputChoice.APPLIED_FILTERS
)
MONTHLY = TrendConfig(
    "day", Period.MONTH, (Measure(F.SUM, "With tax", "Revenue"),), changes=True, window=2
)


def apply(store, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def import_orders(store) -> None:
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    apply(store, ConvertType(("day",), "datetime"))  # v2: text dates become dates
    apply(store, RemoveDuplicateRows())  # v3: the repeated O2 row goes


def build(store) -> dict:
    """Every work area on the Enriched data, everything saved."""
    workspace_manager.create_enriched(store, CLEANED)
    workspace_manager.add_calculated_column(store, "With tax", WITH_TAX)
    workspace_manager.run_filters(store, ENRICHED, NOT_OSLO)
    filtered = workspace_manager.save_table(store, WorkArea.FILTERS, "Not Oslo")
    workspace_manager.run_group_by(store, ENRICHED, REVENUE)
    revenue = workspace_manager.save_table(store, WorkArea.GROUP_BY, "Revenue by city")
    workspace_manager.run_trend(store, ENRICHED, MONTHLY)
    monthly = workspace_manager.save_table(store, WorkArea.TRENDS, "Monthly revenue")
    bar = ChartConfig(
        ChartType.BAR,
        ChartSource(SourceChoice.GROUP_BY),
        category="city",
        measure=Measure(F.SUM, "Revenue", "Revenue"),
    )
    workspace_manager.run_chart(store, CLEANED, bar)
    chart = workspace_manager.save_chart(store, "Revenue chart")
    return {"filtered": filtered, "revenue": revenue, "monthly": monthly, "chart": chart}


@pytest.fixture
def store() -> dict:
    session: dict = {}
    import_orders(session)
    return session


def fresh(store, provenance) -> bool:
    return workspace_manager.freshness(store, provenance).is_current


def test_the_complete_analysis_workflow(store: dict) -> None:
    managed = tuple(
        fingerprint(f)
        for f in (dataset_manager.get_original(store), dataset_manager.get_cleaned(store))
    )
    saved = build(store)
    # Values through every level (the CSV's amounts are floating point: so are results).
    revenue = workspace_manager.get_artifact(store, saved["revenue"].artifact_id).data
    assert dict(zip(revenue["city"], revenue["Revenue"], strict=True)) == {
        "Paris": pytest.approx(48.6),
        "Rome": pytest.approx(32.4),
    }
    monthly = workspace_manager.get_artifact(store, saved["monthly"].artifact_id).data
    assert monthly["Period"].tolist() == ["2024-01", "2024-02", "2024-03"]
    assert monthly["Status"].tolist() == ["Partial", "No data", "Partial"]
    # Provenance: exact inputs and durable lineage.
    lineage = saved["revenue"].provenance
    assert [step.area for step in lineage.steps] == [WorkArea.FILTERS, WorkArea.GROUP_BY]
    assert workspace_manager.provenance_label(lineage) == "Enriched workspace (revision 2)"
    assert all(fresh(store, a.provenance) for a in saved.values())
    # Exports contain every row of the saved snapshots.
    for artifact in saved.values():
        data = workspace_manager.get_artifact(store, artifact.artifact_id).data
        text = tabular_export.csv_export(data, artifact.name).data.decode("utf-8-sig")
        assert len(text.strip("\r\n").split("\r\n")) == len(data) + 1
        assert tabular_export.xlsx_export(data, artifact.name).data
    # Rename keeps everything that depends on it.
    workspace_manager.rename_artifact(store, saved["filtered"].artifact_id, "Paid, not Oslo")
    assert all(fresh(store, a.provenance) for a in saved.values())
    # A Cleaning Reset moves freshness through every level; snapshots stay as saved.
    snapshots = {
        k: workspace_manager.get_artifact(store, a.artifact_id).data for k, a in saved.items()
    }
    cleaning_manager.reset_to_original(store)
    assert not any(fresh(store, a.provenance) for a in saved.values())
    chart_reasons = workspace_manager.freshness(store, saved["chart"].provenance).reasons
    assert "The Enriched workspace it used is Outdated." in chart_reasons
    assert any("Cleaned changed from v3" in r for r in chart_reasons)
    for key, artifact in saved.items():
        kept = workspace_manager.get_artifact(store, artifact.artifact_id).data
        assert kept.equals(snapshots[key])
    # Regeneration is explicit and reapplies the definitions to the reset data.
    rebuilt = workspace_manager.regenerate_enriched(store)
    assert rebuilt.revision == 3 and len(rebuilt.data) == 6  # the duplicate is back
    assert not fresh(store, saved["revenue"].provenance)  # revision 2 was used: still Outdated
    # Deleting a saved table: only it goes; nothing else is touched.
    impact = workspace_manager.deletion_impact(store, saved["filtered"].artifact_id)
    assert impact.users.artifacts == () and impact.users.results == ()
    workspace_manager.delete_artifact(store, saved["filtered"].artifact_id)
    assert {a.name for a in workspace_manager.get_artifacts(store)} == {
        "Revenue by city",
        "Monthly revenue",
        "Revenue chart",
    }
    assert managed[0] == fingerprint(dataset_manager.get_original(store))  # never changed


def test_failed_operations_keep_every_result_and_the_budget_refuses_cleanly(store) -> None:
    build(store)
    before = store[workspace_manager.WORKSPACE_KEY]
    usage = workspace_manager.get_usage(store)
    workspace_manager.set_limits(store, AnalysisLimits(max_retained_bytes=usage.retained_bytes))
    for attempt in (
        lambda: workspace_manager.run_filters(store, CLEANED, NOT_OSLO),
        lambda: workspace_manager.run_group_by(
            store, CLEANED, GroupConfig(("order_id",), (Measure(F.ROW_COUNT, None, "n"),))
        ),
        lambda: workspace_manager.run_trend(
            store, ENRICHED, TrendConfig("day", Period.DAY, (Measure(F.ROW_COUNT, None, "n"),))
        ),
        lambda: workspace_manager.add_calculated_column(
            store,
            "Double",
            Calculation(Operation.MULTIPLY, (Operand(column="amount"), Operand(value="2"))),
        ),
        lambda: workspace_manager.run_group_by(
            store, CLEANED, GroupConfig(("missing",), (Measure(F.ROW_COUNT, None, "n"),))
        ),
        lambda: workspace_manager.run_chart(
            store, CLEANED, ChartConfig(ChartType.HISTOGRAM, value="city")
        ),
    ):
        with pytest.raises(AnalysisError):
            attempt()
        assert store[workspace_manager.WORKSPACE_KEY] is before  # nothing changed
    after = workspace_manager.get_usage(store)
    assert (after.retained_bytes, after.results, after.artifacts) == (
        usage.retained_bytes,
        usage.results,
        usage.artifacts,
    )


def test_returned_data_never_reaches_stored_snapshots(store: dict) -> None:
    saved = build(store)
    stored = {
        "result": fingerprint(workspace_manager.get_result(store, WorkArea.GROUP_BY).data),
        "artifact": fingerprint(
            workspace_manager.get_artifact(store, saved["revenue"].artifact_id).data
        ),
        "enriched": fingerprint(workspace_manager.get_enriched(store).data),
    }
    for frame in (
        workspace_manager.get_result(store, WorkArea.GROUP_BY).data,
        workspace_manager.get_artifact(store, saved["revenue"].artifact_id).data,
        workspace_manager.get_enriched(store).data,
        workspace_manager.resolve_source(store, ENRICHED).data,
        workspace_manager.get_artifact_rows(store, saved["revenue"].artifact_id, 0, 2),
    ):
        frame.iloc[0, 0] = "changed"
    assert (
        fingerprint(workspace_manager.get_result(store, WorkArea.GROUP_BY).data) == stored["result"]
    )
    assert (
        fingerprint(workspace_manager.get_artifact(store, saved["revenue"].artifact_id).data)
        == stored["artifact"]
    )
    assert fingerprint(workspace_manager.get_enriched(store).data) == stored["enriched"]


def test_dataset_replacement_clears_every_analysis_trace(store: dict) -> None:
    build(store)
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    scoped = [
        k for k in store if isinstance(k, str) and "analysis" in k and k.startswith("dqs.dataset")
    ]
    assert scoped == []
    assert workspace_manager.get_usage(store).retained_bytes == 0
    assert [o.label for o in workspace_manager.list_sources(store)] == [
        "Cleaned · v1",
        "Original · v1",
    ]


# --- The whole page ------------------------------------------------------------------


class Store(MutableMapping):
    def __init__(self, state) -> None:
        self.state = state

    def __getitem__(self, key):
        return self.state[key]

    def __setitem__(self, key, value) -> None:
        self.state[key] = value

    def __delitem__(self, key) -> None:
        del self.state[key]

    def __iter__(self):
        return iter(list(self.state.keys()))

    def __len__(self) -> int:
        return len(list(self.state.keys()))

    def __contains__(self, key) -> bool:
        return key in self.state


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def test_the_page_renders_every_area_through_changes(make_app: Callable[[], AppTest]) -> None:
    store: dict = {}
    import_orders(store)
    saved = build(store)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page("views/analysis_page.py")
    check(app.run())
    labels = [e.label for e in app.expander]
    assert [area.label for area in WorkArea] == [
        label for label in labels if label in {a.label for a in WorkArea}
    ]
    assert len(app.get("plotly_chart")) >= 2  # the chart and its saved copy
    # A selected saved table that is deleted while charts and results depend on it.
    live = Store(app.session_state)
    revenue = SourceRef.saved_table(saved["revenue"].artifact_id)
    check(next(w for w in app.selectbox if str(w.key).endswith(".source")).set_value(revenue).run())
    workspace_manager.delete_artifact(live, saved["revenue"].artifact_id)
    cleaning_manager.reset_to_original(live)  # and Cleaned changes underneath everything
    check(app.run())
    assert next(w for w in app.selectbox if str(w.key).endswith(".source")).value == CLEANED
    warnings = "\n".join(str(w.value) for w in app.warning)
    assert "Outdated" in warnings
