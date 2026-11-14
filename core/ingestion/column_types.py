"""Conservative column types for CSV import (PRODUCT_SPEC.md, section 4).

A CSV file carries no types: every cell is text. The reader keeps every cell exactly as
written in the file, and a column is converted only when the conversion loses nothing.
Number recognition uses the same definitions as Profiling
(``core.profiling.semantic_types``), so Import and Profiling never disagree about what a
number is.

Missing values
--------------
Only empty cells are missing. Text that is often used for missing values, such as
``N/A`` or ``null``, stays text: turning it into a missing value is a decision for the
user (Cleaning), not something Import does silently. ``missing_marker_cells`` counts
such cells so Import can report them.

Automatic type of a column (from its non-missing values)
--------------------------------------------------------
1. No values -> Empty.
2. Every value is ``True``/``TRUE``/``true`` or ``False``/``FALSE``/``false`` (the
   spellings pandas recognizes) -> Boolean.
3. Every value is a plain number (``NUMBER_PATTERN``) written without surrounding
   spaces, without a leading zero (``007``), and with at most ``MAX_EXACT_DIGITS``
   significant digits -> Number. Whole numbers without missing values become 64-bit
   integers; otherwise the column becomes float64, which holds every such value exactly.
4. Anything else -> Text, the exact values from the file.

A column whose values would all be numbers but which has a leading zero, a value with
more than ``MAX_EXACT_DIGITS`` digits, or surrounding spaces stays Text: such values
are usually codes (postal codes, account numbers), and converting them would change
them. ``ColumnTypePlan.note`` says why.

User choices
------------
- Any Number or Boolean column may be kept as Text (nothing changes).
- A column kept as Text for one of the reasons above may be imported as Number;
  ``ColumnTypePlan.loss`` then describes exactly what changes, with examples.
- Columns that contain values that are not numbers cannot be converted at import,
  because those values would become missing. That belongs to Cleaning (Phase 4).
- Dates are never converted at import (day/month order can be ambiguous); Profiling
  recognizes them, and Cleaning converts them.
"""

from collections.abc import Mapping
from decimal import Decimal
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import ColumnTypePlan, ImportType
from core.common.exceptions import ImportOptionsError
from core.profiling.semantic_types import (
    LEADING_ZERO_PATTERN,
    MAX_EXACT_DIGITS,
    NUMBER_PATTERN,
    long_number_mask,
)

TRUE_VALUES: Final = frozenset({"True", "TRUE", "true"})
FALSE_VALUES: Final = frozenset({"False", "FALSE", "false"})
# Text pandas would read as missing by default (compared without case and spaces).
MISSING_MARKERS: Final = frozenset(
    {"na", "n/a", "nan", "-nan", "null", "none", "#n/a", "#n/a n/a", "#na", "<na>"}
)
MAX_LOSS_EXAMPLES: Final = 3
_WHOLE_NUMBER: Final = r"[+-]?\d+"
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1


def apply_column_types(
    raw: pd.DataFrame, choices: Mapping[str, ImportType] | None = None
) -> tuple[pd.DataFrame, tuple[ColumnTypePlan, ...]]:
    """Type every column of a CSV table read as text, applying the user's choices.

    ``raw`` holds the exact cell text, with ``None`` for empty cells. ``choices`` maps
    column names to the type the user selected. Returns the typed table and one plan
    per column. Raises ``ImportOptionsError`` for unknown columns or types that are
    not offered for a column.
    """
    choices = dict(choices or {})
    names = [str(name) for name in raw.columns]
    unknown = sorted(set(choices) - set(names))
    if unknown:
        raise ImportOptionsError(f'The file has no column named "{unknown[0]}".')
    columns: dict[str, pd.Series] = {}
    plans: list[ColumnTypePlan] = []
    for position, name in enumerate(names, start=1):
        series, plan = type_column(
            raw.iloc[:, position - 1], position=position, name=name, choice=choices.get(name)
        )
        columns[name] = series
        plans.append(plan)
    data = pd.DataFrame(columns, index=raw.index)
    return data, tuple(plans)


