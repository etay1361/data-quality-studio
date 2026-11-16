"""Missing-value actions (core/cleaning/missing_values.py), run through the pipeline."""

import dataclasses
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.snapshots import make_snapshot
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningConfigError, CleaningOperationError

NAN = np.nan


def stored(columns: dict, index=None) -> pd.DataFrame:
    return make_snapshot(pd.DataFrame(columns, index=index))


def run(operation, data: pd.DataFrame):
    return run_operation(operation, data)


def filled(operation, data: pd.DataFrame) -> pd.DataFrame:
    return run(operation, data).result.data


def column(values, dtype=None) -> pd.DataFrame:
    return stored({"c": pd.array(values, dtype=dtype) if dtype else values})


# --- Configuration -------------------------------------------------------------------


def test_operations_implement_the_protocol_and_are_frozen() -> None:
    fill = FillMissing(("a",), FillMethod.MEAN)
    drop = DropMissingRows(("a",))
    assert isinstance(fill, CleaningOperation) and isinstance(drop, CleaningOperation)
    with pytest.raises(dataclasses.FrozenInstanceError):
        fill.method = FillMethod.MODE  # configuration is fixed once created
    assert FillMissing("a", "mean").columns == ("a",)  # one name is one column
    assert FillMissing(["a", "b"], "mode").method is FillMethod.MODE


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"columns": (), "method": "mean"}, "at least one column"),
        ({"columns": ("a", "a"), "method": "mean"}, "only once"),
        ({"columns": ("a", 1), "method": "mean"}, "by their names"),
        ({"columns": ("",), "method": "mean"}, "by their names"),
        ({"columns": ("a",), "method": "average"}, "not a fill method"),
        ({"columns": ("a",), "method": "mean", "value": 0}, "only with the fixed-value"),
        ({"columns": ("a",), "method": "value"}, "Choose a fill value"),
        ({"columns": ("a",), "method": "value", "value": NAN}, "Choose a fill value"),
        ({"columns": ("a",), "method": "value", "value": pd.NA}, "Choose a fill value"),
        ({"columns": ("a",), "method": "value", "value": pd.NaT}, "Choose a fill value"),
        ({"columns": ("a",), "method": "value", "value": [1]}, "not list"),
        ({"columns": ("a",), "method": "value", "value": {"k": 1}}, "not dict"),
        ({"columns": ("a",), "method": "value", "value": (1,)}, "not tuple"),
        ({"columns": ("a",), "method": "value", "value": object()}, "not object"),
    ],
)
def test_invalid_settings_are_refused_on_creation(kwargs, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        FillMissing(**kwargs)


def test_drop_rows_settings_are_validated() -> None:
    with pytest.raises(CleaningConfigError, match="at least one column"):
        DropMissingRows(())
    with pytest.raises(CleaningConfigError, match="only once"):
        DropMissingRows(("a", "a"))
    assert issubclass(CleaningConfigError, CleaningOperationError)


@pytest.mark.parametrize(
    ("operation", "text"),
    [
        (FillMissing(("a", "b"), "mean"), 'Fill missing values in "a", "b" with the mean'),
        (FillMissing(("a",), "value", "Unknown"), 'Fill missing values in "a" with "Unknown"'),
        (FillMissing(("a",), "value", date(2026, 1, 2)), "with 2026-01-02"),
        (FillMissing(("a",), "mode"), "with the most frequent value"),
        (FillMissing(("a",), "forward_fill"), "previous value (forward fill)"),
        (FillMissing(("a",), "backward_fill"), "next value (backward fill)"),
        (DropMissingRows(("a", "b")), 'Remove rows with missing values in "a", "b"'),
    ],
)
def test_descriptions(operation, text) -> None:
    assert text in operation.describe()


# --- Column selection ----------------------------------------------------------------


def test_unknown_and_ambiguous_columns_are_refused() -> None:
    data = stored({"a": [1.0, NAN]})
    with pytest.raises(CleaningOperationError, match='"b" is not in the data'):
        run(FillMissing(("b",), "mean"), data)
    twice = make_snapshot(pd.DataFrame([[1.0, NAN]], columns=["a", "a"]))
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        run(FillMissing(("a",), "mean"), twice)


def test_non_text_labels_are_selected_by_their_text() -> None:
    data = make_snapshot(pd.DataFrame({1: [1.0, NAN], "1x": [NAN, 2.0]}))
    after = filled(FillMissing(("1",), "value", 9.0), data)
    assert after[1].tolist() == [1.0, 9.0] and np.isnan(after["1x"].iloc[0])
    assert list(after.columns) == [1, "1x"]  # labels keep their type


def test_other_columns_with_duplicate_labels_are_kept() -> None:
    data = make_snapshot(pd.DataFrame([[1.0, NAN, NAN]], columns=["a", "b", "b"]))
    after = filled(FillMissing(("a",), "value", 0.0), data)  # nothing to fill in "a"
    assert list(after.columns) == ["a", "b", "b"]


# --- Fixed values and type preservation ----------------------------------------------


ZONE = "Europe/Paris"


@pytest.mark.parametrize(
    ("values", "dtype", "fill", "expected"),
    [
        ([1.5, NAN], None, 2, 2.0),
        ([1.5, NAN], None, np.float32(2.5), 2.5),
        ([1, None], "Int64", 7, 7),
        ([1, None], "Int64", 7.0, 7),
        ([1, None], "Int8", np.int16(100), 100),
        ([1.5, None], "Float64", 3, 3.0),
        ([1.5, NAN], None, Decimal("2.5"), 2.5),
        ([1, None], "Int64", Decimal("4"), 4),
        ([True, None], "boolean", False, False),
        ([True, None], "boolean", np.bool_(True), True),
        (["a", None], "str", "N/A", "N/A"),
        (["a", None], "string", "", ""),
        ([1, None], "int64[pyarrow]", 5, 5),
        (["a", None], "large_string[pyarrow]", "z", "z"),
    ],
)
def test_fixed_values_fill_without_changing_the_type(values, dtype, fill, expected) -> None:
    data = column(values, dtype)
    result = run(FillMissing(("c",), "value", fill), data)
    after = result.result.data
    assert after["c"].dtype == data["c"].dtype
    assert after["c"].iloc[0] == data["c"].iloc[0] and after["c"].iloc[1] == expected
    assert result.result.summary.cells_changed == 1
    assert result.result.resolved_params["filled"]["c"] == 1


def test_date_time_columns_take_matching_dates_and_times() -> None:
    naive = stored({"c": pd.to_datetime(["2026-01-01", None])})
    for value in (datetime(2026, 2, 1), pd.Timestamp("2026-02-01"), date(2026, 2, 1)):
        after = filled(FillMissing(("c",), "value", value), naive)
        assert after["c"].dtype == naive["c"].dtype
        assert after["c"].iloc[1] == pd.Timestamp("2026-02-01")
    aware = stored({"c": pd.to_datetime(["2026-01-01", None]).tz_localize(ZONE)})
    stamp = datetime(2026, 2, 1, 12, tzinfo=UTC)
    after = filled(FillMissing(("c",), "value", stamp), aware)
    assert after["c"].dtype == aware["c"].dtype and str(after["c"].dt.tz) == ZONE
    assert after["c"].iloc[1] == pd.Timestamp(stamp)  # the same instant, in the column's zone
    durations = stored({"c": pd.to_timedelta(["1h", None])})
    after = filled(FillMissing(("c",), "value", timedelta(minutes=5)), durations)
    assert after["c"].iloc[1] == pd.Timedelta(minutes=5)


def test_categorical_columns_take_existing_categories_only() -> None:
    data = stored({"c": pd.Categorical(["a", None], categories=["a", "b"])})
    after = filled(FillMissing(("c",), "value", "b"), data)
    assert after["c"].dtype == data["c"].dtype and after["c"].iloc[1] == "b"
    with pytest.raises(CleaningOperationError, match="one of its categories"):
        run(FillMissing(("c",), "value", "z"), data)


@pytest.mark.parametrize(
    ("values", "dtype", "fill", "needs"),
    [
        ([1.5, NAN], None, "x", "a number"),
        ([1.5, NAN], None, True, "a number"),
        ([1.5, NAN], None, 2**60 + 1, "store exactly"),
        ([1, None], "Int64", 2.5, "a whole number"),
        ([1, None], "Int64", Decimal("2.5"), "a whole number"),
        ([1, None], "Int64", True, "a whole number"),
        ([1, None], "Int8", 300, "from -128 to 127"),
        ([1, None], "UInt8", -1, "from 0 to 255"),
        ([True, None], "boolean", 1, "True or False"),
        (["a", None], "str", 1, "text"),
        (["a", None], "str", date(2026, 1, 1), "text"),
        ([1, None], "int64[pyarrow]", 2.5, "a whole number"),
        ([1, None], "int8[pyarrow]", 300, "from -128 to 127"),
    ],
)
def test_values_that_do_not_fit_are_refused(values, dtype, fill, needs) -> None:
    with pytest.raises(CleaningOperationError, match=needs):
        run(FillMissing(("c",), "value", fill), column(values, dtype))


def test_time_zones_must_match_the_column() -> None:
    naive = stored({"c": pd.to_datetime(["2026-01-01", None])})
    with pytest.raises(CleaningOperationError, match="without a time zone"):
        run(FillMissing(("c",), "value", datetime(2026, 1, 1, tzinfo=UTC)), naive)
    aware = stored({"c": pd.to_datetime(["2026-01-01", None]).tz_localize("UTC")})
    with pytest.raises(CleaningOperationError, match="with a time zone"):
        run(FillMissing(("c",), "value", datetime(2026, 1, 1)), aware)
    with pytest.raises(CleaningOperationError, match="a date and time"):
        run(FillMissing(("c",), "value", "2026-01-01"), aware)  # text is never parsed


def test_arrow_time_zones_are_checked_rather_than_assumed() -> None:
    data = stored(
        {
            "c": pd.array(
                [pd.Timestamp("2026-01-01", tz="UTC"), None], dtype="timestamp[us, tz=UTC][pyarrow]"
            )
        }
    )
    with pytest.raises(CleaningOperationError, match="with a time zone"):
        run(FillMissing(("c",), "value", datetime(2026, 1, 1)), data)


def test_uniform_object_columns_keep_their_kind() -> None:
    booleans = stored({"c": pd.array([True, NAN, False], dtype=object)})  # imported Booleans
    after = filled(FillMissing(("c",), "value", False), booleans)
    assert after["c"].dtype == object and after["c"].tolist() == [True, False, False]
    assert type(after["c"].iloc[1]) is bool
    for wrong in ("False", 0, 0.0):
        with pytest.raises(CleaningOperationError, match="Boolean value like its other"):
            run(FillMissing(("c",), "value", wrong), booleans)
    decimals = stored({"c": pd.array([1.5, None], dtype=object)})
    after = filled(FillMissing(("c",), "value", 2), decimals)
    assert type(after["c"].iloc[1]) is float  # an integer stored as the column's decimals


def test_mixed_or_empty_object_columns_accept_any_supported_value() -> None:
    mixed = stored({"c": pd.array([1, "a", None], dtype=object)})
    assert filled(FillMissing(("c",), "value", Decimal("2.5")), mixed)["c"].iloc[2] == Decimal(
        "2.5"
    )
    empty = stored({"c": pd.array([None, NAN], dtype=object)})
    assert filled(FillMissing(("c",), "value", "x"), empty)["c"].tolist() == ["x", "x"]


def test_unsupported_column_types_are_refused() -> None:
    periods = stored({"c": pd.array([pd.Period("2026-01", "M"), None], dtype="period[M]")})
    with pytest.raises(CleaningOperationError, match="cannot be filled"):
        run(FillMissing(("c",), "value", 1), periods)


def test_values_are_checked_even_when_nothing_is_missing() -> None:
    data = stored({"c": [1.5, 2.5]})
    with pytest.raises(CleaningOperationError, match="a number"):
        run(FillMissing(("c",), "value", "x"), data)
    with pytest.raises(CleaningOperationError, match="needs numbers"):
        run(FillMissing(("c",), "mean"), stored({"c": pd.array(["a", "b"], dtype="str")}))


# --- What counts as missing ----------------------------------------------------------


def test_every_missing_marker_is_filled_and_text_markers_are_kept() -> None:
    data = stored({"c": pd.array(["a", None, NAN, pd.NA, pd.NaT], dtype=object)})
    after = filled(FillMissing(("c",), "value", "x"), data)
    assert after["c"].tolist() == ["a", "x", "x", "x", "x"]
    text = stored({"c": pd.array(["N/A", "", None], dtype="str")})
    result = run(FillMissing(("c",), "value", "x"), text).result
    assert result.data["c"].tolist() == ["N/A", "", "x"]  # "N/A" and "" are values
    assert result.summary.cells_changed == 1


def test_nan_and_na_are_both_missing_in_numeric_columns() -> None:
    assert filled(FillMissing(("c",), "value", 0.0), column([NAN, 1.0]))["c"].tolist() == [0, 1]
    masked = column([None, 1.5], "Float64")
    assert filled(FillMissing(("c",), "value", 0.0), masked)["c"].tolist() == [0.0, 1.5]


# --- Mean and median -----------------------------------------------------------------


def test_mean_and_median_of_decimal_columns() -> None:
    data = stored({"c": [1.0, NAN, 2.0, 6.0, NAN]})
    mean = run(FillMissing(("c",), "mean"), data).result
    assert mean.data["c"].tolist() == [1.0, 3.0, 2.0, 6.0, 3.0]
    assert mean.resolved_params["fill_values"]["c"] == 3.0
    assert mean.summary.cells_changed == 2 and mean.summary.cells_set_missing == 0
    assert filled(FillMissing(("c",), "median"), data)["c"].iloc[1] == 2.0


def test_integer_columns_need_whole_number_statistics() -> None:
    whole = column([1, None, 3], "Int64")
    after = filled(FillMissing(("c",), "mean"), whole)
    assert after["c"].dtype == "Int64" and after["c"].tolist() == [1, 2, 3]
    fractional = column([1, None, 2], "Int64")
    for method in ("mean", "median"):
        with pytest.raises(CleaningOperationError, match="1.5, which is not a whole number"):
            run(FillMissing(("c",), method), fractional)


def test_integer_statistics_are_exact_for_large_values() -> None:
    big = 2**62
    data = column([big, None, big], "Int64")  # their sum overflows 64-bit integers
    assert filled(FillMissing(("c",), "mean"), data)["c"].iloc[1] == big
    odd = column([big + 1, None, big + 2, big + 4], "Int64")
    assert filled(FillMissing(("c",), "median"), odd)["c"].iloc[1] == big + 2


@pytest.mark.parametrize(
    ("values", "dtype"),
    [
        ([True, None], "boolean"),
        (["a", None], "str"),
        ([1.5, None], object),
        ([1 + 2j, NAN], None),
    ],
)
def test_mean_and_median_need_numeric_columns(values, dtype) -> None:
    data = stored({"c": pd.array(values, dtype=dtype) if dtype else values})
    for method in ("mean", "median"):
        with pytest.raises(CleaningOperationError, match="needs numbers"):
            run(FillMissing(("c",), method), data)


def test_statistics_of_columns_without_values_are_refused() -> None:
    for method in ("mean", "median", "mode"):
        with pytest.raises(CleaningOperationError, match="has no values"):
            run(FillMissing(("c",), method), stored({"c": [NAN, NAN]}))


def test_non_finite_means_are_refused() -> None:
    with pytest.raises(CleaningOperationError, match="not a finite number"):
        run(FillMissing(("c",), "mean"), stored({"c": [np.inf, NAN, 1.0]}))


# --- Mode ----------------------------------------------------------------------------


def test_mode_ties_go_to_the_value_that_appears_first() -> None:
    data = stored({"c": pd.array(["b", "a", "a", "b", None], dtype="str")})
    result = run(FillMissing(("c",), "mode"), data).result
    assert result.data["c"].iloc[4] == "b" and result.resolved_params["fill_values"]["c"] == "b"


def test_mode_compares_object_values_exactly() -> None:
    data = stored({"c": pd.array([True, 1, 1.0, 1, None], dtype=object)})
    after = filled(FillMissing(("c",), "mode"), data)
    assert type(after["c"].iloc[4]) is int  # 1 occurs twice; True and 1.0 once each


@pytest.mark.parametrize(
    "values",
    [
        pd.Categorical(["x", "y", "y", None]),
        pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-02", None]),
        pd.array([1, 2, 2, None], dtype="Int64"),
        pd.array([True, False, False, None], dtype="boolean"),
    ],
)
def test_mode_keeps_every_type(values) -> None:
    data = stored({"c": values})
    after = filled(FillMissing(("c",), "mode"), data)
    assert after["c"].dtype == data["c"].dtype
    assert after["c"].iloc[3] == data["c"].iloc[1]


# --- Forward and backward fill -------------------------------------------------------


def test_forward_and_backward_fill_follow_row_order_not_labels() -> None:
    data = stored({"c": [NAN, 1.0, NAN, 3.0, NAN]}, index=[50, 40, 30, 20, 10])
    forward = run(FillMissing(("c",), "forward_fill"), data).result
    assert forward.data["c"].tolist()[1:] == [1.0, 1.0, 3.0, 3.0]
    assert np.isnan(forward.data["c"].iloc[0])  # nothing before the first row
    assert forward.resolved_params["filled"]["c"] == 2
    assert forward.resolved_params["remaining_missing"]["c"] == 1
    assert list(forward.data.index) == [50, 40, 30, 20, 10]
    backward = filled(FillMissing(("c",), "backward_fill"), data)
    assert backward["c"].tolist()[:4] == [1.0, 1.0, 3.0, 3.0] and np.isnan(backward["c"].iloc[4])


@pytest.mark.parametrize(
    "values",
    [
        pd.array([1, None], dtype="Int64"),
        pd.Categorical(["a", None]),
        pd.array(["a", None], dtype="str"),
        pd.array([True, None], dtype=object),
        pd.to_datetime(["2026-01-01", None]).tz_localize("UTC"),
    ],
)
def test_forward_fill_keeps_every_type(values) -> None:
    data = stored({"c": values})
    after = filled(FillMissing(("c",), "forward_fill"), data)
    assert after["c"].dtype == data["c"].dtype and after["c"].iloc[1] == data["c"].iloc[0]


# --- Several columns, no-ops, and isolation ------------------------------------------


def test_several_columns_are_filled_independently() -> None:
    data = stored({"a": [1.0, NAN, 3.0], "b": [NAN, 2.0, 2.0], "other": [NAN, NAN, 1.0]})
    result = run(FillMissing(("a", "b"), "mean"), data).result
    assert result.data["a"].iloc[1] == 2.0 and result.data["b"].iloc[0] == 2.0
    assert result.data["other"].isna().sum() == 2  # not selected: unchanged
    assert dict(result.resolved_params["fill_values"]) == {"a": 2.0, "b": 2.0}
    assert result.summary.cells_changed == 2


def test_columns_without_missing_values_are_no_ops() -> None:
    data = stored({"a": [1.0, 2.0]})
    outcome = run(FillMissing(("a",), "mean"), data)
    assert not outcome.changes_data and not outcome.result.summary.has_changes
    assert outcome.result.resolved_params["filled"]["a"] == 0
    assert dict(outcome.result.resolved_params["fill_values"]) == {}


def test_empty_data_is_a_no_op() -> None:
    data = stored({"a": pd.Series([], dtype=float), "b": pd.Series([], dtype="str")})
    for operation in (
        FillMissing(("a",), "mean"),
        FillMissing(("b",), "mode"),
        FillMissing(("b",), "value", "x"),
        DropMissingRows(("a", "b")),
    ):
        assert not run(operation, data).changes_data


def test_unaffected_columns_and_rows_are_preserved_and_shared() -> None:
    data = stored({"a": [1.0, NAN, 3.0], "b": [4.0, 5.0, 6.0]}, index=["x", "y", "z"])
    after = filled(FillMissing(("a",), "value", 0.0), data)
    pd.testing.assert_series_equal(after["b"], data["b"])
    assert np.shares_memory(after["b"].to_numpy(), data["b"].to_numpy())  # not copied
    assert list(after.index) == ["x", "y", "z"]
    assert data["a"].isna().sum() == 1  # the input is never changed


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = stored(
        {"a": [1.0, NAN, 3.0], "b": pd.array(["x", None, "x"], dtype="str"), "c": [NAN, 1.0, NAN]}
    )
    for method in FillMethod:
        if method is FillMethod.VALUE:
            continue
        operation = FillMissing(("a",) if method in ("mean", "median") else ("b", "c"), method)
        first, second = filled(operation, data), filled(operation, data)
        assert fingerprint(first) == fingerprint(second)
        preview = build_preview(operation, data, dataset_id="d", base_version=1, base_step_id="s")
        recompute_for_apply(preview, data)  # raises on any mismatch


# --- Dropping rows -------------------------------------------------------------------


def test_drop_rows_missing_any_selected_column() -> None:
    data = stored(
        {"a": [1.0, NAN, 3.0, 4.0], "b": ["p", "q", None, "s"], "c": [NAN, NAN, NAN, NAN]},
        index=[10, 20, 30, 40],
    )
    result = run(DropMissingRows(("a", "b")), data).result
    assert list(result.data.index) == [10, 40]  # labels and order kept
    assert result.summary.rows_removed == 2 and result.summary.cells_changed == 0
    assert dict(result.resolved_params["missing_by_column"]) == {"a": 1, "b": 1}
    assert result.resolved_params["removed_rows"] == 2


def test_drop_rows_edge_cases() -> None:
    complete = stored({"a": [1.0, 2.0]})
    assert not run(DropMissingRows(("a",)), complete).changes_data
    everything = stored({"a": [NAN, NAN], "b": [1.0, 2.0]})
    result = run(DropMissingRows(("a",)), everything).result
    assert result.data.empty and list(result.data.columns) == ["a", "b"]
    with pytest.raises(CleaningOperationError, match="not in the data"):
        run(DropMissingRows(("z",)), complete)


def test_column_precision_is_never_silently_changed() -> None:
    float32 = stored({"c": np.array([0.5, NAN, 1.0], dtype=np.float32)})
    after = filled(FillMissing(("c",), "mean"), float32)
    assert after["c"].dtype == np.float32 and after["c"].iloc[1] == np.float32(0.75)
    micro = stored({"c": pd.Series(pd.to_datetime(["2026-01-01", None])).astype("datetime64[us]")})
    finer = pd.Timestamp("2026-01-01 00:00:00.000000001")  # needs nanoseconds
    with pytest.raises(CleaningOperationError, match=r"store exactly \(in us\)"):
        run(FillMissing(("c",), "value", finer), micro)  # refused, never rounded
    durations = stored({"c": pd.Series(pd.to_timedelta(["1s", None])).astype("timedelta64[us]")})
    with pytest.raises(CleaningOperationError, match="a duration it can store exactly"):
        run(FillMissing(("c",), "value", pd.Timedelta(1, "ns")), durations)
    after = filled(FillMissing(("c",), "value", pd.Timestamp("2026-01-02 00:00:00.000001")), micro)
    assert after["c"].dtype == micro["c"].dtype and after["c"].iloc[1].microsecond == 1


def test_unsigned_integer_statistics_are_exact() -> None:
    top = 2**64 - 1
    data = column([top, None, top - 2], "UInt64")
    assert filled(FillMissing(("c",), "median"), data)["c"].iloc[1] == top - 1


def test_arrow_columns_refuse_values_arrow_would_truncate() -> None:
    import pyarrow as pa

    data = stored({"c": pd.array([date(2026, 1, 1), None], dtype=pd.ArrowDtype(pa.date32()))})
    after = filled(FillMissing(("c",), "value", date(2026, 1, 2)), data)
    assert after["c"].dtype == data["c"].dtype and after["c"].iloc[1] == date(2026, 1, 2)
    with pytest.raises(CleaningOperationError, match="store exactly"):  # Arrow drops the time
        run(FillMissing(("c",), "value", datetime(2026, 1, 2, 12)), data)


def test_values_changed_by_writing_are_refused_as_a_safety_net(monkeypatch) -> None:
    from core.cleaning import missing_values

    monkeypatch.setattr(missing_values, "compatible_value", lambda column, value, name: value)
    data = column([1, None], "int64[pyarrow]")  # pandas would silently write 2, not 2.5
    with pytest.raises(CleaningOperationError, match="without changing it"):
        run(FillMissing(("c",), "value", 2.5), data)
