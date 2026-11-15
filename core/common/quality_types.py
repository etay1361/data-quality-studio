"""Shared contracts for automatic quality checks (PRODUCT_SPEC.md, section 6).

These types are used by ``core.quality`` (which produces them), ``state`` (which stores
them), and ``ui`` (which displays them), so they live in ``core.common``.

Terms
-----
- A *finding* is one detected problem, for example "customer_segment: 25 missing cells"
  or one group of identical rows. Its *severity* says how certain or serious it is:
  ``Issue`` (a definite problem) or ``Review`` (worth a look, possibly fine).
- A *check result* is the outcome of one check over the dataset: its findings, and the
  units the Quality Score uses (``relevant_units`` and ``affected_units``).
- Severity never decides whether a check counts toward the Quality Score; whether the
  check completed, applied, and has a valid denominator does.

Row positions in findings are 0-based positions in the dataset version that was
checked. They are for inspection only and never identify a finding by themselves:
stable identity is derived from ``Finding.key`` and the affected data (Step 6).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

import numpy as np

from core.common.data_types import DatasetSource


class CheckId(StrEnum):
    """The six automatic checks, in the order they are presented."""

    MISSING_VALUES = "missing_values"
    DUPLICATE_ROWS = "duplicate_rows"
    MIXED_TYPES = "mixed_types"
    INCONSISTENT_TEXT = "inconsistent_text"
    OUTLIERS = "outliers"
    EMPTY_COLUMNS = "empty_columns"

    @property
    def label(self) -> str:
        return _CHECK_LABELS[self]


_CHECK_LABELS = {
    CheckId.MISSING_VALUES: "Missing Values",
    CheckId.DUPLICATE_ROWS: "Duplicate Rows",
    CheckId.MIXED_TYPES: "Mixed Types",
    CheckId.INCONSISTENT_TEXT: "Inconsistent Text",
    CheckId.OUTLIERS: "Outliers",
    CheckId.EMPTY_COLUMNS: "Empty Columns",
}


class Severity(StrEnum):
    """How certain or serious a finding is. It does not weight the Quality Score."""

    ISSUE = "Issue"
    REVIEW = "Review"


class ReviewStatus(StrEnum):
    """The user's review decision for a finding. It never changes the Quality Score."""

    OPEN = "Open"
    REVIEWED = "Reviewed"
    IGNORED = "Ignored"


class CheckOutcome(StrEnum):
    """How a check ended. An incomplete check is never reported as Passed."""

    PASSED = "Passed"
    FINDINGS_DETECTED = "Findings Detected"
    NOT_APPLICABLE = "Not Applicable"
    FAILED = "Failed"


class Freshness(StrEnum):
    """Whether results still describe the current version of their source dataset."""

    CURRENT = "Current"
    OUTDATED = "Outdated"


class ScoringUnit(StrEnum):
    """What a check counts for the Quality Score."""

    CELL = "cell"
    ROW = "row"
    VALUE = "value"
    COLUMN = "column"

    def plural(self, count: int) -> str:
        return self.value if count == 1 else f"{self.value}s"


class FindingScope(StrEnum):
    """What a finding's rows mean.

    ``CELLS``: specific cells in the listed rows are affected. ``ROWS``: whole rows are
    affected (duplicate rows). ``COLUMN``: the column as a whole is affected (an empty
    column); it lists no rows, so it never inflates the affected-row count.
    """

    CELLS = "cells"
    ROWS = "rows"
    COLUMN = "column"


