"""Snapshot isolation, retained-memory estimates, and no-op detection
(core/cleaning/snapshots.py)."""

import datetime as dt
import sys
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from core.cleaning import snapshots as sn
from core.cleaning.snapshots import (
    detached,
    estimate_retained,
    frame_allocations,
    is_noop,
    make_snapshot,
    retained_bytes,
)
from core.common.cleaning_types import (
    INITIAL_STEP_TYPE,
    ChangeSummary,
    CleaningHistory,
    CleaningStep,
)
from core.common.exceptions import CleaningError, SnapshotDataError

NOW = datetime(2026, 11, 16, tzinfo=UTC)
N = 1_000


def frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "amount": np.arange(N, dtype=float),
            "count": np.arange(N, dtype=np.int64),
            "city": pd.array([f"c{i % 7}" for i in range(N)], dtype="str"),
        }
    )


def identifiable(data: pd.DataFrame) -> set[tuple]:
    return {key for key in frame_allocations(data) if key[0] != "unknown"}


def history(*frames: pd.DataFrame | None) -> CleaningHistory:
    """A history whose initial snapshot is frames[0] and later steps the others."""
    steps = [CleaningStep("s0", 0, INITIAL_STEP_TYPE, "Original", 1, NOW, frames[0])]
    for index, data in enumerate(frames[1:], start=1):
        steps.append(
            CleaningStep(
                f"s{index}",
                index,
                "op",
                "step",
                index + 1,
                NOW,
                data,
                summary=ChangeSummary(N, N, ("a",), ("a",), cells_changed=1),
            )  # fmt: skip
        )
    return CleaningHistory(tuple(steps))


# --- Snapshot isolation --------------------------------------------------------------


def test_a_snapshot_preserves_values_dtypes_and_labels() -> None:
    data = frame().set_index(pd.Index(range(100, 100 + N), name="row"))
    data.columns.name = "fields"
    snapshot = make_snapshot(data)
    pd.testing.assert_frame_equal(snapshot, data)
    assert snapshot.index.name == "row" and snapshot.columns.name == "fields"
    assert is_noop(data, snapshot)


def test_later_writes_to_the_source_never_reach_the_snapshot() -> None:
    data = frame()
    snapshot = make_snapshot(data)
    data.loc[0, "amount"] = -1.0
    data.iloc[1, 1] = -1
    data["city"] = "changed"
    data.index.name = "renamed"
    data.columns.name = "renamed"
    assert snapshot.loc[0, "amount"] == 0.0 and snapshot.iloc[1, 1] == 1
    assert snapshot["city"].iloc[0] == "c0"
    assert snapshot.index.name is None and snapshot.columns.name is None


def test_an_external_numpy_array_cannot_change_a_snapshot() -> None:
    external = np.arange(5, dtype=float)
    data = pd.Series(external, copy=False).to_frame("x")
    external[0] = 99.0
    assert data.loc[0, "x"] == 99.0  # the producer still holds a writable reference
    snapshot = make_snapshot(data)
    external[1] = 77.0
    assert snapshot["x"].tolist() == [99.0, 1.0, 2.0, 3.0, 4.0]


def test_callers_receive_detached_copies() -> None:
    snapshot = make_snapshot(frame())
    copy = detached(snapshot)
    copy.loc[0, "amount"] = -5.0
    copy.index.name = "x"
    copy.attrs["note"] = "x"
    assert snapshot.loc[0, "amount"] == 0.0
    assert snapshot.index.name is None and "note" not in snapshot.attrs
    view = snapshot["amount"].to_numpy()
    assert not view.flags.writeable
    with pytest.raises(ValueError):
        view[0] = 1.0


def test_attrs_are_deep_copied() -> None:
    data = frame()
    data.attrs["meta"] = {"source": "file"}
    snapshot = make_snapshot(data)
    data.attrs["meta"]["source"] = "changed"
    assert snapshot.attrs["meta"]["source"] == "file"


def test_buffers_owned_by_the_history_are_shared_and_others_copied() -> None:
    first = make_snapshot(frame())
    shared = make_snapshot(first, shared_with=[first])
    assert identifiable(shared) >= identifiable(first) - {
        k for k in identifiable(first) if k[0] == "index"
    }
    unowned = make_snapshot(first)  # not declared as owned: NumPy buffers are copied
    numpy_first = {k for k in identifiable(first) if k[0] == "numpy"}
    numpy_unowned = {k for k in identifiable(unowned) if k[0] == "numpy"}
    assert numpy_first and not (numpy_first & numpy_unowned)
    arrow_first = {k for k in identifiable(first) if k[0] == "arrow"}
    assert arrow_first <= identifiable(unowned)  # Arrow buffers are immutable: always shared


