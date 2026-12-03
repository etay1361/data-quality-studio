"""Visualizations work area of the Analysis page (PRODUCT_SPEC.md, section 8.5).

The chart reads what its own source choice names: the selected source, its applied
filters, the latest Group By or Trend Analysis result, or a saved table; one that is not
available is explained and Generate is disabled, never replaced. Columns are offered by
stored type for each role.

Draft settings are widgets (all under one key prefix, so Clear removes them in a
callback); applied settings are the chart's settings. Nothing is drawn until Generate
chart is clicked; editing never changes the chart; a failed generation keeps the
previous chart. The category window's Previous and Next move the window and generate
again only while the chart is current and its other settings are unchanged (the same
data); otherwise they change the draft and say so, so a window change never quietly
recomputes from changed data.

The result shows the figure (Plotly; its PNG button renders in the browser), what was
left out, combined, or sampled, the applied settings, provenance and freshness, and the
chart data (paged, exportable). It can be saved as a named chart; saved charts are drawn
again from their snapshot, never from current data.

v1.0.0: Bar, Line, and Donut charts either plot existing values (a column drawn as it is,
one row per category; the default for Group By and Trend results and saved tables) or
calculate a measure (the default for datasets). The main settings are the chart type,
its data, the plot mode, and the X and Y axes; optional and advanced ones (series,
orientation, order and window, bins, measure name, title) are under Advanced chart
settings (a popover: the work areas are expanders, which cannot be nested).
"""

import logging
from typing import Final

import pandas as pd
import streamlit as st

from core.analysis.charts import chart_problems
from core.common.aggregation_types import FUNCTIONS, AggFunction, Measure
from core.common.analysis_types import SourceKind, SourceRef, WorkArea
from core.common.chart_types import (
    BIN_COUNTS,
    DEFAULT_WINDOW,
    MAX_TITLE,
    VALUE_CHARTS,
    WINDOW_SIZES,
    BarMode,
    Bins,
    ChartConfig,
    ChartSource,
    ChartType,
    Orientation,
    PlotMode,
    SortOrder,
    SourceChoice,
    XAxis,
    measure_name,
)
from core.common.data_types import ColumnKind
from core.common.diagnostics import log_failure
from core.common.exceptions import AnalysisError, AnalysisSourceError, NoActiveDatasetError
from core.common.trend_types import COUNTS, Period
from state import export_manager, session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer
from ui import visualizations as charts_ui
from views import analysis_outputs

POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.charts.first_row")
SAVED_POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.charts.saved_row")
SAVED_KEY: Final = session_manager.dataset_scoped_key("analysis.charts.saved")
PAGE_KEY: Final = session_manager.dataset_scoped_key("analysis.charts.page")
NONE: Final = "\x00none"
NUMBERS: Final = frozenset({ColumnKind.INTEGER, ColumnKind.DECIMAL})
DATES: Final = frozenset({ColumnKind.DATETIME})
MEASURES: Final = {
    ChartType.BAR: tuple(AggFunction),
    ChartType.LINE: tuple(AggFunction),
    ChartType.DONUT: (AggFunction.ROW_COUNT, AggFunction.NON_NULL_COUNT, AggFunction.SUM),
}

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.charts"
    w = f"{base}.w"
    chart_type = ChartType(
        st.radio(
            "Chart type",
            tuple(ChartType),
            format_func=lambda t: ChartType(t).label,
            horizontal=True,
            key=f"{w}.type",
        )
    )
    source = _render_source(store, w)
    problem = None
    try:
        ref = workspace_manager.chart_source_ref(store, selected, source)
    except AnalysisSourceError as error:
        problem, ref = str(error), selected  # columns shown; Generate disabled
        st.warning(components.literal(problem), icon=":material/link_off:")
    infos = {c.name: c for c in workspace_manager.aggregation_source_columns(store, ref)}
    _default_plot(w, source, ref)
    config, problems = _render_settings(store, w, chart_type, source, infos)
    if problems:
        st.error(
            "Fix these settings to generate the chart:\n\n"
            + "\n".join(f"- {components.literal(p)}" for p in problems),
            icon=":material/error:",
        )
    _render_actions(store, selected, base, None if problem else config)
    _render_result(store, selected, base, config)
    _render_saved(store, base)


# --- Settings ------------------------------------------------------------------------


