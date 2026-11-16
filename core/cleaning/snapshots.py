"""Snapshot isolation, retained-memory estimates, and no-op detection for cleaning.

Snapshots (ARCHITECTURE.md, sections 6 and 7)
---------------------------------------------
``make_snapshot`` stores an operation's result so that nothing done later can change
it, neither later cleaning operations nor code holding the operation's result or a
copy returned to a caller:

- Arrow-backed columns (pandas text) are immutable in memory and are shared as is.
- NumPy-backed columns are shared only when their buffer is already owned by the
  history (``shared_with``: earlier snapshots or Original). Any other NumPy buffer may
  still be referenced, and written to, by whoever produced the data, so it is copied
  once into a buffer only the snapshot owns. pandas Copy-on-Write then turns any write
  through a pandas object into a copy, so shared buffers stay unchanged; views exposed
  by pandas are read-only.
- Object columns hold Python objects, which no pandas copy protects. They may only
  contain immutable values (text, numbers, dates and times, missing values, and tuples
  or frozensets of those); anything else (lists, dicts, sets, arrays, other objects) is
  rejected with ``SnapshotDataError`` instead of being stored. Nesting is bounded
  (``MAX_NESTING_DEPTH`` levels, ``MAX_NESTED_OBJECTS`` nested objects per snapshot), so
  checking and memory accounting never recurse deeply or traverse without limit; data
  beyond the bounds is rejected the same way. Their pointer arrays are copied like
  other NumPy buffers.
- Other storage (masked integers, categoricals, time-zone-aware dates, …) is always
  copied.
- Row and column labels are copied, so their names cannot be changed through another
  object, and ``attrs`` are deep-copied.

``detached`` is a Copy-on-Write copy with its own labels, for code inside the cleaning
core. ``isolated_copy`` is what code outside it receives: it also shares no writable
memory, so not even direct writes through public pandas array APIs can reach a
snapshot (see its documentation for the trust boundary).

Retained memory (an estimate, not a process-memory limit)
---------------------------------------------------------
``retained_bytes`` estimates the memory that history snapshots keep alive beyond
Original and the current Cleaned data. It counts allocations, not columns:

- NumPy: the root buffer behind a column (views of one allocation, including columns
  stored together in one 2-D block, count once), keyed by its address and size.
- Arrow: every buffer of every chunk, keyed by address and size (slices count the
  whole buffer they keep alive).
- Object columns: the pointer array as above, plus every distinct Python object
  reachable from the cells, once each, by identity, at ``sys.getsizeof``: the cell
  values and everything nested in tuples, frozensets, and fractions (whose own
  ``getsizeof`` excludes their contents). Repeated references, and objects shared
  between snapshots, count once.
- Row labels: like columns; a ``RangeIndex`` stores no values. Column labels are
  counted conservatively.
- Anything that cannot be identified reliably is counted at its full
  ``memory_usage(deep=True)`` size every time it appears, so the estimate errs high.

The estimate is recomputed from the live snapshots whenever it is needed; it is not a
sum of per-step values, because a step's buffers can be shared with other steps and
the "current" data changes with every Apply, Restore, and Reset. It does not include
Python object overhead, allocator slack, or memory held by other session state, so it
is not a measurement of process memory (RSS).
"""

import copy
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Final

import numpy as np
import pandas as pd

from core.common.cleaning_types import CleaningHistory
from core.common.exceptions import SnapshotDataError

# Value types that cannot be changed in place, so sharing them between snapshots is safe.
IMMUTABLE_SCALARS: Final = (
    str,
    bytes,
    bool,
    int,
    float,
    complex,
    Decimal,
    Fraction,
    datetime,
    date,
    time,
    timedelta,
    pd.Timestamp,
    pd.Timedelta,
    pd.Period,
    np.generic,
    type(None),
    type(pd.NA),
    type(pd.NaT),
)
_NUMPY_KINDS: Final = frozenset("biufcmM")  # bool, int, uint, float, complex, timedelta, datetime
# Bounds for values nested in tuples and frozensets (cells themselves are not counted).
MAX_NESTING_DEPTH: Final = 100
MAX_NESTED_OBJECTS: Final = 1_000_000


# --- Snapshots -----------------------------------------------------------------------


