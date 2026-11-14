"""Dataset and column profiling (core/profiling/profiler.py)."""

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import (
    ColumnKind,
    ConversionAction,
    DatasetProfile,
    ImportOptions,
    SemanticType,
    TypeCount,
    ValueCount,
)
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling.profiler import (
    FOCUS_PERCENTILES,
    MAX_HISTOGRAM_BINS,
    date_summary,
    focused_range,
    identifier_summary,
    numeric_summary,
    profile_column,
    profile_dataset,
    top_value_counts,
)


def text(*values: object, name: str = "column") -> pd.Series:
    return pd.Series(list(values), name=name, dtype="str")


@pytest.fixture(scope="module")
def sample(project_root: Path) -> pd.DataFrame:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    return read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions()).data


@pytest.fixture(scope="module")
def sample_profile(sample: pd.DataFrame) -> DatasetProfile:
    return profile_dataset(sample)


def column(profile: DatasetProfile, name: str):
    return next(column for column in profile.columns if column.name == name)


# --- Dataset overview ----------------------------------------------------------------


def test_dataset_overview_counts() -> None:
    data = pd.DataFrame(
        {
            "id": [1, 2, 2, 3, 2],
            "city": ["Oslo", None, None, "Rome", None],
            "score": [1.5, np.nan, np.nan, 3.0, np.nan],
        }
    )
    profile = profile_dataset(data)
    assert (profile.row_count, profile.column_count, profile.cell_count) == (5, 3, 15)
    assert profile.missing_cells == 6
    assert profile.missing_pct == pytest.approx(40.0)
    assert profile.duplicate_rows == 2  # rows 3 and 5 repeat row 2
    assert profile.duplicate_group_rows == 3
    assert [column.name for column in profile.columns] == ["id", "city", "score"]
    assert [column.position for column in profile.columns] == [1, 2, 3]


def test_type_summaries_count_stored_and_likely_types() -> None:
    data = pd.DataFrame(
        {
            "a": [1, 2, 3, 4, 5],
            "b": [1.0, 2.0, 3.0, 4.0, 5.0],
            "c": pd.Series(["1", "2", "3", "4", "x"], dtype="str"),
            "d": pd.Series(["p", "q", "r", "s", "t"], dtype="str"),
        }
    )
    profile = profile_dataset(data)
    assert profile.stored_types == (
        TypeCount("Text", 2),
        TypeCount("Decimal", 1),
        TypeCount("Integer", 1),
    )
    assert profile.semantic_types == (
        TypeCount("Numeric", 2),
        TypeCount("Mixed", 1),
        TypeCount("Text", 1),
    )


def test_zero_rows_profile_without_errors() -> None:
    data = pd.DataFrame({"a": pd.Series([], dtype="float64"), "b": pd.Series([], dtype="str")})
    profile = profile_dataset(data)
    assert (profile.row_count, profile.missing_cells, profile.duplicate_rows) == (0, 0, 0)
    assert profile.missing_pct == 0.0
    assert all(column.semantic.semantic_type is SemanticType.EMPTY for column in profile.columns)
    assert all(column.distinct_pct is None for column in profile.columns)


def test_profiling_never_changes_the_data(sample: pd.DataFrame) -> None:
    before = sample.copy(deep=True)
    profile_dataset(sample)
    pd.testing.assert_frame_equal(sample, before)


# --- Column basics -------------------------------------------------------------------


def test_missing_and_distinct_counts() -> None:
    profile = profile_column(text("a", "b", "a", None, None, "c"), position=4)
    assert profile.position == 4
    assert (profile.row_count, profile.missing, profile.non_missing) == (6, 2, 4)
    assert profile.missing_pct == pytest.approx(100 * 2 / 6)
    assert profile.distinct == 3
    assert profile.distinct_pct == pytest.approx(75.0)


def test_empty_column_has_no_statistics() -> None:
    profile = profile_column(pd.Series([np.nan, np.nan], name="notes"))
    assert profile.semantic.semantic_type is SemanticType.EMPTY
    assert profile.numeric is profile.dates is profile.top_values is None
    assert profile.recommendation is None
    assert profile.missing_pct == 100.0


# --- Numeric -------------------------------------------------------------------------


