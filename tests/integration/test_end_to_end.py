"""End to end across the six pages (Milestone 6.5): Import → Profiling → Quality →
Cleaning → Analysis → Export, through the real managers, with every page rendered on
the resulting state and every export checked against its source data.

The sample, a problematic workbook, empty and one-cell datasets, and a larger dataset
(50,000 rows; correctness only, the benchmarks belong to Milestone 6.6). The Analysis
workflow and its transitive freshness are covered in depth by
test_analysis_end_to_end.py; real-browser journeys are in tests/browser.
"""

import io
import re
import struct
import time
from collections.abc import Callable, MutableMapping
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.conversion import ConvertType
from core.cleaning.duplicates import RemoveDuplicateRows
from core.cleaning.pipeline import fingerprint
from core.cleaning.text import TrimWhitespace
from core.common.aggregation_types import AggFunction, GroupConfig, Measure
from core.common.analysis_types import InputChoice, SourceRef, WorkArea
from core.common.chart_types import ChartConfig, ChartType
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import ImportOptionsError
from core.common.quality_types import CheckId, QualityConfig
from core.common.report_types import ALL_SECTIONS, ReportSection
from core.common.rule_types import RangeParams, RequiredParams, RuleType, UniqueParams
from core.exporting import chart_export, pdf_report
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling.profiler import profile_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    export_manager,
    quality_manager,
    session_manager,
    workspace_manager,
)
from ui.visualizations import export_figure

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "sample_data" / "ecommerce_sample.csv"
CLEANED = SourceRef.cleaned()
PAGES = {
    "Home": "views/home_page.py",
    "Import": "views/import_page.py",
    "Profiling": "views/profiling_page.py",
    "Quality": "views/quality_page.py",
    "Cleaning": "views/cleaning_page.py",
    "Analysis": "views/analysis_page.py",
    "Export": "views/export_page.py",
}


def load(name: str, content: bytes, options: ImportOptions | None = None) -> dict:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(name, content), options or ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    return store


def apply(store: dict, operation) -> None:
    cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))


def csv_frame(data: bytes) -> pd.DataFrame:
    """An exported CSV read back as written: text, missing cells as empty text."""
    return pd.read_csv(io.BytesIO(data), encoding="utf-8-sig", dtype=str, keep_default_na=False)


def assert_csv_matches(data: bytes, source: pd.DataFrame) -> None:
    """The CSV holds ``source`` exactly: its header, its rows in order, every value read
    back by its type (numbers and dates as values, text as written), missing as empty."""
    exported = csv_frame(data)
    assert list(exported.columns) == [str(c) for c in source.columns]
    assert len(exported) == len(source)
    for name in source.columns:
        values, written = source[name].reset_index(drop=True), exported[str(name)]
        missing = values.isna()
        assert (written[missing] == "").all(), name
        present, text = values[~missing], written[~missing]
        if pd.api.types.is_bool_dtype(values.dtype):
            assert text.tolist() == [str(bool(v)) for v in present], name
        elif pd.api.types.is_numeric_dtype(values.dtype):
            assert pd.to_numeric(text).tolist() == present.astype(float).tolist(), name
        elif pd.api.types.is_datetime64_any_dtype(values.dtype):
            assert pd.to_datetime(text).tolist() == present.tolist(), name
        else:
            shown = [str(v) for v in present]
            protected = [s[1:] if s.startswith("'") and s[1:] in shown else s for s in text]
            assert protected == shown, name


def xlsx_rows(data: bytes) -> list[tuple]:
    sheet = openpyxl.load_workbook(io.BytesIO(data), read_only=True).worksheets[0]
    return [tuple(row) for row in sheet.iter_rows(values_only=True)]


def pdf_pages(data: bytes) -> int:
    assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
    return len(re.findall(rb"/Type /Page\b(?!s)", data))


def run_pages(make_app: Callable[[], AppTest], store: dict) -> dict[str, str]:
    """Every page rendered on ``store``'s state: the text each shows."""
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    shown = {}
    for title, path in PAGES.items():
        app.switch_page(path).run()
        assert not app.exception, (title, [e.value for e in app.exception])
        parts = []
        for kind in ("title", "subheader", "markdown", "caption", "warning", "info", "success"):
            parts += [str(e.value) for e in getattr(app, kind)]
        parts += [str(m.value) for m in app.metric]
        shown[title] = re.sub(r"\\(.)", r"\1", "\n".join(parts))
    return shown


