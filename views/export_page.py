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

Chart images (PNG) and the PDF quality report follow in later Phase 6 milestones.
"""

from typing import Final

import pandas as pd
import streamlit as st

from state import dataset_manager, export_manager, session_manager
from ui import analysis as analysis_ui
from ui import components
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
    st.subheader("Charts and report")
    components.not_yet_available(
        feature="Chart images (PNG) and the PDF quality report",
        phase=6,
        explanation="Saved charts' data can be exported above. Chart images can already be "
        "downloaded from each chart on the Analysis page; the Export page will offer them "
        "and the PDF quality report in the next milestones.",
    )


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


if __name__ == "__main__":
    render()
