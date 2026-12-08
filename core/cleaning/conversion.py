"""Data-type conversion (PRODUCT_SPEC.md, section 7: Data-Type Conversion).

``ConvertType`` converts selected columns to one of five targets. It is not a generic
cast: each target accepts specific sources, parses with the definitions Import and
Profiling use, and is all or nothing. If any value of a column cannot be converted
exactly, the action is refused with the number of such values by reason and examples
(with their row numbers, counted from 1), and nothing changes. A value is never
silently turned into a missing value, a zero, or a rounded number. Missing values stay
missing.

========== ========= ===================================================================
Target     Type      Accepted values
========== ========= ===================================================================
integer    Int64     Whole numbers within the 64-bit range: number text, integers, and
                     decimals without a fractional part.
decimal    float64   Numbers a decimal column stores exactly: number text with at most
                     15 significant digits, integers up to 2**53, and other decimals.
boolean    boolean   ``True``/``False`` (and Boolean values); the text ``True``, ``TRUE``,
                     ``true``, ``False``, ``FALSE``, ``false``; the numbers 0 and 1.
datetime   datetime  Dates and times; text in one date format (below). An optional
           [us]      time zone is applied to values without one.
text       str       Every value, written as text (below).
========== ========= ===================================================================

Number text is ``core.profiling.semantic_types.NUMBER_PATTERN`` (plain decimal
notation, optionally with an exponent; no thousands separators, currency, or percent
signs), read after removing surrounding spaces, as Profiling does. A leading zero
(``007``) is refused: such values are codes, and converting them would change them.
Writing style may change (``1.50`` becomes 1.5, ``1e3`` becomes 1000).

Dates (BUG-005). Text must match one of Profiling's ``DATE_FORMATS``, in one of three
modes:

- Specific format (``date_format``): every value must be in that format (strict, as
  before).
- Detect automatically (no format): each value is read in the one supported format it
  matches, so a column may mix formats (``2025-01-01`` and ``01/30/2025``).
- Mixed formats (``date_formats``): as Detect, limited to the chosen formats (at most
  one of DD/MM/YYYY and MM/DD/YYYY, which fixes the day/month order).

Slash dates (``03/04/2025``) are read day first or month first. A value valid in only
one order (``01/30/2025``) is read in that order; a value that reads as two different
dates is ambiguous and is never guessed, also when other values of the column suggest
an order: Detect then needs ``day_order`` ("day_first" or "month_first"), which is
applied to every slash date (one valid only in the other order is then an invalid
value). Values valid only day first and others valid only month first also need an
order. ``read_dates`` reports all of this before converting (formats with counts,
ambiguous, invalid, and missing values, and examples), each value counted once. A value
that is not a real calendar date (``2025-02-29``) is invalid, distinguished from text in
no supported format. Text with a time-zone offset is not recognized. ``timezone`` (an IANA name such
as ``Europe/Paris``) states the zone that times without a zone are in; times that do not
exist or are ambiguous in that zone (daylight-saving changes) are refused. A column
that already has a time zone is never moved to another one.

Text. Booleans become ``True``/``False``; integers their digits; decimals the shortest
text that reads back as the same number, without a trailing ``.0``; date-times
``YYYY-MM-DD`` when no value has a time of day, otherwise ISO 8601 with a space (and
the offset for zoned values); durations pandas' notation (``0 days 01:00:00``). Byte
strings and other objects are refused.

A column already of the target kind (any integer type for ``integer``, any float type
for ``decimal``, any Boolean type for ``boolean``, a date-time type for ``datetime``
without a time zone to apply, the ``str`` type for ``text``) is left unchanged. Object
and categorical columns are converted value by value.

Summary: every non-missing cell of a converted column counts as changed (its type
changes, and possibly its form). Resolved settings record the target, the columns, per
column the types before and after and the number of converted values, the unchanged
columns, the date format used per column, and the time zone.
"""

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fractions import Fraction
from typing import ClassVar, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from core.cleaning.support import column_names, is_object, quoted_names, resolve_columns
from core.cleaning.values import is_text_dtype
from core.common.cleaning_types import DATE_EXAMPLES, ChangeSummary, DateReading, OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError
from core.ingestion.column_types import FALSE_VALUES, TRUE_VALUES
from core.profiling.semantic_types import DATE_FORMATS, LEADING_ZERO_PATTERN, NUMBER_PATTERN

