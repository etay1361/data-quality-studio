"""Quality Score calculation (core/quality/scoring.py)."""

from fractions import Fraction

import numpy as np
import pytest

from core.common.quality_types import (
    CheckId,
    CheckOutcome,
    CheckResult,
    Finding,
    FindingScope,
    ScoringUnit,
    Severity,
)
from core.quality.scoring import check_score, format_score, quality_score


def result(
    check: CheckId,
    relevant: int,
    affected: int,
    *,
    outcome: CheckOutcome | None = None,
    scored: bool = True,
    findings: tuple[Finding, ...] = (),
) -> CheckResult:
    if outcome is None:
        outcome = CheckOutcome.FINDINGS_DETECTED if affected else CheckOutcome.PASSED
    return CheckResult(
        check=check,
        outcome=outcome,
        findings=findings,
        unit=ScoringUnit.CELL,
        relevant_units=relevant,
        affected_units=affected,
        scored=scored,
        not_scored_reason=None if scored else "Not scored for a test reason.",
    )


def review_finding(rows) -> Finding:
    return Finding(
        check=CheckId.OUTLIERS,
        kind="iqr_outliers",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=("price",),
        key=("price",),
        title="price: outliers",
        explanation="",
        recommendation=None,
        row_positions=np.array(rows),
        cell_count=len(rows),
    )


# --- Single check --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("relevant", "affected", "expected"),
    [(100, 0, 100), (100, 100, 0), (1000, 15, Fraction(985, 10)), (3, 1, Fraction(200, 3))],
)
def test_check_score_is_the_share_of_unaffected_units(relevant, affected, expected) -> None:
    assert check_score(relevant, affected) == expected


@pytest.mark.parametrize(("relevant", "affected"), [(0, 0), (-1, 0), (10, 11), (10, -1)])
def test_check_score_rejects_invalid_inputs(relevant: int, affected: int) -> None:
    with pytest.raises(ValueError):
        check_score(relevant, affected)


# --- Rounding ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (Fraction(9995, 100), "100.0"),  # exactly 99.95 rounds half up
        (Fraction(9994, 100), "99.9"),
        (Fraction(99949, 1000), "99.9"),
        (Fraction(1, 20), "0.1"),  # 0.05
        (Fraction(0), "0.0"),
        (Fraction(100), "100.0"),
        (Fraction(200, 3), "66.7"),
        (Fraction(1985, 20), "99.3"),  # 99.25 rounds half up, not to even
    ],
)
def test_scores_are_shown_with_one_decimal_rounded_half_up(value, shown: str) -> None:
    assert format_score(value) == shown


def test_rounding_to_100_is_flagged_when_the_exact_score_is_below_100() -> None:
    score = quality_score([result(CheckId.MISSING_VALUES, 10_000, 3)])  # 99.97
    assert score.display == "100.0"
    assert score.rounded_to_100
    assert score.value == pytest.approx(99.97)


def test_a_perfect_score_is_not_flagged() -> None:
    score = quality_score([result(CheckId.MISSING_VALUES, 50, 0)])
    assert (score.display, score.rounded_to_100) == ("100.0", False)


def test_a_score_just_below_the_rounding_boundary_is_not_flagged() -> None:
    score = quality_score([result(CheckId.MISSING_VALUES, 2000, 2)])  # 99.9
    assert (score.display, score.rounded_to_100) == ("99.9", False)


# --- Combining checks ----------------------------------------------------------------


def test_overall_score_is_the_unweighted_mean_of_eligible_checks() -> None:
    score = quality_score(
        [
            result(CheckId.MISSING_VALUES, 14_000, 107),
            result(CheckId.DUPLICATE_ROWS, 1000, 15),
            result(CheckId.EMPTY_COLUMNS, 15, 1),
        ]
    )
    expected = (
        float(check_score(14_000, 107)) + 98.5 + float(check_score(15, 1))
    ) / 3  # equal weight regardless of unit or size
    assert score.value == pytest.approx(expected)
    assert [item.check for item in score.checks] == [
        CheckId.MISSING_VALUES,
        CheckId.DUPLICATE_ROWS,
        CheckId.EMPTY_COLUMNS,
    ]
    assert score.checks[1].display == "98.5"


def test_review_findings_count_like_any_other_affected_units() -> None:
    outliers = result(
        CheckId.OUTLIERS, 200, 4, findings=(review_finding([1, 2, 3, 4]),)
    )  # Review severity, still scored
    score = quality_score([outliers])
    assert score.value == pytest.approx(98.0)
    assert [item.check for item in score.checks] == [CheckId.OUTLIERS]


@pytest.mark.parametrize(
    ("check_result", "reason"),
    [
        (result(CheckId.MIXED_TYPES, 0, 0, outcome=CheckOutcome.NOT_APPLICABLE), "apply"),
        (CheckResult.failed(CheckId.OUTLIERS, ScoringUnit.VALUE, "boom"), "failed"),
        (result(CheckId.MIXED_TYPES, 10, 0, scored=False), "test reason"),
        (result(CheckId.MIXED_TYPES, 0, 0), "nothing to measure"),
    ],
)
def test_ineligible_checks_are_excluded_with_a_reason(check_result, reason: str) -> None:
    score = quality_score([check_result, result(CheckId.MISSING_VALUES, 10, 1)])
    assert [item.check for item in score.checks] == [CheckId.MISSING_VALUES]
    excluded = {item.check: item.reason for item in score.excluded}
    assert reason in excluded[check_result.check].lower()
    assert score.value == pytest.approx(90.0)


def test_unselected_checks_are_reported_as_excluded() -> None:
    score = quality_score(
        [result(CheckId.MISSING_VALUES, 10, 0)],
        selected=[CheckId.MISSING_VALUES, CheckId.OUTLIERS],
    )
    excluded = {item.check: item.reason for item in score.excluded}
    assert excluded[CheckId.OUTLIERS] == "Selected, but no result is available."
    assert excluded[CheckId.EMPTY_COLUMNS] == "Not selected."
    assert len(score.checks) + len(score.excluded) == len(CheckId)
    assert score.coverage == "Based on 1 of 6 checks."


def test_results_for_unselected_checks_are_ignored() -> None:
    score = quality_score(
        [result(CheckId.MISSING_VALUES, 10, 5), result(CheckId.OUTLIERS, 10, 0)],
        selected=[CheckId.OUTLIERS],
    )
    assert score.value == 100.0
    assert [item.check for item in score.checks] == [CheckId.OUTLIERS]


def test_no_eligible_check_gives_no_score_rather_than_0_or_100() -> None:
    score = quality_score([result(CheckId.OUTLIERS, 0, 0, outcome=CheckOutcome.NOT_APPLICABLE)])
    assert score.value is None
    assert score.display is None
    assert not score.rounded_to_100
    assert score.coverage == "No check could be scored."


def test_review_status_cannot_change_the_score() -> None:
    # The score is computed from check results only; it takes no review input at all.
    first = quality_score([result(CheckId.OUTLIERS, 100, 7)])
    second = quality_score([result(CheckId.OUTLIERS, 100, 7)])
    assert first.value == second.value == pytest.approx(93.0)
