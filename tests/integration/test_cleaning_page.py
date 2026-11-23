"""The Cleaning page through the full app (AppTest): configure, preview, apply."""

import json
import re
from collections.abc import Callable, MutableMapping

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.conversion import TargetType
from core.cleaning.text import ChangeCase
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager
from ui.cleaning import AFFECTED_MARK
from ui.styles import EMPHASIS_BACKGROUNDS, HIGHLIGHT_BACKGROUNDS
from views.cleaning_page import LAST_APPLIED_KEY

PAGE = "views/cleaning_page.py"
B = "cleaning.builder"
CSV = "order_id,amount,city,price\nO1,10,Paris,1.0\nO2,,Rome,2.0\nO3,N/A,,3.0\nO1,10,Paris,1.0\n"


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def text(app: AppTest, kind: str) -> str:
    joined = "\n".join(str(element.value) for element in getattr(app, kind))
    return re.sub(r"\\(.)", r"\1", joined)  # Markdown escapes removed


def buttons(app: AppTest) -> dict:
    return {widget.key: widget for widget in app.button}


def apply_button(app: AppTest):
    return next(
        (widget for widget in app.button if str(widget.key).startswith("cleaning.apply.")), None
    )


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


def choose(app: AppTest, category: str, action_label: str) -> AppTest:
    check(app.radio(key=f"{B}.category").set_value(category).run())
    slug = category.lower().replace(" ", "_")
    selectbox = app.selectbox(key=f"{B}.action.{slug}")
    action = next(option for option in selectbox.options if option == action_label)
    return check(selectbox.select(action).run())


def preview(app: AppTest) -> AppTest:
    return check(app.button(key="cleaning.preview").click().run())


def apply(app: AppTest) -> AppTest:
    return check(apply_button(app).click().run())


def fill_city_with(app: AppTest, value: str) -> AppTest:
    choose(app, "Missing values", "Fill missing values")
    app.multiselect(key=f"{B}.fill_missing.columns.all").set_value(["city"])
    check(app.run())
    return check(app.text_input(key=f"{B}.fill_missing.value.text").input(value).run())


def versions(app: AppTest) -> int:
    return dataset_manager.get_versions(app.session_state).cleaned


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


def samples(app: AppTest) -> list:
    """The Before and After sample tables (not settings, examples, explorer, or impact)."""
    other_tables = {
        id(table)
        for expander in app.expander
        if expander.label == "Dataset Explorer" or expander.label.startswith("All columns")
        for table in expander.dataframe
    }
    return [
        element
        for element in app.dataframe
        if id(element) not in other_tables
        and not {"Setting", "Exact result"} & set(element.value.columns)
    ]


def shaded(element) -> dict[tuple[int, str], str]:
    """(row position, column name) -> "blue" or "strong", from the table's styling."""
    columns = [str(name) for name in element.value.columns]
    tints = {HIGHLIGHT_BACKGROUNDS["info"]: "blue", EMPHASIS_BACKGROUNDS["info"]: "strong"}
    cells = {}
    for rule in element.proto.arrow_data.styler.styles.split("}"):
        for tint, name in tints.items():
            if tint in rule:
                for row, column in re.findall(r"_row(\d+)_col(\d+)", rule):
                    cells[(int(row), columns[int(column)])] = name
    return cells


def shaded_columns(element) -> set[str]:
    """Columns whose every shown cell is shaded."""
    counts: dict[str, int] = {}
    for _, column in shaded(element):
        counts[column] = counts.get(column, 0) + 1
    return {column for column, count in counts.items() if count == len(element.value)}


def marked_columns(element) -> set[str]:
    config = json.loads(element.proto.columns or "{}")
    return {
        name
        for name, settings in config.items()
        if settings.get("label", "").startswith(f"{AFFECTED_MARK} ")
    }


def page_order(app: AppTest) -> list:
    """Every element of the main area, in page order."""
    found = []

    def walk(node) -> None:
        for child in getattr(node, "children", {}).values():
            found.append(child)
            walk(child)

    walk(app.main)
    return found


def position(app: AppTest, predicate) -> int:
    return next(index for index, node in enumerate(page_order(app)) if predicate(node))


# --- Page basics ---------------------------------------------------------------------


def test_the_page_needs_a_dataset(make_app: Callable[[], AppTest]) -> None:
    app = make_app()
    app.run()
    app.switch_page(PAGE)
    check(app.run())
    assert "Cleaning works on an imported dataset" in text(app, "markdown")
    assert not app.button