MAX_EXAMPLES: Final = 3
INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1
TEXT_DTYPE: Final = pd.StringDtype(na_value=np.nan)  # the text type of imported columns
_DAY_FIRST, _MONTH_FIRST = "%d/%m/%Y", "%m/%d/%Y"
_FORMATS: Final = {fmt.code: fmt for fmt in DATE_FORMATS}
_FORMAT_LABELS: Final = {fmt.label: fmt for fmt in DATE_FORMATS}
_NUMBER: Final = re.compile(NUMBER_PATTERN)
_LEADING_ZERO: Final = re.compile(LEADING_ZERO_PATTERN)
_SHAPES: Final = {fmt.code: re.compile(fmt.shape) for fmt in DATE_FORMATS}


class DayOrder(StrEnum):
    """How slash dates (``03/04/2025``) are read when the order must be chosen."""

    DAY_FIRST = "day_first"
    MONTH_FIRST = "month_first"

    @property
    def label(self) -> str:
        return {"day_first": "Day first (DD/MM/YYYY)", "month_first": "Month first (MM/DD/YYYY)"}[
            self.value
        ]

    @property
    def code(self) -> str:
        return _DAY_FIRST if self is DayOrder.DAY_FIRST else _MONTH_FIRST


_ORDER_OF: Final = {_DAY_FIRST: DayOrder.DAY_FIRST, _MONTH_FIRST: DayOrder.MONTH_FIRST}


class TargetType(StrEnum):
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATETIME = "datetime"
    TEXT = "text"

    @property
    def label(self) -> str:
        return {"datetime": "Date/time"}.get(self.value, self.value.capitalize())


