"""Numeric precision and overflow across the analysis engines (Milestone 5.8 review)."""

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.analysis.aggregations import group_by
from core.analysis.calculations import compute
from core.analysis.charts import chart_data
from core.analysis.trends import trend
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.calculation_types import Calculation, Operand, Operation
from core.common.chart_types import ChartConfig, ChartType
from core.common.trend_types import TrendConfig

F = AggFunction
HUGE = 10**400  # far beyond floating point (about 1.8e308)
DAYS = pd.to_datetime(["2024-01-01", "2024-02-01", "2024-03-01"])


@pytest.fixture
def huge() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "k": ["a", "a", "b"],
            "h": pd.Series([HUGE, 3 * HUGE, HUGE], dtype=object),
            "at": DAYS,
        }
    )


def by_k(function: AggFunction, column: str = "h") -> GroupConfig:
    return GroupConfig(("k",), (Measure(function, column, "x"),))


def test_decimal_sums_and_medians_are_exact() -> None:
    # Regression: sums used a 28-digit context, so 1e-30 + 1e30 - 1e30 gave 0.
    exact = pd.DataFrame(
        {
            "k": ["a"] * 4,
            "d": pd.Series(
                [Decimal("1e-30"), Decimal("1e30"), Decimal("-1e30"), Decimal("2e40")],
                dtype=object,
            ),
        }
    )
    assert group_by(exact.iloc[:3], by_k(F.SUM, "d")).data["x"][0] == Decimal("1e-30")
    median = group_by(exact, by_k(F.MEDIAN, "d")).data["x"][0]
    assert median == Decimal("500000000000000000000000000000.0000000000000000000000000000005")


def test_statistics_of_whole_numbers_beyond_floating_point(huge) -> None:
    # Regression: Average, Median, and Standard deviation raised OverflowError.
    assert group_by(huge, by_k(F.MEAN)).data["x"].tolist() == [Decimal(2 * HUGE), Decimal(HUGE)]
    assert group_by(huge, by_k(F.MEDIAN)).data["x"][0] == Decimal(2 * HUGE)
    deviation = group_by(huge, by_k(F.STD)).data["x"]
    assert isinstance(deviation[0], Decimal) and deviation[1] is None
    assert group_by(huge, by_k(F.SUM)).data["x"].tolist() == [4 * HUGE, HUGE]  # exact


def test_trends_of_huge_numbers_and_overflowing_floats(huge) -> None:
    # Regression: moving averages of huge whole numbers raised OverflowError, and float
    # overflow gave an infinite change.
    settings = TrendConfig("at", "month", (Measure(F.SUM, "h", "s"),), changes=True, window=2)
    result = trend(huge, settings).data
    assert result["s change"].tolist()[1:] == [2 * HUGE, -2 * HUGE]
    assert result["s % change"].tolist()[1:] == [200.0, pytest.approx(-66.6666666)]
    assert result["s moving average (2)"][1] == Decimal(2 * HUGE)
    floats = pd.DataFrame({"at": DAYS, "f": [1e308, 1e308, -1e308]})
    flat = trend(floats, TrendConfig("at", "month", (Measure(F.SUM, "f", "s"),), changes=True))
    assert pd.isna(flat.data["s change"][2])  # -2e308 overflows: missing, not -inf
    assert not np.isinf(flat.data["s change"].astype(float)).any()


