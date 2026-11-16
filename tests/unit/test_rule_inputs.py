"""Reading typed rule settings and column compatibility (core/quality/rule_inputs.py,
core/quality/rule_validation.column_compatibility)."""

import datetime as dt

import pandas as pd
import pytest

from core.common.data_types import ColumnKind
from core.common.rule_types import RuleType
from core.quality.rule_inputs import (
    allowed_values_reading,
    format_allowed_values,
    format_number,
    parse_allowed_values,
    parse_optional_number,
)
from core.quality.rule_validation import column_compatibility


@pytest.mark.parametrize("kind", [ColumnKind.INTEGER, ColumnKind.DECIMAL])
def test_number_columns_read_numbers_and_report_the_rest(kind) -> None:
    values, problems = parse_allowed_values("1\n007\n2.50\n-3e2\n1,000\n€5\n\n1", kind)
    assert values == (1, 7, 2.5, -300.0)
    assert len(problems) == 2
    assert '"1,000" is not a number' in problems[0]
    assert allowed_values_reading(kind) == "numbers"


@pytest.mark.parametrize(
    "kind", [ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER, ColumnKind.EMPTY]
)
def test_other_columns_keep_entries_exactly_as_typed(kind) -> None:
    values, problems = parse_allowed_values("007\n A \n1.0\nTrue\r\n007", kind)
    assert values == ("007", " A ", "1.0", "True")  # codes are never turned into numbers
    assert problems == ()
    assert allowed_values_reading(kind) == "text, exactly as typed"


def test_boolean_and_date_columns() -> None:
    assert parse_allowed_values("TRUE\nfalse\ntrue", ColumnKind.BOOLEAN) == ((True, False), ())
    _, problems = parse_allowed_values("yes", ColumnKind.BOOLEAN)
    assert "not true or false" in problems[0]
    values, problems = parse_allowed_values(
        "2025-01-31\n2025-01-31 14:30\n31/01/2025", ColumnKind.DATETIME
    )
    assert values == (dt.date(2025, 1, 31), dt.datetime(2025, 1, 31, 14, 30))
    assert "YYYY-MM-DD" in problems[0]


def test_booleans_and_numbers_are_kept_apart() -> None:
    values = (True, 1)
    assert parse_allowed_values(format_allowed_values(values), ColumnKind.TEXT)[0] == ("true", "1")


@pytest.mark.parametrize(
    ("values", "kind"),
    [
        ((1, 2.5, -3), ColumnKind.DECIMAL),
        (("007", " a", "x"), ColumnKind.TEXT),
        ((True, False), ColumnKind.BOOLEAN),
        ((dt.date(2025, 1, 1), dt.datetime(2025, 1, 2, 3, 4)), ColumnKind.DATETIME),
    ],
)
def test_formatting_round_trips(values, kind) -> None:
    assert parse_allowed_values(format_allowed_values(values), kind) == (values, ())


def test_optional_numbers() -> None:
    assert parse_optional_number("", "minimum") == (None, None)
    assert parse_optional_number("  12 ", "minimum") == (12, None)
    assert parse_optional_number("0.5", "maximum") == (0.5, None)
    value, problem = parse_optional_number("1,000", "maximum")
    assert value is None and 'maximum "1,000" is not a number' in problem
    assert [format_number(v) for v in (None, 3, 3.0, 2.5)] == ["", "3", "3", "2.5"]


def test_column_compatibility_matches_rule_validity() -> None:
    data = pd.DataFrame(
        {
            "amount": [1.0, 2.0, 3.0, 4.0, 5.0],
            "amount_text": ["1", "2", "3", "4", "5"],
            "name": ["a", "b", "c", "d", "e"],
            "when": pd.to_datetime(["2025-01-01"] * 5),
            "flag": [True, False, True, True, False],
            "blank": [None] * 5,
        }
    )
    compatible = column_compatibility(data)
    everything = ("amount", "amount_text", "name", "when", "flag", "blank")
    assert compatible[RuleType.REQUIRED] == everything
    assert compatible[RuleType.ALLOWED_VALUES] == everything
    assert compatible[RuleType.RANGE] == ("amount", "amount_text", "blank")
    assert compatible[RuleType.DATE] == ("amount_text", "name", "when", "blank")
    assert compatible[RuleType.TEXT] == ("amount_text", "name", "blank")


def test_duplicate_column_names_are_never_offered() -> None:
    data = pd.DataFrame([[1, 2, 3]], columns=["a", "a", "b"])
    assert column_compatibility(data)[RuleType.REQUIRED] == ("b",)