def test_object_columns_with_immutable_values_are_supported() -> None:
    values = [1, "x", 2.5, None, True, dt.date(2025, 1, 1), (1, "a"), frozenset({1}), np.int64(3)]
    data = pd.DataFrame({"mixed": pd.Series(values, dtype=object)})
    snapshot = make_snapshot(data)
    assert is_noop(data, snapshot)
    assert snapshot["mixed"].iloc[1] is data["mixed"].iloc[1]  # immutable objects are shared
    data.iloc[0, 0] = "changed"
    assert snapshot["mixed"].iloc[0] == 1  # the pointer array is the snapshot's own


@pytest.mark.parametrize(
    "value",
    [[1, 2], {"a": 1}, {1, 2}, bytearray(b"x"), np.array([1, 2]), (1, [2]), object()],
)
def test_mutable_objects_are_rejected(value) -> None:
    data = pd.DataFrame({"a": pd.Series(["ok", value], dtype=object)})
    with pytest.raises(SnapshotDataError, match='Column "a" holds a value of type') as error:
        make_snapshot(data)
    assert isinstance(error.value, CleaningError)


def test_other_storage_is_copied_and_preserved() -> None:
    data = pd.DataFrame(
        {
            "nullable": pd.array([1, None, 3], dtype="Int64"),
            "zoned": pd.to_datetime(["2025-01-01", None, "2025-01-03"]).tz_localize("UTC"),
            "category": pd.Categorical(["a", "b", "a"]),
        }
    )
    snapshot = make_snapshot(data)
    pd.testing.assert_frame_equal(snapshot, data)
    data.loc[0, "nullable"] = 99
    assert snapshot.loc[0, "nullable"] == 1


def test_duplicate_column_labels_and_repeated_snapshots() -> None:
    data = pd.DataFrame([[1, 2, 3], [4, 5, 6]], columns=["a", "a", "b"])
    first = make_snapshot(data)
    second = make_snapshot(first, shared_with=[first])
    third = make_snapshot(second, shared_with=[first, second])
    for snapshot in (first, second, third):
        assert list(snapshot.columns) == ["a", "a", "b"]
        assert is_noop(data, snapshot)


def test_snapshots_only_accept_dataframes() -> None:
    with pytest.raises(TypeError):
        make_snapshot([[1]])


# --- Retained memory -----------------------------------------------------------------


def test_columns_of_one_block_and_views_count_once() -> None:
    block = pd.DataFrame(np.zeros((N, 4)), columns=list("abcd"))  # one 2-D allocation
    numpy_keys = [key for key in frame_allocations(block) if key[0] == "numpy"]
    assert len(numpy_keys) == 1 and numpy_keys[0][2] == N * 4 * 8
    view = block.copy(deep=False)
    assert identifiable(view) == identifiable(block)


def test_history_identical_to_original_retains_almost_nothing() -> None:
    original = make_snapshot(frame())
    repeat = make_snapshot(original, shared_with=[original])
    again = make_snapshot(repeat, shared_with=[original, repeat])
    estimate = estimate_retained(
        history(original, repeat, again, make_snapshot(again, shared_with=[original]))
    )
    assert estimate.retained_bytes < 2_000  # only conservatively counted column labels
    assert estimate.retained_bytes == estimate.uncertain_bytes


def test_a_replaced_column_is_counted_once_and_shared_columns_not_at_all() -> None:
    original = make_snapshot(frame())
    changed = original.assign(amount=original["amount"] * 2)
    step = make_snapshot(changed, shared_with=[original])
    current = make_snapshot(original.assign(count=original["count"] + 1), shared_with=[original])
    estimate = estimate_retained(history(original, step, current))
    certain = estimate.retained_bytes - estimate.uncertain_bytes
    assert certain == N * 8  # only the step's own amount column
    shared_by_current = make_snapshot(step.assign(count=0), shared_with=[original, step])
    shared = estimate_retained(history(original, step, shared_by_current))
    assert shared.retained_bytes == shared.uncertain_bytes  # kept alive by current anyway
    two_steps = estimate_retained(history(original, step, step.copy(deep=False), current))
    assert two_steps.retained_bytes - two_steps.uncertain_bytes == N * 8  # shared: once


