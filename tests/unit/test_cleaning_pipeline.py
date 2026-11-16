"""The pure cleaning pipeline (core/cleaning/pipeline.py)."""

import random
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from core.cleaning import pipeline as pl
from core.cleaning.history import append_step, start_history
from core.cleaning.pipeline import (
    build_preview,
    fingerprint,
    preview_samples,
    recompute_for_apply,
    run_operation,
    verify_result,
)
from core.cleaning.snapshots import estimate_retained, frame_allocations, make_snapshot
from core.common.cleaning_types import (
    PREVIEW_SAMPLE_ROWS,
    ChangeSummary,
    CleaningPreview,
    OperationResult,
)
from core.common.exceptions import (
    CleaningError,
    CleaningOperationError,
    FingerprintError,
    PreviewMismatchError,
    SnapshotDataError,
)

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
N = 200


def frame(rows: int = N) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "amount": np.arange(rows, dtype=float),
            "count": np.arange(rows, dtype=np.int64),
            "city": pd.array([f"c{i % 7}" for i in range(rows)], dtype="str"),
            "code": pd.array([i % 3 or None for i in range(rows)], dtype="Int64"),
        },
        index=pd.Index([f"r{i}" for i in range(rows)], name="row"),
    )


def stored(rows: int = N) -> pd.DataFrame:
    return make_snapshot(frame(rows))


def summarize(before: pd.DataFrame, after: pd.DataFrame, cells: int = 0) -> ChangeSummary:
    return ChangeSummary(
        len(before),
        len(after),
        tuple(map(str, before.columns)),
        tuple(map(str, after.columns)),
        cells_changed=cells,
    )


class Op:
    """A test-only operation built from a function of the input data."""

    operation_type = "test"

    def __init__(self, transform, columns=(), cells=None, params=None) -> None:
        self.transform = transform
        self.columns = tuple(columns)
        self.cells = cells
        self.params = params or {}

    def describe(self) -> str:
        return "Test operation"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        after = self.transform(data)
        cells = self.cells if self.cells is not None else 0
        return OperationResult(after, summarize(data, after, cells), self.params)


def add_one(rows=None) -> Op:
    def transform(data):
        amount = data["amount"].copy()
        target = amount.index if rows is None else amount.index[rows]
        amount[target] = amount[target] + 1
        return data.assign(amount=amount)

    return Op(transform, ("amount",), cells=N if rows is None else len(rows))


def preview(op: Op, data: pd.DataFrame) -> CleaningPreview:
    return build_preview(
        op, data, dataset_id="d1", base_version=3, base_step_id="s2", created_at=NOW
    )


# --- Isolation -----------------------------------------------------------------------


def test_operations_never_receive_the_stored_frame() -> None:
    data = stored()
    seen = []
    run_operation(Op(lambda d: seen.append(d) or d.copy()), data)
    assert seen[0] is not data
    assert seen[0].index is not data.index and seen[0].columns is not data.columns


def test_pandas_writes_in_operations_do_not_reach_stored_data() -> None:
    data = stored()
    expected = data.copy(deep=True)

    def mutate(d):
        d.loc["r0", "amount"] = -1.0
        d["count"] = 0
        d.iloc[1, 2] = "changed"
        d.index.name = "renamed"
        d.attrs["touched"] = True
        return d

    run_operation(Op(mutate, cells=3), data)
    pd.testing.assert_frame_equal(data, expected)
    assert data.attrs == {}


def test_forced_numpy_writes_do_not_reach_stored_data() -> None:
    data = stored()
    expected = data.copy(deep=True)

    def force(d):
        for name in ("amount", "count"):
            values = d[name].to_numpy()
            values.setflags(write=True)  # bypasses Copy-on-Write
            values[:] = -7
        d["amount"].array._ndarray[0] = -9  # private access
        return d.copy()

    run = run_operation(Op(force, cells=2 * N), data)
    pd.testing.assert_frame_equal(data, expected)
    assert run.result.data["count"].iloc[0] == -7
    # A changed working copy is never pointed back at the stored memory.
    assert not np.shares_memory(run.result.data["count"].to_numpy(), data["count"].to_numpy())


