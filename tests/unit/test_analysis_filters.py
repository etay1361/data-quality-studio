"""Filters & Sorting engine (core.analysis.filters) and its contracts."""

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from core.analysis.filters import (
    apply_filters,
    column_infos,
    config_problems,
    operators_for,
    parse_value,
    parse_values,
    sort_order,
)
from core.cleaning.pipeline import fingerprint
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError
from core.common.filter_types import (
    ColumnInfo,
    FilterCondition,
    FilterConfig,
    FilterLogic,
    FilterOperator,
    SortKey,
)

Op = FilterOperator


def labels(data: pd.DataFrame, *conditions: FilterCondition, logic=FilterLogic.AND) -> list:
    """The row labels kept by the conditions, in order."""
    outcome = apply_filters(data, FilterConfig(logic, conditions))
    return outcome.data.index.tolist()


# --- Contracts -----------------------------------------------------------------------


def test_the_approved_operator_table() -> None:
    assert operators_for(ColumnKind.BOOLEAN) == (
        Op.IS_TRUE,
        Op.IS_FALSE,
        Op.IS_MISSING,
        Op.IS_NOT_MISSING,
    )
    assert operators_for(ColumnKind.EMPTY) == (Op.IS_MISSING, Op.IS_NOT_MISSING)
    assert Op.BETWEEN in operators_for(ColumnKind.INTEGER)
    assert Op.CONTAINS in operators_for(ColumnKind.MIXED)
    assert Op.CONTAINS not in operators_for(ColumnKind.DECIMAL)
    assert Op.ON in operators_for(ColumnKind.DATETIME)
    assert Op.LESS_THAN not in operators_for(ColumnKind.TEXT)
    for kind in ColumnKind:
        assert Op.IS_MISSING in operators_for(kind)  # missing values are always selectable


def test_conditions_check_their_shape() -> None:
    for invalid in (
        dict(operator=Op.EQUALS),  # needs a value
        dict(operator=Op.IS_MISSING, value=1),  # takes none
        dict(operator=Op.BETWEEN, value=1),  # needs both bounds
        dict(operator=Op.ONE_OF),  # needs a list
        dict(operator=Op.EQUALS, value=float("nan")),  # finite only
    ):
        with pytest.raises((ValueError, TypeError)):
            FilterCondition("a", **invalid)
    with pytest.raises(TypeError):
        FilterCondition("a", Op.EQUALS, value=True)  # booleans use is true / is false
    with pytest.raises(ValueError):
        FilterConfig(sort=(SortKey("a"), SortKey("a", True)))  # a column sorted once


def test_configs_round_trip_and_describe_themselves() -> None:
    config = FilterConfig(
        FilterLogic.OR,
        (
            FilterCondition("city", Op.ONE_OF, values=("Paris", "Rome"), ignore_case=True),
            FilterCondition(
                "day", Op.BETWEEN, value=dt.date(2025, 1, 1), upper=dt.date(2025, 1, 31)
            ),
        ),
        (SortKey("amount", descending=True),),
    )
    assert FilterConfig.from_config(config.to_config()) == config
    assert config.describe() == (
        'city is one of "Paris", "Rome" (ignoring case) OR day is between 2025-01-01 and '
        "2025-01-31; sorted by amount ↓"
    )
    assert FilterConfig().describe() == "All rows"


# --- Values --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("42", ColumnKind.INTEGER, 42),
        (" -2.5 ", ColumnKind.DECIMAL, Decimal("-2.5")),  # exact, never a float
        ("0.1000000000000000000001", ColumnKind.DECIMAL, Decimal("0.1000000000000000000001")),
        ("007", ColumnKind.TEXT, "007"),  # text stays exactly as typed
        ("  Paris ", ColumnKind.MIXED, "  Paris "),
        ("2025-03-14", ColumnKind.DATETIME, dt.date(2025, 3, 14)),  # a whole day
        ("2025-03-14 00:00", ColumnKind.DATETIME, dt.datetime(2025, 3, 14)),  # a moment
    ],
)
def test_values_are_read_by_type(text, kind, value) -> None:
    parsed, problem = parse_value(text, kind)
    assert problem is None and parsed == value and type(parsed) is type(value)


