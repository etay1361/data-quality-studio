"""Custom Rules presentation on the Quality page (PRODUCT_SPEC.md, section 6;
DESIGN_SYSTEM.md, section 12).

Functions receive rules, results, and data as arguments and never read session state.
Rule names, column names, and values come from users or their files: they are shown in
tables (plain text) or through ``components.literal`` and ``components.inline_code``.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Final

import numpy as np
import pandas as pd
import streamlit as st

from core.common.quality_types import Freshness
from core.common.rule_types import (
    AllowedValuesParams,
    DateParams,
    NotEvaluatedReason,
    QualityRule,
    RangeParams,
    RuleOutcome,
    RuleResult,
    RuleValidity,
    TextParams,
)
from ui import components
from ui.profiling import page_bounds, page_count
from ui.quality import row_context_frame
from ui.styles import HIGHLIGHT_BACKGROUNDS, STATUS_BADGE_COLORS

FAILING_ROWS_PER_PAGE: Final = 25
RULE_COLUMN_MARK: Final = "⚠"  # marks the rule's column header (never colour alone)
TABLE_COLUMNS: Final = ("Rule", "Type", "Column", "Enabled", "Validity", "Result", "Failed")
NOT_RUN: Final = "Not run"
OUTCOME_BADGES: Final = {
    RuleOutcome.PASSED: (":material/check_circle:", "success"),
    RuleOutcome.FAILED: (":material/error:", "warning"),
    RuleOutcome.NOT_EVALUATED: (":material/remove_circle:", "neutral"),
}
_FORMAT_PARTS: Final = (
    ("%Y", "YYYY"),
    ("%m", "MM"),
    ("%d", "DD"),
    ("%H", "HH"),
    ("%M", "MM"),
    ("%S", "SS"),
)


# --- Pure helpers --------------------------------------------------------------------


def date_format_label(code: str | None) -> str:
    """A date format code for display, for example "%d/%m/%Y" -> "DD/MM/YYYY"."""
    if code is None:
        return "detected from the column"
    label = code
    for part, text in _FORMAT_PARTS:
        label = label.replace(part, text)
    return label


def rule_summary(rule: QualityRule) -> str:
    """The rule's settings as one line of plain text."""
    params = rule.params
    if isinstance(params, RangeParams):
        parts = []
        if params.minimum is not None:
            parts.append(f"at least {components.format_number(params.minimum)}")
        if params.maximum is not None:
            parts.append(f"at most {components.format_number(params.maximum)}")
        return " and ".join(parts)
    if isinstance(params, AllowedValuesParams):
        shown = ", ".join(_value_text(value) for value in params.values[:5])
        more = len(params.values) - 5
        text = f"one of {shown}" + (f" and {more:,} more" if more > 0 else "")
        flags = (("ignore case", params.ignore_case), ("trim spaces", params.trim))
        options = [name for name, on in flags if on]
        return text + (f" ({', '.join(options)})" if options else "")
    if isinstance(params, DateParams):
        parts = [f"format {date_format_label(params.date_format)}"]
        if params.earliest is not None:
            parts.append(f"from {params.earliest:%Y-%m-%d}")
        if params.latest is not None:
            parts.append(f"until {params.latest:%Y-%m-%d}")
        return ", ".join(parts)
    if isinstance(params, TextParams):
        parts = []
        if params.min_length is not None:
            parts.append(f"at least {params.min_length:,} characters")
        if params.max_length is not None:
            parts.append(f"at most {params.max_length:,} characters")
        conditions = (
            ("contains", params.contains),
            ("starts with", params.starts_with),
            ("ends with", params.ends_with),
        )
        for label, value in conditions:
            if value is not None:
                parts.append(f'{label} "{value}"')
        text = ", ".join(parts)
        return text + (" (ignore case)" if params.ignore_case else "")
    return "no settings"


def outcome_text(run_result: RuleResult | None) -> str:
    if run_result is None:
        return NOT_RUN
    if run_result.outcome is RuleOutcome.NOT_EVALUATED:
        return f"Not Evaluated ({run_result.not_evaluated_reason.value})"
    return run_result.outcome.value


