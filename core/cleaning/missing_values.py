"""Missing-value cleaning actions (PRODUCT_SPEC.md, section 7: Missing-Value Options).

``FillMissing`` fills the missing values of selected columns with a fixed value, the
mean, the median, or the mode, or by carrying the previous or next value along the
rows. ``DropMissingRows`` removes the rows that miss a value in any selected column.

Missing means what pandas stores as missing (``NaN``, ``None``, ``pd.NA``, ``NaT``);
ordinary text such as ``"N/A"`` or ``""`` is a value, never treated as missing here.

Type preservation. A fill never changes a column's type and never alters the value it
writes, apart from the precision of float columns:

- A fixed value must suit the column: a number for numeric columns (a whole number
  within range for integer columns), ``True``/``False`` for Boolean columns, text for
  text columns, a date and time for date-time columns (with a time zone exactly when
  the column has one), a duration for duration columns, an existing category for
  categorical columns. In an object column whose values all share one kind (for
  example Boolean values imported with missing cells), the fill value must be of that
  kind; mixed or empty object columns accept any supported value.
- Mean and median need a numeric, non-Boolean column. For integer columns they are
  computed exactly (no overflow, no float rounding) and must be whole numbers: a
  fractional result is refused rather than converted, because filling it would change
  the column's type. Fill with a fixed value or the mode instead.
- Mode works for every type. Ties go to the value that appears first in the column, and
  values are compared exactly (``1``, ``1.0``, ``True`` and ``"1"`` differ).
- Forward fill carries the previous value down the rows, and backward fill carries the
  next value up, in the data's current row order (not sorted by the row labels). Leading
  (forward) or trailing (backward) missing values stay missing and are reported.

Every selected column is checked against the settings (a fixed value must fit it; mean
and median need numbers), also when it has nothing to fill. A column without missing
values is then left as it is. A mean, median, or mode of a column that has missing
values but no values at all cannot be computed and is refused.

Resolved settings record the method, the columns, per column how many cells were
filled and how many stay missing, and the value each column was filled with.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import pyarrow as pa

from core.cleaning.support import exact_key, is_object, resolve_columns, summarize, value_codes
from core.common.cleaning_types import OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError

FILL_VALUE_TYPES = (
    str,
    bool,
    int,
    float,
    Decimal,
    datetime,
    date,
    time,
    timedelta,
    pd.Timestamp,
    pd.Timedelta,
    np.bool_,
    np.integer,
    np.floating,
    np.str_,
    np.datetime64,
    np.timedelta64,
)


class FillMethod(StrEnum):
    VALUE = "value"
    MEAN = "mean"
    MEDIAN = "median"
    MODE = "mode"
    FORWARD = "forward_fill"
    BACKWARD = "backward_fill"


_STATISTICS = (FillMethod.MEAN, FillMethod.MEDIAN, FillMethod.MODE)


@dataclass(frozen=True)
class FillMissing:
    """Fill the missing values of ``columns`` (see the module documentation)."""

    columns: tuple[str, ...]
    method: FillMethod
    value: Any = None

    operation_type: ClassVar[str] = "fill_missing"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", _column_names(self.columns))
        try:
            object.__setattr__(self, "method", FillMethod(self.method))
        except ValueError:
            choices = ", ".join(method.value for method in FillMethod)
            raise CleaningConfigError(
                f'"{self.method}" is not a fill method. Choose one of: {choices}.'
            ) from None
        if self.method is FillMethod.VALUE:
            _check_fill_value(self.value)
        elif self.value is not None:
            raise CleaningConfigError(
                f"A fill value is used only with the fixed-value method, not {self.method}."
            )

    def describe(self) -> str:
        how = {
            FillMethod.VALUE: f"with {_show(self.value)}",
            FillMethod.MEAN: "with the mean",
            FillMethod.MEDIAN: "with the median",
            FillMethod.MODE: "with the most frequent value",
            FillMethod.FORWARD: "with the previous value (forward fill)",
            FillMethod.BACKWARD: "with the next value (backward fill)",
        }[self.method]
        return f"Fill missing values in {_names(self.columns)} {how}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        positions = resolve_columns(data, self.columns)
        result = data.copy(deep=False)
        filled: dict[str, int] = {}
        remaining: dict[str, int] = {}
        values: dict[str, object] = {}
        for name, position in zip(self.columns, positions, strict=True):
            column = data.iloc[:, position]
            self._check_compatible(column, name)  # also for columns with nothing to fill
            missing = np.asarray(column.isna(), dtype=bool)
            count = int(missing.sum())
            if not count:
                filled[name], remaining[name] = 0, 0
                continue
            new, value = self._fill(column, missing, name)
            _check_same_type(column, new, name)
            result.isetitem(position, new)
            left = int(np.asarray(new.isna(), dtype=bool).sum())
            filled[name], remaining[name] = count - left, left
            if value is not None:
                values[name] = value
        params: dict[str, object] = {
            "method": self.method.value,
            "columns": self.columns,
            "filled": filled,
            "remaining_missing": remaining,
        }
        if self.method in (FillMethod.VALUE, *_STATISTICS):
            params["fill_values"] = values
        return OperationResult(result, summarize(data, result, columns=positions), params)

    def _check_compatible(self, column: pd.Series, name: str) -> None:
        if self.method is FillMethod.VALUE:
            compatible_value(column, self.value, name)
        elif self.method in (FillMethod.MEAN, FillMethod.MEDIAN) and not _is_numeric(column):
            raise CleaningOperationError(
                f'The {self.method} needs numbers, but column "{name}" holds '
                f"{_kind_name(column)} values. Use a fixed value or the mode instead."
            )

    def _fill(self, column: pd.Series, missing: np.ndarray, name: str) -> tuple[pd.Series, Any]:
        if self.method is FillMethod.FORWARD:
            return column.ffill(), None
        if self.method is FillMethod.BACKWARD:
            return column.bfill(), None
        if self.method is FillMethod.VALUE:
            value = compatible_value(column, self.value, name)
        else:
            value = compatible_value(column, self._statistic(column, missing, name), name)
        new = column.fillna(value)
        if not _written_exactly(new[missing], value):
            raise CleaningOperationError(
                f'Column "{name}" cannot hold {_show(value)} without changing it.'
            )
        return new, value

    def _statistic(self, column: pd.Series, missing: np.ndarray, name: str) -> object:
        present = column[~missing]
        if not len(present):
            raise CleaningOperationError(
                f'Column "{name}" has no values, so its {self.method} cannot be computed.'
            )
        if self.method is FillMethod.MODE:
            codes = value_codes(present)
            winner = int(np.argmax(np.bincount(codes)))  # the first of tied values
            return present.iloc[int(np.flatnonzero(codes == winner)[0])]
        if pd.api.types.is_integer_dtype(column.dtype):
            return _whole_number(_exact_statistic(present, self.method), self.method, name)
        statistic = present.mean() if self.method is FillMethod.MEAN else present.median()
        if not math.isfinite(float(statistic)):
            raise CleaningOperationError(
                f'The {self.method} of column "{name}" is not a finite number.'
            )
        return statistic


@dataclass(frozen=True)
class DropMissingRows:
    """Remove every row that misses a value in any of ``columns``; rows keep their labels."""

    columns: tuple[str, ...]

    operation_type: ClassVar[str] = "drop_missing_rows"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", _column_names(self.columns))

    def describe(self) -> str:
        return f"Remove rows with missing values in {_names(self.columns)}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        positions = resolve_columns(data, self.columns)
        missing = np.zeros(len(data), dtype=bool)
        per_column = {}
        for name, position in zip(self.columns, positions, strict=True):
            column_missing = np.asarray(data.iloc[:, position].isna(), dtype=bool)
            per_column[name] = int(column_missing.sum())
            missing |= column_missing
        kept = np.flatnonzero(~missing)
        result = data if len(kept) == len(data) else data.iloc[kept]
        params = {
            "columns": self.columns,
            "removed_rows": int(missing.sum()),
            "missing_by_column": per_column,
        }
        return OperationResult(result, summarize(data, result, kept_rows=kept), params)


# --- Fill values ---------------------------------------------------------------------


def compatible_value(column: pd.Series, value: object, name: str) -> object:
    """``value`` as the column stores it, or ``CleaningOperationError`` if it does not fit."""
    dtype = column.dtype
    if isinstance(dtype, pd.CategoricalDtype):
        if value in dtype.categories:
            return value
        raise _mismatch(name, value, "one of its categories")
    if is_object(column):
        return _object_value(column, value, name)
    if pd.api.types.is_bool_dtype(dtype):
        if isinstance(value, bool | np.bool_):
            return _arrow_checked(dtype, bool(value), name)
        raise _mismatch(name, value, "True or False")
    if pd.api.types.is_integer_dtype(dtype):
        return _arrow_checked(dtype, _integer_value(dtype, value, name), name)
    if pd.api.types.is_float_dtype(dtype):
        if isinstance(value, Decimal):
            value = float(value)  # decimal columns store binary floats anyway
        if not _is_number(value):
            raise _mismatch(name, value, "a number")
        if isinstance(value, int | np.integer) and float(value) != value:
            raise _mismatch(name, value, "a number it can store exactly")
        if isinstance(dtype, pd.ArrowDtype):
            return pa.scalar(float(value), type=dtype.pyarrow_dtype).as_py()
        numpy_dtype = getattr(dtype, "numpy_dtype", dtype)
        return numpy_dtype.type(value)
    if _is_text_dtype(dtype):
        if isinstance(value, str):
            return str(value)
        raise _mismatch(name, value, "text")
    if (
        isinstance(dtype, pd.DatetimeTZDtype)
        or pd.api.types.is_datetime64_dtype(dtype)
        or (isinstance(dtype, pd.ArrowDtype) and pa.types.is_timestamp(dtype.pyarrow_dtype))
    ):
        # Checked here, not by Arrow, which would read a time without a zone as UTC.
        return _datetime_value(dtype, value, name)
    if pd.api.types.is_timedelta64_dtype(dtype):
        if isinstance(value, timedelta | np.timedelta64):
            return _in_unit(pd.Timedelta(value), _unit(dtype), value, name, "a duration")
        raise _mismatch(name, value, "a duration")
    if isinstance(dtype, pd.ArrowDtype):
        return _arrow_checked(dtype, value, name)
    raise CleaningOperationError(
        f'Column "{name}" has the type {dtype}, whose missing values cannot be filled.'
    )


def _integer_value(dtype, value: object, name: str) -> int:
    if isinstance(value, float | np.floating | Decimal) and _is_whole(value):
        value = int(value)
    if not isinstance(value, int | np.integer) or isinstance(value, bool | np.bool_):
        raise _mismatch(name, value, "a whole number")
    value = int(value)
    numpy_dtype = getattr(dtype, "numpy_dtype", dtype)
    if isinstance(numpy_dtype, np.dtype) and numpy_dtype.kind in "iu":
        limits = np.iinfo(numpy_dtype)
        if not limits.min <= value <= limits.max:
            raise _mismatch(name, value, f"a whole number from {limits.min} to {limits.max}")
    return value


def _datetime_value(dtype, value: object, name: str) -> pd.Timestamp:
    if not isinstance(value, date | np.datetime64) or isinstance(value, time):
        raise _mismatch(name, value, "a date and time")
    try:
        stamp = pd.Timestamp(value)
    except (ValueError, OverflowError) as exc:
        raise _mismatch(name, value, "a date and time in its range") from exc
    zone = getattr(dtype, "tz", None)
    if zone is None and isinstance(dtype, pd.ArrowDtype):
        zone = getattr(dtype.pyarrow_dtype, "tz", None)
    if zone is None:
        if stamp.tzinfo is not None:
            raise _mismatch(name, value, "a date and time without a time zone")
    elif stamp.tzinfo is None:
        raise _mismatch(name, value, "a date and time with a time zone")
    else:
        stamp = stamp.tz_convert(zone)
    return _in_unit(stamp, _unit(dtype), value, name, "a date and time")


def _unit(dtype) -> str | None:
    """The time unit a date-time or duration column stores (``us``, ``ns``, ...)."""
    if isinstance(dtype, pd.ArrowDtype):
        return getattr(dtype.pyarrow_dtype, "unit", None)
    if isinstance(dtype, pd.DatetimeTZDtype):
        return dtype.unit
    if isinstance(dtype, np.dtype) and dtype.kind in "mM":
        return np.datetime_data(dtype)[0]
    return None


def _in_unit(moment, unit: str | None, value: object, name: str, what: str):
    """``moment`` in the column's unit, refused if that would round it (or overflow)."""
    if unit is None:
        return moment
    try:
        return moment.as_unit(unit, round_ok=False)
    except (ValueError, OverflowError) as exc:
        raise _mismatch(name, value, f"{what} it can store exactly (in {unit})") from exc