def test_unreadable_values_are_explained() -> None:
    assert "is not a number" in parse_value("1,000", ColumnKind.INTEGER)[1]
    assert "YYYY-MM-DD" in parse_value("14/03/2025", ColumnKind.DATETIME)[1]
    values, problems = parse_values(["1", "", "x", "1", "2.0"], ColumnKind.DECIMAL)
    assert values == (1, 2.0) and len(problems) == 1


# --- Numbers -------------------------------------------------------------------------

NUMBERS = pd.DataFrame(
    {
        "n": [5, 10, 15, 20],
        "x": [1.5, np.nan, 3.0, -2.0],
        "i": pd.array([1, None, 3, 4], dtype="Int64"),
        "d": pd.array([Decimal("0.1"), None, Decimal("0.3"), Decimal("1")], dtype=object),
    },
    index=[10, 11, 12, 13],
)


@pytest.mark.parametrize(
    ("condition", "kept"),
    [
        (FilterCondition("n", Op.EQUALS, value=10), [11]),
        (FilterCondition("n", Op.LESS_THAN, value=15), [10, 11]),
        (FilterCondition("n", Op.AT_MOST, value=15), [10, 11, 12]),
        (FilterCondition("n", Op.GREATER_THAN, value=15), [13]),
        (FilterCondition("n", Op.AT_LEAST, value=15), [12, 13]),
        (FilterCondition("n", Op.BETWEEN, value=10, upper=15), [11, 12]),  # inclusive
        (FilterCondition("n", Op.ONE_OF, values=(5, 20)), [10, 13]),
        (FilterCondition("n", Op.NOT_ONE_OF, values=(5, 20)), [11, 12]),
        (FilterCondition("x", Op.NOT_EQUALS, value=3.0), [10, 13]),  # missing excluded (D2)
        (FilterCondition("x", Op.LESS_THAN, value=100), [10, 12, 13]),
        (FilterCondition("x", Op.IS_MISSING), [11]),
        (FilterCondition("x", Op.IS_NOT_MISSING), [10, 12, 13]),
        (FilterCondition("i", Op.NOT_EQUALS, value=1), [12, 13]),  # nullable integers
        (FilterCondition("i", Op.EQUALS, value=3.0), [12]),  # 3 equals 3.0
        (FilterCondition("d", Op.AT_LEAST, value=Decimal("0.3")), [12, 13]),  # exact
        (FilterCondition("d", Op.NOT_ONE_OF, values=(Decimal("0.1"),)), [12, 13]),
    ],
)
def test_number_operators(condition, kept) -> None:
    assert labels(NUMBERS, condition) == kept


def typed(column: str, op: FilterOperator, *texts: str) -> FilterCondition:
    """A condition built from typed text, through parse_value, as the page builds it."""
    kind = ColumnKind.DECIMAL
    if op is Op.BETWEEN:
        return FilterCondition(
            column, op, parse_value(texts[0], kind)[0], parse_value(texts[1], kind)[0]
        )
    if op in (Op.ONE_OF, Op.NOT_ONE_OF):
        return FilterCondition(column, op, values=parse_values(texts, kind)[0])
    return FilterCondition(column, op, value=parse_value(texts[0], kind)[0])


EXACT = pd.DataFrame(
    {
        "d": pd.array(
            [
                Decimal("0.1"),
                Decimal("0.2"),
                None,
                Decimal("0.1000000000000000000001"),
                Decimal("3"),
            ],
            dtype=object,
        ),
        "x": [0.1, 0.2, np.nan, 0.30000000000000004, 3.0],
        "f": pd.array([0.1, 0.2, None, 0.3, 3.0], dtype="Float64"),
        "n": [0, 1, 2, 9007199254740993, 3],
        "i": pd.array([0, 1, None, 9007199254740993, 3], dtype="Int64"),
        "o": pd.Series([0.1, np.float64(0.2), None, 5, np.float64(3.0)], dtype=object),
    }
)


