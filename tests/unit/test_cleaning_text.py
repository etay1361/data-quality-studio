"""Text cleaning and value replacement (core/cleaning/text.py, replace.py)."""

import dataclasses
from datetime import date

import numpy as np
import pandas as pd
import pytest

from core.cleaning.pipeline import build_preview, fingerprint, recompute_for_apply, run_operation
from core.cleaning.replace import MatchRule, ReplaceValues
from core.cleaning.snapshots import make_snapshot
from core.cleaning.text import ChangeCase, TextCase, TrimWhitespace
from core.common.cleaning_types import CleaningOperation
from core.common.exceptions import CleaningConfigError, CleaningOperationError

NAN = np.nan


def stored(columns: dict, index=None) -> pd.DataFrame:
    return make_snapshot(pd.DataFrame(columns, index=index))


def text(*values, dtype="str") -> pd.DataFrame:
    return stored({"c": pd.array(list(values), dtype=dtype)})


def run(operation, data):
    return run_operation(operation, data).result


def values(operation, data) -> list:
    return run(operation, data).data["c"].tolist()


# --- Configuration -------------------------------------------------------------------


def test_operations_implement_the_protocol_and_are_frozen() -> None:
    for operation in (
        TrimWhitespace("a"),
        ChangeCase("a", "lower"),
        ReplaceValues("a", "x", "y"),
    ):
        assert isinstance(operation, CleaningOperation)
        with pytest.raises(dataclasses.FrozenInstanceError):
            operation.columns = ("b",)
    assert ChangeCase(["a"], "upper").case is TextCase.UPPER
    assert ReplaceValues("a", "x", "y").match is MatchRule.WHOLE_VALUE


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: TrimWhitespace(()), "at least one column"),
        (lambda: TrimWhitespace("a", collapse_spaces="yes"), "on or off"),
        (lambda: ChangeCase("a", "title"), 'Choose "lower" or "upper"'),
        (lambda: ReplaceValues("a", "x", "y", match="regex"), "not a matching rule"),
        (lambda: ReplaceValues("a", "", "y", match="within_text"), "cannot be empty"),
        (lambda: ReplaceValues("a", 1, "y", match="within_text"), "cannot be empty"),
        (lambda: ReplaceValues("a", "x", None, match="within_text"), "only be replaced by text"),
        (lambda: ReplaceValues("a", "x", "x", match="within_text"), "the same"),
        (lambda: ReplaceValues("a", None, "y"), "value to find"),
        (lambda: ReplaceValues("a", NAN, "y"), "value to find"),
        (lambda: ReplaceValues("a", [1], "y"), "not list"),
        (lambda: ReplaceValues("a", "x", {"k": 1}), "not dict"),
        (lambda: ReplaceValues("a", 1, 1), "the same"),
        (lambda: ReplaceValues(("a", "a"), "x", "y"), "only once"),
    ],
)
def test_invalid_settings_are_refused_on_creation(build, message) -> None:
    with pytest.raises(CleaningConfigError, match=message):
        build()


def test_descriptions() -> None:
    assert TrimWhitespace(("a", "b")).describe() == 'Trim spaces around values in "a", "b"'
    assert "collapse repeated spaces" in TrimWhitespace("a", collapse_spaces=True).describe()
    assert ChangeCase("a", "upper").describe() == 'Convert text in "a" to upper case'
    assert ReplaceValues("a", "N/A", None).describe() == (
        'Replace the value "N/A" with a missing value in "a"'
    )
    assert ReplaceValues("a", "-", "", match="within_text").describe() == (
        'Replace the text "-" with "" inside values of "a"'
    )


# --- Trimming and case ---------------------------------------------------------------


@pytest.mark.parametrize("dtype", ["str", "string", "large_string[pyarrow]", object])
def test_trimming_every_text_type(dtype) -> None:
    data = text("  a ", "b", None, "\t c ", " ", dtype=dtype)
    result = run(TrimWhitespace("c"), data)
    assert result.data["c"].dtype == data["c"].dtype
    after = result.data["c"].tolist()
    assert after[:2] == ["a", "b"] and after[3:] == ["c", ""]  # blank stays text, never missing
    assert pd.isna(after[2])
    assert result.summary.cells_changed == 3 and result.summary.cells_set_missing == 0
    assert dict(result.resolved_params["changed"]) == {"c": 3}


