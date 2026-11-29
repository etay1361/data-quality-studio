"""Calculated Columns: guided calculations, computed column by column.

Pure functions; the input data is only read, never changed. There is no expression
language and nothing is evaluated: each ``Operation`` is a fixed, vectorized function
chosen from a table, applied to typed operands (``core.common.calculation_types``).

Semantics (approved for Milestone 5.4):

Missing values and failures
- A missing operand gives a missing result (Combine can treat missing parts as empty
  text). Blank text is a value, not missing.
- Results that are not real, finite numbers are missing, never infinity or NaN:
  division and modulo by zero, a fractional power of a negative number, 0 to a negative
  power, and results too large to represent. Each kind is counted (``Outcome.counts``)
  so the preview and the result can say how many rows it affected.

Numbers
- Arithmetic follows the operands' stored types. Whole numbers stay whole and exact for
  add, subtract, multiply, power (non-negative exponents), modulo, negate, and absolute
  value: beyond 64 bits every digit is kept (results larger than 10^300 are missing).
  Exact decimals (``Decimal`` values, and decimal constants such as 1.2) stay exact for
  add, subtract, multiply, modulo, negate, absolute value, and rounding; divide,
  percentage, and power use 28 significant digits. Floating-point columns use floating
  point. Dividing whole numbers, a percentage of whole numbers, and a whole number to a
  negative power give decimals (floating point).
- Modulo takes the divisor's sign (as Excel's MOD and Python's %): -7 mod 3 = 2.
- Round is half up on the decimal value (2.675 to two places is 2.68, -2.5 is -3), so
  floating-point values are rounded as they are written, not as stored in binary.

Text
- Upper, lower, and title case, trim (both ends), length (characters), first and last
  characters, and literal case-sensitive replacement of every occurrence.
- Combine writes numbers and dates as text exactly as Cleaning's Convert type does
  (whole floats without ".0", exact decimals as stored, dates as YYYY-MM-DD when a
  column has no times, else ISO date and time with the zone's offset).

Dates (in the column's own time zone; a column mixing zones is refused)
- Date parts, start of day, month, or year, and adding or subtracting days, weeks,
  months, or years work on the local calendar date and wall-clock time. Adding months
  keeps the day when it exists, else the month's last day. A local time that does not
  exist (daylight-saving gap) moves forward past the gap; one that occurs twice
  (daylight saving ends) uses the earlier moment. Both are counted. The zone is kept.
- Differences count calendar days of the zone from "From" to "To" (To minus From;
  negative when To is earlier); weeks are complete weeks, rounded toward zero. Two
  columns must share the zone (or both have none).
- Supported dates: years 1 to 9999 (1678 to 2261 for nanosecond columns); results
  outside are missing and counted. Dates without a time are midnight.

Output types: whole numbers as Int64 (objects beyond 64 bits), floating point as
float64, exact decimals as ``Decimal`` objects, text as pandas text, dates as date/time
with the input's zone. A column with no value keeps a number, text, or date type, so it
is analyzed like a full one (``aggregation_columns``).
"""

import datetime as dt
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
)
from typing import Final

import numpy as np
import pandas as pd

from core.analysis.aggregations import aggregation_columns
from core.analysis.filters import as_datetimes, parse_value
from core.cleaning.conversion import TEXT_DTYPE, to_text
from core.common.analysis_types import CalculatedColumn
from core.common.calculation_types import (
    MAX_OUTPUT_NAME,
    MAX_PARTS,
    MAX_TEXT_OPTION,
    Calculation,
    ConstantType,
    Operand,
    Operation,
    Slot,
)
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisConfigError, CleaningError
from core.common.filter_types import ColumnInfo

_EXACT: Final = Context(
    prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN, traps=[InvalidOperation, DivisionByZero, Overflow]
)
_ROUNDED: Final = Context(prec=28, traps=[InvalidOperation, DivisionByZero, Overflow])
_WIDE: Final = Context(prec=400, traps=[InvalidOperation, DivisionByZero, Overflow])
_INTEGER: Final = re.compile(r"[+-]?\d{1,30}")
_DATE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_INT64_SAFE: Final = float(2**62)
_TOO_LARGE_DIGITS: Final = 300  # whole-number powers beyond 10^300 are missing
_MAX_AMOUNT: Final = {"days": 3_700_000, "weeks": 530_000, "months": 120_000, "years": 10_000}
COUNT_KEYS: Final = (
    "missing_input",
    "division_by_zero",
    "invalid",
    "out_of_range",
    "shifted",
    "ambiguous",
)


@dataclass(frozen=True, eq=False)
class Outcome:
    """A computed column (aligned with the input's rows) and what happened to its rows."""

    values: pd.Series
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def missing(self) -> int:
        return int(self.values.isna().sum())


