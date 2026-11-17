"""Setting values that must fit a column: the shared type rules of cleaning actions.

``compatible_value`` returns a value as a column stores it, or refuses it
(``CleaningOperationError``) when the column cannot hold it without changing its type
or the value: a number for numeric columns (a whole number within range for integer
columns), ``True``/``False`` for Boolean columns, text for text columns, a date and time
for date-time columns (with a time zone exactly when the column has one, and no finer
than the column's time unit), a duration for duration columns, an existing category for
categorical columns. In an object column whose values all share one kind, the value
must be of that kind; mixed or empty object columns accept any supported value. Arrow
columns must store the value unchanged. Float columns store values at their precision.

``written_exactly`` and ``check_same_type`` are the final guards after writing.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pyarrow as pa

from core.cleaning.support import exact_key, is_object
from core.common.exceptions import CleaningConfigError, CleaningOperationError

SCALAR_VALUE_TYPES = (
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


def compatible_value(column: pd.Series, value: object, name: str) -> object:
    """``value`` as the column stores it, or ``CleaningOperationError`` if it does not fit."""
    dtype = column.dtype
    if isinstance(dtype, pd.CategoricalDtype):
        if value in dtype.categories:
            return value
        raise mismatch(name, value, "one of its categories")
    if is_object(column):
        return _object_value(column, value, name)
    if pd.api.types.is_bool_dtype(dtype):
        if isinstance(value, bool | np.bool_):
            return _arrow_checked(dtype, bool(value), name)
        raise mismatch(name, value, "True or False")
    if pd.api.types.is_integer_dtype(dtype):
        return _arrow_checked(dtype, _integer_value(dtype, value, name), name)
    if pd.api.types.is_float_dtype(dtype):
        if isinstance(value, Decimal):
            value = float(value)  # decimal columns store binary floats anyway
        if not _is_number(value):
            raise mismatch(name, value, "a number")
        if isinstance(value, int | np.integer) and float(value) != value:
            raise mismatch(name, value, "a number it can store exactly")
        if isinstance(dtype, pd.ArrowDtype):
            return pa.scalar(float(value), type=dtype.pyarrow_dtype).as_py()
        numpy_dtype = getattr(dtype, "numpy_dtype", dtype)
        return numpy_dtype.type(value)
    if is_text_dtype(dtype):
        if isinstance(value, str):
            return str(value)
        raise mismatch(name, value, "text")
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
        raise mismatch(name, value, "a duration")
    if isinstance(dtype, pd.ArrowDtype):
        return _arrow_checked(dtype, value, name)
    raise CleaningOperationError(
        f'Column "{name}" has the type {dtype}, whose missing values cannot be filled.'
    )


def _integer_value(dtype, value: object, name: str) -> int:
    if isinstance(value, float | np.floating | Decimal) and _is_whole(value):
        value = int(value)
    if not isinstance(value, int | np.integer) or isinstance(value, bool | np.bool_):
        raise mismatch(name, value, "a whole number")
    value = int(value)
    numpy_dtype = getattr(dtype, "numpy_dtype", dtype)
    if isinstance(numpy_dtype, np.dtype) and numpy_dtype.kind in "iu":
        limits = np.iinfo(numpy_dtype)
        if not limits.min <= value <= limits.max:
            raise mismatch(name, value, f"a whole number from {limits.min} to {limits.max}")
    return value


def _datetime_value(dtype, value: object, name: str) -> pd.Timestamp:
    if not isinstance(value, date | np.datetime64) or isinstance(value, time):
        raise mismatch(name, value, "a date and time")
    try:
        stamp = pd.Timestamp(value)
    except (ValueError, OverflowError) as exc:
        raise mismatch(name, value, "a date and time in its range") from exc
    zone = getattr(dtype, "tz", None)
    if zone is None and isinstance(dtype, pd.ArrowDtype):
        zone = getattr(dtype.pyarrow_dtype, "tz", None)
    if zone is None:
        if stamp.tzinfo is not None:
            raise mismatch(name, value, "a date and time without a time zone")
    elif stamp.tzinfo is None:
        raise mismatch(name, value, "a date and time with a time zone")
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
        raise mismatch(name, value, f"{what} it can store exactly (in {unit})") from exc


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
    raise mismatch(name, value, f"a {kind} value like its other values")


def _arrow_checked(dtype, value: object, name: str) -> object:
    """For Arrow columns, the value only if Arrow stores it unchanged."""
    if not isinstance(dtype, pd.ArrowDtype):
        return value
    try:
        stored = pa.scalar(value, type=dtype.pyarrow_dtype).as_py()
    except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError, ValueError, OverflowError) as exc:
        raise mismatch(name, value, f"a {dtype.pyarrow_dtype} value") from exc
    if stored != value:
        raise mismatch(name, value, f"a {dtype.pyarrow_dtype} value it can store exactly")
    return stored


def check_scalar_value(value: object, role: str = "fill value") -> None:
    """Refuse (``CleaningConfigError``) a setting value that is missing or not a scalar."""
    if value is None or _is_missing(value):
        raise CleaningConfigError(f"Choose a {role}; it cannot be a missing value.")
    if not isinstance(value, SCALAR_VALUE_TYPES):
        raise CleaningConfigError(
            f"A {role} must be text, a number, True or False, or a date, time, or "
            f"duration, not {type(value).__name__}."
        )


def check_same_type(before: pd.Series, after: pd.Series, name: str) -> None:
    if after.dtype != before.dtype:
        raise CleaningOperationError(
            f'Filling column "{name}" would change its type from {before.dtype} to '
            f"{after.dtype}, so nothing was changed."
        )


def written_exactly(written: pd.Series, value: object) -> bool:
    if is_object(written):
        return all(exact_key(item) == exact_key(value) for item in written.array)
    return bool(np.asarray(written == value, dtype=bool).all())


def _is_whole(value: float | np.floating | Decimal) -> bool:
    try:
        return value == int(value)
    except (ValueError, OverflowError):  # NaN or infinity
        return False


def _is_number(value: object) -> bool:
    return isinstance(value, int | float | np.integer | np.floating) and not isinstance(
        value, bool | np.bool_
    )


def is_numeric_column(column: pd.Series) -> bool:
    """Numeric and not Boolean, complex, or object (the columns arithmetic applies to)."""
    dtype = column.dtype
    return (
        pd.api.types.is_numeric_dtype(dtype)
        and not pd.api.types.is_bool_dtype(dtype)
        and not pd.api.types.is_complex_dtype(dtype)
        and not is_object(column)
    )


def is_text_dtype(dtype) -> bool:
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


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def mismatch(name: str, value: object, expected: str) -> CleaningOperationError:
    return CleaningOperationError(
        f'Column "{name}" cannot hold {show_value(value)}: it needs {expected}.'
    )


def show_value(value: object) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)
