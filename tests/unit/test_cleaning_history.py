"""The pure cleaning history (core/cleaning/history.py)."""

from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from core.cleaning import history as hist
from core.cleaning.history import append_step, release, reset, restore, start_history, usage
from core.cleaning.snapshots import detached, estimate_retained, is_noop
from core.common.cleaning_types import (
    ChangeSummary,
    CleaningHistory,
    HistoryLimits,
    MiB,
    OperationResult,
)
from core.common.exceptions import (
    CleaningLimitError,
    SnapshotDataError,
    StepNotFoundError,
    StepNotRestorableError,
    StepReleaseError,
)

NOW = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)
N = 2_000


def original() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "amount": np.arange(N, dtype=float),
            "count": np.arange(N, dtype=np.int64),
            "city": pd.array([f"c{i % 5}" for i in range(N)], dtype="str"),
        }
    )


def summarize(before: pd.DataFrame, after: pd.DataFrame, cells: int = 0) -> ChangeSummary:
    return ChangeSummary(
        len(before),
        len(after),
        tuple(map(str, before.columns)),
        tuple(map(str, after.columns)),
        cells_changed=cells,
    )


class AddToAmount:
    """Test operation: adds ``delta`` to the amount column (always a new buffer)."""

    operation_type = "add_to_amount"
    columns = ("amount",)

    def __init__(self, delta: float = 1.0) -> None:
        self.delta = delta

    def describe(self) -> str:
        return f"Add {self.delta} to amount"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        after = data.assign(amount=data["amount"] + self.delta)
        return OperationResult(after, summarize(data, after, len(data)), {"delta": self.delta})


class KeepRows:
    operation_type = "keep_rows"
    columns = ()

    def __init__(self, count: int) -> None:
        self.count = count

    def describe(self) -> str:
        return f"Keep the first {self.count} rows"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        after = data.iloc[: self.count].copy()
        return OperationResult(after, summarize(data, after))


class Nothing:
    operation_type = "nothing"
    columns = ("amount",)

    def describe(self) -> str:
        return "Change nothing"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        return OperationResult(data.copy(), summarize(data, data))


def apply(
    history: CleaningHistory, operation, version: int | None = None, **kwargs
) -> CleaningHistory:
    version = version or history.current.version + 1
    result = operation.apply(detached(history.current.snapshot))  # as callers will
    return append_step(history, operation, result, version=version, applied_at=NOW, **kwargs)


def started() -> CleaningHistory:
    return start_history(original(), applied_at=NOW, step_id="initial")


def chain(steps: int) -> CleaningHistory:
    history = started()
    for _ in range(steps):
        history = apply(history, AddToAmount())
    return history


# --- Start and append ----------------------------------------------------------------


def test_start_creates_only_the_initial_step_sharing_original_memory() -> None:
    data = original()
    history = start_history(data, applied_at=NOW)
    assert len(history.steps) == 1 and history.current is history.initial
    assert history.initial.version == 1 and history.initial.is_initial
    assert is_noop(data, history.initial.snapshot)
    assert usage(history).retained_bytes == 0


def test_append_adds_one_step_with_metadata_for_auditing() -> None:
    history = started()
    after = apply(history, AddToAmount(2.5), step_id="first")
    assert len(after.steps) == 2 and len(history.steps) == 1  # input unchanged
    step = after.current
    assert (step.step_id, step.index, step.version) == ("first", 1, 2)
    assert step.operation_type == "add_to_amount"
    assert step.description == "Add 2.5 to amount"
    assert step.columns == ("amount",)
    assert step.summary.cells_changed == N
    assert step.resolved_params["delta"] == 2.5
    assert step.applied_at == NOW
    assert step.snapshot["amount"].iloc[0] == 2.5


def test_generated_step_ids_are_unique_and_stable() -> None:
    history = chain(5)
    ids = [step.step_id for step in history.steps]
    assert len(set(ids)) == 6
    later = apply(history, AddToAmount())
    assert [step.step_id for step in later.steps[:6]] == ids  # earlier IDs never change


def test_duplicate_step_ids_are_rejected() -> None:
    history = apply(started(), AddToAmount(), step_id="same")
    with pytest.raises(ValueError, match="unique"):
        apply(history, AddToAmount(), step_id="same")


