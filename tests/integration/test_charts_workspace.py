"""Visualizations through the workspace manager, with real data and cleaning."""

import pandas as pd
import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import (
    AnalysisLimits,
    ArtifactKind,
    ResultDependency,
    SourceKind,
    SourceRef,
    WorkArea,
)
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.chart_types import ChartConfig, ChartSource, ChartType, SourceChoice
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisConfigError, AnalysisLimitError, AnalysisSourceError
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO2,Rome,20\nO3,Paris,30\nO4,Oslo,5\n"
CLEANED = SourceRef.cleaned()
F = AggFunction
COUNT = Measure(F.ROW_COUNT, None, "Orders")
NOT_OSLO = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Oslo"),)
)


def bar(choice=SourceChoice.SOURCE, key=None, category="city") -> ChartConfig:
    return ChartConfig(ChartType.BAR, ChartSource(choice, key), category=category, measure=COUNT)


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    return session


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def counts(result) -> dict:
    return dict(zip(result.data["Category"], result.data["Orders"], strict=True))


def test_a_chart_of_the_selected_source(store: dict) -> None:
    before = fingerprint(dataset_manager.get_cleaned(store))
    result = workspace_manager.run_chart(store, CLEANED, bar())
    assert counts(result) == {"Paris": 2, "Rome": 2, "Oslo": 1}
    summary = workspace_manager.get_result_summary(store, WorkArea.VISUALIZATIONS)
    assert ChartConfig.from_config(summary.config) == bar()
    assert summary.provenance.input == CLEANED and summary.details["input_rows"] == 5
    original = workspace_manager.run_chart(store, SourceRef.original(), bar())
    assert workspace_manager.provenance_label(original.provenance) == "Original · v1"
    assert fingerprint(dataset_manager.get_cleaned(store)) == before


def test_charts_of_the_applied_filters_and_of_work_area_results(store: dict) -> None:
    filters = workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    filtered = workspace_manager.run_chart(store, CLEANED, bar(SourceChoice.APPLIED_FILTERS))
    assert "Oslo" not in counts(filtered)
    assert ResultDependency(filters.result_id, WorkArea.FILTERS) in filtered.provenance.dependencies
    grouped = workspace_manager.run_group_by(
        store, CLEANED, GroupConfig(("city",), (Measure(F.SUM, "amount", "Revenue"),))
    )
    by_group = ChartConfig(
        ChartType.DONUT,
        ChartSource(SourceChoice.GROUP_BY),
        category="city",
        measure=Measure(F.SUM, "Revenue", "Revenue"),
    )
    donut = workspace_manager.run_chart(store, CLEANED, by_group)
    assert dict(zip(donut.data["Category"], donut.data["Revenue"], strict=True)) == {
        "Rome": 40,
        "Paris": 40,
        "Oslo": 5,
    }
    assert ResultDependency(grouped.result_id, WorkArea.GROUP_BY) in donut.provenance.dependencies
    # A new Group By run makes the chart Outdated; it is never recomputed by itself.
    workspace_manager.run_group_by(
        store, CLEANED, GroupConfig(("city",), (Measure(F.SUM, "amount", "Revenue"),))
    )
    summary = workspace_manager.get_result_summary(store, WorkArea.VISUALIZATIONS)
    assert not workspace_manager.freshness(store, summary.provenance).is_current
    assert workspace_manager.get_result(store, WorkArea.VISUALIZATIONS).result_id == donut.result_id


def test_unavailable_chart_sources_are_refused_never_replaced(store: dict) -> None:
    previous = workspace_manager.run_chart(store, CLEANED, bar())
    for config in (
        bar(SourceChoice.APPLIED_FILTERS),  # no filters applied
        bar(SourceChoice.GROUP_BY),  # no Group By result
        bar(SourceChoice.TRENDS),
        bar(SourceChoice.SAVED_TABLE, "deleted-table"),
    ):
        with pytest.raises(AnalysisSourceError):
            workspace_manager.run_chart(store, CLEANED, config)
    with pytest.raises(AnalysisConfigError, match="holds Text values"):
        workspace_manager.run_chart(store, CLEANED, ChartConfig(ChartType.HISTOGRAM, value="city"))
    workspace_manager.set_limits(store, AnalysisLimits(max_retained_bytes=1))
    with pytest.raises(AnalysisLimitError):
        workspace_manager.run_chart(store, CLEANED, bar())
    current = workspace_manager.get_result(store, WorkArea.VISUALIZATIONS)
    assert current.result_id == previous.result_id