def _object_value(column: pd.Series, value: object, name: str) -> object:
    kinds = {_value_kind(item) for item in column.dropna().array}
    if len(kinds) != 1:
        return value  # mixed or only missing values: any supported value
    (kind,) = kinds
    given = _value_kind(value)
    if given == kind:
        return value
    if kind == "decimal" and given == "integer" and float(value) == value:
        return float(value)
    raise _mismatch(name, value, f"a {kind} value like its other values")


def _arrow_checked(dtype, value: object, name: str) -> object:
    """For Arrow columns, the value only if Arrow stores it unchanged."""
    if not isinstance(dtype, pd.ArrowDtype):
        return value
    try:
        stored = pa.scalar(value, type=dtype.pyarrow_dtype).as_py()
    except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError, ValueError, OverflowError) as exc:
        raise _mismatch(name, value, f"a {dtype.pyarrow_dtype} value") from exc
    if stored != value:
        raise _mismatch(name, value, f"a {dtype.pyarrow_dtype} value it can store exactly")
    return stored


def _check_fill_value(value: object) -> None:
    if value is None or _is_missing(value):
        raise CleaningConfigError("Choose a fill value; a missing value cannot fill gaps.")
    if not isinstance(value, FILL_VALUE_TYPES):
        raise CleaningConfigError(
            f"A fill value must be text, a number, True or False, or a date, time, or "
            f"duration, not {type(value).__name__}."
        )


