"""Filters & Sorting: typed conditions, one global AND/OR, multi-column sorting.

Pure functions; the input data is only read, never changed. The result keeps the
source's row labels and every column, in order.

Conditions (``core.common.filter_types``): operators follow the column's stored type
(``OPERATORS``). Only "is missing" / "is not missing" select missing cells; every other
condition, positive or negative, never matches a missing cell. Text matching is exact
(case and spaces kept) unless Ignore case is chosen, and literal (never a pattern). In
Mixed and Other columns, text operators look at text cells only, so a number never
matches "does not contain".

Numbers: a typed whole number is an ``int`` and a typed decimal a ``Decimal``, exactly
as typed. Integer columns and ``Decimal`` values are compared with them exactly (large
whole numbers too); floating-point values are compared with the nearest floating-point
number to the typed value, the value such a column would store for it.

Dates (approved semantics). A date-only value means a whole calendar day in the
column's time zone, and an explicit timestamp means that exact moment:

- on D: from the start of D to the start of the next day (the start included, the
  next day's start excluded); on T: exactly T.
- before D: before the start of D; before T: before T.
- after D: from the start of the next day; after T: after T.
- on or before D: before the start of the next day; on or before T: at or before T.
- on or after D: from the start of D; on or after T: at or after T.
- between A and B: from A (start of the day, or the moment) to B (end of the day, or
  the moment), both included.

A column's time zone is its type's, or for a column of date/time objects the zone its
values share; a column of objects mixing zones, or values with and without a zone, has
none and is refused for date conditions. Day boundaries use the column's time zone: a
start of day that does not exist (a
daylight-saving gap at midnight) is the first moment that does, and one that occurs
twice is the earlier. An explicit local timestamp that does not exist or is ambiguous
in the column's time zone is refused, as is a timestamp with an offset for a column
without a time zone. Nothing is converted silently.

Sorting (approved): keys in priority order, each ascending or descending; missing
values always last; text compared ignoring case, with a case-sensitive tiebreak; in a
column holding different kinds of values, numbers come first, then text, booleans,
dates, and durations; equal keys keep the source order, so the result is deterministic.
Values that cannot be ordered (other objects, or dates with and without a time zone in
one column) are refused with an explanation.
"""

import datetime as dt
import operator
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError
from core.common.filter_types import (
    OPERATORS,
    TEXT_OPERATORS,
    ColumnInfo,
    FilterCondition,
    FilterConfig,
    FilterLogic,
    FilterOperator,
    SortKey,
)
from core.ingestion.schema_detection import detect_column_kind
from core.profiling.semantic_types import NUMBER_PATTERN

_NUMBER: Final = re.compile(NUMBER_PATTERN)
_DATE_ONLY: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_NUMBER_KINDS: Final = (ColumnKind.INTEGER, ColumnKind.DECIMAL)
_TEXT_KINDS: Final = (ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER)
_COMPARE: Final = {
    FilterOperator.EQUALS: operator.eq,
    FilterOperator.LESS_THAN: operator.lt,
    FilterOperator.AT_MOST: operator.le,
    FilterOperator.GREATER_THAN: operator.gt,
    FilterOperator.AT_LEAST: operator.ge,
}


@dataclass(frozen=True, eq=False)
class FilterOutcome:
    data: pd.DataFrame
    input_rows: int
    result_rows: int


# --- Columns and values --------------------------------------------------------------


def column_infos(data: pd.DataFrame) -> tuple[ColumnInfo, ...]:
    """Every column's name, stored type, and time zone, in order."""
    infos = []
    for position in range(data.shape[1]):
        series = data.iloc[:, position]
        kind = detect_column_kind(series)
        zone = None
        if kind is ColumnKind.DATETIME:
            zone = _time_zone(series)
        infos.append(ColumnInfo(str(data.columns[position]), kind, zone))
    return tuple(infos)


def _time_zone(series: pd.Series) -> str | None:
    """The time zone of a date/time column, or None when its values have none.

    A typed column carries its zone. A column of date/time objects has the zone its
    values share; when they mix zones, or mix values with and without a zone, it has no
    single zone and filtering it by date is refused (``_as_datetimes``), never converted.
    """
    if isinstance(series.dtype, pd.DatetimeTZDtype):
        return str(series.dtype.tz)
    if series.dtype != object:
        return None
    try:
        converted = pd.to_datetime(series.dropna(), errors="raise")
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(converted.dtype, pd.DatetimeTZDtype):
        return str(converted.dtype.tz)
    return None


