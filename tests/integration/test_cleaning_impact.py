"""The Quality Impact section of the Cleaning page (AppTest)."""

import json
from collections.abc import Callable, MutableMapping

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.columns import DeleteColumns, RenameColumns
from core.cleaning.conversion import ConvertType, TargetType
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.missing_values import DropMissingRows, FillMethod, FillMissing
from core.cleaning.replace import ReplaceValues
from core.cleaning.text import ChangeCase
from core.common.data_types import ImportOptions
from core.common.impact_types import QualityDimension
from core.common.rule_types import RangeParams, RequiredParams, RuleType, UniqueParams
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, quality_manager, session_manager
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
    """Each comparison card: (Cleaned value, difference)."""
    return {m.label: (m.value, m.delta or None) for m in app.metric if m.label in LABELS}


LABELS = (
    "Missing cells",
    "Duplicate rows",
    "Rows",
    "Columns",
    "Columns with missing cells",
    "Columns whose missing cells changed",
    "Repeated rows",
    "Duplicate groups",
    "Rows in duplicate groups",
    "Columns removed",
    "Columns added",
    "Type changed",
)


def captions(app: AppTest) -> str:
    return "\n".join(caption.value for caption in app.caption)


def dimension_control(app: AppTest):
    return next(w for w in app.get("button_group") if str(w.key).endswith(".dimension"))


def choose(app: AppTest, dimension: QualityDimension) -> AppTest:
    return check(dimension_control(app).set_value(dimension).run())


def control(app: AppTest, suffix: str):
    return next(w for w in app.get("button_group") if str(w.key).endswith(suffix))


def focus(app: AppTest):
    return next(w for w in app.multiselect if str(w.key).endswith(".focus"))


def table(app: AppTest) -> pd.DataFrame:
    expander = next(e for e in app.expander if e.label.startswith("All columns"))
    return expander.dataframe[0].value.set_index("Column")


def chart(app: AppTest):
    (element,) = list(app.get("plotly_chart"))
    return json.loads(element.proto.spec)


def chart_labels(app: AppTest) -> list[str]:
    return chart(app)["layout"]["yaxis"]["ticktext"]


# --- Overview (the default) ------------------------------------------------------------


def test_overview_is_the_default_with_the_four_counts(page: AppTest) -> None:
    assert "Quality Impact" in [s.value for s in page.subheader]
    assert dimension_control(page).value == QualityDimension.OVERVIEW
    assert dimension_control(page).options == [
        "Overview",
        "Missing values",
        "Duplicates",
        "Validity",
        "Consistency",
        "Structure",
    ]
    assert metrics(page) == {
        "Missing cells": ("2", None),
        "Duplicate rows": ("1", None),
        "Rows": ("4", None),
        "Columns": ("4", None),
    }
    assert "These counts are the same in Original and Cleaned." in [i.value for i in page.info]
    assert "Original: 2" in captions(page) and "No change." in captions(page)
    assert "not a quality score" in captions(page)
    assert not list(page.get("plotly_chart"))  # four counts on different scales: no chart


def test_switching_dimensions_changes_cards_chart_and_table_together(page: AppTest) -> None:
    apply(page, RemoveDuplicateRows())
    choose(page, QualityDimension.DUPLICATES)
    assert set(metrics(page)) == {"Repeated rows", "Duplicate groups", "Rows in duplicate groups"}
    assert chart(page)["data"][0]["y"] == [0, 1, 2]
    choose(page, QualityDimension.STRUCTURE)
    assert "Type changed" in metrics(page) and "Repeated rows" not in metrics(page)
    assert chart(page)["layout"]["yaxis"]["title"]["text"] == "Column status"
    choose(page, QualityDimension.MISSING_VALUES)
    assert "Columns with missing cells" in metrics(page)
    choose(page, QualityDimension.OVERVIEW)
    assert set(metrics(page)) == {"Missing cells", "Duplicate rows", "Rows", "Columns"}


# --- Missing values --------------------------------------------------------------------


