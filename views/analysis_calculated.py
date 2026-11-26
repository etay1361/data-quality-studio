"""Calculated Columns work area of the Analysis page (PRODUCT_SPEC.md, section 8.3).

The area's output is the Enriched workspace (no temporary result is kept). Without one,
the user picks its base (Original, Cleaned, or a saved table that does not depend on
it) and creates it explicitly; it is then a source like the others, available at once,
and the selected source is not switched.

With a workspace: its base as recorded, revision, size, and freshness; Regenerate
(explicit, only while Outdated) and Discard (confirmed, naming what becomes Outdated);
the calculated columns with Edit and Remove (confirmed, naming the columns that use it,
which are removed with it); the guided builder; the data (paged), saving as a named
table, and quick export.

Builder: category, operation, operands (a column of a fitting type, or a typed value
where the operation allows one), options, and the output name. Preview is explicit and
changes nothing; a preview is shown only while its settings and the workspace revision
are the ones it was computed for. Add column and Save changes compute on every row
(never the preview) and are disabled while the workspace is Outdated: it must be
regenerated first. Widget keys share one prefix, so the builder is cleared by removing
them in a callback, before widgets are drawn.
"""

import logging
from typing import Final

import streamlit as st

from core.analysis.calculations import (
    calculation_problems,
    definition_of,
    dependents,
    name_problems,
    outcome_notes,
)
from core.common.analysis_types import CalculationKind, SourceRef, WorkArea
from core.common.calculation_types import (
    DATE_PARTS,
    MAX_OUTPUT_NAME,
    MAX_PARTS,
    Calculation,
    Operand,
    Operation,
    operations_for,
)
from core.common.exceptions import AnalysisError, NoActiveDatasetError
from core.common.filter_types import ColumnInfo
from state import session_manager, workspace_manager
from ui import analysis as analysis_ui
from ui import components, explorer
from views import analysis_outputs

DRAFT_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.draft")
PREVIEW_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.preview")
PENDING_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.pending")
MESSAGE_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.message")
CLEAR_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.clear")
EXPORT_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.export")
POSITION_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.first_row")
SAVED_KEY: Final = session_manager.dataset_scoped_key("analysis.calculated.saved")
CATEGORIES: Final = {
    CalculationKind.NUMERIC: "Number",
    CalculationKind.TEXT: "Text",
    CalculationKind.DATE: "Date",
}
PREVIEW_ROWS: Final = 25

logger = logging.getLogger(__name__)


def render(store, selected: SourceRef, key: str) -> None:
    base = f"{key}.calculated"
    message = store.pop(MESSAGE_KEY, None)  # the message of the change just made, once
    if message:
        st.success(components.literal(message), icon=":material/check_circle:")
    summary = workspace_manager.get_enriched_summary(store)
    if summary is None:
        _render_create(store, selected, base)
        return
    _render_status(store, base, summary)
    _render_columns(store, base, summary)
    _render_builder(store, base, summary)
    _render_data(store, base, summary)


def _done(store, message: str) -> None:
    """Keep the message, forget previews and pending actions, and draw the page again
    so the source selector above lists the sources as they are now."""
    store[MESSAGE_KEY] = message
    for stale in (PREVIEW_KEY, PENDING_KEY, EXPORT_KEY):
        store.pop(stale, None)
    st.rerun()


def _failed(error: Exception, what: str, context: object) -> None:
    if isinstance(error, AnalysisError | NoActiveDatasetError):
        st.error(
            f"{what} Nothing was changed. {components.literal(str(error))}",
            icon=":material/error:",
        )
    else:  # an unexpected failure must not crash the page or change state
        logger.exception("Calculated Columns: %s failed (%s)", what, context)
        st.error(
            f"{what} Nothing was changed: an unexpected error occurred.",
            icon=":material/error:",
        )


# --- Creating the workspace ----------------------------------------------------------


