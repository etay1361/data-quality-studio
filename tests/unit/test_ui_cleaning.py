"""Cleaning page helpers: preview status, typed inputs, columns, and preview text."""

import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.cleaning.pipeline import build_preview
from core.cleaning.snapshots import make_snapshot
from core.cleaning.text import ChangeCase, TrimWhitespace
from core.common.cleaning_types import INITIAL_STEP_TYPE, ChangeSummary, HistoryEntry
from core.common.data_types import ColumnKind
from ui import cleaning as cleaning_ui
from ui.styles import CORE_COLORS, EMPHASIS_BACKGROUNDS, HIGHLIGHT_BACKGROUNDS, SEMANTIC_COLORS
from views import cleaning_builder as builder
from views import cleaning_history as history_ui
from views.cleaning_page import PreviewStatus, preview_status

NOW = datetime(2026, 11, 17, tzinfo=UTC)


def make_preview(operation, data: pd.DataFrame):
    return build_preview(
        operation,
        make_snapshot(data),
        dataset_id="d",
        base_version=1,
        base_step_id="s",
        created_at=NOW,
    )


# --- Preview status ------------------------------------------------------------------


def test_preview_status() -> None:
    data = pd.DataFrame({"a": pd.array(["X", "y"], dtype="str")})
    lower = ChangeCase(("a",), "lower")
    preview = make_preview(lower, data)
    assert preview_status(None, lower, True) is PreviewStatus.NONE
    assert preview_status(preview, lower, True) is PreviewStatus.READY
    assert preview_status(preview, ChangeCase(("a",), "lower"), True) is PreviewStatus.READY
    assert (
        preview_status(preview, ChangeCase(("a",), "upper"), True) is PreviewStatus.SETTINGS_CHANGED
    )
    assert preview_status(preview, None, True) is PreviewStatus.SETTINGS_CHANGED
    assert preview_status(preview, lower, False) is PreviewStatus.STALE
    no_op = make_preview(ChangeCase(("a",), "lower"), data.assign(a=["x", "y"]))
    assert preview_status(no_op, ChangeCase(("a",), "lower"), True) is PreviewStatus.NO_CHANGE


# --- Typed inputs --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("42", 42),
        (" -7 ", -7),
        ("+3", 3),
        ("2.5", Decimal("2.5")),
        ("0.1", Decimal("0.1")),
        ("1e3", Decimal("1e3")),
    ],
)
def test_numbers_are_read_exactly(text, expected) -> None:
    value = builder.parse_number(text)
    assert value == expected and type(value) is type(expected)


@pytest.mark.parametrize("text", ["", "abc", "1,000", "1_000", "$5", "50%", "nan", "inf", "1.2.3"])
def test_non_numbers_are_refused(text) -> None:
    with pytest.raises(builder.InputError, match="not a number"):
        builder.parse_number(text)


def test_dates_are_read_in_the_columns_time_zone() -> None:
    naive = pd.Series(pd.to_datetime(["2026-01-01"]))
    assert builder.parse_datetime("2026-02-03", naive) == pd.Timestamp("2026-02-03")
    assert builder.parse_datetime("2026-02-03 04:05:06", naive) == pd.Timestamp(
        "2026-02-03 04:05:06"
    )
    zoned = pd.Series(pd.to_datetime(["2026-01-01"]).tz_localize("Europe/Paris"))
    stamp = builder.parse_datetime("2026-07-01 12:00", zoned)
    assert str(stamp.tz) == "Europe/Paris" and stamp == pd.Timestamp("2026-07-01 10:00", tz="UTC")
    with pytest.raises(builder.InputError, match="not a date"):
        builder.parse_datetime("01/02/2026", naive)


@pytest.mark.parametrize(
    ("column", "kind"),
    [
        (pd.Series([1, 2]), ColumnKind.INTEGER),
        (pd.Series(pd.array([1, None], dtype="Int64")), ColumnKind.INTEGER),
        (pd.Series([1.5, np.nan]), ColumnKind.DECIMAL),
        (pd.Series([np.nan, np.nan]), ColumnKind.DECIMAL),  # an empty decimal column
        (pd.Series([True, False]), ColumnKind.BOOLEAN),
        (pd.Series([True, np.nan], dtype=object), ColumnKind.BOOLEAN),  # imported Booleans
        (pd.Series(pd.to_datetime(["2026-01-01"])), ColumnKind.DATETIME),
        (pd.Series(pd.array(["a", None], dtype="str")), ColumnKind.TEXT),
        (pd.Series([1, "a"], dtype=object), ColumnKind.TEXT),  # mixed: values typed as text
    ],
)
def test_input_kinds(column, kind) -> None:
    assert builder.input_kind(column) is kind


