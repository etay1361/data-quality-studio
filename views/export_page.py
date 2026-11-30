"""Export page (PRODUCT_SPEC.md, section 10; Phase 6).

Milestone 6.1 (tabular export): every managed dataset and saved artifact that holds a
table (Original, Cleaned, the Enriched workspace, saved tables, filtered data once saved,
and the chart data of saved charts) as CSV or XLSX, complete, never a preview. Temporary
analysis results are not listed: they are exported from the Analysis page (quick export)
or saved first. Items can be searched and filtered; the chosen one shows what it is,
its size, and its freshness with every reason, and offers its downloads. Files are built
when a button is clicked from the snapshot shown (``state.export_manager``); an export
that would be refused is not offered, and the reason is shown. Outdated items are
exported as they are, with a warning, and their file names end with "(Outdated)".

Milestone 6.2: saved charts also offer a PNG image, drawn on the server with Kaleido
from their saved chart data and settings (``core.exporting.chart_export``), never
recalculated; where Kaleido or a browser is missing, it is not offered and the reason is
shown.

Milestone 6.3: the PDF quality report, with any of its seven sections (all by default).
Everything it describes is taken together when the page runs
(``export_manager.report_inputs``), and the PDF is built from that snapshot when the
button is clicked, never from the session; the page says what the report will label
(Outdated or missing runs, text it cannot print as is) before it is downloaded.
"""

from typing import Final

import pandas as pd
import streamlit as st

from core.common.exceptions import AnalysisError, ExportError
from core.common.report_types import ALL_SECTIONS, ReportSection
from core.exporting.pdf_report import PDF_MIME
from state import dataset_manager, export_manager, session_manager
from ui import analysis as analysis_ui
from ui import components
from ui import visualizations as charts_ui
from views import analysis_outputs

TITLE: Final = "Export"
ICON: Final = ":material/download:"
URL_PATH: Final = "export"
DESCRIPTION: Final = "Download datasets, saved results, charts, and the quality report."
KEY_PREFIX: Final = "export"
ALL: Final = "All"
KINDS: Final = (ALL, "Dataset", "Enriched data", "Saved table", "Chart data")
FRESHNESS: Final = (ALL, "Current", "Outdated")


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    store = st.session_state
    if not session_manager.has_active_dataset(store):
        components.dataset_required(TITLE)
        return
    key = f"{KEY_PREFIX}.{dataset_manager.get_metadata(store).dataset_id}"
    st.subheader("Datasets and saved tables")
    st.caption(
        "Every file holds the whole dataset or saved result, not a preview, with every "
        "column. Temporary analysis results appear here once saved; until then, use Quick "
        "export on the Analysis page."
    )
    items = export_manager.list_exports(store)  # no data is copied
    shown = _render_filters(key, items)
    st.dataframe(_overview(shown), hide_index=True)
    st.caption(f"{len(shown):,} of {len(items):,} exportable items shown.")
    if shown:
        _render_item(store, key, shown)
    _render_report(store, key)


def _render_filters(key: str, items) -> list:
    search, kind, freshness = st.columns([3, 1, 1])
    text = search.text_input(
        "Search by name", key=f"{key}.search", placeholder="Part of a name, any case"
    )
    chosen_kind = kind.selectbox("Type", KINDS, key=f"{key}.kind")
    chosen_freshness = freshness.selectbox("Freshness", FRESHNESS, key=f"{key}.freshness")
    needle = text.strip().casefold()
    return [
        item
        for item in items
        if needle in item.name.casefold()
        and (chosen_kind == ALL or item.kind == chosen_kind)
        and (chosen_freshness == ALL or item.freshness.freshness.value == chosen_freshness)
    ]


