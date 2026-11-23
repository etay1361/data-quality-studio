"""Quality impact: counting a dataset and comparing Original with Cleaned (core)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.impact import compare, quality_counts
from core.common.cleaning_types import ColumnPresence, QualityCounts, QualityMetric
from core.profiling.profiler import count_duplicate_rows, profile_dataset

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