def _render_create(store, selected: SourceRef, base: str) -> None:
    st.caption(
        "No Enriched workspace yet. It is a separate copy of one source where calculated "
        "columns are added; Original and Cleaned never change. Nothing has been created."
    )
    options = workspace_manager.enriched_base_options(store)
    refs = [option.ref for option in options]
    labels = {option.ref: option.label for option in options}
    choice_key = f"{base}.base"
    if st.session_state.get(choice_key) not in refs:
        st.session_state[choice_key] = selected if selected in refs else SourceRef.cleaned()
    choice = st.selectbox(
        "Build on",
        refs,
        format_func=labels.get,
        key=choice_key,
        help="Original, Cleaned, or a saved table that was not computed from the Enriched "
        "workspace.",
    )
    if st.button(
        "Create Enriched workspace",
        type="primary",
        icon=":material/table_view:",
        key=f"{base}.create",
    ):
        try:
            created = workspace_manager.create_enriched(store, choice)
        except Exception as error:
            _failed(error, "The Enriched workspace was not created.", choice)
        else:
            _done(
                store,
                f"Created the Enriched workspace on "
                f"{workspace_manager.provenance_label(created.provenance)}. It is now "
                "available as an analysis source; the selected source is unchanged.",
            )


# --- Status, regeneration, and discarding --------------------------------------------


def _render_status(store, base: str, summary) -> None:
    st.markdown("**Enriched workspace**")
    st.caption(f"Built on {components.literal(summary.base_label)} · revision {summary.revision}")
    analysis_ui.freshness_badge(summary.freshness)
    analysis_ui.outdated_warning(summary.freshness, what="The Enriched workspace")
    analysis_ui.enriched_counts(summary.rows, summary.column_count, len(summary.columns))
    outdated = not summary.freshness.is_current
    regenerate, discard = st.columns(2)
    if regenerate.button(
        "Regenerate",
        type="primary" if outdated else "secondary",
        icon=":material/refresh:",
        key=f"{base}.regenerate",
        disabled=not outdated,
        help="Reapplies every calculated column to the base's current data. Only needed "
        "when the base changed; if anything fails, the workspace is kept as it is.",
    ):
        try:
            rebuilt = workspace_manager.regenerate_enriched(store)
        except Exception as error:
            _failed(error, "The Enriched workspace was not regenerated.", summary.revision)
        else:
            _done(store, f"Regenerated the Enriched workspace (revision {rebuilt.revision}).")
    discard.button(
        "Discard workspace",
        icon=":material/delete:",
        key=f"{base}.discard",
        on_click=_ask,
        args=(store, ("discard",)),
        help="Removes the Enriched workspace and its calculated columns. Asks first.",
    )
    if store.get(PENDING_KEY) == ("discard",):
        users = workspace_manager.enriched_users(store)
        with st.container(border=True):
            st.warning(
                "Discard the Enriched workspace and its "
                f"{_count(len(summary.columns), 'calculated column')}? "
                "Original and Cleaned are not changed. "
                + analysis_ui.affected_text(users.results, users.tables),
                icon=":material/warning:",
            )
            yes, no = st.columns(2)
            if yes.button("Discard", type="primary", key=f"{base}.discard_yes"):
                try:
                    workspace_manager.discard_enriched(store)
                except Exception as error:
                    _failed(error, "The Enriched workspace was not discarded.", "discard")
                else:
                    _clear_builder(store, base)
                    _done(store, "Discarded the Enriched workspace.")
            no.button("Cancel", key=f"{base}.discard_no", on_click=_cancel, args=(store,))


def _ask(store, action: tuple) -> None:
    store[PENDING_KEY] = action


def _cancel(store) -> None:
    store.pop(PENDING_KEY, None)


# --- Calculated columns --------------------------------------------------------------


def _render_columns(store, base: str, summary) -> None:
    st.markdown("**Calculated columns**")
    columns = summary.columns
    if not columns:
        st.caption("No calculated columns yet. Add one below.")
    outdated = not summary.freshness.is_current
    for position, column in enumerate(columns):
        try:
            description = definition_of(column).describe()
        except AnalysisError as error:
            description = f"Cannot be read: {error}"
        users = dependents(columns, column.name)
        text, edit, remove = st.columns([6, 1, 1])
        text.markdown(
            f"**{components.literal(column.name)}** · {CATEGORIES[column.kind]}  \n"
            f"{components.literal(description)}"
            + (f"  \nUsed by: {components.literal(', '.join(users))}" if users else "")
        )
        edit.button(
            "Edit",
            key=f"{base}.edit.{position}",
            disabled=outdated,
            on_click=_start_edit,
            args=(store, base, column),
            help="Regenerate the workspace first." if outdated else "Change this column.",
        )
        remove.button(
            "Remove",
            key=f"{base}.remove.{position}",
            on_click=_ask,
            args=(store, ("remove", column.name)),
            help="Asks first, naming the columns that use it.",
        )
        pending = store.get(PENDING_KEY)
        if pending == ("remove", column.name):
            _confirm_remove(store, base, column.name, users)