@dataclass(frozen=True, eq=False)
class Finding:
    """One detected problem.

    ``key`` is a content-based description of the finding within its check and kind,
    for example ``("customer_segment", "consumer")`` for a text variant group. It never
    contains row positions or index labels. ``row_positions`` (read-only, sorted) lists
    the affected rows for inspection. ``cell_count`` counts affected cells for
    ``CELLS`` findings and is 0 otherwise. ``details`` holds check-specific evidence
    such as bounds, variants, or counts.
    """

    check: CheckId
    kind: str
    severity: Severity
    scope: FindingScope
    columns: tuple[str, ...]
    key: tuple[str, ...]
    title: str
    explanation: str
    recommendation: str | None
    row_positions: np.ndarray = field(repr=False)
    cell_count: int
    details: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        positions = np.unique(np.asarray(self.row_positions, dtype=np.int64))
        positions.setflags(write=False)
        object.__setattr__(self, "row_positions", positions)
        if not isinstance(self.details, MappingProxyType):
            object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    @property
    def row_count(self) -> int:
        return len(self.row_positions)


@dataclass(frozen=True)
class SkippedColumn:
    """A column a check did not evaluate, with the reason shown to the user."""

    column: str
    reason: str


@dataclass(frozen=True, eq=False)
class CheckResult:
    """The result of one check.

    ``relevant_units`` and ``affected_units`` feed the Quality Score; ``unit`` names
    what they count. ``scored`` is False when the check completed but must not count
    toward the score (``not_scored_reason`` says why). ``affected_units`` counts each
    unit once, even when several findings mention it.
    """

    check: CheckId
    outcome: CheckOutcome
    findings: tuple[Finding, ...]
    unit: ScoringUnit
    relevant_units: int
    affected_units: int
    scored: bool
    not_scored_reason: str | None = None
    columns_checked: tuple[str, ...] = ()
    columns_skipped: tuple[SkippedColumn, ...] = ()
    limitations: tuple[str, ...] = ()
    error: str | None = None

    @classmethod
    def failed(cls, check: CheckId, unit: ScoringUnit, error: str) -> "CheckResult":
        """A check that could not complete: no findings, never scored, never Passed."""
        return cls(
            check=check,
            outcome=CheckOutcome.FAILED,
            findings=(),
            unit=unit,
            relevant_units=0,
            affected_units=0,
            scored=False,
            not_scored_reason="The check failed and did not complete.",
            error=error,
        )

    @property
    def finding_count(self) -> int:
        return len(self.findings)

    @property
    def issue_count(self) -> int:
        return sum(finding.severity is Severity.ISSUE for finding in self.findings)

    @property
    def review_count(self) -> int:
        return sum(finding.severity is Severity.REVIEW for finding in self.findings)

    @property
    def affected_rows(self) -> int:
        """Distinct rows named by cell- and row-level findings (column findings excluded)."""
        return len(unique_rows(self.findings))

    @property
    def affected_cells(self) -> int:
        """Distinct cells named by this check's cell-level findings.

        Findings of one check can name the same cell (for example a formatting variant
        that is also a possible spelling variant); each cell is counted once.
        """
        rows_by_column: dict[str, list[np.ndarray]] = {}
        for finding in self.findings:
            if finding.scope is FindingScope.CELLS:
                for column in finding.columns:
                    rows_by_column.setdefault(column, []).append(finding.row_positions)
        return sum(len(np.unique(np.concatenate(rows))) for rows in rows_by_column.values())

    @property
    def affected_columns(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for finding in self.findings:
            for column in finding.columns:
                seen.setdefault(column, None)
        return tuple(seen)


def unique_rows(findings: Iterable[Finding]) -> np.ndarray:
    """Distinct row positions named by cell- and row-level findings."""
    arrays = [f.row_positions for f in findings if f.scope is not FindingScope.COLUMN]
    if not arrays:
        return np.empty(0, dtype=np.int64)
    return np.unique(np.concatenate(arrays))


@dataclass(frozen=True)
class KeyColumnSuggestion:
    """A column that may identify records, suggested for the key-duplicate check."""

    column: str
    reason: str
    distinct_pct: float


@dataclass(frozen=True)
class QualityConfig:
    """Which checks to run, and the optional key columns for key-duplicate detection."""

    checks: frozenset[CheckId] = frozenset(CheckId)
    key_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckScore:
    """One check's contribution to the Quality Score, with its exact inputs."""

    check: CheckId
    unit: ScoringUnit
    relevant_units: int
    affected_units: int
    score: float
    display: str


@dataclass(frozen=True)
class ExcludedCheck:
    """A check that does not count toward the score, with the reason."""

    check: CheckId
    reason: str


@dataclass(frozen=True)
class QualityScore:
    """The overall Quality Score and how it was calculated.

    ``value`` is None when no check is eligible (``display`` is then None too).
    ``rounded_to_100`` is True when the displayed value is "100.0" although the exact
    score is below 100, so the interface can disclose the rounding.
    """

    value: float | None
    display: str | None
    rounded_to_100: bool
    checks: tuple[CheckScore, ...]
    excluded: tuple[ExcludedCheck, ...]

    @property
    def scored_count(self) -> int:
        return len(self.checks)

    @property
    def coverage(self) -> str:
        """For example "Based on 5 of 6 checks." or "No check could be scored."."""
        total = self.scored_count + len(self.excluded)
        if not self.checks:
            return "No check could be scored."
        return f"Based on {self.scored_count} of {total} checks."


# --- Runs and identity ---------------------------------------------------------------


@dataclass(frozen=True)
class SourceIdentity:
    """The dataset, source (Original or Cleaned), and version a run was computed from."""

    dataset_id: str
    source: DatasetSource
    version: int

    @property
    def label(self) -> str:
        return f"{self.source.label} · v{self.version}"


@dataclass(frozen=True, eq=False)
class TrackedFinding:
    """A finding with its identity across runs.

    ``finding_id`` names the finding from its check, kind, columns, and content key
    (never from row positions or index labels). ``evidence`` fingerprints the data
    behind it: the content of every affected row, as a multiset, so reordering rows or
    changing the index keeps it, while any change to the affected records changes it.
    A review status is kept only when both match. ``ambiguous`` findings (an identity
    shared by two findings of one run, or data that could not be fingerprinted) never
    keep a status and cannot be reviewed.
    """

    finding: Finding
    finding_id: str
    evidence: str
    ambiguous: bool = False


@dataclass(frozen=True, eq=False)
class QualityRun:
    """One execution of the selected checks on one source version.

    ``table`` lists every finding once (no row data), built once per run so the Issue
    Explorer can search, filter, and page through all findings without recomputing.
    """

    run_id: str
    identity: SourceIdentity
    config: QualityConfig
    results: tuple[CheckResult, ...]
    score: QualityScore
    findings: tuple[TrackedFinding, ...]
    table: Any = field(repr=False)  # pandas.DataFrame; see core.quality.runner
    started_at: Any  # datetime (UTC)
    duration_s: float
    row_count: int
    column_count: int

    @property
    def finding_count(self) -> int:
        return len(self.findings)

    @property
    def issue_count(self) -> int:
        return sum(t.finding.severity is Severity.ISSUE for t in self.findings)

    @property
    def review_count(self) -> int:
        return sum(t.finding.severity is Severity.REVIEW for t in self.findings)

    @property
    def affected_rows(self) -> int:
        """Distinct rows named by any cell- or row-level finding of any check."""
        return len(unique_rows(t.finding for t in self.findings))

    @property
    def affected_columns(self) -> tuple[str, ...]:
        """Distinct dataset columns named by any finding of any check, in first-mention order.

        Each column counts once, however many findings name it. Cell-level findings name
        their column, whole-column findings (empty columns) theirs, and repeated-key
        findings their key columns. Exact duplicate rows concern whole rows and name no
        column, so they add affected rows but no affected columns.
        """
        seen: dict[str, None] = {}
        for tracked in self.findings:
            for column in tracked.finding.columns:
                seen.setdefault(column, None)
        return tuple(seen)

    def result(self, check: CheckId) -> CheckResult | None:
        return next((result for result in self.results if result.check is check), None)