def operators_for(kind: ColumnKind) -> tuple[FilterOperator, ...]:
    return OPERATORS[ColumnKind(kind)]


def parse_value(text: str, kind: ColumnKind) -> tuple[object, str | None]:
    """A typed value from what the user typed, or why it cannot be read."""
    kind = ColumnKind(kind)
    if kind in _NUMBER_KINDS:
        stripped = text.strip()
        if not _NUMBER.fullmatch(stripped):
            return None, f'"{text}" is not a number, but the column holds numbers.'
        if re.fullmatch(r"[+-]?\d+", stripped):
            return int(stripped), None
        return Decimal(stripped), None  # exactly as typed; never rounded to a float here
    if kind is ColumnKind.DATETIME:
        stripped = text.strip()
        try:
            if _DATE_ONLY.fullmatch(stripped):
                return dt.date.fromisoformat(stripped), None
            return dt.datetime.fromisoformat(stripped), None
        except ValueError:
            return None, (
                f'"{text}" is not a date. Use YYYY-MM-DD for a whole day, or '
                "YYYY-MM-DD HH:MM for a moment."
            )
    return text, None  # text is kept exactly as typed


def parse_values(
    lines: Iterable[str], kind: ColumnKind
) -> tuple[tuple[object, ...], tuple[str, ...]]:
    """Typed values from entries (one per line; empty lines are skipped), and problems."""
    values: list[object] = []
    problems: list[str] = []
    for line in lines:
        if line == "":
            continue
        value, problem = parse_value(line, kind)
        if problem:
            problems.append(problem)
        elif not any(type(v) is type(value) and v == value for v in values):
            values.append(value)
    return tuple(values), tuple(problems)


# --- Validation ----------------------------------------------------------------------


def config_problems(
    config: FilterConfig,
    columns: Iterable[ColumnInfo],
    ambiguous: Iterable[str] = (),
) -> tuple[str, ...]:
    """Why the settings cannot run on columns like these (empty when they can)."""
    infos: dict[str, ColumnInfo] = {}
    for info in columns:
        infos.setdefault(info.name, info)
    duplicated = set(ambiguous)
    problems: list[str] = []
    for number, condition in enumerate(config.conditions, start=1):
        problems.extend(
            f"Condition {number}: {problem}"
            for problem in _condition_problems(condition, infos, duplicated)
        )
    for number, key in enumerate(config.sort, start=1):
        if key.column in duplicated:
            problems.append(f'Sort {number}: more than one column is named "{key.column}".')
        elif key.column not in infos:
            problems.append(f'Sort {number}: column "{key.column}" is not in this source.')
    return tuple(problems)


def _condition_problems(
    condition: FilterCondition, infos: Mapping[str, ColumnInfo], duplicated: set[str]
) -> list[str]:
    column = condition.column
    if column in duplicated:
        return [f'more than one column is named "{column}".']
    info = infos.get(column)
    if info is None:
        return [f'column "{column}" is not in this source.']
    if condition.operator not in OPERATORS[info.kind]:
        return [
            f'"{condition.operator.label}" does not apply to "{column}", which holds '
            f"{info.kind.value} values."
        ]
    if condition.ignore_case and (
        info.kind not in _TEXT_KINDS or condition.operator not in TEXT_OPERATORS
    ):
        return ["Ignore case applies to text conditions only."]
    operands = [condition.value, condition.upper, *condition.values]
    operands = [value for value in operands if value is not None]
    if info.kind in _NUMBER_KINDS:
        if any(not _is_number(value) for value in operands):
            return [f'"{column}" holds numbers; enter numbers.']
        if condition.operator is FilterOperator.BETWEEN and condition.value > condition.upper:
            return ["the lower bound is greater than the upper bound."]
    elif info.kind is ColumnKind.DATETIME:
        if any(not isinstance(value, dt.date) for value in operands):
            return [f'"{column}" holds dates; enter dates.']
        try:
            for value in operands:  # every value must stand for a moment in the column's zone
                _moment(value, info.timezone, end=False)
            if condition.operator is FilterOperator.BETWEEN and _empty_range(
                condition.value, condition.upper, info.timezone
            ):
                return ["the start is after the end."]
        except AnalysisConfigError as error:
            return [str(error)]
    elif info.kind in _TEXT_KINDS and any(not isinstance(value, str) for value in operands):
        return [f'"{column}" is filtered as text; enter text.']
    return []


