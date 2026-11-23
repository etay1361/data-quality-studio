"""The Consistency dimension of Quality Impact on the Cleaning page (AppTest)."""

import json
from collections.abc import Callable, MutableMapping

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.columns import DeleteColumns
from core.cleaning.conversion import ConvertType, TargetType
from core.cleaning.replace import ReplaceValues
from core.cleaning.text import ChangeCase, TrimWhitespace
from core.common.data_types import ImportOptions
from core.common.impact_types import ConsistencyMetric, QualityDimension
from core.ingestion.file_reader import SourceFile, read_dataset
from state import cleaning_manager, dataset_manager, session_manager
from views.cleaning_impact import CACHE_KEY

PAGE = "views/cleaning_page.py"
H = "cleaning.history"
CITIES = ["Paris", "paris", " Paris", "Rome", "Rome", "Paris"]
# city: Text with case and spacing variants. amount: Likely Numeric text with one "x".
# when: Likely Date text with one "soon". level: no dominant type (20 numbers, 4 words).
ROWS = [
    f"{CITIES[i % 6]},{'x' if i == 5 else i},{'soon' if i == 7 else '2025-01-02'},"
    f"{'low' if i % 6 == 0 else i}"
    for i in range(24)
]
CSV = "city,amount,when,level\n" + "\n".join(ROWS) + "\n"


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
    parsed = read_dataset(SourceFile("o.csv", csv.encode()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def apply(app: AppTest, operation) -> AppTest:
    store = Store(app.session_state)
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))
    return check(app.run())


def control(app: AppTest, suffix: str):
    return next(w for w in app.get("button_group") if str(w.key).endswith(suffix))


def choose(app: AppTest, dimension: QualityDimension) -> AppTest:
    return check(control(app, ".dimension").set_value(dimension).run())


@pytest.fixture
def page(make_app) -> AppTest:
    return choose(open_page(make_app), QualityDimension.CONSISTENCY)


CARDS = (
    "Formatting inconsistencies",
    "Type mismatches",
    "Columns compared",
    "Columns not comparable",
)


def cards(app: AppTest) -> dict[str, tuple[str, str | None]]:
    return {m.label: (m.value, m.delta or None) for m in app.metric if m.label in CARDS}


def captions(app: AppTest) -> str:
    return "\n".join(caption.value for caption in app.caption)


def table(app: AppTest) -> pd.DataFrame:
    expander = next(e for e in app.expander if e.label.startswith("All columns"))
    return expander.dataframe[0].value.set_index(["Column", "Measure"])


def chart(app: AppTest) -> dict:
    (element,) = list(app.get("plotly_chart"))
    return json.loads(element.proto.spec)


def consistency_part(app: AppTest, source: str):
    entry = next(v for k, v in app.session_state[CACHE_KEY].items() if str(k).endswith(source))
    return entry[1].get("consistency")


FORMATTING = ConsistencyMetric.FORMATTING.label
TYPES = ConsistencyMetric.TYPE_MISMATCHES.label


def test_consistency_shows_each_measured_column(page: AppTest) -> None:
    assert cards(page) == {
        "Formatting inconsistencies": ("8", None),  # "paris" x4 and " Paris" x4
        "Type mismatches": ("2", None),  # "x" in amount, "soon" in when
        "Columns compared": ("3", None),
        "Columns not comparable": ("0", None),
    }
    assert "Only the 1 column that Inconsistent Text measured in both" in captions(page)
    shown = table(page)
    assert shown.loc[("city", FORMATTING), "Original"] == "8"
    assert shown.loc[("amount", TYPES), "Cleaned"] == "1"
    level = shown.loc[("level", "–")]  # neither check measured it (no dominant type)
    assert level["Status"] == "Not checked in either"
    assert level["Original"] == level["Cleaned"] == "not measured"
    assert level["Note"] == (
        "Inconsistent Text: Mixed: checked by Mixed Types. "
        "Mixed Types: No dominant type: the values mix types (a review on the Quality page)."
    )
    spec = chart(page)
    assert spec["layout"]["yaxis"]["ticktext"] == ["city"]  # formatting, by default
    check(control(page, ".metric").set_value(ConsistencyMetric.TYPE_MISMATCHES).run())
    assert chart(page)["layout"]["yaxis"]["ticktext"] == ["amount", "when"]
    assert "Not detected: synonyms and abbreviations" in captions(page)


