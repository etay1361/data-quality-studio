"""Quality Impact presentation: explanations, the per-column table, and the chart."""

import pytest

from core.cleaning.impact import compare
from core.common.impact_types import (
    ColumnChange,
    ColumnStructureChange,
    DuplicateCounts,
    QualityCounts,
    QualityImpact,
    QualityMetric,
)
from ui import charts, impact_structure
from ui import impact as impact_ui
from ui.styles import CHART_PALETTE

MISSING, DUPLICATES = QualityMetric.MISSING_CELLS, QualityMetric.DUPLICATE_ROWS
ROWS, COLUMNS = QualityMetric.ROWS, QualityMetric.COLUMNS


def impact(original: dict, cleaned: dict) -> QualityImpact:
    base = dict(rows=10, columns=3, missing_cells=5, duplicate_rows=2, missing_by_column=())
    return compare(QualityCounts(**{**base, **original}), QualityCounts(**{**base, **cleaned}))


@pytest.mark.parametrize(
    ("metric", "cleaned", "expected"),
    [
        (MISSING, {"missing_cells": 5}, "No change."),
        (MISSING, {"missing_cells": 2}, "3 fewer missing cells: filled, or removed."),
        (MISSING, {"missing_cells": 6}, "1 more missing cell, for example placeholder"),
        (DUPLICATES, {"duplicate_rows": 0}, "2 fewer repeated rows: removed, or no longer"),
        (DUPLICATES, {"duplicate_rows": 4}, "2 more repeated rows: rows became identical"),
        (ROWS, {"rows": 8}, "2 rows removed: a change of structure, not a quality measure."),
        (COLUMNS, {"columns": 2}, "1 column removed: a change of structure"),
    ],
)
def test_direction_texts(metric, cleaned, expected) -> None:
    assert impact_ui.direction_text(metric, impact({}, cleaned)).startswith(expected)


def test_fewer_missing_cells_after_removing_rows_or_columns_are_qualified() -> None:
    text = impact_ui.direction_text(MISSING, impact({}, {"missing_cells": 1, "rows": 7}))
    assert "Rows or columns were removed, so part of the drop may come from them." in text
    for metric in QualityMetric:  # never presented as proof of better data
        words = impact_ui.direction_text(metric, impact({}, {"missing_cells": 0, "rows": 1}))
        assert not {"better", "improved", "improvement", "worse"} & set(words.lower().split())


def by_column(original, cleaned) -> QualityImpact:
    return impact({"missing_by_column": original}, {"missing_by_column": cleaned})


def test_the_table_never_shows_an_absent_column_as_zero() -> None:
    table = impact_ui.missing_table(
        by_column((("a", 3), ("city", 2), ("b", 0)), (("a", 0), ("b", 0), ("town", 2)))
    )
    assert table.to_dict("records") == [
        {
            "Column": "a",
            "Original": "3",
            "Original % of rows": "30.0%",
            "Cleaned": "0",
            "Cleaned % of rows": "0%",
            "Difference": "-3",
            "Status": "In both",
        },
        {
            "Column": "city",
            "Original": "2",
            "Original % of rows": "20.0%",
            "Cleaned": "–",
            "Cleaned % of rows": "–",
            "Difference": "–",
            "Status": "Not in Cleaned (deleted or renamed)",
        },
        {
            "Column": "b",
            "Original": "0",
            "Original % of rows": "0%",
            "Cleaned": "0",
            "Cleaned % of rows": "0%",
            "Difference": "0",
            "Status": "In both",
        },
        {
            "Column": "town",
            "Original": "–",
            "Original % of rows": "–",
            "Cleaned": "2",
            "Cleaned % of rows": "20.0%",
            "Difference": "–",
            "Status": "Only in Cleaned (new or renamed)",
        },
    ]


def test_the_chart_lists_columns_with_missing_cells_most_first() -> None:
    changes = by_column((("a", 1), ("b", 0), ("c", 7), ("d", 3)), (("a", 4), ("b", 0), ("c", 0)))
    assert [column.name for column in impact_ui.chart_columns(changes)] == ["c", "a", "d"]


def test_the_paired_chart() -> None:
    figure = charts.paired_bar_chart(
        ["a", "<b>city</b> · not in Cleaned", "zero"],
        [3, 2, 0],
        [1, None, 0],
        names=("Original", "Cleaned"),
        value_title="Missing cells",
        absent_text=("not in Original", "not in Cleaned"),
    )
    original, cleaned = figure.data
    assert (original.name, cleaned.name) == ("Original", "Cleaned")
    assert (original.marker.color, cleaned.marker.color) == CHART_PALETTE[:2]  # slots 1 and 2
    assert figure.layout.showlegend and figure.layout.barmode == "group"
    assert list(cleaned.x) == [1, 0, 0]
    assert list(cleaned.text) == ["", "not in Cleaned", "0"]  # absent and zero told apart
    assert list(original.text) == ["", "", "0"]
    assert "&lt;b&gt;city&lt;/b&gt;" in figure.layout.yaxis.ticktext[1]  # escaped
    assert cleaned.customdata[1][1] == "not in Cleaned"


