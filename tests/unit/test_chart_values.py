"""Charts of existing values (v1.0.0): a column drawn as it is, never aggregated."""

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.analysis.aggregations import aggregation_columns
from core.analysis.charts import chart_data, chart_problems
from core.common.aggregation_types import AggFunction, Measure
from core.common.chart_types import ChartConfig, ChartType, PlotMode, XAxis, measure_name
from core.common.exceptions import AnalysisConfigError

GROUPED = pd.DataFrame(  # a Group By result: one row per region
    {
        "region": ["North", "South", "East", None],
        "Sum of unit_price": [Decimal("10.10"), Decimal("2.50"), Decimal("7"), None],
        "orders": pd.array([3, 12, 7, 1], dtype="Int64"),
    }
)


def values(chart_type=ChartType.BAR, **settings) -> ChartConfig:
    return ChartConfig(chart_type, plot=PlotMode.VALUES, **settings)


# --- Bar -------------------------------------------------------------------------------


def test_existing_values_are_drawn_exactly_as_stored() -> None:
    config = values(category="region", y="Sum of unit_price", sort="category")
    outcome = chart_data(GROUPED, config)
    by_category = dict(
        zip(outcome.data["Category"], outcome.data["Sum of unit_price"], strict=True)
    )
    assert by_category["North"] == Decimal("10.10")  # the same Decimal, not a float
    assert by_category["(missing)"] is None  # a missing value stays missing
    assert len(outcome.data) == len(GROUPED)  # one bar per row, nothing combined
    assert outcome.details["plot"] == "values"
    assert config.display_title == "Sum of unit_price by region"  # never "Sum of Sum of"


def test_existing_values_keep_whole_number_types() -> None:
    outcome = chart_data(GROUPED, values(category="region", y="orders"))
    assert str(outcome.data["orders"].dtype) == "Int64"
    assert outcome.data["orders"].tolist() == [12, 7, 3, 1]  # largest first


@pytest.mark.parametrize(
    ("frame", "settings", "message"),
    [
        (
            pd.DataFrame({"r": ["N", "N", "S"], "v": [1, 2, 3]}),
            {"category": "r"},
            "the category “N” appears 2 times (1 category appears more than once)",
        ),
        (
            pd.DataFrame({"r": [None, None], "v": [1, 2]}),
            {"category": "r"},
            "the category “(missing)” appears 2 times",
        ),
        (
            pd.DataFrame({"r": ["N", "N", "S"], "s": ["a", "a", "b"], "v": [1, 2, 3]}),
            {"category": "r", "series": "s"},
            "the category “N” with the series “a” appears 2 times",
        ),
    ],
    ids=["category", "missing category", "category and series"],
)
def test_a_repeated_key_is_refused_never_combined(frame, settings, message) -> None:
    with pytest.raises(AnalysisConfigError, match="Calculate a measure") as refused:
        chart_data(frame, values(y="v", **settings))
    assert message in str(refused.value)


def test_series_are_validated_by_their_whole_key_and_never_combined() -> None:
    rows = [(c, f"s{s}", c * 10 + s) for c in range(3) for s in range(10)]
    frame = pd.DataFrame(rows, columns=["c", "s", "v"])
    outcome = chart_data(frame, values(category="c", series="s", y="v"))
    assert outcome.details["series"] == 8 and outcome.details["series_left_out"] == 2
    assert outcome.details["series_in_other"] == 0 and "Other" not in set(outcome.data["Series"])
    assert len(outcome.data) == 3 * 8  # the left-out series' rows are not drawn, not added
    kept = outcome.data.set_index(["Category", "Series"])["v"]
    assert kept[("1", "s3")] == 13  # each value as stored


def test_categories_outside_the_window_are_left_out_never_put_in_other() -> None:
    frame = pd.DataFrame({"c": [f"c{n:02d}" for n in range(30)], "v": range(30)})
    config = values(category="c", y="v", window=5, include_other=True)
    outcome = chart_data(frame, config)
    assert len(outcome.data) == 5 and set(outcome.data["Category kind"]) == {"value"}
    assert outcome.details["left_out_categories"] == 25 and outcome.details["other_categories"] == 0
    assert outcome.data["v"].tolist() == [29, 28, 27, 26, 25]


# --- Donut -----------------------------------------------------------------------------