def test_numeric_statistics() -> None:
    profile = profile_column(pd.Series([1.0, 2.0, 3.0, 4.0, np.nan, 10.0], name="price"))
    summary = profile.numeric
    assert profile.top_values is None
    assert (summary.count, summary.excluded, summary.infinite) == (5, 0, 0)
    assert summary.mean == pytest.approx(4.0)
    assert summary.std == pytest.approx(np.std([1, 2, 3, 4, 10], ddof=1))
    assert (summary.minimum, summary.q1, summary.median, summary.q3, summary.maximum) == (
        1.0,
        2.0,
        3.0,
        4.0,
        10.0,
    )


def test_histogram_counts_cover_every_finite_value() -> None:
    values = pd.Series(np.random.default_rng(3).normal(50, 10, 2_000))
    summary = numeric_summary(values)
    histogram = summary.histogram
    assert summary.discrete is None
    assert sum(histogram.counts) == 2_000
    assert len(histogram.edges) == len(histogram.counts) + 1
    assert histogram.edges[0] == values.min() and histogram.edges[-1] == values.max()
    assert 1 < len(histogram.counts) <= MAX_HISTOGRAM_BINS


def test_extreme_ranges_are_capped_at_the_bin_limit() -> None:
    values = pd.Series([1.5] * 500 + [2.5] * 500 + [1e12 + 0.5])
    histogram = numeric_summary(values).histogram
    assert len(histogram.counts) == MAX_HISTOGRAM_BINS
    assert sum(histogram.counts) == 1_001


def test_single_value_column_has_one_bin() -> None:
    summary = numeric_summary(pd.Series([2.5] * 4))
    assert summary.histogram.counts == (4,)
    assert summary.std == 0.0


def test_one_value_has_no_standard_deviation() -> None:
    assert numeric_summary(pd.Series([7.25])).std is None


def test_small_integer_columns_show_exact_value_counts() -> None:
    summary = numeric_summary(pd.Series([3, 1, 2, 2, 3, 3]))
    assert summary.histogram is None
    assert summary.discrete == (
        ValueCount(1, 1, pytest.approx(100 / 6)),
        ValueCount(2, 2, pytest.approx(200 / 6)),
        ValueCount(3, 3, pytest.approx(50.0)),
    )


def test_many_distinct_integers_use_a_histogram() -> None:
    summary = numeric_summary(pd.Series(range(100)))
    assert summary.discrete is None
    assert sum(summary.histogram.counts) == 100


def test_infinite_values_are_counted_and_left_out() -> None:
    summary = numeric_summary(pd.Series([1.0, np.inf, 3.0, -np.inf, np.nan]))
    assert (summary.count, summary.infinite) == (2, 2)
    assert summary.mean == pytest.approx(2.0)
    assert summary.maximum == 3.0


def test_only_infinite_values_give_empty_statistics() -> None:
    summary = numeric_summary(pd.Series([np.inf, -np.inf]))
    assert (summary.count, summary.infinite, summary.mean) == (0, 2, None)
    assert summary.histogram is summary.discrete is None


def test_likely_numeric_statistics_use_recognized_values_only() -> None:
    series = text("4", "two", "6", None, *[str(n) for n in range(10, 30)], name="quantity")
    profile = profile_column(series)
    assert profile.semantic.label == "Likely Numeric"
    summary = profile.numeric
    assert summary.count == 22  # 4, 6, and 10 to 29
    assert summary.excluded == 1  # "two"
    assert summary.minimum == 4.0
    assert profile.top_values is None


def test_integer_identifiers_get_an_identifier_summary_not_statistics() -> None:
    profile = profile_column(pd.Series(range(1000, 1010), name="customer_id"))
    assert profile.semantic.label == "Likely Identifier"
    assert profile.numeric is profile.top_values is None
    assert profile.identifier.distinct == 10
    assert profile.identifier.uniqueness_pct == 100.0
    assert profile.identifier.top_repeated == ()
    assert profile.recommendation is None


# --- Focused histogram range ---------------------------------------------------------


def skewed(n: int = 200) -> pd.Series:
    """Prices around 10-30 with a few values about 100 times larger."""
    values = [10 + (i % 21) for i in range(n - 4)] + [2500.0, 2600.0, 2700.0, 2800.0]
    return pd.Series(values, dtype=float, name="unit_price")


