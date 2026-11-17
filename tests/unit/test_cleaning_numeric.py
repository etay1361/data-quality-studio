"""Numeric cleaning: rounding and scaling (core/cleaning/numeric.py)."""

import dataclasses
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.cleaning.numeric import RoundValues, ScaleOperation, ScaleValues
from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.snapshots import make_snapshot
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningConfigError, CleaningOperationError

NAN = np.nan


def stored(values, dtype=None) -> pd.DataFrame:
    column = pd.array(values, dtype=dtype) if dtype else values
    return make_snapshot(pd.DataFrame({"c": column}))


def outcome(operation, data: pd.DataFrame):
    return run_operation(operation, data).result


def values(operation, data: pd.DataFrame) -> list:
    return outcome(operation, data).data["c"].tolist()


def refused(operation, data: pd.DataFrame, message: str) -> None:
    with pytest.raises(CleaningOperationError, match=message):
        run_operation(operation, data)


# --- Configuration -------------------------------------------------------------------


def test_protocol_frozen_and_described() -> None:
    rounding = RoundValues(("a", "b"), 2)
    scaling = ScaleValues("a", "divide", 1000)
    for operation in (rounding, scaling):
        assert isinstance(operation, CleaningOperation)
        with pytest.raises(dataclasses.FrozenInstanceError):
            operation.columns = ()
    assert scaling.operation is ScaleOperation.DIVIDE
    assert rounding.describe() == 'Round "a", "b" to 2 decimal places'
    assert RoundValues("a", 1).describe() == 'Round "a" to 1 decimal place'
    assert RoundValues("a", 0).describe() == 'Round "a" to whole numbers'
    assert RoundValues("a", -3).describe() == 'Round "a" to the nearest 1,000'
    assert scaling.describe() == 'Divide "a" by 1000'
    assert ScaleValues("a", "multiply", 0.1).describe() == 'Multiply "a" by 0.1'


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: RoundValues("a", 1.5), "whole number"),
        (lambda: RoundValues("a", True), "whole number"),
        (lambda: RoundValues("a", 16), "from -18 to 15"),
        (lambda: RoundValues("a", -19), "from -18 to 15"),
        (lambda: RoundValues((), 1), "at least one column"),
        (lambda: ScaleValues("a", "add", 2), "not a scaling operation"),
        (lambda: ScaleValues("a", "divide", 0), "Division by zero"),
        (lambda: ScaleValues("a", "divide", 0.0), "Division by zero"),
        (lambda: ScaleValues("a", "multiply", 0), "erase every value"),
        (lambda: ScaleValues("a", "multiply", NAN), "finite number"),
        (lambda: ScaleValues("a", "multiply", float("inf")), "finite number"),
        (lambda: ScaleValues("a", "multiply", Decimal("NaN")), "finite number"),
        (lambda: ScaleValues("a", "multiply", "2"), "must be a number"),
        (lambda: ScaleValues("a", "multiply", True), "must be a number"),
        (lambda: ScaleValues("a", "multiply", None), "must be a number"),
    ],
)
def test_invalid_settings_are_refused_on_creation(build, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        build()


# --- Rounding ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "decimals", "expected"),
    [
        (2.5, 0, 3.0),
        (-2.5, 0, -3.0),  # ties go away from zero
        (3.5, 0, 4.0),  # not to even
        (0.125, 2, 0.13),
        (2.675, 2, 2.68),  # the decimal value, not the binary value just below it
        (-2.675, 2, -2.68),
        (2.674, 2, 2.67),
        (1234.5, -2, 1200.0),
        (1250.0, -2, 1300.0),
        (-0.4, 0, 0.0),  # never -0.0
        (1e300, 2, 1e300),
    ],
)
def test_rounding_decimals(value, decimals, expected) -> None:
    result = values(RoundValues("c", decimals), stored([value, NAN]))
    assert result[0] == expected and np.isnan(result[1])
    assert np.signbit(result[0]) == (expected < 0)


