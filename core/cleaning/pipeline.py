"""Running cleaning operations safely, building previews, and verifying them (pure).

Nothing here changes session state, the history, or the data it is given; the state
layer (a later step) owns all of that. Operations are used only through the
``CleaningOperation`` protocol.

Isolation
---------
``run_operation`` never hands stored data to an operation. The operation receives a
*working copy* (``isolated_copy``): labels and ``attrs`` are copied, every column backed by
mutable memory (NumPy, object pointer arrays, masked, categorical, and time-zone-aware
arrays) is deep-copied, and only Arrow-backed columns, whose memory cannot be written,
are shared. pandas Copy-on-Write and read-only NumPy views already stop ordinary pandas
writes, but a NumPy view can be made writable again (``setflags(write=True)``), so the
copy is what guarantees that no operation can change Original, the Cleaned data, or a
history snapshot. Object cells themselves are shared, which is safe because stored
data holds only immutable values (``core.cleaning.snapshots``).

The *result* is not handed to an operation again. Its unchanged columns share memory
with the stored data (below), which, like every snapshot, is protected against pandas
writes by Copy-on-Write and read-only views, not against code that deliberately makes
a NumPy view writable; callers must treat results as read-only.

After the operation, every NumPy result column that is still exactly an untouched
working-copy column (same memory, same layout, same bytes as the stored column) is
pointed back at the stored column's memory, so unchanged columns keep sharing memory
with the history instead of being stored again.

Fingerprints
------------
``fingerprint`` is a SHA-256 digest of a canonical, length-prefixed encoding of the
complete frame, versioned by ``FINGERPRINT_VERSION``. It covers the shape; the column
and row labels (values, order, duplicates, dtypes, names, and every level of a
MultiIndex); and, for each column position, the dtype and every value. It never uses
Python's ``hash`` or pandas hashing, so it is stable across calls and processes.

- Values are encoded with their exact type: in object columns ``1``, ``1.0``,
  ``True``, ``"1"``, ``numpy.int64(1)`` and ``Decimal("1")`` all differ, and so do the
  missing markers ``None``, ``NaN``, ``pd.NA``, ``pd.NaT`` and NumPy ``NaT``.
- Floats are encoded by their bits, with every NaN made the same (NaN payloads carry
  no meaning), so ``0.0`` and ``-0.0`` differ.
- Dates and times keep their unit, time zone (its type and name), offset, and ``fold``,
  so the same instant in different time zones, naive versus aware values, and
  different units all differ.
- A ``RangeIndex`` is encoded as its integer labels, so it matches an equal
  integer index. ``attrs``, flags, and a ``DatetimeIndex``'s ``freq`` are not data
  and are not included.

Supported dtypes: NumPy bool, integer, float, complex, datetime and timedelta; object;
pandas text (``str`` and ``string``), masked integers, floats and booleans, categorical,
time-zone-aware datetimes, periods, and Arrow-backed dtypes whose values convert to
supported scalars. Supported object values: ``str``, ``bytes``, ``bool``, ``int``,
``float``, ``complex``, ``Decimal``, ``Fraction``, ``datetime``, ``date``, ``time``,
``timedelta``, pandas ``Timestamp``, ``Timedelta`` and ``Period``, NumPy scalars, the
missing markers above, and tuples and frozensets of these (to the snapshot nesting
bounds). Anything else (interval and sparse dtypes, subclasses of the types above,
lists, dicts, other objects) raises ``FingerprintError`` rather than being guessed.

Provenance
----------
A matching fingerprint shows that recomputed data *is* the previewed data; Apply also
requires an equal summary and type-for-type equal resolved settings
(``settings_digest``), so the history records exactly what the preview showed. That the
preview was computed from the dataset, Cleaned version, and step that are current at
Apply is checked by the state layer (``CleaningPreview.is_based_on``), not here; the
structural check in ``run_operation`` does not establish it.
"""

import hashlib
import struct
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from typing import Final

