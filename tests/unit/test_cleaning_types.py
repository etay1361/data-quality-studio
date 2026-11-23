"""Cleaning contracts and errors (core/common/cleaning_types.py, core/common/exceptions.py)."""

import ast
import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from core.common import cleaning_types as ct
from core.common.cleaning_types import (
    DEFAULT_HISTORY_LIMITS,
    INITIAL_STEP_TYPE,
    PREVIEW_SAMPLE_ROWS,
    ChangeSummary,
    CleaningHistory,
    CleaningOperation,
    CleaningPreview,
    CleaningStep,
    HistoryLimits,
    OperationResult,
)
from core.common.exceptions import (
    CleaningError,
    CleaningLimitError,
    CleaningOperationError,
    PreviewMismatchError,
    StalePreviewError,
    StepNotFoundError,
    StepNotRestorableError,
    StudioError,
)

NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
DATA = pd.DataFrame({"a": [1, 2, 3], "b": ["x", None, "z"]})


def summary(**overrides) -> ChangeSummary:
    values = dict(rows_before=3, rows_after=3, columns_before=("a", "b"), columns_after=("a", "b"))
    return ChangeSummary(**{**values, **overrides})


def initial(version: int = 1) -> CleaningStep:
    return CleaningStep("s0", 0, INITIAL_STEP_TYPE, "Original data", version, NOW, DATA)


def applied(index: int, version: int, *, step_id: str | None = None, snapshot=DATA, **kw):
    return CleaningStep(
        step_id or f"s{index}",
        index,
        "fill_missing",
        "Fill missing values in b",
        version,
        NOW,
        snapshot,
        columns=("b",),
        summary=summary(cells_changed=1),
        **kw,
    )


class UpperCase:
    """A minimal operation satisfying the protocol (contracts only, no execution)."""

    operation_type = "upper_case"
    columns = ("b",)

    def describe(self) -> str:
        return "Upper-case b"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        result = data.assign(b=data["b"].str.upper())
        return OperationResult(result, summary(cells_changed=2))


def preview(**overrides) -> CleaningPreview:
    values = dict(
        preview_id="p1",
        dataset_id="d1",
        base_version=3,
        base_step_id="s2",
        operation=UpperCase(),
        summary=summary(cells_changed=2),
        result_fingerprint="abc123",
        created_at=NOW,
    )
    return CleaningPreview(**{**values, **overrides})


# --- ChangeSummary -------------------------------------------------------------------


def test_change_summary_derives_removed_and_added_columns_and_rows() -> None:
    change = ChangeSummary(
        10, 7, ("a", "b", "c"), ("a", "c", "d"), cells_changed=4, cells_set_missing=2
    )
    assert change.rows_removed == 3
    assert change.columns_removed == ("b",)
    assert change.columns_added == ("d",)
    assert change.has_changes


def test_a_summary_without_changes_reports_none() -> None:
    assert not summary().has_changes
    assert summary(cells_changed=1).has_changes
    assert summary(rows_after=2).has_changes
    assert summary(columns_after=("b", "a")).has_changes  # reordering is a change


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"rows_before": -1}, "rows_before"),
        ({"rows_after": 1.5}, "rows_after"),
        ({"cells_changed": True}, "cells_changed"),
        ({"cells_set_missing": 2, "cells_changed": 1}, "cannot exceed"),
        ({"columns_before": "ab"}, "not a single string"),
        ({"columns_after": ("a", 2)}, "as text"),
    ],
)
def test_change_summary_rejects_invalid_values(overrides, error) -> None:
    with pytest.raises((ValueError, TypeError), match=error):
        summary(**overrides)


def test_change_summary_is_immutable_and_comparable() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        summary().rows_after = 1
    assert summary(columns_before=["a", "b"]) == summary()  # lists are frozen to tuples


# --- OperationResult and the operation protocol ---------------------------------------


def test_operation_result_must_describe_its_data() -> None:
    result = OperationResult(DATA, summary(), {"fill": 0})
    assert result.resolved_params["fill"] == 0
    with pytest.raises(TypeError):
        result.resolved_params["fill"] = 1  # read-only
    with pytest.raises(ValueError, match="rows_after"):
        OperationResult(DATA, summary(rows_after=2))
    with pytest.raises(ValueError, match="columns_after"):
        OperationResult(DATA, summary(columns_after=("b", "a")))
    with pytest.raises(TypeError, match="DataFrame"):
        OperationResult([[1]], summary())
    with pytest.raises(TypeError, match="ChangeSummary"):
        OperationResult(DATA, {"rows_after": 3})


