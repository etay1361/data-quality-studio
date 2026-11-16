"""Cleaning state integrated with the dataset lifecycle, Profiling, and Quality.

Uses real imports and the real state managers with test-only operations (no real
cleaning actions exist yet).
"""

import copy
import dataclasses
import random

import numpy as np
import pandas as pd
import pytest

from core.cleaning import history as history_ops
from core.cleaning.snapshots import frame_allocations
from core.common.cleaning_types import ChangeSummary, HistoryLimits, OperationResult
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import (
    CleaningError,
    CleaningLimitError,
    CleaningOperationError,
    PreviewMismatchError,
    ReplacementNotConfirmedError,
    StalePreviewError,
    StepNotFoundError,
    StepNotRestorableError,
    StepReleaseError,
)
from core.common.quality_types import Freshness, QualityConfig
from core.common.rule_types import RangeParams, RuleType
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager as cm
from state import dataset_manager, quality_manager, session_manager
from state.quality_manager import RuleOutdatedReason

CSV = "order_id,amount,city\n" + "".join(
    f"O{n},{n * 1.5},{'Paris' if n % 3 else 'Rome'}\n" for n in range(1, 41)
)
OTHER_CSV = "customer_id,country\nC1,Canada\nC2,Germany\n"
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


def load(store: dict, content: str = CSV, name: str = "orders.csv", **kwargs):
    parsed = read_dataset(SourceFile(name, content.encode()), ImportOptions())
    return dataset_manager.import_dataset(store, parsed, **kwargs)


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    load(session)
    return session


def active(store: dict) -> dataset_manager.ManagedDataset:
    return store[session_manager.ACTIVE_DATASET_KEY]


def version(store: dict) -> int:
    return dataset_manager.get_versions(store).cleaned


def summarize(before: pd.DataFrame, after: pd.DataFrame, cells: int = 0) -> ChangeSummary:
    return ChangeSummary(
        len(before),
        len(after),
        tuple(map(str, before.columns)),
        tuple(map(str, after.columns)),
        cells_changed=cells,
    )


class AddTo:
    """Test operation: adds ``delta`` to every amount."""

    operation_type = "add_to_amount"
    columns = ("amount",)

    def __init__(self, delta: float = 1.0) -> None:
        self.delta = delta

    def describe(self) -> str:
        return f"Add {self.delta} to amount"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        after = data.assign(amount=data["amount"] + self.delta)
        return OperationResult(after, summarize(data, after, len(data)), {"delta": self.delta})


class DropFirst:
    operation_type = "drop_first_rows"
    columns = ()

    def __init__(self, count: int) -> None:
        self.count = count

    def describe(self) -> str:
        return f"Drop the first {self.count} rows"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        after = data.iloc[self.count :].copy()
        return OperationResult(after, summarize(data, after))


class Nothing:
    operation_type = "nothing"
    columns = ()

    def describe(self) -> str:
        return "Change nothing"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        return OperationResult(data.copy(), summarize(data, data))


class Noisy(AddTo):
    """Non-deterministic: a different delta every time."""

    def __init__(self) -> None:
        super().__init__()
        self.random = random.Random(3)

    def apply(self, data: pd.DataFrame) -> OperationResult:
        self.delta = self.random.random()
        return super().apply(data)


