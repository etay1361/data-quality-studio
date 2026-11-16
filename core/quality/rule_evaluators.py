"""Evaluation of each custom rule type on one column (vectorized where practical).

Every evaluator receives a column that ``rule_validation`` has already found valid for
the rule, and returns, aligned with the column's rows:

- ``checked``: values that were tested (missing values are not, except by Required);
- ``failures``: for each failure reason, the checked values that fail for it.

A value fails when it fails for at least one reason. Evaluators only read the column;
user-provided text is compared literally and never interpreted as a pattern.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time

import numpy as np
import pandas as pd

from core.common.data_types import ColumnKind
from core.common.rule_types import (
    AllowedValuesParams,
    DateParams,
    FailureReason,
    RangeParams,
    RuleType,
    TextParams,
)
from core.profiling.semantic_types import DATE_FORMATS, recognized_values
from core.quality.rule_validation import NUMBER_KINDS, ColumnContext

# Microsecond resolution covers every calendar year from 1 to 9999.
DATE_DTYPE = "datetime64[us]"


@dataclass(frozen=True, eq=False)
class Evaluation:
    checked: np.ndarray
    failures: dict[FailureReason, np.ndarray]

    @property
    def failed(self) -> np.ndarray:
        failed = np.zeros(len(self.checked), dtype=bool)
        for mask in self.failures.values():
            failed |= mask
        return failed & self.checked


def evaluate_column(rule_type: RuleType, params, context: ColumnContext) -> Evaluation:
    """Evaluate a valid rule on its column. Only Required tests a column without values."""
    if context.stored is ColumnKind.EMPTY and rule_type is not RuleType.REQUIRED:
        nothing = np.zeros(len(context.series), dtype=bool)
        return Evaluation(nothing, {})
    return EVALUATORS[rule_type](params, context)


# --- Required and Unique -------------------------------------------------------------


def _required(params, context: ColumnContext) -> Evaluation:
    missing = _missing(context.series)
    return Evaluation(np.ones(len(missing), dtype=bool), {FailureReason.MISSING: missing})


def _unique(params, context: ColumnContext) -> Evaluation:
    present = ~_missing(context.series)
    duplicated = np.zeros(len(present), dtype=bool)
    if present.any():
        keys = pd.Series([value_key(value) for value in context.series[present]], dtype=object)
        duplicated[np.flatnonzero(present)] = keys.duplicated(keep=False).to_numpy(dtype=bool)
    return Evaluation(present, {FailureReason.DUPLICATE: duplicated})


# --- Range ---------------------------------------------------------------------------


def _range(params: RangeParams, context: ColumnContext) -> Evaluation:
    series, present = context.series, ~_missing(context.series)
    if context.stored in NUMBER_KINDS:
        numbers = pd.to_numeric(series)
    else:  # Likely Numeric text or mixed column: other values are not numbers
        numbers = recognized_values(series, context.inference)
    parsed = ~_missing(numbers)
    failures = {FailureReason.NOT_A_NUMBER: present & ~parsed}
    if params.minimum is not None:
        failures[FailureReason.BELOW_MINIMUM] = _flags(numbers < params.minimum) & parsed
    if params.maximum is not None:
        failures[FailureReason.ABOVE_MAXIMUM] = _flags(numbers > params.maximum) & parsed
    return Evaluation(present, failures)


# --- Allowed Values ------------------------------------------------------------------


def _allowed_values(params: AllowedValuesParams, context: ColumnContext) -> Evaluation:
    present = ~_missing(context.series)

    def key(value: object) -> tuple:
        if isinstance(value, str):
            value = value.strip() if params.trim else value
            value = value.casefold() if params.ignore_case else value
        return value_key(value)

    allowed = {key(value) for value in params.values}
    not_allowed = np.zeros(len(present), dtype=bool)
    if present.any():
        not_allowed[np.flatnonzero(present)] = [
            key(value) not in allowed for value in context.series[present]
        ]
    return Evaluation(present, {FailureReason.NOT_ALLOWED: not_allowed})


def value_key(value: object) -> tuple:
    """A comparison key that keeps types apart: text, numbers, booleans, and dates.

    ``1`` and ``1.0`` are the same number (Python compares int and float exactly);
    ``True`` is not the number ``1``, and the text ``"1"`` is neither.
    """
    if isinstance(value, np.datetime64):
        return ("date", pd.Timestamp(value))
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, int | float):
        return ("number", value)
    if isinstance(value, str):
        return ("text", value)
    if isinstance(value, time):
        return ("time", value)
    if isinstance(value, datetime | date | pd.Timestamp):
        return ("date", pd.Timestamp(value))
    try:
        hash(value)
    except TypeError:
        return ("other", type(value).__name__, repr(value))
    return ("other", type(value).__name__, value)


# --- Date ----------------------------------------------------------------------------


def _date(params: DateParams, context: ColumnContext) -> Evaluation:
    series, present = context.series, ~_missing(context.series)
    if context.stored is ColumnKind.DATETIME:
        dates = _naive(series.reset_index(drop=True))
        failures = {}
    else:
        date_format = params.date_format or context.inference.date_format
        dates, failures = _parse_dates(series, present, date_format)
    parsed = ~_missing(dates)
    days = dates.dt.normalize()
    if params.earliest is not None:
        earliest = pd.Timestamp(_day(params.earliest))
        failures[FailureReason.BEFORE_EARLIEST] = _flags(days < earliest) & parsed
    if params.latest is not None:
        latest = pd.Timestamp(_day(params.latest))
        failures[FailureReason.AFTER_LATEST] = _flags(days > latest) & parsed
    return Evaluation(present, failures)


def _parse_dates(
    series: pd.Series, present: np.ndarray, date_format: str | None
) -> tuple[pd.Series, dict[FailureReason, np.ndarray]]:
    """Dates read with ``date_format`` (text) or as native dates (mixed columns).

    Text that is a valid date only in another supported format fails as "different
    date format"; anything else fails as "not a date". With ``date_format`` None (a
    column of native dates only), every text value fails.
    """
    count = len(series)
    dates = pd.Series(pd.NaT, index=range(count), dtype=DATE_DTYPE)
    other_format = np.zeros(count, dtype=bool)
    values = series.reset_index(drop=True)
    text = np.array([isinstance(value, str) for value in values], dtype=bool) & present
    native = np.array([_is_native_date(value) for value in values], dtype=bool) & present & ~text
    if native.any():
        dates[native] = [_naive_timestamp(value) for value in values[native]]
    if text.any():
        stripped = values[text].astype(str).str.strip()
        rows = np.flatnonzero(text)
        for date_format_option in DATE_FORMATS:
            readable = _read(stripped, date_format_option.code, date_format_option.shape)
            if date_format_option.code == date_format:
                dates.iloc[rows[readable.notna().to_numpy()]] = readable.dropna().to_numpy()
            else:
                other_format[rows[readable.notna().to_numpy()]] = True
    parsed = ~_missing(dates)
    failures = {
        FailureReason.OTHER_DATE_FORMAT: other_format & present & ~parsed,
        FailureReason.NOT_A_DATE: present & ~parsed & ~other_format,
    }
    return dates, failures


def _read(stripped: pd.Series, code: str, shape: str) -> pd.Series:
    """Values with the format's exact shape that are real calendar dates; else NaT."""
    shaped = stripped.str.fullmatch(shape).to_numpy(dtype=bool, na_value=False)
    result = pd.Series(pd.NaT, index=stripped.index, dtype=DATE_DTYPE)
    if shaped.any():
        result[shaped] = pd.to_datetime(stripped[shaped], format=code, errors="coerce")
    return result


