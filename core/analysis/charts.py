"""Visualizations: the chart data of the six chart types.

Pure functions; the input data is only read, never changed. Each chart is computed into
one bounded table (its chart data) that the figure is drawn from, that users see and
export as the chart's underlying data, and that a saved chart keeps, so a historical
figure is drawn again from it exactly, never from current data.

Categories, series, and groups (approved for Milestone 5.6)
- Values are grouped as Group By groups them (``aggregations.group_ids``): missing
  values form one group shown as "(missing)"; true/false never with 1/0. Each row of the
  chart data has a kind column ("value", "missing", or "other"), so a real value written
  "Other" or "(missing)" is never mistaken for a synthetic group; a synthetic label that
  equals a real one gets " [group]" appended, and repeated real labels get " (2)", ….
- Order: by value (largest first; ties and missing values in category order) or in
  category order (as an ascending sort; first appearance when values cannot be ordered).
  Every ordering is a stable sort, so rankings, windows, and series are deterministic.
- Bar and Box show a window of N ranked categories from a start position. The rest are
  either folded into one "Other (k categories)" group, recomputed from their rows (never
  a sum of averages, distinct counts, or quartiles), or left out; either way the number
  left out is reported. Donut keeps 7 slices and folds the rest into Other, so the
  shares always cover the whole denominator. Series: at most 8 (Bar, Line), 3 colours
  (Scatter), Other included, the largest by rows kept.

Existing values (PlotMode.VALUES, v1.0.0; Bar, Line, Donut): the Y column is drawn as
it is, each value copied from its row (type, precision, and missing values unchanged).
Nothing is aggregated: every category (with its series), or every x (with its series),
must be one row, and a repeated key is refused with what to do; no Other is computed
and no series are combined, so categories or series beyond the chart's limits are left
out and reported (a donut of existing values with more than its slices is refused). A
date line draws the dates themselves, never periods.

Measures are Group By measures (the same functions, column types, and missing-value and
precision rules). Line charts on dates use Trend Analysis periods (every period listed,
No data and Partial marked); on numbers, the x values in ascending order, each repeated
value aggregated by the measure. Scatter shows every eligible row (x and y present and
finite) up to 10,000, beyond which a reproducible random sample (fixed seed) is shown
and disclosed. Histograms count finite values in at most 100 automatic or chosen bins
(lower edge included, the last bin also its upper edge; a width giving more than 500
bins is refused). Box statistics: quartiles by linear interpolation (pandas' default;
Excel's QUARTILE.INC), whiskers at the furthest values within 1.5 × IQR of the
quartiles, the values beyond them outliers (at most 1,000 drawn, sampled reproducibly,
with the total reported). Values are kept exactly in the chart data; histogram and box
statistics are computed in floating point.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Final

import numpy as np
import pandas as pd

from core.analysis.aggregations import aggregation_columns, config_problems, group_by, group_ids
from core.analysis.filters import as_datetimes, sort_order
from core.analysis.trends import trend
from core.cleaning.conversion import to_text
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.chart_types import (
    BIN_COUNTS,
    MAX_BINS,
    MAX_DONUT_SLICES,
    MAX_OUTLIER_POINTS,
    MAX_SCATTER_POINTS,
    MAX_SCATTER_SERIES,
    MAX_SERIES,
    MAX_TITLE,
    SAMPLE_SEED,
    WINDOW_SIZES,
    Bins,
    ChartConfig,
    ChartType,
    SortOrder,
    XAxis,
)
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError, CleaningError
from core.common.filter_types import ColumnInfo, SortKey
from core.common.trend_types import COUNTS, TrendConfig

VALUE, MISSING, OTHER = "value", "missing", "other"
MISSING_LABEL: Final = "(missing)"
MAX_AUTO_BINS: Final = BIN_COUNTS[1]
MAX_LINE_POINTS: Final = 20_000  # points of a line chart (all series)
_KEY: Final = "\x00key"
_SERIES: Final = "\x00series"
_NUMBERS: Final = frozenset({ColumnKind.INTEGER, ColumnKind.DECIMAL})
_ADDITIVE: Final = frozenset({AggFunction.ROW_COUNT, AggFunction.NON_NULL_COUNT, AggFunction.SUM})
# Columns of each chart type's chart data (a measure may not take these names).
FIXED_COLUMNS: Final = {
    ChartType.BAR: ("Category", "Category kind", "Series", "Series kind"),
    ChartType.LINE: ("X", "X label", "Status", "Series", "Series kind"),
    ChartType.DONUT: ("Category", "Category kind", "Share (%)"),
}


@dataclass(frozen=True, eq=False)
class ChartOutcome:
    data: pd.DataFrame
    details: dict[str, Any] = field(default_factory=dict)


# --- Validation ----------------------------------------------------------------------


def chart_problems(
    config: ChartConfig, columns: Sequence[ColumnInfo], ambiguous: Sequence[str] = ()
) -> tuple[str, ...]:
    """Why the settings cannot run on columns like these (empty when they can)."""
    infos: dict[str, ColumnInfo] = {}
    for info in columns:
        infos.setdefault(info.name, info)
    duplicated = set(ambiguous)
    kind = config.chart_type
    problems: list[str] = []

    def need(name: str, label: str, kinds: frozenset[ColumnKind] | None, what: str) -> None:
        if not name:
            problems.append(f"Choose the {label.lower()}.")
        elif name in duplicated:
            problems.append(f'{label}: more than one column is named "{name}".')
        elif name not in infos:
            problems.append(f'{label}: "{name}" is not in this input.')
        elif kinds is not None and infos[name].kind not in kinds:
            problems.append(f'{label}: "{name}" holds {infos[name].kind.value} values; {what}.')

    def optional(name: str, label: str) -> None:
        if name:
            need(name, label, None, "")

    dates = frozenset({ColumnKind.DATETIME})
    if kind in (ChartType.BAR, ChartType.DONUT):
        need(config.category, "Category column", None, "")
    if kind is ChartType.BAR:
        optional(config.series, "Series column")
    if kind is ChartType.LINE:
        if config.x_axis is XAxis.DATE:
            need(config.x, "X axis column", dates, "a date axis needs Date/time values")
        else:
            need(
                config.x, "X axis column", _NUMBERS, "a number axis needs Integer or Decimal values"
            )
        optional(config.series, "Series column")
    if kind is ChartType.SCATTER:
        need(config.x, "X axis column", _NUMBERS | dates, "X needs numbers or dates")
        need(config.y, "Y axis column", _NUMBERS, "Y needs Integer or Decimal values")
        optional(config.series, "Colour column")
    if kind in (ChartType.HISTOGRAM, ChartType.BOX):
        need(config.value, "Value column", _NUMBERS, "it needs Integer or Decimal values")
    if kind is ChartType.BOX:
        optional(config.category, "Group column")
    if config.plots_values:
        need(config.y, "Y axis (values)", _NUMBERS, "plotted values need Integer or Decimal values")
        fixed = {name.casefold() for name in FIXED_COLUMNS.get(kind, ())}
        if config.y and config.y.casefold() in fixed:
            problems.append(
                f"Y axis (values): a column named “{config.y}” cannot be plotted as it is, "
                "because the chart data uses that name; rename it with a calculated column."
            )
    elif kind in (ChartType.BAR, ChartType.LINE, ChartType.DONUT):
        problems += _measure_problems(config, columns, ambiguous, infos)
    if kind in (ChartType.BAR, ChartType.BOX):
        low, high = WINDOW_SIZES
        if not low <= config.window <= high:
            problems.append(f"Show {low} to {high} categories at a time.")
        if config.window_start < 0:
            problems.append("The first category shown cannot be before the first.")
    if kind is ChartType.HISTOGRAM:
        if config.bins is Bins.COUNT and not BIN_COUNTS[0] <= config.bin_count <= BIN_COUNTS[1]:
            problems.append(f"Choose {BIN_COUNTS[0]} to {BIN_COUNTS[1]} bins.")
        if config.bins is Bins.WIDTH and _bin_width(config.bin_width) is None:
            problems.append("Enter a bin width: a positive number, for example 10 or 0.5.")
    if len(config.title) > MAX_TITLE:
        problems.append(f"Titles have at most {MAX_TITLE} characters.")
    return tuple(dict.fromkeys(problems))


def _measure_problems(config, columns, ambiguous, infos) -> list[str]:
    measure = config.measure
    if measure is None:
        return ["Choose a measure."]
    found = [
        p.replace("Measure 1: ", "Measure: ")
        for p in config_problems(
            GroupConfig((_KEY,), (measure,)),
            (*columns, ColumnInfo(_KEY, ColumnKind.INTEGER)),
            ambiguous,
        )
        if "Group by" not in p
    ]
    column = infos.get(measure.column) if measure.column else None
    if column is not None and column.kind is ColumnKind.DATETIME and measure.function not in COUNTS:
        found.append(f"Measure: {measure.function.label} of dates is not a number to chart.")
    if config.chart_type is ChartType.DONUT and measure.function not in _ADDITIVE:
        found.append(
            f"Measure: a donut shows shares of a total, so it needs Row count, Non-null count, "
            f"or Sum, not {measure.function.label}."
        )
    fixed = {name.casefold(): name for name in FIXED_COLUMNS.get(config.chart_type, ())}
    if measure.name.casefold() in fixed:
        found.append(
            f"Measure: the name “{measure.name}” is already used by the chart data's "
            f"“{fixed[measure.name.casefold()]}” column."
        )
    return found


def _bin_width(text: str) -> float | None:
    try:
        width = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        return None
    if not width.is_finite() or width <= 0:
        return None
    value = float(width)
    return value if math.isfinite(value) and value > 0 else None


# --- Charts --------------------------------------------------------------------------


def chart_data(data: pd.DataFrame, config: ChartConfig) -> ChartOutcome:
    """The chart data of ``config`` for ``data``.

    Raises ``AnalysisConfigError`` when the settings do not fit the data.
    """
    infos = aggregation_columns(data)
    names = [info.name for info in infos]
    ambiguous = sorted({name for name in names if names.count(name) > 1})
    problems = chart_problems(config, infos, ambiguous)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    reader = _Reader(data, infos)
    if config.plots_values:
        values_build = {
            ChartType.BAR: _values_bar,
            ChartType.LINE: _values_line,
            ChartType.DONUT: _values_donut,
        }[config.chart_type]
        outcome = values_build(reader, config)
        outcome.details.setdefault("input_rows", len(data))
        outcome.details["plot"] = "values"
        return outcome
    build = {
        ChartType.BAR: _bar,
        ChartType.LINE: _line,
        ChartType.SCATTER: _scatter,
        ChartType.HISTOGRAM: _histogram,
        ChartType.BOX: _box,
        ChartType.DONUT: _donut,
    }[config.chart_type]
    outcome = build(reader, config)
    outcome.details.setdefault("input_rows", len(data))
    return outcome


@dataclass(frozen=True, eq=False)
class _Reader:
    data: pd.DataFrame
    infos: tuple[ColumnInfo, ...]

    def column(self, name: str) -> pd.Series:
        position = [info.name for info in self.infos].index(name)
        return self.data.iloc[:, position].reset_index(drop=True)

    def info(self, name: str) -> ColumnInfo:
        return next(info for info in self.infos if info.name == name)


# --- Groups, labels, and windows -----------------------------------------------------


@dataclass(frozen=True, eq=False)
class _Groups:
    ids: np.ndarray  # each row's group
    labels: list[str]  # each group's label (unique)
    kinds: list[str]  # VALUE or MISSING
    order: list[int]  # groups in category order
    unordered: bool


def _groups(series: pd.Series) -> _Groups:
    ids, first = group_ids([series])
    keys = series.iloc[first].reset_index(drop=True)
    missing = np.asarray(keys.isna(), dtype=bool)
    try:
        texts = list(to_text(keys, "labels").astype(object))
    except CleaningError:
        texts = [str(value) for value in keys]
    labels = _unique([str(t) for t, m in zip(texts, missing, strict=True) if not m])
    real = iter(labels)
    taken = {label.casefold() for label in labels}
    full = [_synthetic(MISSING_LABEL, taken) if m else next(real) for m in missing]
    kinds = [MISSING if m else VALUE for m in missing]
    try:
        order = [int(i) for i in sort_order(pd.DataFrame({"k": keys}), [SortKey("k")])]
        unordered = False
    except AnalysisConfigError:
        order, unordered = list(range(len(keys))), len(keys) > 1
    return _Groups(ids, full, kinds, order, unordered)


def _unique(labels: list[str]) -> list[str]:
    """Repeated labels (1 and "1", for example) numbered from the second: "1 (2)"."""
    seen: dict[str, int] = {}
    unique = []
    taken = {label.casefold() for label in labels}
    for label in labels:
        count = seen.get(label.casefold(), 0) + 1
        seen[label.casefold()] = count
        if count == 1:
            unique.append(label)
            continue
        candidate = f"{label} ({count})"
        while candidate.casefold() in taken:
            count += 1
            candidate = f"{label} ({count})"
        taken.add(candidate.casefold())
        unique.append(candidate)
    return unique


def _synthetic(label: str, taken: set[str]) -> str:
    """A label for a group the chart made, never equal to a real value's label."""
    while label.casefold() in taken:
        label += " [group]"
    taken.add(label.casefold())
    return label