def test_the_page_shows_the_builder_and_the_cleaned_version(page: AppTest) -> None:
    assert [title.value for title in page.title] == ["Cleaning"]
    captions = text(page, "caption")
    assert "Cleaned · v1" in captions and "0 applied steps" in captions
    assert "Original data is never changed" in captions
    assert page.radio(key=f"{B}.category").options == [
        "Missing values",
        "Duplicates",
        "Text",
        "Values and types",
        "Numbers",
        "Columns",
    ]
    assert page.button(key="cleaning.preview").disabled  # nothing configured yet
    assert apply_button(page) is None


def test_every_action_is_offered(page: AppTest) -> None:
    offered = []
    for category in page.radio(key=f"{B}.category").options:
        check(page.radio(key=f"{B}.category").set_value(category).run())
        slug = category.lower().replace(" ", "_")
        offered += list(page.selectbox(key=f"{B}.action.{slug}").options)
    assert offered == [
        "Fill missing values",
        "Remove rows with missing values",
        "Remove duplicate rows",
        "Trim spaces",
        "Change case",
        "Replace values",
        "Convert type",
        "Round numbers",
        "Multiply or divide",
        "Rename columns",
        "Delete columns",
    ]


# --- Preview and Apply ---------------------------------------------------------------


def test_preview_then_apply(page: AppTest) -> None:
    original = dataset_manager.get_original(page.session_state).copy(deep=True)
    fill_city_with(page, "Unknown")
    preview(page)
    content = text(page, "markdown")
    assert 'Fill missing values in "city" with "Unknown"' in content
    assert "Changes 1 value." in content
    assert len(page.dataframe) >= 2  # before and after samples, plus the settings table
    assert versions(page) == 1  # previewing changes nothing
    assert "Applying creates Cleaned version 2" in text(page, "caption")

    apply(page)
    assert versions(page) == 2
    assert "Applied: Fill missing values" in text(page, "success")
    assert "The Cleaned data is now version 2" in text(page, "success")
    assert "1 applied step." in text(page, "caption")
    cleaned = dataset_manager.get_cleaned(page.session_state)
    assert cleaned["city"].tolist()[2] == "Unknown"
    pd.testing.assert_frame_equal(dataset_manager.get_original(page.session_state), original)
    assert apply_button(page) is None and cleaning_manager.get_preview(page.session_state) is None


