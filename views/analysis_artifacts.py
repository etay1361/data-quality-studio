"""Saved results of the Analysis page: one place to manage saved tables and charts
(PRODUCT_SPEC.md, section 9; Milestone 5.7).

The analysis memory estimate (with the budget), then every saved result with search
and filters (type, freshness, work area). One chosen result shows its metadata, its
freshness with every reason, what it was computed from (each dependency as recorded,
and what it is now: renamed, deleted, or rebuilt), its steps, and what uses it
(transitively). Tables show their historical snapshot (paged); charts are drawn again
from their saved chart data and settings. Both export as CSV or XLSX (charts also as PNG
from the figure, in the browser).

Rename keeps the result's identity, snapshot, and lineage; names stay unique ignoring
case. Delete asks first, naming every saved result, temporary result, and the Enriched
workspace that depends on it and the memory it frees; only that result is removed, and
its dependents keep their snapshots and become Outdated. After a change the page is drawn
again, so the source selector and every work area see it at once.
"""

import logging
from typing import Final

import streamlit as st

from core.common.analysis_types import ArtifactKind, SourceRef, WorkArea
from core.common.chart_types import ChartConfig
from core.common.exceptions import AnalysisError
from state import session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer
from views import analysis_outputs, analysis_visualizations

PENDING_KEY: Final = session_manager.dataset_scoped_key("analysis.artifacts.pending")
MESSAGE_KEY: Final = session_manager.dataset_scoped_key("analysis.artifacts.message")
EXPORT_KEY: Final = session_manager.dataset_scoped_key("analysis.artifacts.export")
POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.artifacts.first_row")
ALL: Final = "All"
KINDS: Final = {ALL: None, "Tables": ArtifactKind.TABLE, "Charts": ArtifactKind.CHART}
FRESHNESS: Final = (ALL, "Current", "Outdated")

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.artifacts"
    message = store.pop(MESSAGE_KEY, None)  # the message of the change just made, once
    if message:
        st.success(components.literal(message), icon=":material/check_circle:")
    analysis_ui.memory_usage(workspace_manager.get_usage(store))
    artifacts = workspace_manager.list_artifact_summaries(store)  # no data is copied
    statuses = {a.artifact_id: workspace_manager.freshness(store, a.provenance) for a in artifacts}
    if not artifacts:
        analysis_ui.saved_results((), (), ())
        return
    shown = _render_filters(base, artifacts, statuses)
    analysis_ui.saved_results(
        shown,
        [statuses[a.artifact_id] for a in shown],
        [workspace_manager.provenance_label(a.provenance) for a in shown],
    )
    st.caption(f"{len(shown):,} of {len(artifacts):,} saved results shown.")
    if not shown:
        return
    ids = [a.artifact_id for a in shown]
    names = {a.artifact_id: f"{a.name} ({a.kind.value})" for a in shown}
    choice_key = f"{base}.choice"
    if st.session_state.get(choice_key) not in ids:
        st.session_state[choice_key] = ids[0]
    chosen = st.selectbox("Saved result", ids, format_func=names.get, key=choice_key)
    summary = next(a for a in shown if a.artifact_id == chosen)
    with st.container(border=True):
        _render_details(store, summary, statuses[chosen])
        _render_actions(store, base, summary, selected)
        _render_content(store, base, summary, statuses[chosen])


# --- Overview ------------------------------------------------------------------------


def _render_filters(base: str, artifacts, statuses) -> list:
    search, kind, freshness, area = st.columns([3, 1, 1, 2])
    text = search.text_input(
        "Search by name", key=f"{base}.search", placeholder="Part of a name, any case"
    )
    chosen_kind = KINDS[kind.selectbox("Type", tuple(KINDS), key=f"{base}.kind")]
    chosen_freshness = freshness.selectbox("Freshness", FRESHNESS, key=f"{base}.freshness")
    areas = (ALL, *(a.label for a in WorkArea))
    chosen_area = area.selectbox("Work area", areas, key=f"{base}.area")
    needle = text.strip().casefold()
    return [
        a
        for a in artifacts
        if needle in a.name.casefold()
        and (chosen_kind is None or a.kind is chosen_kind)
        and (chosen_freshness == ALL or statuses[a.artifact_id].freshness.value == chosen_freshness)
        and (chosen_area == ALL or a.area.label == chosen_area)
    ]


def _render_details(store, summary, status) -> None:
    kind = "Chart" if summary.kind is ArtifactKind.CHART else "Table"
    st.markdown(f"**{components.literal(summary.name)}** · {kind} · {summary.area.label}")
    st.caption(
        f"Saved {summary.created_at:%Y-%m-%d %H:%M} UTC · {summary.rows:,} rows × "
        f"{summary.columns:,} columns · ID {summary.artifact_id[:8]}"
    )
    analysis_ui.freshness_badge(status)
    analysis_ui.outdated_warning(status, what="This saved result")
    provenance = summary.provenance
    lines = [
        f"- {components.literal(workspace_manager.dependency_label(store, d))}"
        for d in provenance.dependencies
    ]
    steps = " → ".join(step.area.label for step in provenance.steps) or "none"
    st.markdown(
        "Computed from:\n\n"
        + "\n".join(lines)
        + f"\n\nSteps after that input: {components.literal(steps)}"
    )
    users = workspace_manager.artifact_users(store, summary.artifact_id)
    st.caption(_users_text(users))


