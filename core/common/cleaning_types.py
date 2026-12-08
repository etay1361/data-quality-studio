"""Shared contracts for cleaning (PRODUCT_SPEC.md, section 7; ARCHITECTURE.md, section 7).

These types are used by ``core.cleaning`` (operations and history logic), ``state``
(which owns the history), and later ``ui`` (which displays it), so they live in
``core.common``. They hold structure and check their own invariants only; executing
operations, storing snapshots, counting memory, and changing the history happen in
later layers.

History model (approved for Phase 4)
------------------------------------
- Snapshots are the source of truth for Restore and Reset; operations are not replayed.
- The history starts with an initial step representing Original. Every successful,
  data-changing Apply adds one step holding an independent snapshot of the result.
  An operation that changes nothing adds no step.
- Each step keeps its operation metadata (type, description, columns, change summary,
  resolved settings) for the whole life of the history, also after its snapshot has
  been released to free memory; a released step stays listed but cannot be restored.
- The current Cleaned data is always the snapshot of the last step, so the last step
  is always restorable.

Snapshot ownership
------------------
A step's ``snapshot`` belongs to the history. Code that owns the history must never
hand it out directly or change it: callers receive isolated copies
(``core.cleaning.snapshots.isolated_copy``), operations receive an isolated working
copy, and a new snapshot is stored as an isolated snapshot of an operation's result
(``make_snapshot``), sharing only memory that cannot be written or that the history
already owns (ARCHITECTURE.md, section 7.2).

Preview and Apply
-----------------
A preview records exactly what it was computed from (dataset, Cleaned version, and
current step) and a fingerprint of the data it produced. Apply recomputes the
operation and commits only when the recomputed data has the same fingerprint, and the
same summary and resolved settings, so the applied data is verifiably the previewed
data, not merely data with equal counts.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final, Protocol, runtime_checkable

import pandas as pd

from core.common.exceptions import StepNotFoundError

INITIAL_STEP_TYPE: Final = "original"
MiB: Final = 1024 * 1024
DEFAULT_MAX_RETAINED_BYTES: Final = 256 * MiB
DEFAULT_MAX_STEPS: Final = 50
PREVIEW_SAMPLE_ROWS: Final = 25


# --- Operations ----------------------------------------------------------------------


@dataclass(frozen=True)
class ChangeSummary:
    """What an operation changed, as counts and column names (never cell values).

    ``cells_set_missing`` counts changed cells that became missing, so it never exceeds
    ``cells_changed``. Columns are listed by name, in order, before and after.

    ``cells_changed`` counts cells of rows present both before and after; the cells of
    removed rows are reported only through the row counts, so an operation that only
    removes rows changes no cells (``core.cleaning.support.summarize``).
    """

    rows_before: int
    rows_after: int
    columns_before: tuple[str, ...]
    columns_after: tuple[str, ...]
    cells_changed: int = 0
    cells_set_missing: int = 0

    def __post_init__(self) -> None:
        for name in ("rows_before", "rows_after", "cells_changed", "cells_set_missing"):
            _require_count(name, getattr(self, name))
        if self.cells_set_missing > self.cells_changed:
            raise ValueError("cells_set_missing cannot exceed cells_changed")
        for name in ("columns_before", "columns_after"):
            object.__setattr__(self, name, _column_names(name, getattr(self, name)))

    @property
    def rows_removed(self) -> int:
        return max(0, self.rows_before - self.rows_after)

    @property
    def columns_removed(self) -> tuple[str, ...]:
        kept = set(self.columns_after)
        return tuple(name for name in self.columns_before if name not in kept)

    @property
    def columns_added(self) -> tuple[str, ...]:
        earlier = set(self.columns_before)
        return tuple(name for name in self.columns_after if name not in earlier)

    @property
    def has_changes(self) -> bool:
        """Whether the summary reports any change. A no-op reports none.

        The summary alone never proves that data is unchanged; Apply also compares the
        data itself (see the module documentation).
        """
        return bool(
            self.rows_before != self.rows_after
            or self.columns_before != self.columns_after
            or self.cells_changed
        )


@dataclass(frozen=True, eq=False)
class OperationResult:
    """The output of one operation: new data, what changed, and resolved settings.

    ``resolved_params`` records values the operation computed from the data (for
    example the mean used to fill missing values), so the step can describe exactly
    what was done. The summary must describe ``data``: its row count and column names.
    """

    data: pd.DataFrame = field(repr=False)
    summary: ChangeSummary
    resolved_params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.data, pd.DataFrame):
            raise TypeError("data must be a pandas DataFrame")
        if not isinstance(self.summary, ChangeSummary):
            raise TypeError("summary must be a ChangeSummary")
        object.__setattr__(self, "resolved_params", _frozen_mapping(self.resolved_params))
        if self.summary.rows_after != len(self.data):
            raise ValueError("summary.rows_after must equal the number of rows in data")
        if self.summary.columns_after != tuple(str(name) for name in self.data.columns):
            raise ValueError("summary.columns_after must name the columns of data, in order")


@runtime_checkable
class CleaningOperation(Protocol):
    """A configured cleaning action. Each action type in ``core.cleaning`` implements it.

    The state layer works only with this protocol, never with specific action types,
    so a new action needs no change to the dataset manager or the history.

    Contract for implementations (enforced by ``core.cleaning.pipeline``):

    - ``apply`` receives an isolated working copy (it may change it, though returning
      a new frame is clearer) and returns an ``OperationResult`` whose summary starts
      from the input's row count and column names and describes the returned data.
    - It must be deterministic: the same input gives the same data, summary, and
      resolved settings, because Apply recomputes and verifies them against the
      preview (``PreviewMismatchError`` otherwise).
    - A result equal to the input is a no-op and must report no changes.
    - Result cells must be immutable values (``core.cleaning.snapshots``); resolved
      settings may be text-keyed mappings, tuples, and the scalar values a fingerprint
      supports, never lists or other mutable objects.
    - Invalid input data is reported by raising ``CleaningOperationError`` with a
      user-facing message; any other exception is wrapped into one, with the original
      kept as its cause.
    - Configuration is fixed when the operation is created: changing it after a
      preview makes Apply fail safely.
    """

    @property
    def operation_type(self) -> str:
        """A stable identifier such as ``"fill_missing"``."""
        ...

    @property
    def columns(self) -> tuple[str, ...]:
        """The columns the operation targets (empty for whole-row operations)."""
        ...

    def describe(self) -> str:
        """A one-line, user-facing description of the configured operation."""
        ...

    def apply(self, data: pd.DataFrame) -> OperationResult:
        """Compute the result for ``data`` without changing ``data``."""
        ...


# --- History -------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class CleaningStep:
    """One entry of the cleaning history (see "Snapshot ownership" above).

    ``index`` is the position in the history (0 is the initial step representing
    Original). ``version`` is the Cleaned version this step's data received when it was
    created; Restore later gives the restored data a new, higher version, so a step's
    own version never changes. ``snapshot`` is None once the snapshot was released,
    which keeps the metadata but makes the step non-restorable.

    Steps record no memory size: snapshots can share buffers with each other, so the
    memory a history retains is estimated from all live snapshots together
    (``core.cleaning.snapshots.retained_bytes``), never summed per step.
    """

    step_id: str
    index: int
    operation_type: str
    description: str
    version: int
    applied_at: datetime
    snapshot: pd.DataFrame | None = field(repr=False)
    columns: tuple[str, ...] = ()
    summary: ChangeSummary | None = None
    resolved_params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.step_id:
            raise ValueError("step_id must not be empty")
        _require_count("index", self.index)
        _require_positive("version", self.version)
        if not isinstance(self.applied_at, datetime) or self.applied_at.tzinfo is None:
            raise ValueError("applied_at must be a time-zone-aware datetime")
        if self.snapshot is not None and not isinstance(self.snapshot, pd.DataFrame):
            raise TypeError("snapshot must be a pandas DataFrame or None")
        object.__setattr__(self, "columns", _column_names("columns", self.columns))
        object.__setattr__(self, "resolved_params", _frozen_mapping(self.resolved_params))
        if self.is_initial:
            if self.index != 0:
                raise ValueError("the initial step must have index 0")
            if self.summary is not None:
                raise ValueError("the initial step has no change summary")
            if self.snapshot is None:
                raise ValueError("the initial step always keeps its snapshot")
        else:
            if self.index == 0:
                raise ValueError(f"index 0 is reserved for the {INITIAL_STEP_TYPE!r} step")
            if not isinstance(self.summary, ChangeSummary):
                raise ValueError("an applied step needs a ChangeSummary")

    @property
    def is_initial(self) -> bool:
        return self.operation_type == INITIAL_STEP_TYPE

    @property
    def is_restorable(self) -> bool:
        return self.snapshot is not None


@dataclass(frozen=True, eq=False)
class CleaningHistory:
    """The ordered cleaning history of the active dataset (immutable).

    Invariants: it starts with the initial step; indices are 0, 1, 2, ג€¦ in order; step
    IDs are unique; step versions strictly increase; and the last step, which holds the
    current Cleaned data, is restorable.
    """

    steps: tuple[CleaningStep, ...]

    def __post_init__(self) -> None:
        steps = tuple(self.steps)
        object.__setattr__(self, "steps", steps)
        if not steps:
            raise ValueError("a history needs at least its initial step")
        if not all(isinstance(step, CleaningStep) for step in steps):
            raise TypeError("a history contains CleaningStep objects only")
        if not steps[0].is_initial:
            raise ValueError("a history starts with the initial step")
        if any(step.is_initial for step in steps[1:]):
            raise ValueError("only the first step can be the initial step")
        if [step.index for step in steps] != list(range(len(steps))):
            raise ValueError("step indices must be 0, 1, 2, ... in order")
        if len({step.step_id for step in steps}) != len(steps):
            raise ValueError("step IDs must be unique")
        versions = [step.version for step in steps]
        if any(later <= earlier for earlier, later in zip(versions, versions[1:], strict=False)):
            raise ValueError("step versions must strictly increase")
        if not steps[-1].is_restorable:
            raise ValueError("the current (last) step must keep its snapshot")

    @property
    def initial(self) -> CleaningStep:
        return self.steps[0]

    @property
    def current(self) -> CleaningStep:
        return self.steps[-1]

    @property
    def applied_steps(self) -> tuple[CleaningStep, ...]:
        """The steps added by operations, oldest first (the initial step excluded)."""
        return self.steps[1:]

    def step(self, step_id: str) -> CleaningStep:
        """The step with this ID; ``StepNotFoundError`` when it is not in the history."""
        for step in self.steps:
            if step.step_id == step_id:
                return step
        raise StepNotFoundError(
            "This cleaning step is no longer in the history. It may have been removed by "
            "a Restore or Reset."
        )


@dataclass(frozen=True)
class HistoryEntry:
    """What callers see of a history step: its metadata, never its snapshot.

    ``version`` is the Cleaned version the step's data received when it was created;
    after a Restore the dataset's current Cleaned version is newer (see
    ``CleaningStep``). ``is_current`` marks the step holding the current Cleaned data.
    """

    step_id: str
    index: int
    operation_type: str
    description: str
    version: int
    applied_at: datetime
    columns: tuple[str, ...]
    summary: ChangeSummary | None
    resolved_params: Mapping[str, Any]
    is_current: bool
    is_restorable: bool

    @property
    def is_initial(self) -> bool:
        return self.operation_type == INITIAL_STEP_TYPE

    @classmethod
    def of(cls, step: CleaningStep, *, is_current: bool) -> "HistoryEntry":
        return cls(
            step.step_id,
            step.index,
            step.operation_type,
            step.description,
            step.version,
            step.applied_at,
            step.columns,
            step.summary,
            step.resolved_params,
            is_current,
            step.is_restorable,
        )


@dataclass(frozen=True)
class HistoryLimits:
    """Configurable bounds of the cleaning history (approved defaults: 256 MiB, 50 steps).

    ``max_retained_bytes`` bounds the *estimated* memory retained by history snapshots
    beyond Original and the current Cleaned data; it is not a bound on process memory.
    ``max_steps`` bounds the number of applied steps (the initial step not counted).
    Exceeding either makes Apply fail without discarding any history.
    """

    max_retained_bytes: int = DEFAULT_MAX_RETAINED_BYTES
    max_steps: int = DEFAULT_MAX_STEPS

    def __post_init__(self) -> None:
        _require_positive("max_retained_bytes", self.max_retained_bytes)
        _require_positive("max_steps", self.max_steps)


# --- Preview -------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class CleaningPreview:
    """The result of previewing an operation, with exactly what it was computed from.

    Identity: ``dataset_id``, ``base_version`` (the Cleaned version), and
    ``base_step_id`` (the current step) must all still match when the preview is
    applied; otherwise it is stale. ``result_fingerprint`` identifies the previewed
    result data (columns, types, row labels, and every value); Apply recomputes the
    operation and commits only when the recomputed data has the same fingerprint.
    ``sample_before`` and ``sample_after`` hold at most ``PREVIEW_SAMPLE_ROWS`` rows
    for display only.

    ``data_changed`` records whether the result differs from the data it was computed
    from, as determined by comparing the data itself (the pipeline sets it). A change
    the summary cannot express, such as a type conversion with equal values, still
    counts. When it is None, ``changes_data`` falls back to the summary.
    """

    preview_id: str
    dataset_id: str
    base_version: int
    base_step_id: str
    operation: CleaningOperation
    summary: ChangeSummary
    result_fingerprint: str
    created_at: datetime
    resolved_params: Mapping[str, Any] = field(default_factory=dict)
    sample_before: pd.DataFrame | None = field(default=None, repr=False)
    sample_after: pd.DataFrame | None = field(default=None, repr=False)
    data_changed: bool | None = None

    def __post_init__(self) -> None:
        if self.data_changed is not None and not isinstance(self.data_changed, bool):
            raise TypeError("data_changed must be True, False, or None")
        if self.data_changed is False and self._summary_reports_changes():
            raise ValueError("a preview that changes no data cannot report changes")
        for name in ("preview_id", "dataset_id", "base_step_id", "result_fingerprint"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty string")
        _require_positive("base_version", self.base_version)
        if not isinstance(self.operation, CleaningOperation):
            raise TypeError("operation must implement the CleaningOperation protocol")
        if not isinstance(self.summary, ChangeSummary):
            raise TypeError("summary must be a ChangeSummary")
        if not isinstance(self.created_at, datetime) or self.created_at.tzinfo is None:
            raise ValueError("created_at must be a time-zone-aware datetime")
        object.__setattr__(self, "resolved_params", _frozen_mapping(self.resolved_params))
        for name in ("sample_before", "sample_after"):
            sample = getattr(self, name)
            if sample is None:
                continue
            if not isinstance(sample, pd.DataFrame):
                raise TypeError(f"{name} must be a pandas DataFrame or None")
            if len(sample) > PREVIEW_SAMPLE_ROWS:
                raise ValueError(f"{name} may hold at most {PREVIEW_SAMPLE_ROWS} rows")

    def _summary_reports_changes(self) -> bool:
        return isinstance(self.summary, ChangeSummary) and self.summary.has_changes

    @property
    def changes_data(self) -> bool:
        """Whether applying the preview would change the data (False for a no-op)."""
        if self.data_changed is not None:
            return self.data_changed
        return self.summary.has_changes

    def is_based_on(self, dataset_id: str, version: int, step_id: str) -> bool:
        """Whether the preview was computed from exactly this dataset, version, and step."""
        return (self.dataset_id, self.base_version, self.base_step_id) == (
            dataset_id,
            version,
            step_id,
        )

    def matches_result(self, fingerprint: str) -> bool:
        """Whether recomputed data with this fingerprint is the previewed data."""
        return bool(fingerprint) and fingerprint == self.result_fingerprint


# --- Helpers -------------------------------------------------------------------------


@dataclass(frozen=True)
class DateReading:
    """How the values of one column read as dates (BUG-005), before converting it.

    Every non-missing value is counted exactly once: in ``formats`` (read in that
    format, or already a date: "Date values"), in ``awaiting_order`` (slash dates that
    cannot be read until a day/month order is chosen), or as ``invalid``. So
    ``convertible + awaiting_order + invalid == values``. ``ambiguous`` counts slash
    dates that read as two different dates (resolved by the chosen order, if any);
    ``day_first_only`` and ``month_first_only`` count slash dates valid in only one
    order: evidence shown to the user, never used to decide an ambiguous value.
    ``order`` is the day/month order the slash dates are read in (None when none is
    needed or none was chosen).
    ``needs_order`` means the column cannot be converted until an order is chosen.
    Examples hold at most ``DATE_EXAMPLES`` items, with 1-based row numbers.
    """

    column: str
    values: int
    missing: int
    formats: tuple[tuple[str, int], ...] = ()
    awaiting_order: int = 0
    ambiguous: int = 0
    ambiguous_examples: tuple[tuple[int, str], ...] = ()
    day_first_only: int = 0
    month_first_only: int = 0
    invalid: int = 0
    invalid_reasons: tuple[tuple[str, int], ...] = ()
    invalid_examples: tuple[tuple[int, str, str], ...] = ()
    order: str | None = None
    needs_order: bool = False
    examples: tuple[tuple[str, str, str], ...] = ()  # (format, text, date read)

    @property
    def convertible(self) -> int:
        return sum(count for _, count in self.formats)

    @property
    def ready(self) -> bool:
        """Whether every value can be converted (the all-or-nothing condition)."""
        return not self.needs_order and not self.invalid


DATE_EXAMPLES: Final = 5


@dataclass(frozen=True, eq=False)
class ColumnChange:
    """How one column differs between the data before and after an applied action."""

    column: str
    change: str  # "values", "type", "values and type", "renamed", "removed", or "added"
    cells_changed: int = 0
    type_before: str | None = None
    type_after: str | None = None
    previous_name: str | None = None  # a renamed column's name before the action


@dataclass(frozen=True, eq=False)
class AppliedChanges:
    """What an applied action actually changed, found by comparing the committed data
    with the data it replaced (``core.cleaning.applied``). Positions and names only:
    never cell values, so the rows shown are always read from the current data.

    ``changed_positions`` are positions in the new data of rows that were kept and have
    at least one changed cell, and ``changed_before_positions`` the same rows' positions
    in the earlier data; ``removed_positions`` are positions in the earlier data of rows
    that were removed. ``matched`` is False when rows could not be matched by
    label (both lists are then empty and only the counts are known).
    """

    rows_before: int
    rows_after: int
    changed_positions: Any = field(repr=False)  # a NumPy array of positions
    removed_positions: Any = field(repr=False)
    columns: tuple[ColumnChange, ...] = ()
    matched: bool = True
    changed_before_positions: Any = field(default=None, repr=False)

    @property
    def rows_changed(self) -> int:
        return len(self.changed_positions)

    @property
    def rows_removed(self) -> int:
        return (
            max(0, self.rows_before - self.rows_after)
            if not self.matched
            else len(self.removed_positions)
        )

    @property
    def cells_changed(self) -> int:
        return sum(change.cells_changed for change in self.columns)

    @property
    def changed_columns(self) -> tuple[str, ...]:
        """Columns of the new data whose values or type changed, or that were added."""
        return tuple(change.column for change in self.columns if change.change != "removed")


def _require_count(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a whole number of 0 or more")


def _require_positive(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a whole number of 1 or more")


def _column_names(name: str, columns: Iterable[object]) -> tuple[str, ...]:
    if isinstance(columns, str):
        raise TypeError(f"{name} must be a sequence of column names, not a single string")
    names = tuple(columns)
    if not all(isinstance(column, str) for column in names):
        raise TypeError(f"{name} must contain column names as text")
    return names


def _frozen_mapping(values: Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(values, MappingProxyType):
        return values
    return MappingProxyType(dict(values))


# Defined after the helpers it uses at import time.
DEFAULT_HISTORY_LIMITS: Final = HistoryLimits()