def _number(value: object) -> float | None:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    except OverflowError:  # a whole number beyond floating point: infinite (not finite)
        return math.inf if value > 0 else -math.inf
    return None if math.isnan(number) else number


def _ranked(groups: _Groups, values: Sequence[object] | None, by_value: bool) -> list[int]:
    """Groups in category order, or by value (largest first, missing values last)."""
    order = list(groups.order)
    if by_value and values is not None:
        numbers = [_number(values[g]) for g in range(len(groups.labels))]
        order.sort(key=lambda g: (numbers[g] is None, -(numbers[g] or 0.0)))
    return order


@dataclass(frozen=True, eq=False)
class _Selection:
    codes: np.ndarray  # each row's code: 0..k-1 shown, k for Other, -1 left out
    labels: list[str]
    kinds: list[str]
    other_groups: int  # groups in Other
    left_out: int  # groups left out entirely


def _select(groups: _Groups, keep: list[int], *, other: bool) -> _Selection:
    count = len(groups.labels)
    outside = count - len(keep)
    mapping = np.full(count, len(keep) if other and outside else -1, dtype=np.int64)
    mapping[np.asarray(keep, dtype=np.int64)] = np.arange(len(keep), dtype=np.int64)
    labels = [groups.labels[g] for g in keep]
    kinds = [groups.kinds[g] for g in keep]
    if other and outside:
        taken = {label.casefold() for label in groups.labels}
        noun = "category" if outside == 1 else "categories"
        labels.append(_synthetic(f"Other ({outside:,} {noun})", taken))
        kinds.append(OTHER)
    return _Selection(
        codes=mapping[groups.ids] if len(groups.ids) else np.zeros(0, dtype=np.int64),
        labels=labels,
        kinds=kinds,
        other_groups=outside if other else 0,
        left_out=0 if other else outside,
    )


