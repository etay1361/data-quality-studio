"""Chart styling and Profiling presentation helpers (ui/charts.py, ui/profiling.py)."""

import io

import pandas as pd
import pytest

from core.common.data_types import Histogram, PeriodCount
from core.profiling.profiler import profile_column
from ui import charts
from ui import profiling as profiling_ui
from ui.components import format_number
from ui.styles import CHART_PALETTE, CORE_COLORS, SEMANTIC_COLORS


def text(*values: object, name: str = "column") -> pd.Series:
    return pd.Series(list(values), name=name, dtype="str")


# --- Charts --------------------------------------------------------------------------


def test_labels_from_user_data_are_escaped_and_shortened() -> None:
    assert charts.escape_label("<b>x</b> & y") == "&lt;b&gt;x&lt;/b&gt; &amp; y"
    assert charts.shorten("a" * 40) == "a" * 31 + "…"
    assert charts.shorten("  two   words ") == "two words"
    assert charts.shorten("   ") == "(blank)"


def test_base_layout_uses_design_tokens() -> None:
    layout = charts.base_layout(x_title="Value", y_title="Rows")
    assert layout["font"]["color"] == CORE_COLORS["text_primary"]
    assert layout["xaxis"]["gridcolor"] == CORE_COLORS["border"]
    assert layout["xaxis"]["tickfont"]["color"] == CORE_COLORS["text_muted"]
    assert layout["hoverlabel"]["bgcolor"] == CORE_COLORS["surface_elevated"]
    assert layout["barcornerradius"] == 4
    assert layout["showlegend"] is False


def test_single_series_charts_use_palette_slot_one_and_no_status_color() -> None:
    figures = [
        charts.ranked_bar_chart(["a", "b"], [3, 1], [75.0, 25.0], category_title="city"),
        charts.value_bar_chart([1, 2], [5, 6], x_title="Value"),
        charts.histogram_chart(Histogram((0.0, 1.0, 2.0), (3, 4)), x_title="Value"),
        charts.period_chart([PeriodCount("2025-01", None, 2)], granularity="month"),
    ]
    for figure in figures:
        (trace,) = figure.data
        assert trace.marker.color == CHART_PALETTE[0]
        assert trace.marker.color not in SEMANTIC_COLORS.values()


def test_ranked_bars_never_merge_identical_shortened_labels() -> None:
    long_a, long_b = "x" * 40 + "A", "x" * 40 + "B"
    figure = charts.ranked_bar_chart(
        [long_a, long_b, "<script>"], [5, 4, 1], [50.0, 40.0, 10.0], category_title="name"
    )
    assert list(figure.data[0].y) == [0, 1, 2]
    ticks = list(figure.layout.yaxis.ticktext)
    assert ticks[0] == ticks[1] == "x" * 31 + "…"
    assert ticks[2] == "&lt;script&gt;"
    assert figure.data[0].customdata[0][0] == long_a  # full value in the hover text


@pytest.mark.parametrize(("bars", "gap"), [(0, 0.2), (1, 0.85), (5, 0.85), (12, 0.64), (60, 0.2)])
def test_bar_gap_keeps_bars_thin(bars: int, gap: float) -> None:
    assert charts.bar_gap(bars) == pytest.approx(gap)


AXIS_CASES = [
    (
        lambda: charts.histogram_chart(Histogram((0.0, 1.0), (3,)), x_title="unit_price"),
        "unit_price",
        "Frequency",
    ),
    (lambda: charts.value_bar_chart([1, 2], [5, 6], x_title="quantity"), "quantity", "Frequency"),
    (lambda: charts.ranked_bar_chart(["a"], [3], [100.0], category_title="city"), "Count", "city"),
    (
        lambda: charts.period_chart([PeriodCount("2025-01", None, 2)], granularity="month"),
        "Month",
        "Record Count",
    ),
    (
        lambda: charts.period_chart([PeriodCount("2025-01-01", None, 2)], granularity="day"),
        "Date",
        "Record Count",
    ),
    (
        lambda: charts.period_chart([PeriodCount("2025", None, 2)], granularity="year"),
        "Year",
        "Record Count",
    ),
]


@pytest.mark.parametrize(("build", "x_title", "y_title"), AXIS_CASES)
def test_axis_titles_are_meaningful(build, x_title: str, y_title: str) -> None:
    figure = build()
    assert figure.layout.xaxis.title.text == x_title
    assert figure.layout.yaxis.title.text == y_title
    assert "rows" not in figure.data[0].hovertemplate.lower()


def test_hover_text_uses_the_axis_terms() -> None:
    histogram = charts.histogram_chart(Histogram((0.0, 1.0), (3,)), x_title="x")
    ranked = charts.ranked_bar_chart(["a"], [3], [100.0], category_title="x")
    period = charts.period_chart([PeriodCount("2025", None, 2)], granularity="year")
    assert "Frequency:" in histogram.data[0].hovertemplate
    assert "Count:" in ranked.data[0].hovertemplate
    assert "Record Count:" in period.data[0].hovertemplate