def test_forced_writes_to_returned_working_columns_are_kept_in_the_result() -> None:
    data = stored()

    def force_in_place(d):
        values = d["count"].to_numpy()
        values.setflags(write=True)
        values[0] = -7
        return d  # the working frame itself, sharing the written memory

    run = run_operation(Op(force_in_place, cells=1), data)
    assert run.result.data["count"].iloc[0] == -7  # not replaced by the stored column
    assert data["count"].iloc[0] == 0
    assert run.changes_data


def test_unchanged_columns_share_memory_with_the_stored_data() -> None:
    data = stored()
    run = run_operation(add_one(), data)
    result = run.result.data
    assert np.shares_memory(result["count"].to_numpy(), data["count"].to_numpy())
    assert not np.shares_memory(result["amount"].to_numpy(), data["amount"].to_numpy())
    history = start_history(data, applied_at=NOW)
    history = append_step(history, add_one(), run.result, version=2, applied_at=NOW)
    shared = set(frame_allocations(history.current.snapshot)) & set(frame_allocations(data))
    assert any(key[0] == "numpy" for key in shared)
    assert estimate_retained(history).retained_bytes == 0  # only Original and current


def test_result_mutations_after_running_do_not_reach_stored_data() -> None:
    data = stored()
    expected = data.copy(deep=True)
    result = run_operation(add_one(), data).result.data
    assert np.shares_memory(result["count"].to_numpy(), data["count"].to_numpy())
    result.loc["r0", "count"] = 5  # Copy-on-Write copies the shared column first
    result["amount"] = 0.0
    with pytest.raises(ValueError, match="read-only"):
        result["count"].to_numpy()[1] = 5
    pd.testing.assert_frame_equal(data, expected)


def test_the_input_is_never_modified_by_previews() -> None:
    data = stored()
    expected = data.copy(deep=True)
    preview(add_one([0, 1]), data)
    pd.testing.assert_frame_equal(data, expected)


# --- Invalid results and failures ----------------------------------------------------


class Returns:
    operation_type = "returns"
    columns = ()

    def __init__(self, value) -> None:
        self.value = value

    def describe(self) -> str:
        return "Return a fixed value"

    def apply(self, data):
        return self.value(data) if callable(self.value) else self.value


@pytest.mark.parametrize("value", [None, "text", lambda d: d])
def test_results_must_be_operation_results(value) -> None:
    with pytest.raises(CleaningOperationError, match="not an OperationResult"):
        run_operation(Returns(value), stored())


def test_results_must_be_structurally_consistent_with_the_input() -> None:
    other = frame(10)
    wrong = OperationResult(other, summarize(other, other))
    with pytest.raises(CleaningOperationError, match="structurally inconsistent") as caught:
        run_operation(Returns(wrong), stored())
    assert isinstance(caught.value.__cause__, ValueError)


def test_results_holding_mutable_values_are_rejected() -> None:
    def lists(d):
        return d.assign(city=pd.Series([[1]] * len(d), index=d.index, dtype=object))

    with pytest.raises(SnapshotDataError, match="list"):
        run_operation(Op(lists, cells=N), stored())


def test_summaries_reporting_changes_that_did_not_happen_are_rejected() -> None:
    with pytest.raises(CleaningOperationError, match="reported changes"):
        run_operation(Op(lambda d: d.copy(), cells=5), stored())


def test_operation_failures_are_wrapped_with_their_diagnostics() -> None:
    def fail(d):
        raise KeyError("missing_column")

    with pytest.raises(CleaningOperationError) as caught:
        run_operation(Op(fail), stored())
    message = str(caught.value)
    assert "Test operation" in message and "KeyError" in message and "missing_column" in message
    assert isinstance(caught.value.__cause__, KeyError)  # traceback kept


def test_cleaning_errors_raised_on_purpose_pass_through() -> None:
    def refuse(d):
        raise CleaningOperationError("Column amount holds no numbers.")

    with pytest.raises(CleaningOperationError, match="^Column amount holds no numbers.$"):
        run_operation(Op(refuse), stored())


def test_memory_errors_are_not_hidden() -> None:
    def exhaust(d):
        raise MemoryError

    with pytest.raises(MemoryError):
        run_operation(Op(exhaust), stored())