def test_calculations_divide_huge_whole_numbers_exactly(huge) -> None:
    # Regression: dividing Python whole numbers beyond floating point raised OverflowError.
    huge["tenth"] = pd.Series([HUGE // 10] * 3, dtype=object)
    ratio = Calculation(Operation.DIVIDE, (Operand(column="h"), Operand(column="tenth")))
    assert compute(huge, ratio).values.tolist() == [10.0, 30.0, 10.0]
    third = compute(huge, Calculation(Operation.DIVIDE, (Operand(column="h"), Operand(value="3"))))
    assert third.values.isna().all() and third.counts["invalid"] == 3  # too large: missing


def test_charts_handle_numbers_beyond_floating_point(huge) -> None:
    # Regression: every chart type raised OverflowError on such numbers.
    bar = chart_data(
        huge, ChartConfig(ChartType.BAR, category="k", measure=Measure(F.SUM, "h", "s"))
    )
    assert bar.data["s"].tolist() == [4 * HUGE, HUGE]  # exact in the chart data
    donut = chart_data(
        huge, ChartConfig(ChartType.DONUT, category="k", measure=Measure(F.SUM, "h", "s"))
    )
    assert donut.data["Share (%)"].tolist() == [80.0, 20.0]
    for config in (
        ChartConfig(ChartType.HISTOGRAM, value="h"),
        ChartConfig(ChartType.BOX, value="h"),
        ChartConfig(ChartType.SCATTER, x="h", y="h"),
    ):
        outcome = chart_data(huge, config)
        assert outcome.details["excluded_rows"] == 3
        assert "too large" in outcome.details["excluded_reason"]


# --- Final correctness pass (Milestone 5.8) ------------------------------------------


def trend_of(values, **options) -> pd.DataFrame:
    data = pd.DataFrame({"at": DAYS[: len(values)], "v": values})
    settings = TrendConfig("at", "month", (Measure(F.SUM, "v", "s"),), **options)
    return trend(data, settings).data


def test_trend_changes_and_percentages_are_computed_independently() -> None:
    # Regression: 100 × the change overflowed, and an overflowing change hid the percentage.
    rising = trend_of([1e307, 2e307], changes=True)
    assert rising["s change"][1] == 1e307 and rising["s % change"][1] == 100.0
    falling = trend_of([1e308, -1e308], changes=True)
    assert pd.isna(falling["s change"][1])  # -2e308 is beyond floating point
    assert falling["s % change"][1] == -200.0


def test_donut_shares_are_finite_for_large_values_and_overflowing_totals() -> None:
    # Regression: value × 100 overflowed (shares of infinity), and an infinite total
    # gave missing shares.
    for values in ([1e307, 1e307], [1.5e308, 1.5e308], [1e308, 3e307]):
        data = pd.DataFrame({"c": ["a", "b"], "v": values})
        config = ChartConfig(ChartType.DONUT, category="c", measure=Measure(F.SUM, "v", "s"))
        shares = chart_data(data, config).data["Share (%)"]
        exact = [v / sum(values) * 100 if np.isfinite(sum(values)) else 50.0 for v in values]
        assert np.isfinite(shares).all() and shares.tolist() == pytest.approx(
            sorted(exact, reverse=True)
        )


def floats(values, function: AggFunction):
    data = pd.DataFrame({"k": ["a"] * len(values), "v": values})
    return group_by(data, GroupConfig(("k",), (Measure(function, "v", "x"),))).data["x"][0]


def test_float_statistics_never_overflow_on_the_way_to_a_finite_result() -> None:
    # Regression: sums, averages, medians, and deviations overflowed to infinity or NaN.
    assert floats([1e308, 1e308, -1e308], F.SUM) == 1e308
    assert floats([1e308, -1e308, 1e308], F.SUM) == 1e308  # any order
    assert floats([1e308, 1e308], F.MEAN) == 1e308
    assert floats([1.5e308, 1.7e308], F.MEDIAN) == 1.6e308
    assert floats([1e308, -1e308], F.STD) == pytest.approx(2**0.5 * 1e308)
    objects = pd.Series([1e308, 1e308, -1e308], dtype=object)  # fsum raised OverflowError
    assert floats(objects, F.SUM) == 1e308


def test_float_results_beyond_the_range_or_of_infinite_values_are_missing() -> None:
    assert pd.isna(floats([1e308, 1e308], F.SUM))  # 2e308 cannot be represented
    assert pd.isna(floats([1.0, np.inf], F.SUM))
    assert pd.isna(floats([1.0, np.inf], F.MEAN))
    assert floats([1.0, np.inf], F.MAX) == np.inf  # minimum and maximum: values as stored


def test_whole_numbers_above_2_53_are_averaged_exactly_then_rounded_once() -> None:
    # Floating point rounds each value first: 2^60+100 → 2^60 and 2^60+300 → 2^60+256,
    # so their float mean is 2^60; the exact mean 2^60+200 rounds to 2^60+256.
    values = np.array([2**60 + 100, 2**60 + 300], dtype=np.int64)
    assert int(floats(values, F.MEAN)) == 2**60 + 256
    assert int(floats(values, F.MEDIAN)) == 2**60 + 256
    assert floats(np.array([2**62 + 1, 2**62 + 3], dtype=np.int64), F.STD) == pytest.approx(
        2**0.5
    )  # was 0.0: both values rounded to 2^62
    average = trend_of(values, window=2)["s moving average (2)"][1]
    assert int(average) == 2**60 + 256


def test_undrawable_bar_and_line_values_are_counted_for_disclosure() -> None:
    from ui.visualizations import undrawn_values

    data = pd.DataFrame({"k": ["a", "b"], "h": pd.Series([HUGE, 5], dtype=object)})
    config = ChartConfig(ChartType.BAR, category="k", measure=Measure(F.SUM, "h", "s"))
    assert undrawn_values(config, chart_data(data, config).data) == 1
    plain = ChartConfig(ChartType.BAR, category="k", measure=Measure(F.ROW_COUNT, None, "n"))
    assert undrawn_values(plain, chart_data(data, plain).data) == 0
