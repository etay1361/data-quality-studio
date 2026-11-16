"""Reading rule settings typed by a user, according to the target column's type.

Allowed Values compare type-aware (``core.common.rule_types.AllowedValuesParams``), so
the text a user types must become the same kind of value the column holds:

- Number columns (stored Integer or Decimal): each entry must be a plain number as
  Profiling defines it (``core.profiling.semantic_types.NUMBER_PATTERN``); ``7`` and
  ``007`` both mean the number 7. Entries that are not numbers are reported, never
  dropped.
- Boolean columns: ``true`` or ``false`` (any case).
- Date/time columns: ISO dates (``2025-01-31``) or date-times (``2025-01-31 14:00``).
- Every other column (text, mixed, identifiers stored as text): entries stay exactly
  as typed, so codes such as ``007`` are never turned into numbers.

One entry per line. Empty lines are ignored; a line ending (``\\r``) is removed, but
other spaces are kept, because they matter for exact comparison.
"""

import re
from datetime import date, datetime

from core.common.data_types import ColumnKind
from core.profiling.semantic_types import NUMBER_PATTERN

_NUMBER = re.compile(NUMBER_PATTERN)
_TRUE, _FALSE = "true", "false"


def allowed_values_reading(kind: ColumnKind) -> str:
    """How entries will be read for a column of this kind, for display."""
    if kind in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        return "numbers"
    if kind is ColumnKind.BOOLEAN:
        return "true or false"
    if kind is ColumnKind.DATETIME:
        return "dates (YYYY-MM-DD)"
    return "text, exactly as typed"


def parse_allowed_values(text: str, kind: ColumnKind) -> tuple[tuple[object, ...], tuple[str, ...]]:
    """The allowed values typed in ``text`` (one per line), and any problems.

    Duplicates are removed, keeping the first. Problems name the entries that cannot be
    read for the column's type; the values are then incomplete and must not be saved.
    """
    values: list[object] = []
    problems: list[str] = []
    for line in str(text).split("\n"):
        entry = line.removesuffix("\r")
        if not entry.strip():
            continue
        value, problem = _read(entry, kind)
        if problem:
            problems.append(problem)
        elif not _same_kind_present(value, values):
            values.append(value)
    return tuple(values), tuple(problems)


def parse_optional_number(text: str | None, label: str) -> tuple[int | float | None, str | None]:
    """A number typed by the user, or None when left empty, and any problem.

    Uses Profiling's number definition, so a bound is written like the column's values:
    plain decimal notation, no thousands separators or currency symbols.
    """
    entry = (text or "").strip()
    if not entry:
        return None, None
    if not _NUMBER.fullmatch(entry):
        return None, f'The {label} "{entry}" is not a number. Use plain digits, for example 1250.5.'
    return (int(entry) if re.fullmatch(r"[+-]?\d+", entry) else float(entry)), None


def format_number(value: int | float | None) -> str:
    """A saved bound as editable text: empty for None, no trailing ``.0``."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_allowed_values(values: tuple[object, ...]) -> str:
    """Saved allowed values as editable text, one per line (the inverse of parsing)."""
    lines = []
    for value in values:
        if isinstance(value, bool):
            lines.append(_TRUE if value else _FALSE)
        elif isinstance(value, datetime):
            lines.append(value.isoformat(sep=" ") if value.time() else value.date().isoformat())
        elif isinstance(value, date):
            lines.append(value.isoformat())
        elif isinstance(value, float) and value.is_integer():
            lines.append(str(int(value)))
        else:
            lines.append(str(value))
    return "\n".join(lines)


def _read(entry: str, kind: ColumnKind) -> tuple[object, str | None]:
    if kind in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        stripped = entry.strip()
        if not _NUMBER.fullmatch(stripped):
            return None, f'"{entry}" is not a number, but the column holds numbers.'
        number = float(stripped)
        is_integral = re.fullmatch(r"[+-]?\d+", stripped) is not None
        return (int(stripped) if is_integral else number), None
    if kind is ColumnKind.BOOLEAN:
        word = entry.strip().casefold()
        if word not in (_TRUE, _FALSE):
            return None, f'"{entry}" is not true or false, but the column holds true/false values.'
        return word == _TRUE, None
    if kind is ColumnKind.DATETIME:
        try:
            moment = datetime.fromisoformat(entry.strip())
        except ValueError:
            return None, f'"{entry}" is not a date in the form YYYY-MM-DD.'
        return (
            moment.date()
            if moment == datetime.combine(moment.date(), datetime.min.time())
            else moment
        ), None
    return entry, None


def _same_kind_present(value: object, values: list[object]) -> bool:
    """Whether an equal value of the same Python type is already listed.

    ``True == 1`` in Python, so plain membership would merge a boolean into a number.
    """
    return any(type(existing) is type(value) and existing == value for existing in values)
