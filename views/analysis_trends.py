"""Trend Analysis work area of the Analysis page (PRODUCT_SPEC.md, section 8.4).

The input is chosen explicitly, as for Group By: the selected source, or that source's
applied filters (part of the settings); applied filters that cannot be used are
explained and Run is disabled, never replaced by another input.

Draft settings are widgets (date column, period, measures, change, moving average);
applied settings are the result's settings. Nothing runs until Run trend is clicked,
editing never changes the result, and a failed run keeps the previous result. Measures
are the shared rows of ``views.analysis_measures``.

The result shows its input rows, periods, periods without data, rows without a date,
partial periods, missing percentage changes, the applied settings, provenance and
freshness, and every period (paged with the Dataset Explorer); it can be saved as a
named table and exported (``views.analysis_outputs``).
"""

import logging
from typing import Final

import streamlit as st

from core.analysis.trends import trend_problems
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.data_types import ColumnKind
from core.common.diagnostics import log_failure
from core.common.exceptions import AnalysisError, AnalysisSourceError, NoActiveDatasetError
from core.common.filter_types import ColumnInfo
from core.common.trend_types import MAX_WINDOW, Period, TrendConfig
from state import export_manager, session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer
from views import analysis_measures, analysis_outputs
from views.analysis_group_by import INPUT_LABELS

DRAFT_KEY: Final = session_manager.dataset_scoped_key("analysis.trends.draft")
POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.trends.first_row")
SAVED_KEY: Final = session_manager.dataset_scoped_key("analysis.trends.saved")

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.trends"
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
            "Fix these settings to run the trend:\n\n"
            + "\n".join(f"- {components.literal(problem)}" for problem in problems),
            icon=":material/error:",
        )
    st.caption(analysis_ui.TREND_NOTES)
    _render_actions(store, selected, base, None if input_problem else config)
    _render_result(store, selected, base, config)


# --- Builder -------------------------------------------------------------------------


def _render_builder(store, base: str, infos: dict[str, ColumnInfo], choice: InputChoice):
    state = st.session_state
    st.markdown("**Dates and period**")
    problems: list[str] = []
    when, period_cell = st.columns(2)
    with when:
        date_column, date_problem = _date_selector(base, infos)
    if date_problem:
        problems.append(date_problem)
    state.setdefault(f"{base}.period", Period.MONTH)
    period = Period(
        period_cell.selectbox(
            "Period",
            tuple(Period),
            format_func=lambda p: Period(p).label,
            key=f"{base}.period",
        )
    )
    measures, measure_problems = analysis_measures.render_measures(store, DRAFT_KEY, base, infos)
    problems += measure_problems
    st.markdown("**Changes and moving average**")
    changes_cell, window_cell = st.columns(2)
    state.setdefault(f"{base}.changes", False)
    changes = changes_cell.checkbox(
        "Period-over-period change",
        key=f"{base}.changes",
        help="Adds the change from the previous period and the percentage change for each "
        "measure that is a number.",
    )
    state.setdefault(f"{base}.window", 0)
    window = int(
        window_cell.number_input(
            "Moving average (periods; 0 for none)",
            min_value=0,
            max_value=MAX_WINDOW,
            step=1,
            key=f"{base}.window",
            help="The mean of this period and the ones before it, over this many periods.",
        )
    )
    if window == 1:
        problems.append("A moving average covers at least 2 periods (0 for none).")
    if problems:
        return None, problems
    config = TrendConfig(date_column, period, tuple(measures), changes, window, choice)
    found = trend_problems(config, tuple(infos.values()))
    return (None, list(found)) if found else (config, [])


NO_DATES: Final = (
    "This input has no recognized Date/time column. Convert a column to Date/time on the "
    "Cleaning page (Convert type), then choose it here. Date calculations in Calculated "
    "Columns also start from a Date/time column."
)


def _date_selector(base: str, infos: dict[str, ColumnInfo]) -> tuple[str, str | None]:
    """The Date column selector, always shown; returns (column or "", problem or None).

    Only Date/time columns of the input are offered. With none, the selector is shown
    disabled and explains how to get one. With exactly one and no earlier choice, it is
    chosen; with several, the user chooses. A choice is kept while it is valid; after the
    input changes, a choice that is no longer a date stays visible and flagged (never
    silently replaced by another column), and the trend cannot run until it is fixed."""
    state = st.session_state
    key = f"{base}.date"
    dates = [name for name, info in infos.items() if info.kind is ColumnKind.DATETIME]
    stored = state.get(key)
    if stored is None and len(dates) == 1:
        state[key] = stored = dates[0]
    stale = stored is not None and stored not in dates
    options = dates + ([stored] if stale else [])
    chosen = st.selectbox(
        "Date column",
        options,
        format_func=lambda name: name if name in dates else f"{name} (not a date here)",
        key=key,
        disabled=not dates,
        placeholder="No Date/time column in this input" if not dates else "Choose a date column",
        help="Only the input's Date/time columns are listed.",
        **({} if key in state else {"index": None}),
    )
    if not dates:
        st.caption(NO_DATES)
        if not stale:
            return "", "No Date/time column to choose: " + NO_DATES[0].lower() + NO_DATES[1:]
    elif stale:
        st.caption(
            f"{components.inline_code(stored)} is not a Date/time column of this input. "
            "Choose one of its date columns."
        )
    if chosen is None:
        return "", "Choose the date column."
    return chosen, None  # a stale choice is explained by the trend's own checks