import numpy as np
import pandas as pd

from core.cleaning.history import check_structurally_consistent
from core.cleaning.snapshots import (
    MAX_NESTING_DEPTH,
    check_snapshot_safe,
    is_noop,
    isolated_copy,
)
from core.common.cleaning_types import (
    PREVIEW_SAMPLE_ROWS,
    CleaningOperation,
    CleaningPreview,
    OperationResult,
)
from core.common.exceptions import (
    CleaningError,
    CleaningOperationError,
    FingerprintError,
    PreviewMismatchError,
)

FINGERPRINT_VERSION: Final = "dqs-fingerprint-v1"
_PLAIN_NUMPY_KINDS: Final = frozenset("biufcmM")


@dataclass(frozen=True, eq=False)
class OperationRun:
    """A validated operation result and whether it changes the data it was run on."""

    result: OperationResult
    changes_data: bool


# --- Running operations --------------------------------------------------------------


def run_operation(operation: CleaningOperation, data: pd.DataFrame) -> OperationRun:
    """Run ``operation`` on an isolated working copy of ``data`` and validate the result.

    ``data`` is never changed and never reaches the operation (see "Isolation"). An
    exception raised by the operation becomes ``CleaningOperationError`` (chained, with
    the original type and message); ``CleaningError`` subclasses raised on purpose pass
    through unchanged, and ``MemoryError`` is never hidden. Also raises
    ``CleaningOperationError`` when the operation returns something other than an
    ``OperationResult``, a result whose summary does not start from ``data``'s shape, or
    a summary reporting changes its data does not contain, or resolved settings that
    are not supported (see ``_frozen_settings``); and ``SnapshotDataError`` when the
    result holds values that could be changed in place. The returned result's settings
    are a read-only deep copy, so the operation cannot change them afterwards.
    """
    if not isinstance(operation, CleaningOperation):
        raise TypeError("operation must implement the CleaningOperation protocol")
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame")
    name = _describe(operation)
    work = _working_copy(data)
    try:
        result = operation.apply(work)
    except (CleaningError, MemoryError):
        raise
    except Exception as exc:
        raise CleaningOperationError(
            f'"{name}" could not be applied: {type(exc).__name__}: {exc}'
        ) from exc
    if not isinstance(result, OperationResult):
        raise CleaningOperationError(
            f'"{name}" returned {type(result).__name__}, not an OperationResult.'
        )
    try:
        check_structurally_consistent(result, data)
    except ValueError as exc:
        raise CleaningOperationError(f'"{name}" returned an invalid result: {exc}.') from exc
    check_snapshot_safe(result.data)
    output = _share_unchanged_columns(result.data, work, data)
    changes = not is_noop(data, output)
    if not changes and result.summary.has_changes:
        raise CleaningOperationError(
            f'"{name}" reported changes, but its result is identical to the current data.'
        )
    try:
        settings = _frozen_settings(result.resolved_params)
    except FingerprintError as exc:
        raise CleaningOperationError(
            f'"{name}" returned settings that cannot be recorded: {exc}'
        ) from exc
    return OperationRun(OperationResult(output, result.summary, settings), changes)


def _describe(operation: CleaningOperation) -> str:
    try:
        return str(operation.describe())
    except Exception:  # the description is only used in messages
        return str(getattr(operation, "operation_type", type(operation).__name__))


def _working_copy(data: pd.DataFrame) -> pd.DataFrame:
    """A copy the operation may change freely: only Arrow-backed columns are shared."""
    return isolated_copy(data)


