"""Quality page (PRODUCT_SPEC.md, section 6; DESIGN_SYSTEM.md, section 12).

Workflow: choose the source (Cleaned by default) and the checks (all six by default),
then click Run Quality Checks. Nothing runs on page entry. Results show three levels:
the Quality Overview, the Check Results, and the Issue Explorer with finding details.

Review actions (Mark as Reviewed, Ignore, Reopen) change review statuses only, through
``state.quality_manager``: never the data, never the score. Actions on several findings
are confirmed first and apply to exactly the findings listed in the confirmation.
Outdated results stay viewable but cannot be reviewed.
"""

import hashlib
import logging
from typing import Final

import numpy as np
import streamlit as st

from core.common.data_types import DatasetSource
from core.common.exceptions import OutdatedResultsError, QualityConfigError
from core.common.quality_types import Freshness, QualityRun, ReviewStatus
from state import dataset_manager, quality_manager, session_manager
from ui import components
from ui import quality as quality_ui
from views import quality_rules

TITLE: Final = "Quality"
ICON: Final = ":material/fact_check:"
URL_PATH: Final = "quality"
DESCRIPTION: Final = "Detect data quality issues and validate the dataset against your own rules."

SOURCE_KEY: Final = "quality.source"
SELECTION_PREFIX: Final = "quality.select"
RUN_KEY: Final = "quality.run"
FLASH_KEY: Final = "quality.flash"
GENERATION_KEY: Final = "quality.selection_generation"
PENDING_KEY: Final = session_manager.dataset_scoped_key("quality.pending")
SELECTION_KEY: Final = session_manager.dataset_scoped_key("quality.selection")
ACTIONS: Final = {
    "Mark as Reviewed": ReviewStatus.REVIEWED,
    "Ignore": ReviewStatus.IGNORED,
    "Reopen": ReviewStatus.OPEN,
}

logger = logging.getLogger(__name__)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    if dataset_manager.get_metadata(st.session_state) is None:
        components.dataset_required(TITLE)
        return
    _render_flash()

    source = components.dataset_source_selector(key=SOURCE_KEY)
    selected = dataset_manager.get_source(st.session_state, source)
    components.source_caption(selected.label, len(selected.data), len(selected.data.columns))
    run = quality_manager.get_run(st.session_state, source)

    with st.expander("Checks to run", expanded=run is None):
        config = quality_ui.check_selection(
            key_prefix=SELECTION_PREFIX,
            column_names=[str(name) for name in selected.data.columns],
            suggest=lambda: quality_manager.key_column_suggestions(st.session_state, source),
        )
    if not config.checks:
        st.caption("Select at least one check to run.")
    if st.button(
        "Run Quality Checks",
        type="primary",
        icon=":material/play_arrow:",
        key=RUN_KEY,
        disabled=not config.checks,
        help="Runs the selected checks on the selected dataset. The data is only read.",
    ):
        run = _run(source, config) or run

    if run is None:
        st.info(
            "No results yet for this dataset. Choose the checks and click **Run Quality "
            "Checks**; checks run only when you ask.",
            icon=":material/info:",
        )
    else:
        _render_automatic_results(run, source, selected)

    # Custom rules are a separate workflow, available with or without automatic results.
    st.divider()
    quality_rules.render(source)


def _render_automatic_results(run: QualityRun, source: DatasetSource, selected) -> None:
    freshness = quality_manager.freshness(st.session_state, run)
    st.subheader("Quality Overview")
    quality_ui.run_header(run, freshness, selected.label)
    quality_ui.overview(run)
    quality_ui.score_explanation(run)
    _render_history(source)

    st.subheader("Check Results")
    quality_ui.check_results(run)

    st.subheader("Issue Explorer")
    _render_explorer(run, freshness, selected.data if freshness is Freshness.CURRENT else None)


def _run(source: DatasetSource, config) -> QualityRun | None:
    try:
        with st.spinner("Running quality checks…"):
            run = quality_manager.run_checks(st.session_state, source, config)
    except QualityConfigError as error:
        st.error(error.message, icon=":material/error:")
        return None
    st.session_state.pop(PENDING_KEY, None)
    return run