def validity_text(validity: RuleValidity) -> str:
    return "Valid" if validity.is_valid else f"Invalid: {validity.reason.value}"


def rules_frame(
    rules: Sequence[QualityRule],
    validities: Mapping[str, RuleValidity],
    results: Mapping[str, tuple[RuleResult, datetime, Freshness]],
) -> pd.DataFrame:
    """One compact row per rule, narrow enough for a desktop window without scrolling.

    ``results`` maps rule IDs to (engine result, run time, freshness) for the source.
    The Result text carries freshness ("Failed · Outdated"), so an Outdated result is
    recognizable in the table; settings, counts, run time, and revision are in the
    selected rule's panel.
    """
    rows = []
    for rule in rules:
        latest = results.get(rule.rule_id)
        result = latest[0] if latest else None
        rows.append(
            {
                "Rule": rule.label,
                "Type": rule.rule_type.label,
                "Column": rule.column,
                "Enabled": "Yes" if rule.enabled else "No",
                "Validity": validity_text(validities[rule.rule_id]),
                "Result": result_text(result, latest[2] if latest else None),
                "Failed": result.failed if result else None,
            }
        )
    return pd.DataFrame(rows, columns=list(TABLE_COLUMNS))


def result_text(result: RuleResult | None, freshness: Freshness | None) -> str:
    """The latest outcome with its freshness, for example "Failed · Outdated"."""
    text = outcome_text(result)
    if result is not None and freshness is Freshness.OUTDATED:
        text += " · Outdated"
    return text


def failure_counts_frame(result: RuleResult) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Reason": [item.reason.value for item in result.failure_counts],
            "Values": [item.count for item in result.failure_counts],
        }
    )


def _value_text(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, float):
        return components.format_number(value)
    return f'"{value}"' if isinstance(value, str) else str(value)


# --- Rendering -----------------------------------------------------------------------


def rules_table(frame: pd.DataFrame) -> None:
    st.dataframe(
        frame,
        hide_index=True,
        placeholder="–",
        column_config={
            "Rule": st.column_config.TextColumn(pinned=True),
            "Failed": st.column_config.NumberColumn(
                format="localized", help="Failed values in the latest result."
            ),
        },
    )


def validity_callout(rule: QualityRule, validity: RuleValidity, source_label: str) -> None:
    if validity.is_valid:
        return
    st.warning(
        f"**Invalid on {source_label}.** {components.literal(validity.message)} The rule is "
        "kept so you can edit it; it is never applied to another column.",
        icon=":material/rule:",
    )


def rule_result(
    result: RuleResult | None,
    run_at: datetime | None,
    freshness: Freshness | None,
    outdated_reason: str | None,
    data: pd.DataFrame | None,
    *,
    source_label: str,
    page_key: str,
) -> None:
    """The latest result: outcome, counts, failure reasons, and failing rows.

    Failing rows are shown only for Current results and only with the data they were
    computed from (``data``); an Outdated result keeps its summary, without rows.
    """
    if result is None:
        st.caption(f"This rule has not been run on {source_label} yet.")
        return
    icon, color = OUTCOME_BADGES[result.outcome]
    badges = st.container(horizontal=True, gap="small")
    badges.badge(outcome_text(result), icon=icon, color=STATUS_BADGE_COLORS[color])
    if freshness is Freshness.OUTDATED:
        badges.badge("Outdated", icon=":material/history:", color=STATUS_BADGE_COLORS["warning"])
    else:
        badges.badge("Current", icon=":material/update:", color=STATUS_BADGE_COLORS["neutral"])
    st.caption(
        f"Run on **{result.identity.label}** at {run_at:%Y-%m-%d %H:%M:%S} UTC, rule "
        f"revision {result.revision}."
    )
    if freshness is Freshness.OUTDATED:
        st.warning(
            f"**Outdated.** {outdated_reason} The counts below describe "
            f"{result.identity.label} and revision {result.revision}. Failing rows are not "
            "shown because they may not match the current data or rule. Run the rule again "
            "for current results.",
            icon=":material/history:",
        )
    checked, passed, failed, not_evaluated = st.columns(4)
    checked.metric("Checked", f"{result.checked:,}", border=True)
    passed.metric("Passed", f"{result.passed:,}", border=True)
    failed.metric("Failed", f"{result.failed:,}", border=True)
    not_evaluated.metric(
        "Not Evaluated",
        f"{result.not_evaluated:,}",
        border=True,
        help="Values not tested: missing values (except for Required rules), or every "
        "value when the rule could not be evaluated.",
    )
    if result.outcome is RuleOutcome.NOT_EVALUATED:
        nothing_to_check = result.not_evaluated_reason is NotEvaluatedReason.NO_CHECKED_VALUES
        callout = st.info if nothing_to_check else st.warning
        callout(components.literal(result.message or ""), icon=":material/info:")
        return
    if result.failure_counts:
        st.markdown("**Why values failed**")
        st.dataframe(failure_counts_frame(result), hide_index=True)
    if freshness is not Freshness.CURRENT or data is None or not result.failed:
        return
    failing_rows(result.failing_rows, data, result.column, page_key=page_key)


