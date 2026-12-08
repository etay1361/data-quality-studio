"""Custom Rules on the Quality page through the full app (AppTest)."""

import copy
import dataclasses
import datetime as dt
import json
import re
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.common.data_types import DatasetSource, ImportOptions
from core.common.rule_types import AllowedValuesParams, RangeParams, RuleType
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, quality_manager, session_manager
from ui import quality_rules as rules_ui
from ui.styles import HIGHLIGHT_BACKGROUNDS

PAGE = "views/quality_page.py"
NEW = "quality.rule_builder.new"
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def text(app: AppTest, kind: str, *, raw: bool = False) -> str:
    """The text of every element of a kind; Markdown escapes removed unless ``raw``."""
    joined = "\n".join(str(element.value) for element in getattr(app, kind))
    return joined if raw else re.sub(r"\\(.)", r"\1", joined)


def button(app: AppTest, label: str):
    return next(widget for widget in app.button if widget.label == label)


def rules(app: AppTest) -> tuple:
    return quality_manager.list_rules(app.session_state)


def rule_table(app: AppTest) -> pd.DataFrame:
    return next(f.value for f in app.dataframe if "Rule" in f.value.columns).set_index("Rule")


@pytest.fixture
def sample_store(project_root: Path) -> dict:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    return store


@pytest.fixture
def page(make_app: Callable[[], AppTest], sample_store: dict) -> AppTest:
    app = make_app()
    for key, value in sample_store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    return check(app.run())


def open_builder(app: AppTest) -> AppTest:
    return check(button(app, "Add rule").click().run())


def build(
    app: AppTest,
    rule_type: RuleType,
    column: str,
    *,
    name: str = "",
    fill: Callable[[AppTest], None] | None = None,
) -> AppTest:
    """Fill the new-rule builder and save."""
    open_builder(app)
    if name:
        app.text_input(key=f"{NEW}.name").input(name)
    check(app.selectbox(key=f"{NEW}.type").set_value(rule_type).run())
    check(app.selectbox(key=f"{NEW}.column.{rule_type.value}").set_value(column).run())
    if fill:
        fill(app)
        check(app.run())
    return check(app.button(key=f"{NEW}.save").click().run())


def allowed(entries: str) -> Callable[[AppTest], None]:
    return lambda app: app.text_area(key=f"{NEW}.allowed_values.values").input(entries)


def stored(app: AppTest, key: str):
    """A session value, or None when the key is absent."""
    try:
        return app.session_state[key]
    except KeyError:
        return None


def select_rule(app: AppTest, label: str) -> AppTest:
    rule = next(rule for rule in rules(app) if rule.label == label)
    return check(app.selectbox(key="quality.rules.selected").set_value(rule.rule_id).run())


def run_selected(app: AppTest, label: str = "Run this rule") -> AppTest:
    return check(button(app, label).click().run())


def bump_cleaned(app: AppTest, data: pd.DataFrame) -> None:
    dataset = app.session_state[session_manager.ACTIVE_DATASET_KEY]
    app.session_state[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=data,
        versions=dataset_manager.DatasetVersions(
            dataset.versions.original, dataset.versions.cleaned + 1
        ),
    )


# --- Section and builders ------------------------------------------------------------


def test_the_section_is_separate_and_available_without_automatic_results(page) -> None:
    assert "Custom Rules" in [header.value for header in page.subheader]
    assert "No results yet for this dataset" in text(page, "info")
    assert "No custom rules yet" in text(page, "info")
    assert button(page, "Run enabled rules (0)").disabled
    assert "do not change the Quality Score" in text(page, "caption")


