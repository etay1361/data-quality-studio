"""Dataset and column profiling (PRODUCT_SPEC.md, section 5; DEVELOPMENT_PLAN.md, 3.1).

``profile_dataset`` computes the dataset overview and a profile of every column. It
reads the data only; nothing is converted or changed.

What each column profile contains depends on its semantic type
(``core.profiling.semantic_types``):

- Numeric (stored numbers and Likely Numeric text): descriptive statistics plus a
  histogram, or exact value counts for integer columns with at most
  ``DISCRETE_VALUE_LIMIT`` distinct values. For Likely Numeric text columns, statistics
  use the recognized numbers only, and ``NumericSummary.excluded`` counts the values
  left out. Infinite values are counted and left out of the statistics. Histograms
  also get a display-only focused range between the ``FOCUS_PERCENTILES`` (or the
  reason it is not meaningful); it never changes the statistics.
- Identifier (any Likely Identifier column): how often identifiers repeat, instead of
  measurement statistics or a frequency chart.
- Date (stored dates and Likely Date text columns with an unambiguous format): range
  and a distribution per day, month, or year, chosen from the span. For Likely Date
  text columns only values in the detected format are used; ``excluded`` counts the
  rest. Ambiguous day/month order gets no date statistics.
- Every other non-empty column (Text, Boolean, Mixed, and ambiguous dates): the five
  most frequent values.
- Columns with values that do not match their likely type list every such value
  (``ColumnProfile.mismatches``), with its row position, row label, and reason.
- Columns that mix Python value types also report how many values of each kind they
  contain.

Likely Numeric and Likely Date text columns carry an informational
``ConversionRecommendation`` for Cleaning (Phase 4).
"""

import math
from collections import Counter
from datetime import date, datetime, time
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import (
    ColumnKind,
    ColumnProfile,
    ConversionAction,
    ConversionRecommendation,
    DatasetProfile,
    DateSummary,
    FocusedRange,
    Histogram,
    IdentifierSummary,
    NumericSummary,
    PeriodCount,
    SemanticInference,
    SemanticType,
    TopValues,
    TypeCount,
    ValueCount,
)
from core.profiling.semantic_types import infer_with_mismatches, recognized_values

TOP_VALUES_LIMIT: Final = 5
DISCRETE_VALUE_LIMIT: Final = 20
MAX_HISTOGRAM_BINS: Final = 50
FOCUS_PERCENTILES: Final = (1, 99)
FOCUS_MIN_VALUES: Final = 20  # fewer values make percentile cut-offs arbitrary
DAILY_SPAN_LIMIT_DAYS: Final = 92  # up to about three months: one bar per day
MONTHLY_SPAN_LIMIT_DAYS: Final = 1096  # up to about three years: one bar per month

_GRANULARITY_FREQ: Final = {"day": "D", "month": "M", "year": "Y"}


def profile_dataset(data: pd.DataFrame) -> DatasetProfile:
    """Return the overview and column profiles of a dataset."""
    columns = tuple(
        profile_column(data.iloc[:, index], position=index + 1)
        for index in range(len(data.columns))
    )
    duplicate_rows = count_duplicate_rows(data)
    duplicate_group_rows = count_duplicate_group_rows(data)
    return DatasetProfile(
        row_count=len(data),
        column_count=len(data.columns),
        missing_cells=sum(column.missing for column in columns),
        duplicate_rows=duplicate_rows,
        duplicate_group_rows=duplicate_group_rows,
        stored_types=_type_counts(column.stored_kind.value for column in columns),
        semantic_types=_type_counts(column.semantic.label for column in columns),
        columns=columns,
    )


def count_duplicate_rows(data: pd.DataFrame) -> int:
    """Rows that repeat an earlier identical row (missing equals missing); 0 without rows
    or columns. These are the rows that removing duplicates would delete."""
    if not (len(data.columns) and len(data)):
        return 0
    return int(data.duplicated(keep="first").sum())


def count_duplicate_group_rows(data: pd.DataFrame) -> int:
    """Rows in a group of two or more identical rows, first occurrences included; 0
    without rows or columns."""
    if not (len(data.columns) and len(data)):
        return 0
    return int(data.duplicated(keep=False).sum())


def profile_column(series: pd.Series, *, position: int = 1) -> ColumnProfile:
    """Return the profile of one column."""
    inference, mismatches = infer_with_mismatches(series)
    numeric = dates = top_values = identifier = None
    semantic = inference.semantic_type

    if semantic is SemanticType.IDENTIFIER:
        identifier = identifier_summary(series)
    elif semantic is SemanticType.NUMERIC:
        numeric = numeric_summary(_recognized(series, inference), excluded=_excluded(inference))
    elif semantic is SemanticType.DATE and not inference.ambiguous_date_order:
        dates = date_summary(_recognized(series, inference), excluded=_excluded(inference))
    elif semantic is not SemanticType.EMPTY:
        top_values = top_value_counts(series)

    return ColumnProfile(
        position=position,
        name=str(series.name),
        dtype=str(series.dtype),
        row_count=len(series),
        missing=int(series.isna().sum()),
        distinct=int(series.nunique(dropna=True)),
        semantic=inference,
        numeric=numeric,
        dates=dates,
        top_values=top_values,
        identifier=identifier,
        value_classes=(value_classes(series) if inference.stored_kind is ColumnKind.MIXED else ()),
        recommendation=_recommendation(str(series.name), inference),
        mismatches=mismatches,
    )