# --- Validation ----------------------------------------------------------------------


def available_columns(data: pd.DataFrame) -> tuple[ColumnInfo, ...]:
    """Every column's name, stored type, and zone, as calculations read them."""
    return aggregation_columns(data)


def parse_constant(text: str, constant: ConstantType) -> tuple[object, str | None]:
    """A typed constant from what the user typed, or why it cannot be read."""
    if not isinstance(text, str):
        return None, "a value is entered as text."
    stripped = text.strip()
    if constant is ConstantType.TEXT:
        if len(text) > MAX_TEXT_OPTION:
            return None, f"text values have at most {MAX_TEXT_OPTION} characters."
        return text, None
    if constant is ConstantType.INTEGER:
        if not _INTEGER.fullmatch(stripped):
            return None, f'"{text}" is not a whole number.'
        return int(stripped), None
    if constant is ConstantType.DATE:
        if not _DATE.fullmatch(stripped):
            return None, f'"{text}" is not a date; use YYYY-MM-DD.'
        try:
            return dt.date.fromisoformat(stripped), None
        except ValueError:
            return None, f'"{text}" is not a date; use YYYY-MM-DD.'
    if len(stripped) > 100:
        return None, "numbers have at most 100 characters."
    value, problem = parse_value(text, ColumnKind.DECIMAL)
    if problem:
        return None, f'"{text}" is not a number.'
    return value, None


def calculation_problems(
    calc: Calculation, columns: Sequence[ColumnInfo], ambiguous: Iterable[str] = ()
) -> tuple[str, ...]:
    """Why the calculation cannot run on columns like these (empty when it can)."""
    infos: dict[str, ColumnInfo] = {}
    for info in columns:
        infos.setdefault(info.name, info)
    duplicated = set(ambiguous)
    spec = calc.operation.spec
    problems: list[str] = []
    count = len(calc.operands)
    if spec.variadic:
        if not 2 <= count <= MAX_PARTS:
            problems.append(f"{spec.label} takes 2 to {MAX_PARTS} parts.")
    elif count != len(spec.slots):
        problems.append(f"{spec.label} takes {len(spec.slots)} operand(s), not {count}.")
        return tuple(problems)
    if not any(operand.is_column for operand in calc.operands):
        problems.append("Choose at least one column; a calculation reads the data.")
    for position, operand in enumerate(calc.operands):
        slot = spec.slots[0] if spec.variadic else spec.slots[position]
        label = f"Part {position + 1}" if spec.variadic else slot.label
        if operand.is_column:
            problem = _column_problem(operand.column, slot, infos, duplicated, spec.label)
        elif slot.constant is None:
            problem = "choose a column; this operand takes no typed value."
        else:
            problem = parse_constant(operand.value, slot.constant)[1]
        if problem:
            problems.append(f"{label}: {problem}")
    problems.extend(_option_problems(calc))
    if calc.operation is Operation.DATE_DIFFERENCE and not problems:
        zones = {
            infos[o.column].timezone for o in calc.operands if o.is_column and o.column in infos
        }
        if len(zones) > 1:
            problems.append(
                "From and To are in different time zones (or one has none); calendar days "
                "can only be counted in one zone."
            )
    return tuple(problems)


def _column_problem(
    column: str, slot: Slot, infos: dict[str, ColumnInfo], duplicated: set[str], label: str
) -> str | None:
    if column in duplicated:
        return f'more than one column is named "{column}".'
    info = infos.get(column)
    if info is None:
        return f'column "{column}" is not in the data.'
    if info.kind not in slot.kinds:
        accepted = " or ".join(kind.value for kind in ColumnKind if kind in slot.kinds)
        return f'"{column}" holds {info.kind.value} values; {label} needs {accepted} values.'
    return None


def _option_problems(calc: Calculation) -> list[str]:
    problems = []
    for name, spec in calc.operation.spec.options.items():
        value = calc.option(name)
        if spec.type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                problems.append(f"{spec.label} must be a whole number.")
            elif not spec.minimum <= value <= spec.maximum:
                problems.append(f"{spec.label} must be {spec.minimum} to {spec.maximum}.")
        elif spec.type == "choice":
            if value not in spec.choices:
                problems.append(f"{spec.label}: choose one of {', '.join(spec.choices)}.")
        elif spec.type == "flag":
            if not isinstance(value, bool):
                problems.append(f"{spec.label} is on or off.")
        elif not isinstance(value, str):
            problems.append(f"{spec.label} must be text.")
        elif len(value) > MAX_TEXT_OPTION:
            problems.append(f"{spec.label} has at most {MAX_TEXT_OPTION} characters.")
        elif spec.required and not value:
            problems.append(f"{spec.label} must not be empty.")
    return problems