def _default_plot(w: str, source: ChartSource, ref: SourceRef) -> None:
    """Existing values for results and saved tables (already one row per group),
    a measure for datasets; set again only when the chart's data changes."""
    state = st.session_state
    signature = (source, ref)
    if state.pop(f"{w}.plot_keep", False):  # settings restored by Reset to applied
        state[f"{w}.plot_for"] = signature
        return
    if state.get(f"{w}.plot_for") == signature and f"{w}.plot" in state:
        return
    computed = source.choice in (SourceChoice.GROUP_BY, SourceChoice.TRENDS)
    saved = source.choice is SourceChoice.SAVED_TABLE or ref.kind is SourceKind.SAVED_TABLE
    state[f"{w}.plot"] = PlotMode.VALUES if computed or saved else PlotMode.MEASURE
    state[f"{w}.plot_for"] = signature


def _source_label(store, source: ChartSource) -> str:
    if source.choice is SourceChoice.SAVED_TABLE:
        try:
            return workspace_manager.source_label(store, SourceRef.saved_table(source.key))
        except AnalysisError:
            return "Saved table (deleted)"
    return {
        SourceChoice.SOURCE: "The selected source",
        SourceChoice.APPLIED_FILTERS: "Its applied filters",
        SourceChoice.GROUP_BY: "The Group By result",
        SourceChoice.TRENDS: "The Trend Analysis result",
    }[source.choice]


def _render_source(store, w: str) -> ChartSource:
    options = [ChartSource(c) for c in (SourceChoice.SOURCE, SourceChoice.APPLIED_FILTERS)]
    for choice, area in (
        (SourceChoice.GROUP_BY, WorkArea.GROUP_BY),
        (SourceChoice.TRENDS, WorkArea.TRENDS),
    ):
        if workspace_manager.get_result_summary(store, area) is not None:
            options.append(ChartSource(choice))
    options += [
        ChartSource(SourceChoice.SAVED_TABLE, a.artifact_id)
        for a in workspace_manager.list_artifact_summaries(store)
        if a.kind.value == "table"
    ]
    stored = st.session_state.get(f"{w}.source")
    if stored is not None and stored not in options:
        options.append(stored)  # kept and explained, never replaced
    return st.selectbox(
        "Chart data from",
        options,
        format_func=lambda s: _source_label(store, s),
        key=f"{w}.source",
        help="The selected source, its applied filters, a work area's latest result, or a "
        "saved table. Choosing one here does not change the page's source.",
    )


def _pick(label: str, key: str, infos, kinds, *, optional: bool = False) -> str:
    """A column of fitting stored type; a stored choice that no longer fits is flagged."""
    fitting = [n for n, i in infos.items() if kinds is None or i.kind in kinds]
    stored = st.session_state.get(key)
    options = ([NONE] if optional else []) + fitting
    if stored and stored not in options:
        options.append(stored)
    if not options:
        st.caption(f"{label}: no column of this input fits.")
        return ""
    value = st.selectbox(
        label,
        options,
        key=key,
        format_func=lambda n: (
            "(none)" if n == NONE else (n if n in fitting else f"{n} (does not fit here)")
        ),
    )
    return "" if value == NONE else value


def _measure(w: str, infos, chart_type: ChartType) -> Measure | None:
    functions = MEASURES[chart_type]
    state = st.session_state
    if state.get(f"{w}.function") not in functions:
        state[f"{w}.function"] = AggFunction.ROW_COUNT
    cells = st.columns([3, 3, 4])
    function = AggFunction(
        cells[0].selectbox(
            "Measure",
            functions,
            format_func=lambda f: AggFunction(f).label,
            key=f"{w}.function",
        )
    )
    column = None
    if function.needs_column:
        with cells[1]:
            kinds = FUNCTIONS[function] if function in COUNTS else FUNCTIONS[function] - DATES
            column = _pick("Measure column", f"{w}.mcolumn", infos, frozenset(kinds)) or None
        if column is None:
            return None
    default = measure_name(function, column)
    name = st.session_state.get(f"{w}.mname", "")  # under Advanced chart settings
    return Measure(function, column, name.strip() or default)


