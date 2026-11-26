"""Calculated Columns: contracts and the calculation engine (pure)."""

import ast
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.analysis.aggregations import aggregation_columns
from core.analysis.calculations import (
    calculated_column,
    calculation_problems,
    compute,
    definition_of,
    dependents,
    extend,
    name_problems,
    outcome_notes,
    rename_references,
)
from core.cleaning.pipeline import fingerprint
from core.common.analysis_types import CalculatedColumn, CalculationKind
from core.common.calculation_types import Calculation, Operand, Operation, operations_for
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError

Op = Operation
TEXT = pd.StringDtype(na_value=np.nan)


def col(name: str) -> Operand:
    return Operand(column=name)


def val(text: str) -> Operand:
    return Operand(value=text)


def calc(op: Operation, *operands: Operand, **options) -> Calculation:
    return Calculation(op, operands, options)


def values(data: pd.DataFrame, calculation: Calculation) -> list:
    return [None if pd.isna(v) else v for v in compute(data, calculation).values]


@pytest.fixture
def numbers() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "a": pd.array([7, -7, None, 2**62, 0], dtype="Int64"),
            "b": np.array([3, 3, 1, 4, 0], dtype=np.int64),
            "f": [1.5, -2.5, np.nan, 2.675, np.inf],
            "d": pd.Series(
                [Decimal("1.10"), Decimal("-2.5"), None, Decimal("3"), Decimal("0")],
                dtype=object,
            ),
            "t": pd.Series(["1", "2", "3", "4", "5"], dtype=TEXT),
        }
    )


# --- Contracts -----------------------------------------------------------------------


def test_every_operation_has_a_category_and_the_catalogue_is_complete() -> None:
    numeric = {"add", "subtract", "multiply", "divide", "percent_of", "power", "modulo"}
    assert numeric <= {op.value for op in operations_for(CalculationKind.NUMERIC)}
    assert {op.value for op in operations_for(CalculationKind.TEXT)} == {
        "combine", "upper", "lower", "title", "trim", "length",
        "first_characters", "last_characters", "replace",
    }  # fmt: skip
    assert len(operations_for(CalculationKind.DATE)) == 5


def test_definitions_round_trip_and_refuse_anything_unknown() -> None:
    total = calc(Op.MULTIPLY, col("amount"), val("1.2"))
    assert Calculation.from_config(total.to_config()) == total
    assert total.references() == ("amount",)
    assert total.describe() == "amount × “1.2”"
    with pytest.raises(ValueError):
        Calculation.from_config({"operation": "eval", "operands": []})
    with pytest.raises(ValueError):
        Calculation.from_config({"operation": "add", "operands": [{"code": "1+1"}]})
    with pytest.raises(ValueError):
        Calculation(Op.ADD, (col("a"), col("b")), {"places": 2})  # not an option of Add
    with pytest.raises(ValueError):
        Operand(column="a", value="1")


def test_dependencies_are_derived_from_the_operands_never_supplied() -> None:
    column = calculated_column("Total", calc(Op.ADD, col("a"), col("b")))
    assert column.depends_on == ("a", "b")
    forged = CalculatedColumn("Total", "numeric", column.definition, ("a",))
    with pytest.raises(AnalysisConfigError, match="does not match"):
        definition_of(forged)


def test_no_dynamic_code_execution_in_calculations() -> None:
    root = Path(__file__).resolve().parents[2]
    functions = {"eval", "exec", "compile", "__import__", "getattr", "setattr"}
    methods = {"eval", "exec", "query"}  # pandas.eval, DataFrame.eval, DataFrame.query
    for path in ("core/analysis/calculations.py", "core/common/calculation_types.py"):
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in functions, f"{path}: {node.func.id}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in methods, f"{path}: .{node.func.attr}"


# --- Numbers -------------------------------------------------------------------------


def test_whole_numbers_stay_exact_and_never_overflow(numbers: pd.DataFrame) -> None:
    added = compute(numbers, calc(Op.ADD, col("a"), col("b")))
    assert added.values.dtype == "Int64"
    assert values(numbers, calc(Op.ADD, col("a"), col("b"))) == [10, -4, None, 2**62 + 4, 0]
    product = values(numbers, calc(Op.MULTIPLY, col("a"), col("b")))
    assert product[3] == 2**64 and isinstance(product[3], int)  # beyond 64 bits
    assert added.counts["missing_input"] == 1