def _measure_values(series_by_name, ids: np.ndarray, count: int, measure: Measure) -> list:
    """The measure of each group (by group number), computed by Group By."""
    frame = {_KEY: ids}
    if measure.column is not None:
        frame[measure.column] = series_by_name(measure.column)
    result = group_by(pd.DataFrame(frame), GroupConfig((_KEY,), (measure,))).data
    values = result.set_index(_KEY)[measure.name].reindex(range(count))
    return [None if pd.isna(v) else v for v in values.to_numpy(dtype=object)]


def _series_selection(reader: _Reader, name: str, rows: np.ndarray, limit: int) -> _Selection:
    """At most ``limit`` series among the charted ``rows``, Other included: the largest by
    rows kept, shown in category order. Rows outside ``rows`` get code -1."""
    groups = _groups(reader.column(name).iloc[rows].reset_index(drop=True))
    sizes = np.bincount(groups.ids, minlength=len(groups.labels))
    by_size = sorted(groups.order, key=lambda g: -sizes[g])  # stable: ties in order
    kept = set(by_size if len(by_size) <= limit else by_size[: limit - 1])
    selection = _select(groups, [g for g in groups.order if g in kept], other=True)
    codes = np.full(len(reader.data), -1, dtype=np.int64)
    codes[rows] = selection.codes
    return _Selection(codes, selection.labels, selection.kinds, selection.other_groups, 0)