@pytest.mark.parametrize(
    ("rule_type", "column", "fill", "summary"),
    [
        (RuleType.REQUIRED, "city", None, "no settings"),
        (RuleType.UNIQUE, "order_id", None, "no settings"),
        (
            RuleType.RANGE,
            "quantity",
            lambda app: (
                app.text_input(key=f"{NEW}.range.min").input("1"),
                app.text_input(key=f"{NEW}.range.max").input("10.5"),
            ),
            "at least 1 and at most 10.5",
        ),
        (
            RuleType.ALLOWED_VALUES,
            "payment_method",
            lambda app: app.text_area(key=f"{NEW}.allowed_values.values").input(
                "Credit Card\nPayPal"
            ),
            'one of "Credit Card", "PayPal"',
        ),
        (
            RuleType.DATE,
            "order_date",
            lambda app: (
                app.selectbox(key=f"{NEW}.date.format").set_value("%Y-%m-%d"),
                app.date_input(key=f"{NEW}.date.latest").set_value(dt.date(2025, 6, 30)),
            ),
            "format YYYY-MM-DD, until 2025-06-30",
        ),
        (
            RuleType.TEXT,
            "order_id",
            lambda app: (
                app.text_input(key=f"{NEW}.text.starts").input("ORD-"),
                app.number_input(key=f"{NEW}.text.max").set_value(10),
            ),
            'at most 10 characters, starts with "ORD-"',
        ),
    ],
)
def test_each_rule_type_can_be_built_and_is_not_run(page, rule_type, column, fill, summary) -> None:
    build(page, rule_type, column, fill=fill)
    (rule,) = rules(page)
    assert (rule.rule_type, rule.column, rule.revision) == (rule_type, column, 1)
    table = rule_table(page)
    assert list(table.reset_index().columns) == [
        "Rule", "Type", "Column", "Enabled", "Validity", "Result", "Failed"
    ]  # fmt: skip
    assert table.loc[rule.label, "Result"] == "Not run"
    assert table.loc[rule.label, "Validity"] == "Valid"
    assert "It has not been run" in text(page, "success")
    select_rule(page, rule.label)
    assert summary in text(page, "caption")  # settings are shown in the rule panel
    for source in DatasetSource:
        assert quality_manager.get_rule_run(page.session_state, rule.rule_id, source) is None


def test_only_the_selected_types_inputs_are_shown(page) -> None:
    open_builder(page)
    keys = {widget.key for widget in page.text_input} | {w.key for w in page.text_area}
    assert not any(".range." in key or ".text." in key for key in keys)  # Required: none
    check(page.selectbox(key=f"{NEW}.type").set_value(RuleType.RANGE).run())
    keys = {widget.key for widget in page.text_input}
    assert {f"{NEW}.range.min", f"{NEW}.range.max"} <= keys
    assert not any(".text." in key for key in keys)


def test_only_compatible_columns_are_offered(page) -> None:
    open_builder(page)
    check(page.selectbox(key=f"{NEW}.type").set_value(RuleType.RANGE).run())
    range_columns = page.selectbox(key=f"{NEW}.column.range").options
    assert "quantity" in range_columns and "unit_price" in range_columns
    assert "city" not in range_columns and "order_id" not in range_columns
    check(page.selectbox(key=f"{NEW}.type").set_value(RuleType.TEXT).run())
    text_columns = page.selectbox(key=f"{NEW}.column.text").options
    assert "city" in text_columns and "unit_price" not in text_columns


def test_unusable_settings_show_errors_and_save_nothing(page) -> None:
    build(
        page,
        RuleType.RANGE,
        "quantity",
        fill=lambda app: app.text_input(key=f"{NEW}.range.min").input("1,000"),
    )
    assert "is not a number" in text(page, "error")
    assert rules(page) == ()
    check(page.text_input(key=f"{NEW}.range.min").input("").run())
    check(page.button(key=f"{NEW}.save").click().run())
    assert "Enter a minimum, a maximum, or both." in text(page, "error")
    assert rules(page) == ()


def test_allowed_values_follow_the_column_type(page) -> None:
    build(page, RuleType.ALLOWED_VALUES, "unit_price", fill=allowed("38.44\ncheap"))
    assert '"cheap" is not a number' in text(page, "error")
    assert rules(page) == ()
    check(page.button(key=f"{NEW}.cancel").click().run())
    build(page, RuleType.ALLOWED_VALUES, "order_id", fill=allowed("007\nORD-100001"))
    (rule,) = rules(page)
    assert rule.params == AllowedValuesParams(("007", "ORD-100001"))  # text stays text
    assert "read as text, exactly as typed" not in text(page, "caption")  # builder closed


def test_duplicate_names_are_refused_but_distinct_names_allow_twins(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.REQUIRED, "city")
    assert 'A rule named "Required · city" already exists' in text(page, "error")
    assert len(rules(page)) == 1
    page.text_input(key=f"{NEW}.name").input("City present")
    check(page.button(key=f"{NEW}.save").click().run())
    assert [rule.label for rule in rules(page)] == ["Required · city", "City present"]


def test_an_ambiguous_date_format_is_flagged_before_saving(make_app) -> None:
    store: dict = {}
    session_manager.initialize_session(store)
    csv = "when\n" + "".join(f"0{n}/0{n + 1}/2025\n" for n in range(1, 8))
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("d.csv", csv.encode()), ImportOptions())
    )
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    check(app.run())
    open_builder(app)
    check(app.selectbox(key=f"{NEW}.type").set_value(RuleType.DATE).run())
    check(app.selectbox(key=f"{NEW}.column.date").set_value("when").run())
    assert "DD/MM/YYYY or MM/DD/YYYY" in text(app, "warning")
    check(app.selectbox(key=f"{NEW}.date.format").set_value("%d/%m/%Y").run())
    assert "DD/MM/YYYY or MM/DD/YYYY" not in text(app, "warning")


