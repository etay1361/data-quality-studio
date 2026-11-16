"""Custom rule contracts, settings, and validity (core/common/rule_types.py,
core/quality/rule_validation.py)."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import DatasetSource
from core.common.exceptions import RuleDefinitionError
from core.common.quality_types import SourceIdentity
from core.common.rule_types import (
    AllowedValuesParams,
    DateParams,
    InvalidReason,
    NotEvaluatedReason,
    QualityRule,
    RangeParams,
    RequiredParams,
    RuleOutcome,
    RuleResult,
    RuleType,
    TextParams,
    UniqueParams,
)
from core.quality.custom_rules import parameter_problems, rule_validity, validate_rule

IDENTITY = SourceIdentity("d", DatasetSource.CLEANED, 1)


def rule(rule_type: RuleType, column: str, params, **kwargs) -> QualityRule:
    return QualityRule("r1", 1, rule_type, column, params, **kwargs)


# --- Contracts -----------------------------------------------------------------------


def test_rules_need_an_id_a_positive_revision_and_matching_params() -> None:
    with pytest.raises(ValueError, match="rule_id"):
        QualityRule("", 1, RuleType.REQUIRED, "a", RequiredParams())
    with pytest.raises(ValueError, match="revision"):
        QualityRule("r", 0, RuleType.REQUIRED, "a", RequiredParams())
    with pytest.raises(ValueError, match="revision"):
        QualityRule("r", True, RuleType.REQUIRED, "a", RequiredParams())
    with pytest.raises(ValueError, match="RangeParams"):
        QualityRule("r", 1, RuleType.RANGE, "a", RequiredParams())
    built = QualityRule("r", 2, "unique", "a", UniqueParams(), enabled=False)
    assert built.rule_type is RuleType.UNIQUE and not built.enabled
    assert built.label == "Unique · a"
    assert QualityRule("r", 1, RuleType.UNIQUE, "a", UniqueParams(), name="IDs").label == "IDs"


def test_result_counts_must_be_consistent() -> None:
    common = dict(rule_id="r", revision=1, rule_type=RuleType.REQUIRED, column="a")
    with pytest.raises(ValueError, match="passed \\+ failed"):
        RuleResult(
            **common,
            identity=IDENTITY,
            outcome=RuleOutcome.PASSED,
            row_count=2,
            checked=2,
            passed=1,
            failed=0,
        )
    with pytest.raises(ValueError, match="row_count"):
        RuleResult(
            **common,
            identity=IDENTITY,
            outcome=RuleOutcome.PASSED,
            row_count=3,
            checked=2,
            passed=2,
        )
    with pytest.raises(ValueError, match="failing_rows"):
        RuleResult(
            **common,
            identity=IDENTITY,
            outcome=RuleOutcome.FAILED,
            row_count=2,
            checked=2,
            passed=1,
            failed=1,
        )
    with pytest.raises(ValueError, match="outcome must be Not Evaluated"):
        RuleResult(
            **common, identity=IDENTITY, outcome=RuleOutcome.PASSED, row_count=2, not_evaluated=2
        )  # nothing checked is never Passed
    with pytest.raises(ValueError, match="reason"):
        RuleResult(
            **common,
            identity=IDENTITY,
            outcome=RuleOutcome.NOT_EVALUATED,
            row_count=2,
            not_evaluated=2,
        )
    result = RuleResult(
        **common,
        identity=IDENTITY,
        outcome=RuleOutcome.FAILED,
        row_count=3,
        checked=3,
        passed=1,
        failed=2,
        failing_rows=[2, 0],
    )
    assert result.failing_rows.tolist() == [0, 2]
    assert not result.failing_rows.flags.writeable
    empty = RuleResult(
        **common,
        identity=IDENTITY,
        outcome=RuleOutcome.NOT_EVALUATED,
        row_count=0,
        not_evaluated_reason=NotEvaluatedReason.NO_CHECKED_VALUES,
    )
    assert empty.failing_rows.dtype == np.int64


# --- Parameters ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (RangeParams(), "minimum, a maximum, or both"),
        (RangeParams(5, 1), "must not be greater"),
        (RangeParams(float("nan")), "finite number"),
        (RangeParams(maximum=float("inf")), "finite number"),
        (RangeParams(True), "finite number"),
        (RangeParams("3"), "finite number"),
    ],
)
def test_invalid_range_settings(params, message) -> None:
    assert any(
        message in problem for problem in parameter_problems(rule(RuleType.RANGE, "a", params))
    )


def test_valid_range_settings() -> None:
    for params in (
        RangeParams(0),
        RangeParams(maximum=10),
        RangeParams(1, 1),
        RangeParams(np.int64(1), 2.5),
    ):
        assert parameter_problems(rule(RuleType.RANGE, "a", params)) == ()


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (AllowedValuesParams(()), "at least one"),
        (AllowedValuesParams(("a", None)), "missing value"),
        (AllowedValuesParams(("a", float("nan"))), "missing value"),
        (AllowedValuesParams(("a",), ignore_case="yes"), "on or off"),
    ],
)
def test_invalid_allowed_values(params, message) -> None:
    problems = parameter_problems(rule(RuleType.ALLOWED_VALUES, "a", params))
    assert any(message in problem for problem in problems)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (DateParams(date_format="%Y%m%d"), "supported date formats"),
        (DateParams(earliest="2025-01-01"), "must be a date"),
        (DateParams(earliest=dt.date(2025, 2, 1), latest=dt.date(2025, 1, 1)), "not be after"),
    ],
)
def test_invalid_date_settings(params, message) -> None:
    problems = parameter_problems(rule(RuleType.DATE, "a", params))
    assert any(message in problem for problem in problems)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (TextParams(), "at least one condition"),
        (TextParams(ignore_case=True), "at least one condition"),
        (TextParams(min_length=-1), "0 or more"),
        (TextParams(max_length=2.5), "0 or more"),
        (TextParams(min_length=True), "0 or more"),
        (TextParams(min_length=5, max_length=2), "not be greater"),
        (TextParams(contains=""), "needs some text"),
        (TextParams(starts_with=3), "needs some text"),
    ],
)
def test_invalid_text_settings(params, message) -> None:
    problems = parameter_problems(rule(RuleType.TEXT, "a", params))
    assert any(message in problem for problem in problems)


def test_validate_rule_lists_every_problem() -> None:
    bad = rule(RuleType.TEXT, " ", TextParams(min_length=-1, contains=""))
    with pytest.raises(RuleDefinitionError) as error:
        validate_rule(bad)
    assert len(error.value.problems) == 3
    good = rule(RuleType.TEXT, "a", TextParams(max_length=0))
    assert validate_rule(good) is good


# --- Validity against data -----------------------------------------------------------


DATA = pd.DataFrame(
    {
        "amount": [1.5, 2.0, None, 4.0, 5.0, 6.0],
        "count": pd.array([1, 2, None, 4, 5, 6], dtype="Int64"),
        "amount_text": ["1", "2", "3", "4.5", "5", "6"],
        "segment": ["A", "B", "C", "A", "B", "C"],
        "when": pd.to_datetime(["2025-01-01"] * 6),
        "iso": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05", "2025-01-06"],
        "slash": [
            "01/02/2025",
            "03/04/2025",
            "05/06/2025",
            "07/08/2025",
            "09/10/2025",
            "11/12/2025",
        ],
        "flag": [True, False, True, True, False, True],
        "blank": [None] * 6,
    }
)


@pytest.mark.parametrize(
    ("rule_type", "params", "column", "reason"),
    [
        (RuleType.RANGE, RangeParams(0), "amount", None),
        (RuleType.RANGE, RangeParams(0), "count", None),
        (RuleType.RANGE, RangeParams(0), "amount_text", None),  # Likely Numeric text
        (RuleType.RANGE, RangeParams(0), "segment", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.RANGE, RangeParams(0), "flag", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.RANGE, RangeParams(0), "when", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.DATE, DateParams(), "when", None),
        (RuleType.DATE, DateParams(), "iso", None),
        (RuleType.DATE, DateParams(), "slash", InvalidReason.AMBIGUOUS_DATE_FORMAT),
        (RuleType.DATE, DateParams("%d/%m/%Y"), "slash", None),
        (RuleType.DATE, DateParams(), "segment", InvalidReason.NO_DATE_FORMAT),
        (RuleType.DATE, DateParams("%Y-%m-%d"), "segment", None),  # explicit: values fail
        (RuleType.DATE, DateParams(), "amount", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.TEXT, TextParams(max_length=3), "segment", None),
        (RuleType.TEXT, TextParams(max_length=3), "amount_text", None),
        (RuleType.TEXT, TextParams(max_length=3), "amount", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.TEXT, TextParams(max_length=3), "when", InvalidReason.INCOMPATIBLE_COLUMN),
        (RuleType.REQUIRED, RequiredParams(), "flag", None),
        (RuleType.UNIQUE, UniqueParams(), "when", None),
        (RuleType.ALLOWED_VALUES, AllowedValuesParams((1.5,)), "amount", None),
        (RuleType.RANGE, RangeParams(0), "blank", None),  # nothing to check, not Invalid
        (RuleType.TEXT, TextParams(max_length=1), "blank", None),
        (RuleType.REQUIRED, RequiredParams(), "missing", InvalidReason.MISSING_COLUMN),
        (RuleType.RANGE, RangeParams(9, 1), "amount", InvalidReason.INVALID_PARAMETERS),
    ],
)
def test_validity_follows_semantic_compatibility(rule_type, params, column, reason) -> None:
    validity = rule_validity(rule(rule_type, column, params), DATA)
    assert validity.reason is reason
    assert validity.is_valid is (reason is None)
    assert (validity.message is None) is (reason is None)


def test_a_rule_is_never_redirected_to_a_similar_column() -> None:
    data = pd.DataFrame({"Order_ID": ["a", None], "order_id ": ["b", "c"], "orderid": ["d", "e"]})
    validity = rule_validity(rule(RuleType.REQUIRED, "order_id", RequiredParams()), data)
    assert validity.reason is InvalidReason.MISSING_COLUMN
    assert '"order_id"' in validity.message


def test_duplicate_column_names_make_the_rule_invalid() -> None:
    data = pd.DataFrame([[1, 2]], columns=["a", "a"])
    validity = rule_validity(rule(RuleType.REQUIRED, "a", RequiredParams()), data)
    assert validity.reason is InvalidReason.INCOMPATIBLE_COLUMN
    assert "Several columns" in validity.message


def test_non_text_column_names_are_matched_by_their_text() -> None:
    data = pd.DataFrame({2024: [1, None]})
    assert rule_validity(rule(RuleType.REQUIRED, "2024", RequiredParams()), data).is_valid


@pytest.mark.parametrize(
    ("values", "explanation"),
    [
        (["1", "2", "3", "4", "5", "6", "7", "8", "n/a", "x"], "Only 8 of its 10"),
        (["1", "2", "3", "4", "5", "6", "7", "8", "n/a", "x"], "(80%) are numbers; at least 90%"),
        (["1", "2", "3"], "only 3 non-missing values; at least 5"),
        (["007", "008", "009", "010", "011"], "look like codes (identifiers)"),
    ],
)
def test_range_invalid_reasons_explain_why_a_column_is_not_numeric(values, explanation) -> None:
    validity = rule_validity(rule(RuleType.RANGE, "c", RangeParams(0)), pd.DataFrame({"c": values}))
    assert validity.reason is InvalidReason.INCOMPATIBLE_COLUMN  # compatibility unchanged
    assert 'Range rules need numbers, but "c" is' in validity.message
    assert explanation in validity.message


def test_plain_text_range_reason_has_no_misleading_detail() -> None:
    data = pd.DataFrame({"c": ["a", "b", "c", "d", "e"]})
    validity = rule_validity(rule(RuleType.RANGE, "c", RangeParams(0)), data)
    assert validity.message == 'Range rules need numbers, but "c" is Text.'