def _confirm_remove(store, base: str, name: str, users: tuple[str, ...]) -> None:
    affected = workspace_manager.enriched_users(store)
    removed = (name, *users)
    with st.container(border=True):
        cascade = (
            f" It is used by {', '.join(f'“{components.literal(u)}”' for u in users)}, "
            "which would stop working, so they are removed with it."
            if users
            else ""
        )
        st.warning(
            f"Remove “{components.literal(name)}”?{cascade} "
            + analysis_ui.affected_text(affected.results, affected.tables),
            icon=":material/warning:",
        )
        yes, no = st.columns(2)
        if yes.button(
            f"Remove {_count(len(removed), 'column')}",
            type="primary",
            key=f"{base}.remove_yes",
        ):
            try:
                done = workspace_manager.remove_calculated_columns(
                    store, name, with_dependents=True
                )
            except Exception as error:
                _failed(error, "The column was not removed.", name)
            else:
                if store.get(DRAFT_KEY, {}).get("editing") in done:
                    _clear_builder(store, base)
                _done(store, "Removed " + ", ".join(f"“{n}”" for n in done) + ".")
        no.button("Cancel", key=f"{base}.remove_no", on_click=_cancel, args=(store,))


# --- Builder -------------------------------------------------------------------------


def _draft(store) -> dict:
    draft = store.get(DRAFT_KEY)
    if draft is None:
        draft = {"parts": 2, "editing": None}
        store[DRAFT_KEY] = draft
    return draft


def _clear_builder(store, base: str) -> None:
    """Forget the builder's settings (in a callback, or before the builder is drawn)."""
    prefix = f"{base}.b."
    for widget_key in [k for k in st.session_state if str(k).startswith(prefix)]:
        del st.session_state[widget_key]
    store[DRAFT_KEY] = {"parts": 2, "editing": None}
    store.pop(PREVIEW_KEY, None)


def _start_edit(store, base: str, column) -> None:
    """Load a calculated column's definition into the builder (a callback)."""
    _clear_builder(store, base)
    calc = definition_of(column)
    state = st.session_state
    b = f"{base}.b"
    spec = calc.operation.spec
    store[DRAFT_KEY] = {"parts": max(2, len(calc.operands)), "editing": column.name}
    state[f"{b}.category"] = calc.kind
    state[f"{b}.operation"] = calc.operation
    for index, operand in enumerate(calc.operands):
        if operand.is_column:
            state[f"{b}.p{index}.mode"] = "Column"
            state[f"{b}.p{index}.column"] = operand.column
        else:
            state[f"{b}.p{index}.mode"] = "Value"
            state[f"{b}.p{index}.value"] = operand.value
    for option in spec.options:
        state[f"{b}.o.{option}"] = calc.option(option)
    state[f"{b}.name"] = "" if column.name == calc.default_name() else column.name


def _change_parts(store, delta: int) -> None:
    draft = _draft(store)
    draft["parts"] = min(MAX_PARTS, max(2, draft["parts"] + delta))


def _render_builder(store, base: str, summary) -> None:
    if store.pop(CLEAR_KEY, False):
        _clear_builder(store, base)
    draft = _draft(store)
    editing = draft.get("editing")
    if editing is not None and editing not in [c.name for c in summary.columns]:
        _clear_builder(store, base)
        draft = _draft(store)
        editing = None
    st.markdown(
        f"**Edit “{components.literal(editing)}”**" if editing else "**Add a calculated column**"
    )
    outdated = not summary.freshness.is_current
    if outdated:
        st.info(
            "The Enriched workspace is Outdated. Regenerate it before adding or changing "
            "calculations, so they use the current data.",
            icon=":material/update:",
        )
    infos = workspace_manager.enriched_columns(store)
    names = [info.name for info in infos]
    if editing:
        position = [c.name for c in summary.columns].index(editing)
        infos = infos[: len(infos) - len(summary.columns) + position]  # only earlier columns
    taken = [name for name in names if name != editing]
    calc, problems = _render_settings(store, base, draft, infos)
    name = ""
    if calc is not None:
        typed = st.text_input(
            "New column name",
            key=f"{base}.b.name",
            max_chars=MAX_OUTPUT_NAME,
            placeholder=calc.default_name(),
            help="Unique among the data's columns, ignoring case.",
        )
        name = typed.strip() or calc.default_name()
        found = [info.name for info in infos]
        ambiguous = sorted({n for n in found if found.count(n) > 1})
        problems = [*calculation_problems(calc, infos, ambiguous), *name_problems(name, taken)]
    if problems:
        st.error(
            "Fix these settings:\n\n"
            + "\n".join(f"- {components.literal(problem)}" for problem in problems),
            icon=":material/error:",
        )
    st.caption(analysis_ui.CALCULATION_NOTES)
    ready = calc is not None and not problems and not outdated
    _render_builder_actions(store, base, summary, calc if ready else None, name, editing)