class Store(MutableMapping):
    """AppTest's session state as a mapping (the managers' store)."""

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


# --- The sample: the whole product --------------------------------------------------


def test_the_sample_through_all_six_pages(make_app, report) -> None:
    store = load("ecommerce_sample.csv", SAMPLE.read_bytes())
    original = dataset_manager.get_original(store)
    kept = fingerprint(original)

    # Profiling: the profile states the data's own counts.
    profile = profile_dataset(original)
    assert (profile.row_count, profile.column_count) == original.shape
    assert profile.missing_cells == int(original.isna().sum().sum())
    assert profile.duplicate_rows == int(original.duplicated().sum())

    # Quality: duplicate rows and empty columns, measured against the data itself.
    run = quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    results = {r.check: r for r in run.results}
    assert results[CheckId.DUPLICATE_ROWS].affected_units == int(original.duplicated().sum())
    empty = [c for c in original.columns if original[c].isna().all()]
    assert results[CheckId.EMPTY_COLUMNS].affected_units == len(empty)
    assert run.score.display is not None and run.identity.version == 1
    quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams())
    quality_manager.create_rule(
        store, RuleType.RANGE, "discount_pct", RangeParams(minimum=0, maximum=100)
    )
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    unique = quality_manager.get_rule_run(
        store, quality_manager.list_rules(store)[0].rule_id, DatasetSource.CLEANED
    )
    repeated = original["order_id"].dropna()
    assert unique.result.failed == int(repeated.duplicated(keep=False).sum())

    # Cleaning: v2 without duplicates, v3 with trimmed text; Original never changes.
    apply(store, RemoveDuplicateRows())
    apply(store, TrimWhitespace(("customer_segment", "product_category", "payment_method")))
    cleaned = dataset_manager.get_cleaned(store)
    expected = original.drop_duplicates().reset_index(drop=True)
    assert len(cleaned) == len(expected)
    for column in ("customer_segment", "product_category", "payment_method"):
        trimmed = expected[column].map(lambda v: v.strip() if isinstance(v, str) else v)
        assert cleaned[column].astype(object).tolist() == trimmed.astype(object).tolist()
    assert dataset_manager.get_versions(store).cleaned == 3
    assert fingerprint(dataset_manager.get_original(store)) == kept
    assert quality_manager.freshness(store, run).value != "Current"  # the v1 run: Outdated

    # Analysis: a Group By checked against pandas; a saved table and a saved chart.
    group = GroupConfig(
        ("payment_method",),
        (Measure(AggFunction.ROW_COUNT, None, "Orders"),),
        InputChoice.SOURCE,
    )
    workspace_manager.run_group_by(store, CLEANED, group)
    table = workspace_manager.save_table(store, WorkArea.GROUP_BY, "Orders by payment")
    saved = workspace_manager.get_artifact(store, table.artifact_id).data
    counts = cleaned["payment_method"].value_counts(dropna=False)
    assert int(saved["Orders"].sum()) == len(cleaned)
    for method, count in zip(saved["payment_method"], saved["Orders"], strict=True):
        if method is not None and not pd.isna(method):
            assert int(count) == int(counts[method])
    bar = ChartConfig(
        ChartType.BAR, category="country", measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    workspace_manager.run_chart(store, CLEANED, bar)
    chart = workspace_manager.save_chart(store, "Orders by country")

    # Export: real files, compared with what they were made from.
    items = {item.key: item for item in export_manager.list_exports(store)}
    assert list(items)[:2] == ["original", "cleaned"]
    assert_csv_matches(export_manager.downloader(store, "original", "csv")(), original)
    assert_csv_matches(export_manager.downloader(store, "cleaned", "csv")(), cleaned)
    rows = xlsx_rows(export_manager.downloader(store, "cleaned", "xlsx")())
    assert rows[0] == tuple(cleaned.columns) and len(rows) == len(cleaned) + 1
    assert rows[1][cleaned.columns.get_loc("order_id")] == cleaned["order_id"].iloc[0]
    assert_csv_matches(
        export_manager.downloader(store, f"artifact:{table.artifact_id}", "csv")(), saved
    )
    chart_key = f"artifact:{chart.artifact_id}"
    chart_data = csv_frame(export_manager.downloader(store, chart_key, "csv")())
    assert int(chart_data.iloc[:, -1].astype(int).sum()) == len(cleaned)
    if chart_export.png_status().available:
        png = export_manager.png_downloader(store, chart_key, export_figure)()
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", png[16:24]) == (
            chart_export.WIDTH * 2,
            chart_export.HEIGHT * 2,
        )
    inputs = export_manager.report_inputs(store)
    assert export_manager.report_file_name(inputs) == "ecommerce_sample_quality_report_v3.pdf"
    pdf = export_manager.report_downloader(inputs, ALL_SECTIONS)()
    assert pdf_pages(pdf) >= 3
    text = report.text(pdf_report._compose(inputs, ALL_SECTIONS, None))
    assert "Cleaned · v1 · Outdated (Cleaned is now v3)" in text  # the v1 run, labelled
    assert f"Version 3 · {len(cleaned):,} rows × 15 columns" in text
    summary_only = export_manager.report_downloader(inputs, [ReportSection.EXECUTIVE_SUMMARY])()
    assert pdf_pages(summary_only) < pdf_pages(pdf)

    # Every page shows the same dataset and the same versions.
    shown = run_pages(make_app, store)
    assert f"{len(cleaned):,} rows × 15 columns" in shown["Profiling"]
    assert f"Showing **Cleaned · v3** · {len(cleaned):,} rows × 15 columns" in shown["Quality"]
    assert "Results for **Cleaned · v1** · 1,000 rows × 15 columns" in shown["Quality"]
    assert "the data is now Cleaned · v3" in shown["Quality"]  # the v1 run: Outdated
    assert "2 applied steps" in shown["Cleaning"]
    assert "Orders by payment" in shown["Analysis"]
    assert "1 saved table · 1 saved chart" in shown["Export"]
    assert "ecommerce_sample.csv" in shown["Import"]
    assert "Original v1 · Cleaned v3" in shown["Import"]