@dataclass(frozen=True)
class ConvertType:
    """Convert ``columns`` to ``target`` (see the module documentation)."""

    columns: tuple[str, ...]
    target: TargetType
    date_format: str | None = None
    timezone: str | None = None
    date_formats: tuple[str, ...] = ()
    day_order: DayOrder | None = None

    operation_type: ClassVar[str] = "convert_type"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        try:
            object.__setattr__(self, "target", TargetType(self.target))
        except ValueError:
            choices = ", ".join(target.value for target in TargetType)
            raise CleaningConfigError(
                f'"{self.target}" is not a conversion target. Choose one of: {choices}.'
            ) from None
        dated = self.date_format or self.timezone or self.date_formats or self.day_order
        if self.target is not TargetType.DATETIME and dated:
            raise CleaningConfigError(
                "A date format and a time zone apply only to conversions to Date/time."
            )
        if self.date_format is not None:
            object.__setattr__(self, "date_format", _format_code(self.date_format))
        formats = self.date_formats
        if isinstance(formats, str) or not isinstance(formats, Iterable):
            raise CleaningConfigError("Mixed date formats must be a list of formats.")
        codes = tuple(dict.fromkeys(_format_code(code) for code in formats))
        object.__setattr__(self, "date_formats", codes)
        if codes and self.date_format is not None:
            raise CleaningConfigError("Choose one format, or several mixed formats, not both.")
        if {_DAY_FIRST, _MONTH_FIRST} <= set(codes):
            raise CleaningConfigError(
                "Mixed formats can include DD/MM/YYYY or MM/DD/YYYY, not both: a date such "
                "as 03/04/2025 would have two meanings. Choose the day/month order."
            )
        if self.day_order is not None:
            try:
                object.__setattr__(self, "day_order", DayOrder(self.day_order))
            except ValueError:
                raise CleaningConfigError(
                    f'"{self.day_order}" is not a day/month order: use day_first or month_first.'
                ) from None
            if self.date_format is not None or codes:
                raise CleaningConfigError(
                    "A day/month order is chosen with Detect automatically; a chosen format "
                    "already fixes it."
                )
        if self.timezone is not None:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError, TypeError):
                raise CleaningConfigError(
                    f'"{self.timezone}" is not a known time zone. Use a name such as '
                    '"Europe/Paris" or "UTC".'
                ) from None

    def describe(self) -> str:
        text = f"Convert {quoted_names(self.columns)} to {self.target.label}"
        if self.date_format:
            text += f" (format {_FORMATS[self.date_format].label})"
        if self.date_formats:
            labels = ", ".join(_FORMATS[code].label for code in self.date_formats)
            text += f" (formats {labels})"
        if self.day_order:
            text += f" (slash dates read {_order_words(self.day_order.code)})"
        if self.timezone:
            text += f" in the time zone {self.timezone}"
        return text

    def apply(self, data: pd.DataFrame) -> OperationResult:
        positions = resolve_columns(data, self.columns)
        result = data.copy(deep=False)
        converted: dict[str, int] = {}
        dtypes: dict[str, tuple[str, str]] = {}
        formats: dict[str, str] = {}
        unchanged: list[str] = []
        for name, position in zip(self.columns, positions, strict=True):
            column = data.iloc[:, position]
            if self._already_converted(column):
                unchanged.append(name)
                continue
            new, used_format = self._convert(column, name)
            result.isetitem(position, new)
            converted[name] = int((~np.asarray(column.isna(), dtype=bool)).sum())
            dtypes[name] = (str(column.dtype), str(new.dtype))
            if used_format:
                formats[name] = used_format
        names = tuple(str(label) for label in data.columns)
        summary = ChangeSummary(
            len(data), len(data), names, names, cells_changed=sum(converted.values())
        )
        params = {
            "target": self.target.value,
            "columns": self.columns,
            "converted": converted,
            "dtypes": dtypes,
            "unchanged": tuple(unchanged),
            "date_formats": formats,
            "timezone": self.timezone,
            "day_order": self.day_order.value if self.day_order else None,
        }
        return OperationResult(result, summary, params)

    # --- Dispatch --------------------------------------------------------------------

    def _already_converted(self, column: pd.Series) -> bool:
        dtype = column.dtype
        if isinstance(dtype, pd.CategoricalDtype) or is_object(column):
            return False
        if self.target is TargetType.INTEGER:
            return pd.api.types.is_integer_dtype(dtype) and not pd.api.types.is_bool_dtype(dtype)
        if self.target is TargetType.DECIMAL:
            return pd.api.types.is_float_dtype(dtype)
        if self.target is TargetType.BOOLEAN:
            return pd.api.types.is_bool_dtype(dtype)
        if self.target is TargetType.DATETIME:
            if not _is_datetime(dtype):
                return False
            zone = _zone_of(dtype)  # a requested zone is applied to naive columns only
            return self.timezone is None or (zone is not None and str(zone) == self.timezone)
        return dtype == TEXT_DTYPE

    def _convert(self, column: pd.Series, name: str) -> tuple[pd.Series, str | None]:
        if isinstance(column.dtype, pd.CategoricalDtype):
            column = column.astype(object)  # convert the category values themselves
        if self.target is TargetType.DATETIME:
            return self._to_datetime(column, name)
        if self.target is TargetType.TEXT:
            return to_text(column, name), None
        converter = {
            TargetType.INTEGER: _integer,
            TargetType.DECIMAL: _decimal,
            TargetType.BOOLEAN: _boolean,
        }[self.target]
        values, failures = _convert_values(column, converter)
        _refuse(failures, name, self.target)
        dtype = {
            TargetType.INTEGER: "Int64",
            TargetType.DECIMAL: "float64",
            TargetType.BOOLEAN: "boolean",
        }[self.target]
        array = pd.array(values, dtype=dtype) if dtype != "float64" else _floats(values)
        return pd.Series(array, index=column.index, name=column.name), None

    def _to_datetime(self, column: pd.Series, name: str) -> tuple[pd.Series, str | None]:
        if _is_datetime(column.dtype):
            if _zone_of(column.dtype) is not None:
                raise CleaningOperationError(
                    f'Column "{name}" already has the time zone {_zone_of(column.dtype)}; it is '
                    "not moved to another one."
                )
            stamps = column  # keep the column's own unit: changing it could round values
            if isinstance(column.dtype, pd.ArrowDtype):
                stamps = column.astype(f"datetime64[{column.dtype.pyarrow_dtype.unit}]")
            return self._localized(stamps, name), None
        if self.date_format is None:
            return self._to_datetime_detected(column, name)
        values = list(column.array)
        texts = {
            position: value.strip()
            for position, value in enumerate(values)
            if isinstance(value, str)
        }
        parse = _date_parser()  # repeated texts parsed once, for this conversion only
        date_format = self.date_format
        stamps: list[object] = [None] * len(values)
        failures: list[tuple[int, object, str]] = []
        zones: set[str] = set()
        for position, value in enumerate(values):
            if _is_missing(value):
                continue
            if position in texts:
                stamps[position] = parse(texts[position], date_format)
                if stamps[position] is None:
                    failures.append((position, value, "is not a date in the chosen format"))
            elif isinstance(value, datetime | date | np.datetime64) and not isinstance(value, time):
                stamp = pd.Timestamp(value)
                zones.add(str(stamp.tzinfo))
                stamps[position] = stamp
            else:
                failures.append((position, value, "is not a date"))
        _refuse(failures, name, TargetType.DATETIME)
        _refuse_zoned(zones, name)
        return self._localized(_stamp_series(stamps, column), name), _FORMATS[date_format].label

    def _to_datetime_detected(self, column: pd.Series, name: str) -> tuple[pd.Series, str]:
        """Detect automatically or Mixed formats: each value in the format it matches."""
        reading, stamps, failures = _read(column, name, self.date_formats, self.day_order)
        if reading.needs_order:
            raise CleaningOperationError(_order_message(reading))
        if (
            reading.values
            and not reading.convertible
            and all(reason == _UNSUPPORTED for _, _, reason in failures)
        ):
            raise CleaningOperationError(
                f'Column "{name}" holds no dates in a supported format, so it cannot be '
                "converted to Date/time."
            )
        _refuse(failures, name, TargetType.DATETIME)
        zones = {str(stamp.tzinfo) for stamp in stamps if stamp is not None}
        _refuse_zoned(zones, name)
        used = ", ".join(
            label if len(reading.formats) == 1 else f"{label} ({count:,})"
            for label, count in reading.formats
        )
        if reading.order:
            used += f"; slash dates read {_order_words(DayOrder(reading.order).code)}"
        return self._localized(_stamp_series(stamps, column), name), used

    def _localized(self, series: pd.Series, name: str) -> pd.Series:
        if self.timezone is None:
            return series
        try:
            return series.dt.tz_localize(self.timezone, ambiguous="raise", nonexistent="raise")
        except (ValueError, OverflowError) as exc:  # pandas' DST errors are ValueErrors
            raise CleaningOperationError(
                f'Column "{name}" holds a time that does not exist or is ambiguous in the '
                f"time zone {self.timezone} (a daylight-saving change): {exc}."
            ) from exc


