"""Filters & Sorting work area of the Analysis page (PRODUCT_SPEC.md, section 8.1).

Draft settings are widgets; applied settings are the Filters result's settings. Nothing
runs until Run filters is clicked; editing never changes or recomputes the result, and a
failed run keeps the previous result and its applied settings.

Draft state: the condition and sort rows are lists of stable row IDs under a
dataset-scoped key, so adding, removing, or reordering rows never moves another row's
widgets, and importing another dataset clears them. Widget keys include the dataset ID.
Callbacks (reset, clear, reorder) set widget values before widgets are drawn, and
widgets are never given defaults, so no value is overwritten. A condition whose column
is not in the selected source, or whose operator no longer fits the column's type, is
kept as it is and flagged; it is never dropped or changed.

The result shows its input and output rows, the excluded rows, the applied settings,
provenance and freshness, whether the draft differs, and every row (paged with the
Dataset Explorer, one page read at a time). It can be saved as a named table (the page
is then drawn again, as the Cleaning page does after Apply, so the source selector lists
the table at once; the success message is kept across that rerun) and exported: exports
are prepared on request from that exact result (bound to its ID), so errors can be shown
and no file is built on other reruns.

Run and Save, like the Cleaning page, catch unexpected failures: they are logged, a plain
message is shown (never internal details), and the previous result is kept.
"""

import datetime as dt
import logging
from typing import Any, Final

import streamlit as st

from core.analysis.filters import config_problems, operators_for, parse_value, parse_values
from core.common.analysis_types import SourceRef, WorkArea
from core.common.data_types import ColumnKind
from core.common.exceptions import AnalysisError, ExportError, NoActiveDatasetError
from core.common.filter_types import (
    TEXT_OPERATORS,
    ColumnInfo,
    FilterCondition,
    FilterConfig,
    FilterLogic,
    FilterOperator,
    SortKey,
)
from core.exporting import tabular_export
from state import session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer

DRAFT_KEY: Final = session_manager.dataset_scoped_key("analysis.filters.draft")
PENDING_REMOVE_KEY: Final = session_manager.dataset_scoped_key("analysis.filters.remove")
EXPORT_KEY: Final = session_manager.dataset_scoped_key("analysis.filters.export")
POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.filters.first_row")
SAVED_KEY: Final = session_manager.dataset_scoped_key("analysis.filters.saved")
TEXT_KINDS: Final = (ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER)
PICK_KINDS: Final = (
    ColumnKind.TEXT,
    ColumnKind.MIXED,
    ColumnKind.OTHER,
    ColumnKind.INTEGER,
    ColumnKind.DECIMAL,
)
FORMATS: Final = {"csv": "CSV", "xlsx": "XLSX"}

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.filters"
    columns = workspace_manager.source_columns(store, selected)
    infos = {column.name: column for column in columns}
    config, problems = _render_builder(store, selected, base, infos)
    if problems:
        st.error(
            "Fix these settings to run the filters:\n\n"
            + "\n".join(f"- {components.literal(problem)}" for problem in problems),
            icon=":material/error:",
        )
    st.caption(
        "Only “is missing” and “is not missing” select missing cells; every other condition "
        "leaves them out. Columns are filtered by their stored type: to filter text holding "
        "numbers or dates as numbers or dates, convert its type on the Cleaning page."
    )
    _render_actions(store, selected, base, config)
    _render_result(store, selected, base, config)


# --- Builder -------------------------------------------------------------------------


def _draft(store) -> dict:
    draft = store.get(DRAFT_KEY)
    if draft is None:
        draft = {"conditions": [], "sort": [], "next": 0}
        store[DRAFT_KEY] = draft
    return draft


def _new_id(store) -> int:
    draft = _draft(store)
    draft["next"] += 1
    return draft["next"]


