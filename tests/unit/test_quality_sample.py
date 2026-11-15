"""The six checks and the Quality Score on the documented sample dataset.

Reference values come from sample_data/README.md where the check semantics match the
injected issues. Outliers are statistical: the IQR method also flags genuine expensive
orders, so only the injected rows are asserted as a subset, plus the observed counts as
a regression reference.
"""

from fractions import Fraction
from pathlib import Path

import pandas as pd
import pytest

from core.common.data_types import ImportOptions
from core.common.quality_types import CheckId, CheckOutcome, Severity
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling.profiler import profile_dataset
from core.quality.automatic_checks import CHECK_FUNCTIONS, SCORING_UNITS, check_duplicate_rows
from core.quality.scoring import check_score, quality_score


@pytest.fixture(scope="module")
def sample(project_root: Path) -> pd.DataFrame:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    return read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions()).data


@pytest.fixture(scope="module")
def results(sample: pd.DataFrame):
    return {check: function(sample) for check, function in CHECK_FUNCTIONS.items()}


def counts(result, kind: str) -> dict[str, int]:
    return {f.columns[0]: f.cell_count for f in result.findings if f.kind == kind}


def test_every_check_reports_its_documented_unit(results) -> None:
    for check, result in results.items():
        assert result.check is check
        assert result.unit is SCORING_UNITS[check]
        assert result.outcome is CheckOutcome.FINDINGS_DETECTED


def test_missing_values(results) -> None:
    result = results[CheckId.MISSING_VALUES]
    assert counts(result, "missing_cells") == {
        "order_date": 12,
        "customer_segment": 25,
        "city": 30,
        "discount_pct": 40,
    }
    assert (result.relevant_units, result.affected_units) == (14 * 1000, 107)
    assert [skip.column for skip in result.columns_skipped] == ["gift_message"]
    assert all(f.kind == "missing_cells" for f in result.findings)  # no markers in the sample


def test_empty_columns(results) -> None:
    result = results[CheckId.EMPTY_COLUMNS]
    assert [f.columns for f in result.findings] == [("gift_message",)]
    assert (result.relevant_units, result.affected_units) == (15, 1)


def test_duplicate_rows_match_the_documentation_and_profiling(results, sample) -> None:
    result = results[CheckId.DUPLICATE_ROWS]
    profile = profile_dataset(sample)
    assert result.affected_units == profile.duplicate_rows == 15
    assert result.affected_rows == profile.duplicate_group_rows == 30
    assert len(result.findings) == 15
    assert all(f.details["group_size"] == 2 for f in result.findings)


def test_mixed_types(results) -> None:
    result = results[CheckId.MIXED_TYPES]
    found = {(f.columns[0], f.kind): (f.cell_count, f.severity) for f in result.findings}
    assert found == {
        ("quantity", "not_a_number"): (8, Severity.ISSUE),
        ("order_date", "other_date_format"): (13, Severity.REVIEW),
        ("order_date", "ambiguous_date"): (7, Severity.REVIEW),
    }  # 20 documented US-format dates = 13 unambiguous + 7 ambiguous
    assert (result.relevant_units, result.affected_units) == (1000 + 988, 28)


def test_inconsistent_text(results) -> None:
    result = results[CheckId.INCONSISTENT_TEXT]
    per_column: dict[str, int] = {}
    for finding in result.findings:
        assert finding.kind == "formatting_variants"
        per_column[finding.columns[0]] = per_column.get(finding.columns[0], 0) + finding.cell_count
    assert per_column == {"customer_segment": 30, "product_category": 25, "payment_method": 15}
    assert result.affected_units == 70
    assert result.relevant_units == 975 + 1000 + 970 + 1000 + 1000 + 1000 + 1000
    assert result.limitations == ()  # fuzzy matching ran on every column


def test_outliers_include_every_injected_value(results, sample) -> None:
    result = results[CheckId.OUTLIERS]
    flagged = {f.columns[0]: set(f.row_positions.tolist()) for f in result.findings}
    injected = set(sample.index[sample["unit_price"] > 1000].tolist())
    assert len(injected) == 6
    assert injected <= flagged["unit_price"]
    assert injected <= flagged["order_total"]
    # Observed IQR results (regression reference): right-skewed prices also flag
    # genuine expensive orders, which is why outliers are Review findings.
    assert {column: len(rows) for column, rows in flagged.items()} == {
        "unit_price": 48,
        "order_total": 95,
    }
    assert set(result.columns_checked) == {"unit_price", "quantity", "discount_pct", "order_total"}
    assert result.relevant_units == 1000 + 992 + 960 + 1000


def test_key_duplicates_on_order_id_are_explained_by_exact_duplicates(sample) -> None:
    result = check_duplicate_rows(sample, key_columns=["order_id"])
    assert [f for f in result.findings if f.kind == "repeated_key"] == []
    assert result.limitations == (
        "15 repeated keys are fully explained by identical rows and reported as exact "
        "duplicates only.",
    )


def test_quality_score_on_the_sample(results) -> None:
    score = quality_score(results.values())
    expected = (
        sum(
            (
                check_score(14_000, 107),
                check_score(1000, 15),
                check_score(1988, 28),
                check_score(6945, 70),
                check_score(3952, 143),
                check_score(15, 1),
            ),
            Fraction(0),
        )
        / 6
    )
    assert score.value == pytest.approx(float(expected))
    assert score.display == "97.5"  # exact 97.505...
    assert score.coverage == "Based on 6 of 6 checks."
    assert {item.check: item.display for item in score.checks} == {
        CheckId.MISSING_VALUES: "99.2",
        CheckId.DUPLICATE_ROWS: "98.5",
        CheckId.MIXED_TYPES: "98.6",
        CheckId.INCONSISTENT_TEXT: "99.0",
        CheckId.OUTLIERS: "96.4",
        CheckId.EMPTY_COLUMNS: "93.3",
    }


def test_checks_are_deterministic_and_never_change_the_sample(sample) -> None:
    before = sample.copy(deep=True)
    first = {check: function(sample) for check, function in CHECK_FUNCTIONS.items()}
    second = {check: function(sample) for check, function in CHECK_FUNCTIONS.items()}
    pd.testing.assert_frame_equal(sample, before)
    for check in CHECK_FUNCTIONS:
        assert [(f.key, f.row_positions.tolist()) for f in first[check].findings] == [
            (f.key, f.row_positions.tolist()) for f in second[check].findings
        ]
