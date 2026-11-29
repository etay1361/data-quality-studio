"""Trend Analysis: measures per calendar period, with changes and moving averages.

Pure functions; the input data is only read, never changed. Measures are computed by
Group By (``core.analysis.aggregations.group_by``) on a period number, so every
function, its accepted column types, and its missing-value and precision rules are
exactly those of Group By & Aggregations.

Periods (approved for Milestone 5.5)
- Periods follow the calendar of the date column's own time zone (a column mixing
  zones is refused; dates without a time are midnight). Day: a calendar date. Week: an
  ISO week, Monday to Sunday, labelled with its ISO year and number ("2025-W01" can
  start on 30 December 2024). Month: "2024-03". Quarter: January to March is Q1
  ("2024-Q1"). Year: "2024".
- ``Period start`` is the first moment of the period: local midnight of its first day
  in the column's zone (kept), or the first moment after midnight when midnight does
  not exist there (a daylight-saving change at midnight).
- Every period from the first dated row's to the last's is a row, in order: periods no
  dated row falls in are kept with status "No data" (counts 0; other measures missing,
  never 0). Rows without a date are in no period; they are counted and reported.
- The first and last periods are "Partial" when the data begins after the first's
  first day or ends before the last's last day (calendar days in the zone): the data may
  not hold the whole period. Days are never partial. Partial periods keep their values;
  changes and moving averages that include them are computed and the status says so.

Derived results (for measures that are numbers: not Minimum or Maximum of dates)
- Change: the value minus the previous period's value. Percentage change: that change
  divided by the absolute value of the previous period's value, times 100, so a rise is
  positive whatever the sign of the base. Missing when either value is missing; the
  percentage is missing when the previous value is 0 (a zero denominator, counted). The
  first period has no previous one.
- Moving average over N periods: the mean of this period's value and the N - 1 before
  it (trailing). Missing until N periods exist, and whenever a value in the window is
  missing (a "No data" period's count is 0, a value; its sum is missing).
- Precision: changes of whole numbers are exact; of exact decimals exact; percentages
  and averages of exact decimals use 28 significant digits; everything else floating
  point (averages of whole numbers are decimals).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal
from fractions import Fraction
from typing import Final

import numpy as np
import pandas as pd

from core.analysis.aggregations import aggregation_columns, config_problems, group_by
from core.analysis.filters import as_datetimes
from core.common.aggregation_types import GroupConfig, Measure
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError
from core.common.filter_types import ColumnInfo
from core.common.trend_types import (
    COUNTS,
    FIXED_COLUMNS,
    MAX_PERIODS,
    PERIOD_COLUMN,
    START_COLUMN,
    STATUS_COLUMN,
    Period,
    PeriodStatus,
    TrendConfig,
    average_name,
    change_name,
    percent_name,
)

_KEY: Final = "\x00period"  # the period number while grouping (never a user's column)
_EXACT: Final = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)
_ROUNDED: Final = Context(prec=28)
_TEXT: Final = pd.StringDtype(na_value=np.nan)
_FLOAT_LIMIT: Final = 2**1023  # whole numbers from here on may not fit floating point


@dataclass(frozen=True, eq=False)
class TrendOutcome:
    data: pd.DataFrame
    input_rows: int
    undated_rows: int  # rows whose date is missing (in no period)
    periods: int
    empty_periods: int  # "No data"
    partial_periods: tuple[str, ...]  # labels
    zero_denominators: int  # percentage changes missing because the base was 0
    zone: str | None


# --- Validation ----------------------------------------------------------------------


def is_numeric_measure(measure: Measure, infos: dict[str, ColumnInfo]) -> bool:
    """Whether a measure's values are numbers (changes and averages apply)."""
    if measure.function in COUNTS:
        return True
    info = infos.get(measure.column)
    return info is not None and info.kind is not ColumnKind.DATETIME