def test_filling_values_lowers_the_missing_cells(page: AppTest) -> None:
    original = dataset_manager.get_original(page.session_state).copy(deep=True)
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert "1 fewer missing cell: filled, or removed." in captions(page)
    assert "Original · v1 compared with Cleaned · v2" in captions(page)
    choose(page, QualityDimension.MISSING_VALUES)
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert metrics(page)["Columns with missing cells"] == ("1", "-1")
    assert metrics(page)["Columns whose missing cells changed"] == ("1", None)
    assert "Share of all cells: 12.5% → 6.2%" in captions(page)
    assert table(page).loc["city"].to_dict() == {
        "Original": "1",
        "Original % of rows": "25.0%",
        "Cleaned": "0",
        "Cleaned % of rows": "0%",
        "Difference": "-1",
        "Status": "In both",
    }
    assert chart_labels(page) == ["city"]  # changed columns only, by default
    hover = chart(page)["data"][0]["customdata"][0]
    assert hover[1:] == ["1", " (25.0% of rows)"]  # the exact count and its share
    pd.testing.assert_frame_equal(dataset_manager.get_original(page.session_state), original)


def test_no_changed_columns_offers_all_columns(page: AppTest) -> None:
    choose(page, QualityDimension.MISSING_VALUES)
    assert "No column's missing cells changed" in "\n".join(i.value for i in page.info)
    assert not list(page.get("plotly_chart"))
    check(control(page, ".show").set_value("all").run())
    assert chart_labels(page) == ["amount", "city"]
    assert len(table(page)) == 4  # the table always lists every column


def test_focus_rescales_the_chart_to_the_chosen_columns(make_app) -> None:
    rows = ["note,city,code"] + [
        f"{'' if i < 80 else 'x'},{'' if i < 4 else 'Rome'},{'' if i < 2 else 'c'}"
        for i in range(90)
    ]
    app = open_page(make_app, csv="\n".join(rows) + "\n")
    apply(app, FillMissing(("city", "code", "note"), FillMethod.VALUE, "Unknown"))
    choose(app, QualityDimension.MISSING_VALUES)
    assert chart_labels(app) == ["note", "city", "code"]  # 80 missing cells first
    check(focus(app).set_value(["city", "code"]).run())
    assert chart_labels(app) == ["city", "code"]  # the axis now fits 4 and 2
    original = chart(app)["data"][0]
    assert max(original["x"]) == 4
    check(control(app, ".show").set_value("all").run())
    assert focus(app).value == ["city", "code"]  # still offered: kept