def test_a_failing_description_does_not_hide_the_failure() -> None:
    class Broken(Op):
        def describe(self) -> str:
            raise RuntimeError("no description")

    with pytest.raises(CleaningOperationError, match="ZeroDivisionError"):
        run_operation(Broken(lambda d: 1 / 0), stored())


def test_arguments_are_checked() -> None:
    with pytest.raises(TypeError, match="CleaningOperation"):
        run_operation(object(), stored())
    with pytest.raises(TypeError, match="DataFrame"):
        run_operation(add_one(), [[1]])


# --- Previews ------------------------------------------------------------------------


def test_previews_record_their_base_operation_and_result() -> None:
    op = add_one([3, 4])
    op.params = {"delta": 1}
    data = stored()
    built = preview(op, data)
    assert built.is_based_on("d1", 3, "s2") and built.created_at == NOW
    assert built.operation is op
    assert built.summary.cells_changed == 2
    assert built.resolved_params["delta"] == 1
    assert built.changes_data
    expected = run_operation(op, data).result.data
    assert built.matches_result(fingerprint(expected))


def test_previews_hold_bounded_samples_not_the_result() -> None:
    built = preview(add_one(), stored(1_000))
    assert len(built.sample_before) == len(built.sample_after) == PREVIEW_SAMPLE_ROWS
    for name in vars(built):
        value = getattr(built, name)
        assert not isinstance(value, pd.DataFrame) or len(value) <= PREVIEW_SAMPLE_ROWS


def test_samples_show_changed_rows_with_their_labels_and_columns() -> None:
    built = preview(add_one([150, 190]), stored())
    assert list(built.sample_before.index) == ["r150", "r190"]
    assert list(built.sample_after.index) == ["r150", "r190"]
    assert list(built.sample_after.columns) == ["amount", "count", "city", "code"]
    assert list(built.sample_after["amount"]) == [151.0, 191.0]
    assert built.sample_before.index.name == "row"


def test_samples_show_removed_rows_only_before() -> None:
    def drop(d):
        return d.drop(index=["r5", "r9"])

    built = preview(Op(drop), stored())
    assert list(built.sample_before.index) == ["r5", "r9"]
    assert built.sample_after.empty and list(built.sample_after.columns) == list(stored().columns)


def test_samples_with_reordered_rows_match_by_label() -> None:
    def reverse_and_change(d):
        out = d.iloc[::-1].copy()
        out.loc["r2", "city"] = "changed"
        return out

    built = preview(Op(reverse_and_change, cells=1), stored())
    assert "r2" in built.sample_before.index
    assert built.sample_after.loc["r2", "city"] == "changed"


def test_samples_show_column_removal_renaming_and_type_changes() -> None:
    def reshape(d):
        return d.drop(columns="code").rename(columns={"city": "town"}).astype({"count": float})

    built = preview(Op(reshape), stored())
    assert built.changes_data
    assert list(built.sample_before.columns) == ["amount", "count", "city", "code"]
    assert list(built.sample_after.columns) == ["amount", "count", "town"]
    assert built.sample_after["count"].dtype == np.float64
    assert built.summary.columns_removed == ("city", "code")
    assert len(built.sample_before) == PREVIEW_SAMPLE_ROWS  # no row affected: first rows


def test_a_type_change_with_equal_values_is_a_change() -> None:
    built = preview(Op(lambda d: d.astype({"count": float})), stored())
    assert built.changes_data and not built.summary.has_changes


def test_samples_fall_back_to_positions_for_new_or_duplicate_labels() -> None:
    renumbered = preview(Op(lambda d: d.reset_index(drop=True).rename_axis("row")), stored())
    assert list(renumbered.sample_after.index) == list(range(PREVIEW_SAMPLE_ROWS))
    duplicated = stored().set_axis(["same"] * N, axis=0)
    before, after = preview_samples(duplicated, duplicated.iloc[:3], changes_data=True)
    assert len(before) == PREVIEW_SAMPLE_ROWS and len(after) == 3


def test_samples_are_independent_copies() -> None:
    data = stored()
    before, _ = preview_samples(data, data.iloc[:-1])
    before.iloc[0, 0] = -1.0
    assert data.iloc[0, 0] == 0.0


