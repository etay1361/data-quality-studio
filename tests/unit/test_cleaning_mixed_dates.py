"""Mixed date formats and explicit day/month order (BUG-005)."""

import time
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from core.cleaning.conversion import ConvertType, DayOrder, read_dates
from core.cleaning.pipeline import run_operation
from core.cleaning.snapshots import make_snapshot
from core.common.exceptions import CleaningConfigError, CleaningOperationError


def text(*values) -> pd.DataFrame:
    return make_snapshot(pd.DataFrame({"c": pd.array(list(values), dtype="str")}))


def convert(data: pd.DataFrame, **options) -> pd.Series:
    return run_operation(ConvertType("c", "datetime", **options), data).result.data["c"]


def refused(data: pd.DataFrame, message: str, **options) -> str:
    with pytest.raises(CleaningOperationError, match=message) as caught:
        convert(data, **options)
    return str(caught.value)


def reading(data: pd.DataFrame, **options):
    return read_dates(data["c"], "c", **options)


def stamps(*values) -> list:
    return [pd.NaT if value is None else pd.Timestamp(value) for value in values]


# --- Supported formats ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (("2025-01-31", "2024-02-29"), ("2025-01-31", "2024-02-29")),  # ISO, a leap day
        (("01/31/2025", "12/25/2025"), ("2025-01-31", "2025-12-25")),  # American
        (("31/01/2025", "25/12/2025"), ("2025-01-31", "2025-12-25")),  # European
        (("31.01.2025", "01.02.2025"), ("2025-01-31", "2025-02-01")),  # European, dots
        (("2025/01/31",), ("2025-01-31",)),
    ],
    ids=["iso", "american", "european", "dotted", "year first"],
)
def test_each_supported_format_converts_to_a_real_date_type(values, expected) -> None:
    series = convert(text(*values))
    assert series.dtype == "datetime64[us]"  # a genuine date-time, not reformatted text
    assert series.tolist() == stamps(*expected)


def test_the_sample_mix_converts_once_the_order_is_chosen() -> None:
    data = text("2025-01-01", "01/30/2025", "02/01/2025", None, "02/20/2025")
    message = refused(data, "day/month order must be chosen")
    assert '1 value can be read day first or month first (for example "02/01/2025", row 3)' in (
        message
    )
    assert "2 can only be read month first" in message
    series = convert(data, day_order="month_first")
    assert series.tolist() == stamps("2025-01-01", "2025-01-30", "2025-02-01", None, "2025-02-20")


def test_an_explicit_order_reads_ambiguous_dates_that_way_and_rejects_the_rest() -> None:
    data = text("03/04/2025", "05/06/2025")
    assert convert(data, day_order="day_first").tolist() == stamps("2025-04-03", "2025-06-05")
    assert convert(data, day_order="month_first").tolist() == stamps("2025-03-04", "2025-05-06")
    message = refused(
        text("03/04/2025", "01/30/2025"), "when read day first", day_order="day_first"
    )
    assert '"01/30/2025" (row 2)' in message


def test_unambiguous_slash_dates_need_no_order() -> None:
    assert convert(text("2025-01-01", "01/30/2025")).tolist() == stamps("2025-01-01", "2025-01-30")
    assert convert(text("04/04/2025")).tolist() == stamps("2025-04-04")  # same either way


def test_conflicting_orders_are_never_resolved_automatically() -> None:
    refused(text("13/01/2025", "01/30/2025"), "1 can only be read month first")


def test_invalid_calendar_dates_are_not_confused_with_other_text() -> None:
    message = refused(
        text("2025-02-29", "31/02/2025", "2025-13-01", "tomorrow"), "Nothing was changed"
    )
    assert "3 values are not a real calendar date" in message
    assert "1 value is not a date in a supported format" in message
    assert convert(text("2024-02-29", "29/02/2024")).tolist() == stamps("2024-02-29", "2024-02-29")


def test_time_components_are_kept_and_mixed_with_dates() -> None:
    series = convert(text("2025-01-31 10:15:30", "2025-02-01", "2025-02-02T08:00:00"))
    assert series.tolist() == stamps("2025-01-31 10:15:30", "2025-02-01", "2025-02-02 08:00")


def test_missing_values_stay_missing_and_are_counted() -> None:
    data = text(None, "2025-01-01", None)
    assert convert(data).isna().tolist() == [True, False, True]
    assert (reading(data).missing, reading(data).values) == (2, 1)