# --- Reading dates (BUG-005) ----------------------------------------------------------

_UNSUPPORTED: Final = "is not a date in a supported format"
_NOT_CHOSEN: Final = "is not in one of the chosen formats"
_NOT_CALENDAR: Final = "is not a real calendar date"
_NATIVE: Final = "Date values"
_SLASH: Final = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")


def read_dates(
    column: pd.Series,
    name: str,
    *,
    date_formats: Iterable[str] = (),
    day_order: DayOrder | str | None = None,
) -> DateReading:
    """How ``column`` reads as dates with Detect automatically (no ``date_formats``) or
    Mixed formats, and ``day_order``: what Convert type would do, without converting.
    Raises ``CleaningConfigError`` for an unknown format or order."""
    probe = ConvertType(
        (name,),
        TargetType.DATETIME,
        date_formats=tuple(date_formats),
        day_order=day_order or None,
    )
    if isinstance(column.dtype, pd.CategoricalDtype):
        column = column.astype(object)
    if _is_datetime(column.dtype):
        present = int(column.notna().sum())
        return DateReading(name, present, len(column) - present, ((_NATIVE, present),))
    return _read(column, name, probe.date_formats, probe.day_order)[0]


def _read(
    column: pd.Series, name: str, codes: tuple[str, ...], order: DayOrder | None
) -> tuple[DateReading, list, list]:
    """The reading of every value, the date of each (None if none), and the failures."""
    allowed = codes or tuple(fmt.code for fmt in DATE_FORMATS)
    plain = [code for code in allowed if code not in (_DAY_FIRST, _MONTH_FIRST)]
    slash = [code for code in allowed if code in (_DAY_FIRST, _MONTH_FIRST)]
    parse = _date_parser()

    def classify(text: str) -> tuple[str, object, object]:
        """(kind, value or (day-first, month-first), format) for one distinct text."""
        for code in plain:
            stamp = parse(text, code)
            if stamp is not None:
                return "date", stamp, code
        if slash and _SLASH.fullmatch(text):
            day = parse(text, _DAY_FIRST) if _DAY_FIRST in slash else None
            month = parse(text, _MONTH_FIRST) if _MONTH_FIRST in slash else None
            if len(slash) == 1:
                stamp = day if day is not None else month
                if stamp is None:
                    return "invalid", _NOT_CALENDAR, None
                return "date", stamp, slash[0]
            if day is None and month is None:
                return "invalid", _NOT_CALENDAR, None
            if day is None:
                return "month", month, _MONTH_FIRST
            if month is None:
                return "day", day, _DAY_FIRST
            if day == month:
                return "same", day, None
            return "ambiguous", (day, month), None
        if any(_SHAPES[code].fullmatch(text) for code in allowed):
            return "invalid", _NOT_CALENDAR, None
        if codes and any(shape.fullmatch(text) for shape in _SHAPES.values()):
            return "invalid", _NOT_CHOSEN, None
        return "invalid", _UNSUPPORTED, None

    values = list(column.array)
    kinds: dict[str, tuple[str, object, object]] = {}
    found: list[tuple[int, object, tuple | None]] = []  # (position, value, classified)
    missing = 0
    for position, value in enumerate(values):
        if _is_missing(value):
            missing += 1
        elif isinstance(value, str):
            text = value.strip()
            if text not in kinds:
                kinds[text] = classify(text)
            found.append((position, value, kinds[text]))
        elif isinstance(value, datetime | date | np.datetime64) and not isinstance(value, time):
            found.append((position, value, ("native", pd.Timestamp(value), None)))
        else:
            found.append((position, value, ("invalid", "is not a date", None)))
    day_only = sum(1 for *_, c in found if c[0] == "day")
    month_only = sum(1 for *_, c in found if c[0] == "month")
    ambiguous = [(p, v) for p, v, c in found if c[0] == "ambiguous"]
    both = len(slash) == 2
    needs_order = both and order is None and bool(ambiguous or (day_only and month_only))
    if order is not None:
        chosen = order.code
    elif both and not needs_order:  # every slash date fits one order only (or either)
        chosen = _DAY_FIRST if day_only else _MONTH_FIRST if month_only else None
    else:
        chosen = None
    stamps: list[object] = [None] * len(values)
    failures: list[tuple[int, object, str]] = []
    counts: dict[str, int] = {}
    examples: dict[str, tuple[str, str, str]] = {}
    awaiting = 0
    for position, value, (kind, read, code) in found:
        if kind == "invalid":
            failures.append((position, value, read))
            continue
        stamp, label = read, None
        if kind == "native":
            label = _NATIVE
        elif kind == "same":
            label = _FORMATS[chosen].label if chosen else "DD/MM/YYYY or MM/DD/YYYY (same date)"
        elif kind in ("day", "month", "ambiguous"):
            if needs_order:
                awaiting += 1
                continue
            if kind == "ambiguous":
                stamp = read[0] if chosen == _DAY_FIRST else read[1]
            elif code != chosen:
                failures.append(
                    (position, value, f"is not a valid date when read {_order_words(chosen)}")
                )
                continue
            label = _FORMATS[chosen].label
        else:
            label = _FORMATS[code].label
        stamps[position] = stamp
        counts[label] = counts.get(label, 0) + 1
        if label not in examples and len(examples) < DATE_EXAMPLES:
            examples[label] = (label, str(value), _stamp_text(stamp, stamp == stamp.normalize()))
    reasons: dict[str, int] = {}
    for _, _, reason in failures:
        reasons[reason] = reasons.get(reason, 0) + 1
    reading = DateReading(
        column=name,
        values=len(found),
        missing=missing,
        formats=tuple(sorted(counts.items(), key=lambda item: -item[1])),
        awaiting_order=awaiting,
        ambiguous=len(ambiguous),
        ambiguous_examples=tuple((p + 1, str(v)) for p, v in ambiguous[:DATE_EXAMPLES]),
        day_first_only=day_only,
        month_first_only=month_only,
        invalid=len(failures),
        invalid_reasons=tuple(reasons.items()),
        invalid_examples=tuple((p + 1, str(v), r) for p, v, r in failures[:DATE_EXAMPLES]),
        order=None if not both or chosen is None else _ORDER_OF[chosen].value,
        needs_order=needs_order,
        examples=tuple(examples.values()),
    )
    return reading, stamps, failures


