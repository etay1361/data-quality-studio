"""Visualizations: the chart data of the six chart types, and their figures (pure)."""

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.analysis.charts import chart_data
from core.cleaning.pipeline import fingerprint
from core.common.aggregation_types import AggFunction, Measure
from core.common.chart_types import (
    MAX_OUTLIER_POINTS,
    MAX_SCATTER_POINTS,
    Bins,
    ChartConfig,
    ChartSource,
    ChartType,
    SourceChoice,
    XAxis,
)
from core.common.exceptions import AnalysisConfigError
from core.common.trend_types import Period
from ui import visualizations
from ui.styles import CHART_PALETTE

F = AggFunction
TEXT = pd.StringDtype(na_value=np.nan)
ROWS = Measure(F.ROW_COUNT, None, "n")


def texts(values) -> pd.Series:
    return pd.Series(values, dtype=TEXT)


def bar(**options) -> ChartConfig:
    return ChartConfig(ChartType.BAR, **options)


def column(outcome, name: str) -> list:
    return [None if pd.isna(v) else v for v in outcome.data[name]]


@pytest.fixture
def many() -> pd.DataFrame:
    """30 categories of 10 rows each; values 0 to 6 repeating."""
    return pd.DataFrame(
        {"c": texts([f"k{i % 30:02d}" for i in range(300)]), "v": np.arange(300) % 7}
    )


# --- Contracts -----------------------------------------------------------------------


def test_settings_round_trip_with_every_field() -> None:
    config = ChartConfig(
        ChartType.LINE,
        ChartSource(SourceChoice.SAVED_TABLE, "abc"),
        title="Revenue",
        x="at",
        series="city",
        measure=Measure(F.SUM, "amount", "Revenue"),
        period=Period.WEEK,
    )
    assert ChartConfig.from_config(config.to_config()) == config
    assert bar(category="city").default_title() == "Rows by city"
    with pytest.raises(ValueError):
        ChartSource(SourceChoice.SAVED_TABLE)  # a saved table needs its ID


# --- Categories, Other, and windows --------------------------------------------------


def test_other_is_recomputed_from_its_rows_never_summed(many: pd.DataFrame) -> None:
    mean = Measure(F.MEAN, "v", "Average")
    outcome = chart_data(many, bar(category="c", measure=mean, window=5))
    kept = set(column(outcome, "Category")[:5])
    rest = many[~many["c"].isin(kept)]
    assert outcome.data["Average"].iloc[-1] == pytest.approx(rest["v"].mean())
    assert column(outcome, "Category kind")[-1] == "other"
    distinct = chart_data(
        many, bar(category="c", measure=Measure(F.DISTINCT_COUNT, "v", "d"), window=5)
    )
    assert column(distinct, "d")[-1] == 7  # distinct values of the rest, not a sum
    assert outcome.details["other_categories"] == 25


def test_real_values_named_like_synthetic_groups_stay_apart() -> None:
    data = pd.DataFrame({"c": texts(["Other (1 category)", "(missing)", None, "a", "b"])})
    outcome = chart_data(data, bar(category="c", measure=ROWS, window=5, sort="category"))
    labels, kinds = column(outcome, "Category"), column(outcome, "Category kind")
    assert ("(missing) [group]", "missing") in set(zip(labels, kinds, strict=True))
    assert ("(missing)", "value") in set(zip(labels, kinds, strict=True))
    assert len(set(labels)) == len(labels)  # every bar has its own label
    five = pd.DataFrame({"c": texts(["Other (1 category)"] * 3 + list("abcdef"))})
    folded = chart_data(five, bar(category="c", measure=ROWS, window=5))
    assert column(folded, "Category")[-1] == "Other (2 categories)"
    assert column(folded, "Category kind")[0] == "value"  # the real "Other (1 category)"