@pytest.mark.parametrize(
    ("condition", "kept"),
    [
        # Exact Decimal values against typed decimals (review finding 2).
        (typed("d", Op.EQUALS, "0.1"), [0]),
        (typed("d", Op.EQUALS, "0.1000000000000000000001"), [3]),  # beyond a float's digits
        (typed("d", Op.NOT_EQUALS, "0.1"), [1, 3, 4]),  # missing excluded
        (typed("d", Op.AT_MOST, "0.1"), [0]),  # the boundary is exact
        (typed("d", Op.GREATER_THAN, "0.1"), [1, 3, 4]),
        (typed("d", Op.LESS_THAN, "0.1000000000000000000001"), [0]),
        (typed("d", Op.BETWEEN, "0.1", "0.2"), [0, 1, 3]),
        (typed("d", Op.BETWEEN, "0.10000000000000000000001", "0.2"), [1, 3]),
        (typed("d", Op.BETWEEN, "0.1000000000000000000001", "3"), [1, 3, 4]),
        (typed("d", Op.ONE_OF, "0.1", "3.0"), [0, 4]),
        (typed("d", Op.NOT_ONE_OF, "0.1", "3"), [1, 3]),
        # Floating-point columns compare with the typed number's nearest float.
        (typed("x", Op.EQUALS, "0.1"), [0]),
        (typed("x", Op.AT_MOST, "0.2"), [0, 1]),
        (typed("x", Op.ONE_OF, "0.1", "3"), [0, 4]),
        (typed("f", Op.EQUALS, "0.1"), [0]),  # nullable floats
        (typed("f", Op.BETWEEN, "0.2", "0.3"), [1, 3]),
        # Integer columns compare exactly, also beyond a float's 2**53.
        (typed("n", Op.EQUALS, "9007199254740993.0"), [3]),
        (typed("n", Op.EQUALS, "9007199254740992.5"), []),  # a whole number is never a fraction
        (typed("n", Op.NOT_EQUALS, "1.5"), [0, 1, 2, 3, 4]),
        (typed("n", Op.LESS_THAN, "1.5"), [0, 1]),
        (typed("n", Op.AT_MOST, "1.5"), [0, 1]),
        (typed("n", Op.GREATER_THAN, "2.5"), [3, 4]),
        (typed("n", Op.AT_LEAST, "9007199254740992.5"), [3]),
        (typed("n", Op.GREATER_THAN, "9007199254740992.5"), [3]),
        (typed("n", Op.LESS_THAN, "-0.5"), []),
        (typed("n", Op.AT_LEAST, "-0.5"), [0, 1, 2, 3, 4]),
        (typed("i", Op.BETWEEN, "0.5", "3"), [1, 4]),  # nullable integers; missing excluded
        (typed("i", Op.EQUALS, "9007199254740993"), [3]),
        (typed("i", Op.ONE_OF, "1.0", "1.5"), [1]),
        (typed("n", Op.LESS_THAN, "1e400"), [0, 1, 2, 3, 4]),  # far beyond any integer type
        # Object columns of floats and whole numbers, compared value by value.
        (typed("o", Op.EQUALS, "0.1"), [0]),  # a float value: its nearest float
        (typed("o", Op.EQUALS, "0.2"), [1]),  # a NumPy float too
        (typed("o", Op.AT_MOST, "0.2"), [0, 1]),
        (typed("o", Op.AT_LEAST, "3"), [3, 4]),
        (typed("o", Op.ONE_OF, "5.0", "0.1"), [0, 3]),  # a whole number: exactly
    ],
)
def test_typed_decimals_compare_exactly(condition, kept) -> None:
    assert labels(EXACT, condition) == kept