def test_sample_limit_is_validated() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        preview_samples(stored(), stored(), limit=0)
    before, after = preview_samples(stored(), stored(), changes_data=False, limit=3)
    assert len(before) == len(after) == 3


# --- No-ops --------------------------------------------------------------------------


def test_a_no_op_preview_says_it_changes_nothing() -> None:
    data = stored()
    built = preview(Op(lambda d: d.copy()), data)
    assert not built.changes_data
    assert built.result_fingerprint == fingerprint(data)
    assert len(built.sample_before) == len(built.sample_after) == PREVIEW_SAMPLE_ROWS
    assert not run_operation(add_one([]), data).changes_data


def test_previews_cannot_claim_a_no_op_that_reports_changes() -> None:
    summary = ChangeSummary(1, 0, ("a",), ("a",))
    with pytest.raises(ValueError, match="changes no data"):
        CleaningPreview("p", "d", 1, "s", add_one(), summary, "sha256:x", NOW, data_changed=False)


# --- Verification --------------------------------------------------------------------


def test_recomputing_a_deterministic_preview_verifies() -> None:
    data = stored()
    built = preview(add_one([1]), data)
    run = recompute_for_apply(built, data)
    assert run.changes_data and run.result.data.loc["r1", "amount"] == 2.0


def test_recomputing_on_other_data_of_the_same_shape_is_a_mismatch() -> None:
    data = stored()
    built = preview(add_one([1]), data)
    other = make_snapshot(data.assign(amount=data["amount"] * 2))
    with pytest.raises(PreviewMismatchError, match="different data"):
        recompute_for_apply(built, other)


def test_non_deterministic_operations_are_detected() -> None:
    generator = random.Random(7)

    def noisy(d):
        return d.assign(amount=[generator.random() for _ in range(len(d))])

    data = stored()
    built = preview(Op(noisy, ("amount",), cells=N), data)
    with pytest.raises(PreviewMismatchError):
        recompute_for_apply(built, data)


def test_a_different_summary_with_the_same_data_is_a_mismatch() -> None:
    data = stored()
    built = preview(add_one([1]), data)
    result = run_operation(add_one([1]), data).result
    relabelled = OperationResult(
        result.data,
        ChangeSummary(N, N, result.summary.columns_before, result.summary.columns_after, 3),
    )
    with pytest.raises(PreviewMismatchError, match="different changes"):
        verify_result(built, relabelled)
    verify_result(built, result)  # the true result passes


def test_mismatch_errors_are_cleaning_errors() -> None:
    assert issubclass(PreviewMismatchError, CleaningError)
    assert issubclass(FingerprintError, CleaningError)


# --- Fingerprints --------------------------------------------------------------------


def objects(*values) -> pd.DataFrame:
    return pd.DataFrame({"v": pd.Series(list(values), dtype=object)})


def distinct(*frames: pd.DataFrame) -> bool:
    return len({fingerprint(f) for f in frames}) == len(frames)


def test_fingerprints_are_stable_and_sha256() -> None:
    first, second = fingerprint(frame()), fingerprint(frame())
    assert first == second == fingerprint(make_snapshot(frame()))
    assert first.startswith("sha256:") and len(first) == len("sha256:") + 64


CROSS_PROCESS = """
import pandas as pd
from core.cleaning.pipeline import fingerprint
data = pd.DataFrame({"a": [1, 2], "b": pd.array(["x", None], dtype="str"),
                     "o": pd.Series([frozenset({"p", "q", "r"}), ("t", 1.5)], dtype=object)})
print(fingerprint(data))
"""


