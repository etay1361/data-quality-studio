"""Trend Analysis through the workspace manager, with real data and cleaning."""

import pandas as pd
import pytest

from core.cleaning.conversion import ConvertType
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import (
    AnalysisLimits,
    InputChoice,
    ResultDependency,
    SourceRef,
    WorkArea,
)
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.data_types import ImportOptions
from core.common.exceptions import AnalysisConfigError, AnalysisLimitError, AnalysisSourceError
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.common.trend_types import Period, TrendConfig
from core.exporting import tabular_export
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = (
    "order_id,city,day,amount\n"
    "O1,Paris,2024-01-05,10\n"
    "O2,Rome,2024-01-20,20\n"
    "O2,Rome,2024-01-20,20\n"
    "O3,Paris,2024-03-02,30\n"
    "O4,Oslo,,5\n"
)
CLEANED = SourceRef.cleaned()
F = AggFunction
MONTHLY = TrendConfig(
    "day",
    Period.MONTH,
    (Measure(F.ROW_COUNT, None, "Orders"), Measure(F.SUM, "amount", "Revenue")),
    changes=True,
    window=2,
)
NOT_ROME = FilterConfig(
    conditions=(FilterCondition("city", FilterOperator.NOT_EQUALS, value="Rome"),)
)


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    apply(session, ConvertType(("day",), "datetime"))  # imported text becomes dates (v2)
    return session


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def column(result, name: str) -> list:
    return [None if pd.isna(v) else v for v in result.data[name].astype(object)]


def test_a_trend_of_the_selected_source(store: dict) -> None:
    before = fingerprint(dataset_manager.get_cleaned(store))
    result = workspace_manager.run_trend(store, CLEANED, MONTHLY)
    assert column(result, "Period") == ["2024-01", "2024-02", "2024-03"]
    assert column(result, "Status") == ["Partial", "No data", "Partial"]
    assert column(result, "Orders") == [3, 0, 1]
    assert column(result, "Revenue") == [50, None, 30]
    assert column(result, "Orders change") == [None, -3, 1]
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    assert summary.details["undated_rows"] == 1 and summary.details["empty_periods"] == 1
    assert list(summary.details["partial_periods"]) == ["2024-01", "2024-03"]
    assert summary.details["zero_denominators"] == 1  # February's 0 orders as a base
    assert TrendConfig.from_config(summary.config) == MONTHLY
    assert fingerprint(dataset_manager.get_cleaned(store)) == before


def test_a_trend_of_the_applied_filters_reads_that_exact_run(store: dict) -> None:
    filters = workspace_manager.run_filters(store, CLEANED, NOT_ROME)
    settings = TrendConfig(**{**MONTHLY.__dict__, "input": InputChoice.APPLIED_FILTERS})
    result = workspace_manager.run_trend(store, CLEANED, settings)
    assert column(result, "Orders") == [1, 0, 1]
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    assert ResultDependency(filters.result_id, WorkArea.FILTERS) in summary.provenance.dependencies
    workspace_manager.run_filters(store, CLEANED, NOT_ROME)
    status = workspace_manager.get_result_status(store, WorkArea.TRENDS, selected_input=CLEANED)
    assert not status.freshness.is_current


def test_unusable_applied_filters_are_refused_and_failures_keep_the_result(store) -> None:
    previous = workspace_manager.run_trend(store, CLEANED, MONTHLY)
    settings = TrendConfig(**{**MONTHLY.__dict__, "input": InputChoice.APPLIED_FILTERS})
    with pytest.raises(AnalysisSourceError):
        workspace_manager.run_trend(store, CLEANED, settings)
    by_city = TrendConfig("city", Period.MONTH, (Measure(F.ROW_COUNT, None, "n"),))
    with pytest.raises(AnalysisConfigError, match="not dates"):
        workspace_manager.run_trend(store, CLEANED, by_city)
    with pytest.raises(AnalysisConfigError, match="not another result"):
        workspace_manager.run_trend(store, SourceRef.result(previous.result_id), MONTHLY)
    workspace_manager.set_limits(store, AnalysisLimits(max_retained_bytes=1))
    with pytest.raises(AnalysisLimitError):
        workspace_manager.run_trend(store, CLEANED, MONTHLY)
    assert workspace_manager.get_result(store, WorkArea.TRENDS).result_id == previous.result_id


def test_results_become_outdated_when_cleaned_changes(store: dict) -> None:
    workspace_manager.run_trend(store, CLEANED, MONTHLY)
    apply(store, RemoveDuplicateRows())
    status = workspace_manager.get_result_status(store, WorkArea.TRENDS, selected_input=CLEANED)
    assert not status.freshness.is_current
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    assert workspace_manager.provenance_label(summary.provenance) == "Cleaned · v2"


def test_enriched_and_saved_sources(store: dict) -> None:
    workspace_manager.create_enriched(store, CLEANED)
    week_start = Calculation(Operation.START_OF, (Operand(column="day"),), {"unit": "month"})
    workspace_manager.add_calculated_column(store, "Month start", week_start)
    quarterly = TrendConfig("Month start", Period.QUARTER, (Measure(F.ROW_COUNT, None, "n"),))
    enriched = workspace_manager.run_trend(store, SourceRef.enriched(), quarterly)
    assert column(enriched, "Period") == ["2024-Q1"] and column(enriched, "n") == [4]
    saved = workspace_manager.save_table(store, WorkArea.TRENDS, "Quarterly orders")
    assert saved.area is WorkArea.TRENDS
    grouped = workspace_manager.run_group_by(
        store,
        SourceRef.saved_table(saved.artifact_id),
        GroupConfig(("Status",), (Measure(F.SUM, "n", "Orders"),)),
    )
    assert column(grouped, "Orders") == [4]
    workspace_manager.add_calculated_column(
        store,
        "Double",
        Calculation(Operation.MULTIPLY, (Operand(column="amount"), Operand(value="2"))),
    )
    assert not workspace_manager.freshness(store, saved.provenance).is_current
    assert workspace_manager.get_artifact(store, saved.artifact_id).data.equals(saved.data)


def test_trends_export_completely(store: dict) -> None:
    result = workspace_manager.run_trend(store, CLEANED, MONTHLY)
    text = tabular_export.csv_export(result.data, "x").data.decode("utf-8-sig")
    lines = text.split("\r\n")
    assert lines[0].startswith("Period,Period start,Status,Orders,Orders change")
    assert lines[2].startswith("2024-02,2024-02-01,No data,0,-3,-100")
    assert tabular_export.xlsx_export(result.data, "x").data