def _is_native_date(value: object) -> bool:
    return isinstance(value, datetime | date | np.datetime64) and not isinstance(value, time)


def _naive_timestamp(value: object) -> pd.Timestamp:
    timestamp = pd.Timestamp(value)
    return timestamp.tz_localize(None) if timestamp.tzinfo is not None else timestamp


def _naive(dates: pd.Series) -> pd.Series:
    """Compare time-zone-aware dates by their local calendar day."""
    if getattr(dates.dt, "tz", None) is not None:
        return dates.dt.tz_localize(None)
    return dates


def _day(value: date) -> date:
    return value.date() if isinstance(value, datetime) else value


# --- Text ----------------------------------------------------------------------------


def _text(params: TextParams, context: ColumnContext) -> Evaluation:
    series, present = context.series, ~_missing(context.series)
    is_text = np.array([isinstance(value, str) for value in series], dtype=bool) & present
    text = pd.Series(
        [value if flag else "" for value, flag in zip(series, is_text, strict=True)],
        dtype=str,
    )
    failures = {FailureReason.NOT_TEXT: present & ~is_text}
    lengths = text.str.len().to_numpy()
    if params.min_length is not None:
        failures[FailureReason.TOO_SHORT] = is_text & (lengths < params.min_length)
    if params.max_length is not None:
        failures[FailureReason.TOO_LONG] = is_text & (lengths > params.max_length)
    compared = text.str.casefold() if params.ignore_case else text

    def literal(value: str | None) -> str | None:
        if value is None:
            return None
        return value.casefold() if params.ignore_case else value

    if params.contains is not None:
        found = compared.str.contains(literal(params.contains), regex=False)
        failures[FailureReason.MISSING_CONTAINS] = is_text & ~_flags(found)
    if params.starts_with is not None:
        found = compared.str.startswith(literal(params.starts_with))
        failures[FailureReason.MISSING_PREFIX] = is_text & ~_flags(found)
    if params.ends_with is not None:
        found = compared.str.endswith(literal(params.ends_with))
        failures[FailureReason.MISSING_SUFFIX] = is_text & ~_flags(found)
    return Evaluation(present, failures)


# --- Helpers -------------------------------------------------------------------------


def _missing(values: pd.Series) -> np.ndarray:
    return values.isna().to_numpy(dtype=bool)


def _flags(values: pd.Series) -> np.ndarray:
    return values.to_numpy(dtype=bool, na_value=False)


EVALUATORS: dict[RuleType, Callable[..., Evaluation]] = {
    RuleType.REQUIRED: _required,
    RuleType.UNIQUE: _unique,
    RuleType.RANGE: _range,
    RuleType.ALLOWED_VALUES: _allowed_values,
    RuleType.DATE: _date,
    RuleType.TEXT: _text,
}
