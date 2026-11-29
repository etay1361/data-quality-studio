"""Group By & Aggregations: one row per group, one column per measure.

Pure functions; the input data is only read, never changed.

Groups (approved conventions, Milestone 5.3):
- A group is a combination of grouping-column values. Missing values form their own
  group (they are never dropped), and all missing markers (None, NaN, NaT, NA) are the
  same missing value. In a column holding different kinds of values, true/false values
  never share a group with the numbers 1 and 0; equal numbers do (1 and 1.0).
- Groups are listed in order of their grouping values, like Filters & Sorting's
  ascending sort (missing last; text ignoring case, then case-sensitive). Values that
  cannot be ordered keep the order in which the groups first appear, and the result
  says so. Grouping values are shown as stored (their first occurrence in the group).

Measures (missing cells are skipped by every function except Row count):
- Row count: rows in the group, missing cells included. Non-null count: cells with a
  value. Distinct count: different non-missing values (exact: case and spaces count;
  equal numbers are one value; true/false never equal 1/0).
- Sum, Average, Median, Standard deviation, Minimum, Maximum: of the values present. A
  group with no value gives a missing result, never 0 (a sum of nothing is not zero).
- Standard deviation is the sample standard deviation (divisor n - 1, as Excel's
  STDEV.S); with fewer than two values it is missing.
- Precision: whole numbers are summed exactly (no overflow: a sum beyond 64 bits keeps
  every digit); exact decimals (``Decimal`` values) stay exact for Sum, Minimum, Maximum,
  and Median, and Average and Standard deviation use 28 significant digits; floating-
  point columns use floating point. Averages, medians, and standard deviations of whole
  numbers are decimals. Minimum and Maximum of dates keep their time zone.
"""

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal
from fractions import Fraction
from typing import Final

import numpy as np
import pandas as pd

from core.analysis.filters import as_datetimes, column_infos, sort_order
from core.common.aggregation_types import (
    FUNCTIONS,
    MAX_OUTPUT_NAME,
    AggFunction,
    GroupConfig,
    Measure,
)
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError
from core.common.filter_types import ColumnInfo, SortKey

_SAFE_INT_SUM: Final = float(2**62)
_EXACT_INT_FLOAT: Final = float(
    2**53
)  # whole numbers floating point holds exactly  # below this, an int64 sum cannot have overflowed
_MISSING_KEY: Final = object()
_EXACT_CONTEXT: Final = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)


@dataclass(frozen=True, eq=False)
class GroupOutcome:
    data: pd.DataFrame
    input_rows: int
    groups: int
    unordered: bool  # True when groups keep their first-appearance order


# --- Columns and validation ----------------------------------------------------------


def aggregation_columns(data: pd.DataFrame) -> tuple[ColumnInfo, ...]:
    """Every column's name and stored type for aggregation, in order.

    As for filtering (``column_infos``), except that a column with no value (no rows, or
    only missing cells) keeps the type it is stored as when that is a number, text, or
    date type (with its time zone), so an empty input can be aggregated like a full one
    (its sums are missing).
    """
    infos = []
    for position, info in enumerate(column_infos(data)):
        if info.kind is ColumnKind.EMPTY:
            dtype = data.iloc[:, position].dtype
            if pd.api.types.is_bool_dtype(dtype):
                kind = ColumnKind.BOOLEAN
            elif pd.api.types.is_integer_dtype(dtype):
                kind = ColumnKind.INTEGER
            elif pd.api.types.is_float_dtype(dtype):
                kind = ColumnKind.DECIMAL
            elif pd.api.types.is_datetime64_any_dtype(dtype):
                kind = ColumnKind.DATETIME
            elif isinstance(dtype, pd.StringDtype):
                kind = ColumnKind.TEXT
            else:
                kind = ColumnKind.EMPTY
            zone = str(dtype.tz) if isinstance(dtype, pd.DatetimeTZDtype) else info.timezone
            info = ColumnInfo(info.name, kind, zone)
        infos.append(info)
    return tuple(infos)


def config_problems(
    config: GroupConfig, columns: Sequence[ColumnInfo], ambiguous: Sequence[str] = ()
) -> tuple[str, ...]:
    """Why the settings cannot run on columns like these (empty when they can)."""
    infos: dict[str, ColumnInfo] = {}
    for info in columns:
        infos.setdefault(info.name, info)
    duplicated = set(ambiguous)
    problems: list[str] = []
    if not config.by:
        problems.append("Choose at least one column to group by.")
    for column in config.by:
        if column in duplicated:
            problems.append(f'Group by: more than one column is named "{column}".')
        elif column not in infos:
            problems.append(f'Group by: column "{column}" is not in this input.')
    if not config.measures:
        problems.append("Add at least one measure.")
    for number, measure in enumerate(config.measures, start=1):
        problem = _measure_problem(measure, infos, duplicated)
        if problem:
            problems.append(f"Measure {number}: {problem}")
    problems.extend(name_problems(config))
    return tuple(problems)


