"""The PDF quality report through the export manager (Milestone 6.3): what it says
about real quality runs, rules, and cleaning; its snapshot; and its deferred builder."""

import logging
import threading

import pytest

from core.cleaning import impact
from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import ExportError
from core.common.quality_types import QualityConfig, ReviewStatus
from core.common.report_types import ALL_SECTIONS, ReportSection
from core.common.rule_types import RequiredParams, RuleType, UniqueParams
from core.exporting import pdf_report
from core.ingestion.file_reader import SourceFile, read_dataset
from state import (
    cleaning_manager,
    dataset_manager,
    export_manager,
    quality_manager,
    session_manager,
)

CSV = "order_id,city,amount\nO1,Paris,10\nO2,Rome,20\nO2,Rome,20\nO3,,5\n"


def load(session: dict, name: str = "orders.csv", csv: str = CSV) -> dict:
    dataset_manager.import_dataset(
        session,
        read_dataset(SourceFile(name, csv.encode()), ImportOptions()),
        confirm_replace=True,
    )
    return session


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    return load(session)


def text_of(inputs, report, sections=ALL_SECTIONS) -> str:
    return report.text(pdf_report._compose(inputs, sections, None))


def clean(store: dict) -> None:
    cleaning_manager.apply_preview(
        store, cleaning_manager.create_preview(store, RemoveDuplicateRows())
    )


def test_a_full_report_states_the_applications_figures(store, report) -> None:
    original = quality_manager.run_checks(store, DatasetSource.ORIGINAL, QualityConfig())
    quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams())
    quality_manager.create_rule(store, RuleType.REQUIRED, "city", RequiredParams(), name="City")
    quality_manager.run_enabled_rules(store, DatasetSource.ORIGINAL)
    clean(store)
    cleaned = quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    first = cleaned.findings[0]
    quality_manager.set_review_status(store, cleaned, [first.finding_id], ReviewStatus.REVIEWED)

    inputs = export_manager.report_inputs(store)
    text = text_of(inputs, report)
    for run, label in ((original, "Original · v1 · Current"), (cleaned, "Cleaned · v2 · Current")):
        assert label in text
        assert f"Quality Score: {run.score.display} ({run.score.coverage})" in text
        for result in run.results:
            assert f"{result.relevant_units:,} {result.unit.value}s\n{result.affected_units:,}" in (
                text
            )
    assert f"{cleaned.score.display}\nQuality Score · Cleaned v2\n" in text
    assert "Reviewed" in text  # the review status of the reviewed finding
    assert "Failed · Original v1 · Current" in text  # O2 twice
    assert "Passed · Cleaned v2 · Current" in text
    assert "Remove duplicate rows" in text and ("4 → 3" in text or "4 to 3" in text)
    before, after = impact.quality_counts(inputs.original), impact.quality_counts(inputs.cleaned)
    assert f"Rows\n{before.rows}\n{after.rows}\n{after.rows - before.rows:+,}" in text
    assert "Duplicate rows (repeats)\n1\n0\n-1" in text
    assert "Duplicate groups\n1\n0\n-1" in text
    flat = text.replace("\n", " ")
    assert "1 group · 2 rows in groups · 1 redundant row" in flat  # Original's finding
    assert "Redundant duplicate rows (repeats of an earlier identical row): 1 in Original" in flat
    assert "are grouped. Affected is the total" in flat
    assert "Paris" not in text and "Rome" not in text  # no cell values


def test_outdated_and_missing_results_are_labelled(store, report) -> None:
    quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams())
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    clean(store)  # Cleaned is now v2: both results describe v1

    inputs = export_manager.report_inputs(store)
    (run,) = inputs.quality
    assert not run.current and run.source_version == 2
    text = text_of(inputs, report)
    assert "Cleaned · v1 · Outdated (Cleaned is now v2)" in text
    assert "This run is Outdated: Cleaned is now version 2." in text
    assert f"{run.run.score.display}\nQuality Score · Cleaned v1 · Outdated" in text
    assert "\nOpen findings · Cleaned v1 · Outdated" in text
    assert "Outdated results: Unique · order_id on Cleaned:" in text and ".." not in text
    assert "Failed · Cleaned v1 · Outdated" in text and "Outdated results:" in text
    assert "No quality checks have been run on Original." in text
    assert "A Quality Score comparison needs a quality run on both" in text
    notes = export_manager.report_check(inputs, ALL_SECTIONS).notes
    assert any("Cleaned is Outdated (version 1; now 2)" in note for note in notes)


