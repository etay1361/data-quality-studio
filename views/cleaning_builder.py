"""Cleaning action builder on the Cleaning page (a page helper, not a page).

Lets the user choose one action and its settings and returns the configured operation
(``core.cleaning``), or None while the settings are incomplete or invalid. Building an
operation changes nothing; previewing and applying go through ``state.cleaning_manager``.

Only the settings of the selected action are shown, and the column lists offer the
columns that suit it (by storage type); the operations themselves still validate every
setting against the data. Typed values (fill values, values to find or replace with)
are read according to the type of the selected columns, so ``1`` means the number 1 in
a numeric column and the text "1" in a text column.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

import pandas as pd
import streamlit as st

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.cleaning.conversion import ConvertType, DayOrder, TargetType, read_dates
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.cleaning.numeric import MAX_DECIMALS, MIN_DECIMALS, RoundValues, ScaleValues
from core.cleaning.replace import MatchRule, ReplaceValues
from core.cleaning.text import ChangeCase, TrimWhitespace
from core.common.cleaning_types import CleaningOperation
from core.common.data_types import ColumnKind
from core.common.exceptions import CleaningConfigError
from core.ingestion.schema_detection import detect_column_kind
from core.profiling.semantic_types import DATE_FORMATS, NUMBER_PATTERN
from ui import cleaning as cleaning_ui
from ui import components

PREFIX: Final = "cleaning.builder"
DATE_MODES: Final = {
    "detect": "Detect automatically",
    "mixed": "Mixed formats",
    "specific": "Specific format",
}


class Action(StrEnum):
    FILL_MISSING = "fill_missing"
    DROP_MISSING = "drop_missing_rows"
    REMOVE_DUPLICATES = "remove_duplicate_rows"
    TRIM = "trim_whitespace"
    CHANGE_CASE = "change_case"
    REPLACE = "replace_values"
    CONVERT = "convert_type"
    ROUND = "round_values"
    SCALE = "scale_values"
    RENAME = "rename_columns"
    DELETE = "delete_columns"


@dataclass(frozen=True)
class ActionInfo:
    label: str
    category: str
    description: str


CATALOG: Final = {
    Action.FILL_MISSING: ActionInfo(
        "Fill missing values",
        "Missing values",
        "Fill empty cells with a value, a statistic, or a neighbouring value.",
    ),
    Action.DROP_MISSING: ActionInfo(
        "Remove rows with missing values",
        "Missing values",
        "Remove every row that has an empty cell in any selected column.",
    ),
    Action.REMOVE_DUPLICATES: ActionInfo(
        "Remove duplicate rows",
        "Duplicates",
        "Remove rows that repeat an earlier row in every column, keeping the first.",
    ),
    Action.TRIM: ActionInfo(
        "Trim spaces",
        "Text",
        "Remove spaces around text values; optionally collapse repeated spaces inside.",
    ),
    Action.CHANGE_CASE: ActionInfo(
        "Change case", "Text", "Convert text to lower case or upper case."
    ),
    Action.REPLACE: ActionInfo(
        "Replace values",
        "Values and types",
        "Replace a whole value, or a piece of text inside values. No patterns.",
    ),
    Action.CONVERT: ActionInfo(
        "Convert type",
        "Values and types",
        "Convert columns to Integer, Decimal, Boolean, Date/time, or Text. All or nothing.",
    ),
    Action.ROUND: ActionInfo(
        "Round numbers",
        "Numbers",
        "Round to a number of decimal places; halves are rounded away from zero.",
    ),
    Action.SCALE: ActionInfo(
        "Multiply or divide",
        "Numbers",
        "Multiply or divide numbers by a factor, for example to change units.",
    ),
    Action.RENAME: ActionInfo("Rename columns", "Columns", "Give columns new names."),
    Action.DELETE: ActionInfo("Delete columns", "Columns", "Remove columns from the data."),
}
CATEGORIES: Final = tuple(dict.fromkeys(info.category for info in CATALOG.values()))


class InputError(ValueError):
    """A typed setting cannot be read; the message says what is expected."""


# --- Rendering -----------------------------------------------------------------------


def render(data: pd.DataFrame) -> CleaningOperation | None:
    """The action and settings chosen by the user, or None while incomplete or invalid."""
    category = st.radio("Category", CATEGORIES, horizontal=True, key=f"{PREFIX}.category")
    actions = [action for action, info in CATALOG.items() if info.category == category]
    action = st.selectbox(
        "Action",
        actions,
        format_func=lambda item: CATALOG[item].label,
        key=f"{PREFIX}.action.{_slug(category)}",
    )
    st.caption(CATALOG[action].description)
    try:
        return _SETTINGS[action](data, f"{PREFIX}.{action.value}")
    except (InputError, CleaningConfigError) as exc:
        st.error(components.literal(str(exc)), icon=":material/error:")
        return None


def _fill_missing(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    methods = list(FillMethod)
    method = st.selectbox(
        "Fill with",
        methods,
        format_func=lambda item: _FILL_LABELS[item],
        key=f"{key}.method",
        help="Mean and median need numeric columns. Mode, the most frequent value, works "
        "for every type; ties go to the value that appears first. Forward fill copies "
        "the previous value down, backward fill the next value up, in the current row order.",
    )
    numeric_only = method in (FillMethod.MEAN, FillMethod.MEDIAN)
    offered = numeric_columns(data) if numeric_only else column_names(data)
    columns = _columns("Columns", offered, f"{key}.columns.{'numeric' if numeric_only else 'all'}")
    if not columns:
        return None
    value = None
    if method is FillMethod.VALUE:
        value = _typed_value("Fill value", data, columns, f"{key}.value")
    return FillMissing(tuple(columns), method, value)


def _drop_missing(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns(
        "Columns",
        column_names(data),
        f"{key}.columns",
        help="A row is removed when it is missing a value in any of these columns.",
    )
    return DropMissingRows(tuple(columns)) if columns else None


def _remove_duplicates(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    st.caption(
        "Values are compared exactly within each column (the text 1 and the number 1 "
        "differ); row labels are not compared."
    )
    return RemoveDuplicateRows()


def _trim(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Text columns", text_columns(data), f"{key}.columns")
    collapse = st.checkbox(
        "Also collapse repeated spaces inside values",
        key=f"{key}.collapse",
        help="For example “New   York” becomes “New York”.",
    )
    return TrimWhitespace(tuple(columns), collapse_spaces=collapse) if columns else None


def _change_case(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Text columns", text_columns(data), f"{key}.columns")
    case = st.radio("Case", ["lower", "upper"], horizontal=True, key=f"{key}.case")
    return ChangeCase(tuple(columns), case) if columns else None


def _replace(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    match = st.radio(
        "Match",
        list(MatchRule),
        format_func=lambda item: _MATCH_LABELS[item],
        horizontal=True,
        key=f"{key}.match",
        help="Whole value: a cell is replaced when its entire value equals the value to "
        "find, by type. Text inside values: every occurrence of the text is replaced. "
        "Matching is exact (case and spaces count); there are no patterns.",
    )
    if match is MatchRule.WITHIN_TEXT:
        columns = _columns("Text columns", text_columns(data), f"{key}.columns.text")
        find = st.text_input("Text to find", key=f"{key}.find_text")
        replacement = st.text_input(
            "Replace with", key=f"{key}.replacement_text", help="Leave empty to delete the text."
        )
        if not columns or not find:
            return None
        return ReplaceValues(tuple(columns), find, replacement, match)
    columns = _columns("Columns", column_names(data), f"{key}.columns.all")
    if not columns:
        return None
    find = _typed_value("Value to find", data, columns, f"{key}.find")
    to_missing = st.checkbox(
        "Replace with a missing value",
        key=f"{key}.to_missing",
        help="For example, turn the text “N/A” into a missing value before converting a "
        "column to numbers.",
    )
    replacement = (
        None if to_missing else _typed_value("Replace with", data, columns, f"{key}.replacement")
    )
    return ReplaceValues(tuple(columns), find, replacement, match)


def _convert(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    targets = list(TargetType)
    target = st.selectbox(
        "Convert to",
        targets,
        format_func=lambda item: item.label,
        key=f"{key}.target",
        help="All or nothing: if any value cannot be converted exactly, nothing changes and "
        "the values that stop it are listed.",
    )
    columns = _columns("Columns", column_names(data), f"{key}.columns")
    date_format = timezone = day_order = None
    date_formats: tuple[str, ...] = ()
    if target is TargetType.DATETIME:
        mode = st.radio(
            "Date formats",
            tuple(DATE_MODES),
            format_func=DATE_MODES.__getitem__,
            horizontal=True,
            key=f"{key}.date_mode",
            help="Detect reads each value in the supported format it matches. Mixed "
            "formats does the same with only the formats you choose. Specific format "
            "requires every value to be in one format.",
        )
        if mode == "detect":
            day_order = st.selectbox(
                "Slash dates such as 03/04/2025",
                [None, *DayOrder],
                format_func=lambda order: (
                    "Not chosen: only dates with one possible reading convert"
                    if order is None
                    else order.label
                ),
                key=f"{key}.day_order",
                help="A slash date that reads as two different dates is never guessed: "
                "choose whether such dates are day first or month first.",
            )
        elif mode == "mixed":
            chosen = st.multiselect(
                "Formats",
                [fmt.label for fmt in DATE_FORMATS],
                key=f"{key}.date_formats",
                help="Choose DD/MM/YYYY or MM/DD/YYYY, not both: the choice fixes the "
                "day/month order.",
            )
            if not chosen:
                st.caption("Choose at least one format.")
                return None
            date_formats = tuple(chosen)
        else:
            date_format = st.selectbox(
                "Date format",
                [fmt.label for fmt in DATE_FORMATS],
                key=f"{key}.date_format",
                help="Every value must be in this format; any other value stops the conversion.",
            )
        timezone = (
            st.text_input(
                "Time zone (optional)",
                key=f"{key}.timezone",
                placeholder="For example Europe/Paris or UTC",
                help="The zone the times are in. Leave empty to keep times without a zone.",
            ).strip()
            or None
        )
    if not columns:
        return None
    operation = ConvertType(tuple(columns), target, date_format, timezone, date_formats, day_order)
    if target is TargetType.DATETIME and date_format is None:
        _date_readings(data, columns, date_formats, day_order)
    return operation


def _date_readings(data: pd.DataFrame, columns, date_formats, day_order) -> None:
    """How each selected column reads as dates with these settings (nothing changes)."""
    readings = [
        read_dates(data[name], name, date_formats=date_formats, day_order=day_order)
        for name in columns
        if name in data.columns
    ]
    with st.expander("How the values read as dates", expanded=True):
        for reading in readings:
            cleaning_ui.date_reading_panel(reading)


def _round(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Numeric columns", numeric_columns(data), f"{key}.columns")
    decimals = st.number_input(
        "Decimal places",
        min_value=MIN_DECIMALS,
        max_value=MAX_DECIMALS,
        value=2,
        step=1,
        key=f"{key}.decimals",
        help="0 rounds to whole numbers; -2 rounds to hundreds. Halves are rounded away "
        "from zero (2.5 becomes 3, -2.5 becomes -3). Rounding changes the stored values.",
    )
    return RoundValues(tuple(columns), int(decimals)) if columns else None


def _scale(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Numeric columns", numeric_columns(data), f"{key}.columns")
    operation = st.radio(
        "Operation", ["multiply", "divide"], horizontal=True, key=f"{key}.operation"
    )
    text = st.text_input(
        "Factor",
        key=f"{key}.factor",
        placeholder="For example 1000 or 0.5",
        help="Integer columns must stay whole numbers. Decimal results that cannot be "
        "stored exactly (for example dividing by 3) are shown in the preview.",
    )
    if not columns or not text.strip():
        return None
    return ScaleValues(tuple(columns), operation, parse_number(text))


def _rename(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Columns to rename", column_names(data), f"{key}.columns")
    renames = []
    for position, column in enumerate(columns):
        new = st.text_input(f"New name for {column}", key=f"{key}.new.{position}.{column}")
        if new:
            renames.append((column, new))
    if not columns or len(renames) < len(columns):
        return None
    return RenameColumns(tuple(renames))


def _delete(data: pd.DataFrame, key: str) -> CleaningOperation | None:
    columns = _columns("Columns to delete", column_names(data), f"{key}.columns")
    return DeleteColumns(tuple(columns)) if columns else None


_SETTINGS: Final = {
    Action.FILL_MISSING: _fill_missing,
    Action.DROP_MISSING: _drop_missing,
    Action.REMOVE_DUPLICATES: _remove_duplicates,
    Action.TRIM: _trim,
    Action.CHANGE_CASE: _change_case,
    Action.REPLACE: _replace,
    Action.CONVERT: _convert,
    Action.ROUND: _round,
    Action.SCALE: _scale,
    Action.RENAME: _rename,
    Action.DELETE: _delete,
}
_FILL_LABELS: Final = {
    FillMethod.VALUE: "A value",
    FillMethod.MEAN: "Mean",
    FillMethod.MEDIAN: "Median",
    FillMethod.MODE: "Most frequent value (mode)",
    FillMethod.FORWARD: "Previous value (forward fill)",
    FillMethod.BACKWARD: "Next value (backward fill)",
}
_MATCH_LABELS: Final = {
    MatchRule.WHOLE_VALUE: "Whole value",
    MatchRule.WITHIN_TEXT: "Text inside values",
}


# --- Columns and typed values --------------------------------------------------------


def column_names(data: pd.DataFrame) -> list[str]:
    return [str(name) for name in data.columns]


def numeric_columns(data: pd.DataFrame) -> list[str]:
    """Integer and decimal columns (not True/False)."""
    return [
        str(name)
        for position, name in enumerate(data.columns)
        if pd.api.types.is_numeric_dtype(data.iloc[:, position].dtype)
        and not pd.api.types.is_bool_dtype(data.iloc[:, position].dtype)
        and not pd.api.types.is_complex_dtype(data.iloc[:, position].dtype)
    ]


def text_columns(data: pd.DataFrame) -> list[str]:
    """Columns stored as text, or as mixed values that may include text."""
    return [
        str(name)
        for position, name in enumerate(data.columns)
        if isinstance(data.iloc[:, position].dtype, pd.StringDtype)
        or pd.api.types.is_object_dtype(data.iloc[:, position].dtype)
        or str(data.iloc[:, position].dtype).startswith(("string[", "large_string["))
    ]


def input_kind(column: pd.Series) -> ColumnKind:
    """How to read a typed value for this column: its kind, by storage type first."""
    dtype = column.dtype
    if pd.api.types.is_bool_dtype(dtype):
        return ColumnKind.BOOLEAN
    if pd.api.types.is_integer_dtype(dtype):
        return ColumnKind.INTEGER
    if pd.api.types.is_float_dtype(dtype):
        return ColumnKind.DECIMAL
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return ColumnKind.DATETIME
    kind = detect_column_kind(column)
    return (
        ColumnKind.TEXT if kind in (ColumnKind.EMPTY, ColumnKind.MIXED, ColumnKind.OTHER) else kind
    )


def parse_number(text: str) -> int | Decimal:
    """A number typed by the user, read as Profiling reads numbers (``NUMBER_PATTERN``).

    Whole numbers written without a point or exponent become ``int``; others an exact
    ``Decimal`` (``0.1`` is exactly one tenth). Separators and symbols are refused.
    """
    cleaned = text.strip()
    if not re.fullmatch(NUMBER_PATTERN, cleaned):
        raise InputError(
            f"“{cleaned}” is not a number. Use digits, an optional sign and point, like -2.5."
        )
    return int(cleaned) if re.fullmatch(r"[+-]?\d+", cleaned) else Decimal(cleaned)


def parse_datetime(text: str, column: pd.Series) -> pd.Timestamp:
    """A date (``YYYY-MM-DD``) or date and time; in the column's time zone if it has one."""
    try:
        stamp = pd.Timestamp(datetime.fromisoformat(text.strip()))
    except ValueError:
        raise InputError(
            f"“{text.strip()}” is not a date. Use YYYY-MM-DD or YYYY-MM-DD HH:MM:SS."
        ) from None
    zone = getattr(column.dtype, "tz", None)
    if zone is not None and stamp.tzinfo is None:
        stamp = stamp.tz_localize(zone)
    return stamp