def test_rounding_reports_the_precision_it_removes() -> None:
    result = outcome(RoundValues("c", 1), stored([1.25, 2.0, NAN, 3.14159]))
    assert result.data["c"].tolist()[:2] == [1.3, 2.0] and result.data["c"].iloc[3] == 3.1
    assert result.summary.cells_changed == 2 and result.summary.cells_set_missing == 0
    params = result.resolved_params
    assert params["changed"]["c"] == 2 and params["decimals"] == 1
    assert params["examples"]["c"] == ((1.25, 1.3), (3.14159, 3.1))
    assert "Rounding changes 2 values" in params["warnings"][0]
    assert "approximated" not in params or not params["approximated"]


@pytest.mark.parametrize("dtype", ["Int64", "int64", "Int8", "int64[pyarrow]"])
def test_rounding_integers_exactly(dtype) -> None:
    data = stored([15, -15, 25, 124], dtype)
    after = outcome(RoundValues("c", -1), data).data["c"]
    assert after.dtype == data["c"].dtype and after.tolist() == [20, -20, 30, 120]
    assert not run_operation(RoundValues("c", 2), data).changes_data  # already whole


def test_rounding_never_overflows() -> None:
    refused(RoundValues("c", -1), stored([125], "Int8"), "outside the column's range")
    big = 2**63 - 1
    refused(RoundValues("c", -1), stored([big], "Int64"), "outside the column's range")
    assert values(RoundValues("c", -18), stored([1.7e308]))[0] == 1.7e308  # within range


@pytest.mark.parametrize("dtype", ["Float64", "Float32", np.float32])
def test_rounding_keeps_float_types(dtype) -> None:
    data = make_snapshot(pd.DataFrame({"c": pd.array([2.675, None, 1.0], dtype=dtype)}))
    after = outcome(RoundValues("c", 2), data).data["c"]
    assert after.dtype == data["c"].dtype
    assert str(after.iloc[0]) in {"2.68", "2.6800000667572021"} or after.iloc[0] == pytest.approx(
        2.68
    )
    assert pd.isna(after.iloc[1])


def test_infinite_values_are_kept_by_rounding() -> None:
    after = values(RoundValues("c", 0), stored([np.inf, -np.inf, 1.5]))
    assert after == [np.inf, -np.inf, 2.0]


# --- Scaling -------------------------------------------------------------------------


def test_multiplying_and_dividing_decimals_exactly() -> None:
    data = stored([1.5, -2.0, NAN, 0.1])
    assert values(ScaleValues("c", "multiply", 100), data)[:2] == [150.0, -200.0]
    assert values(ScaleValues("c", "multiply", 100), data)[3] == 10.0  # 0.1 x 100, exactly
    assert values(ScaleValues("c", "divide", 1000), data)[0] == 0.0015
    assert values(ScaleValues("c", "multiply", -0.5), data)[:2] == [-0.75, 1.0]
    assert values(ScaleValues("c", "multiply", 0.1), stored([0.3]))[0] == 0.03
    assert np.isnan(values(ScaleValues("c", "divide", 4), data)[2])


def test_inexact_results_are_stored_nearest_and_reported() -> None:
    result = outcome(ScaleValues("c", "divide", 3), stored([1.0, 3.0, NAN, 2.0]))
    assert result.data["c"].tolist()[:2] == [1 / 3, 1.0]
    params = result.resolved_params
    assert params["approximated"] == {"c": 2}  # 1 / 3 and 2 / 3; 3 / 3 is exact
    example = params["approximation_examples"]["c"][0]
    assert example == (1.0, "0.33333333333333333333...", 1 / 3)
    assert '2 values of "c" cannot be stored exactly' in params["warnings"][0]


