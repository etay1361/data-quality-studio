"""Custom quality rules in the session (state/quality_manager.py, custom rules section)."""

import copy
import dataclasses
from datetime import UTC, datetime

import pandas as pd
import pytest

from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import NoActiveDatasetError, RuleDefinitionError, RuleNotFoundError
from core.common.quality_types import Freshness, QualityConfig, ReviewStatus
from core.common.rule_types import (
    InvalidReason,
    NotEvaluatedReason,
    RangeParams,
    RequiredParams,
    RuleOutcome,
    RuleType,
    TextParams,
    UniqueParams,
)
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, quality_manager, session_manager

CSV = (
    "order_id,segment,quantity\n"
    + "".join(f"O{n},{'Consumer' if n % 4 else 'Home'},{n}\n" for n in range(1, 21))
    + "O3,Consumer,250\n"  # repeats an order_id; quantity above 100
    + "O22,,7\n"  # missing segment
)
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


def make_store(content: str = CSV, name: str = "orders.csv") -> dict:
    store: dict = {}
    session_manager.initialize_session(store)
    load(store, content, name)
    return store


def load(store: dict, content: str, name: str = "orders.csv", **kwargs) -> None:
    parsed = read_dataset(SourceFile(name, content.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed, **kwargs)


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


def unique_ids(store: dict, **kwargs):
    return quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams(), **kwargs)


def quantity_range(store: dict, **kwargs):
    return quality_manager.create_rule(
        store, RuleType.RANGE, "quantity", RangeParams(0, 100), **kwargs
    )


@pytest.fixture
def store() -> dict:
    return make_store()


# --- Managing rules ------------------------------------------------------------------


def test_rules_are_saved_in_creation_order_without_running(store) -> None:
    first = unique_ids(store)
    second = quantity_range(store, name="Quantity limits")
    third = quality_manager.create_rule(store, RuleType.REQUIRED, "segment", RequiredParams())
    assert quality_manager.list_rules(store) == (first, second, third)
    assert [rule.revision for rule in (first, second, third)] == [1, 1, 1]
    assert len({first.rule_id, second.rule_id, third.rule_id}) == 3
    assert second.label == "Quantity limits"
    assert quality_manager.get_rule(store, second.rule_id) == second
    for rule in (first, second, third):
        for source in DatasetSource:
            assert quality_manager.get_rule_run(store, rule.rule_id, source) is None


def test_unusable_settings_save_nothing(store) -> None:
    with pytest.raises(RuleDefinitionError) as error:
        quality_manager.create_rule(store, RuleType.RANGE, "quantity", RangeParams(5, 1))
    assert "minimum" in error.value.message
    assert quality_manager.list_rules(store) == ()


def test_rules_need_an_active_dataset() -> None:
    empty: dict = {}
    session_manager.initialize_session(empty)
    with pytest.raises(NoActiveDatasetError):
        quality_manager.create_rule(empty, RuleType.REQUIRED, "a", RequiredParams())


def test_rule_names_are_unique_ignoring_case_and_spaces(store) -> None:
    quantity_range(store, name="Limits")
    with pytest.raises(RuleDefinitionError, match="already exists"):
        quality_manager.create_rule(
            store, RuleType.REQUIRED, "segment", RequiredParams(), name="  limits "
        )
    unique_ids(store)  # unnamed rules are identified by their label
    with pytest.raises(RuleDefinitionError, match='"Unique · order_id" already exists'):
        unique_ids(store)
    with pytest.raises(RuleDefinitionError, match="already exists"):
        quality_manager.create_rule(
            store, RuleType.REQUIRED, "segment", RequiredParams(), name="Unique · Order_ID"
        )
    assert len(quality_manager.list_rules(store)) == 2
    blank = quality_manager.create_rule(
        store, RuleType.REQUIRED, "segment", RequiredParams(), name="   "
    )
    assert blank.name is None and blank.label == "Required · segment"