def test_focused_range_covers_the_central_values_and_counts_the_rest() -> None:
    summary = numeric_summary(skewed())
    focus = summary.focused
    assert (focus.lower_pct, focus.upper_pct) == FOCUS_PERCENTILES == (1, 99)
    values = skewed().to_numpy()
    assert focus.lower == pytest.approx(np.percentile(values, 1))
    assert focus.upper == pytest.approx(np.percentile(values, 99))
    assert focus.below == int((values < focus.lower).sum())
    assert focus.above == int((values > focus.upper).sum()) >= 2  # the large prices
    assert focus.inside + focus.outside == summary.count  # nothing is dropped silently
    assert sum(focus.histogram.counts) == focus.inside
    assert focus.histogram.edges[0] == focus.lower
    assert focus.histogram.edges[-1] == pytest.approx(focus.upper)
    assert len(focus.histogram.counts) <= MAX_HISTOGRAM_BINS
    assert summary.focus_unavailable is None


def test_focused_range_never_changes_statistics_or_data() -> None:
    series = skewed()
    before = series.copy(deep=True)
    summary = numeric_summary(series)
    assert summary.maximum == 2800.0
    assert summary.count == len(series)
    assert sum(summary.histogram.counts) == len(series)  # the full range keeps every value
    pd.testing.assert_series_equal(series, before)


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ([1.5, 2.5, 3.5, 900.5], "needs at least 20 values"),
        ([2.5] * 50, "all values are equal"),
        ([1.5] + [2.5] * 98 + [3.5], "nearly all values are the same"),
        ([1.5] + [2.5] * 198 + [3.5], "percentiles are equal"),
    ],
    ids=["too-few", "constant", "one-value-inside", "equal-percentiles"],
)
def test_focused_range_is_unavailable_when_not_meaningful(values, reason: str) -> None:
    summary = numeric_summary(pd.Series(values))
    assert summary.focused is None
    assert reason in summary.focus_unavailable


def test_focused_range_is_unavailable_when_nothing_lies_outside() -> None:
    values = np.array([0.5] * 5 + [float(i) + 0.5 for i in range(1, 91)] + [99.5] * 5)
    result = focused_range(values)
    assert isinstance(result, str)
    assert "would match the full range" in result


def test_discrete_columns_need_no_focused_range() -> None:
    summary = numeric_summary(pd.Series([1, 2, 3] * 20 + [500]))
    assert summary.discrete is not None
    assert summary.focused is summary.focus_unavailable is None


# --- Identifiers ---------------------------------------------------------------------


def test_identifier_summary_counts_repeats_without_assuming_uniqueness() -> None:
    series = text("C-1", "C-2", "C-1", "C-3", "C-1", "C-2", None, "C-4", name="customer_id")
    profile = profile_column(series)
    summary = profile.identifier
    assert (summary.non_missing, summary.distinct) == (7, 4)
    assert summary.uniqueness_pct == pytest.approx(100 * 4 / 7)
    assert summary.repeated_identifiers == 2  # C-1 and C-2
    assert summary.repeat_occurrences == 3  # two more C-1, one more C-2
    assert [(item.value, item.count) for item in summary.top_repeated] == [("C-1", 3), ("C-2", 2)]
    assert profile.missing == 1
    assert profile.top_values is profile.numeric is None


def test_identifier_summary_limits_the_preview_and_orders_ties() -> None:
    series = pd.Series([f"ID{i % 8}" for i in range(16)] + ["ID9"])
    summary = identifier_summary(series)
    assert summary.repeated_identifiers == 8
    assert [item.value for item in summary.top_repeated] == ["ID0", "ID1", "ID2", "ID3", "ID4"]


def test_leading_zero_identifiers_get_an_identifier_summary() -> None:
    profile = profile_column(text("02134", "10001", "02134", "60601", "73301"))
    assert profile.identifier.repeated_identifiers == 1
    assert profile.top_values is None


# --- Mismatch list -------------------------------------------------------------------