# --- Numeric -------------------------------------------------------------------------


def numeric_summary(values: pd.Series, *, excluded: int = 0) -> NumericSummary:
    """Statistics and distribution of the non-missing, finite values of ``values``."""
    present = values.dropna().astype(float)
    finite = present[np.isfinite(present.to_numpy())]
    infinite = len(present) - len(finite)
    if finite.empty:
        return NumericSummary(0, excluded, infinite, None, None, None, None, None, None, None)

    q1, median, q3 = (float(value) for value in finite.quantile([0.25, 0.5, 0.75]))
    integral = bool(np.all(np.mod(finite.to_numpy(), 1) == 0))
    discrete = histogram = focused = focus_unavailable = None
    if integral and finite.nunique() <= DISCRETE_VALUE_LIMIT:
        counts = finite.value_counts().sort_index()
        discrete = tuple(
            ValueCount(int(value), int(count), 100 * int(count) / len(finite))
            for value, count in counts.items()
        )
    else:
        histogram = _histogram(finite.to_numpy())
        focus = focused_range(finite.to_numpy())
        focused, focus_unavailable = (
            (focus, None) if isinstance(focus, FocusedRange) else (None, focus)
        )
    return NumericSummary(
        count=len(finite),
        excluded=excluded,
        infinite=infinite,
        mean=float(finite.mean()),
        std=float(finite.std(ddof=1)) if len(finite) > 1 else None,
        minimum=float(finite.min()),
        q1=q1,
        median=median,
        q3=q3,
        maximum=float(finite.max()),
        histogram=histogram,
        discrete=discrete,
        focused=focused,
        focus_unavailable=focus_unavailable,
    )


def focused_range(values: np.ndarray) -> FocusedRange | str:
    """A histogram of the values between the ``FOCUS_PERCENTILES``, for display only.

    Returns the reason instead when a focused view would not be meaningful: too few
    values, all values equal, equal percentiles, or no values outside the range (the
    view would equal the full range). Values outside are counted, never dropped
    silently, and the input is not changed.
    """
    lower_pct, upper_pct = FOCUS_PERCENTILES
    if len(values) < FOCUS_MIN_VALUES:
        return f"it needs at least {FOCUS_MIN_VALUES} values and this column has {len(values):,}."
    if values.min() == values.max():
        return "all values are equal, so there is no range to focus on."
    lower, upper = (float(value) for value in np.percentile(values, [lower_pct, upper_pct]))
    if not (math.isfinite(lower) and math.isfinite(upper)) or lower >= upper:
        return (
            f"the {_ordinal(lower_pct)} and {_ordinal(upper_pct)} percentiles are equal, so "
            "nearly all values are the same."
        )
    below, above = int((values < lower).sum()), int((values > upper).sum())
    if below + above == 0:
        return (
            f"no values fall outside the {_ordinal(lower_pct)}–{_ordinal(upper_pct)} "
            "percentile range, so it would match the full range."
        )
    inside = values[(values >= lower) & (values <= upper)]
    if inside.min() == inside.max():  # interpolated bounds around one repeated value
        return (
            f"every value between the {_ordinal(lower_pct)} and {_ordinal(upper_pct)} "
            "percentiles is the same, so nearly all values are the same."
        )
    return FocusedRange(
        lower_pct=lower_pct,
        upper_pct=upper_pct,
        lower=lower,
        upper=upper,
        histogram=_histogram(inside, low=lower, high=upper),
        inside=len(inside),
        below=below,
        above=above,
    )


def _ordinal(number: int) -> str:
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10 if number % 100 not in (11, 12, 13) else 0)
    return f"{number}{suffix or 'th'}"


def _histogram(
    values: np.ndarray, *, low: float | None = None, high: float | None = None
) -> Histogram:
    """Freedman–Diaconis bins, at least Sturges' count, at most ``MAX_HISTOGRAM_BINS``.

    The bins span ``low`` to ``high`` (default: the values' minimum and maximum). The
    bin count is computed before any edges are built, so extreme ranges cannot create
    millions of bins.
    """
    low = float(values.min()) if low is None else low
    high = float(values.max()) if high is None else high
    if low == high:
        edges = np.array([low - 0.5, high + 0.5])
    else:
        sturges = math.ceil(math.log2(len(values))) + 1
        q1, q3 = np.percentile(values, [25, 75])
        width = 2 * (q3 - q1) / len(values) ** (1 / 3)
        fd_bins = math.ceil((high - low) / width) if width > 0 else sturges
        bins = max(1, min(MAX_HISTOGRAM_BINS, max(sturges, fd_bins)))
        edges = np.linspace(low, high, bins + 1)
    counts, _ = np.histogram(values, bins=edges)
    return Histogram(tuple(float(edge) for edge in edges), tuple(int(count) for count in counts))