def test_without_any_run_the_page_notes_say_so(store) -> None:
    checked = export_manager.report_check(export_manager.report_inputs(store), ALL_SECTIONS)
    assert checked.problems == ()
    assert checked.file_name == "orders_quality_report_v1.pdf"
    assert "No quality checks have been run on Cleaned: the report says so." in checked.notes


def test_no_section_is_refused_before_a_button_is_offered(store) -> None:
    inputs = export_manager.report_inputs(store)
    assert export_manager.report_check(inputs, []).problems == ("Choose at least one section.",)
    with pytest.raises(ExportError, match="Choose at least one section."):
        export_manager.report_downloader(inputs, [])


def test_the_report_describes_its_snapshot_not_later_changes(store, report) -> None:
    quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    inputs = export_manager.report_inputs(store)
    build = export_manager.report_downloader(inputs, [ReportSection.EXECUTIVE_SUMMARY])
    assert inputs.cleaned is dataset_manager.get_dataset(store).cleaned  # read, not copied

    clean(store)  # after the button was shown, before the click
    load(store, "customers.csv", "id\n1\n")  # and then another dataset replaces it
    store.clear()  # the builder never reads the session

    pdf = build()
    assert report.pages(pdf) >= 1
    text = text_of(inputs, report, [ReportSection.EXECUTIVE_SUMMARY])
    assert "orders.csv" in text and "Version 1 · 4 rows × 3 columns" in text
    assert "Cleaned · v1" not in text  # the summary names it: v1 and Current
    assert "Quality Score of Cleaned v1" in text and "Outdated" not in text


def test_repeated_and_concurrent_builds_are_independent(store, report) -> None:
    quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    build = export_manager.report_downloader(export_manager.report_inputs(store), ALL_SECTIONS)
    results: list[bytes] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            results.append(build())
        except BaseException as error:  # reported below
            errors.append(error)

    workers = [threading.Thread(target=run) for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert not errors and len(results) == 4
    assert len({report.pages(pdf) for pdf in [*results, build()]}) == 1


def test_a_failed_build_is_logged_and_raised(store, monkeypatch, caplog) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(export_manager, "build_report", broken)
    build = export_manager.report_downloader(export_manager.report_inputs(store), ALL_SECTIONS)
    with caplog.at_level(logging.ERROR), pytest.raises(ExportError, match="could not be"):
        build()
    assert "Generating the PDF report of" in caplog.text
    assert "builtins.RuntimeError at" in caplog.text and "disk full" not in caplog.text


def test_unicode_names_are_noted_on_the_page(report) -> None:
    session: dict = {}
    session_manager.initialize_session(session)
    load(session, "לקוחות.csv", "עיר,مدينة,数据\nא,ب,c\n")
    inputs = export_manager.report_inputs(session)
    checked = export_manager.report_check(inputs, ALL_SECTIONS)
    assert checked.file_name.endswith("_quality_report_v1.pdf")
    assert any("right-to-left" in note for note in checked.notes)
    assert any("letter shaping" in note for note in checked.notes)
    assert report.pages(export_manager.report_downloader(inputs, ALL_SECTIONS)()) >= 1
    assert "א" not in text_of(inputs, report)  # no cell values, in any script


def test_the_page_is_told_what_each_section_will_contain(store) -> None:
    contents = dict(export_manager.report_contents(export_manager.report_inputs(store)))
    assert list(contents) == list(ALL_SECTIONS)
    assert contents[ReportSection.QUALITY_FINDINGS].startswith("No quality checks have been run")
    assert contents[ReportSection.CLEANING_HISTORY].startswith("No cleaning steps")

    quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig())
    quality_manager.create_rule(store, RuleType.UNIQUE, "order_id", UniqueParams())
    quality_manager.create_rule(store, RuleType.REQUIRED, "city", RequiredParams(), name="City")
    quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)
    clean(store)  # the Cleaned run is now Outdated
    contents = dict(export_manager.report_contents(export_manager.report_inputs(store)))
    assert contents[ReportSection.QUALITY_FINDINGS] == (
        "Latest runs: Cleaned v1 (Outdated), Original: not run."
    )
    assert contents[ReportSection.CUSTOM_RULES] == "2 rules, 2 with results."
    assert contents[ReportSection.CLEANING_HISTORY] == "1 cleaning step."
    assert contents[ReportSection.DATASET_PROFILE].startswith("Cleaned v2: 3 rows × 3 columns")
    assert contents[ReportSection.COMPARISON] == "Original v1 and Cleaned v2."