def test_profile_keeps_every_mismatch_with_its_position() -> None:
    values = [str(i) for i in range(300)] + [f"bad{i}" for i in range(30)]
    series = pd.Series(values, index=[f"r{i}" for i in range(330)], dtype="str")
    profile = profile_column(series)
    assert len(profile.mismatches) == profile.semantic.mismatch_count == 30
    assert profile.mismatches[0].position == 300
    assert profile.mismatches[0].row == "r300"
    assert profile.numeric.excluded == 30


# --- Dates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dates", "granularity", "periods"),
    [
        (["2025-01-01", "2025-01-03"], "day", ["2025-01-01", "2025-01-02", "2025-01-03"]),
        (["2025-01-15", "2025-06-01"], "month", [f"2025-{month:02d}" for month in range(1, 7)]),
        (["2019-03-01", "2025-02-01"], "year", [str(year) for year in range(2019, 2026)]),
    ],
)
def test_date_granularity_follows_the_span(dates, granularity: str, periods) -> None:
    summary = date_summary(pd.Series(pd.to_datetime(dates)))
    assert summary.granularity == granularity
    assert [period.label for period in summary.distribution] == periods


def test_date_distribution_keeps_empty_periods() -> None:
    summary = date_summary(pd.Series(pd.to_datetime(["2025-01-01", "2025-01-01", "2025-01-04"])))
    assert [(period.label, period.count) for period in summary.distribution] == [
        ("2025-01-01", 2),
        ("2025-01-02", 0),
        ("2025-01-03", 0),
        ("2025-01-04", 1),
    ]
    assert summary.distribution[0].start == datetime(2025, 1, 1)


def test_date_range_and_span() -> None:
    values = pd.Series(pd.to_datetime(["2025-03-10 18:00", None, "2025-01-01 06:00"]))
    summary = date_summary(values)
    assert summary.count == 2
    assert summary.earliest == datetime(2025, 1, 1, 6)
    assert summary.latest == datetime(2025, 3, 10, 18)
    assert summary.span_days == 68


def test_empty_dates_give_an_empty_summary() -> None:
    summary = date_summary(pd.Series([pd.NaT, pd.NaT]), excluded=3)
    assert (summary.count, summary.excluded, summary.distribution) == (0, 3, ())


def test_stored_dates_are_profiled_as_dates() -> None:
    profile = profile_column(pd.Series(pd.to_datetime(["2025-01-01", "2025-02-01"]), name="d"))
    assert profile.semantic.label == "Date"
    assert profile.dates.count == 2
    assert profile.dates.excluded == 0
    assert profile.recommendation is None


def test_likely_date_statistics_use_the_detected_format_only() -> None:
    iso = [f"2025-01-{day:02d}" for day in range(1, 19)]
    profile = profile_column(text(*iso, "12/31/2025", "unknown", name="order_date"))
    assert profile.semantic.label == "Likely Date"
    assert profile.dates.count == 18
    assert profile.dates.excluded == 2
    assert profile.dates.latest == datetime(2025, 1, 18)  # 12/31/2025 is not included
    assert profile.top_values is None


