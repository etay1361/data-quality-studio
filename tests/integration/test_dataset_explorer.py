"""The Dataset Explorer on the Import and Cleaning pages (AppTest)."""

import json
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.columns import DeleteColumns
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.common.data_types import DatasetSource, ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager

IMPORT = "views/import_page.py"
CLEANING = "views/cleaning_page.py"

# 95 distinct rows, then 10 copies of the first: 105 rows. The dataset has its own
# "Row" column, identifiers with leading zeros, long decimals, and missing cities.
LINES = [f"r{i},{i:05d},{i / 3!r},{'' if i % 7 == 0 else f'City {i}'}" for i in range(1, 96)]
CSV = "\n".join(["Row,code,amount,city", *LINES, *[LINES[0]] * 10]) + "\n"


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


def parse(text: str, name: str = "orders.csv"):
    return read_dataset(SourceFile(name, text.encode()), ImportOptions())


def open_page(make_app: Callable[[], AppTest], page: str, csv: str | None = CSV) -> AppTest:
    store: dict = {}
    session_manager.initialize_session(store)
    if csv is not None:
        dataset_manager.import_dataset(store, parse(csv))
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(page)
    return check(app.run())


def section(app: AppTest):
    return next(expander for expander in app.expander if expander.label == "Dataset Explorer")


def table(app: AppTest):
    (shown,) = section(app).dataframe
    return shown


def captions(app: AppTest) -> str:
    return "\n".join(caption.value for caption in section(app).caption)


def pagination(app: AppTest):
    found = section(app).get("pagination")
    return found[0] if found else None


def set_size(app: AppTest, size: int) -> AppTest:
    return check(section(app).segmented_control[0].set_value(size).run())


def go_to(app: AppTest, page: int) -> AppTest:
    return check(pagination(app).set_value(page).run())


def shown_rows(app: AppTest) -> list[int]:
    return table(app).value.index.tolist()


def apply(app: AppTest, operation) -> AppTest:
    store = Store(app.session_state)
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))
    return check(app.run())


@pytest.fixture
def importing(make_app) -> AppTest:
    return open_page(make_app, IMPORT)


@pytest.fixture
def cleaning(make_app) -> AppTest:
    return open_page(make_app, CLEANING)


# --- Import page ---------------------------------------------------------------------


def test_import_shows_an_empty_state_without_a_dataset(make_app) -> None:
    app = open_page(make_app, IMPORT, csv=None)
    explorer = section(app)
    assert explorer.proto.expanded
    assert "No dataset imported yet" in explorer.info[0].value
    assert not explorer.dataframe and not explorer.get("pagination")


def test_import_shows_the_active_original_dataset(importing: AppTest) -> None:
    assert section(importing).proto.expanded
    assert "Active dataset · Original · v1" in captions(importing)
    assert "105 rows × 4 columns" in captions(importing)
    assert "Rows 1–10 of 105" in captions(importing)
    shown = table(importing).value
    assert shown.index.tolist() == list(range(1, 11))  # Row positions, from 1
    assert list(shown.columns) == ["Row", "code", "amount", "city"]  # all names kept
    assert shown["Row"].tolist()[:2] == ["r1", "r2"]  # the dataset's own Row column
    assert shown["code"].tolist()[:2] == ["00001", "00002"]  # leading zeros kept
    stored = dataset_manager.get_original(importing.session_state)
    assert shown["amount"].iloc[0] == stored["amount"].iloc[0]  # exactly as stored
    assert str(shown["amount"].iloc[0]) == "0.3333333333333333"  # all digits, not rounded
    config = json.loads(table(importing).proto.columns)
    assert config["_index"]["label"] == "Row position"  # no clash with the "Row" column
    assert pagination(importing).num_pages == 11


def test_the_explorer_stays_on_import_after_visiting_other_pages(importing: AppTest) -> None:
    importing.switch_page(CLEANING)
    check(importing.run())
    importing.switch_page(IMPORT)
    check(importing.run())
    assert "Active dataset · Original · v1" in captions(importing)
    assert shown_rows(importing) == list(range(1, 11))