def _render_settings(store, w: str, chart_type: ChartType, source: ChartSource, infos):
    state = st.session_state
    values: dict = {"chart_type": chart_type, "source": source}
    measure = None
    plot = PlotMode(state.get(f"{w}.plot", PlotMode.MEASURE))
    if chart_type in VALUE_CHARTS:
        plot = PlotMode(
            st.radio(
                "Plot",
                tuple(PlotMode),
                format_func=lambda m: PlotMode(m).label,
                horizontal=True,
                key=f"{w}.plot",
                help="Existing values: each row is one category (or point), and a column is "
                "drawn as it is. Calculate a measure: rows are grouped by category and a "
                "measure such as Sum or Average is computed for each group.",
            )
        )
        values["plot"] = plot
        st.caption(
            "Each category (or point) must be one row; a repeated one needs a measure."
            if plot is PlotMode.VALUES
            else "Rows are grouped by category, and the measure is calculated for each group."
        )
    plotting_values = plot is PlotMode.VALUES and chart_type in VALUE_CHARTS
    left, right = st.columns(2)
    if chart_type in (ChartType.BAR, ChartType.DONUT):
        with left:
            values["category"] = _pick("X axis (categories)", f"{w}.category", infos, None)
        if plotting_values:
            with right:
                values["y"] = _pick("Y axis (values)", f"{w}.y", infos, NUMBERS)
        else:
            measure = _measure(w, infos, chart_type)
    elif chart_type is ChartType.LINE:
        state.setdefault(f"{w}.x_axis", XAxis.DATE)
        with left:
            x_axis = XAxis(
                st.radio(
                    "X axis holds",
                    tuple(XAxis),
                    format_func=lambda a: {
                        "date": "Dates" if plotting_values else "Dates (periods)",
                        "number": "Numbers",
                    }[a],
                    horizontal=True,
                    key=f"{w}.x_axis",
                )
            )
            values["x_axis"] = x_axis
            kinds = DATES if x_axis is XAxis.DATE else NUMBERS
            values["x"] = _pick("X axis", f"{w}.x", infos, kinds)
        with right:
            if plotting_values:
                values["y"] = _pick("Y axis (values)", f"{w}.y", infos, NUMBERS)
            elif x_axis is XAxis.DATE:
                state.setdefault(f"{w}.period", Period.MONTH)
                values["period"] = st.selectbox(
                    "Period",
                    tuple(Period),
                    format_func=lambda p: Period(p).label,
                    key=f"{w}.period",
                )
        if not plotting_values:
            measure = _measure(w, infos, chart_type)
    elif chart_type is ChartType.SCATTER:
        with left:
            values["x"] = _pick("X axis", f"{w}.x", infos, NUMBERS | DATES)
        with right:
            values["y"] = _pick("Y axis", f"{w}.y", infos, NUMBERS)
    elif chart_type is ChartType.HISTOGRAM:
        with left:
            values["value"] = _pick("Values", f"{w}.value", infos, NUMBERS)
    else:  # BOX
        with left:
            values["value"] = _pick("Values", f"{w}.value", infos, NUMBERS)
        with right:
            values["category"] = _pick(
                "Groups (optional)", f"{w}.category", infos, None, optional=True
            )
    values.update(_advanced(w, chart_type, plotting_values, measure, infos, values))
    if measure is not None:
        values["measure"] = measure
    values["window_start"] = int(state.get(f"{w}.window_start", 0))
    config = ChartConfig(**values)
    problems = list(chart_problems(config, tuple(infos.values())))
    if chart_type in MEASURES and not plotting_values and measure is None:
        problems.append("Choose the measure's column.")
    return (None, problems) if problems else (config, [])