def _users_text(users) -> str:
    parts = [f"the saved {components.literal(name)}" for _, name in users.artifacts]
    parts += [f"the {components.literal(label)} result" for label in users.results]
    if users.enriched:
        parts.append("the Enriched workspace")
    if not parts:
        return "Nothing depends on it."
    return "Used by (directly or through others): " + "; ".join(parts) + "."


# --- Rename and delete ---------------------------------------------------------------


def _render_actions(store, base: str, summary, selected: SourceRef) -> None:
    name_cell, rename_cell, delete_cell = st.columns([3, 1, 1])
    new_name = name_cell.text_input(
        "New name",
        key=f"{base}.rename.{summary.artifact_id}",
        max_chars=workspace_manager.MAX_NAME_LENGTH,
        placeholder=summary.name,
    )
    if rename_cell.button("Rename", key=f"{base}.rename_button", disabled=not new_name.strip()):
        try:
            renamed = workspace_manager.rename_artifact(store, summary.artifact_id, new_name)
        except AnalysisError as error:
            st.error(components.literal(str(error)), icon=":material/error:")
        except Exception:  # an unexpected failure must not crash the page or change state
            logger.exception("Renaming saved result %s failed", summary.artifact_id)
            st.error("The saved result was not renamed: an unexpected error occurred.")
        else:
            st.session_state.pop(f"{base}.rename.{summary.artifact_id}", None)
            _done(
                store,
                f"Renamed “{summary.name}” to “{renamed.name}”. Its identity, data, and "
                "history are unchanged.",
            )
    delete_cell.button(
        "Delete",
        icon=":material/delete:",
        key=f"{base}.delete",
        on_click=_ask,
        args=(store, summary.artifact_id),
        help="Asks first, naming everything that depends on it.",
    )
    if store.get(PENDING_KEY) == summary.artifact_id:
        _confirm_delete(store, base, summary, selected)


def _ask(store, artifact_id: str) -> None:
    store[PENDING_KEY] = artifact_id


def _cancel(store) -> None:
    store.pop(PENDING_KEY, None)


def _confirm_delete(store, base: str, summary, selected: SourceRef) -> None:
    impact = workspace_manager.deletion_impact(store, summary.artifact_id)
    users = impact.users
    if users.artifacts or users.results or users.enriched:
        dependents = (
            _users_text(users).replace("Used by (directly or through others): ", "")
            + " They are not deleted, recomputed, or relinked: they keep their snapshots and "
            "become Outdated."
        )
    else:
        dependents = "Nothing depends on it."
    freed = (
        f"Frees about {components.format_file_size(impact.freed_bytes)} of analysis memory."
        if impact.freed_bytes
        else "Frees no analysis memory: its data is shared with another result."
    )
    chosen = (
        " It is the page's selected source now, which will go back to Cleaned."
        if selected == SourceRef.saved_table(summary.artifact_id)
        else ""
    )
    with st.container(border=True):
        st.warning(
            f"Delete “{components.literal(summary.name)}”? This cannot be undone. "
            f"Affected: {dependents} {freed}{chosen}",
            icon=":material/warning:",
        )
        yes, no = st.columns(2)
        if yes.button("Delete", type="primary", key=f"{base}.delete_yes"):
            try:
                name = workspace_manager.delete_artifact(store, summary.artifact_id)
            except AnalysisError as error:
                st.error(components.literal(str(error)), icon=":material/error:")
            except Exception:  # an unexpected failure must not crash the page or change state
                logger.exception("Deleting saved result %s failed", summary.artifact_id)
                st.error("The saved result was not deleted: an unexpected error occurred.")
            else:
                store.pop(EXPORT_KEY, None)
                _done(store, f"Deleted “{name}”.")
        no.button("Cancel", key=f"{base}.delete_no", on_click=_cancel, args=(store,))


def _done(store, message: str) -> None:
    store[MESSAGE_KEY] = message
    store.pop(PENDING_KEY, None)
    st.rerun()  # the source selector and the work areas see the change at once


# --- Snapshot ------------------------------------------------------------------------


def _render_content(store, base: str, summary, status) -> None:
    artifact_id = summary.artifact_id
    if summary.kind is ArtifactKind.CHART:
        artifact = workspace_manager.get_artifact(store, artifact_id)  # chart data is small
        config = ChartConfig.from_config(artifact.config["settings"])
        st.caption("Drawn from its saved chart data and settings, never recalculated.")
        analysis_visualizations.draw(
            config,
            artifact.data,
            dict(artifact.config["details"]),
            key=f"{base}.figure.{artifact_id}",
        )
        label = "Chart data"
    else:
        st.caption("The table as it was saved (a historical snapshot), never recalculated.")
        label = "Saved table"
    explorer.dataset_explorer(
        label=label,
        row_count=summary.rows,
        column_count=summary.columns,
        read_rows=lambda start, stop: workspace_manager.get_artifact_rows(
            store, artifact_id, start, stop
        ),
        key=f"{base}.explorer.{artifact_id}",
        position_key=POSITION_KEY,
    )
    analysis_outputs.render_export(
        store,
        summary.area,
        base,
        artifact_id,
        current=status.is_current,
        export_key=EXPORT_KEY,
        file_name=summary.name,
        sheet_name="Chart data" if summary.kind is ArtifactKind.CHART else "Saved table",
        load=lambda: (artifact_id, workspace_manager.get_artifact(store, artifact_id).data),
    )