def test_columns_are_filtered_by_storage_type() -> None:
    data = pd.DataFrame(
        {
            "i": [1, 2],
            "f": [1.5, 2.5],
            "b": [True, False],
            "s": pd.array(["a", "b"], dtype="str"),
            "o": pd.Series([1, "a"], dtype=object),
            0: pd.to_datetime(["2026-01-01", "2026-01-02"]),
        }
    )
    assert builder.numeric_columns(data) == ["i", "f"]
    assert builder.text_columns(data) == ["s", "o"]
    assert builder.column_names(data) == ["i", "f", "b", "s", "o", "0"]


def test_the_catalog_lists_every_action_once() -> None:
    assert set(builder.CATALOG) == set(builder.Action)
    assert builder.CATEGORIES == (
        "Missing values",
        "Duplicates",
        "Text",
        "Values and types",
        "Numbers",
        "Columns",
    )


# --- Preview text --------------------------------------------------------------------


def summary(**kwargs) -> ChangeSummary:
    values = dict(
        rows_before=10, rows_after=10, columns_before=("a", "b"), columns_after=("a", "b")
    )
    return ChangeSummary(**{**values, **kwargs})


@pytest.mark.parametrize(
    ("changes", "changed", "expected"),
    [
        ({}, False, ["Nothing changes: the current data already looks like this."]),
        ({"rows_after": 7}, True, ["Removes 3 of 10 rows; 7 remain."]),
        ({"cells_changed": 1}, True, ["Changes 1 value."]),
        (
            {"cells_changed": 4, "cells_set_missing": 2},
            True,
            ["Changes 4 values (2 become missing)."],
        ),
        ({"columns_after": ("a", "c")}, True, ["Renames column: b → c."]),
        ({"columns_after": ("a",)}, True, ["Removes column: b."]),
        (
            {},
            True,
            ["Changes how values are stored (for example their type), not which values there are."],
        ),
    ],
)
def test_change_lines(changes, changed, expected) -> None:
    assert cleaning_ui.change_lines(summary(**changes), changed) == expected


def test_settings_and_approximation_tables() -> None:
    params = {
        "columns": ("a", "b"),
        "filled": {"a": 2, "b": 0},
        "timezone": None,
        "warnings": ("hidden: shown separately",),
        "approximation_examples": {"a": ((1.0, "0.333...", 1 / 3),)},
    }
    frame = cleaning_ui.settings_frame(params)
    assert frame.to_dict("records") == [
        {"Setting": "columns", "Value": "a, b"},
        {"Setting": "filled", "Value": "a: 2; b: 0"},
        {"Setting": "timezone", "Value": "–"},
    ]
    examples = cleaning_ui.approximation_frame(params)
    assert examples.to_dict("records") == [
        {"Column": "a", "Before": "1.0", "Exact result": "0.333...", "Stored as": repr(1 / 3)}
    ]
    assert cleaning_ui.approximation_frame({"columns": ("a",)}) is None


# --- Affected columns and rows are highlighted (presentation only) ------------------

BLUE = HIGHLIGHT_BACKGROUNDS["info"]
STRONG = EMPHASIS_BACKGROUNDS["info"]


def shading(styles) -> dict[str, list[str]]:
    """Per column position, each cell as "", "blue" (affected) or "strong" (changed)."""
    names = {
        "": "",
        cleaning_ui.AFFECTED_BACKGROUND: "blue",
        cleaning_ui.CHANGED_BACKGROUND: "strong",
    }
    return [[names[cell] for cell in column] for column in styles.T]


ORDERS = pd.DataFrame(
    {
        "order_id": pd.array(["O1", "O2", "O3", "O1"], dtype="str"),
        "city": pd.array(["Paris", None, " rome ", "Paris"], dtype="str"),
        "note": pd.array([" a", "b", None, " a"], dtype="str"),
    }
)