def test_column_names_as_axis_titles_are_escaped_and_shortened() -> None:
    figure = charts.histogram_chart(Histogram((0.0, 1.0), (3,)), x_title="<b>" + "n" * 60)
    title = figure.layout.xaxis.title.text
    assert title.startswith("&lt;b&gt;")
    assert title.endswith("…")


def test_histogram_bars_span_their_bins() -> None:
    figure = charts.histogram_chart(Histogram((0.0, 10.0, 30.0), (2, 5)), x_title="Price")
    bar = figure.data[0]
    assert list(bar.x) == [5.0, 20.0]
    assert list(bar.width) == [10.0, 20.0]
    assert list(bar.y) == [2, 5]
    assert list(bar.customdata[1][:2]) == ["10", "30"]


# --- Profiling helpers ---------------------------------------------------------------


@pytest.fixture
def columns():
    return [
        profile_column(
            text("1", "2", "3", "4", "5", "6", "7", "8", "9", "x", name="qty"), position=1
        ),
        profile_column(text("Oslo", "Rome", None, name="Order City"), position=2),
        profile_column(pd.Series([1.5, 2.5], name="price"), position=3),
    ]


def test_filter_columns_matches_names_case_insensitively(columns) -> None:
    assert [c.name for c in profiling_ui.filter_columns(columns, "  CITY ")] == ["Order City"]
    assert [c.name for c in profiling_ui.filter_columns(columns, "")] == [
        "qty",
        "Order City",
        "price",
    ]
    assert profiling_ui.filter_columns(columns, "zzz") == []


def test_column_overview_frame(columns) -> None:
    frame = profiling_ui.column_overview_frame(columns)
    assert frame["Column"].tolist() == ["qty", "Order City", "price"]
    assert frame["Likely type"].tolist() == ["Likely Numeric", "Text", "Numeric"]
    assert frame["Recognized %"].iloc[0] == pytest.approx(90.0)
    assert frame["Recognized %"].iloc[1:].isna().all()
    assert frame["Missing"].tolist() == [0, 1, 0]
    assert frame["Missing %"].iloc[1] == pytest.approx(100 / 3)


def test_type_explanations() -> None:
    likely = profile_column(text(*[str(n) for n in range(9)], "x")).semantic
    assert profiling_ui.type_explanation_text(likely) == [
        "9 of 10 non-missing values (90.0%) are numbers."
    ]
    mixed = profile_column(text("1", "2", "3", "x", "y")).semantic
    assert "reported as Mixed" in profiling_ui.type_explanation_text(mixed)[1]
    few = profile_column(text("1", "2")).semantic
    assert "at least 5 are needed" in profiling_ui.type_explanation_text(few)[0]
    codes = profile_column(text("007", "008", "009", "010", "011")).semantic
    assert "leading zeros" in profiling_ui.type_explanation_text(codes)[0]
    plain = profile_column(text("a", "b", "c", "d", "e")).semantic
    assert profiling_ui.type_explanation_text(plain) == []


def test_mismatch_rows_count_from_one_for_imported_data() -> None:
    # Imported data has numpy integer labels equal to positions, so no label column.
    csv = "q\n1\n2\n x \n4\n5\n6\n7\n8\n9\n10\n"
    series = pd.read_csv(io.StringIO(csv), dtype="str", skipinitialspace=False)["q"]
    column = profile_column(series)
    frame = profiling_ui.mismatch_frame(column.mismatches)
    assert frame.to_dict("list") == {"Row": [3], "Value": ['" x "'], "Reason": ["not a number"]}


def test_mismatch_rows_show_the_index_label_when_it_differs_from_the_position() -> None:
    values = ["1", "2", "x", "4", "5", "6", "7", "8", "9", "y"]
    for index in ([f"r{i}" for i in range(10)], list(range(50, 60))):
        column = profile_column(pd.Series(values, index=index, dtype="str"))
        frame = profiling_ui.mismatch_frame(column.mismatches)
        assert frame["Row"].tolist() == [3, 10]
        assert frame["Index label"].tolist() == [str(index[2]), str(index[9])]


def test_full_mismatch_list_is_paginated() -> None:
    assert profiling_ui.page_count(0) == 1
    assert profiling_ui.page_count(100) == 1
    assert profiling_ui.page_count(101) == 2
    assert profiling_ui.page_bounds(250, 1) == (0, 100)
    assert profiling_ui.page_bounds(250, 3) == (200, 250)
    assert profiling_ui.page_bounds(250, 9) == (200, 250)  # clamped to the last page
    assert profiling_ui.page_bounds(250, 0) == (0, 100)
    pages = [profiling_ui.page_bounds(250, page) for page in (1, 2, 3)]
    assert sum(end - start for start, end in pages) == 250  # every value on some page