def test_collapsing_repeated_whitespace() -> None:
    data = text(" a   b \t c ", "x  y", "z")
    assert values(TrimWhitespace("c", collapse_spaces=True), data) == ["a b c", "x y", "z"]
    assert values(TrimWhitespace("c"), data) == ["a   b \t c", "x  y", "z"]  # inner kept


def test_case_changes_use_unicode_rules() -> None:
    data = text("Straße", "ÉCOLE", None, "mIxEd")
    assert values(ChangeCase("c", "upper"), data)[0] == "STRASSE"  # may change length
    lower = values(ChangeCase("c", "lower"), data)
    assert lower[1] == "école" and lower[3] == "mixed" and pd.isna(lower[2])


def test_only_text_cells_of_object_columns_change() -> None:
    data = stored({"c": pd.array([" a ", 1, True, date(2026, 1, 1), None, NAN], dtype=object)})
    result = run(TrimWhitespace("c"), data)
    after = result.data["c"].tolist()
    assert after[0] == "a" and after[1] == 1 and type(after[2]) is bool
    assert after[3] == date(2026, 1, 1) and after[4] is None  # never converted to text
    assert result.resolved_params["non_text_values"]["c"] == 3
    assert result.summary.cells_changed == 1


@pytest.mark.parametrize(
    "column",
    [
        [1.0, 2.0],
        pd.array([1, None], dtype="Int64"),
        [True, False],
        pd.to_datetime(["2026-01-01", None]),
        pd.Categorical(["a", "b"]),
    ],
)
def test_columns_without_text_are_refused(column) -> None:
    with pytest.raises(CleaningOperationError, match="not text|categorical"):
        run(TrimWhitespace("c"), stored({"c": column}))


def test_unchanged_text_is_a_no_op_and_labels_are_kept() -> None:
    data = stored({"c": pd.array(["a", "b"], dtype="str"), 1: [1.0, 2.0]}, index=["x", "y"])
    outcome = run_operation(TrimWhitespace("c"), data)
    assert not outcome.changes_data
    after = run(ChangeCase("c", "upper"), data).data
    assert list(after.index) == ["x", "y"] and list(after.columns) == ["c", 1]
    assert np.shares_memory(after[1].to_numpy(), data[1].to_numpy())  # untouched: shared


def test_empty_and_all_missing_columns_are_no_ops() -> None:
    for data in (
        text(dtype="str"),
        text(None, None),
        stored({"c": pd.array([None], dtype=object)}),
    ):
        assert not run_operation(TrimWhitespace("c"), data).changes_data


def test_columns_are_selected_safely() -> None:
    twins = make_snapshot(pd.DataFrame([[" a ", " b "]], columns=["c", "c"]))
    with pytest.raises(CleaningOperationError, match="ambiguous"):
        run(TrimWhitespace("c"), twins)
    numbered = make_snapshot(pd.DataFrame({0: pd.array([" a "], dtype="str")}))
    assert run(TrimWhitespace("0"), numbered).data[0].tolist() == ["a"]


# --- Whole-value replacement ---------------------------------------------------------


def test_whole_values_are_replaced_exactly() -> None:
    data = text("N/A", "n/a", " N/A", "N/A x", None, "N/A")
    result = run(ReplaceValues("c", "N/A", "Unknown"), data)
    assert result.data["c"].tolist()[:4] == ["Unknown", "n/a", " N/A", "N/A x"]
    assert result.data["c"].iloc[5] == "Unknown"
    assert result.resolved_params["replaced"]["c"] == 2 and result.summary.cells_changed == 2


def test_replacing_with_a_missing_value() -> None:
    result = run(ReplaceValues("c", "N/A", None), text("N/A", "a"))
    assert pd.isna(result.data["c"].iloc[0]) and result.data["c"].dtype == "str"
    assert result.summary.cells_set_missing == 1
    numbers = stored({"c": [1.0, -999.0, 3.0]})
    assert np.isnan(run(ReplaceValues("c", -999, None), numbers).data["c"].iloc[1])
    masked = stored({"c": pd.array([1, 0], dtype="Int64")})
    assert run(ReplaceValues("c", 0, None), masked).data["c"].isna().tolist() == [False, True]
    objects = stored({"c": pd.array(["x", 1], dtype=object)})
    assert run(ReplaceValues("c", "x", None), objects).data["c"].iloc[0] is None
    with pytest.raises(CleaningOperationError, match="cannot be missing"):
        run(ReplaceValues("c", 1, None), stored({"c": np.array([1, 2])}))