def test_typed_decimals_fit_the_configuration_contract() -> None:
    condition = typed("d", Op.EQUALS, "0.1000000000000000000001")
    assert isinstance(condition.value, Decimal)
    config = FilterConfig(conditions=(condition,))
    assert FilterConfig.from_config(config.to_config()) == config  # immutable, round trip
    assert config.describe() == "d equals 0.1000000000000000000001"
    assert labels(EXACT, FilterCondition("d", Op.EQUALS, value=0.1)) == [0]  # a float operand


# --- Text ----------------------------------------------------------------------------

TEXT = pd.DataFrame(
    {
        "t": pd.array(["Paris", "paris", " Paris", "", "  ", None, "a.*b", "Rome"], dtype="str"),
        "m": pd.Series([1, "Paris", None, "x1", 2.5, True, "", "paris"], dtype=object),
    }
)


@pytest.mark.parametrize(
    ("condition", "kept"),
    [
        (FilterCondition("t", Op.EQUALS, value="Paris"), [0]),  # exact case
        (FilterCondition("t", Op.EQUALS, value="Paris", ignore_case=True), [0, 1]),
        (FilterCondition("t", Op.EQUALS, value=" Paris"), [2]),  # spaces kept
        (FilterCondition("t", Op.NOT_EQUALS, value="Paris"), [1, 2, 3, 4, 6, 7]),  # no missing
        (FilterCondition("t", Op.CONTAINS, value="ari"), [0, 1, 2]),
        (FilterCondition("t", Op.CONTAINS, value=".*"), [6]),  # literal, never a pattern
        (FilterCondition("t", Op.NOT_CONTAINS, value="ari"), [3, 4, 6, 7]),
        (FilterCondition("t", Op.STARTS_WITH, value="P"), [0]),
        (FilterCondition("t", Op.STARTS_WITH, value="P", ignore_case=True), [0, 1]),
        (FilterCondition("t", Op.ENDS_WITH, value="is"), [0, 1, 2]),
        (FilterCondition("t", Op.ONE_OF, values=("Rome", "paris")), [1, 7]),
        (FilterCondition("t", Op.NOT_ONE_OF, values=("Rome", "paris")), [0, 2, 3, 4, 6]),
        (FilterCondition("t", Op.IS_BLANK), [3, 4]),  # empty or spaces only; not missing
        (FilterCondition("t", Op.IS_NOT_BLANK), [0, 1, 2, 6, 7]),
        (FilterCondition("t", Op.IS_MISSING), [5]),  # "" is text, not missing
        # Mixed: text operators see text cells only (D4).
        (FilterCondition("m", Op.EQUALS, value="Paris"), [1]),
        (FilterCondition("m", Op.NOT_EQUALS, value="Paris"), [3, 6, 7]),  # no number matches
        (FilterCondition("m", Op.NOT_CONTAINS, value="zzz"), [1, 3, 6, 7]),
        (FilterCondition("m", Op.CONTAINS, value="1"), [3]),  # never the number 1
        (FilterCondition("m", Op.IS_NOT_BLANK), [1, 3, 7]),
    ],
)
def test_text_operators(condition, kept) -> None:
    assert labels(TEXT, condition) == kept


def test_multilingual_text_is_kept_and_matched_exactly() -> None:
    data = pd.DataFrame({"name": pd.array(["תל אביב", "Ünïcode", "ÉCOLE", "école"], dtype="str")})
    assert labels(data, FilterCondition("name", Op.EQUALS, value="תל אביב")) == [0]
    assert labels(data, FilterCondition("name", Op.EQUALS, value="école", ignore_case=True)) == [
        2,
        3,
    ]
    outcome = apply_filters(data, FilterConfig())
    assert outcome.data["name"].tolist() == data["name"].tolist()


# --- Booleans ------------------------------------------------------------------------


