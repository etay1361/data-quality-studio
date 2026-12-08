"""Applied Steps section of the Cleaning page (PRODUCT_SPEC.md, section 7).

Lists the active dataset's cleaning history, oldest first: the Original data as step 0,
then every applied action, each in an expander with what it changed and the settings
it used. The current step is marked and open by default; earlier steps start closed.
History metadata and memory usage come from ``state.cleaning_manager``.

Versions: a step records the Cleaned version it created. The current Cleaned version is
read from the dataset and can be newer (a step made current again gets a new version),
so both are shown.

Expanders are keyed by step ID and whether the step is current, so a step keeps its
open or closed state across reruns, and a step that stops being current starts closed.

Restore and Reset (Milestone 6B) run only after an inline confirmation. Asking records
a ``PendingChange``: the action, its target step, and the dataset, current step, and
Cleaned version it was asked for. It is shown only while all of those are still
current; anything else (an Apply, another Restore, a new dataset) makes it stale, and
a stale confirmation is dropped without changing anything, also when Confirm was
already clicked. Confirm calls ``cleaning_manager.restore_step`` or
``reset_to_original`` (atomic; they also discard the pending preview), then clears the
results the page names (the last-applied result, the Apply message), records a
``HistoryResult`` (under ``RESULT_KEY``) so the page can show the data now current, and
reports the outcome at the top of this section. Restore is offered on earlier, still restorable
applied steps; Original is reached with Reset.
"""

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import streamlit as st

from core.cleaning.history import HistoryUsage
from core.common.cleaning_types import HistoryEntry
from core.common.exceptions import CleaningError
from state import cleaning_manager, dataset_manager, session_manager
from ui import cleaning as cleaning_ui
from ui import components
from views import cleaning_builder

PREFIX: Final = "cleaning.history"
PENDING_KEY: Final = session_manager.dataset_scoped_key("cleaning.history.pending")
FLASH_KEY: Final = "cleaning.history.flash"
RESULT_KEY: Final = session_manager.dataset_scoped_key("cleaning.history.result")
EMPTY_MESSAGE: Final = (
    "No cleaning actions applied yet. Each action you apply appears here as a numbered "
    "step, with what it changed and the settings it used."
)
STALE_MESSAGE: Final = (
    "The confirmation was cancelled because the cleaning history changed since it was "
    "asked for. Nothing was changed; choose again."
)


@dataclass(frozen=True)
class HistoryResult:
    """The last confirmed Restore or Reset: what it did and the state it produced."""

    title: str
    message: str
    dataset_id: str
    step_id: str
    version: int

    def is_current(self, store: Mapping[str, Any], history: Sequence[HistoryEntry]) -> bool:
        """Whether the Cleaned data is still exactly the state this change produced."""
        metadata = dataset_manager.get_metadata(store)
        current = next((entry for entry in history if entry.is_current), None)
        return (
            metadata is not None
            and metadata.dataset_id == self.dataset_id
            and current is not None
            and current.step_id == self.step_id
            and dataset_manager.get_versions(store).cleaned == self.version
        )


@dataclass(frozen=True)
class PendingChange:
    """A Restore or Reset waiting for confirmation, and the state it was asked for."""

    action: Literal["restore", "reset"]
    target_step_id: str | None  # the step to restore; None for Reset
    dataset_id: str
    current_step_id: str
    version: int


def render(
    store: MutableMapping[str, Any],
    history: Sequence[HistoryEntry],
    current_version: int,
    *,
    cleared_on_change: Sequence[str] = (),
) -> None:
    """The Applied Steps section; ``cleared_on_change`` are session keys of results
    that no longer apply once a Restore or Reset changes the history."""
    st.subheader("Applied Steps")
    _render_flash()
    try:
        usage = cleaning_manager.get_usage(store)
    except CleaningError:
        usage = None  # the history is still listed; only the memory line is left out
    st.caption(summary_caption(len(history) - 1, current_version, usage))
    pending = _current_pending(store, history, current_version)
    if len(history) <= 1:
        st.info(EMPTY_MESSAGE, icon=":material/history:")
    for entry in history:
        state = "current" if entry.is_current else "earlier"
        with st.expander(
            cleaning_ui.step_title(entry, action_label(entry.operation_type)),
            expanded=entry.is_current,
            key=f"{PREFIX}.step.{entry.step_id}.{state}",
        ):
            cleaning_ui.step_details(entry, current_version)
            if can_restore(entry):
                _render_restore(store, history, entry, current_version, pending, cleared_on_change)
    _render_reset(store, history, current_version, pending, cleared_on_change)