# --- Statistics ----------------------------------------------------------------------


def _exact_statistic(present: pd.Series, method: FillMethod) -> Fraction:
    values = sorted(int(item) for item in present.array)
    if method is FillMethod.MEAN:
        return Fraction(sum(values), len(values))
    middle = len(values) // 2
    if len(values) % 2:
        return Fraction(values[middle])
    return Fraction(values[middle - 1] + values[middle], 2)


def _whole_number(statistic: Fraction, method: FillMethod, name: str) -> int:
    if statistic.denominator != 1:
        raise CleaningOperationError(
            f'The {method} of column "{name}" is {float(statistic):g}, which is not a whole '
            "number, so this integer column cannot hold it without changing its type. Fill "
            "with a fixed value or the mode instead."
        )
    return int(statistic)


# --- Helpers -------------------------------------------------------------------------


def _column_names(columns: Iterable[str]) -> tuple[str, ...]:
    if isinstance(columns, str):
        columns = (columns,)
    names = tuple(columns)
    if not names:
        raise CleaningConfigError("Select at least one column.")
    if not all(isinstance(name, str) and name for name in names):
        raise CleaningConfigError("Columns must be given by their names.")
    if len(set(names)) != len(names):
        raise CleaningConfigError("Each column can be selected only once.")
    return names


