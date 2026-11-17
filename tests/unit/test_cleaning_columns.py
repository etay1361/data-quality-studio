"""Column management (core/cleaning/columns.py), run through the pipeline."""

import dataclasses

import numpy as np
import pandas as pd
import pytest

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.snapshots import make_snapshot
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningConfigError, CleaningOperationError


def stored(columns: dict | None = None, frame: pd.DataFrame | None = None) -> pd.DataFrame:
    return make_snapshot(frame if frame is not None else pd.DataFrame(columns))


def sample() -> pd.DataFrame:
    return stored(
        {
            "id": pd.array(["a", "b", "c"], dtype="str"),
            "amount": [1.5, np.nan, 3.0],
            "count": pd.array([1, None, 3], dtype="Int64"),
        }
    )


def run(operation, data: pd.DataFrame):
    return run_operation(operation, data).result


# --- Configuration -------------------------------------------------------------------


def test_protocol_frozen_and_described() -> None:
    rename = RenameColumns({"a": "b", "c": "d"})
    delete = DeleteColumns(("a", "b"))
    for operation in (rename, delete):
        assert isinstance(operation, CleaningOperation)
        with pytest.raises(dataclasses.FrozenInstanceError):
            operation.columns = ()
    assert rename.renames == (("a", "b"), ("c", "d"))  # an immutable, ordered mapping
    assert rename.columns == ("a", "c")
    assert RenameColumns((("a", "b"),)).renames == (("a", "b"),)
    assert rename.describe() == 'Rename "a" to "b", "c" to "d"'
    assert delete.describe() == 'Delete "a", "b"'