# --- A problematic workbook ------------------------------------------------------------


def problematic_workbook() -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Q1 Orders"
    sheet.append(["Quarterly export"])  # title rows above the header
    sheet.append([])
    sheet.append(["id", "city", "amount", "when", "note", "unused"])
    rows = [
        ("A-001", "  Paris ", 10.5, pd.Timestamp("2024-01-05"), "=SUM(A1:A3)"),
        ("A-002", "תל אביב", 20, pd.Timestamp("2024-01-06"), "+44 20 7946 0000"),
        ("A-002", "תל אביב", 20, pd.Timestamp("2024-01-06"), "+44 20 7946 0000"),
        ("A-003", "Zürich", "n/a", None, "Ἀθῆναι"),
        ("A-004", "Paris", 7, pd.Timestamp("2024-02-01"), None),
    ]
    for row in rows:
        sheet.append([v.to_pydatetime() if isinstance(v, pd.Timestamp) else v for v in row])
    for cells in sheet.iter_rows(min_row=4):
        for cell in cells:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # text that looks like a formula stays text
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_a_problematic_workbook_end_to_end(make_app) -> None:
    store = load(
        "orders.xlsx", problematic_workbook(), ImportOptions(header_row=3, sheet_name="Q1 Orders")
    )
    original = dataset_manager.get_original(store)
    assert list(original.columns) == ["id", "city", "amount", "when", "note", "unused"]
    assert len(original) == 5 and original["unused"].isna().all()
    assert original["note"].iloc[0] == "=SUM(A1:A3)"  # text, never a formula

    run = quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    results = {r.check: r for r in run.results}
    assert results[CheckId.DUPLICATE_ROWS].affected_units == 1
    assert results[CheckId.EMPTY_COLUMNS].affected_units == 1
    (mixed,) = results[CheckId.MIXED_TYPES].findings  # "n/a" among the amounts: to review
    assert (mixed.kind, mixed.columns, mixed.cell_count) == ("mixed_value_kinds", ("amount",), 5)
    quality_manager.create_rule(store, RuleType.REQUIRED, "when", RequiredParams())
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    rule = quality_manager.list_rules(store)[0]
    assert quality_manager.get_rule_run(store, rule.rule_id, "cleaned").result.failed == 1

    apply(store, RemoveDuplicateRows())
    apply(store, TrimWhitespace(("city",)))
    cleaned = dataset_manager.get_cleaned(store)
    assert cleaned["city"].tolist() == ["Paris", "תל אביב", "Zürich", "Paris"]

    csv = export_manager.downloader(store, "cleaned", "csv")().decode("utf-8-sig")
    assert "'=SUM(A1:A3)" in csv and "'+44 20 7946 0000" in csv  # formula protection
    assert "תל אביב" in csv and "Ἀθῆναι" in csv
    rows = xlsx_rows(export_manager.downloader(store, "cleaned", "xlsx")())
    assert rows[0] == ("id", "city", "amount", "when", "note", "unused")
    assert rows[1][4] == "=SUM(A1:A3)"  # kept as literal text in the workbook
    assert [r[1] for r in rows[1:]] == ["Paris", "תל אביב", "Zürich", "Paris"]
    inputs = export_manager.report_inputs(store)
    checked = export_manager.report_check(inputs, ALL_SECTIONS)
    # The Hebrew is in cell values, which the report never prints: nothing to reorder.
    assert not any("right-to-left" in note for note in checked.notes)
    assert not any("תל אביב" in text for text in pdf_report.report_texts(inputs))
    assert pdf_pages(export_manager.report_downloader(inputs, ALL_SECTIONS)()) >= 1

    shown = run_pages(make_app, store)
    assert "4 rows × 6 columns" in shown["Profiling"]
    assert "orders.xlsx" in shown["Import"]