def _order_words(code: str) -> str:
    return "day first" if code == _DAY_FIRST else "month first"


def _order_message(reading: DateReading) -> str:
    parts = []
    if reading.ambiguous:
        (row, text), *_ = reading.ambiguous_examples
        parts.append(
            f"{_counted(reading.ambiguous, 'can be read day first or month first')} "
            f'(for example "{text}", row {row})'
        )
    if reading.month_first_only:
        parts.append(f"{reading.month_first_only:,} can only be read month first")
    if reading.day_first_only:
        parts.append(f"{reading.day_first_only:,} can only be read day first")
    return (
        f'Column "{reading.column}" holds slash dates whose day/month order must be chosen: '
        + "; ".join(parts)
        + ". Choose Day first or Month first (or a format); dates are never guessed. "
        "Nothing was changed."
    )


def _format_code(value: object) -> str:
    found = _FORMATS.get(value) or _FORMAT_LABELS.get(value)
    if found is None:
        labels = ", ".join(fmt.label for fmt in DATE_FORMATS)
        raise CleaningConfigError(
            f'"{value}" is not a supported date format. Choose one of: {labels}.'
        )
    return found.code


def _stamp_series(stamps: list, column: pd.Series) -> pd.Series:
    return pd.Series(
        pd.array([pd.NaT if stamp is None else stamp for stamp in stamps], dtype="datetime64[us]"),
        index=column.index,
        name=column.name,
    )