def test_windows_page_deterministically_and_disclose_what_is_left_out(many) -> None:
    second = chart_data(
        many, bar(category="c", measure=ROWS, window=5, window_start=5, sort="category")
    )
    assert column(second, "Category")[:5] == ["k05", "k06", "k07", "k08", "k09"]
    beyond = chart_data(many, bar(category="c", measure=ROWS, window=5, window_start=999))
    assert beyond.details["window_start"] == 25  # clamped to the last window
    alone = chart_data(
        many, bar(category="c", measure=ROWS, window=5, include_other=False, sort="category")
    )
    assert len(alone.data) == 5 and "other" not in column(alone, "Category kind")
    assert alone.details["left_out_categories"] == 25 and alone.details["left_out_rows"] == 250
    # Ties keep category order, the same every time.
    ranked = chart_data(many, bar(category="c", measure=ROWS, window=5))
    assert column(ranked, "Category")[:5] == ["k00", "k01", "k02", "k03", "k04"]


def test_series_are_capped_with_other_included() -> None:
    data = pd.DataFrame({"c": texts(["x"] * 20), "s": texts([f"s{i}" for i in range(20)])})
    outcome = chart_data(data, bar(category="c", series="s", measure=ROWS))
    assert len(outcome.details["series_order"]) == 8
    assert outcome.details["series_order"][-1] == "Other (13 categories)"
    points = pd.DataFrame(
        {"x": range(20), "y": range(20), "s": texts([f"s{i % 5}" for i in range(20)])}
    )
    scatter = chart_data(points, ChartConfig(ChartType.SCATTER, x="x", y="y", series="s"))
    assert len(scatter.details["series_order"]) == 3  # Other included


# --- Donut ---------------------------------------------------------------------------


def test_donut_shares_cover_the_whole_total_through_other(many: pd.DataFrame) -> None:
    outcome = chart_data(many, ChartConfig(ChartType.DONUT, category="c", measure=ROWS))
    assert len(outcome.data) == 8 and column(outcome, "Category kind")[-1] == "other"
    assert sum(column(outcome, "Share (%)")) == pytest.approx(100)
    negative = pd.DataFrame({"c": texts(["a", "b"]), "v": [5, -1]})
    with pytest.raises(AnalysisConfigError, match="cannot be negative"):
        chart_data(
            negative, ChartConfig(ChartType.DONUT, category="c", measure=Measure(F.SUM, "v", "s"))
        )
    with pytest.raises(AnalysisConfigError, match="shares of a total"):
        chart_data(
            many, ChartConfig(ChartType.DONUT, category="c", measure=Measure(F.MEAN, "v", "m"))
        )
    zeros = pd.DataFrame({"c": texts(["a", "b"]), "v": [0, 0]})
    flat = chart_data(
        zeros, ChartConfig(ChartType.DONUT, category="c", measure=Measure(F.SUM, "v", "s"))
    )
    assert flat.details["zero_total"] and column(flat, "Share (%)") == [None, None]


# --- Line and Scatter ----------------------------------------------------------------


def test_date_lines_use_trend_periods_in_the_zone() -> None:
    at = pd.to_datetime(["2024-01-05", "2024-03-02", None]).tz_localize("Europe/Paris")
    data = pd.DataFrame({"at": at, "v": [1, 2, 3]})
    config = ChartConfig(ChartType.LINE, x="at", measure=Measure(F.SUM, "v", "Total"))
    outcome = chart_data(data, config)
    assert column(outcome, "X label") == ["2024-01", "2024-02", "2024-03"]
    assert column(outcome, "Status") == ["Partial", "No data", "Partial"]
    assert column(outcome, "Total") == [1, None, 2]  # a gap, never 0
    assert str(outcome.data["X"].dt.tz) == "Europe/Paris" and outcome.details["excluded_rows"] == 1


def test_number_lines_are_ascending_with_repeated_x_aggregated() -> None:
    data = pd.DataFrame({"x": [3.0, 1.0, 3.0, np.inf, np.nan], "v": [1, 2, 3, 4, 5]})
    config = ChartConfig(
        ChartType.LINE, x="x", x_axis=XAxis.NUMBER, measure=Measure(F.SUM, "v", "s")
    )
    outcome = chart_data(data, config)
    assert column(outcome, "X") == [1.0, 3.0] and column(outcome, "s") == [2, 4]
    assert outcome.details["excluded_rows"] == 2  # infinite and missing x