def test_ambiguous_dates_get_top_values_instead_of_date_statistics() -> None:
    profile = profile_column(
        text("01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "09/10/2025")
    )
    assert profile.semantic.ambiguous_date_order is True
    assert profile.dates is None
    assert profile.top_values.distinct == 5
    assert profile.recommendation is None


# --- Top values and value kinds ------------------------------------------------------


def test_top_values_are_ranked_with_deterministic_ties() -> None:
    top = top_value_counts(text("b", "a", "c", "a", "d", "e", "f", "c", None, "g"))
    assert [(value.value, value.count) for value in top.values] == [
        ("a", 2),
        ("c", 2),
        ("b", 1),
        ("d", 1),
        ("e", 1),
    ]
    assert (top.distinct, top.non_missing) == (7, 9)
    assert top.values[0].pct == pytest.approx(100 * 2 / 9)


def test_top_values_of_an_all_missing_column() -> None:
    assert top_value_counts(pd.Series([None, None], dtype="str")).values == ()


def test_text_and_mixed_columns_get_top_values() -> None:
    for series in (
        text("Oslo", "Rome", "Oslo", "Lima", "Kyiv"),
        text("1", "2", "3", "x", "y", "z", "4", "5"),
        pd.Series([True, False, True]),
    ):
        profile = profile_column(series)
        assert profile.top_values is not None, series.tolist()
        assert profile.numeric is profile.dates is None


def test_mixed_python_values_are_counted_by_kind() -> None:
    series = pd.Series([1, 2.5, "A7", datetime(2025, 1, 1), True, None], dtype=object)
    profile = profile_column(series)
    assert profile.stored_kind is ColumnKind.MIXED
    assert {value.value: value.count for value in profile.value_classes} == {
        "Number": 2,
        "Text": 1,
        "Date/time": 1,
        "Boolean": 1,
    }


def test_value_kinds_only_for_mixed_columns() -> None:
    assert profile_column(text("a", "b", "c")).value_classes == ()


# --- Recommendations -----------------------------------------------------------------


def test_likely_numeric_recommends_numeric_conversion() -> None:
    profile = profile_column(text(*[str(n) for n in range(19)], "n/a", name="qty"))
    recommendation = profile.recommendation
    assert recommendation.column == "qty"
    assert recommendation.action is ConversionAction.TO_NUMERIC
    assert (recommendation.convertible, recommendation.not_convertible) == (19, 1)
    assert recommendation.date_format is None


def test_likely_date_recommends_date_conversion_with_the_format() -> None:
    profile = profile_column(text(*[f"0{day}.01.2025" for day in range(1, 10)], "soon"))
    recommendation = profile.recommendation
    assert recommendation.action is ConversionAction.TO_DATE
    assert recommendation.date_format == "%d.%m.%Y"
    assert recommendation.date_format_label == "DD.MM.YYYY"
    assert (recommendation.convertible, recommendation.not_convertible) == (9, 1)


@pytest.mark.parametrize(
    "series",
    [
        text("a", "b", "c", "d", "e"),
        text("007", "008", "009", "010", "011"),
        text("1", "2", "3", "x", "y"),
        pd.Series([1.0, 2.0, 3.0]),
    ],
    ids=["text", "identifier", "mixed", "stored-numeric"],
)
def test_no_recommendation_without_a_confident_conversion(series: pd.Series) -> None:
    assert profile_column(series).recommendation is None


# --- Sample dataset reference values -------------------------------------------------


def test_sample_dataset_overview(sample_profile: DatasetProfile) -> None:
    assert (sample_profile.row_count, sample_profile.column_count) == (1000, 15)
    assert sample_profile.missing_cells == 1107  # 12 + 25 + 30 + 40 + 1,000
    assert sample_profile.duplicate_rows == 15
    assert sample_profile.duplicate_group_rows == 30


def test_sample_dataset_inferred_columns(sample_profile: DatasetProfile) -> None:
    quantity = column(sample_profile, "quantity")
    assert quantity.numeric.count == 992
    assert quantity.numeric.excluded == 8
    assert [value.value for value in quantity.numeric.discrete] == [1, 2, 3, 4, 5]
    assert quantity.recommendation.action is ConversionAction.TO_NUMERIC

    order_date = column(sample_profile, "order_date")
    assert order_date.dates.count == 968
    assert order_date.dates.excluded == 20
    assert order_date.dates.granularity == "month"
    assert sum(period.count for period in order_date.dates.distribution) == 968
    assert order_date.recommendation.date_format_label == "YYYY-MM-DD"

    order_id = column(sample_profile, "order_id")
    assert order_id.identifier.distinct == 985
    assert order_id.identifier.repeated_identifiers == 15
    customer = column(sample_profile, "customer_id")
    assert customer.identifier.repeated_identifiers == 257  # customers with several orders
    assert customer.identifier.repeat_occurrences == 1000 - 306

    price = column(sample_profile, "unit_price").numeric
    assert price.maximum == 3315.0  # statistics keep the extreme prices
    assert price.focused.above == 10
    assert price.focused.upper < 250

    assert len(order_date.mismatches) == 20

    gift = column(sample_profile, "gift_message")
    assert gift.semantic.semantic_type is SemanticType.EMPTY

    segment = column(sample_profile, "customer_segment")
    assert segment.top_values.values[0] == ValueCount("Consumer", 534, pytest.approx(534 / 9.75))
    assert segment.top_values.distinct == 11