def _refuse_zoned(zones: set[str], name: str) -> None:
    if any(zone != "None" for zone in zones):
        raise CleaningOperationError(
            f'Column "{name}" holds dates with a time zone; such columns are not '
            "converted, so no time zone is lost or assumed."
        )


# --- Value converters ----------------------------------------------------------------


def _convert_values(column: pd.Series, converter) -> tuple[list, list]:
    values: list[object] = [None] * len(column)
    failures: list[tuple[int, object, str]] = []
    for position, value in enumerate(column.array):
        if _is_missing(value):
            continue
        converted, reason = converter(value)
        if reason is None:
            values[position] = converted
        else:
            failures.append((position, value, reason))
    return values, failures


def _integer(value: object) -> tuple[object, str | None]:
    number, reason = _number(value)
    if reason:
        return None, reason
    if isinstance(number, float):
        if not math.isfinite(number):
            return None, "is not a finite number"
        if not number.is_integer():
            return None, "is not a whole number"
        number = int(number)
    elif isinstance(number, Decimal):
        if number != number.to_integral_value():
            return None, "is not a whole number"
        number = int(number)
    if not INT64_MIN <= number <= INT64_MAX:
        return None, "is outside the integer range"
    return number, None


def _decimal(value: object) -> tuple[object, str | None]:
    number, reason = _number(value)
    if reason:
        return None, reason
    if isinstance(number, Decimal):
        converted = float(number)
        if not math.isfinite(converted):
            return None, "is too large for a decimal column"
        if Decimal(repr(converted)) != number:
            return None, "has more significant digits than a decimal column stores exactly"
        return converted, None
    if isinstance(number, int) and float(number) != number:
        return None, "is too large to store exactly as a decimal"
    return float(number), None