def _empty_range(lower: object, upper: object, zone: str | None) -> bool:
    """Whether "between lower and upper" can match nothing because lower is after upper."""
    start = _moment(lower, zone, end=False)
    if isinstance(upper, dt.datetime):
        return start > _moment(upper, zone, end=False)
    return start >= _moment(upper, zone, end=True)  # before the end of the upper day


def _is_number(value: object) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


# --- Filtering -----------------------------------------------------------------------


def apply_filters(data: pd.DataFrame, config: FilterConfig) -> FilterOutcome:
    """The rows matching the conditions (one AND/OR), sorted; ``data`` is not changed.

    Raises ``AnalysisConfigError`` when the settings do not fit the data.
    """
    infos = column_infos(data)
    names = [info.name for info in infos]
    ambiguous = {name for name in names if names.count(name) > 1}
    problems = config_problems(config, infos, ambiguous)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    positions = {info.name: index for index, info in enumerate(infos)}
    rows = len(data)
    if not config.conditions:
        mask = np.ones(rows, dtype=bool)
    else:
        masks = [
            _condition_mask(data.iloc[:, positions[c.column]], c, infos[positions[c.column]])
            for c in config.conditions
        ]
        combine = np.logical_and if config.logic is FilterLogic.AND else np.logical_or
        mask = masks[0]
        for other in masks[1:]:
            mask = combine(mask, other)
    result = data.iloc[np.flatnonzero(mask)]
    if config.sort:
        result = result.iloc[sort_order(result, config.sort, positions)]
    return FilterOutcome(result, rows, len(result))


def _condition_mask(series: pd.Series, condition: FilterCondition, info: ColumnInfo) -> np.ndarray:
    op = condition.operator
    missing = np.asarray(series.isna(), dtype=bool)
    if op is FilterOperator.IS_MISSING:
        return missing
    if op is FilterOperator.IS_NOT_MISSING:
        return ~missing
    if info.kind in _NUMBER_KINDS:
        return _number_mask(series, condition, ~missing)
    if info.kind is ColumnKind.BOOLEAN:
        wanted = op is FilterOperator.IS_TRUE
        values = series.to_numpy(dtype=object)
        return np.fromiter(
            (
                not m and isinstance(v, bool | np.bool_) and bool(v) is wanted
                for v, m in zip(values, missing, strict=True)
            ),
            dtype=bool,
            count=len(values),
        )
    if info.kind is ColumnKind.DATETIME:
        return _date_mask(series, condition, info)
    return _text_mask(series, condition, missing)


def _number_mask(series: pd.Series, condition: FilterCondition, present: np.ndarray) -> np.ndarray:
    """Number comparisons against the typed value, exact wherever the column is exact.

    A typed decimal is a ``Decimal`` (``parse_value``). Integer columns and ``Decimal``
    values are compared with it exactly; a floating-point value is compared with the
    nearest floating-point number to it (the value the column would store for it), so
    "equals 0.1" matches a stored 0.1.
    """
    op = condition.operator
    values = series.to_numpy(dtype=object) if series.dtype == object else None
    integers = values is None and pd.api.types.is_integer_dtype(series.dtype)
    floats = values is None and pd.api.types.is_float_dtype(series.dtype)

    def compare(function, operand) -> np.ndarray:
        if values is not None:  # object column (for example Decimal values): per value
            return np.fromiter(
                (
                    p and bool(function(*_comparable(v, operand)))
                    for v, p in zip(values, present, strict=True)
                ),
                dtype=bool,
                count=len(values),
            )
        if isinstance(operand, Decimal):
            if integers:
                function, operand = _whole_comparison(function, operand)
                if function is None:  # a whole number never equals a fraction
                    return np.zeros(len(series), dtype=bool)
            elif floats:
                operand = float(operand)
        result = function(series, operand)
        return np.asarray(result.fillna(False), dtype=bool) & present

    if op in _COMPARE:
        return compare(_COMPARE[op], condition.value)
    if op is FilterOperator.NOT_EQUALS:
        return present & ~compare(operator.eq, condition.value)
    if op is FilterOperator.BETWEEN:
        return compare(operator.ge, condition.value) & compare(operator.le, condition.upper)
    matched = np.zeros(len(series), dtype=bool)
    for value in condition.values:
        matched |= compare(operator.eq, value)
    return matched if op is FilterOperator.ONE_OF else present & ~matched


def _comparable(value: object, operand: object) -> tuple[object, object]:
    """A stored value and the typed value in a form that compares them as intended."""
    if isinstance(operand, Decimal) and isinstance(value, float | np.floating):
        return value, float(operand)  # a floating-point value: its nearest float
    if isinstance(operand, float) and isinstance(value, Decimal):
        return value, Decimal(repr(operand))  # the float's shortest text, exactly
    return value, operand


