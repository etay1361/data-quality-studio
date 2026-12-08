"""Cleaning state: previews, Apply, Restore, Reset, and restore points (ARCHITECTURE.md, 7).

This module orchestrates the pure cleaning core (``core.cleaning.pipeline`` and
``core.cleaning.history``) against the active dataset; it duplicates none of their
logic. The history itself lives in the ``ManagedDataset`` and changes only through
``dataset_manager.commit_cleaning``, one atomic assignment.

Previews. ``create_preview`` computes an operation on the current Cleaned data and
stores the preview under a dataset-scoped key (one at a time; a new preview replaces
the old one). A preview records its base: the dataset, the Cleaned version, and the
current step. It can be applied only while all three are unchanged.

Apply (``apply_preview``), in order, with nothing changed until the final commit:

1. The preview's dataset, Cleaned version, and base step must still be current
   (``StalePreviewError`` otherwise).
2. The operation is recomputed on an isolated copy of the current Cleaned data, and the
   result must match the preview's fingerprint, summary, and resolved settings
   (``PreviewMismatchError`` otherwise).
3. A result that changes nothing commits nothing: no step, no new version.
4. Otherwise a step is appended under the history limits (``CleaningLimitError``,
   nothing discarded) with the next Cleaned version, and the history, Cleaned data, and
   version are installed together.

Any exception leaves the dataset, history, and version exactly as they were.

Versions. Every change of the Cleaned data gets the next version of the dataset
(``versions.cleaned + 1``): Apply, Restore to an earlier step, and a Reset that changes
the data. Nothing else changes it: no-ops, releasing restore points, previews. Versions
are never reused, so results labeled with an older version (Profiling, Quality runs,
custom rule results) are Outdated from then on; Original's results stay current, and
custom rule definitions are kept. Nothing needs to be cleared for that, because all of
those results record ``(dataset_id, source, version)``.

Replacing the dataset clears the preview (dataset-scoped) and the history (part of the
replaced dataset). A preview or step ID kept from before cannot act on the new dataset:
the dataset identity no longer matches, and step IDs are never reused.

Isolation. Callers never receive stored frames: history entries carry metadata only,
``get_step_data`` returns an isolated copy (``core.cleaning.snapshots.isolated_copy``),
and ``create_preview`` and ``get_preview`` return a copy of the stored preview with its
own samples, so changing a returned sample never changes the stored preview. The rest
of a preview is immutable (frozen records, read-only settings) except the operation
object, which the caller supplied; changing its configuration afterwards makes Apply
fail safely (``PreviewMismatchError``), because Apply recomputes and verifies it.
"""

import dataclasses
from collections.abc import Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any, Final

import pandas as pd

from core.cleaning import history as history_ops
from core.cleaning.applied import applied_changes
from core.cleaning.history import HistoryUsage
from core.cleaning.pipeline import build_preview, recompute_for_apply
from core.cleaning.snapshots import is_noop, isolated_copy
from core.common.cleaning_types import (
    DEFAULT_HISTORY_LIMITS,
    AppliedChanges,
    CleaningOperation,
    CleaningPreview,
    HistoryEntry,
    HistoryLimits,
)
from core.common.exceptions import (
    CleaningError,
    NoActiveDatasetError,
    StalePreviewError,
    StepNotRestorableError,
)
from state import dataset_manager, session_manager

PREVIEW_KEY: Final = session_manager.dataset_scoped_key("cleaning.preview")
# A session setting, not dataset work: it survives a dataset replacement.
LIMITS_KEY: Final = "dqs.cleaning.limits"

Store = MutableMapping[str, Any]


@dataclass(frozen=True)
class CleaningOutcome:
    """What an Apply, Restore, or Reset did.

    ``data_changed`` is False for a no-op (nothing committed, version unchanged);
    ``history_changed`` is also True for a Reset that only removed steps. ``version``
    is the Cleaned version afterwards and ``step_id`` the current step.
    """

    data_changed: bool
    history_changed: bool
    version: int
    step_id: str


# --- Reading -------------------------------------------------------------------------


def get_limits(store: Mapping[str, Any]) -> HistoryLimits:
    return store.get(LIMITS_KEY, DEFAULT_HISTORY_LIMITS)


