"""Semantic type inference: what a column's values most likely represent.

This is the single definition used by Profiling, the mixed data types check, and
custom rule compatibility, so the three never disagree. It reads values only; it never
converts or changes the dataset.

Stored type versus semantic type
--------------------------------
The *stored* type is how pandas holds the column (``ColumnKind`` from
``core.ingestion.schema_detection``). The *semantic* type is what the values look
like. Only columns stored as text or as mixed Python objects are inferred from their
values; other stored types map directly:

- Integer, Decimal  -> Numeric. An Integer column is Likely Identifier instead when its
  name contains an identifier word (``IDENTIFIER_NAME_HINTS``), at least 95% of its
  values are distinct, and it has at least ``MIN_VALUES`` values.
- Boolean -> Boolean;  Date/time -> Date;  Empty -> Empty.

Value classes (text and mixed columns)
--------------------------------------
Each non-missing value is classified after removing surrounding whitespace (for
classification only):

- number-like: plain decimal notation, ``[+-]digits[.digits][e[+-]digits]``. Thousands
  separators, currency symbols, percent signs, and words are not numbers. Python
  numbers in mixed columns count as number-like (booleans do not).
- date-like: matches one of ``DATE_FORMATS`` and is a real calendar date. Python dates
  and timestamps in mixed columns count as date-like in any format.
- blank: the value is only whitespace.
- other text: anything else.

The dominant date format is the format matched by most values. When DD/MM/YYYY and
MM/DD/YYYY match the same number of values (every day is 12 or less), the day/month
order is ambiguous.

Decision rules (evaluated in order, shares are of non-missing values)
--------------------------------------------------------------------
1. Fewer than ``MIN_VALUES`` values -> Text, marked as insufficient data.
2. Number-like share >= 90% and at least one number-like value has a leading zero
   (``007``) or more than ``MAX_EXACT_DIGITS`` significant digits (too long to store
   exactly as a float) -> Likely Identifier. Codes are never treated as measurements.
3. Number-like share >= 90% -> Likely Numeric. Other values are mismatches.
4. Dominant date format share >= 90% -> Likely Date. Values in another date format,
   and values that are not dates, are mismatches. A slash date that reads as a valid
   date in both DD/MM/YYYY and MM/DD/YYYY order (``03/04/2025``) is reported as an
   ambiguous day/month order rather than as another format. When the whole column is
   ambiguous, that is reported and no single format is chosen.
5. The column name contains an identifier word (``IDENTIFIER_NAME_HINTS``) and at least
   90% of values are code-like -> Likely Identifier. Code-like means one token of
   letters and digits, optionally joined by ``- _ . / : #``, containing at least one
   digit (``ORD-100001``, ``CUST-1306``). Identifiers may repeat, so uniqueness is not
   required. Added in the Profiling review: text codes were otherwise reported as
   plain Text and profiled as categories. Columns already matched by rules 2-4 keep
   that type, and columns without an identifier name stay Text (conservative).
6. Number-like share or date-like share >= 50% -> Mixed. The larger of the two is the
   reference type; values that do not match it are mismatches.
7. Otherwise -> Text. Digits inside text are not mismatches.

Heuristic limitations
---------------------
- The thresholds (90%, 50%, 5 values) and identifier name hints are heuristics and
  can misclassify unusual columns; results always show the percentages and signals
  behind a classification.
- Leading zeros only survive in columns stored as text. CSV import keeps such columns
  as text (``core/ingestion/column_types.py``). In XLSX workbooks, a number cell that
  only displays leading zeros through its number format holds the plain number, so
  for those only the name-based identifier rule applies.
- Only the listed date formats are recognized. Two-digit years, month names, and
  compact ``YYYYMMDD`` dates (indistinguishable from numbers) are not.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import (
    ColumnKind,
    MismatchCount,
    MismatchExample,
    MismatchReason,
    SemanticInference,
    SemanticType,
)
from core.ingestion.schema_detection import detect_column_kind

MIN_VALUES: Final = 5
LIKELY_SHARE: Final = 0.90
MIXED_SHARE: Final = 0.50
IDENTIFIER_DISTINCT_SHARE: Final = 0.95
MAX_EXAMPLES: Final = 5
IDENTIFIER_NAME_HINTS: Final = frozenset(
    {"id", "code", "zip", "zipcode", "postal", "postcode", "postalcode", "phone", "sku"}
)

# Shared with import type inference (core/ingestion/column_types.py), so a value that
# Profiling calls a number is exactly what Import may convert to a number.
NUMBER_PATTERN: Final = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
LEADING_ZERO_PATTERN: Final = r"[+-]?0\d"
# float64 holds every decimal number of up to 15 significant digits exactly; longer
# digit strings (card numbers, long account codes) can silently change.
MAX_EXACT_DIGITS: Final = 15
_CODE: Final = r"(?=\S*\d)[A-Za-z0-9]+(?:[-_./:#][A-Za-z0-9]+)*"


@dataclass(frozen=True)
class DateFormat:
    """A recognized date format: ``code`` for parsing, ``label`` for display."""

    code: str
    label: str
    shape: str


DATE_FORMATS: Final = (
    DateFormat("%Y-%m-%d", "YYYY-MM-DD", r"\d{4}-\d{2}-\d{2}"),
    DateFormat("%Y-%m-%d %H:%M:%S", "YYYY-MM-DD HH:MM:SS", r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"),
    DateFormat("%Y-%m-%d %H:%M", "YYYY-MM-DD HH:MM", r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}"),
    DateFormat("%Y-%m-%dT%H:%M:%S", "YYYY-MM-DDTHH:MM:SS", r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"),
    DateFormat("%Y/%m/%d", "YYYY/MM/DD", r"\d{4}/\d{2}/\d{2}"),
    DateFormat("%d/%m/%Y", "DD/MM/YYYY", r"\d{1,2}/\d{1,2}/\d{4}"),
    DateFormat("%m/%d/%Y", "MM/DD/YYYY", r"\d{1,2}/\d{1,2}/\d{4}"),
    DateFormat("%d.%m.%Y", "DD.MM.YYYY", r"\d{1,2}\.\d{1,2}\.\d{4}"),
)
_DAY_FIRST: Final = "%d/%m/%Y"
_MONTH_FIRST: Final = "%m/%d/%Y"
_AMBIGUOUS_LABEL: Final = "DD/MM/YYYY or MM/DD/YYYY"
_LABELS: Final = {date_format.code: date_format.label for date_format in DATE_FORMATS}

_INFERRED_KINDS: Final = frozenset({ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER})


@dataclass(frozen=True, eq=False)
class _Classified:
    """Value classes of the non-missing values of a column, as aligned numpy arrays."""

    values: pd.Series  # the non-missing values, with their original row labels
    positions: np.ndarray  # 0-based positions of those values in the column
    stripped: pd.Series
    code: np.ndarray
    number: np.ndarray
    native_number: np.ndarray
    native_date: np.ndarray
    leading_zero: np.ndarray
    long_number: np.ndarray  # number-like with more than MAX_EXACT_DIGITS digits
    blank: np.ndarray
    formats: dict[str, np.ndarray]  # string values matching each format code

    @property
    def date_any(self) -> np.ndarray:
        matched = self.native_date.copy()
        for mask in self.formats.values():
            matched |= mask
        return matched


@dataclass(frozen=True)
class _DateChoice:
    code: str | None
    label: str | None
    ambiguous: bool
    match: np.ndarray


# --- Public API ----------------------------------------------------------------------


def infer_semantic_type(series: pd.Series, *, name: object = None) -> SemanticInference:
    """Return the stored type and likely semantic type of a column.

    ``name`` defaults to ``series.name`` and is used only for the identifier name hint.
    """
    return _infer(series, name, collect=False)[0]


def infer_with_mismatches(
    series: pd.Series, *, name: object = None
) -> tuple[SemanticInference, tuple[MismatchExample, ...]]:
    """Like ``infer_semantic_type``, plus every value that does not match, in row order.

    The inference itself keeps only the first ``MAX_EXAMPLES``; this list is complete
    and is used to let users inspect all mismatching values.
    """
    return _infer(series, name, collect=True)


def _infer(
    series: pd.Series, name: object, *, collect: bool
) -> tuple[SemanticInference, tuple[MismatchExample, ...]]:
    stored = detect_column_kind(series)
    evaluated = int(series.notna().sum())
    column_name = series.name if name is None else name

    if stored is ColumnKind.EMPTY:
        return SemanticInference(stored, SemanticType.EMPTY, False, 0, 0), ()
    if stored is ColumnKind.INTEGER:
        signals = _integer_identifier_signals(series, column_name, evaluated)
        if signals:
            inference = SemanticInference(
                stored,
                SemanticType.IDENTIFIER,
                True,
                evaluated,
                evaluated,
                identifier_signals=signals,
            )
            return inference, ()
    if stored in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        return SemanticInference(stored, SemanticType.NUMERIC, False, evaluated, evaluated), ()
    if stored is ColumnKind.BOOLEAN:
        return SemanticInference(stored, SemanticType.BOOLEAN, False, evaluated, evaluated), ()
    if stored is ColumnKind.DATETIME:
        return SemanticInference(stored, SemanticType.DATE, False, evaluated, evaluated), ()
    return _infer_from_values(series, column_name, stored, evaluated, collect=collect)


def mismatch_mask(series: pd.Series, inference: SemanticInference) -> pd.Series:
    """Mark the values that do not match the column's likely type.

    Uses the same definitions as ``infer_semantic_type``. Missing values and columns
    without a reference type (Text, Identifier, stored types) are never marked.
    """
    marked = np.zeros(len(series), dtype=bool)
    if inference.reference_type is not None:
        classified = _classify(series)
        matches = _reference_match(classified, inference)
        marked[np.flatnonzero(series.notna().to_numpy())] = ~matches
    return pd.Series(marked, index=series.index, name=series.name)


def recognized_values(series: pd.Series, inference: SemanticInference) -> pd.Series | None:
    """Return the values that match a numeric or date type, ready for statistics.

    For stored numbers and dates, this is the column itself. For Likely Numeric and
    Likely Date text columns, recognized values are parsed into a temporary series
    (float or datetime) aligned with the column; all other positions are missing.
    Returns ``None`` when the column has no confident numeric or date type (Text,
    Identifier, Mixed, Boolean, Empty, or an ambiguous day/month order). The column
    itself is never changed.
    """
    if not inference.inferred:
        if inference.semantic_type in (SemanticType.NUMERIC, SemanticType.DATE):
            return series
        return None
    present = np.flatnonzero(series.notna().to_numpy())
    if inference.semantic_type is SemanticType.NUMERIC:
        classified = _classify(series)
        result = np.full(len(series), np.nan)
        text_numbers = classified.number & ~classified.native_number
        result[present[text_numbers]] = pd.to_numeric(
            classified.stripped[text_numbers], errors="raise"
        ).to_numpy(dtype=float)
        native = classified.native_number
        result[present[native]] = classified.values[native].astype(float).to_numpy()
        return pd.Series(result, index=series.index, name=series.name)
    if inference.semantic_type is SemanticType.DATE and not inference.ambiguous_date_order:
        classified = _classify(series)
        result = pd.Series(pd.NaT, index=series.index, name=series.name, dtype="datetime64[ns]")
        if inference.date_format is not None:
            text_dates = classified.formats[inference.date_format]
            parsed = pd.to_datetime(
                classified.stripped[text_dates], format=inference.date_format, errors="raise"
            )
            result.iloc[present[text_dates]] = parsed.to_numpy()
        native = classified.native_date
        if native.any():
            result.iloc[present[native]] = pd.to_datetime(
                classified.values[native].map(_as_timestamp)
            ).to_numpy()
        return result
    return None


# --- Inference -----------------------------------------------------------------------


_Result = tuple[SemanticInference, tuple[MismatchExample, ...]]


def _infer_from_values(
    series: pd.Series, name: object, stored: ColumnKind, evaluated: int, *, collect: bool
) -> _Result:
    if evaluated < MIN_VALUES:
        inference = SemanticInference(
            stored, SemanticType.TEXT, False, evaluated, evaluated, insufficient_data=True
        )
        return inference, ()

    classified = _classify(series)
    numbers = int(classified.number.sum())
    dates = _dominant_date_format(classified)
    dominant_dates = int(dates.match.sum())
    any_dates = int(classified.date_any.sum())

    def mismatches(semantic_type, inferred, recognized, choice, reference=None) -> _Result:
        return _with_mismatches(
            classified,
            stored,
            semantic_type,
            inferred,
            evaluated,
            recognized,
            choice,
            reference=reference,
            collect=collect,
        )

    if numbers >= LIKELY_SHARE * evaluated:
        signals = _number_code_signals(classified)
        if signals:
            inference = SemanticInference(
                stored,
                SemanticType.IDENTIFIER,
                True,
                evaluated,
                numbers,
                identifier_signals=signals,
            )
            return inference, ()
        return mismatches(SemanticType.NUMERIC, True, numbers, None)
    if dominant_dates >= LIKELY_SHARE * evaluated:
        return mismatches(SemanticType.DATE, True, dominant_dates, dates)
    codes = int(classified.code.sum())
    hints = sorted(_name_tokens(name) & IDENTIFIER_NAME_HINTS)
    if hints and codes >= LIKELY_SHARE * evaluated:
        inference = SemanticInference(
            stored,
            SemanticType.IDENTIFIER,
            True,
            evaluated,
            codes,
            identifier_signals=_code_signals(classified, hints[0], codes / evaluated),
        )
        return inference, ()
    if max(numbers, any_dates) >= MIXED_SHARE * evaluated:
        if numbers >= any_dates:
            return mismatches(SemanticType.MIXED, False, numbers, None, SemanticType.NUMERIC)
        return mismatches(SemanticType.MIXED, False, dominant_dates, dates, SemanticType.DATE)
    return SemanticInference(stored, SemanticType.TEXT, False, evaluated, evaluated), ()


def _with_mismatches(
    classified: _Classified,
    stored: ColumnKind,
    semantic_type: SemanticType,
    inferred: bool,
    evaluated: int,
    recognized: int,
    dates: _DateChoice | None,
    *,
    reference: SemanticType | None = None,
    collect: bool = False,
) -> _Result:
    reference_type = reference or semantic_type
    matches = classified.number if reference_type is SemanticType.NUMERIC else dates.match
    mismatched = np.flatnonzero(~matches)
    reasons, details = _mismatch_reasons(classified, mismatched, reference_type, dates)
    # numpy may store enum members as plain strings; restore them.
    reasons = [MismatchReason(reason) for reason in reasons.tolist()]
    details = details.tolist()
    counts = Counter(zip(reasons, details, strict=True))

    def examples(limit: int | None) -> tuple[MismatchExample, ...]:
        chosen = mismatched if limit is None else mismatched[:limit]
        return tuple(
            MismatchExample(
                position=int(classified.positions[index]),
                row=classified.values.index[index],
                value=classified.values.iloc[index],
                reason=reasons[order],
                detail=details[order],
            )
            for order, index in enumerate(chosen)
        )

    inference = SemanticInference(
        stored_kind=stored,
        semantic_type=semantic_type,
        inferred=inferred,
        evaluated=evaluated,
        recognized=recognized,
        mismatch_count=len(mismatched),
        mismatch_reasons=tuple(
            MismatchCount(reason, count, detail)
            for (reason, detail), count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0][0].value, item[0][1] or "")
            )
        ),
        mismatch_examples=examples(MAX_EXAMPLES),
        reference_type=reference_type,
        date_format=dates.code if dates and reference_type is SemanticType.DATE else None,
        date_format_label=dates.label if dates and reference_type is SemanticType.DATE else None,
        ambiguous_date_order=bool(
            dates and reference_type is SemanticType.DATE and dates.ambiguous
        ),
    )
    return inference, (examples(None) if collect else ())


def _mismatch_reasons(
    classified: _Classified,
    mismatched: np.ndarray,
    reference: SemanticType,
    dates: _DateChoice | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Reason and detail for each mismatching value, computed for all values at once."""
    count = len(mismatched)
    details = np.full(count, None, dtype=object)
    if reference is SemanticType.NUMERIC:
        reasons = np.full(count, MismatchReason.NOT_A_NUMBER, dtype=object)
    else:
        reasons = np.full(count, MismatchReason.NOT_A_DATE, dtype=object)
        chosen = dates.code if dates is not None else None
        other = {
            fmt.code: classified.formats[fmt.code][mismatched]
            for fmt in DATE_FORMATS
            if fmt.code != chosen
        }
        # The first listed format wins, so iterate in reverse and let it overwrite.
        for fmt in reversed(DATE_FORMATS):
            if fmt.code in other:
                reasons[other[fmt.code]] = MismatchReason.OTHER_DATE_FORMAT
                details[other[fmt.code]] = fmt.label
        if _DAY_FIRST in other and _MONTH_FIRST in other:
            both = other[_DAY_FIRST] & other[_MONTH_FIRST]  # e.g. 03/04/2025
            reasons[both] = MismatchReason.AMBIGUOUS_DATE
            details[both] = _AMBIGUOUS_LABEL
    blank = classified.blank[mismatched]
    reasons[blank] = MismatchReason.BLANK
    details[blank] = None
    return reasons, details


