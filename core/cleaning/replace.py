"""Value replacement (PRODUCT_SPEC.md, section 7).

``ReplaceValues`` replaces values in selected columns, with one of two literal matching
rules (there are no patterns or regular expressions):

- ``whole_value``: a cell is replaced when its entire value equals ``find``, compared
  by type: the text ``"1"`` never matches the number 1, and in object columns ``1``,
  ``1.0`` and ``True`` are different values. ``find`` is read as the column stores it
  (in a decimal column, ``1`` finds ``1.0``) and must fit the column's type. The
  replacement must fit the column's type as well (``core.cleaning.values``), so the
  column keeps its type; ``replacement=None`` makes the matching cells missing, which
  is refused for column types that cannot hold missing values. Text comparison is
  exact (case and spaces count).
- ``within_text``: every occurrence of the text ``find`` inside a text cell is replaced
  by the text ``replacement`` (possibly empty), left to right and without overlaps, as
  ``str.replace``. Matching is case-sensitive. Like the other text actions
  (``core.cleaning.text``), only text cells change; other values in object columns are
  left as they are.

Missing cells are never matched. Resolved settings record the rule, the values, and per
column how many cells were replaced.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from core.cleaning.support import (
    column_names,
    exact_key,
    is_object,
    quoted_names,
    resolve_columns,
    summarize,
)
from core.cleaning.text import transform_columns
from core.cleaning.values import (
    check_same_type,
    check_scalar_value,
    compatible_value,
    show_value,
    written_exactly,
)
from core.common.cleaning_types import OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError


class MatchRule(StrEnum):
    WHOLE_VALUE = "whole_value"
    WITHIN_TEXT = "within_text"


@dataclass(frozen=True)
class ReplaceValues:
    """Replace ``find`` with ``replacement`` in ``columns`` (see the module documentation)."""

    columns: tuple[str, ...]
    find: Any
    replacement: Any
    match: MatchRule = MatchRule.WHOLE_VALUE

    operation_type: ClassVar[str] = "replace_values"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))
        try:
            object.__setattr__(self, "match", MatchRule(self.match))
        except ValueError:
            raise CleaningConfigError(
                f'"{self.match}" is not a matching rule. Choose "whole_value" or "within_text".'
            ) from None
        if self.match is MatchRule.WITHIN_TEXT:
            if not isinstance(self.find, str) or not self.find:
                raise CleaningConfigError("Enter the text to find; it cannot be empty.")
            if not isinstance(self.replacement, str):
                raise CleaningConfigError(
                    "Text found inside values can only be replaced by text (possibly empty)."
                )
            if self.find == self.replacement:
                raise CleaningConfigError("The replacement is the same as the text to find.")
            return
        check_scalar_value(self.find, "value to find")
        if self.replacement is not None:
            check_scalar_value(self.replacement, "replacement")
            if exact_key(self.find) == exact_key(self.replacement):
                raise CleaningConfigError("The replacement is the same as the value to find.")

    def describe(self) -> str:
        names = quoted_names(self.columns)
        if self.match is MatchRule.WITHIN_TEXT:
            return (
                f"Replace the text {show_value(self.find)} with "
                f"{show_value(self.replacement)} inside values of {names}"
            )
        target = "a missing value" if self.replacement is None else show_value(self.replacement)
        return f"Replace the value {show_value(self.find)} with {target} in {names}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        params = {
            "match": self.match.value,
            "columns": self.columns,
            "find": self.find,
            "replacement": self.replacement,
        }
        if self.match is MatchRule.WITHIN_TEXT:
            find, replacement = self.find, self.replacement
            result = transform_columns(
                data, self.columns, lambda text: text.replace(find, replacement), params
            )
            replaced = result.resolved_params["changed"]
            return OperationResult(result.data, result.summary, {**params, "replaced": replaced})
        return self._replace_whole_values(data, params)

    def _replace_whole_values(self, data: pd.DataFrame, params: dict) -> OperationResult:
        positions = resolve_columns(data, self.columns)
        result = data.copy(deep=False)
        replaced: dict[str, int] = {}
        for name, position in zip(self.columns, positions, strict=True):
            column = data.iloc[:, position]
            found = matches(column, compatible_value(column, self.find, name))
            if self.replacement is None:
                new_value = missing_marker(column, name)
            else:
                new_value = compatible_value(column, self.replacement, name)
            replaced[name] = int(found.sum())
            if not replaced[name]:
                continue
            new = column.copy()
            new.iloc[np.flatnonzero(found)] = new_value
            check_same_type(column, new, name)
            if self.replacement is not None and not written_exactly(new[found], new_value):
                raise CleaningOperationError(
                    f'Column "{name}" cannot hold {show_value(new_value)} without changing it.'
                )
            result.isetitem(position, new)
        summary = summarize(data, result, columns=positions)
        return OperationResult(result, summary, {**params, "replaced": replaced})


def matches(column: pd.Series, value: object) -> np.ndarray:
    """Cells whose value equals ``value`` by type; missing cells never match."""
    if is_object(column):
        key = exact_key(value)
        return np.array([exact_key(item) == key for item in column.array], dtype=bool)
    present = ~np.asarray(column.isna(), dtype=bool)
    equal = np.asarray(column.eq(value).fillna(False), dtype=bool)
    return equal & present


def missing_marker(column: pd.Series, name: str) -> object:
    """The missing value a column stores, or ``CleaningOperationError`` if it has none."""
    dtype = column.dtype
    if isinstance(dtype, np.dtype) and dtype.kind in "biu":
        raise CleaningOperationError(
            f'Column "{name}" holds {dtype} values, which cannot be missing, so values '
            "cannot be replaced by a missing value."
        )
    if is_object(column):
        return None
    return getattr(dtype, "na_value", np.nan)