def trend_problems(
    config: TrendConfig, columns: Sequence[ColumnInfo], ambiguous: Sequence[str] = ()
) -> tuple[str, ...]:
    """Why the settings cannot run on columns like these (empty when they can)."""
    infos: dict[str, ColumnInfo] = {}
    for info in columns:
        infos.setdefault(info.name, info)
    problems: list[str] = []
    column = config.date_column
    if not column:
        problems.append("Choose the date column.")
    elif column in set(ambiguous):
        problems.append(f'Date column: more than one column is named "{column}".')
    elif column not in infos:
        problems.append(f'Date column: "{column}" is not in this input.')
    elif infos[column].kind is not ColumnKind.DATETIME:
        problems.append(
            f'Date column: "{column}" holds {infos[column].kind.value} values, not dates. '
            "Convert its type on the Cleaning page first."
        )
    grouping = GroupConfig((_KEY,), config.measures)
    keyed = (*columns, ColumnInfo(_KEY, ColumnKind.INTEGER))
    problems += [p for p in config_problems(grouping, keyed, ambiguous) if "Group by" not in p]
    numeric = {m.name: is_numeric_measure(m, infos) for m in config.measures}
    fixed = {name.casefold(): name for name in FIXED_COLUMNS}
    seen = dict(fixed)
    for name in (m.name for m in config.measures):  # duplicates among them: Group By's check
        if name.casefold() in fixed:
            problems.append(_clash(name, fixed[name.casefold()]))
        seen.setdefault(name.casefold(), name)
    for name in config.derived_names(numeric):
        folded = name.casefold()
        if folded in seen:
            problems.append(_clash(name, seen[folded]))
        seen.setdefault(folded, name)
    return tuple(dict.fromkeys(problems))


def _clash(name: str, other: str) -> str:
    return (
        f"The output name “{name}” is already used by “{other}” (names are compared ignoring case)."
    )


# --- Trends --------------------------------------------------------------------------


def trend(data: pd.DataFrame, config: TrendConfig) -> TrendOutcome:
    """One row per period with the measures and the derived results.

    Raises ``AnalysisConfigError`` when the settings do not fit the data.
    """
    infos = aggregation_columns(data)
    names = [info.name for info in infos]
    ambiguous = sorted({name for name in names if names.count(name) > 1})
    problems = trend_problems(config, infos, ambiguous)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    positions = {name: index for index, name in enumerate(names)}
    by_name = {info.name: info for info in infos}
    try:
        moments = as_datetimes(data.iloc[:, positions[config.date_column]], config.date_column)
    except AnalysisConfigError as error:
        raise AnalysisConfigError(
            f'"{config.date_column}" mixes dates with and without a time zone, or dates in '
            "different time zones, or holds values that are not dates; it cannot be "
            "divided into periods."
        ) from error
    zone = moments.dt.tz
    local = (moments.dt.tz_localize(None) if zone is not None else moments).to_numpy()
    unit = np.datetime_data(local.dtype)[0]
    dated = ~np.isnat(local)
    days = local[dated].astype("datetime64[D]").astype(np.int64)
    numbers = _period_numbers(days, config.period)

    used = list(dict.fromkeys(m.column for m in config.measures if m.column is not None))
    rows = np.flatnonzero(dated)
    frame = pd.DataFrame(
        {
            _KEY: numbers,
            **{name: _subset(data, rows, positions[name], by_name[name]) for name in used},
        }
    )
    grouped = group_by(frame, GroupConfig((_KEY,), config.measures)).data
    if len(numbers):
        first, last = int(numbers.min()), int(numbers.max())
        count = last - first + 1
        if count > MAX_PERIODS:
            raise AnalysisConfigError(
                f"These dates span {count:,} {config.period.value}s, more than "
                f"{MAX_PERIODS:,}; choose a longer period."
            )
        full = np.arange(first, last + 1, dtype=np.int64)
        per_period = np.bincount(numbers - first, minlength=count)
    else:
        full, per_period = np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)

    starts = _start_days(full, config.period)
    ends = _start_days(full + 1, config.period) - 1
    labels = _labels(full, starts, config.period)
    status = np.where(per_period == 0, PeriodStatus.NO_DATA.value, PeriodStatus.COMPLETE.value)
    partial: list[str] = []
    if len(full) and config.period is not Period.DAY:
        if days.min() > starts[0]:
            status[0] = PeriodStatus.PARTIAL.value
        if days.max() < ends[-1]:
            status[-1] = PeriodStatus.PARTIAL.value
        partial = [str(labels[i]) for i in sorted({0, len(full) - 1}) if status[i] == "Partial"]

    columns: dict[str, pd.Series] = {
        PERIOD_COLUMN: pd.Series(labels, dtype=_TEXT),
        START_COLUMN: _period_starts(starts, unit, zone),
        STATUS_COLUMN: pd.Series(status, dtype=_TEXT),
    }
    indexed = grouped.set_index(_KEY)
    zero_denominators = 0
    for measure in config.measures:
        values = _filled(indexed[measure.name], full, measure.function in COUNTS)
        columns[measure.name] = values
        if not is_numeric_measure(measure, by_name):
            continue
        if config.changes:
            change, percent, zeros = _changes(values)
            columns[change_name(measure.name)] = change
            columns[percent_name(measure.name)] = percent
            zero_denominators += zeros
        if config.window:
            columns[average_name(measure.name, config.window)] = _moving_average(
                values, config.window
            )
    result = pd.DataFrame(columns)
    return TrendOutcome(
        data=result,
        input_rows=len(data),
        undated_rows=int((~dated).sum()),
        periods=len(full),
        empty_periods=int((per_period == 0).sum()),
        partial_periods=tuple(partial),
        zero_denominators=zero_denominators,
        zone=None if zone is None else str(zone),
    )