def test_appended_snapshots_are_independent_of_the_result() -> None:
    history = started()
    result = AddToAmount().apply(detached(history.current.snapshot))
    after = append_step(history, AddToAmount(), result, version=2)
    result.data.loc[0, "amount"] = -99.0
    result.data["city"] = "changed"
    assert after.current.snapshot.loc[0, "amount"] == 1.0
    assert after.current.snapshot["city"].iloc[0] == "c0"
    assert after.initial.snapshot.loc[0, "amount"] == 0.0


def test_unchanged_columns_share_buffers_with_earlier_snapshots() -> None:
    history = apply(started(), AddToAmount())
    estimate = estimate_retained(apply(history, AddToAmount()))
    # Only the first step's own amount column is retained; count and city are shared.
    assert estimate.retained_bytes - estimate.uncertain_bytes == N * 8


def test_versions_must_increase() -> None:
    history = apply(started(), AddToAmount(), version=5)
    for version in (5, 4, 1):
        with pytest.raises(ValueError, match="must be greater"):
            apply(history, AddToAmount(), version=version)
    assert apply(history, AddToAmount(), version=9).current.version == 9


def test_a_no_op_adds_no_step() -> None:
    history = apply(started(), AddToAmount())
    assert apply(history, Nothing()) is history
    assert apply(history, AddToAmount(0.0)) is history  # values equal: no step


def test_structurally_inconsistent_results_are_rejected() -> None:
    history = apply(started(), KeepRows(10))
    stale = AddToAmount().apply(original())  # computed from the full data, not current
    with pytest.raises(ValueError, match="structurally inconsistent"):
        append_step(history, AddToAmount(), stale, version=9)
    renamed = Nothing().apply(detached(history.current.snapshot).rename(columns=str.upper))
    with pytest.raises(ValueError, match="structurally inconsistent"):
        append_step(history, Nothing(), renamed, version=9)
    assert len(history.steps) == 2  # nothing appended


def test_identical_structure_does_not_establish_provenance() -> None:
    """Regression: the history cannot tell a stale result of the same shape.

    Freshness (dataset identity, version, base step, and the preview's result
    fingerprint) is enforced by the pipeline and state layers, not by append_step.
    """
    history = apply(started(), AddToAmount())  # current amount = 1, 2, 3, ...
    stale_base = original()  # same rows, columns, and types; amount = 0, 1, 2, ...
    assert stale_base.shape == history.current.snapshot.shape
    assert list(stale_base.columns) == list(history.current.snapshot.columns)
    assert not is_noop(stale_base, history.current.snapshot)
    stale = AddToAmount().apply(stale_base)
    after = append_step(history, AddToAmount(), stale, version=3)  # accepted
    assert after.current.snapshot["amount"].iloc[0] == 1.0  # not 2.0: computed from stale data
    assert "Provenance is NOT checked" in hist.__doc__


def test_unsafe_data_is_rejected_without_change() -> None:
    history = started()

    class Lists:
        operation_type = "lists"
        columns = ("city",)

        def describe(self) -> str:
            return "Put lists in city"

        def apply(self, data):
            after = data.assign(city=pd.Series([[1]] * len(data), dtype=object))
            return OperationResult(after, summarize(data, after, len(data)))

    with pytest.raises(SnapshotDataError):
        apply(history, Lists())
    assert len(history.steps) == 1


# --- Limits --------------------------------------------------------------------------


def test_the_step_limit_refuses_without_discarding() -> None:
    limits = HistoryLimits(max_steps=3)
    history = chain(3)
    with pytest.raises(CleaningLimitError) as error:
        apply(history, AddToAmount(), limits=limits)
    assert (error.value.limit, error.value.used, error.value.maximum) == ("steps", 4, 3)
    assert "Restore an earlier step or reset" in error.value.message
    assert len(history.steps) == 4  # nothing discarded or released


