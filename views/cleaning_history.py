"""Applied Steps section of the Cleaning page (PRODUCT_SPEC.md, section 7): read-only.

Lists the active dataset's cleaning history, oldest first: the Original data as step 0,
then every applied action, each in an expander with what it changed and the settings
it used. The current step is marked and open by default; earlier steps start closed.
Everything shown comes from ``state.cleaning_manager`` (history metadata and memory
usage); nothing here changes data or history.

Versions: a step records the Cleaned version it created. The current Cleaned version is
read from the dataset and can be newer (a step made current again gets a new version),
so both are shown.

Expanders are keyed by step ID and whether the step is current, so a step keeps its
open or closed state across reruns, and a step that stops being current starts closed.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Final

import streamlit as st

from core.cleaning.history import HistoryUsage
from core.common.cleaning_types import HistoryEntry
from core.common.exceptions import CleaningError
from state import cleaning_manager
from ui import cleaning as cleaning_ui
from ui import components
from views import cleaning_builder

PREFIX: Final = "cleaning.history"
EMPTY_MESSAGE: Final = (
    "No cleaning actions applied yet. Each action you apply appears here as a numbered "
    "step, with what it changed and the settings it used."
)


def render(store: Mapping[str, Any], history: Sequence[HistoryEntry], current_version: int) -> None:
    st.subheader("Applied Steps")
    try:
        usage = cleaning_manager.get_usage(store)
    except CleaningError:
        usage = None  # the history is still listed; only the memory line is left out
    st.caption(summary_caption(len(history) - 1, current_version, usage))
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