def test_division_and_modulo_by_zero_are_missing_and_counted(numbers: pd.DataFrame) -> None:
    divided = compute(numbers, calc(Op.DIVIDE, col("a"), col("b")))
    assert divided.values.dtype == np.float64
    assert divided.counts["division_by_zero"] == 1 and np.isnan(divided.values[4])
    assert values(numbers, calc(Op.MODULO, col("a"), col("b"))) == [1, 2, None, 0, None]
    assert values(numbers, calc(Op.MODULO, col("a"), val("-3")))[:2] == [-2, -1]  # divisor sign
    percent = compute(numbers, calc(Op.PERCENT_OF, col("b"), val("4")))
    assert list(percent.values) == [75.0, 75.0, 25.0, 100.0, 0.0]


def test_powers(numbers: pd.DataFrame) -> None:
    assert values(numbers, calc(Op.POWER, col("b"), val("2"))) == [9, 9, 1, 16, 0]
    negative = compute(numbers, calc(Op.POWER, col("b"), val("-1")))
    assert negative.values.dtype == np.float64 and negative.counts["division_by_zero"] == 1
    huge = compute(numbers, calc(Op.POWER, col("b"), val("1000")))
    assert huge.counts["invalid"] == 3  # 3^1000 and 4^1000 exceed 10^300
    root = compute(numbers, calc(Op.POWER, col("f"), val("0.5")))
    assert root.counts["invalid"] == 2  # -2.5 has no real root; infinity is not finite


def test_exact_decimals(numbers: pd.DataFrame) -> None:
    assert values(numbers, calc(Op.MULTIPLY, col("d"), val("1.2")))[:2] == [
        Decimal("1.320"),
        Decimal("-3.00"),
    ]
    third = values(numbers, calc(Op.DIVIDE, col("d"), val("3")))[0]
    assert third == Decimal("0.3666666666666666666666666667")  # 28 significant digits
    assert values(numbers, calc(Op.MODULO, col("d"), val("-2")))[:2] == [
        Decimal("-0.90"),
        Decimal("-0.5"),
    ]
    scaled = values(numbers, calc(Op.MULTIPLY, col("b"), val("1.5")))
    assert scaled[0] == Decimal("4.5")  # a decimal constant keeps whole numbers exact


def test_rounding_is_half_up_on_the_decimal_value(numbers: pd.DataFrame) -> None:
    rounded = values(numbers, calc(Op.ROUND, col("f"), places=2))
    assert rounded[3] == 2.68  # 2.675 as written, though stored as 2.67499999…
    assert values(numbers, calc(Op.ROUND, col("f"), places=0))[:2] == [2.0, -3.0]
    assert values(numbers, calc(Op.ROUND, col("d"), places=0))[:2] == [Decimal(1), Decimal(-3)]


def test_non_finite_results_are_missing(numbers: pd.DataFrame) -> None:
    outcome = compute(numbers, calc(Op.ADD, col("f"), val("1")))
    assert outcome.counts["invalid"] == 1 and np.isnan(outcome.values[4])
    assert not np.isinf(outcome.values).any()


def test_text_is_never_read_as_numbers(numbers: pd.DataFrame) -> None:
    with pytest.raises(AnalysisConfigError, match="holds Text values"):
        compute(numbers, calc(Op.ADD, col("t"), val("1")))
    with pytest.raises(AnalysisConfigError, match="is not a number"):
        compute(numbers, calc(Op.ADD, col("a"), val("1e3x")))


# --- Text ----------------------------------------------------------------------------


def test_text_operations() -> None:
    data = pd.DataFrame({"t": pd.Series(["  Paris ", "o'neil x", None, ""], dtype=TEXT)})
    assert values(data, calc(Op.UPPER, col("t")))[:2] == ["  PARIS ", "O'NEIL X"]
    assert values(data, calc(Op.TITLE, col("t")))[1] == "O'Neil X"
    assert values(data, calc(Op.TRIM, col("t"))) == ["Paris", "o'neil x", None, ""]
    assert values(data, calc(Op.LENGTH, col("t"))) == [8, 8, None, 0]
    assert values(data, calc(Op.LAST_CHARACTERS, col("t"), count=2))[1] == " x"
    replaced = values(data, calc(Op.REPLACE, col("t"), find=".", replace_with="!"))
    assert replaced[1] == "o'neil x"  # literal, never a pattern