@pytest.mark.parametrize(("size", "pages"), [(5, 21), (10, 11), (20, 6), (50, 3), (100, 2)])
def test_every_page_size(importing: AppTest, size: int, pages: int) -> None:
    set_size(importing, size)
    assert shown_rows(importing) == list(range(1, size + 1))
    assert pagination(importing).num_pages == pages
    assert f"Rows 1–{size} of 105" in captions(importing)


def test_middle_and_last_pages_continue_the_row_numbers(importing: AppTest) -> None:
    go_to(importing, 5)
    assert shown_rows(importing) == list(range(41, 51))
    assert table(importing).value["Row"].iloc[0] == "r41"
    assert "Rows 41–50 of 105" in captions(importing)
    go_to(importing, 11)
    assert shown_rows(importing) == list(range(101, 106))
    assert "Rows 101–105 of 105" in captions(importing)


def test_changing_the_page_size_keeps_the_first_visible_row(importing: AppTest) -> None:
    go_to(importing, 5)  # rows 41-50
    set_size(importing, 20)
    assert pagination(importing).value == 3 and shown_rows(importing)[0] == 41
    set_size(importing, 100)
    assert pagination(importing).value == 1 and shown_rows(importing)[0] == 1


def test_replacing_the_dataset_starts_the_explorer_afresh(importing: AppTest) -> None:
    go_to(importing, 4)
    other = "id,name\n" + "".join(f"{i},n{i}\n" for i in range(1, 31))
    dataset_manager.import_dataset(
        Store(importing.session_state), parse(other, "people.csv"), confirm_replace=True
    )
    check(importing.run())
    assert "30 rows × 2 columns" in captions(importing)
    assert shown_rows(importing) == list(range(1, 11))
    assert list(table(importing).value.columns) == ["id", "name"]
    assert json.loads(table(importing).proto.columns)["_index"]["label"] == "Row"


def test_wide_datasets_show_every_column(make_app) -> None:
    header = ",".join(f"column {i}" for i in range(60))
    app = open_page(make_app, IMPORT, csv=header + "\n" + ",".join("1" * 60) + "\n")
    assert len(table(app).value.columns) == 60
    assert pagination(app) is None  # a single page needs no page buttons


# --- Cleaning page -------------------------------------------------------------------


def test_cleaning_shows_cleaned_by_default_above_the_new_action(cleaning: AppTest) -> None:
    radio = section(cleaning).radio[0]
    assert radio.value is DatasetSource.CLEANED
    assert "Cleaned · v1" in captions(cleaning)
    labels = [expander.label for expander in cleaning.expander]
    assert labels[0] == "Dataset Explorer"  # the first section, before New action