# --- Empty and one-cell datasets -------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "shape"),
    [
        ("one_cell.csv", b"value\n42\n", (1, 1)),
        ("all_missing.csv", b"a,b\n,\n,\n", (2, 2)),
    ],
)
def test_edge_case_datasets_end_to_end(make_app, name, content, shape) -> None:
    store = load(name, content)
    assert dataset_manager.get_original(store).shape == shape
    run = quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    assert len(run.results) == len(QualityConfig().checks)  # every check reports an outcome
    apply(store, RemoveDuplicateRows())  # no duplicates: nothing changes, no new version
    cleaned = dataset_manager.get_cleaned(store)
    lines = export_manager.downloader(store, "cleaned", "csv")().decode("utf-8-sig")
    assert lines.split("\r\n")[0] == ",".join(cleaned.columns)
    assert len(lines.strip("\r\n").split("\r\n")) == len(cleaned) + 1
    assert len(xlsx_rows(export_manager.downloader(store, "cleaned", "xlsx")())) == len(cleaned) + 1
    first = str(cleaned.columns[0])
    group = GroupConfig((first,), (Measure(AggFunction.ROW_COUNT, None, "n"),), InputChoice.SOURCE)
    result = workspace_manager.run_group_by(store, CLEANED, group)
    assert int(result.data["n"].sum()) == len(cleaned)
    inputs = export_manager.report_inputs(store)
    assert pdf_pages(export_manager.report_downloader(inputs, ALL_SECTIONS)()) >= 1
    run_pages(make_app, store)  # every page renders on it


def test_a_file_without_data_rows_is_refused_with_its_reason() -> None:
    with pytest.raises(ImportOptionsError, match="There are no data rows below header row 1"):
        load("header_only.csv", b"id,city,amount\n")


# --- A larger dataset (correctness; benchmarks are Milestone 6.6) ----------------------


