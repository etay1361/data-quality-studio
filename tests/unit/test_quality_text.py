"""Inconsistent Text check and text matching (core/quality/text_*.py)."""

import pandas as pd
import pytest

from core.common.quality_types import CheckOutcome, Severity
from core.quality.text_consistency import check_inconsistent_text
from core.quality.text_matching import (
    MAX_DISTINCT,
    ComparisonBudget,
    choose_standard,
    has_spacing_problem,
    normalize,
    similar_pairs,
)


def text(*values: object, name: str = "column") -> pd.DataFrame:
    return pd.DataFrame({name: pd.Series(list(values), dtype="str")})


def by_kind(result, kind: str):
    return [finding for finding in result.findings if finding.kind == kind]


# --- Normalization -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("  Credit   Card ", "credit card"),
        ("PAYPAL", "paypal"),
        ("Straße", "strasse"),
        ("tab\there", "tab here"),
        ("Ünïcode Ä", "ünïcode ä"),
    ],
)
def test_normalize_trims_collapses_spaces_and_folds_case(value: str, expected: str) -> None:
    assert normalize(value) == expected


@pytest.mark.parametrize(
    ("value", "problem"),
    [(" x", True), ("x ", True), ("a  b", True), ("a\tb", True), ("a b", False), ("ab", False)],
)
def test_spacing_problems(value: str, problem: bool) -> None:
    assert has_spacing_problem(value) is problem


def test_standard_is_the_most_frequent_spelling() -> None:
    assert choose_standard({"Consumer": 5, "consumer": 2, " Consumer": 1}) == "Consumer"


def test_standard_ties_prefer_clean_spacing_then_alphabetical_order() -> None:
    assert choose_standard({" Books": 3, "BOOKS": 3, "books": 3}) == "BOOKS"
    assert choose_standard({"b": 2, "a": 2}) == "a"


# --- Formatting variants -------------------------------------------------------------


def test_case_and_space_variants_form_one_issue_finding() -> None:
    data = text("Consumer", "Consumer", "Consumer", "consumer", " Consumer", "Corporate")
    result = check_inconsistent_text(data)
    (finding,) = result.findings
    assert finding.kind == "formatting_variants"
    assert finding.severity is Severity.ISSUE
    assert finding.details["standard"] == "Consumer"
    assert finding.row_positions.tolist() == [3, 4]
    assert (result.relevant_units, result.affected_units) == (6, 2)
    assert result.scored


def test_a_value_with_extra_spaces_is_a_finding_without_other_spellings() -> None:
    result = check_inconsistent_text(text("Paris", "Rome  ", "Rome  ", "Oslo"))
    (finding,) = result.findings
    assert finding.kind == "extra_spaces"
    assert finding.row_positions.tolist() == [1, 2]


def test_repeated_internal_spaces_are_variants() -> None:
    result = check_inconsistent_text(text("Credit Card", "Credit Card", "Credit  Card"))
    (finding,) = result.findings
    assert finding.row_positions.tolist() == [2]


def test_a_group_whose_every_spelling_has_spaces_counts_all_cells() -> None:
    result = check_inconsistent_text(text(" Books", " Books", "Books "))
    assert result.affected_units == 3


def test_unicode_case_variants_are_grouped() -> None:
    result = check_inconsistent_text(text("Straße", "Straße", "STRASSE", "Zürich", "zürich"))
    assert sorted(finding.details["standard"] for finding in result.findings) == [
        "Straße",
        "Zürich",
    ]


def test_consistent_text_passes() -> None:
    result = check_inconsistent_text(text("Oslo", "Rome", "Oslo"))
    assert result.outcome is CheckOutcome.PASSED
    assert (result.relevant_units, result.affected_units) == (3, 0)


def test_markers_blank_text_and_missing_cells_are_not_compared() -> None:
    data = text("Oslo", "N/A", "n/a", "  ", None, "oslo")
    result = check_inconsistent_text(data)
    assert result.relevant_units == 2  # "Oslo" and "oslo" only
    (finding,) = result.findings
    assert finding.details["variants"] == (("Oslo", 1), ("oslo", 1))


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ([f"{n:05d}" for n in range(30)], "Likely Identifier"),
        ([str(n) for n in range(30)], "Likely Numeric"),
        ([f"2025-01-{d:02d}" for d in range(1, 29)], "Likely Date"),
        (["1", "2", "3", "x", "y", "z"], "Mixed"),
    ],
)
def test_columns_with_another_type_are_left_to_mixed_types(values, reason: str) -> None:
    result = check_inconsistent_text(text(*values))
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert reason in result.columns_skipped[0].reason


