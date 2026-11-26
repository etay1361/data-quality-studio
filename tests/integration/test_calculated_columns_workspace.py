"""Calculated Columns through the workspace manager, with real data and cleaning."""

import pytest

from core.cleaning.conversion import ConvertType
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import AnalysisLimits, SourceKind, SourceRef, WorkArea
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.data_types import ImportOptions
from core.common.exceptions import (
    AnalysisConfigError,
    AnalysisDependencyError,
    AnalysisError,
    AnalysisLimitError,
)
from core.common.filter_types import FilterCondition, FilterConfig, FilterOperator
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager, workspace_manager

CSV = "id,city,amount,qty\nA,Paris,10,2\nB,Rome,20,3\nA,Paris,10,2\nC,Oslo,5,0\n"
ENRICHED, CLEANED = SourceRef.enriched(), SourceRef.cleaned()
Op = Operation
TOTAL = Calculation(Op.MULTIPLY, (Operand(column="amount"), Operand(column="qty")))
DOUBLE = Calculation(Op.MULTIPLY, (Operand(column="Total"), Operand(value="2")))
PER_UNIT = Calculation(Op.DIVIDE, (Operand(column="amount"), Operand(column="qty")))


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    dataset_manager.import_dataset(
        session, read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    )
    workspace_manager.create_enriched(session, CLEANED)
    return session


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def enriched(store: dict):
    return workspace_manager.get_enriched(store)


def managed(store: dict) -> tuple:
    dataset = dataset_manager.get_dataset(store)
    return fingerprint(dataset.original), fingerprint(dataset.cleaned)


def test_adding_columns_makes_new_revisions_and_never_touches_the_datasets(store) -> None:
    before = managed(store)
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    added = workspace_manager.add_calculated_column(store, "Double", DOUBLE)
    assert added.revision == 3
    assert [c.name for c in added.columns] == ["Total", "Double"]
    assert added.columns[1].depends_on == ("Total",)
    assert added.data["Double"].tolist() == [40, 120, 40, 0]
    assert list(added.data.columns)[:4] == ["id", "city", "amount", "qty"]
    assert managed(store) == before
    names = [c.name for c in workspace_manager.enriched_columns(store)]
    assert names[-2:] == ["Total", "Double"]  # available at once


def test_results_reading_the_workspace_become_outdated_on_every_change(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    big = FilterConfig(conditions=(FilterCondition("Total", FilterOperator.AT_LEAST, value=20),))
    filtered = workspace_manager.run_filters(store, ENRICHED, big)
    assert filtered.data["id"].tolist() == ["A", "B", "A"]
    users = workspace_manager.enriched_users(store)
    assert users.results == (WorkArea.FILTERS.label,) and users.tables == ()
    workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)
    status = workspace_manager.freshness(store, filtered.provenance)
    assert status.reasons == ("The Enriched workspace it used was rebuilt (revision 2 to 3).",)
    assert workspace_manager.enriched_users(store).results == ()


def test_group_by_reads_calculated_columns(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    config = GroupConfig(("city",), (Measure(AggFunction.SUM, "Total", "Revenue"),))
    result = workspace_manager.run_group_by(store, ENRICHED, config)
    assert dict(zip(result.data["city"], result.data["Revenue"], strict=True)) == {
        "Oslo": 0,
        "Paris": 40,
        "Rome": 60,
    }


def test_division_by_zero_is_missing_not_infinite(store) -> None:
    added = workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)
    assert added.data["Per unit"].isna().tolist() == [False, False, False, True]


def test_a_preview_changes_nothing(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    before = store[workspace_manager.WORKSPACE_KEY]
    preview = workspace_manager.preview_calculation(store, "Double", DOUBLE, rows=2)
    assert list(preview.data.columns) == ["Total", "Double"]
    assert preview.data["Double"].tolist() == [40, 120]
    assert preview.rows == 4 and preview.revision == 2
    assert store[workspace_manager.WORKSPACE_KEY] is before
    with pytest.raises(AnalysisConfigError, match="already used"):
        workspace_manager.preview_calculation(store, "total", DOUBLE)


def test_failures_keep_the_workspace_exactly_as_it_was(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    before = store[workspace_manager.WORKSPACE_KEY]
    text_sum = Calculation(Op.ADD, (Operand(column="city"), Operand(value="1")))
    with pytest.raises(AnalysisConfigError, match="holds Text values"):
        workspace_manager.add_calculated_column(store, "Bad", text_sum)
    with pytest.raises(AnalysisConfigError, match="already used"):
        workspace_manager.add_calculated_column(store, "TOTAL", PER_UNIT)
    workspace_manager.set_limits(store, AnalysisLimits(max_retained_bytes=1))
    with pytest.raises(AnalysisLimitError):
        workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)
    assert store[workspace_manager.WORKSPACE_KEY] is before
    assert enriched(store).revision == 2


def test_an_outdated_workspace_must_be_regenerated_explicitly(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    apply(store, RemoveDuplicateRows())  # the base changes
    assert len(enriched(store).data) == 4  # kept as it was, not rebuilt
    with pytest.raises(AnalysisDependencyError, match="Regenerate it first"):
        workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)
    with pytest.raises(AnalysisDependencyError, match="Regenerate it first"):
        workspace_manager.update_calculated_column(store, "Total", "Total", PER_UNIT)
    rebuilt = workspace_manager.regenerate_enriched(store)
    assert rebuilt.revision == 3 and rebuilt.data["Total"].tolist() == [20, 60, 0]
    assert workspace_manager.get_enriched_summary(store).freshness.is_current
    workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)