def name_problems(name: str, taken: Iterable[str]) -> tuple[str, ...]:
    """A new column's name: 1 to 100 characters, no spaces around, and unique ignoring
    case among ``taken`` (the other columns of the data)."""
    if not isinstance(name, str) or not name.strip():
        return ("Enter a name for the new column.",)
    problems = []
    if name != name.strip():
        problems.append("Remove the spaces around the name.")
    if len(name) > MAX_OUTPUT_NAME:
        problems.append(f"Names have at most {MAX_OUTPUT_NAME} characters.")
    folded = name.casefold()
    clash = next((str(other) for other in taken if str(other).casefold() == folded), None)
    if clash is not None:
        problems.append(
            f"The name “{name}” is already used by the column “{clash}” (names are "
            "compared ignoring case)."
        )
    return tuple(problems)


# --- Definitions and dependencies ----------------------------------------------------


def calculated_column(name: str, calc: Calculation) -> CalculatedColumn:
    """A stored definition whose dependencies are derived from its operands."""
    return CalculatedColumn(name, calc.kind, calc.to_config(), calc.references())


def definition_of(column: CalculatedColumn) -> Calculation:
    """The calculation of a stored column, refused if its metadata does not match."""
    try:
        calc = Calculation.from_config(column.definition)
    except ValueError as error:
        raise AnalysisConfigError(
            f"The definition of “{column.name}” cannot be read: {error}"
        ) from error
    if calc.kind is not column.kind or calc.references() != tuple(column.depends_on):
        raise AnalysisConfigError(
            f"The dependency information of “{column.name}” does not match its definition."
        )
    return calc


def dependents(columns: Sequence[CalculatedColumn], name: str) -> tuple[str, ...]:
    """Calculated columns that use ``name``, directly or through others, in order."""
    used = {name}
    found = []
    for column in columns:
        if column.name != name and used.intersection(column.depends_on):
            used.add(column.name)
            found.append(column.name)
    return tuple(found)


def rename_references(
    columns: Sequence[CalculatedColumn], old: str, new: str
) -> tuple[CalculatedColumn, ...]:
    """The columns with every operand that names ``old`` naming ``new`` instead."""
    renamed = []
    for column in columns:
        if old not in column.depends_on:
            renamed.append(column)
            continue
        calc = definition_of(column)
        operands = tuple(Operand(column=new) if o.column == old else o for o in calc.operands)
        updated = Calculation(calc.operation, operands, dict(calc.options))
        renamed.append(calculated_column(column.name, updated))
    return tuple(renamed)


def extend(data: pd.DataFrame, columns: Sequence[CalculatedColumn]) -> pd.DataFrame:
    """``data`` with each calculated column computed in order and appended.

    Each definition is checked against the columns available before it (its name new,
    its operands present and of fitting types), so a column can use only earlier ones.
    Raises ``AnalysisConfigError`` naming the column that failed. ``data`` is not
    changed (pandas Copy-on-Write: the result shares unchanged columns).
    """
    frame = data.copy(deep=False)
    for column in columns:
        calc = definition_of(column)
        problems = name_problems(column.name, [str(name) for name in frame.columns])
        if problems:
            raise AnalysisConfigError(f"“{column.name}”: {' '.join(problems)}")
        try:
            outcome = compute(frame, calc)
        except AnalysisConfigError as error:
            raise AnalysisConfigError(f"“{column.name}”: {error}") from error
        frame[column.name] = outcome.values.set_axis(frame.index)
    return frame


def build(base: pd.DataFrame, columns: Sequence[CalculatedColumn]) -> pd.DataFrame:
    """The Enriched data: the base with every calculated column (for regeneration)."""
    return extend(base, columns)


# --- Computing -----------------------------------------------------------------------


def compute(data: pd.DataFrame, calc: Calculation) -> Outcome:
    """The calculation's column for ``data`` (one value per row, in order).

    Raises ``AnalysisConfigError`` when the calculation does not fit the data.
    """
    infos = available_columns(data)
    names = [info.name for info in infos]
    ambiguous = sorted({name for name in names if names.count(name) > 1})
    problems = calculation_problems(calc, infos, ambiguous)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    positions = {name: index for index, name in enumerate(names)}
    spec = calc.operation.spec
    operands: list[object] = []
    for index, operand in enumerate(calc.operands):
        if operand.is_column:
            series = data.iloc[:, positions[operand.column]].reset_index(drop=True)
            operands.append(_Column(operand.column, series, infos[positions[operand.column]]))
        else:
            slot = spec.slots[0] if spec.variadic else spec.slots[index]
            operands.append(parse_constant(operand.value, slot.constant)[0])
    rows = len(data)
    kind = calc.operation.kind.value
    if kind == "numeric":
        values, counts = _numbers(calc, operands, rows)
    elif kind == "text":
        values, counts = _text(calc, operands, rows)
    else:
        values, counts = _dates(calc, operands, rows)
    full = {key: int(counts.get(key, 0)) for key in COUNT_KEYS}
    return Outcome(values.reset_index(drop=True), full)