def test_a_larger_dataset_end_to_end() -> None:
    rows = 50_000
    generator = np.random.default_rng(65)
    frame = pd.DataFrame(
        {
            "order_id": [f"O{n:06d}" for n in range(rows)],
            "region": generator.choice(["North", "South", "East", "West", " North"], rows),
            "units": generator.integers(1, 50, rows),
            "price": np.round(generator.uniform(1, 500, rows), 2),
            "day": pd.date_range("2023-01-01", periods=rows, freq="15min").strftime("%Y-%m-%d"),
        }
    )
    frame.loc[generator.choice(rows, 500, replace=False), "price"] = np.nan
    content = pd.concat([frame, frame.iloc[:250]]).to_csv(index=False).encode()  # 250 repeats
    timings = {}
    started = time.perf_counter()
    store = load("large.csv", content)
    timings["import"] = time.perf_counter() - started
    original = dataset_manager.get_original(store)
    assert original.shape == (rows + 250, 5)

    started = time.perf_counter()
    run = quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    timings["quality"] = time.perf_counter() - started
    results = {r.check: r for r in run.results}
    assert results[CheckId.DUPLICATE_ROWS].affected_units == 250
    assert results[CheckId.MISSING_VALUES].affected_units == int(original.isna().sum().sum())

    started = time.perf_counter()
    apply(store, RemoveDuplicateRows())
    apply(store, TrimWhitespace(("region",)))
    apply(store, ConvertType(("day",), "datetime"))
    timings["cleaning"] = time.perf_counter() - started
    cleaned = dataset_manager.get_cleaned(store)
    assert len(cleaned) == rows and sorted(cleaned["region"].unique()) == [
        "East",
        "North",
        "South",
        "West",
    ]

    started = time.perf_counter()
    group = GroupConfig(
        ("region",),
        (Measure(AggFunction.SUM, "units", "Units"), Measure(AggFunction.MEAN, "price", "Avg")),
        InputChoice.SOURCE,
    )
    result = workspace_manager.run_group_by(store, CLEANED, group)
    timings["group by"] = time.perf_counter() - started
    expected = frame.assign(region=frame["region"].str.strip()).groupby("region")
    got = result.data.set_index("region")
    for region, units in expected["units"].sum().items():
        assert int(got.loc[region, "Units"]) == int(units)
    for region, price in expected["price"].mean().items():
        assert float(got.loc[region, "Avg"]) == pytest.approx(price, rel=1e-12)

    started = time.perf_counter()
    exported = csv_frame(export_manager.downloader(store, "cleaned", "csv")())
    timings["csv export"] = time.perf_counter() - started
    assert len(exported) == rows
    assert exported["order_id"].tolist() == cleaned["order_id"].tolist()
    assert pd.to_numeric(exported["price"]).sum() == pytest.approx(cleaned["price"].sum())
    print("larger dataset timings (s):", {k: round(v, 2) for k, v in timings.items()})


# --- Restore, Reset, export identity, and session isolation --------------------------


def test_restore_and_reset_keep_every_page_and_export_consistent(make_app) -> None:
    store = load("ecommerce_sample.csv", SAMPLE.read_bytes())
    original = dataset_manager.get_original(store)
    apply(store, RemoveDuplicateRows())  # v2
    apply(store, TrimWhitespace(("customer_segment", "product_category", "payment_method")))  # v3
    first = cleaning_manager.get_history(store)[1]
    cleaning_manager.restore_step(store, first.step_id)  # back to the data of v2, as v4
    cleaned = dataset_manager.get_cleaned(store)
    assert dataset_manager.get_versions(store).cleaned == 4
    assert cleaned.equals(cleaning_manager.get_step_data(store, first.step_id))
    item = next(i for i in export_manager.list_exports(store) if i.key == "cleaned")
    assert item.file_name == "ecommerce_sample Cleaned v4"
    assert_csv_matches(export_manager.downloader(store, "cleaned", "csv")(), cleaned)
    shown = run_pages(make_app, store)
    assert f"{len(cleaned):,} rows × 15 columns" in shown["Profiling"]

    cleaning_manager.reset_to_original(store)
    assert dataset_manager.get_cleaned(store).equals(original)
    assert dataset_manager.get_versions(store).cleaned == 5
    inputs = export_manager.report_inputs(store)
    assert inputs.cleaned_version == 5 and inputs.original_version == 1
    assert export_manager.report_file_name(inputs).endswith("_v5.pdf")


def test_sessions_are_isolated_and_replacement_starts_over() -> None:
    first = load("ecommerce_sample.csv", SAMPLE.read_bytes())
    second = load("tiny.csv", b"a,b\n1,2\n1,2\n")
    apply(second, RemoveDuplicateRows())
    quality_manager.run_checks(first, DatasetSource.CLEANED, QualityConfig())
    assert dataset_manager.get_versions(first).cleaned == 1  # untouched by the other
    assert quality_manager.get_run(second, DatasetSource.CLEANED) is None
    assert len(dataset_manager.get_cleaned(second)) == 1

    workspace_manager.run_filters(
        first, CLEANED, __import__("core.common.filter_types", fromlist=["x"]).FilterConfig()
    )
    workspace_manager.save_table(first, WorkArea.FILTERS, "All rows")
    dataset_manager.import_dataset(
        first,
        read_dataset(SourceFile("tiny.csv", b"a,b\n1,2\n"), ImportOptions()),
        confirm_replace=True,
    )
    assert quality_manager.get_run(first, DatasetSource.CLEANED) is None
    assert workspace_manager.get_artifacts(first) == ()
    assert [i.key for i in export_manager.list_exports(first)] == ["original", "cleaned"]
    assert export_manager.downloader(first, "original", "csv")().decode("utf-8-sig") == (
        "a,b\r\n1,2\r\n"
    )
