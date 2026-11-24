"""Group By & Aggregations engine (core.analysis.aggregations) and its contracts."""

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from core.analysis.aggregations import (
    aggregation_columns,
    config_problems,
    group_by,
    name_problems,
)
from core.analysis.filters import column_infos
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import (
    AggFunction,
    GroupConfig,
    Measure,
    functions_for,
)
from core.common.analysis_types import InputChoice
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError

F = AggFunction


def measure(function: AggFunction, column: str | None = None, name: str | None = None) -> Measure:
    return Measure(function, column, name or function.default_name(column))


def grouped(data: pd.DataFrame, by, *measures: Measure) -> pd.DataFrame:
    by = (by,) if isinstance(by, str) else tuple(by)
    return group_by(data, GroupConfig(by, measures)).data


def column(frame: pd.DataFrame, name: str) -> list:
    """Values with every missing marker as None, for comparisons."""
    return [None if pd.isna(v) else v for v in frame[name].tolist()]


ORDERS = pd.DataFrame(
    {
        "city": pd.array(["Paris", "Rome", "Paris", None, "Rome", "Paris", None], dtype="str"),
        "region": pd.array(["N", "S", "S", "N", "S", "N", None], dtype="str"),
        "amount": [10.0, 20.0, np.nan, 5.0, 30.0, 40.0, np.nan],
        "units": pd.array([1, 2, 3, None, 5, 6, None], dtype="Int64"),
        "paid": [True, False, True, True, None, False, True],
    },
    index=[10, 11, 12, 13, 14, 15, 16],
)


# --- Contracts -----------------------------------------------------------------------


def test_functions_by_stored_type() -> None:
    assert functions_for(ColumnKind.INTEGER) == (
        F.NON_NULL_COUNT,
        F.DISTINCT_COUNT,
        F.SUM,
        F.MEAN,
        F.MIN,
        F.MAX,
        F.MEDIAN,
        F.STD,
    )
    assert functions_for(ColumnKind.DATETIME) == (F.NON_NULL_COUNT, F.DISTINCT_COUNT, F.MIN, F.MAX)
    for kind in (ColumnKind.TEXT, ColumnKind.BOOLEAN, ColumnKind.MIXED, ColumnKind.EMPTY):
        assert functions_for(kind) == (F.NON_NULL_COUNT, F.DISTINCT_COUNT)  # counts only
    assert len(AggFunction) == 9


def test_measures_check_their_shape_and_configs_round_trip() -> None:
    with pytest.raises(ValueError, match="needs a column"):
        Measure(F.SUM, None, "x")
    with pytest.raises(ValueError, match="takes no column"):
        Measure(F.ROW_COUNT, "city", "x")
    with pytest.raises(ValueError, match="only once"):
        GroupConfig(("city", "city"), (measure(F.ROW_COUNT),))
    config = GroupConfig(
        ("city", "region"),
        (measure(F.ROW_COUNT), measure(F.SUM, "amount", "Total")),
        InputChoice.APPLIED_FILTERS,
    )
    assert GroupConfig.from_config(config.to_config()) == config
    assert config.to_config()["input"] == "applied_filters"  # the input is a setting
    assert config.describe() == (
        "By city, region: Row count; Sum of amount as “Total” · reads the applied filters"
    )
    assert config.to_config() != GroupConfig(config.by, config.measures).to_config()


# --- Groups --------------------------------------------------------------------------


def test_one_grouping_column_with_missing_values_as_a_group() -> None:
    result = grouped(
        ORDERS,
        "city",
        measure(F.ROW_COUNT),
        measure(F.NON_NULL_COUNT, "amount"),
        measure(F.SUM, "amount"),
    )
    assert list(result.columns) == [
        "city",
        "Row count",
        "Non-null count of amount",
        "Sum of amount",
    ]
    assert column(result, "city") == ["Paris", "Rome", None]  # sorted, missing last
    assert column(result, "Row count") == [3, 2, 2]
    assert column(result, "Non-null count of amount") == [2, 2, 1]
    assert column(result, "Sum of amount") == [50.0, 50.0, 5.0]
    assert result.index.tolist() == [0, 1, 2]