def test_fingerprints_do_not_depend_on_python_hash_seeds(project_root) -> None:
    import os
    import subprocess
    import sys

    outputs = set()
    for seed in ("1", "2"):  # each process imports pandas (about a second)
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(project_root)}
        run = subprocess.run(
            [sys.executable, "-c", CROSS_PROCESS],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        outputs.add(run.stdout.strip())
    assert len(outputs) == 1 and outputs.pop().startswith("sha256:")


def test_different_values_with_identical_shape_differ() -> None:
    data = frame()
    changed = data.copy()
    changed.loc["r199", "amount"] = 199.5
    assert distinct(data, changed)
    assert not changed.equals(data) and changed.shape == data.shape


@pytest.mark.parametrize(
    "values",
    [
        (1, 1.0, True, "1", np.int64(1), np.float64(1.0), Decimal("1"), Fraction(1), b"1"),
        (0, 0.0, -0.0, False, "", Decimal("0"), Decimal("0.0")),
        (date(2026, 1, 1), datetime(2026, 1, 1), pd.Timestamp("2026-01-01"), "2026-01-01"),
        (timedelta(1), pd.Timedelta(days=1), np.timedelta64(1, "D"), 86400),
        ((1, 2), (2, 1), ((1,), 2), frozenset({1, 2}), (1.0, 2)),
    ],
)
def test_mixed_python_types_are_distinguished(values) -> None:
    assert distinct(*(objects(value) for value in values))


def test_value_tags_separate_equal_payloads() -> None:
    import struct

    as_float = struct.unpack("<d", b"12345678")[0]  # packs to the text of an integer
    assert distinct(objects(as_float), objects(12345678), objects("12345678"))
    assert distinct(objects(b"abc"), objects("abc"))


def test_missing_value_representations_are_distinguished() -> None:
    markers = (None, float("nan"), pd.NA, pd.NaT, np.datetime64("NaT", "ns"), np.float64("nan"))
    assert distinct(*(objects(marker) for marker in markers))
    assert distinct(
        pd.DataFrame({"a": pd.array([1, None], dtype="Int64")}),
        pd.DataFrame({"a": [1.0, np.nan]}),
        pd.DataFrame({"a": pd.array([1.0, None], dtype="Float64")}),
    )
    assert distinct(
        pd.DataFrame({"s": pd.array(["", None], dtype="str")}),
        pd.DataFrame({"s": pd.array(["", ""], dtype="str")}),
        pd.DataFrame({"s": pd.array([None, ""], dtype="str")}),
    )


def test_nan_payloads_do_not_matter() -> None:
    quiet = np.array([np.nan])
    other = np.array([0x7FF8000000000001], dtype=np.int64).view(np.float64)
    assert np.isnan(other[0]) and quiet.tobytes() != other.tobytes()
    assert fingerprint(pd.DataFrame({"a": quiet})) == fingerprint(pd.DataFrame({"a": other}))


def test_text_boundaries_cannot_be_confused() -> None:
    assert distinct(
        objects("ab", "c"),
        objects("a", "bc"),
        pd.DataFrame({"v": pd.array(["ab", "c"], dtype="str")}),
        pd.DataFrame({"v": pd.array(["a", "bc"], dtype="str")}),
    )


def test_column_names_order_dtypes_and_duplicates_are_included() -> None:
    base = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    assert distinct(
        base,
        base.rename(columns={"a": "x"}),
        base[["b", "a"]],
        base.astype({"a": np.int32}),
        base.astype({"a": "Int64"}),
        base.set_axis(["a", "a"], axis=1),
        base.set_axis([1, "b"], axis=1),
        base.set_axis(["1", "b"], axis=1),
        base.rename_axis("cols", axis=1),
    )


def test_duplicate_column_labels_are_fingerprinted_by_position() -> None:
    left = pd.DataFrame([[1, 2]], columns=["a", "a"])
    right = pd.DataFrame([[2, 1]], columns=["a", "a"])
    assert distinct(left, right)


def test_row_labels_order_dtype_and_names_are_included() -> None:
    base = pd.DataFrame({"a": [1, 2, 3]})
    assert distinct(
        base,
        base.set_axis([2, 1, 0]),
        base.iloc[::-1],
        base.set_axis(["0", "1", "2"]),
        base.set_axis(pd.Index([0, 1, 2], dtype=np.int32)),
        base.rename_axis("row"),
        base.set_axis(pd.MultiIndex.from_arrays([[0, 0, 1], [0, 1, 0]])),
        base.set_axis(pd.MultiIndex.from_arrays([[0, 0, 1], [0, 1, 0]], names=["x", "y"])),
        base.set_axis(["x", "x", "y"]),
    )
    # A RangeIndex and an equal integer index are the same row labels.
    assert fingerprint(base) == fingerprint(base.set_axis(pd.Index([0, 1, 2])))


def test_datetime_units_and_time_zones_are_distinguished() -> None:
    naive = pd.DataFrame({"t": pd.to_datetime(["2026-01-01 10:00"])})
    utc = naive.assign(t=naive["t"].dt.tz_localize("UTC"))
    assert distinct(
        naive,
        naive.astype({"t": "datetime64[s]"}),
        utc,
        utc.assign(t=utc["t"].dt.tz_convert("Asia/Jerusalem")),  # same instant
        utc.assign(t=utc["t"].dt.tz_convert(timezone(timedelta(hours=2)))),
        utc.assign(t=utc["t"].dt.tz_convert(ZoneInfo("Etc/GMT-2"))),
    )
    instant = datetime(2026, 1, 1, 10, tzinfo=UTC)
    assert distinct(
        objects(instant),
        objects(instant.replace(tzinfo=None)),
        objects(instant.astimezone(ZoneInfo("Asia/Jerusalem"))),
        objects(instant.replace(tzinfo=ZoneInfo("UTC"))),
        objects(pd.Timestamp(instant)),
        objects(time(10)),
        objects(time(10, tzinfo=UTC)),
        objects(datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=ZoneInfo("America/New_York"))),
        objects(datetime(2026, 11, 1, 1, 30, fold=0, tzinfo=ZoneInfo("America/New_York"))),
    )


