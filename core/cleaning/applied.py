"""What an applied cleaning action actually changed (UX-002).

The preview describes what an action *would* do, from samples computed before it was
applied. After Apply, the Cleaning page shows the committed result instead: this module
compares the data the action replaced with the committed data and returns positions
and column names only (``AppliedChanges``), never values. The page then reads the
affected rows from the current Cleaned data, page by page, so what it shows is always
the committed state and never a copy kept from the preview.

Rows are matched by their labels (cleaning keeps row labels; removed rows simply lose
theirs). When labels are not unique, or the new data has labels the old data did not,
rows cannot be matched and only the counts are reported.

Columns are matched by name. A rename is known only from the action that made it (its
``renamed`` mapping, old name to new name), never guessed from the data: each renamed
column is reported once, as renamed from its earlier name, and its values are compared
with that earlier column's (a swap such as ``a`` ↔ ``b`` is two renames).
"""

from collections.abc import Mapping

import numpy as np
import pandas as pd

from core.common.cleaning_types import AppliedChanges, ColumnChange
from core.ingestion.schema_detection import detect_column_kind

_EMPTY = np.empty(0, dtype=np.int64)


def applied_changes(
    before: pd.DataFrame, after: pd.DataFrame, renamed: Mapping[str, str] | None = None
) -> AppliedChanges:
    """Compare ``before`` (the data an action replaced) with ``after`` (the committed
    data); ``renamed`` maps earlier column names to new ones when the action renamed
    columns. Neither frame is changed."""
    columns = _column_changes(before, after, dict(renamed or {}))
    if not (before.index.is_unique and after.index.is_unique):
        return AppliedChanges(
            len(before),
            len(after),
            _EMPTY,
            _EMPTY,
            tuple(change for change in columns if change.change != "unchanged"),
            matched=False,
            changed_before_positions=_EMPTY,
        )
    found = after.index.get_indexer(before.index)
    kept = found >= 0
    if int(kept.sum()) != len(after):  # the new data has rows the old data did not
        return AppliedChanges(
            len(before),
            len(after),
            _EMPTY,
            _EMPTY,
            tuple(change for change in columns if change.change != "unchanged"),
            matched=False,
            changed_before_positions=_EMPTY,
        )
    before_rows, after_rows = np.flatnonzero(kept), found[kept]
    changed = np.zeros(len(after), dtype=bool)
    counted = []
    for change in columns:
        if change.change in ("removed", "added"):
            counted.append(change)
            continue
        source = change.previous_name or change.column
        differs = ~_equal(before[source].iloc[before_rows], after[change.column].iloc[after_rows])
        changed[after_rows[differs]] = True
        cells = int(differs.sum())
        counted.append(_with_cells(change, cells))
    reported = tuple(change for change in counted if change.change != "unchanged")
    origin = np.empty(len(after), dtype=np.int64)
    origin[after_rows] = before_rows
    positions = np.flatnonzero(changed)
    return AppliedChanges(
        len(before),
        len(after),
        positions,
        np.flatnonzero(~kept),
        reported,
        changed_before_positions=origin[positions],
    )


def _column_changes(
    before: pd.DataFrame, after: pd.DataFrame, renamed: dict[str, str]
) -> list[ColumnChange]:
    """Every column of either frame, in order (``after``'s, then removed ones), with its
    type change; cells are counted later. Duplicate column names are compared as a
    whole and reported by name only."""
    names_before = [str(name) for name in before.columns]
    names_after = [str(name) for name in after.columns]
    if len(set(names_before)) != len(names_before) or len(set(names_after)) != len(names_after):
        return []
    sources = {  # new name -> earlier name, for renames both frames confirm
        new: old
        for old, new in renamed.items()
        if old in names_before and new in names_after and old != new
    }
    changes = []
    for name in names_after:
        if name in sources:
            old, new = before[sources[name]], after[name]
            types = (_kind(old), _kind(new)) if old.dtype != new.dtype else (None, None)
            changes.append(ColumnChange(name, "renamed", 0, *types, previous_name=sources[name]))
            continue
        if name not in names_before:
            changes.append(ColumnChange(name, "added", type_after=_kind(after[name])))
            continue
        old, new = before[name], after[name]
        if old.dtype != new.dtype:
            changes.append(ColumnChange(name, "type", 0, _kind(old), _kind(new)))
        else:
            changes.append(ColumnChange(name, "unchanged"))
    moved = set(sources.values())
    for name in names_before:
        if name not in names_after and name not in moved:
            changes.append(ColumnChange(name, "removed", type_before=_kind(before[name])))
    return changes


def _with_cells(change: ColumnChange, cells: int) -> ColumnChange:
    if change.change == "renamed":
        return ColumnChange(
            change.column, "renamed", cells, change.type_before, change.type_after,
            previous_name=change.previous_name,
        )  # fmt: skip
    if change.change == "type":
        kind = "values and type" if cells else "type"
        return ColumnChange(change.column, kind, cells, change.type_before, change.type_after)
    return ColumnChange(change.column, "values" if cells else "unchanged", cells)


def _kind(series: pd.Series) -> str:
    kind = detect_column_kind(series).value
    return f"{kind} ({series.dtype})"


def _equal(left: pd.Series, right: pd.Series) -> np.ndarray:
    """Cell-by-cell equality, missing equal to missing; values of different types (for
    example the text "2025-01-01" and that date) are different."""
    left, right = left.reset_index(drop=True), right.reset_index(drop=True)
    both_missing = np.asarray(left.isna() & right.isna(), dtype=bool)
    try:
        if left.dtype != right.dtype:
            left, right = left.astype(object), right.astype(object)
        equal = np.asarray(left.eq(right).fillna(False), dtype=bool)
    except (TypeError, ValueError):
        return np.zeros(len(left), dtype=bool)
    if left.dtype == object:  # 1 == 1.0 == True under ==: compare the types too
        equal = equal & (left.map(type).to_numpy() == right.map(type).to_numpy())
    return equal | both_missing
