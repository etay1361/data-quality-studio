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
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from core.cleaning.support import (
    column_names,
    is_object,
    quoted_names,
    resolve_columns,
    summarize,
    value_codes,
)
from core.cleaning.values import (
    check_same_type,
    check_scalar_value,
    compatible_value,
    is_text_dtype,
    show_value,
    written_exactly,
)
from core.common.cleaning_types import OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError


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
        object.__setattr__(self, "columns", column_names(self.columns))
        try:
            object.__setattr__(self, "method", FillMethod(self.method))
        except ValueError:
            choices = ", ".join(method.value for method in FillMethod)
            raise CleaningConfigError(
                f'"{self.method}" is not a fill method. Choose one of: {choices}.'
            ) from None
        if self.method is FillMethod.VALUE:
            check_scalar_value(self.value)
        elif self.value is not None:
            raise CleaningConfigError(
                f"A fill value is used only with the fixed-value method, not {self.method}."
            )

    def describe(self) -> str:
        how = {
            FillMethod.VALUE: f"with {show_value(self.value)}",
            FillMethod.MEAN: "with the mean",
            FillMethod.MEDIAN: "with the median",
            FillMethod.MODE: "with the most frequent value",
            FillMethod.FORWARD: "with the previous value (forward fill)",
            FillMethod.BACKWARD: "with the next value (backward fill)",
        }[self.method]
        return f"Fill missing values in {quoted_names(self.columns)} {how}"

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
            check_same_type(column, new, name)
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
        if not written_exactly(new[missing], value):
            raise CleaningOperationError(
                f'Column "{name}" cannot hold {show_value(value)} without changing it.'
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
        object.__setattr__(self, "columns", column_names(self.columns))

    def describe(self) -> str:
        return f"Remove rows with missing values in {quoted_names(self.columns)}"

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


def _is_numeric(column: pd.Series) -> bool:
    dtype = column.dtype
    return (
        pd.api.types.is_numeric_dtype(dtype)
        and not pd.api.types.is_bool_dtype(dtype)
        and not pd.api.types.is_complex_dtype(dtype)
        and not is_object(column)
    )


def _kind_name(column: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(column.dtype):
        return "True/False"
    if is_text_dtype(column.dtype) or is_object(column):
        return "text or mixed"
    return str(column.dtype)