def _reference_match(classified: _Classified, inference: SemanticInference) -> np.ndarray:
    """Values that match the inference's reference type, by the inference's own format."""
    if inference.reference_type is SemanticType.NUMERIC:
        return classified.number
    if inference.ambiguous_date_order:
        return classified.formats[_DAY_FIRST] | classified.formats[_MONTH_FIRST]
    if inference.date_format is None:
        return classified.native_date
    return classified.formats[inference.date_format] | classified.native_date


def _dominant_date_format(classified: _Classified) -> _DateChoice:
    counts = {code: int(mask.sum()) for code, mask in classified.formats.items()}
    native = classified.native_date
    best = max(counts.values())
    if best == 0:
        return _DateChoice(None, None, False, native.copy())
    day_first, month_first = counts[_DAY_FIRST], counts[_MONTH_FIRST]
    if day_first == month_first == best:
        match = classified.formats[_DAY_FIRST] | classified.formats[_MONTH_FIRST] | native
        return _DateChoice(None, _AMBIGUOUS_LABEL, True, match)
    code = next(fmt.code for fmt in DATE_FORMATS if counts[fmt.code] == best)
    return _DateChoice(code, _LABELS[code], False, classified.formats[code] | native)


# --- Classification ------------------------------------------------------------------


def _classify(series: pd.Series) -> _Classified:
    values = series[series.notna()]
    if pd.api.types.is_object_dtype(values.dtype):
        native_number = values.map(_is_native_number).to_numpy(dtype=bool)
        native_date = values.map(_is_native_date).to_numpy(dtype=bool)
        native = native_number | native_date
        text = values.map(str).astype(str).where(~native, "")
    else:
        native_number = np.zeros(len(values), dtype=bool)
        native_date = np.zeros(len(values), dtype=bool)
        native = native_number
        text = values.astype(str)
    is_text = ~native
    stripped = text.str.strip()

    number = _flags(stripped.str.fullmatch(NUMBER_PATTERN)) & is_text
    formats = {fmt.code: _parses(stripped, fmt) & is_text for fmt in DATE_FORMATS}
    native_integer = (
        values.map(_is_integral).to_numpy(dtype=bool) & native_number
        if native_number.any()
        else native_number
    )
    return _Classified(
        values=values,
        positions=np.flatnonzero(series.notna().to_numpy()),
        stripped=stripped,
        code=(_flags(stripped.str.fullmatch(_CODE)) & is_text) | native_integer,
        number=number | native_number,
        native_number=native_number,
        native_date=native_date,
        leading_zero=_flags(stripped.str.match(LEADING_ZERO_PATTERN)) & number,
        long_number=_long_numbers(stripped, number),
        blank=_flags(stripped.eq("")) & is_text,
        formats=formats,
    )


