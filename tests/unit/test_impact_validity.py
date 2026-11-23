"""Quality impact, Validity: custom rules compared on Original and Cleaned (core and UI)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.impact_checks import compare_rules, rule_check, rule_key
from core.common.data_types import DatasetSource
from core.common.impact_types import RuleCheck, RuleComparability, RuleComparison
from core.common.quality_types import SourceIdentity
from core.common.rule_types import (
    AllowedValuesParams,
    QualityRule,
    RangeParams,
    RequiredParams,
    RuleType,
    UniqueParams,
)
from ui import impact_validity

ORIGINAL = SourceIdentity("d", DatasetSource.ORIGINAL, 1)
CLEANED = SourceIdentity("d", DatasetSource.CLEANED, 3)
DATA = pd.DataFrame(
    {
        "order_id": pd.array(["O1", "O2", "O3", "O1"], dtype="str"),
        "amount": [10.0, np.nan, -5.0, 10.0],
        "city": pd.array(["Paris", None, "rome", "Paris"], dtype="str"),
    }
)


def rule(rule_type: RuleType, column: str, params, rule_id: str = "r1", revision: int = 1):
    return QualityRule(rule_id, revision, rule_type, column, params)


REQUIRED_CITY = rule(RuleType.REQUIRED, "city", RequiredParams())
POSITIVE_AMOUNT = rule(RuleType.RANGE, "amount", RangeParams(minimum=0), "r2")
UNIQUE_ID = rule(RuleType.UNIQUE, "order_id", UniqueParams(), "r3")
KNOWN_CITY = rule(RuleType.ALLOWED_VALUES, "city", AllowedValuesParams(("Paris", "Rome")), "r4")


@pytest.mark.parametrize(
    ("checked_rule", "checked", "failed"),
    [
        (REQUIRED_CITY, 4, 1),  # one missing city
        (POSITIVE_AMOUNT, 3, 1),  # missing values are not checked by a range
        (UNIQUE_ID, 4, 2),  # both rows of the repeated ID
        (KNOWN_CITY, 3, 1),  # "rome" is not an allowed value (case matters)
    ],
)
def test_rule_checks_use_the_quality_rule_engine(checked_rule, checked, failed) -> None:
    check = rule_check(checked_rule, DATA, ORIGINAL)
    assert check == RuleCheck(checked=checked, failed=failed)
    assert check.evaluated


def test_a_rule_that_cannot_be_evaluated_has_a_reason_not_zero() -> None:
    deleted = rule_check(REQUIRED_CITY, DATA.drop(columns=["city"]), CLEANED)
    assert not deleted.evaluated and deleted.not_evaluated == "column not found"
    assert "renamed or removed" in deleted.message
    assert (deleted.checked, deleted.failed) == (0, 0)
    as_text = DATA.assign(amount=pd.array(["ten", None, "x", "y"], dtype="str"))
    incompatible = rule_check(POSITIVE_AMOUNT, as_text, CLEANED)  # the type no longer fits
    assert incompatible.not_evaluated == "incompatible column"
    empty = rule_check(REQUIRED_CITY, DATA.iloc[:0], CLEANED)
    assert empty.not_evaluated == "no values to check"


def test_checks_are_compact_and_never_change_the_data() -> None:
    kept = DATA.copy(deep=True)
    check = rule_check(UNIQUE_ID, DATA, ORIGINAL)
    pd.testing.assert_frame_equal(DATA, kept)
    assert not any(isinstance(value, np.ndarray) for value in vars(check).values())


def comparison(original: RuleCheck, cleaned: RuleCheck, label: str = "R") -> RuleComparison:
    return RuleComparison("r", 1, label, "Required", "c", original, cleaned)


GONE = RuleCheck(not_evaluated="column not found", message='Column "c" was not found.')


def test_only_rules_evaluated_on_both_are_compared() -> None:
    both = comparison(RuleCheck(10, 3), RuleCheck(10, 0))
    assert both.comparability is RuleComparability.BOTH and both.difference == -3
    removed = comparison(RuleCheck(10, 3), GONE)
    assert removed.comparability is RuleComparability.ORIGINAL_ONLY and removed.difference is None
    assert comparison(GONE, RuleCheck(5, 0)).comparability is RuleComparability.CLEANED_ONLY
    assert comparison(GONE, GONE).comparability is RuleComparability.NEITHER
    zero = comparison(RuleCheck(10, 0), RuleCheck(10, 0))
    assert zero.difference == 0  # zero violations: compared, unlike a rule not evaluated


def test_compare_rules_keeps_the_rules_order_and_revision() -> None:
    rules = [REQUIRED_CITY, UNIQUE_ID]
    original = {rule_key(r): rule_check(r, DATA, ORIGINAL) for r in rules}
    cleaned = {rule_key(r): rule_check(r, DATA.drop_duplicates(), CLEANED) for r in rules}
    compared = compare_rules(rules, original, cleaned)
    assert [c.label for c in compared] == ["Required · city", "Unique · order_id"]
    assert [c.difference for c in compared] == [0, -2]
    assert compared[1].rule_type == "Unique" and compared[1].revision == 1


# --- Presentation ----------------------------------------------------------------------


def test_summary_never_adds_violations_across_rules() -> None:
    comparisons = [
        comparison(RuleCheck(10, 3), RuleCheck(10, 1)),
        comparison(RuleCheck(10, 0), RuleCheck(10, 2)),
        comparison(RuleCheck(10, 2), RuleCheck(10, 2)),
        comparison(RuleCheck(10, 3), GONE),
    ]
    assert impact_validity.summary(comparisons) == {
        "Rules compared": 3,
        "Fewer violations": 1,
        "More violations": 1,
        "Not comparable": 1,
    }


def test_the_table_distinguishes_zero_from_not_evaluated() -> None:
    table = impact_validity.validity_table(
        [
            comparison(RuleCheck(120, 0), RuleCheck(118, 0), "Zero"),
            comparison(RuleCheck(120, 4), GONE, "Gone"),
        ]
    )
    zero, gone = table.to_dict("records")
    assert (zero["Original"], zero["Cleaned"], zero["Difference"]) == (
        "0 of 120 failed",
        "0 of 118 failed",
        "0",
    )
    assert zero["Status"] == "Evaluated in both" and zero["Note"] == ""
    assert gone["Cleaned"] == "Not evaluated: column not found" and gone["Difference"] == "–"
    assert gone["Status"] == "Evaluated in Original only"
    assert gone["Note"] == 'Cleaned: Column "c" was not found.'


def test_chart_rules_put_the_most_violations_first() -> None:
    rules = [
        comparison(RuleCheck(10, 1), RuleCheck(10, 0), "a"),
        comparison(RuleCheck(10, 0), RuleCheck(10, 5), "b"),
        comparison(GONE, GONE, "c"),
    ]
    assert [c.label for c in impact_validity.chart_rules(rules)] == ["b", "a", "c"]