def _subset(data: pd.DataFrame, rows: np.ndarray, position: int, info: ColumnInfo) -> pd.Series:
    """The column's dated rows. An object column with no value left keeps the number or
    date type it has in the input, so its measures are missing rather than refused."""
    values = data.iloc[rows, position].reset_index(drop=True)
    if values.dtype != object or not values.isna().all():
        return values
    if info.kind in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        return pd.Series(np.full(len(values), np.nan), dtype=np.float64)
    if info.kind is ColumnKind.DATETIME:
        dtype = f"datetime64[us, {info.timezone}]" if info.timezone else "datetime64[us]"
        return pd.Series(pd.NaT, index=range(len(values)), dtype=dtype)
    return values


# --- Calendar ------------------------------------------------------------------------


def _months(days: np.ndarray) -> np.ndarray:
    return days.astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)


def _period_numbers(days: np.ndarray, period: Period) -> np.ndarray:
    """Each calendar day's period number (consecutive periods differ by one)."""
    if period is Period.DAY:
        return days.copy()
    if period is Period.WEEK:
        return (days - 4) // 7  # 1970-01-05 was a Monday; floor division keeps order
    if period is Period.MONTH:
        return _months(days)
    if period is Period.QUARTER:
        return _months(days) // 3
    return days.astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64)


def _start_days(numbers: np.ndarray, period: Period) -> np.ndarray:
    """The first calendar day (days since 1970-01-01) of each period number."""
    if period is Period.DAY:
        return numbers.copy()
    if period is Period.WEEK:
        return numbers * 7 + 4
    if period is Period.YEAR:
        return numbers.astype("datetime64[Y]").astype("datetime64[D]").astype(np.int64)
    months = numbers * 3 if period is Period.QUARTER else numbers
    return months.astype("datetime64[M]").astype("datetime64[D]").astype(np.int64)


def _labels(numbers: np.ndarray, starts: np.ndarray, period: Period) -> list[str]:
    if not len(numbers):
        return []
    if period is Period.DAY:
        return list(np.datetime_as_string(starts.astype("datetime64[D]")))
    if period is Period.WEEK:
        calendar = pd.DatetimeIndex(starts.astype("datetime64[D]")).isocalendar()
        return [f"{y:04d}-W{w:02d}" for y, w in zip(calendar.year, calendar.week, strict=True)]
    if period is Period.MONTH:
        return list(np.datetime_as_string(numbers.astype("datetime64[M]")))
    if period is Period.QUARTER:
        return [f"{(q * 3) // 12 + 1970:04d}-Q{q % 4 + 1}" for q in numbers.tolist()]
    return [f"{y + 1970:04d}" for y in numbers.tolist()]


def _period_starts(starts: np.ndarray, unit: str, zone: object) -> pd.Series:
    naive = pd.Series(starts.astype("datetime64[D]").astype(f"datetime64[{unit}]"))
    if zone is None:
        return naive
    earlier = np.ones(len(naive), dtype=bool)
    return naive.dt.tz_localize(zone, ambiguous=earlier, nonexistent="shift_forward")


# --- Measures and derived results ----------------------------------------------------


def _filled(values: pd.Series, full: np.ndarray, count: bool) -> pd.Series:
    """The measure for every period: counts 0 where no row falls, others missing."""
    reindexed = values.reindex(full)
    if count:
        return pd.Series(reindexed.fillna(0).to_numpy(dtype=np.int64))
    if reindexed.dtype == object:
        return pd.Series(
            [None if pd.isna(v) else v for v in reindexed.to_numpy(dtype=object)], dtype=object
        )
    return reindexed.reset_index(drop=True)