def test_scaling_integers_never_truncates_or_converts() -> None:
    data = stored([10, 20, None, 30], "Int64")
    after = outcome(ScaleValues("c", "divide", 10), data).data["c"]
    assert after.dtype == "Int64" and after.tolist() == [1, 2, pd.NA, 3]
    assert values(ScaleValues("c", "multiply", 2.5), data)[:2] == [25, 50]
    refused(ScaleValues("c", "divide", 4), data, "would become 2.5, not a whole number")
    refused(ScaleValues("c", "multiply", 0.3), stored([7], "int64"), "not a whole number")
    negative = values(ScaleValues("c", "multiply", -1), stored([5, -3], "int64"))
    assert negative == [-5, 3]


def test_scaling_never_overflows_or_loses_significant_precision() -> None:
    refused(ScaleValues("c", "multiply", 2), stored([2**62], "Int64"), "outside the column's range")
    refused(ScaleValues("c", "multiply", 300), stored([100], "Int8"), "outside the column's range")
    refused(ScaleValues("c", "multiply", 1e300), stored([1e10]), "too large for the column")
    refused(ScaleValues("c", "divide", 1e300), stored([1e-10]), "too small to store accurately")
    refused(ScaleValues("c", "multiply", 2), stored([np.inf]), "is infinite")
    float32 = stored(np.array([1e30], dtype=np.float32))
    refused(ScaleValues("c", "multiply", 1e10), float32, "too large for the column")


def test_scaling_keeps_float_types_and_missing_values() -> None:
    for dtype in ("Float64", "Float32", "float32[pyarrow]"):
        data = make_snapshot(pd.DataFrame({"c": pd.array([1.5, None], dtype=dtype)}))
        after = outcome(ScaleValues("c", "multiply", 2), data).data["c"]
        assert after.dtype == data["c"].dtype and after.iloc[0] == 3.0 and pd.isna(after.iloc[1])


def test_zero_results_are_positive_zero() -> None:
    after = values(ScaleValues("c", "multiply", -3), stored([0.0, 1.0]))
    assert after[0] == 0.0 and not np.signbit(after[0])


# --- Columns, no-ops, determinism ----------------------------------------------------


@pytest.mark.parametrize(
    "column",
    [
        pd.array(["1", "2"], dtype="str"),
        [True, False],
        pd.array([True, None], dtype="boolean"),
        pd.array([1, 2.5], dtype=object),
        pd.to_datetime(["2026-01-01"]),
        [1 + 2j],
    ],
)
def test_non_numeric_columns_are_refused(column) -> None:
    data = make_snapshot(pd.DataFrame({"c": column}))
    for operation in (RoundValues("c", 1), ScaleValues("c", "multiply", 2)):
        refused(operation, data, "not numbers")


def test_no_ops_and_unaffected_columns() -> None:
    data = make_snapshot(pd.DataFrame({"c": [1.5, 2.25], "d": [9.0, 8.0]}, index=["x", "y"]))
    assert not run_operation(RoundValues("c", 2), data).changes_data
    assert not run_operation(ScaleValues("c", "multiply", 1), data).changes_data
    after = outcome(ScaleValues("c", "multiply", 2), data).data
    assert list(after.index) == ["x", "y"] and after["d"].tolist() == [9.0, 8.0]
    assert np.shares_memory(after["d"].to_numpy(), data["d"].to_numpy())
    empty = make_snapshot(pd.DataFrame({"c": pd.Series([], dtype=float)}))
    assert not run_operation(RoundValues("c", 0), empty).changes_data
    all_missing = stored([NAN, NAN])
    assert not run_operation(ScaleValues("c", "divide", 3), all_missing).changes_data


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = make_snapshot(
        pd.DataFrame(
            {"c": [1.0, 2.675, NAN, -7.25], "i": pd.array([10, None, 30, 40], dtype="Int64")}
        )
    )
    for operation in (
        RoundValues(("c", "i"), -1),
        RoundValues("c", 2),
        ScaleValues(("c", "i"), "divide", 10),
        ScaleValues("c", "divide", 3),
    ):
        first, second = outcome(operation, data), outcome(operation, data)
        assert fingerprint(first.data) == fingerprint(second.data)
        preview = build_preview(operation, data, dataset_id="d", base_version=1, base_step_id="s")
        assert preview.resolved_params["warnings"] == first.resolved_params["warnings"]
        recompute_for_apply(preview, data)


