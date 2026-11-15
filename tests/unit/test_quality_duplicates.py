"""Duplicate Rows check and key duplicates (core/quality/duplicates.py)."""

import numpy as np
import pandas as pd
import pytest

from core.common.exceptions import QualityConfigError
from core.common.quality_types import CheckOutcome, FindingScope, ScoringUnit, Severity
from core.quality.duplicates import check_duplicate_rows, suggest_key_columns


def kinds(result, kind: str):
    return [finding for finding in result.findings if finding.kind == kind]


# --- Exact duplicates ----------------------------------------------------------------


def test_no_duplicates_passes() -> None:
    result = check_duplicate_rows(pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}))
    assert result.outcome is CheckOutcome.PASSED
    assert (result.unit, result.relevant_units, result.affected_units) == (ScoringUnit.ROW, 3, 0)


def test_groups_report_first_occurrence_and_repeats() -> None:
    data = pd.DataFrame(
        {"a": [1, 2, 1, 3, 2, 1], "b": ["x", "y", "x", "z", "y", "x"]}
    )  # group (1,x) three times, group (2,y) twice
    result = check_duplicate_rows(data)
    groups = kinds(result, "duplicate_rows")
    assert [g.row_positions.tolist() for g in groups] == [[0, 2, 5], [1, 4]]
    assert [g.details["repeated_rows"] for g in groups] == [(2, 5), (4,)]
    assert [g.details["first_row"] for g in groups] == [0, 1]
    assert all(g.severity is Severity.ISSUE and g.scope is FindingScope.ROWS for g in groups)
    assert result.affected_units == 3  # repeats only: 2 + 1
    assert result.affected_rows == 5  # rows involved, a different number


def test_missing_values_compare_equal_like_profiling() -> None:
    data = pd.DataFrame({"a": [1.0, None, 1.0, None], "b": [None, "x", None, "x"]})
    result = check_duplicate_rows(data)
    assert result.affected_units == int(data.duplicated(keep="first").sum()) == 2
    assert len(result.findings) == 2


def test_values_of_different_types_are_not_duplicates() -> None:
    data = pd.DataFrame({"a": [1, "1", 1]}, dtype=object)
    result = check_duplicate_rows(data)
    (group,) = result.findings
    assert group.row_positions.tolist() == [0, 2]


def test_rows_must_match_in_every_column() -> None:
    data = pd.DataFrame({"a": [1, 1], "b": ["x", "y"]})
    assert check_duplicate_rows(data).outcome is CheckOutcome.PASSED


def test_grouping_is_exact_not_hash_based() -> None:
    # Many distinct rows plus one duplicate: grouping only considers duplicated rows
    # and compares their values exactly.
    rng = np.random.default_rng(1)
    data = pd.DataFrame({"a": rng.integers(0, 10**9, 5000), "b": rng.random(5000)})
    data = pd.concat([data, data.iloc[[123]]], ignore_index=True)
    result = check_duplicate_rows(data)
    (group,) = result.findings
    assert group.row_positions.tolist() == [123, 5000]


def test_counts_match_profiling_on_a_large_table() -> None:
    rng = np.random.default_rng(7)
    data = pd.DataFrame({"a": rng.integers(0, 30, 100_000), "b": rng.integers(0, 30, 100_000)})
    result = check_duplicate_rows(data)
    assert result.affected_units == int(data.duplicated(keep="first").sum())
    assert result.affected_rows == int(data.duplicated(keep=False).sum())


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (pd.DataFrame(), "no columns"),
        (pd.DataFrame({"a": [1]}), "at least two rows"),
        (pd.DataFrame({"a": []}), "at least two rows"),
    ],
)
def test_duplicates_does_not_apply_to_tiny_tables(data, reason: str) -> None:
    result = check_duplicate_rows(data)
    assert result.outcome is CheckOutcome.NOT_APPLICABLE
    assert reason in result.not_scored_reason


def test_duplicate_check_never_changes_the_data() -> None:
    data = pd.DataFrame({"a": [1, 1, 2], "b": [None, None, "x"]})
    before = data.copy(deep=True)
    check_duplicate_rows(data, key_columns=["a"])
    pd.testing.assert_frame_equal(data, before)


def test_repeated_runs_give_the_same_findings() -> None:
    data = pd.DataFrame({"a": [3, 1, 3, 1, 2]})
    first, second = check_duplicate_rows(data), check_duplicate_rows(data)
    assert [f.row_positions.tolist() for f in first.findings] == [
        f.row_positions.tolist() for f in second.findings
    ]


# --- Key duplicates (optional) -------------------------------------------------------


ORDERS = pd.DataFrame(
    {
        "order_id": ["A1", "A2", "A2", "A3", None, "A4", "A4"],
        "customer": ["c1", "c2", "c9", "c3", "c4", "c5", "c5"],
        "total": [10, 20, 25, 30, 40, 50, 50],
    }
)  # A2 repeats with different rows; A4 repeats as an identical row


