"""Custom rule builder on the Quality page (a page helper, not a page).

Creates or edits one rule. Only the inputs of the selected rule type are shown, and
only columns compatible with it on the selected source are offered. Typed values are
read according to the target column's type (``core.quality.rule_inputs``). Saving goes
through ``state.quality_manager`` and never runs the rule.
"""

from datetime import date
from typing import Final

import streamlit as st

from core.common.data_types import ColumnKind, DatasetSource
from core.common.exceptions import RuleDefinitionError
from core.common.rule_types import (
    AllowedValuesParams,
    DateParams,
    QualityRule,
    RangeParams,
    RequiredParams,
    RuleType,
    TextParams,
    UniqueParams,
)
from core.profiling.semantic_types import DATE_FORMATS
from core.quality.custom_rules import rule_validity
from core.quality.rule_inputs import (
    allowed_values_reading,
    format_allowed_values,
    format_number,
    parse_allowed_values,
    parse_optional_number,
)
from state import dataset_manager, quality_manager
from ui import components
from ui import quality_rules as rules_ui

TEXT_LIKE: Final = frozenset(
    {ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER, ColumnKind.EMPTY}
)
EARLIEST_DATE: Final = date(1900, 1, 1)
LATEST_DATE: Final = date(2200, 12, 31)
DATE_FORMAT_LABELS: Final = {fmt.code: fmt.label for fmt in DATE_FORMATS}


def input_prefix(rule: QualityRule | None) -> str:
    """The prefix of the builder's widget keys: one set per rule revision (or new rule)."""
    return (
        f"quality.rule_builder.{rule.rule_id}.{rule.revision}"
        if rule
        else "quality.rule_builder.new"
    )


def clear_inputs(store, rule: QualityRule | None) -> None:
    """Forget the builder's inputs for ``rule`` (or a new rule), so the next time it opens
    it shows the saved settings (or a blank rule), never values left from earlier."""
    prefix = input_prefix(rule) + "."
    for key in [key for key in store if isinstance(key, str) and key.startswith(prefix)]:
        del store[key]


def render(
    source: DatasetSource,
    rule: QualityRule | None,
    *,
    on_saved,
    on_cancel,
    border: bool = True,
) -> None:
    """The builder for a new rule (``rule`` None) or for editing ``rule``.

    ``on_saved(rule, created)`` and ``on_cancel()`` are called after a successful save
    or a cancel; the caller closes the builder and reruns. Saving an edit updates the
    same rule (same id, next revision), with the validation used when creating one.
    """
    store = st.session_state
    columns = quality_manager.rule_columns(store, source)
    prefix = input_prefix(rule)
    source_label = dataset_manager.get_source(store, source).label
    with st.container(border=border):
        if rule:
            st.markdown(f"**Edit rule: {components.literal(rule.label)}**")
            st.caption(
                f"Revision {rule.revision}. Change the settings, then **Save changes**; "
                "**Cancel** keeps the rule as it is."
            )
        else:
            st.markdown("**New rule**")
        name = st.text_input(
            "Rule name (optional)",
            value=(rule.name or "") if rule else "",
            key=f"{prefix}.name",
            help="Names must be unique. Without a name, the rule is called by its type and "
            "column, for example “Unique · order_id”.",
        )
        types = list(RuleType)
        rule_type = st.selectbox(
            "Rule type",
            types,
            index=types.index(rule.rule_type) if rule else 0,
            format_func=lambda item: item.label,
            key=f"{prefix}.type",
        )
        offered = list(columns.compatible[rule_type])
        if rule and rule.column not in offered and rule_type is rule.rule_type:
            st.warning(
                f"The rule's column {components.inline_code(rule.column)} is not available "
                f"for {rule_type.label} rules on {source_label}. Choose a column; the rule "
                "is never moved to another column automatically.",
                icon=":material/rule:",
            )
        default = offered.index(rule.column) if rule and rule.column in offered else None
        column = st.selectbox(
            "Column",
            offered,
            index=default,
            placeholder="Choose a column" if offered else "No compatible column",
            key=f"{prefix}.column.{rule_type.value}",
            help=f"Only columns of {source_label} that suit a {rule_type.label} rule are listed.",
        )
        params, problems = _settings(rule_type, column, columns.kinds, rule, prefix)
        if column is not None and params is not None and not problems:
            draft = QualityRule("draft", 1, rule_type, column, params)
            validity = rule_validity(draft, dataset_manager.get_source(store, source).data)
            if not validity.is_valid:
                rules_ui.validity_callout(draft, validity, source_label)
        save, cancel = st.columns(2)
        save_clicked = save.button(
            "Save changes" if rule else "Save rule",
            type="secondary",
            icon=":material/save:",
            key=f"{prefix}.save",
            disabled=column is None,
        )
        cancel_clicked = cancel.button("Cancel", key=f"{prefix}.cancel")
        st.caption("Saving does not run the rule. Run it from the rule list when you are ready.")
        if cancel_clicked:
            on_cancel()
        if not save_clicked:
            return
        if problems:
            _show_problems(problems)
            return
        try:
            if rule:
                saved = quality_manager.update_rule(
                    store, rule.rule_id, rule_type, column, params, name=name
                )
            else:
                saved = quality_manager.create_rule(store, rule_type, column, params, name=name)
        except RuleDefinitionError as error:
            _show_problems(error.problems)
            return
        on_saved(saved, rule is None)


def _show_problems(problems) -> None:
    """Every reason the rule cannot be saved; the builder stays open with its inputs."""
    st.error("\n".join(f"- {components.literal(problem)}" for problem in problems))