def _typed_value(label: str, data: pd.DataFrame, columns: list[str], key: str) -> object:
    kinds = {input_kind(data[name]) for name in columns if name in data.columns}
    if len(kinds) > 1:
        raise InputError(
            "The selected columns have different types; choose columns of one type to use "
            "one value for all of them."
        )
    kind = kinds.pop() if kinds else ColumnKind.TEXT
    if kind is ColumnKind.BOOLEAN:
        return st.selectbox(label, [True, False], key=f"{key}.boolean")
    text = st.text_input(label, key=f"{key}.{kind.name.lower()}", help=_VALUE_HELP.get(kind))
    if kind in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        if not text.strip():
            raise InputError(f"Enter a number for “{label}”.")
        return parse_number(text)
    if kind is ColumnKind.DATETIME:
        if not text.strip():
            raise InputError(f"Enter a date for “{label}”.")
        return parse_datetime(text, data[columns[0]])
    return text  # text is used exactly as typed (spaces included)


_VALUE_HELP: Final = {
    ColumnKind.INTEGER: "A number, for example 0 or 42.",
    ColumnKind.DECIMAL: "A number, for example 0 or 2.5.",
    ColumnKind.DATETIME: "A date (YYYY-MM-DD) or date and time (YYYY-MM-DD HH:MM:SS); "
    "for columns with a time zone, in that zone.",
    ColumnKind.TEXT: "Used exactly as typed, including spaces.",
}


def _columns(label: str, offered: list[str], key: str, *, help: str | None = None) -> list[str]:
    """A multiselect whose remembered choice keeps only columns that still exist."""
    if key in st.session_state:
        st.session_state[key] = [name for name in st.session_state[key] if name in offered]
    if not offered:
        st.info("No column of the current data suits this action.", icon=":material/info:")
        return []
    return st.multiselect(label, offered, key=key, help=help, placeholder="Choose columns")


def _slug(text: str) -> str:
    return text.lower().replace(" ", "_")