def _whole_comparison(function, operand: Decimal):
    """An equivalent comparison of whole numbers with a whole number (exact, no float).

    For a whole number v and a fraction d: v < d is v < ceil(d), v <= d is v <= floor(d),
    v > d is v > floor(d), v >= d is v >= ceil(d), and v == d never holds (None).
    """
    if operand == operand.to_integral_value():
        return function, int(operand)
    floor = int(operand.to_integral_value(rounding=ROUND_FLOOR))
    return {
        operator.eq: (None, None),
        operator.lt: (operator.lt, floor + 1),
        operator.le: (operator.le, floor),
        operator.gt: (operator.gt, floor),
        operator.ge: (operator.ge, floor + 1),
    }[function]


def _text_mask(series: pd.Series, condition: FilterCondition, missing: np.ndarray) -> np.ndarray:
    """Text operators on the column's text cells only (other cells never match)."""
    if isinstance(series.dtype, pd.StringDtype):
        is_text = ~missing
    else:
        is_text = np.fromiter(
            (isinstance(v, str) for v in series.to_numpy(dtype=object)),
            dtype=bool,
            count=len(series),
        )
    positions = np.flatnonzero(is_text)
    texts = pd.Series(series.iloc[positions].to_numpy(dtype=object), dtype=object)
    value = condition.value
    values = condition.values
    if condition.ignore_case:
        texts = texts.str.casefold()
        value = value.casefold() if isinstance(value, str) else value
        values = tuple(v.casefold() for v in values)
    op = condition.operator
    if op in (FilterOperator.EQUALS, FilterOperator.NOT_EQUALS):
        hit = texts == value
    elif op in (FilterOperator.CONTAINS, FilterOperator.NOT_CONTAINS):
        hit = texts.str.contains(value, regex=False)
    elif op is FilterOperator.STARTS_WITH:
        hit = texts.str.startswith(value)
    elif op is FilterOperator.ENDS_WITH:
        hit = texts.str.endswith(value)
    elif op in (FilterOperator.ONE_OF, FilterOperator.NOT_ONE_OF):
        hit = texts.isin(set(values))
    else:  # is blank / is not blank: empty or whitespace-only text, as Quality defines it
        hit = texts.str.strip() == ""
    hit = np.asarray(hit, dtype=bool)
    if op in (
        FilterOperator.NOT_EQUALS,
        FilterOperator.NOT_CONTAINS,
        FilterOperator.NOT_ONE_OF,
        FilterOperator.IS_NOT_BLANK,
    ):
        hit = ~hit
    mask = np.zeros(len(series), dtype=bool)
    mask[positions] = hit
    return mask


def _date_mask(series: pd.Series, condition: FilterCondition, info: ColumnInfo) -> np.ndarray:
    moments = _as_datetimes(series, condition.column)
    zone = info.timezone
    op = condition.operator
    if op is FilterOperator.BETWEEN:
        lower = _moment(condition.value, zone, end=False)
        upper = _moment(condition.upper, zone, end=True)
        hit = (moments >= lower) & (_below(moments, upper, condition.upper))
    elif isinstance(condition.value, dt.datetime):  # an exact moment
        moment = _moment(condition.value, zone, end=False)
        function = {
            FilterOperator.ON: operator.eq,
            FilterOperator.BEFORE: operator.lt,
            FilterOperator.AFTER: operator.gt,
            FilterOperator.ON_OR_BEFORE: operator.le,
            FilterOperator.ON_OR_AFTER: operator.ge,
        }[op]
        hit = function(moments, moment)
    else:  # a whole calendar day
        start = _moment(condition.value, zone, end=False)
        following = _moment(condition.value, zone, end=True)
        hit = {
            FilterOperator.ON: (moments >= start) & (moments < following),
            FilterOperator.BEFORE: moments < start,
            FilterOperator.AFTER: moments >= following,
            FilterOperator.ON_OR_BEFORE: moments < following,
            FilterOperator.ON_OR_AFTER: moments >= start,
        }[op]
    return np.asarray(pd.Series(hit).fillna(False), dtype=bool) & np.asarray(moments.notna())


def _below(moments: pd.Series, upper: pd.Timestamp, given: object) -> pd.Series:
    """An inclusive upper bound: the whole day for a date, the moment itself otherwise."""
    if isinstance(given, dt.datetime):
        return moments <= upper
    return moments < upper  # ``upper`` is the start of the following day


