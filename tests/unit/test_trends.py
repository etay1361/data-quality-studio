"""Trend Analysis: contracts and the trend engine (pure)."""

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.analysis.aggregations import aggregation_columns
from core.analysis.trends import trend, trend_problems
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import InputChoice
from core.common.exceptions import AnalysisConfigError
from core.common.trend_types import MAX_PERIODS, Period, TrendConfig

F = AggFunction
ROWS = Measure(F.ROW_COUNT, None, "Rows")
TOTAL = Measure(F.SUM, "amount", "Total")


def config(column="at", period=Period.MONTH, measures=(ROWS,), **options) -> TrendConfig:
    return TrendConfig(column, period, measures, **options)


def values(series: pd.Series) -> list:
    return [None if pd.isna(v) else v for v in series]


def dated(dates, **columns) -> pd.DataFrame:
    return pd.DataFrame({"at": pd.to_datetime(dates, format="ISO8601"), **columns})


# --- Contracts -----------------------------------------------------------------------


def test_settings_round_trip_and_describe() -> None:
    settings = config(measures=(ROWS, TOTAL), changes=True, window=3)
    settings = TrendConfig(*list(settings.__dict__.values())[:5], InputChoice.APPLIED_FILTERS)
    assert TrendConfig.from_config(settings.to_config()) == settings
    assert settings.describe() == (
        "Monthly by at: Row count as “Rows”; Sum of amount as “Total” · period-over-period "
        "change · 3-period moving average · reads the applied filters"
    )
    assert settings.derived_names()[:3] == (
        "Rows change",
        "Rows % change",
        "Rows moving average (3)",
    )
    with pytest.raises(ValueError):
        config(window=1)


# --- Periods -------------------------------------------------------------------------


def test_iso_weeks_cross_the_year_and_keep_order_before_1970() -> None:
    data = dated(["2024-12-30", "2025-01-05", "1969-12-29", "1970-01-04"])
    early = trend(data.iloc[2:], config(period=Period.WEEK)).data
    assert values(early["Period"]) == ["1970-W01"]  # Monday 29 December 1969 to 4 January
    late = trend(data.iloc[:2], config(period=Period.WEEK)).data
    assert values(late["Period"]) == ["2025-W01"]
    assert late["Period start"][0] == pd.Timestamp("2024-12-30")
    assert values(late["Rows"]) == [2]


@pytest.mark.parametrize(
    ("period", "labels"),
    [
        (Period.DAY, ["2024-02-28", "2024-02-29", "2024-03-01"]),
        (Period.MONTH, ["2024-02", "2024-03"]),
        (Period.QUARTER, ["2024-Q1"]),
        (Period.YEAR, ["2024"]),
    ],
)
def test_calendar_labels(period: Period, labels: list[str]) -> None:
    data = dated(["2024-02-28", "2024-03-01"])
    assert values(trend(data, config(period=period)).data["Period"]) == labels


def test_missing_periods_are_listed_with_counts_zero_and_other_measures_missing() -> None:
    data = dated(["2024-01-10", "2024-03-05"], amount=[10, 30])
    outcome = trend(data, config(measures=(ROWS, TOTAL)))
    result = outcome.data
    assert values(result["Period"]) == ["2024-01", "2024-02", "2024-03"]
    assert values(result["Status"]) == ["Partial", "No data", "Partial"]
    assert values(result["Rows"]) == [1, 0, 1]
    assert values(result["Total"]) == [10, None, 30]  # a sum of nothing is not 0
    assert outcome.empty_periods == 1 and outcome.partial_periods == ("2024-01", "2024-03")


def test_partial_periods_follow_the_data_coverage() -> None:
    whole = trend(dated(["2024-01-01", "2024-02-29"]), config()).data
    assert values(whole["Status"]) == ["Complete", "Complete"]
    days = trend(dated(["2024-01-01 13:00", "2024-01-03"]), config(period=Period.DAY)).data
    assert set(values(days["Status"])) == {"Complete", "No data"}  # days are never partial


def test_rows_without_a_date_are_in_no_period() -> None:
    data = dated(["2024-01-10", None, "2024-01-12"], amount=[1, 100, 2])
    outcome = trend(data, config(measures=(TOTAL,)))
    assert outcome.undated_rows == 1 and values(outcome.data["Total"]) == [3]


def test_periods_follow_the_columns_time_zone_and_keep_it() -> None:
    moments = pd.Series(pd.to_datetime(["2024-01-31 23:30"]).tz_localize("UTC"))
    data = pd.DataFrame({"at": moments.dt.tz_convert("Europe/Paris")})
    result = trend(data, config()).data
    assert values(result["Period"]) == ["2024-02"]  # 00:30 on 1 February in Paris
    assert result["Period start"][0] == pd.Timestamp("2024-02-01", tz="Europe/Paris")


def test_a_period_whose_midnight_does_not_exist_starts_at_its_first_moment() -> None:
    # Daylight saving began at midnight on 8 September 2024 in Santiago (00:00 → 01:00).
    moment = pd.Timestamp("2024-09-08 12:00", tz="America/Santiago")
    data = pd.DataFrame({"at": pd.Series([moment])})
    start = trend(data, config(period=Period.DAY)).data["Period start"][0]
    assert start == pd.Timestamp("2024-09-08 01:00", tz="America/Santiago")


