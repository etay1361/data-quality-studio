"""Empty Columns and Missing Values checks (core/quality/completeness.py)."""

import numpy as np
import pandas as pd
import pytest

from core.common.quality_types import CheckOutcome, FindingScope, ScoringUnit, Severity
from core.quality.completeness import check_empty_columns, check_missing_values


def by_kind(result, kind: str):
    return [finding for finding in result.findings if finding.kind == kind]


# --- Empty Columns -------------------------------------------------------------------


def test_empty_columns_are_issue_findings_per_column() -> None:
    data = pd.DataFrame({"a": [1, 2], "empty": [None, None], "b": ["x", None]})
    result = check_empty_columns(data)
    assert result.outcome is CheckOutcome.FINDINGS_DETECTED
    assert (result.unit, result.relevant_units, result.affected_units) == (
        ScoringUnit.COLUMN,
        3,
        1,
    )
    (finding,) = result.findings
    assert finding.columns == ("empty",)
    assert finding.severity is Severity.ISSUE
    assert finding.scope is FindingScope.COLUMN
    assert finding.row_count == 0  # never inflates the affected-row count
    assert result.affected_rows == 0
    assert result.affected_columns == ("empty",)


def test_blank_text_does_not_make_a_column_empty() -> None:
    data = pd.DataFrame({"blank": ["  ", "", None]}, dtype=object)
    assert check_empty_columns(data).outcome is CheckOutcome.PASSED


def test_no_empty_columns_passes() -> None:
    result = check_empty_columns(pd.DataFrame({"a": [1]}))
    assert result.outcome is CheckOutcome.PASSED
    assert (result.relevant_units, result.affected_units) == (1, 0)


@pytest.mark.parametrize(
    ("data", "reason"),
    [(pd.DataFrame(), "no columns"), (pd.DataFrame({"a": []}), "no rows")],
)
def test_empty_columns_does_not_apply_without_rows_or_columns(data, reason) -> None:
    result = check_empty_columns(data)
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert reason in result.not_scored_reason


# --- Missing Values ------------------------------------------------------------------


def test_actual_missing_cells_are_issue_findings_per_column() -> None:
    data = pd.DataFrame(
        {"a": [1.0, None, 3.0, None], "b": ["x", "y", None, "z"], "c": [1, 2, 3, 4]}
    )
    result = check_missing_values(data)
    missing = by_kind(result, "missing_cells")
    assert [finding.columns for finding in missing] == [("a",), ("b",)]
    assert [finding.cell_count for finding in missing] == [2, 1]
    assert missing[0].row_positions.tolist() == [1, 3]
    assert all(finding.severity is Severity.ISSUE for finding in missing)
    assert (result.relevant_units, result.affected_units) == (12, 3)
    assert result.outcome is CheckOutcome.FINDINGS_DETECTED


@pytest.mark.parametrize("marker", ["N/A", "n/a", "NULL", "null", " unknown ", "Unknown", "NaN"])
def test_suspected_markers_are_review_findings_and_never_missing(marker: str) -> None:
    data = pd.DataFrame({"status": ["ok", marker, "late"]}, dtype="str")
    result = check_missing_values(data)
    (finding,) = result.findings
    assert finding.kind == "suspected_marker"
    assert finding.severity is Severity.REVIEW
    assert finding.key == ("status", marker)
    assert finding.row_positions.tolist() == [1]
    assert result.affected_units == 0  # markers are not counted as missing cells
    assert data["status"].tolist()[1] == marker  # the value is preserved exactly


def test_markers_are_grouped_by_their_exact_spelling() -> None:
    data = pd.DataFrame({"s": ["N/A", "n/a", "N/A", "x"]}, dtype="str")
    markers = by_kind(check_missing_values(data), "suspected_marker")
    assert [(f.details["marker"], f.cell_count) for f in markers] == [("N/A", 2), ("n/a", 1)]


@pytest.mark.parametrize("value", ["-", "--", "?", "none of these", "NA-1"])
def test_ambiguous_tokens_are_not_markers(value: str) -> None:
    data = pd.DataFrame({"s": [value, "x"]}, dtype="str")
    assert check_missing_values(data).findings == ()


def test_empty_and_whitespace_text_is_one_blank_review_finding() -> None:
    data = pd.DataFrame({"s": ["", "  ", "\t", "x", None]}, dtype=object)
    result = check_missing_values(data)
    (blank,) = by_kind(result, "blank_text")
    assert blank.severity is Severity.REVIEW
    assert blank.row_positions.tolist() == [0, 1, 2]
    assert result.affected_units == 1  # only the real missing cell counts


def test_numbers_are_never_markers() -> None:
    data = pd.DataFrame({"n": [1.0, float("nan"), 3.0]})
    result = check_missing_values(data)
    assert [finding.kind for finding in result.findings] == ["missing_cells"]


def test_markers_in_mixed_object_columns_are_found_among_other_types() -> None:
    data = pd.DataFrame({"m": [1, "N/A", 2.5, None, "x"]}, dtype=object)
    kinds = [finding.kind for finding in check_missing_values(data).findings]
    assert kinds == ["missing_cells", "suspected_marker"]


def test_completely_empty_columns_are_left_to_empty_columns() -> None:
    data = pd.DataFrame({"a": [1.0, None], "empty": [None, None]})
    result = check_missing_values(data)
    assert result.relevant_units == 2  # only column "a"
    assert result.affected_units == 1
    assert [s.column for s in result.columns_skipped] == ["empty"]
    assert result.columns_checked == ("a",)


def test_only_empty_columns_means_not_applicable() -> None:
    result = check_missing_values(pd.DataFrame({"e": [None, None]}))
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert "Empty Columns" in result.not_scored_reason


@pytest.mark.parametrize("data", [pd.DataFrame(), pd.DataFrame({"a": []})])
def test_missing_values_does_not_apply_without_rows_or_columns(data) -> None:
    assert check_missing_values(data).outcome is CheckOutcome.NOT_APPLICABLE


def test_no_missing_values_passes() -> None:
    result = check_missing_values(pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}))
    assert result.outcome is CheckOutcome.PASSED
    assert result.affected_units == 0


def test_findings_never_overlap_cells() -> None:
    data = pd.DataFrame({"s": [None, "N/A", " ", "x"]}, dtype=object)
    result = check_missing_values(data)
    rows = np.concatenate([finding.row_positions for finding in result.findings])
    assert len(rows) == len(set(rows.tolist())) == result.affected_cells == 3


def test_checks_never_change_the_data() -> None:
    data = pd.DataFrame({"s": [None, " N/A ", "", "x"], "e": [None] * 4}, dtype=object)
    before = data.copy(deep=True)
    check_missing_values(data)
    check_empty_columns(data)
    pd.testing.assert_frame_equal(data, before)