# --- Callbacks (run before the page is drawn) ----------------------------------------


def _clear_settings(store, base: str) -> None:
    state = st.session_state
    analysis_measures.clear_measures(store, DRAFT_KEY)
    state.pop(f"{base}.date", None)
    state[f"{base}.period"] = Period.MONTH
    state[f"{base}.changes"] = False
    state[f"{base}.window"] = 0
    state[f"{base}.input"] = InputChoice.SOURCE


def _reset_to_applied(store, base: str) -> None:
    """Make the draft the last successfully applied settings."""
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    if summary is None:
        return
    config = TrendConfig.from_config(summary.config)
    state = st.session_state
    state[f"{base}.input"] = config.input
    state[f"{base}.date"] = config.date_column
    state[f"{base}.period"] = config.period
    state[f"{base}.changes"] = config.changes
    state[f"{base}.window"] = config.window
    analysis_measures.load_measures(store, DRAFT_KEY, base, config.measures)


# --- Actions and result --------------------------------------------------------------


def _render_actions(store, selected: SourceRef, base: str, config: TrendConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    run, reset, clear = st.columns(3)
    clicked = run.button(
        "Run trend",
        type="primary",
        icon=":material/trending_up:",
        key=f"{base}.run",
        disabled=config is None,
        help="Computes the measures per period. Nothing runs until you click.",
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
        result = workspace_manager.run_trend(store, selected, config)
    except (AnalysisError, NoActiveDatasetError) as error:
        st.error(
            "The trend was not run, and the previous result is kept. "
            f"{components.literal(str(error))}",
            icon=":material/error:",
        )
    except Exception as error:  # an unexpected failure must not crash the page
        log_failure(logger, "Trend Analysis run failed on %s", selected, error=error)
        st.error(
            "The trend was not run because of an unexpected error. The previous result and "
            "the settings are kept.",
            icon=":material/error:",
        )
    else:
        st.success(
            f"Computed {_count(result.details['periods'], 'period')} from "
            f"{_count(result.details['input_rows'], 'row')}.",
            icon=":material/check_circle:",
        )


def _render_result(store, selected: SourceRef, base: str, config: TrendConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.TRENDS)
    if summary is None:
        st.caption("Run the trend to see its periods. Nothing has been run yet.")
        return
    st.markdown("**Result**")
    input_label = workspace_manager.provenance_label(summary.provenance)
    status = workspace_manager.get_result_status(
        store,
        WorkArea.TRENDS,
        selected_input=selected,
        draft_config=config.to_config() if config is not None else None,
    )
    st.caption(f"Computed from {components.literal(input_label)}")
    analysis_ui.status_notes(
        status, input_label, draft_valid=config is not None, action="the trend"
    )
    details = summary.details
    analysis_ui.trend_counts(
        details.get("input_rows", 0),
        details.get("periods", summary.rows),
        details.get("empty_periods", 0),
        details.get("undated_rows", 0),
    )
    applied = TrendConfig.from_config(summary.config)
    st.caption(f"Applied: {components.literal(applied.describe())}")
    zone = details.get("zone")
    st.caption(
        f"Periods follow the calendar of {components.literal(zone)}."
        if zone
        else "The dates have no time zone; periods follow their calendar as stored."
    )
    partial = tuple(details.get("partial_periods", ()))
    if partial:
        st.warning(
            "Partial "
            + ("period" if len(partial) == 1 else "periods")
            + f": {components.literal(', '.join(partial))}. The data begins or ends inside "
            + ("it" if len(partial) == 1 else "them")
            + ", so it may not hold the whole period; values, changes, and averages that "
            "include it are kept and marked in Status.",
            icon=":material/data_alert:",
        )
    undated = details.get("undated_rows", 0)
    if undated:
        st.info(
            f"{_count(undated, 'row')} {'has' if undated == 1 else 'have'} no date and "
            f"{'is' if undated == 1 else 'are'} in no period.",
            icon=":material/event_busy:",
        )
    zeros = details.get("zero_denominators", 0)
    if zeros:
        st.info(
            f"{_count(zeros, 'percentage change')} {'is' if zeros == 1 else 'are'} missing "
            "because the previous period's value was 0.",
            icon=":material/info:",
        )
    if summary.rows == 0:
        st.info(
            "No periods: the input has no row with a date. The empty result keeps its "
            "columns and can still be saved or exported.",
            icon=":material/info:",
        )
    explorer.dataset_explorer(
        label="Trend Analysis result",
        row_count=summary.rows,
        column_count=summary.columns,
        read_rows=lambda start, stop: workspace_manager.get_result_rows(
            store, WorkArea.TRENDS, start, stop
        ),
        key=f"{base}.explorer.{summary.result_id}",
        position_key=POSITION_KEY,
    )
    current = status.freshness.is_current
    analysis_outputs.render_save(store, WorkArea.TRENDS, base, current=current, saved_key=SAVED_KEY)
    analysis_outputs.render_export(
        store,
        base,
        export_manager.result_key(WorkArea.TRENDS),
        current=current,
        file_name=f"Trend of {input_label}",
        sheet_name="Trend",
    )


def _count(number: int, word: str) -> str:
    return f"{number:,} {word}" + ("" if number == 1 else "s")