def test_scatter_samples_reproducibly_and_discloses_counts() -> None:
    n = MAX_SCATTER_POINTS + 500
    data = pd.DataFrame({"x": np.arange(n, dtype=float), "y": np.arange(n) % 9})
    data.loc[0, "x"] = np.nan
    config = ChartConfig(ChartType.SCATTER, x="x", y="y")
    first, again = chart_data(data, config), chart_data(data, config)
    assert first.details["sampled"] and first.details["shown_points"] == MAX_SCATTER_POINTS
    assert first.details["eligible_rows"] == n - 1 and first.details["excluded_rows"] == 1
    assert first.data.equals(again.data)  # the same points every time
    assert first.data["Row"].is_monotonic_increasing


# --- Histogram and Box ---------------------------------------------------------------


def test_histogram_bins() -> None:
    data = pd.DataFrame({"v": [0, 5, 10, 10, np.nan, np.inf]})
    width = chart_data(
        data, ChartConfig(ChartType.HISTOGRAM, value="v", bins=Bins.WIDTH, bin_width="5")
    )
    assert column(width, "Bin") == ["[0, 5)", "[5, 10)", "[10, 15]"]
    assert column(width, "Count") == [1, 1, 2] and width.details["excluded_rows"] == 2
    counted = chart_data(
        data, ChartConfig(ChartType.HISTOGRAM, value="v", bins=Bins.COUNT, bin_count=5)
    )
    assert len(counted.data) == 5 and column(counted, "Bin")[-1].endswith("]")  # last closed
    with pytest.raises(AnalysisConfigError, match="more than 500"):
        chart_data(
            data, ChartConfig(ChartType.HISTOGRAM, value="v", bins=Bins.WIDTH, bin_width="0.001")
        )
    flat = chart_data(pd.DataFrame({"v": [3, 3, 3]}), ChartConfig(ChartType.HISTOGRAM, value="v"))
    assert column(flat, "Count") == [3] and flat.details["constant"]
    wide = pd.DataFrame({"v": np.concatenate([np.zeros(1000), [1e12]])})
    assert len(chart_data(wide, ChartConfig(ChartType.HISTOGRAM, value="v")).data) <= 100


def test_box_statistics_and_outliers() -> None:
    values = np.array([1, 2, 3, 4, 5, 6, 7, 8, 100], dtype=float)
    outcome = chart_data(pd.DataFrame({"v": values}), ChartConfig(ChartType.BOX, value="v"))
    stats = outcome.data[outcome.data["Row type"] == "Statistics"].iloc[0]
    q1, median, q3 = np.quantile(values, [0.25, 0.5, 0.75])
    assert (stats["Q1"], stats["Median"], stats["Q3"]) == (q1, median, q3)
    assert stats["Upper whisker"] == 8 and stats["Outliers"] == 1
    outliers = outcome.data[outcome.data["Row type"] == "Outlier"]
    assert outliers["Value"].tolist() == [100.0]


def test_box_other_quartiles_come_from_rows_and_outliers_are_capped() -> None:
    groups = texts([f"g{i % 8}" for i in range(80)])
    data = pd.DataFrame({"g": groups, "v": np.arange(80, dtype=float)})
    outcome = chart_data(data, ChartConfig(ChartType.BOX, value="v", category="g", window=5))
    other = outcome.data[outcome.data["Group kind"] == "other"].iloc[0]
    rest = data[data["g"].isin(["g0", "g1", "g2"])]["v"]  # the three smallest medians
    assert other["Median"] == pytest.approx(rest.median())
    base, spikes = np.linspace(0, 1, 10_000), 1e6 + np.arange(2000)  # spikes beyond Q3 + 1.5 IQR
    spikes = pd.DataFrame({"v": np.concatenate([base, spikes])})
    capped = chart_data(spikes, ChartConfig(ChartType.BOX, value="v"))
    assert capped.details["outliers_total"] == 2000
    assert capped.details["outliers_shown"] == MAX_OUTLIER_POINTS


# --- Exactness, empty inputs, validation, and the input ------------------------------


