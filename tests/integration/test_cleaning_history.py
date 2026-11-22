"""The Applied Steps section of the Cleaning page (AppTest): a read-only history."""

import re
from collections.abc import Callable, MutableMapping

import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.missing_values import FillMethod, FillMissing
from core.cleaning.numeric import ScaleValues
from core.cleaning.text import ChangeCase
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager
from views.cleaning_history import EMPTY_MESSAGE

PAGE = "views/cleaning_page.py"
B = "cleaning.builder"
CSV = "order_id,amount,city,price\nO1,10,Paris,1.0\nO2,,Rome,2.0\nO3,N/A,,3.0\nO1,10,Paris,1.0\n"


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


def unescape(markdown: str) -> str:
    return re.sub(r"\\(.)", r"\1", markdown)


def text(node, kind: str) -> str:
    return unescape("\n".join(str(element.value) for element in getattr(node, kind)))


def step_expanders(app: AppTest) -> list:
    """The history's expanders (not, for example, a result panel's "Settings used")."""
    return [expander for expander in app.expander if unescape(expander.label).startswith("#")]


def steps(app: AppTest) -> list[str]:
    return [unescape(expander.label) for expander in step_expanders(app)]


def step(app: AppTest, prefix: str):
    return next(
        expander for expander in app.expander if unescape(expander.label).startswith(prefix)
    )


def apply(app: AppTest, operation) -> None:
    store = Store(app.session_state)
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))
    check(app.run())


@pytest.fixture
def page(make_app: Callable[[], AppTest]) -> AppTest:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


FILL_CITY = FillMissing(("city",), FillMethod.VALUE, "Unknown")
LOWER_IDS = ChangeCase(("order_id",), "lower")


def test_an_empty_history_shows_the_original_and_explains_what_comes(page: AppTest) -> None:
    assert "Applied Steps" in [subheader.value for subheader in page.subheader]
    caption = text(page, "caption")
    assert "Current Cleaned version: 1 · 0 applied steps of at most 50" in caption
    assert "restore points use about" in caption and "(an estimate)" in caption
    assert EMPTY_MESSAGE in text(page, "info")
    assert steps(page) == ["#0 · Original data · Current"]
    original = step_expanders(page)[0]
    assert original.proto.expanded
    assert "The data as imported: Cleaned version 1" in text(original, "caption")
    assert "This is the current Cleaned data." in text(original, "caption")
    assert not original.dataframe  # nothing was applied to it


def test_applied_steps_are_listed_in_order_with_their_action_names(page: AppTest) -> None:
    apply(page, FILL_CITY)
    apply(page, LOWER_IDS)
    assert steps(page) == [
        "#0 · Original data",
        "#1 · Fill missing values · city",
        "#2 · Change case · order_id · Current",
    ]
    assert [expander.proto.expanded for expander in step_expanders(page)] == [False, False, True]
    assert "Current Cleaned version: 3 · 2 applied steps of at most 50" in text(page, "caption")
    assert EMPTY_MESSAGE not in text(page, "info")


def test_step_details_show_the_change_and_the_settings(page: AppTest) -> None:
    apply(page, FILL_CITY)
    details = step(page, "#1 ")
    assert 'Fill missing values in "city" with "Unknown"' in text(details, "markdown")
    assert "**Columns:** city" in text(details, "markdown")
    assert "Changes 1 value." in text(details, "markdown")
    captions = text(details, "caption")
    assert re.search(
        r"Created Cleaned version 2 · applied \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC", captions
    )
    (settings,) = details.dataframe
    rows = dict(zip(settings.value["Setting"], settings.value["Value"], strict=True))
    assert rows["columns"] == "city" and rows["method"] == "value"


def test_step_details_keep_the_warnings(page: AppTest) -> None:
    apply(page, ScaleValues(("price",), "divide", 3))
    details = step(page, "#1 ")
    assert unescape(details.label) == "#1 · Multiply or divide · price · Current"
    assert "cannot be stored exactly" in text(details, "warning")
    assert any("Exact result" in frame.value.columns for frame in details.dataframe)


def test_released_restore_points_stay_listed_but_are_marked(page: AppTest) -> None:
    apply(page, FILL_CITY)
    apply(page, LOWER_IDS)
    first = cleaning_manager.get_history(page.session_state)[1]
    cleaning_manager.release_restore_points(Store(page.session_state), [first.step_id])
    check(page.run())
    released = step(page, "#1 ")
    assert unescape(released.label) == "#1 · Fill missing values · city · restore point released"
    assert "can no longer be restored" in text(released, "info")
    assert "Changes 1 value." in text(released, "markdown")  # still described
    assert "restore point released" not in unescape(step(page, "#2 ").label)


def test_a_current_version_newer_than_the_steps_is_stated(page: AppTest) -> None:
    apply(page, FILL_CITY)
    apply(page, LOWER_IDS)
    first = cleaning_manager.get_history(page.session_state)[1]
    cleaning_manager.restore_step(Store(page.session_state), first.step_id)  # 6B backend
    check(page.run())
    assert steps(page) == ["#0 · Original data", "#1 · Fill missing values · city · Current"]
    assert "Current Cleaned version: 4 · 1 applied step of at most 50" in text(page, "caption")
    captions = text(step(page, "#1 "), "caption")
    assert "Created Cleaned version 2" in captions
    assert "now version 4" in captions and "after version 2" in captions
    assert step(page, "#1 ").proto.expanded


def test_applying_through_the_page_adds_the_current_step(page: AppTest) -> None:
    check(page.radio(key=f"{B}.category").set_value("Duplicates").run())
    check(page.button(key="cleaning.preview").click().run())
    apply_button = next(w for w in page.button if str(w.key).startswith("cleaning.apply."))
    check(apply_button.click().run())
    assert "Last applied action" in text(page, "markdown")  # the workflow is unchanged
    assert steps(page) == ["#0 · Original data", "#1 · Remove duplicate rows · Current"]
    assert "Removes 1 of 4 rows; 3 remain." in text(step(page, "#1 "), "markdown")
    assert not any(str(w.key).startswith("cleaning.history") for w in page.button)  # read-only


def test_a_calculated_mean_is_shown_concisely_and_stored_exactly(page: AppTest) -> None:
    store = Store(page.session_state)
    data = "order_id,amount\nO1,10\nO2,\nO3,20.5\nO4,35\n"
    parsed = read_dataset(SourceFile("amounts.csv", data.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed, confirm_replace=True)
    apply(page, FillMissing(("amount",), FillMethod.MEAN))
    (settings,) = step(page, "#1 ").dataframe
    rows = dict(zip(settings.value["Setting"], settings.value["Value"], strict=True))
    assert rows["fill_values"] == "amount: 21.83"
    assert dataset_manager.get_cleaned(page.session_state)["amount"][1] == 21.833333333333332
    entry = cleaning_manager.get_history(page.session_state)[1]
    assert entry.resolved_params["fill_values"]["amount"] == 21.833333333333332
