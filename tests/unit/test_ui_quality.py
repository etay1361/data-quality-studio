"""Quality page helpers (ui/quality.py) and literal text (ui/components.py)."""

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import DatasetSource
from core.common.quality_types import CheckId, QualityConfig, SourceIdentity
from core.quality.automatic_checks import CHECK_FUNCTIONS
from core.quality.runner import run_quality_checks
from ui import quality as quality_ui
from ui.components import literal

DATA = pd.DataFrame(
    {
        "city, region": ["Oslo", "oslo", None, "Rome", "N/A"] * 6,
        "amount": [float(n) for n in range(29)] + [500.0],
        "empty": [None] * 30,
    }
)


@pytest.fixture(scope="module")
def run():
    return run_quality_checks(DATA, QualityConfig(), SourceIdentity("d", DatasetSource.CLEANED, 1))


def open_statuses(run) -> np.ndarray:
    return np.array(["Open"] * run.finding_count, dtype=object)


def test_no_filter_matches_every_finding(run) -> None:
    assert quality_ui.filter_findings(run.table, open_statuses(run)).tolist() == list(
        range(run.finding_count)
    )


def test_filters_combine_and_cover_all_findings(run) -> None:
    statuses = open_statuses(run)
    statuses[0] = "Reviewed"
    table = run.table
    by_check = quality_ui.filter_findings(table, statuses, checks=["Outliers"])
    assert set(table["check"].iloc[by_check]) == {"Outliers"}
    review = quality_ui.filter_findings(table, statuses, severities=["Review"])
    assert set(table["severity"].iloc[review]) == {"Review"}
    assert quality_ui.filter_findings(table, statuses, review=["Reviewed"]).tolist() == [0]
    none = quality_ui.filter_findings(table, statuses, checks=["Outliers"], severities=["Issue"])
    assert none.tolist() == []


def test_column_filter_matches_exact_names_even_with_commas(run) -> None:
    statuses = open_statuses(run)
    matched = quality_ui.filter_findings(run.table, statuses, columns=["city, region"])
    assert len(matched) > 0
    assert all("city, region" in run.findings[p].finding.columns for p in matched)
    assert quality_ui.filter_findings(run.table, statuses, columns=["city"]).tolist() == []


def test_search_is_case_insensitive_and_literal(run) -> None:
    statuses = open_statuses(run)
    found = quality_ui.filter_findings(run.table, statuses, search="  OUTSIDE ")
    assert [run.findings[p].finding.check for p in found] == [CheckId.OUTLIERS]
    assert quality_ui.filter_findings(run.table, statuses, search="[(").tolist() == []


def test_finding_columns_lists_each_column_once(run) -> None:
    assert quality_ui.finding_columns(run.table) == ["city, region", "amount", "empty"]


def test_check_results_and_score_breakdown(run) -> None:
    results = quality_ui.check_results_frame(run).set_index("Check")
    assert results.loc["Empty Columns", "Findings"] == 1
    assert results.loc["Empty Columns", "Affected rows"] == 0
    breakdown = quality_ui.score_breakdown_frame(run)
    assert breakdown["Check"].tolist() == [check.label for check in CheckId]
    excluded = breakdown.set_index("Check").loc["Mixed Types", "Included"]
    assert excluded.startswith("No: ")


def test_details_frame_formats_evidence_as_text(run) -> None:
    outliers = next(t.finding for t in run.findings if t.finding.check is CheckId.OUTLIERS)
    details = dict(quality_ui.details_frame(outliers, run.row_count).itertuples(index=False))
    assert details["Columns"] == "amount"
    assert details["Affected Cells"] == "1"
    assert details["Upper bound"].replace(",", "").replace(".", "").isdigit()


def detail_labels(finding, total_rows: int) -> dict[str, str]:
    frame = quality_ui.details_frame(finding, total_rows)
    assert frame["Detail"].is_unique  # no label appears twice
    return dict(frame.itertuples(index=False))


def test_details_label_affected_and_total_rows_for_every_kind_of_finding() -> None:
    data = pd.DataFrame(
        {
            "order_id": ["o1", "o1", "o2", "o3", "o3", "o4"],
            "segment": ["A", "A", None, "B", "C", "N/A"],
            "blank": [None] * 6,
        }
    )
    config = QualityConfig(key_columns=("order_id",))
    result = run_quality_checks(data, config, SourceIdentity("d", DatasetSource.CLEANED, 1))
    kinds = {t.finding.kind: t.finding for t in result.findings}
    assert {"missing_cells", "duplicate_rows", "repeated_key", "empty_column"} <= set(kinds)
    for finding in kinds.values():
        labels = detail_labels(finding, 6)
        assert labels["Total Dataset Rows"] == "6"
        assert "Rows" not in labels and "Cells" not in labels
        if finding.kind != "empty_column":
            assert labels["Affected Rows"] == f"{finding.row_count:,}"
    assert detail_labels(kinds["missing_cells"], 6)["Affected Cells"] == "1"
    assert detail_labels(kinds["empty_column"], 6)["Affected Rows"].startswith("Whole column")
    assert "Affected Cells" not in detail_labels(kinds["duplicate_rows"], 6)