def _parses(stripped: pd.Series, date_format: DateFormat) -> np.ndarray:
    """Values with the format's shape that are also real calendar dates."""
    shaped = _flags(stripped.str.fullmatch(date_format.shape))
    result = np.zeros(len(stripped), dtype=bool)
    if shaped.any():
        parsed = pd.to_datetime(stripped[shaped], format=date_format.code, errors="coerce")
        result[np.flatnonzero(shaped)] = parsed.notna().to_numpy()
    return result


def _flags(matches: pd.Series) -> np.ndarray:
    return matches.to_numpy(dtype=bool, na_value=False)


def _is_native_number(value: object) -> bool:
    return isinstance(value, int | float | np.integer | np.floating) and not isinstance(
        value, bool | np.bool_
    )


def _is_integral(value: object) -> bool:
    try:
        return float(value).is_integer()
    except (TypeError, ValueError, OverflowError):
        return False


def _is_native_date(value: object) -> bool:
    return isinstance(value, datetime | date | time | np.datetime64)


def _as_timestamp(value: object) -> pd.Timestamp:
    if isinstance(value, time):
        return pd.NaT  # a time of day has no calendar date
    return pd.Timestamp(value)


# --- Identifier signals --------------------------------------------------------------


def identifier_name_hint(name: object) -> str | None:
    """The identifier word in a column name, for example "id" for "customer_id", or None."""
    hints = sorted(_name_tokens(name) & IDENTIFIER_NAME_HINTS)
    return hints[0] if hints else None