def failing_rows(positions: np.ndarray, data: pd.DataFrame, column: str, *, page_key: str) -> None:
    st.markdown("**Failing rows**")
    pages = page_count(len(positions), FAILING_ROWS_PER_PAGE)
    page = 1
    if pages > 1:
        page = int(
            st.number_input(
                f"Failing rows page (of {pages:,})",
                min_value=1,
                max_value=pages,
                step=1,
                key=page_key,
            )
        )
    start, end = page_bounds(len(positions), page, FAILING_ROWS_PER_PAGE)
    frame = row_context_frame(data, positions[start:end])
    caption = f"Rows {start + 1:,}–{end:,} of {len(positions):,}, with every column."
    if column in frame.columns:
        caption += (
            f" The rule's column, {components.inline_code(column)}, is marked "
            f"{RULE_COLUMN_MARK} and shaded."
        )
    st.caption(caption)
    styled, column_config = failing_rows_table(frame, column)
    st.dataframe(styled, hide_index=True, column_config=column_config)


def rule_column_styles(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    """CSS for each cell of ``frame``: a warning tint on the rule's column, else nothing."""
    styles = pd.DataFrame("", index=frame.index, columns=frame.columns)
    if column in frame.columns:
        styles[column] = f"background-color: {HIGHLIGHT_BACKGROUNDS['warning']}"
    return styles


def natural_text(value: object) -> str:
    """A cell's display text, with numbers written naturally and never rounded.

    Floats use their shortest exact form without padding or exponent (``100.04``,
    ``5``, ``0.123456789``); integers and everything else (text, booleans, dates,
    missing values) are shown as pandas shows them by default. Only the display text
    changes; the values themselves are untouched.
    """
    if isinstance(value, bool | np.bool_):
        return str(value)
    if isinstance(value, float | np.floating) and np.isfinite(value):
        return np.format_float_positional(value, trim="-")
    return str(value)


def failing_rows_table(frame: pd.DataFrame, column: str):
    """The failing rows styled for display, and the matching column settings.

    Only presentation changes: the rule's column gets a subtle warning tint and a
    header marker with a tooltip. ``frame`` itself (its columns, order, values, and row
    numbers) is not changed, so its data and downloads stay the same.
    """
    styled = frame.style.apply(lambda part: rule_column_styles(part, column), axis=None)
    # A Styler's display text replaces Streamlit's own number formatting, and pandas'
    # default shows six decimals (100.04 -> "100.040000"). Show numbers naturally instead.
    styled = styled.format(natural_text)
    if column not in frame.columns:
        return styled, {}
    return styled, {
        column: st.column_config.Column(
            label=f"{RULE_COLUMN_MARK} {column}",
            help=f"The column this rule checks ({column}). Its cells are shaded.",
        )
    }