def type_column(
    values: pd.Series, *, position: int, name: str, choice: ImportType | None = None
) -> tuple[pd.Series, ColumnTypePlan]:
    """Type one column read as text (``None`` for empty cells)."""
    missing = values.isna().to_numpy()
    present = values[~missing].astype(str)
    automatic, options, note, numbers = _analyze(present)

    chosen = automatic if choice is None else ImportType(choice)
    if chosen is not automatic and chosen not in options:
        raise ImportOptionsError(_not_offered(name, chosen, automatic))

    loss, examples = None, ()
    if chosen is ImportType.EMPTY:
        series = pd.Series(np.nan, index=values.index, dtype="float64")
    elif chosen is ImportType.BOOLEAN:
        series = _booleans(values, present, missing)
    elif chosen is ImportType.NUMBER:
        series = _numbers(values, numbers, missing)
        if automatic is not ImportType.NUMBER:  # automatic conversions lose nothing
            loss, examples = _number_loss(present, numbers, series[~missing])
    else:
        series = pd.Series(values.to_numpy(dtype=object), index=values.index, dtype="str")
    plan = ColumnTypePlan(
        position=position,
        name=name,
        automatic=automatic,
        chosen=chosen,
        options=options,
        note=note,
        loss=loss,
        loss_examples=examples,
    )
    return series.rename(name), plan


def missing_marker_cells(data: pd.DataFrame) -> tuple[int, str | None]:
    """How many text cells hold a common missing-value marker, and one example."""
    count, example = 0, None
    longest = max(len(marker) for marker in MISSING_MARKERS)
    for index in range(len(data.columns)):
        column = data.iloc[:, index]
        if not (pd.api.types.is_object_dtype(column) or pd.api.types.is_string_dtype(column)):
            continue
        present = column.dropna()
        if pd.api.types.is_object_dtype(present):  # XLSX columns can mix types
            present = present[present.map(type).eq(str).to_numpy()]
        text = present.astype("str")
        short = text[text.str.len() <= longest + 8]  # allow a few surrounding spaces
        markers = short[short.str.strip().str.lower().isin(MISSING_MARKERS)]
        count += len(markers)
        if example is None and len(markers):
            example = markers.iloc[0]
    return count, example


# --- Analysis ------------------------------------------------------------------------


def _analyze(
    present: pd.Series,
) -> tuple[ImportType, tuple[ImportType, ...], str | None, pd.Series | None]:
    """Automatic type, offered types, explanation, and the number text (if numeric)."""
    if present.empty:
        return ImportType.EMPTY, (), None, None
    if present.isin(TRUE_VALUES | FALSE_VALUES).all():
        return ImportType.BOOLEAN, (ImportType.BOOLEAN, ImportType.TEXT), None, None
    stripped = present.str.strip()
    if not stripped.str.fullmatch(NUMBER_PATTERN).all():
        return ImportType.TEXT, (), None, None

    options = (ImportType.TEXT, ImportType.NUMBER)
    reasons = []
    leading = stripped[stripped.str.match(LEADING_ZERO_PATTERN)]
    if len(leading):
        reasons.append(f"{_values(len(leading))} leading zeros, for example {_quote(leading)}")
    long = stripped[long_number_mask(stripped)]
    if len(long):
        reasons.append(
            f"{_values(len(long))} more than {MAX_EXACT_DIGITS} digits, for example {_quote(long)}"
        )
    spaced = present[stripped != present]
    if len(spaced):
        reasons.append(
            f"{_values(len(spaced))} spaces around the number, for example {_quote(spaced)}"
        )
    if not reasons:
        return ImportType.NUMBER, options, None, stripped
    note = (
        "Kept as text because converting would change values: "
        + "; ".join(reasons)
        + ". Values like these are usually codes or identifiers."
    )
    return ImportType.TEXT, options, note, stripped


def _not_offered(name: str, chosen: ImportType, automatic: ImportType) -> str:
    if chosen is ImportType.NUMBER:
        return (
            f'Column "{name}" cannot be imported as Number because some values are not '
            "numbers; they would become missing. Import it as Text and convert it in "
            "Cleaning, where those values can be handled explicitly."
        )
    return f'Column "{name}" cannot be imported as {chosen.value}; it is read as {automatic.value}.'