def test_released_steps_still_count_toward_the_step_limit() -> None:
    limits = HistoryLimits(max_steps=3)
    history = chain(3)
    released = release(history, [history.steps[1].step_id, history.steps[2].step_id])
    with pytest.raises(CleaningLimitError, match="reset to Original to continue") as error:
        apply(released, AddToAmount(), limits=limits)
    assert error.value.limit == "steps"  # released steps still count
    assert "release" not in error.value.message  # only actions the interface offers


def test_restoring_frees_steps_for_new_ones() -> None:
    limits = HistoryLimits(max_steps=3)
    history = chain(3)
    restored = restore(history, history.steps[1].step_id)
    after = apply(restored, AddToAmount(), version=10, limits=limits)
    assert len(after.applied_steps) == 2


def test_the_memory_limit_uses_the_estimate_of_live_snapshots() -> None:
    history = chain(2)  # one historical step retaining one amount column
    one_column = N * 8
    tight = HistoryLimits(max_retained_bytes=one_column + 512)  # room for one more? no
    with pytest.raises(CleaningLimitError) as error:
        apply(history, AddToAmount(), limits=tight)
    assert error.value.limit == "retained_bytes"
    assert error.value.used >= 2 * one_column
    assert error.value.maximum == one_column + 512
    assert "Restore an earlier step or reset to Original to make room" in error.value.message
    assert "release" not in error.value.message  # only actions the interface offers
    assert len(history.steps) == 3
    roomy = HistoryLimits(max_retained_bytes=3 * one_column)
    assert len(apply(history, AddToAmount(), limits=roomy).steps) == 4


def test_releasing_makes_room_under_the_memory_limit() -> None:
    history = chain(2)
    tight = HistoryLimits(max_retained_bytes=N * 8 + 512)
    with pytest.raises(CleaningLimitError):
        apply(history, AddToAmount(), limits=tight)
    freed = release(history, [history.steps[1].step_id])
    assert len(apply(freed, AddToAmount(), limits=tight).steps) == 4


def test_default_limits_are_the_approved_ones() -> None:
    limits = usage(started())
    assert (limits.max_retained_bytes, limits.max_steps) == (256 * MiB, 50)


# --- Restore -------------------------------------------------------------------------


def test_restore_to_initial_middle_and_current_steps() -> None:
    history = chain(4)
    middle = restore(history, history.steps[2].step_id)
    assert [step.index for step in middle.steps] == [0, 1, 2]
    assert middle.current is history.steps[2]  # snapshot and metadata preserved
    to_initial = restore(history, "initial")
    assert len(to_initial.steps) == 1 and to_initial.current is history.initial
    assert restore(history, history.current.step_id) is history  # already current
    assert len(history.steps) == 5  # input unchanged


def test_restore_refuses_released_and_unknown_steps() -> None:
    history = chain(3)
    released = release(history, [history.steps[1].step_id])
    with pytest.raises(StepNotRestorableError, match="released"):
        restore(released, history.steps[1].step_id)
    with pytest.raises(StepNotFoundError):
        restore(history, "missing")


def test_restore_finds_steps_by_id_after_reordering_operations() -> None:
    history = chain(3)
    target = history.steps[2]
    trimmed = restore(history, history.steps[3].step_id)
    assert restore(trimmed, target.step_id).current is target


def test_a_restored_snapshot_is_unchanged_by_later_appends() -> None:
    history = chain(2)
    restored = restore(history, history.steps[1].step_id)
    value = restored.current.snapshot.loc[0, "amount"]
    later = apply(restored, AddToAmount(100), version=8)
    assert restored.current.snapshot.loc[0, "amount"] == value
    assert later.steps[1].snapshot.loc[0, "amount"] == value


# --- Reset ---------------------------------------------------------------------------


def test_reset_keeps_only_the_original() -> None:
    for steps in (1, 3):
        history = chain(steps)
        cleared = reset(history)
        assert len(cleared.steps) == 1 and cleared.current is history.initial
        assert is_noop(original(), cleared.current.snapshot)
    restored = restore(chain(3), "initial")
    assert reset(restored) is restored  # already only the initial step: a no-op
    initial = started()
    assert reset(initial) is initial


def test_reset_after_releases_and_restores() -> None:
    history = chain(4)
    released = release(history, [history.steps[1].step_id, history.steps[2].step_id])
    cleared = reset(restore(released, history.steps[3].step_id))
    assert len(cleared.steps) == 1
    assert usage(cleared).retained_bytes == 0