def test_a_donut_of_existing_values_has_exact_shares() -> None:
    frame = pd.DataFrame({"c": ["a", "b", "c"], "v": [Decimal("1"), Decimal("1"), Decimal("2")]})
    outcome = chart_data(frame, values(ChartType.DONUT, category="c", y="v"))
    assert outcome.data["Share (%)"].tolist() == [50.0, 25.0, 25.0]
    assert outcome.data["v"].tolist() == [Decimal("2"), Decimal("1"), Decimal("1")]


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (pd.DataFrame({"c": list("abcdefghi"), "v": range(1, 10)}), "at most 8 slices"),
        (pd.DataFrame({"c": ["a", "b"], "v": [1, -1]}), "cannot be negative"),
        (pd.DataFrame({"c": ["a", "a"], "v": [1, 2]}), "appears 2 times"),
    ],
    ids=["too many slices", "negative", "repeated"],
)
def test_a_donut_never_leaves_out_or_combines_values(frame, message) -> None:
    with pytest.raises(AnalysisConfigError, match=message):
        chart_data(frame, values(ChartType.DONUT, category="c", y="v"))


# --- Line ------------------------------------------------------------------------------


def test_a_date_line_draws_the_dates_themselves_never_periods() -> None:
    frame = pd.DataFrame(
        {
            "day": pd.to_datetime(["2024-01-03", "2024-01-01", None, "2024-02-10"]),
            "v": [3.5, 1.0, 9.0, None],
        }
    )
    outcome = chart_data(frame, values(ChartType.LINE, x="day", y="v", x_axis=XAxis.DATE))
    assert outcome.data["X label"].tolist() == ["2024-01-01", "2024-01-03", "2024-02-10"]
    assert "Status" not in outcome.data.columns  # no periods
    values_ = outcome.data["v"].tolist()
    assert values_[:2] == [1.0, 3.5] and np.isnan(values_[2])  # missing stays missing (a gap)
    assert outcome.details["excluded_rows"] == 1  # the row without a date, reported


def test_a_number_line_refuses_repeated_x_and_keeps_series_apart() -> None:
    with pytest.raises(AnalysisConfigError, match="x “1” appears 2 times"):
        chart_data(
            pd.DataFrame({"x": [1, 1], "v": [1, 2]}),
            values(ChartType.LINE, x="x", y="v", x_axis=XAxis.NUMBER),
        )
    frame = pd.DataFrame({"x": [2, 1, 1, 2], "s": ["a", "a", "b", "b"], "v": [20, 10, 30, 40]})
    outcome = chart_data(frame, values(ChartType.LINE, x="x", y="v", series="s", x_axis="number"))
    assert outcome.data[["X", "Series", "v"]].values.tolist() == [
        [1, "a", 10],
        [2, "a", 20],
        [1, "b", 30],
        [2, "b", 40],
    ]


# --- Settings, titles, and compatibility ------------------------------------------------


def test_values_need_a_number_column_and_a_free_name() -> None:
    columns = aggregation_columns(pd.DataFrame({"r": ["a"], "t": ["x"], "Category": [1]}))
    assert 'Y axis (values): "t" holds Text values' in " ".join(
        chart_problems(values(category="r", y="t"), columns)
    )
    assert "Choose the y axis (values)." in chart_problems(values(category="r"), columns)
    assert any(
        "uses that name" in p for p in chart_problems(values(category="r", y="Category"), columns)
    )


def test_saved_settings_without_a_plot_mode_are_measure_charts() -> None:
    bar = ChartConfig(
        ChartType.BAR, category="r", measure=Measure(AggFunction.SUM, "v", "Sum of v")
    )
    legacy = {k: v for k, v in bar.to_config().items() if k != "plot"}  # before v1.0.0
    restored = ChartConfig.from_config(legacy)
    assert restored.plot is PlotMode.MEASURE and restored == bar
    assert restored.value_name == "Sum of v" and restored.display_title == "Sum of v by r"
    again = ChartConfig.from_config(values(category="r", y="v").to_config())
    assert again.plots_values and again.value_name == "v"


def test_measure_names_say_what_is_calculated() -> None:
    assert measure_name(AggFunction.SUM, "unit_price") == "Sum of unit_price"
    assert measure_name(AggFunction.SUM, "Sum of unit_price") == "Sum of “Sum of unit_price”"
    assert measure_name(AggFunction.MEAN, "Row count") == "Average of “Row count”"
    assert measure_name(AggFunction.ROW_COUNT, None) == "Row count"
