"""Numeric cleaning: rounding and scaling (PRODUCT_SPEC.md, section 7).

Both actions change stored values (not their display), keep each column's type, leave
missing values missing, and accept only numeric columns (integers and decimals, not
Booleans). They compute exactly in decimal arithmetic on each value's *decimal value*:
the shortest text that reads back as the stored number (``repr``), so 2.675 is 2.675,
not the binary value just below it.

Rounding (``RoundValues``). ``decimals`` places after the point (0 rounds to whole
numbers; -2 rounds to hundreds), from -18 to 15. Ties go half away from zero:
2.5 -> 3, -2.5 -> -3, 0.125 -> 0.13 (2 places), 2.675 -> 2.68. Integer columns are
rounded exactly with integer arithmetic; with 0 or more places they are unchanged.
A rounded value that the column cannot hold (beyond its integer range, or beyond the
largest decimal) is refused. Rounding discards digits: resolved settings count the
changed values and give examples, and ``warnings`` says so, for the preview.

Scaling (``ScaleValues``). Multiplies or divides by ``factor``, a finite number other
than 0 (also for multiplication: scaling by 0 would erase every value), read by its
decimal value. Infinite values in a column are refused.

- Integer columns: the result must be a whole number within the column's range, or the
  action is refused (``7 / 2`` is never truncated to 3, and never converted to 3.5).
- Decimal columns: the exact result is stored as the nearest value of the column's
  float type. Within the type's normal range that is accurate to the type's precision
  (about 15 to 16 significant digits for float64, about 6 to 7 for float32), which the
  warning states for the column's own type; when the stored value differs from the
  exact result (``1 / 3``), the values are counted with examples in the resolved
  settings and a warning, for the preview. A result beyond the largest value, or below
  the smallest normal value (where digits would be lost or the value would become 0),
  is refused.

A result of zero is stored as 0.0, never -0.0.
"""

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from enum import StrEnum
from typing import ClassVar, Final

import numpy as np
import pandas as pd

from core.cleaning.support import column_names, quoted_names, resolve_columns, summarize
from core.cleaning.values import is_numeric_column
from core.common.cleaning_types import OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError

MIN_DECIMALS, MAX_DECIMALS = -18, 15
MAX_EXAMPLES: Final = 3
_PRECISION: Final = 400  # digits: enough for every float64 value at 15 decimal places


class ScaleOperation(StrEnum):
    MULTIPLY = "multiply"
    DIVIDE = "divide"


@dataclass(frozen=True)
class RoundValues:
    """Round ``columns`` to ``decimals`` places, ties half away from zero."""

    columns: tuple[str, ...]
    decimals: int

    operation_type: ClassVar[str] = "round_values"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        if isinstance(self.decimals, bool) or not isinstance(self.decimals, int | np.integer):
            raise CleaningConfigError("The number of decimal places must be a whole number.")
        if not MIN_DECIMALS <= self.decimals <= MAX_DECIMALS:
            raise CleaningConfigError(
                f"The number of decimal places must be from {MIN_DECIMALS} to {MAX_DECIMALS}."
            )
        object.__setattr__(self, "decimals", int(self.decimals))

    def describe(self) -> str:
        names = quoted_names(self.columns)
        if self.decimals > 0:
            places = "1 decimal place" if self.decimals == 1 else f"{self.decimals} decimal places"
            return f"Round {names} to {places}"
        if self.decimals == 0:
            return f"Round {names} to whole numbers"
        return f"Round {names} to the nearest {10**-self.decimals:,}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        quantum = Decimal(1).scaleb(-self.decimals)
        return _transform(
            data,
            self.columns,
            lambda exact: exact.quantize(quantum, rounding=ROUND_HALF_UP),
            {"decimals": self.decimals},
            "rounded",
            integer_unchanged=self.decimals >= 0,
        )