def test_row_filtering_retains_the_filtered_data() -> None:
    original = make_snapshot(frame())
    filtered = make_snapshot(original[original["count"] % 2 == 0], shared_with=[original])
    current = make_snapshot(original.iloc[:10], shared_with=[original])
    estimate = estimate_retained(history(original, filtered, current))
    half = N // 2
    numeric = half * 8 * 2  # amount and count of the kept rows
    assert estimate.retained_bytes - estimate.uncertain_bytes >= numeric


def test_released_and_discarded_snapshots_are_no_longer_counted() -> None:
    original = make_snapshot(frame())
    step = make_snapshot(original.assign(amount=-original["amount"]), shared_with=[original])
    current = make_snapshot(step.assign(count=0), shared_with=[original, step])
    kept = retained_bytes(history(original, step, current))
    released = retained_bytes(history(original, None, current))
    discarded = retained_bytes(history(original, current))
    assert kept > released and released == discarded
    assert released < 2_000


def test_the_current_and_original_data_are_never_counted() -> None:
    original = make_snapshot(frame())
    current = make_snapshot(original.assign(amount=1.0), shared_with=[original])
    assert retained_bytes(history(original)) == 0
    assert retained_bytes(history(original, current)) == 0  # no historical step


def test_unidentifiable_storage_is_counted_conservatively_every_time() -> None:
    nullable = pd.DataFrame({"n": pd.array(range(N), dtype="Int64")})
    original = make_snapshot(nullable)
    step = make_snapshot(original, shared_with=[original])
    same = step.copy(deep=False)  # shares memory with step, but cannot be identified
    current = make_snapshot(nullable.assign(n=0), shared_with=[original])
    estimate = estimate_retained(history(original, step, same, current))
    size = int(step["n"].memory_usage(deep=True, index=False))
    assert estimate.uncertain_bytes >= 2 * size  # counted for both steps: errs high
    assert estimate.retained_bytes >= estimate.uncertain_bytes


def test_object_values_shared_between_snapshots_count_once() -> None:
    words = [f"word-{i}" * 10 for i in range(200)]
    data = pd.DataFrame({"w": pd.Series(words, dtype=object)})
    original = make_snapshot(data)
    same_objects = pd.DataFrame({"w": pd.Series(list(original["w"]), dtype=object)})
    step = make_snapshot(same_objects, shared_with=[original])  # new pointers, same objects
    assert step["w"].iloc[0] is original["w"].iloc[0]
    current = make_snapshot(original.assign(w="x"), shared_with=[original])
    estimate = estimate_retained(history(original, step, current))
    certain = estimate.retained_bytes - estimate.uncertain_bytes
    assert certain == 200 * 8  # only the step's own pointer array; strings are shared


def test_index_storage_is_counted() -> None:
    indexed = frame().set_index(pd.Index([f"r{i}" for i in range(N)], dtype=object))
    assert any(key[0] == "object" for key in frame_allocations(indexed))
    assert not any(key[0] == "object" for key in frame_allocations(frame()))  # RangeIndex


def test_numpy_allocation_requires_stable_views(monkeypatch) -> None:
    series = pd.Series([1.0, 2.0])
    calls = iter([np.array([1.0, 2.0]), np.array([1.0, 2.0])])  # two separate copies
    monkeypatch.setattr(pd.Series, "to_numpy", lambda self, copy=False: next(calls))
    assert sn._numpy_allocation(series) is None  # not identifiable: conservative path


# --- No-op detection -----------------------------------------------------------------


def test_identical_frames_are_a_no_op() -> None:
    data = frame()
    data.loc[3, "amount"] = np.nan
    assert is_noop(data, data.copy(deep=True))


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.assign(amount=d["amount"] + 1),
        lambda d: d.assign(amount=d["amount"].where(d.index != 0)),  # value -> missing
        lambda d: d.assign(count=d["count"].astype(float)),  # dtype only
        lambda d: d.assign(city=d["city"].astype(object)),  # Arrow text -> object text
        lambda d: d.iloc[::-1],  # row order
        lambda d: d.iloc[::-1].reset_index(drop=True),  # same labels, other row order
        lambda d: d.set_axis(range(1, N + 1)),  # row labels
        lambda d: d[["count", "amount", "city"]],  # column order
        lambda d: d.rename(columns={"amount": "value"}),  # column label
        lambda d: d.rename_axis("row"),  # index name
        lambda d: d.rename_axis(columns="fields"),  # column-index name
        lambda d: d.iloc[:-1],  # shape
        lambda d: d.drop(columns="city"),
    ],
)
def test_changes_are_never_a_no_op(change) -> None:
    data = frame()
    assert not is_noop(data, change(data.copy()))