def test_editing_keeps_the_id_and_position_and_increases_the_revision(store) -> None:
    first, second = unique_ids(store), quantity_range(store)
    edited = quality_manager.update_rule(
        store, first.rule_id, RuleType.TEXT, "segment", TextParams(max_length=8), name="Short"
    )
    assert (edited.rule_id, edited.revision, edited.label) == (first.rule_id, 2, "Short")
    assert quality_manager.list_rules(store) == (edited, second)
    again = quality_manager.update_rule(
        store, first.rule_id, RuleType.TEXT, "segment", TextParams(max_length=8), name="Short"
    )
    assert again.revision == 2  # an unchanged definition is not a new revision


def test_editing_is_validated_and_refuses_taken_names(store) -> None:
    first, second = unique_ids(store), quantity_range(store, name="Limits")
    with pytest.raises(RuleDefinitionError, match="already exists"):
        quality_manager.update_rule(
            store, first.rule_id, RuleType.UNIQUE, "order_id", UniqueParams(), name="LIMITS"
        )
    with pytest.raises(RuleDefinitionError):
        quality_manager.update_rule(
            store, second.rule_id, RuleType.RANGE, "quantity", RangeParams()
        )
    assert quality_manager.list_rules(store) == (first, second)  # unchanged
    renamed = quality_manager.update_rule(
        store, second.rule_id, RuleType.RANGE, "quantity", RangeParams(0, 100), name="limits"
    )
    assert renamed.revision == 2  # its own name, in another case, is allowed


def test_enabling_and_disabling_change_neither_revision_nor_results(store) -> None:
    rule = unique_ids(store)
    run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    disabled = quality_manager.set_rule_enabled(store, rule.rule_id, False)
    assert (disabled.enabled, disabled.revision) == (False, 1)
    assert quality_manager.get_rule_run(store, rule.rule_id, CLEANED) is run
    assert quality_manager.rule_freshness(store, run).freshness is Freshness.CURRENT
    assert quality_manager.set_rule_enabled(store, rule.rule_id, True).enabled
    edited = quality_manager.update_rule(
        store, rule.rule_id, RuleType.UNIQUE, "segment", UniqueParams()
    )
    assert edited.enabled  # editing keeps the setting


def test_deleting_removes_the_rule_and_its_results_on_both_sources(store) -> None:
    keep, remove = unique_ids(store), quantity_range(store)
    for source in DatasetSource:
        quality_manager.run_enabled_rules(store, source)
    quality_manager.delete_rule(store, remove.rule_id)
    assert quality_manager.list_rules(store) == (keep,)
    for source in DatasetSource:
        assert quality_manager.get_rule_run(store, remove.rule_id, source) is None
        assert quality_manager.get_rule_run(store, keep.rule_id, source) is not None
    with pytest.raises(RuleNotFoundError):
        quality_manager.delete_rule(store, remove.rule_id)
    with pytest.raises(RuleNotFoundError):
        quality_manager.run_rule(store, remove.rule_id, CLEANED)