def _render_builder(store, selected: SourceRef, base: str, infos: dict[str, ColumnInfo]):
    draft = _draft(store)
    st.markdown("**Conditions**")
    logic = st.radio(
        "Combine conditions with",
        tuple(FilterLogic),
        format_func=lambda option: FilterLogic(option).label,
        horizontal=True,
        key=f"{base}.logic",
    )
    conditions: list[FilterCondition] = []
    problems: list[str] = []
    mixed_used = False
    for number, row in enumerate(draft["conditions"], start=1):
        condition, problem, kind = _condition_row(store, selected, f"{base}.c{row}", row, infos)
        mixed_used |= kind in (ColumnKind.MIXED, ColumnKind.OTHER)
        if problem:
            problems.append(f"Condition {number}: {problem}")
        elif condition is not None:
            conditions.append(condition)
            # Checked against the columns now too, so every problem shows at once.
            single = FilterConfig(conditions=(condition,))
            problems.extend(
                problem.replace("Condition 1:", f"Condition {number}:", 1)
                for problem in config_problems(single, infos.values())
            )
    if not draft["conditions"]:
        st.caption("No conditions: running keeps every row.")
    st.button(
        "Add condition",
        icon=":material/add:",
        key=f"{base}.add",
        on_click=_add_condition,
        args=(store,),
    )
    if mixed_used:
        st.caption(
            "In columns holding different kinds of values, text conditions look at text "
            "cells only; numbers, dates, and other values never match them."
        )
    st.markdown("**Sorting**")
    sort: list[SortKey] = []
    for number, row in enumerate(draft["sort"], start=1):
        key, problem = _sort_row(store, f"{base}.s{row}", row, number, infos)
        if problem:
            problems.append(f"Sort {number}: {problem}")
        elif key is not None:
            sort.append(key)
    if not draft["sort"]:
        st.caption("No sorting: rows keep the source order.")
    st.button(
        "Add sort column",
        icon=":material/sort:",
        key=f"{base}.add_sort",
        on_click=_add_sort,
        args=(store,),
    )
    if problems:
        return None, problems
    try:
        config = FilterConfig(FilterLogic(logic or FilterLogic.AND), tuple(conditions), tuple(sort))
    except (ValueError, TypeError) as error:
        return None, [str(error).capitalize() + "."]
    extra = config_problems(config, infos.values())
    return (None, list(extra)) if extra else (config, [])


def _condition_row(store, selected: SourceRef, prefix: str, row: int, infos: dict[str, ColumnInfo]):
    """One condition's widgets, and the condition (or why it is incomplete)."""
    state = st.session_state
    names = list(infos)
    chosen = state.get(f"{prefix}.column")
    options = names + ([chosen] if chosen and chosen not in infos else [])
    cells = st.columns([3, 3, 4, 1])
    if not options:
        cells[0].caption("This source has no columns.")
        return None, "this source has no columns.", None
    column = cells[0].selectbox(
        "Column",
        options,
        format_func=lambda name: name if name in infos else f"{name} (not in this source)",
        key=f"{prefix}.column",
    )
    info = infos.get(column)
    allowed = list(operators_for(info.kind)) if info else []
    stored = state.get(f"{prefix}.operator")
    operator_options = allowed + ([stored] if stored and stored not in allowed else [])
    if not operator_options:
        operator_options = [FilterOperator.IS_MISSING]
    op = FilterOperator(
        cells[1].selectbox(
            "Operator",
            operator_options,
            format_func=lambda o: (
                FilterOperator(o).label + ("" if o in allowed else " (does not apply)")
            ),
            key=f"{prefix}.operator",
        )
    )
    cells[3].button(
        "",
        icon=":material/close:",
        key=f"{prefix}.remove",
        help="Remove this condition",
        on_click=_remove_row,
        args=(store, "conditions", row),
    )
    with cells[2]:
        value, upper, values, entry_problem = _value_inputs(
            store, selected, prefix, op, column, info
        )
        ignore_case = False
        if info and info.kind in TEXT_KINDS and op in TEXT_OPERATORS and op.operands != 0:
            ignore_case = st.checkbox("Ignore case", key=f"{prefix}.case")
    if info is None:
        return None, f'column "{column}" is not in this source.', None
    if op not in allowed:
        return None, f'"{op.label}" does not apply to "{column}" ({info.kind.value}).', info.kind
    if entry_problem:
        return None, entry_problem, info.kind
    try:
        condition = FilterCondition(column, op, value, upper, values, ignore_case)
    except (ValueError, TypeError) as error:
        return None, str(error), info.kind
    return condition, None, info.kind


