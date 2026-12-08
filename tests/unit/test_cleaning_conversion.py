"""Data-type conversion (core/cleaning/conversion.py), run through the pipeline."""

import dataclasses
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from core.cleaning.conversion import TEXT_DTYPE, ConvertType, TargetType
from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.snapshots import make_snapshot
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningConfigError, CleaningOperationError

NAN = np.nan


def stored(columns: dict, index=None) -> pd.DataFrame:
    return make_snapshot(pd.DataFrame(columns, index=index))


def text(*values) -> pd.DataFrame:
    return stored({"c": pd.array(list(values), dtype="str")})


def objects(*values) -> pd.DataFrame:
    return stored({"c": pd.array(list(values), dtype=object)})


def convert(data: pd.DataFrame, target: str, **options):
    return run_operation(ConvertType("c", target, **options), data)


def converted(data: pd.DataFrame, target: str, **options) -> pd.Series:
    return convert(data, target, **options).result.data["c"]


def refused(data: pd.DataFrame, target: str, message: str, **options) -> str:
    with pytest.raises(CleaningOperationError, match=message) as caught:
        convert(data, target, **options)
    return str(caught.value)


# --- Configuration -------------------------------------------------------------------


def test_protocol_frozen_and_described() -> None:
    operation = ConvertType(("a", "b"), "datetime", "DD/MM/YYYY", "Europe/Paris")
    assert isinstance(operation, CleaningOperation)
    with pytest.raises(dataclasses.FrozenInstanceError):
        operation.target = TargetType.TEXT
    assert operation.date_format == "%d/%m/%Y"  # labels and codes are both accepted
    assert operation.describe() == (
        'Convert "a", "b" to Date/time (format DD/MM/YYYY) in the time zone Europe/Paris'
    )
    assert ConvertType("a", "integer").describe() == 'Convert "a" to Integer'


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"columns": "a", "target": "float"}, "not a conversion target"),
        ({"columns": (), "target": "text"}, "at least one column"),
        ({"columns": "a", "target": "integer", "date_format": "%Y-%m-%d"}, "only to"),
        ({"columns": "a", "target": "text", "timezone": "UTC"}, "only to"),
        ({"columns": "a", "target": "datetime", "date_format": "YY-MM-DD"}, "not a supported date"),
        ({"columns": "a", "target": "datetime", "timezone": "Mars/Base"}, "not a known time zone"),
        ({"columns": "a", "target": "datetime", "timezone": "../etc"}, "not a known time zone"),
    ],
)
def test_invalid_settings_are_refused_on_creation(kwargs, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        ConvertType(**kwargs)


# --- Integer -------------------------------------------------------------------------


def test_text_to_integer() -> None:
    result = convert(text("1", " 2 ", None, "+3", "1.0", "1e3", "-0"), "integer").result
    assert result.data["c"].dtype == "Int64"
    assert result.data["c"].tolist() == [1, 2, pd.NA, 3, 1, 1000, 0]
    assert result.summary.cells_changed == 6  # every present value; missing stays missing
    assert dict(result.resolved_params["converted"]) == {"c": 6}
    assert result.resolved_params["dtypes"]["c"] == ("str", "Int64")


def test_integer_conversion_refuses_anything_inexact() -> None:
    message = refused(
        text("1", "1.5", "abc", "007", "9223372036854775808", "1,000", "$5", ""),
        "integer",
        "cannot be converted to Integer",
    )
    for part in (
        "1 value is not a whole number",
        "4 values are not a number",  # "abc", "1,000", "$5", and the empty text
        "1 value has a leading zero",
        "1 value is outside the integer range",
        '"1.5" (row 2), "abc" (row 3), "007" (row 4)',
        "Nothing was changed",
    ):
        assert part in message


def test_integer_boundaries() -> None:
    edges = text(str(2**63 - 1), str(-(2**63)), "12345678901234567890"[:19])
    assert converted(edges, "integer").tolist()[:2] == [2**63 - 1, -(2**63)]
    refused(text(str(2**63)), "integer", "outside the integer range")
    decimals = stored({"c": [1.0, NAN, 2.0**62]})
    assert converted(decimals, "integer").tolist() == [1, pd.NA, 2**62]
    refused(stored({"c": [2.0**64]}), "integer", "outside the integer range")
    refused(stored({"c": [np.inf]}), "integer", "not a finite number")
    refused(stored({"c": [True, False]}), "integer", "True or False, not a number")


def test_fractional_decimals_are_never_truncated() -> None:
    refused(stored({"c": [1.0, 2.5]}), "integer", r"1 value is not a whole number.*2\.5 \(row 2\)")
    refused(objects(np.float32(0.5)), "integer", "not a whole number")


def test_numbers_in_object_columns() -> None:
    data = objects(1, 2.0, "3", np.int64(4), Decimal("5"), Fraction(6, 1), None)
    assert converted(data, "integer").tolist() == [1, 2, 3, 4, 5, 6, pd.NA]
    refused(objects(1, True), "integer", "True or False, not a number")
    refused(objects(1, date(2026, 1, 1)), "integer", "not a number")


# --- Decimal -------------------------------------------------------------------------


def test_text_to_decimal() -> None:
    result = converted(text("1.5", "-0.25", None, "1e-3", "123456789012345"), "decimal")
    assert result.dtype == np.float64
    assert result.tolist()[:2] == [1.5, -0.25] and np.isnan(result.iloc[2])
    assert result.iloc[3] == 0.001 and result.iloc[4] == 123456789012345.0


def test_decimal_conversion_refuses_lost_precision() -> None:
    refused(text("0.1234567890123456789"), "decimal", "more significant digits")
    refused(text("1e400"), "decimal", "too large")
    refused(text("007.5"), "decimal", "leading zero")
    integers = stored({"c": pd.array([1, None, 2**53], dtype="Int64")})
    assert converted(integers, "decimal").tolist()[2] == 2.0**53
    refused(stored({"c": pd.array([2**53 + 1], dtype="Int64")}), "decimal", "too large to store")
    refused(objects(Fraction(1, 3)), "decimal", "fraction")
    assert converted(objects(Fraction(1, 4)), "decimal").tolist() == [0.25]


# --- Boolean -------------------------------------------------------------------------


def test_boolean_conversion_rules() -> None:
    data = text("true", "FALSE", " True ", None, "false")
    assert converted(data, "boolean").tolist() == [True, False, True, pd.NA, False]
    numbers = stored({"c": [1.0, 0.0, NAN]})
    assert converted(numbers, "boolean").tolist() == [True, False, pd.NA]
    imported = objects(True, NAN, False)  # how CSV imports Booleans with gaps
    result = convert(imported, "boolean").result
    assert result.data["c"].dtype == "boolean" and result.summary.cells_changed == 2
    message = refused(text("yes", "1", "tRuE"), "boolean", "3 values are not True or False")
    assert '"yes" (row 1)' in message
    assert "1 value is not 0 or 1" in refused(stored({"c": [2.0, 1.0]}), "boolean", "not 0 or 1")


# --- Date and time -------------------------------------------------------------------


def test_text_to_datetime_with_a_detected_format() -> None:
    result = convert(text("2026-01-31", None, "2026-02-01"), "datetime").result
    series = result.data["c"]
    assert series.dtype == "datetime64[us]" and pd.isna(series.iloc[1])
    assert series.iloc[0] == pd.Timestamp("2026-01-31")
    assert result.resolved_params["date_formats"]["c"] == "YYYY-MM-DD"
    times = converted(text("2026-01-31 10:15:30"), "datetime")
    assert times.iloc[0] == pd.Timestamp("2026-01-31 10:15:30")


def test_ambiguous_day_and_month_order_needs_a_format() -> None:
    ambiguous = text("03/04/2026", "05/06/2026")
    refused(ambiguous, "datetime", "can be read day first")
    assert converted(ambiguous, "datetime", date_format="DD/MM/YYYY").iloc[0] == pd.Timestamp(
        "2026-04-03"
    )
    assert converted(ambiguous, "datetime", date_format="MM/DD/YYYY").iloc[0] == pd.Timestamp(
        "2026-03-04"
    )
    day_first = text("13/04/2026", "03/04/2026")  # 13 can only be a day; 03/04 is either
    refused(day_first, "datetime", "day/month order must be chosen")  # never inferred
    assert converted(day_first, "datetime", day_order="day_first").iloc[1] == pd.Timestamp(
        "2026-04-03"
    )
    only_day = text("13/04/2026", "21/04/2026", "05/05/2026")  # no ambiguous value
    assert converted(only_day, "datetime").tolist() == [
        pd.Timestamp("2026-04-13"),
        pd.Timestamp("2026-04-21"),
        pd.Timestamp("2026-05-05"),  # the same date in either order
    ]


def test_invalid_dates_are_refused_with_their_reasons() -> None:
    message = refused(
        text("2026-01-31", "2026-02-30", "31/01/2026", "soon", "2026-1-5"),
        "datetime",
        "1 value is not a real calendar date; 2 values are not a date in a supported format",
    )
    assert '"2026-02-30" (row 2)' in message and '"soon" (row 4)' in message
    assert "31/01/2026" not in message  # a valid (day-first only) date in another format
    message = refused(
        text("2026-01-31", "31/01/2026"),
        "datetime",
        "not a date in the chosen format",
        date_format="YYYY-MM-DD",
    )  # a specific format stays strict
    assert '"31/01/2026" (row 2)' in message
    refused(text("x", "y"), "datetime", "no dates in a supported format")
    refused(text("26-01-31"), "datetime", "no dates")  # two-digit years are not supported
    refused(text("2026-01-31T10:00:00+02:00"), "datetime", "no dates")  # offsets: not parsed
    refused(stored({"c": [1.0, 2.0]}), "datetime", "are not a date")  # no epoch guessing
    refused(objects(time(10)), "datetime", "is not a date")


def test_native_dates_in_object_columns() -> None:
    data = objects(date(2026, 1, 2), datetime(2026, 1, 3, 4, 5), "2026-01-04", None)
    result = converted(data, "datetime")
    assert result.tolist()[:3] == [
        pd.Timestamp("2026-01-02"),
        pd.Timestamp("2026-01-03 04:05"),
        pd.Timestamp("2026-01-04"),
    ]
    zoned = objects(datetime(2026, 1, 1, tzinfo=UTC), "2026-01-02")  # stays an object column
    refused(zoned, "datetime", "with a time zone")


def test_time_zones_are_applied_explicitly() -> None:
    zoned = converted(text("2026-07-01 12:00:00"), "datetime", timezone="Europe/Paris")
    assert str(zoned.dt.tz) == "Europe/Paris"
    assert zoned.iloc[0] == pd.Timestamp("2026-07-01 10:00", tz="UTC")  # local noon, CEST
    naive = stored({"c": pd.to_datetime(["2026-01-01 08:00", None])})
    localized = converted(naive, "datetime", timezone="UTC")
    assert localized.iloc[0] == pd.Timestamp("2026-01-01 08:00", tz="UTC")
    assert localized.dtype.unit == naive["c"].dtype.str[-3:-1]  # the unit is kept
    refused(
        text("2026-03-29 02:30:00"),
        "datetime",
        "does not exist or is ambiguous",
        timezone="Europe/Paris",
    )
    refused(
        text("2026-10-25 02:30:00"),
        "datetime",
        "does not exist or is ambiguous",
        timezone="Europe/Paris",
    )
    aware = stored({"c": pd.to_datetime(["2026-01-01"]).tz_localize("UTC")})
    refused(aware, "datetime", "already has the time zone", timezone="Europe/Paris")
    assert not convert(aware, "datetime").changes_data  # already a date-time
    assert not convert(aware, "datetime", timezone="UTC").changes_data  # already in that zone


def test_nanosecond_values_keep_their_precision() -> None:
    fine = pd.Series([pd.Timestamp("2026-01-01 00:00:00.000000001")]).astype("datetime64[ns]")
    result = converted(stored({"c": fine}), "datetime", timezone="UTC")
    assert result.iloc[0].nanosecond == 1


# --- Text ----------------------------------------------------------------------------


def test_everything_converts_to_text() -> None:
    data = objects(True, 7, 2.5, 3.0, 1e20, Decimal("1.10"), date(2026, 1, 2), None, "x")
    result = convert(data, "text").result
    assert result.data["c"].dtype == TEXT_DTYPE
    assert result.data["c"].tolist()[:7] == [
        "True",
        "7",
        "2.5",
        "3",
        "1e+20",
        "1.10",
        "2026-01-02",
    ]
    assert pd.isna(result.data["c"].iloc[7]) and result.data["c"].iloc[8] == "x"
    assert result.summary.cells_changed == 8


def test_text_round_trips_numbers_exactly() -> None:
    numbers = [0.1, 1 / 3, -2.5e-12, 123456.789]
    texts = converted(stored({"c": numbers}), "text").tolist()
    assert [float(value) for value in texts] == numbers


def test_date_times_become_iso_text() -> None:
    dates = stored({"c": pd.to_datetime(["2026-01-02", None])})
    assert converted(dates, "text").tolist()[0] == "2026-01-02"  # no time of day
    times = stored(
        {"c": pd.Series([pd.Timestamp("2026-01-02 03:04:05"), pd.Timestamp("2026-01-03")])}
    )
    assert converted(times, "text").tolist() == ["2026-01-02 03:04:05", "2026-01-03 00:00:00"]
    zoned = stored({"c": pd.to_datetime(["2026-01-02"]).tz_localize("Europe/Paris")})
    assert converted(zoned, "text").tolist() == ["2026-01-02 00:00:00+01:00"]
    durations = stored({"c": pd.to_timedelta(["1h"])})
    assert converted(durations, "text").tolist() == ["0 days 01:00:00"]


def test_other_text_types_become_the_import_text_type() -> None:
    for dtype in ("string", "large_string[pyarrow]"):
        data = stored({"c": pd.array(["a", None], dtype=dtype)})
        result = convert(data, "text")
        assert result.changes_data and result.result.data["c"].dtype == TEXT_DTYPE
    refused(objects(b"x"), "text", "bytes value")


def test_categorical_columns_convert_their_values() -> None:
    data = stored({"c": pd.Categorical(["1", "2", None])})
    assert converted(data, "integer").tolist() == [1, 2, pd.NA]
    assert converted(data, "text").tolist()[:2] == ["1", "2"]


# --- No-ops, missing values, and structure -------------------------------------------


@pytest.mark.parametrize(
    ("column", "target"),
    [
        (np.array([1, 2]), "integer"),
        (pd.array([1, None], dtype="Int8"), "integer"),
        (np.array([1.5], dtype=np.float32), "decimal"),
        (pd.array([True, None], dtype="boolean"), "boolean"),
        (np.array([True]), "boolean"),
        (pd.to_datetime(["2026-01-01"]), "datetime"),
        (pd.array(["a"], dtype="str"), "text"),
    ],
)
def test_columns_already_of_the_target_kind_are_unchanged(column, target) -> None:
    outcome = convert(stored({"c": column}), target)
    assert not outcome.changes_data
    assert outcome.result.resolved_params["unchanged"] == ("c",)


def test_missing_markers_and_empty_columns() -> None:
    data = objects(None, NAN, pd.NA, "1")
    assert converted(data, "integer").tolist() == [pd.NA, pd.NA, pd.NA, 1]
    empty = text()
    for target in ("integer", "decimal", "boolean", "datetime"):
        result = convert(empty, target)
        assert result.result.summary.cells_changed == 0
    all_missing = stored({"c": [NAN, NAN]})
    assert converted(all_missing, "integer").isna().all()


def test_labels_order_and_other_columns_are_preserved() -> None:
    data = make_snapshot(
        pd.DataFrame(
            {
                "c": pd.array(["2", "1"], dtype="str"),
                0: [9.0, 8.0],
                "d": pd.array(["x", "y"], dtype="str"),
            },
            index=["b", "a"],
        )
    )
    after = convert(data, "integer").result.data
    assert list(after.index) == ["b", "a"] and list(after.columns) == ["c", 0, "d"]
    assert after["c"].tolist() == [2, 1]
    assert np.shares_memory(after[0].to_numpy(), data[0].to_numpy())


def test_several_columns_are_all_or_nothing() -> None:
    data = stored({"a": pd.array(["1", "2"], dtype="str"), "b": pd.array(["3", "x"], dtype="str")})
    with pytest.raises(CleaningOperationError, match='Column "b"'):
        run_operation(ConvertType(("a", "b"), "integer"), data)
    assert data["a"].dtype == "str"  # nothing changed, not even column "a"


def test_duplicate_column_labels_are_refused() -> None:
    twins = make_snapshot(pd.DataFrame([["1", "2"]], columns=["c", "c"]))
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        run_operation(ConvertType("c", "integer"), twins)


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = stored(
        {
            "n": pd.array(["1", "2", None], dtype="str"),
            "d": pd.array(["2026-01-01", None, "2026-01-02"], dtype="str"),
            "b": pd.array([True, NAN, False], dtype=object),
            "f": [1.5, NAN, 2.0],
        }
    )
    for operation in (
        ConvertType("n", "integer"),
        ConvertType("n", "decimal"),
        ConvertType("d", "datetime", timezone="UTC"),
        ConvertType("b", "boolean"),
        ConvertType(("f", "b", "d"), "text"),
    ):
        first, second = (run_operation(operation, data).result.data for _ in range(2))
        assert fingerprint(first) == fingerprint(second)
        preview = build_preview(operation, data, dataset_id="d", base_version=1, base_step_id="s")
        recompute_for_apply(preview, data)


def test_durations_and_unsupported_values() -> None:
    assert converted(objects(timedelta(minutes=1)), "text").tolist() == ["0 days 00:01:00"]
    assert converted(objects(2.0**60), "text").tolist() == ["1.152921504606847e+18"]
    assert converted(objects(123.0), "text").tolist() == ["123"]


# --- No user values kept by the process (Milestone 6.6) ------------------------------


def test_dates_are_parsed_once_per_conversion_and_never_kept(monkeypatch) -> None:
    from core.cleaning import conversion

    assert not hasattr(conversion._parse_date, "cache_info")  # no process-wide cache
    calls: list[str] = []
    real = conversion._parse_date

    def counting(text, code):
        calls.append(text)
        return real(text, code)

    monkeypatch.setattr(conversion, "_parse_date", counting)
    column = pd.Series(["2024-01-05", "2024-01-05", "2024-01-06"] * 100, dtype=object)
    frame = pd.DataFrame({"day": column})
    ConvertType(("day",), "datetime", date_format="%Y-%m-%d").apply(frame)
    assert sorted(set(calls)) == ["2024-01-05", "2024-01-06"] and len(calls) == 2
    calls.clear()
    ConvertType(("day",), "datetime", date_format="%Y-%m-%d").apply(frame)
    assert len(calls) == 2  # a new conversion starts with an empty cache