def test_boolean_operators() -> None:
    data = pd.DataFrame(
        {
            "b": [True, False, True],
            "o": pd.Series([True, None, False], dtype=object),
            "n": pd.array([True, None, False], dtype="boolean"),
        }
    )
    assert labels(data, FilterCondition("b", Op.IS_TRUE)) == [0, 2]
    assert labels(data, FilterCondition("b", Op.IS_FALSE)) == [1]
    assert labels(data, FilterCondition("o", Op.IS_FALSE)) == [2]  # missing is neither
    assert labels(data, FilterCondition("n", Op.IS_TRUE)) == [0]
    assert labels(data, FilterCondition("n", Op.IS_MISSING)) == [1]


# --- Dates and time zones ------------------------------------------------------------

MOMENTS = [
    "2025-03-13 23:59:59.999999",
    "2025-03-14 00:00:00",
    "2025-03-14 12:00:00",
    "2025-03-14 23:59:59.999999",
    "2025-03-15 00:00:00",
]
NAIVE = pd.DataFrame({"when": pd.to_datetime([*MOMENTS, None], format="ISO8601")})


@pytest.mark.parametrize(
    ("operator", "value", "upper", "kept"),
    [
        (Op.ON, dt.date(2025, 3, 14), None, [1, 2, 3]),  # the whole day
        (Op.BEFORE, dt.date(2025, 3, 14), None, [0]),
        (Op.AFTER, dt.date(2025, 3, 14), None, [4]),  # after the whole day
        (Op.ON_OR_BEFORE, dt.date(2025, 3, 14), None, [0, 1, 2, 3]),  # end of day included
        (Op.ON_OR_AFTER, dt.date(2025, 3, 14), None, [1, 2, 3, 4]),
        (Op.BETWEEN, dt.date(2025, 3, 14), dt.date(2025, 3, 14), [1, 2, 3]),
        (Op.BETWEEN, dt.date(2025, 3, 13), dt.date(2025, 3, 14), [0, 1, 2, 3]),
        (Op.ON, dt.datetime(2025, 3, 14), None, [1]),  # midnight, exactly
        (Op.BEFORE, dt.datetime(2025, 3, 14, 12), None, [0, 1]),
        (Op.AFTER, dt.datetime(2025, 3, 14, 12), None, [3, 4]),
        (Op.ON_OR_BEFORE, dt.datetime(2025, 3, 14, 12), None, [0, 1, 2]),
        (Op.ON_OR_AFTER, dt.datetime(2025, 3, 14, 12), None, [2, 3, 4]),
        (Op.BETWEEN, dt.datetime(2025, 3, 14), dt.datetime(2025, 3, 14, 12), [1, 2]),
        (Op.BETWEEN, dt.datetime(2025, 3, 14, 12), dt.date(2025, 3, 14), [2, 3]),
    ],
)
def test_date_operators_and_day_boundaries(operator, value, upper, kept) -> None:
    condition = FilterCondition("when", operator, value=value, upper=upper)
    assert labels(NAIVE, condition) == kept  # the missing row never matches


def test_dates_in_a_columns_time_zone() -> None:
    utc = pd.to_datetime(["2025-03-13 23:30", "2025-03-14 00:30", "2025-03-14 23:30"])
    zoned = pd.DataFrame({"when": utc.tz_localize("UTC").tz_convert("Europe/Paris")})
    # In Paris these are 03-14 00:30, 03-14 01:30, and 03-15 00:30: the day is Paris's.
    assert labels(zoned, FilterCondition("when", Op.ON, value=dt.date(2025, 3, 14))) == [0, 1]
    noon_paris = FilterCondition("when", Op.AFTER, value=dt.datetime(2025, 3, 14, 0, 30))
    assert labels(zoned, noon_paris) == [1, 2]  # local time, in the column's zone
    offset = dt.datetime(2025, 3, 13, 23, 30, tzinfo=dt.UTC)
    assert labels(zoned, FilterCondition("when", Op.ON, value=offset)) == [0]  # an instant


