"""The PDF quality report built from a snapshot without quality runs (Milestone 6.3).

Reports with quality runs, rules, and cleaning are tested through the export manager
(tests/integration/test_report_export.py).
"""

import datetime as dt

import pandas as pd
import pytest
from reportlab.lib.units import mm

from core.common.report_types import ALL_SECTIONS, ReportSection
from core.exporting import pdf_report, report_text
from core.exporting.pdf_report import ReportInputs, build_report, report_texts, text_preflight
from core.exporting.report_text import report_font

AT = dt.datetime(2026, 11, 30, 9, 15, tzinfo=dt.UTC)
SECRET = "SECRET-VALUE-42"


def inputs(frame: pd.DataFrame, name: str = "orders.csv", **changes) -> ReportInputs:
    values = dict(
        dataset_name=name,
        file_type="csv",
        file_size=2048,
        dataset_id="d1",
        original=frame,
        cleaned=frame,
        original_version=1,
        cleaned_version=1,
        quality=(),
        rules=(),
        history=(),
        snapshot_at=AT,
    )
    return ReportInputs(**{**values, **changes})


@pytest.fixture
def orders() -> ReportInputs:
    frame = pd.DataFrame(
        {"order_id": [SECRET, "O2", "O2"], "city": [None, "Rome", "Rome"], "amount": [1, 2, 2]}
    )
    return inputs(frame)


def compose(snapshot: ReportInputs, sections=ALL_SECTIONS):
    return pdf_report._compose(snapshot, sections, AT)


def test_a_complete_report_is_a_valid_pdf(orders, report) -> None:
    pdf = build_report(orders, ALL_SECTIONS, generated_at=AT)
    assert report.pages(pdf) >= 1
    assert b"/Title (Data Quality Report: orders.csv)" in pdf or b"Data Quality Report" in pdf


def test_sections_are_chosen_and_kept_in_their_order(orders, report) -> None:
    chosen = [ReportSection.NOTES, ReportSection.DATASET_PROFILE]
    text = report.text(compose(orders, chosen))
    assert "2. Dataset Profile" in text and "7. Notes & Limitations" in text
    assert text.index("2. Dataset Profile") < text.index("7. Notes & Limitations")
    for section in set(ALL_SECTIONS) - set(chosen):
        assert f"{section.number}. {section.label}\n" not in text
    assert "Sections\n2. Dataset Profile, 7. Notes & Limitations" in text


def test_no_section_is_refused(orders) -> None:
    with pytest.raises(ValueError, match="at least one"):
        build_report(orders, [])


def test_identity_and_dates_are_stated(orders, report) -> None:
    text = report.text(compose(orders))
    for fact in (
        "Dataset\norders.csv",
        "CSV · 2.0 KB",
        "Version 1 · 3 rows × 3 columns",
        "Data as of\n2026-11-30 09:15 UTC",
        "Generated\n2026-11-30 09:15 UTC",
    ):
        assert fact in text


def test_missing_information_is_said_never_invented(orders, report) -> None:
    text = report.text(compose(orders))
    assert "No quality checks have been run on Original or Cleaned." in text
    assert "No custom rules are defined." in text
    assert "No cleaning steps have been applied: Cleaned is the same as Original." in text
    assert "A Quality Score comparison needs a quality run on both Original and Cleaned." in text
    assert "Quality Score · Cleaned" in text and "Not run" in text
    assert "No quality run on: Cleaned, Original." in text


def test_the_profile_and_comparison_use_the_applications_figures(orders, report) -> None:
    text = report.text(compose(orders))
    assert "Missing cells: 1 (11.1% of cells)." in text  # 1 of 9 cells
    assert "Duplicate rows (repeats)\n1\n1\n+0" in text
    assert "Rows in duplicate groups\n2\n2\n+0" in text


def test_no_cell_values_are_printed(orders, report) -> None:
    assert SECRET not in report.text(compose(orders))
    assert SECRET.encode() not in build_report(orders, ALL_SECTIONS)


@pytest.mark.parametrize(
    "frame",
    [pd.DataFrame(), pd.DataFrame({"a": pd.Series([], dtype="Int64"), "b": []})],
    ids=["no columns", "no rows"],
)
def test_empty_datasets(frame, report) -> None:
    snapshot = inputs(frame)
    assert report.pages(build_report(snapshot, ALL_SECTIONS)) >= 1
    text = report.text(compose(snapshot))
    assert "Version 1 · 0 rows" in text
    if frame.columns.empty:
        assert "The dataset has no columns." in text