def _advanced(w: str, chart_type: ChartType, plotting_values: bool, measure, infos, values):
    """Optional and advanced settings, in a popover (closed by default)."""
    state = st.session_state
    options: dict = {}
    with st.popover("Advanced chart settings", icon=":material/tune:"):
        if chart_type in (ChartType.BAR, ChartType.LINE):
            options["series"] = _pick(
                "Series (optional)", f"{w}.series", infos, None, optional=True
            )
        elif chart_type is ChartType.SCATTER:
            options["series"] = _pick(
                "Colour (optional)", f"{w}.series", infos, None, optional=True
            )
        if chart_type in (ChartType.BAR, ChartType.BOX):
            options.update(
                _window_settings(w, chart_type, bool(values.get("category")), plotting_values)
            )
        if chart_type is ChartType.HISTOGRAM:
            state.setdefault(f"{w}.bins", Bins.AUTO)
            bins = Bins(
                st.radio(
                    "Bins",
                    tuple(Bins),
                    format_func=lambda b: {
                        "auto": "Automatic",
                        "count": "Number of bins",
                        "width": "Bin width",
                    }[b],
                    horizontal=True,
                    key=f"{w}.bins",
                )
            )
            options["bins"] = bins
            if bins is Bins.COUNT:
                state.setdefault(f"{w}.bin_count", 20)
                options["bin_count"] = int(
                    st.number_input(
                        "Number of bins",
                        min_value=BIN_COUNTS[0],
                        max_value=BIN_COUNTS[1],
                        step=1,
                        key=f"{w}.bin_count",
                    )
                )
            elif bins is Bins.WIDTH:
                options["bin_width"] = st.text_input(
                    "Bin width", key=f"{w}.bin_width", placeholder="For example 10 or 0.5"
                )
        if measure is not None:
            st.text_input(
                "Measure name",
                key=f"{w}.mname",
                placeholder=measure_name(measure.function, measure.column),
                max_chars=100,
            )
        draft = ChartConfig(**{**values, **options, "measure": measure})
        title = st.text_input(
            "Title",
            key=f"{w}.title",
            placeholder=draft.default_title(),
            max_chars=MAX_TITLE,
        )
        options["title"] = title.strip()
    return options


def _window_settings(
    w: str, chart_type: ChartType, grouped: bool, plotting_values: bool = False
) -> dict:
    state = st.session_state
    if chart_type is ChartType.BOX and not grouped:
        return {}
    options: dict = {}
    if chart_type is ChartType.BAR:
        state.setdefault(f"{w}.orientation", Orientation.VERTICAL)
        options["orientation"] = st.radio(
            "Bars",
            tuple(Orientation),
            format_func=str.capitalize,
            key=f"{w}.orientation",
            horizontal=True,
        )
        state.setdefault(f"{w}.bar_mode", BarMode.GROUPED)
        options["bar_mode"] = st.radio(
            "Series bars",
            tuple(BarMode),
            format_func=str.capitalize,
            key=f"{w}.bar_mode",
            horizontal=True,
        )
    state.setdefault(f"{w}.sort", SortOrder.VALUE)
    options["sort"] = st.radio(
        "Order",
        tuple(SortOrder),
        format_func=lambda s: {"value": "Largest first", "category": "By category"}[s],
        key=f"{w}.sort",
        horizontal=True,
        help="Box groups are ranked by their median; with series, existing values are "
        "ranked by each category's largest value.",
    )
    state.setdefault(f"{w}.window", DEFAULT_WINDOW)
    options["window"] = int(
        st.number_input(
            "Categories at a time",
            min_value=WINDOW_SIZES[0],
            max_value=WINDOW_SIZES[1],
            step=1,
            key=f"{w}.window",
        )
    )
    if plotting_values:
        st.caption(
            "Existing values are never combined: categories outside the window are left "
            "out, and the chart says how many."
        )
        options["include_other"] = False
        return options
    state.setdefault(f"{w}.include_other", True)
    options["include_other"] = st.checkbox(
        "Combine the categories not shown into Other",
        key=f"{w}.include_other",
        help="Other is recomputed from the rows of those categories. When off, they are "
        "left out of the chart, and the chart says how many.",
    )
    return options


# --- Callbacks (run before the page is drawn) ----------------------------------------


def _clear_settings(base: str) -> None:
    prefix = f"{base}.w."
    for widget in [k for k in st.session_state if str(k).startswith(prefix)]:
        del st.session_state[widget]


def _reset_to_applied(store, base: str) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.VISUALIZATIONS)
    if summary is None:
        return
    config = ChartConfig.from_config(summary.config)
    _clear_settings(base)
    state = st.session_state
    w = f"{base}.w"
    state[f"{w}.type"] = config.chart_type
    state[f"{w}.source"] = config.source
    state[f"{w}.plot"] = config.plot
    state[f"{w}.plot_keep"] = True  # the restored mode is not replaced by the default
    for name in ("category", "series", "x", "y", "value"):
        if getattr(config, name):
            state[f"{w}.{name}"] = getattr(config, name)
    for name in (
        "x_axis",
        "period",
        "orientation",
        "bar_mode",
        "sort",
        "window",
        "include_other",
        "bins",
        "bin_count",
        "bin_width",
        "window_start",
    ):
        state[f"{w}.{name}"] = getattr(config, name)
    if config.measure is not None:
        state[f"{w}.function"] = config.measure.function
        if config.measure.column:
            state[f"{w}.mcolumn"] = config.measure.column
        defaults = {
            measure_name(config.measure.function, config.measure.column),
            config.measure.function.default_name(config.measure.column),  # older charts
        }
        state[f"{w}.mname"] = "" if config.measure.name in defaults else config.measure.name
    state[f"{w}.title"] = config.title