def _render_settings(store, base: str, draft: dict, infos: tuple[ColumnInfo, ...]):
    """The category, operation, operands, and options; the calculation or problems."""
    state = st.session_state
    b = f"{base}.b"
    state.setdefault(f"{b}.category", CalculationKind.NUMERIC)
    category = CalculationKind(
        st.radio(
            "Category",
            tuple(CATEGORIES),
            format_func=lambda kind: CATEGORIES[CalculationKind(kind)],
            horizontal=True,
            key=f"{b}.category",
        )
    )
    operations = operations_for(category)
    if state.get(f"{b}.operation") not in operations:
        state[f"{b}.operation"] = operations[0]
    operation = Operation(
        st.selectbox(
            "Operation",
            operations,
            format_func=lambda op: Operation(op).label,
            key=f"{b}.operation",
        )
    )
    spec = operation.spec
    if spec.help:
        st.caption(components.literal(spec.help))
    count = draft["parts"] if spec.variadic else len(spec.slots)
    operands: list[Operand] = []
    problems: list[str] = []
    for index in range(count):
        slot = spec.slots[0] if spec.variadic else spec.slots[index]
        label = f"Part {index + 1}" if spec.variadic else slot.label
        operand, problem = _operand(f"{b}.p{index}", label, slot, infos)
        if problem:
            problems.append(f"{label}: {problem}")
        else:
            operands.append(operand)
    if spec.variadic:
        more, fewer = st.columns(2)
        more.button(
            "Add part",
            icon=":material/add:",
            key=f"{b}.more",
            disabled=count >= MAX_PARTS,
            on_click=_change_parts,
            args=(store, 1),
        )
        fewer.button(
            "Remove last part",
            icon=":material/remove:",
            key=f"{b}.fewer",
            disabled=count <= 2,
            on_click=_change_parts,
            args=(store, -1),
        )
    options = {name: _option(f"{b}.o.{name}", option) for name, option in spec.options.items()}
    if problems:
        return None, problems
    return Calculation(operation, tuple(operands), options), []


def _operand(prefix: str, label: str, slot, infos: tuple[ColumnInfo, ...]):
    state = st.session_state
    fitting = [info.name for info in infos if info.kind in slot.kinds]
    mode = "Column"
    cells = st.columns([2, 5])
    if slot.constant is not None:
        mode = cells[0].radio(label, ("Column", "Value"), key=f"{prefix}.mode", horizontal=True)
    else:
        cells[0].markdown(f"{components.literal(label)}  \n(column)")
    if mode == "Value":
        hint = {
            "number": "For example 1.2",
            "integer": "A whole number, for example 3",
            "text": "Any text",
            "date": "YYYY-MM-DD",
        }[slot.constant.value]
        value = cells[1].text_input(
            f"{label} value", key=f"{prefix}.value", placeholder=hint, max_chars=1_000
        )
        if value == "" and slot.constant.value != "text":
            return None, "enter a value."
        return Operand(value=value), None
    if state.get(f"{prefix}.column") not in fitting:
        # A choice left from another operation: start again from a fitting column.
        state.pop(f"{prefix}.column", None)
    if not fitting:
        cells[1].caption("No column of the data fits this operand.")
        return None, "no column of the data fits."
    column = cells[1].selectbox(f"{label} column", fitting, key=f"{prefix}.column")
    return Operand(column=column), None