def _value_inputs(store, selected: SourceRef, prefix: str, op: FilterOperator, column: str, info):
    """The value widgets for the operator; returns (value, upper, values, problem)."""
    kind = info.kind if info else ColumnKind.TEXT
    if op.operands == 0:
        st.caption("No value needed.")
        return None, None, (), None
    hint = {
        ColumnKind.DATETIME: "YYYY-MM-DD (a whole day) or YYYY-MM-DD HH:MM",
        ColumnKind.INTEGER: "a number",
        ColumnKind.DECIMAL: "a number",
    }.get(kind, "text, exactly as typed")
    if op.operands == 1:
        text = st.text_input("Value", key=f"{prefix}.value", placeholder=hint)
        value, problem = _one(text, kind, "a value")
        return value, None, (), problem
    if op.operands == 2:
        low, high = st.columns(2)
        first = low.text_input("From", key=f"{prefix}.value", placeholder=hint)
        second = high.text_input("To (included)", key=f"{prefix}.upper", placeholder=hint)
        lower, problem = _one(first, kind, "a start")
        upper, problem_upper = _one(second, kind, "an end")
        return lower, upper, (), problem or problem_upper
    picks = None
    if info is not None and kind in PICK_KINDS:
        picks = workspace_manager.distinct_values(store, selected, column)
        if picks is not None and kind in (ColumnKind.MIXED, ColumnKind.OTHER):
            picks = tuple(v for v in picks if isinstance(v, str))
    if picks is not None:
        chosen = st.session_state.get(f"{prefix}.pick", [])
        options = list(picks) + [v for v in chosen if v not in picks]  # never drop a choice
        values = st.multiselect("Values", options, key=f"{prefix}.pick", format_func=str)
        return None, None, tuple(values), None if values else "choose at least one value."
    text = st.text_area("Values, one per line", key=f"{prefix}.lines", placeholder=hint)
    lines = [line.rstrip("\r") for line in text.split("\n")] if text else []
    values, problems = parse_values(lines, kind)
    if problems:
        return None, None, (), " ".join(problems)
    return None, None, values, None if values else "enter at least one value."


def _one(text: str, kind: ColumnKind, what: str) -> tuple[Any, str | None]:
    if text == "":
        return None, f"enter {what}."
    return parse_value(text, kind)


def _sort_row(store, prefix: str, row: int, number: int, infos: dict[str, ColumnInfo]):
    state = st.session_state
    names = list(infos)
    chosen = state.get(f"{prefix}.column")
    options = names + ([chosen] if chosen and chosen not in infos else [])
    cells = st.columns([1, 4, 3, 1, 1, 1])
    cells[0].markdown(f"**{number}.**")
    if not options:
        return None, "this source has no columns."
    column = cells[1].selectbox(
        "Sort by",
        options,
        format_func=lambda name: name if name in infos else f"{name} (not in this source)",
        key=f"{prefix}.column",
    )
    descending = cells[2].radio(
        "Order",
        (False, True),
        format_func=lambda d: "Descending" if d else "Ascending",
        horizontal=True,
        key=f"{prefix}.descending",
    )
    for cell, icon, step, help_text in (
        (cells[3], ":material/arrow_upward:", -1, "Sort by this first"),
        (cells[4], ":material/arrow_downward:", 1, "Sort by this later"),
    ):
        cell.button(
            "",
            icon=icon,
            key=f"{prefix}.move{step}",
            help=help_text,
            on_click=_move_sort,
            args=(store, row, step),
        )
    cells[5].button(
        "",
        icon=":material/close:",
        key=f"{prefix}.remove",
        help="Remove this sort column",
        on_click=_remove_row,
        args=(store, "sort", row),
    )
    if column not in infos:
        return None, f'column "{column}" is not in this source.'
    return SortKey(column, bool(descending)), None


# --- Callbacks (run before the page is drawn) ----------------------------------------


def _add_condition(store) -> None:
    _draft(store)["conditions"].append(_new_id(store))


def _add_sort(store) -> None:
    _draft(store)["sort"].append(_new_id(store))


def _remove_row(store, part: str, row: int) -> None:
    rows = _draft(store)[part]
    if row in rows:
        rows.remove(row)


def _move_sort(store, row: int, step: int) -> None:
    rows = _draft(store)["sort"]
    index = rows.index(row)
    target = index + step
    if 0 <= target < len(rows):
        rows[index], rows[target] = rows[target], rows[index]


def _clear_settings(store, base: str) -> None:
    store[DRAFT_KEY] = {"conditions": [], "sort": [], "next": _draft(store)["next"]}
    st.session_state[f"{base}.logic"] = FilterLogic.AND