def test_resolved_params_are_copied_not_shared() -> None:
    params = {"fill": 0}
    result = OperationResult(DATA, summary(), params)
    params["fill"] = 99
    assert result.resolved_params["fill"] == 0


def test_operations_are_recognized_by_the_protocol_only() -> None:
    assert isinstance(UpperCase(), CleaningOperation)

    class Incomplete:
        operation_type = "x"
        columns = ()

    assert not isinstance(Incomplete(), CleaningOperation)


# --- CleaningStep --------------------------------------------------------------------


def test_initial_and_applied_steps() -> None:
    first = initial()
    assert first.is_initial and first.is_restorable and first.summary is None
    second = applied(1, 2, resolved_params={"value": "x"})
    assert not second.is_initial and second.is_restorable
    assert second.resolved_params["value"] == "x"


def test_a_released_step_keeps_its_metadata_but_is_not_restorable() -> None:
    released = applied(1, 2, snapshot=None)
    assert not released.is_restorable
    assert released.description == "Fill missing values in b"
    assert released.summary.cells_changed == 1
    assert not hasattr(released, "retained_bytes")  # memory is estimated, not stored


@pytest.mark.parametrize(
    ("build", "error"),
    [
        (lambda: CleaningStep("", 0, INITIAL_STEP_TYPE, "x", 1, NOW, DATA), "step_id"),
        (lambda: CleaningStep("s", 1, INITIAL_STEP_TYPE, "x", 1, NOW, DATA), "index 0"),
        (lambda: CleaningStep("s", 0, INITIAL_STEP_TYPE, "x", 1, NOW, None), "keeps its snapshot"),
        (
            lambda: CleaningStep("s", 0, INITIAL_STEP_TYPE, "x", 1, NOW, DATA, summary=summary()),
            "no change summary",
        ),
        (lambda: applied(0, 2), "reserved"),
        (lambda: CleaningStep("s", 1, "op", "x", 2, NOW, DATA), "needs a ChangeSummary"),
        (lambda: applied(1, 0), "version"),
        (lambda: applied(-1, 2), "index"),
        (
            lambda: CleaningStep("s", 0, INITIAL_STEP_TYPE, "x", 1, datetime(2026, 1, 1), DATA),
            "time-zone",
        ),
        (lambda: applied(1, 2, snapshot=[[1]]), "DataFrame"),
    ],
)
def test_invalid_steps_are_rejected(build, error) -> None:
    with pytest.raises((ValueError, TypeError), match=error):
        build()


def test_steps_are_immutable() -> None:
    step = applied(1, 2)
    with pytest.raises(dataclasses.FrozenInstanceError):
        step.snapshot = None


# --- CleaningHistory -----------------------------------------------------------------


def test_history_orders_steps_and_finds_them_by_id() -> None:
    history = CleaningHistory((initial(), applied(1, 2), applied(2, 5)))
    assert history.initial.step_id == "s0"
    assert history.current.step_id == "s2"
    assert [step.index for step in history.applied_steps] == [1, 2]
    assert history.step("s1").version == 2
    assert not hasattr(history, "retained_bytes")  # see core.cleaning.snapshots
    with pytest.raises(StepNotFoundError):
        history.step("gone")


def test_a_history_may_contain_released_steps_before_the_current_one() -> None:
    history = CleaningHistory((initial(), applied(1, 2, snapshot=None), applied(2, 3)))
    assert [step.is_restorable for step in history.steps] == [True, False, True]


@pytest.mark.parametrize(
    ("steps", "error"),
    [
        ((), "at least its initial step"),
        ((applied(1, 2),), "starts with the initial step"),
        ((initial(), applied(2, 2)), "indices"),
        ((initial(), applied(1, 2), applied(1, 3, step_id="other")), "indices"),
        ((initial(), applied(1, 2, step_id="s0")), "unique"),
        ((initial(2), applied(1, 2)), "strictly increase"),
        ((initial(), applied(1, 3), applied(2, 2)), "strictly increase"),
        ((initial(), applied(1, 2, snapshot=None)), "current"),
        ((initial(), "not a step"), "CleaningStep"),
    ],
)
def test_invalid_histories_are_rejected(steps, error) -> None:
    with pytest.raises((ValueError, TypeError), match=error):
        CleaningHistory(steps)


def test_a_second_initial_step_is_rejected() -> None:
    second_initial = dataclasses.replace(initial(), step_id="again", version=2)
    with pytest.raises(ValueError, match="only the first step"):
        CleaningHistory((initial(), second_initial))


