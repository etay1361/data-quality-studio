"""Column management: renaming and deleting columns (PRODUCT_SPEC.md, section 7).

``RenameColumns`` gives columns new names; ``DeleteColumns`` removes columns. Neither
changes a value: the remaining columns keep their data (shared, not copied), their
order, and their types, and the rows keep their order and labels.

Names. Columns are selected by name, compared as text (``core.cleaning.support``); an
unknown name, or a name shared by several columns (duplicate labels), is refused, so
an action never guesses its column. New names are text, compared exactly (case and
spaces count): they cannot be empty or have surrounding spaces, cannot repeat, and
cannot equal the name of a column that remains after renaming, so renaming never
creates duplicate labels. Renaming columns into each other's names (a swap) is allowed.
Columns that are not renamed keep their labels, including non-text labels.

Deleting every column is refused: a dataset keeps at least one column.

Dependent work. Custom quality rules refer to columns by name; after a rename or
deletion such rules are Invalid ("column not found") and are never redirected to
another column. Restoring an earlier step brings the names back and the rules with
them.

Summary: no cell changes (``cells_changed`` is 0); the column names before and after
show the renamed, added, and removed columns. Resolved settings record the renames or
the deleted columns.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

import pandas as pd

from core.cleaning.support import column_names, quoted_names, resolve_columns
from core.common.cleaning_types import ChangeSummary, OperationResult
from core.common.exceptions import CleaningConfigError, CleaningOperationError


@dataclass(frozen=True)
class RenameColumns:
    """Rename columns: ``renames`` maps current names to new names."""

    renames: tuple[tuple[str, str], ...]

    operation_type: ClassVar[str] = "rename_columns"

    def __post_init__(self) -> None:
        pairs = tuple(self.renames.items() if isinstance(self.renames, Mapping) else self.renames)
        if not pairs:
            raise CleaningConfigError("Choose at least one column to rename.")
        if not all(isinstance(pair, tuple) and len(pair) == 2 for pair in pairs):
            raise CleaningConfigError("Give each rename as a current name and a new name.")
        column_names(old for old, _ in pairs)  # names given, each column once
        for old, new in pairs:
            _check_new_name(new)
            if new == old:
                raise CleaningConfigError(f'Column "{old}" already has the name "{new}".')
        new_names = [new for _, new in pairs]
        if len(set(new_names)) != len(new_names):
            raise CleaningConfigError("Two columns cannot get the same new name.")
        object.__setattr__(self, "renames", pairs)

    @property
    def columns(self) -> tuple[str, ...]:
        return tuple(old for old, _ in self.renames)

    def describe(self) -> str:
        changes = ", ".join(f'"{old}" to "{new}"' for old, new in self.renames)
        return f"Rename {changes}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        positions = resolve_columns(data, self.columns)
        renamed = dict(zip(positions, (new for _, new in self.renames), strict=True))
        remaining = {
            str(label) for position, label in enumerate(data.columns) if position not in renamed
        }
        for position, new in renamed.items():
            if new in remaining:
                raise CleaningOperationError(
                    f'Column "{data.columns[position]}" cannot be renamed to "{new}": another '
                    "column already has that name."
                )
        labels = [renamed.get(position, label) for position, label in enumerate(data.columns)]
        result = data.copy(deep=False)
        result.columns = _labels(labels, data.columns)
        summary = ChangeSummary(
            len(data),
            len(data),
            tuple(str(label) for label in data.columns),
            tuple(str(label) for label in result.columns),
        )
        params = {"renamed": dict(self.renames)}
        return OperationResult(result, summary, params)


@dataclass(frozen=True)
class DeleteColumns:
    """Delete ``columns``; the other columns keep their order and data."""

    columns: tuple[str, ...]

    operation_type: ClassVar[str] = "delete_columns"

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", column_names(self.columns))

    def describe(self) -> str:
        return f"Delete {quoted_names(self.columns)}"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        positions = set(resolve_columns(data, self.columns))
        kept = [position for position in range(data.shape[1]) if position not in positions]
        if not kept:
            raise CleaningOperationError(
                "Every column would be deleted; a dataset keeps at least one column."
            )
        result = data.iloc[:, kept]
        summary = ChangeSummary(
            len(data),
            len(result),
            tuple(str(label) for label in data.columns),
            tuple(str(label) for label in result.columns),
        )
        params = {"deleted": self.columns, "remaining_columns": len(kept)}
        return OperationResult(result, summary, params)


def _check_new_name(name: object) -> None:
    if not isinstance(name, str) or not name.strip():
        raise CleaningConfigError("A new column name must be non-empty text.")
    if name != name.strip():
        raise CleaningConfigError(
            f'The new name "{name}" has spaces at its start or end; remove them first.'
        )


def _labels(labels: list, original: pd.Index) -> pd.Index:
    """The new column labels, keeping the original Index type and name where possible."""
    try:
        index = pd.Index(labels, dtype=original.dtype, name=original.name)
    except (TypeError, ValueError):
        index = None
    if index is None or list(index) != labels:
        index = pd.Index(labels, dtype=object, name=original.name)  # mixed label types
    return index