def _reset_to_applied(store, base: str) -> None:
    """Make the draft the last successfully applied settings."""
    summary = workspace_manager.get_result_summary(store, WorkArea.FILTERS)
    if summary is None:
        return
    config = FilterConfig.from_config(summary.config)
    state = st.session_state
    draft = {"conditions": [], "sort": [], "next": _draft(store)["next"]}
    store[DRAFT_KEY] = draft
    state[f"{base}.logic"] = config.logic
    for condition in config.conditions:
        row = _new_id(store)
        draft["conditions"].append(row)
        prefix = f"{base}.c{row}"
        state[f"{prefix}.column"] = condition.column
        state[f"{prefix}.operator"] = condition.operator
        if condition.value is not None:
            state[f"{prefix}.value"] = _as_text(condition.value)
        if condition.upper is not None:
            state[f"{prefix}.upper"] = _as_text(condition.upper)
        if condition.values:
            state[f"{prefix}.pick"] = list(condition.values)
            state[f"{prefix}.lines"] = "\n".join(_as_text(v) for v in condition.values)
        state[f"{prefix}.case"] = condition.ignore_case
    for key in config.sort:
        row = _new_id(store)
        draft["sort"].append(row)
        state[f"{base}.s{row}.column"] = key.column
        state[f"{base}.s{row}.descending"] = key.descending


def _as_text(value: object) -> str:
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    return str(value)  # numbers and text


def _ask_remove(store) -> None:
    store[PENDING_REMOVE_KEY] = True


def _cancel_remove(store) -> None:
    store.pop(PENDING_REMOVE_KEY, None)


def _confirm_remove(store) -> None:
    store.pop(PENDING_REMOVE_KEY, None)
    store.pop(EXPORT_KEY, None)
    workspace_manager.remove_applied_filters(store)


# --- Actions and result --------------------------------------------------------------


def _render_actions(store, selected: SourceRef, base: str, config: FilterConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.FILTERS)
    run, reset, clear, remove = st.columns(4)
    clicked = run.button(
        "Run filters",
        type="primary",
        icon=":material/filter_alt:",
        key=f"{base}.run",
        disabled=config is None,
        help="Applies these settings to the selected source. Nothing runs until you click.",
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
        help="Empties the settings above. The applied filters and their result stay.",
    )
    remove.button(
        "Remove applied filters",
        key=f"{base}.remove_applied",
        disabled=summary is None,
        on_click=_ask_remove,
        args=(store,),
        help="Removes the result. Asks for confirmation first.",
    )
    if store.get(PENDING_REMOVE_KEY) and summary is not None:
        with st.container(border=True):
            st.warning(
                "Remove the applied filters? Their result is removed, and results computed "
                "from them become Outdated. Saved tables keep their own history and are not "
                "changed.",
                icon=":material/warning:",
            )
            yes, no = st.columns(2)
            yes.button(
                "Remove",
                type="primary",
                key=f"{base}.remove_yes",
                on_click=_confirm_remove,
                args=(store,),
            )
            no.button("Cancel", key=f"{base}.remove_no", on_click=_cancel_remove, args=(store,))
    if clicked and config is not None:
        try:
            result = workspace_manager.run_filters(store, selected, config)
        except (AnalysisError, NoActiveDatasetError) as error:
            st.error(
                f"The filters were not run, and the previous result is kept. "
                f"{components.literal(str(error))}",
                icon=":material/error:",
            )
        except Exception:  # an unexpected failure must not crash the page or change state
            logger.exception("Filters & Sorting run failed on %s", selected)
            st.error(
                "The filters were not run because of an unexpected error. The previous "
                "result and the settings are kept.",
                icon=":material/error:",
            )
        else:
            store.pop(EXPORT_KEY, None)
            rows = result.details["result_rows"]
            st.success(
                f"Filters applied: {rows:,} of {result.details['input_rows']:,} rows.",
                icon=":material/check_circle:",
            )