def test_list_rules_cannot_be_changed_by_callers(store) -> None:
    unique_ids(store)
    rules = quality_manager.list_rules(store)
    assert isinstance(rules, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        rules[0].revision = 9


# --- Running rules -------------------------------------------------------------------


def test_running_one_rule_records_identity_revision_and_time(store) -> None:
    rule = quantity_range(store)
    before = datetime.now(UTC)
    run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    after = datetime.now(UTC)
    result = run.result
    assert before <= run.run_at <= after
    assert (result.rule_id, result.revision) == (rule.rule_id, 1)
    assert result.identity == quality_manager.current_identity(store, CLEANED)
    assert result.outcome is RuleOutcome.FAILED
    assert result.failing_rows.tolist() == [20]  # 250 is above the maximum
    assert quality_manager.get_rule_run(store, rule.rule_id, CLEANED) is run
    assert quality_manager.get_rule_run(store, rule.rule_id, ORIGINAL) is None


def test_a_disabled_rule_runs_when_requested_explicitly(store) -> None:
    rule = unique_ids(store, enabled=False)
    run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    assert run.result.outcome is RuleOutcome.FAILED
    assert run.result.failing_rows.tolist() == [2, 20]


def test_running_enabled_rules_skips_disabled_ones_and_keeps_their_results(store) -> None:
    on, off = unique_ids(store), quantity_range(store)
    earlier = quality_manager.run_rule(store, off.rule_id, CLEANED)
    quality_manager.set_rule_enabled(store, off.rule_id, False)
    runs = quality_manager.run_enabled_rules(store, CLEANED)
    assert [run.result.rule_id for run in runs] == [on.rule_id]
    assert quality_manager.get_rule_run(store, off.rule_id, CLEANED) is earlier
    assert len({run.run_at for run in runs}) == 1  # one batch, one time


def test_results_are_stored_per_source(store) -> None:
    rule = quantity_range(store)
    original = quality_manager.run_rule(store, rule.rule_id, ORIGINAL)
    cleaned = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    assert original.result.identity.source is ORIGINAL
    assert cleaned.result.identity.source is CLEANED
    assert quality_manager.get_rule_run(store, rule.rule_id, ORIGINAL) is original
    assert quality_manager.get_rule_run(store, rule.rule_id, CLEANED) is cleaned


def test_an_evaluation_error_is_isolated(store, monkeypatch) -> None:
    from core.quality import rule_evaluators

    def broken(params, context):
        raise RuntimeError("boom")

    monkeypatch.setitem(rule_evaluators.EVALUATORS, RuleType.UNIQUE, broken)
    unique, limits = unique_ids(store), quantity_range(store)
    runs = {run.result.rule_id: run for run in quality_manager.run_enabled_rules(store, CLEANED)}
    assert runs[unique.rule_id].result.not_evaluated_reason is NotEvaluatedReason.ERROR
    assert runs[limits.rule_id].result.outcome is RuleOutcome.FAILED


def test_running_never_changes_the_datasets(store) -> None:
    unique_ids(store), quantity_range(store)
    before = {source: dataset_manager.get_source(store, source).data for source in DatasetSource}
    for source in DatasetSource:
        quality_manager.run_enabled_rules(store, source)
        pd.testing.assert_frame_equal(
            dataset_manager.get_source(store, source).data, before[source]
        )
    assert dataset_manager.get_versions(store) == dataset_manager.DatasetVersions(1, 1)


# --- Validity and freshness ----------------------------------------------------------


def test_invalid_rules_are_kept_reported_and_never_redirected(store) -> None:
    cleaned = dataset_manager.get_cleaned(store).rename(columns={"quantity": "qty"})
    rule = quantity_range(store)
    bump_cleaned(store, cleaned)
    validity = quality_manager.rule_validity(store, rule, CLEANED)
    assert validity.reason is InvalidReason.MISSING_COLUMN
    assert quality_manager.rule_validity(store, rule, ORIGINAL).is_valid  # per source
    run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    assert run.result.not_evaluated_reason is NotEvaluatedReason.INVALID
    assert run.result.column == "quantity"
    assert quality_manager.list_rules(store) == (rule,)  # kept for editing
    fixed = quality_manager.update_rule(
        store, rule.rule_id, RuleType.RANGE, "qty", RangeParams(0, 100)
    )
    assert quality_manager.rule_validity(store, fixed, CLEANED).is_valid


def test_a_cleaning_version_keeps_rules_and_outdates_cleaned_results_only(store) -> None:
    rule = quantity_range(store)
    cleaned_run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    original_run = quality_manager.run_rule(store, rule.rule_id, ORIGINAL)
    bump_cleaned(store, dataset_manager.get_cleaned(store).iloc[:-2])
    assert quality_manager.list_rules(store) == (rule,)
    freshness = quality_manager.rule_freshness(store, cleaned_run)
    assert freshness.freshness is Freshness.OUTDATED
    assert freshness.reason is quality_manager.RuleOutdatedReason.DATA_CHANGED
    assert quality_manager.rule_freshness(store, original_run).freshness is Freshness.CURRENT
    assert cleaned_run.result.identity.version == 1  # still tied to what it evaluated
    rerun = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    assert rerun.result.identity.version == 2
    assert rerun.result.outcome is RuleOutcome.PASSED
    assert quality_manager.rule_freshness(store, rerun).freshness is Freshness.CURRENT


def test_editing_a_rule_outdates_its_results_on_every_source(store) -> None:
    rule = quantity_range(store)
    runs = [quality_manager.run_rule(store, rule.rule_id, source) for source in DatasetSource]
    quality_manager.update_rule(
        store, rule.rule_id, RuleType.RANGE, "quantity", RangeParams(0, 500)
    )
    for run in runs:
        freshness = quality_manager.rule_freshness(store, run)
        assert freshness.freshness is Freshness.OUTDATED
        assert freshness.reason is quality_manager.RuleOutdatedReason.RULE_CHANGED
        assert run.result.revision == 1


def test_replacing_the_dataset_clears_rules_and_results(store) -> None:
    rule = quantity_range(store)
    run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    load(store, CSV, "other.csv", confirm_replace=True)
    assert quality_manager.list_rules(store) == ()
    for source in DatasetSource:
        assert quality_manager.get_rule_run(store, rule.rule_id, source) is None
    stale = quality_manager.rule_freshness(store, run)
    assert stale.freshness is Freshness.OUTDATED  # the dataset identity differs
    with pytest.raises(RuleNotFoundError):
        quality_manager.get_rule(store, rule.rule_id)


# --- Separation from automatic checks -------------------------------------------------


def test_rules_never_touch_automatic_runs_scores_or_reviews(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    finding = run.findings[0].finding_id
    quality_manager.set_review_status(store, run, [finding], ReviewStatus.REVIEWED)
    keys = (quality_manager.REVIEWS_KEY, quality_manager.HISTORY_KEY)
    before = {key: copy.deepcopy(store.get(key)) for key in keys}
    runs_before = dict(store[quality_manager.RUNS_KEY])
    score = run.score.value
    rule = unique_ids(store)
    quality_manager.run_rule(store, rule.rule_id, CLEANED)
    quality_manager.run_enabled_rules(store, ORIGINAL)
    quality_manager.update_rule(store, rule.rule_id, RuleType.UNIQUE, "segment", UniqueParams())
    quality_manager.delete_rule(store, rule.rule_id)
    assert {key: store.get(key) for key in keys} == before
    assert store[quality_manager.RUNS_KEY] == runs_before
    assert quality_manager.get_run(store, CLEANED) is run
    assert run.score.value == score
    assert quality_manager.review_states(store, run)[0].status is ReviewStatus.REVIEWED
    assert len(quality_manager.history(store, CLEANED)) == 1


def test_rule_state_lives_under_dataset_scoped_keys() -> None:
    for key in (quality_manager.RULES_KEY, quality_manager.RULE_RUNS_KEY):
        assert key.startswith(session_manager.DATASET_SCOPED_PREFIX)


def test_no_rule_runs_on_creation_edit_or_enable(store, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        quality_manager.custom_rules, "evaluate_rules", lambda *a, **k: calls.append(a) or ()
    )
    rule = unique_ids(store)
    quality_manager.update_rule(store, rule.rule_id, RuleType.UNIQUE, "segment", UniqueParams())
    quality_manager.set_rule_enabled(store, rule.rule_id, False)
    quality_manager.set_rule_enabled(store, rule.rule_id, True)
    assert calls == []
    assert quality_manager.RULE_RUNS_KEY not in store
