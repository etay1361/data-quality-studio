"""Renaming and deleting columns through the cleaning state (real imports, no UI)."""

import pandas as pd
import pytest

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import CleaningOperationError, StalePreviewError
from core.common.quality_types import Freshness, QualityConfig
from core.common.rule_types import InvalidReason, RangeParams, RequiredParams, RuleOutcome, RuleType
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling import profiler
from state import cleaning_manager as cm
from state import dataset_manager, quality_manager, session_manager

CSV = "order_id,amount,city,notes\nO1,10.5,Paris,x\nO2,20,Rome,\nO3,7,Rome,y\n"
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


def test_rename_and_delete_through_preview_and_apply(store) -> None:
    original = dataset_manager.get_original(store).copy(deep=True)
    preview = cm.create_preview(store, RenameColumns({"amount": "price", "city": "town"}))
    assert preview.changes_data and list(cleaned(store).columns)[1] == "amount"  # unchanged
    assert list(preview.sample_after.columns) == ["order_id", "price", "town", "notes"]
    assert cm.apply_preview(store, preview).version == 2
    assert apply(store, DeleteColumns(("notes",))).version == 3
    data = cleaned(store)
    assert list(data.columns) == ["order_id", "price", "town"]
    assert data["price"].tolist() == [10.5, 20.0, 7.0]
    steps = cm.get_history(store)
    assert steps[1].description == 'Rename "amount" to "price", "city" to "town"'
    assert steps[1].summary.columns_removed == ("amount", "city")
    assert steps[2].resolved_params["deleted"] == ("notes",)
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), original)
    assert active(store).history.initial.snapshot.columns.tolist() == list(original.columns)


def test_refused_column_actions_change_nothing(store) -> None:
    before = active(store)
    for operation, message in (
        (RenameColumns({"amount": "city"}), "already has that name"),
        (RenameColumns({"price": "x"}), "not in the data"),
        (DeleteColumns(("order_id", "amount", "city", "notes")), "at least one column"),
    ):
        with pytest.raises(CleaningOperationError, match=message):
            cm.create_preview(store, operation)
    assert active(store) is before and cm.get_preview(store) is None


def test_previews_become_stale_after_column_changes(store) -> None:
    stale = cm.create_preview(store, DeleteColumns(("notes",)))
    apply(store, RenameColumns({"notes": "remarks"}))
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, stale)
    with pytest.raises(CleaningOperationError, match='"notes" is not in the data'):
        cm.create_preview(store, DeleteColumns(("notes",)))  # the name is gone


def test_rules_on_renamed_or_deleted_columns_become_invalid(store) -> None:
    amount = quality_manager.create_rule(store, RuleType.RANGE, "amount", RangeParams(0, 100))
    city = quality_manager.create_rule(store, RuleType.REQUIRED, "city", RequiredParams())
    for rule in (amount, city):
        assert quality_manager.rule_validity(store, rule, CLEANED).is_valid
    apply(store, RenameColumns({"amount": "price"}))
    renamed = apply(store, DeleteColumns(("city",)))
    for rule in (amount, city):
        validity = quality_manager.rule_validity(store, rule, CLEANED)
        assert not validity.is_valid and validity.reason is InvalidReason.MISSING_COLUMN
        run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
        assert run.result.outcome is RuleOutcome.NOT_EVALUATED  # never redirected
        assert quality_manager.rule_validity(store, rule, ORIGINAL).is_valid  # Original is intact
    assert quality_manager.list_rules(store) == (amount, city)  # definitions are kept

    cm.restore_step(store, cm.get_history(store)[0].step_id)  # the names come back
    assert renamed.version < dataset_manager.get_versions(store).cleaned
    for rule in (amount, city):
        assert quality_manager.rule_validity(store, rule, CLEANED).is_valid


def test_freshness_profiling_and_quality_after_column_changes(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    original_run = quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    apply(store, RenameColumns({"city": "town"}))
    apply(store, DeleteColumns(("notes",)))
    assert quality_manager.freshness(store, run) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original_run) is Freshness.CURRENT
    after = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert {column for f in after.findings for column in f.finding.columns} <= {
        "order_id",
        "amount",
        "town",
    }
    profile = profiler.profile_dataset(dataset_manager.get_source(store, CLEANED).data)
    assert [column.name for column in profile.columns] == ["order_id", "amount", "town"]


def test_restore_and_reset_bring_columns_back(store) -> None:
    original = dataset_manager.get_original(store)
    apply(store, RenameColumns({"amount": "price"}))
    renamed = cm.get_history(store)[-1].step_id
    apply(store, DeleteColumns(("price", "notes")))
    assert list(cleaned(store).columns) == ["order_id", "city"]
    cm.restore_step(store, renamed)
    assert list(cleaned(store).columns) == ["order_id", "price", "city", "notes"]
    cm.reset_to_original(store)
    pd.testing.assert_frame_equal(cleaned(store), original)


def test_column_changes_retain_no_data(store) -> None:
    apply(store, RenameColumns({"amount": "price"}))
    apply(store, DeleteColumns(("notes",)))
    usage = cm.get_usage(store)
    assert usage.retained_bytes == usage.uncertain_bytes  # only column labels, no data