@pytest.mark.parametrize(
    ("renames", "message"),
    [
        ({}, "at least one column"),
        ((("a",),), "current name and a new name"),
        ({"a": ""}, "non-empty text"),
        ({"a": "   "}, "non-empty text"),
        ({"a": 5}, "non-empty text"),
        ({"a": " b"}, "spaces at its start or end"),
        ({"a": "a"}, "already has the name"),
        ({"a": "x", "b": "x"}, "same new name"),
        ((("a", "x"), ("a", "y")), "only once"),
        ({"": "x"}, "by their names"),
    ],
)
def test_invalid_renames_are_refused_on_creation(renames, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        RenameColumns(renames)


def test_invalid_deletions_are_refused_on_creation() -> None:
    with pytest.raises(CleaningConfigError, match="at least one column"):
        DeleteColumns(())
    with pytest.raises(CleaningConfigError, match="only once"):
        DeleteColumns(("a", "a"))


# --- Renaming ------------------------------------------------------------------------


def test_renaming_changes_only_names() -> None:
    data = sample()
    result = run(RenameColumns({"amount": "price"}), data)
    after = result.data
    assert list(after.columns) == ["id", "price", "count"]
    assert after.columns.dtype == data.columns.dtype  # the label type is kept
    for position in range(3):
        pd.testing.assert_series_equal(
            after.iloc[:, position], data.iloc[:, position], check_names=False
        )
    assert np.shares_memory(after["price"].to_numpy(), data["amount"].to_numpy())  # no copy
    assert result.summary.columns_removed == ("amount",)
    assert result.summary.columns_added == ("price",)
    assert result.summary.cells_changed == 0 and result.summary.rows_removed == 0
    assert dict(result.resolved_params["renamed"]) == {"amount": "price"}


def test_names_can_be_swapped_and_chained() -> None:
    data = sample()
    swapped = run(RenameColumns({"id": "amount", "amount": "id"}), data).data
    assert list(swapped.columns) == ["amount", "id", "count"]
    assert swapped["id"].tolist()[0] == 1.5  # the data moved with the name
    chained = run(RenameColumns({"id": "count", "count": "total"}), data).data
    assert list(chained.columns) == ["count", "amount", "total"]


def test_names_that_would_collide_are_refused() -> None:
    data = sample()
    with pytest.raises(CleaningOperationError, match='cannot be renamed to "count"'):
        run(RenameColumns({"amount": "count"}), data)
    case = run(RenameColumns({"amount": "Count"}), data)  # names are compared exactly
    assert list(case.data.columns) == ["id", "Count", "count"]


def test_unknown_and_duplicate_columns_are_refused() -> None:
    with pytest.raises(CleaningOperationError, match='"missing" is not in the data'):
        run(RenameColumns({"missing": "x"}), sample())
    twins = stored(frame=pd.DataFrame([[1, 2, 3]], columns=["a", "a", "b"]))
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        run(RenameColumns({"a": "x"}), twins)
    with pytest.raises(CleaningOperationError, match="already has that name"):
        run(RenameColumns({"b": "a"}), twins)  # never creates more duplicates
    other = run(RenameColumns({"b": "c"}), twins).data  # other columns are unaffected
    assert list(other.columns) == ["a", "a", "c"]


def test_unusual_labels() -> None:
    data = stored(frame=pd.DataFrame({0: [1], "x": [2], 2.5: [3]}))
    after = run(RenameColumns({"0": "zero", "2.5": "half"}), data).data
    assert list(after.columns) == ["zero", "x", "half"]
    kept = run(RenameColumns({"x": "y"}), data).data
    assert list(kept.columns) == [0, "y", 2.5] and type(kept.columns[0]) is int
    clash = stored(frame=pd.DataFrame({1: [1], "b": [2]}))
    with pytest.raises(CleaningOperationError, match="already has that name"):
        run(RenameColumns({"b": "1"}), clash)  # "1" would read as the label 1
    named = stored(frame=pd.DataFrame({"a": [1]}).rename_axis("fields", axis=1))
    assert run(RenameColumns({"a": "b"}), named).data.columns.name == "fields"


def test_names_with_inner_spaces_and_unicode_are_allowed() -> None:
    after = run(RenameColumns({"id": "order id", "amount": "Betrag €"}), sample()).data
    assert list(after.columns)[:2] == ["order id", "Betrag €"]


# --- Deleting ------------------------------------------------------------------------


def test_deleting_keeps_the_other_columns_in_order() -> None:
    data = sample()
    result = run(DeleteColumns(("amount",)), data)
    assert list(result.data.columns) == ["id", "count"]
    pd.testing.assert_series_equal(result.data["count"], data["count"])
    assert result.summary.columns_removed == ("amount",)
    assert result.summary.cells_changed == 0
    assert result.resolved_params["deleted"] == ("amount",)
    assert result.resolved_params["remaining_columns"] == 2


def test_deleting_every_column_is_refused() -> None:
    with pytest.raises(CleaningOperationError, match="at least one column"):
        run(DeleteColumns(("id", "amount", "count")), sample())


def test_deletion_selects_columns_safely() -> None:
    twins = stored(frame=pd.DataFrame([[1, 2, 3]], columns=["a", "a", 0]))
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        run(DeleteColumns(("a",)), twins)
    after = run(DeleteColumns(("0",)), twins).data
    assert list(after.columns) == ["a", "a"]
    with pytest.raises(CleaningOperationError, match="not in the data"):
        run(DeleteColumns(("nope",)), sample())


# --- Empty data, labels, determinism -------------------------------------------------


def test_empty_datasets() -> None:
    empty = stored({"a": pd.Series([], dtype=float), "b": pd.Series([], dtype="str")})
    renamed = run_operation(RenameColumns({"a": "x"}), empty)
    assert renamed.changes_data and list(renamed.result.data.columns) == ["x", "b"]
    deleted = run_operation(DeleteColumns(("a",)), empty)
    assert deleted.changes_data and list(deleted.result.data.columns) == ["b"]


def test_rows_keep_their_labels_and_order() -> None:
    data = stored(frame=pd.DataFrame({"a": [1, 2], "b": [3, 4]}, index=["y", "x"]))
    for operation in (RenameColumns({"a": "c"}), DeleteColumns(("a",))):
        assert list(run(operation, data).data.index) == ["y", "x"]


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = sample()
    for operation in (RenameColumns({"id": "key", "count": "n"}), DeleteColumns(("amount",))):
        first, second = run(operation, data).data, run(operation, data).data
        assert fingerprint(first) == fingerprint(second)
        preview = build_preview(operation, data, dataset_id="d", base_version=1, base_step_id="s")
        recompute_for_apply(preview, data)
    assert list(data.columns) == ["id", "amount", "count"]  # the input never changes
