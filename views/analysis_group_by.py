"""Group By & Aggregations work area of the Analysis page (PRODUCT_SPEC.md, section 8.2).

The input is chosen explicitly: the selected source, or that source's applied filters
(``InputChoice``, part of the settings, so switching it is a settings change). Applied
filters that cannot be used (none, of another source, or Outdated) are explained and
Run is disabled; nothing falls back to another input.

Draft settings are widgets; applied settings are the result's settings. Nothing runs
until Run Group By is clicked, editing never changes the result, and a failed run keeps
the previous result. Measures are rows with stable IDs under a dataset-scoped key, so
adding or removing one never moves another's widgets; callbacks set widget values before
widgets are drawn, and widgets get no defaults. A grouping column or measure that no
longer fits the input stays as it is and is flagged.

The result shows its input rows and groups, the applied settings, provenance and
freshness, and every row (paged with the Dataset Explorer); it can be saved as a named
table and exported (``views.analysis_outputs``).
"""

import logging
from typing import Final

import streamlit as st

from core.analysis.aggregations import config_problems
from core.common.aggregation_types import FUNCTIONS, AggFunction, GroupConfig, Measure
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.exceptions import AnalysisError, AnalysisSourceError, NoActiveDatasetError
from core.common.filter_types import ColumnInfo
from state import session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer
from views import analysis_outputs

DRAFT_KEY: Final = session_manager.dataset_scoped_key("analysis.group_by.draft")
EXPORT_KEY: Final = session_manager.dataset_scoped_key("analysis.group_by.export")
POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.group_by.first_row")
SAVED_KEY: Final = session_manager.dataset_scoped_key("analysis.group_by.saved")
INPUT_LABELS: Final = {
    InputChoice.SOURCE: "The selected source",
    InputChoice.APPLIED_FILTERS: "Its applied filters",
}

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.group_by"
    choice = InputChoice(
        st.radio(
            "Read",
            tuple(InputChoice),
            format_func=lambda option: INPUT_LABELS[InputChoice(option)],
            horizontal=True,
            key=f"{base}.input",
            help="The applied filters are the Filters & Sorting result of the selected "
            "source, used only while they are current.",
        )
    )
    input_problem = None
    try:
        input_ref = workspace_manager.analysis_input_ref(store, selected, choice)
    except AnalysisSourceError as error:
        input_problem, input_ref = str(error), selected  # columns shown; Run disabled
        st.warning(components.literal(input_problem), icon=":material/filter_alt_off:")
    columns = workspace_manager.aggregation_source_columns(store, input_ref)
    infos = {column.name: column for column in columns}
    config, problems = _render_builder(store, base, infos, choice)
    if problems:
        st.error(
            "Fix these settings to run Group By:\n\n"
            + "\n".join(f"- {components.literal(problem)}" for problem in problems),
            icon=":material/error:",
        )
    st.caption(analysis_ui.AGGREGATION_NOTES)
    _render_actions(store, selected, base, None if input_problem else config)
    _render_result(store, selected, base, config)


# --- Builder -------------------------------------------------------------------------


def _draft(store) -> dict:
    draft = store.get(DRAFT_KEY)
    if draft is None:
        draft = {"measures": [1], "next": 1}  # starts with one measure (Row count)
        store[DRAFT_KEY] = draft
    return draft


def _new_id(store) -> int:
    draft = _draft(store)
    draft["next"] += 1
    return draft["next"]