def outcome_notes(counts: dict[str, int]) -> tuple[str, ...]:
    """What happened to rows, in plain sentences (nothing for zero counts)."""

    def rows(n: int) -> str:
        return f"{n:,} row" + ("" if n == 1 else "s")

    texts = {
        "missing_input": "{} have a missing value in a column used, so the result is missing.",
        "division_by_zero": "{} divide by zero, so the result is missing.",
        "invalid": "{} give no real, finite number (for example too large, or a fractional "
        "power of a negative number), so the result is missing.",
        "out_of_range": "{} fall outside the supported dates (years 1 to 9999, or 1678 to "
        "2261 for nanosecond columns), so the result is missing.",
        "shifted": "{} fall in a daylight-saving gap, where that local time does not exist; "
        "they were moved forward past the gap (for example 02:30 becomes 03:00).",
        "ambiguous": "{} fall on a local time that occurs twice as daylight saving ends; "
        "the earlier moment is used.",
    }
    return tuple(texts[key].format(rows(counts[key])) for key in COUNT_KEYS if counts.get(key))


@dataclass(frozen=True, eq=False)
class _Column:
    name: str
    series: pd.Series
    info: ColumnInfo


def _missing(operands: Sequence[object], rows: int) -> np.ndarray:
    missing = np.zeros(rows, dtype=bool)
    for operand in operands:
        if isinstance(operand, _Column):
            missing |= np.asarray(operand.series.isna(), dtype=bool)
    return missing


# --- Numbers -------------------------------------------------------------------------


def _mode(operands: Sequence[object]) -> str:
    """ "float" when any operand is floating point, else "decimal" when any is an exact
    decimal, else "integer"."""
    modes = set()
    for operand in operands:
        if isinstance(operand, _Column):
            series = operand.series
            if pd.api.types.is_float_dtype(series.dtype):
                modes.add("float")
            elif series.dtype == object:
                present = series.dropna()
                if any(isinstance(v, float | np.floating) for v in present):
                    modes.add("float")
                elif any(isinstance(v, Decimal) for v in present):
                    modes.add("decimal")
        elif isinstance(operand, Decimal):
            modes.add("decimal")
    return "float" if "float" in modes else "decimal" if "decimal" in modes else "integer"


def _numbers(calc: Calculation, operands: Sequence[object], rows: int):
    missing = _missing(operands, rows)
    counts = {"missing_input": int(missing.sum())}
    mode = _mode(operands)
    op = calc.operation
    if op is Operation.ROUND and mode == "integer":
        return _whole_column(_python(operands[0], missing), missing), counts
    if mode == "float":
        return _float_numbers(calc, operands, rows, missing, counts), counts
    if mode == "integer" and op in (Operation.DIVIDE, Operation.PERCENT_OF):
        if any(isinstance(o, _Column) and o.series.dtype == object for o in operands) or any(
            isinstance(o, int) and abs(o) >= 2**53 for o in operands
        ):  # Python whole numbers: divided exactly, then rounded once (or too large)
            return _python_numbers(calc, operands, rows, missing, counts, mode), counts
        return _float_numbers(calc, operands, rows, missing, counts), counts
    if mode == "integer" and op is not Operation.POWER:
        vectorized = _int64_numbers(calc, operands, rows, missing, counts)
        if vectorized is not None:
            return vectorized, counts
    return _python_numbers(calc, operands, rows, missing, counts, mode), counts


def _float_array(operand: object, rows: int) -> np.ndarray:
    if isinstance(operand, _Column):
        series = operand.series
        if series.dtype == object:
            return np.array(
                [np.nan if pd.isna(v) else _to_float(v) for v in series], dtype=np.float64
            )
        return series.to_numpy(dtype=np.float64, na_value=np.nan)
    return np.full(rows, _to_float(operand), dtype=np.float64)


