"""The cleaning history: start, append, restore, reset, and release (pure functions).

Every function takes a ``CleaningHistory`` and returns a new one; the input is never
changed, so a refused or failed call leaves the caller's history exactly as it was.
Functions that change nothing return the input history itself, so ``result is history``
tells a no-op apart. Nothing here knows specific cleaning actions: operations are used
only through the ``CleaningOperation`` protocol.

Versions. Each appended step records the Cleaned version its data received, which must
exceed the current step's version. Allocating version numbers (including the new
version that Restore and Reset give the restored data) belongs to the dataset manager,
not to this module.

Limits (``HistoryLimits``; approved defaults 256 MiB and 50 applied steps):

- An Append that would exceed either limit raises ``CleaningLimitError`` and appends
  nothing. Nothing is ever discarded or released automatically to make room.
- Released steps stay in the history and still count toward the step limit; releasing
  frees memory, not steps. Restore and Reset reduce the number of steps by discarding
  the later ones, which the user asks for explicitly.
- Memory is the *estimated* memory retained by historical snapshots
  (``core.cleaning.snapshots``), computed from all live snapshots of the would-be
  history, not a bound on process memory.

Provenance is NOT checked here. ``append_step`` validates only that a result is
*structurally consistent* with the current data: its summary's starting row count and
column names equal the current snapshot's. Two different datasets can share a shape
and column names, so this catches only gross mix-ups (a result computed before rows or
columns were removed); it does not prove the result was computed from the current
data. Complete stale-result protection belongs to the layers that know where data came
from:

- the pipeline (``core.cleaning.pipeline``) computes results from an isolated working
  copy of ``history.current.snapshot``
  and fingerprints the previewed result data;
- the state layer (Step 6) checks the preview's dataset identity, Cleaned version, and
  base step (``CleaningPreview.is_based_on``) and, on Apply, recomputes and commits only
  when the result's fingerprint matches the preview (``CleaningPreview.matches_result``).

Callers must not treat a successful ``append_step`` as evidence of freshness.
"""

import dataclasses
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

import pandas as pd

from core.cleaning.snapshots import MemoryEstimate, estimate_retained, is_noop, make_snapshot
from core.common.cleaning_types import (
    DEFAULT_HISTORY_LIMITS,
    INITIAL_STEP_TYPE,
    CleaningHistory,
    CleaningOperation,
    CleaningStep,
    HistoryLimits,
    MiB,
    OperationResult,
)
from core.common.exceptions import (
    CleaningLimitError,
    StepNotRestorableError,
    StepReleaseError,
)

ORIGINAL_DESCRIPTION = "Original data, as imported"


@dataclass(frozen=True)
class HistoryUsage:
    """How much of the limits a history uses (for display and before/after release)."""

    retained_bytes: int
    uncertain_bytes: int
    applied_steps: int
    restorable_steps: int
    max_retained_bytes: int
    max_steps: int

    @property
    def steps_available(self) -> int:
        return max(0, self.max_steps - self.applied_steps)


# --- Start ---------------------------------------------------------------------------


def start_history(
    original: pd.DataFrame,
    *,
    version: int = 1,
    applied_at: datetime | None = None,
    step_id: str | None = None,
) -> CleaningHistory:
    """A history holding only the initial step, whose snapshot represents Original.

    ``original`` must be data its owner already protects (the managed Original); its
    buffers are shared rather than copied, so the initial step costs no extra memory.
    """
    snapshot = make_snapshot(original, shared_with=[original])
    step = CleaningStep(
        step_id or uuid.uuid4().hex,
        0,
        INITIAL_STEP_TYPE,
        ORIGINAL_DESCRIPTION,
        version,
        applied_at or datetime.now(UTC),
        snapshot,
    )
    return CleaningHistory((step,))


# --- Append --------------------------------------------------------------------------