def test_combine_writes_numbers_and_dates_deterministically() -> None:
    data = pd.DataFrame(
        {
            "city": pd.Series(["Paris", None], dtype=TEXT),
            "n": [2.0, 3.5],
            "d": pd.to_datetime(["2024-01-31", "2024-02-01"]),
        }
    )
    combined = compute(data, calc(Op.COMBINE, col("city"), col("n"), col("d"), separator="-"))
    assert list(combined.values)[0] == "Paris-2-2024-01-31"
    assert pd.isna(combined.values[1])  # a missing part makes the result missing
    lenient = calc(Op.COMBINE, col("city"), col("n"), separator="|", missing_as_empty=True)
    assert values(data, lenient) == ["Paris|2", "|3.5"]


# --- Dates ---------------------------------------------------------------------------


@pytest.fixture
def dates() -> pd.DataFrame:
    local = pd.to_datetime(
        ["2024-01-31 02:30", "2024-03-30 02:30", None, "2024-10-26 02:30", "1969-12-31 12:00"]
    )
    return pd.DataFrame(
        {
            "at": local.tz_localize("Europe/Paris"),
            "day": local.normalize(),
            "n": pd.array([1, 1, 1, 1, None], dtype="Int64"),
        }
    )


def test_date_parts_in_the_columns_zone(dates: pd.DataFrame) -> None:
    assert values(dates, calc(Op.DATE_PART, col("at"), part="year")) == [
        2024,
        2024,
        None,
        2024,
        1969,
    ]
    assert values(dates, calc(Op.DATE_PART, col("day"), part="weekday"))[0] == 3  # Wednesday
    assert values(dates, calc(Op.DATE_PART, col("day"), part="iso_week"))[4] == 1


def test_adding_months_clamps_and_keeps_the_zone(dates: pd.DataFrame) -> None:
    outcome = compute(dates, calc(Op.ADD_TIME, col("at"), val("1"), unit="months"))
    assert str(outcome.values.dtype.tz) == "Europe/Paris"
    assert outcome.values[0] == pd.Timestamp("2024-02-29 02:30", tz="Europe/Paris")
    subtracted = compute(dates, calc(Op.SUBTRACT_TIME, col("day"), col("n"), unit="years"))
    assert subtracted.values[0] == pd.Timestamp("2023-01-31")
    assert subtracted.counts["missing_input"] == 2  # a missing date and a missing amount


def test_daylight_saving_gaps_and_repeats_are_explicit(dates: pd.DataFrame) -> None:
    # 2024-03-31 02:30 does not exist in Paris; 2024-10-27 02:30 occurs twice.
    outcome = compute(dates, calc(Op.ADD_TIME, col("at"), val("1"), unit="days"))
    assert outcome.counts["shifted"] == 1 and outcome.counts["ambiguous"] == 1
    assert outcome.values[1] == pd.Timestamp("2024-03-31 03:00", tz="Europe/Paris")
    assert outcome.values[3] == pd.Timestamp("2024-10-27 02:30+02:00")  # the earlier moment
    notes = " ".join(outcome_notes(outcome.counts))
    assert "moved forward" in notes and "earlier moment" in notes


def test_dates_outside_the_supported_range_are_missing(dates: pd.DataFrame) -> None:
    outcome = compute(dates, calc(Op.ADD_TIME, col("day"), val("9000"), unit="years"))
    assert outcome.counts["out_of_range"] == 4 and outcome.values.isna().all()


def test_differences_are_signed_calendar_days_and_weeks_toward_zero(dates) -> None:
    forward = calc(Op.DATE_DIFFERENCE, col("day"), val("2024-02-10"), unit="days")
    assert values(dates, forward)[:2] == [10, -49]
    weeks = calc(Op.DATE_DIFFERENCE, col("day"), val("2024-02-10"), unit="weeks")
    assert values(dates, weeks)[:2] == [1, -7]  # 10 days: 1 week; -49 days: -7 weeks
    backward = calc(Op.DATE_DIFFERENCE, val("2024-02-10"), col("day"), unit="weeks")
    assert values(dates, backward)[:2] == [-1, 7]
    with pytest.raises(AnalysisConfigError, match="different time zones"):
        compute(dates, calc(Op.DATE_DIFFERENCE, col("day"), col("at")))