def _number(value: object) -> tuple[object, str | None]:
    """A number from a value: ``int``, ``float``, or ``Decimal`` (from text), or a reason."""
    if isinstance(value, bool | np.bool_):
        return None, "is True or False, not a number"
    if isinstance(value, int | np.integer):
        return int(value), None
    if isinstance(value, float | np.floating):
        return float(value), None
    if isinstance(value, Decimal):
        return (value, None) if value.is_finite() else (None, "is not a finite number")
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return int(value), None
        number = float(value)
        if Fraction(number) != value:
            return None, "is a fraction that a decimal column cannot store exactly"
        return number, None
    if not isinstance(value, str):
        return None, "is not a number"
    text = value.strip()
    if not _NUMBER.fullmatch(text):
        return None, "is not a number"
    if _LEADING_ZERO.match(text):
        return None, "has a leading zero (codes are not converted)"
    try:
        return Decimal(text), None
    except InvalidOperation:  # pragma: no cover - the pattern only admits decimals
        return None, "is not a number"


def _boolean(value: object) -> tuple[object, str | None]:
    if isinstance(value, bool | np.bool_):
        return bool(value), None
    if isinstance(value, str):
        text = value.strip()
        if text in TRUE_VALUES:
            return True, None
        if text in FALSE_VALUES:
            return False, None
        return None, "is not True or False"
    if isinstance(value, int | float | np.integer | np.floating | Decimal):
        if value == 1:
            return True, None
        if value == 0:
            return False, None
        return None, "is not 0 or 1"
    return None, "is not True or False"


_DATE_CACHE_LIMIT: Final = 65_536


def _date_parser() -> Callable[[str, str | None], pd.Timestamp | None]:
    """``_parse_date`` with a cache that lives only as long as one conversion (Milestone
    6.6): the texts are user data and are never kept by the process afterwards."""
    cache: dict[tuple[str, str | None], pd.Timestamp | None] = {}

    def parse(text: str, code: str | None) -> pd.Timestamp | None:
        key = (text, code)
        if key not in cache:
            if len(cache) >= _DATE_CACHE_LIMIT:
                return _parse_date(text, code)
            cache[key] = _parse_date(text, code)
        return cache[key]

    return parse


def _parse_date(text: str, code: str | None) -> pd.Timestamp | None:
    """The date of ``text`` in the format, or None. Repeated texts are parsed once."""
    if code is None or not _SHAPES[code].fullmatch(text):
        return None  # the shape first: strptime alone also accepts, say, 1-digit years
    try:
        return pd.Timestamp(datetime.strptime(text, code))
    except ValueError:  # not a calendar date (31/02/2026)
        return None


# --- Text ----------------------------------------------------------------------------