def _render_builder(store, base: str, infos: dict[str, ColumnInfo], choice: InputChoice):
    draft = _draft(store)
    state = st.session_state
    st.markdown("**Group by**")
    chosen = list(state.get(f"{base}.by", []))
    by = st.multiselect(
        "Grouping columns, in order",
        list(infos) + [name for name in chosen if name not in infos],
        format_func=lambda name: name if name in infos else f"{name} (not in this input)",
        key=f"{base}.by",
        placeholder="Choose one or more columns",
    )
    st.markdown("**Measures**")
    measures: list[Measure] = []
    problems: list[str] = []
    for number, row in enumerate(draft["measures"], start=1):
        measure, problem = _measure_row(store, f"{base}.m{row}", row, infos)
        if problem:
            problems.append(f"Measure {number}: {problem}")
        elif measure is not None:
            measures.append(measure)
    if not draft["measures"]:
        st.caption("No measures yet.")
    st.button(
        "Add measure",
        icon=":material/add:",
        key=f"{base}.add",
        on_click=_add_measure,
        args=(store,),
    )
    if not by:
        st.caption("Choose one or more columns to group by.")
        return None, problems
    if problems:
        return None, problems
    config = GroupConfig(tuple(by), tuple(measures), choice)
    found = config_problems(config, tuple(infos.values()))
    return (None, list(found)) if found else (config, [])


def _measure_row(store, prefix: str, row: int, infos: dict[str, ColumnInfo]):
    """One measure's widgets, and the measure (or why it is incomplete)."""
    state = st.session_state
    cells = st.columns([3, 3, 4, 1])
    function = AggFunction(
        cells[0].selectbox(
            "Function",
            tuple(AggFunction),
            format_func=lambda f: AggFunction(f).label,
            key=f"{prefix}.function",
        )
    )
    column = None
    problem = None
    if function.needs_column:
        fitting = [name for name, info in infos.items() if info.kind in FUNCTIONS[function]]
        stored = state.get(f"{prefix}.column")
        options = fitting + ([stored] if stored and stored not in fitting else [])
        if options:
            column = cells[1].selectbox(
                "Column",
                options,
                format_func=lambda name: name if name in fitting else f"{name} (does not fit)",
                key=f"{prefix}.column",
            )
            if column not in infos:
                problem = f'column "{column}" is not in this input.'
            elif column not in fitting:
                problem = (
                    f'{function.label} does not apply to "{column}" ({infos[column].kind.value}).'
                )
        else:
            cells[1].caption("No column of this input fits.")
            problem = f"no column of this input fits {function.label}."
    else:
        cells[1].caption("Counts every row.")
    default = function.default_name(column)
    name = cells[2].text_input(
        "Output name", key=f"{prefix}.name", placeholder=default, max_chars=100
    )
    cells[3].button(
        "",
        icon=":material/close:",
        key=f"{prefix}.remove",
        help="Remove this measure",
        on_click=_remove_measure,
        args=(store, row),
    )
    if problem:
        return None, problem
    return Measure(function, column, name.strip() or default), None


# --- Callbacks (run before the page is drawn) ----------------------------------------


def _add_measure(store) -> None:
    _draft(store)["measures"].append(_new_id(store))


def _remove_measure(store, row: int) -> None:
    rows = _draft(store)["measures"]
    if row in rows:
        rows.remove(row)


def _clear_settings(store, base: str) -> None:
    store[DRAFT_KEY] = {"measures": [], "next": _draft(store)["next"]}
    st.session_state[f"{base}.by"] = []
    st.session_state[f"{base}.input"] = InputChoice.SOURCE


def _reset_to_applied(store, base: str) -> None:
    """Make the draft the last successfully applied settings."""
    summary = workspace_manager.get_result_summary(store, WorkArea.GROUP_BY)
    if summary is None:
        return
    config = GroupConfig.from_config(summary.config)
    state = st.session_state
    draft = {"measures": [], "next": _draft(store)["next"]}
    store[DRAFT_KEY] = draft
    state[f"{base}.input"] = config.input
    state[f"{base}.by"] = list(config.by)
    for measure in config.measures:
        row = _new_id(store)
        draft["measures"].append(row)
        prefix = f"{base}.m{row}"
        state[f"{prefix}.function"] = measure.function
        if measure.column is not None:
            state[f"{prefix}.column"] = measure.column
        default = measure.function.default_name(measure.column)
        state[f"{prefix}.name"] = "" if measure.name == default else measure.name


