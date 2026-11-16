"""Missing-value and duplicate actions through the cleaning state (real imports, no UI)."""

import pandas as pd
import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMissing
from core.cleaning.snapshots import frame_allocations
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import CleaningConfigError, CleaningOperationError
from core.common.quality_types import Freshness, QualityConfig
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager as cm
from state import dataset_manager, quality_manager, session_manager

CSV = (
    "order_id,amount,city,paid\n"
    "O1,10,Paris,true\n"
    "O2,,Rome,false\n"
    "O3,30,,true\n"
    "O1,10,Paris,true\n"  # duplicate of the first row
    "O4,,Paris,\n"
    "O5,N/A,N/A,false\n"  # text markers are values, not missing
)
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    parsed = read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    dataset_manager.import_dataset(session, parsed)
    return session


def apply(store: dict, operation) -> cm.CleaningOutcome:
    return cm.apply_preview(store, cm.create_preview(store, operation))


def cleaned(store: dict) -> pd.DataFrame:
    return dataset_manager.get_cleaned(store)


def active(store: dict):
    return store[session_manager.ACTIVE_DATASET_KEY]


def test_imported_types_as_used_below(store) -> None:
    data = cleaned(store)
    # "N/A" makes amount text; an empty cell is missing. Booleans with gaps are objects.
    assert str(data["amount"].dtype) == "str" and data["amount"].isna().sum() == 2
    assert data["paid"].dtype == object and data["paid"].isna().sum() == 1


@pytest.mark.parametrize(
    ("operation", "column", "expected"),
    [
        (FillMissing(("city",), "value", "Unknown"), "city", ["Paris", "Rome", "Unknown"]),
        (FillMissing(("city",), "mode"), "city", ["Paris", "Rome", "Paris"]),
        (FillMissing(("city",), "forward_fill"), "city", ["Paris", "Rome", "Rome"]),
        (FillMissing(("paid",), "value", False), "paid", [True, False, True, True, False]),
    ],
)
def test_fills_preview_apply_and_record_their_settings(store, operation, column, expected) -> None:
    original = dataset_manager.get_original(store).copy(deep=True)
    preview = cm.create_preview(store, operation)
    assert preview.changes_data and dataset_manager.get_versions(store).cleaned == 1
    pd.testing.assert_frame_equal(cleaned(store), original)  # previews change nothing

    outcome = cm.apply_preview(store, preview)
    assert outcome.data_changed and outcome.version == 2
    after = cleaned(store)
    assert after[column].tolist()[: len(expected)] == expected
    assert after[column].dtype == original[column].dtype
    assert after[after["city"] == "N/A"].shape[0] == 1  # the text marker is untouched
    step = cm.get_history(store)[-1]
    assert step.description == operation.describe()
    assert step.operation_type == "fill_missing"
    assert step.resolved_params == preview.resolved_params
    assert step.summary.cells_changed == step.resolved_params["filled"][column]
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), original)


def test_statistics_on_text_columns_fail_without_changing_anything(store) -> None:
    before = active(store)
    with pytest.raises(CleaningOperationError, match="needs numbers"):
        cm.create_preview(store, FillMissing(("amount",), "mean"))  # "N/A" made it text
    with pytest.raises(CleaningConfigError):
        FillMissing(("amount",), "average")
    assert active(store) is before and cm.get_preview(store) is None


def test_drop_rows_and_remove_duplicates(store) -> None:
    removed = apply(store, RemoveDuplicateRows())
    assert removed.version == 2
    assert cleaned(store)["order_id"].tolist() == ["O1", "O2", "O3", "O4", "O5"]
    step = cm.get_history(store)[-1]
    assert step.summary.rows_removed == 1 and step.resolved_params["removed_rows"] == 1

    dropped = apply(store, DropMissingRows(("amount", "city")))
    assert dropped.version == 3
    assert cleaned(store)["order_id"].tolist() == ["O1", "O5"]
    assert list(cleaned(store).index) == [0, 5]  # original row labels are kept
    assert cm.get_history(store)[-1].summary.rows_removed == 3


def test_no_op_operations_create_no_step(store) -> None:
    apply(store, RemoveDuplicateRows())
    before = active(store)
    for operation in (
        RemoveDuplicateRows(),  # nothing left to remove
        FillMissing(("order_id",), "value", "X"),  # no missing order IDs
        DropMissingRows(("order_id",)),
    ):
        preview = cm.create_preview(store, operation)
        assert not preview.changes_data
        outcome = cm.apply_preview(store, preview)
        assert not outcome.data_changed and outcome.version == 2
    assert active(store) is before and len(cm.get_history(store)) == 2


def test_restore_and_reset_after_cleaning(store) -> None:
    original = dataset_manager.get_original(store)
    apply(store, RemoveDuplicateRows())
    filled_step = apply(store, FillMissing(("city",), "value", "Unknown"))
    apply(store, DropMissingRows(("amount",)))
    entries = cm.get_history(store)
    cm.restore_step(store, filled_step.step_id)
    assert cleaned(store)["city"].isna().sum() == 0 and len(cleaned(store)) == 5
    cm.restore_step(store, entries[1].step_id)
    assert cleaned(store)["city"].isna().sum() == 1
    outcome = cm.reset_to_original(store)
    assert outcome.version == 7
    pd.testing.assert_frame_equal(cleaned(store), original)


def test_quality_results_follow_cleaning(store) -> None:
    config = QualityConfig()
    before = quality_manager.run_checks(store, CLEANED, config)
    original_run = quality_manager.run_checks(store, ORIGINAL, config)
    apply(store, FillMissing(("city",), "value", "Unknown"))
    assert quality_manager.freshness(store, before) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original_run) is Freshness.CURRENT
    after = quality_manager.run_checks(store, CLEANED, config)
    assert ("city", "missing_cells") in kinds(before)
    assert ("city", "missing_cells") not in kinds(after)  # the gap is filled...
    assert ("city", "suspected_marker") in kinds(after)  # ...and "Unknown" is flagged
    assert ("paid", "missing_cells") in kinds(after)  # other columns are unaffected
    assert after.identity.version == 2


def kinds(run) -> set:
    return {(columns[0] if columns else "", str(kind)) for columns, kind in _findings(run)}


def _findings(run):
    for tracked in run.findings:
        yield tracked.finding.columns, tracked.finding.kind


def test_failed_apply_leaves_state_unchanged(store) -> None:
    preview = cm.create_preview(store, FillMissing(("city",), "value", "Unknown"))
    apply(store, FillMissing(("city",), "mode"))  # the city gap is filled first
    before = active(store)
    with pytest.raises(Exception, match="changed since this preview"):
        cm.apply_preview(store, preview)
    assert active(store) is before


def test_unchanged_columns_are_shared_and_memory_is_accounted(store) -> None:
    apply(store, FillMissing(("city",), "value", "Unknown"))
    first = active(store).history.current.snapshot
    assert cm.get_usage(store).retained_bytes == 0  # only Original and current exist
    apply(store, FillMissing(("paid",), "value", False))
    usage = cm.get_usage(store)
    retained = usage.retained_bytes - usage.uncertain_bytes
    # Only the first step's own city column is retained; every other column is shared.
    city = frame_allocations(first[["city"]])
    city_bytes = sum(size for key, size in city.items() if key[0] != "unknown")
    assert 0 < retained <= city_bytes
    dataset = active(store)
    shared = set(frame_allocations(dataset.original)) & set(frame_allocations(dataset.cleaned))
    assert any(key[0] == "arrow" for key in shared)  # untouched text columns, never copied