def test_missing_values_compare_by_kind_and_position() -> None:
    floats = pd.DataFrame({"a": [1.0, np.nan]})
    assert is_noop(floats, floats.copy())
    assert not is_noop(floats, pd.DataFrame({"a": [np.nan, 1.0]}))
    objects = pd.DataFrame({"a": pd.Series([None, "x"], dtype=object)})
    nan_object = pd.DataFrame({"a": pd.Series([np.nan, "x"], dtype=object)})
    assert is_noop(objects, objects.copy())
    assert not is_noop(objects, nan_object)  # a different missing value is a change


@pytest.mark.parametrize("other", [1.0, True, "1", np.int64(1)])
def test_mixed_columns_compare_types_exactly(other) -> None:
    before = pd.DataFrame({"m": pd.Series([1, "x"], dtype=object)})
    after = pd.DataFrame({"m": pd.Series([other, "x"], dtype=object)})
    assert not is_noop(before, after)


def test_duplicate_labels_compare_by_position() -> None:
    data = pd.DataFrame([[1, 2], [3, 4]], columns=["a", "a"])
    swapped = pd.DataFrame([[2, 1], [4, 3]], columns=["a", "a"])
    assert is_noop(data, data.copy())
    assert not is_noop(data, swapped)


def test_no_op_detection_needs_dataframes() -> None:
    with pytest.raises(TypeError):
        is_noop(frame(), [[1]])


def test_only_real_arrow_storage_is_identified_as_arrow() -> None:
    masked = pd.Series(pd.array([1, None], dtype="Int64"))
    assert hasattr(masked.array, "__arrow_array__")  # convertible, but not stored as Arrow
    assert not sn._is_arrow(masked)
    assert sn._is_arrow(pd.Series(["a", None], dtype="str"))
    assert sn._is_arrow(pd.Series([1, 2], dtype="int64[pyarrow]"))


def test_unstable_arrow_buffers_are_not_identified(monkeypatch) -> None:
    text = pd.Series(["a", "b"], dtype="str")
    reads = iter([[(("arrow", 1, 8), 8)], [(("arrow", 2, 8), 8)]])
    monkeypatch.setattr(sn, "_arrow_buffers", lambda values: next(reads))
    assert sn._arrow_allocations(text) is None


def test_object_text_columns_keep_the_object_dtype() -> None:
    data = pd.DataFrame({"w": pd.Series(["a", "b", None], dtype=object)}, index=[7, 7, 8])
    snapshot = make_snapshot(data)
    assert snapshot["w"].dtype == object
    assert list(snapshot.index) == [7, 7, 8]
    assert is_noop(data, snapshot)


def test_a_strided_row_selection_shares_the_original_buffer() -> None:
    original = make_snapshot(frame())
    every_other = make_snapshot(original.iloc[::2], shared_with=[original])
    current = make_snapshot(original.iloc[:10], shared_with=[original])
    estimate = estimate_retained(history(original, every_other, current))
    numeric = {k for k in identifiable(every_other) if k[0] == "numpy"}
    assert numeric <= identifiable(original)  # a view: the original allocation, not a copy
    assert estimate.retained_bytes - estimate.uncertain_bytes < N * 8


def test_snapshots_never_share_label_objects_with_their_source() -> None:
    data = frame()
    snapshot = make_snapshot(data)
    assert snapshot.index is not data.index and snapshot.columns is not data.columns
    copy = detached(snapshot)
    assert copy.index is not snapshot.index and copy.columns is not snapshot.columns


# --- Nested immutable objects in object columns ----------------------------------------

BIG = 50_000


def objects_frame(values: list) -> pd.DataFrame:
    return pd.DataFrame({"o": pd.Series(values, dtype=object)})


def certain_retained(*frames: pd.DataFrame) -> int:
    estimate = estimate_retained(history(*frames))
    return estimate.retained_bytes - estimate.uncertain_bytes


def retained_with(step_values: list) -> int:
    """Certain bytes retained by one historical step holding ``step_values``."""
    original = make_snapshot(objects_frame(["a"] * len(step_values)))
    step = make_snapshot(objects_frame(step_values), shared_with=[original])
    current = make_snapshot(objects_frame(["c"] * len(step_values)), shared_with=[original])
    return certain_retained(original, step, current)