def test_time_zone_mismatches_and_dst_gaps_are_refused() -> None:
    naive = column_infos(NAIVE)
    with_offset = FilterCondition("when", Op.ON, value=dt.datetime(2025, 3, 14, tzinfo=dt.UTC))
    (problem,) = config_problems(FilterConfig(conditions=(with_offset,)), naive)
    assert "has a time zone offset, but the column has no time zone" in problem
    paris = (ColumnInfo("when", ColumnKind.DATETIME, "Europe/Paris"),)
    gap = FilterCondition("when", Op.ON, value=dt.datetime(2025, 3, 30, 2, 30))
    (problem,) = config_problems(FilterConfig(conditions=(gap,)), paris)
    assert "does not exist or occurs twice in Europe/Paris" in problem
    repeated = FilterCondition("when", Op.ON, value=dt.datetime(2025, 10, 26, 2, 30))
    assert config_problems(FilterConfig(conditions=(repeated,)), paris)
    whole_day = FilterCondition("when", Op.ON, value=dt.date(2025, 3, 30))  # days are fine
    assert config_problems(FilterConfig(conditions=(whole_day,)), paris) == ()


def test_a_day_whose_midnight_does_not_exist_starts_at_its_first_moment() -> None:
    # Santiago skipped from 2024-09-08 00:00 to 01:00 (daylight-saving time began).
    local = pd.to_datetime(["2024-09-07 23:30", "2024-09-08 01:15"]).tz_localize("America/Santiago")
    data = pd.DataFrame({"when": local})
    condition = FilterCondition("when", Op.ON, value=dt.date(2024, 9, 8))
    assert labels(data, condition) == [1]


def test_python_dates_in_object_columns() -> None:
    data = pd.DataFrame(
        {"when": pd.Series([dt.date(2025, 3, 14), None, dt.datetime(2025, 3, 15, 9)], dtype=object)}
    )
    assert labels(data, FilterCondition("when", Op.ON, value=dt.date(2025, 3, 14))) == [0]
    assert labels(data, FilterCondition("when", Op.ON_OR_AFTER, value=dt.date(2025, 3, 14))) == [
        0,
        2,
    ]


def test_zoned_dates_in_object_columns_keep_their_time_zone() -> None:
    # Review finding 3: this raised TypeError ("Invalid comparison") and broke the page.
    utc = pd.DataFrame(
        {"t": pd.Series([dt.datetime(2025, 3, 14, 10, tzinfo=dt.UTC), None], dtype=object)}
    )
    assert column_infos(utc)[0].timezone == "UTC"  # recognized, never discarded
    assert labels(utc, FilterCondition("t", Op.ON, value=dt.date(2025, 3, 14))) == [0]
    # Paris: 23:30 UTC on the 13th is 00:30 on the 14th there, and the day is Paris's.
    paris = ZoneInfo("Europe/Paris")
    local = pd.DataFrame(
        {
            "t": pd.Series(
                [
                    dt.datetime(2025, 3, 14, 0, 30, tzinfo=paris),
                    dt.datetime(2025, 3, 13, 23, 30, tzinfo=paris),
                ],
                dtype=object,
            )
        }
    )
    assert column_infos(local)[0].timezone == "Europe/Paris"
    assert labels(local, FilterCondition("t", Op.ON, value=dt.date(2025, 3, 14))) == [0]
    gap = FilterCondition("t", Op.ON, value=dt.datetime(2025, 3, 30, 2, 30))  # DST rules kept
    with pytest.raises(AnalysisConfigError, match="does not exist or occurs twice"):
        apply_filters(local, FilterConfig(conditions=(gap,)))
    fixed = dt.timezone(dt.timedelta(hours=2))
    offsets = pd.DataFrame(
        {"t": pd.Series([dt.datetime(2025, 3, 14, 1, tzinfo=fixed)], dtype=object)}
    )
    assert column_infos(offsets)[0].timezone == "UTC+02:00"
    assert labels(offsets, FilterCondition("t", Op.ON, value=dt.date(2025, 3, 14))) == [0]


