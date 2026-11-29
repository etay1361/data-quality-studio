"""Measure rows of the Analysis page, shared by Group By and Trend Analysis.

Each measure is a row (function, column, output name, remove) with a stable ID kept in
the caller's dataset-scoped draft (``{"measures": [ids], "next": n}``), so adding or
removing one never moves another's widgets. Callbacks set widget values before widgets
are drawn, and widgets get no defaults. A column that no longer fits stays as it is and
is flagged.
"""

import streamlit as st

from core.common.aggregation_types import FUNCTIONS, AggFunction, Measure
from core.common.filter_types import ColumnInfo


def draft(store, key: str) -> dict:
    current = store.get(key)
    if current is None:
        current = {"measures": [1], "next": 1}  # starts with one measure (Row count)
        store[key] = current
    return current


def _new_id(store, key: str) -> int:
    current = draft(store, key)
    current["next"] += 1
    return current["next"]


def render_measures(
    store, key: str, base: str, infos: dict[str, ColumnInfo]
) -> tuple[list[Measure], list[str]]:
    """The measure rows and the Add button; the complete measures, and problems."""
    st.markdown("**Measures**")
    measures: list[Measure] = []
    problems: list[str] = []
    rows = draft(store, key)["measures"]
    for number, row in enumerate(rows, start=1):
        measure, problem = _measure_row(store, key, f"{base}.m{row}", row, infos)
        if problem:
            problems.append(f"Measure {number}: {problem}")
        elif measure is not None:
            measures.append(measure)
    if not rows:
        st.caption("No measures yet.")
    st.button(
        "Add measure",
        icon=":material/add:",
        key=f"{base}.add",
        on_click=_add_measure,
        args=(store, key),
    )
    return measures, problems


def _measure_row(store, key: str, prefix: str, row: int, infos: dict[str, ColumnInfo]):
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
        args=(store, key, row),
    )
    if problem:
        return None, problem
    return Measure(function, column, name.strip() or default), None


def _add_measure(store, key: str) -> None:
    draft(store, key)["measures"].append(_new_id(store, key))


def _remove_measure(store, key: str, row: int) -> None:
    rows = draft(store, key)["measures"]
    if row in rows:
        rows.remove(row)


def clear_measures(store, key: str) -> None:
    """No measure rows (a callback)."""
    store[key] = {"measures": [], "next": draft(store, key)["next"]}


def load_measures(store, key: str, base: str, measures) -> None:
    """Measure rows holding ``measures`` (a callback, before widgets are drawn)."""
    state = st.session_state
    current = {"measures": [], "next": draft(store, key)["next"]}
    store[key] = current
    for measure in measures:
        row = _new_id(store, key)
        current["measures"].append(row)
        prefix = f"{base}.m{row}"
        state[f"{prefix}.function"] = measure.function
        if measure.column is not None:
            state[f"{prefix}.column"] = measure.column
        default = measure.function.default_name(measure.column)
        state[f"{prefix}.name"] = "" if measure.name == default else measure.name