# --- Precision: warnings per type, exact integers, and accepted float error ----------


@pytest.mark.parametrize(
    ("dtype", "digits"),
    [
        (np.float64, "about 15 to 16 significant digits"),
        ("Float64", "about 15 to 16 significant digits"),
        ("double[pyarrow]", "about 15 to 16 significant digits"),
        (np.float32, "about 6 to 7 significant digits"),
        ("Float32", "about 6 to 7 significant digits"),
        ("float[pyarrow]", "about 6 to 7 significant digits"),
    ],
)
def test_approximation_warnings_state_the_column_types_precision(dtype, digits) -> None:
    data = make_snapshot(pd.DataFrame({"c": pd.array([1.0, None, 2.0, 3.0], dtype=dtype)}))
    params = outcome(ScaleValues("c", "divide", 3), data).resolved_params
    assert params["approximated"] == {"c": 2}  # 1 / 3 and 2 / 3; 3 / 3 is exact
    assert len(params["approximation_examples"]["c"]) == 2
    assert params["approximation_examples"]["c"][0][:2] == (1.0, "0.33333333333333333333...")
    assert params["warnings"] == (
        f'2 values of "c" cannot be stored exactly and will be stored as the nearest value '
        f"this column can hold ({digits}).",
    )


TINY = Decimal("1.000000000000000000000000000001")  # 1 + 10^-30


@pytest.mark.parametrize("dtype", ["int64", "Int64", "int64[pyarrow]"])
def test_integer_results_are_exact_however_long_the_factor(dtype) -> None:
    big = 1234567890123456789
    data = stored([big], dtype)
    # The exact results differ from a whole number by about 10^-12: never cut off.
    refused(ScaleValues("c", "multiply", TINY), data, "not a whole number")
    refused(ScaleValues("c", "divide", TINY), data, "not a whole number")
    exact = outcome(ScaleValues("c", "multiply", 3), stored([big // 10], dtype)).data["c"]
    assert exact.tolist() == [(big // 10) * 3]  # 19 digits, computed exactly
    long_factor = Decimal("2." + "0" * 60)  # many digits, still exactly 2
    assert values(ScaleValues("c", "multiply", long_factor), stored([21], dtype)) == [42]


def test_non_float_decimal_columns_are_refused_clearly() -> None:
    import pyarrow as pa

    data = stored([Decimal("1.25")], pd.ArrowDtype(pa.decimal128(10, 2)))
    for operation in (ScaleValues("c", "multiply", 3), RoundValues("c", 1)):
        refused(operation, data, "only integer and floating-point columns")


@pytest.mark.parametrize(
    ("value", "dtype", "factor", "operation"),
    [
        (2.0**60, np.float64, 3, "divide"),  # large magnitude
        (1e300, np.float64, 1.7, "multiply"),
        (3e-308, np.float64, 1.5, "multiply"),  # just above the smallest normal value
        (0.1, np.float32, 3, "divide"),
        (16777216.0, np.float32, 1.0000001, "multiply"),  # float32's last exact integer
        (1e38, np.float32, 3, "multiply"),
    ],
)
def test_accepted_float_results_are_within_the_types_precision(
    value, dtype, factor, operation
) -> None:
    data = stored(np.array([value], dtype=dtype))
    stored_value = outcome(ScaleValues("c", operation, factor), data).data["c"].iloc[0]

    def decimal(number) -> Decimal:
        return Decimal(str(number) if dtype is np.float32 else repr(float(number)))

    factor_value = Decimal(repr(factor))
    exact = decimal(np.array([value], dtype=dtype)[0])
    exact = exact * factor_value if operation == "multiply" else exact / factor_value
    relative = abs((decimal(stored_value) - exact) / exact)
    assert relative <= Decimal(repr(float(np.finfo(dtype).eps))) / 2  # half a unit, at most