def _settings(
    rule_type: RuleType,
    column: str | None,
    kinds: dict[str, ColumnKind],
    rule: QualityRule | None,
    prefix: str,
):
    """The type's inputs; returns (params, problems found while reading the inputs)."""
    current = rule.params if rule and rule.rule_type is rule_type else None
    key = f"{prefix}.{rule_type.value}"
    if rule_type is RuleType.REQUIRED:
        st.caption(
            "Fails rows where the value is missing. Blank text and markers such as N/A "
            "count as values."
        )
        return RequiredParams(), ()
    if rule_type is RuleType.UNIQUE:
        st.caption(
            "Fails every occurrence of a value that appears more than once, including the "
            "first. Missing values are not checked."
        )
        return UniqueParams(), ()
    if rule_type is RuleType.RANGE:
        return _range(current, key)
    if rule_type is RuleType.ALLOWED_VALUES:
        return _allowed(current, column, kinds, key)
    if rule_type is RuleType.DATE:
        return _date(current, key)
    return _text(current, key)


def _range(current: RangeParams | None, key: str):
    low, high = st.columns(2)
    minimum = low.text_input(
        "Minimum (optional, inclusive)",
        value=format_number(current.minimum) if current else "",
        key=f"{key}.min",
    )
    maximum = high.text_input(
        "Maximum (optional, inclusive)",
        value=format_number(current.maximum) if current else "",
        key=f"{key}.max",
    )
    minimum, low_problem = parse_optional_number(minimum, "minimum")
    maximum, high_problem = parse_optional_number(maximum, "maximum")
    problems = tuple(p for p in (low_problem, high_problem) if p)
    st.caption("Values that are not numbers fail. Missing values are not checked.")
    return RangeParams(minimum, maximum), problems


def _allowed(current: AllowedValuesParams | None, column: str | None, kinds, key: str):
    kind = kinds.get(column, ColumnKind.TEXT) if column else ColumnKind.TEXT
    text = st.text_area(
        "Allowed values, one per line",
        value=format_allowed_values(current.values) if current else "",
        key=f"{key}.values",
        height=140,
    )
    if column:
        st.caption(
            f"Entries are read as {allowed_values_reading(kind)}, because "
            f"{components.inline_code(column)} is stored as {kind.value}."
        )
    if column and kind is ColumnKind.MIXED:
        st.info(
            f"{components.inline_code(column)} mixes text with other kinds of values, such "
            "as numbers or dates. Entries are compared as text, so a cell holding the "
            "number 5 does not match the entry 5, and such cells fail this rule. Convert "
            "the column to a single type in Cleaning first if those cells should match.",
            icon=":material/info:",
        )
    ignore_case = trim = False
    if kind in TEXT_LIKE:
        left, right = st.columns(2)
        ignore_case = left.checkbox(
            "Ignore case", value=current.ignore_case if current else False, key=f"{key}.case"
        )
        trim = right.checkbox(
            "Ignore surrounding spaces", value=current.trim if current else False, key=f"{key}.trim"
        )
    values, problems = parse_allowed_values(text, kind)
    return AllowedValuesParams(values, ignore_case=ignore_case, trim=trim), problems


def _date(current: DateParams | None, key: str):
    codes = [None, *DATE_FORMAT_LABELS]
    date_format = st.selectbox(
        "Date format",
        codes,
        index=codes.index(current.date_format) if current else 0,
        format_func=lambda code: (
            "Detect from the column (only when unambiguous)"
            if code is None
            else DATE_FORMAT_LABELS[code]
        ),
        key=f"{key}.format",
    )
    low, high = st.columns(2)
    earliest = low.date_input(
        "Earliest date (optional, inclusive)",
        value=current.earliest if current else None,
        min_value=EARLIEST_DATE,
        max_value=LATEST_DATE,
        key=f"{key}.earliest",
    )
    latest = high.date_input(
        "Latest date (optional, inclusive)",
        value=current.latest if current else None,
        min_value=EARLIEST_DATE,
        max_value=LATEST_DATE,
        key=f"{key}.latest",
    )
    return DateParams(date_format, earliest, latest), ()


def _text(current: TextParams | None, key: str):
    low, high = st.columns(2)
    min_length = low.number_input(
        "Minimum length (optional)",
        min_value=0,
        step=1,
        value=current.min_length if current else None,
        key=f"{key}.min",
    )
    max_length = high.number_input(
        "Maximum length (optional)",
        min_value=0,
        step=1,
        value=current.max_length if current else None,
        key=f"{key}.max",
    )
    contains = st.text_input(
        "Contains (optional)",
        value=(current.contains or "") if current else "",
        key=f"{key}.contains",
    )
    first, last = st.columns(2)
    starts_with = first.text_input(
        "Starts with (optional)",
        value=(current.starts_with or "") if current else "",
        key=f"{key}.starts",
    )
    ends_with = last.text_input(
        "Ends with (optional)",
        value=(current.ends_with or "") if current else "",
        key=f"{key}.ends",
    )
    ignore_case = st.checkbox(
        "Ignore case", value=current.ignore_case if current else False, key=f"{key}.case"
    )
    st.caption(
        "Text is matched literally (no patterns). Lengths count every character, including spaces."
    )
    params = TextParams(
        min_length=None if min_length is None else int(min_length),
        max_length=None if max_length is None else int(max_length),
        contains=contains or None,
        starts_with=starts_with or None,
        ends_with=ends_with or None,
        ignore_case=ignore_case,
    )
    return params, ()