def _render_history(source: DatasetSource) -> None:
    earlier = quality_manager.history(st.session_state, source)[1:]
    if not earlier:
        return
    with st.expander(f"Earlier runs this session ({len(earlier)})"):
        st.dataframe(
            {
                "Run at (UTC)": [f"{item.started_at:%H:%M:%S}" for item in earlier],
                "Data": [item.identity.label for item in earlier],
                "Score": [item.score or "–" for item in earlier],
                "Coverage": [item.coverage for item in earlier],
                "Findings": [item.finding_count for item in earlier],
            },
            hide_index=True,
        )
        st.caption("Only the latest run keeps its findings; earlier runs are summaries.")


# --- Issue Explorer ------------------------------------------------------------------


def _render_explorer(run: QualityRun, freshness: Freshness, data) -> None:
    table = run.table
    if table.empty:
        st.markdown("There are no findings to explore.")
        return
    states = quality_manager.review_states(st.session_state, run)
    statuses = np.array([state.status.value for state in states], dtype=object)
    changed = np.array([state.changed_since_review for state in states], dtype=bool)

    prefix = f"quality.{run.run_id}"
    search = st.text_input(
        "Search findings",
        key=f"{prefix}.search",
        placeholder="Search titles, columns, and checks",
    )
    first, second, third, fourth = st.columns(4)
    checks = first.multiselect("Check", sorted(set(table["check"])), key=f"{prefix}.checks")
    severities = second.multiselect("Severity", ["Issue", "Review"], key=f"{prefix}.severity")
    columns = third.multiselect(
        "Column", quality_ui.finding_columns(table), key=f"{prefix}.columns"
    )
    review = fourth.multiselect(
        "Review status", [status.value for status in ReviewStatus], key=f"{prefix}.review"
    )
    positions = quality_ui.filter_findings(
        table,
        statuses,
        search=search,
        checks=checks,
        severities=severities,
        columns=columns,
        review=review,
    )
    signature = hashlib.sha256(
        repr((search, checks, severities, columns, review)).encode()
    ).hexdigest()[:12]

    matching_ids = table["finding_id"].iloc[positions].tolist()
    selection = _current_selection(run, freshness, matching_ids)

    total = len(positions)
    pages = quality_ui.page_count(total, quality_ui.FINDINGS_PER_PAGE)
    page = 1
    if pages > 1:
        page = int(
            st.number_input(
                f"Page (of {pages:,})",
                min_value=1,
                max_value=pages,
                step=1,
                key=f"{prefix}.page.{signature}",
            )
        )
    start, end = quality_ui.page_bounds(total, page, quality_ui.FINDINGS_PER_PAGE)
    if total == 0:
        st.caption(f"No findings match the filters (of {len(table):,} findings).")
        return
    st.caption(
        f"Showing {start + 1:,}–{end:,} of {total:,} matching findings "
        f"({len(table):,} in total). Filters and search apply to all findings."
    )
    page_positions = positions[start:end]
    page_ids = table["finding_id"].iloc[page_positions].tolist()
    shown = quality_ui.explorer_table(
        table.iloc[page_positions],
        statuses[page_positions],
        changed[page_positions],
        selected=selection,
    )
    # The editor only displays the selection; the selection itself lives in session
    # state (see _current_selection). The key changes whenever the rows shown change
    # (filters, page) or the selection is reset, so an edit made on one set of rows is
    # never applied to another.
    generation = st.session_state.get(GENERATION_KEY, 0)
    edited = st.data_editor(
        shown,
        key=f"{prefix}.select.{signature}.{page}.{generation}",
        hide_index=True,
        height=quality_ui.explorer_height(len(shown)),
        disabled=["Severity", "Check", "Columns", "Finding", "Rows", "Cells", "Status"],
        column_config=quality_ui.explorer_column_config(shown),
    )
    if freshness is Freshness.CURRENT:
        selection = quality_ui.merge_selection(
            selection, page_ids, edited["Select"].to_numpy(dtype=bool).tolist()
        )
        _store_selection(run, selection)
    _render_selection_controls(run, freshness, selection, page_ids)
    _render_actions(run, freshness, signature, sorted(selection), matching_ids)
    _render_inspector(run, freshness, data, page_positions, statuses, changed)


