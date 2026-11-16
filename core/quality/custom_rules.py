"""Custom quality rules: evaluate user-defined rules on a dataset version.

Public interface (contracts in ``core.common.rule_types``):

- ``parameter_problems`` / ``validate_rule``: check a rule's settings without data.
- ``rule_validity``: whether a rule can be evaluated on a dataset version.
- ``evaluate_rule``: evaluate one rule, enabled or not (an explicit single run).
- ``evaluate_rules``: evaluate several rules, by default only the enabled ones.

Guarantees:

- The data is only read; the input DataFrame is never changed.
- Invalid rules (bad settings, missing or incompatible column, ambiguous date format)
  are not evaluated: every row is Not Evaluated, with the reason.
- An unexpected error in one rule produces a Not Evaluated result marked as an
  evaluation error, distinct from an Invalid rule and from failed values, and never
  affects other rules. Errors are logged by rule and exception type, without values.
- Results record the rule's identity and revision and the evaluated source and
  version, and contain no run time, so evaluating the same rule on the same data gives
  equal results.
- Custom rules do not change the Quality Score, findings, or review statuses.
"""

import logging
from collections.abc import Iterable
from typing import Final

import numpy as np
import pandas as pd

from core.common.quality_types import SourceIdentity
from core.common.rule_types import (
    FailureCount,
    NotEvaluatedReason,
    QualityRule,
    RuleOutcome,
    RuleResult,
    RuleValidity,
)
from core.quality.rule_evaluators import evaluate_column
from core.quality.rule_validation import (
    parameter_problems,
    rule_validity,
    validate_rule,
    validity_and_context,
)

__all__ = [
    "ERROR_MESSAGE",
    "evaluate_rule",
    "evaluate_rules",
    "parameter_problems",
    "rule_validity",
    "validate_rule",
]

ERROR_MESSAGE: Final = (
    "This rule could not be evaluated because of an unexpected error. Other rules are "
    "not affected. Edit the rule or run it again."
)

logger = logging.getLogger(__name__)


def evaluate_rules(
    rules: Iterable[QualityRule],
    data: pd.DataFrame,
    identity: SourceIdentity,
    *,
    enabled_only: bool = True,
) -> tuple[RuleResult, ...]:
    """Evaluate the rules in order; disabled rules are skipped when ``enabled_only``."""
    return tuple(
        evaluate_rule(rule, data, identity) for rule in rules if rule.enabled or not enabled_only
    )


def evaluate_rule(rule: QualityRule, data: pd.DataFrame, identity: SourceIdentity) -> RuleResult:
    """Evaluate one rule on ``data``, the dataset version named by ``identity``."""
    row_count = len(data)
    try:
        validity, context = validity_and_context(rule, data)
        if not validity.is_valid:
            return _not_evaluated(rule, identity, row_count, NotEvaluatedReason.INVALID, validity)
        evaluation = evaluate_column(rule.rule_type, rule.params, context)
        checked = evaluation.checked
        failed = evaluation.failed
        counts = tuple(
            FailureCount(reason, int((mask & checked).sum()))
            for reason, mask in evaluation.failures.items()
            if (mask & checked).any()
        )
        n_checked, n_failed = int(checked.sum()), int(failed.sum())
        if n_checked == 0:
            return _not_evaluated(
                rule,
                identity,
                row_count,
                NotEvaluatedReason.NO_CHECKED_VALUES,
                message=(
                    "The dataset has no rows to check."
                    if row_count == 0
                    else "There are no values to check: every value is missing."
                ),
            )
        return RuleResult(
            rule_id=rule.rule_id,
            revision=rule.revision,
            rule_type=rule.rule_type,
            column=rule.column,
            identity=identity,
            outcome=RuleOutcome.FAILED if n_failed else RuleOutcome.PASSED,
            row_count=row_count,
            checked=n_checked,
            passed=n_checked - n_failed,
            failed=n_failed,
            not_evaluated=row_count - n_checked,
            failing_rows=np.flatnonzero(failed),
            failure_counts=counts,
        )
    except Exception as error:  # isolate the failure; never log cell values
        logger.error(
            "Custom rule %s (%s) could not be evaluated: %s",
            rule.rule_id,
            rule.rule_type.value,
            type(error).__name__,
        )
        return _not_evaluated(
            rule, identity, row_count, NotEvaluatedReason.ERROR, message=ERROR_MESSAGE
        )


def _not_evaluated(
    rule: QualityRule,
    identity: SourceIdentity,
    row_count: int,
    reason: NotEvaluatedReason,
    validity: RuleValidity | None = None,
    *,
    message: str | None = None,
) -> RuleResult:
    kwargs = {"validity": validity} if validity is not None else {}
    return RuleResult(
        rule_id=rule.rule_id,
        revision=rule.revision,
        rule_type=rule.rule_type,
        column=rule.column,
        identity=identity,
        outcome=RuleOutcome.NOT_EVALUATED,
        row_count=row_count,
        not_evaluated=row_count,
        not_evaluated_reason=reason,
        message=message if message is not None else (validity.message if validity else None),
        **kwargs,
    )