def _plain(value: object) -> object:
    if value is None or value is pd.NA or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if math.isnan(value) else float(value)
    return value


def _kind(values: list) -> str:
    present = [v for v in values if v is not None]
    if any(isinstance(v, Decimal) for v in present):
        return "decimal"
    if any(isinstance(v, float) for v in present):
        return "float"
    return "integer"


def _changes(series: pd.Series) -> tuple[pd.Series, pd.Series, int]:
    values = [_plain(v) for v in series.to_numpy(dtype=object)]
    kind = _kind(values)
    if all(v is None for v in values) and not pd.api.types.is_integer_dtype(series.dtype):
        kind = "float"  # no value to tell: the measure's type decides
    changes: list = [None]
    percents: list = [None]
    zeros = 0
    for previous, current in zip(values, values[1:], strict=False):
        if previous is None or current is None:
            changes.append(None)
            percents.append(None)
            continue
        if kind == "decimal":
            difference = _EXACT.subtract(Decimal(current), Decimal(previous))
            changes.append(difference)
            if previous == 0:
                zeros += 1
                percents.append(None)
            else:
                base = _EXACT.abs(Decimal(previous))
                percents.append(_ROUNDED.multiply(_ROUNDED.divide(difference, base), Decimal(100)))
            continue
        if not (_finite(current) and _finite(previous)):
            changes.append(None)  # an infinite value: no finite change
            percents.append(None)
            continue
        # The change and the percentage are each computed exactly (as fractions) and
        # rounded once, so neither overflows on the way to a representable result.
        exact = Fraction(current) - Fraction(previous)
        changes.append(int(exact) if kind == "integer" else _rounded(exact))
        if previous == 0:
            zeros += 1
            percents.append(None)
        else:
            percents.append(_rounded(exact * 100 / abs(Fraction(previous))))
    changes = changes[: len(values)]
    percents = percents[: len(values)]
    return (
        _column(changes, kind),
        _column(percents, "decimal" if kind == "decimal" else "float"),
        zeros,
    )


def _moving_average(series: pd.Series, window: int) -> pd.Series:
    values = [_plain(v) for v in series.to_numpy(dtype=object)]
    beyond = any(isinstance(v, int) and abs(v) >= _FLOAT_LIMIT for v in values if v is not None)
    if _kind(values) != "decimal" and not beyond:
        floats = pd.Series([np.nan if v is None else float(v) for v in values], dtype=np.float64)
        averages = floats.rolling(window, min_periods=window).mean()
        large = any(isinstance(v, int) and abs(v) > 2**53 for v in values if v is not None)
        for end in range(len(values)):  # exactly where floating point would be wrong
            if large or (averages[end] == averages[end] and not math.isfinite(averages[end])):
                part = values[max(0, end - window + 1) : end + 1]
                complete = len(part) == window and all(v is not None for v in part)
                finite = complete and all(_finite(v) for v in part)
                averages[end] = (
                    _rounded(sum(Fraction(v) for v in part) / window) if finite else None
                )
        return averages.astype(np.float64).where(np.isfinite(averages.astype(np.float64)))
    averages: list = []
    for end in range(len(values)):
        part = values[max(0, end - window + 1) : end + 1]
        if len(part) < window or any(v is None for v in part):
            averages.append(None)
        else:
            total = Decimal(0)
            for value in part:  # the window's sum exactly, then one 28-digit division
                total = _EXACT.add(total, Decimal(value))
            averages.append(_ROUNDED.divide(total, Decimal(window)))
    return _column(averages, "decimal")


def _finite(value: object) -> bool:
    """Whether a number is finite (whole numbers always are, whatever their size)."""
    return not isinstance(value, float) or math.isfinite(value)


def _rounded(value: Fraction) -> float | None:
    """An exact value rounded once to floating point; None (missing) beyond its range."""
    try:
        return float(value)
    except OverflowError:
        return None


def _column(values: list, kind: str) -> pd.Series:
    present = [v for v in values if v is not None]
    if kind == "integer" and all(-(2**63) <= v < 2**63 for v in present):
        return pd.Series(pd.array(values, dtype="Int64"))
    if kind == "float" or not present:
        return pd.Series([np.nan if v is None else float(v) for v in values], dtype=np.float64)
    return pd.Series(values, dtype=object)