def test_several_grouping_columns_and_several_functions_on_one_column() -> None:
    result = grouped(
        ORDERS,
        ("city", "region"),
        measure(F.ROW_COUNT),
        measure(F.MIN, "amount"),
        measure(F.MAX, "amount"),
        measure(F.MEAN, "amount"),
    )
    keys = list(zip(column(result, "city"), column(result, "region"), strict=True))
    assert keys == [("Paris", "N"), ("Paris", "S"), ("Rome", "S"), (None, "N"), (None, None)]
    assert column(result, "Row count") == [2, 1, 2, 1, 1]
    assert column(result, "Minimum of amount") == [10.0, None, 20.0, 5.0, None]
    assert column(result, "Maximum of amount") == [40.0, None, 30.0, 5.0, None]
    assert column(result, "Average of amount") == [25.0, None, 25.0, 5.0, None]


def test_row_non_null_and_distinct_counts_differ() -> None:
    data = pd.DataFrame(
        {
            "g": ["a"] * 6,
            "t": pd.array(["x", "X", "x", None, " x", ""], dtype="str"),
            "m": pd.Series([1, True, 1.0, None, "1", np.nan], dtype=object),
        }
    )
    result = grouped(
        data,
        "g",
        measure(F.ROW_COUNT),
        measure(F.NON_NULL_COUNT, "t"),
        measure(F.DISTINCT_COUNT, "t"),
        measure(F.DISTINCT_COUNT, "m"),
    )
    assert column(result, "Row count") == [6]
    assert column(result, "Non-null count of t") == [5]
    assert column(result, "Distinct count of t") == [4]  # case and spaces count; "" is text
    assert column(result, "Distinct count of m") == [3]  # 1 = 1.0; True and "1" apart


def test_true_and_one_are_different_groups() -> None:
    data = pd.DataFrame({"k": pd.Series([1, True, 1.0, None, np.nan, "a"], dtype=object)})
    result = grouped(data, "k", measure(F.ROW_COUNT))
    assert column(result, "Row count") == [2, 1, 1, 2]  # 1 & 1.0, "a", True, missing
    assert column(result, "k") == [1, "a", True, None]


def test_sums_of_nothing_are_missing_not_zero() -> None:
    data = pd.DataFrame(
        {
            "g": ["a", "a", "b"],
            "x": [np.nan, np.nan, 2.0],
            "i": pd.array([None, None, 3], dtype="Int64"),
            "d": pd.Series([None, None, Decimal("1.5")], dtype=object),
        }
    )
    result = grouped(
        data,
        "g",
        *(measure(f, c) for f in (F.SUM, F.MEAN, F.MEDIAN, F.MIN, F.MAX) for c in "xid"),
        measure(F.NON_NULL_COUNT, "x"),
    )
    for name in result.columns[1:-1]:
        assert column(result, name)[0] is None, name  # all-missing group: missing
    assert column(result, "Sum of i") == [None, 3]
    assert column(result, "Sum of d") == [None, Decimal("1.5")]
    assert column(result, "Non-null count of x") == [0, 1]  # counts are 0, never missing


def test_standard_deviation_is_the_sample_one() -> None:
    data = pd.DataFrame(
        {
            "g": ["a", "a", "a", "a", "b", "c", "c"],
            "x": [2.0, 4.0, 4.0, 6.0, 7.0, 1.0, np.nan],
            "i": pd.array([2, 4, 4, 6, 7, 1, None], dtype="Int64"),
            "n": [2, 4, 4, 6, 7, 1, 1],
        }
    )
    result = grouped(data, "g", measure(F.STD, "x"), measure(F.STD, "i"), measure(F.STD, "n"))
    expected = np.sqrt(8 / 3)  # divisor n - 1 = 3, not 4
    assert column(result, "Standard deviation of x")[0] == pytest.approx(expected)
    assert column(result, "Standard deviation of i")[0] == pytest.approx(expected)
    assert column(result, "Standard deviation of x")[1:] == [None, None]  # fewer than two
    assert column(result, "Standard deviation of n") == [pytest.approx(expected), None, 0.0]