def _share_unchanged_columns(
    result: pd.DataFrame, work: pd.DataFrame, data: pd.DataFrame
) -> pd.DataFrame:
    """``result`` with untouched working-copy columns pointed back at ``data``'s memory."""
    layouts = {}
    for position in range(work.shape[1]):
        array = _plain_numpy(work.iloc[:, position])
        if array is not None:
            layouts[_layout(array)] = position
    output = None
    for position in range(result.shape[1]):
        array = _plain_numpy(result.iloc[:, position])
        source = None if array is None else layouts.get(_layout(array))
        if source is None:
            continue
        stored = data.iloc[:, source]
        if stored.dtype != array.dtype or not _same_bytes(array, stored.to_numpy(copy=False)):
            continue  # the working copy was changed: keep the result's own values
        if output is None:
            output = result.copy(deep=False)
        output.isetitem(position, stored.set_axis(result.index))  # shares memory (Copy-on-Write)
    return result if output is None else output


def _plain_numpy(column: pd.Series) -> np.ndarray | None:
    dtype = column.dtype
    if isinstance(dtype, np.dtype) and dtype.kind in _PLAIN_NUMPY_KINDS:
        return column.to_numpy(copy=False)
    return None


def _layout(array: np.ndarray) -> tuple:
    return (array.__array_interface__["data"][0], array.shape, array.strides, array.dtype.str)


def _same_bytes(left: np.ndarray, right: np.ndarray) -> bool:
    if left.shape != right.shape or left.dtype != right.dtype:
        return False
    left, right = np.ascontiguousarray(left), np.ascontiguousarray(right)
    return bool(np.array_equal(left.view(np.uint8), right.view(np.uint8)))


def _is_arrow(dtype: object) -> bool:
    return isinstance(dtype, pd.ArrowDtype) or (
        isinstance(dtype, pd.StringDtype) and dtype.storage == "pyarrow"
    )


# --- Previews ------------------------------------------------------------------------


def build_preview(
    operation: CleaningOperation,
    data: pd.DataFrame,
    *,
    dataset_id: str,
    base_version: int,
    base_step_id: str,
    created_at: datetime | None = None,
    preview_id: str | None = None,
) -> CleaningPreview:
    """Preview ``operation`` on ``data``, the current Cleaned data of the given base.

    Records the base (dataset, Cleaned version, step), the operation, its summary and
    resolved settings, whether it changes the data, the fingerprint of the complete
    result, and at most ``PREVIEW_SAMPLE_ROWS`` rows before and after (see
    ``preview_samples``). The result itself is not kept. Raises like ``run_operation``
    and ``fingerprint``.
    """
    run = run_operation(operation, data)
    result = run.result
    sample_before, sample_after = preview_samples(
        data, result.data, columns=operation.columns, changes_data=run.changes_data
    )
    return CleaningPreview(
        preview_id or uuid.uuid4().hex,
        dataset_id,
        base_version,
        base_step_id,
        operation,
        result.summary,
        fingerprint(result.data),
        created_at or datetime.now(UTC),
        resolved_params=result.resolved_params,
        sample_before=sample_before,
        sample_after=sample_after,
        data_changed=run.changes_data,
    )