def append_step(
    history: CleaningHistory,
    operation: CleaningOperation,
    result: OperationResult,
    *,
    version: int,
    limits: HistoryLimits = DEFAULT_HISTORY_LIMITS,
    applied_at: datetime | None = None,
    step_id: str | None = None,
) -> CleaningHistory:
    """The history with one new step holding an isolated snapshot of ``result.data``.

    ``result`` must be the operation's result for the current data. The caller is
    responsible for that (see "Provenance" in the module documentation): this function
    only rejects a result whose summary is structurally inconsistent with the current
    data (different starting row count or column names), and accepts a result computed
    from other data of the same shape. Returns ``history`` itself when the result
    equals the current data (a no-op: no step, no snapshot). Raises
    ``CleaningLimitError`` when the step or memory limit would be exceeded,
    ``SnapshotDataError`` when the data cannot be stored safely, and ``ValueError`` for
    a structurally inconsistent result or a version that does not increase. The input
    history is never changed.
    """
    current = history.current
    check_structurally_consistent(result, current.snapshot)
    if version <= current.version:
        raise ValueError(
            f"version {version} must be greater than the current version {current.version}"
        )
    if is_noop(current.snapshot, result.data):
        return history
    applied_steps = len(history.applied_steps) + 1
    if applied_steps > limits.max_steps:
        raise CleaningLimitError(
            f"The cleaning history already holds {limits.max_steps} steps, the maximum. "
            "Restore an earlier step or reset to Original to continue; releasing restore "
            "points frees memory but does not remove steps.",
            limit="steps",
            used=applied_steps,
            maximum=limits.max_steps,
        )
    owned = [step.snapshot for step in history.steps if step.is_restorable]
    step = CleaningStep(
        step_id or uuid.uuid4().hex,
        len(history.steps),
        operation.operation_type,
        operation.describe(),
        version,
        applied_at or datetime.now(UTC),
        make_snapshot(result.data, shared_with=owned),
        columns=tuple(operation.columns),
        summary=result.summary,
        resolved_params=result.resolved_params,
    )
    candidate = CleaningHistory((*history.steps, step))
    estimate = estimate_retained(candidate)
    if estimate.retained_bytes > limits.max_retained_bytes:
        raise CleaningLimitError(
            f"Applying this step would keep about {_mib(estimate.retained_bytes)} of earlier "
            f"cleaning states, more than the {_mib(limits.max_retained_bytes)} limit. "
            "Restore an earlier step, reset to Original, or release older restore points "
            "to make room. (The size is an estimate.)",
            limit="retained_bytes",
            used=estimate.retained_bytes,
            maximum=limits.max_retained_bytes,
        )
    return candidate


def check_structurally_consistent(result: OperationResult, current: pd.DataFrame) -> None:
    """Reject a result whose summary starts from a different shape than ``current``.

    Structural only: compares the summary's starting row count and column names (as
    text) with ``current``. Values, types, row labels, and row order are not compared,
    so passing this check says nothing about where the result came from.
    """
    columns = tuple(str(name) for name in current.columns)
    if (result.summary.rows_before, result.summary.columns_before) != (len(current), columns):
        raise ValueError(
            "the result's summary is structurally inconsistent with the current data "
            "(different starting row count or column names)"
        )


# --- Restore and Reset ---------------------------------------------------------------


def restore(history: CleaningHistory, step_id: str) -> CleaningHistory:
    """The history up to and including the step ``step_id``; later steps are discarded.

    Returns ``history`` itself when the step is already current. Raises
    ``StepNotFoundError`` for an unknown ID and ``StepNotRestorableError`` when the
    step's snapshot was released. The selected step keeps its snapshot and metadata.
    """
    step = history.step(step_id)
    if step is history.current:
        return history
    if not step.is_restorable:
        raise StepNotRestorableError(
            f'The restore point of step {step.index} ("{step.description}") was released '
            "to free memory, so it can no longer be restored."
        )
    return CleaningHistory(history.steps[: step.index + 1])


def reset(history: CleaningHistory) -> CleaningHistory:
    """The history with only the initial step (Original); a no-op when already so."""
    if not history.applied_steps:
        return history
    return CleaningHistory((history.initial,))


# --- Release -------------------------------------------------------------------------


def release(history: CleaningHistory, step_ids: Iterable[str]) -> CleaningHistory:
    """The history with the given steps' snapshots released (all or nothing).

    Released steps keep their ID, position, version, and metadata but can no longer be
    restored. The Original and current snapshots can never be released
    (``StepReleaseError``); unknown IDs raise ``StepNotFoundError``. Releasing an
    already released step changes nothing. Returns ``history`` itself when nothing
    changes. Snapshots are only ever released by an explicit call.
    """
    selected = []
    for step_id in dict.fromkeys(step_ids):  # validate every ID before changing anything
        step = history.step(step_id)
        if step.is_initial:
            raise StepReleaseError("The Original data is always kept and cannot be released.")
        if step is history.current:
            raise StepReleaseError(
                "The current Cleaned data is always kept and cannot be released."
            )
        if step.is_restorable:
            selected.append(step.step_id)
    if not selected:
        return history
    released = set(selected)
    return CleaningHistory(
        tuple(
            dataclasses.replace(step, snapshot=None) if step.step_id in released else step
            for step in history.steps
        )
    )


# --- Usage ---------------------------------------------------------------------------


def usage(history: CleaningHistory, limits: HistoryLimits = DEFAULT_HISTORY_LIMITS) -> HistoryUsage:
    """The history's estimated retained memory and step count against the limits."""
    estimate: MemoryEstimate = estimate_retained(history)
    return HistoryUsage(
        retained_bytes=estimate.retained_bytes,
        uncertain_bytes=estimate.uncertain_bytes,
        applied_steps=len(history.applied_steps),
        restorable_steps=sum(step.is_restorable for step in history.applied_steps),
        max_retained_bytes=limits.max_retained_bytes,
        max_steps=limits.max_steps,
    )


def _mib(size: int) -> str:
    return f"{size / MiB:,.1f} MiB"