def _measure_problem(
    measure: Measure, infos: dict[str, ColumnInfo], duplicated: set[str]
) -> str | None:
    if not measure.function.needs_column:
        return None
    column = measure.column
    if column in duplicated:
        return f'more than one column is named "{column}".'
    info = infos.get(column)
    if info is None:
        return f'column "{column}" is not in this input.'
    if info.kind not in FUNCTIONS[measure.function]:
        return (
            f'{measure.function.label} does not apply to "{column}", which holds '
            f"{info.kind.value} values."
        )
    return None


def name_problems(config: GroupConfig) -> tuple[str, ...]:
    """Output names: 1 to 100 characters, no spaces around, unique ignoring case
    (grouping columns keep their names, so measures cannot take them)."""
    problems: list[str] = []
    seen: dict[str, str] = {column.casefold(): column for column in config.by}
    for number, measure in enumerate(config.measures, start=1):
        name = measure.name
        if not name.strip():
            problems.append(f"Measure {number}: enter an output name.")
            continue
        if name != name.strip():
            problems.append(f"Measure {number}: remove the spaces around the output name.")
        if len(name) > MAX_OUTPUT_NAME:
            problems.append(
                f"Measure {number}: the output name is longer than {MAX_OUTPUT_NAME} characters."
            )
        folded = name.casefold()
        if folded in seen:
            problems.append(
                f"Measure {number}: the output name “{name}” is already used by "
                f"“{seen[folded]}” (names are compared ignoring case)."
            )
        else:
            seen[folded] = name
    return tuple(problems)


# --- Grouping ------------------------------------------------------------------------


def group_by(data: pd.DataFrame, config: GroupConfig) -> GroupOutcome:
    """One row per group with the grouping columns, then one column per measure.

    Raises ``AnalysisConfigError`` when the settings do not fit the data.
    """
    infos = aggregation_columns(data)
    names = [info.name for info in infos]
    ambiguous = sorted({name for name in names if names.count(name) > 1})
    problems = config_problems(config, infos, ambiguous)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    positions = {info.name: index for index, info in enumerate(infos)}
    kinds = {info.name: info.kind for info in infos}
    rows = len(data)
    keys = [data.iloc[:, positions[column]] for column in config.by]
    ids, first = _group_ids(keys, rows)
    groups = len(first)
    key_frame = pd.DataFrame(
        {
            column: key.iloc[first].reset_index(drop=True)
            for column, key in zip(config.by, keys, strict=True)
        }
    )
    unordered = False
    try:
        order = sort_order(key_frame, [SortKey(column) for column in config.by])
    except AnalysisConfigError:
        order, unordered = np.arange(groups), True
    columns: dict[str, pd.Series] = {
        column: key_frame[column].iloc[order].reset_index(drop=True) for column in config.by
    }
    for measure in config.measures:
        series = None if measure.column is None else data.iloc[:, positions[measure.column]]
        kind = None if measure.column is None else kinds[measure.column]
        values = _measure(measure, series, kind, ids, groups)
        columns[measure.name] = values.iloc[order].reset_index(drop=True)
    result = pd.DataFrame(columns)
    return GroupOutcome(result, rows, groups, unordered and groups > 1)


def group_ids(keys: Sequence[pd.Series]) -> tuple[np.ndarray, np.ndarray]:
    """Each row's group number (0, 1, ... in order of first appearance) and each group's
    first row position, grouping exactly as ``group_by`` does (missing values one group;
    true/false never with 1/0). Used by Visualizations for categories and series."""
    return _group_ids(keys, len(keys[0]) if keys else 0)


