"""Dataset Explorer helpers: page arithmetic, the Row position column, display frames."""

import numpy as np
import pandas as pd
import pytest

from ui import explorer


@pytest.mark.parametrize(
    ("first_row", "total", "size", "page"),
    [
        (0, 95, 10, 1),
        (10, 95, 10, 2),
        (19, 95, 10, 2),
        (90, 95, 10, 10),
        (90, 95, 20, 5),  # a new page size keeps the first visible row on screen
        (90, 95, 100, 1),
        (90, 40, 10, 4),  # fewer rows than before: the last page
        (500, 0, 10, 1),  # no rows at all
    ],
)
def test_page_for_row(first_row, total, size, page) -> None:
    assert explorer.page_for_row(first_row, total, size) == page


def test_the_page_sizes() -> None:
    assert explorer.PAGE_SIZES == (5, 10, 20, 50, 100) and explorer.DEFAULT_PAGE_SIZE == 10


@pytest.mark.parametrize(
    ("columns", "label"),
    [
        (["a", "b"], "Row"),
        (["Row", "b"], "Row position"),
        (["Row", "Row position"], "Row position #"),
        ([0, 1], "Row"),
    ],
)
def test_position_label_never_collides(columns, label) -> None:
    assert explorer.position_label(columns) == label


def test_page_frames_number_rows_by_position_and_change_nothing() -> None:
    rows = pd.DataFrame(
        {
            "Row": ["x", "y"],
            "code": pd.array(["007", None], dtype="str"),
            "mixed": pd.array([1, "a"], dtype=object),
            "amount": [0.1234567890123, np.nan],
        },
        index=[57, 3],  # labels after rows were removed or reordered
    )
    kept = rows.copy(deep=True)
    shown = explorer.page_frame(rows, 20)
    assert shown.index.tolist() == [21, 22]  # page 3 of 10 rows starts at Row 21
    assert list(shown.columns) == ["Row", "code", "mixed", "amount"]  # names kept
    assert shown["Row"].tolist() == ["x", "y"]  # a dataset column called Row is kept
    assert shown["code"].tolist()[0] == "007"
    assert shown["mixed"].tolist() == ["1", "a"]  # mixed values shown as text
    assert shown["amount"].iloc[0] == 0.1234567890123  # never rounded
    pd.testing.assert_frame_equal(rows, kept)  # labels and values untouched