def to_text(column: pd.Series, name: str) -> pd.Series:
    """The column as text, written as Convert type writes it (also used by the
    Analysis page's Combine calculation). Raises ``CleaningOperationError`` for values
    that cannot be written as text."""
    dtype = column.dtype
    if is_text_dtype(dtype):
        texts = [None if _is_missing(value) else str(value) for value in column.array]
    elif _is_datetime(dtype):
        texts = _datetime_texts(column)
    else:
        texts, failures = [], []
        date_only = _all_dates_without_time(column)
        for position, value in enumerate(column.array):
            if _is_missing(value):
                texts.append(None)
                continue
            text = _value_text(value, date_only)
            if text is None:
                failures.append((position, value, f"is a {type(value).__name__} value"))
            texts.append(text)
        _refuse(failures, name, TargetType.TEXT)
    return pd.Series(pd.array(texts, dtype=TEXT_DTYPE), index=column.index, name=column.name)


def _datetime_texts(column: pd.Series) -> list[str | None]:
    present = column.dropna()
    zoned = _zone_of(column.dtype) is not None
    date_only = not zoned and bool((present == present.dt.normalize()).all())
    return [
        None if _is_missing(value) else _stamp_text(pd.Timestamp(value), date_only)
        for value in column.array
    ]


def _value_text(value: object, date_only: bool) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bool | np.bool_):
        return "True" if value else "False"
    if isinstance(value, int | np.integer):
        return str(int(value))
    if isinstance(value, float | np.floating):
        number = float(value)
        if number.is_integer() and abs(number) < 1e16:
            return str(int(number))  # no trailing ".0"; larger values keep exponent notation
        return repr(number)
    if isinstance(value, Decimal | Fraction):
        return str(value)
    if isinstance(value, datetime | np.datetime64):
        return _stamp_text(pd.Timestamp(value), date_only)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, timedelta | np.timedelta64):
        return str(pd.Timedelta(value))
    return None


def _stamp_text(stamp: pd.Timestamp, date_only: bool) -> str:
    return stamp.strftime("%Y-%m-%d") if date_only else stamp.isoformat(sep=" ")


def _all_dates_without_time(column: pd.Series) -> bool:
    stamps = [
        pd.Timestamp(value)
        for value in column.array
        if isinstance(value, datetime | np.datetime64) and not _is_missing(value)
    ]
    return bool(stamps) and all(
        stamp.tzinfo is None and stamp == stamp.normalize() for stamp in stamps
    )


# --- Helpers -------------------------------------------------------------------------


def _floats(values: list) -> np.ndarray:
    return np.array([np.nan if value is None else value for value in values], dtype=np.float64)


def _refuse(failures: Iterable[tuple[int, object, str]], name: str, target: TargetType) -> None:
    failures = list(failures)
    if not failures:
        return
    reasons: dict[str, int] = {}
    for _, _, reason in failures:
        reasons[reason] = reasons.get(reason, 0) + 1
    counted = "; ".join(_counted(count, reason) for reason, count in reasons.items())
    examples = ", ".join(
        f"{_quoted(value)} (row {position + 1})" for position, value, _ in failures[:MAX_EXAMPLES]
    )
    raise CleaningOperationError(
        f'Column "{name}" cannot be converted to {target.label}: {counted}. For example: '
        f"{examples}. Nothing was changed."
    )


def _counted(count: int, reason: str) -> str:
    """``1 value is not a number`` / ``3 values are not a number`` (reasons start with a verb)."""
    if count == 1:
        return f"1 value {reason}"
    verb, _, rest = reason.partition(" ")
    return f"{count:,} values {_PLURAL_VERBS.get(verb, verb)} {rest}"


_PLURAL_VERBS: Final = {"is": "are", "has": "have"}


def _quoted(value: object) -> str:
    return f'"{value}"' if isinstance(value, str) else str(value)


def _is_datetime(dtype) -> bool:
    if isinstance(dtype, pd.ArrowDtype):
        return dtype.kind == "M"
    return isinstance(dtype, pd.DatetimeTZDtype) or pd.api.types.is_datetime64_dtype(dtype)


def _zone_of(dtype) -> object:
    if isinstance(dtype, pd.ArrowDtype):
        return getattr(dtype.pyarrow_dtype, "tz", None)
    return getattr(dtype, "tz", None)


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False