def set_limits(store: Store, limits: HistoryLimits) -> None:
    """Change the history limits. Existing history is never discarded to meet them;
    they apply to the next Apply."""
    if not isinstance(limits, HistoryLimits):
        raise TypeError("limits must be HistoryLimits")
    store[LIMITS_KEY] = limits


def get_history(store: Mapping[str, Any]) -> tuple[HistoryEntry, ...]:
    """The active dataset's cleaning steps, oldest first, without their data."""
    history = _consistent(store).history
    return tuple(
        HistoryEntry.of(step, is_current=step is history.current) for step in history.steps
    )


def get_usage(store: Mapping[str, Any]) -> HistoryUsage:
    """Estimated retained memory and step count against the current limits."""
    return history_ops.usage(_consistent(store).history, get_limits(store))


def get_step_data(store: Mapping[str, Any], step_id: str) -> pd.DataFrame:
    """An isolated copy of a step's data. ``StepNotRestorableError`` once released."""
    step = _consistent(store).history.step(step_id)
    if step.snapshot is None:
        raise StepNotRestorableError(
            f'The data of step {step.index} ("{step.description}") was released to free memory.'
        )
    return isolated_copy(step.snapshot)


def get_applied_changes(store: Mapping[str, Any], step_id: str) -> AppliedChanges:
    """What step ``step_id`` changed compared with the step before it: positions and
    column names only, computed from both steps' data without copying it.

    Raises ``StepNotRestorableError`` when either step's data was released, and
    ``CleaningError`` for the initial step (it changed nothing).
    """
    steps = _consistent(store).history.steps
    step = next((s for s in steps if s.step_id == step_id), None)
    if step is None or step.index == 0:
        raise CleaningError("Only an applied step has changes to show.")
    earlier = steps[step.index - 1]
    if step.snapshot is None or earlier.snapshot is None:
        raise StepNotRestorableError(
            "The data before this step was released to free memory, so its changes "
            "cannot be listed row by row."
        )
    renamed = (
        step.resolved_params.get("renamed") if step.operation_type == "rename_columns" else None
    )
    return applied_changes(earlier.snapshot, step.snapshot, renamed)


def get_step_rows(store: Mapping[str, Any], step_id: str, positions) -> pd.DataFrame:
    """An isolated copy of a step's rows at ``positions`` (every column, row labels kept).

    Only those rows are copied. Raises ``StepNotRestorableError`` once released."""
    step = _consistent(store).history.step(step_id)
    if step.snapshot is None:
        raise StepNotRestorableError(
            f'The data of step {step.index} ("{step.description}") was released to free memory.'
        )
    return isolated_copy(step.snapshot.iloc[list(positions)])


# --- Previews ------------------------------------------------------------------------


def create_preview(store: Store, operation: CleaningOperation) -> CleaningPreview:
    """Preview ``operation`` on the current Cleaned data and keep it as the preview.

    Nothing else changes. Raises like ``core.cleaning.pipeline.build_preview``; the
    previous preview is kept then.
    """
    dataset = _consistent(store)
    preview = build_preview(
        operation,
        dataset.history.current.snapshot,  # isolated by the pipeline
        dataset_id=dataset.metadata.dataset_id,
        base_version=dataset.versions.cleaned,
        base_step_id=dataset.history.current.step_id,
    )
    store[PREVIEW_KEY] = preview
    return _presented(preview)


def get_preview(store: Mapping[str, Any]) -> CleaningPreview | None:
    """A copy of the stored preview (its samples are the caller's to change)."""
    preview = store.get(PREVIEW_KEY)
    return None if preview is None else _presented(preview)


def discard_preview(store: Store) -> None:
    store.pop(PREVIEW_KEY, None)


def is_preview_current(store: Mapping[str, Any], preview: CleaningPreview) -> bool:
    """Whether the preview was computed from the current dataset, version, and step.

    False, never an error, when no dataset is active or cleaning is unavailable.
    """
    try:
        dataset = _consistent(store)
    except (CleaningError, NoActiveDatasetError):
        return False
    return _is_based_on_current(preview, dataset)


# --- Apply ---------------------------------------------------------------------------


