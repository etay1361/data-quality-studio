"""Quality impact, Consistency: the Inconsistent Text and Mixed Types checks compared."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.impact_checks import (
    affected_cells,
    compare_consistency,
    consistency_counts,
)
from core.common.impact_types import (
    ColumnCheck,
    ColumnConsistency,
    ConsistencyComparability,
    ConsistencyMetric,
)
from core.common.quality_types import CheckId, Finding, FindingScope, Severity
from core.quality.mixed_types import check_mixed_types
from core.quality.text_consistency import check_inconsistent_text
from ui import impact_consistency

FORMATTING, TYPES = ConsistencyMetric.FORMATTING, ConsistencyMetric.TYPE_MISMATCHES

CITIES = ["Paris", "paris", " Paris", "Rome", "Rome ", "Rome", "Paris", " Lisbon"] * 3
DATA = pd.DataFrame(
    {
        "city": pd.array(CITIES, dtype="str"),
        "amount": pd.array([str(i) for i in range(23)] + ["x"], dtype="str"),
        "when": pd.array(["2025-01-02"] * 22 + ["soon", "03/04/2025"], dtype="str"),
        "n": list(range(24)),
        "order_id": pd.array([f"A{i:04d}" for i in range(24)], dtype="str"),
    }
)


def finding(column: str, rows, severity=Severity.ISSUE, kind="formatting_variants") -> Finding:
    return Finding(
        check=CheckId.INCONSISTENT_TEXT,
        kind=kind,
        severity=severity,
        scope=FindingScope.CELLS,
        columns=(column,),
        key=(column, str(rows)),
        title="t",
        explanation="e",
        recommendation=None,
        row_positions=np.array(rows),
        cell_count=len(rows),
    )


# --- Counting --------------------------------------------------------------------------


def test_overlapping_findings_count_each_cell_once() -> None:
    findings = [
        finding("a", [1, 2, 3]),
        finding("a", [3, 4]),  # row 3 again
        finding("a", [2], kind="extra_spaces"),
        finding("a", [9], severity=Severity.REVIEW),  # reviews never count
        finding("b", [0, 0]),
    ]
    assert affected_cells(findings) == {"a": 4, "b": 1}
    assert affected_cells(findings, kinds=("extra_spaces",)) == {"a": 1}


def test_counts_agree_with_the_checks_issue_findings() -> None:
    columns = {column.name: column for column in consistency_counts(DATA)}
    text = check_inconsistent_text(DATA, fuzzy_comparison_limit=0)
    formatting = sum(c.formatting.cells or 0 for c in columns.values())
    assert formatting == text.affected_units == columns["city"].formatting.cells
    mixed = check_mixed_types(DATA)
    issues = affected_cells(mixed.findings)
    assert columns["when"].type_mismatches.cells == issues["when"] == 1  # "soon"
    issue_cells = sum(c.type_mismatches.cells or 0 for c in columns.values())
    assert issue_cells == 2  # "x" in amount, "soon" in when
    # The check's scored count also includes the valid date in another format (a review).
    assert mixed.affected_units == 3


def test_every_column_has_a_count_or_the_checks_reason() -> None:
    columns = {column.name: column for column in consistency_counts(DATA)}
    city, amount, when, n, order_id = (columns[name] for name in DATA.columns)
    assert city.formatting == ColumnCheck(12)  # 6 Paris variants, 3 "Rome ", 3 " Lisbon"
    assert city.extra_space_cells == 3  # " Lisbon": one spelling, with extra spaces
    assert city.type_mismatches.reason == "Text: there is no type expectation to check."
    assert amount.type_mismatches == ColumnCheck(1)  # "x" in a Likely Numeric column
    assert amount.formatting.reason == "Likely Numeric: checked by Mixed Types."
    assert when.formatting.reason == "Likely Date: checked by Mixed Types."
    assert n.type_mismatches.reason == "Stored as Integer: every value already has this type."
    assert not order_id.formatting.measured and not order_id.type_mismatches.measured
    assert "Identifier" in order_id.formatting.reason


def test_a_column_without_a_dominant_type_is_not_measured_rather_than_zero() -> None:
    mixed = pd.DataFrame({"m": pd.array(["1", "2", "a", "b", "3", "c"] * 4, dtype="str")})
    (column,) = consistency_counts(mixed)
    assert not column.type_mismatches.measured  # not "0 mismatches"
    assert "No dominant type" in column.type_mismatches.reason


def test_empty_data_is_measured_nowhere() -> None:
    for data in (DATA.iloc[:0], DATA.iloc[:, :0]):
        columns = consistency_counts(data)
        assert all(not c.formatting.measured and not c.type_mismatches.measured for c in columns)
    (column,) = [c for c in consistency_counts(DATA.iloc[:0]) if c.name == "city"]
    assert column.formatting.reason == "The dataset has no rows."


def test_counting_never_changes_the_data() -> None:
    kept = DATA.copy(deep=True)
    consistency_counts(DATA)
    pd.testing.assert_frame_equal(DATA, kept)


# --- Comparing -------------------------------------------------------------------------


def side(formatting=None, types=None, reason="skipped", spaces=0, name="c") -> ColumnConsistency:
    def check(cells):
        return ColumnCheck(cells) if cells is not None else ColumnCheck(None, reason)

    return ColumnConsistency(name, check(formatting), check(types), spaces)


def test_only_the_same_check_on_both_sides_is_compared() -> None:
    (change,) = compare_consistency([side(5)], [side(1)])
    assert change.comparability(FORMATTING) is ConsistencyComparability.BOTH
    assert change.difference(FORMATTING) == -4
    assert change.comparability(TYPES) is ConsistencyComparability.NEITHER
    # Reclassified: Text in Original, Likely Numeric in Cleaned.
    (moved,) = compare_consistency([side(formatting=3)], [side(types=0)])
    assert moved.comparability(FORMATTING) is ConsistencyComparability.ORIGINAL_ONLY
    assert moved.comparability(TYPES) is ConsistencyComparability.CLEANED_ONLY
    assert moved.difference(FORMATTING) is None and moved.difference(TYPES) is None


def test_columns_are_matched_by_exact_name() -> None:
    changes = compare_consistency([side(2, name="city")], [side(2, name="town")])
    assert [c.name for c in changes] == ["city", "town"]
    assert changes[0].comparability(FORMATTING) is ConsistencyComparability.NOT_IN_CLEANED
    assert changes[1].comparability(FORMATTING) is ConsistencyComparability.ONLY_IN_CLEANED


# --- Presentation ----------------------------------------------------------------------


def test_totals_cover_only_compared_columns() -> None:
    changes = compare_consistency(
        [side(10, name="kept"), side(50, name="removed"), side(7, name="converted")],
        [side(4, name="kept"), side(types=0, name="converted")],
    )
    assert impact_consistency.totals(changes, FORMATTING) == (10, 4)  # not 67 -> 4
    assert [c.name for c in impact_consistency.compared(changes, FORMATTING)] == ["kept"]
    assert [c.name for c in impact_consistency.not_comparable(changes)] == [
        "removed",
        "converted",
    ]


def test_the_chart_shows_affected_and_non_comparable_columns() -> None:
    changes = compare_consistency(
        [side(0, name="clean"), side(3, name="a"), side(1, name="gone")],
        [side(0, name="clean"), side(5, name="a")],
    )
    names = [c.name for c in impact_consistency.chart_columns(changes, FORMATTING)]
    assert names == ["a", "gone"]  # "clean" has nothing to show


def test_the_table_never_shows_not_measured_as_zero() -> None:
    changes = compare_consistency(
        [side(3, spaces=1, name="city"), side(name="n", reason="Stored as Integer: not text.")],
        [
            side(types=0, reason="Likely Numeric: checked by Mixed Types.", name="city"),
            side(name="n"),
        ],
    )
    table = impact_consistency.consistency_table(changes)
    rows = table.to_dict("records")
    formatting = next(r for r in rows if r["Column"] == "city" and r["Measure"] == FORMATTING.label)
    assert formatting["Original"] == "3" and formatting["Cleaned"] == "not measured"
    assert formatting["Difference"] == "–" and formatting["Status"] == "Checked in Original only"
    assert formatting["Note"] == "Cleaned: Likely Numeric: checked by Mixed Types."
    assert formatting["Extra spaces only"] == "1 → –"
    types = next(r for r in rows if r["Column"] == "city" and r["Measure"] == TYPES.label)
    assert (types["Original"], types["Cleaned"]) == ("not measured", "0")
    (integers,) = [r for r in rows if r["Column"] == "n"]
    assert integers["Measure"] == "–" and integers["Status"] == "Not checked in either"
    assert "Stored as Integer" in integers["Note"]


def unmeasured(name: str, formatting: str, types: str) -> ColumnConsistency:
    return ColumnConsistency(name, ColumnCheck(None, formatting), ColumnCheck(None, types))


def test_a_column_neither_check_measured_gets_both_checks_reasons() -> None:
    real = consistency_counts(
        pd.DataFrame({"level": pd.array(["1", "2", "a", "b", "3", "c"] * 4, dtype="str")})
    )
    (change,) = compare_consistency(real, real)
    note = impact_consistency.reasons_by_check(change)
    assert note == (
        "Inconsistent Text: Mixed: checked by Mixed Types. "
        "Mixed Types: No dominant type: the values mix types (a review on the Quality page)."
    )  # Mixed Types did not measure it either, and says why
    differ = compare_consistency(
        [unmeasured("c", "Not text.", "No type.")], [unmeasured("c", "Empty.", "No type.")]
    )
    assert impact_consistency.reasons_by_check(differ[0]) == (
        "Inconsistent Text: Original: Not text. Cleaned: Empty. Mixed Types: No type."
    )
    removed = compare_consistency([unmeasured("c", "Not text.", "No type.")], [])
    assert impact_consistency.reasons_by_check(removed[0]) == (
        "Inconsistent Text: Original: Not text. Mixed Types: Original: No type."
    )  # the absent side gives no reason
    row = impact_consistency.consistency_table(removed).to_dict("records")[0]
    assert (row["Original"], row["Cleaned"]) == ("not measured", "–")  # absent, not unmeasured


@pytest.mark.parametrize("metric", list(ConsistencyMetric))
def test_metric_labels_name_their_check(metric) -> None:
    assert metric.check_label in ("Inconsistent Text", "Mixed Types")