def _as_datetimes(series: pd.Series, column: str) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return series.reset_index(drop=True)
    refused = AnalysisConfigError(
        f'"{column}" mixes dates with and without a time zone, or dates in different time '
        "zones, or holds values that are not dates; it cannot be filtered by date."
    )
    try:
        converted = pd.to_datetime(series.reset_index(drop=True), errors="raise")
    except (TypeError, ValueError, OverflowError) as error:
        raise refused from error
    if not pd.api.types.is_datetime64_any_dtype(converted.dtype):
        raise refused
    return converted


def _moment(value: object, zone: str | None, *, end: bool) -> pd.Timestamp:
    """The moment a filter value stands for in the column's time zone.

    A date is the start of that day, or with ``end`` the start of the following day; a
    datetime is that moment (``end`` is ignored).
    """
    if isinstance(value, dt.datetime):
        stamp = pd.Timestamp(value)
        if stamp.tzinfo is not None:
            if zone is None:
                raise AnalysisConfigError(
                    f"{value.isoformat(sep=' ')} has a time zone offset, but the column has no "
                    "time zone; enter the time without an offset."
                )
            return stamp.tz_convert(zone)
        if zone is None:
            return stamp
        try:
            return stamp.tz_localize(zone, ambiguous="raise", nonexistent="raise")
        except ValueError as error:  # pandas: a nonexistent or ambiguous local time
            raise AnalysisConfigError(
                f"{value.isoformat(sep=' ')} does not exist or occurs twice in {zone} "
                "(a daylight-saving change); enter the time with its offset, for example "
                "+01:00."
            ) from error
    day = value + dt.timedelta(days=1) if end else value
    stamp = pd.Timestamp(day)
    if zone is None:
        return stamp
    # The start of a day: the first moment that exists, the earlier one if it repeats.
    return stamp.tz_localize(zone, ambiguous=True, nonexistent="shift_forward")


# --- Sorting -------------------------------------------------------------------------


def sort_order(
    data: pd.DataFrame, keys: Iterable[SortKey], positions: Mapping[str, int] | None = None
) -> np.ndarray:
    """Row positions of ``data`` sorted by ``keys`` (see the module documentation)."""
    if positions is None:
        positions = {str(name): index for index, name in enumerate(data.columns)}
    arrays: list[np.ndarray] = [np.arange(len(data))]  # ties keep the source order
    for key in reversed(tuple(keys)):
        series = data.iloc[:, positions[key.column]]
        missing = np.asarray(series.isna(), dtype=bool)
        ranks = np.zeros(len(series), dtype=np.int64)
        present = np.flatnonzero(~missing)
        ranks[present] = _ranks(series.iloc[present], key.column)
        arrays.append(-ranks if key.descending else ranks)
        arrays.append(missing.astype(np.int8))  # missing values last in both directions
    return np.lexsort(arrays)


def _ranks(values: pd.Series, column: str) -> np.ndarray:
    """Dense ranks (0, 1, 2, ...) of non-missing values in the approved order."""
    dtype = values.dtype
    if (
        pd.api.types.is_bool_dtype(dtype)
        or pd.api.types.is_numeric_dtype(dtype)
        or pd.api.types.is_datetime64_any_dtype(dtype)
        or pd.api.types.is_timedelta64_dtype(dtype)
    ):
        return np.asarray(values.rank(method="dense"), dtype=np.int64)
    keys = [_sort_key(value, column) for value in values.to_numpy(dtype=object)]
    try:
        order = sorted(set(keys))
    except TypeError as error:
        raise AnalysisConfigError(
            f'"{column}" cannot be sorted: it holds dates with and without a time zone, or '
            "values that cannot be compared."
        ) from error
    rank = {key: index for index, key in enumerate(order)}
    return np.fromiter((rank[key] for key in keys), dtype=np.int64, count=len(keys))


def _sort_key(value: object, column: str) -> tuple:
    if isinstance(value, bool | np.bool_):
        return (2, bool(value))
    if isinstance(value, int | float | Decimal | np.number):
        return (0, value)
    if isinstance(value, str):
        return (1, value.casefold(), value)
    if isinstance(value, dt.datetime | dt.date):
        return (3, pd.Timestamp(value))
    if isinstance(value, dt.timedelta):
        return (4, pd.Timedelta(value))
    raise AnalysisConfigError(
        f'"{column}" cannot be sorted: it holds {type(value).__name__} values.'
    )