def test_details_show_row_numbers_from_one_like_the_title() -> None:
    data = pd.DataFrame({"a": ["x", "y", "x", "x"], "b": [1, 2, 1, 1]})
    result = run_quality_checks(
        data,
        QualityConfig(checks=frozenset({CheckId.DUPLICATE_ROWS})),
        SourceIdentity("d", DatasetSource.CLEANED, 1),
    )
    group = result.findings[0].finding
    assert group.title.startswith("Row 1 is repeated")
    labels = detail_labels(group, 4)
    assert labels["First occurrence (row)"] == "1"
    assert labels["Repeated rows"] == "3, 4"
    assert labels["Identical rows"] == "3"


def test_merge_selection_keeps_other_selections_and_allows_deselecting() -> None:
    selected = quality_ui.merge_selection(frozenset(), ["a", "b", "c"], [True, False, False])
    assert selected == {"a"}
    selected = quality_ui.merge_selection(selected, ["a", "b", "c"], [True, False, True])
    assert selected == {"a", "c"}  # ticking c keeps a
    selected = quality_ui.merge_selection(selected, ["d", "e"], [False, True])
    assert selected == {"a", "c", "e"}  # another page keeps the first page's selection
    selected = quality_ui.merge_selection(selected, ["a", "b", "c"], [False, False, True])
    assert selected == {"c", "e"}  # one finding deselected, the others kept


def test_prune_selection_drops_findings_hidden_by_filters() -> None:
    kept, dropped = quality_ui.prune_selection({"a", "b", "c"}, ["a", "c", "x"])
    assert (kept, dropped) == ({"a", "c"}, 1)
    assert quality_ui.prune_selection(set(), ["a"]) == (frozenset(), 0)


def test_explorer_table_shows_the_stored_selection(run) -> None:
    page = run.table.iloc[:4]
    chosen = {page["finding_id"].iloc[1], page["finding_id"].iloc[3], "elsewhere"}
    shown = quality_ui.explorer_table(page, ["Open"] * 4, [False] * 4, selected=chosen)
    assert shown["Select"].tolist() == [False, True, False, True]
    assert shown.index.tolist() == page["finding_id"].tolist()


def test_explorer_columns_fit_long_column_names() -> None:
    names = pd.Series(["city", "customer_segment", "a, b"])
    width = quality_ui.text_column_width(names, minimum=90, maximum=300)
    assert width >= len("customer_segment") * quality_ui.CHARACTER_WIDTH_PX
    assert quality_ui.text_column_width(["x" * 500], minimum=90, maximum=300) == 300
    assert quality_ui.text_column_width([], minimum=90, maximum=300) == 90


def test_explorer_column_config_names_columns_and_pins_select(run) -> None:
    page = run.table.iloc[:25]
    shown = quality_ui.explorer_table(page, ["Open"] * len(page), [False] * len(page))
    config = quality_ui.explorer_column_config(shown)
    assert set(config) <= set(shown.columns)
    assert config["Select"]["pinned"] is True
    longest = max(len(name) for name in shown["Columns"])
    assert config["Columns"]["width"] >= min(
        longest * quality_ui.CHARACTER_WIDTH_PX, quality_ui.MAX_NAME_WIDTH_PX
    )
    assert quality_ui.explorer_height(25) == 26 * quality_ui.GRID_ROW_HEIGHT_PX + 3


def test_row_context_numbers_rows_from_one(run) -> None:
    frame = quality_ui.row_context_frame(DATA, np.array([0, 29]))
    assert frame["Row"].tolist() == [1, 30]
    assert list(frame.columns) == ["Row", *DATA.columns]


@pytest.mark.parametrize(
    ("text", "escaped"),
    [
        ("[link](x)", "\\[link\\]\\(x\\)"),
        ("**b**", "\\*\\*b\\*\\*"),
        (":red[x] :material/warning:", "\\:red\\[x\\] \\:material\\/warning\\:"),
        ("$x$ <b>", "\\$x\\$ \\<b\\>"),
        ("line\nbreak", "line break"),
        ("plain words", "plain words"),
    ],
)
def test_literal_escapes_markdown(text: str, escaped: str) -> None:
    assert literal(text) == escaped


def test_every_check_function_is_reachable_from_the_page_settings() -> None:
    assert set(quality_ui.CHECK_HELP) == set(CHECK_FUNCTIONS) == set(CheckId)
