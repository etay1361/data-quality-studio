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

import pandas as pd
import streamlit as st

from core.common.analysis_types import SavedArtifact, WorkArea
from core.common.exceptions import AnalysisError, ExportError, NoActiveDatasetError
from core.exporting import tabular_export
from state import workspace_manager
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
        except Exception:  # an unexpected failure must not crash the page or change state
            logger.exception("Saving the %s result failed", area.label)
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
    area: WorkArea,
    base: str,
    token: str,
    *,
    current: bool,
    export_key: str,
    file_name: str,
    sheet_name: str,
    load: Callable[[], tuple[str, pd.DataFrame] | None] | None = None,
) -> None:
    """``token`` identifies the data shown now (a result ID by default); ``load``
    returns the current token and data, by default the area's latest result."""
    st.markdown("**Quick export**")
    if not current:
        st.warning(
            "This result is Outdated; the exported file contains it as it is.",
            icon=":material/update:",
        )
    prepared = store.get(export_key)
    if prepared is None or prepared.get("result_id") != token:
        prepared = {"result_id": token, "files": {}}  # bound to this result
        store[export_key] = prepared
    for column, (fmt, label) in zip(st.columns(len(FORMATS)), FORMATS.items(), strict=True):
        with column:
            if st.button(
                f"Prepare {label}", key=f"{base}.prepare.{fmt}", icon=":material/description:"
            ):
                _prepare(store, area, prepared, fmt, file_name, sheet_name, load)
            file = prepared["files"].get(fmt)
            if file is not None:
                st.download_button(
                    f"Download {label}",
                    data=file.data,
                    file_name=file.file_name,
                    mime=file.mime,
                    key=f"{base}.download.{fmt}.{token}",
                    icon=":material/download:",
                )
                analysis_ui.export_notes(file.notes)
    st.caption(
        "Exports contain every row and column of the result, without row labels. CSV is "
        "UTF-8 and stores text only; XLSX keeps text literal and refuses tables over "
        "Excel's limits."
    )


def _latest_result(store, area: WorkArea) -> tuple[str, pd.DataFrame] | None:
    result = workspace_manager.get_result(store, area)
    return None if result is None else (result.result_id, result.data)


def _prepare(
    store, area: WorkArea, prepared: dict, fmt: str, name: str, sheet_name: str, load
) -> None:
    try:
        loaded = load() if load is not None else _latest_result(store, area)
        if loaded is None or loaded[0] != prepared["result_id"]:
            st.warning("The result changed; prepare the file again.", icon=":material/update:")
            return
        data = loaded[1]
        with st.spinner(f"Preparing {FORMATS[fmt]}…"):
            if fmt == "csv":
                file = tabular_export.csv_export(data, name)
            else:
                file = tabular_export.xlsx_export(data, name, sheet_name=sheet_name)
    except ExportError as error:
        st.error(components.literal(str(error)), icon=":material/error:")
        return
    except Exception:  # an unexpected failure must not break the page or change state
        logger.exception("Export (%s) of the %s result failed", fmt, area.label)
        st.error(
            "The file could not be prepared because of an unexpected error. Nothing was changed.",
            icon=":material/error:",
        )
        return
    prepared["files"][fmt] = file