def test_existing_dates_and_time_zones() -> None:
    objects = make_snapshot(
        pd.DataFrame({"c": pd.array([date(2025, 1, 2), "01/30/2025", None], dtype=object)})
    )
    assert convert(objects).tolist() == stamps("2025-01-02", "2025-01-30", None)
    zoned = convert(text("2025-07-01 12:00:00", "07/02/2025"), day_order="month_first",
                    timezone="Europe/Paris")  # fmt: skip
    assert str(zoned.dtype.tz) == "Europe/Paris" and zoned.iloc[1].day == 2
    aware = make_snapshot(
        pd.DataFrame(
            {"c": pd.array([datetime(2025, 1, 1, tzinfo=None), "2025-01-02"], dtype=object)}
        )
    )
    assert convert(aware).tolist() == stamps("2025-01-01", "2025-01-02")


# --- Modes ----------------------------------------------------------------------------


def test_mixed_formats_accept_only_the_chosen_formats() -> None:
    data = text("2025-01-01", "30/01/2025", "02/01/2025")
    series = convert(data, date_formats=("YYYY-MM-DD", "DD/MM/YYYY"))
    assert series.tolist() == stamps("2025-01-01", "2025-01-30", "2025-01-02")  # day first
    message = refused(
        text("2025-01-01", "2025/01/02"), "cannot be converted", date_formats=("YYYY-MM-DD",)
    )
    assert "1 value is not in one of the chosen formats" in message


def test_a_specific_format_stays_strict() -> None:
    message = refused(
        text("2025-01-01", "01/30/2025"), "cannot be converted", date_format="YYYY-MM-DD"
    )
    assert "1 value is not a date in the chosen format" in message


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"date_formats": ("DD/MM/YYYY", "MM/DD/YYYY")}, "not both"),
        ({"date_formats": ("YYYY-MM-DD",), "date_format": "YYYY-MM-DD"}, "not both"),
        ({"day_order": "sideways"}, "not a day/month order"),
        ({"day_order": "day_first", "date_format": "YYYY-MM-DD"}, "already fixes it"),
        ({"date_formats": ("YY",)}, "not a supported date format"),
    ],
)
def test_settings_are_checked(options, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        ConvertType("c", "datetime", **options)


def test_descriptions_name_the_mode() -> None:
    assert ConvertType("c", "datetime", day_order=DayOrder.MONTH_FIRST).describe() == (
        'Convert "c" to Date/time (slash dates read month first)'
    )
    assert (
        "(formats YYYY-MM-DD, MM/DD/YYYY)"
        in ConvertType("c", "datetime", date_formats=("YYYY-MM-DD", "MM/DD/YYYY")).describe()
    )


# --- The reading shown before converting ---------------------------------------------


def test_every_value_is_counted_once() -> None:
    data = text("2025-01-01", "2025-01-02", "01/30/2025", "02/01/2025", "x", None)
    before = reading(data)
    assert before.needs_order and not before.ready
    assert dict(before.formats) == {"YYYY-MM-DD": 2}
    assert (before.awaiting_order, before.ambiguous, before.month_first_only) == (2, 1, 1)
    assert before.invalid == 1 and before.missing == 1
    assert before.convertible + before.awaiting_order + before.invalid == before.values == 5
    after = reading(data, day_order="month_first")
    assert dict(after.formats) == {"YYYY-MM-DD": 2, "MM/DD/YYYY": 2}
    assert after.convertible + after.awaiting_order + after.invalid == after.values
    assert after.order == "month_first" and not after.ready  # "x" is still invalid
    assert after.invalid_examples == ((5, "x", "is not a date in a supported format"),)
    assert ("MM/DD/YYYY", "01/30/2025", "2025-01-30") in after.examples


def test_reading_never_changes_the_data() -> None:
    data = text("01/30/2025", "2025-01-01")
    copy = data.copy()
    reading(data, day_order="month_first")
    pd.testing.assert_frame_equal(data, copy)


def test_large_mixed_columns_convert_quickly() -> None:
    days = pd.date_range("2020-01-01", periods=1500, freq="D")
    iso = days.strftime("%Y-%m-%d").tolist()
    us = days.strftime("%m/%d/%Y").tolist()
    values = [(iso if n % 10 else us)[n % 1500] for n in range(100_000)]
    data = make_snapshot(pd.DataFrame({"c": pd.array(values, dtype="str")}))
    started = time.perf_counter()
    series = convert(data, day_order="month_first")
    assert time.perf_counter() - started < 10  # about 1 s on a laptop
    assert series.notna().all() and series.iloc[0] == pd.Timestamp("2020-01-01")
    assert np.all(series.iloc[10::10].to_numpy() == days[(np.arange(10, 100_000, 10)) % 1500])