# --- Managing rules ------------------------------------------------------------------


def test_editing_prefills_and_increases_the_revision(page) -> None:
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("10"))  # fmt: skip
    (rule,) = rules(page)
    select_rule(page, "Qty")
    check(button(page, "Edit").click().run())
    prefix = f"quality.rule_builder.{rule.rule_id}.1"
    assert page.text_input(key=f"{prefix}.name").value == "Qty"
    assert page.text_input(key=f"{prefix}.range.max").value == "10"
    page.text_input(key=f"{prefix}.range.max").input("20")
    check(page.button(key=f"{prefix}.save").click().run())
    (edited,) = rules(page)
    assert (edited.rule_id, edited.revision, edited.params) == (
        rule.rule_id,
        2,
        RangeParams(None, 20),
    )
    assert "It has not been run" in text(page, "success")


def test_deleting_needs_confirmation(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    check(button(page, "Delete").click().run())
    assert "Delete Required · city?" in text(page, "warning")
    check(page.button(key="quality.rules.delete.cancel").click().run())
    assert len(rules(page)) == 1
    check(button(page, "Delete").click().run())
    check(page.button(key="quality.rules.delete.confirm").click().run())
    assert rules(page) == ()
    assert "Deleted Required · city." in text(page, "success")


def test_disabling_never_runs_and_run_enabled_skips_disabled_rules(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.UNIQUE, "order_id")
    first, second = rules(page)
    select_rule(page, first.label)
    check(page.toggle(key=f"quality.rules.enabled.{first.rule_id}.True").set_value(False).run())
    assert not quality_manager.get_rule(page.session_state, first.rule_id).enabled
    assert "disabled. It was not run." in text(page, "success")
    assert quality_manager.get_rule_run(page.session_state, first.rule_id, CLEANED) is None
    check(button(page, "Run enabled rules (1)").click().run())
    assert quality_manager.get_rule_run(page.session_state, first.rule_id, CLEANED) is None
    assert quality_manager.get_rule_run(page.session_state, second.rule_id, CLEANED) is not None
    table = rule_table(page)
    assert table.loc[first.label, "Enabled"] == "No"
    assert table.loc[first.label, "Result"] == "Not run"


def test_a_disabled_rule_runs_only_as_an_explicit_manual_run(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    (rule,) = rules(page)
    select_rule(page, rule.label)
    check(page.toggle(key=f"quality.rules.enabled.{rule.rule_id}.True").set_value(False).run())
    assert "Run this rule" not in [widget.label for widget in page.button]
    assert "runs it manually this one time; it stays disabled" in text(page, "caption")
    run_selected(page, "Run once (rule is disabled)")
    assert "This was a manual run; the rule stays disabled." in text(page, "success")
    assert not quality_manager.get_rule(page.session_state, rule.rule_id).enabled
    assert rule_table(page).loc[rule.label, "Result"] == "Failed"


# --- Results -------------------------------------------------------------------------


def test_running_one_rule_shows_counts_reasons_and_paginated_rows(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    table = rule_table(page)
    row = table.loc["Required · city"]
    assert (row["Result"], row["Failed"]) == ("Failed", 30)  # current: no Outdated mark
    metrics = {metric.label: metric.value for metric in page.metric}
    assert (metrics["Checked"], metrics["Passed"], metrics["Failed"]) == ("1,000", "970", "30")
    assert metrics["Not Evaluated"] == "0"
    assert "Run on **Cleaned · v1** at" in text(page, "caption")
    assert "rule revision 1" in text(page, "caption")
    reasons = next(f.value for f in page.dataframe if list(f.value.columns) == ["Reason", "Values"])
    assert reasons.to_dict("list") == {"Reason": ["missing value"], "Values": [30]}
    failing = next(
        f.value for f in page.dataframe if "Row" in f.value.columns and "city" in f.value.columns
    )
    assert len(failing) == 25 and failing["city"].isna().all()
    assert "Rows 1–25 of 30" in text(page, "caption")
    page_box = next(w for w in page.number_input if w.label.startswith("Failing rows page"))
    check(page_box.set_value(2).run())
    failing = next(
        f.value for f in page.dataframe if "Row" in f.value.columns and "city" in f.value.columns
    )
    assert len(failing) == 5


def test_results_belong_to_the_selected_source(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    check(page.radio(key="quality.source").set_value(ORIGINAL).run())
    assert rule_table(page).loc["Required · city", "Result"] == "Not run"
    assert "has not been run on Original · v1" in text(page, "caption")
    run_selected(page)
    for source in DatasetSource:
        run = quality_manager.get_rule_run(page.session_state, rules(page)[0].rule_id, source)
        assert run.result.identity.source is source


def test_outdated_results_keep_the_summary_without_rows(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    bump_cleaned(page, dataset_manager.get_cleaned(page.session_state).iloc[:900])
    check(page.run())
    assert rule_table(page).loc["Required · city", "Result"] == "Failed · Outdated"
    warning = text(page, "warning")
    assert "Outdated." in warning and "The data has changed" in warning
    assert "Cleaned · v1" in warning
    assert not any("Row" in f.value.columns and "city" in f.value.columns for f in page.dataframe)
    assert {m.label: m.value for m in page.metric}["Failed"] == "30"  # historical summary


def test_editing_outdates_results_as_rule_changed(page) -> None:
    build(
        page,
        RuleType.RANGE,
        "quantity",
        fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("3"),
    )
    (rule,) = rules(page)
    select_rule(page, rule.label)
    run_selected(page)
    check(button(page, "Edit").click().run())
    prefix = f"quality.rule_builder.{rule.rule_id}.1"
    page.text_input(key=f"{prefix}.range.max").input("4")
    check(page.button(key=f"{prefix}.save").click().run())
    assert "The rule was edited since it was run." in text(page, "warning")


def test_invalid_rules_are_explained_and_kept(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    renamed = dataset_manager.get_cleaned(page.session_state).rename(columns={"city": "town"})
    bump_cleaned(page, renamed)
    check(page.run())
    select_rule(page, "Required · city")
    assert rule_table(page).loc["Required · city", "Validity"] == "Invalid: column not found"
    assert "Invalid on Cleaned · v2." in text(page, "warning")
    assert "never applied to another column" in text(page, "warning")
    run_selected(page)
    assert rule_table(page).loc["Required · city", "Result"] == "Not Evaluated (invalid rule)"
    check(page.radio(key="quality.source").set_value(ORIGINAL).run())
    assert rule_table(page).loc["Required · city", "Validity"] == "Valid"


def test_user_text_is_shown_literally(page) -> None:
    build(page, RuleType.REQUIRED, "city", name="**bold** :red[x] [link](y)")
    select_rule(page, "**bold** :red[x] [link](y)")
    markdown = text(page, "markdown", raw=True)
    assert "\\*\\*bold\\*\\* \\:red\\[x\\] \\[link\\]\\(y\\)" in markdown
    assert "**bold** :red[x]" not in markdown


# --- Regression: automatic checks are untouched ---------------------------------------


def test_rules_never_change_automatic_results_score_or_reviews(page) -> None:
    check(page.button(key="quality.run").click().run())
    automatic = quality_manager.get_run(page.session_state, CLEANED)
    reviews = copy.deepcopy(stored(page, quality_manager.REVIEWS_KEY))
    score = {m.label: m.value for m in page.metric}["Quality Score"]
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    check(button(page, "Run enabled rules (1)").click().run())
    assert quality_manager.get_run(page.session_state, CLEANED) is automatic
    assert {m.label: m.value for m in page.metric}["Quality Score"] == score == "97.5"
    assert stored(page, quality_manager.REVIEWS_KEY) == reviews
    assert len(page.data_editor) == 1  # the Issue Explorer is still there


def test_the_builder_explains_allowed_values_on_a_mixed_column(make_app, make_xlsx) -> None:
    content = make_xlsx({"Sheet": [["size"], [5], ["5"], ["large"], [7], ["small"], [None]]})
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile("sizes.xlsx", content), ImportOptions(sheet_name="Sheet"))
    dataset_manager.import_dataset(store, parsed)
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page(PAGE)
    check(app.run())
    open_builder(app)
    check(app.selectbox(key=f"{NEW}.type").set_value(RuleType.ALLOWED_VALUES).run())
    check(app.selectbox(key=f"{NEW}.column.allowed_values").set_value("size").run())
    note = text(app, "info")
    assert "mixes text with other kinds of values" in note
    assert "the number 5 does not match the entry 5" in note
    check(app.selectbox(key=f"{NEW}.type").set_value(RuleType.REQUIRED).run())
    assert "mixes text with other kinds" not in text(app, "info")  # Allowed Values only


def test_text_columns_get_no_mixed_column_note(page) -> None:
    open_builder(page)
    check(page.selectbox(key=f"{NEW}.type").set_value(RuleType.ALLOWED_VALUES).run())
    check(page.selectbox(key=f"{NEW}.column.allowed_values").set_value("city").run())
    assert "mixes text with other kinds" not in text(page, "info")


# --- Milestone 4 QA: edge cases ---------------------------------------------------------


def test_a_column_without_values_is_not_evaluated_not_passed(page) -> None:
    build(
        page,
        RuleType.RANGE,
        "gift_message",
        fill=lambda app: app.text_input(key=f"{NEW}.range.min").input("0"),
    )
    select_rule(page, "Range · gift_message")
    run_selected(page)
    assert rule_table(page).loc["Range · gift_message", "Result"] == (
        "Not Evaluated (no values to check)"
    )
    assert "every value is missing" in text(page, "info")
    metrics = {metric.label: metric.value for metric in page.metric}
    assert (metrics["Checked"], metrics["Not Evaluated"]) == ("0", "1,000")


def test_missing_values_are_not_evaluated_except_by_required(page) -> None:
    build(
        page,
        RuleType.TEXT,
        "city",
        fill=lambda app: app.number_input(key=f"{NEW}.text.min").set_value(2),
    )
    select_rule(page, "Text · city")
    run_selected(page)
    metrics = {metric.label: metric.value for metric in page.metric}
    assert (metrics["Checked"], metrics["Not Evaluated"]) == ("970", "30")


def test_replacing_the_dataset_clears_rules_results_and_open_dialogs(page, project_root) -> None:
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    check(button(page, "Delete").click().run())  # leave a confirmation open
    check(button(page, "Add rule").click().run())  # and the builder
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    parsed = read_dataset(SourceFile("again.csv", path.read_bytes()), ImportOptions())
    store: dict = {key: page.session_state[key] for key in page.session_state}
    dataset_manager.import_dataset(store, parsed, confirm_replace=True)
    for key in list(page.session_state):
        if key not in store:
            del page.session_state[key]
    for key, value in store.items():
        page.session_state[key] = value
    check(page.run())
    assert rules(page) == ()
    assert "No custom rules yet" in text(page, "info")
    assert "Delete Required" not in text(page, "warning")
    assert not any(widget.key == f"{NEW}.save" for widget in page.button)


def test_editing_a_rule_whose_column_is_gone_never_picks_another(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    (rule,) = rules(page)
    renamed = dataset_manager.get_cleaned(page.session_state).rename(columns={"city": "town"})
    bump_cleaned(page, renamed)
    check(page.run())
    select_rule(page, rule.label)
    check(button(page, "Edit").click().run())
    prefix = f"quality.rule_builder.{rule.rule_id}.1"
    assert "is not available for Required rules on Cleaned · v2" in text(page, "warning")
    column = page.selectbox(key=f"{prefix}.column.required")
    assert column.value is None and "town" in column.options
    assert page.button(key=f"{prefix}.save").disabled
    check(column.set_value("town").run())
    check(page.button(key=f"{prefix}.save").click().run())
    (fixed,) = rules(page)
    assert (fixed.column, fixed.revision) == ("town", 2)
    assert rule_table(page).loc["Required · town", "Validity"] == "Valid"


def test_the_builder_starts_empty_after_a_save(page) -> None:
    build(page, RuleType.RANGE, "quantity", name="Limits",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("9"))  # fmt: skip
    open_builder(page)
    assert page.text_input(key=f"{NEW}.name").value == ""
    assert page.selectbox(key=f"{NEW}.type").value is RuleType.REQUIRED


def test_cancelling_a_delete_keeps_results(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    (rule,) = rules(page)
    select_rule(page, rule.label)
    run_selected(page)
    check(button(page, "Delete").click().run())
    check(page.button(key="quality.rules.delete.cancel").click().run())
    assert quality_manager.get_rule_run(page.session_state, rule.rule_id, CLEANED) is not None
    assert rule_table(page).loc[rule.label, "Result"] == "Failed"


def test_batch_runs_use_the_selected_source_only(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    (rule,) = rules(page)
    check(page.radio(key="quality.source").set_value(ORIGINAL).run())
    check(button(page, "Run enabled rules (1)").click().run())
    assert "on Original · v1" in text(page, "success")
    assert quality_manager.get_rule_run(page.session_state, rule.rule_id, ORIGINAL) is not None
    assert quality_manager.get_rule_run(page.session_state, rule.rule_id, CLEANED) is None


def test_choosing_another_rule_cancels_a_pending_delete(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.UNIQUE, "order_id")
    select_rule(page, "Required · city")
    check(button(page, "Delete").click().run())
    assert "Delete Required · city?" in text(page, "warning")
    select_rule(page, "Unique · order_id")
    select_rule(page, "Required · city")
    assert "Delete Required · city?" not in text(page, "warning")
    assert len(rules(page)) == 2


# --- Editing an existing rule (BUG-001) ------------------------------------------------


def edit(app: AppTest, label: str) -> tuple[AppTest, str]:
    """Select a rule and open its editor; returns the editor's key prefix."""
    select_rule(app, label)
    check(button(app, "Edit").click().run())
    rule = next(rule for rule in rules(app) if rule.label == label)
    return app, f"quality.rule_builder.{rule.rule_id}.{rule.revision}"


EDITED_TYPES = [
    (RuleType.REQUIRED, "city", None, {}),
    (RuleType.UNIQUE, "order_id", None, {}),
    (
        RuleType.RANGE,
        "quantity",
        lambda app: (
            app.text_input(key=f"{NEW}.range.min").input("1"),
            app.text_input(key=f"{NEW}.range.max").input("10"),
        ),
        {("text_input", "range.min"): "1", ("text_input", "range.max"): "10"},
    ),
    (
        RuleType.ALLOWED_VALUES,
        "payment_method",
        lambda app: (
            app.text_area(key=f"{NEW}.allowed_values.values").input("Credit Card\nPayPal"),
            app.checkbox(key=f"{NEW}.allowed_values.case").check(),
        ),
        {
            ("text_area", "allowed_values.values"): "Credit Card\nPayPal",
            ("checkbox", "allowed_values.case"): True,
            ("checkbox", "allowed_values.trim"): False,
        },
    ),
    (
        RuleType.DATE,
        "order_date",
        lambda app: (
            app.selectbox(key=f"{NEW}.date.format").set_value("%Y-%m-%d"),
            app.date_input(key=f"{NEW}.date.earliest").set_value(dt.date(2025, 1, 1)),
        ),
        {
            ("selectbox", "date.format"): "%Y-%m-%d",
            ("date_input", "date.earliest"): dt.date(2025, 1, 1),
            ("date_input", "date.latest"): None,
        },
    ),
    (
        RuleType.TEXT,
        "order_id",
        lambda app: (
            app.number_input(key=f"{NEW}.text.max").set_value(10),
            app.text_input(key=f"{NEW}.text.starts").input("ORD-"),
            app.checkbox(key=f"{NEW}.text.case").check(),
        ),
        {
            ("number_input", "text.max"): 10,
            ("number_input", "text.min"): None,
            ("text_input", "text.starts"): "ORD-",
            ("text_input", "text.contains"): "",
            ("checkbox", "text.case"): True,
        },
    ),
]


@pytest.mark.parametrize(
    ("rule_type", "column", "fill", "expected"),
    EDITED_TYPES,
    ids=[case[0].value for case in EDITED_TYPES],
)
def test_edit_opens_the_rule_in_its_panel_with_every_setting(
    page, rule_type, column, fill, expected
) -> None:
    build(page, rule_type, column, name="Mine", fill=fill)
    (rule,) = rules(page)
    _, prefix = edit(page, "Mine")
    assert "**Edit rule: Mine**" in text(page, "markdown", raw=True)
    assert page.text_input(key=f"{prefix}.name").value == "Mine"
    assert page.selectbox(key=f"{prefix}.type").value is rule_type
    assert page.selectbox(key=f"{prefix}.column.{rule_type.value}").value == column
    for (kind, suffix), value in expected.items():
        assert getattr(page, kind)(key=f"{prefix}.{suffix}").value == value, suffix
    labels = [widget.label for widget in page.button]
    assert "Edit" not in labels and "Run this rule" not in labels  # replaced while editing
    assert not any(widget.key == f"{NEW}.save" for widget in page.button)  # one builder
    check(page.button(key=f"{prefix}.save").click().run())  # saved unchanged
    assert rules(page) == (rule,)  # same identity, same revision: nothing changed
    assert "Nothing changed: Mine is as it was." in text(page, "success")


def test_saving_an_edit_updates_the_same_rule_and_leaves_others(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("100"))  # fmt: skip
    city, qty = rules(page)
    _, prefix = edit(page, "Qty")
    page.text_input(key=f"{prefix}.name").input("Small orders")
    page.text_input(key=f"{prefix}.range.max").input("2")
    check(page.button(key=f"{prefix}.save").click().run())
    assert rules(page)[0] == city  # untouched, in place
    edited = rules(page)[1]
    assert (edited.rule_id, edited.revision, edited.label) == (qty.rule_id, 2, "Small orders")
    assert edited.params == RangeParams(None, 2) and edited.enabled
    assert len(rules(page)) == 2  # updated, not duplicated
    assert "Rule updated: Small orders. It has not been run." in text(page, "success")
    assert not any("rule_builder" in (widget.key or "") for widget in page.button)  # closed


def test_quality_runs_after_an_edit_use_the_new_settings(page) -> None:
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("1000"))  # fmt: skip
    (rule,) = rules(page)
    select_rule(page, "Qty")
    run_selected(page)
    before = quality_manager.get_rule_run(page.session_state, rule.rule_id, CLEANED)
    _, prefix = edit(page, "Qty")
    page.text_input(key=f"{prefix}.range.max").input("1")
    check(page.button(key=f"{prefix}.save").click().run())
    run_selected(page)
    after = quality_manager.get_rule_run(page.session_state, rule.rule_id, CLEANED)
    data = dataset_manager.get_cleaned(page.session_state)
    quantity = pd.to_numeric(data["quantity"], errors="coerce")
    assert after.result.revision == 2 and rules(page)[0].params == RangeParams(None, 1)
    above = {count.reason.value: count.count for count in after.result.failure_counts}
    assert above["above maximum"] == int((quantity > 1).sum())  # the new maximum, 1
    assert after.result.failed > before.result.failed


def test_an_edit_is_validated_like_a_new_rule_and_kept_open(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("10"))  # fmt: skip
    (_, qty) = rules(page)
    _, prefix = edit(page, "Qty")
    page.text_input(key=f"{prefix}.range.min").input("20")
    check(page.button(key=f"{prefix}.save").click().run())
    assert "The minimum must not be greater than the maximum." in text(page, "error")
    page.text_input(key=f"{prefix}.range.min").input("abc")
    check(page.button(key=f"{prefix}.save").click().run())
    assert "is not a number" in text(page, "error")
    page.text_input(key=f"{prefix}.range.min").input("")
    page.text_input(key=f"{prefix}.name").input("Required · city")  # another rule's name
    check(page.button(key=f"{prefix}.save").click().run())
    assert 'A rule named "Required · city" already exists' in text(page, "error")
    assert rules(page)[1] == qty  # nothing was saved
    assert page.text_input(key=f"{prefix}.name").value == "Required · city"  # still open


def test_cancel_discards_changes_and_reopening_shows_the_saved_rule(page) -> None:
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("10"))  # fmt: skip
    (rule,) = rules(page)
    _, prefix = edit(page, "Qty")
    page.text_input(key=f"{prefix}.name").input("Changed")
    page.text_input(key=f"{prefix}.range.max").input("99")
    check(page.selectbox(key=f"{prefix}.type").set_value(RuleType.UNIQUE).run())
    check(page.button(key=f"{prefix}.cancel").click().run())
    assert rules(page) == (rule,)
    assert "Editing cancelled: Qty is unchanged." in text(page, "success")
    assert button(page, "Edit")  # the actions are back
    check(button(page, "Edit").click().run())  # no stale inputs from the cancelled edit
    assert page.text_input(key=f"{prefix}.name").value == "Qty"
    assert page.selectbox(key=f"{prefix}.type").value is RuleType.RANGE
    assert page.text_input(key=f"{prefix}.range.max").value == "10"


def test_repeated_edits_each_start_from_the_latest_revision(page) -> None:
    build(page, RuleType.RANGE, "quantity", name="Qty",
          fill=lambda app: app.text_input(key=f"{NEW}.range.max").input("10"))  # fmt: skip
    (rule,) = rules(page)
    for revision, maximum in ((1, "20"), (2, "30"), (3, "40")):
        _, prefix = edit(page, "Qty")
        assert prefix.endswith(f".{revision}")
        assert page.text_input(key=f"{prefix}.range.max").value == str(int(maximum) - 10)
        page.text_input(key=f"{prefix}.range.max").input(maximum)
        check(page.button(key=f"{prefix}.save").click().run())
    (edited,) = rules(page)
    assert (edited.rule_id, edited.revision, edited.params) == (
        rule.rule_id,
        4,
        RangeParams(None, 40),
    )


def test_choosing_another_rule_closes_the_editor(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    build(page, RuleType.UNIQUE, "order_id")
    city, unique = rules(page)
    _, prefix = edit(page, city.label)
    page.text_input(key=f"{prefix}.name").input("Typed but not saved")
    select_rule(page, unique.label)  # the panel now shows another rule
    assert not any("rule_builder" in (widget.key or "") for widget in page.button)
    assert button(page, "Edit")  # Unique's own actions
    select_rule(page, city.label)
    assert button(page, "Edit")  # closed, not reopened
    check(button(page, "Edit").click().run())
    assert page.text_input(key=f"{prefix}.name").value == ""  # unsaved input discarded
    assert rules(page) == (city, unique)


def test_add_rule_and_edit_never_open_two_builders(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    (rule,) = rules(page)
    _, prefix = edit(page, rule.label)
    open_builder(page)
    assert not any(widget.key == f"{prefix}.save" for widget in page.button)
    assert any(widget.key == f"{NEW}.save" for widget in page.button)
    check(button(page, "Edit").click().run())
    assert not any(widget.key == f"{NEW}.save" for widget in page.button)
    assert any(widget.key == f"{prefix}.save" for widget in page.button)


def test_editing_on_original_uses_original_columns(page) -> None:
    build(page, RuleType.REQUIRED, "city")
    check(page.radio(key="quality.source").set_value(ORIGINAL).run())
    (rule,) = rules(page)
    _, prefix = edit(page, rule.label)
    check(page.selectbox(key=f"{prefix}.type").set_value(RuleType.RANGE).run())
    check(page.selectbox(key=f"{prefix}.column.range").set_value("quantity").run())
    page.text_input(key=f"{prefix}.range.max").input("5")
    check(page.button(key=f"{prefix}.save").click().run())
    (edited,) = rules(page)
    assert (edited.rule_id, edited.rule_type, edited.column) == (
        rule.rule_id,
        RuleType.RANGE,
        "quantity",
    )


# --- Failing rows: the rule's column is highlighted -----------------------------------


def failing_rows_element(app: AppTest):
    return next(
        element
        for element in app.dataframe
        if "Row" in element.value.columns and "order_id" in element.value.columns
    )


def shaded_columns(element) -> set[str]:
    """Columns whose cells carry the warning tint in the rendered table's CSS."""
    styles = element.proto.arrow_data.styler.styles
    columns = list(element.value.columns)
    shaded = set()
    for rule in styles.split("}"):
        if HIGHLIGHT_BACKGROUNDS["warning"] in rule:
            shaded |= {columns[int(n)] for n in re.findall(r"_col(\d+)", rule)}
    return shaded


@pytest.mark.parametrize(
    ("rule_type", "column", "fill"),
    [
        (RuleType.REQUIRED, "city", None),
        (RuleType.UNIQUE, "customer_id", None),
        (RuleType.RANGE, "quantity", lambda app: app.text_input(key=f"{NEW}.range.max").input("2")),
        (RuleType.ALLOWED_VALUES, "payment_method", allowed("Credit Card")),
        (
            RuleType.DATE,
            "order_date",
            lambda app: app.date_input(key=f"{NEW}.date.latest").set_value(dt.date(2025, 3, 1)),
        ),
        (
            RuleType.TEXT,
            "product_name",
            lambda app: app.number_input(key=f"{NEW}.text.max").set_value(8),
        ),
    ],
)
def test_failing_rows_highlight_the_rule_column(page, rule_type, column, fill) -> None:
    build(page, rule_type, column, fill=fill)
    (rule,) = rules(page)
    select_rule(page, rule.label)
    run_selected(page)
    element = failing_rows_element(page)
    data = dataset_manager.get_cleaned(page.session_state)
    assert list(element.value.columns) == ["Row", *data.columns]  # every column, in order
    assert shaded_columns(element) == {column}
    config = json.loads(element.proto.columns)
    assert config[column]["label"] == f"\u26a0 {column}"
    assert all(name == column or "label" not in settings for name, settings in config.items())
    assert f"The rule's column, ` {column} `, is marked" in text(page, "caption")
    failing = quality_manager.get_rule_run(page.session_state, rule.rule_id, CLEANED)
    expected = (failing.result.failing_rows[:25] + 1).tolist()
    assert element.value["Row"].tolist() == expected  # row numbers unchanged


def test_highlight_survives_pagination_and_leaves_data_unchanged(page) -> None:
    before = dataset_manager.get_cleaned(page.session_state).copy()
    build(page, RuleType.REQUIRED, "city")
    select_rule(page, "Required · city")
    run_selected(page)
    page_box = next(w for w in page.number_input if w.label.startswith("Failing rows page"))
    check(page_box.set_value(2).run())
    element = failing_rows_element(page)
    assert len(element.value) == 5
    assert shaded_columns(element) == {"city"}
    pd.testing.assert_frame_equal(dataset_manager.get_cleaned(page.session_state), before)


def test_failing_rows_display_numbers_naturally_in_the_page(page) -> None:
    from streamlit import dataframe_util

    build(page, RuleType.REQUIRED, "discount_pct")
    select_rule(page, "Required · discount_pct")
    run_selected(page)
    element = failing_rows_element(page)
    shown = dataframe_util.convert_arrow_bytes_to_pandas_df(
        element.proto.arrow_data.styler.display_values
    )
    prices = shown["unit_price"].tolist()
    assert prices and all("." not in value or not value.endswith("0") for value in prices)
    assert not any(value.endswith("0000") for value in shown["order_total"])
    data = dataset_manager.get_cleaned(page.session_state)
    failing = quality_manager.get_run(page.session_state, CLEANED)
    run = quality_manager.get_rule_run(page.session_state, rules(page)[0].rule_id, CLEANED)
    expected = data["unit_price"].iloc[run.result.failing_rows[:25]]
    assert prices == [rules_ui.natural_text(value) for value in expected]
    assert element.value["unit_price"].dtype == data["unit_price"].dtype  # still numeric
    assert shaded_columns(element) == {"discount_pct"}
    assert failing is None  # no automatic run was involved