@pytest.mark.parametrize(
    "values",
    [
        [dt.datetime(2025, 3, 14, 10, tzinfo=dt.UTC), dt.datetime(2025, 3, 14, 10)],  # with/without
        [
            dt.datetime(2025, 3, 14, 10, tzinfo=dt.UTC),
            dt.datetime(2025, 3, 14, 10, tzinfo=ZoneInfo("Europe/Paris")),  # different zones
        ],
    ],
)
def test_object_columns_without_one_time_zone_are_refused(values) -> None:
    data = pd.DataFrame({"t": pd.Series(values, dtype=object)})
    assert column_infos(data)[0].timezone is None  # no single zone to use
    day = FilterCondition("t", Op.ON, value=dt.date(2025, 3, 14))
    with pytest.raises(AnalysisConfigError, match="cannot be filtered by date"):
        apply_filters(data, FilterConfig(conditions=(day,)))


# --- Logic, empty data, and validation -----------------------------------------------


def test_and_or_and_empty_configurations() -> None:
    city = FilterCondition("t", Op.EQUALS, value="Rome")
    paris = FilterCondition("t", Op.EQUALS, value="Paris")
    assert labels(TEXT, city, paris) == []
    assert labels(TEXT, city, paris, logic=FilterLogic.OR) == [0, 7]
    outcome = apply_filters(TEXT, FilterConfig())  # D7: every row, source order
    assert outcome.data.index.tolist() == list(range(8))
    assert (outcome.input_rows, outcome.result_rows) == (8, 8)


def test_empty_data_and_empty_results_keep_their_columns() -> None:
    empty = TEXT.iloc[:0]
    outcome = apply_filters(empty, FilterConfig(conditions=(FilterCondition("t", Op.IS_MISSING),)))
    assert outcome.data.empty and list(outcome.data.columns) == ["t", "m"]
    assert (outcome.input_rows, outcome.result_rows) == (0, 0)
    none = apply_filters(
        TEXT, FilterConfig(conditions=(FilterCondition("t", Op.EQUALS, value="?"),))
    )
    assert none.result_rows == 0 and list(none.data.columns) == ["t", "m"]


def test_invalid_settings_are_explained_and_refused() -> None:
    infos = column_infos(pd.DataFrame({"n": [1], "t": pd.array(["a"], dtype="str")}))
    config = FilterConfig(
        conditions=(
            FilterCondition("gone", Op.IS_MISSING),
            FilterCondition("n", Op.CONTAINS, value="1"),
            FilterCondition("n", Op.EQUALS, value="1"),
            FilterCondition("n", Op.BETWEEN, value=5, upper=1),
            FilterCondition("t", Op.EQUALS, value=1),
            FilterCondition("n", Op.EQUALS, value=1, ignore_case=True),
        ),
        sort=(SortKey("missing"),),
    )
    assert config_problems(config, infos) == (
        'Condition 1: column "gone" is not in this source.',
        'Condition 2: "contains" does not apply to "n", which holds Integer values.',
        'Condition 3: "n" holds numbers; enter numbers.',
        "Condition 4: the lower bound is greater than the upper bound.",
        'Condition 5: "t" is filtered as text; enter text.',
        "Condition 6: Ignore case applies to text conditions only.",
        'Sort 1: column "missing" is not in this source.',
    )
    with pytest.raises(AnalysisConfigError, match="is not in this source"):
        apply_filters(pd.DataFrame({"n": [1]}), FilterConfig(conditions=config.conditions[:1]))
    late = FilterCondition("when", Op.BETWEEN, value=dt.date(2025, 2, 1), upper=dt.date(2025, 1, 1))
    assert config_problems(FilterConfig(conditions=(late,)), column_infos(NAIVE)) == (
        "Condition 1: the start is after the end.",
    )