# --- Selection -----------------------------------------------------------------------


def _current_selection(
    run: QualityRun, freshness: Freshness, matching_ids: list[str]
) -> frozenset[str]:
    """The stored selection for this run, limited to the findings matching the filters.

    A selection belongs to one run: a new run, another source, or a dataset replacement
    (dataset-scoped key) starts empty. Outdated results have no selection. Selected
    findings hidden by a filter change are deselected, with a note.
    """
    stored = st.session_state.get(SELECTION_KEY)
    if stored is None or stored["run_id"] != run.run_id or freshness is Freshness.OUTDATED:
        if stored is not None:
            st.session_state.pop(SELECTION_KEY, None)
        return frozenset()
    selection, dropped = quality_ui.prune_selection(stored["ids"], matching_ids)
    if dropped:
        _store_selection(run, selection)
        if dropped == 1:
            message = "1 selected finding was deselected because it no longer matches"
        else:
            message = f"{dropped:,} selected findings were deselected because they no longer match"
        st.caption(f"{message} the filters.")
    return selection


def _store_selection(run: QualityRun, selection: frozenset[str]) -> None:
    st.session_state[SELECTION_KEY] = {"run_id": run.run_id, "ids": frozenset(selection)}


def _set_selection(run_id: str, ids: frozenset[str]) -> None:
    """Replace the selection (button callback) and redraw the editor from it."""
    st.session_state[SELECTION_KEY] = {"run_id": run_id, "ids": frozenset(ids)}
    st.session_state[GENERATION_KEY] = st.session_state.get(GENERATION_KEY, 0) + 1


def _render_selection_controls(
    run: QualityRun, freshness: Freshness, selection: frozenset[str], page_ids: list[str]
) -> None:
    on_page = len(selection.intersection(page_ids))
    count = len(selection)
    text = f"{count:,} selected"
    if count != on_page:
        text += f" ({on_page:,} on this page, {count - on_page:,} on other pages)"
    controls = st.container(horizontal=True, gap="small", vertical_alignment="center")
    controls.caption(text)
    outdated = freshness is Freshness.OUTDATED
    controls.button(
        "Select all on this page",
        key=f"quality.{run.run_id}.select_page",
        disabled=outdated or on_page == len(page_ids),
        on_click=_set_selection,
        args=(run.run_id, selection | set(page_ids)),
    )
    controls.button(
        "Clear selection",
        key=f"quality.{run.run_id}.select_none",
        disabled=outdated or not selection,
        on_click=_set_selection,
        args=(run.run_id, frozenset()),
    )


def _render_actions(
    run: QualityRun,
    freshness: Freshness,
    signature: str,
    selected_ids: list[str],
    matching_ids: list[str],
) -> None:
    outdated = freshness is Freshness.OUTDATED
    action_column, selected_column, all_column = st.columns([2, 2, 2], vertical_alignment="bottom")
    action = action_column.selectbox(
        "Review action", list(ACTIONS), key=f"quality.{run.run_id}.action"
    )
    if selected_column.button(
        f"Apply to {len(selected_ids):,} selected",
        disabled=outdated or not selected_ids,
        key=f"quality.{run.run_id}.apply_selected",
    ):
        _request(run, action, selected_ids, "selected", signature)
    if all_column.button(
        f"Apply to all {len(matching_ids):,} matching",
        disabled=outdated or not matching_ids,
        key=f"quality.{run.run_id}.apply_matching",
    ):
        _request(run, action, matching_ids, "matching", signature)
    if outdated:
        st.caption("Review actions are unavailable for outdated results.")
    else:
        st.caption("Review statuses never change the data or the Quality Score.")
    _render_pending(run, freshness, signature, selected_ids)


def _request(
    run: QualityRun, action: str, finding_ids: list[str], scope: str, signature: str
) -> None:
    st.session_state[PENDING_KEY] = {
        "run_id": run.run_id,
        "action": action,
        "ids": tuple(finding_ids),
        "scope": scope,
        "signature": signature,
    }