def test_history_steps_are_frozen_as_a_tuple() -> None:
    steps = [initial(), applied(1, 2)]
    history = CleaningHistory(steps)
    steps.append(applied(2, 3))
    assert len(history.steps) == 2
    with pytest.raises(dataclasses.FrozenInstanceError):
        history.steps = ()


# --- HistoryLimits -------------------------------------------------------------------


def test_default_limits_are_the_approved_values() -> None:
    assert HistoryLimits() == DEFAULT_HISTORY_LIMITS
    assert DEFAULT_HISTORY_LIMITS.max_retained_bytes == 256 * 1024 * 1024
    assert DEFAULT_HISTORY_LIMITS.max_steps == 50
    custom = HistoryLimits(max_retained_bytes=1, max_steps=1)
    assert (custom.max_retained_bytes, custom.max_steps) == (1, 1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_retained_bytes": 0},
        {"max_retained_bytes": -1},
        {"max_retained_bytes": 1.5},
        {"max_retained_bytes": True},
        {"max_steps": 0},
        {"max_steps": "50"},
    ],
)
def test_invalid_limits_are_rejected(kwargs) -> None:
    with pytest.raises(ValueError):
        HistoryLimits(**kwargs)


# --- CleaningPreview -----------------------------------------------------------------


def test_preview_identity_names_its_exact_base() -> None:
    built = preview()
    assert built.is_based_on("d1", 3, "s2")
    assert not built.is_based_on("d2", 3, "s2")  # another dataset
    assert not built.is_based_on("d1", 4, "s2")  # a newer Cleaned version
    assert not built.is_based_on("d1", 3, "s3")  # another current step
    assert built.changes_data


def test_previews_verify_results_by_fingerprint_not_by_counts() -> None:
    built = preview()
    assert built.matches_result("abc123")
    assert not built.matches_result("abc124")
    assert not built.matches_result("")


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"preview_id": ""}, "preview_id"),
        ({"dataset_id": ""}, "dataset_id"),
        ({"base_step_id": None}, "base_step_id"),
        ({"result_fingerprint": ""}, "result_fingerprint"),
        ({"base_version": 0}, "base_version"),
        ({"operation": object()}, "CleaningOperation"),
        ({"summary": None}, "ChangeSummary"),
        ({"created_at": datetime(2026, 1, 1)}, "time-zone"),
        ({"sample_after": [[1]]}, "DataFrame"),
        ({"sample_before": pd.DataFrame({"a": range(PREVIEW_SAMPLE_ROWS + 1)})}, "at most"),
    ],
)
def test_invalid_previews_are_rejected(overrides, error) -> None:
    with pytest.raises((ValueError, TypeError), match=error):
        preview(**overrides)


def test_bounded_samples_are_accepted() -> None:
    sample = pd.DataFrame({"a": range(PREVIEW_SAMPLE_ROWS)})
    built = preview(sample_before=sample, sample_after=sample, resolved_params={"k": 1})
    assert len(built.sample_after) == PREVIEW_SAMPLE_ROWS
    assert built.resolved_params["k"] == 1


# --- Exceptions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "error_type",
    [
        CleaningOperationError,
        StalePreviewError,
        PreviewMismatchError,
        StepNotFoundError,
        StepNotRestorableError,
    ],
)
def test_cleaning_errors_share_a_base_and_carry_a_message(error_type) -> None:
    error = error_type("Something specific happened.")
    assert isinstance(error, CleaningError) and isinstance(error, StudioError)
    assert error.message == "Something specific happened."


def test_limit_errors_report_which_limit_and_the_amounts() -> None:
    error = CleaningLimitError(
        "The history would exceed 256 MiB.", limit="retained_bytes", used=300, maximum=256
    )
    assert isinstance(error, CleaningError)
    assert (error.limit, error.used, error.maximum) == ("retained_bytes", 300, 256)
    assert error.message == "The history would exceed 256 MiB."


# --- Boundaries ----------------------------------------------------------------------


def test_contracts_import_only_the_standard_library_pandas_and_core_common() -> None:
    tree = ast.parse(Path(ct.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(
                node.module if node.module.startswith("core") else node.module.split(".")[0]
            )
    allowed = {"collections", "dataclasses", "datetime", "enum", "types", "typing", "pandas"}
    assert {name for name in imported if not name.startswith("core.common")} <= allowed
    assert not any(
        name.startswith("core.") and not name.startswith("core.common") for name in imported
    )