def _overview(items) -> pd.DataFrame:
    return pd.DataFrame(
        [
            (
                item.name,
                item.kind,
                item.source,
                f"{item.rows:,} × {item.columns:,}",
                item.freshness.freshness.value,
                "" if item.saved_at is None else f"{item.saved_at:%Y-%m-%d %H:%M}",
            )
            for item in items
        ],
        columns=["Name", "Type", "Source", "Rows × columns", "Freshness", "Saved (UTC)"],
    )


def _render_item(store, key: str, shown) -> None:
    keys = [item.key for item in shown]
    labels = {item.key: f"{item.name} ({item.kind.lower()})" for item in shown}
    choice_key = f"{key}.choice"
    if st.session_state.get(choice_key) not in keys:
        st.session_state[choice_key] = keys[0]
    chosen = st.selectbox("Export", keys, format_func=labels.get, key=choice_key)
    item = next(i for i in shown if i.key == chosen)
    with st.container(border=True):
        st.markdown(f"**{components.literal(item.name)}** · {item.kind}")
        st.caption(
            f"{components.literal(item.source)} · {item.rows:,} rows × {item.columns:,} columns"
        )
        analysis_ui.freshness_badge(item.freshness)
        if not item.freshness.is_current:
            analysis_ui.outdated_warning(item.freshness, what="This item")
            st.caption(
                "The files contain it exactly as it was saved, and their names end with "
                "“(Outdated)”."
            )
        analysis_outputs.render_downloads(store, f"{key}.item", item.key)
        if item.image_name is not None:
            _render_image(store, key, item)


def _render_image(store, key: str, item) -> None:
    """A saved chart's PNG, drawn on the server from its saved data and settings."""
    st.markdown("**Chart image**")
    build = None
    try:
        checked = export_manager.png_check(store, item.key)
        if not checked.problems:
            build = export_manager.png_downloader(store, item.key, charts_ui.export_figure)
    except (AnalysisError, ExportError) as error:
        st.caption(components.literal(str(error)))
        return
    st.download_button(
        "Download PNG",
        data=build if build is not None else b"",
        file_name=checked.preflight.file_name,
        mime=checked.preflight.mime,
        key=f"{key}.item.download.png",
        icon=":material/image:",
        disabled=build is None,
        on_click="ignore",  # no rerun: the image is drawn from what is shown now
        help="Draws the image on the server when you click (a few seconds) and downloads it.",
    )
    if checked.problems:
        st.caption("PNG is not available: " + components.literal(" ".join(checked.problems)))
    else:
        analysis_ui.export_notes(checked.preflight.notes)


def _render_report(store, key: str) -> None:
    """The PDF quality report: its sections, what it will say about itself, its button."""
    st.subheader("Quality report")
    st.caption(
        "A PDF describing the dataset and its quality: names, counts, and rates only, never "
        "data rows or cell values. It describes the data as it is when this page was shown."
    )
    sections = st.multiselect(
        "Sections",
        ALL_SECTIONS,
        default=list(ALL_SECTIONS),
        format_func=lambda section: f"{section.number}. {ReportSection(section).label}",
        key=f"{key}.report.sections",
        help="The report keeps this order whatever order you choose them in.",
    )
    build = None
    try:
        inputs = export_manager.report_inputs(store)  # one consistent snapshot, not copied
        checked = export_manager.report_check(inputs, sections)
        if not checked.problems:
            build = export_manager.report_downloader(inputs, sections)
    except (AnalysisError, ExportError) as error:
        st.caption(components.literal(str(error)))
        return
    st.download_button(
        "Download PDF",
        data=build if build is not None else b"",
        file_name=checked.file_name,
        mime=PDF_MIME,
        key=f"{key}.report.download",
        icon=":material/picture_as_pdf:",
        disabled=build is None,
        on_click="ignore",  # no rerun: the report is built from what is shown now
        help="Builds the report on the server when you click and downloads it.",
    )
    if checked.problems:
        st.caption("The report cannot be made: " + components.literal(" ".join(checked.problems)))
    else:
        analysis_ui.export_notes(checked.notes)


if __name__ == "__main__":
    render()
