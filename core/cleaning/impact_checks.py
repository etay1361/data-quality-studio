"""Quality impact from the Quality checks: Validity (custom rules) and Consistency.

Each rule is evaluated with the Quality page's own engine (``custom_rules.evaluate_rule``)
on Original and on Cleaned, with the same definition (rule ID and revision). Only
compact counts are kept (rows checked and rows failed, or why the rule could not be
evaluated), never the failing rows themselves.

A rule that cannot be evaluated on a dataset (its column was removed or renamed, its
type no longer fits, its settings are invalid, there are no values to check, or an
error occurred) has a reason instead of counts, so it is never shown as having zero
violations, and only rules evaluated on both datasets are compared. Violations are
counted per rule and never added up across rules: one row can fail several rules.

Consistency runs two automatic checks of the Quality page, unchanged, with fuzzy
matching off: Inconsistent Text (formatting inconsistencies: the same value written with
different case or spacing, or with extra spaces) and Mixed Types (type mismatches:
values that are not numbers or dates in a column that otherwise is). Only Issue findings
count; review findings (possible spelling variants, dates in another format, ambiguous
dates, columns without a dominant type) do not. Per column and check, the affected cells
are the union of the findings' row positions, so a cell is counted once even if several
findings name it, as the checks' own ``affected_units``. A column that a check did not
measure keeps the check's reason instead of a count: skipped columns (typed,
identifiers, text checked by the other check, too few values, empty) and Mixed Types
columns that only got a column-level review finding (no type to measure against).
Because review findings are left out, the Mixed Types total can be lower than that
check's scored count for date columns, which also counts dates in another format.

Pure functions: the data is only read, never changed.
"""

from collections.abc import Iterable, Mapping
from typing import Final

import numpy as np
import pandas as pd

from core.common.impact_types import (
    ColumnCheck,
    ColumnConsistency,
    ColumnConsistencyChange,
    RuleCheck,
    RuleComparison,
)
from core.common.quality_types import CheckResult, Finding, Severity, SourceIdentity
from core.common.rule_types import NotEvaluatedReason, QualityRule
from core.quality.custom_rules import evaluate_rule
from core.quality.mixed_types import check_mixed_types
from core.quality.text_consistency import check_inconsistent_text

# Mixed Types findings about a whole column with no type to measure against (Review).
UNMEASURED_KINDS: Final = {
    "no_dominant_type": "No dominant type: the values mix types (a review on the Quality page).",
    "ambiguous_date_order": "Dates with an ambiguous day and month order (a review on the "
    "Quality page).",
    "mixed_value_kinds": "Values of different kinds (a review on the Quality page).",
}
EXTRA_SPACES_KIND: Final = "extra_spaces"

RuleKey = tuple[str, int]  # (rule_id, revision)


def rule_key(rule: QualityRule) -> RuleKey:
    return rule.rule_id, rule.revision


def rule_check(rule: QualityRule, data: pd.DataFrame, identity: SourceIdentity) -> RuleCheck:
    """One rule on one dataset version, by the Quality page's rule engine."""
    result = evaluate_rule(rule, data, identity)
    reason = result.not_evaluated_reason
    if reason is None:
        return RuleCheck(checked=result.checked, failed=result.failed)
    if reason is NotEvaluatedReason.INVALID and result.validity.reason is not None:
        why = result.validity.reason.value  # for example "column not found"
        message = result.validity.message
    else:
        why, message = reason.value, result.message
    return RuleCheck(not_evaluated=why, message=message)


def compare_rules(
    rules: Iterable[QualityRule],
    original: Mapping[RuleKey, RuleCheck],
    cleaned: Mapping[RuleKey, RuleCheck],
) -> tuple[RuleComparison, ...]:
    """Each rule's checks side by side, in the rules' order."""
    return tuple(
        RuleComparison(
            rule_id=rule.rule_id,
            revision=rule.revision,
            label=rule.label,
            rule_type=rule.rule_type.label,
            column=rule.column,
            original=original[rule_key(rule)],
            cleaned=cleaned[rule_key(rule)],
        )
        for rule in rules
    )


# --- Consistency ---------------------------------------------------------------------


def affected_cells(findings: Iterable[Finding], *, kinds: Iterable[str] | None = None) -> dict:
    """Per column, the distinct rows named by the Issue findings (optionally of ``kinds``):
    a cell named by several findings counts once."""
    wanted = None if kinds is None else set(kinds)
    rows: dict[str, list[np.ndarray]] = {}
    for finding in findings:
        if finding.severity is not Severity.ISSUE or (
            wanted is not None and finding.kind not in wanted
        ):
            continue
        for column in finding.columns:
            rows.setdefault(column, []).append(np.asarray(finding.row_positions))
    return {column: int(len(np.unique(np.concatenate(parts)))) for column, parts in rows.items()}


def consistency_counts(data: pd.DataFrame) -> tuple[ColumnConsistency, ...]:
    """Both consistency checks on every column of ``data``, in order."""
    analysis: dict = {}  # each text column is classified once, shared by both checks
    text = check_inconsistent_text(data, fuzzy_comparison_limit=0, analysis=analysis)
    mixed = check_mixed_types(data, analysis=analysis)
    unmeasured = {
        column: reason
        for finding in mixed.findings
        if (reason := UNMEASURED_KINDS.get(finding.kind))
        for column in finding.columns
    }
    formatting = _column_checks(text, affected_cells(text.findings), {})
    mismatches = _column_checks(mixed, affected_cells(mixed.findings), unmeasured)
    spaces = affected_cells(text.findings, kinds=(EXTRA_SPACES_KIND,))
    names = [str(name) for name in data.columns]
    return tuple(
        ColumnConsistency(
            name,
            formatting(name),
            mismatches(name),
            extra_space_cells=spaces.get(name, 0),
        )
        for name in names
    )


def compare_consistency(
    original: Iterable[ColumnConsistency], cleaned: Iterable[ColumnConsistency]
) -> tuple[ColumnConsistencyChange, ...]:
    """Every column name of either dataset, matched by exact name: Original's first."""
    before = {column.name: column for column in original}
    after = {column.name: column for column in cleaned}
    names = [*before, *(name for name in after if name not in before)]
    return tuple(ColumnConsistencyChange(name, before.get(name), after.get(name)) for name in names)


def _column_checks(result: CheckResult, cells: Mapping[str, int], unmeasured: Mapping[str, str]):
    """A function giving each column's ``ColumnCheck`` from one check's result."""
    checked = set(result.columns_checked)
    skipped = {item.column: item.reason for item in result.columns_skipped}
    fallback = result.error or result.not_scored_reason or "Not checked."

    def check(name: str) -> ColumnCheck:
        if name in unmeasured:
            return ColumnCheck(None, unmeasured[name])
        if name in checked:
            return ColumnCheck(cells.get(name, 0))
        return ColumnCheck(None, skipped.get(name, fallback))

    return check