def make_snapshot(data: pd.DataFrame, *, shared_with: Iterable[pd.DataFrame] = ()) -> pd.DataFrame:
    """An isolated snapshot of ``data`` with the same values, dtypes, and labels.

    ``shared_with`` lists frames whose buffers the history already owns (earlier
    snapshots, Original); their NumPy buffers are shared instead of copied. Raises
    ``SnapshotDataError`` when an object column holds a mutable value.
    """
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame")
    check_snapshot_safe(data)
    owned = set()
    for frame in shared_with:
        owned |= set(_frame_allocations(frame, _Counter()))
    snapshot = data.copy(deep=False)
    for position in range(data.shape[1]):
        column = data.iloc[:, position]
        if not _can_share(column, owned):
            # A whole Series keeps its dtype; inserting a bare array would let pandas
            # infer another one (object text would become the str dtype).
            snapshot.isetitem(position, column.copy(deep=True))
    snapshot.columns = data.columns.copy(deep=True)
    snapshot.index = data.index.copy(deep=True)
    snapshot.attrs = copy.deepcopy(data.attrs)
    return snapshot


def detached(snapshot: pd.DataFrame) -> pd.DataFrame:
    """A copy of a snapshot that callers may change freely without affecting it."""
    result = snapshot.copy(deep=False)
    result.columns = snapshot.columns.copy(deep=True)
    result.index = snapshot.index.copy(deep=True)
    result.attrs = copy.deepcopy(snapshot.attrs)
    return result


def isolated_copy(data: pd.DataFrame) -> pd.DataFrame:
    """A copy sharing no writable memory with ``data``: what code outside the core gets.

    ``detached`` relies on Copy-on-Write, which protects pandas-level writes only. Some
    public pandas APIs write into a column's memory directly (``Series.array[i] = x``)
    or can make a read-only view writable (``to_numpy().setflags(write=True)``), and
    they would reach shared buffers. Here every column backed by mutable memory
    (NumPy, object pointer arrays, masked, categorical, time-zone-aware) is copied;
    only Arrow-backed columns, whose memory cannot be written, are shared. Object cells
    are shared too, which is safe because stored values are immutable. Labels and
    ``attrs`` are copied as in ``detached``.

    Cost: one copy of the non-Arrow columns (imported text is Arrow-backed and free).
    """
    copy = detached(data)
    for position in range(data.shape[1]):
        column = data.iloc[:, position]
        if not _is_arrow(column):
            copy.isetitem(position, column.copy(deep=True))
    return copy


def check_snapshot_safe(data: pd.DataFrame) -> None:
    """Raise ``SnapshotDataError`` if a value could be changed in place after storing,
    or nests beyond the bounds (see the module documentation)."""
    budget = _NestingBudget()
    for position in range(data.shape[1]):
        values = _object_values(data.iloc[:, position])
        if values is not None:
            _reachable_objects(values, str(data.columns[position]), budget)


def is_immutable_value(value: object) -> bool:
    """Whether a cell value can never be changed in place, including nested values."""
    try:
        _reachable_objects([value], "value", _NestingBudget())
    except SnapshotDataError:
        return False
    return True


class _NestingBudget:
    """How many nested objects a check or estimate may still visit (per frame)."""

    def __init__(self) -> None:
        self.remaining = MAX_NESTED_OBJECTS


def _nested(value: object) -> tuple:
    """The objects an immutable value holds whose memory ``getsizeof`` leaves out."""
    if isinstance(value, tuple | frozenset):
        return tuple(value)
    if isinstance(value, Fraction):
        return (value.numerator, value.denominator)
    return ()