def test_median_and_single_row_groups() -> None:
    data = pd.DataFrame({"g": ["a", "a", "a", "a", "b"], "n": [1, 2, 3, 10, 5]})
    result = grouped(data, "g", measure(F.MEDIAN, "n"), measure(F.MEAN, "n"), measure(F.SUM, "n"))
    assert column(result, "Median of n") == [2.5, 5.0]
    assert column(result, "Average of n") == [4.0, 5.0]
    assert column(result, "Sum of n") == [16, 5]
    assert result["Sum of n"].dtype == np.int64  # whole numbers stay whole


# --- Precision -----------------------------------------------------------------------


def test_whole_number_sums_never_overflow() -> None:
    big = 2**62
    data = pd.DataFrame({"g": ["a", "a", "a", "b"], "n": [big, big, big, 1]})
    result = grouped(data, "g", measure(F.SUM, "n"))
    assert column(result, "Sum of n") == [3 * big, 1]  # beyond 64 bits, every digit kept
    exact = pd.DataFrame({"g": ["a", "a"], "n": [9007199254740993, 1]})
    assert column(grouped(exact, "g", measure(F.SUM, "n")), "Sum of n") == [9007199254740994]
    nullable = pd.DataFrame({"g": ["a", "a"], "n": pd.array([2**62, 2**62], dtype="Int64")})
    assert column(grouped(nullable, "g", measure(F.SUM, "n")), "Sum of n") == [2**63]


def test_exact_decimals_stay_exact() -> None:
    values = [Decimal("0.1"), Decimal("0.2"), Decimal("0.1000000000000000000001"), None]
    data = pd.DataFrame({"g": ["a", "a", "a", "a"], "d": pd.Series(values, dtype=object)})
    result = grouped(
        data,
        "g",
        *(measure(f, "d") for f in (F.SUM, F.MIN, F.MAX, F.MEDIAN, F.MEAN, F.STD)),
    )
    assert column(result, "Sum of d") == [Decimal("0.4000000000000000000001")]  # not 0.4000…04
    assert column(result, "Minimum of d") == [Decimal("0.1")]
    assert column(result, "Maximum of d") == [Decimal("0.2")]
    assert column(result, "Median of d") == [Decimal("0.1000000000000000000001")]
    assert isinstance(column(result, "Average of d")[0], Decimal)
    assert isinstance(column(result, "Standard deviation of d")[0], Decimal)


def test_floats_in_object_columns_and_float_sums() -> None:
    data = pd.DataFrame({"g": ["a"] * 3, "x": pd.Series([0.1, 0.2, np.float64(0.3)], dtype=object)})
    assert column_infos(data)[1].kind is ColumnKind.DECIMAL
    result = grouped(data, "g", measure(F.SUM, "x"), measure(F.MEAN, "x"))
    assert column(result, "Sum of x") == [0.6]  # correctly rounded (fsum), not 0.6000…01
    assert result["Sum of x"].dtype == np.float64


# --- Dates, types, and validation ----------------------------------------------------


def test_minimum_and_maximum_of_dates_keep_their_time_zone() -> None:
    paris = ZoneInfo("Europe/Paris")
    data = pd.DataFrame(
        {
            "g": ["a", "a", "b"],
            "t": pd.Series(
                [
                    dt.datetime(2025, 3, 14, 10, tzinfo=paris),
                    dt.datetime(2025, 3, 13, 9, tzinfo=paris),
                    None,
                ],
                dtype=object,
            ),
            "n": pd.to_datetime(["2025-01-02", "2025-01-01", None]),
        }
    )
    result = grouped(data, "g", measure(F.MIN, "t"), measure(F.MAX, "n"))
    assert column(result, "Minimum of t")[0] == pd.Timestamp("2025-03-13 09:00", tz=paris)
    assert column(result, "Minimum of t")[1] is None
    assert column(result, "Maximum of n") == [pd.Timestamp("2025-01-02"), None]
    mixed = data.assign(
        t=pd.Series(
            [dt.datetime(2025, 1, 1, tzinfo=paris), dt.datetime(2025, 1, 1), None], dtype=object
        )
    )
    with pytest.raises(AnalysisConfigError, match="minimum and maximum cannot be found"):
        grouped(mixed, "g", measure(F.MIN, "t"))