def _move_window(store, base: str, step: int) -> None:
    w = f"{base}.w"
    state = st.session_state
    size = int(state.get(f"{w}.window", DEFAULT_WINDOW))
    state[f"{w}.window_start"] = max(0, int(state.get(f"{w}.window_start", 0)) + step * size)
    store[PAGE_KEY] = True  # generate again if the chart is current and otherwise unchanged


# --- Actions and result --------------------------------------------------------------


def _generate(store, selected: SourceRef, config: ChartConfig) -> None:
    try:
        result = workspace_manager.run_chart(store, selected, config)
    except (AnalysisError, NoActiveDatasetError) as error:
        st.error(
            "The chart was not generated, and the previous chart is kept. "
            f"{components.literal(str(error))}",
            icon=":material/error:",
        )
    except Exception as error:  # an unexpected failure must not crash the page
        log_failure(logger, "Chart generation failed on %s", selected, error=error)
        st.error(
            "The chart was not generated because of an unexpected error. The previous chart "
            "and the settings are kept.",
            icon=":material/error:",
        )
    else:
        st.success(f"Generated the {result.label.lower()}.", icon=":material/check_circle:")


def _render_actions(store, selected: SourceRef, base: str, config: ChartConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.VISUALIZATIONS)
    run, reset, clear = st.columns(3)
    clicked = run.button(
        "Generate chart",
        type="primary",
        icon=":material/insert_chart:",
        key=f"{base}.run",
        disabled=config is None,
        help="Computes the chart from the chosen data. Nothing is drawn until you click.",
    )
    reset.button(
        "Reset to applied settings",
        key=f"{base}.reset",
        disabled=summary is None,
        on_click=_reset_to_applied,
        args=(store, base),
        help="Replaces the settings above with the ones the current chart used.",
    )
    clear.button(
        "Clear all settings",
        key=f"{base}.clear",
        on_click=_clear_settings,
        args=(base,),
        help="Empties the settings above. The chart stays.",
    )
    paged = store.pop(PAGE_KEY, False)
    if clicked and config is not None:
        _generate(store, selected, config)
    elif paged and config is not None and summary is not None:
        applied = ChartConfig.from_config(summary.config)
        status = workspace_manager.freshness(store, summary.provenance)
        same = ChartConfig.from_config({**config.to_config(), "window_start": applied.window_start})
        if status.is_current and same == applied:
            _generate(store, selected, config)  # the same data, another window
        else:
            st.info(
                "The window moved in the settings only: the chart is Outdated or its other "
                "settings changed, so generate it to show these categories.",
                icon=":material/info:",
            )


def _render_result(store, selected: SourceRef, base: str, config: ChartConfig | None) -> None:
    summary = workspace_manager.get_result_summary(store, WorkArea.VISUALIZATIONS)
    if summary is None:
        st.caption("Generate a chart to see it here. Nothing has been generated yet.")
        return
    applied = ChartConfig.from_config(summary.config)
    input_label = workspace_manager.provenance_label(summary.provenance)
    status = workspace_manager.get_result_status(
        store,
        WorkArea.VISUALIZATIONS,
        selected_input=workspace_manager.chart_status_input(store, selected, applied.source),
        draft_config=config.to_config() if config is not None else None,
    )
    st.markdown("**Chart**")
    st.caption(f"Computed from {components.literal(input_label)}")
    analysis_ui.status_notes(
        status, input_label, draft_valid=config is not None, action="the chart"
    )
    data = workspace_manager.get_result_rows(store, WorkArea.VISUALIZATIONS, 0, summary.rows)
    details = dict(summary.details)
    draw(applied, data, details, key=f"{base}.figure.{summary.result_id}")
    if applied.chart_type in (ChartType.BAR, ChartType.BOX) and details.get("categories"):
        _window_controls(store, base, details)
    st.caption(f"Applied: {components.literal(_describe(applied))}")
    with st.expander("Chart data", expanded=False):
        explorer.dataset_explorer(
            label="Chart data",
            row_count=summary.rows,
            column_count=summary.columns,
            read_rows=lambda start, stop: workspace_manager.get_result_rows(
                store, WorkArea.VISUALIZATIONS, start, stop
            ),
            key=f"{base}.explorer.{summary.result_id}",
            position_key=POSITION_KEY,
        )
    current = status.freshness.is_current
    analysis_outputs.render_save(
        store,
        WorkArea.VISUALIZATIONS,
        base,
        current=current,
        saved_key=SAVED_KEY,
        save=lambda name: workspace_manager.save_chart(store, name),
    )
    analysis_outputs.render_export(
        store,
        base,
        export_manager.result_key(WorkArea.VISUALIZATIONS),
        current=current,
        file_name=f"Chart data - {applied.display_title}",
        sheet_name="Chart data",
    )