def _check_same_type(before: pd.Series, after: pd.Series, name: str) -> None:
    if after.dtype != before.dtype:
        raise CleaningOperationError(
            f'Filling column "{name}" would change its type from {before.dtype} to '
            f"{after.dtype}, so nothing was changed."
        )


def _written_exactly(written: pd.Series, value: object) -> bool:
    if is_object(written):
        return all(exact_key(item) == exact_key(value) for item in written.array)
    return bool(np.asarray(written == value, dtype=bool).all())


def _is_numeric(column: pd.Series) -> bool:
    dtype = column.dtype
    return (
        pd.api.types.is_numeric_dtype(dtype)
        and not pd.api.types.is_bool_dtype(dtype)
        and not pd.api.types.is_complex_dtype(dtype)
        and not is_object(column)
    )


def _is_whole(value: float | np.floating | Decimal) -> bool:
    try:
        return value == int(value)
    except (ValueError, OverflowError):  # NaN or infinity
        return False


def _is_number(value: object) -> bool:
    return isinstance(value, int | float | np.integer | np.floating) and not isinstance(
        value, bool | np.bool_
    )


def _is_text_dtype(dtype) -> bool:
    if isinstance(dtype, pd.StringDtype):
        return True
    return isinstance(dtype, pd.ArrowDtype) and (
        pa.types.is_string(dtype.pyarrow_dtype) or pa.types.is_large_string(dtype.pyarrow_dtype)
    )


def _value_kind(value: object) -> str:
    if isinstance(value, bool | np.bool_):
        return "Boolean"
    if isinstance(value, int | np.integer):
        return "integer"
    if isinstance(value, float | np.floating | Decimal | Fraction):
        return "decimal"
    if isinstance(value, str):
        return "text"
    if isinstance(value, datetime | np.datetime64):
        return "date-time"
    if isinstance(value, date):
        return "date"
    if isinstance(value, time):
        return "time"
    if isinstance(value, timedelta | np.timedelta64):
        return "duration"
    return type(value).__name__


def _kind_name(column: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(column.dtype):
        return "True/False"
    if _is_text_dtype(column.dtype) or is_object(column):
        return "text or mixed"
    return str(column.dtype)


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _mismatch(name: str, value: object, expected: str) -> CleaningOperationError:
    return CleaningOperationError(
        f'Column "{name}" cannot be filled with {_show(value)}: it needs {expected}.'
    )


def _show(value: object) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)


def _names(columns: tuple[str, ...]) -> str:
    return ", ".join(f'"{name}"' for name in columns)