def _render_pending(
    run: QualityRun, freshness: Freshness, signature: str, selected_ids: list[str]
) -> None:
    """The confirmation of a pending bulk action, valid only while nothing it lists changed.

    It is dropped when the run changes or becomes Outdated, when the filters change, or,
    for selected findings, when the selection changes: Confirm always applies to exactly
    the findings the visible confirmation counts, all of them in the current list.
    """
    pending = st.session_state.get(PENDING_KEY)
    if pending is None:
        return
    if pending["run_id"] != run.run_id or freshness is Freshness.OUTDATED:
        st.session_state.pop(PENDING_KEY, None)
        return
    if pending["signature"] != signature or (
        pending["scope"] == "selected" and set(pending["ids"]) != set(selected_ids)
    ):
        st.session_state.pop(PENDING_KEY, None)
        st.caption(
            "The pending review action was cancelled because the filters or the selection "
            "changed. Choose the findings and apply the action again."
        )
        return
    count = len(pending["ids"])
    noun = "finding" if count == 1 else "findings"
    st.warning(
        f"**{pending['action']}: {count:,} {pending['scope']} {noun}?** Exactly these "
        f"{count:,} {noun} will change. The data and the Quality Score are not affected.",
        icon=":material/help:",
    )
    confirm, cancel = st.columns(2)
    if confirm.button("Confirm", type="primary", key="quality.pending.confirm"):
        _apply(run, pending["ids"], ACTIONS[pending["action"]])
        st.session_state.pop(PENDING_KEY, None)
        st.session_state.pop(SELECTION_KEY, None)  # a confirmed bulk action ends the selection
        st.rerun()
    if cancel.button("Cancel", key="quality.pending.cancel"):
        st.session_state.pop(PENDING_KEY, None)
        st.rerun()


def _apply(run: QualityRun, finding_ids, status: ReviewStatus) -> None:
    try:
        count = quality_manager.set_review_status(st.session_state, run, finding_ids, status)
    except OutdatedResultsError as error:
        st.session_state[FLASH_KEY] = ("error", error.message)
        return
    noun = "finding" if count == 1 else "findings"
    st.session_state[FLASH_KEY] = ("success", f"{count:,} {noun} set to {status.value}.")
    st.session_state[GENERATION_KEY] = st.session_state.get(GENERATION_KEY, 0) + 1


def _render_inspector(
    run: QualityRun,
    freshness: Freshness,
    data,
    page_positions: np.ndarray,
    statuses: np.ndarray,
    changed: np.ndarray,
) -> None:
    st.markdown("**Inspect a finding**")
    position = st.selectbox(
        "Finding on this page",
        options=[int(p) for p in page_positions],
        index=None,
        format_func=lambda p: run.findings[p].finding.title,
        placeholder="Choose a finding to see its details and rows",
        key=f"quality.{run.run_id}.inspect",
    )
    if position is None or position not in set(page_positions.tolist()):
        return
    tracked = run.findings[position]
    with st.container(border=True):
        quality_ui.finding_details(
            tracked,
            ReviewStatus(statuses[position]),
            bool(changed[position]),
            total_rows=run.row_count,
        )
        quality_ui.suggested_handling(tracked.finding)
        blocked = freshness is Freshness.OUTDATED or tracked.ambiguous
        buttons = st.container(horizontal=True, gap="small")
        for label, status in ACTIONS.items():
            if buttons.button(
                label,
                key=f"quality.{run.run_id}.single.{status.value}",
                disabled=blocked or statuses[position] == status.value,
            ):
                _apply(run, [tracked.finding_id], status)
                st.rerun()
        st.divider()
        quality_ui.row_context(
            data, tracked.finding, freshness, page_key=f"quality.{run.run_id}.rows.{position}"
        )


def _render_flash() -> None:
    flash = st.session_state.pop(FLASH_KEY, None)
    if flash is None:
        return
    kind, message = flash
    if kind == "success":
        st.success(message, icon=":material/check_circle:")
    else:
        st.error(message, icon=":material/error:")


if __name__ == "__main__":
    render()