def can_restore(entry: HistoryEntry) -> bool:
    """Restore is offered on earlier applied steps whose restore point still exists."""
    return not entry.is_initial and not entry.is_current and entry.is_restorable


def action_label(operation_type: str) -> str:
    """The action's display name from the builder's catalog (the type itself if unknown)."""
    try:
        return cleaning_builder.CATALOG[cleaning_builder.Action(operation_type)].label
    except ValueError:
        return operation_type


def summary_caption(applied: int, current_version: int, usage: HistoryUsage | None) -> str:
    """Current version, applied steps against the limit, and restore-point memory."""
    steps = f"{applied:,} applied {'step' if applied == 1 else 'steps'}"
    parts = [f"Current Cleaned version: {current_version:,}"]
    if usage is None:
        return " · ".join([*parts, steps])
    parts.append(f"{steps} of at most {usage.max_steps:,}")
    parts.append(
        f"restore points use about {components.format_file_size(usage.retained_bytes)} of "
        f"{components.format_file_size(usage.max_retained_bytes)} (an estimate)"
    )
    return " · ".join(parts)


def is_still_valid(
    pending: PendingChange, dataset_id: str | None, history: Sequence[HistoryEntry], version: int
) -> bool:
    """Whether ``pending`` was asked for the current dataset, step, and version, and its
    target can still be restored."""
    current = next((entry for entry in history if entry.is_current), None)
    if (
        current is None
        or pending.dataset_id != dataset_id
        or pending.current_step_id != current.step_id
        or pending.version != version
    ):
        return False
    if pending.action == "reset":
        return len(history) > 1
    target = next((entry for entry in history if entry.step_id == pending.target_step_id), None)
    return target is not None and can_restore(target)


# --- Restore and Reset -----------------------------------------------------------------


def _render_restore(
    store: MutableMapping[str, Any],
    history: Sequence[HistoryEntry],
    entry: HistoryEntry,
    version: int,
    pending: PendingChange | None,
    cleared: Sequence[str],
) -> None:
    if pending is not None and pending.target_step_id == entry.step_id:
        discarded = [step for step in history if step.index > entry.index]
        _render_confirmation(
            cleaning_ui.restore_confirmation(
                _name(entry), [_name(s) for s in discarded], version + 1
            ),
            "Confirm restore",
            pending,
            cleared,
        )
        return
    st.button(
        "Restore to this step",
        icon=":material/restore:",
        key=f"{PREFIX}.restore.{entry.step_id}",
        help="Asks for confirmation first. Later steps are discarded; Original is not changed.",
        on_click=_ask,
        args=(_pending_for(store, history, version, "restore", entry.step_id),),
    )


def _render_reset(
    store: MutableMapping[str, Any],
    history: Sequence[HistoryEntry],
    version: int,
    pending: PendingChange | None,
    cleared: Sequence[str],
) -> None:
    applied = [entry for entry in history if not entry.is_initial]
    if pending is not None and pending.action == "reset":
        _render_confirmation(
            cleaning_ui.reset_confirmation([_name(entry) for entry in applied], version + 1),
            "Confirm reset",
            pending,
            cleared,
        )
        return
    st.button(
        "Reset to Original",
        icon=":material/settings_backup_restore:",
        key=f"{PREFIX}.reset",
        disabled=not applied,
        help="Asks for confirmation first. Every applied step is discarded; Original is "
        "not changed.",
        on_click=_ask,
        args=(_pending_for(store, history, version, "reset", None),),
    )
    if not applied:
        st.caption("Nothing to reset: no actions are applied.")