def test_switching_between_original_and_cleaned(cleaning: AppTest) -> None:
    apply(cleaning, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    go_to(cleaning, 1)
    assert "Cleaned · v2" in captions(cleaning)
    assert table(cleaning).value["city"].iloc[6] == "Unknown"  # Row 7 was missing
    check(section(cleaning).radio[0].set_value(DatasetSource.ORIGINAL).run())
    assert "Original · v1" in captions(cleaning)
    assert table(cleaning).value["city"].isna().iloc[6]  # Original is unchanged


def test_apply_updates_the_data_and_keeps_the_page(cleaning: AppTest) -> None:
    go_to(cleaning, 3)
    apply(cleaning, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    assert "Cleaned · v2" in captions(cleaning)
    assert shown_rows(cleaning) == list(range(21, 31))  # still page 3
    assert table(cleaning).value.loc[21, "city"] == "Unknown"  # Row 21 was missing


def test_the_page_is_clamped_when_rows_are_removed(cleaning: AppTest) -> None:
    go_to(cleaning, 11)  # rows 101-105: the duplicates
    apply(cleaning, RemoveDuplicateRows())
    assert "95 rows" in captions(cleaning)
    assert pagination(cleaning).value == 10
    assert shown_rows(cleaning) == list(range(91, 96))  # positions stay continuous
    check(section(cleaning).radio[0].set_value(DatasetSource.ORIGINAL).run())
    assert pagination(cleaning).value == 10  # the page is kept for Original


def test_an_empty_cleaned_dataset(make_app) -> None:
    app = open_page(make_app, CLEANING, csv="a,b\n1,\n2,\n")
    apply(app, DropMissingRows(("b",)))
    assert "0 rows × 2 columns" in captions(app)
    assert "No rows." in captions(app)
    assert table(app).value.empty and list(table(app).value.columns) == ["a", "b"]
    assert pagination(app) is None


def test_the_explorer_does_not_disturb_the_workflow(cleaning: AppTest) -> None:
    set_size(cleaning, 20)
    check(cleaning.radio(key="cleaning.builder.category").set_value("Duplicates").run())
    check(cleaning.button(key="cleaning.preview").click().run())
    apply_button = next(w for w in cleaning.button if str(w.key).startswith("cleaning.apply."))
    check(apply_button.click().run())
    assert dataset_manager.get_versions(cleaning.session_state).cleaned == 2
    assert section(cleaning).segmented_control[0].value == 20  # explorer settings kept
    assert "Cleaned · v2" in captions(cleaning)


# --- After Restore and Reset (Milestone 6B) -------------------------------------------


def click(app: AppTest, key: str) -> AppTest:
    return check(app.button(key=key).click().run())


def test_the_explorer_follows_restore_and_reset(cleaning: AppTest) -> None:
    apply(cleaning, DeleteColumns(("city",)))  # step #1: 105 rows, 3 columns
    apply(cleaning, RemoveDuplicateRows())  # step #2: 95 rows
    go_to(cleaning, 10)  # rows 91-95, the last page
    first = cleaning_manager.get_history(cleaning.session_state)[1].step_id
    click(cleaning, f"cleaning.history.restore.{first}")
    click(cleaning, "cleaning.history.confirm")
    assert "Cleaned · v4" in captions(cleaning) and "105 rows × 3 columns" in captions(cleaning)
    assert shown_rows(cleaning) == list(range(91, 101))  # the same place, more rows now
    assert list(table(cleaning).value.columns) == ["Row", "code", "amount"]
    click(cleaning, "cleaning.history.reset")
    click(cleaning, "cleaning.history.confirm")
    assert "Cleaned · v5" in captions(cleaning) and "105 rows × 4 columns" in captions(cleaning)
    assert list(table(cleaning).value.columns) == ["Row", "code", "amount", "city"]
    cleaned_page = table(cleaning).value
    check(section(cleaning).radio[0].set_value(DatasetSource.ORIGINAL).run())
    assert "Original · v1" in captions(cleaning)
    assert table(cleaning).value.equals(cleaned_page)  # Cleaned equals Original again


def test_the_page_is_clamped_after_a_restore_with_fewer_rows(cleaning: AppTest) -> None:
    apply(cleaning, RemoveDuplicateRows())  # step #1: 95 rows
    apply(cleaning, FillMissing(("city",), FillMethod.VALUE, "Unknown"))  # step #2
    check(section(cleaning).segmented_control[0].set_value(5).run())
    go_to(cleaning, 19)  # rows 91-95
    first = cleaning_manager.get_history(cleaning.session_state)[1].step_id
    click(cleaning, f"cleaning.history.restore.{first}")
    click(cleaning, "cleaning.history.confirm")
    assert "95 rows" in captions(cleaning) and pagination(cleaning).value == 19
    assert shown_rows(cleaning) == list(range(91, 96))
    check(section(cleaning).radio[0].set_value(DatasetSource.ORIGINAL).run())
    assert shown_rows(cleaning) == list(range(91, 96))  # Original has 105 rows: same page
    go_to(cleaning, 21)  # rows 101-105 exist only in Original
    check(section(cleaning).radio[0].set_value(DatasetSource.CLEANED).run())
    assert pagination(cleaning).value == 19  # clamped to Cleaned's last page
    assert shown_rows(cleaning) == list(range(91, 96))