def _render_result(store, selected: SourceRef, base: str, config: FilterConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.FILTERS)
    if summary is None:
        st.caption("Run the filters to see the matching rows. Nothing has been run yet.")
        return
    st.markdown("**Result**")
    input_label = workspace_manager.provenance_label(summary.provenance)
    status = workspace_manager.get_result_status(
        store,
        WorkArea.FILTERS,
        selected_input=selected,
        draft_config=config.to_config() if config is not None else None,
    )
    st.caption(f"Computed from {components.literal(input_label)}")
    analysis_ui.status_notes(status, input_label, draft_valid=config is not None)
    details = summary.details
    analysis_ui.filter_counts(details.get("input_rows", summary.rows), summary.rows)
    applied = FilterConfig.from_config(summary.config)
    st.caption(f"Applied: {components.literal(applied.describe())}")
    if summary.rows == 0:
        st.info(
            "No rows match. The settings are kept; change them and run again. The empty "
            "result keeps its columns and can still be saved or exported.",
            icon=":material/filter_alt_off:",
        )
    explorer.dataset_explorer(
        label="Filters & Sorting result",
        row_count=summary.rows,
        column_count=summary.columns,
        read_rows=lambda start, stop: workspace_manager.get_result_rows(
            store, WorkArea.FILTERS, start, stop
        ),
        key=f"{base}.explorer.{summary.result_id}",
        position_key=POSITION_KEY,
    )
    _render_save(store, base, status.freshness.is_current)
    _render_export(store, base, summary, input_label, status.freshness.is_current)


def _render_save(store, base: str, current: bool) -> None:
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
    saved_name = store.pop(SAVED_KEY, None)  # the message of the save just made, once
    if saved_name is not None:
        st.success(
            f"Saved “{components.literal(saved_name)}”. It is now available as an analysis source.",
            icon=":material/check_circle:",
        )
    if button_cell.button("Save as table", key=f"{base}.save", icon=":material/save:"):
        try:
            saved = workspace_manager.save_table(store, WorkArea.FILTERS, name)
        except (AnalysisError, NoActiveDatasetError) as error:
            st.error(components.literal(str(error)), icon=":material/error:")
        except Exception:  # an unexpected failure must not crash the page or change state
            logger.exception("Saving the Filters & Sorting result failed")
            st.error(
                "The table was not saved because of an unexpected error. The result is kept.",
                icon=":material/error:",
            )
        else:
            # Draw the page again so the source selector (above) lists the new table now;
            # the selected source, the draft, and the result are kept, and nothing runs.
            store[SAVED_KEY] = saved.name
            st.rerun()


def _render_export(store, base: str, summary, input_label: str, current: bool) -> None:
    st.markdown("**Quick export**")
    if not current:
        st.warning(
            "This result is Outdated; the exported file contains it as it is.",
            icon=":material/update:",
        )
    prepared = store.get(EXPORT_KEY)
    if prepared is None or prepared.get("result_id") != summary.result_id:
        prepared = {"result_id": summary.result_id, "files": {}}  # bound to this result
        store[EXPORT_KEY] = prepared
    for column, (fmt, label) in zip(st.columns(len(FORMATS)), FORMATS.items(), strict=True):
        with column:
            if st.button(
                f"Prepare {label}", key=f"{base}.prepare.{fmt}", icon=":material/description:"
            ):
                _prepare(store, prepared, fmt, f"Filtered {input_label}")
            file = prepared["files"].get(fmt)
            if file is not None:
                st.download_button(
                    f"Download {label}",
                    data=file.data,
                    file_name=file.file_name,
                    mime=file.mime,
                    key=f"{base}.download.{fmt}.{summary.result_id}",
                    icon=":material/download:",
                )
                analysis_ui.export_notes(file.notes)
    st.caption(
        "Exports contain every row and column of the result, without row labels. CSV is "
        "UTF-8 and stores text only; XLSX keeps text literal and refuses tables over "
        "Excel's limits."
    )


def _prepare(store, prepared: dict, fmt: str, name: str) -> None:
    try:
        result = workspace_manager.get_result(store, WorkArea.FILTERS)
        if result is None or result.result_id != prepared["result_id"]:
            st.warning("The result changed; prepare the file again.", icon=":material/update:")
            return
        with st.spinner(f"Preparing {FORMATS[fmt]}…"):
            if fmt == "csv":
                file = tabular_export.csv_export(result.data, name)
            else:
                file = tabular_export.xlsx_export(result.data, name, sheet_name="Filtered rows")
    except ExportError as error:
        st.error(components.literal(str(error)), icon=":material/error:")
        return
    except Exception:  # an unexpected failure must not break the page or change state
        logger.exception("Export (%s) failed", fmt)
        st.error(
            "The file could not be prepared because of an unexpected error. Nothing was changed.",
            icon=":material/error:",
        )
        return
    prepared["files"][fmt] = file