def _name_tokens(name: object) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return {token for token in re.split(r"[^a-z0-9]+", spaced.lower()) if token}


def _integer_identifier_signals(series: pd.Series, name: object, evaluated: int) -> tuple[str, ...]:
    hints = sorted(_name_tokens(name) & IDENTIFIER_NAME_HINTS)
    if not hints or evaluated < MIN_VALUES:
        return ()
    distinct_share = series.nunique(dropna=True) / evaluated
    if distinct_share < IDENTIFIER_DISTINCT_SHARE:
        return ()
    return (
        f'column name contains "{hints[0]}"',
        f"{distinct_share:.0%} of values are distinct",
    )


def _code_signals(classified: _Classified, hint: str, share: float) -> tuple[str, ...]:
    example = classified.stripped[classified.code & ~classified.native_number]
    shown = f', for example "{example.iloc[0]}"' if len(example) else ""
    return (
        f'column name contains "{hint}"',
        f"{share:.0%} of values look like codes (letters and digits without spaces){shown}",
    )


def significant_digits(numbers: pd.Series) -> pd.Series:
    """Significant digits of number-like text (``NUMBER_PATTERN``), as integers.

    Leading zeros, the sign, the decimal point, and the exponent are not counted:
    ``"-0012.50"`` has 4, ``"1.5e3"`` has 2.
    """
    digits = numbers.str.replace(r"^[+-]|[eE].*$|\.", "", regex=True)
    return digits.str.lstrip("0").str.len()


