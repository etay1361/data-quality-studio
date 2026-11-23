"""The Quality Impact section of the Cleaning page (AppTest)."""

import json
from collections.abc import Callable, MutableMapping

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.cleaning.replace import ReplaceValues
from core.cleaning.text import ChangeCase
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager
from views.cleaning_impact import CACHE_KEY

PAGE = "views/cleaning_page.py"
# Missing: amount (row 2) and city (row 3). Row 4 repeats row 1. "N/A" is text.
CSV = "order_id,amount,city,price\nO1,10,Paris,1.0\nO2,,Rome,2.0\nO3,N/A,,3.0\nO1,10,Paris,1.0\n"
H = "cleaning.history"


class Store(MutableMapping):
    """AppTest's session state with ``pop``, for calling the managers from a test."""

    def __init__(self, state) -> None:
        self.state = state

    def __getitem__(self, key):
        return self.state[key]

    def __setitem__(self, key, value) -> None:
        self.state[key] = value

    def __delitem__(self, key) -> None:
        del self.state[key]

    def __iter__(self):
        return iter(list(self.state.keys()))

    def __len__(self) -> int:
        return len(list(self.state.keys()))

    def __contains__(self, key) -> bool:
        return key in self.state


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def open_page(make_app: Callable[[], AppTest], csv: str = CSV) -> AppTest:
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("o.csv", csv.encode()), ImportOptions())
    )
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


@pytest.fixture
def page(make_app) -> AppTest:
    return open_page(make_app)


def apply(app: AppTest, operation) -> AppTest:
    store = Store(app.session_state)
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))
    return check(app.run())


def metrics(app: AppTest) -> dict[str, tuple[str, str | None]]:
    """Each Quality Impact card: (Cleaned value, difference)."""
    return {m.label: (m.value, m.delta or None) for m in app.metric if m.label in LABELS}


LABELS = ("Missing cells", "Duplicate rows", "Rows", "Columns")


def captions(app: AppTest) -> str:
    return "\n".join(caption.value for caption in app.caption)


def table(app: AppTest) -> pd.DataFrame:
    expander = next(e for e in app.expander if e.label.startswith("All columns"))
    return expander.dataframe[0].value.set_index("Column")


def chart(app: AppTest):
    (element,) = list(app.get("plotly_chart"))
    return json.loads(element.proto.spec)


def test_nothing_applied_shows_equal_counts(page: AppTest) -> None:
    assert "Quality Impact" in [s.value for s in page.subheader]
    assert metrics(page) == {
        "Missing cells": ("2", None),
        "Duplicate rows": ("1", None),
        "Rows": ("4", None),
        "Columns": ("4", None),
    }
    assert "These counts are the same in Original and Cleaned." in [i.value for i in page.info]
    assert "Original: 2" in captions(page) and "No change." in captions(page)
    assert "not a quality score" in captions(page)
    assert table(page).loc["city"].to_dict() == {
        "Original": "1",
        "Cleaned": "1",
        "Difference": "0",
        "Status": "In both",
    }


def test_filling_values_lowers_the_missing_cells(page: AppTest) -> None:
    original = dataset_manager.get_original(page.session_state).copy(deep=True)
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert "1 fewer missing cell: filled, or removed." in captions(page)
    assert "Original · v1 compared with Cleaned · v2" in captions(page)
    assert table(page).loc["city", "Difference"] == "-1"
    pd.testing.assert_frame_equal(dataset_manager.get_original(page.session_state), original)


def test_removing_duplicates_changes_duplicates_and_rows(page: AppTest) -> None:
    apply(page, RemoveDuplicateRows())
    assert metrics(page)["Duplicate rows"] == ("0", "-1")
    assert metrics(page)["Rows"] == ("3", "-1")
    text = captions(page)
    assert "1 fewer repeated row: removed, or no longer identical." in text
    assert "1 row removed: a change of structure, not a quality measure." in text


