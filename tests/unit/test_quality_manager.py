"""Quality results and review statuses in the session (state/quality_manager.py)."""

import dataclasses

import pandas as pd
import pytest

from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import OutdatedResultsError, QualityConfigError
from core.common.quality_types import CheckId, Freshness, QualityConfig, ReviewStatus
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, quality_manager, session_manager

CSV = (
    "order_id,segment,amount,note\n"
    + "".join(f"O{n},{'Consumer' if n % 7 else 'consumer'},{n * 1.5},x\n" for n in range(1, 40))
    + "O1,Consumer,1.5,x\n"  # an exact duplicate of the first row
    + "O50,N/A,,x\n"
)
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


def make_store(content: str = CSV) -> dict:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile("orders.csv", content.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    return store


def bump_cleaned(store: dict, data: pd.DataFrame) -> None:
    """Simulate a Cleaning change: new Cleaned content and a new version."""
    dataset = store[session_manager.ACTIVE_DATASET_KEY]
    store[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=data,
        versions=dataset_manager.DatasetVersions(
            dataset.versions.original, dataset.versions.cleaned + 1
        ),
    )


def ids_by_kind(run, kind: str) -> list[str]:
    return [t.finding_id for t in run.findings if t.finding.kind == kind]


def statuses(store, run) -> dict[str, tuple[ReviewStatus, bool]]:
    return {
        t.finding_id: (state.status, state.changed_since_review)
        for t, state in zip(run.findings, quality_manager.review_states(store, run), strict=True)
    }


@pytest.fixture
def store() -> dict:
    return make_store()


# --- Runs ----------------------------------------------------------------------------


def test_nothing_runs_until_requested(store) -> None:
    assert quality_manager.get_run(store, CLEANED) is None
    assert quality_manager.history(store, CLEANED) == ()


def test_a_run_is_stored_per_source_with_its_identity(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert quality_manager.get_run(store, CLEANED) is run
    assert quality_manager.get_run(store, ORIGINAL) is None
    dataset_id = dataset_manager.get_metadata(store).dataset_id
    assert (run.identity.dataset_id, run.identity.source, run.identity.version) == (
        dataset_id,
        CLEANED,
        1,
    )
    assert quality_manager.freshness(store, run) is Freshness.CURRENT


def test_runs_never_change_the_datasets(store) -> None:
    before = dataset_manager.get_original(store)
    quality_manager.run_checks(store, CLEANED, QualityConfig(key_columns=("order_id",)))
    quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    for source in DatasetSource:
        pd.testing.assert_frame_equal(dataset_manager.get_source(store, source).data, before)


def test_invalid_settings_store_nothing(store) -> None:
    with pytest.raises(QualityConfigError):
        quality_manager.run_checks(store, CLEANED, QualityConfig(key_columns=("nope",)))
    assert quality_manager.get_run(store, CLEANED) is None


def test_session_history_keeps_summaries_most_recent_first(store) -> None:
    first = quality_manager.run_checks(store, CLEANED, QualityConfig())
    second = quality_manager.run_checks(
        store, CLEANED, QualityConfig(checks=frozenset({CheckId.OUTLIERS}))
    )
    summaries = quality_manager.history(store, CLEANED)
    assert [s.run_id for s in summaries] == [second.run_id, first.run_id]
    assert summaries[1].finding_count == first.finding_count
    for _ in range(quality_manager.HISTORY_LIMIT + 3):
        quality_manager.run_checks(
            store, CLEANED, QualityConfig(checks=frozenset({CheckId.EMPTY_COLUMNS}))
        )
    assert len(quality_manager.history(store, CLEANED)) == quality_manager.HISTORY_LIMIT


def test_a_new_cleaned_version_makes_cleaned_results_outdated_only(store) -> None:
    cleaned = quality_manager.run_checks(store, CLEANED, QualityConfig())
    original = quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    bump_cleaned(store, dataset_manager.get_cleaned(store).iloc[:20])
    assert quality_manager.freshness(store, cleaned) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original) is Freshness.CURRENT
    assert quality_manager.get_run(store, CLEANED) is cleaned  # still viewable


def test_replacing_the_dataset_clears_runs_reviews_and_history(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    quality_manager.set_review_status(
        store, run, [run.findings[0].finding_id], ReviewStatus.REVIEWED
    )
    parsed = read_dataset(SourceFile("other.csv", b"a\n1\n"), ImportOptions())
    dataset_manager.import_dataset(store, parsed, confirm_replace=True)
    for key in (quality_manager.RUNS_KEY, quality_manager.REVIEWS_KEY, quality_manager.HISTORY_KEY):
        assert key not in store
    assert quality_manager.freshness(store, run) is Freshness.OUTDATED


# --- Review statuses -----------------------------------------------------------------


def test_review_status_is_set_and_read_back(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    target = ids_by_kind(run, "formatting_variants")
    assert quality_manager.set_review_status(store, run, target, ReviewStatus.IGNORED) == 1
    assert statuses(store, run)[target[0]] == (ReviewStatus.IGNORED, False)
    assert {status for status, _ in statuses(store, run).values()} == {
        ReviewStatus.IGNORED,
        ReviewStatus.OPEN,
    }


def test_reopening_removes_the_decision(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    target = [run.findings[0].finding_id]
    quality_manager.set_review_status(store, run, target, ReviewStatus.REVIEWED)
    assert quality_manager.set_review_status(store, run, target, ReviewStatus.OPEN) == 1
    assert statuses(store, run)[target[0]] == (ReviewStatus.OPEN, False)


def test_review_statuses_never_change_the_score(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    before = run.score
    quality_manager.set_review_status(
        store, run, [t.finding_id for t in run.findings], ReviewStatus.IGNORED
    )
    rerun = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert run.score is before
    assert rerun.score.value == before.value


def test_statuses_carry_over_to_a_rerun_of_the_same_data(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    quality_manager.set_review_status(
        store, run, [t.finding_id for t in run.findings], ReviewStatus.REVIEWED
    )
    rerun = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert {state for state in statuses(store, rerun).values()} == {(ReviewStatus.REVIEWED, False)}


def test_statuses_survive_deselecting_and_reselecting_a_check(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    target = ids_by_kind(run, "formatting_variants")
    quality_manager.set_review_status(store, run, target, ReviewStatus.REVIEWED)
    quality_manager.run_checks(store, CLEANED, QualityConfig(checks=frozenset({CheckId.OUTLIERS})))
    again = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert statuses(store, again)[target[0]] == (ReviewStatus.REVIEWED, False)


def test_statuses_survive_reordered_rows_in_a_new_version(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    quality_manager.set_review_status(
        store, run, [t.finding_id for t in run.findings], ReviewStatus.REVIEWED
    )
    shuffled = (
        dataset_manager.get_cleaned(store).sample(frac=1, random_state=5).reset_index(drop=True)
    )
    bump_cleaned(store, shuffled)
    rerun = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert {state for state in statuses(store, rerun).values()} == {(ReviewStatus.REVIEWED, False)}


@pytest.mark.parametrize("change", ["modify", "delete", "insert", "duplicate"])
def test_statuses_reset_when_the_affected_records_change(store, change: str) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    duplicate = ids_by_kind(run, "duplicate_rows")
    variants = ids_by_kind(run, "formatting_variants")
    quality_manager.set_review_status(store, run, duplicate + variants, ReviewStatus.REVIEWED)
    data = dataset_manager.get_cleaned(store)
    lower = data.index[data["segment"] == "consumer"]
    if change == "modify":
        data.loc[lower[0], "note"] = "changed"  # another column of an affected row
        data.loc[0, "note"] = "changed"  # the duplicated row
    elif change == "delete":
        data = data.drop(index=[lower[0], len(data) - 2])  # one variant row, one duplicate copy
    elif change == "insert":
        extra = data.loc[[lower[0], 0]]
        data = pd.concat([data, extra], ignore_index=True)
    else:  # identical copies of affected records
        data = pd.concat([data, data.loc[[lower[0], 0]]], ignore_index=True)
    bump_cleaned(store, data.reset_index(drop=True))
    rerun = quality_manager.run_checks(store, CLEANED, QualityConfig())
    shown = statuses(store, rerun)
    for finding_id in variants:
        assert shown[finding_id] == (ReviewStatus.OPEN, True)
    for finding_id in duplicate:
        if finding_id in shown:
            assert shown[finding_id] == (ReviewStatus.OPEN, True)


def test_original_and_cleaned_statuses_are_separate(store) -> None:
    cleaned = quality_manager.run_checks(store, CLEANED, QualityConfig())
    original = quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    quality_manager.set_review_status(
        store, cleaned, [t.finding_id for t in cleaned.findings], ReviewStatus.IGNORED
    )
    assert {status for status, _ in statuses(store, original).values()} == {ReviewStatus.OPEN}


def test_outdated_results_refuse_review_actions(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    bump_cleaned(store, dataset_manager.get_cleaned(store).iloc[:30])
    with pytest.raises(OutdatedResultsError):
        quality_manager.set_review_status(
            store, run, [run.findings[0].finding_id], ReviewStatus.REVIEWED
        )


def test_a_superseded_run_refuses_review_actions(store) -> None:
    old = quality_manager.run_checks(store, CLEANED, QualityConfig())
    quality_manager.run_checks(store, CLEANED, QualityConfig())
    with pytest.raises(OutdatedResultsError):
        quality_manager.set_review_status(
            store, old, [old.findings[0].finding_id], ReviewStatus.REVIEWED
        )


def test_unknown_and_ambiguous_findings_are_skipped(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    ambiguous = dataclasses.replace(run.findings[0], ambiguous=True)
    patched = dataclasses.replace(run, findings=(ambiguous, *run.findings[1:]))
    store[quality_manager.RUNS_KEY][CLEANED] = patched
    applied = quality_manager.set_review_status(
        store, patched, ["not-a-finding", ambiguous.finding_id], ReviewStatus.REVIEWED
    )
    assert applied == 0
    assert quality_manager.review_states(store, patched)[0].status is ReviewStatus.OPEN


# --- Key column suggestions ----------------------------------------------------------


def test_key_suggestions_are_cached_per_version(store, monkeypatch) -> None:
    calls = []
    original = quality_manager.suggest_key_columns
    monkeypatch.setattr(
        quality_manager, "suggest_key_columns", lambda data: calls.append(1) or original(data)
    )
    first = quality_manager.key_column_suggestions(store, CLEANED)
    quality_manager.key_column_suggestions(store, CLEANED)
    assert len(calls) == 1
    assert [s.column for s in first] == ["order_id"]
    bump_cleaned(store, dataset_manager.get_cleaned(store))
    quality_manager.key_column_suggestions(store, CLEANED)
    assert len(calls) == 2