def test_values_are_matched_by_type() -> None:
    mixed = stored({"c": pd.array([1, "1", True, 1.0], dtype=object)})
    after = run(ReplaceValues("c", 1, 9), mixed).data["c"].tolist()
    assert after == [9, "1", True, 1.0] and type(after[2]) is bool
    decimals = stored({"c": [1.0, 2.0]})
    assert run(ReplaceValues("c", 1, 5), decimals).data["c"].tolist() == [5.0, 2.0]
    with pytest.raises(CleaningOperationError, match='cannot hold "1"'):
        run(ReplaceValues("c", "1", 5.0), decimals)  # text never matches numbers


@pytest.mark.parametrize(
    ("column", "find", "replacement", "message"),
    [
        ([1.0, 2.0], 1.0, "x", "needs a number"),
        (pd.array([1, 2], dtype="Int64"), 1, 2.5, "a whole number"),
        (pd.Categorical(["a", "b"]), "a", "z", "one of its categories"),
        (pd.array([True, False], dtype="boolean"), True, "yes", "True or False"),
    ],
)
def test_replacements_must_keep_the_column_type(column, find, replacement, message) -> None:
    with pytest.raises(CleaningOperationError, match=message):
        run(ReplaceValues("c", find, replacement), stored({"c": column}))


def test_replacement_keeps_every_type() -> None:
    cases = [
        (pd.Categorical(["a", "b", "a"]), "a", "b"),
        (
            pd.to_datetime(["2026-01-01", "2026-01-02"]),
            pd.Timestamp("2026-01-01"),
            pd.Timestamp("2027-01-01"),
        ),
        (pd.array([True, False], dtype="boolean"), True, False),
        (pd.array([1, 2], dtype="int64[pyarrow]"), 1, 7),
    ]
    for column, find, replacement in cases:
        data = stored({"c": column})
        result = run(ReplaceValues("c", find, replacement), data)
        assert result.data["c"].dtype == data["c"].dtype
        assert result.resolved_params["replaced"]["c"] >= 1


def test_missing_cells_are_never_matched() -> None:
    data = stored({"c": pd.array([None, NAN, "x"], dtype=object)})
    assert not run_operation(ReplaceValues("c", "y", "z"), data).changes_data


# --- Replacement within text ---------------------------------------------------------


def test_text_within_values_is_replaced_literally() -> None:
    data = text("a.b.c", "aaa", None, "A.B", "x")
    result = run(ReplaceValues("c", ".", "-", match="within_text"), data)
    assert result.data["c"].tolist()[:2] == ["a-b-c", "aaa"]
    assert result.data["c"].iloc[3] == "A-B"
    assert result.resolved_params["replaced"]["c"] == 2  # cells, not occurrences
    overlapping = values(ReplaceValues("c", "aa", "b", match="within_text"), data)
    assert overlapping[1] == "ba"  # left to right, without overlaps
    case = values(ReplaceValues("c", "a", "z", match="within_text"), data)
    assert case[3] == "A.B"  # case-sensitive
    deleted = values(ReplaceValues("c", ".", "", match="within_text"), data)
    assert deleted[0] == "abc"
    patterns = values(ReplaceValues("c", "a.", "!", match="within_text"), text("a.b", "ab"))
    assert patterns == ["!b", "ab"]  # "." is a literal dot, not a pattern


def test_text_replacement_skips_other_values() -> None:
    data = stored({"c": pd.array(["1-2", 12, None], dtype=object)})
    result = run(ReplaceValues("c", "1", "x", match="within_text"), data)
    assert result.data["c"].tolist()[:2] == ["x-2", 12]
    with pytest.raises(CleaningOperationError, match="not text"):
        run(ReplaceValues("c", "1", "x", match="within_text"), stored({"c": [1.0]}))


# --- Determinism and Preview/Apply ---------------------------------------------------


def test_results_are_deterministic_and_verify_against_their_preview() -> None:
    data = stored(
        {
            "a": pd.array(["  x ", "Y", None, "y  z"], dtype="str"),
            "b": pd.array([" q", 2, None, "Q"], dtype=object),
        }
    )
    for operation in (
        TrimWhitespace(("a", "b"), collapse_spaces=True),
        ChangeCase(("a", "b"), "lower"),
        ReplaceValues("a", "Y", "y"),
        ReplaceValues(("a", "b"), "q", "k", match="within_text"),
    ):
        first, second = run(operation, data), run(operation, data)
        assert fingerprint(first.data) == fingerprint(second.data)
        preview = build_preview(operation, data, dataset_id="d", base_version=1, base_step_id="s")
        recompute_for_apply(preview, data)