# --- Dates ---------------------------------------------------------------------------


def date_summary(values: pd.Series, *, excluded: int = 0) -> DateSummary:
    """Range and per-period distribution of the non-missing date values."""
    present = pd.to_datetime(values.dropna())
    if present.empty:
        return DateSummary(0, excluded, None, None, 0, "day", ())
    earliest, latest = present.min(), present.max()
    span_days = int((latest.normalize() - earliest.normalize()).days)
    if span_days <= DAILY_SPAN_LIMIT_DAYS:
        granularity = "day"
    elif span_days <= MONTHLY_SPAN_LIMIT_DAYS:
        granularity = "month"
    else:
        granularity = "year"
    freq = _GRANULARITY_FREQ[granularity]
    periods = present.dt.to_period(freq)
    counts = periods.value_counts()
    distribution = tuple(
        PeriodCount(str(period), period.start_time.to_pydatetime(), int(counts.get(period, 0)))
        for period in pd.period_range(periods.min(), periods.max(), freq=freq)
    )
    return DateSummary(
        count=len(present),
        excluded=excluded,
        earliest=earliest.to_pydatetime(),
        latest=latest.to_pydatetime(),
        span_days=span_days,
        granularity=granularity,
        distribution=distribution,
    )


# --- Categories ----------------------------------------------------------------------


def top_value_counts(series: pd.Series, limit: int = TOP_VALUES_LIMIT) -> TopValues:
    """The most frequent non-missing values; ties are ordered by the value's text."""
    counts = series.value_counts(dropna=True)
    non_missing = int(counts.sum())
    if counts.empty:
        return TopValues((), 0, 0)
    return TopValues(
        values=_ranked(counts, limit, non_missing), distinct=len(counts), non_missing=non_missing
    )


def identifier_summary(series: pd.Series, limit: int = TOP_VALUES_LIMIT) -> IdentifierSummary:
    """How often the non-missing identifiers repeat, and the most repeated ones."""
    counts = series.value_counts(dropna=True)
    non_missing = int(counts.sum())
    repeated = counts[counts > 1]
    return IdentifierSummary(
        non_missing=non_missing,
        distinct=len(counts),
        repeated_identifiers=len(repeated),
        repeat_occurrences=int((repeated - 1).sum()),
        top_repeated=_ranked(repeated, limit, non_missing) if len(repeated) else (),
    )


def _ranked(counts: pd.Series, limit: int, total: int) -> tuple[ValueCount, ...]:
    """The ``limit`` largest counts; ties are ordered by the value's text."""
    # Only values that can still make the list need the (slower) tie ordering.
    threshold = counts.sort_values(ascending=False).iloc[min(limit, len(counts)) - 1]
    candidates = sorted(
        counts[counts >= threshold].items(), key=lambda item: (-int(item[1]), str(item[0]))
    )
    return tuple(
        ValueCount(value, int(count), 100 * int(count) / total)
        for value, count in candidates[:limit]
    )


def value_classes(series: pd.Series) -> tuple[ValueCount, ...]:
    """How many values of each kind a mixed column holds, most frequent first."""
    kinds = Counter(_value_kind(value) for value in series.dropna())
    total = sum(kinds.values())
    return tuple(
        ValueCount(kind, count, 100 * count / total)
        for kind, count in sorted(kinds.items(), key=lambda item: (-item[1], item[0]))
    )


def _value_kind(value: object) -> str:
    if isinstance(value, bool | np.bool_):
        return "Boolean"
    if isinstance(value, int | float | np.integer | np.floating):
        return "Number"
    if isinstance(value, datetime | date | time | np.datetime64):
        return "Date/time"
    if isinstance(value, str):
        return "Text"
    return "Other"


# --- Helpers -------------------------------------------------------------------------


def _recognized(series: pd.Series, inference: SemanticInference) -> pd.Series:
    values = recognized_values(series, inference)
    if values is None:  # defensive: callers only ask for confident numeric or date types
        raise ValueError("column has no recognized numeric or date values")
    return values


def _excluded(inference: SemanticInference) -> int:
    return inference.mismatch_count if inference.inferred else 0


def _recommendation(column: str, inference: SemanticInference) -> ConversionRecommendation | None:
    if not inference.inferred:
        return None
    if inference.semantic_type is SemanticType.NUMERIC:
        action = ConversionAction.TO_NUMERIC
    elif inference.semantic_type is SemanticType.DATE and not inference.ambiguous_date_order:
        action = ConversionAction.TO_DATE
    else:
        return None
    return ConversionRecommendation(
        column=column,
        action=action,
        convertible=inference.recognized,
        not_convertible=inference.mismatch_count,
        date_format=inference.date_format,
        date_format_label=inference.date_format_label,
    )


def _type_counts(labels) -> tuple[TypeCount, ...]:
    counts = Counter(labels)
    return tuple(
        TypeCount(label, count)
        for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