def _to_float(value: object) -> float:
    """A number as floating point; one too large for it is infinite (then missing)."""
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _float_numbers(calc, operands, rows, missing, counts) -> pd.Series:
    op = calc.operation
    arrays = [_float_array(operand, rows) for operand in operands]
    zero = np.zeros(rows, dtype=bool)
    with np.errstate(all="ignore"):
        a = arrays[0]
        if op is Operation.ADD:
            result = a + arrays[1]
        elif op is Operation.SUBTRACT:
            result = a - arrays[1]
        elif op is Operation.MULTIPLY:
            result = a * arrays[1]
        elif op in (Operation.DIVIDE, Operation.PERCENT_OF, Operation.MODULO):
            zero = (arrays[1] == 0) & ~missing
            divisor = np.where(zero, 1.0, arrays[1])
            if op is Operation.MODULO:
                result = np.mod(a, divisor)
            else:
                result = a / divisor * (100.0 if op is Operation.PERCENT_OF else 1.0)
        elif op is Operation.POWER:
            zero = (a == 0) & (arrays[1] < 0) & ~missing
            result = np.power(a, np.where(zero, 1.0, arrays[1]))
        elif op is Operation.NEGATE:
            result = -a
        elif op is Operation.ABSOLUTE:
            result = np.abs(a)
        else:  # ROUND
            result = _round_floats(a, missing, calc.option("places"))
    invalid = ~np.isfinite(result) & ~missing & ~zero
    counts["division_by_zero"] = int(zero.sum())
    counts["invalid"] = int(invalid.sum())
    result = np.where(missing | zero | invalid, np.nan, result)
    return pd.Series(result, dtype=np.float64)


def _round_floats(values: np.ndarray, missing: np.ndarray, places: int) -> np.ndarray:
    quantum = Decimal(1).scaleb(-places)
    out = np.full(len(values), np.nan)
    for i in np.flatnonzero(~missing & np.isfinite(values)):
        exact = Decimal(repr(float(values[i])))
        out[i] = float(exact.quantize(quantum, rounding=ROUND_HALF_UP, context=_WIDE))
    return out


def _int64_parts(operand: object, rows: int) -> tuple[np.ndarray, np.ndarray] | None:
    """64-bit values and the missing mask, when the operand is safely held in int64."""
    if not isinstance(operand, _Column):
        if isinstance(operand, int) and -(2**62) < operand < 2**62:
            return np.full(rows, operand, dtype=np.int64), np.zeros(rows, dtype=bool)
        return None
    series = operand.series
    dtype = series.dtype
    if dtype is np.dtype(object) or not pd.api.types.is_integer_dtype(dtype):
        return None
    if pd.api.types.is_unsigned_integer_dtype(dtype) and np.dtype(dtype.type).itemsize == 8:
        return None
    mask = np.asarray(series.isna(), dtype=bool)
    return series.to_numpy(dtype=np.int64, na_value=0), mask


def _int64_numbers(calc, operands, rows, missing, counts) -> pd.Series | None:
    parts = [_int64_parts(operand, rows) for operand in operands]
    if any(part is None for part in parts):
        return None
    op = calc.operation
    values = [part[0] for part in parts]
    floats = [v.astype(np.float64) for v in values]
    a = values[0]
    with np.errstate(all="ignore"):
        if op is Operation.ADD:
            estimate = floats[0] + floats[1]
        elif op is Operation.SUBTRACT:
            estimate = floats[0] - floats[1]
        elif op is Operation.MULTIPLY:
            estimate = floats[0] * floats[1]
        else:  # NEGATE, ABSOLUTE, MODULO: no larger than the operands
            estimate = floats[0]
    if len(estimate) and np.abs(np.where(missing, 0.0, estimate)).max() >= _INT64_SAFE:
        return None  # could leave 64 bits: computed exactly instead
    zero = np.zeros(rows, dtype=bool)
    if op is Operation.ADD:
        result = a + values[1]
    elif op is Operation.SUBTRACT:
        result = a - values[1]
    elif op is Operation.MULTIPLY:
        result = a * values[1]
    elif op is Operation.MODULO:
        zero = (values[1] == 0) & ~missing
        result = np.mod(a, np.where(zero, 1, values[1]))
    elif op is Operation.NEGATE:
        result = -a
    else:
        result = np.abs(a)
    counts["division_by_zero"] = int(zero.sum())
    hidden = missing | zero
    return pd.Series(pd.arrays.IntegerArray(np.where(hidden, 0, result), hidden))


def _python(operand: object, missing: np.ndarray) -> list:
    """Python numbers (int, Decimal, float) of an operand, None where missing."""
    if isinstance(operand, _Column):
        values = operand.series.to_numpy(dtype=object)
        return [None if m else _plain(v) for v, m in zip(values, missing, strict=True)]
    return [None if m else operand for m in missing]


def _plain(value: object) -> object:
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


