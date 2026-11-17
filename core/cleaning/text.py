"""Text cleaning actions: trimming spaces and changing case (PRODUCT_SPEC.md, section 7).

``TrimWhitespace`` removes whitespace around text values and, optionally, collapses
every run of whitespace inside them into one space. ``ChangeCase`` converts text to
lower or upper case. Whitespace is Unicode whitespace (spaces, tabs, line breaks,
non-breaking spaces; Python's ``str.isspace``). Case changes use Unicode case mapping,
so a value can change length (``"ß"`` becomes ``"SS"``).

Which cells change. Text columns (``str``, ``string``, and Arrow text) are transformed
cell by cell. In object columns only text cells are transformed; numbers, Booleans,
dates, and other values are left exactly as they are (never converted to text) and
counted as ``non_text_values``. Columns without text (numeric, Boolean, date-time) are
refused, and so are categorical columns, whose categories could merge. Missing values
stay missing, and trimming never makes a value missing: a value of only spaces becomes
the empty text ``""``. Row order, row labels, and other columns are unchanged.

Each distinct text is transformed once, so the result is identical for every
storage type and deterministic. Resolved settings record, per column, how many cells
changed and how many object cells were not text.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

import numpy as np
import pandas as pd

from core.cleaning.support import column_names, is_object, quoted_names, resolve_columns, summarize
from core.cleaning.values import check_same_type, is_text_dtype
from core.common.cleaning_types import OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError

_WHITESPACE = re.compile(r"\s+")  # Unicode whitespace, as str.isspace


class TextCase(StrEnum):
    LOWER = "lower"
    UPPER = "upper"


@dataclass(frozen=True)
class TrimWhitespace:
    """Remove surrounding whitespace; optionally collapse inner runs to one space."""

    columns: tuple[str, ...]
    collapse_spaces: bool = False

    operation_type: ClassVar[str] = "trim_whitespace"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        if not isinstance(self.collapse_spaces, bool):
            raise CleaningConfigError("Collapsing repeated spaces is either on or off.")

    def describe(self) -> str:
        extra = " and collapse repeated spaces" if self.collapse_spaces else ""
        return f"Trim spaces around values in {quoted_names(self.columns)}{extra}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        if self.collapse_spaces:
            return transform_columns(data, self.columns, _trim_and_collapse, self._params())
        return transform_columns(data, self.columns, str.strip, self._params())

    def _params(self) -> dict[str, object]:
        return {"columns": self.columns, "collapse_spaces": self.collapse_spaces}


@dataclass(frozen=True)
class ChangeCase:
    """Convert text to lower or upper case."""

    columns: tuple[str, ...]
    case: TextCase

    operation_type: ClassVar[str] = "change_case"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        try:
            object.__setattr__(self, "case", TextCase(self.case))
        except ValueError:
            raise CleaningConfigError(
                f'"{self.case}" is not a supported case. Choose "lower" or "upper".'
            ) from None

    def describe(self) -> str:
        return f"Convert text in {quoted_names(self.columns)} to {self.case} case"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        function = str.lower if self.case is TextCase.LOWER else str.upper
        params = {"columns": self.columns, "case": self.case.value}
        return transform_columns(data, self.columns, function, params)


# --- Shared text transformation ------------------------------------------------------


def transform_columns(
    data: pd.DataFrame,
    names: tuple[str, ...],
    function: Callable[[str], str],
    params: dict[str, object],
) -> OperationResult:
    """Apply ``function`` to every text cell of the named columns (see the module docs)."""
    positions = resolve_columns(data, names)
    result = data.copy(deep=False)
    changed: dict[str, int] = {}
    skipped: dict[str, int] = {}
    for name, position in zip(names, positions, strict=True):
        column = data.iloc[:, position]
        new, changed[name], skipped[name] = transform_text(column, function, name)
        if changed[name]:
            check_same_type(column, new, name)
            result.isetitem(position, new)
    params = {**params, "changed": changed, "non_text_values": skipped}
    return OperationResult(result, summarize(data, result, columns=positions), params)


def transform_text(
    column: pd.Series, function: Callable[[str], str], name: str
) -> tuple[pd.Series, int, int]:
    """The column with its text cells transformed, the changed count, and non-text cells."""
    check_text_column(column, name)
    values = column.array
    if is_object(column):
        text = np.array([isinstance(value, str) for value in values], dtype=bool)
    else:
        text = ~np.asarray(column.isna(), dtype=bool)
    positions = np.flatnonzero(text)
    skipped = int((~text & ~np.asarray(column.isna(), dtype=bool)).sum())
    cache: dict[str, str] = {}
    changed_positions, changed_values = [], []
    for position in positions:
        old = values[position]
        new = cache.get(old)
        if new is None:
            new = cache[old] = function(old)
        if new != old:
            changed_positions.append(position)
            changed_values.append(new)
    if not changed_positions:
        return column, 0, skipped
    result = column.copy()
    result.iloc[changed_positions] = np.array(changed_values, dtype=object)
    return result, len(changed_positions), skipped


def check_text_column(column: pd.Series, name: str) -> None:
    """Refuse columns whose values cannot be text (or whose categories could merge)."""
    if isinstance(column.dtype, pd.CategoricalDtype):
        raise CleaningOperationError(
            f'Column "{name}" is categorical; convert it to text before changing its text.'
        )
    if not (is_text_dtype(column.dtype) or is_object(column)):
        raise CleaningOperationError(
            f'Column "{name}" holds {column.dtype} values, not text, so its text cannot be changed.'
        )


def _trim_and_collapse(value: str) -> str:
    return _WHITESPACE.sub(" ", value.strip())
