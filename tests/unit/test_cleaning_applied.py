"""What an applied cleaning action actually changed (UX-002): positions and names only."""

import numpy as np
import pandas as pd

from core.cleaning.applied import applied_changes

BEFORE = pd.DataFrame(
    {
        "id": ["O1", "O2", "O3", "O4"],
        "city": ["Paris", None, "Rome", None],
        "qty": [1, 2, 3, 4],
        "day": ["2025-01-01", "2025-01-02", None, "2025-01-04"],
    }
)


def changes_of(after: pd.DataFrame):
    before = BEFORE.copy()
    result = applied_changes(before, after)
    pd.testing.assert_frame_equal(before, BEFORE)  # never changed
    return result


def kinds(result) -> dict:
    return {c.column: (c.change, c.cells_changed) for c in result.columns}


def test_filled_values_are_found_by_row_and_column() -> None:
    after = BEFORE.copy()
    after["city"] = after["city"].fillna("unknown")
    result = changes_of(after)
    assert result.changed_positions.tolist() == [1, 3]
    assert result.changed_before_positions.tolist() == [1, 3]
    assert result.removed_positions.tolist() == [] and result.rows_removed == 0
    assert kinds(result) == {"city": ("values", 2)}
    assert result.cells_changed == 2 and result.changed_columns == ("city",)


def test_removed_rows_are_positions_in_the_earlier_data() -> None:
    after = BEFORE.drop(index=[0, 2])
    result = changes_of(after)
    assert result.removed_positions.tolist() == [0, 2] and result.rows_removed == 2
    assert result.rows_changed == 0 and result.columns == ()
    assert (result.rows_before, result.rows_after) == (4, 2)


def test_changed_rows_map_back_to_their_earlier_positions_after_removals() -> None:
    after = BEFORE.drop(index=[0]).copy()
    after.loc[3, "qty"] = 40
    result = changes_of(after)
    assert result.changed_positions.tolist() == [2]  # O4 is the third row now
    assert result.changed_before_positions.tolist() == [3]


def test_type_changes_are_reported_with_the_values_that_changed() -> None:
    after = BEFORE.copy()
    after["day"] = pd.to_datetime(after["day"])
    (change,) = changes_of(after).columns
    assert (change.column, change.change, change.cells_changed) == ("day", "values and type", 3)
    assert change.type_before.startswith("Text") and change.type_after.startswith("Date/time")


def test_a_type_change_with_equal_values_is_still_reported() -> None:
    after = BEFORE.copy()
    after["qty"] = after["qty"].astype("Int64")
    result = changes_of(after)
    assert kinds(result) == {"qty": ("type", 0)} and result.rows_changed == 0


def test_removed_added_and_renamed_columns() -> None:
    after = BEFORE.drop(columns=["qty"]).rename(columns={"city": "town"})
    result = changes_of(after)
    assert kinds(result) == {"town": ("added", 0), "city": ("removed", 0), "qty": ("removed", 0)}
    assert result.changed_columns == ("town",) and result.rows_changed == 0


def test_a_rename_is_reported_as_a_rename_only_when_the_action_says_so() -> None:
    after = BEFORE.rename(columns={"city": "town"})
    (change,) = applied_changes(BEFORE, after, {"city": "town"}).columns
    assert (change.column, change.change, change.previous_name) == ("town", "renamed", "city")
    assert change.cells_changed == 0 and change.type_before is None
    guessed = applied_changes(BEFORE, after)  # without the action's mapping: never guessed
    assert kinds(guessed) == {"town": ("added", 0), "city": ("removed", 0)}


def test_swapped_names_are_two_renames_with_their_values_compared() -> None:
    after = BEFORE.rename(columns={"city": "day", "day": "city"})
    result = applied_changes(BEFORE, after, {"city": "day", "day": "city"})
    renames = {c.column: (c.change, c.previous_name, c.cells_changed) for c in result.columns}
    assert renames == {"city": ("renamed", "day", 0), "day": ("renamed", "city", 0)}
    assert result.rows_changed == 0  # the values moved with their names


def test_a_rename_mapping_that_the_data_does_not_confirm_is_ignored() -> None:
    after = BEFORE.drop(columns=["qty"])
    assert kinds(applied_changes(BEFORE, after, {"qty": "amount"})) == {"qty": ("removed", 0)}


def test_unmatched_rows_list_only_changed_columns() -> None:
    after = BEFORE.copy()
    after.index = [10, 11, 12, 13]
    after["qty"] = after["qty"].astype("Int64")
    result = applied_changes(BEFORE, after)
    assert not result.matched and kinds(result) == {"qty": ("type", 0)}


def test_missing_equals_missing_but_numbers_differ_from_their_text() -> None:
    before = pd.DataFrame({"v": pd.Series([1, None, "1"], dtype=object)})
    after = pd.DataFrame({"v": pd.Series([1.0, np.nan, 1], dtype=object)})
    result = applied_changes(before, after)
    assert result.changed_positions.tolist() == [0, 2]  # 1 → 1.0 and "1" → 1 are changes


def test_unmatched_rows_report_counts_only() -> None:
    after = BEFORE.reset_index(drop=True)
    after.index = [10, 11, 12, 13]  # new labels: rows cannot be matched
    result = changes_of(after)
    assert not result.matched and result.rows_changed == 0 and result.rows_removed == 0
    duplicated = BEFORE.set_axis([0, 0, 1, 2])
    result = applied_changes(duplicated, duplicated.iloc[:3])
    assert not result.matched and result.rows_removed == 1  # from the counts


def test_large_data_is_compared_quickly() -> None:
    import time

    rows = 100_000
    before = pd.DataFrame(
        {f"c{i}": (np.arange(rows) if i % 2 else np.arange(rows).astype(str)) for i in range(20)}
    )
    after = before.copy()
    after.loc[::4, "c0"] = "x"
    started = time.perf_counter()
    result = applied_changes(before, after)
    assert result.rows_changed == rows // 4
    assert time.perf_counter() - started < 5  # about 0.2 s on a laptop