def _reachable_objects(
    cells: Iterable[object], column: str, budget: _NestingBudget
) -> dict[int, int]:
    """Every distinct object reachable from ``cells``, as {id: getsizeof}, iteratively.

    Raises ``SnapshotDataError`` for a value that can be changed in place, nesting deeper
    than ``MAX_NESTING_DEPTH``, or more than ``MAX_NESTED_OBJECTS`` nested objects. Each
    object is visited once (repeated references and cycles are harmless).
    """
    found: dict[int, int] = {}
    for cell in cells:
        stack = [(cell, 0)]
        while stack:
            value, depth = stack.pop()
            if id(value) in found:
                continue
            if not isinstance(value, (*IMMUTABLE_SCALARS, tuple, frozenset)):
                raise SnapshotDataError(
                    f'Column "{column}" holds a value of type {type(value).__name__}, '
                    "which can be changed in place. Cleaning results may only contain "
                    "text, numbers, dates, and missing values."
                )
            found[id(value)] = sys.getsizeof(value)
            children = _nested(value)
            if not children:
                continue
            if depth >= MAX_NESTING_DEPTH:
                raise SnapshotDataError(
                    f'Column "{column}" holds values nested more than {MAX_NESTING_DEPTH} '
                    "levels deep, which cannot be stored in the cleaning history."
                )
            budget.remaining -= len(children)
            if budget.remaining < 0:
                raise SnapshotDataError(
                    f'Column "{column}" holds more than {MAX_NESTED_OBJECTS:,} nested values, '
                    "which cannot be stored in the cleaning history."
                )
            stack.extend((child, depth + 1) for child in children)
    return found


def _object_values(column: pd.Series) -> Iterator[object] | None:
    """The Python objects a column stores, or None when it stores none."""
    dtype = column.dtype
    if pd.api.types.is_object_dtype(dtype):
        return iter(column.array)
    if isinstance(dtype, pd.CategoricalDtype) and pd.api.types.is_object_dtype(
        dtype.categories.dtype
    ):
        return iter(dtype.categories)
    return None


def _can_share(column: pd.Series, owned: set) -> bool:
    if _is_arrow(column):
        return True  # Arrow buffers are immutable
    allocation = _numpy_allocation(column)
    return allocation is not None and allocation[0] in owned


# --- Retained memory -----------------------------------------------------------------


@dataclass(frozen=True)
class MemoryEstimate:
    """Estimated retained memory, and the part counted conservatively (see module docs)."""

    retained_bytes: int
    uncertain_bytes: int


def retained_bytes(history: CleaningHistory) -> int:
    """Estimated bytes kept alive by history snapshots beyond Original and current data."""
    return estimate_retained(history).retained_bytes


def estimate_retained(history: CleaningHistory) -> MemoryEstimate:
    """Like ``retained_bytes``, also reporting how much was counted conservatively."""
    counter = _Counter()
    baseline = set(_frame_allocations(history.initial.snapshot, counter))
    baseline |= set(_frame_allocations(history.current.snapshot, counter))
    retained: dict[tuple, int] = {}
    for step in history.steps[1:-1]:
        if step.snapshot is None:  # released: nothing retained
            continue
        for key, size in _frame_allocations(step.snapshot, counter).items():
            if key not in baseline:
                retained[key] = size
    uncertain = sum(size for key, size in retained.items() if key[0] == "unknown")
    return MemoryEstimate(sum(retained.values()), uncertain)


def frame_allocations(frame: pd.DataFrame) -> dict[tuple, int]:
    """The allocations a frame keeps alive, keyed so that shared ones match (for tests)."""
    return _frame_allocations(frame, _Counter())


class _Counter:
    """Unique keys for allocations that cannot be identified (never deduplicated)."""

    def __init__(self) -> None:
        self.next = 0

    def key(self) -> tuple:
        self.next += 1
        return ("unknown", self.next)


def _frame_allocations(frame: pd.DataFrame, counter: _Counter) -> dict[tuple, int]:
    allocations: dict[tuple, int] = {}
    budget = _NestingBudget()
    for position in range(frame.shape[1]):
        allocations.update(_values_allocations(frame.iloc[:, position], counter, budget))
    if not isinstance(frame.index, pd.RangeIndex):
        allocations.update(_values_allocations(frame.index, counter, budget))
    allocations[counter.key()] = int(frame.columns.memory_usage(deep=True))
    return allocations


def _values_allocations(
    values: pd.Series | pd.Index, counter: _Counter, budget: _NestingBudget
) -> dict[tuple, int]:
    if _is_arrow(values):
        found = _arrow_allocations(values)
        if found is not None:
            return found
    numpy_allocation = _numpy_allocation(values)
    if numpy_allocation is not None:
        found = {numpy_allocation[0]: numpy_allocation[1]}
        if pd.api.types.is_object_dtype(values.dtype):
            try:
                objects = _reachable_objects(values.array, str(values.name), budget)
            except SnapshotDataError:
                # Never reached for snapshots (checked when stored). For other frames,
                # fall back to an uncertain count: the pandas deep size, which includes
                # each cell's own size but not its nested contents.
                return {counter.key(): int(values.memory_usage(deep=True))}
            found.update({("object", ident): size for ident, size in objects.items()})
        return found
    return {counter.key(): int(values.memory_usage(deep=True))}


