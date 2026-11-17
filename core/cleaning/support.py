"""Shared helpers for cleaning operations: columns, exact value codes, and summaries.

Column selection. Operations name columns as text. ``resolve_columns`` finds each name
among the data's labels (compared as text, like ``ChangeSummary``) and refuses a name
that matches no column or more than one (duplicate labels), so an operation never acts
on a guessed column.

Exact value codes. ``value_codes`` gives every row of a column an integer code such
that two rows get the same code exactly when their values are equal *within the
column's type*. Typed columns use pandas' factorization (all missing values of a
column are one value). Object columns key every cell by its exact type and value, so
``1``, ``1.0``, ``True``, and ``"1"`` stay different, and missing markers are grouped
by kind (``None``, ``NaN``, ``pd.NA``, and ``NaT`` differ); nothing is converted to text.
Codes number distinct values in order of first appearance.

Summaries. ``summarize`` builds the ``ChangeSummary`` of an operation that keeps the
columns and keeps, removes, or reorders rows. ``cells_changed`` counts cells, in the
given columns, of rows present both before and after whose value changed (a missing
value filled, or a value replaced); cells of removed rows are *not* counted, because
``rows_before - rows_after`` already reports them, so the two numbers never describe
the same change twice. ``cells_set_missing`` counts the changed cells that became
missing.
"""

from collections.abc import Iterable, Sequence

import numpy as np
import pandas as pd

from core.common.cleaning_types import ChangeSummary
from core.common.exceptions import CleaningConfigError, CleaningOperationError


def column_names(columns: Iterable[str]) -> tuple[str, ...]:
    if isinstance(columns, str):
        columns = (columns,)
    names = tuple(columns)
    if not names:
        raise CleaningConfigError("Select at least one column.")
    if not all(isinstance(name, str) and name for name in names):
        raise CleaningConfigError("Columns must be given by their names.")
    if len(set(names)) != len(names):
        raise CleaningConfigError("Each column can be selected only once.")
    return names


def quoted_names(columns: tuple[str, ...]) -> str:
    return ", ".join(f'"{name}"' for name in columns)


def resolve_columns(data: pd.DataFrame, names: Sequence[str]) -> tuple[int, ...]:
    """The position of each named column, in the given order."""
    labels = [str(label) for label in data.columns]
    positions = []
    for name in names:
        found = [position for position, label in enumerate(labels) if label == name]
        if not found:
            raise CleaningOperationError(f'Column "{name}" is not in the data.')
        if len(found) > 1:
            raise CleaningOperationError(
                f'More than one column is named "{name}", so the column to change is '
                "ambiguous. Rename the duplicates first."
            )
        positions.append(found[0])
    return tuple(positions)


def is_object(column: pd.Series) -> bool:
    return isinstance(column.dtype, np.dtype) and column.dtype == np.dtype(object)


def exact_key(value: object) -> tuple:
    """A hashable key equal for two values exactly when they are equal and of one type."""
    if _is_missing(value):
        return ("missing", type(value))
    return (type(value), value)


def value_codes(column: pd.Series) -> np.ndarray:
    """Integer codes of the column's values (see the module documentation)."""
    if is_object(column):
        seen: dict[tuple, int] = {}
        codes = np.empty(len(column), dtype=np.int64)
        for position, value in enumerate(column.array):
            try:
                codes[position] = seen.setdefault(exact_key(value), len(seen))
            except TypeError as exc:  # an unhashable value (never stored by cleaning)
                raise CleaningOperationError(
                    f'Column "{column.name}" holds a value of type {type(value).__name__} '
                    "that cannot be compared."
                ) from exc
        return codes
    codes, _ = pd.factorize(column, use_na_sentinel=False)
    return np.asarray(codes, dtype=np.int64)


def summarize(
    before: pd.DataFrame,
    after: pd.DataFrame,
    *,
    columns: Iterable[int] = (),
    kept_rows: np.ndarray | None = None,
) -> ChangeSummary:
    """The summary of a change that keeps the columns (see the module documentation).

    ``kept_rows`` gives, for each row of ``after``, its position in ``before`` (None:
    the same rows in the same order). Only the ``columns`` positions are compared; the
    caller guarantees that the other columns' kept cells are unchanged.
    """
    if not before.columns.equals(after.columns):
        raise ValueError("summarize needs the same columns before and after")
    rows = np.arange(len(before)) if kept_rows is None else np.asarray(kept_rows)
    if len(rows) != len(after):
        raise ValueError("kept_rows must give one position in before per row of after")
    changed = set_missing = 0
    for position in columns:
        old = before.iloc[rows, position].reset_index(drop=True)
        new = after.iloc[:, position].reset_index(drop=True)
        difference = changed_cells(old, new)
        changed += int(difference.sum())
        set_missing += int((difference & np.asarray(new.isna(), dtype=bool)).sum())
    return ChangeSummary(
        len(before),
        len(after),
        tuple(str(name) for name in before.columns),
        tuple(str(name) for name in after.columns),
        cells_changed=changed,
        cells_set_missing=set_missing,
    )


def changed_cells(old: pd.Series, new: pd.Series) -> np.ndarray:
    """Per row, whether the value changed (missing to value, value to missing, or value)."""
    old_missing = np.asarray(old.isna(), dtype=bool)
    new_missing = np.asarray(new.isna(), dtype=bool)
    both = ~old_missing & ~new_missing
    changed = old_missing != new_missing
    if both.any():
        if is_object(old) or is_object(new):
            left, right = old.array, new.array
            for position in np.flatnonzero(both):
                changed[position] = exact_key(left[position]) != exact_key(right[position])
        else:
            differs = old[both].reset_index(drop=True) != new[both].reset_index(drop=True)
            changed[both] = np.asarray(differs, dtype=bool)
    return changed


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # array-like values are never missing markers
        return False