@dataclass(frozen=True)
class ScaleValues:
    """Multiply or divide ``columns`` by ``factor``."""

    columns: tuple[str, ...]
    operation: ScaleOperation
    factor: int | float | Decimal

    operation_type: ClassVar[str] = "scale_values"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        try:
            object.__setattr__(self, "operation", ScaleOperation(self.operation))
        except ValueError:
            raise CleaningConfigError(
                f'"{self.operation}" is not a scaling operation. Choose "multiply" or "divide".'
            ) from None
        factor = self.factor
        if isinstance(factor, bool | np.bool_) or not isinstance(
            factor, int | float | Decimal | np.integer | np.floating
        ):
            raise CleaningConfigError("The scaling factor must be a number.")
        exact = _decimal_value(factor)
        if not exact.is_finite():
            raise CleaningConfigError("The scaling factor must be a finite number.")
        if exact == 0:
            what = (
                "Division by zero is undefined"
                if self.operation is ScaleOperation.DIVIDE
                else ("Multiplying by zero would erase every value")
            )
            raise CleaningConfigError(f"{what}; choose another factor.")

    def describe(self) -> str:
        verb = "Multiply" if self.operation is ScaleOperation.MULTIPLY else "Divide"
        return f"{verb} {quoted_names(self.columns)} by {_decimal_value(self.factor)}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        factor = _decimal_value(self.factor)
        if self.operation is ScaleOperation.MULTIPLY:
            function = lambda exact: exact * factor  # noqa: E731
        else:
            function = lambda exact: exact / factor  # noqa: E731
        params = {"operation": self.operation.value, "factor": str(factor)}
        # Enough digits for every exact product, and for telling a whole quotient from a
        # fractional one, however many digits the factor has.
        precision = _PRECISION + len(factor.as_tuple().digits)
        return _transform(
            data,
            self.columns,
            function,
            params,
            "scaled",
            refuse_infinite=True,
            precision=precision,
        )


# --- Shared transformation -----------------------------------------------------------


def _transform(
    data: pd.DataFrame,
    names: tuple[str, ...],
    function,
    params: dict,
    verb: str,
    *,
    integer_unchanged: bool = False,
    refuse_infinite: bool = False,
    precision: int = _PRECISION,
) -> OperationResult:
    positions = resolve_columns(data, names)
    result = data.copy(deep=False)
    changed: dict[str, int] = {}
    examples: dict[str, tuple] = {}
    approximated: dict[str, int] = {}
    approximations: dict[str, tuple] = {}
    digits: dict[str, str] = {}
    for name, position in zip(names, positions, strict=True):
        column = data.iloc[:, position]
        if not is_numeric_column(column):
            raise CleaningOperationError(
                f'Column "{name}" holds {column.dtype} values, not numbers, so it cannot be {verb}.'
            )
        if pd.api.types.is_integer_dtype(column.dtype):
            if integer_unchanged:
                changed[name] = 0
                continue
            outcome = _integers(column, function, name, verb, precision)
        else:
            float_dtype = _float_dtype(column, name, verb)
            digits[name] = _digits(float_dtype)
            outcome = _decimals(
                column, function, name, verb, refuse_infinite, precision, float_dtype
            )
        new, changed[name], examples[name], approximated[name], approximations[name] = outcome
        if changed[name]:
            result.isetitem(position, new)
    warnings = []
    total = sum(changed.values())
    if verb == "rounded" and total:
        warnings.append(
            f"Rounding changes {total:,} {'value' if total == 1 else 'values'}; the removed "
            "digits are lost unless an earlier step is restored."
        )
    for name, count in approximated.items():
        if count:
            warnings.append(
                f'{count:,} {"value" if count == 1 else "values"} of "{name}" cannot be stored '
                f"exactly and will be stored as the nearest value this column can hold "
                f"({digits[name]})."
            )
    resolved = {
        **params,
        "columns": names,
        "changed": changed,
        "examples": {name: value for name, value in examples.items() if value},
        "approximated": {name: count for name, count in approximated.items() if count},
        "approximation_examples": {name: value for name, value in approximations.items() if value},
        "warnings": tuple(warnings),
    }
    return OperationResult(result, summarize(data, result, columns=positions), resolved)


def _integers(column: pd.Series, function, name: str, verb: str, precision: int):
    numpy_dtype = getattr(column.dtype, "numpy_dtype", column.dtype)
    limits = np.iinfo(numpy_dtype)
    values = column.array
    results: list[object] = []
    changed = 0
    examples: list[tuple[int, int]] = []
    failures: list[tuple[int, object, str]] = []
    for position, value in enumerate(values):
        if _is_missing(value):
            results.append(None)
            continue
        old = int(value)
        with localcontext(Context(prec=precision)):  # exact: no digit is rounded away
            exact = function(Decimal(old))
        if exact != exact.to_integral_value():
            failures.append((position, old, f"would become {_text(exact)}, not a whole number"))
            results.append(None)
            continue
        new = int(exact)
        if not limits.min <= new <= limits.max:
            failures.append((position, old, f"would become {new}, outside the column's range"))
            results.append(None)
            continue
        results.append(new)
        if new != old:
            changed += 1
            if len(examples) < MAX_EXAMPLES:
                examples.append((old, new))
    _refuse(failures, name, verb)
    if not changed:
        return column, 0, (), 0, ()
    if isinstance(column.dtype, np.dtype):
        array = np.array(results, dtype=column.dtype)
    else:
        array = pd.array(results, dtype=column.dtype)
    return pd.Series(array, index=column.index, name=column.name), changed, tuple(examples), 0, ()