def test_apply_feedback_and_the_result_are_shown_next_to_the_workflow(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    apply(page)
    assert len(page.success) == 1  # one message, not one at the top and another below
    preview_button = position(page, lambda node: getattr(node, "key", None) == "cleaning.preview")
    success = position(page, lambda node: getattr(node, "type", None) == "success")
    heading = position(page, lambda node: "Last applied action" in str(getattr(node, "value", "")))
    after_table = max(
        position(page, lambda node, sample=sample: node is sample) for sample in samples(page)
    )
    assert preview_button < heading < after_table < success  # the message ends the result
    content = text(page, "markdown")
    assert 'Applied:** Fill missing values in "city" with "Unknown"' in content
    assert "Changes 1 value." in content
    assert "Already applied: this created Cleaned version 2" in text(page, "caption")
    assert apply_button(page) is None  # read-only: nothing can be applied again
    before, after = samples(page)
    assert before.value["city"].isna().all() and after.value["city"].tolist() == ["Unknown"]
    assert shaded_columns(before) == shaded_columns(after) == {"city"}
    assert marked_columns(before) == marked_columns(after) == {"city"}
    assert set(shaded(after).values()) == {"strong"}  # the one shown cell changed


def test_the_message_shows_once_and_the_result_stays_until_the_data_changes(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    apply(page)
    check(page.run())  # any later interaction
    assert not page.success
    assert "Last applied action" in text(page, "markdown")
    assert apply_button(page) is None
    store = page.session_state
    cleaning_manager.reset_to_original(Store(store))  # a Reset makes the result out of date
    check(page.run())
    assert "Last applied action" not in text(page, "markdown")
    assert LAST_APPLIED_KEY not in store
    assert "Preview an action to see what it changes" in text(page, "caption")


def test_a_new_preview_or_dataset_replaces_the_last_result(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    apply(page)
    choose(page, "Duplicates", "Remove duplicate rows")
    preview(page)
    assert "Last applied action" not in text(page, "markdown")
    assert apply_button(page) is not None
    store = page.session_state
    parsed = read_dataset(SourceFile("other.csv", CSV.encode()), ImportOptions())
    dataset_manager.import_dataset(Store(store), parsed, confirm_replace=True)  # clears scoped work
    check(page.run())
    assert LAST_APPLIED_KEY not in store and apply_button(page) is None
    assert "Last applied action" not in text(page, "markdown")


def test_an_applied_preview_cannot_be_applied_twice(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    button = apply_button(page)
    check(button.click().run())
    check(page.run())  # a rerun after the click does not apply again
    assert versions(page) == 2
    assert len(cleaning_manager.get_history(page.session_state)) == 2
    assert apply_button(page) is None


def test_changing_the_settings_refreshes_the_preview_at_once(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    old = apply_button(page).key
    # The rerun caused by the change itself (in a browser: leaving the field).
    check(page.text_input(key=f"{B}.fill_missing.value.text").input("Elsewhere").run())
    content = text(page, "markdown")
    assert 'with "Elsewhere"' in content and 'with "Unknown"' not in content
    assert apply_button(page).key != old and versions(page) == 1
    assert cleaning_manager.get_preview(page.session_state).operation.value == "Elsewhere"


def test_one_preview_click_after_a_change_shows_the_new_settings(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    page.text_input(key=f"{B}.fill_missing.value.text").input("Not specified")
    preview(page)  # the change and the click arrive in the same rerun
    assert 'with "Not specified"' in text(page, "markdown")
    assert "settings changed" not in text(page, "info")
    apply(page)
    assert dataset_manager.get_cleaned(page.session_state)["city"].tolist()[2] == "Not specified"


def test_an_old_apply_click_never_applies_changed_settings(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    old = apply_button(page)
    page.text_input(key=f"{B}.fill_missing.value.text").input("Elsewhere")
    check(old.click().run())  # the old preview's Apply, clicked as the settings change
    assert versions(page) == 1 and not page.success
    assert 'with "Elsewhere"' in text(page, "markdown")
    apply(page)
    assert dataset_manager.get_cleaned(page.session_state)["city"].tolist()[2] == "Elsewhere"


def test_another_action_or_incomplete_settings_discard_the_preview(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    check(page.radio(key=f"{B}.category").set_value("Duplicates").run())  # another action
    assert "settings changed since the last preview" in text(page, "info")
    assert apply_button(page) is None
    assert cleaning_manager.get_preview(page.session_state) is None
    fill_city_with(page, "Unknown")
    preview(page)
    check(page.multiselect(key=f"{B}.fill_missing.columns.all").set_value([]).run())
    assert apply_button(page) is None
    assert cleaning_manager.get_preview(page.session_state) is None


def test_previews_do_not_survive_other_changes_of_the_data(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    store = page.session_state
    cleaning_manager.apply_preview(  # another change of the Cleaned data meanwhile
        store, cleaning_manager.create_preview(store, ChangeCase(("order_id",), "lower"))
    )
    check(page.run())  # the page reruns as usual
    assert apply_button(page) is None and cleaning_manager.get_preview(store) is None
    assert "Preview an action to see what it changes" in text(page, "caption")
    preview(page)  # previewing the current data works again
    assert apply_button(page) is not None
    assert "Applying creates Cleaned version 3" in text(page, "caption")


def test_stale_previews_are_rejected(page: AppTest) -> None:
    fill_city_with(page, "Unknown")
    preview(page)
    store = page.session_state
    stored = cleaning_manager.get_preview(store)
    other = cleaning_manager.create_preview(store, ChangeCase(("order_id",), "lower"))
    cleaning_manager.apply_preview(store, other)
    store[cleaning_manager.PREVIEW_KEY] = stored  # the old preview, now stale
    check(page.run())
    assert "data changed since this preview" in text(page, "warning")
    assert apply_button(page) is None
    assert versions(page) == 2  # only the other change


def test_no_op_actions_cannot_be_applied(page: AppTest) -> None:
    choose(page, "Text", "Trim spaces")
    check(page.multiselect(key=f"{B}.trim_whitespace.columns").set_value(["order_id"]).run())
    preview(page)
    assert "Nothing changes" in text(page, "markdown")
    assert "adds no step" in text(page, "info")
    assert apply_button(page) is None


def test_removing_duplicates_shows_the_removed_row(page: AppTest) -> None:
    choose(page, "Duplicates", "Remove duplicate rows")
    preview(page)
    assert "Removes 1 of 4 rows; 3 remain." in text(page, "markdown")
    (before,) = samples(page)  # After has no row left to show
    assert before.value.index.tolist() == [3]  # the removed row
    assert shaded(before) == {(0, name): "blue" for name in before.value.columns}
    assert not marked_columns(before)  # no column is changed
    assert "Shaded rows are the ones removed." in text(page, "caption")
    apply(page)
    assert len(dataset_manager.get_cleaned(page.session_state)) == 3


def test_renames_and_deletions_highlight_the_columns_concerned(page: AppTest) -> None:
    choose(page, "Columns", "Rename columns")
    check(page.multiselect(key=f"{B}.rename_columns.columns").set_value(["city"]).run())
    check(page.text_input(key=f"{B}.rename_columns.new.0.city").input("town").run())
    preview(page)
    before, after = samples(page)
    assert shaded_columns(before) == marked_columns(before) == {"city"}
    assert shaded_columns(after) == marked_columns(after) == {"town"}
    apply(page)
    before, after = samples(page)  # the applied result keeps the same highlighting
    assert shaded_columns(before) == {"city"} and shaded_columns(after) == {"town"}
    choose(page, "Columns", "Delete columns")
    check(page.multiselect(key=f"{B}.delete_columns.columns").set_value(["price", "town"]).run())
    preview(page)
    before, after = samples(page)
    assert shaded_columns(before) == marked_columns(before) == {"price", "town"}
    assert not shaded(after) and not marked_columns(after)


# --- Validation ----------------------------------------------------------------------


def test_invalid_settings_are_explained_before_previewing(page: AppTest) -> None:
    choose(page, "Numbers", "Multiply or divide")
    check(page.multiselect(key=f"{B}.scale_values.columns").set_value(["price"]).run())
    check(page.text_input(key=f"{B}.scale_values.factor").input("1,000").run())
    assert "is not a number" in text(page, "error")
    assert page.button(key="cleaning.preview").disabled
    check(page.text_input(key=f"{B}.scale_values.factor").input("0").run())
    assert "Multiplying by zero would erase every value" in text(page, "error")
    choose(page, "Columns", "Rename columns")
    check(page.multiselect(key=f"{B}.rename_columns.columns").set_value(["city"]).run())
    check(page.text_input(key=f"{B}.rename_columns.new.0.city").input(" town").run())
    assert "spaces at its start or end" in text(page, "error")


def test_refused_actions_show_the_reason_and_change_nothing(page: AppTest) -> None:
    choose(page, "Values and types", "Convert type")
    check(page.selectbox(key=f"{B}.convert_type.target").set_value(TargetType.INTEGER).run())
    check(page.multiselect(key=f"{B}.convert_type.columns").set_value(["amount"]).run())
    preview(page)
    error = text(page, "error")
    assert "cannot be converted to Integer" in error and '"N/A" (row 3)' in error
    assert versions(page) == 1 and apply_button(page) is None


def test_columns_are_offered_by_type(page: AppTest) -> None:
    choose(page, "Numbers", "Round numbers")
    assert page.multiselect(key=f"{B}.round_values.columns").options == ["price"]
    choose(page, "Text", "Change case")
    assert page.multiselect(key=f"{B}.change_case.columns").options == [
        "order_id",
        "amount",
        "city",
    ]


# --- Numeric warnings ----------------------------------------------------------------


def test_approximation_warnings_are_shown_and_applied(page: AppTest) -> None:
    choose(page, "Numbers", "Multiply or divide")
    check(page.multiselect(key=f"{B}.scale_values.columns").set_value(["price"]).run())
    check(page.radio(key=f"{B}.scale_values.operation").set_value("divide").run())
    check(page.text_input(key=f"{B}.scale_values.factor").input("3").run())
    preview(page)
    warning = text(page, "warning")
    assert "cannot be stored exactly" in warning
    assert "about 15 to 16 significant digits" in warning
    table = next(frame.value for frame in page.dataframe if "Exact result" in frame.value.columns)
    assert table["Exact result"].iloc[0] == "0.33333333333333333333..."
    apply(page)
    step = cleaning_manager.get_history(page.session_state)[-1]
    assert "cannot be stored exactly" in step.resolved_params["warnings"][0]
    assert "cannot be stored exactly" in text(page, "warning")  # kept in the applied result
    assert any("Exact result" in frame.value.columns for frame in page.dataframe)


def test_rounding_warns_that_digits_are_removed(page: AppTest) -> None:
    choose(page, "Numbers", "Multiply or divide")
    check(page.multiselect(key=f"{B}.scale_values.columns").set_value(["price"]).run())
    check(page.radio(key=f"{B}.scale_values.operation").set_value("divide").run())
    check(page.text_input(key=f"{B}.scale_values.factor").input("3").run())
    preview(page)
    apply(page)
    choose(page, "Numbers", "Round numbers")
    check(page.multiselect(key=f"{B}.round_values.columns").set_value(["price"]).run())
    preview(page)
    assert "Rounding changes 3 values" in text(page, "warning")


def test_selections_of_removed_columns_are_dropped(page: AppTest) -> None:
    choose(page, "Columns", "Delete columns")
    check(page.multiselect(key=f"{B}.delete_columns.columns").set_value(["city"]).run())
    preview(page)
    apply(page)
    assert page.multiselect(key=f"{B}.delete_columns.columns").value == []
    assert "city" not in page.multiselect(key=f"{B}.delete_columns.columns").options
