"""Duplicate-row removal and shared operation support (core/cleaning/duplicates.py, support.py)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.snapshots import make_snapshot
from core.cleaning.support import changed_cells, resolve_columns, summarize, value_codes
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningOperationError

NAN = np.nan
REMOVE = RemoveDuplicateRows()


def stored(columns, index=None, **kwargs) -> pd.DataFrame:
    return make_snapshot(pd.DataFrame(columns, index=index, **kwargs))


def dedupe(data: pd.DataFrame):
    return run_operation(REMOVE, data)


def objects(*values) -> pd.DataFrame:
    return stored({"c": pd.array(list(values), dtype=object)})


# --- Duplicate rows ------------------------------------------------------------------


def test_protocol_and_description() -> None:
    assert isinstance(REMOVE, CleaningOperation)
    assert REMOVE.columns == () and REMOVE.operation_type == "remove_duplicate_rows"
    assert REMOVE.describe() == "Remove duplicate rows, keeping the first occurrence"


def test_first_occurrences_are_kept_in_order_with_their_labels() -> None:
    data = stored(
        {"a": [1, 2, 1, 3, 2, 1], "b": ["x", "y", "x", "z", "y", "w"]},
        index=["r1", "r2", "r3", "r4", "r5", "r6"],
    )
    result = dedupe(data).result
    assert list(result.data.index) == ["r1", "r2", "r4", "r6"]
    assert result.data["a"].tolist() == [1, 2, 3, 1]
    assert result.summary.rows_before == 6 and result.summary.rows_removed == 2
    assert result.summary.cells_changed == 0  # removed rows are counted as rows, not cells
    assert dict(result.resolved_params) == {"removed_rows": 2, "duplicated_rows_kept": 2}


def test_row_labels_are_not_compared() -> None:
    data = stored({"a": [1, 1]}, index=["first", "second"])
    assert list(dedupe(data).result.data.index) == ["first"]


def test_edge_sizes() -> None:
    unique = stored({"a": [1, 2, 3]})
    assert not dedupe(unique).changes_data
    same = stored({"a": [7, 7, 7], "b": ["x", "x", "x"]})
    result = dedupe(same).result
    assert len(result.data) == 1 and result.resolved_params["removed_rows"] == 2
    empty = stored({"a": pd.Series([], dtype=float)})
    assert not dedupe(empty).changes_data
    no_columns = make_snapshot(pd.DataFrame(index=range(3)))
    assert not dedupe(no_columns).changes_data  # nothing to compare


def test_missing_values_of_a_typed_column_are_equal() -> None:
    data = stored(
        {
            "f": [NAN, NAN, 1.0],
            "i": pd.array([None, None, 1], dtype="Int64"),
            "s": pd.array([None, None, "a"], dtype="str"),
        }
    )
    assert len(dedupe(data).result.data) == 2


@pytest.mark.parametrize(
    "pair",
    [(1, True), (1, 1.0), (1, "1"), (0, False), (None, NAN), (None, pd.NA)],
)
def test_object_values_are_compared_by_exact_type(pair) -> None:
    assert not dedupe(objects(*pair)).changes_data  # never merged
    assert len(dedupe(objects(pair[0], pair[0])).result.data) == 1  # true duplicates are


def test_values_are_never_compared_as_text() -> None:
    data = stored({"a": pd.array([1, "1"], dtype=object), "b": [1.0, 1.0]})
    assert not dedupe(data).changes_data
    numbers = stored({"a": [1.0, 1.00]})  # equal numbers, whatever their text form
    assert len(dedupe(numbers).result.data) == 1


@pytest.mark.parametrize(
    "values",
    [
        pd.array(["a", "a", "b"], dtype="str"),
        pd.array(["a", "a", "b"], dtype="large_string[pyarrow]"),
        pd.Categorical(["a", "a", "b"]),
        pd.to_datetime(["2026-01-01", "2026-01-01", "2026-01-02"]).tz_localize("UTC"),
        pd.array([True, True, False], dtype="boolean"),
        pd.to_timedelta(["1h", "1h", "2h"]),
        pd.array([1, 1, 2], dtype="int64[pyarrow]"),
    ],
)
def test_every_type_is_supported(values) -> None:
    result = dedupe(stored({"c": values})).result
    assert len(result.data) == 2 and result.data["c"].dtype == values.dtype


def test_duplicate_and_non_text_column_labels() -> None:
    data = make_snapshot(pd.DataFrame([[1, 2, 3], [1, 2, 3], [1, 2, 4]], columns=["a", "a", 0]))
    result = dedupe(data).result
    assert len(result.data) == 2 and list(result.data.columns) == ["a", "a", 0]
    assert result.summary.columns_after == ("a", "a", "0")


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = stored({"a": [3, 1, 3, 2, 1], "b": pd.array(["x", None, "x", "y", None], dtype="str")})
    assert fingerprint(dedupe(data).result.data) == fingerprint(dedupe(data).result.data)
    preview = build_preview(REMOVE, data, dataset_id="d", base_version=1, base_step_id="s")
    assert recompute_for_apply(preview, data).changes_data
    assert preview.summary.rows_removed == 2


# --- Support: columns, codes, and summaries ------------------------------------------


def test_resolve_columns_compares_labels_as_text() -> None:
    data = pd.DataFrame([[1, 2, 3]], columns=[0, "a", "0b"])
    assert resolve_columns(data, ("a", "0")) == (1, 0)
    with pytest.raises(CleaningOperationError, match="not in the data"):
        resolve_columns(data, ("b",))
    twins = pd.DataFrame([[1, 2]], columns=[1, "1"])  # equal as text: ambiguous
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        resolve_columns(twins, ("1",))


def test_value_codes_number_values_in_order_of_first_appearance() -> None:
    assert value_codes(pd.Series(["b", "a", "b", None], dtype="str")).tolist() == [0, 1, 0, 2]
    mixed = pd.Series([True, 1, 1.0, "1", True, None, NAN], dtype=object)
    assert value_codes(mixed).tolist() == [0, 1, 2, 3, 0, 4, 5]


def test_unhashable_object_values_are_reported() -> None:
    with pytest.raises(CleaningOperationError, match="cannot be compared"):
        value_codes(pd.Series([[1], [1]], dtype=object))


def test_summaries_count_changed_cells_of_kept_rows_only() -> None:
    before = pd.DataFrame({"a": [NAN, 2.0, NAN, 4.0], "b": ["x", "y", "z", "w"]})
    after = pd.DataFrame({"a": [9.0, 2.0, NAN], "b": ["x", "y", "w"]}, index=[0, 1, 3])
    after.loc[3, "a"] = NAN  # a value removed: changed and set missing
    summary = summarize(before, after, columns=(0,), kept_rows=np.array([0, 1, 3]))
    assert (summary.rows_before, summary.rows_after) == (4, 3)
    assert summary.cells_changed == 2 and summary.cells_set_missing == 1
    with pytest.raises(ValueError, match="same columns"):
        summarize(before, after[["a"]])
    with pytest.raises(ValueError, match="one position"):
        summarize(before, after, kept_rows=np.array([0]))


def test_changed_cells_compare_object_values_exactly() -> None:
    old = pd.Series([1, "a", None, 2.0], dtype=object)
    new = pd.Series([True, "a", None, 2.0], dtype=object)
    assert changed_cells(old, new).tolist() == [True, False, False, False]
    typed = changed_cells(pd.Series([1.0, NAN, 3.0]), pd.Series([1.0, 2.0, 4.0]))
    assert typed.tolist() == [False, True, True]