def _render_confirmation(
    text: str, confirm_label: str, pending: PendingChange, cleared: Sequence[str]
) -> None:
    with st.container(border=True):
        st.warning(text, icon=":material/warning:")
        confirm, cancel = st.columns(2)
        confirm.button(
            confirm_label,
            type="primary",
            key=f"{PREFIX}.confirm",
            on_click=_confirm,
            args=(pending, tuple(cleared)),
        )
        cancel.button("Cancel", key=f"{PREFIX}.cancel", on_click=_cancel, args=(pending,))


def _pending_for(
    store: Mapping[str, Any],
    history: Sequence[HistoryEntry],
    version: int,
    action: Literal["restore", "reset"],
    target_step_id: str | None,
) -> PendingChange:
    metadata = dataset_manager.get_metadata(store)
    current = next(entry for entry in history if entry.is_current)
    return PendingChange(
        action=action,
        target_step_id=target_step_id,
        dataset_id=metadata.dataset_id if metadata else "",
        current_step_id=current.step_id,
        version=version,
    )


def _current_pending(
    store: MutableMapping[str, Any], history: Sequence[HistoryEntry], version: int
) -> PendingChange | None:
    """The pending confirmation if it is still valid; a stale one is dropped and reported."""
    pending = store.get(PENDING_KEY)
    if pending is None:
        return None
    metadata = dataset_manager.get_metadata(store)
    if is_still_valid(pending, metadata.dataset_id if metadata else None, history, version):
        return pending
    store.pop(PENDING_KEY, None)
    st.info(STALE_MESSAGE, icon=":material/update:")
    return None


# --- Callbacks (run before the next rerun of the page) -------------------------------


def _ask(pending: PendingChange) -> None:
    st.session_state[PENDING_KEY] = pending  # replaces any other confirmation


def _cancel(pending: PendingChange) -> None:
    if st.session_state.get(PENDING_KEY) == pending:
        st.session_state.pop(PENDING_KEY, None)


def _confirm(pending: PendingChange, cleared: Sequence[str]) -> None:
    """Run the confirmed change if it is still the pending, valid one; else change nothing."""
    store = st.session_state
    stored = store.pop(PENDING_KEY, None)
    try:
        history = cleaning_manager.get_history(store)
        version = dataset_manager.get_versions(store).cleaned
        metadata = dataset_manager.get_metadata(store)
        valid = stored == pending and is_still_valid(
            pending, metadata.dataset_id if metadata else None, history, version
        )
        if not valid:
            _flash("info", STALE_MESSAGE)
            return
        if pending.action == "restore":
            target = next(entry for entry in history if entry.step_id == pending.target_step_id)
            discarded = sum(entry.index > target.index for entry in history)
            outcome = cleaning_manager.restore_step(store, target.step_id)
            message = (
                f"Restored to step {_name(target)}. Discarded {discarded:,} later "
                f"{'step' if discarded == 1 else 'steps'}. The Cleaned data is now version "
                f"{outcome.version:,}."
            )
        else:
            discarded = len(history) - 1
            outcome = cleaning_manager.reset_to_original(store)
            message = (
                f"Reset to Original. Discarded {discarded:,} applied "
                f"{'step' if discarded == 1 else 'steps'}. "
                + (
                    f"The Cleaned data is now version {outcome.version:,}."
                    if outcome.data_changed
                    else "The data already equalled Original, so its version stays "
                    f"{outcome.version:,}."
                )
            )
    except CleaningError as exc:
        _flash("error", str(exc))
        return
    for key in cleared:
        store.pop(key, None)
    store[RESULT_KEY] = HistoryResult(
        title=(f"Restored to step {_name(target)}" if pending.action == "restore" else "Reset"),
        message=message,
        dataset_id=pending.dataset_id,
        step_id=outcome.step_id,
        version=outcome.version,
    )
    _flash("success", message)


def _name(entry: HistoryEntry) -> str:
    return cleaning_ui.step_name(entry, action_label(entry.operation_type))


def _flash(kind: str, message: str) -> None:
    st.session_state[FLASH_KEY] = (kind, message)


def _render_flash() -> None:
    flash = st.session_state.pop(FLASH_KEY, None)
    if not flash:
        return
    kind, message = flash
    show = {"success": st.success, "info": st.info, "error": st.error}[kind]
    icons = {"success": ":material/check_circle:", "info": ":material/update:"}
    show(components.literal(message), icon=icons.get(kind, ":material/error:"))