def test_a_deleted_column_is_absent_not_zero(page: AppTest) -> None:
    apply(page, DeleteColumns(("city",)))
    assert metrics(page)["Columns"] == ("3", "-1")
    assert metrics(page)["Missing cells"] == ("1", "-1")
    assert "part of the drop may come from them" in captions(page)  # not proof of quality
    choose(page, QualityDimension.MISSING_VALUES)
    city = table(page).loc["city"].to_dict()
    assert city == {
        "Original": "1",
        "Original % of rows": "25.0%",
        "Cleaned": "–",
        "Cleaned % of rows": "–",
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
    assert metrics(page)["Missing cells"] == ("2", None)  # the same cells, renamed
    choose(page, QualityDimension.MISSING_VALUES)
    shown = table(page)
    assert shown.loc["city", "Status"] == "Not in Cleaned (deleted or renamed)"
    assert shown.loc["town", "Status"] == "Only in Cleaned (new or renamed)"
    assert shown.loc["town", "Original"] == "–" and shown.loc["town", "Cleaned"] == "1"


def test_cleaning_can_add_missing_cells(page: AppTest) -> None:
    apply(page, ReplaceValues(("amount",), "N/A", None))  # placeholder text -> missing
    assert metrics(page)["Missing cells"] == ("3", "+1")
    assert "1 more missing cell, for example placeholder text" in captions(page)
    choose(page, QualityDimension.MISSING_VALUES)
    assert table(page).loc["amount", "Difference"] == "+1"


def test_an_empty_cleaned_dataset(make_app) -> None:
    app = open_page(make_app, csv="a,b\n1,\n2,\n")
    apply(app, DropMissingRows(("b",)))
    assert metrics(app)["Rows"] == ("0", "-2")
    assert metrics(app)["Missing cells"] == ("0", "-2")
    choose(app, QualityDimension.MISSING_VALUES)
    assert "Cleaned has no rows, so it has no missing cells." in captions(app)
    assert table(app).loc["b", "Cleaned % of rows"] == "–"  # no rows: no share
    choose(app, QualityDimension.DUPLICATES)
    assert metrics(app)["Repeated rows"] == ("0", None)
    choose(app, QualityDimension.STRUCTURE)
    assert metrics(app)["Rows"] == ("0", "-2") and metrics(app)["Type changed"] == ("0", None)


# --- Duplicates ------------------------------------------------------------------------


def test_removing_duplicates_changes_duplicates_and_rows(page: AppTest) -> None:
    apply(page, RemoveDuplicateRows())
    assert metrics(page)["Duplicate rows"] == ("0", "-1")
    assert metrics(page)["Rows"] == ("3", "-1")
    text = captions(page)
    assert "1 fewer repeated row: removed, or no longer identical." in text
    assert "1 row removed: a change of structure, not a quality measure." in text
    choose(page, QualityDimension.DUPLICATES)
    assert metrics(page) == {
        "Repeated rows": ("0", "-1"),
        "Duplicate groups": ("0", "-1"),
        "Rows in duplicate groups": ("0", "-2"),
    }
    table_rows = page.dataframe[-1].value.set_index("Measure")
    assert table_rows.loc["Rows in duplicate groups"].to_dict() == {
        "Original": "2",
        "Cleaned": "0",
        "Difference": "-2",
    }
    original, cleaned = chart(page)["data"]
    assert original["x"] == [1, 1, 2] and cleaned["x"] == [0, 0, 0]
    assert "There is no per-column duplicate measure." in captions(page)


def test_cleaning_can_add_duplicate_rows(make_app) -> None:
    app = open_page(make_app, csv="id,city\nA,paris\nA,PARIS\nA,Paris\nB,Rome\n")
    assert metrics(app)["Duplicate rows"] == ("0", None)
    apply(app, ChangeCase(("city",), "lower"))  # rows 1 to 3 become identical
    assert metrics(app)["Duplicate rows"] == ("2", "+2")
    assert "2 more repeated rows: rows became identical" in captions(app)
    choose(app, QualityDimension.DUPLICATES)
    assert metrics(app)["Duplicate groups"] == ("1", "+1")  # one set of three rows
    assert metrics(app)["Rows in duplicate groups"] == ("3", "+3")


def test_no_duplicates_anywhere(make_app) -> None:
    app = open_page(make_app, csv="id\nA\nB\n")
    choose(app, QualityDimension.DUPLICATES)
    assert "Neither dataset has duplicate rows." in [i.value for i in app.info]
    assert not list(app.get("plotly_chart"))


# --- Structure -------------------------------------------------------------------------


def test_structure_counts_each_column_change_once(page: AppTest) -> None:
    apply(page, ConvertType(("price",), TargetType.INTEGER))  # a type change
    apply(page, DeleteColumns(("amount",)))
    apply(page, RenameColumns((("city", "town"),)))
    choose(page, QualityDimension.STRUCTURE)
    assert metrics(page)["Columns"] == ("3", "-1")
    assert metrics(page)["Columns removed"] == ("2", None)  # amount, and city (renamed)
    assert metrics(page)["Columns added"] == ("1", None)  # town
    assert metrics(page)["Type changed"] == ("1", None)  # price: not removed + added
    shown = table(page)
    assert shown.loc["price"].to_dict() == {
        "Original type": "float64",
        "Cleaned type": "Int64",  # the nullable integer type
        "Status": "Type changed",
    }
    assert shown.loc["amount", "Cleaned type"] == "–"
    assert shown.loc["town", "Original type"] == "–" and shown.loc["town", "Status"] == (
        "Only in Cleaned"
    )
    statuses = chart_labels(page)
    assert statuses == ["Unchanged", "Type changed", "Not in Cleaned", "Only in Cleaned"]
    assert chart(page)["data"][0]["x"] == [1, 1, 2, 1]
    assert "neither better nor worse in themselves" in captions(page)


# --- Refresh, caching, and Original ----------------------------------------------------


def test_restore_and_reset_refresh_every_dimension(page: AppTest) -> None:
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))  # #1
    apply(page, RemoveDuplicateRows())  # #2
    choose(page, QualityDimension.DUPLICATES)
    assert metrics(page)["Repeated rows"] == ("0", "-1")
    first = cleaning_manager.get_history(page.session_state)[1].step_id
    check(page.button(key=f"{H}.restore.{first}").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    assert metrics(page)["Repeated rows"] == ("1", None)  # the selection is kept
    assert "compared with Cleaned · v4" in captions(page)
    choose(page, QualityDimension.OVERVIEW)
    assert metrics(page)["Rows"] == ("4", None) and metrics(page)["Missing cells"] == ("1", "-1")
    check(page.button(key=f"{H}.reset").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    assert all(delta is None for _, delta in metrics(page).values())
    assert "These counts are the same in Original and Cleaned." in [i.value for i in page.info]
    choose(page, QualityDimension.STRUCTURE)
    assert metrics(page)["Type changed"] == ("0", None)


def cleaned_entry(app: AppTest):
    return next(v for k, v in app.session_state[CACHE_KEY].items() if str(k).endswith("cleaned"))


def test_results_are_computed_lazily_and_cached_by_version(page: AppTest) -> None:
    first = cleaned_entry(page)
    assert set(first[1]) == {"counts"}  # the Overview needs only the counts
    check(page.radio(key="cleaning.builder.category").set_value("Text").run())  # any rerun
    assert cleaned_entry(page) is first  # not counted again
    choose(page, QualityDimension.DUPLICATES)
    assert set(cleaned_entry(page)[1]) == {"counts", "duplicates"}
    counts = cleaned_entry(page)[1]["counts"]
    choose(page, QualityDimension.OVERVIEW)
    assert cleaned_entry(page)[1]["counts"] is counts  # switching back reuses it
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    entries = page.session_state[CACHE_KEY]
    assert len(entries) == 2  # Original and the current Cleaned version only
    assert sorted(entry[0][2] for entry in entries.values()) == [1, 2]
    assert set(cleaned_entry(page)[1]) == {"counts"}  # the old version's parts are gone
    parts = [part for entry in entries.values() for part in entry[1].values()]
    assert not any(isinstance(part, pd.DataFrame) for part in parts)  # compact results only


def test_original_never_changes(page: AppTest) -> None:
    original = dataset_manager.get_original(page.session_state).copy(deep=True)
    for dimension in QualityDimension:
        choose(page, dimension)
    apply(page, DeleteColumns(("city",)))
    for dimension in QualityDimension:
        choose(page, dimension)
    pd.testing.assert_frame_equal(dataset_manager.get_original(page.session_state), original)


# --- Validity (Phase 2) ----------------------------------------------------------------

VALIDITY_CARDS = ("Rules compared", "Fewer violations", "More violations", "Not comparable")


def add_rule(app: AppTest, rule_type: RuleType, column: str, params, **options):
    return quality_manager.create_rule(
        Store(app.session_state), rule_type, column, params, **options
    )


def validity_cards(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in app.metric if m.label in VALIDITY_CARDS}


def rules_table(app: AppTest) -> pd.DataFrame:
    expander = next(e for e in app.expander if e.label.startswith("All rules"))
    return expander.dataframe[0].value.set_index("Rule")


def test_validity_without_rules_explains_where_to_add_them(page: AppTest) -> None:
    choose(page, QualityDimension.VALIDITY)
    assert "No enabled custom rules to compare" in "\n".join(i.value for i in page.info)
    assert not list(page.get("plotly_chart"))


def test_validity_compares_rule_violations(page: AppTest) -> None:
    add_rule(page, RuleType.REQUIRED, "city", RequiredParams())
    add_rule(page, RuleType.UNIQUE, "order_id", UniqueParams())
    apply(page, FillMissing(("city",), FillMethod.VALUE, "Unknown"))
    choose(page, QualityDimension.VALIDITY)
    assert validity_cards(page) == {
        "Rules compared": "2",
        "Fewer violations": "1",
        "More violations": "0",
        "Not comparable": "0",
    }
    table = rules_table(page)
    assert table.loc["Required · city", "Original"] == "1 of 4 failed"
    assert table.loc["Required · city", "Cleaned"] == "0 of 4 failed"
    assert table.loc["Required · city", "Difference"] == "-1"
    assert table.loc["Unique · order_id", "Difference"] == "0"
    spec = chart(page)
    original, cleaned = spec["data"]
    assert spec["layout"]["yaxis"]["ticktext"] == ["Unique · order_id", "Required · city"]
    assert original["x"] == [2, 1] and cleaned["x"] == [2, 0]
    assert cleaned["text"] == ["", "0"]  # zero violations are labelled 0
    assert cleaned["customdata"][1][2] == " of 4 checked (0%)"
    assert "not added up" in captions(page)


def test_a_rule_on_a_removed_column_is_not_comparable(page: AppTest) -> None:
    add_rule(page, RuleType.REQUIRED, "city", RequiredParams())
    apply(page, DeleteColumns(("city",)))
    choose(page, QualityDimension.VALIDITY)
    assert validity_cards(page)["Not comparable"] == "1"
    assert validity_cards(page)["Rules compared"] == "0"
    row = rules_table(page).loc["Required · city"]
    assert row["Cleaned"] == "Not evaluated: column not found"
    assert row["Difference"] == "–" and row["Status"] == "Evaluated in Original only"
    assert "renamed or removed" in row["Note"]
    spec = chart(page)
    assert spec["layout"]["yaxis"]["ticktext"] == ["Required · city · not evaluated in Cleaned"]
    assert spec["data"][1]["text"] == ["not evaluated"]  # no bar, never 0


def test_disabled_rules_are_left_out(page: AppTest) -> None:
    add_rule(page, RuleType.REQUIRED, "city", RequiredParams())
    add_rule(page, RuleType.UNIQUE, "order_id", UniqueParams(), enabled=False)
    choose(page, QualityDimension.VALIDITY)
    assert list(rules_table(page).index) == ["Required · city"]
    assert "1 disabled rule is not included" in captions(page)


def rule_results(app: AppTest, source: str):
    return next(v for k, v in app.session_state[CACHE_KEY].items() if str(k).endswith(source))[1][
        "rules"
    ]


def test_rule_results_are_cached_per_version_and_revision(page: AppTest) -> None:
    rule = add_rule(page, RuleType.RANGE, "price", RangeParams(minimum=2))
    choose(page, QualityDimension.VALIDITY)
    first = rule_results(page, "cleaned")
    assert list(first) == [(rule.rule_id, 1)]
    assert rules_table(page).loc["Range · price", "Cleaned"] == "2 of 4 failed"  # 1.0 twice
    check(page.radio(key="cleaning.builder.category").set_value("Text").run())  # any rerun
    assert rule_results(page, "cleaned")[(rule.rule_id, 1)] is first[(rule.rule_id, 1)]
    quality_manager.update_rule(
        Store(page.session_state), rule.rule_id, RuleType.RANGE, "price", RangeParams(minimum=3)
    )
    check(page.run())
    assert list(rule_results(page, "cleaned")) == [(rule.rule_id, 2)]  # the old revision is gone
    assert list(rule_results(page, "original")) == [(rule.rule_id, 2)]
    assert rules_table(page).loc["Range · price", "Cleaned"] == "3 of 4 failed"
    apply(page, RemoveDuplicateRows())
    assert rules_table(page).loc["Range · price", "Cleaned"] == "2 of 3 failed"
    assert set(rule_results(page, "cleaned")) == {(rule.rule_id, 2)}  # re-evaluated, v2


def test_validity_follows_restore_and_reset(page: AppTest) -> None:
    add_rule(page, RuleType.UNIQUE, "order_id", UniqueParams())
    apply(page, RemoveDuplicateRows())  # #1: no repeated order IDs left
    choose(page, QualityDimension.VALIDITY)
    assert rules_table(page).loc["Unique · order_id", "Cleaned"] == "0 of 3 failed"
    apply(page, DeleteColumns(("order_id",)))  # #2
    assert rules_table(page).loc["Unique · order_id", "Status"] == "Evaluated in Original only"
    first = cleaning_manager.get_history(page.session_state)[1].step_id
    check(page.button(key=f"{H}.restore.{first}").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    assert rules_table(page).loc["Unique · order_id", "Cleaned"] == "0 of 3 failed"
    check(page.button(key=f"{H}.reset").click().run())
    check(page.button(key=f"{H}.confirm").click().run())
    row = rules_table(page).loc["Unique · order_id"]
    assert row["Original"] == row["Cleaned"] == "2 of 4 failed" and row["Difference"] == "0"