def preview_samples(
    before: pd.DataFrame,
    after: pd.DataFrame,
    *,
    columns: Iterable[str] = (),
    changes_data: bool = True,
    limit: int = PREVIEW_SAMPLE_ROWS,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """At most ``limit`` rows of ``before`` and the matching rows of ``after``.

    Samples are independent copies with all columns and the original row labels, so
    rows and columns keep their context (removed, added, renamed, and retyped columns
    simply show in one sample and not the other).

    When row labels are unique and ``after`` only keeps, removes, or reorders rows of
    ``before``, rows are matched by label and the rows shown are the first affected
    ones in ``before`` order: removed rows (in ``before`` only) and rows whose values
    changed in ``columns`` (all shared column names when empty). When no row is
    affected (for example a rename or type change), or labels cannot be matched (new
    or duplicate labels), the first rows of each are shown.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    positions = _affected_positions(before, after, tuple(columns)) if changes_data else None
    if positions is None:
        return _rows(before, np.arange(min(limit, len(before)))), _rows(
            after, np.arange(min(limit, len(after)))
        )
    if not len(positions):
        positions = np.arange(len(before))
    positions = positions[:limit]
    matched = after.index.get_indexer(before.index[positions])
    return _rows(before, positions), _rows(after, np.sort(matched[matched >= 0]))


def _rows(frame: pd.DataFrame, positions: np.ndarray) -> pd.DataFrame:
    return frame.iloc[positions].copy(deep=True)


def _affected_positions(
    before: pd.DataFrame, after: pd.DataFrame, columns: tuple[str, ...]
) -> np.ndarray | None:
    """Positions in ``before`` of removed or changed rows; None when rows cannot be matched."""
    if not (before.index.is_unique and after.index.is_unique):
        return None
    after_positions = after.index.get_indexer(before.index)
    if len(after) != int((after_positions >= 0).sum()):
        return None  # ``after`` has rows that are not in ``before``
    kept = after_positions >= 0
    affected = ~kept
    if before.columns.is_unique and after.columns.is_unique:
        shared = [name for name in after.columns if name in before.columns]
        targeted = [name for name in shared if str(name) in columns]
        before_rows, after_rows = np.flatnonzero(kept), after_positions[kept]
        for name in targeted or shared:
            changed = ~_equal_cells(before[name].iloc[before_rows], after[name].iloc[after_rows])
            affected[before_rows[changed]] = True
    return np.flatnonzero(affected)


def _equal_cells(left: pd.Series, right: pd.Series) -> np.ndarray:
    """Cell-by-cell equality (missing equals missing), for choosing sample rows only."""
    left, right = left.reset_index(drop=True), right.reset_index(drop=True)
    both_missing = np.asarray(left.isna() & right.isna(), dtype=bool)
    try:
        if left.dtype != right.dtype:
            left, right = left.astype(object), right.astype(object)
        equal = np.asarray(left.eq(right).fillna(False), dtype=bool)
    except (TypeError, ValueError):
        return np.zeros(len(left), dtype=bool)  # not comparable: show as changed
    return equal | both_missing


# --- Verification --------------------------------------------------------------------


def recompute_for_apply(preview: CleaningPreview, data: pd.DataFrame) -> OperationRun:
    """Rerun the previewed operation on ``data`` and verify it yields the previewed data.

    ``data`` must be the current Cleaned data; checking that it is the preview's base
    (dataset, version, step) is the caller's job (``CleaningPreview.is_based_on``).
    Raises ``PreviewMismatchError`` when the recomputed data's fingerprint, summary, or
    resolved settings (compared by ``settings_digest``) differ from the preview's, and
    otherwise raises like ``run_operation``.
    """
    run = run_operation(preview.operation, data)
    verify_result(preview, run.result)
    return run


def verify_result(preview: CleaningPreview, result: OperationResult) -> None:
    """Raise ``PreviewMismatchError`` unless ``result`` is exactly the previewed result."""
    if not preview.matches_result(fingerprint(result.data)):
        raise PreviewMismatchError(
            "Applying this action now gives different data than its preview showed, so "
            "nothing was applied. Preview it again to see the current result."
        )
    if result.summary != preview.summary:
        raise PreviewMismatchError(
            "Applying this action now reports different changes than its preview showed, "
            "so nothing was applied. Preview it again to see the current result."
        )
    if settings_digest(result.resolved_params) != settings_digest(preview.resolved_params):
        raise PreviewMismatchError(
            "Applying this action now uses different settings than its preview showed, "
            "so nothing was applied. Preview it again to see the current result."
        )


# --- Resolved settings ---------------------------------------------------------------


def settings_digest(settings: Mapping[str, object]) -> str:
    """``"sha256:<hex>"`` of resolved settings, comparing them exactly and by type.

    Unlike ``==``, it tells ``1``, ``1.0``, ``True`` and ``Decimal("1")`` apart, treats
    a NaN as equal to a NaN (but not to ``None`` or ``pd.NA``), distinguishes tuples
    from mappings, and ignores the order of mapping keys. Values follow the
    fingerprint's encoding. Raises ``FingerprintError`` for unsupported settings (see
    ``_frozen_settings``).
    """
    digest = hashlib.sha256()
    _put(digest, b"V", FINGERPRINT_VERSION.encode())
    digest.update(_setting_bytes(_frozen_settings(settings), "the resolved settings", 0))
    return f"sha256:{digest.hexdigest()}"


def _frozen_settings(settings: Mapping[str, object]) -> Mapping[str, object]:
    """A read-only deep copy of resolved settings, or ``FingerprintError``.

    Supported: mappings with text keys (copied into read-only mappings, nested to the
    snapshot depth limit), tuples, and the scalar values a fingerprint supports
    (including frozensets of them). Lists, sets, byte arrays, arrays, frames, and
    other objects are rejected: they could be changed after the preview, and lists
    must be given as tuples.
    """
    return _frozen_setting(settings, "the resolved settings", 0)


def _frozen_setting(value: object, where: str, depth: int) -> object:
    if isinstance(value, Mapping) or type(value) is tuple:
        if depth >= MAX_NESTING_DEPTH:
            raise FingerprintError(
                f"{where.capitalize()} is nested more than {MAX_NESTING_DEPTH} levels deep."
            )
        if type(value) is tuple:
            return tuple(
                _frozen_setting(item, f"{where}, item {index + 1}", depth + 1)
                for index, item in enumerate(value)
            )
        if type(value) not in (dict, MappingProxyType):
            raise FingerprintError(
                f"{where.capitalize()} is a {type(value).__name__}; use a dict instead."
            )
        frozen = {}
        for key, item in value.items():
            if type(key) is not str:
                raise FingerprintError(f"{where.capitalize()} has a key that is not text: {key!r}.")
            frozen[key] = _frozen_setting(item, f'setting "{key}"', depth + 1)
        return MappingProxyType(frozen)
    if isinstance(value, list | set | bytearray | np.ndarray | pd.Series | pd.DataFrame):
        raise FingerprintError(
            f"{where.capitalize()} is a {type(value).__name__}, which can be changed in place; "
            "use a tuple or a frozenset instead."
        )
    _scalar(value, where, depth)  # validates the type (raises for unsupported values)
    return value


def _setting_bytes(value: object, where: str, depth: int) -> bytes:
    if isinstance(value, MappingProxyType):
        items = sorted(value.items())
        return _part(
            b"<",
            b"".join(
                _scalar(key, where) + _setting_bytes(item, where, depth + 1) for key, item in items
            ),
        )
    if type(value) is tuple:
        return _part(b"(", b"".join(_setting_bytes(item, where, depth + 1) for item in value))
    return _scalar(value, where, depth)


# --- Fingerprint ---------------------------------------------------------------------


def fingerprint(data: pd.DataFrame) -> str:
    """``"sha256:<hex>"`` of the complete frame (see "Fingerprints" in the module docs).

    Raises ``FingerprintError`` for dtypes or values that are not supported.
    """
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame")
    digest = hashlib.sha256()
    _put(digest, b"V", FINGERPRINT_VERSION.encode())
    _put(digest, b"S", struct.pack("<qq", *data.shape))
    _put_labels(digest, b"C", data.columns, "the column labels")
    _put_labels(digest, b"R", data.index, "the row labels")
    for position in range(data.shape[1]):
        where = f'column {position + 1} ("{data.columns[position]}")'
        _put_values(digest, data.iloc[:, position], where)
    return f"sha256:{digest.hexdigest()}"


def _put(digest, tag: bytes, payload: bytes | np.ndarray) -> None:
    """Add one length-prefixed part, so that concatenated parts can never be confused."""
    size = payload.nbytes if isinstance(payload, np.ndarray) else len(payload)
    digest.update(tag + size.to_bytes(8, "little"))
    digest.update(payload)


def _put_labels(digest, tag: bytes, labels: pd.Index, where: str) -> None:
    names = b"".join(_scalar(name, where) for name in labels.names)
    _put(digest, tag, struct.pack("<q", labels.nlevels) + names)
    if isinstance(labels, pd.MultiIndex):
        for level in range(labels.nlevels):
            _put_values(digest, labels.get_level_values(level), where)
    elif isinstance(labels, pd.RangeIndex):
        _put_values(digest, pd.Index(np.asarray(labels, dtype=np.int64)), where)
    else:
        _put_values(digest, labels, where)


def _put_values(digest, values: pd.Series | pd.Index, where: str) -> None:
    dtype = values.dtype
    if isinstance(dtype, np.dtype) and dtype.kind in _PLAIN_NUMPY_KINDS:
        _put(digest, b"D", f"numpy:{dtype}".encode())
        _put(digest, b"A", _canonical(values.to_numpy(copy=False)))
    elif isinstance(dtype, np.dtype) and dtype == np.dtype(object):
        _put(digest, b"D", b"numpy:object")
        _put_objects(digest, values.to_numpy(copy=False), where)
    elif isinstance(dtype, pd.StringDtype):
        _put(digest, b"D", f"string:{dtype.storage}:{dtype.na_value!r}".encode())
        _put_texts(digest, values.array)
    elif isinstance(values.array, pd.arrays.IntegerArray | pd.arrays.FloatingArray):
        _put_masked(digest, values.array, 0)
    elif isinstance(values.array, pd.arrays.BooleanArray):
        _put_masked(digest, values.array, False)
    elif isinstance(dtype, pd.DatetimeTZDtype):
        _put(digest, b"D", f"datetimetz:{dtype.unit}:{_zone(dtype.tz)}".encode())
        _put(digest, b"A", _canonical(np.asarray(values.array.asi8)))
    elif isinstance(dtype, pd.PeriodDtype):
        _put(digest, b"D", f"period:{dtype.freq.freqstr}".encode())
        _put(digest, b"A", _canonical(np.asarray(values.array.asi8)))
    elif isinstance(dtype, pd.CategoricalDtype):
        _put(digest, b"D", f"category:ordered={dtype.ordered}".encode())
        _put_values(digest, dtype.categories, where)
        _put(digest, b"A", _canonical(np.asarray(values.array.codes, dtype=np.int64)))
    elif isinstance(dtype, pd.ArrowDtype):
        _put(digest, b"D", f"arrow:{dtype}".encode())
        _put_objects(digest, values.array.to_numpy(dtype=object), where)
    else:
        raise FingerprintError(
            f"{where.capitalize()} has the data type {dtype}, which cleaning cannot verify."
        )


def _put_masked(digest, array, fill: object) -> None:
    _put(digest, b"D", f"masked:{array.dtype}".encode())
    mask = np.asarray(array.isna(), dtype=np.bool_)
    _put(digest, b"M", _canonical(mask))
    _put(digest, b"A", _canonical(array.to_numpy(dtype=array.dtype.numpy_dtype, na_value=fill)))


def _canonical(array: np.ndarray) -> np.ndarray:
    """Contiguous little-endian values, with every NaN made the same (NaT is a fixed integer)."""
    array = np.asarray(array)
    if array.dtype.kind in "mM":
        array = array.view(np.int64)
    if array.dtype.kind in "fc":
        parts = array.view(array.real.dtype) if array.dtype.kind == "c" else array
        nan = np.isnan(parts)
        if nan.any():
            parts = np.where(nan, np.array(np.nan, dtype=parts.dtype), parts)
            array = parts.view(array.dtype) if array.dtype.kind == "c" else parts
    if array.dtype.byteorder == ">":
        array = array.astype(array.dtype.newbyteorder("<"))
    return np.ascontiguousarray(array)


def _put_texts(digest, array) -> None:
    mask = np.asarray(array.isna(), dtype=np.bool_)
    texts = array.to_numpy(dtype=object, na_value="")
    _put(digest, b"M", _canonical(mask))
    _put_strings(digest, texts)


def _put_strings(digest, texts: np.ndarray) -> None:
    """Many ``str`` values at once: their lengths, then their joined UTF-8 text."""
    lengths = np.fromiter(map(len, texts), dtype=np.int64, count=len(texts))
    _put(digest, b"L", _canonical(lengths))
    _put(digest, b"T", "".join(texts).encode("utf-8", "surrogatepass"))


def _put_objects(digest, values: np.ndarray, where: str) -> None:
    if set(map(type, values)) <= {str}:  # common case: only text, encoded at once
        _put(digest, b"O", b"str")
        _put_strings(digest, values)
        return
    _put(digest, b"O", b"mixed")
    for value in values:
        digest.update(_scalar(value, where))


def _scalar(value: object, where: str, depth: int = 0) -> bytes:
    """The exact-type, length-prefixed encoding of one value."""
    kind = type(value)
    if value is None:
        return _part(b"N")
    if kind is bool:
        return _part(b"?", b"\x01" if value else b"\x00")
    if kind is int:
        return _part(b"i", str(value).encode())
    if kind is float:
        return _part(b"f", struct.pack("<d", float("nan") if value != value else value))
    if kind is complex:
        parts = (float("nan") if part != part else part for part in (value.real, value.imag))
        return _part(b"j", struct.pack("<dd", *parts))
    if kind is str:
        return _part(b"s", value.encode("utf-8", "surrogatepass"))
    if kind is bytes:
        return _part(b"y", value)
    if kind is Decimal:
        return _part(b"d", str(value).encode())
    if kind is Fraction:
        return _part(b"q", f"{value.numerator}/{value.denominator}".encode())
    if value is pd.NA:
        return _part(b"A")
    if value is pd.NaT:
        return _part(b"T")
    if kind is pd.Timestamp:
        text = f"{value.value}|{value.unit}|{_zone(value.tzinfo)}|{value.fold}"
        return _part(b"P", text.encode())
    if kind is pd.Timedelta:
        return _part(b"Q", f"{value.value}|{value.unit}".encode())
    if kind is pd.Period:
        return _part(b"p", f"{value.ordinal}|{value.freqstr}".encode())
    if kind is datetime:
        text = f"{value.replace(tzinfo=None).isoformat()}|{_zone(value.tzinfo)}|{value.fold}"
        if value.tzinfo is not None:
            text += f"|{value.utcoffset()}"
        return _part(b"t", text.encode())
    if kind is date:
        return _part(b"e", value.isoformat().encode())
    if kind is time:
        text = f"{value.replace(tzinfo=None).isoformat()}|{_zone(value.tzinfo)}|{value.fold}"
        return _part(b"m", text.encode())
    if kind is timedelta:
        return _part(b"u", f"{value.days},{value.seconds},{value.microseconds}".encode())
    if isinstance(value, np.generic) and not isinstance(value, np.object_ | np.void):
        return _part(
            b"g", value.dtype.str.encode() + b"|" + _canonical(np.asarray(value)).tobytes()
        )
    if kind is tuple or kind is frozenset:
        if depth >= MAX_NESTING_DEPTH:
            raise FingerprintError(
                f"{where.capitalize()} holds values nested more than "
                f"{MAX_NESTING_DEPTH} levels deep."
            )
        items = [_scalar(item, where, depth + 1) for item in value]
        if kind is frozenset:
            items.sort()  # sets have no order: sort the encodings
        return _part(b"(" if kind is tuple else b"{", b"".join(items))
    raise FingerprintError(
        f"{where.capitalize()} holds a value of type {kind.__name__}, which cleaning cannot verify."
    )


def _part(tag: bytes, payload: bytes = b"") -> bytes:
    return tag + len(payload).to_bytes(8, "little") + payload


def _zone(zone: tzinfo | None) -> str:
    """A time zone's type and name; ``naive`` for none."""
    if zone is None:
        return "naive"
    name = getattr(zone, "key", None) or getattr(zone, "zone", None) or str(zone)
    return f"{type(zone).__module__}.{type(zone).__qualname__}:{name}"