def _decimals(
    column: pd.Series,
    function,
    name: str,
    verb: str,
    refuse_infinite: bool,
    precision: int,
    numpy_dtype: np.dtype,
):
    info = np.finfo(numpy_dtype)
    store = numpy_dtype.type
    results: list[object] = []
    changed = approximated = 0
    examples: list[tuple[float, float]] = []
    approximations: list[tuple[float, str, float]] = []
    failures: list[tuple[int, object, str]] = []
    cache: dict[float, tuple] = {}
    for position, value in enumerate(column.array):
        if _is_missing(value):
            results.append(None)
            continue
        old = float(value)
        if not math.isfinite(old):
            if refuse_infinite:
                failures.append((position, old, "is infinite"))
            results.append(old)
            continue
        key = old
        if key not in cache:
            cache[key] = _decimal_result(store(value), function, info, store, precision)
        new, exact, reason, inexact = cache[key]
        if reason:
            failures.append((position, old, reason))
            results.append(None)
            continue
        results.append(new)
        if new != old:
            changed += 1
            if len(examples) < MAX_EXAMPLES:
                examples.append((old, float(new)))
        if inexact:
            approximated += 1
            if len(approximations) < MAX_EXAMPLES:
                approximations.append((old, _text(exact), float(new)))
    _refuse(failures, name, verb)
    if not changed:
        return column, 0, (), approximated, tuple(approximations)
    if isinstance(column.dtype, np.dtype):
        array = np.array([np.nan if item is None else item for item in results], dtype=column.dtype)
    else:
        array = pd.array(results, dtype=column.dtype)
    series = pd.Series(array, index=column.index, name=column.name)
    return series, changed, tuple(examples), approximated, tuple(approximations)


def _decimal_result(value, function, info: np.finfo, store, precision: int):
    """(stored value, exact result, refusal reason, whether the stored value is inexact)."""
    with localcontext(Context(prec=precision)):
        exact = function(_shortest(value))  # a non-terminating quotient keeps 400+ digits
    if exact == 0:
        return store(0.0), exact, None, False
    magnitude = abs(exact)
    if magnitude > _shortest(info.max):
        return None, exact, f"would become {_text(exact)}, too large for the column", False
    if magnitude < _shortest(info.smallest_normal):
        return None, exact, f"would become {_text(exact)}, too small to store accurately", False
    stored = store(float(exact))
    inexact = _shortest(stored) != exact  # the stored value does not read back as exact
    return stored, exact, None, inexact


# --- Helpers -------------------------------------------------------------------------


def _float_dtype(column: pd.Series, name: str, verb: str) -> np.dtype:
    """The NumPy float type a decimal column stores (also for nullable and Arrow floats)."""
    numpy_dtype = getattr(column.dtype, "numpy_dtype", column.dtype)
    if not isinstance(numpy_dtype, np.dtype) or numpy_dtype.kind != "f":
        raise CleaningOperationError(
            f'Column "{name}" holds {column.dtype} values; only integer and floating-point '
            f"columns can be {verb}."
        )
    return numpy_dtype


def _digits(numpy_dtype: np.dtype) -> str:
    """How precise a float type is, in words: float64 about 15 to 16 significant digits."""
    precision = np.finfo(numpy_dtype).precision  # decimal digits every value keeps
    return f"about {precision} to {precision + 1} significant digits"


def _decimal_value(number: object) -> Decimal:
    """A number's decimal value: the shortest text that reads back as the same number."""
    if isinstance(number, Decimal):
        return number
    if isinstance(number, int | np.integer):
        return Decimal(int(number))
    return _shortest(number)


def _shortest(number) -> Decimal:
    """The exact decimal of the shortest text that reads back as ``number`` in its type.

    ``str`` of a NumPy float is that text for its own precision (``float32(2.675)`` is
    ``"2.675"``); ``repr`` of a Python float is the same for float64.
    """
    return Decimal(str(number) if isinstance(number, np.floating) else repr(float(number)))


def _text(exact: Decimal) -> str:
    """A readable exact result: up to 20 significant digits, marked when longer."""
    normalized = exact.normalize()
    digits = len(normalized.as_tuple().digits)
    if digits <= 20:
        return format(normalized, "f") if abs(normalized.adjusted()) < 20 else str(normalized)
    with localcontext(Context(prec=20)):
        return f"{+normalized}..."


def _refuse(failures: list, name: str, verb: str) -> None:
    if not failures:
        return
    count = len(failures)
    examples = ", ".join(
        f"{value} (row {position + 1}) {reason}"
        for position, value, reason in failures[:MAX_EXAMPLES]
    )
    raise CleaningOperationError(
        f'Column "{name}" cannot be {verb}: {count:,} {"value" if count == 1 else "values"} '
        f"would not fit. For example: {examples}. Nothing was changed."
    )


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False
