"""Quality impact: counting a dataset and comparing Original with Cleaned (core)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.impact import (
    column_types,
    compare,
    duplicate_counts,
    quality_counts,
    structure_changes,
)
from core.common.impact_types import (
    ColumnChange,
    ColumnPresence,
    QualityCounts,
    QualityMetric,
)
from core.profiling.profiler import (
    count_duplicate_group_rows,
    count_duplicate_rows,
    profile_dataset,
)

ORDERS = pd.DataFrame(
    {
        "order_id": pd.array(["O1", "O2", "O3", "O1", "O4"], dtype="str"),
        "amount": [10.0, np.nan, np.nan, 10.0, 5.0],
        "city": pd.array(["Paris", None, "N/A", "Paris", ""], dtype="str"),
        "mixed": pd.Series([1, "a", None, 1, 2.5], dtype=object),
    }
)


def test_counts_follow_profiling() -> None:
    counts = quality_counts(ORDERS)
    profile = profile_dataset(ORDERS)
    assert counts.rows == profile.row_count == 5
    assert counts.columns == profile.column_count == 4
    assert counts.missing_cells == profile.missing_cells == 4  # "N/A" and "" are text
    assert counts.duplicate_rows == profile.duplicate_rows == 1
    assert counts.missing_by_column == (("order_id", 0), ("amount", 2), ("city", 1), ("mixed", 1))


def test_counting_never_changes_the_data() -> None:
    data = ORDERS.copy(deep=True)
    quality_counts(data)
    pd.testing.assert_frame_equal(data, ORDERS)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (pd.DataFrame({"a": pd.Series([], dtype=float)}), (0, 1, 0, 0, (("a", 0),))),
        (pd.DataFrame(index=range(3)), (3, 0, 0, 0, ())),  # no columns: nothing repeats
        (pd.DataFrame(), (0, 0, 0, 0, ())),
        (pd.DataFrame({7: [None, None]}), (2, 1, 2, 1, (("7", 2),))),  # labels as text
    ],
)
def test_empty_and_unusual_datasets(data, expected) -> None:
    counts = quality_counts(data)
    shown = (counts.rows, counts.columns, counts.missing_cells, counts.duplicate_rows)
    assert (*shown, counts.missing_by_column) == expected


def test_the_shared_duplicate_rule() -> None:
    assert count_duplicate_rows(ORDERS) == 1
    assert count_duplicate_rows(ORDERS.iloc[:0]) == 0
    assert count_duplicate_rows(pd.DataFrame(index=range(4))) == 0


def counts(rows=5, columns=2, missing=3, duplicates=1, by_column=(("a", 1), ("b", 2))):
    return QualityCounts(rows, columns, missing, duplicates, by_column)


def test_differences_are_cleaned_minus_original() -> None:
    impact = compare(counts(), counts(rows=4, missing=5, duplicates=0, by_column=(("a", 5),)))
    assert impact.difference(QualityMetric.ROWS) == -1
    assert impact.difference(QualityMetric.MISSING_CELLS) == 2  # increases are kept as such
    assert impact.difference(QualityMetric.DUPLICATE_ROWS) == -1
    assert impact.difference(QualityMetric.COLUMNS) == 0
    assert [metric.label for metric in QualityMetric] == [
        "Missing cells",
        "Duplicate rows",
        "Rows",
        "Columns",
    ]


def test_columns_are_matched_by_exact_name_only() -> None:
    original = counts(by_column=(("a", 1), ("city", 2), ("b", 0)))
    cleaned = counts(by_column=(("a", 0), ("town", 2), ("b", 0), ("new", 0)))
    columns = {column.name: column for column in compare(original, cleaned).columns}
    assert list(columns) == ["a", "city", "b", "town", "new"]
    assert columns["a"].presence is ColumnPresence.BOTH and columns["a"].difference == -1
    city = columns["city"]  # renamed to town: no mapping is guessed
    assert city.presence is ColumnPresence.ORIGINAL_ONLY
    assert (city.original, city.cleaned, city.difference) == (2, None, None)
    town = columns["town"]
    assert town.presence is ColumnPresence.CLEANED_ONLY and town.original is None
    assert columns["b"].difference == 0  # present with zero missing: 0, not None
    assert columns["new"].cleaned == 0 and columns["new"].original is None


def test_comparing_unchanged_and_empty_data() -> None:
    same = quality_counts(ORDERS)
    impact = compare(same, same)
    assert all(impact.difference(metric) == 0 for metric in QualityMetric)
    assert all(column.presence is ColumnPresence.BOTH for column in impact.columns)
    nothing = quality_counts(ORDERS.iloc[:, :0])  # every column deleted
    impact = compare(same, nothing)
    assert impact.difference(QualityMetric.COLUMNS) == -4
    assert all(column.presence is ColumnPresence.ORIGINAL_ONLY for column in impact.columns)


# --- Duplicates and structure (Phase 1) -------------------------------------------------


def test_duplicate_counts_follow_profiling() -> None:
    data = pd.DataFrame({"a": [1, 1, 1, 2, 2, 3], "b": ["x", "x", "x", "y", "y", "z"]})
    counts = duplicate_counts(data)
    profile = profile_dataset(data)
    assert counts.repeated_rows == profile.duplicate_rows == 3
    assert counts.rows_in_groups == profile.duplicate_group_rows == 5
    assert counts.groups == 2  # {1, x} three times and {2, y} twice
    assert count_duplicate_group_rows(data) == 5
    for empty in (data.iloc[:0], pd.DataFrame(index=range(3))):
        assert duplicate_counts(empty) == duplicate_counts(pd.DataFrame())
        assert duplicate_counts(empty).groups == 0


def test_missing_values_compare_equal_in_duplicates() -> None:
    data = pd.DataFrame({"a": [np.nan, np.nan, 1.0], "b": [None, None, "x"]})
    assert duplicate_counts(data).repeated_rows == 1


def test_structure_changes_by_exact_name_and_stored_type() -> None:
    original = column_types(ORDERS)
    assert original[:2] == (("order_id", "str"), ("amount", "float64"))
    cleaned = column_types(
        ORDERS.drop(columns=["city"])
        .rename(columns={"order_id": "id"})
        .assign(amount=pd.array([10, None, None, 10, 5], dtype="Int64"))
    )
    changes = {change.name: change.change for change in structure_changes(original, cleaned)}
    assert changes == {
        "order_id": ColumnChange.NOT_IN_CLEANED,
        "amount": ColumnChange.TYPE_CHANGED,  # once, not removed and added
        "city": ColumnChange.NOT_IN_CLEANED,
        "mixed": ColumnChange.UNCHANGED,
        "id": ColumnChange.ONLY_IN_CLEANED,
    }
    data = ORDERS.copy(deep=True)
    column_types(data)
    duplicate_counts(data)
    pd.testing.assert_frame_equal(data, ORDERS)  # only read
