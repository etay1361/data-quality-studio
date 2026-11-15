"""Running the selected checks (core/quality/runner.py)."""

import pandas as pd
import pytest

from core.common.data_types import DatasetSource
from core.common.exceptions import QualityConfigError
from core.common.quality_types import (
    CheckId,
    CheckOutcome,
    QualityConfig,
    SourceIdentity,
)
from core.quality.automatic_checks import CHECK_FUNCTIONS
from core.quality.runner import FAILED_MESSAGE, TABLE_COLUMNS, run_quality_checks

IDENTITY = SourceIdentity("ds-1", DatasetSource.CLEANED, 1)
DATA = pd.DataFrame(
    {
        "id": [f"A{n}" for n in range(30)],
        "segment": ["Consumer"] * 28 + ["consumer", "N/A"],
        "amount": [float(n) for n in range(29)] + [900.0],
        "empty": [None] * 30,
    }
)


DEFAULT = QualityConfig()


def run(config: QualityConfig = DEFAULT, **kwargs):
    return run_quality_checks(DATA, config, IDENTITY, **kwargs)


def test_all_six_checks_run_in_order_by_default() -> None:
    result = run()
    assert [r.check for r in result.results] == list(CheckId)
    assert result.identity == IDENTITY
    assert (result.row_count, result.column_count) == (30, 4)
    assert result.score.coverage == "Based on 5 of 6 checks."  # Mixed Types does not apply


def test_only_selected_checks_run() -> None:
    result = run(QualityConfig(checks=frozenset({CheckId.OUTLIERS, CheckId.EMPTY_COLUMNS})))
    assert [r.check for r in result.results] == [CheckId.OUTLIERS, CheckId.EMPTY_COLUMNS]
    excluded = {item.check: item.reason for item in result.score.excluded}
    assert excluded[CheckId.MISSING_VALUES] == "Not selected."


def test_no_selected_check_is_rejected() -> None:
    with pytest.raises(QualityConfigError, match="at least one check"):
        run(QualityConfig(checks=frozenset()))


def test_unknown_key_columns_are_rejected_before_running() -> None:
    with pytest.raises(QualityConfigError, match='no column named "nope"'):
        run(QualityConfig(key_columns=("nope",)))


def test_a_failing_check_is_isolated_and_never_passed(caplog) -> None:
    def broken(data):
        raise RuntimeError("secret cell value 900.0")

    functions = {**CHECK_FUNCTIONS, CheckId.OUTLIERS: broken}
    result = run(check_functions=functions)
    outliers = result.result(CheckId.OUTLIERS)
    assert outliers.outcome is CheckOutcome.FAILED
    assert outliers.error == FAILED_MESSAGE
    assert outliers.findings == ()
    assert result.result(CheckId.MISSING_VALUES).outcome is CheckOutcome.FINDINGS_DETECTED
    excluded = {item.check: item.reason for item in result.score.excluded}
    assert "failed" in excluded[CheckId.OUTLIERS]
    assert "Quality check outliers failed" in caplog.text


def test_findings_are_tracked_and_tabled_in_run_order() -> None:
    result = run()
    assert len(result.findings) == len(result.table) == result.finding_count
    assert list(result.table.columns) == list(TABLE_COLUMNS)
    assert result.table["finding_id"].is_unique
    assert result.table["finding_id"].tolist() == [t.finding_id for t in result.findings]
    assert result.table["search"].str.islower().all()
    kinds = result.table["kind"].tolist()
    assert {"empty_column", "suspected_marker", "formatting_variants", "iqr_outliers"} <= set(kinds)


def test_counts_distinguish_findings_rows_and_columns() -> None:
    result = run()
    assert result.finding_count == result.issue_count + result.review_count
    named = [column for t in result.findings for column in t.finding.columns]
    assert named.count("segment") > 1  # several findings name the same column...
    assert result.affected_columns == ("segment", "amount", "empty")  # ...counted once
    rows = {
        p
        for t in result.findings
        if t.finding.scope.value != "column"
        for p in t.finding.row_positions
    }
    assert result.affected_rows == len(rows)


def test_key_columns_are_passed_to_the_duplicate_check() -> None:
    data = pd.DataFrame({"k": ["a", "a", "b"], "v": [1, 2, 3]})
    result = run_quality_checks(data, QualityConfig(key_columns=("k",)), IDENTITY)
    kinds = [t.finding.kind for t in result.findings]
    assert "repeated_key" in kinds


def test_the_fuzzy_limit_is_passed_to_the_text_check() -> None:
    data = pd.DataFrame({"t": ["Electronics"] * 5 + ["Electronnics"]})
    limited = run_quality_checks(data, QualityConfig(), IDENTITY, fuzzy_comparison_limit=0)
    text = limited.result(CheckId.INCONSISTENT_TEXT)
    assert text.limitations and "limit" in text.limitations[0]


def test_running_never_changes_the_data() -> None:
    before = DATA.copy(deep=True)
    run(QualityConfig(key_columns=("id",)))
    pd.testing.assert_frame_equal(DATA, before)


def test_empty_dataset_runs_without_a_score() -> None:
    result = run_quality_checks(pd.DataFrame({"a": []}), QualityConfig(), IDENTITY)
    assert all(r.outcome is CheckOutcome.NOT_APPLICABLE for r in result.results)
    assert result.score.value is None
    assert result.table.empty


def test_the_shared_column_analysis_does_not_change_any_result(project_root) -> None:
    from core.common.data_types import ImportOptions
    from core.ingestion.file_reader import SourceFile, read_dataset

    path = project_root / "sample_data" / "ecommerce_sample.csv"
    sample = read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions()).data
    shared = run_quality_checks(sample, QualityConfig(), IDENTITY)
    for result in shared.results:
        alone = CHECK_FUNCTIONS[result.check](sample)
        assert (result.relevant_units, result.affected_units) == (
            alone.relevant_units,
            alone.affected_units,
        )
        assert [(f.key, f.row_positions.tolist()) for f in result.findings] == [
            (f.key, f.row_positions.tolist()) for f in alone.findings
        ]
        assert result.columns_skipped == alone.columns_skipped


def test_affected_columns_are_distinct_columns_named_by_any_finding() -> None:
    data = pd.DataFrame(
        {
            "order_id": ["o1", "o1", "o2", "o3", "o3"],
            "city": ["Oslo", "Oslo", None, "oslo", "Oslo"],
            "note": ["a", "a", "b", "N/A", "c"],
            "blank": [None] * 5,
        }
    )
    config = QualityConfig(key_columns=("order_id",))
    result = run_quality_checks(data, config, IDENTITY)
    expected: dict[str, None] = {}
    for tracked in result.findings:
        for column in tracked.finding.columns:
            expected.setdefault(column, None)
    assert result.affected_columns == tuple(expected)
    assert len(result.affected_columns) == len(set(result.affected_columns))
    assert {"city", "note", "blank", "order_id"} <= set(result.affected_columns)
    duplicates = [t.finding for t in result.findings if t.finding.kind == "duplicate_rows"]
    assert duplicates and all(f.columns == () for f in duplicates)  # whole rows: no column
    assert result.affected_rows >= 2