def _python_numbers(calc, operands, rows, missing, counts, mode) -> pd.Series:
    op = calc.operation
    columns = [_python(operand, missing) for operand in operands]
    decimal = mode == "decimal"
    negative_power = (
        op is Operation.POWER and not decimal and any(v is not None and v < 0 for v in columns[1])
    )
    out: list = []
    zero = invalid = 0
    for i in range(rows):
        if missing[i]:
            out.append(None)
            continue
        args = [column[i] for column in columns]
        try:
            if decimal:
                value = _decimal_op(calc, [Decimal(a) if isinstance(a, int) else a for a in args])
            else:
                value = _integer_op(calc, args, negative_power)
        except (ZeroDivisionError, DivisionByZero):
            zero += 1
            value = None
        except (InvalidOperation, Overflow, OverflowError, ArithmeticError):
            invalid += 1
            value = None
        else:
            if value is None:
                invalid += 1
        out.append(value)
    counts["division_by_zero"] = zero
    counts["invalid"] = invalid
    if decimal:
        return _decimal_column(out)
    if negative_power or op in (Operation.DIVIDE, Operation.PERCENT_OF):
        return pd.Series([np.nan if v is None else float(v) for v in out], dtype=np.float64)
    return _whole_column(out, np.array([v is None for v in out], dtype=bool))


def _integer_op(calc: Calculation, args: list, negative_power: bool) -> object:
    op = calc.operation
    a = args[0]
    if op is Operation.ADD:
        return a + args[1]
    if op is Operation.SUBTRACT:
        return a - args[1]
    if op is Operation.MULTIPLY:
        return a * args[1]
    if op is Operation.MODULO:
        if args[1] == 0:
            raise ZeroDivisionError
        return a % args[1]
    if op is Operation.NEGATE:
        return -a
    if op is Operation.ABSOLUTE:
        return abs(a)
    if op in (Operation.DIVIDE, Operation.PERCENT_OF):
        if args[1] == 0:
            raise ZeroDivisionError
        scale = 100 if op is Operation.PERCENT_OF else 1
        result = a * scale / args[1]  # exact true division of whole numbers, one rounding
        return result if math.isfinite(result) else None
    exponent = args[1]  # POWER
    if exponent < 0:
        if a == 0:
            raise ZeroDivisionError
        result = float(a) ** exponent
        return result if math.isfinite(result) else None
    if abs(a) >= 2 and exponent * math.log10(abs(a)) > _TOO_LARGE_DIGITS:
        return None
    result = a**exponent
    return float(result) if negative_power else result


def _decimal_op(calc: Calculation, args: list) -> Decimal:
    op = calc.operation
    a = args[0]
    if op is Operation.ADD:
        return _EXACT.add(a, args[1])
    if op is Operation.SUBTRACT:
        return _EXACT.subtract(a, args[1])
    if op is Operation.MULTIPLY:
        return _EXACT.multiply(a, args[1])
    if op is Operation.DIVIDE:
        return _ROUNDED.divide(a, args[1])
    if op is Operation.PERCENT_OF:
        return _ROUNDED.multiply(_ROUNDED.divide(a, args[1]), Decimal(100))
    if op is Operation.MODULO:
        if args[1] == 0:
            raise DivisionByZero
        remainder = _EXACT.remainder(a, args[1])  # the dividend's sign
        if remainder and (remainder < 0) != (args[1] < 0):
            remainder = _EXACT.add(remainder, args[1])  # the divisor's sign
        return remainder
    if op is Operation.NEGATE:
        return _EXACT.minus(a)
    if op is Operation.ABSOLUTE:
        return _EXACT.abs(a)
    if op is Operation.ROUND:
        return a.quantize(Decimal(1).scaleb(-calc.option("places")), ROUND_HALF_UP, _EXACT)
    if a == 0 and args[1] < 0:  # POWER
        raise DivisionByZero
    result = _ROUNDED.power(a, args[1])
    if not result.is_finite():
        raise InvalidOperation
    return result


def _whole_column(values: list, missing: np.ndarray) -> pd.Series:
    """Whole numbers as Int64 when they fit 64 bits, else exact Python ints."""
    present = [v for v in values if v is not None]
    if all(-(2**63) <= v < 2**63 for v in present):
        data = np.array([0 if v is None else v for v in values], dtype=np.int64)
        return pd.Series(pd.arrays.IntegerArray(data, np.asarray(missing, dtype=bool).copy()))
    return pd.Series(values, dtype=object)


def _decimal_column(values: list) -> pd.Series:
    """Exact decimals as objects; with no value at all, a float column (still numbers)."""
    if all(v is None for v in values):
        return pd.Series(np.full(len(values), np.nan), dtype=np.float64)
    return pd.Series(values, dtype=object)


# --- Text ----------------------------------------------------------------------------


def _as_text(operand: _Column) -> pd.Series:
    try:
        return to_text(operand.series, operand.name).reset_index(drop=True)
    except CleaningError as error:
        raise AnalysisConfigError(f'"{operand.name}" cannot be written as text: {error}') from error