def test_ambiguous_column_names_are_refused() -> None:
    data = pd.DataFrame([[1, 2]], columns=["a", "a"])
    with pytest.raises(AnalysisConfigError, match='more than one column is named "a"'):
        apply_filters(data, FilterConfig(conditions=(FilterCondition("a", Op.IS_MISSING),)))


def test_filtering_never_changes_the_data() -> None:
    for data in (NUMBERS, TEXT, NAIVE):
        before = fingerprint(data)
        config = FilterConfig(sort=(SortKey(str(data.columns[0]), True),))
        result = apply_filters(data, config).data
        result[result.columns[0]] = "changed"  # changing the result
        assert fingerprint(data) == before


# --- Sorting (D6) --------------------------------------------------------------------


def sorted_labels(data: pd.DataFrame, *keys: SortKey) -> list:
    return apply_filters(data, FilterConfig(sort=keys)).data.index.tolist()


def test_multi_column_sort_with_priorities_and_directions() -> None:
    data = pd.DataFrame({"g": ["b", "a", "b", "a"], "n": [1, 2, 3, 1]})
    assert sorted_labels(data, SortKey("g"), SortKey("n", True)) == [1, 3, 2, 0]
    assert sorted_labels(data, SortKey("n"), SortKey("g", True)) == [0, 3, 1, 2]


def test_missing_values_are_last_in_both_directions() -> None:
    data = pd.DataFrame({"x": [2.0, np.nan, 1.0, np.nan, 3.0]})
    assert sorted_labels(data, SortKey("x")) == [2, 0, 4, 1, 3]
    assert sorted_labels(data, SortKey("x", True)) == [4, 0, 2, 1, 3]


def test_text_sorts_ignoring_case_with_a_case_sensitive_tiebreak() -> None:
    data = pd.DataFrame({"t": pd.array(["b", "B", "a", "A", None, "c"], dtype="str")})
    assert sorted_labels(data, SortKey("t")) == [3, 2, 1, 0, 5, 4]  # A, a, B, b, c, missing


def test_equal_keys_keep_the_source_order() -> None:
    data = pd.DataFrame({"k": [1, 1, 0, 1, 0]}, index=[50, 40, 30, 20, 10])
    assert sorted_labels(data, SortKey("k")) == [30, 10, 50, 40, 20]
    assert sorted_labels(data, SortKey("k", True)) == [50, 40, 20, 30, 10]


def test_mixed_columns_have_a_complete_order() -> None:
    data = pd.DataFrame(
        {
            "m": pd.Series(
                [
                    "b",
                    dt.date(2025, 1, 2),
                    True,
                    2,
                    None,
                    "A",
                    1.5,
                    False,
                    dt.datetime(2025, 1, 1, 12),
                    dt.timedelta(hours=1),
                    Decimal("1"),
                ],
                dtype=object,
            )
        }
    )
    order = [data["m"][i] for i in sorted_labels(data, SortKey("m"))]
    assert order == [
        Decimal("1"),
        1.5,
        2,  # numbers first
        "A",
        "b",  # then text
        False,
        True,  # then booleans
        dt.datetime(2025, 1, 1, 12),
        dt.date(2025, 1, 2),  # then dates
        dt.timedelta(hours=1),  # then durations
        None,  # missing last
    ]


def test_values_that_cannot_be_ordered_are_refused() -> None:
    aware = dt.datetime(2025, 1, 1, tzinfo=dt.UTC)
    mixed_zones = pd.DataFrame({"d": pd.Series([dt.datetime(2025, 1, 1), aware], dtype=object)})
    with pytest.raises(AnalysisConfigError, match="dates with and without a time zone"):
        sort_order(mixed_zones, [SortKey("d")])
    odd = pd.DataFrame({"o": pd.Series([(1, 2), "a"], dtype=object)})
    with pytest.raises(AnalysisConfigError, match="cannot be sorted: it holds tuple values"):
        sort_order(odd, [SortKey("o")])