def test_unusable_date_columns_are_refused() -> None:
    mixed = pd.Series(
        [pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-01-01", tz="Asia/Tokyo")],
        dtype=object,
    )
    with pytest.raises(AnalysisConfigError, match="mixes dates"):
        trend(pd.DataFrame({"at": mixed}), config())
    with pytest.raises(AnalysisConfigError, match="holds Text values, not dates"):
        trend(pd.DataFrame({"at": ["2024-01-01"]}), config())
    with pytest.raises(AnalysisConfigError, match=f"more than {MAX_PERIODS:,}"):
        trend(dated(["1700-01-01", "2200-01-01"]), config(period=Period.DAY))


# --- Changes and moving averages -----------------------------------------------------


def test_changes_divide_by_the_absolute_previous_value() -> None:
    data = dated(
        ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01", "2024-05-01"],
        amount=pd.array([-10, 5, 0, 7, None], dtype="Int64"),
    )
    outcome = trend(data, config(measures=(TOTAL,), changes=True))
    result = outcome.data
    assert values(result["Total change"]) == [None, 15, -5, 7, None]
    assert values(result["Total % change"]) == [None, 150.0, -100.0, None, None]
    assert outcome.zero_denominators == 1  # March to April: the base was 0


def test_whole_number_changes_are_exact_and_decimals_stay_exact() -> None:
    big = dated(["2024-01-01", "2024-02-01"], amount=[2**62, 2**62 + 2**61])
    assert values(trend(big, config(measures=(TOTAL,), changes=True)).data["Total change"]) == [
        None,
        2**61,
    ]
    exact = dated(
        ["2024-01-01", "2024-02-01"],
        amount=pd.Series([Decimal("0.1"), Decimal("0.3")], dtype=object),
    )
    result = trend(exact, config(measures=(TOTAL,), changes=True, window=2)).data
    assert result["Total change"][1] == Decimal("0.2")
    assert result["Total % change"][1] == Decimal("200")
    assert result["Total moving average (2)"][1] == Decimal("0.2")


def test_moving_averages_are_trailing_and_strict() -> None:
    data = dated(
        ["2024-01-01", "2024-02-01", "2024-03-01", "2024-05-01", "2024-06-01", "2024-07-01"],
        amount=[3, 6, 9, 12, 15, 18],
    )
    result = trend(data, config(measures=(ROWS, TOTAL), window=3)).data
    assert values(result["Total moving average (3)"]) == [None, None, 6.0, None, None, None, 15.0]
    assert values(result["Rows moving average (3)"])[3] == pytest.approx(2 / 3)  # April counts 0


def test_dates_measures_get_no_changes_or_averages() -> None:
    data = dated(["2024-01-01", "2024-02-01"])
    latest = Measure(F.MAX, "at", "Latest")
    result = trend(data, config(measures=(latest,), changes=True, window=2)).data
    assert list(result.columns) == ["Period", "Period start", "Status", "Latest"]


# --- Names, empty inputs, and the input ----------------------------------------------


def test_output_names_cannot_clash_with_fixed_or_derived_columns() -> None:
    infos = aggregation_columns(dated(["2024-01-01"], amount=[1]))
    status = config(measures=(Measure(F.ROW_COUNT, None, "status"),))
    assert "already used by “Status”" in trend_problems(status, infos)[0]
    clash = config(measures=(TOTAL, Measure(F.MAX, "amount", "Total change")), changes=True)
    assert any("“Total change”" in p for p in trend_problems(clash, infos))


def test_an_empty_input_gives_no_periods_with_typed_columns() -> None:
    data = dated([], amount=pd.array([], dtype="Int64"))
    outcome = trend(data, config(measures=(ROWS, TOTAL), changes=True, window=2))
    assert outcome.periods == 0 and len(outcome.data) == 0
    kinds = {info.name: info.kind.value for info in aggregation_columns(outcome.data)}
    assert kinds["Total"] == "Integer" and kinds["Period start"] == "Date/time"


def test_the_input_is_never_changed() -> None:
    data = dated(["2024-01-10", None, "2024-03-05"], amount=[1, 2, 3])
    before = fingerprint(data)
    trend(data, config(measures=(ROWS, TOTAL), changes=True, window=2))
    assert fingerprint(data) == before
    assert np.isnat(data["at"].to_numpy()[1])


def test_an_object_column_without_values_among_dated_rows_keeps_its_type() -> None:
    # Regression: the dated rows' exact-decimal and date values are all missing (the only
    # values are on an undated row), which made Sum and Maximum refused as "Empty".
    data = pd.DataFrame(
        {
            "at": pd.to_datetime(["2024-01-05", None, "2024-02-01"]),
            "amount": pd.Series([None, Decimal("2"), None], dtype=object),
            "when": pd.Series([None, pd.Timestamp("2024-01-01"), None], dtype=object),
        }
    )
    measures = (TOTAL, Measure(F.MAX, "when", "Latest"))
    result = trend(data, config(measures=measures, changes=True)).data
    assert values(result["Total"]) == [None, None] and values(result["Latest"]) == [None, None]
    # Regression: the change of a measure with no value is a decimal column, not whole numbers.
    assert result["Total change"].dtype == np.float64