def test_tuples_containing_large_strings_are_counted() -> None:
    texts = [f"{i}" + "x" * BIG for i in range(4)]
    retained = retained_with([(text,) for text in texts])
    assert retained >= 4 * BIG  # the strings, not only the 48-byte tuples


def test_nested_tuples_and_frozensets_are_counted() -> None:
    nested = ((("n" * BIG,),),)
    frozen = frozenset({"f" * BIG, ("t" * BIG, 1)})
    assert retained_with([nested]) >= BIG
    assert retained_with([frozen]) >= 2 * BIG


def test_fraction_contents_are_counted() -> None:
    from fractions import Fraction

    huge = Fraction(10**20_000, 7)
    assert sys.getsizeof(huge) < 100  # getsizeof alone would miss the numerator
    assert retained_with([huge]) >= sys.getsizeof(huge.numerator)


def test_repeated_references_count_once() -> None:
    shared = ("r" * BIG,)
    once = retained_with([shared])
    many = retained_with([shared] * 100)
    pointer_arrays = 99 * 8  # the longer cell array of the step itself
    assert many - once == pointer_arrays


def test_objects_shared_with_original_or_current_are_not_retained() -> None:
    texts = [("s" * BIG + str(i),) for i in range(3)]
    original = make_snapshot(objects_frame(texts))
    reordered = make_snapshot(objects_frame(list(reversed(texts))), shared_with=[original])
    current = make_snapshot(objects_frame(["c"] * 3), shared_with=[original])
    assert certain_retained(original, reordered, current) == 3 * 8  # pointers only


def test_objects_shared_between_historical_snapshots_count_once() -> None:
    texts = [("h" * BIG + str(i),) for i in range(3)]
    original = make_snapshot(objects_frame(["a"] * 3))
    first = make_snapshot(objects_frame(texts), shared_with=[original])
    second = make_snapshot(objects_frame(list(reversed(texts))), shared_with=[original, first])
    current = make_snapshot(objects_frame(["c"] * 3), shared_with=[original])
    one = certain_retained(original, first, current)
    both = certain_retained(original, first, second, current)
    assert both - one == 3 * 8  # the second step adds only its own pointer array


def test_large_nested_structures_are_counted_in_full() -> None:
    many = tuple(f"item-{i}" for i in range(10_000))
    expected = sum(sys.getsizeof(item) for item in many) + sys.getsizeof(many)
    assert retained_with([many]) >= expected


def test_nesting_depth_is_bounded_without_recursion_errors() -> None:
    allowed = "leaf"
    for _ in range(sn.MAX_NESTING_DEPTH):
        allowed = (allowed,)
    make_snapshot(objects_frame([allowed]))  # exactly at the limit: accepted
    too_deep = "leaf"
    for _ in range(5_000):  # far beyond Python's recursion limit
        too_deep = (too_deep,)
    with pytest.raises(SnapshotDataError, match="nested more than"):
        make_snapshot(objects_frame([too_deep]))
    assert sn.is_immutable_value(too_deep) is False


def test_the_number_of_nested_objects_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(sn, "MAX_NESTED_OBJECTS", 50)
    make_snapshot(objects_frame([tuple(range(50))]))
    with pytest.raises(SnapshotDataError, match="more than 50 nested values"):
        make_snapshot(objects_frame([tuple(range(30)), tuple(range(30, 60))]))


@pytest.mark.parametrize(
    "value",
    [(("a", [1]),), ("ok", ("deeper", {"k": 1})), ("t", ("u", bytearray(b"x")))],
)
def test_mutable_objects_nested_in_immutable_ones_remain_rejected(value) -> None:
    with pytest.raises(SnapshotDataError, match="can be changed in place"):
        make_snapshot(objects_frame([value]))
    assert sn.is_immutable_value(value) is False


def test_accounting_never_fails_on_frames_that_were_not_checked() -> None:
    unchecked = objects_frame([("ok",), [1, 2]])  # never stored as a snapshot
    keys = frame_allocations(unchecked)
    assert any(key[0] == "unknown" for key in keys)  # conservative fallback, no error


def test_repeated_references_are_traversed_once(monkeypatch) -> None:
    monkeypatch.setattr(sn, "MAX_NESTED_OBJECTS", 50)
    shared = tuple(range(40))  # 40 nested values, referenced from 1,000 cells
    make_snapshot(objects_frame([shared] * 1_000))  # within the budget: visited once