def test_exact_values_stay_exact_and_empty_inputs_draw_nothing() -> None:
    data = pd.DataFrame(
        {"c": texts(["a", "a"]), "v": pd.Series([Decimal("0.1"), Decimal("0.2")], dtype=object)}
    )
    outcome = chart_data(data, bar(category="c", measure=Measure(F.SUM, "v", "s")))
    assert column(outcome, "s") == [Decimal("0.3")]
    empty = chart_data(data.iloc[:0].astype({"c": TEXT}), bar(category="c", measure=ROWS))
    assert len(empty.data) == 0 and list(empty.data.columns)[:2] == ["Category", "Category kind"]


def test_settings_are_validated_by_stored_type() -> None:
    data = pd.DataFrame({"t": texts(["1"]), "n": [1]})
    with pytest.raises(AnalysisConfigError, match="holds Text values"):
        chart_data(data, ChartConfig(ChartType.HISTOGRAM, value="t"))
    with pytest.raises(AnalysisConfigError, match="already used by the chart data"):
        chart_data(data, bar(category="n", measure=Measure(F.ROW_COUNT, None, "category")))
    with pytest.raises(AnalysisConfigError, match="5 to 50"):
        chart_data(data, bar(category="n", measure=ROWS, window=2))


def test_the_input_is_never_changed(many: pd.DataFrame) -> None:
    before = fingerprint(many)
    for config in (
        bar(category="c", measure=ROWS, window=5),
        ChartConfig(ChartType.BOX, value="v", category="c", window=5),
        ChartConfig(ChartType.DONUT, category="c", measure=ROWS),
        ChartConfig(ChartType.HISTOGRAM, value="v"),
    ):
        chart_data(many, config)
    assert fingerprint(many) == before


# --- Figures -------------------------------------------------------------------------


def test_figures_use_the_palette_in_order_with_a_legend_for_series() -> None:
    data = pd.DataFrame({"c": texts(["x"] * 20), "s": texts([f"s{i}" for i in range(20)])})
    config = bar(category="c", series="s", measure=ROWS)
    outcome = chart_data(data, config)
    figure = visualizations.figure(config, outcome.data, outcome.details)
    assert [trace.marker.color for trace in figure.data] == list(CHART_PALETTE)  # no cycling
    assert figure.layout.showlegend is True
    single = chart_data(data, bar(category="s", measure=ROWS))
    alone = visualizations.figure(bar(category="s", measure=ROWS), single.data, single.details)
    assert alone.layout.showlegend is False and alone.data[0].marker.color == CHART_PALETTE[0]
    assert all(trace.type != "scatter3d" for trace in figure.data)


def test_labels_are_escaped_and_png_downloads_are_named() -> None:
    data = pd.DataFrame({"c": texts(["<b>x</b>"])})
    config = bar(category="c", measure=ROWS, title="Sales <script>")
    outcome = chart_data(data, config)
    figure = visualizations.figure(config, outcome.data, outcome.details)
    assert "<b>" not in figure.data[0].x[0] and "<script>" not in figure.layout.title.text
    options = visualizations.png_config("Sales: 2024/Q1")["toImageButtonOptions"]
    assert options == {"format": "png", "filename": "Sales 2024Q1", "scale": 2}


def test_line_chart_data_is_bounded() -> None:
    # Regression: a number axis of unique values made one point per row (a million).
    data = pd.DataFrame({"x": np.arange(25_000, dtype=float)})
    config = ChartConfig(ChartType.LINE, x="x", x_axis=XAxis.NUMBER, measure=ROWS)
    with pytest.raises(AnalysisConfigError, match="more than 20,000"):
        chart_data(data, config)
    rounded = pd.DataFrame({"x": np.arange(25_000) // 100})
    assert len(chart_data(rounded, config).data) == 250


def test_box_groups_are_ranked_by_median_without_a_scan_per_group() -> None:
    # Regression: medians were computed with one pass over every row per group.
    groups = texts([f"g{i % 500:03d}" for i in range(50_000)])
    data = pd.DataFrame({"g": groups, "v": np.arange(50_000) % 500})
    outcome = chart_data(data, ChartConfig(ChartType.BOX, value="v", category="g", window=5))
    assert outcome.details["category_order"][:5] == ["g499", "g498", "g497", "g496", "g495"]