def apply_preview(store: Store, preview: CleaningPreview) -> CleaningOutcome:
    """Apply a preview atomically (see the module documentation for every check)."""
    dataset = _consistent(store)
    if not _is_based_on_current(preview, dataset):
        raise StalePreviewError(
            "The data has changed since this preview was made, so it was not applied. "
            "Preview the action again."
        )
    history = dataset.history
    run = recompute_for_apply(preview, history.current.snapshot)
    if not run.changes_data:
        _discard_if_stored(store, preview)
        return _outcome(dataset, data_changed=False, history_changed=False)
    updated = history_ops.append_step(
        history,
        preview.operation,
        run.result,
        version=dataset.versions.cleaned + 1,
        limits=get_limits(store),
    )
    committed = dataset_manager.commit_cleaning(store, dataset, updated, new_version=True)
    _discard_if_stored(store, preview)
    return _outcome(committed, data_changed=True, history_changed=True)


# --- Restore, Reset, and restore points ----------------------------------------------


def restore_step(store: Store, step_id: str) -> CleaningOutcome:
    """Make an earlier step current again; later steps are discarded.

    The restored data gets a new Cleaned version. Restoring the current step is a
    no-op. Raises ``StepNotFoundError`` or ``StepNotRestorableError``, changing nothing.
    """
    dataset = _consistent(store)
    restored = history_ops.restore(dataset.history, step_id)
    if restored is dataset.history:
        return _outcome(dataset, data_changed=False, history_changed=False)
    committed = dataset_manager.commit_cleaning(store, dataset, restored, new_version=True)
    discard_preview(store)
    return _outcome(committed, data_changed=True, history_changed=True)


def reset_to_original(store: Store) -> CleaningOutcome:
    """Make Original the Cleaned data again; every applied step is discarded.

    A new Cleaned version is given only when the Cleaned data actually changes (later
    steps may have produced data equal to Original). A history with no applied steps
    is left as it is.
    """
    dataset = _consistent(store)
    reset = history_ops.reset(dataset.history)
    if reset is dataset.history:
        return _outcome(dataset, data_changed=False, history_changed=False)
    changed = not is_noop(dataset.history.current.snapshot, reset.current.snapshot)
    committed = dataset_manager.commit_cleaning(store, dataset, reset, new_version=changed)
    discard_preview(store)  # its base step was removed
    return _outcome(committed, data_changed=changed, history_changed=True)


def release_restore_points(store: Store, step_ids: Iterable[str]) -> HistoryUsage:
    """Release the snapshots of earlier steps to free memory (all or nothing).

    Released steps stay listed but can no longer be restored. Original and the current
    step cannot be released. The Cleaned data and version do not change, so previews
    stay valid. Returns the usage afterwards.
    """
    dataset = _consistent(store)
    released = history_ops.release(dataset.history, step_ids)
    if released is not dataset.history:
        dataset = dataset_manager.commit_cleaning(store, dataset, released, new_version=False)
    return history_ops.usage(dataset.history, get_limits(store))


# --- Helpers -------------------------------------------------------------------------


def _consistent(store: Mapping[str, Any]) -> dataset_manager.ManagedDataset:
    """The active dataset, checked to be in step with its cleaning history."""
    dataset = dataset_manager.get_dataset(store)
    history = dataset.history
    if dataset.cleaned is not history.current.snapshot or (
        dataset.versions.cleaned < history.current.version
    ):
        raise CleaningError(
            "The Cleaned data is out of step with its cleaning history, so cleaning is "
            "unavailable. Nothing was changed."
        )
    return dataset


def _is_based_on_current(preview: CleaningPreview, dataset: dataset_manager.ManagedDataset) -> bool:
    return preview.is_based_on(
        dataset.metadata.dataset_id, dataset.versions.cleaned, dataset.history.current.step_id
    )


def _discard_if_stored(store: Store, preview: CleaningPreview) -> None:
    stored = store.get(PREVIEW_KEY)
    if stored is not None and stored.preview_id == preview.preview_id:
        del store[PREVIEW_KEY]


def _presented(preview: CleaningPreview) -> CleaningPreview:
    """The preview with copies of its samples, for callers."""
    return dataclasses.replace(
        preview,
        sample_before=_sample_copy(preview.sample_before),
        sample_after=_sample_copy(preview.sample_after),
    )


def _sample_copy(sample: pd.DataFrame | None) -> pd.DataFrame | None:
    return None if sample is None else isolated_copy(sample)


def _outcome(
    dataset: dataset_manager.ManagedDataset, *, data_changed: bool, history_changed: bool
) -> CleaningOutcome:
    return CleaningOutcome(
        data_changed, history_changed, dataset.versions.cleaned, dataset.history.current.step_id
    )
