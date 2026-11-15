"""The Quality Score (PRODUCT_SPEC.md, section 6, "Quality Score").

For every check that was selected, completed, is applicable, and has a valid
denominator::

    check score   = 100 × (1 − affected units / relevant units)
    Quality Score = arithmetic mean of the check scores (all checks weigh the same)

Excluded, with the reason recorded: checks that were not selected, failed, are Not
Applicable, are marked as not scored, or have no relevant units. Severity does not
weight anything, and review statuses never change the score.

Arithmetic is exact (``fractions.Fraction``). Displayed values are rounded to one
decimal with ROUND_HALF_UP. When the displayed value is "100.0" but the exact score is
below 100, ``QualityScore.rounded_to_100`` is set so the interface can say so.
"""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Final

from core.common.quality_types import (
    CheckId,
    CheckOutcome,
    CheckResult,
    CheckScore,
    ExcludedCheck,
    QualityScore,
)

_ONE_DECIMAL: Final = Decimal("0.1")
_SCORED_OUTCOMES: Final = frozenset({CheckOutcome.PASSED, CheckOutcome.FINDINGS_DETECTED})


def check_score(relevant_units: int, affected_units: int) -> Fraction:
    """``100 × (1 − affected / relevant)`` as an exact fraction."""
    if relevant_units <= 0:
        raise ValueError("relevant_units must be positive")
    if not 0 <= affected_units <= relevant_units:
        raise ValueError("affected_units must be between 0 and relevant_units")
    return 100 * (1 - Fraction(affected_units, relevant_units))


def format_score(value: Fraction) -> str:
    """One decimal, rounded half up: 99.95 -> "100.0", 99.94 -> "99.9"."""
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return str(exact.quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP))


def exclusion_reason(result: CheckResult) -> str | None:
    """Why a completed or failed check does not count, or None when it counts."""
    if result.outcome is CheckOutcome.FAILED:
        return "The check failed and did not complete."
    if result.outcome is CheckOutcome.NOT_APPLICABLE:
        return result.not_scored_reason or "The check does not apply to this dataset."
    if result.outcome not in _SCORED_OUTCOMES:  # defensive: future outcomes
        return f"Outcome {result.outcome.value} is not scored."
    if not result.scored:
        return result.not_scored_reason or "The check is not scored."
    if result.relevant_units <= 0:
        return "There was nothing to measure."
    return None


def quality_score(
    results: Iterable[CheckResult], selected: Iterable[CheckId] | None = None
) -> QualityScore:
    """Combine check results into the Quality Score.

    ``selected`` lists the checks the user selected (default: the checks in
    ``results``). Selected checks without a result are reported as excluded, and so are
    unselected checks, so the coverage always accounts for all six checks.
    """
    by_check = {result.check: result for result in results}
    chosen = set(by_check) if selected is None else set(selected)
    scores: list[CheckScore] = []
    exact: list[Fraction] = []
    excluded: list[ExcludedCheck] = []
    for check in CheckId:
        if check not in chosen:
            excluded.append(ExcludedCheck(check, "Not selected."))
            continue
        result = by_check.get(check)
        if result is None:
            excluded.append(ExcludedCheck(check, "Selected, but no result is available."))
            continue
        reason = exclusion_reason(result)
        if reason is not None:
            excluded.append(ExcludedCheck(check, reason))
            continue
        value = check_score(result.relevant_units, result.affected_units)
        exact.append(value)
        scores.append(
            CheckScore(
                check=check,
                unit=result.unit,
                relevant_units=result.relevant_units,
                affected_units=result.affected_units,
                score=float(value),
                display=format_score(value),
            )
        )
    if not exact:
        return QualityScore(None, None, False, (), tuple(excluded))
    overall = sum(exact, Fraction(0)) / len(exact)
    display = format_score(overall)
    return QualityScore(
        value=float(overall),
        display=display,
        rounded_to_100=display == "100.0" and overall < 100,
        checks=tuple(scores),
        excluded=tuple(excluded),
    )