def test_long_names_wrap_whole_and_many_columns_paginate(report) -> None:
    long = "customer_lifetime_value_after_discounts_" * 6
    frame = pd.DataFrame({f"{long}{i}": range(3) for i in range(90)})
    snapshot = inputs(frame, name="wide " * 40 + ".csv")
    pdf = build_report(snapshot, [ReportSection.DATASET_PROFILE])
    assert report.pages(pdf) >= 3
    writer = compose(snapshot, [ReportSection.DATASET_PROFILE])
    assert f"{long}89" in report.text(writer)  # never truncated in tables
    from reportlab.platypus import Table

    (profile,) = [f for f in writer.story if isinstance(f, Table) and len(f._cellvalues) > 50]
    assert profile.repeatRows == 1  # its header row repeats on every page


def test_unicode_names_are_ordered_marked_and_disclosed(report) -> None:
    frame = pd.DataFrame({"עיר": ["x"], "مدينة": ["y"], "数据": ["z"], "Zürich": ["w"]})
    snapshot = inputs(frame, name="לקוחות 2024.csv")
    pdf = build_report(snapshot, ALL_SECTIONS)
    assert report.pages(pdf) >= 1
    writer = compose(snapshot, [ReportSection.DATASET_PROFILE])
    text = report.text(writer)
    assert "לקוחות 2024.csv" in text  # kept in reading order; drawn in display order:
    (subtitle,) = [
        f for f in writer.story if getattr(f, "style", None) and f.style.name == "subtitle"
    ]
    subtitle.wrap(170 * mm, 100)
    (line,) = report_text._display_lines(subtitle, subtitle.blPara).lines
    assert " ".join(line[1]) == "2024 תוחוקל.csv"
    assert "[text in an unsupported script]" in text  # Arabic: never garbled
    assert "Zürich" in text
    assert "Version 1 · 1 row × 4 columns" in text
    if not report_font().covers("数"):
        assert "[?][?]" in text
    assert "About the text in this report" in text  # disclosed without the Notes section
    assert "with right-to-left writing (such as Hebrew) shown in display order" in text
    preflight = text_preflight(snapshot)
    assert preflight.unshaped_texts == 2  # the Arabic column, in Original and Cleaned
    assert preflight.reordered_texts == 3  # the name and the Hebrew column, twice


def test_report_texts_are_the_names_only(orders) -> None:
    texts = report_texts(orders)
    assert "orders.csv" in texts and "city" in texts
    assert SECRET not in texts


# --- Grouped findings (v1.0.0) ----------------------------------------------------------


def tracked(finding_id: str, **settings):
    from types import SimpleNamespace

    from core.common.quality_types import CheckId, Finding, FindingScope, Severity

    values = dict(
        check=CheckId.OUTLIERS,
        kind="iqr_outliers",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=("amount",),
        key=(finding_id,),
        title=SECRET,
        explanation="",
        recommendation=None,
        row_positions=[],
        cell_count=0,
    )
    return SimpleNamespace(finding_id=finding_id, finding=Finding(**{**values, **settings}))


def test_findings_are_grouped_with_totals_that_say_they_may_overlap() -> None:
    from core.common.quality_types import CheckId, FindingScope, Severity

    findings = [
        tracked("a", cell_count=3, row_positions=[0, 1, 2]),
        tracked("b", cell_count=2, row_positions=[1, 2]),  # overlaps a's rows
        tracked("c", cell_count=4),  # reviewed: its own group
        tracked("d", check=CheckId.MISSING_VALUES, kind="blank_text", cell_count=1),
        tracked(
            "e",
            check=CheckId.DUPLICATE_ROWS,
            kind="repeated_key",
            columns=("order_id",),
            scope=FindingScope.ROWS,
            row_positions=[4, 5],
        ),
        tracked(
            "f",
            check=CheckId.DUPLICATE_ROWS,
            kind="repeated_key",
            columns=("order_id",),
            scope=FindingScope.ROWS,
            row_positions=[5, 6, 7],
        ),
        tracked(
            "g",
            check=CheckId.DUPLICATE_ROWS,
            kind="duplicate_rows",
            severity=Severity.ISSUE,
            columns=(),
            scope=FindingScope.ROWS,
            row_positions=[0, 3, 8],
            details={"repeated_rows": (3, 8), "group_size": 3},
        ),
        tracked(
            "h",
            check=CheckId.DUPLICATE_ROWS,
            kind="duplicate_rows",
            severity=Severity.ISSUE,
            columns=(),
            scope=FindingScope.ROWS,
            row_positions=[1, 9],
            details={"repeated_rows": (9,), "group_size": 2},
        ),
    ]
    review = {"c": ("Reviewed", False)}
    groups = pdf_report._finding_groups(findings, review)
    table = [(g.kind, g.status, g.count, g.affected, g.may_overlap) for g in groups]
    assert table == [
        ("IQR outliers", "Open", 2, "5 cells", True),
        ("IQR outliers", "Reviewed", 1, "4 cells", False),
        ("Blank text", "Open", 1, "1 cell", False),
        ("Repeated key", "Open", 2, "5 rows", True),  # 7 distinct rows: a total, not unique
        ("Duplicate rows", "Open", 2, "2 groups · 5 rows in groups · 3 redundant rows", False),
    ]