def test_key_duplicates_are_off_by_default() -> None:
    result = check_duplicate_rows(ORDERS)
    assert {finding.kind for finding in result.findings} == {"duplicate_rows"}


def test_repeated_keys_are_review_findings_that_do_not_change_the_score() -> None:
    baseline = check_duplicate_rows(ORDERS)
    result = check_duplicate_rows(ORDERS, key_columns=["order_id"])
    (repeated,) = kinds(result, "repeated_key")
    assert repeated.severity is Severity.REVIEW
    assert repeated.row_positions.tolist() == [1, 2]
    assert repeated.details["key_values"] == ("A2",)
    assert repeated.details["distinct_rows"] == 2
    assert (result.relevant_units, result.affected_units) == (
        baseline.relevant_units,
        baseline.affected_units,
    )


def test_keys_explained_by_identical_rows_are_not_reported_twice() -> None:
    result = check_duplicate_rows(ORDERS, key_columns=["order_id"])
    keys = [finding.details["key_values"] for finding in kinds(result, "repeated_key")]
    assert ("A4",) not in keys  # the exact duplicate already reports it
    assert len(kinds(result, "duplicate_rows")) == 1
    assert result.limitations == (
        "1 repeated key is fully explained by identical rows and reported as exact "
        "duplicates only.",
    )


def test_rows_with_a_missing_key_are_reported_separately() -> None:
    result = check_duplicate_rows(ORDERS, key_columns=["order_id"])
    (missing,) = kinds(result, "missing_key")
    assert missing.row_positions.tolist() == [4]
    assert missing.severity is Severity.REVIEW


def test_composite_keys_compare_all_key_columns() -> None:
    data = pd.DataFrame(
        {"store": ["s1", "s1", "s2", "s1"], "day": [1, 2, 1, 1], "sales": [5, 6, 7, 8]}
    )
    result = check_duplicate_rows(data, key_columns=["store", "day"])
    (repeated,) = kinds(result, "repeated_key")
    assert repeated.row_positions.tolist() == [0, 3]
    assert repeated.columns == ("store", "day")
    assert repeated.details["key_values"] == ("s1", 1)


def test_any_column_can_be_a_key_even_if_not_suggested() -> None:
    result = check_duplicate_rows(ORDERS, key_columns=["total"])
    assert [f.details["key_values"] for f in kinds(result, "repeated_key")] == []
    result = check_duplicate_rows(ORDERS, key_columns=["customer"])
    assert [f.details["key_values"] for f in kinds(result, "repeated_key")] == []  # c5 is explained


@pytest.mark.parametrize(
    ("keys", "message"),
    [(["nope"], 'no column named "nope"'), (["order_id", "order_id"], "only once")],
)
def test_invalid_key_columns_are_rejected(keys, message: str) -> None:
    with pytest.raises(QualityConfigError, match=message):
        check_duplicate_rows(ORDERS, key_columns=keys)


# --- Key column suggestions ----------------------------------------------------------


def test_identifier_columns_are_suggested() -> None:
    data = pd.DataFrame(
        {
            "order_id": pd.Series([f"ORD-{n}" for n in range(20)], dtype="str"),
            "customer_id": pd.Series([f"C-{n % 4}" for n in range(20)], dtype="str"),
            "user_code": list(range(100, 120)),
            "city": ["Oslo"] * 20,
            "amount": np.arange(20) * 1.5,
        }
    )
    suggestions = suggest_key_columns(data)
    assert [s.column for s in suggestions] == ["order_id", "customer_id", "user_code"]
    assert suggestions[0].distinct_pct == 100.0
    assert suggestions[1].distinct_pct == 20.0  # identifiers may repeat
    assert "identifier" in suggestions[0].reason


def test_identifier_names_need_distinct_values_to_be_suggested() -> None:
    data = pd.DataFrame({"zip": ["10001", "10001", "10002", "10003", "10004", "x"]})
    assert suggest_key_columns(data) == ()


def test_empty_columns_are_never_suggested() -> None:
    assert suggest_key_columns(pd.DataFrame({"id": [None, None]})) == ()


def test_key_grouping_matches_a_brute_force_reference() -> None:
    rng = np.random.default_rng(11)
    data = pd.DataFrame(
        {
            "key": rng.integers(0, 400, 3000),
            "other": rng.integers(0, 3, 3000),
        }
    )
    result = check_duplicate_rows(data, key_columns=["key"])
    found = {
        f.details["key_values"][0]: f.row_positions.tolist() for f in kinds(result, "repeated_key")
    }
    expected = {}
    for key, rows in data.groupby("key").indices.items():
        if len(rows) > 1 and len(data.iloc[rows].drop_duplicates()) > 1:
            expected[key] = sorted(rows.tolist())
    assert found == expected