def test_regeneration_refuses_definitions_the_new_base_breaks(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    apply(store, ConvertType(("qty",), "text"))  # qty is now text in Cleaned
    with pytest.raises(AnalysisError, match="holds Text values"):
        workspace_manager.regenerate_enriched(store)
    assert enriched(store).revision == 2
    assert enriched(store).data["Total"].tolist() == [20, 60, 20, 0]


def test_edits_recompute_dependents_rename_references_and_refuse_breakage(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    workspace_manager.add_calculated_column(store, "Double", DOUBLE)
    plus_one = Calculation(Op.ADD, (Operand(column="amount"), Operand(value="1")))
    edited = workspace_manager.update_calculated_column(store, "Total", "Gross", plus_one)
    assert [c.name for c in edited.columns] == ["Gross", "Double"]
    assert edited.columns[1].depends_on == ("Gross",)
    assert edited.data["Double"].tolist() == [22, 42, 22, 12]
    before = store[workspace_manager.WORKSPACE_KEY]
    upper = Calculation(Op.UPPER, (Operand(column="city"),))
    with pytest.raises(AnalysisDependencyError, match="would break"):
        workspace_manager.update_calculated_column(store, "Gross", "Gross", upper)
    forward = Calculation(Op.NEGATE, (Operand(column="Double"),))
    with pytest.raises(AnalysisConfigError, match="not in the data"):
        workspace_manager.update_calculated_column(store, "Gross", "Gross", forward)
    assert store[workspace_manager.WORKSPACE_KEY] is before


def test_removal_names_dependents_and_removes_them_only_when_confirmed(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    workspace_manager.add_calculated_column(store, "Double", DOUBLE)
    workspace_manager.add_calculated_column(store, "Per unit", PER_UNIT)
    with pytest.raises(AnalysisDependencyError, match="“Total” is used by “Double”"):
        workspace_manager.remove_calculated_columns(store, "Total")
    assert enriched(store).revision == 4
    removed = workspace_manager.remove_calculated_columns(store, "Total", with_dependents=True)
    assert removed == ("Total", "Double")
    left = enriched(store)
    assert [c.name for c in left.columns] == ["Per unit"]
    assert list(left.data.columns) == ["id", "city", "amount", "qty", "Per unit"]


def test_saved_enriched_tables_record_the_revision_and_stay_as_saved(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    saved = workspace_manager.save_enriched_table(store, "Orders with totals")
    assert saved.area is WorkArea.CALCULATED_COLUMNS
    assert saved.config["revision"] == 2 and saved.config["columns"][0]["name"] == "Total"
    assert workspace_manager.provenance_label(saved.provenance) == "Enriched workspace (revision 2)"
    assert workspace_manager.freshness(store, saved.provenance).is_current
    assert workspace_manager.enriched_users(store).tables == ("Orders with totals",)
    # It can never become the workspace's base (it depends on the workspace).
    refs = [o.ref for o in workspace_manager.enriched_base_options(store)]
    assert SourceRef.saved_table(saved.artifact_id) not in refs
    data = saved.data.copy()
    workspace_manager.remove_calculated_columns(store, "Total")
    assert not workspace_manager.freshness(store, saved.provenance).is_current
    workspace_manager.discard_enriched(store)
    kept = workspace_manager.get_artifact(store, saved.artifact_id)
    assert kept.data.equals(data) and "Total" in kept.data.columns


def test_unchanged_columns_are_shared_with_the_previous_revision(store) -> None:
    usage = workspace_manager.get_usage(store).retained_bytes
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    grown = workspace_manager.get_usage(store).retained_bytes - usage
    column_bytes = enriched(store).data["Total"].memory_usage(index=False, deep=True)
    assert grown <= 2 * column_bytes + 512  # the new column, not another copy of the data


def test_dataset_replacement_clears_the_workspace(store) -> None:
    workspace_manager.add_calculated_column(store, "Total", TOTAL)
    dataset_manager.import_dataset(
        store,
        read_dataset(SourceFile("other.csv", b"x\n1\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert workspace_manager.get_enriched_summary(store) is None
    kinds = [o.ref.kind for o in workspace_manager.list_sources(store)]
    assert SourceKind.ENRICHED not in kinds