def _is_arrow(values: pd.Series | pd.Index) -> bool:
    """Whether the values are stored as Arrow data (immutable), not merely convertible.

    Masked and other arrays can also produce Arrow data on request, but as a new copy
    each time; only pandas' Arrow-backed dtypes store it.
    """
    dtype = values.dtype
    return isinstance(dtype, pd.ArrowDtype) or (
        isinstance(dtype, pd.StringDtype) and dtype.storage == "pyarrow"
    )


def _arrow_allocations(values: pd.Series | pd.Index) -> dict[tuple, int] | None:
    """The Arrow buffers behind ``values``, or None when they cannot be identified.

    Two reads must return the same buffers, which shows they are the stored data and
    not a temporary conversion.
    """
    try:
        first, second = _arrow_buffers(values), _arrow_buffers(values)
    except Exception:  # not reliably identifiable: fall back to a conservative count
        return None
    if [key for key, _ in first] != [key for key, _ in second]:
        return None
    return dict(first)


def _arrow_buffers(values: pd.Series | pd.Index) -> list[tuple[tuple, int]]:
    stored = values.array.__arrow_array__()  # pandas' stored Arrow data, without copying
    chunks = stored.chunks if hasattr(stored, "chunks") else [stored]
    return [
        (("arrow", buffer.address, buffer.size), buffer.size)
        for chunk in chunks
        for buffer in chunk.buffers()
        if buffer is not None
    ]


def _numpy_allocation(values: pd.Series | pd.Index) -> tuple[tuple, int] | None:
    """The root NumPy allocation behind ``values``, or None if it cannot be identified.

    Only plain NumPy dtypes and object columns qualify, and only when two reads return
    views of the same memory (so the buffer really belongs to the pandas object).
    """
    dtype = values.dtype
    if not isinstance(dtype, np.dtype) or (
        dtype.kind not in _NUMPY_KINDS and dtype != np.dtype(object)
    ):
        return None
    first = values.to_numpy(copy=False)
    second = values.to_numpy(copy=False)
    if not isinstance(first, np.ndarray) or (first.size and not np.shares_memory(first, second)):
        return None
    root = first
    while isinstance(root.base, np.ndarray):
        root = root.base
    if root.base is not None and not isinstance(root.base, np.ndarray):
        return None  # memory owned by a non-NumPy object: size unknown
    address = root.__array_interface__["data"][0]
    return ("numpy", address, root.nbytes), root.nbytes


# --- No-op detection -----------------------------------------------------------------


def is_noop(before: pd.DataFrame, after: pd.DataFrame) -> bool:
    """Whether ``after`` is exactly ``before``: no Apply step is created then.

    Equivalent means: identical row and column labels (values, order, dtypes, and
    names), the same dtype for each column position, and equal values in every cell,
    where missing equals missing of the same kind. In object columns each cell must
    also keep its exact type, so ``1``, ``1.0``, ``True``, and ``"1"`` all differ.
    """
    if not isinstance(before, pd.DataFrame) or not isinstance(after, pd.DataFrame):
        raise TypeError("both arguments must be pandas DataFrames")
    if before.shape != after.shape:
        return False
    if not before.columns.identical(after.columns) or not before.index.identical(after.index):
        return False
    if list(before.dtypes) != list(after.dtypes):
        return False
    for position in range(before.shape[1]):
        left, right = before.iloc[:, position], after.iloc[:, position]
        if pd.api.types.is_object_dtype(left.dtype):
            if not _same_objects(left.array, right.array):
                return False
        elif not left.reset_index(drop=True).equals(right.reset_index(drop=True)):
            return False
    return True


def _same_objects(left: Iterable[object], right: Iterable[object]) -> bool:
    return all(_same_cell(a, b) for a, b in zip(left, right, strict=True))


def _same_cell(a: object, b: object) -> bool:
    if type(a) is not type(b):
        return False
    if a is b:
        return True
    a_missing, b_missing = _is_missing(a), _is_missing(b)
    if a_missing or b_missing:
        return a_missing and b_missing
    try:
        return bool(a == b)
    except (TypeError, ValueError):
        return False


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False
