"""Export page: the Export Center (PRODUCT_SPEC.md, section 10; Phase 6).

Four sections, in this order (Milestone 6.4), each with what it holds or an empty state
that says what to do:

1. Datasets: Original and Cleaned (with their versions) and, once built, the Enriched
   workspace (Milestone 6.1).
2. Saved analysis tables, filtered data included once saved (Milestone 6.1).
3. Saved charts: their chart data and a PNG image drawn on the server from that data and
   the saved settings, never recalculated (Milestones 6.1 and 6.2).
4. The data quality report as a PDF, with any of its seven sections and what each will
   contain (Milestone 6.3).

Temporary analysis results are not listed: they are exported from the Analysis page
(Quick export) or saved first. In each section one item is chosen; its card shows its
name, what it is or was computed from, its size, when it was saved, and its freshness
with every reason, and offers its downloads. Only the chosen item is checked and offered,
so nothing is checked or built for the others. Files are built when a button is clicked,
from the snapshot shown (``state.export_manager``); an export that would be refused is
not offered, and the reason is shown. Outdated items are exported as they are, with a
warning, and their file names end with "(Outdated)". Saved tables and charts can be
searched and filtered once a section holds more than a few.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.exceptions import AnalysisError, ExportError, NoActiveDatasetError
from core.common.report_types import ALL_SECTIONS, ReportSection
from core.exporting.pdf_report import PDF_MIME
from state import dataset_manager, export_manager, session_manager
from state.export_manager import ExportItem
from ui import analysis as analysis_ui
from ui import components
from ui import visualizations as charts_ui
from ui.styles import STATUS_BADGE_COLORS
from views import analysis_outputs

TITLE: Final = "Export"
ICON: Final = ":material/download:"
URL_PATH: Final = "export"
DESCRIPTION: Final = "Download datasets, saved results, charts, and the quality report."
KEY_PREFIX: Final = "export"
ALL: Final = "All"
FRESHNESS: Final = (ALL, "Current", "Outdated")
SEARCH_FROM: Final = 6  # search and filters once a section holds more items than this - 1
DATASET_KINDS: Final = ("Dataset", "Enriched data")


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    store = st.session_state
    if not session_manager.has_active_dataset(store):
        components.dataset_required(TITLE)
        return
    key = f"{KEY_PREFIX}.{dataset_manager.get_metadata(store).dataset_id}"
    items = export_manager.list_exports(store)  # no data is copied
    datasets = [i for i in items if i.kind in DATASET_KINDS]
    tables = [i for i in items if i.kind == "Saved table"]
    charts = [i for i in items if i.kind == "Chart data"]
    st.caption(
        f"{len(datasets):,} {_plural(len(datasets), 'dataset')} · {len(tables):,} saved "
        f"{_plural(len(tables), 'table')} · {len(charts):,} saved "
        f"{_plural(len(charts), 'chart')} · the quality report. Every file holds the whole "
        "dataset or saved result, not a preview, and is built when you click its button."
    )
    _render_datasets(store, f"{key}.datasets", datasets)
    _render_saved(
        store,
        f"{key}.tables",
        tables,
        title="Saved analysis tables",
        what="saved tables",
        caption="Tables saved on the Analysis page, filtered data included, exactly as saved.",
        empty=(
            "No saved tables yet. On the Analysis page, run a work area (Filters & "
            "Sorting, Group By & Aggregations, Calculated Columns, Trend Analysis) and "
            "choose **Save as table**; temporary results are exported there with Quick "
            "export."
        ),
    )
    _render_saved(
        store,
        f"{key}.charts",
        charts,
        title="Saved charts",
        what="saved charts",
        caption="Each saved chart's data (CSV or XLSX) and its image (PNG), as saved.",
        empty=(
            "No saved charts yet. On the Analysis page, generate a chart under "
            "Visualizations and save it with **Save as table** below the chart."
        ),
    )
    _render_report(store, f"{key}.report")


def _plural(count: int, word: str) -> str:
    return word if count == 1 else word + "s"


# --- Sections --------------------------------------------------------------------------


def _render_datasets(store, key: str, datasets: Sequence[ExportItem]) -> None:
    st.subheader("Datasets")
    st.caption("Original as imported, the current Cleaned version, and the Enriched workspace.")
    st.dataframe(_overview(datasets, saved="Built (UTC)"), hide_index=True)
    if not any(item.kind == "Enriched data" for item in datasets):
        st.caption(
            "Enriched: not built yet. Add calculated columns on the Analysis page "
            "(Calculated Columns) to create it."
        )
    chosen = _choose(key, datasets, label="Dataset to export", horizontal=True)
    _render_card(store, key, chosen)


def _render_saved(
    store,
    key: str,
    items: Sequence[ExportItem],
    *,
    title: str,
    what: str,
    caption: str,
    empty: str,
) -> None:
    st.subheader(title)
    st.caption(caption)
    if not items:
        _empty(f"No {what}", empty)
        return
    shown = _filter(key, items) if len(items) >= SEARCH_FROM else list(items)
    st.dataframe(_overview(shown, saved="Saved (UTC)"), hide_index=True)
    if len(shown) < len(items):
        st.caption(f"{len(shown):,} of {len(items):,} {what} shown.")
    if not shown:
        st.caption(f"No {what} match the search and filter.")
        return
    _render_card(store, key, _choose(key, shown, label="Export"))


def _empty(badge: str, message: str) -> None:
    """An empty state: what is missing, and what to do next (DESIGN_SYSTEM, section 11)."""
    with st.container(border=True):
        st.badge(badge, icon=":material/inventory_2:", color=STATUS_BADGE_COLORS["neutral"])
        st.markdown(message)


def _filter(key: str, items: Sequence[ExportItem]) -> list[ExportItem]:
    search, freshness = st.columns([3, 1])
    text = search.text_input(
        "Search by name", key=f"{key}.search", placeholder="Part of a name, any case"
    )
    chosen = freshness.selectbox("Freshness", FRESHNESS, key=f"{key}.freshness")
    needle = text.strip().casefold()
    return [
        item
        for item in items
        if needle in _title(item).casefold()
        and (chosen == ALL or item.freshness.freshness.value == chosen)
    ]


def _overview(items: Sequence[ExportItem], *, saved: str) -> pd.DataFrame:
    return pd.DataFrame(
        [
            (
                _title(item),
                item.source,
                f"{item.rows:,} × {item.columns:,}",
                item.freshness.freshness.value,
                "" if item.saved_at is None else f"{item.saved_at:%Y-%m-%d %H:%M}",
            )
            for item in items
        ],
        columns=["Name", "Source", "Rows × columns", "Freshness", saved],
    )


def _title(item: ExportItem) -> str:
    return item.artifact_name or item.name


def _choose(
    key: str, items: Sequence[ExportItem], *, label: str, horizontal: bool = False
) -> ExportItem:
    """One item of the section (the first, until another is chosen or it is gone)."""
    keys = [item.key for item in items]
    titles = {item.key: _title(item) for item in items}
    choice_key = f"{key}.choice"
    if st.session_state.get(choice_key) not in keys:
        st.session_state[choice_key] = keys[0]
    if horizontal:
        chosen = st.radio(label, keys, format_func=titles.get, key=choice_key, horizontal=True)
    else:
        chosen = st.selectbox(label, keys, format_func=titles.get, key=choice_key)
    return next(item for item in items if item.key == chosen)


def _render_card(store, key: str, item: ExportItem) -> None:
    with st.container(border=True):
        st.markdown(f"**{components.literal(_title(item))}** · {item.kind}")
        saved = "" if item.saved_at is None else f" · saved {item.saved_at:%Y-%m-%d %H:%M} UTC"
        st.caption(
            f"{components.literal(item.source)} · {item.rows:,} rows × {item.columns:,} "
            f"columns{saved}"
        )
        analysis_ui.freshness_badge(item.freshness)
        if not item.freshness.is_current:
            analysis_ui.outdated_warning(item.freshness, what="This item")
            st.caption(
                "The files contain it exactly as it was saved, and their names end with "
                "“(Outdated)”."
            )
        if item.image_name is not None:
            st.markdown("**Chart data**")
        analysis_outputs.render_downloads(store, f"{key}.item", item.key)
        if item.image_name is not None:
            _render_image(store, key, item)


def _render_image(store, key: str, item: ExportItem) -> None:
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
    """The PDF quality report: its sections and their contents, notes, and its button."""
    st.subheader("Data quality report")
    st.caption(
        "A PDF describing the dataset and its quality: names, counts, and rates only, never "
        "data rows or cell values. It describes the data as it is when this page was shown."
    )
    try:
        inputs = export_manager.report_inputs(store)  # one consistent snapshot, not copied
    except (AnalysisError, ExportError, NoActiveDatasetError) as error:
        st.caption(components.literal(str(error)))
        return
    sections = st.multiselect(
        "Sections",
        ALL_SECTIONS,
        default=list(ALL_SECTIONS),
        format_func=lambda section: f"{section.number}. {ReportSection(section).label}",
        key=f"{key}.sections",
        help="The report keeps this order whatever order you choose them in.",
    )
    chosen = set(sections)
    st.dataframe(
        pd.DataFrame(
            [
                (f"{s.number}. {s.label}", "Yes" if s in chosen else "No", contents)
                for s, contents in export_manager.report_contents(inputs)
            ],
            columns=["Section", "Included", "What it will contain"],
        ),
        hide_index=True,
    )
    build = None
    try:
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
        key=f"{key}.download",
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