def test_the_chart_is_limited() -> None:
    assert impact_ui.CHART_LIMIT == 25


# --- Missing values: filters and shares (Phase 1) ---------------------------------------


def test_changed_columns_include_absent_columns_with_missing_cells() -> None:
    changes = by_column(
        (("same", 4), ("lower", 3), ("gone", 2), ("gone_empty", 0)),
        (("same", 4), ("lower", 1), ("new", 5)),
    )
    assert [c.name for c in impact_ui.changed_columns(changes)] == ["new", "lower", "gone"]
    assert [c.name for c in impact_ui.chart_columns(changes)] == [
        "new",
        "same",
        "lower",
        "gone",
    ]


@pytest.mark.parametrize(
    ("count", "total", "shown"),
    [
        (None, 10, "–"),
        (3, 0, "–"),
        (0, 10, "0%"),
        (1, 3, "33.3%"),
        (1, 2000, "<0.1%"),
        (5, 5, "100.0%"),
    ],
)
def test_shares(count, total, shown) -> None:
    assert impact_ui.share(count, total) == shown


def test_change_texts_are_neutral() -> None:
    assert impact_ui.change_text(0, "row", fewer="x", more="y") == "No change."
    assert impact_ui.change_text(-2, "row", fewer="removed.", more="added.") == (
        "2 fewer rows: removed."
    )
    assert impact_ui.change_text(1, "group", fewer="a", more="b") == "1 more group: b"


def test_the_chart_hover_can_add_details() -> None:
    figure = charts.paired_bar_chart(
        ["a", "b"],
        [3, None],
        [1, 2],
        names=("Original", "Cleaned"),
        value_title="Missing cells",
        absent_text=("not in Original", "not in Cleaned"),
        details=([" (30% of rows)", " (x)"], [" (10% of rows)", " (<b>)"]),
    )
    original, cleaned = figure.data
    assert list(original.customdata[0][1:]) == ["3", " (30% of rows)"]
    assert list(original.customdata[1][1:]) == ["not in Original", ""]  # absent: no detail
    assert cleaned.customdata[1][2] == " (&lt;b&gt;)"  # escaped
    assert "%{customdata[2]}" in original.hovertemplate


# --- Duplicates and Structure (Phase 1) -------------------------------------------------


def test_the_duplicate_table() -> None:
    table = impact_structure.duplicate_table(DuplicateCounts(3, 5), DuplicateCounts(0, 0))
    assert table.to_dict("records") == [
        {"Measure": "Repeated rows", "Original": "3", "Cleaned": "0", "Difference": "-3"},
        {"Measure": "Duplicate groups", "Original": "2", "Cleaned": "0", "Difference": "-2"},
        {
            "Measure": "Rows in duplicate groups",
            "Original": "5",
            "Cleaned": "0",
            "Difference": "-5",
        },
    ]


def test_structure_statuses_and_table() -> None:
    changes = [
        ColumnStructureChange("a", "int64", "int64"),
        ColumnStructureChange("b", "str", "Int64"),
        ColumnStructureChange("c", "float64", None),
        ColumnStructureChange("d", None, "str"),
    ]
    assert [change.change for change in changes] == list(ColumnChange)
    assert impact_structure.change_counts(changes) == dict.fromkeys(ColumnChange, 1)
    assert impact_structure.change_counts([]) == dict.fromkeys(ColumnChange, 0)
    assert impact_structure.structure_table(changes).to_dict("records")[2:] == [
        {
            "Column": "c",
            "Original type": "float64",
            "Cleaned type": "–",
            "Status": "Not in Cleaned",
        },
        {"Column": "d", "Original type": "–", "Cleaned type": "str", "Status": "Only in Cleaned"},
    ]


def test_label_suffixes_are_never_cut_off() -> None:
    long_name = "customer_shipping_address_line_two_extended"
    figure = charts.paired_bar_chart(
        [long_name],
        [3],
        [None],
        names=("Original", "Cleaned"),
        value_title="Missing cells",
        absent_text=("not in Original", "not in Cleaned"),
        suffixes=[" · not in Cleaned"],
    )
    (tick,) = figure.layout.yaxis.ticktext
    assert tick.endswith("… · not in Cleaned") and len(tick) < len(long_name) + 17
    assert figure.data[0].customdata[0][0] == long_name + " · not in Cleaned"  # hover: full