# --- Actions and result --------------------------------------------------------------


def _render_actions(store, selected: SourceRef, base: str, config: GroupConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.GROUP_BY)
    run, reset, clear = st.columns(3)
    clicked = run.button(
        "Run Group By",
        type="primary",
        icon=":material/functions:",
        key=f"{base}.run",
        disabled=config is None,
        help="Groups the chosen input and computes the measures. Nothing runs until you click.",
    )
    reset.button(
        "Reset to applied settings",
        key=f"{base}.reset",
        disabled=summary is None,
        on_click=_reset_to_applied,
        args=(store, base),
        help="Replaces the settings above with the ones the current result used.",
    )
    clear.button(
        "Clear all settings",
        key=f"{base}.clear",
        on_click=_clear_settings,
        args=(store, base),
        help="Empties the settings above. The result stays.",
    )
    if not (clicked and config is not None):
        return
    try:
        result = workspace_manager.run_group_by(store, selected, config)
    except (AnalysisError, NoActiveDatasetError) as error:
        st.error(
            "Group By was not run, and the previous result is kept. "
            f"{components.literal(str(error))}",
            icon=":material/error:",
        )
    except Exception:  # an unexpected failure must not crash the page or change state
        logger.exception("Group By run failed on %s", selected)
        st.error(
            "Group By was not run because of an unexpected error. The previous result and "
            "the settings are kept.",
            icon=":material/error:",
        )
    else:
        store.pop(EXPORT_KEY, None)
        st.success(
            f"Grouped {_count(result.details['input_rows'], 'row')} into "
            f"{_count(result.details['groups'], 'group')}.",
            icon=":material/check_circle:",
        )


def _render_result(store, selected: SourceRef, base: str, config: GroupConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.GROUP_BY)
    if summary is None:
        st.caption("Run Group By to see the groups. Nothing has been run yet.")
        return
    st.markdown("**Result**")
    input_label = workspace_manager.provenance_label(summary.provenance)
    status = workspace_manager.get_result_status(
        store,
        WorkArea.GROUP_BY,
        selected_input=selected,
        draft_config=config.to_config() if config is not None else None,
    )
    st.caption(f"Computed from {components.literal(input_label)}")
    analysis_ui.status_notes(status, input_label, draft_valid=config is not None, action="Group By")
    details = summary.details
    analysis_ui.group_counts(details.get("input_rows", 0), summary.rows)
    applied = GroupConfig.from_config(summary.config)
    st.caption(f"Applied: {components.literal(applied.describe())}")
    if details.get("unordered"):
        st.caption(
            "The grouping values cannot be ordered, so groups are listed in the order they "
            "first appear."
        )
    if summary.rows == 0:
        st.info(
            "No groups: the input has no rows. The empty result keeps its columns and can "
            "still be saved or exported.",
            icon=":material/info:",
        )
    explorer.dataset_explorer(
        label="Group By & Aggregations result",
        row_count=summary.rows,
        column_count=summary.columns,
        read_rows=lambda start, stop: workspace_manager.get_result_rows(
            store, WorkArea.GROUP_BY, start, stop
        ),
        key=f"{base}.explorer.{summary.result_id}",
        position_key=POSITION_KEY,
    )
    current = status.freshness.is_current
    analysis_outputs.render_save(
        store, WorkArea.GROUP_BY, base, current=current, saved_key=SAVED_KEY
    )
    analysis_outputs.render_export(
        store,
        WorkArea.GROUP_BY,
        base,
        summary.result_id,
        current=current,
        export_key=EXPORT_KEY,
        file_name=f"Grouped {input_label}",
        sheet_name="Grouped rows",
    )


def _count(number: int, word: str) -> str:
    return f"{number:,} {word}" + ("" if number == 1 else "s")