def _text(calc: Calculation, operands: Sequence[object], rows: int):
    op = calc.operation
    if op is Operation.COMBINE:
        return _combine(calc, operands, rows)
    missing = _missing(operands, rows)
    counts = {"missing_input": int(missing.sum())}
    text = operands[0].series.astype(TEXT_DTYPE).reset_index(drop=True)
    accessor = text.str
    if op is Operation.UPPER:
        result = accessor.upper()
    elif op is Operation.LOWER:
        result = accessor.lower()
    elif op is Operation.TITLE:
        result = accessor.title()
    elif op is Operation.TRIM:
        result = accessor.strip()
    elif op is Operation.FIRST_CHARACTERS:
        result = accessor.slice(0, calc.option("count"))
    elif op is Operation.LAST_CHARACTERS:
        result = accessor.slice(-calc.option("count"))
    elif op is Operation.REPLACE:
        result = accessor.replace(calc.option("find"), calc.option("replace_with"), regex=False)
    else:  # LENGTH
        lengths = accessor.len().to_numpy(dtype=np.float64, na_value=np.nan)
        hidden = np.isnan(lengths) | missing
        data = np.where(hidden, 0, lengths).astype(np.int64)
        return pd.Series(pd.arrays.IntegerArray(data, hidden)), counts
    return result.astype(TEXT_DTYPE), counts


def _combine(calc: Calculation, operands: Sequence[object], rows: int):
    separator = calc.option("separator")
    as_empty = calc.option("missing_as_empty")
    parts: list[pd.Series] = []
    column_missing = []
    for operand in operands:
        if isinstance(operand, _Column):
            text = _as_text(operand)
            column_missing.append(np.asarray(text.isna(), dtype=bool))
            parts.append(text.fillna("") if as_empty else text)
        else:
            parts.append(pd.Series([operand] * rows, dtype=TEXT_DTYPE))
    result = parts[0].astype(TEXT_DTYPE)
    for part in parts[1:]:
        result = result + separator + part.astype(TEXT_DTYPE)
    stacked = np.vstack(column_missing) if column_missing else np.zeros((1, rows), dtype=bool)
    missing = stacked.all(axis=0) if as_empty else stacked.any(axis=0)
    result = result.astype(object).where(~missing, None)
    return pd.Series(result, dtype=TEXT_DTYPE), {"missing_input": int(missing.sum())}


# --- Dates ---------------------------------------------------------------------------


def _moments(operand: _Column) -> pd.Series:
    try:
        return as_datetimes(operand.series, operand.name)
    except AnalysisConfigError as error:
        raise AnalysisConfigError(
            f'"{operand.name}" mixes dates with and without a time zone, or dates in '
            "different time zones, or holds values that are not dates; it cannot be used "
            "in a date calculation."
        ) from error


def _wall_clock(moments: pd.Series) -> tuple[np.ndarray, object, str]:
    """Local date and time (numpy, NaT where missing), the zone, and the time unit."""
    zone = moments.dt.tz
    naive = moments.dt.tz_localize(None) if zone is not None else moments
    unit = np.datetime_data(naive.dtype)[0]
    return naive.to_numpy(dtype=f"datetime64[{unit}]"), zone, unit


def _year_bounds(unit: str) -> tuple[int, int]:
    return (1678, 2261) if unit == "ns" else (1, 9999)


def _dates(calc: Calculation, operands: Sequence[object], rows: int):
    op = calc.operation
    if op is Operation.DATE_DIFFERENCE:
        return _difference(calc, operands, rows)
    moments = _moments(operands[0])
    local, zone, unit = _wall_clock(moments)
    missing = _missing(operands, rows)
    counts = {"missing_input": int(missing.sum())}
    if op is Operation.DATE_PART:
        return _part(pd.Series(local), calc.option("part"), missing), counts
    days = local.astype("datetime64[D]")
    time_of_day = local - days.astype(f"datetime64[{unit}]")
    if op is Operation.START_OF:
        period = {"day": "D", "month": "M", "year": "Y"}[calc.option("unit")]
        starts = days.astype(f"datetime64[{period}]").astype(f"datetime64[{unit}]")
        result = np.where(missing, np.datetime64("NaT", unit), starts)
    else:
        result = _shifted(calc, operands, days, time_of_day, unit, missing, counts)
    return _localized(result, zone, unit, counts), counts


