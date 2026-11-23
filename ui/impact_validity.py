"""Validity dimension of Quality Impact (PRODUCT_SPEC.md, section 7).

Shows the custom rules' violations in Original and Cleaned, rule by rule
(``core.cleaning.impact_checks``): rows failed of rows checked. A rule that could not be
evaluated on a dataset shows why ("Not evaluated: column not found") and no count, never
0, and only rules evaluated on both are compared. Violations are never added up across
rules, since one row can fail several rules, and nothing is scored.
"""

from collections.abc import Sequence
from typing import Final

import pandas as pd
import streamlit as st

from core.common.impact_types import RuleCheck, RuleComparability, RuleComparison
from ui import charts
from ui.impact import ABSENT, CHART_LIMIT, NAMES, plural, share

NOT_EVALUATED: Final = "not evaluated"
SUFFIXES: Final = {
    RuleComparability.BOTH: "",
    RuleComparability.ORIGINAL_ONLY: " · not evaluated in Cleaned",
    RuleComparability.CLEANED_ONLY: " · not evaluated in Original",
    RuleComparability.NEITHER: " · not evaluated in either",
}


def summary(comparisons: Sequence[RuleComparison]) -> dict[str, int]:
    """How many rules were compared, and how their violations changed."""
    compared = [c for c in comparisons if c.difference is not None]
    return {
        "Rules compared": len(compared),
        "Fewer violations": sum(c.difference < 0 for c in compared),
        "More violations": sum(c.difference > 0 for c in compared),
        "Not comparable": len(comparisons) - len(compared),
    }


def chart_rules(comparisons: Sequence[RuleComparison]) -> list[RuleComparison]:
    """Rules by their largest violation count, most first (ties keep the rules' order)."""
    return sorted(comparisons, key=_largest, reverse=True)


def check_text(check: RuleCheck) -> str:
    """``3 of 120 failed`` or ``Not evaluated: column not found``."""
    if not check.evaluated:
        return f"Not evaluated: {check.not_evaluated}"
    return f"{check.failed:,} of {check.checked:,} failed"


def validity_table(comparisons: Sequence[RuleComparison]) -> pd.DataFrame:
    """One row per rule: failed and checked rows on each side, or why it was not evaluated."""
    rows = []
    for c in comparisons:
        notes = [
            f"{name}: {check.message}"
            for name, check in zip(NAMES, (c.original, c.cleaned), strict=True)
            if not check.evaluated and check.message
        ]
        rows.append(
            (
                c.label,
                c.rule_type,
                c.column,
                check_text(c.original),
                check_text(c.cleaned),
                ABSENT if c.difference is None else (f"{c.difference:+,}" if c.difference else "0"),
                c.comparability.value,
                " ".join(notes),
            )
        )
    return pd.DataFrame(
        rows,
        columns=["Rule", "Type", "Column", "Original", "Cleaned", "Difference", "Status", "Note"],
    )


def validity(comparisons: Sequence[RuleComparison], *, disabled: int) -> None:
    """Cards, the chart of violations by rule, the table, and how rules are counted."""
    if not comparisons:
        st.info(
            "No enabled custom rules to compare. Add or enable rules on the Quality page; "
            "they are then evaluated here on Original and on Cleaned.",
            icon=":material/rule:",
        )
        _disabled_note(disabled)
        return
    counts = summary(comparisons)
    for card, (label, value) in zip(st.columns(len(counts)), counts.items(), strict=True):
        card.metric(label, f"{value:,}", border=True)
    st.caption(
        "Rules compared were evaluated on both datasets. Fewer violations can also come "
        "from removed rows; not comparable rules could not be evaluated on one or both."
    )
    shown = chart_rules(comparisons)[:CHART_LIMIT]
    figure = charts.paired_bar_chart(
        [c.label for c in shown],
        [c.original.failed if c.original.evaluated else None for c in shown],
        [c.cleaned.failed if c.cleaned.evaluated else None for c in shown],
        names=NAMES,
        value_title="Rows failing the rule",
        absent_text=(NOT_EVALUATED, NOT_EVALUATED),
        details=([_detail(c.original) for c in shown], [_detail(c.cleaned) for c in shown]),
        suffixes=[SUFFIXES[c.comparability] for c in shown],
    )
    charts.show(
        figure,
        alt="Bar chart of rows failing each custom rule in Original and in Cleaned.",
        key="cleaning.impact.validity_chart",
    )
    note = "Rules with the most failing rows first; hover a bar for failed and checked rows."
    if len(comparisons) > CHART_LIMIT:
        note = (
            f"Showing {CHART_LIMIT} of {len(comparisons):,} rules, most failing rows first; "
            "the table lists every rule."
        )
    st.caption(
        note + ' A rule that could not be evaluated is labelled "not evaluated" and has no '
        "bar; it is not a rule with zero violations."
    )
    with st.expander(f"All rules ({len(comparisons):,})"):
        st.dataframe(validity_table(comparisons), hide_index=True)
    st.caption(
        "Each rule counts the rows whose value in its column fails it, with the Quality "
        "page's rule engine and the same rule definition on both datasets. Counts are per "
        "rule and are not added up: one row can fail several rules. A rule is not "
        "evaluated when its column was removed or renamed, its type no longer fits, or "
        "there are no values to check."
    )
    _disabled_note(disabled)


def _detail(check: RuleCheck) -> str:
    if not check.evaluated:
        return ""
    return f" of {check.checked:,} checked ({share(check.failed, check.checked)})"


def _largest(comparison: RuleComparison) -> int:
    return max(
        comparison.original.failed if comparison.original.evaluated else 0,
        comparison.cleaned.failed if comparison.cleaned.evaluated else 0,
    )


def _disabled_note(disabled: int) -> None:
    if disabled:
        st.caption(
            f"{disabled:,} disabled {plural(disabled, 'rule')} {'is' if disabled == 1 else 'are'}"
            " not included, as on the Quality page."
        )