def _window_controls(store, base: str, details: dict) -> None:
    start, end, total = details["window_start"], details["window_end"], details["categories"]
    earlier, label, later = st.columns([1, 3, 1])
    earlier.button(
        "Previous",
        icon=":material/chevron_left:",
        key=f"{base}.previous",
        disabled=start == 0,
        on_click=_move_window,
        args=(store, base, -1),
    )
    label.caption(f"Categories {start + 1:,}–{end:,} of {total:,}")
    later.button(
        "Next",
        icon=":material/chevron_right:",
        key=f"{base}.next",
        disabled=end >= total,
        on_click=_move_window,
        args=(store, base, 1),
    )


def _describe(config: ChartConfig) -> str:
    parts = [f"{config.chart_type.label} chart", f"“{config.display_title}”"]
    if config.plots_values:
        parts.append(f"existing values of {config.y}, drawn as they are")
    elif config.measure is not None:
        parts.append(config.measure.describe())
    return " · ".join(parts)


def draw(config: ChartConfig, data: pd.DataFrame, details: dict, *, key: str) -> None:
    """The figure (or why there is none) and what it leaves out, combines, or samples."""
    if config.chart_type is ChartType.DONUT and details.get("zero_total"):
        st.info(
            "Every value is 0 (or there is none), so there is no total to divide into "
            "slices. The chart data lists the categories.",
            icon=":material/info:",
        )
    elif len(data) == 0:
        st.info("There is nothing to draw: no row qualifies.", icon=":material/info:")
    else:
        st.plotly_chart(
            charts_ui.figure(config, data, details),
            theme=None,
            config=charts_ui.png_config(config.display_title),
            key=key,
        )
        undrawn = charts_ui.undrawn_values(config, data)
        if undrawn:
            st.warning(
                f"{_count(undrawn, 'value')} cannot be drawn (too large for floating point, or "
                "not finite), so the figure leaves "
                + ("it" if undrawn == 1 else "them")
                + " out. The chart data holds every value exactly.",
                icon=":material/visibility_off:",
            )
    for kind, text in _notes(config, details):
        (st.warning if kind == "warning" else st.caption)(text)


def _count(number: int, word: str, plural: str | None = None) -> str:
    return f"{number:,} {word if number == 1 else (plural or word + 's')}"


