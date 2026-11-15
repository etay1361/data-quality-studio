"""Mixed Types check (core/quality/mixed_types.py)."""

from datetime import datetime

import pandas as pd
import pytest

from core.common.quality_types import CheckOutcome, ScoringUnit, Severity
from core.quality.mixed_types import check_mixed_types


def text(*values: object, name: str = "column") -> pd.DataFrame:
    return pd.DataFrame({name: pd.Series(list(values), dtype="str")})


def skip_reasons(result) -> dict[str, str]:
    return {item.column: item.reason for item in result.columns_skipped}


def test_values_that_are_not_numbers_are_issues_in_a_likely_numeric_column() -> None:
    result = check_mixed_types(text(*[str(n) for n in range(18)], "two", "five"))
    (finding,) = result.findings
    assert finding.kind == "not_a_number"
    assert finding.severity is Severity.ISSUE
    assert finding.row_positions.tolist() == [18, 19]
    assert (result.unit, result.relevant_units, result.affected_units) == (ScoringUnit.CELL, 20, 2)
    assert result.scored


def test_dates_separate_invalid_other_format_and_ambiguous_values() -> None:
    iso = [f"2025-02-{day:02d}" for day in range(1, 28)]
    result = check_mixed_types(text(*iso, "12/31/2025", "03/04/2025", "soon"))
    found = {finding.kind: finding for finding in result.findings}
    assert found["not_a_date"].severity is Severity.ISSUE
    assert found["other_date_format"].severity is Severity.REVIEW
    assert "MM/DD/YYYY" in found["other_date_format"].title
    assert found["ambiguous_date"].severity is Severity.REVIEW
    assert [found[k].row_positions.tolist() for k in ("other_date_format", "ambiguous_date")] == [
        [27],
        [28],
    ]
    assert (result.relevant_units, result.affected_units) == (30, 3)  # each cell once


def test_markers_and_blank_text_belong_to_missing_values_not_mixed_types() -> None:
    values = [str(n) for n in range(20)] + ["N/A", "unknown", "   ", "two"]
    result = check_mixed_types(text(*values))
    (finding,) = result.findings
    assert finding.row_positions.tolist() == [23]  # only "two"
    assert (result.relevant_units, result.affected_units) == (21, 1)


@pytest.mark.parametrize(
    "values",
    [
        [f"{n:05d}" for n in range(1, 30)],  # leading zeros
        [f"40000000000000{n:02d}" for n in range(10)],  # more than 15 digits
    ],
    ids=["leading-zeros", "long-digits"],
)
def test_identifiers_kept_as_text_are_protected(values) -> None:
    result = check_mixed_types(text(*values, "N/A", name="code"))
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert "Likely Identifier" in skip_reasons(result)["code"]


def test_text_codes_named_like_identifiers_are_protected() -> None:
    result = check_mixed_types(text(*[f"ORD-{n}" for n in range(20)], name="order_id"))
    assert "Likely Identifier" in skip_reasons(result)["order_id"]


def test_numbers_kept_as_text_still_get_semantic_checks() -> None:
    # A column the user kept as text at import is still Likely Numeric when it holds
    # numbers, so a word among them is reported. Storage choice is not meaning.
    result = check_mixed_types(text(*[str(n * 1.5) for n in range(30)], "lots", name="amount"))
    assert [finding.kind for finding in result.findings] == ["not_a_number"]


def test_mixed_columns_get_a_review_finding_and_are_not_scored() -> None:
    result = check_mixed_types(text("1", "2", "3", "4", "a", "b", "c"))
    (finding,) = result.findings
    assert finding.kind == "no_dominant_type"
    assert finding.severity is Severity.REVIEW
    assert finding.row_positions.tolist() == [4, 5, 6]
    assert result.outcome is CheckOutcome.FINDINGS_DETECTED
    assert not result.scored
    assert result.relevant_units == 0
    assert "established type" in result.not_scored_reason


def test_wholly_ambiguous_date_columns_get_one_review_finding() -> None:
    result = check_mixed_types(
        text("01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "09/10/2025")
    )
    (finding,) = result.findings
    assert finding.kind == "ambiguous_date_order"
    assert finding.severity is Severity.REVIEW
    assert result.relevant_units == 0


def test_python_values_of_different_kinds_get_a_review_finding() -> None:
    data = pd.DataFrame(
        {"m": pd.Series(["a", "b", datetime(2025, 1, 1), "c", "d", "e"], dtype=object)}
    )
    result = check_mixed_types(data)
    (finding,) = result.findings
    assert finding.kind == "mixed_value_kinds"
    assert dict(finding.details["kinds"]) == {"Text": 5, "Date/time": 1}


def test_typed_columns_are_not_measured() -> None:
    data = pd.DataFrame(
        {
            "n": [1.5, 2.5],
            "i": [1, 2],
            "b": [True, False],
            "d": pd.to_datetime(["2025-01-01", None]),
        }
    )
    result = check_mixed_types(data)
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert all("Stored as" in reason for reason in skip_reasons(result).values())


def test_plain_text_and_small_columns_have_no_expectation() -> None:
    data = pd.DataFrame(
        {
            "t": pd.Series(["a", "b", "c", "d", "e"], dtype="str"),
            "few": pd.Series(["1", "x", None, None, None], dtype="str"),
        }
    )
    reasons = skip_reasons(check_mixed_types(data))
    assert "no type expectation" in reasons["t"]
    assert "Too few values" in reasons["few"]


def test_columns_of_only_markers_are_left_to_missing_values() -> None:
    result = check_mixed_types(text("N/A", "null", None))
    assert "Missing Values" in skip_reasons(result)["column"]


@pytest.mark.parametrize(
    "data", [pd.DataFrame(), pd.DataFrame({"a": []}), pd.DataFrame({"e": [None]})]
)
def test_mixed_types_does_not_apply_to_empty_input(data) -> None:
    assert check_mixed_types(data).outcome is CheckOutcome.NOT_APPLICABLE


def test_clean_numeric_text_passes_and_is_scored() -> None:
    result = check_mixed_types(text(*[str(n) for n in range(10)]))
    assert result.outcome is CheckOutcome.PASSED
    assert (result.relevant_units, result.affected_units, result.scored) == (10, 0, True)


def test_mixed_types_never_changes_the_data() -> None:
    data = text(*[str(n) for n in range(18)], "N/A", " two ")
    before = data.copy(deep=True)
    check_mixed_types(data)
    pd.testing.assert_frame_equal(data, before)
