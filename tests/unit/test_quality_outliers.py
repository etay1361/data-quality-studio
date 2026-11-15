"""Outliers check (core/quality/outliers.py)."""

import numpy as np
import pandas as pd
import pytest

from core.common.quality_types import CheckOutcome, ScoringUnit, Severity
from core.profiling.profiler import numeric_summary
from core.quality.outliers import check_outliers


def skip_reasons(result) -> dict[str, str]:
    return {item.column: item.reason for item in result.columns_skipped}


def test_symmetric_data_with_two_extremes() -> None:
    values = [float(v) for v in range(1, 41)] + [-500.0, 900.0]
    result = check_outliers(pd.DataFrame({"x": values}))
    (finding,) = result.findings
    assert finding.severity is Severity.REVIEW
    assert finding.row_positions.tolist() == [40, 41]
    assert (finding.details["below"], finding.details["above"]) == (1, 1)
    assert (result.unit, result.relevant_units, result.affected_units) == (ScoringUnit.VALUE, 42, 2)
    assert result.scored  # Review findings still count toward the score


def test_bounds_use_profiling_quartiles() -> None:
    values = pd.Series(np.random.default_rng(3).lognormal(3, 0.6, 500))
    (finding,) = check_outliers(pd.DataFrame({"price": values})).findings
    summary = numeric_summary(values)
    iqr = summary.q3 - summary.q1
    assert finding.details["q1"] == pytest.approx(summary.q1)
    assert finding.details["q3"] == pytest.approx(summary.q3)
    assert finding.details["lower_bound"] == pytest.approx(summary.q1 - 1.5 * iqr)
    assert finding.details["upper_bound"] == pytest.approx(summary.q3 + 1.5 * iqr)
    outside = (values < finding.details["lower_bound"]) | (values > finding.details["upper_bound"])
    assert finding.row_positions.tolist() == np.flatnonzero(outside.to_numpy()).tolist()


def test_skewed_data_flags_its_long_tail() -> None:
    values = [10.0] * 10 + [float(v) for v in range(11, 31)] + [400.0, 500.0]
    (finding,) = check_outliers(pd.DataFrame({"x": values})).findings
    assert finding.details["above"] == 2
    assert finding.details["below"] == 0


def test_no_outliers_passes_and_is_scored() -> None:
    result = check_outliers(pd.DataFrame({"x": [float(v) for v in range(30)]}))
    assert result.outcome is CheckOutcome.PASSED
    assert (result.relevant_units, result.affected_units) == (30, 0)


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ([1.0, 2.0, 3.0, 50.0], "needs at least 20"),
        ([5.0] * 30, "Two or fewer distinct"),
        ([0.0] * 15 + [1.0] * 15, "Two or fewer distinct"),
        ([7.0] * 25 + [1.0, 2.0, 30.0], "IQR is 0"),
    ],
    ids=["too-few", "constant", "binary", "iqr-zero"],
)
def test_unsuitable_distributions_are_skipped_with_a_reason(values, reason: str) -> None:
    result = check_outliers(pd.DataFrame({"x": values}))
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert reason in skip_reasons(result)["x"]


def test_identifiers_booleans_dates_and_text_are_excluded() -> None:
    data = pd.DataFrame(
        {
            "customer_id": range(1000, 1030),
            "flag": [True, False] * 15,
            "when": pd.date_range("2025-01-01", periods=30),
            "name": [f"n{i}" for i in range(30)],
            "code": pd.Series([f"{n:05d}" for n in range(30)], dtype="str"),
        }
    )
    reasons = skip_reasons(check_outliers(data))
    assert "Likely Identifier" in reasons["customer_id"]
    assert "Boolean" in reasons["flag"]
    assert "Dates" in reasons["when"]
    assert reasons["name"] == "Not numeric."
    assert "Likely Identifier" in reasons["code"]


def test_likely_numeric_text_uses_recognized_numbers_only() -> None:
    values = [str(v) for v in range(1, 41)] + ["9000", "n/a", "two"]
    result = check_outliers(pd.DataFrame({"qty": pd.Series(values, dtype="str")}))
    (finding,) = result.findings
    assert finding.row_positions.tolist() == [40]
    assert result.relevant_units == 41  # the 41 recognized numbers


def test_missing_and_infinite_values_are_left_out_and_disclosed() -> None:
    values = [float(v) for v in range(30)] + [None, np.inf, -np.inf]
    result = check_outliers(pd.DataFrame({"x": values}))
    assert result.relevant_units == 30
    assert result.limitations == ("x: 2 infinite values left out of the calculation.",)


@pytest.mark.parametrize(
    "data", [pd.DataFrame(), pd.DataFrame({"a": []}), pd.DataFrame({"e": [None, None]})]
)
def test_outliers_does_not_apply_to_empty_input(data) -> None:
    assert check_outliers(data).outcome is CheckOutcome.NOT_APPLICABLE


def test_outliers_never_changes_the_data() -> None:
    data = pd.DataFrame({"x": [float(v) for v in range(30)] + [999.0]})
    before = data.copy(deep=True)
    check_outliers(data)
    pd.testing.assert_frame_equal(data, before)
