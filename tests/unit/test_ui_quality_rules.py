"""Custom Rules presentation helpers (ui/quality_rules.py)."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import DatasetSource
from core.common.quality_types import Freshness, SourceIdentity
from core.common.rule_types import (
    VALID,
    AllowedValuesParams,
    DateParams,
    InvalidReason,
    QualityRule,
    RangeParams,
    RequiredParams,
    RuleType,
    RuleValidity,
    TextParams,
)
from core.quality.custom_rules import evaluate_rule
from ui import quality_rules as rules_ui
from ui.styles import HIGHLIGHT_BACKGROUNDS, SEMANTIC_COLORS

IDENTITY = SourceIdentity("d", DatasetSource.CLEANED, 2)


def rule(rule_type: RuleType, params, column: str = "c", **kwargs) -> QualityRule:
    return QualityRule("r", 1, rule_type, column, params, **kwargs)


def test_rule_summaries_are_plain_and_complete() -> None:
    assert (
        rules_ui.rule_summary(rule(RuleType.RANGE, RangeParams(1, 2.5)))
        == "at least 1 and at most 2.5"
    )
    assert rules_ui.rule_summary(rule(RuleType.RANGE, RangeParams(maximum=10))) == "at most 10"
    many = AllowedValuesParams(tuple(f"v{n}" for n in range(8)), ignore_case=True, trim=True)
    assert rules_ui.rule_summary(rule(RuleType.ALLOWED_VALUES, many)) == (
        'one of "v0", "v1", "v2", "v3", "v4" and 3 more (ignore case, trim spaces)'
    )
    mixed = AllowedValuesParams((True, 2.0, dt.date(2025, 1, 2)))
    assert (
        rules_ui.rule_summary(rule(RuleType.ALLOWED_VALUES, mixed)) == "one of true, 2, 2025-01-02"
    )
    dates = DateParams("%d/%m/%Y", dt.date(2025, 1, 1), dt.date(2025, 12, 31))
    assert rules_ui.rule_summary(rule(RuleType.DATE, dates)) == (
        "format DD/MM/YYYY, from 2025-01-01, until 2025-12-31"
    )
    assert rules_ui.rule_summary(rule(RuleType.DATE, DateParams())) == (
        "format detected from the column"
    )
    text = TextParams(min_length=2, contains="-", ends_with="X", ignore_case=True)
    assert rules_ui.rule_summary(rule(RuleType.TEXT, text)) == (
        'at least 2 characters, contains "-", ends with "X" (ignore case)'
    )
    assert rules_ui.rule_summary(rule(RuleType.REQUIRED, RequiredParams())) == "no settings"


def test_date_format_labels() -> None:
    assert rules_ui.date_format_label("%Y-%m-%d %H:%M:%S") == "YYYY-MM-DD HH:MM:SS"
    assert rules_ui.date_format_label("%d.%m.%Y") == "DD.MM.YYYY"


def test_rules_frame_shows_definition_validity_and_latest_result() -> None:
    required = rule(RuleType.REQUIRED, RequiredParams(), name="Has c")
    other = QualityRule("s", 3, RuleType.RANGE, "gone", RangeParams(0), enabled=False)
    data = pd.DataFrame({"c": ["a", None, "b"]})
    result = evaluate_rule(required, data, IDENTITY)
    when = dt.datetime(2026, 11, 15, 9, 30, 5, tzinfo=dt.UTC)
    frame = rules_ui.rules_frame(
        [required, other],
        {"r": VALID, "s": RuleValidity(InvalidReason.MISSING_COLUMN, "gone")},
        {"r": (result, when, Freshness.OUTDATED)},
    ).set_index("Rule")
    assert list(frame.reset_index().columns) == list(rules_ui.TABLE_COLUMNS)
    assert frame.loc["Has c"].to_dict() == {
        "Type": "Required",
        "Column": "c",
        "Enabled": "Yes",
        "Validity": "Valid",
        "Result": "Failed · Outdated",
        "Failed": 1,
    }
    unrun = frame.loc["Range · gone"]
    assert (unrun["Enabled"], unrun["Validity"], unrun["Result"]) == (
        "No",
        "Invalid: column not found",
        "Not run",
    )
    assert pd.isna(unrun["Failed"])
    current = rules_ui.rules_frame(
        [required], {"r": VALID}, {"r": (result, when, Freshness.CURRENT)}
    )
    assert current.loc[0, "Result"] == "Failed"


def test_result_text_marks_only_outdated_results() -> None:
    assert rules_ui.result_text(None, None) == "Not run"
    data = pd.DataFrame({"c": [None, None]})
    nothing = evaluate_rule(rule(RuleType.TEXT, TextParams(max_length=1)), data, IDENTITY)
    assert rules_ui.result_text(nothing, Freshness.OUTDATED) == (
        "Not Evaluated (no values to check) · Outdated"
    )
    assert rules_ui.result_text(nothing, Freshness.CURRENT) == "Not Evaluated (no values to check)"


def test_an_empty_rule_list_still_has_the_table_columns() -> None:
    assert list(rules_ui.rules_frame([], {}, {}).columns) == list(rules_ui.TABLE_COLUMNS)


def test_outcome_text_names_the_not_evaluated_reason() -> None:
    result = evaluate_rule(
        rule(RuleType.REQUIRED, RequiredParams(), "missing"), pd.DataFrame({"c": [1]}), IDENTITY
    )
    assert rules_ui.outcome_text(result) == "Not Evaluated (invalid rule)"
    assert rules_ui.outcome_text(None) == "Not run"


def test_failure_counts_frame() -> None:
    result = evaluate_rule(
        rule(RuleType.TEXT, TextParams(min_length=3, starts_with="A")),
        pd.DataFrame({"c": ["Abc", "x", "Bcd"]}),
        IDENTITY,
    )
    assert rules_ui.failure_counts_frame(result).to_dict("list") == {
        "Reason": ["shorter than minimum length", "does not start with the text"],
        "Values": [1, 2],
    }


# --- Failing rows: the rule's column is highlighted (presentation only) --------------


def test_only_the_rule_column_is_tinted() -> None:
    frame = pd.DataFrame({"Row": [1, 2], "city": [None, "x"], "amount": [1.5, 2.0]})
    styles = rules_ui.rule_column_styles(frame, "city")
    tint = f"background-color: {HIGHLIGHT_BACKGROUNDS['warning']}"
    assert styles["city"].tolist() == [tint, tint]
    assert (styles[["Row", "amount"]] == "").all().all()
    assert (rules_ui.rule_column_styles(frame, "missing") == "").all().all()


def test_the_failing_rows_table_changes_presentation_only() -> None:
    frame = pd.DataFrame({"Row": [3, 9], "city": [None, None], "amount": [1.5, 2.0]})
    before = frame.copy()
    styled, config = rules_ui.failing_rows_table(frame, "city")
    pd.testing.assert_frame_equal(styled.data, before)  # same columns, order, values, rows
    pd.testing.assert_frame_equal(frame, before)
    assert set(config) == {"city"}
    assert config["city"]["label"] == f"{rules_ui.RULE_COLUMN_MARK} city"
    assert "city" in config["city"]["help"]
    html = styled.to_html()
    assert HIGHLIGHT_BACKGROUNDS["warning"] in html
    styled, config = rules_ui.failing_rows_table(frame, "gone")
    assert config == {} and HIGHLIGHT_BACKGROUNDS["warning"] not in styled.to_html()


def test_highlight_tints_are_derived_from_the_semantic_colours() -> None:
    assert HIGHLIGHT_BACKGROUNDS["warning"] == "rgba(250, 178, 25, 0.16)"  # #FAB219
    assert set(HIGHLIGHT_BACKGROUNDS) == set(SEMANTIC_COLORS)


# --- Failing rows: numbers are displayed naturally (presentation only) ------------------


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (100.04, "100.04"),
        (0.0, "0"),
        (5.0, "5"),
        (38.65, "38.65"),
        (0.125, "0.125"),
        (0.123456789, "0.123456789"),
        (1 / 3, "0.3333333333333333"),
        (1e-12, "0.000000000001"),
        (-2.5, "-2.5"),
        (12345678901.25, "12345678901.25"),
        (np.float64(7.10), "7.1"),
        (np.float32(0.5), "0.5"),
        (42, "42"),
        (np.int64(-3), "-3"),
        (True, "True"),
        ("007", "007"),
        ("1.500000", "1.500000"),  # text is never reformatted
        (float("inf"), "inf"),
    ],
)
def test_natural_text_never_pads_or_rounds(value, shown) -> None:
    assert rules_ui.natural_text(value) == shown


def display_values(styled) -> list[list[str]]:
    body = styled._translate(True, True)["body"]
    return [[cell["display_value"] for cell in row if cell.get("type") == "td"] for row in body]


def test_failing_rows_show_numbers_naturally_and_keep_the_data() -> None:
    frame = pd.DataFrame(
        {
            "Row": [1, 2, 3, 4],
            "price": [100.04, 0.0, 5.0, None],
            "count": pd.array([1, None, 3, 40], dtype="Int64"),
            "precise": [0.1234567, 2.0, 38.65, 1e-9],
            "mixed": pd.Series([1, "x", None, 2.5], dtype=object),
            "code": ["007", None, "1.50", "A-1"],
        }
    )
    before = frame.copy()
    styled, config = rules_ui.failing_rows_table(frame, "price")
    shown = display_values(styled)
    assert [row[1] for row in shown[:3]] == ["100.04", "0", "5"]
    assert [row[3] for row in shown] == ["0.1234567", "2", "38.65", "0.000000001"]
    assert [row[2] for row in shown] == ["1", "<NA>", "3", "40"]
    assert [row[4] for row in shown] == ["1", "x", "None", "2.5"]
    assert [row[5] for row in shown] == ["007", "nan", "1.50", "A-1"]  # pandas default text
    padded = [v for row in shown for v in row[:5] if "." in v and v.endswith("0")]
    assert padded == []  # no trailing zeros after a decimal point
    pd.testing.assert_frame_equal(styled.data, before)  # values and dtypes unchanged
    pd.testing.assert_frame_equal(frame, before)
    assert list(styled.data.dtypes) == list(before.dtypes)
    assert config["price"]["label"] == f"{rules_ui.RULE_COLUMN_MARK} price"
    assert HIGHLIGHT_BACKGROUNDS["warning"] in styled.to_html()  # highlight kept