# --- Release -------------------------------------------------------------------------


def test_releasing_one_or_several_snapshots_keeps_metadata() -> None:
    history = chain(4)
    ids = [history.steps[1].step_id, history.steps[2].step_id]
    released = release(history, ids)
    for before, after in zip(history.steps, released.steps, strict=True):
        assert (after.step_id, after.index, after.version) == (
            before.step_id,
            before.index,
            before.version,
        )
        assert after.description == before.description and after.summary == before.summary
        assert after.is_restorable == (before.step_id not in ids)
    assert all(step.is_restorable for step in history.steps)  # input unchanged


def test_releasing_reduces_estimated_memory() -> None:
    history = chain(4)
    before = usage(history)
    after = usage(release(history, [history.steps[1].step_id]))
    assert after.retained_bytes < before.retained_bytes
    assert (after.applied_steps, after.restorable_steps) == (4, 3)
    assert (before.applied_steps, before.restorable_steps) == (4, 4)
    assert after.steps_available == 46


def test_the_original_and_current_snapshots_cannot_be_released() -> None:
    history = chain(2)
    with pytest.raises(StepReleaseError, match="Original"):
        release(history, ["initial"])
    with pytest.raises(StepReleaseError, match="current"):
        release(history, [history.current.step_id])


def test_release_is_all_or_nothing() -> None:
    history = chain(3)
    valid = history.steps[1].step_id
    for bad in ("missing", history.current.step_id, "initial"):
        with pytest.raises((StepNotFoundError, StepReleaseError)):
            release(history, [valid, bad])
        assert history.steps[1].is_restorable
    assert release(history, []) is history


def test_releasing_twice_changes_nothing() -> None:
    history = chain(3)
    once = release(history, [history.steps[1].step_id])
    assert release(once, [history.steps[1].step_id]) is once


# --- Sequences -----------------------------------------------------------------------


def test_repeated_restore_and_append_sequences_stay_valid() -> None:
    history = started()
    version = 1
    for round_number in range(6):
        for _ in range(3):
            version += 1
            history = apply(history, AddToAmount(), version=version)
        if round_number % 2:
            history = (
                release(history, [history.steps[1].step_id]) if len(history.steps) > 2 else history
            )
        target = history.steps[max(0, len(history.steps) - 3)]
        if target.is_restorable:
            history = restore(history, target.step_id)
    assert [step.index for step in history.steps] == list(range(len(history.steps)))
    versions = [step.version for step in history.steps]
    assert versions == sorted(versions) and len(set(versions)) == len(versions)
    assert history.current.is_restorable
    assert usage(history).applied_steps == len(history.steps) - 1


def test_history_functions_never_change_their_input() -> None:
    history = chain(3)
    snapshot_values = [step.snapshot.copy() for step in history.steps]
    apply(history, AddToAmount())
    restore(history, history.steps[1].step_id)
    reset(history)
    release(history, [history.steps[1].step_id])
    usage(history)
    for step, values in zip(history.steps, snapshot_values, strict=True):
        assert step.is_restorable
        pd.testing.assert_frame_equal(step.snapshot, values)


def test_the_module_uses_operations_only_through_the_protocol() -> None:
    from pathlib import Path

    text = Path(hist.__file__).read_text(encoding="utf-8")
    assert "add_to_amount" not in text and "fill_missing" not in text
    assert "streamlit" not in text and "session_state" not in text


def test_results_that_copy_every_column_retain_every_column() -> None:
    history = started()
    copied = AddToAmount().apply(history.current.snapshot.copy(deep=True))  # new buffers
    first = append_step(history, AddToAmount(), copied, version=2)
    from_original = AddToAmount(5).apply(detached(history.initial.snapshot))  # same shape
    second = append_step(first, AddToAmount(5), from_original, version=3)
    estimate = estimate_retained(second)
    # amount and count (NumPy) are the first step's own copies, and the current data
    # shares nothing with them: both are retained.
    assert estimate.retained_bytes - estimate.uncertain_bytes >= 2 * N * 8