def test_supported_pandas_dtypes_are_fingerprinted() -> None:
    data = pd.DataFrame(
        {
            "b": pd.array([True, None], dtype="boolean"),
            "f": pd.array([1.5, None], dtype="Float64"),
            "c": pd.Categorical(["x", None], categories=["x", "y"]),
            "o": pd.Categorical(["x", "y"], ordered=True),
            "p": pd.period_range("2026-01", periods=2, freq="M"),
            "s": pd.array(["x", None], dtype="string"),
            "a": pd.array([1, None], dtype="int64[pyarrow]"),
            "m": pd.to_timedelta([1, 2], unit="s"),
            "z": [1 + 2j, complex("nan")],
        }
    )
    assert fingerprint(data) == fingerprint(data.copy(deep=True))
    recategorized = data.assign(c=pd.Categorical(["x", None], categories=["y", "x"]))
    assert distinct(data, recategorized, data.assign(o=data["o"].cat.as_unordered()))


@pytest.mark.parametrize(
    "unsupported",
    [
        pd.DataFrame({"i": pd.arrays.IntervalArray.from_breaks([0, 1, 2])}),
        pd.DataFrame({"s": pd.arrays.SparseArray([0, 1])}),
        objects([1, 2]),
        objects({"k": 1}),
        objects(object()),
        objects(type("Text", (str,), {})("subclass")),
    ],
)
def test_unsupported_data_is_rejected_explicitly(unsupported) -> None:
    with pytest.raises(FingerprintError, match="cannot verify"):
        fingerprint(unsupported)


def test_deep_nesting_is_rejected_without_recursion_errors() -> None:
    value = "leaf"
    for _ in range(pl.MAX_NESTING_DEPTH + 1):
        value = (value,)
    with pytest.raises(FingerprintError, match="nested"):
        fingerprint(objects(value))


def test_frozenset_order_does_not_matter() -> None:
    items = [f"item{i}" for i in range(50)]
    assert fingerprint(objects(frozenset(items))) == fingerprint(
        objects(frozenset(reversed(items)))
    )


def test_fingerprints_need_data_frames() -> None:
    with pytest.raises(TypeError):
        fingerprint(pd.Series([1]))


# --- Resolved settings ---------------------------------------------------------------


class Settings(Op):
    """Test operation: changes row r1 identically, but reports the next settings given."""

    def __init__(self, *params) -> None:
        super().__init__(add_one([1]).transform, ("amount",), cells=1)
        self.queue = list(params)

    def apply(self, data: pd.DataFrame) -> OperationResult:
        self.params = self.queue.pop(0)
        return super().apply(data)