def test_a_single_targeted_column_is_shaded_and_its_changed_cells_more_strongly() -> None:
    preview = make_preview(FillMissing(("city",), FillMethod.VALUE, "Unknown"), ORDERS)
    before, after = cleaning_ui.affected_columns(preview)
    assert before == after == {"city"}
    shown_before = shading(
        cleaning_ui.sample_styles(preview.sample_before, before, preview.sample_after)
    )
    shown_after = shading(
        cleaning_ui.sample_styles(preview.sample_after, after, preview.sample_before)
    )
    # Only the changed row is shown (label 1). Unaffected columns stay plain.
    assert preview.sample_before.index.tolist() == [1]
    assert shown_before == shown_after == [[""], ["strong"], [""]]
    # With unchanged rows too, the whole column is shaded and only changes are stronger.
    filled = ORDERS.assign(city=ORDERS["city"].fillna("Unknown"))
    assert shading(cleaning_ui.sample_styles(ORDERS, {"city"}, filled)) == [
        ["", "", "", ""],
        ["blue", "strong", "blue", "blue"],
        ["", "", "", ""],
    ]


def test_several_targeted_columns_are_shaded_alike_before_and_after() -> None:
    preview = make_preview(TrimWhitespace(("city", "note")), ORDERS)
    before, after = cleaning_ui.affected_columns(preview)
    assert before == after == {"city", "note"}
    for sample, other, names in (
        (preview.sample_before, preview.sample_after, before),
        (preview.sample_after, preview.sample_before, after),
    ):
        shown = shading(cleaning_ui.sample_styles(sample, names, other))
        assert set(shown[0]) == {""}
        assert all(cell in {"blue", "strong"} for column in shown[1:] for cell in column)
        changed = {
            (column, row)
            for column in (1, 2)
            for row, cell in enumerate(shown[column])
            if cell == "strong"
        }
        assert changed  # the trimmed cells, at the same positions on both sides
    shown_before = shading(
        cleaning_ui.sample_styles(preview.sample_before, before, preview.sample_after)
    )
    shown_after = shading(
        cleaning_ui.sample_styles(preview.sample_after, after, preview.sample_before)
    )
    assert shown_before == shown_after


def test_renames_mark_the_old_name_before_and_the_new_name_after() -> None:
    preview = make_preview(RenameColumns((("city", "town"),)), ORDERS)
    assert cleaning_ui.affected_columns(preview) == ({"city"}, {"town"})
    shown = shading(
        cleaning_ui.sample_styles(preview.sample_after, {"town"}, preview.sample_before)
    )
    assert set(shown[1]) == {"blue"}  # same values: shaded, never "changed"


def test_deletions_mark_the_deleted_columns_before_only() -> None:
    preview = make_preview(DeleteColumns(("note",)), ORDERS)
    assert cleaning_ui.affected_columns(preview) == ({"note"}, frozenset())


@pytest.mark.parametrize(
    "operation", [RemoveDuplicateRows(), DropMissingRows(("city",))], ids=["duplicates", "missing"]
)
def test_row_removals_shade_the_removed_rows_not_columns(operation) -> None:
    preview = make_preview(operation, ORDERS)
    assert cleaning_ui.affected_columns(preview) == (frozenset(), frozenset())
    removed = cleaning_ui.removed_rows(preview.sample_before, preview.sample_after)
    assert len(removed) == 1
    styles = cleaning_ui.sample_styles(preview.sample_before, (), preview.sample_after, removed)
    for row, label in enumerate(preview.sample_before.index):
        expected = cleaning_ui.AFFECTED_BACKGROUND if label in removed else ""
        assert set(styles[row]) == {expected}


def test_styling_changes_presentation_only_and_handles_unusual_names() -> None:
    names = ["<b>x</b>", "a b", "**bold**", 7, "é ✓"]
    sample = pd.DataFrame([[1, "x", None, 2.5, True]], columns=names, index=[4])
    other = sample.copy()
    other["a b"] = "y"
    kept = sample.copy()
    styled, config = cleaning_ui.styled_sample(sample, {"a b", "7"}, other)
    pd.testing.assert_frame_equal(sample, kept)
    assert set(config) == {"a b", "7"}
    assert config["a b"]["label"] == f"{cleaning_ui.AFFECTED_MARK} a b"
    html = styled.to_html()
    assert STRONG in html and BLUE in html
    shown = shading(cleaning_ui.sample_styles(sample, {"a b", "7"}, other))
    assert shown == [[""], ["strong"], [""], ["blue"], [""]]


def test_samples_with_repeated_labels_are_shown_unshaded() -> None:
    sample = pd.DataFrame([[1, 2]], columns=["a", "a"])
    shown, config = cleaning_ui.styled_sample(sample, {"a"}, None)
    assert isinstance(shown, pd.DataFrame) and config == {}