def _notes(config: ChartConfig, details: dict) -> list[tuple[str, str]]:
    notes: list[tuple[str, str]] = []
    kind = config.chart_type
    excluded = details.get("excluded_rows", 0)
    if excluded:
        notes.append(
            ("caption", f"{_count(excluded, 'row')} left out: {details.get('excluded_reason')}.")
        )
    if kind is ChartType.SCATTER:
        eligible, shown = details.get("eligible_rows", 0), details.get("shown_points", 0)
        if details.get("sampled"):
            notes.append(
                (
                    "warning",
                    f"Showing a random sample of {shown:,} of {eligible:,} eligible rows "
                    "(a fixed seed, so the same data gives the same points). The chart data "
                    "holds these sampled points, not the whole source.",
                )
            )
        else:
            notes.append(("caption", f"Every eligible row is shown: {_count(shown, 'point')}."))
    other = details.get("other_categories", 0)
    if other and kind is not ChartType.DONUT:
        notes.append(
            (
                "caption",
                f"{_count(other, 'category', 'categories')} not in the window "
                + ("is" if other == 1 else "are")
                + " combined in Other, recomputed from their rows.",
            )
        )
    if kind is ChartType.DONUT and other:
        notes.append(
            (
                "caption",
                f"The smaller {_count(other, 'category', 'categories')} "
                + ("is" if other == 1 else "are")
                + " combined in Other, so the shares cover the whole total.",
            )
        )
    left_out = details.get("left_out_categories", 0)
    values_plot = details.get("plot") == "values"
    if left_out:
        notes.append(
            (
                "warning",
                f"{_count(left_out, 'category', 'categories')} "
                f"({_count(details.get('left_out_rows', 0), 'row')}) "
                + ("is" if left_out == 1 else "are")
                + (
                    " not shown: move the window (existing values are never combined into Other)."
                    if values_plot
                    else " not shown: move the window or combine them into Other."
                ),
            )
        )
    if details.get("series_left_out"):
        notes.append(
            (
                "warning",
                f"{_count(details['series_left_out'], 'series', 'series')} not shown: at most "
                "8 series are drawn, and existing values are never combined.",
            )
        )
    if values_plot:
        notes.append(("caption", "Existing values are drawn as they are: nothing is calculated."))
    if details.get("series_in_other"):
        notes.append(
            (
                "caption",
                f"{_count(details['series_in_other'], 'series', 'series')} with the fewest rows "
                "are combined in Other.",
            )
        )
    if details.get("no_value_categories"):
        notes.append(
            (
                "caption",
                f"{_count(details['no_value_categories'], 'category', 'categories')} "
                "with no value to add up are not drawn.",
            )
        )
    if details.get("outliers_total", 0) > details.get("outliers_shown", 0):
        notes.append(
            (
                "caption",
                f"{details['outliers_shown']:,} of {details['outliers_total']:,} outliers are "
                "drawn (a reproducible sample); the statistics use every value.",
            )
        )
    if details.get("partial_periods"):
        notes.append(
            (
                "warning",
                "Partial periods: " + ", ".join(details["partial_periods"]) + ". The data "
                "begins or ends inside them.",
            )
        )
    if details.get("empty_periods"):
        notes.append(
            (
                "caption",
                f"{_count(details['empty_periods'], 'period')} with no data: gaps in the line.",
            )
        )
    if details.get("constant"):
        notes.append(("caption", "Every value is the same, so one bin holds them all."))
    if details.get("unordered"):
        notes.append(
            (
                "caption",
                "The categories cannot be ordered, so they keep the order they first appear in.",
            )
        )
    if kind is ChartType.BOX:
        notes.append(
            (
                "caption",
                "Quartiles by linear interpolation (as Excel's QUARTILE.INC); whiskers reach "
                "the furthest values within 1.5 × the interquartile range.",
            )
        )
    return [(k, components.literal(t)) for k, t in notes]


# --- Saved charts --------------------------------------------------------------------


def _render_saved(store, base: str) -> None:
    saved = workspace_manager.list_saved_charts(store)
    st.markdown("**Saved charts**")
    if not saved:
        st.caption("No saved charts yet. Save a generated chart to keep it as it is.")
        return
    ids = [a.artifact_id for a in saved]
    names = {a.artifact_id: a.name for a in saved}
    choice_key = f"{base}.saved_choice"
    if st.session_state.get(choice_key) not in ids:
        st.session_state[choice_key] = ids[-1]
    chosen = st.selectbox("Saved chart", ids, format_func=names.get, key=choice_key)
    artifact = workspace_manager.get_artifact(store, chosen)
    status = workspace_manager.freshness(store, artifact.provenance)
    config = ChartConfig.from_config(artifact.config["settings"])
    details = dict(artifact.config["details"])
    st.caption(
        f"Saved {artifact.created_at:%Y-%m-%d %H:%M} UTC from "
        f"{components.literal(workspace_manager.provenance_label(artifact.provenance))}. "
        "Drawn from its saved chart data, never recalculated."
    )
    analysis_ui.freshness_badge(status)
    analysis_ui.outdated_warning(status, what="This saved chart")
    draw(config, artifact.data, details, key=f"{base}.saved_figure.{chosen}")
    analysis_outputs.render_export(
        store,
        f"{base}.saved",
        f"artifact:{chosen}",
        current=status.is_current,
        file_name=f"Chart data - {artifact.name}",
        sheet_name="Chart data",
    )
