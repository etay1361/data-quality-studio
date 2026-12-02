"""Saving and quick export of a work area's result (Analysis page; shared by the work areas).

Saving: a named table from the area's latest result (``workspace_manager.save_table``),
or what the caller's ``save`` keeps (the Enriched data).
After a save the page is drawn again, as the Cleaning page does after Apply, so the
source selector above lists the table at once; the success message is kept across that
rerun under the caller's dataset-scoped key. The selected source, the settings, and the
result stay, and nothing runs.

Export: files are prepared on request from that exact result (bound to its ID, or to
the identity the caller's ``load`` returns, such as an Enriched revision) and kept
under the caller's dataset-scoped key, so errors can be shown, no file is built on other
reruns, and a file is never offered for another result.

Unexpected failures are logged and shown as a plain message; nothing is changed.
"""

import logging
from collections.abc import Callable
from typing import Final

import streamlit as st

from core.common.analysis_types import SavedArtifact, WorkArea
from core.common.diagnostics import log_failure
from core.common.exceptions import AnalysisError, ExportError, NoActiveDatasetError
from state import export_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components

FORMATS: Final = {"csv": "CSV", "xlsx": "XLSX"}

logger = logging.getLogger(__name__)


def render_save(
    store,
    area: WorkArea,
    base: str,
    *,
    current: bool,
    saved_key: str,
    save: Callable[[str], SavedArtifact] | None = None,
) -> None:
    st.markdown("**Save as a table**")
    if not current:
        st.warning(
            "This result is Outdated. Saving keeps it as an Outdated table with its history.",
            icon=":material/update:",
        )
    name_cell, button_cell = st.columns([3, 1])
    name = name_cell.text_input(
        "Table name",
        key=f"{base}.save_name",
        max_chars=workspace_manager.MAX_NAME_LENGTH,
        placeholder="For example: Paid orders in Paris",
    )
    saved_name = store.pop(saved_key, None)  # the message of the save just made, once
    if saved_name is not None:
        st.success(
            f"Saved “{components.literal(saved_name)}”. It is now available as an analysis source.",
            icon=":material/check_circle:",
        )
    if button_cell.button("Save as table", key=f"{base}.save", icon=":material/save:"):
        try:
            saved = (
                save(name) if save is not None else workspace_manager.save_table(store, area, name)
            )
        except (AnalysisError, NoActiveDatasetError) as error:
            st.error(components.literal(str(error)), icon=":material/error:")
        except Exception as error:  # an unexpected failure must not crash the page
            log_failure(logger, "Saving the %s result failed", area.label, error=error)
            st.error(
                "The table was not saved because of an unexpected error. The result is kept.",
                icon=":material/error:",
            )
        else:
            # Draw the page again so the source selector (above) lists the new table now;
            # the selected source, the draft, and the result are kept, and nothing runs.
            store[saved_key] = saved.name
            st.rerun()


def render_export(
    store,
    base: str,
    target: str,
    *,
    current: bool,
    file_name: str | None = None,
    sheet_name: str | None = None,
) -> None:
    """Download buttons for ``target`` (an ``export_manager`` key) in each format.

    Files are built when a button is clicked (deferred), from the stored snapshot shown
    now; nothing is kept in the session. An export that would be refused is not offered,
    and the reason is shown; the notes say what the file will contain.
    """
    st.markdown("**Quick export**")
    if not current:
        st.warning(
            "This is Outdated; the exported file contains it as it is, and its name says so.",
            icon=":material/update:",
        )
        if file_name is not None:  # saved items' own names already say so
            file_name += export_manager.OUTDATED_SUFFIX
    render_downloads(store, base, target, file_name=file_name, sheet_name=sheet_name)
    st.caption(
        "Exports contain every row and column, without row labels. CSV is UTF-8 and stores "
        "text only; XLSX keeps text literal and refuses tables over Excel's limits."
    )


def render_downloads(
    store, base: str, target: str, *, file_name: str | None = None, sheet_name: str | None = None
) -> None:
    """One column per format: a deferred download button, or why there is none."""
    for column, (fmt, label) in zip(
        st.columns(len(export_manager.FORMATS)), export_manager.FORMATS.items(), strict=True
    ):
        with column:
            try:
                checked = export_manager.check(store, target, fmt, file_name=file_name)
                build = (
                    None
                    if checked.problems
                    else export_manager.downloader(
                        store, target, fmt, file_name=file_name, sheet_name=sheet_name
                    )
                )
            except (AnalysisError, ExportError, NoActiveDatasetError) as error:
                st.caption(components.literal(str(error)))
                continue
            except Exception as error:  # an unexpected failure must not break the page
                log_failure(logger, "Checking the %s export of %s failed", fmt, target, error=error)
                st.caption("This file cannot be offered: an unexpected error occurred.")
                continue
            st.download_button(
                f"Download {label}",
                data=build if build is not None else b"",
                file_name=checked.preflight.file_name,
                mime=checked.preflight.mime,
                key=f"{base}.download.{fmt}",
                icon=":material/download:",
                disabled=build is None,
                on_click="ignore",  # no rerun: the file is built from what is shown now
                help="Builds the file when you click and downloads it.",
            )
            if checked.problems:
                st.caption(
                    f"{label} is not available: " + components.literal(" ".join(checked.problems))
                )
            else:
                analysis_ui.export_notes(checked.preflight.notes)