def _option(key: str, option):
    state = st.session_state
    state.setdefault(key, option.default)
    if option.type == "integer":
        return int(
            st.number_input(
                option.label,
                min_value=option.minimum,
                max_value=option.maximum,
                step=1,
                key=key,
                help=option.help or None,
            )
        )
    if option.type == "choice":
        if state.get(key) not in option.choices:
            state[key] = option.default
        return st.selectbox(
            option.label,
            option.choices,
            format_func=lambda c: DATE_PARTS.get(c, str(c).capitalize()),
            key=key,
            help=option.help or None,
        )
    if option.type == "flag":
        return bool(st.checkbox(option.label, key=key, help=option.help or None))
    return st.text_input(option.label, key=key, max_chars=1_000, help=option.help or None)


def _render_builder_actions(
    store, base: str, summary, calc: Calculation | None, name: str, editing: str | None
) -> None:
    b = f"{base}.b"
    preview_cell, apply_cell, clear_cell = st.columns(3)
    preview_clicked = preview_cell.button(
        "Preview",
        icon=":material/visibility:",
        key=f"{b}.preview",
        disabled=calc is None,
        help="Computes the column on every row and shows the first rows. Changes nothing.",
    )
    apply_clicked = apply_cell.button(
        "Save changes" if editing else "Add column",
        type="primary",
        icon=":material/check:" if editing else ":material/add:",
        key=f"{b}.apply",
        disabled=calc is None,
        help="Computes the column on every row and keeps it in the Enriched workspace.",
    )
    clear_cell.button(
        "Cancel editing" if editing else "Clear",
        key=f"{b}.clear",
        on_click=_clear_builder,
        args=(store, base),
    )
    signature = (summary.workspace_id, summary.revision, calc, name, editing)
    if preview_clicked and calc is not None:
        try:
            preview = workspace_manager.preview_calculation(
                store, name, calc, replacing=editing, rows=PREVIEW_ROWS
            )
        except Exception as error:
            store.pop(PREVIEW_KEY, None)
            _failed(error, "The preview could not be computed.", name)
        else:
            store[PREVIEW_KEY] = {"signature": signature, "preview": preview}
    if apply_clicked and calc is not None:
        try:
            if editing:
                workspace_manager.update_calculated_column(store, editing, name, calc)
            else:
                workspace_manager.add_calculated_column(store, name, calc)
        except Exception as error:
            _failed(error, "The column was not saved.", name)
        else:
            store[CLEAR_KEY] = True
            what = f"Saved the changes to “{name}”." if editing else f"Added “{name}”."
            _done(store, what)
    _render_preview(store, signature)


def _render_preview(store, signature: tuple) -> None:
    stored = store.get(PREVIEW_KEY)
    if stored is None:
        return
    if stored["signature"] != signature:
        st.caption("The settings or the data changed since the preview. Preview again.")
        return
    preview = stored["preview"]
    st.markdown("**Preview**")
    st.dataframe(components.display_frame(preview.data), hide_index=True)
    shown = len(preview.data)
    st.caption(
        f"The first {shown:,} of {_count(preview.rows, 'row')}. "
        f"Missing results in all rows: {preview.missing:,}. Nothing has been added yet."
    )
    for note in outcome_notes(dict(preview.counts)):
        st.caption(components.literal(note))


# --- Data, saving, and export --------------------------------------------------------


def _render_data(store, base: str, summary) -> None:
    st.markdown("**Enriched data**")
    current = summary.freshness.is_current
    explorer.dataset_explorer(
        label="Enriched workspace",
        row_count=summary.rows,
        column_count=summary.column_count,
        read_rows=lambda start, stop: workspace_manager.get_enriched_rows(store, start, stop),
        key=f"{base}.explorer.{summary.workspace_id}.{summary.revision}",
        position_key=POSITION_KEY,
    )
    analysis_outputs.render_save(
        store,
        WorkArea.CALCULATED_COLUMNS,
        base,
        current=current,
        saved_key=SAVED_KEY,
        save=lambda name: workspace_manager.save_enriched_table(store, name),
    )

    def load():
        enriched = workspace_manager.get_enriched(store)
        if enriched is None:
            return None
        return f"{enriched.workspace_id}:{enriched.revision}", enriched.data

    analysis_outputs.render_export(
        store,
        WorkArea.CALCULATED_COLUMNS,
        base,
        f"{summary.workspace_id}:{summary.revision}",
        current=current,
        export_key=EXPORT_KEY,
        file_name="Enriched data",
        sheet_name="Enriched data",
        load=load,
    )


def _count(number: int, word: str) -> str:
    return f"{number:,} {word}" + ("" if number == 1 else "s")
