"""Evaluating custom quality rules (core/quality/custom_rules.py)."""

import copy
import dataclasses
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import DatasetSource
from core.common.quality_types import SourceIdentity
from core.common.rule_types import (
    AllowedValuesParams,
    DateParams,
    FailureReason,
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
from core.quality import custom_rules, rule_evaluators
from core.quality.custom_rules import ERROR_MESSAGE, evaluate_rule, evaluate_rules

IDENTITY = SourceIdentity("dataset-1", DatasetSource.CLEANED, 4)


def run(rule_type: RuleType, values, params, *, column: str = "c", **kwargs) -> RuleResult:
    data = values if isinstance(values, pd.DataFrame) else pd.DataFrame({column: values})
    rule = QualityRule("r1", 3, rule_type, column, params, **kwargs)
    return evaluate_rule(rule, data, IDENTITY)


def reasons(result: RuleResult) -> dict[FailureReason, int]:
    return {item.reason: item.count for item in result.failure_counts}


def assert_consistent(result: RuleResult) -> None:
    assert result.checked == result.passed + result.failed
    assert result.checked + result.not_evaluated == result.row_count
    assert len(result.failing_rows) == result.failed


# --- Required ------------------------------------------------------------------------


def test_required_fails_only_missing_values() -> None:
    result = run(RuleType.REQUIRED, ["a", None, "", "N/A", float("nan"), " "], RequiredParams())
    assert result.outcome is RuleOutcome.FAILED
    assert (result.checked, result.passed, result.failed, result.not_evaluated) == (6, 4, 2, 0)
    assert result.failing_rows.tolist() == [1, 4]  # blank text and markers are values
    assert reasons(result) == {FailureReason.MISSING: 2}


def test_required_passes_without_missing_values() -> None:
    result = run(RuleType.REQUIRED, [1, 2, 3], RequiredParams())
    assert result.outcome is RuleOutcome.PASSED
    assert result.failing_rows.tolist() == []


# --- Unique --------------------------------------------------------------------------


def test_unique_fails_every_occurrence_including_the_first() -> None:
    result = run(RuleType.UNIQUE, ["A1", "A2", "A1", None, "A1", "A3", None], UniqueParams())
    assert result.failing_rows.tolist() == [0, 2, 4]
    assert (result.checked, result.passed, result.failed, result.not_evaluated) == (5, 2, 3, 2)
    assert reasons(result) == {FailureReason.DUPLICATE: 3}


def test_unique_missing_values_are_not_duplicates() -> None:
    result = run(RuleType.UNIQUE, ["a", None, None, "b"], UniqueParams())
    assert result.outcome is RuleOutcome.PASSED
    assert result.not_evaluated == 2


def test_unique_is_type_aware_and_exact_for_text() -> None:
    values = pd.Series([1, 1.0, "1", True, "a", "A", "a "], dtype=object)
    result = run(RuleType.UNIQUE, values, UniqueParams())
    assert result.failing_rows.tolist() == [0, 1]  # 1 and 1.0 are the same number


# --- Range ---------------------------------------------------------------------------


def test_range_bounds_are_inclusive() -> None:
    result = run(RuleType.RANGE, [0.0, 1.0, 5.0, 10.0, 10.5, None, -2.0], RangeParams(1, 10))
    assert result.failing_rows.tolist() == [0, 4, 6]
    assert reasons(result) == {FailureReason.BELOW_MINIMUM: 2, FailureReason.ABOVE_MAXIMUM: 1}
    assert result.not_evaluated == 1


@pytest.mark.parametrize(
    ("params", "failing"),
    [(RangeParams(minimum=3), [0, 1]), (RangeParams(maximum=3), [3, 4])],
)
def test_range_with_one_bound(params, failing) -> None:
    assert run(RuleType.RANGE, [1, 2, 3, 4, 5], params).failing_rows.tolist() == failing


def test_range_on_nullable_integers_and_infinity() -> None:
    integers = pd.array([1, None, 50, 3], dtype="Int64")
    assert run(RuleType.RANGE, integers, RangeParams(0, 10)).failing_rows.tolist() == [2]
    decimals = [1.0, float("inf"), float("-inf")]
    assert run(RuleType.RANGE, decimals, RangeParams(0, 10)).failing_rows.tolist() == [1, 2]


def test_range_on_likely_numeric_text_fails_non_numbers() -> None:
    values = ["1", "2", "3", " 4 ", "5", "6", "7", "8", "9", "1,000", None]
    result = run(RuleType.RANGE, values, RangeParams(0, 8))
    assert reasons(result) == {FailureReason.NOT_A_NUMBER: 1, FailureReason.ABOVE_MAXIMUM: 1}
    assert result.failing_rows.tolist() == [8, 9]
    assert result.not_evaluated == 1


def test_range_on_a_mixed_object_column_of_numbers() -> None:
    values = pd.Series([1, 2.5, "3", 4, 5, 6, 7, 8, 9, True], dtype=object)
    result = run(RuleType.RANGE, values, RangeParams(0, 100))
    assert result.failing_rows.tolist() == [9]  # a boolean is not a number
    assert reasons(result) == {FailureReason.NOT_A_NUMBER: 1}


# --- Allowed Values ------------------------------------------------------------------


def test_allowed_values_exact_by_default() -> None:
    values = ["Consumer", "consumer", " Consumer", "Corporate", None]
    result = run(RuleType.ALLOWED_VALUES, values, AllowedValuesParams(("Consumer", "Corporate")))
    assert result.failing_rows.tolist() == [1, 2]
    assert reasons(result) == {FailureReason.NOT_ALLOWED: 2}


def test_allowed_values_ignore_case_and_trim_apply_to_both_sides() -> None:
    values = ["Consumer", "consumer", " CONSUMER ", "Home"]
    params = AllowedValuesParams((" consumer",), ignore_case=True, trim=True)
    assert run(RuleType.ALLOWED_VALUES, values, params).failing_rows.tolist() == [3]
    only_case = AllowedValuesParams(("consumer",), ignore_case=True)
    assert run(RuleType.ALLOWED_VALUES, values, only_case).failing_rows.tolist() == [2, 3]


def test_allowed_values_are_type_aware() -> None:
    numbers = run(RuleType.ALLOWED_VALUES, [1, 2, 3, 2], AllowedValuesParams((1, 2.0)))
    assert numbers.failing_rows.tolist() == [2]
    mixed = pd.Series([1, "1", True, 1.0, False], dtype=object)
    result = run(RuleType.ALLOWED_VALUES, mixed, AllowedValuesParams((1,)))
    assert result.failing_rows.tolist() == [1, 2, 4]  # text "1" and booleans differ
    booleans = run(RuleType.ALLOWED_VALUES, [True, False, True], AllowedValuesParams((True,)))
    assert booleans.failing_rows.tolist() == [1]


def test_allowed_dates_match_date_values() -> None:
    dates = pd.to_datetime(["2025-01-01", "2025-01-02", None])
    result = run(RuleType.ALLOWED_VALUES, dates, AllowedValuesParams((dt.date(2025, 1, 1),)))
    assert result.failing_rows.tolist() == [1]
    assert result.not_evaluated == 1


def test_allowed_values_are_literal_text() -> None:
    values = ["a.*", "abc", "[x]", "x"]
    params = AllowedValuesParams(("a.*", "[x]"))
    assert run(RuleType.ALLOWED_VALUES, values, params).failing_rows.tolist() == [1, 3]


# --- Date ----------------------------------------------------------------------------

ISO = ["2025-01-05", "2025-02-30", "05/01/2025", "soon", None, "2025-03-01", " 2025-04-01 "]


def test_date_uses_the_detected_format_and_names_other_formats() -> None:
    values = [*ISO, *[f"2025-02-{day:02d}" for day in range(1, 29)]]  # over 90% ISO dates
    result = run(RuleType.DATE, values, DateParams())
    assert result.failing_rows.tolist() == [1, 2, 3]
    assert reasons(result) == {
        FailureReason.NOT_A_DATE: 2,  # 2025-02-30 is no calendar date
        FailureReason.OTHER_DATE_FORMAT: 1,
    }
    assert result.not_evaluated == 1


def test_ambiguous_dates_are_never_read_silently() -> None:
    values = ["01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "09/10/2025"]
    auto = run(RuleType.DATE, values, DateParams())
    assert auto.outcome is RuleOutcome.NOT_EVALUATED
    assert auto.validity.reason is InvalidReason.AMBIGUOUS_DATE_FORMAT
    assert auto.checked == 0
    april = dt.date(2025, 4, 3)
    day_first = run(RuleType.DATE, values, DateParams("%d/%m/%Y", earliest=april))
    month_first = run(RuleType.DATE, values, DateParams("%m/%d/%Y", earliest=april))
    assert day_first.failing_rows.tolist() == [0]  # 03/04/2025 is 3 April
    assert month_first.failing_rows.tolist() == [0, 1]  # 03/04/2025 is 4 March


def test_explicit_format_rejects_values_in_other_formats() -> None:
    values = ["31/12/2025", "12/31/2025", "2025-12-31", "nonsense"]
    result = run(RuleType.DATE, values, DateParams("%d/%m/%Y"))
    assert result.failing_rows.tolist() == [1, 2, 3]
    assert reasons(result) == {
        FailureReason.OTHER_DATE_FORMAT: 2,
        FailureReason.NOT_A_DATE: 1,
    }


def test_date_bounds_are_inclusive_by_calendar_day() -> None:
    dates = pd.to_datetime(
        ["2024-12-31 23:59", "2025-01-01", "2025-06-30 18:00", "2025-07-01"], format="ISO8601"
    )
    params = DateParams(earliest=dt.date(2025, 1, 1), latest=dt.date(2025, 6, 30))
    result = run(RuleType.DATE, dates, params)
    assert result.failing_rows.tolist() == [0, 3]
    assert reasons(result) == {
        FailureReason.BEFORE_EARLIEST: 1,
        FailureReason.AFTER_LATEST: 1,
    }


def test_time_zone_aware_dates_compare_by_local_day() -> None:
    dates = pd.to_datetime(["2025-01-01 00:30", "2024-12-31 23:00"]).tz_localize("Europe/Oslo")
    result = run(RuleType.DATE, dates, DateParams(earliest=dt.date(2025, 1, 1)))
    assert result.failing_rows.tolist() == [1]


def test_mixed_column_native_dates_count_and_times_do_not() -> None:
    values = pd.Series(
        [dt.date(2025, 1, 1), dt.datetime(2025, 1, 2, 10), "2025-01-03", dt.time(9), 5],
        dtype=object,
    )
    result = run(RuleType.DATE, values, DateParams("%Y-%m-%d"))
    assert result.failing_rows.tolist() == [3, 4]
    assert reasons(result) == {FailureReason.NOT_A_DATE: 2}


def test_dates_far_outside_the_nanosecond_range_are_still_dates() -> None:
    values = ["0005-01-01", "9999-12-31", "2025-01-01"]
    result = run(RuleType.DATE, values, DateParams("%Y-%m-%d", latest=dt.date(3000, 1, 1)))
    assert result.failing_rows.tolist() == [1]
    assert reasons(result) == {FailureReason.AFTER_LATEST: 1}


# --- Text ----------------------------------------------------------------------------


def test_text_length_counts_characters_as_stored() -> None:
    values = ["ab", "abcd", " abc", "abcdef", None, ""]
    result = run(RuleType.TEXT, values, TextParams(min_length=3, max_length=4))
    assert result.failing_rows.tolist() == [0, 3, 5]
    assert reasons(result) == {FailureReason.TOO_SHORT: 2, FailureReason.TOO_LONG: 1}


def test_text_conditions_are_literal() -> None:
    values = ["a.c", "abc", "x[1]", "(x)", "a+b"]
    contains = run(RuleType.TEXT, values, TextParams(contains="."))
    assert contains.failing_rows.tolist() == [1, 2, 3, 4]
    brackets = run(RuleType.TEXT, values, TextParams(contains="[1]"))
    assert brackets.failing_rows.tolist() == [0, 1, 3, 4]
    starts = run(RuleType.TEXT, values, TextParams(starts_with="("))
    assert starts.failing_rows.tolist() == [0, 1, 2, 4]
    ends = run(RuleType.TEXT, values, TextParams(ends_with="+b"))
    assert ends.failing_rows.tolist() == [0, 1, 2, 3]


def test_text_case_sensitivity() -> None:
    values = ["ORD-1", "ord-2", "Ord-3", "INV-4"]
    sensitive = run(RuleType.TEXT, values, TextParams(starts_with="ORD-"))
    assert sensitive.failing_rows.tolist() == [1, 2, 3]
    insensitive = run(RuleType.TEXT, values, TextParams(starts_with="ord-", ignore_case=True))
    assert insensitive.failing_rows.tolist() == [3]


def test_text_value_failing_several_conditions_counts_once() -> None:
    result = run(RuleType.TEXT, ["x", "ORD-12345"], TextParams(min_length=3, starts_with="ORD"))
    assert result.failed == 1
    assert reasons(result) == {FailureReason.TOO_SHORT: 1, FailureReason.MISSING_PREFIX: 1}


def test_text_in_a_mixed_column_fails_non_text_values() -> None:
    values = pd.Series(["abc", 123, dt.date(2025, 1, 1), "de", None], dtype=object)
    result = run(RuleType.TEXT, values, TextParams(max_length=3))
    assert result.failing_rows.tolist() == [1, 2]
    assert reasons(result) == {FailureReason.NOT_TEXT: 2}


# --- Not Evaluated, Invalid, and errors ----------------------------------------------


@pytest.mark.parametrize(
    ("rule_type", "params"),
    [
        (RuleType.UNIQUE, UniqueParams()),
        (RuleType.RANGE, RangeParams(0)),
        (RuleType.ALLOWED_VALUES, AllowedValuesParams(("a",))),
        (RuleType.DATE, DateParams()),
        (RuleType.TEXT, TextParams(max_length=1)),
    ],
)
def test_a_column_without_values_is_not_evaluated_not_passed(rule_type, params) -> None:
    result = run(rule_type, [None, None, None], params)
    assert result.outcome is RuleOutcome.NOT_EVALUATED
    assert result.not_evaluated_reason is NotEvaluatedReason.NO_CHECKED_VALUES
    assert (result.checked, result.not_evaluated) == (0, 3)
    assert "every value is missing" in result.message


def test_required_on_a_column_without_values_fails_every_row() -> None:
    result = run(RuleType.REQUIRED, [None, None], RequiredParams())
    assert result.outcome is RuleOutcome.FAILED
    assert result.failing_rows.tolist() == [0, 1]


def test_an_empty_dataset_is_not_evaluated() -> None:
    data = pd.DataFrame({"c": pd.Series([], dtype=object)})
    for rule_type, params in (
        (RuleType.REQUIRED, RequiredParams()),
        (RuleType.UNIQUE, UniqueParams()),
    ):
        result = run(rule_type, data, params)
        assert result.not_evaluated_reason is NotEvaluatedReason.NO_CHECKED_VALUES
        assert result.row_count == 0
        assert "no rows" in result.message
    no_columns = run(RuleType.REQUIRED, pd.DataFrame(), RequiredParams())
    assert no_columns.validity.reason is InvalidReason.MISSING_COLUMN


def test_invalid_rules_are_not_evaluated() -> None:
    data = pd.DataFrame({"c": ["a", "b", None]})
    missing = run(RuleType.REQUIRED, data, RequiredParams(), column="gone")
    incompatible = run(RuleType.RANGE, data, RangeParams(0))
    bad_settings = run(RuleType.RANGE, pd.DataFrame({"c": [1, 2, 3]}), RangeParams(5, 1))
    for result in (missing, incompatible, bad_settings):
        assert result.outcome is RuleOutcome.NOT_EVALUATED
        assert result.not_evaluated_reason is NotEvaluatedReason.INVALID
        assert (result.checked, result.failed, result.not_evaluated) == (0, 0, 3)
        assert result.failing_rows.tolist() == []
        assert result.message == result.validity.message
    assert missing.validity.reason is InvalidReason.MISSING_COLUMN
    assert incompatible.validity.reason is InvalidReason.INCOMPATIBLE_COLUMN
    assert bad_settings.validity.reason is InvalidReason.INVALID_PARAMETERS


def test_an_evaluation_error_is_isolated_and_distinct(monkeypatch, caplog) -> None:
    def broken(params, context):
        raise ValueError("secret cell value 4711")

    monkeypatch.setitem(rule_evaluators.EVALUATORS, RuleType.UNIQUE, broken)
    data = pd.DataFrame({"c": ["a", None, "a"]})
    rules = [
        QualityRule("r1", 1, RuleType.REQUIRED, "c", RequiredParams()),
        QualityRule("r2", 1, RuleType.UNIQUE, "c", UniqueParams()),
        QualityRule("r3", 1, RuleType.ALLOWED_VALUES, "c", AllowedValuesParams(("a",))),
    ]
    required, unique, allowed = evaluate_rules(rules, data, IDENTITY)
    assert unique.outcome is RuleOutcome.NOT_EVALUATED
    assert unique.not_evaluated_reason is NotEvaluatedReason.ERROR
    assert unique.message == ERROR_MESSAGE
    assert unique.validity.is_valid  # an error is not an Invalid rule
    assert (unique.checked, unique.not_evaluated) == (0, 3)
    assert required.failing_rows.tolist() == [1]
    assert allowed.outcome is RuleOutcome.PASSED
    assert "r2" in caplog.text and "ValueError" in caplog.text
    assert "4711" not in caplog.text


# --- Many rules, safety, and metadata ------------------------------------------------

SAMPLE = pd.DataFrame(
    {
        "id": ["A1", "A2", "A2", None, "A4", "A5", "A6", "A7", "A8", "A9"],
        "qty": [1, 5, 200, 3, None, 7, 8, 9, 10, 11],
        "when": [f"2025-01-{day:02d}" for day in range(1, 10)] + ["31/01/2025"],
        "segment": ["Consumer", "consumer ", "Home", None, "Corporate"] * 2,
    },
    index=[10, 3, 7, 1, 99, 5, 6, 2, 8, 0],  # labels deliberately not positions
)
RULES = [
    QualityRule("required", 1, RuleType.REQUIRED, "id", RequiredParams()),
    QualityRule("unique", 2, RuleType.UNIQUE, "id", UniqueParams()),
    QualityRule("range", 1, RuleType.RANGE, "qty", RangeParams(0, 100)),
    QualityRule(
        "allowed",
        5,
        RuleType.ALLOWED_VALUES,
        "segment",
        AllowedValuesParams(("Consumer", "Corporate", "Home")),
    ),
    QualityRule("date", 1, RuleType.DATE, "when", DateParams(latest=dt.date(2025, 1, 31))),
    QualityRule("text", 1, RuleType.TEXT, "segment", TextParams(max_length=8)),
    QualityRule("gone", 1, RuleType.REQUIRED, "deleted_column", RequiredParams()),
    QualityRule("off", 1, RuleType.REQUIRED, "qty", RequiredParams(), enabled=False),
]


def test_failing_rows_are_positions_not_index_labels() -> None:
    results = {result.rule_id: result for result in evaluate_rules(RULES, SAMPLE, IDENTITY)}
    assert results["required"].failing_rows.tolist() == [3]
    assert results["unique"].failing_rows.tolist() == [1, 2]
    assert results["range"].failing_rows.tolist() == [2]
    assert results["allowed"].failing_rows.tolist() == [1, 6]
    assert results["date"].failing_rows.tolist() == [9]
    assert results["text"].failing_rows.tolist() == [1, 4, 6, 9]
    for result in results.values():
        assert_consistent(result)


def test_disabled_rules_are_skipped_unless_requested() -> None:
    enabled = evaluate_rules(RULES, SAMPLE, IDENTITY)
    assert [result.rule_id for result in enabled] == [rule.rule_id for rule in RULES[:-1]]
    everything = evaluate_rules(RULES, SAMPLE, IDENTITY, enabled_only=False)
    assert everything[-1].rule_id == "off"
    assert everything[-1].outcome is RuleOutcome.FAILED  # disabled is not invalid
    single = evaluate_rule(RULES[-1], SAMPLE, IDENTITY)
    assert single.failing_rows.tolist() == [4]


def test_results_record_identity_and_revision() -> None:
    for rule, result in zip(RULES, evaluate_rules(RULES, SAMPLE, IDENTITY), strict=False):
        assert (result.rule_id, result.revision) == (rule.rule_id, rule.revision)
        assert (result.rule_type, result.column) == (rule.rule_type, rule.column)
        assert result.identity == IDENTITY
        assert result.row_count == len(SAMPLE)


def test_evaluation_never_changes_the_data() -> None:
    before = copy.deepcopy(SAMPLE)
    evaluate_rules(RULES, SAMPLE, IDENTITY, enabled_only=False)
    pd.testing.assert_frame_equal(SAMPLE, before)
    assert SAMPLE.index.tolist() == before.index.tolist()
    assert list(SAMPLE.dtypes) == list(before.dtypes)


def test_evaluation_is_deterministic_and_rules_are_independent() -> None:
    first = evaluate_rules(RULES, SAMPLE, IDENTITY)
    second = evaluate_rules(list(reversed(RULES)), SAMPLE, IDENTITY)
    alone = {rule.rule_id: evaluate_rule(rule, SAMPLE, IDENTITY) for rule in RULES[:-1]}
    for result in first:
        for other in (
            next(r for r in second if r.rule_id == result.rule_id),
            alone[result.rule_id],
        ):
            assert _fields(other) == _fields(result)


def _fields(result: RuleResult) -> dict:
    values = dataclasses.asdict(result)
    values["failing_rows"] = result.failing_rows.tolist()
    return values


def test_public_interface() -> None:
    assert set(custom_rules.__all__) >= {"evaluate_rule", "evaluate_rules", "rule_validity"}
    assert np.int64 == evaluate_rule(RULES[0], SAMPLE, IDENTITY).failing_rows.dtype