def _window(groups: _Groups, ranked: list[int], config: ChartConfig) -> tuple[list[int], int]:
    size = config.window
    last_page = max(0, (len(ranked) - 1) // size * size)
    start = min(config.window_start, last_page)
    return ranked[start : start + size], start


def _window_details(groups, ranked, keep, start, selection) -> dict[str, Any]:
    return {
        "categories": len(ranked),
        "window_start": start,
        "window_end": start + len(keep),
        "other_categories": selection.other_groups,
        "excluded_categories": len(ranked) - len(keep),
        "left_out_categories": selection.left_out,
        "unordered": groups.unordered,
    }


def _measure(config: ChartConfig) -> Measure:
    return config.measure or Measure(AggFunction.ROW_COUNT, None, "Row count")


# --- Bar -----------------------------------------------------------------------------


def _bar(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    measure = _measure(config)
    groups = _groups(reader.column(config.category))
    count = len(groups.labels)
    values = _measure_values(reader.column, groups.ids, count, measure) if count else []
    ranked = _ranked(groups, values, config.sort is SortOrder.VALUE)
    keep, start = _window(groups, ranked, config)
    selection = _select(groups, keep, other=config.include_other)
    rows = np.flatnonzero(selection.codes >= 0)
    frame = {_KEY: selection.codes[rows]}
    by = [_KEY]
    series = None
    if config.series:
        series = _series_selection(reader, config.series, rows, MAX_SERIES)
        frame[_SERIES] = series.codes[rows]
        by.append(_SERIES)
    if measure.column is not None:
        frame[measure.column] = reader.column(measure.column).iloc[rows].reset_index(drop=True)
    grouped = group_by(pd.DataFrame(frame), GroupConfig(tuple(by), (measure,))).data
    codes = grouped[_KEY].to_numpy(dtype=np.int64)
    table = {
        "Category": [selection.labels[c] for c in codes],
        "Category kind": [selection.kinds[c] for c in codes],
    }
    if series is not None:
        scodes = grouped[_SERIES].to_numpy(dtype=np.int64)
        table["Series"] = [series.labels[c] for c in scodes]
        table["Series kind"] = [series.kinds[c] for c in scodes]
    table[measure.name] = grouped[measure.name].reset_index(drop=True)
    details = _window_details(groups, ranked, keep, start, selection)
    details.update(
        charted_rows=len(rows),
        left_out_rows=len(selection.codes) - len(rows),
        series=len(series.labels) if series is not None else 0,
        series_in_other=series.other_groups if series is not None else 0,
        category_order=[*selection.labels],
        series_order=[*series.labels] if series is not None else [],
    )
    return ChartOutcome(_frame(table), details)


def _frame(table: dict) -> pd.DataFrame:
    text = pd.StringDtype(na_value=np.nan)
    columns = {}
    for name, values in table.items():
        if isinstance(values, list) and all(isinstance(v, str) for v in values):
            columns[name] = pd.Series(values, dtype=text)
        else:
            columns[name] = values if isinstance(values, pd.Series) else pd.Series(values)
    return pd.DataFrame(columns)


# --- Donut ---------------------------------------------------------------------------


def _donut(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    measure = _measure(config)
    if measure.function is AggFunction.SUM:
        numbers = reader.column(measure.column)
        negative = int((_float_values(numbers) < 0).sum())
        if negative:
            raise AnalysisConfigError(
                f'Measure: "{measure.column}" has {negative:,} negative '
                f"value{'s' if negative != 1 else ''}; a donut shows shares of a total, so "
                "its values cannot be negative."
            )
    groups = _groups(reader.column(config.category))
    count = len(groups.labels)
    values = _measure_values(reader.column, groups.ids, count, measure) if count else []
    ranked = _ranked(groups, values, by_value=True)
    keep = ranked if count <= MAX_DONUT_SLICES else ranked[: MAX_DONUT_SLICES - 1]
    keep_set = set(keep)
    keep = [g for g in ranked if g in keep_set]
    selection = _select(groups, keep, other=True)
    slices = _measure_values(reader.column, selection.codes, len(selection.labels), measure)
    present = [v for v in slices if v is not None]
    exact = sum((Fraction(v) for v in present), Fraction(0))  # the whole total, exactly
    zero_total = not present or exact == 0
    shares = [None if v is None or zero_total else _share(v, exact) for v in slices]
    try:
        total = float(exact)  # for the details only
    except OverflowError:
        total = None
    table = {
        "Category": selection.labels,
        "Category kind": selection.kinds,
        measure.name: _plain_column(slices),
        "Share (%)": pd.Series([np.nan if s is None else s for s in shares], dtype=np.float64),
    }
    details = {
        "categories": count,
        "other_categories": selection.other_groups,
        "excluded_categories": selection.other_groups,
        "left_out_categories": 0,
        "no_value_categories": sum(v is None for v in slices),
        "zero_total": bool(zero_total),
        "total": total if present else None,
        "unordered": groups.unordered,
        "category_order": [*selection.labels],
    }
    return ChartOutcome(_frame(table), details)


def _share(value: object, total: Fraction) -> float:
    """value / total × 100, computed exactly and rounded once: finite and correct for
    any finite values, even when the total itself is beyond floating point."""
    return float(Fraction(value) * 100 / total)


def _plain_column(values: list) -> pd.Series:
    present = [v for v in values if v is not None]
    whole = all(isinstance(v, int | np.integer) and not isinstance(v, bool) for v in present)
    if present and whole and all(-(2**63) <= int(v) < 2**63 for v in present):
        return pd.Series(pd.array([None if v is None else int(v) for v in values], dtype="Int64"))
    if present and whole:  # beyond 64 bits: exact Python whole numbers
        return pd.Series(values, dtype=object)
    if any(isinstance(v, Decimal) for v in present):
        return pd.Series(values, dtype=object)
    return pd.Series([np.nan if v is None else float(v) for v in values], dtype=np.float64)


# --- Line ----------------------------------------------------------------------------


def _line(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    measure = _measure(config)
    if config.x_axis is XAxis.DATE:
        return _date_line(reader, config, measure)
    x = reader.column(config.x)
    finite = np.isfinite(_float_values(x))
    rows = np.flatnonzero(finite)
    frame = {"\x00x": x.iloc[rows].reset_index(drop=True)}
    by = ["\x00x"]
    series = None
    if config.series:
        series = _series_selection(reader, config.series, rows, MAX_SERIES)
        frame[_SERIES] = series.codes[rows]
        by.append(_SERIES)
    if measure.column is not None:
        frame[measure.column] = reader.column(measure.column).iloc[rows].reset_index(drop=True)
    grouped = group_by(pd.DataFrame(frame), GroupConfig(tuple(by), (measure,))).data
    _check_points(len(grouped), "distinct x values")
    xs = grouped["\x00x"].reset_index(drop=True)
    try:
        labels = list(to_text(xs, "x").astype(object))
    except CleaningError:
        labels = [str(v) for v in xs]
    table: dict = {"X": xs, "X label": labels}
    if series is not None:
        scodes = grouped[_SERIES].to_numpy(dtype=np.int64)
        table["Series"] = [series.labels[c] for c in scodes]
        table["Series kind"] = [series.kinds[c] for c in scodes]
    table[measure.name] = grouped[measure.name].reset_index(drop=True)
    details = {
        "charted_rows": len(rows),
        "excluded_rows": len(x) - len(rows),
        "excluded_reason": "a missing, non-finite, or too large x value",
        "points": len(grouped),
        "series": len(series.labels) if series is not None else 0,
        "series_in_other": series.other_groups if series is not None else 0,
        "series_order": [*series.labels] if series is not None else [],
    }
    return ChartOutcome(_frame(table), details)


def _date_line(reader: _Reader, config: ChartConfig, measure: Measure) -> ChartOutcome:
    settings = TrendConfig(config.x, config.period, (measure,))
    overall = trend(reader.data, settings)
    periods = overall.data
    lines = 1 if not config.series else MAX_SERIES
    _check_points(overall.periods * lines, f"{config.period.value} points")
    table: dict = {"X": [], "X label": [], "Status": []}
    series = None
    if config.series:
        moments = as_datetimes(reader.column(config.x), config.x)
        dated = np.flatnonzero(np.asarray(moments.notna(), dtype=bool))
        series = _series_selection(reader, config.series, dated, MAX_SERIES)
        table.update({"Series": [], "Series kind": []})
    values: list = []
    codes = range(len(series.labels)) if series is not None else [None]
    for code in codes:
        if code is None:
            part = periods
        else:
            rows = np.flatnonzero(series.codes == code)
            subset = trend(reader.data.iloc[rows], settings).data
            part = periods[["Period"]].merge(subset, on="Period", how="left")
        filled = part[measure.name]
        if measure.function in COUNTS:
            filled = filled.fillna(0).astype(np.int64)
        table["X"].extend(periods["Period start"].tolist())
        table["X label"].extend(periods["Period"].tolist())
        table["Status"].extend(periods["Status"].tolist())
        if series is not None:
            table["Series"].extend([series.labels[code]] * len(periods))
            table["Series kind"].extend([series.kinds[code]] * len(periods))
        values.extend(filled.astype(object).tolist())
    dtype = periods["Period start"].dtype
    table["X"] = pd.Series(table["X"], dtype=dtype)
    table[measure.name] = _plain_column([None if pd.isna(v) else v for v in values])
    details = {
        "charted_rows": overall.input_rows - overall.undated_rows,
        "excluded_rows": overall.undated_rows,
        "excluded_reason": "no date",
        "periods": overall.periods,
        "empty_periods": overall.empty_periods,
        "partial_periods": list(overall.partial_periods),
        "zone": overall.zone,
        "series": len(series.labels) if series is not None else 0,
        "series_in_other": series.other_groups if series is not None else 0,
        "series_order": [*series.labels] if series is not None else [],
    }
    return ChartOutcome(_frame(table), details)


def _check_points(points: int, what: str) -> None:
    if points > MAX_LINE_POINTS:
        raise AnalysisConfigError(
            f"This line would have {points:,} {what}, more than {MAX_LINE_POINTS:,}. Choose a "
            "longer period, round the values with a calculated column, or use a Scatter or "
            "Histogram chart."
        )


# --- Existing values (Bar, Line, Donut) ----------------------------------------------


def _refuse_repeats(
    keys: list[pd.Series], what: list[str], noun: tuple[str, str], fix: str
) -> None:
    """Refuse when a key (category, x, with its series) is on more than one row: drawing
    existing values must never combine rows."""
    ids, first = group_ids(keys)
    sizes = np.bincount(ids, minlength=len(first)) if len(ids) else np.zeros(0, dtype=np.int64)
    repeated = np.flatnonzero(sizes > 1)
    if not len(repeated):
        return
    group = int(repeated[0])
    parts = []
    for series, label in zip(keys, what, strict=True):
        value = series.iloc[int(first[group])]
        shown = MISSING_LABEL if pd.isna(value) else str(value)
        parts.append(f"{label} “{shown}”")
    count = len(repeated)
    raise AnalysisConfigError(
        f"Existing values cannot be plotted as they are: {' with '.join(parts)} appears "
        f"{int(sizes[group]):,} times ({count:,} {noun[0] if count == 1 else noun[1]} "
        f"{'appears' if count == 1 else 'appear'} more than once), and plotting them would "
        f"combine rows. {fix}"
    )


_MEASURE_FIX: Final = (
    "Choose “Calculate a measure” (for example Sum or Average) to combine the rows of each "
    "one, or use a source with one row per {what}, such as a Group By result."
)


def _plotted(reader: _Reader, config: ChartConfig, rows: np.ndarray) -> pd.Series:
    """The Y values of ``rows``, exactly as stored (type, precision, missing values)."""
    return reader.column(config.y).iloc[rows].reset_index(drop=True)


def _values_series(reader: _Reader, name: str, rows: np.ndarray) -> tuple[_Selection, int]:
    """At most MAX_SERIES series among ``rows``, in category order, never an Other: the
    rest are left out (code -1) and counted."""
    groups = _groups(reader.column(name).iloc[rows].reset_index(drop=True))
    keep = groups.order[:MAX_SERIES]
    selection = _select(groups, keep, other=False)
    codes = np.full(len(reader.data), -1, dtype=np.int64)
    codes[rows] = selection.codes
    return _Selection(codes, selection.labels, selection.kinds, 0, selection.left_out), (
        len(groups.labels) - len(keep)
    )


def _values_bar(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    category = reader.column(config.category)
    keys, what = [category], ["the category"]
    if config.series:
        keys.append(reader.column(config.series))
        what.append("the series")
    pair = ("category and series pair", "category and series pairs")
    _refuse_repeats(
        keys,
        what,
        pair if config.series else ("category", "categories"),
        _MEASURE_FIX.format(what="category and series" if config.series else "category"),
    )
    groups = _groups(category)
    values = _plotted(reader, config, np.arange(len(category)))
    if config.series:  # ordering only: a category's largest value among its series
        largest = pd.Series(_float_values(values)).groupby(groups.ids).max()
        ranking = [largest.get(g, np.nan) for g in range(len(groups.labels))]
        ranking = [None if pd.isna(v) else v for v in ranking]
    else:
        by_group = [None] * len(groups.labels)
        for row, g in enumerate(groups.ids):
            by_group[g] = values.iloc[row]
        ranking = by_group
    ranked = _ranked(groups, ranking, config.sort is SortOrder.VALUE)
    keep, start = _window(groups, ranked, config)
    selection = _select(groups, keep, other=False)  # never an Other: nothing combined
    rows = np.flatnonzero(selection.codes >= 0)
    series, series_left_out = (None, 0)
    if config.series:
        series, series_left_out = _values_series(reader, config.series, rows)
        rows = rows[series.codes[rows] >= 0]
    order = sorted(
        rows.tolist(),
        key=lambda r: (selection.codes[r], series.codes[r] if series is not None else 0),
    )
    rows = np.asarray(order, dtype=np.int64)
    table = {
        "Category": [selection.labels[selection.codes[r]] for r in rows],
        "Category kind": [selection.kinds[selection.codes[r]] for r in rows],
    }
    if series is not None:
        table["Series"] = [series.labels[series.codes[r]] for r in rows]
        table["Series kind"] = [series.kinds[series.codes[r]] for r in rows]
    table[config.y] = _plotted(reader, config, rows)
    details = _window_details(groups, ranked, keep, start, selection)
    details.update(
        charted_rows=len(rows),
        left_out_rows=len(category) - len(rows),
        series=len(series.labels) if series is not None else 0,
        series_in_other=0,
        series_left_out=series_left_out,
        category_order=[*selection.labels],
        series_order=[*series.labels] if series is not None else [],
    )
    return ChartOutcome(_frame(table), details)


def _values_donut(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    category = reader.column(config.category)
    _refuse_repeats(
        [category],
        ["the category"],
        ("category", "categories"),
        _MEASURE_FIX.format(what="category"),
    )
    numbers = _float_values(reader.column(config.y))
    negative = int((numbers < 0).sum())
    if negative:
        raise AnalysisConfigError(
            f'Y axis (values): "{config.y}" has {negative:,} negative '
            f"value{'s' if negative != 1 else ''}; a donut shows shares of a total, so its "
            "values cannot be negative."
        )
    groups = _groups(category)
    count = len(groups.labels)
    if count > MAX_DONUT_SLICES:
        raise AnalysisConfigError(
            f"A donut of existing values shows at most {MAX_DONUT_SLICES} slices, and this "
            f"input has {count:,} categories; leaving some out would change every share. "
            "Use a Bar chart, or “Calculate a measure” (Sum) to combine the smaller "
            "categories into Other."
        )
    values = _plotted(reader, config, np.arange(len(category)))
    by_group: list = [None] * count
    for row, g in enumerate(groups.ids):
        value = values.iloc[row]
        by_group[g] = None if pd.isna(value) else value
    ranked = _ranked(groups, by_group, by_value=True)
    present = [by_group[g] for g in ranked if by_group[g] is not None]
    exact = sum((Fraction(v) for v in present), Fraction(0))
    zero_total = not present or exact == 0
    rows = [int(np.flatnonzero(groups.ids == g)[0]) for g in ranked]
    plotted = _plotted(reader, config, np.asarray(rows, dtype=np.int64))
    shares = [
        np.nan if by_group[g] is None or zero_total else _share(by_group[g], exact) for g in ranked
    ]
    try:
        total = float(exact)
    except OverflowError:
        total = None
    table = {
        "Category": [groups.labels[g] for g in ranked],
        "Category kind": [groups.kinds[g] for g in ranked],
        config.y: plotted,
        "Share (%)": pd.Series(shares, dtype=np.float64),
    }
    details = {
        "categories": count,
        "other_categories": 0,
        "excluded_categories": 0,
        "left_out_categories": 0,
        "no_value_categories": sum(by_group[g] is None for g in ranked),
        "zero_total": bool(zero_total),
        "total": total if present else None,
        "unordered": groups.unordered,
        "category_order": [groups.labels[g] for g in ranked],
    }
    return ChartOutcome(_frame(table), details)


def _values_line(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    x = reader.column(config.x)
    dated = config.x_axis is XAxis.DATE
    if dated:
        moments = as_datetimes(x, config.x)
        usable = np.asarray(moments.notna(), dtype=bool)
        reason = "no date"
    else:
        usable = np.isfinite(_float_values(x))
        reason = "a missing, non-finite, or too large x value"
    rows = np.flatnonzero(usable)
    keys = [x.iloc[rows].reset_index(drop=True)]
    what = ["x"]
    if config.series:
        keys.append(reader.column(config.series).iloc[rows].reset_index(drop=True))
        what.append("the series")
    _refuse_repeats(
        keys,
        what,
        ("x and series pair", "x and series pairs") if config.series else ("x value", "x values"),
        _MEASURE_FIX.format(what="x value" + (" and series" if config.series else "")),
    )
    series, series_left_out = (None, 0)
    if config.series:
        series, series_left_out = _values_series(reader, config.series, rows)
        rows = rows[series.codes[rows] >= 0]
    _check_points(len(rows), "points")
    ordered_x = (moments if dated else x).iloc[rows].reset_index(drop=True)
    position = sort_order(pd.DataFrame({"x": ordered_x}), [SortKey("x")])
    order = [int(rows[i]) for i in position]
    if series is not None:  # by series (in order), then by x: one line per series
        rank = {row: i for i, row in enumerate(order)}
        order.sort(key=lambda r: (series.codes[r], rank[r]))
    rows = np.asarray(order, dtype=np.int64)
    xs = (moments if dated else x).iloc[rows].reset_index(drop=True)
    try:
        labels = list(to_text(xs, "x").astype(object))
    except CleaningError:
        labels = [str(v) for v in xs]
    table: dict = {"X": xs, "X label": labels}
    if series is not None:
        table["Series"] = [series.labels[series.codes[r]] for r in rows]
        table["Series kind"] = [series.kinds[series.codes[r]] for r in rows]
    table[config.y] = _plotted(reader, config, rows)
    details = {
        "charted_rows": len(rows),
        "excluded_rows": int((~usable).sum()),
        "excluded_reason": reason,
        "points": len(rows),
        "series": len(series.labels) if series is not None else 0,
        "series_in_other": 0,
        "series_left_out": series_left_out,
        "series_order": [*series.labels] if series is not None else [],
    }
    if dated:
        zone = getattr(xs.dtype, "tz", None)
        details["zone"] = str(zone) if zone is not None else None
    return ChartOutcome(_frame(table), details)


# --- Scatter -------------------------------------------------------------------------


def _scatter(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    x, y = reader.column(config.x), reader.column(config.y)
    x_info = reader.info(config.x)
    if x_info.kind is ColumnKind.DATETIME:
        try:
            x = as_datetimes(x, config.x)
        except AnalysisConfigError as error:
            raise AnalysisConfigError(
                f'"{config.x}" mixes time zones or holds values that are not dates.'
            ) from error
        x_ok = np.asarray(x.notna(), dtype=bool)
    else:
        x_ok = np.isfinite(_float_values(x))
    y_ok = np.isfinite(_float_values(y))
    eligible = np.flatnonzero(x_ok & y_ok)
    sampled = len(eligible) > MAX_SCATTER_POINTS
    if sampled:
        rng = np.random.default_rng(SAMPLE_SEED)
        shown = np.sort(rng.choice(eligible, MAX_SCATTER_POINTS, replace=False))
    else:
        shown = eligible
    table: dict = {
        "Row": pd.Series(shown + 1, dtype=np.int64),  # position in the input, from 1
        "X": x.iloc[shown].reset_index(drop=True),
        "Y": y.iloc[shown].reset_index(drop=True),
    }
    colours = None
    if config.series:
        colours = _series_selection(reader, config.series, eligible, MAX_SCATTER_SERIES)
        codes = colours.codes[shown]
        table["Color"] = [colours.labels[c] for c in codes]
        table["Color kind"] = [colours.kinds[c] for c in codes]
    details = {
        "eligible_rows": len(eligible),
        "excluded_rows": len(x) - len(eligible),
        "excluded_reason": "a missing, non-finite, or too large x or y value",
        "shown_points": len(shown),
        "sampled": bool(sampled),
        "seed": SAMPLE_SEED,
        "series": len(colours.labels) if colours is not None else 0,
        "series_in_other": colours.other_groups if colours is not None else 0,
        "series_order": [*colours.labels] if colours is not None else [],
    }
    return ChartOutcome(_frame(table), details)


def _float_values(series: pd.Series) -> np.ndarray:
    """The column as floats, NaN where missing (object columns value by value)."""
    dtype = series.dtype
    if (
        dtype is not np.dtype(object)
        and pd.api.types.is_numeric_dtype(dtype)
        and not pd.api.types.is_bool_dtype(dtype)
    ):
        return series.to_numpy(dtype=np.float64, na_value=np.nan)
    return np.array(
        [np.nan if _number(v) is None else _number(v) for v in series], dtype=np.float64
    )


def _finite(value: object) -> bool:
    number = _number(value)
    return number is not None and math.isfinite(number)


def _floats(series: pd.Series) -> tuple[np.ndarray, int]:
    """The finite values as floats, and how many values were missing or not finite."""
    numbers = _float_values(series)
    finite = np.isfinite(numbers)
    return numbers[finite], int((~finite).sum())


# --- Histogram -----------------------------------------------------------------------


def _histogram(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    values, excluded = _floats(reader.column(config.value))
    edges = _edges(values, config)
    counts = np.histogram(values, bins=edges)[0] if len(values) else np.zeros(0, dtype=np.int64)
    if len(values) and len(edges) == 2 and edges[0] == edges[1]:
        counts = np.array([len(values)])  # one value repeated: one bin holding it
    lowers, uppers = edges[:-1], edges[1:]
    last = len(lowers) - 1
    labels = [
        f"[{_text(lo)}, {_text(hi)}{']' if i == last else ')'}"
        for i, (lo, hi) in enumerate(zip(lowers, uppers, strict=True))
    ]
    total = int(counts.sum())
    table = {
        "Bin": labels,
        "Lower": pd.Series(lowers, dtype=np.float64),
        "Upper": pd.Series(uppers, dtype=np.float64),
        "Count": pd.Series(counts.astype(np.int64)),
        "Share (%)": pd.Series(counts / total * 100 if total else np.zeros(len(counts))),
    }
    details = {
        "charted_rows": len(values),
        "excluded_rows": excluded,
        "excluded_reason": "a missing, non-finite, or too large value",
        "bins": len(labels),
        "constant": bool(len(values) and values.min() == values.max()),
    }
    return ChartOutcome(_frame(table), details)


def _edges(values: np.ndarray, config: ChartConfig) -> np.ndarray:
    if not len(values):
        return np.zeros(0, dtype=np.float64)
    low, high = float(values.min()), float(values.max())
    if low == high:
        return np.array([low, high])
    if config.bins is Bins.WIDTH:
        width = _bin_width(config.bin_width)
        start = math.floor(low / width) * width
        count = max(1, math.ceil((high - start) / width))
        if start + count * width <= high:
            count += 1
        if count > MAX_BINS:
            raise AnalysisConfigError(
                f"A bin width of {config.bin_width.strip()} gives {count:,} bins, more than "
                f"{MAX_BINS:,}; choose a wider bin."
            )
        return start + width * np.arange(count + 1, dtype=np.float64)
    if config.bins is Bins.COUNT:
        count = config.bin_count
    else:  # Sturges or Freedman–Diaconis, whichever gives more bins, at most 100
        n = len(values)
        sturges = math.ceil(math.log2(n)) + 1
        q1, q3 = np.quantile(values, [0.25, 0.75])
        width = 2 * (q3 - q1) / n ** (1 / 3)
        fd = math.ceil((high - low) / width) if width > 0 else 1
        count = min(MAX_AUTO_BINS, max(sturges, fd, 1))
    return np.linspace(low, high, count + 1)


def _text(value: float) -> str:
    return f"{value:,.6g}"


# --- Box -----------------------------------------------------------------------------


_STATS: Final = (
    "Count",
    "Minimum",
    "Q1",
    "Median",
    "Q3",
    "Maximum",
    "Lower whisker",
    "Upper whisker",
    "Mean",
    "Outliers",
)


def _box(reader: _Reader, config: ChartConfig) -> ChartOutcome:
    raw = reader.column(config.value)
    numbers = _float_values(raw)
    finite = np.isfinite(numbers)
    excluded = int((~finite).sum())
    if config.category:
        groups = _groups(reader.column(config.category))
        count = len(groups.labels)
        by_group = pd.Series(numbers[finite]).groupby(groups.ids[finite]).median()
        medians = [None if pd.isna(m) else float(m) for m in by_group.reindex(range(count))]
        ranked = _ranked(groups, medians, config.sort is SortOrder.VALUE)
        keep, start = _window(groups, ranked, config)
        selection = _select(groups, keep, other=config.include_other)
        window = _window_details(groups, ranked, keep, start, selection)
    else:
        selection = _Selection(np.zeros(len(numbers), dtype=np.int64), ["All rows"], [VALUE], 0, 0)
        window = {}
    rows: list[dict] = []
    outliers: list[tuple[int, int, float]] = []  # (position, code, value)
    for code, label in enumerate(selection.labels):
        members = np.flatnonzero((selection.codes == code) & finite)
        part = numbers[members]
        stats = _statistics(part)
        rows.append(
            {
                "Group": label,
                "Group kind": selection.kinds[code],
                "Row type": "Statistics",
                **stats,
                "Value": np.nan,
            }
        )
        if len(part):
            beyond = (part < stats["Lower whisker"]) | (part > stats["Upper whisker"])
            outliers += [
                (int(p), code, float(v)) for p, v in zip(members[beyond], part[beyond], strict=True)
            ]
    total = len(outliers)
    if total > MAX_OUTLIER_POINTS:
        rng = np.random.default_rng(SAMPLE_SEED)
        chosen = np.sort(rng.choice(total, MAX_OUTLIER_POINTS, replace=False))
        outliers = [outliers[i] for i in chosen]
    outliers.sort()
    for _, code, value in outliers:
        rows.append(
            {
                "Group": selection.labels[code],
                "Group kind": selection.kinds[code],
                "Row type": "Outlier",
                **{name: np.nan for name in _STATS},
                "Value": value,
            }
        )
    frame = pd.DataFrame(rows, columns=["Group", "Group kind", "Row type", *_STATS, "Value"])
    text = pd.StringDtype(na_value=np.nan)
    for name in ("Group", "Group kind", "Row type"):
        frame[name] = frame[name].astype(text)
    for name in ("Count", "Outliers"):
        frame[name] = frame[name].astype("Int64")
    details = {
        **window,
        "charted_rows": int((finite & (selection.codes >= 0)).sum()),
        "left_out_rows": int((finite & (selection.codes < 0)).sum()),
        "excluded_rows": excluded,
        "excluded_reason": "a missing, non-finite, or too large value",
        "outliers_total": total,
        "outliers_shown": len(outliers),
        "category_order": [*selection.labels],
    }
    return ChartOutcome(frame, details)


def _statistics(values: np.ndarray) -> dict[str, float]:
    if not len(values):
        return {name: (0 if name in ("Count", "Outliers") else np.nan) for name in _STATS}
    q1, median, q3 = np.quantile(values, [0.25, 0.5, 0.75])  # linear interpolation
    reach = 1.5 * (q3 - q1)
    inside = values[(values >= q1 - reach) & (values <= q3 + reach)]
    lower, upper = float(inside.min()), float(inside.max())
    return {
        "Count": len(values),
        "Minimum": float(values.min()),
        "Q1": float(q1),
        "Median": float(median),
        "Q3": float(q3),
        "Maximum": float(values.max()),
        "Lower whisker": lower,
        "Upper whisker": upper,
        "Mean": float(values.mean()),
        "Outliers": int(((values < lower) | (values > upper)).sum()),
    }
