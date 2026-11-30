"""Contracts of the PDF quality report (PRODUCT_SPEC.md, section 10; Milestone 6.3).

Seven individually selectable sections, in a fixed order. Only available and relevant
content is included: a section whose information does not exist says so instead of
being left out silently, and nothing is computed that the application does not compute.
"""

from enum import StrEnum
from typing import Final


class ReportSection(StrEnum):
    EXECUTIVE_SUMMARY = "executive_summary"
    DATASET_PROFILE = "dataset_profile"
    QUALITY_FINDINGS = "quality_findings"
    CUSTOM_RULES = "custom_rules"
    CLEANING_HISTORY = "cleaning_history"
    COMPARISON = "comparison"
    NOTES = "notes"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def number(self) -> int:
        return list(ReportSection).index(self) + 1


_LABELS: Final = {
    ReportSection.EXECUTIVE_SUMMARY: "Executive Summary",
    ReportSection.DATASET_PROFILE: "Dataset Profile",
    ReportSection.QUALITY_FINDINGS: "Automatic Quality Findings",
    ReportSection.CUSTOM_RULES: "Custom Validation Results",
    ReportSection.CLEANING_HISTORY: "Cleaning History",
    ReportSection.COMPARISON: "Original vs Cleaned Comparison",
    ReportSection.NOTES: "Notes & Limitations",
}

ALL_SECTIONS: Final = tuple(ReportSection)
