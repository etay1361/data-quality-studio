"""Import page (PRODUCT_SPEC.md, section 4; DESIGN_SYSTEM.md, section 12).

Workflow: choose a source -> configure (worksheet, header row) -> preview -> confirm.

Nothing is imported until the user confirms. The confirmation is bound to the exact
configuration of the preview on screen: if the source, worksheet, or header row has
changed by the time the click is processed, nothing is imported and the user is asked
to review the updated preview. Reading uses pure ``core`` functions; the only managed
state change, the import itself, goes through ``state.dataset_manager``.

Page-local UI state (the read cache and one-time messages) lives under ``import.``
session keys and is not managed dataset state.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pandas as pd
import streamlit as st

from core.common.data_types import FileType
from core.common.exceptions import FileReadError, ReplacementNotConfirmedError, StudioError
from core.ingestion.file_reader import (
    MAX_FILE_SIZE_MB,
    LoadedSource,
    ParsedDataset,
    SourceFile,
    build_dataset,
    list_worksheets,
    load_source,
    preview_raw_rows,
    validate_source,
)
from state import dataset_manager
from ui import components
from ui.styles import CORE_COLORS, STATUS_BADGE_COLORS

TITLE: Final = "Import"
ICON: Final = ":material/upload_file:"
# Import is the default page; Streamlit always serves the default page at the root URL.
URL_PATH: Final = ""
DESCRIPTION: Final = "Upload a CSV or XLSX file, check how it is read, and confirm the import."

PREVIEW_ROW_COUNT: Final = 10
SAMPLE_PATH: Final = Path(__file__).resolve().parents[1] / "sample_data" / "ecommerce_sample.csv"
SAMPLE_SOURCE_ID: Final = "sample"

SOURCE_UPLOAD: Final = "upload"
SOURCE_SAMPLE: Final = "sample"
SOURCE_LABELS: Final = {
    SOURCE_UPLOAD: "Upload a file",
    SOURCE_SAMPLE: "Sample dataset (synthetic)",
}

SOURCE_KEY: Final = "import.source"
UPLOAD_GENERATION_KEY: Final = "import.upload_generation"
CACHE_KEY: Final = "import.cache"
FLASH_KEY: Final = "import.flash"

SETTINGS_CHANGED_MESSAGE: Final = (
    "The import settings changed before the import was confirmed, so nothing was "
    "imported. Review the updated preview and confirm again."
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Selection:
    """The file chosen in step 1. ``source_id`` changes whenever the file changes."""

    source_id: str
    file: SourceFile
    is_sample: bool


# --- Page ----------------------------------------------------------------------------


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    _render_flash()

    active = dataset_manager.get_metadata(st.session_state)
    if active is not None:
        _render_active_dataset(active)

    st.subheader("1. Choose a source")
    selection = _render_source_step()
    if selection is None:
        _render_waiting_for_source()
        return
    _reset_cache_for(selection.source_id)

    st.subheader("2. Configure")
    configured = _render_configuration_step(selection)
    if configured is None:
        return
    loaded, header_row = configured

    st.subheader("3. Preview")
    token = _config_token(selection.source_id, loaded.sheet_name, header_row)
    try:
        with st.spinner("Reading data rows…"):
            parsed = _cached("parsed", token, lambda: build_dataset(loaded, header_row=header_row))
    except StudioError as error:
        _show_error(error)
        return
    _render_preview(parsed)

    st.subheader("4. Confirm import")
    _render_confirmation(selection, parsed, token, active)


# --- Step 1: source ------------------------------------------------------------------


def _render_source_step() -> _Selection | None:
    source = st.radio(
        "Data source",
        options=list(SOURCE_LABELS),
        format_func=SOURCE_LABELS.__getitem__,
        key=SOURCE_KEY,
        horizontal=True,
    )
    if source == SOURCE_SAMPLE:
        return _render_sample_source()

    uploaded = st.file_uploader(
        f"CSV or XLSX file, up to {MAX_FILE_SIZE_MB} MB",
        type=["csv", "xlsx"],
        key=_uploader_key(),
        max_upload_size=MAX_FILE_SIZE_MB,
        help="CSV files must be UTF-8 encoded and comma-separated.",
    )
    if uploaded is None:
        return None
    return _Selection(
        source_id=f"upload:{uploaded.file_id}",
        file=SourceFile(name=uploaded.name, content=uploaded.getvalue()),
        is_sample=False,
    )


def _render_sample_source() -> _Selection | None:
    with st.container(border=True):
        st.badge(
            "Synthetic sample data",
            icon=":material/science:",
            color=STATUS_BADGE_COLORS["info"],
        )
        st.markdown(
            "**E-commerce orders** — about 1,000 generated online-store orders. "
            "All values are synthetic and contain no real customer information."
        )
        st.caption(
            "Includes intentional data quality issues for demonstration: missing values, "
            "duplicate rows, mixed types, inconsistent text, outliers, and an empty column. "
            "They are documented in sample_data/README.md."
        )
    try:
        content = SAMPLE_PATH.read_bytes()
    except OSError:
        logger.exception("Sample dataset could not be read from %s", SAMPLE_PATH)
        st.error(
            "The sample dataset file is missing from this installation. "
            "Regenerate it with scripts/generate_sample_data.py.",
            icon=":material/error:",
        )
        return None
    return _Selection(
        source_id=SAMPLE_SOURCE_ID,
        file=SourceFile(name=SAMPLE_PATH.name, content=content),
        is_sample=True,
    )


def _render_waiting_for_source() -> None:
    with st.container(border=True):
        st.badge("No file selected", icon=":material/draft:", color=STATUS_BADGE_COLORS["neutral"])
        st.markdown(
            "Upload a CSV or XLSX file, or choose the sample dataset, to configure and "
            "preview the import. Nothing is imported until you confirm it."
        )


# --- Step 2: configuration -----------------------------------------------------------


def _render_configuration_step(selection: _Selection) -> tuple[LoadedSource, int] | None:
    try:
        file_type = validate_source(selection.file)
    except StudioError as error:
        _show_error(error)
        return None

    sheet_column, header_column = st.columns(2)
    sheet_name: str | None = None
    if file_type is FileType.XLSX:
        try:
            with st.spinner("Reading workbook…"):
                sheets = _cached(
                    "sheets", selection.source_id, lambda: list_worksheets(selection.file)
                )
        except StudioError as error:
            _show_error(error)
            return None
        sheet_name = sheet_column.selectbox(
            "Worksheet",
            options=sheets,
            key=_sheet_key(selection.source_id),
            help="The worksheet to import. Each import reads one worksheet.",
        )
    else:
        sheet_column.selectbox(
            "Worksheet",
            options=["Not applicable to CSV files"],
            disabled=True,
            key=f"import.sheet_na.{selection.source_id}",
        )

    header_value = header_column.number_input(
        "Header row",
        min_value=1,
        value=1,
        step=1,
        key=_header_key(selection.source_id, sheet_name),
        help=(
            "The row that contains the column names, numbered as in the file rows "
            "below. Rows above it are not imported."
        ),
    )
    if header_value is None:
        st.error("Enter the header row number.", icon=":material/error:")
        return None
    header_row = int(header_value)

    try:
        with st.spinner("Reading file…"):
            loaded = _cached(
                "loaded",
                (selection.source_id, sheet_name),
                lambda: load_source(selection.file, sheet_name=sheet_name),
            )
            raw_rows = _cached(
                "raw_rows", (selection.source_id, sheet_name), lambda: preview_raw_rows(loaded)
            )
    except StudioError as error:
        _show_error(error)
        return None

    _render_raw_rows(loaded, raw_rows, header_row)
    return loaded, header_row


def _render_raw_rows(loaded: LoadedSource, rows: list[list[str]], header_row: int) -> None:
    with st.expander(f"File rows as stored — first {len(rows)}"):
        st.caption(
            f"Row {header_row} is used as the header (highlighted). Rows above it are not imported."
        )
        width = max((len(row) for row in rows), default=0)
        labels = [
            _column_letter(index) if loaded.file_type is FileType.XLSX else str(index)
            for index in range(1, width + 1)
        ]
        table = pd.DataFrame(
            [row + [""] * (width - len(row)) for row in rows],
            columns=labels,
            index=pd.RangeIndex(1, len(rows) + 1, name="Row"),
        )
        highlight = (
            f"background-color: {CORE_COLORS['surface_elevated']}; "
            f"color: {CORE_COLORS['primary']}; font-weight: 600"
        )
        styled = table.style.apply(
            lambda row: [highlight if row.name == header_row else ""] * len(row), axis=1
        )
        st.dataframe(styled)


# --- Step 3: preview -----------------------------------------------------------------


def _render_preview(parsed: ParsedDataset) -> None:
    shown = min(PREVIEW_ROW_COUNT, parsed.row_count)
    st.caption(
        f"First {shown:,} of {parsed.row_count:,} data rows, using row "
        f"{parsed.options.header_row} as the header. This is a preview; the import "
        "includes every row."
    )
    st.dataframe(
        components.display_frame(parsed.data.head(PREVIEW_ROW_COUNT)),
        hide_index=True,
    )

    rows, columns, size, file_type = st.columns(4)
    rows.metric("Data rows", f"{parsed.row_count:,}", border=True)
    columns.metric("Columns", f"{parsed.column_count:,}", border=True)
    size.metric("File size", components.format_file_size(parsed.file_size_bytes), border=True)
    file_type.metric(
        "Format",
        parsed.file_type.label
        if parsed.encoding is None
        else f"{parsed.file_type.label} · {parsed.encoding}",
        border=True,
    )

    if parsed.notices:
        st.info(
            "**How the file was read**\n\n" + "\n".join(f"- {notice}" for notice in parsed.notices),
            icon=":material/info:",
        )

    with st.expander(f"Columns and inferred types ({parsed.column_count:,})"):
        st.dataframe(
            pd.DataFrame(
                {
                    "#": [column.position for column in parsed.columns],
                    "Column": [column.name for column in parsed.columns],
                    "Inferred type": [column.kind.value for column in parsed.columns],
                    "pandas dtype": [column.dtype for column in parsed.columns],
                }
            ),
            hide_index=True,
        )
        st.caption(
            "Types are inferred while reading. Values are not converted; "
            "type conversion is a Cleaning operation."
        )


# --- Step 4: confirmation ------------------------------------------------------------


def _render_confirmation(
    selection: _Selection,
    parsed: ParsedDataset,
    token: str,
    active: dataset_manager.DatasetMetadata | None,
) -> None:
    active_id = active.dataset_id if active is not None else None
    confirm_key = (
        "import.confirm_replace." + hashlib.sha256(f"{token}|{active_id}".encode()).hexdigest()[:16]
    )

    confirmed = True
    if active is not None:
        st.warning(
            f"Importing replaces the active dataset {components.inline_code(active.source_name)}. "
            "Its Original and Cleaned data, and any work based on it, will be cleared. "
            "This cannot be undone.",
            icon=":material/warning:",
        )
        confirmed = st.checkbox("Replace the active dataset", key=confirm_key)

    st.button(
        "Import dataset" if active is None else "Replace and import",
        type="primary",
        icon=":material/check:",
        disabled=not confirmed,
        key="import.confirm",
        on_click=_confirm_import,
        kwargs={
            "token": token,
            "is_sample": selection.is_sample,
            "expected_active_id": active_id,
            "confirm_key": confirm_key,
        },
    )
    st.caption(
        f"Imports {parsed.row_count:,} rows × {parsed.column_count:,} columns exactly as "
        "previewed. Nothing is imported until you confirm."
    )


def _confirm_import(
    *, token: str, is_sample: bool, expected_active_id: str | None, confirm_key: str
) -> None:
    """Button callback. Runs before the next script run, with the latest widget values."""
    entry = st.session_state.get(CACHE_KEY, {}).get("parsed")
    parsed = entry[1] if entry is not None and entry[0] == token else None
    if not isinstance(parsed, ParsedDataset) or _current_token() != token:
        _flash("error", SETTINGS_CHANGED_MESSAGE)
        return

    active = dataset_manager.get_metadata(st.session_state)
    if (active.dataset_id if active is not None else None) != expected_active_id:
        _flash("error", SETTINGS_CHANGED_MESSAGE)
        return

    try:
        metadata = dataset_manager.import_dataset(
            st.session_state,
            parsed,
            is_sample=is_sample,
            confirm_replace=bool(st.session_state.get(confirm_key, False)),
        )
    except ReplacementNotConfirmedError as error:
        _flash("error", f"{error.message} Nothing was imported.")
        return

    action = "replaced the previous dataset" if active is not None else "is now the active dataset"
    _flash(
        "success",
        f"Imported {components.inline_code(metadata.source_name)}: "
        f"{metadata.row_count:,} rows × {metadata.column_count:,} columns. "
        f"It {action}.",
    )
    # Start the next import from a clean form.
    st.session_state.pop(CACHE_KEY, None)
    st.session_state[UPLOAD_GENERATION_KEY] = st.session_state.get(UPLOAD_GENERATION_KEY, 0) + 1
    st.session_state[SOURCE_KEY] = SOURCE_UPLOAD


# --- Active dataset ------------------------------------------------------------------


def _render_active_dataset(metadata: dataset_manager.DatasetMetadata) -> None:
    versions = dataset_manager.get_versions(st.session_state)
    with st.container(border=True):
        st.badge("Active dataset", icon=":material/dataset:", color=STATUS_BADGE_COLORS["success"])
        label = " · synthetic sample" if metadata.is_sample else ""
        sheet = (
            f" · worksheet {components.inline_code(metadata.options.sheet_name)}"
            if metadata.options.sheet_name is not None
            else ""
        )
        st.markdown(f"{components.inline_code(metadata.source_name)}{label}{sheet}")
        rows, columns, source = st.columns(3)
        rows.metric("Rows", f"{metadata.row_count:,}")
        columns.metric("Columns", f"{metadata.column_count:,}")
        source.metric("Format", metadata.file_type.label)
        st.caption(
            f"Imported {metadata.imported_at:%Y-%m-%d %H:%M} UTC · "
            f"header row {metadata.options.header_row} · "
            f"Original v{versions.original} · Cleaned v{versions.cleaned}"
        )


# --- Feedback ------------------------------------------------------------------------


def _flash(kind: str, message: str) -> None:
    st.session_state[FLASH_KEY] = (kind, message)


def _render_flash() -> None:
    flash = st.session_state.pop(FLASH_KEY, None)
    if flash is None:
        return
    kind, message = flash
    if kind == "success":
        st.success(message, icon=":material/check_circle:")
    else:
        st.error(message, icon=":material/error:")


def _show_error(error: StudioError) -> None:
    st.error(error.message, icon=":material/error:")


# --- Page-local state helpers --------------------------------------------------------


def _uploader_key() -> str:
    return f"import.uploader.{st.session_state.get(UPLOAD_GENERATION_KEY, 0)}"


def _sheet_key(source_id: str) -> str:
    return f"import.sheet.{source_id}"


def _header_key(source_id: str, sheet_name: str | None) -> str:
    """One header-row setting per file and worksheet: layouts differ between worksheets."""
    digest = hashlib.sha256(repr((source_id, sheet_name)).encode()).hexdigest()[:16]
    return f"import.header_row.{digest}"


def _config_token(source_id: str, sheet_name: str | None, header_row: int) -> str:
    return repr((source_id, sheet_name, int(header_row)))


def _current_token() -> str | None:
    """Rebuild the configuration token from the latest widget values."""
    if st.session_state.get(SOURCE_KEY, SOURCE_UPLOAD) == SOURCE_SAMPLE:
        source_id = SAMPLE_SOURCE_ID
    else:
        uploaded = st.session_state.get(_uploader_key())
        if uploaded is None:
            return None
        source_id = f"upload:{uploaded.file_id}"
    sheet_name = st.session_state.get(_sheet_key(source_id))
    return _config_token(
        source_id, sheet_name, st.session_state.get(_header_key(source_id, sheet_name), 1)
    )


def _reset_cache_for(source_id: str) -> None:
    """Keep cached reads for the current source only."""
    cache = st.session_state.get(CACHE_KEY)
    if cache is None or cache.get("source_id") != source_id:
        st.session_state[CACHE_KEY] = {"source_id": source_id}


def _cached(slot: str, key: Any, compute: Callable[[], Any]) -> Any:
    """Return the cached result for ``key`` in a one-entry slot, computing it if needed.

    Expected failures are cached too, so an invalid file is not re-read on every rerun.
    Unexpected failures are logged and reported without a stack trace.
    """
    cache = st.session_state[CACHE_KEY]
    entry = cache.get(slot)
    if entry is None or entry[0] != key:
        try:
            value: Any = compute()
        except StudioError as error:
            value = error
        except Exception as error:  # an unexpected failure must not crash the page
            logger.exception("Unexpected error while reading an import file")
            value = FileReadError(
                "The file could not be read because of an unexpected error. "
                "Check that it is a valid CSV or XLSX file."
            )
            value.__cause__ = error
        entry = cache[slot] = (key, value)
    if isinstance(entry[1], StudioError):
        raise entry[1]
    return entry[1]


def _column_letter(position: int) -> str:
    """Spreadsheet column label for a 1-based position: 1 -> A, 27 -> AA."""
    letters = ""
    while position:
        position, remainder = divmod(position - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


if __name__ == "__main__":
    render()