def test_changing_case_and_trimming_lower_formatting_inconsistencies(page: AppTest) -> None:
    apply(page, ChangeCase(("city",), "lower"))
    assert cards(page)["Formatting inconsistencies"] == ("4", "-4")  # " paris" remains
    apply(page, TrimWhitespace(("city",)))
    assert cards(page)["Formatting inconsistencies"] == ("0", "-8")
    assert "8 fewer cells: standardized, or removed with rows." in captions(page)
    assert cards(page)["Type mismatches"] == ("2", None)


def test_correcting_a_value_lowers_type_mismatches(page: AppTest) -> None:
    apply(page, ReplaceValues(("when",), "soon", "2025-01-03"))
    assert cards(page)["Type mismatches"] == ("1", "-1")
    assert table(page).loc[("when", TYPES), "Difference"] == "-1"


def test_a_deleted_column_is_not_a_drop(page: AppTest) -> None:
    apply(page, DeleteColumns(("city",)))
    assert cards(page)["Formatting inconsistencies"] == ("0", None)  # 0 columns compared
    assert "Only the 0 columns that Inconsistent Text measured in both" in captions(page)
    assert cards(page)["Columns not comparable"] == ("1", None)
    row = table(page).loc[("city", FORMATTING)]
    assert (row["Original"], row["Cleaned"], row["Status"]) == ("8", "–", "Not in Cleaned")
    labels = chart(page)["layout"]["yaxis"]["ticktext"]
    assert labels == ["city · not in Cleaned"]
    assert chart(page)["data"][1]["text"] == ["not measured"]  # no bar, never 0


def test_a_converted_column_is_measured_in_original_only(page: AppTest) -> None:
    apply(page, ReplaceValues(("amount",), "x", None))
    apply(page, ConvertType(("amount",), TargetType.DECIMAL))
    row = table(page).loc[("amount", TYPES)]
    assert row["Status"] == "Checked in Original only"
    assert row["Cleaned"] == "not measured" and row["Difference"] == "–"
    assert "Stored as Decimal: every value already has this type." in row["Note"]
    assert cards(page)["Type mismatches"] == ("1", None)  # only "when", unchanged
    assert cards(page)["Columns not comparable"] == ("1", None)


def test_a_reclassified_column_is_not_compared(page: AppTest) -> None:
    apply(page, ReplaceValues(("level",), "low", "0"))  # now Likely Numeric
    row = table(page).loc[("level", TYPES)]
    assert row["Original"] == "not measured" and row["Cleaned"] == "0"
    assert row["Status"] == "Checked in Cleaned only"
    assert "No dominant type" in row["Note"]
    assert cards(page)["Type mismatches"] == ("2", None)  # level is not added


def test_empty_states(make_app) -> None:
    numbers = open_page(make_app, csv="a,b\n1,2\n3,4\n")
    choose(numbers, QualityDimension.CONSISTENCY)
    assert "Neither check measured any column" in "\n".join(i.value for i in numbers.info)
    assert not cards(numbers) and not list(numbers.get("plotly_chart"))
    words = ["apple", "pear", "plum", "fig", "kiwi", "lime"] * 4
    clean = open_page(make_app, csv="fruit\n" + "\n".join(words) + "\n")
    choose(clean, QualityDimension.CONSISTENCY)
    assert "No formatting inconsistencies or type mismatches in either dataset." in [
        i.value for i in clean.info
    ]
    assert cards(clean)["Columns compared"] == ("1", None)


def test_restore_reset_and_caching(make_app) -> None:
    app = open_page(make_app)
    original = dataset_manager.get_original(app.session_state).copy(deep=True)
    assert consistency_part(app, "cleaned") is None  # nothing computed on the Overview
    choose(app, QualityDimension.CONSISTENCY)
    first = consistency_part(app, "cleaned")
    check(app.radio(key="cleaning.builder.category").set_value("Text").run())  # any rerun
    assert consistency_part(app, "cleaned") is first  # not checked again
    apply(app, ChangeCase(("city",), "lower"))  # #1
    apply(app, TrimWhitespace(("city",)))  # #2
    assert cards(app)["Formatting inconsistencies"] == ("0", "-8")
    step = cleaning_manager.get_history(app.session_state)[1].step_id
    check(app.button(key=f"{H}.restore.{step}").click().run())
    check(app.button(key=f"{H}.confirm").click().run())
    assert cards(app)["Formatting inconsistencies"] == ("4", "-4")
    check(app.button(key=f"{H}.reset").click().run())
    check(app.button(key=f"{H}.confirm").click().run())
    assert cards(app)["Formatting inconsistencies"] == ("8", None)
    original_part = consistency_part(app, "original")
    assert isinstance(original_part, tuple) and not any(
        isinstance(value, pd.DataFrame) for value in original_part
    )
    pd.testing.assert_frame_equal(dataset_manager.get_original(app.session_state), original)