def test_enriched_and_saved_table_sources(store: dict) -> None:
    workspace_manager.create_enriched(store, CLEANED)
    double = Calculation(Operation.MULTIPLY, (Operand(column="amount"), Operand(value="2")))
    workspace_manager.add_calculated_column(store, "Double", double)
    histogram = ChartConfig(ChartType.HISTOGRAM, value="Double")
    chart = workspace_manager.run_chart(store, SourceRef.enriched(), histogram)
    assert int(chart.data["Count"].sum()) == 5
    workspace_manager.run_filters(store, CLEANED, NOT_OSLO)
    table = workspace_manager.save_table(store, WorkArea.FILTERS, "No Oslo")
    from_table = workspace_manager.run_chart(
        store, CLEANED, bar(SourceChoice.SAVED_TABLE, table.artifact_id)
    )
    assert "Oslo" not in counts(from_table)
    source = ChartSource(SourceChoice.SAVED_TABLE, table.artifact_id)
    assert workspace_manager.chart_status_input(store, CLEANED, source) == SourceRef.saved_table(
        table.artifact_id
    )


def test_saved_charts_keep_their_exact_data_and_become_outdated(store: dict) -> None:
    workspace_manager.run_chart(store, CLEANED, bar())
    first = workspace_manager.save_chart(store, "Orders by city")
    box = ChartConfig(ChartType.BOX, value="amount")
    workspace_manager.run_chart(store, CLEANED, box)
    second = workspace_manager.save_chart(store, "Amount spread")
    saved = workspace_manager.list_saved_charts(store)
    assert [a.name for a in saved] == ["Orders by city", "Amount spread"]
    assert {a.kind for a in saved} == {ArtifactKind.CHART}
    assert ChartConfig.from_config(first.config["settings"]) == bar()
    assert first.config["details"]["categories"] == 3
    snapshot = first.data.copy()
    apply(store, RemoveDuplicateRows())  # Rome now has one order
    assert not workspace_manager.freshness(store, first.provenance).is_current
    kept = workspace_manager.get_artifact(store, first.artifact_id)
    assert kept.data.equals(snapshot) and counts(kept)["Rome"] == 2  # as saved
    assert second.artifact_id != first.artifact_id
    # Saved charts are not table sources.
    kinds = {o.ref.kind for o in workspace_manager.list_sources(store)}
    assert SourceKind.SAVED_TABLE not in kinds
    with pytest.raises(AnalysisSourceError):
        workspace_manager.run_chart(
            store, CLEANED, bar(SourceChoice.SAVED_TABLE, first.artifact_id)
        )


def test_saving_without_a_chart_and_dataset_replacement(store: dict) -> None:
    with pytest.raises(AnalysisSourceError, match="generate it first"):
        workspace_manager.save_chart(store, "Nothing")
    workspace_manager.run_chart(store, CLEANED, bar())
    workspace_manager.save_chart(store, "Kept until replaced")
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert workspace_manager.list_saved_charts(store) == ()
    assert workspace_manager.get_result(store, WorkArea.VISUALIZATIONS) is None


def test_chart_data_is_small_whatever_the_source_size(store: dict) -> None:
    rows = 50_000
    big = pd.DataFrame({"c": [f"k{i % 2000}" for i in range(rows)], "v": range(rows)})
    csv = big.to_csv(index=False).encode()
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("big.csv", csv), ImportOptions()), confirm_replace=True
    )
    result = workspace_manager.run_chart(
        store, CLEANED, ChartConfig(ChartType.BAR, category="c", measure=COUNT)
    )
    assert len(result.data) == 21  # 20 categories and Other
    assert result.details["other_categories"] == 1980
