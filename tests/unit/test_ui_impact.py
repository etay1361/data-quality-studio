"""Quality Impact presentation: explanations, the per-column table, and the chart."""

import pytest

from core.cleaning.impact import compare
from core.common.cleaning_types import QualityCounts, QualityImpact, QualityMetric
from ui import charts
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
        {"Column": "a", "Original": "3", "Cleaned": "0", "Difference": "-3", "Status": "In both"},
        {
            "Column": "city",
            "Original": "2",
            "Cleaned": "–",
            "Difference": "–",
            "Status": "Not in Cleaned (deleted or renamed)",
        },
        {"Column": "b", "Original": "0", "Cleaned": "0", "Difference": "0", "Status": "In both"},
        {
            "Column": "town",
            "Original": "–",
            "Cleaned": "2",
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