# --- Conversion ----------------------------------------------------------------------


def _booleans(values: pd.Series, present: pd.Series, missing: np.ndarray) -> pd.Series:
    flags = present.isin(TRUE_VALUES).to_numpy()
    if not missing.any():
        return pd.Series(flags, index=values.index, dtype=bool)
    result = np.full(len(values), np.nan, dtype=object)  # as pandas reads booleans with gaps
    result[np.flatnonzero(~missing)] = flags
    return pd.Series(result, index=values.index, dtype=object)


def _numbers(values: pd.Series, numbers: pd.Series, missing: np.ndarray) -> pd.Series:
    """int64 for whole numbers without gaps (when they fit), float64 otherwise."""
    if not missing.any() and numbers.str.fullmatch(_WHOLE_NUMBER).all():
        if numbers.str.len().max() <= 18:  # at most 18 digits always fits in int64
            return pd.Series(numbers.astype("int64").to_numpy(), index=values.index, dtype="int64")
        integers = [int(text) for text in numbers]
        if min(integers) >= _INT64_MIN and max(integers) <= _INT64_MAX:
            return pd.Series(integers, index=values.index, dtype="int64")
    result = np.full(len(values), np.nan)
    result[np.flatnonzero(~missing)] = numbers.astype(float).to_numpy()
    return pd.Series(result, index=values.index, dtype="float64")


def _number_loss(
    present: pd.Series, numbers: pd.Series, converted: pd.Series
) -> tuple[str | None, tuple[tuple[str, str], ...]]:
    """What converting text to numbers changes, beyond writing style (``1.50`` -> 1.5)."""
    texts = [_number_text(value) for value in converted]
    spaces = (numbers != present).to_numpy()
    leading = numbers.str.match(LEADING_ZERO_PATTERN).to_numpy()
    changed = np.array(
        [Decimal(text) != Decimal(written) for text, written in zip(texts, numbers, strict=True)]
    )
    long = long_number_mask(numbers)
    rounded_later = long & ~changed

    parts = []
    if leading.any():
        count = int(leading.sum())
        parts.append(f"{_values(count, 'lose', 'loses')} {_their(count)} leading zeros")
    if changed.any():
        count = int(changed.sum())
        one = count == 1
        parts.append(
            f"{_values(count, 'change', 'changes')} because {'it has' if one else 'they have'} "
            f"more than {MAX_EXACT_DIGITS} digits and cannot be stored exactly"
        )
    if rounded_later.any():
        count = int(rounded_later.sum())
        one = count == 1
        parts.append(
            f"{_values(count, 'have', 'has')} more than {MAX_EXACT_DIGITS} digits: "
            f"{'it is' if one else 'they are'} stored exactly for now, but "
            f"calculations may round {'it' if one else 'them'}"
        )
    if spaces.any():
        count = int(spaces.sum())
        parts.append(
            f"{_values(count, 'lose', 'loses')} the spaces around {'it' if count == 1 else 'them'}"
        )
    if not parts:
        return None, ()
    flagged = np.flatnonzero(leading | changed | rounded_later | spaces)[:MAX_LOSS_EXAMPLES]
    examples = tuple((str(present.iloc[i]), texts[i]) for i in flagged)
    return "Converting to Number: " + "; ".join(parts) + ".", examples


def _number_text(value: float | int) -> str:
    """A converted number as text, without a trailing ``.0`` for whole numbers."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(float(value)) if isinstance(value, float) else str(value)


# --- Helpers -------------------------------------------------------------------------


def _values(count: int, plural_verb: str = "have", singular_verb: str = "has") -> str:
    return f"{count:,} {'value' if count == 1 else 'values'} " + (
        singular_verb if count == 1 else plural_verb
    )


def _their(count: int) -> str:
    return "its" if count == 1 else "their"


def _quote(values: pd.Series) -> str:
    return f'"{values.iloc[0]}"'