def test_the_shades_are_subtle_tints_of_the_theme_blue() -> None:
    assert BLUE == "rgba(56, 189, 248, 0.16)"  # info #38BDF8, the usual highlight opacity
    assert STRONG == "rgba(56, 189, 248, 0.32)"  # the same blue, a little stronger
    assert CORE_COLORS["primary"] == SEMANTIC_COLORS["info"] == "#38BDF8"


# --- Applied steps -------------------------------------------------------------------


def entry(index: int = 2, **changes) -> HistoryEntry:
    values = dict(
        step_id=f"s{index}",
        index=index,
        operation_type="fill_missing",
        description='Fill missing values in "city" with "Unknown"',
        version=index + 1,
        applied_at=datetime(2026, 11, 20, 9, 5, 7, tzinfo=UTC),
        columns=("city",),
        summary=summary(cells_changed=3),
        resolved_params={"columns": ("city",), "filled": {"city": 3}},
        is_current=False,
        is_restorable=True,
    )
    return HistoryEntry(**{**values, **changes})


def plain(markdown: str) -> str:
    return re.sub(r"\\(.)", r"\1", markdown)


@pytest.mark.parametrize(
    ("columns", "expected"),
    [
        ((), ""),
        (("a",), "a"),
        (("a", "b", "c"), "a, b, c"),
        (("a", "b", "c", "d", "e"), "a, b, c +2 more"),
    ],
)
def test_column_summary(columns, expected) -> None:
    assert cleaning_ui.column_summary(columns) == expected


def test_step_titles() -> None:
    assert plain(cleaning_ui.step_title(entry(), "Fill missing values")) == (
        "#2 · Fill missing values · city"
    )
    current = entry(is_current=True, columns=("a", "b", "c", "d"))
    assert plain(cleaning_ui.step_title(current, "Trim spaces")) == (
        "#2 · Trim spaces · a, b, c +1 more · Current"
    )
    released = entry(is_restorable=False)
    assert plain(cleaning_ui.step_title(released, "X")).endswith("restore point released")
    original = entry(0, operation_type=INITIAL_STEP_TYPE, columns=(), is_current=True)
    assert plain(cleaning_ui.step_title(original, "ignored")) == "#0 · Original data · Current"
    assert r"\*" in cleaning_ui.step_title(entry(columns=("**x**",)), "Y")  # escaped


def test_step_facts_distinguish_created_and_current_versions() -> None:
    assert cleaning_ui.step_facts(entry(), 9) == [
        "Created Cleaned version 3 · applied 2026-11-20 09:05:07 UTC."
    ]
    assert cleaning_ui.step_facts(entry(is_current=True), 3)[1] == (
        "This is the current Cleaned data."
    )
    restored = cleaning_ui.step_facts(entry(is_current=True), 7)[1]
    assert "now version 7" in restored and "after version 3" in restored
    other_zone = entry(
        applied_at=datetime(2026, 11, 20, 10, 5, 7, tzinfo=timezone(timedelta(hours=1)))
    )
    assert "09:05:07 UTC" in cleaning_ui.step_facts(other_zone, 3)[0]


# --- Calculated statistics are shown concisely (presentation only) ------------------


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (21.833333333333332, "21.83"),
        (np.float64(21.833333333333332), "21.83"),
        (2.5, "2.5"),  # no trailing zeros
        (3.0, "3"),
        (1234.5678, "1,234.57"),
        (-0.005, "-0.01"),
        (7, 7),  # integers, text, and decimals are not touched
        ("21.833333333333332", "21.833333333333332"),
        (Decimal("21.833333333333332"), Decimal("21.833333333333332")),
        (True, True),
    ],
)
def test_statistic_text(value, shown) -> None:
    assert cleaning_ui.statistic_text(value) == shown


def test_a_calculated_mean_is_shown_concisely_but_kept_exactly() -> None:
    data = pd.DataFrame({"amount": [10.0, np.nan, 20.5, 35.0]})
    operation = FillMissing(("amount",), FillMethod.MEAN)
    preview = make_preview(operation, data)
    mean = preview.resolved_params["fill_values"]["amount"]
    assert mean == 21.833333333333332
    rows = cleaning_ui.settings_frame(preview.resolved_params).to_dict("records")
    assert {"Setting": "fill_values", "Value": "amount: 21.83"} in rows
    assert preview.resolved_params["fill_values"]["amount"] == 21.833333333333332  # unchanged
    assert preview.sample_after["amount"].iloc[0] == 21.833333333333332  # the data is exact
    assert operation.apply(data).data["amount"].iloc[1] == 21.833333333333332