def _shifted(calc, operands, days, time_of_day, unit, missing, counts) -> np.ndarray:
    """Add or subtract an amount of days, weeks, months, or years (calendar arithmetic)."""
    unit_name = calc.option("unit")
    amount_operand = operands[1]
    if isinstance(amount_operand, _Column):
        amounts = [
            None if m else _plain(v)
            for v, m in zip(amount_operand.series.to_numpy(dtype=object), missing, strict=True)
        ]
    else:
        amounts = [amount_operand] * len(days)
    sign = 1 if calc.operation is Operation.ADD_TIME else -1
    limit = _MAX_AMOUNT[unit_name]
    too_far = np.array([a is not None and abs(a) > limit for a in amounts], dtype=bool)
    steps = np.array(
        [0 if a is None or abs(a) > limit else sign * int(a) for a in amounts], dtype=np.int64
    )
    valid = ~missing & ~too_far
    day_numbers = np.where(valid, days.astype(np.int64), 0)
    if unit_name in ("days", "weeks"):
        new_days = day_numbers + steps * (7 if unit_name == "weeks" else 1)
    else:
        months = np.where(valid, days.astype("datetime64[M]").astype(np.int64), 0)
        first = months.astype("datetime64[M]").astype("datetime64[D]").astype(np.int64)
        day_of_month = day_numbers - first + 1
        target = months + steps * (12 if unit_name == "years" else 1)
        target_first = target.astype("datetime64[M]").astype("datetime64[D]").astype(np.int64)
        following = (target + 1).astype("datetime64[M]").astype("datetime64[D]").astype(np.int64)
        new_days = target_first + np.minimum(day_of_month, following - target_first) - 1
    low, high = _year_bounds(unit)
    years = new_days.astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64) + 1970
    outside = valid & ((years < low) | (years > high))
    outside |= too_far & ~missing
    counts["out_of_range"] = int(outside.sum())
    keep = valid & ~outside
    safe_days = np.where(keep, new_days, 0).astype("datetime64[D]").astype(f"datetime64[{unit}]")
    shifted = safe_days + np.where(keep, time_of_day, np.timedelta64(0, unit))
    return np.where(keep, shifted, np.datetime64("NaT", unit))


def _localized(local: np.ndarray, zone: object, unit: str, counts: dict) -> pd.Series:
    """Local wall-clock times placed back in the zone (gap: forward; repeat: earlier)."""
    naive = pd.Series(local, dtype=f"datetime64[{unit}]")
    if zone is None:
        return naive
    rows = len(naive)
    earlier = np.ones(rows, dtype=bool)  # True = daylight-saving time = the earlier moment
    present = np.asarray(naive.notna(), dtype=bool)
    gaps = naive.dt.tz_localize(zone, ambiguous=earlier, nonexistent="NaT")
    repeats = naive.dt.tz_localize(zone, ambiguous="NaT", nonexistent="shift_forward")
    counts["shifted"] = int((present & np.asarray(gaps.isna(), dtype=bool)).sum())
    counts["ambiguous"] = int((present & np.asarray(repeats.isna(), dtype=bool)).sum())
    return naive.dt.tz_localize(zone, ambiguous=earlier, nonexistent="shift_forward")


def _part(local: pd.Series, part: str, missing: np.ndarray) -> pd.Series:
    parts = {
        "year": lambda dt: dt.year,
        "quarter": lambda dt: dt.quarter,
        "month": lambda dt: dt.month,
        "day": lambda dt: dt.day,
        "iso_week": lambda dt: dt.isocalendar().week,
        "weekday": lambda dt: dt.day_of_week + 1,  # ISO: 1 = Monday to 7 = Sunday
        "hour": lambda dt: dt.hour,
    }
    values = parts[part](local.dt)
    numbers = pd.Series(values).to_numpy(dtype=np.float64, na_value=np.nan)
    hidden = np.isnan(numbers) | missing
    return pd.Series(pd.arrays.IntegerArray(np.where(hidden, 0, numbers).astype(np.int64), hidden))


def _difference(calc: Calculation, operands: Sequence[object], rows: int):
    day_numbers = []
    zones = set()
    missing = _missing(operands, rows)
    for operand in operands:
        if isinstance(operand, _Column):
            local, zone, _ = _wall_clock(_moments(operand))
            zones.add(None if zone is None else str(zone))
            day_numbers.append(local.astype("datetime64[D]").astype(np.int64))
        else:
            day = np.datetime64(operand, "D").astype(np.int64)
            day_numbers.append(np.full(rows, day, dtype=np.int64))
    if len(zones) > 1:
        raise AnalysisConfigError(
            "From and To are in different time zones (or one has none); calendar days can "
            "only be counted in one zone."
        )
    days = np.where(missing, 0, day_numbers[1] - day_numbers[0])
    if calc.option("unit") == "weeks":
        days = np.sign(days) * (np.abs(days) // 7)  # complete weeks, toward zero
    values = pd.Series(pd.arrays.IntegerArray(days.astype(np.int64), missing.copy()))
    return values, {"missing_input": int(missing.sum())}