def test_typed_and_empty_columns_are_skipped() -> None:
    data = pd.DataFrame({"n": [1.5, 2.5], "e": [None, None], "t": ["a", "A"]})
    result = check_inconsistent_text(data)
    assert {skip.column for skip in result.columns_skipped} == {"n", "e"}
    assert result.columns_checked == ("t",)


@pytest.mark.parametrize("data", [pd.DataFrame(), pd.DataFrame({"a": []})])
def test_text_check_does_not_apply_to_empty_input(data) -> None:
    assert check_inconsistent_text(data).outcome is CheckOutcome.NOT_APPLICABLE


def test_text_check_never_changes_the_data() -> None:
    data = text(" Consumer", "consumer", "Consumer", "Consumr")
    before = data.copy(deep=True)
    check_inconsistent_text(data)
    pd.testing.assert_frame_equal(data, before)


# --- Fuzzy spelling variants ---------------------------------------------------------


def test_close_misspellings_are_review_findings_that_do_not_affect_the_score() -> None:
    data = text(*(["Electronics"] * 20), "Electronnics", "Clothing")
    result = check_inconsistent_text(data)
    (finding,) = by_kind(result, "possible_spelling_variant")
    assert finding.severity is Severity.REVIEW
    assert (finding.details["variant"], finding.details["standard"]) == (
        "Electronnics",
        "Electronics",
    )
    assert finding.row_positions.tolist() == [20]
    assert result.affected_units == 0  # fuzzy suggestions are not scored


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Store 1", "Store 2"),  # differ only in digits
        ("Warehouse Number 101", "Warehouse Number 102"),  # 0.95 similar, digits only
        ("Austria", "Australia"),  # similar but different places
        ("Smith", "Smyth"),  # below the 0.90 threshold
        ("Mai", "May"),  # too short
    ],
)
def test_legitimately_different_values_are_not_matched(first: str, second: str) -> None:
    result = check_inconsistent_text(text(first, first, second))
    assert by_kind(result, "possible_spelling_variant") == []


def test_variants_already_grouped_by_formatting_are_not_fuzzy_matches() -> None:
    result = check_inconsistent_text(text("Credit Card", "credit card", "CREDIT CARD"))
    assert by_kind(result, "possible_spelling_variant") == []


def test_long_values_are_not_compared() -> None:
    long_a, long_b = "a" * 61 + "x", "a" * 61 + "y"
    assert similar_pairs([long_a, long_b], ComparisonBudget()).pairs == ()


def test_high_cardinality_columns_are_skipped_and_disclosed() -> None:
    values = [f"customer name {chr(65 + i % 26)}{i:04d}x" for i in range(MAX_DISTINCT + 1)]
    result = check_inconsistent_text(text(*values, name="names"))
    assert by_kind(result, "possible_spelling_variant") == []
    assert result.limitations == (
        "names: possible spelling variants not checked. 201 distinct values (fuzzy "
        "matching compares at most 200).",
    )
    assert result.outcome is CheckOutcome.PASSED  # the scored part is complete


def test_the_comparison_limit_is_shared_across_columns() -> None:
    first = [f"alpha value {n:03d}x" for n in range(30)]  # 435 pairs
    data = pd.DataFrame({"a": pd.Series(first, dtype="str"), "b": pd.Series(first, dtype="str")})
    result = check_inconsistent_text(data, fuzzy_comparison_limit=500)
    assert result.limitations == (
        "b: possible spelling variants not checked. The fuzzy comparison limit for this "
        "run was reached.",
    )


def test_comparison_budget_reserves_only_what_fits() -> None:
    budget = ComparisonBudget(10)
    assert budget.take(6)
    assert not budget.take(5)
    assert budget.remaining == 4


def test_fuzzy_results_are_deterministic() -> None:
    values = ["Electronics"] * 5 + ["Electronnics", "Electronic s", "Clothing", "Clothng"]
    first = check_inconsistent_text(text(*values))
    second = check_inconsistent_text(text(*reversed(values)))
    assert [f.key for f in by_kind(first, "possible_spelling_variant")] == [
        f.key for f in by_kind(second, "possible_spelling_variant")
    ]