def long_number_mask(numbers: pd.Series) -> np.ndarray:
    """Number-like text with more than ``MAX_EXACT_DIGITS`` significant digits.

    Only values longer than ``MAX_EXACT_DIGITS`` characters can qualify, so the digit
    count is computed for those alone.
    """
    result = np.zeros(len(numbers), dtype=bool)
    candidates = (numbers.str.len() > MAX_EXACT_DIGITS).to_numpy(dtype=bool, na_value=False)
    if candidates.any():
        digits = significant_digits(numbers[candidates]).to_numpy()
        result[np.flatnonzero(candidates)] = digits > MAX_EXACT_DIGITS
    return result


def _long_numbers(stripped: pd.Series, number: np.ndarray) -> np.ndarray:
    result = np.zeros(len(stripped), dtype=bool)
    if number.any():
        result[np.flatnonzero(number)] = long_number_mask(stripped[number])
    return result


def _number_code_signals(classified: _Classified) -> tuple[str, ...]:
    """Why number-like values are codes, not measurements (empty when they are not)."""
    signals = []
    if classified.leading_zero.any():
        signals.append(_leading_zero_signal(classified))
    if classified.long_number.any():
        count = int(classified.long_number.sum())
        example = classified.stripped[classified.long_number].iloc[0]
        noun = "value has" if count == 1 else "values have"
        signals.append(
            f"{count:,} {noun} more than {MAX_EXACT_DIGITS} digits, too many to store "
            f'exactly as numbers, for example "{example}"'
        )
    return tuple(signals)


def _leading_zero_signal(classified: _Classified) -> str:
    count = int(classified.leading_zero.sum())
    example = classified.stripped[classified.leading_zero].iloc[0]
    noun = "value has" if count == 1 else "values have"
    return f'{count:,} {noun} leading zeros, for example "{example}"'