def test_identical_data_with_different_settings_is_a_mismatch() -> None:
    data = stored()
    op = Settings({"mean": 1.5}, {"mean": 2.5})
    built = preview(op, data)
    with pytest.raises(PreviewMismatchError, match="different settings"):
        recompute_for_apply(built, data)


def test_equivalent_settings_verify() -> None:
    data = stored()
    first = {"mean": float("nan"), "by": ("a", 1), "nested": {"x": 1, "y": (None,)}}
    second = {"nested": {"y": (None,), "x": 1}, "by": ("a", 1), "mean": float("nan")}
    built = preview(Settings(first, second), data)  # key order and NaN identity differ
    assert recompute_for_apply(built, data).result.resolved_params["by"] == ("a", 1)


@pytest.mark.parametrize(
    ("previewed", "applied"),
    [
        (1, 1.0),
        (1, True),
        (0, False),
        (1.0, np.float64(1.0)),
        (1, Decimal("1")),
        ("1", 1),
        (None, float("nan")),
        (pd.NA, None),
        (pd.NaT, None),
        (("a", "b"), ("b", "a")),
        (("a",), {"0": "a"}),
        ((("a", "b"),), ("a", "b")),
        (((),), ()),
        ({"x": 1}, {"x": 1, "y": 2}),
        ({"x": {"y": 1}}, {"x": {"y": True}}),
        ({"x": ({"y": 1.0},)}, {"x": ({"y": 1},)}),
        (pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-01", tz="UTC")),
    ],
)
def test_settings_are_compared_by_type_and_structure(previewed, applied) -> None:
    assert pl.settings_digest({"v": previewed}) != pl.settings_digest({"v": applied})
    data = stored()
    built = preview(Settings({"v": previewed}, {"v": applied}), data)
    with pytest.raises(PreviewMismatchError, match="different settings"):
        recompute_for_apply(built, data)


def test_naive_equality_would_confuse_these_settings() -> None:
    assert {"v": 1} == {"v": True} and {"v": float("nan")} != {"v": float("nan")}
    assert pl.settings_digest({"v": 1}) != pl.settings_digest({"v": True})
    assert pl.settings_digest({"v": float("nan")}) == pl.settings_digest({"v": float("nan")})


def test_settings_are_frozen_deep_copies() -> None:
    nested = {"inner": {"k": 1}}
    run = run_operation(Op(add_one([1]).transform, cells=1, params=nested), stored())
    settings = run.result.resolved_params
    nested["inner"]["k"] = 99  # the operation's own objects change later
    nested["added"] = 1
    assert dict(settings) == {"inner": {"k": 1}}
    with pytest.raises(TypeError):
        settings["inner"]["k"] = 2  # read-only at every level


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([1, 2], "list, which can be changed in place"),
        ({1, 2}, "set, which can be changed in place"),
        (bytearray(b"x"), "bytearray, which can be changed in place"),
        (np.array([1]), "ndarray, which can be changed in place"),
        (pd.Series([1]), "Series, which can be changed in place"),
        ((1, [2]), "item 2 is a list"),
        ({"x": {"y": [1]}}, 'Setting "y" is a list'),
        (object(), "object"),
        ({1: "a"}, "not text"),
        (pd.Interval(0, 1), "Interval"),
    ],
)
def test_unsupported_settings_are_rejected(value, message) -> None:
    op = Op(add_one([1]).transform, cells=1, params={"v": value})
    with pytest.raises(CleaningOperationError, match="cannot be recorded") as caught:
        run_operation(op, stored())
    assert message in str(caught.value)
    assert isinstance(caught.value.__cause__, FingerprintError)


def test_deeply_nested_settings_are_rejected_without_recursion_errors() -> None:
    value: object = 1
    for _ in range(5_000):
        value = {"x": value}
    with pytest.raises(FingerprintError, match="nested"):
        pl.settings_digest({"v": value})


def test_settings_do_not_change_result_fingerprints() -> None:
    data = stored()
    with_settings = run_operation(Op(add_one([1]).transform, cells=1, params={"m": 1}), data)
    without = run_operation(add_one([1]), data)
    assert fingerprint(with_settings.result.data) == fingerprint(without.result.data)
