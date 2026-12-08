"""Cleaning page (PRODUCT_SPEC.md, section 7): configure, preview, and apply one action.

Configure → Preview → Apply. The builder (``views.cleaning_builder``) turns the chosen
settings into an operation without changing anything. Preview runs it through the
cleaning pipeline (``state.cleaning_manager.create_preview``) and shows what it would
change. Apply commits exactly that preview, atomically, after the manager checks that
the data has not changed since and that recomputing gives the previewed result.

A preview is shown only while it still describes the current settings and the current
Cleaned data. When the settings of the previewed action change, the preview is
recomputed with the new settings in the same rerun (one Preview click is never needed
twice, and the old preview is replaced before anything could apply it). When another
action is chosen, the settings become incomplete, or the data changes (another action
applied, a dataset replaced), the preview is discarded and the user previews again. The
Apply button is tied to one preview: after applying, the preview is gone, so a repeated
click cannot apply anything twice. An action that would change nothing cannot be applied.

After an Apply, a read-only "Applied result" panel is shown where the preview was,
followed by the success message. It shows the committed change, not the preview: the
step's changes are found by comparing its data with the data it replaced
(``cleaning_manager.get_applied_changes``, positions and column names only), and the
affected rows are read from the current Cleaned data (and removed rows from the
version before), one page at a time; the whole dataset is never rendered. What was
previewed stays available, labelled as such. The panel is kept under a dataset-scoped
key and shown only while its step is still the current Cleaned data of the same
dataset; a new preview replaces it. After a Restore or Reset, a "Current Cleaned data"
panel takes its place in the same way, with the first rows of the data now current.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import streamlit as st

from core.common.cleaning_types import AppliedChanges, CleaningOperation, CleaningPreview
from core.common.data_types import DatasetSource
from core.common.diagnostics import log_failure
from core.common.exceptions import (
    CleaningError,
    CleaningLimitError,
    PreviewMismatchError,
    StalePreviewError,
)
from state import cleaning_manager, dataset_manager, session_manager
from ui import cleaning as cleaning_ui
from ui import components, explorer
from views import cleaning_builder, cleaning_history, cleaning_impact

TITLE: Final = "Cleaning"
ICON: Final = ":material/cleaning_services:"
URL_PATH: Final = "cleaning"
DESCRIPTION: Final = "Apply controlled, reversible cleaning operations to the Cleaned dataset."
FLASH_KEY: Final = "cleaning.flash"
LAST_APPLIED_KEY: Final = session_manager.dataset_scoped_key("cleaning.last_applied")
# The Dataset Explorer. Its widget keys (source, page size, page) include the dataset ID
# and its position is dataset-scoped, so importing another dataset starts it afresh.
EXPLORER_KEY: Final = "cleaning.explorer"
EXPLORER_POSITION_KEY: Final = session_manager.dataset_scoped_key("cleaning.explorer.first_row")

logger = logging.getLogger(__name__)


class PreviewStatus(StrEnum):
    NONE = "none"
    READY = "ready"
    NO_CHANGE = "no change"
    SETTINGS_CHANGED = "settings changed"
    STALE = "stale"


@dataclass(frozen=True)
class AppliedResult:
    """What the last Apply committed: the applied preview, the step it created, and
    what that step changed (None when it cannot be listed, with the reason)."""

    preview: CleaningPreview
    dataset_id: str
    step_id: str
    version: int
    base_step_id: str = ""
    changes: AppliedChanges | None = None
    changes_problem: str | None = None


def preview_status(
    preview: CleaningPreview | None, operation: CleaningOperation | None, is_current: bool
) -> PreviewStatus:
    """Whether the stored preview may be shown and applied for the current settings."""
    if preview is None:
        return PreviewStatus.NONE
    if operation is None or preview.operation != operation:
        return PreviewStatus.SETTINGS_CHANGED
    if not is_current:
        return PreviewStatus.STALE
    if not preview.changes_data:
        return PreviewStatus.NO_CHANGE
    return PreviewStatus.READY


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    store = st.session_state
    if not session_manager.has_active_dataset(store):
        components.dataset_required(TITLE)
        return
    try:
        history = cleaning_manager.get_history(store)
    except CleaningError as exc:
        st.error(components.literal(str(exc)), icon=":material/error:")
        return
    steps = len(history) - 1
    cleaned = dataset_manager.get_source(store, DatasetSource.CLEANED)
    components.source_caption(cleaned.label, len(cleaned.data), len(cleaned.data.columns))
    st.caption(
        f"{steps:,} applied {'step' if steps == 1 else 'steps'}. Actions change the Cleaned "
        "dataset only; the Original data is never changed."
    )
    _render_explorer(cleaned)
    with st.container(border=True):
        st.markdown("**New action**")
        operation = cleaning_builder.render(cleaned.data)
        clicked = st.button(
            "Preview",
            icon=":material/visibility:",
            key="cleaning.preview",
            disabled=operation is None,
            help="Shows what the action would change. Nothing changes until you apply it.",
        )
    if operation is not None and (clicked or _settings_changed(operation)):
        _preview(operation)
    shown = _render_preview(operation, cleaned.version)
    if not shown:
        _render_last_applied(history, cleaned)
    _render_flash()  # below the result, at the end of the workflow
    cleaning_history.render(
        store, history, cleaned.version, cleared_on_change=(LAST_APPLIED_KEY, FLASH_KEY)
    )
    cleaning_impact.render(store, cleaned)


def _render_explorer(cleaned: dataset_manager.SourceData) -> None:
    """Browse Original or Cleaned (the default), page by page, at its current version."""
    key = f"{EXPLORER_KEY}.{cleaned.dataset_id}"
    with explorer.section(key):
        source = components.dataset_source_selector(key=f"{key}.source")
        selected = (
            cleaned
            if source is DatasetSource.CLEANED
            else dataset_manager.get_source(st.session_state, source)
        )
        explorer.dataset_explorer(
            label=selected.label,
            row_count=selected.row_count,
            column_count=selected.column_count,
            read_rows=selected.rows,
            key=key,
            position_key=EXPLORER_POSITION_KEY,
        )


def _settings_changed(operation: CleaningOperation) -> bool:
    """Whether a preview of the same action exists with other settings than these."""
    stored = cleaning_manager.get_preview(st.session_state)
    return (
        stored is not None
        and stored.operation != operation
        and stored.operation.operation_type == operation.operation_type
    )


def _preview(operation: CleaningOperation) -> None:
    """Preview ``operation``, replacing any earlier preview (also when this one fails)."""
    store = st.session_state
    try:
        cleaning_manager.create_preview(store, operation)
    except CleaningError as exc:
        cleaning_manager.discard_preview(store)
        st.error(components.literal(str(exc)), icon=":material/error:")
        return
    except Exception as error:  # an unexpected failure must not crash the page
        cleaning_manager.discard_preview(store)
        # The operation's type only: its description can hold values the user typed.
        log_failure(logger, "Cleaning preview failed for %s", operation.operation_type, error=error)
        st.error(
            "The preview failed because of an unexpected error. The data was not changed.",
            icon=":material/error:",
        )
        return
    store.pop(LAST_APPLIED_KEY, None)  # the new preview takes its place
    store.pop(cleaning_history.RESULT_KEY, None)


def _render_preview(operation: CleaningOperation | None, version: int) -> bool:
    """Show the stored preview if it is still valid; whether a preview area was shown."""
    store = st.session_state
    preview = cleaning_manager.get_preview(store)
    current = preview is not None and cleaning_manager.is_preview_current(store, preview)
    status = preview_status(preview, operation, current)
    if status is PreviewStatus.NONE:
        return False
    if status is PreviewStatus.SETTINGS_CHANGED:
        cleaning_manager.discard_preview(store)
        st.info(
            "The settings changed since the last preview. Preview again to see what they change.",
            icon=":material/edit:",
        )
        return True
    if status is PreviewStatus.STALE:
        cleaning_manager.discard_preview(store)
        st.warning(
            "The data changed since this preview, so it can no longer be applied. Preview again.",
            icon=":material/update:",
        )
        return True
    with st.container(border=True):
        cleaning_ui.preview_panel(preview)
        if status is PreviewStatus.NO_CHANGE:
            return True
        st.caption(
            f"Applying creates Cleaned version {version + 1}. The Original data never changes."
        )
        if st.button(
            "Apply",
            type="primary",
            icon=":material/check:",
            key=f"cleaning.apply.{preview.preview_id}",
        ):
            _apply(preview)
    return True


def _render_last_applied(history, cleaned: dataset_manager.SourceData) -> None:
    """The committed result of the last Apply (or Restore or Reset), while its step is
    still the current one."""
    store = st.session_state
    result = store.get(LAST_APPLIED_KEY)
    restored = store.get(cleaning_history.RESULT_KEY)
    if result is None and restored is not None:
        if restored.is_current(store, history):
            _render_history_result(restored, cleaned)
            return
        store.pop(cleaning_history.RESULT_KEY, None)
    if result is None or not is_last_applied_current(store, result, history):
        store.pop(LAST_APPLIED_KEY, None)
        st.caption("Preview an action to see what it changes before applying it.")
        return
    with st.container(border=True):
        st.markdown("**Last applied action** · :material/check_circle: Committed")
        st.caption(
            f"{components.literal(result.preview.operation.describe())}. This is the "
            f"Cleaned data now (version {result.version:,}), read from the committed "
            "dataset, not from the preview. The Original data is unchanged."
        )
        if result.changes is None:
            st.info(components.literal(result.changes_problem or ""), icon=":material/info:")
            _first_rows(cleaned)
        else:
            _render_changes(store, result)
        with st.expander("What was previewed before applying"):
            st.caption(
                "The preview shown before Apply (samples computed then). Applying "
                "committed exactly this result."
            )
            cleaning_ui.preview_panel(result.preview, applied=True)


def _render_changes(store, result: AppliedResult) -> None:
    changes = result.changes
    cleaning_ui.applied_metrics(changes)
    if changes.columns:
        st.dataframe(cleaning_ui.column_changes_frame(changes), hide_index=True, width="stretch")
    if not changes.matched:
        st.caption(
            "Rows could not be matched one to one (their labels repeat or are new), so "
            "only the counts are listed. Browse the Cleaned data in the Dataset Explorer "
            "above."
        )
        return
    affected = set(changes.changed_columns) | {
        change.column for change in changes.columns if change.change == "removed"
    }
    key = f"cleaning.applied.{result.step_id}"
    only = bool(affected) and st.toggle(
        "Only the affected columns",
        value=True,
        key=f"{key}.only",
        help="Hide the columns this action did not change.",
    )
    if changes.rows_changed:
        st.markdown(f"**Changed rows ({changes.rows_changed:,})**")
        start, end = _page(f"{key}.changed", changes.rows_changed)
        after = cleaning_manager.get_step_rows(
            store, result.step_id, changes.changed_positions[start:end]
        )
        before = _rows_before(store, result, start, end)
        now_cell, before_cell = st.columns(2)
        _table(now_cell, f"Now (Cleaned v{result.version:,})", after, affected, before, only)
        _table(before_cell, "Before this action", before, affected, after, only)
    elif changes.columns:
        st.caption("No values changed: only columns or types did.")
    if changes.rows_removed:
        st.markdown(f"**Removed rows ({changes.rows_removed:,})**, from the version before")
        start, end = _page(f"{key}.removed", changes.rows_removed)
        try:
            removed = cleaning_manager.get_step_rows(
                store, result.base_step_id, changes.removed_positions[start:end]
            )
        except CleaningError:
            removed = None
        _table(st, "", removed, affected, None, only, shade_rows=True)
    st.caption(
        "Rows keep their row labels. Changed cells are shaded more strongly; the whole "
        "Cleaned dataset is in the Dataset Explorer above."
    )


def _rows_before(store, result: AppliedResult, start: int, end: int):
    """The same rows in the data the action replaced (None once that data is released)."""
    try:
        return cleaning_manager.get_step_rows(
            store, result.base_step_id, result.changes.changed_before_positions[start:end]
        )
    except CleaningError:
        return None


def _table(container, title, rows, affected, other, only, *, shade_rows=False) -> None:
    if title:
        container.markdown(f"**{title}**")
    if rows is None:
        container.caption("The data before this action was released to free memory.")
        return
    shown = rows[[name for name in rows.columns if str(name) in affected]] if only else rows
    if other is not None and only:
        other = other[[name for name in other.columns if str(name) in affected]]
    styled, config = cleaning_ui.styled_sample(
        shown, affected, other, rows.index if shade_rows else ()
    )
    container.dataframe(styled, column_config=config, width="stretch")


def _page(key: str, total: int) -> tuple[int, int]:
    size = cleaning_ui.APPLIED_PAGE_SIZE
    pages = max(1, -(-total // size))
    page = st.pagination(pages, key=f"{key}.{pages}") if pages > 1 else 1
    start = (page - 1) * size
    end = min(total, start + size)
    st.caption(f"Rows {start + 1:,}–{end:,} of {total:,}")
    return start, end


def _first_rows(cleaned: dataset_manager.SourceData) -> None:
    rows = cleaned.rows(0, cleaning_ui.APPLIED_PAGE_SIZE)
    st.caption(
        f"First {len(rows):,} of {cleaned.row_count:,} rows of the current Cleaned data "
        f"(version {cleaned.version:,}), a representative view; browse every row in the "
        "Dataset Explorer above."
    )
    st.dataframe(components.display_frame(rows), width="stretch")


def _render_history_result(
    result: "cleaning_history.HistoryResult", cleaned: dataset_manager.SourceData
) -> None:
    with st.container(border=True):
        st.markdown("**Current Cleaned data** · :material/history: " + result.title)
        st.caption(components.literal(result.message))
        _first_rows(cleaned)


def is_last_applied_current(store, result: AppliedResult, history) -> bool:
    """Whether ``result`` still describes the current Cleaned data of the active dataset."""
    metadata = dataset_manager.get_metadata(store)
    current = next((entry for entry in history if entry.is_current), None)
    return (
        metadata is not None
        and metadata.dataset_id == result.dataset_id
        and current is not None
        and current.step_id == result.step_id
        and dataset_manager.get_versions(store).cleaned == result.version
    )


def _apply(preview: CleaningPreview) -> None:
    store = st.session_state
    stored = cleaning_manager.get_preview(store)
    if stored is None or stored.preview_id != preview.preview_id:
        st.info("This preview was already applied or replaced.", icon=":material/info:")
        return
    try:
        outcome = cleaning_manager.apply_preview(store, stored)
    except StalePreviewError:
        st.warning(
            "The data changed since this preview, so it was not applied. Preview again.",
            icon=":material/update:",
        )
        return
    except (PreviewMismatchError, CleaningLimitError, CleaningError) as exc:
        st.error(components.literal(str(exc)), icon=":material/error:")
        return
    description = stored.operation.describe()
    if outcome.data_changed:
        changes, problem = None, None
        try:
            changes = cleaning_manager.get_applied_changes(store, outcome.step_id)
        except CleaningError as exc:
            problem = str(exc)
        except Exception as error:  # listing the changes must never undo a good Apply
            log_failure(logger, "Listing applied changes failed for %s",
                        stored.operation.operation_type, error=error)  # fmt: skip
            problem = "The changes could not be listed; the action was applied."
        store.pop(cleaning_history.RESULT_KEY, None)
        store[LAST_APPLIED_KEY] = AppliedResult(
            preview=stored,
            dataset_id=stored.dataset_id,
            step_id=outcome.step_id,
            version=outcome.version,
            base_step_id=stored.base_step_id,
            changes=changes,
            changes_problem=problem,
        )
        _flash(f"Applied: {description}. The Cleaned data is now version {outcome.version}.")
    else:
        store.pop(LAST_APPLIED_KEY, None)
        _flash(f"Nothing changed: {description}.", success=False)
    st.rerun()


def _flash(message: str, *, success: bool = True) -> None:
    st.session_state[FLASH_KEY] = (message, success)


def _render_flash() -> None:
    """Show the message of the Apply just made, once, below its result."""
    flash = st.session_state.pop(FLASH_KEY, None)
    if not flash:
        return
    message, success = flash
    if success:
        st.success(components.literal(message), icon=":material/check_circle:")
    else:
        st.info(components.literal(message), icon=":material/info:")


if __name__ == "__main__":
    render()