def test_a_column_mixing_time_zones_is_refused() -> None:
    mixed = pd.Series(
        [pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-01-01", tz="Asia/Tokyo")],
        dtype=object,
    )
    data = pd.DataFrame({"m": mixed})
    with pytest.raises(AnalysisConfigError):
        compute(data, calc(Op.START_OF, col("m"), unit="day"))


def test_start_of_period(dates: pd.DataFrame) -> None:
    starts = compute(dates, calc(Op.START_OF, col("at"), unit="month")).values
    assert starts[0] == pd.Timestamp("2024-01-01", tz="Europe/Paris")
    assert starts[4] == pd.Timestamp("1969-12-01", tz="Europe/Paris")


# --- Empty inputs, names, dependencies, and the input --------------------------------


def test_empty_and_all_missing_results_keep_their_types() -> None:
    empty = pd.DataFrame(
        {
            "a": pd.array([], dtype="Int64"),
            "d": pd.Series([], dtype=object),
            "t": pd.Series([], dtype=TEXT),
            "at": pd.Series([], dtype="datetime64[us, UTC]"),
        }
    )
    frame = extend(
        empty,
        (
            calculated_column("x", calc(Op.ADD, col("a"), val("1"))),
            calculated_column("y", calc(Op.UPPER, col("t"))),
            calculated_column("z", calc(Op.START_OF, col("at"), unit="day")),
        ),
    )
    kinds = {info.name: info.kind for info in aggregation_columns(frame)}
    assert kinds["x"] is ColumnKind.INTEGER
    assert kinds["y"] is ColumnKind.TEXT
    assert kinds["z"] is ColumnKind.DATETIME
    exact = pd.DataFrame({"d": pd.Series([Decimal("1"), None], dtype=object)})
    nothing = compute(exact, calc(Op.DIVIDE, col("d"), val("0")))
    assert nothing.values.dtype == np.float64  # no value left: still a number column
    assert aggregation_columns(pd.DataFrame({"r": nothing.values}))[0].kind is ColumnKind.DECIMAL


def test_names_are_unique_ignoring_case() -> None:
    assert name_problems("Total", ["amount"]) == ()
    assert "already used" in name_problems("AMOUNT", ["amount"])[0]
    assert name_problems(" x", []) == ("Remove the spaces around the name.",)
    assert name_problems("x" * 101, [])[0].startswith("Names have at most")


def test_dependents_are_transitive_and_renames_follow() -> None:
    total = calculated_column("Total", calc(Op.ADD, col("a"), col("b")))
    double = calculated_column("Double", calc(Op.MULTIPLY, col("Total"), val("2")))
    other = calculated_column("Other", calc(Op.NEGATE, col("a")))
    triple = calculated_column("Triple", calc(Op.ADD, col("Double"), col("Total")))
    columns = (total, double, other, triple)
    assert dependents(columns, "Total") == ("Double", "Triple")
    renamed = rename_references(columns, "Total", "Gross")
    assert renamed[1].depends_on == ("Gross",) and renamed[3].depends_on == ("Double", "Gross")
    assert renamed[2] is other


def test_columns_read_only_earlier_columns_and_the_input_is_never_changed(numbers) -> None:
    before = fingerprint(numbers)
    later = calculated_column("Later", calc(Op.NEGATE, col("Total")))
    total = calculated_column("Total", calc(Op.ADD, col("a"), col("b")))
    with pytest.raises(AnalysisConfigError, match="“Later”"):
        extend(numbers, (later, total))
    frame = extend(numbers, (total, calculated_column("Neg", calc(Op.NEGATE, col("Total")))))
    assert list(frame.columns)[-2:] == ["Total", "Neg"]
    assert fingerprint(numbers) == before and list(numbers.columns) == ["a", "b", "f", "d", "t"]


def test_problems_name_the_operand() -> None:
    infos = aggregation_columns(pd.DataFrame({"a": [1], "t": ["x"]}))
    problems = calculation_problems(calc(Op.DIVIDE, col("t"), col("missing")), infos)
    assert problems[0].startswith("Dividend:") and problems[1].startswith("Divisor:")
    assert calculation_problems(calc(Op.ADD, val("1"), val("2")), infos)[0].startswith(
        "Choose at least one column"
    )