class FailsOnApply(AddTo):
    """Previews fine, then fails when recomputed for Apply."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def apply(self, data: pd.DataFrame) -> OperationResult:
        self.calls += 1
        if self.calls > 1:
            raise ValueError("source column disappeared")
        return super().apply(data)


def apply(store: dict, operation) -> cm.CleaningOutcome:
    return cm.apply_preview(store, cm.create_preview(store, operation))


def amounts(store: dict) -> list[float]:
    return dataset_manager.get_cleaned(store)["amount"].tolist()


def original_amounts() -> list[float]:
    return [n * 1.5 for n in range(1, 41)]


def assert_unchanged(store: dict, before: dataset_manager.ManagedDataset) -> None:
    assert active(store) is before  # nothing was installed


# --- Initial import ------------------------------------------------------------------


def test_import_starts_a_history_whose_current_step_is_original(store) -> None:
    entries = cm.get_history(store)
    assert len(entries) == 1
    initial = entries[0]
    assert initial.is_initial and initial.is_current and initial.is_restorable
    assert initial.version == 1 and initial.summary is None
    assert dataset_manager.get_versions(store) == dataset_manager.DatasetVersions(1, 1)
    dataset = active(store)
    assert dataset.cleaned is dataset.history.current.snapshot
    assert np.shares_memory(
        dataset.cleaned["amount"].to_numpy(), dataset.original["amount"].to_numpy()
    )
    assert cm.get_usage(store).retained_bytes == 0
    assert cm.get_preview(store) is None


def test_history_entries_carry_no_data(store) -> None:
    apply(store, AddTo())
    for entry in cm.get_history(store):
        assert not any(isinstance(value, pd.DataFrame) for value in vars(entry).values())


# --- Preview and Apply ---------------------------------------------------------------


def test_preview_records_the_current_base_without_changing_anything(store) -> None:
    before = active(store)
    preview = cm.create_preview(store, AddTo(2.0))
    assert cm.get_preview(store).preview_id == preview.preview_id
    assert preview.is_based_on(before.metadata.dataset_id, 1, before.history.current.step_id)
    assert preview.changes_data and preview.resolved_params["delta"] == 2.0
    assert cm.is_preview_current(store, preview)
    assert_unchanged(store, before)


def test_apply_commits_a_step_new_data_and_a_new_version_together(store) -> None:
    outcome = apply(store, AddTo(2.0))
    assert outcome == cm.CleaningOutcome(True, True, 2, cm.get_history(store)[-1].step_id)
    entries = cm.get_history(store)
    assert len(entries) == 2 and entries[-1].is_current and not entries[0].is_current
    step = entries[-1]
    assert (step.operation_type, step.description, step.version) == (
        "add_to_amount",
        "Add 2.0 to amount",
        2,
    )
    assert step.summary.cells_changed == 40 and step.resolved_params["delta"] == 2.0
    assert amounts(store) == [a + 2.0 for a in original_amounts()]
    assert dataset_manager.get_original(store)["amount"].tolist() == original_amounts()
    assert cm.get_preview(store) is None  # applied previews are discarded


def test_unchanged_columns_keep_sharing_memory_after_apply(store) -> None:
    apply(store, AddTo())
    dataset = active(store)
    original, cleaned = dataset.original, dataset.cleaned
    assert not np.shares_memory(cleaned["amount"].to_numpy(), original["amount"].to_numpy())
    shared = set(frame_allocations(cleaned)) & set(frame_allocations(original))
    assert any(key[0] == "arrow" for key in shared)  # text columns are shared, not copied
    assert cm.get_usage(store).retained_bytes == 0  # only Original and current exist


# --- Stale previews ------------------------------------------------------------------


def test_a_preview_is_stale_after_another_apply(store) -> None:
    old = cm.create_preview(store, AddTo(5.0))
    apply(store, AddTo(1.0))
    before = active(store)
    assert not cm.is_preview_current(store, old)
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, old)
    assert_unchanged(store, before)


def test_a_preview_is_stale_when_only_the_base_step_changed(store) -> None:
    apply(store, AddTo(1.0))
    apply(store, AddTo(-1.0))  # data equal to Original again
    preview = cm.create_preview(store, AddTo(3.0))
    outcome = cm.reset_to_original(store)
    assert not outcome.data_changed and outcome.history_changed
    assert version(store) == 3  # equal data keeps its version...
    assert cm.get_preview(store) is None  # reset discarded the stored preview
    with pytest.raises(StalePreviewError):  # ...and a kept reference is stale: base step gone
        cm.apply_preview(store, preview)


def test_previews_from_a_replaced_dataset_cannot_be_applied(store) -> None:
    preview = cm.create_preview(store, AddTo())
    apply(store, AddTo(1.0))
    old_steps = [entry.step_id for entry in cm.get_history(store)]
    load(store, CSV, confirm_replace=True)  # same content, new dataset
    assert cm.get_preview(store) is None
    assert len(cm.get_history(store)) == 1 and version(store) == 1
    assert cm.get_history(store)[0].step_id not in old_steps
    before = active(store)
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, preview)
    for step_id in old_steps:
        with pytest.raises(StepNotFoundError):
            cm.restore_step(store, step_id)
    assert_unchanged(store, before)


def test_an_unconfirmed_replacement_keeps_history_and_preview(store) -> None:
    apply(store, AddTo())
    preview = cm.create_preview(store, AddTo(2.0))
    before = active(store)
    with pytest.raises(ReplacementNotConfirmedError):
        load(store, OTHER_CSV, "customers.csv")
    assert_unchanged(store, before)
    assert cm.get_preview(store).preview_id == preview.preview_id and cm.is_preview_current(
        store, preview
    )


# --- Failed Apply --------------------------------------------------------------------


def test_a_mismatching_recomputation_changes_nothing(store) -> None:
    preview = cm.create_preview(store, Noisy())
    before = active(store)
    with pytest.raises(PreviewMismatchError):
        cm.apply_preview(store, preview)
    assert_unchanged(store, before)
    assert (
        cm.get_preview(store).preview_id == preview.preview_id
    )  # kept, so the page can show what happened


def test_an_operation_failing_on_apply_changes_nothing(store) -> None:
    preview = cm.create_preview(store, FailsOnApply())
    before = active(store)
    with pytest.raises(CleaningOperationError, match="source column disappeared"):
        cm.apply_preview(store, preview)
    assert_unchanged(store, before)


def test_a_history_limit_refuses_apply_without_discarding(store) -> None:
    cm.set_limits(store, HistoryLimits(max_steps=2))
    apply(store, AddTo())
    apply(store, AddTo())
    before = active(store)
    preview = cm.create_preview(store, AddTo())
    with pytest.raises(CleaningLimitError) as caught:
        cm.apply_preview(store, preview)
    assert caught.value.limit == "steps"
    assert_unchanged(store, before)
    assert len(cm.get_history(store)) == 3


def test_a_memory_limit_refuses_apply_without_discarding(store) -> None:
    cm.set_limits(store, HistoryLimits(max_retained_bytes=1))
    apply(store, AddTo())  # nothing retained yet: Original and current only
    before = active(store)
    with pytest.raises(CleaningLimitError) as caught:
        apply(store, AddTo())  # would retain the first step's amount column
    assert caught.value.limit == "retained_bytes"
    assert_unchanged(store, before)


def test_a_failing_commit_changes_nothing(store, monkeypatch) -> None:
    preview = cm.create_preview(store, AddTo())
    before = active(store)

    def fail(*args, **kwargs):
        raise RuntimeError("simulated failure while building the new history")

    monkeypatch.setattr(history_ops, "append_step", fail)
    with pytest.raises(RuntimeError):
        cm.apply_preview(store, preview)
    assert_unchanged(store, before)


def test_commits_computed_from_an_outdated_dataset_are_refused(store) -> None:
    base = active(store)
    updated = history_ops.reset(base.history)
    apply(store, AddTo())
    current = active(store)
    with pytest.raises(CleaningError, match="changed while"):
        dataset_manager.commit_cleaning(store, base, updated, new_version=True)
    assert_unchanged(store, current)


def test_a_failed_preview_keeps_the_previous_one(store) -> None:
    kept = cm.create_preview(store, AddTo())

    class Broken(AddTo):
        def apply(self, data):
            raise KeyError("amount")

    with pytest.raises(CleaningOperationError):
        cm.create_preview(store, Broken())
    assert cm.get_preview(store).preview_id == kept.preview_id


def test_cleaning_refuses_to_work_on_out_of_step_data(store) -> None:
    dataset = active(store)
    store[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset, cleaned=dataset.cleaned.iloc[:5].copy()
    )
    with pytest.raises(CleaningError, match="out of step"):
        cm.create_preview(store, AddTo())
    with pytest.raises(CleaningError, match="out of step"):
        cm.reset_to_original(store)


# --- No-ops --------------------------------------------------------------------------


def test_a_no_op_apply_creates_no_step_and_no_version(store) -> None:
    apply(store, AddTo())
    before = active(store)
    preview = cm.create_preview(store, Nothing())
    assert not preview.changes_data
    outcome = cm.apply_preview(store, preview)
    assert not outcome.data_changed and outcome.version == 2
    assert_unchanged(store, before)
    assert cm.get_preview(store) is None


def test_no_op_restore_and_reset_change_nothing(store) -> None:
    before = active(store)
    assert not cm.reset_to_original(store).history_changed
    assert not cm.restore_step(store, cm.get_history(store)[0].step_id).history_changed
    assert_unchanged(store, before)
    apply(store, AddTo())
    before = active(store)
    assert not cm.restore_step(store, cm.get_history(store)[-1].step_id).data_changed
    assert_unchanged(store, before)


# --- Restore and Reset ---------------------------------------------------------------


def chain(store: dict, count: int) -> list[str]:
    for delta in range(1, count + 1):
        apply(store, AddTo(float(delta)))
    return [entry.step_id for entry in cm.get_history(store)]


def test_restore_to_an_intermediate_step(store) -> None:
    ids = chain(store, 3)  # +1, +2, +3
    preview = cm.create_preview(store, AddTo())
    outcome = cm.restore_step(store, ids[1])
    assert outcome.data_changed and outcome.version == 5 and outcome.step_id == ids[1]
    assert amounts(store) == [a + 1.0 for a in original_amounts()]
    assert [entry.step_id for entry in cm.get_history(store)] == ids[:2]
    assert cm.get_history(store)[-1].version == 2  # the step keeps its own version
    assert cm.get_preview(store) is None and not cm.is_preview_current(store, preview)


def test_restore_to_the_initial_step(store) -> None:
    ids = chain(store, 2)
    outcome = cm.restore_step(store, ids[0])
    assert outcome.version == 4 and amounts(store) == original_amounts()
    assert len(cm.get_history(store)) == 1
    assert cm.reset_to_original(store).history_changed is False  # already Original


def test_restore_refuses_released_and_unknown_steps(store) -> None:
    ids = chain(store, 3)
    cm.release_restore_points(store, [ids[1]])
    before = active(store)
    with pytest.raises(StepNotRestorableError):
        cm.restore_step(store, ids[1])
    with pytest.raises(StepNotFoundError):
        cm.restore_step(store, "no-such-step")
    assert_unchanged(store, before)


def test_reset_to_original(store) -> None:
    chain(store, 3)
    outcome = cm.reset_to_original(store)
    assert outcome == cm.CleaningOutcome(True, True, 5, cm.get_history(store)[0].step_id)
    assert amounts(store) == original_amounts()
    assert len(cm.get_history(store)) == 1
    assert active(store).cleaned is active(store).history.initial.snapshot


# --- Restore points ------------------------------------------------------------------


def test_releasing_restore_points_frees_memory_but_keeps_metadata(store) -> None:
    ids = chain(store, 3)
    preview = cm.create_preview(store, AddTo())
    used = cm.get_usage(store).retained_bytes
    assert used > 0
    after = cm.release_restore_points(store, ids[1:3])
    assert after.retained_bytes < used and after.restorable_steps == 1
    entries = cm.get_history(store)
    assert [entry.step_id for entry in entries] == ids
    assert not entries[1].is_restorable and entries[1].description == "Add 1.0 to amount"
    assert version(store) == 4  # releasing changes no data
    assert cm.is_preview_current(store, preview)
    assert cm.apply_preview(store, preview).version == 5  # previews stay valid


def test_releasing_original_or_current_is_refused_atomically(store) -> None:
    ids = chain(store, 2)
    before = active(store)
    for wanted in ([ids[0]], [ids[1], ids[2]]):
        with pytest.raises(StepReleaseError):
            cm.release_restore_points(store, wanted)
    assert_unchanged(store, before)
    assert cm.release_restore_points(store, []).restorable_steps == 2


def test_step_data_is_returned_as_detached_copies(store) -> None:
    ids = chain(store, 1)
    data = cm.get_step_data(store, ids[0])
    data.loc[0, "amount"] = -1.0
    data.index.name = "changed"
    data.attrs["x"] = 1
    stored = active(store).history.initial.snapshot
    assert stored.loc[0, "amount"] == 1.5 and stored.index.name is None and not stored.attrs
    apply(store, AddTo())
    cm.release_restore_points(store, [ids[1]])
    with pytest.raises(StepNotRestorableError):
        cm.get_step_data(store, ids[1])


# --- Versions ------------------------------------------------------------------------


def test_versions_are_never_reused_across_apply_restore_and_reset(store) -> None:
    seen = [version(store)]

    def record(outcome: cm.CleaningOutcome) -> None:
        if outcome.data_changed:
            assert outcome.version == seen[-1] + 1  # always the next one, never reused
            seen.append(outcome.version)
        else:
            assert outcome.version == seen[-1]
        assert version(store) == outcome.version

    for _ in range(3):
        record(apply(store, AddTo(1.0)))
        record(apply(store, AddTo(2.0)))
        record(cm.restore_step(store, cm.get_history(store)[1].step_id))
        record(apply(store, AddTo(3.0)))  # newer than every step left in the history
        record(apply(store, Nothing()))
        record(cm.restore_step(store, cm.get_history(store)[0].step_id))
        record(apply(store, DropFirst(1)))
        record(cm.reset_to_original(store))
        record(cm.reset_to_original(store))
    assert seen == list(range(1, len(seen) + 1))
    step_versions = [entry.version for entry in cm.get_history(store)]
    assert step_versions == sorted(set(step_versions))


def test_new_versions_exceed_every_retained_step(store) -> None:
    ids = chain(store, 3)  # versions 2, 3, 4
    cm.restore_step(store, ids[1])  # v5, current step keeps version 2
    preview = cm.create_preview(store, AddTo())
    assert preview.base_version == 5 and preview.base_step_id == ids[1]
    assert cm.apply_preview(store, preview).version == 6
    assert [entry.version for entry in cm.get_history(store)] == [1, 2, 6]


# --- Original isolation --------------------------------------------------------------


def test_original_never_changes_during_cleaning(store) -> None:
    expected = dataset_manager.get_original(store).copy(deep=True)
    original = active(store).original
    ids = chain(store, 2)
    apply(store, DropFirst(5))
    cm.release_restore_points(store, [ids[1]])
    cm.restore_step(store, ids[2])
    cm.reset_to_original(store)
    assert active(store).original is original
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), expected)
    assert dataset_manager.get_versions(store).original == 1


def test_returned_cleaned_data_cannot_change_the_history(store) -> None:
    apply(store, AddTo())
    cleaned = dataset_manager.get_cleaned(store)
    cleaned.loc[0, "amount"] = -99.0
    cleaned.columns.name = "x"
    source = dataset_manager.get_source(store, CLEANED).data
    source["amount"] = 0.0
    assert active(store).history.current.snapshot.loc[0, "amount"] == 2.5
    assert amounts(store)[0] == 2.5


# --- Profiling and Quality freshness -------------------------------------------------


def test_cleaned_results_become_outdated_and_original_results_stay_current(store) -> None:
    config = QualityConfig()
    cleaned_run = quality_manager.run_checks(store, CLEANED, config)
    original_run = quality_manager.run_checks(store, ORIGINAL, config)
    profile_key = dataset_manager.get_source(store, CLEANED)

    apply(store, Nothing())  # a no-op keeps everything current
    assert quality_manager.freshness(store, cleaned_run) is Freshness.CURRENT

    apply(store, AddTo())
    assert quality_manager.freshness(store, cleaned_run) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original_run) is Freshness.CURRENT
    current = dataset_manager.get_source(store, CLEANED)
    assert (current.dataset_id, current.version) == (profile_key.dataset_id, 2)
    assert current.version != profile_key.version  # the Profiling cache key changes too
    assert dataset_manager.get_source(store, ORIGINAL).version == 1


def test_restore_and_reset_outdate_results_even_with_earlier_data(store) -> None:
    ids = chain(store, 1)
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    cm.restore_step(store, ids[0])
    assert quality_manager.freshness(store, run) is Freshness.OUTDATED
    again = quality_manager.run_checks(store, CLEANED, QualityConfig())
    apply(store, AddTo())
    cm.reset_to_original(store)
    assert quality_manager.freshness(store, again) is Freshness.OUTDATED  # v3 is never reused


def test_releasing_restore_points_keeps_results_current(store) -> None:
    ids = chain(store, 2)
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    cm.release_restore_points(store, [ids[1]])
    assert quality_manager.freshness(store, run) is Freshness.CURRENT


def test_custom_rules_survive_cleaning_and_their_results_become_outdated(store) -> None:
    rule = quality_manager.create_rule(store, RuleType.RANGE, "amount", RangeParams(0, 100))
    cleaned_run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    original_run = quality_manager.run_rule(store, rule.rule_id, ORIGINAL)
    apply(store, AddTo(100.0))
    assert quality_manager.list_rules(store) == (rule,)
    stale = quality_manager.rule_freshness(store, cleaned_run)
    assert stale.freshness is Freshness.OUTDATED
    assert stale.reason is RuleOutdatedReason.DATA_CHANGED
    assert quality_manager.rule_freshness(store, original_run).freshness is Freshness.CURRENT
    rerun = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    assert rerun.result.identity.version == 2
    assert quality_manager.rule_freshness(store, rerun).freshness is Freshness.CURRENT
    cm.reset_to_original(store)
    assert quality_manager.list_rules(store) == (rule,)
    assert quality_manager.rule_freshness(store, rerun).freshness is Freshness.OUTDATED


def test_replacement_clears_rules_history_and_preview(store) -> None:
    quality_manager.create_rule(store, RuleType.RANGE, "amount", RangeParams(0, 100))
    chain(store, 2)
    cm.create_preview(store, AddTo())
    load(store, OTHER_CSV, "customers.csv", confirm_replace=True)
    assert quality_manager.list_rules(store) == ()
    assert cm.get_preview(store) is None
    assert [entry.is_initial for entry in cm.get_history(store)] == [True]
    assert dataset_manager.get_versions(store) == dataset_manager.DatasetVersions(1, 1)


def test_limits_are_a_session_setting_that_survives_replacement(store) -> None:
    cm.set_limits(store, HistoryLimits(max_steps=3))
    load(store, OTHER_CSV, "customers.csv", confirm_replace=True)
    assert cm.get_limits(store) == HistoryLimits(max_steps=3)
    with pytest.raises(TypeError):
        cm.set_limits(store, {"max_steps": 3})


# --- Hardening: Reset freshness ------------------------------------------------------


def test_reset_with_unchanged_data_invalidates_previews_by_step_alone(store) -> None:
    apply(store, AddTo(1.0))
    apply(store, AddTo(-1.0))  # Cleaned equals Original again, at version 3
    branch_step = cm.get_history(store)[-1].step_id
    preview = cm.create_preview(store, AddTo(3.0))
    assert (preview.base_version, preview.base_step_id) == (3, branch_step)

    outcome = cm.reset_to_original(store)
    assert (outcome.data_changed, outcome.history_changed, outcome.version) == (False, True, 3)
    assert version(store) == preview.base_version  # the version check alone would pass...
    assert cm.get_history(store)[-1].step_id != preview.base_step_id  # ...the step differs
    assert cm.get_preview(store) is None
    assert not cm.is_preview_current(store, preview)
    before = active(store)
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, preview)  # a preview from the discarded branch
    assert_unchanged(store, before)

    fresh = cm.create_preview(store, AddTo(3.0))
    assert fresh.base_step_id == cm.get_history(store)[0].step_id
    assert cm.apply_preview(store, fresh).version == 4


# --- Hardening: stored-data isolation ------------------------------------------------


class AddTypedColumns:
    """Test operation: adds one column of each mutable storage type."""

    operation_type = "add_typed_columns"
    columns = ()

    def describe(self) -> str:
        return "Add typed columns"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        rows = len(data)
        after = data.assign(
            count=pd.array(list(range(rows)), dtype="Int64"),
            kind=pd.Categorical(["a", "b"] * (rows // 2)),
            when=pd.date_range("2026-01-01", periods=rows, tz="UTC"),
            label=pd.Series([f"x{i}" for i in range(rows)], dtype=object, index=data.index),
            flag=np.arange(rows) % 2 == 0,
        )
        after.attrs["meta"] = {"nested": (1,)}
        return OperationResult(after, summarize(data, after))


TYPED_WRITES = {
    "amount": 99.0,
    "count": 99,
    "kind": "b",
    "when": pd.Timestamp("2000-01-01", tz="UTC"),
    "label": "HACK",
    "flag": False,
}


def typed_store(store: dict) -> list[str]:
    apply(store, AddTypedColumns())
    apply(store, AddTo())
    return [entry.step_id for entry in cm.get_history(store)]


def stored_frames(store: dict) -> list[pd.DataFrame]:
    dataset = active(store)
    return [dataset.original, dataset.cleaned] + [
        step.snapshot for step in dataset.history.steps if step.snapshot is not None
    ]


ACCESSORS = {
    "get_original": lambda store, ids: dataset_manager.get_original(store),
    "get_cleaned": lambda store, ids: dataset_manager.get_cleaned(store),
    "source_original": lambda store, ids: dataset_manager.get_source(store, ORIGINAL).data,
    "source_cleaned": lambda store, ids: dataset_manager.get_source(store, CLEANED).data,
    "step_data": lambda store, ids: cm.get_step_data(store, ids[1]),
}


def force_numpy_writes(frame: pd.DataFrame) -> None:
    for name in frame.columns:
        values = frame[name].to_numpy(copy=False)
        if isinstance(values, np.ndarray) and values.dtype.kind in "biuf" and len(values):
            values.setflags(write=True)  # possible only on memory the frame owns
            values[0] = values[-1]


@pytest.mark.parametrize("accessor", sorted(ACCESSORS))
def test_no_public_pandas_write_through_returned_data_reaches_stored_data(store, accessor) -> None:
    ids = typed_store(store)
    expected = [frame.copy(deep=True) for frame in stored_frames(store)]
    attrs = [copy.deepcopy(frame.attrs) for frame in stored_frames(store)]

    returned = ACCESSORS[accessor](store, ids)
    for name, value in TYPED_WRITES.items():
        if name in returned.columns:
            returned[name].array[0] = value  # writes straight into the column's memory
    force_numpy_writes(returned)
    returned.loc[returned.index[1], "amount"] = -1.0
    returned.index.name = "renamed"
    returned.columns.name = "renamed"
    if "meta" in returned.attrs:
        returned.attrs["meta"]["added"] = True

    for frame, before, before_attrs in zip(stored_frames(store), expected, attrs, strict=True):
        pd.testing.assert_frame_equal(frame, before)
        assert frame.index.name is None and frame.columns.name is None
        assert frame.attrs == before_attrs


def test_text_columns_are_shared_rather_than_copied(store) -> None:
    stored = set(frame_allocations(active(store).cleaned))
    returned = set(frame_allocations(dataset_manager.get_cleaned(store)))
    shared = {key for key in stored & returned if key[0] != "unknown"}  # per-call counters
    assert shared and all(key[0] == "arrow" for key in shared)  # nothing writable is shared


def test_source_identity_alone_copies_nothing(store) -> None:
    selected = dataset_manager.get_source(store, CLEANED)
    assert "data" not in vars(selected)  # no copy made yet
    assert selected.data is selected.data  # one copy per selection, made on first use
    assert quality_manager.current_identity(store, CLEANED).version == 1


# --- Hardening: preview samples ------------------------------------------------------


def test_changing_returned_samples_never_changes_the_stored_preview(store) -> None:
    created = cm.create_preview(store, AddTo(2.0))
    reference = cm.get_preview(store)
    expected = (reference.sample_before.copy(deep=True), reference.sample_after.copy(deep=True))
    for preview in (created, cm.get_preview(store)):
        for sample in (preview.sample_before, preview.sample_after):
            sample.loc[sample.index[0], "amount"] = -1.0
            sample["amount"].array[1] = -2.0
            sample.index.name = "renamed"
    stored = cm.get_preview(store)
    pd.testing.assert_frame_equal(stored.sample_before, expected[0])
    pd.testing.assert_frame_equal(stored.sample_after, expected[1])
    assert stored.preview_id == created.preview_id
    assert cm.apply_preview(store, created).data_changed  # returned copies still apply
    assert cm.get_preview(store) is None  # and the stored preview is discarded by ID


# --- Hardening: rule-validity cache --------------------------------------------------


def validity_keys(store: dict) -> set:
    return set(store.get(quality_manager.RULE_VALIDITY_KEY, {}))


def two_rules(store: dict) -> list:
    return [
        quality_manager.create_rule(store, RuleType.RANGE, "amount", RangeParams(0, 100)),
        quality_manager.create_rule(
            store, RuleType.RANGE, "amount", RangeParams(0, 50), name="Small amounts"
        ),
    ]


def test_rule_validity_cache_stays_bounded_across_cleaning_versions(store) -> None:
    rules = two_rules(store)
    for rule in rules:
        quality_manager.rule_validity(store, rule, ORIGINAL)
    original_keys = validity_keys(store)
    for _ in range(10):
        apply(store, AddTo())
        for rule in rules:
            quality_manager.rule_validity(store, rule, CLEANED)
            quality_manager.rule_validity(store, rule, ORIGINAL)  # served from the cache
    keys = validity_keys(store)
    assert len(keys) == 4  # one entry per rule and source, not per version
    assert original_keys <= keys  # Original's entries were kept, not recomputed
    assert {key[2].version for key in keys if key[2].source is CLEANED} == {11}


def test_rule_validity_cache_drops_edited_and_deleted_rules(store) -> None:
    rule, other = two_rules(store)
    for item in (rule, other):
        quality_manager.rule_validity(store, item, CLEANED)
    edited = quality_manager.update_rule(
        store, rule.rule_id, RuleType.RANGE, "amount", RangeParams(0, 10)
    )
    quality_manager.delete_rule(store, other.rule_id)
    quality_manager.rule_validity(store, edited, CLEANED)
    assert {(key[0], key[1]) for key in validity_keys(store)} == {(rule.rule_id, edited.revision)}


def test_rule_results_and_freshness_are_unaffected_by_pruning(store) -> None:
    rule = quality_manager.create_rule(store, RuleType.RANGE, "amount", RangeParams(0, 100))
    original_run = quality_manager.run_rule(store, rule.rule_id, ORIGINAL)
    cleaned_run = quality_manager.run_rule(store, rule.rule_id, CLEANED)
    apply(store, AddTo())
    quality_manager.rule_validity(store, rule, CLEANED)  # prunes the old Cleaned entry
    assert quality_manager.rule_freshness(store, original_run).freshness is Freshness.CURRENT
    assert quality_manager.rule_freshness(store, cleaned_run).freshness is Freshness.OUTDATED
    assert quality_manager.get_rule_run(store, rule.rule_id, CLEANED) is cleaned_run
    assert quality_manager.list_rules(store) == (rule,)


# --- Final audit: lifecycle contracts ------------------------------------------------


def test_preview_freshness_is_false_without_an_active_dataset(store) -> None:
    preview = cm.create_preview(store, AddTo())
    empty: dict = {}
    session_manager.initialize_session(empty)
    assert cm.is_preview_current(empty, preview) is False  # never an error
    assert cm.get_preview(empty) is None


@pytest.mark.parametrize(
    "limits", [HistoryLimits(max_steps=1), HistoryLimits(max_retained_bytes=1)]
)
def test_a_no_op_apply_succeeds_at_the_history_limits(store, limits) -> None:
    apply(store, AddTo())
    apply(store, AddTo())
    cm.set_limits(store, limits)  # lowered below the current usage
    before = active(store)
    outcome = apply(store, Nothing())
    assert not outcome.data_changed and outcome.version == 3
    assert_unchanged(store, before)
    with pytest.raises(CleaningLimitError):
        apply(store, AddTo())
    assert_unchanged(store, before)


TRANSITIONS = {
    "apply": lambda store, ids: apply(store, AddTo(7.0)),
    "restore": lambda store, ids: cm.restore_step(store, ids[1]),
    "reset": lambda store, ids: cm.reset_to_original(store),
    "replacement": lambda store, ids: load(store, CSV, confirm_replace=True),
}


@pytest.mark.parametrize("transition", sorted(TRANSITIONS))
def test_every_transition_invalidates_earlier_previews(store, transition) -> None:
    ids = chain(store, 2)
    preview = cm.create_preview(store, AddTo())
    TRANSITIONS[transition](store, ids)
    before = active(store)
    assert not cm.is_preview_current(store, preview)
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, preview)
    assert_unchanged(store, before)


def test_releasing_restore_points_keeps_previews_applicable(store) -> None:
    ids = chain(store, 2)
    preview = cm.create_preview(store, AddTo())
    cm.release_restore_points(store, [ids[1]])
    assert cm.is_preview_current(store, preview)
    assert cm.apply_preview(store, preview).version == 4


def certain(usage) -> int:
    """Identified bytes; column labels are counted conservatively as uncertain."""
    return usage.retained_bytes - usage.uncertain_bytes


def test_memory_accounting_follows_the_lifecycle(store) -> None:
    ids = chain(store, 3)
    step_bytes = 40 * 8  # each earlier step retains only its own amount column
    assert certain(cm.get_usage(store)) == 2 * step_bytes
    assert certain(cm.release_restore_points(store, [ids[1]])) == step_bytes
    cm.restore_step(store, ids[2])
    assert cm.get_usage(store).retained_bytes == 0  # only Original and current remain
    apply(store, AddTo())
    assert certain(cm.get_usage(store)) == step_bytes
    cm.reset_to_original(store)
    usage = cm.get_usage(store)
    assert (usage.retained_bytes, usage.applied_steps, usage.steps_available) == (0, 0, 50)