def test_a_deleted_column_is_absent_not_zero(page: AppTest) -> None:
    apply(page, DeleteColumns(("city",)))
    assert metrics(page)["Columns"] == ("3", "-1")
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert "part of the drop may come from them" in captions(page)  # not proof of quality
    city = table(page).loc["city"].to_dict()
    assert city == {
        "Original": "1",
        "Cleaned": "–",
        "Difference": "–",
        "Status": "Not in Cleaned (deleted or renamed)",
    }
    spec = chart(page)
    original, cleaned = spec["data"]
    labels = spec["layout"]["yaxis"]["ticktext"]
    row = next(i for i, label in enumerate(labels) if label.startswith("city"))
    assert labels[row] == "city · not in Cleaned"
    assert cleaned["text"][row] == "not in Cleaned" and original["x"][row] == 1
    assert (original["name"], cleaned["name"]) == ("Original", "Cleaned")


def test_a_renamed_column_is_matched_by_exact_name_only(page: AppTest) -> None:
    apply(page, RenameColumns((("city", "town"),)))
    shown = table(page)
    assert shown.loc["city", "Status"] == "Not in Cleaned (deleted or renamed)"
    assert shown.loc["town", "Status"] == "Only in Cleaned (new or renamed)"
    assert shown.loc["town", "Original"] == "–" and shown.loc["town", "Cleaned"] == "1"
    assert metrics(page)["Missing cells"] == ("2", None)  # the same cells, renamed


def test_cleaning_can_add_missing_cells(page: AppTest) -> None:
    apply(page, ReplaceValues(("amount",), "N/A", None))  # placeholder text -> missing
    assert metrics(page)["Missing cells"] == ("3", "+1")
    assert "1 more missing cell, for example placeholder text" in captions(page)
    assert table(page).loc["amount", "Difference"] == "+1"


def test_cleaning_can_add_duplicate_rows(make_app) -> None:
    app = open_page(make_app, csv="id,city\nA,paris\nA,PARIS\nB,Rome\n")
    assert metrics(app)["Duplicate rows"] == ("0", None)
    apply(app, ChangeCase(("city",), "lower"))  # rows 1 and 2 become identical
    assert metrics(app)["Duplicate rows"] == ("1", "+1")
    assert "1 more repeated row: rows became identical" in captions(app)


def test_restore_and_reset_refresh_the_comparison(page: AppTest) -> None:
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))  # #1
    apply(page, RemoveDuplicateRows())  # #2
    assert metrics(page)["Rows"] == ("3", "-1")
    first = cleaning_manager.get_history(page.session_state)[1].step_id
    check(page.button(key=f"{H}.restore.{first}").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    assert metrics(page)["Rows"] == ("4", None) and metrics(page)["Duplicate rows"] == ("1", None)
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert "compared with Cleaned · v4" in captions(page)
    check(page.button(key=f"{H}.reset").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    assert all(delta is None for _, delta in metrics(page).values())
    assert "These counts are the same in Original and Cleaned." in [i.value for i in page.info]


def test_counts_are_cached_by_version(page: AppTest) -> None:
    cached = page.session_state[CACHE_KEY]
    first_cleaned = next(v for k, v in cached.items() if str(k).endswith("cleaned"))
    check(page.radio(key="cleaning.builder.category").set_value("Text").run())  # any rerun
    again = next(v for k, v in page.session_state[CACHE_KEY].items() if str(k).endswith("cleaned"))
    assert again is first_cleaned  # not counted again
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    entries = page.session_state[CACHE_KEY]
    assert len(entries) == 2  # Original and the current Cleaned version only
    labels = {str(k): v[0][2] for k, v in entries.items()}
    assert sorted(labels.values()) == [1, 2]
    assert all(not isinstance(v[1], pd.DataFrame) for v in entries.values())  # counts only


def test_an_empty_cleaned_dataset(make_app) -> None:
    app = open_page(make_app, csv="a,b\n1,\n2,\n")
    apply(app, DropMissingRows(("b",)))
    assert metrics(app)["Rows"] == ("0", "-2")
    assert metrics(app)["Missing cells"] == ("0", "-2")
    assert "Cleaned has no rows, so it has no missing cells." in captions(app)