@pytest.mark.parametrize("method", ["value", "mode"])
def test_entered_and_existing_fill_values_are_shown_exactly(method) -> None:
    params = {"method": method, "fill_values": {"amount": 21.833333333333332}}
    rows = cleaning_ui.settings_frame(params).to_dict("records")
    assert rows[1] == {"Setting": "fill_values", "Value": "amount: 21.833333333333332"}


def test_other_settings_keep_their_precision() -> None:
    params = {"method": "mean", "factor": 0.333333333, "decimals": 2}
    rows = cleaning_ui.settings_frame(params).to_dict("records")
    assert rows[1]["Value"] == "0.333333333"


# --- Restore and Reset confirmations -------------------------------------------------


def test_step_names_are_plain_text() -> None:
    assert (
        cleaning_ui.step_name(entry(), "Fill missing values") == "#2 · Fill missing values · city"
    )
    original = entry(0, operation_type=INITIAL_STEP_TYPE, columns=())
    assert cleaning_ui.step_name(original, "ignored") == "#0 · Original data"


def test_the_restore_confirmation_lists_every_discarded_step() -> None:
    discarded = [f"#{index} · Trim spaces · c{index}" for index in range(3, 13)]
    text = plain(cleaning_ui.restore_confirmation("#2 · Fill missing values · city", discarded, 9))
    assert text.startswith("**Restore the Cleaned data to step #2 · Fill missing values · city?**")
    assert "This discards the 10 later steps:" in text
    assert all(f"- {name}" in text for name in discarded)  # every one, as a list
    assert "as version 9" in text and "Original is not changed" in text
    one = plain(cleaning_ui.restore_confirmation("#1 · X", ["#2 · Y"], 3))
    assert "This discards the 1 later step:" in one


def test_the_reset_confirmation_lists_every_applied_step() -> None:
    text = plain(cleaning_ui.reset_confirmation(["#1 · A", "#2 · B"], 4))
    assert "**Reset the Cleaned data to Original?**" in text
    assert "This discards all 2 applied steps:\n\n- #1 · A\n- #2 · B" in text
    assert "as version 4 (the version stays the same if it already equals Original)" in text


def test_confirmation_names_are_escaped() -> None:
    text = cleaning_ui.restore_confirmation("#1 · *x*", ["#2 · [link](http://x)"], 2)
    assert r"\*x\*" in text and r"\[link\]" in text


def history_entries(current: int = 3, released: tuple[int, ...] = ()) -> list[HistoryEntry]:
    return [
        entry(
            index,
            operation_type=INITIAL_STEP_TYPE if index == 0 else "fill_missing",
            is_current=index == current,
            is_restorable=index not in released,
        )
        for index in range(current + 1)
    ]


def pending(**changes) -> history_ui.PendingChange:
    values = dict(
        action="restore", target_step_id="s1", dataset_id="d", current_step_id="s3", version=4
    )
    return history_ui.PendingChange(**{**values, **changes})


def test_pending_changes_are_valid_only_for_the_state_they_were_asked_for() -> None:
    steps = history_entries()
    assert history_ui.is_still_valid(pending(), "d", steps, 4)
    assert history_ui.is_still_valid(pending(action="reset", target_step_id=None), "d", steps, 4)
    assert not history_ui.is_still_valid(pending(), "other", steps, 4)  # another dataset
    assert not history_ui.is_still_valid(pending(), "d", steps, 5)  # another version
    assert not history_ui.is_still_valid(pending(current_step_id="s2"), "d", steps, 4)
    assert not history_ui.is_still_valid(pending(target_step_id="s3"), "d", steps, 4)  # current
    assert not history_ui.is_still_valid(pending(target_step_id="s0"), "d", steps, 4)  # Original
    assert not history_ui.is_still_valid(pending(target_step_id="gone"), "d", steps, 4)
    released = history_entries(released=(1,))
    assert not history_ui.is_still_valid(pending(), "d", released, 4)
    only_original = history_entries(current=0)
    reset = pending(action="reset", target_step_id=None, current_step_id="s0", version=4)
    assert not history_ui.is_still_valid(reset, "d", only_original, 4)  # nothing to reset