def _group_ids(keys: Sequence[pd.Series], rows: int) -> tuple[np.ndarray, np.ndarray]:
    """Each row's group number (0, 1, ... in order of first appearance) and each
    group's first row position."""
    if rows == 0:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    codes = np.column_stack([_codes(key) for key in keys])
    if codes.shape[1] == 1:  # one key: a 1-D unique, much faster, the same groups
        _, first, inverse = np.unique(codes[:, 0], return_index=True, return_inverse=True)
    else:
        _, first, inverse = np.unique(codes, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.reshape(-1)
    # Number the groups by first appearance, so the fallback order is the data's order.
    rank = np.empty(len(first), dtype=np.int64)
    rank[np.argsort(first, kind="stable")] = np.arange(len(first))
    return rank[inverse], np.sort(first)


def _codes(series: pd.Series) -> np.ndarray:
    """Integer codes of a column's values; missing values share one code."""
    if series.dtype != object:
        codes, uniques = pd.factorize(series, use_na_sentinel=True)
        return np.where(codes < 0, len(uniques), codes).astype(np.int64)
    mapping: dict[object, int] = {}
    values = series.to_numpy(dtype=object)
    missing = np.asarray(series.isna(), dtype=bool)
    return np.fromiter(
        (
            mapping.setdefault(_MISSING_KEY if m else _distinct_key(v), len(mapping))
            for v, m in zip(values, missing, strict=True)
        ),
        dtype=np.int64,
        count=len(values),
    )


def _distinct_key(value: object) -> object:
    """A hashable key under which equal values meet (true/false apart from 1/0)."""
    if isinstance(value, bool | np.bool_):
        return ("bool", bool(value))
    try:
        hash(value)
    except TypeError:
        return ("repr", type(value).__name__, repr(value))
    return ("value", value)


# --- Measures ------------------------------------------------------------------------


def _measure(
    measure: Measure, series: pd.Series | None, kind: ColumnKind | None, ids, groups: int
) -> pd.Series:
    function = measure.function
    if function is AggFunction.ROW_COUNT:
        return pd.Series(np.bincount(ids, minlength=groups), dtype=np.int64)
    present = ~np.asarray(series.isna(), dtype=bool)
    if function is AggFunction.NON_NULL_COUNT:
        return pd.Series(np.bincount(ids, weights=present, minlength=groups).astype(np.int64))
    if function is AggFunction.DISTINCT_COUNT:
        return _distinct(series, present, ids, groups)
    if kind is ColumnKind.DATETIME:
        try:
            series = as_datetimes(series, measure.column)
        except AnalysisConfigError as error:
            raise AnalysisConfigError(
                f'"{measure.column}" mixes dates with and without a time zone, or dates in '
                "different time zones; its minimum and maximum cannot be found."
            ) from error
    if series.dtype == object:
        return _exact(function, series.to_numpy(dtype=object), present, ids, groups)
    return _typed(function, series, ids, groups)


def _distinct(series: pd.Series, present: np.ndarray, ids, groups: int) -> pd.Series:
    if series.dtype == object:
        codes = _codes(series)
    else:
        codes, _ = pd.factorize(series, use_na_sentinel=True)
    pairs = np.unique(np.column_stack([ids[present], codes[present]]), axis=0)
    return pd.Series(np.bincount(pairs[:, 0], minlength=groups).astype(np.int64))


def _typed(function: AggFunction, series: pd.Series, ids, groups: int) -> pd.Series:
    """Vectorized aggregation of a typed column (missing values skipped).

    Exact instead where floating point would be wrong: statistics of whole numbers
    beyond 2^53 (each value would be rounded first), and floating-point groups whose
    result overflowed or is not finite (computed again exactly; see ``_reduce``).
    """
    grouped = series.groupby(ids, sort=True)
    integers = pd.api.types.is_integer_dtype(series.dtype)
    statistic = function in (AggFunction.MEAN, AggFunction.MEDIAN, AggFunction.STD)
    present = ~np.asarray(series.isna(), dtype=bool)
    if integers and statistic and len(series):
        largest = series.astype("float64").abs().max()
        if largest == largest and largest > _EXACT_INT_FLOAT:  # beyond 2^53
            return _exact(function, series.to_numpy(dtype=object), present, ids, groups)
    if function is AggFunction.SUM and integers:
        bound = series.astype("float64").abs().groupby(ids, sort=True).sum()
        if len(bound) and bound.max() >= _SAFE_INT_SUM:  # could overflow 64 bits
            return _exact(function, series.to_numpy(dtype=object), present, ids, groups)
    with np.errstate(over="ignore", invalid="ignore"):  # overflow is handled below
        result = _vectorized(function, grouped)
    result = result.reindex(range(groups)).reset_index(drop=True)
    floats = pd.api.types.is_float_dtype(series.dtype)
    if floats and function not in (AggFunction.MIN, AggFunction.MAX):
        numbers = result.to_numpy(dtype=np.float64, na_value=np.nan)
        counts = np.bincount(ids[present], minlength=groups)
        needed = counts >= (2 if function is AggFunction.STD else 1)
        redo = np.flatnonzero(~np.isfinite(numbers) & needed)
        if len(redo):  # overflow or infinite values: computed again exactly
            values = series.to_numpy(dtype=object)
            members: dict[int, list] = {int(g): [] for g in redo}
            for value, group in zip(values[present], ids[present], strict=True):
                if int(group) in members:
                    members[int(group)].append(_number(value))
            result = result.astype(object)
            for group, part in members.items():
                result[group] = _reduce(function, part)
            result = pd.Series(
                [np.nan if v is None else float(v) for v in result], dtype=np.float64
            )
    return result


def _vectorized(function: AggFunction, grouped) -> pd.Series:
    if function is AggFunction.SUM:
        return grouped.sum(min_count=1)
    if function is AggFunction.MEAN:
        return grouped.mean()
    if function is AggFunction.MEDIAN:
        return grouped.median()
    if function is AggFunction.STD:
        return grouped.std(ddof=1)
    if function is AggFunction.MIN:
        return grouped.min()
    return grouped.max()


def _exact(function: AggFunction, values: np.ndarray, present: np.ndarray, ids, groups: int):
    """Aggregation of an object column value by value, exactly (Python numbers)."""
    members: list[list] = [[] for _ in range(groups)]
    for value, group in zip(values[present], ids[present], strict=True):
        members[group].append(_number(value))
    statistic = function in (AggFunction.MEAN, AggFunction.MEDIAN, AggFunction.STD)
    if statistic and any(_beyond_float(v) for group in members for v in group):
        # Whole numbers beyond floating point: the column's statistics as decimals.
        members = [[Decimal(v) if isinstance(v, int) else v for v in group] for group in members]
    return _as_column([_reduce(function, group) for group in members])


def _beyond_float(value: object) -> bool:
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    try:
        float(value)
    except OverflowError:
        return True
    return False


def _number(value: object) -> object:
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


def _reduce(function: AggFunction, values: list) -> object:
    if not values:
        return None
    if function is AggFunction.MIN:
        return min(values)
    if function is AggFunction.MAX:
        return max(values)
    decimals = any(isinstance(v, Decimal) for v in values)
    if function is AggFunction.SUM:
        if decimals:  # exactly: every digit kept
            total = Decimal(0)
            for value in values:
                total = _EXACT_CONTEXT.add(total, Decimal(value))
            return total
        if all(isinstance(v, int) for v in values):
            return sum(values)
        if not all(math.isfinite(v) for v in values):
            return None  # an infinite value: no finite sum
        try:
            return math.fsum(values)  # correctly rounded
        except OverflowError:  # an intermediate or final sum beyond floating point
            return _float(sum(Fraction(v) for v in values))
    if function is AggFunction.STD and len(values) < 2:
        return None
    if any(isinstance(v, float) and not math.isfinite(v) for v in values):
        return None  # an infinite value: no finite statistic
    if function is AggFunction.MEDIAN and not decimals:  # the middle value(s), exactly
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return float(ordered[middle])
        return _float((Fraction(ordered[middle - 1]) + Fraction(ordered[middle])) / 2)
    if function is AggFunction.MEDIAN and decimals:  # exactly: the middle value(s)
        ordered = sorted(Decimal(v) for v in values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        pair = _EXACT_CONTEXT.add(ordered[middle - 1], ordered[middle])
        return _EXACT_CONTEXT.divide(pair, Decimal(2))  # half of a decimal terminates
    reduce = {
        AggFunction.MEAN: statistics.mean,
        AggFunction.MEDIAN: statistics.median,
        AggFunction.STD: statistics.stdev,
    }[function]
    try:
        result = reduce(values)  # statistics work with exact fractions inside
    except OverflowError:
        return None
    return result if decimals else _float(result)


def _float(value: object) -> float | None:
    """A number rounded once to floating point; None (missing) when beyond its range."""
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _as_column(values: list) -> pd.Series:
    """A column of results: whole numbers that fit 64 bits as Int64, floats as float64,
    anything else (exact decimals, larger whole numbers) as objects; None is missing."""
    present = [v for v in values if v is not None]
    if present and all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        if all(-(2**63) <= v < 2**63 for v in present):
            return pd.Series(values, dtype="Int64")
    elif present and all(isinstance(v, float) for v in present):
        return pd.Series([np.nan if v is None else v for v in values], dtype="float64")
    return pd.Series(values, dtype=object)