def test_mismatch_scope_separates_missing_from_blank() -> None:
    column = profile_column(text("1", "2", "  ", None, "4", "5", "6", "7", "8", "9", "10"))
    scope = profiling_ui.mismatch_scope_text(column)
    assert "the 1 missing values are counted separately" in scope
    assert "Blank text (only spaces) is a value, not a missing value" in scope


# --- Recommendations -----------------------------------------------------------------


def test_numeric_recommendation_reports_values_that_would_not_convert() -> None:
    column = profile_column(text(*[str(n) for n in range(18)], "n/a", " "))
    message = profiling_ui.recommendation_text(column)
    assert message.startswith("**Recommendation for Cleaning: Convert to Numeric.**")
    assert "- 18 values are recognized as numbers and would convert." in message
    assert "2 values would not convert (1 blank text, 1 not a number)" in message
    assert "not treated as zero or as missing" in message
    assert "happens in Cleaning (Phase 4)" in message


def test_date_recommendation_separates_other_formats_ambiguous_and_invalid() -> None:
    iso = [f"2025-02-{day:02d}" for day in range(1, 28)]
    column = profile_column(text(*iso, "12/31/2025", "03/04/2025", "soon"))
    message = profiling_ui.recommendation_text(column)
    assert "**Recommendation for Cleaning: Convert to Date** using the format YYYY-MM-DD." in (
        message
    )
    assert "- 27 values are dates in this format and would convert." in message
    assert "1 value is a date in another recognizable format (MM/DD/YYYY: 1)" in message
    assert "They are not errors" in message
    assert '1 value has an ambiguous day/month order (for example "03/04/2025")' in message
    assert "never converted automatically" in message
    assert "1 value is not a date in any recognized format (1 not a date)" in message


def test_date_recommendation_omits_categories_without_values() -> None:
    column = profile_column(text(*[f"2025-02-{day:02d}" for day in range(1, 11)]))
    message = profiling_ui.recommendation_text(column)
    assert "ambiguous" not in message
    assert "another recognizable format" not in message
    assert "not a date" not in message


def test_basis_texts_state_included_and_excluded_values() -> None:
    column = profile_column(text(*[str(n) for n in range(19)], "n/a"))
    assert profiling_ui.numeric_basis_text(column, column.numeric) == (
        "Based on 19 of 20 non-missing values recognized as numbers; 1 excluded because "
        "they are not numbers. The stored values are unchanged."
    )
    stored = profile_column(pd.Series([1.0, float("inf"), 2.0]))
    assert profiling_ui.numeric_basis_text(stored, stored.numeric) == (
        "Based on 2 non-missing values. 1 infinite values are excluded."
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "–"),
        (float("nan"), "–"),
        (1000, "1,000"),
        (3.0, "3"),
        (61.754, "61.754"),
        (0.000012, "0"),
    ],
)
def test_format_number(value, expected: str) -> None:
    assert format_number(value) == expected


# --- Histogram range and tables ------------------------------------------------------


def test_range_text_discloses_values_outside_the_focused_range() -> None:
    values = pd.Series([10.0 + (i % 21) for i in range(196)] + [2500.0, 2600.0, 2700.0, 2800.0])
    summary = profile_column(values.rename("unit_price")).numeric
    full = profiling_ui.range_text(summary, focused=False)
    assert full == "Full Range: all 200 values, from 10 to 2,800."
    focused = profiling_ui.range_text(summary, focused=True)
    focus = summary.focused
    assert f"{focus.outside:,} of 200 values fall outside this range and are not drawn" in focused
    assert f"{focus.below:,} below and {focus.above:,} above" in focused
    assert "(P1)" in focused and "(P99)" in focused
    assert "The statistics use all 200 values, and the data is unchanged." in focused


def test_chart_tables_use_the_chart_terminology() -> None:
    histogram = Histogram((0.0, 10.0, 30.0), (2, 5))
    assert profiling_ui.histogram_frame(histogram).to_dict("list") == {
        "From": [0.0, 10.0],
        "To": [10.0, 30.0],
        "Frequency": [2, 5],
    }
    top = profile_column(text("a", "b", "a")).top_values
    assert list(profiling_ui.top_values_frame(top).columns) == ["Value", "Count", "Share %"]
    dates = profile_column(pd.Series(pd.to_datetime(["2025-01-01", "2025-06-01"]))).dates
    assert list(profiling_ui.period_frame(dates).columns) == ["Month", "Record Count"]
    discrete = profile_column(pd.Series([1, 2, 2])).numeric.discrete
    assert list(profiling_ui.discrete_frame(discrete).columns) == ["Value", "Frequency", "Share %"]


def test_tables_and_charts_show_the_same_counts() -> None:
    column = profile_column(pd.Series([float(i) * 1.5 for i in range(300)], name="price"))
    histogram = column.numeric.histogram
    figure = charts.histogram_chart(histogram, x_title=column.name)
    assert list(figure.data[0].y) == profiling_ui.histogram_frame(histogram)["Frequency"].tolist()
    assert sum(figure.data[0].y) == column.numeric.count