def test_text_is_never_aggregated_as_numbers() -> None:
    data = pd.DataFrame({"g": ["a"], "t": pd.array(["10"], dtype="str"), "b": [True]})
    for function, name in ((F.SUM, "t"), (F.MEAN, "b"), (F.MIN, "t")):
        with pytest.raises(AnalysisConfigError, match="does not apply"):
            grouped(data, "g", measure(function, name))


def test_settings_are_checked_and_explained() -> None:
    infos = column_infos(ORDERS)
    empty = config_problems(GroupConfig(), infos)
    assert "Choose at least one column to group by." in empty
    assert "Add at least one measure." in empty
    config = GroupConfig(("town",), (measure(F.SUM, "city"), measure(F.SUM, "gone")))
    problems = " ".join(config_problems(config, infos))
    assert 'Group by: column "town" is not in this input.' in problems
    assert 'Measure 1: Sum does not apply to "city", which holds Text values.' in problems
    assert 'Measure 2: column "gone" is not in this input.' in problems
    ambiguous = config_problems(GroupConfig(("city",), (measure(F.ROW_COUNT),)), infos, ["city"])
    assert 'more than one column is named "city"' in ambiguous[0]


@pytest.mark.parametrize(
    ("names", "problem"),
    [
        (("city",), "already used by “city”"),  # a grouping column's name
        (("Total", "TOTAL"), "already used by “Total”"),  # ignoring case
        (("",), "enter an output name"),
        ((" Total",), "remove the spaces"),
        (("x" * 101,), "longer than 100 characters"),
    ],
)
def test_output_names_are_validated(names, problem) -> None:
    measures = tuple(Measure(F.ROW_COUNT, None, name) for name in names)
    assert any(problem in p for p in name_problems(GroupConfig(("city",), measures)))
    with pytest.raises(AnalysisConfigError, match=problem):
        group_by(ORDERS, GroupConfig(("city",), measures))


def test_the_same_function_twice_needs_two_names() -> None:
    twice = GroupConfig(("city",), (measure(F.SUM, "amount"), measure(F.SUM, "amount")))
    assert name_problems(twice)
    renamed = GroupConfig(("city",), (measure(F.SUM, "amount"), measure(F.SUM, "amount", "Again")))
    assert list(group_by(ORDERS, renamed).data.columns) == ["city", "Sum of amount", "Again"]


# --- Empty input, order, and immutability --------------------------------------------


def test_empty_input_keeps_the_columns_and_types() -> None:
    outcome = group_by(
        ORDERS.iloc[:0],
        GroupConfig(("city",), (measure(F.ROW_COUNT), measure(F.SUM, "amount"))),
    )
    assert outcome.groups == 0 and outcome.input_rows == 0
    assert list(outcome.data.columns) == ["city", "Row count", "Sum of amount"]
    assert len(outcome.data) == 0
    # A numeric column with no value at all keeps its type for aggregation.
    kinds = {info.name: info.kind for info in aggregation_columns(ORDERS.iloc[:0])}
    assert kinds["amount"] is ColumnKind.DECIMAL and kinds["units"] is ColumnKind.INTEGER
    no_values = pd.DataFrame({"g": ["a", "b"], "x": [np.nan, np.nan]})
    assert column(grouped(no_values, "g", measure(F.SUM, "x")), "Sum of x") == [None, None]


def test_unorderable_groups_keep_their_first_appearance_and_say_so() -> None:
    data = pd.DataFrame({"k": pd.Series([(2, 1), (1, 2), (2, 1)], dtype=object)})
    outcome = group_by(data, GroupConfig(("k",), (measure(F.ROW_COUNT),)))
    assert outcome.unordered
    assert column(outcome.data, "k") == [(2, 1), (1, 2)]
    assert column(outcome.data, "Row count") == [2, 1]


def test_grouping_never_changes_the_data() -> None:
    before = fingerprint(ORDERS)
    group_by(
        ORDERS,
        GroupConfig(
            ("city", "paid"), tuple(measure(f, "units") for f in functions_for(ColumnKind.INTEGER))
        ),
    )
    assert fingerprint(ORDERS) == before


def test_boolean_and_numeric_grouping_columns() -> None:
    result = grouped(ORDERS, "paid", measure(F.SUM, "units"))
    assert column(result, "paid") == [False, True, None]
    assert column(result, "Sum of units") == [8, 4, 5]
