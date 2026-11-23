"""Contracts of the Quality Impact section: Original compared with Cleaned.

Counts and comparisons are computed by ``core.cleaning.impact`` from the data itself;
presentation lives in ``ui.impact``. Nothing here is a quality score. Columns are
matched by exact name only: a column absent from one dataset has no value there (None),
never 0, and renames are not inferred.
"""

from dataclasses import dataclass
from enum import StrEnum


class QualityDimension(StrEnum):
    """The views of Quality Impact, in the order they are offered (Overview first)."""

    OVERVIEW = "overview"
    MISSING_VALUES = "missing_values"
    DUPLICATES = "duplicates"
    VALIDITY = "validity"
    CONSISTENCY = "consistency"
    STRUCTURE = "structure"

    @property
    def label(self) -> str:
        return {
            QualityDimension.OVERVIEW: "Overview",
            QualityDimension.MISSING_VALUES: "Missing values",
            QualityDimension.DUPLICATES: "Duplicates",
            QualityDimension.VALIDITY: "Validity",
            QualityDimension.CONSISTENCY: "Consistency",
            QualityDimension.STRUCTURE: "Structure",
        }[self]


class QualityMetric(StrEnum):
    """The four counts compared between Original and Cleaned (no score is derived)."""

    MISSING_CELLS = "missing_cells"
    DUPLICATE_ROWS = "duplicate_rows"
    ROWS = "rows"
    COLUMNS = "columns"

    @property
    def label(self) -> str:
        return {
            QualityMetric.MISSING_CELLS: "Missing cells",
            QualityMetric.DUPLICATE_ROWS: "Duplicate rows",
            QualityMetric.ROWS: "Rows",
            QualityMetric.COLUMNS: "Columns",
        }[self]


class ColumnPresence(StrEnum):
    """Where a column exists. A column absent from one side has no count there, not 0."""

    BOTH = "In both"
    ORIGINAL_ONLY = "Not in Cleaned (deleted or renamed)"
    CLEANED_ONLY = "Only in Cleaned (new or renamed)"


@dataclass(frozen=True)
class QualityCounts:
    """Counts of one dataset, by Profiling's rules (``core.cleaning.impact``).

    ``missing_by_column`` lists every column in order, as ``(name, missing cells)``.
    """

    rows: int
    columns: int
    missing_cells: int
    duplicate_rows: int
    missing_by_column: tuple[tuple[str, int], ...] = ()

    def value(self, metric: QualityMetric) -> int:
        return getattr(self, QualityMetric(metric).value)


@dataclass(frozen=True)
class ColumnMissingChange:
    """Missing cells of one column name in Original and Cleaned (None where it is absent)."""

    name: str
    original: int | None
    cleaned: int | None

    @property
    def presence(self) -> ColumnPresence:
        if self.original is None:
            return ColumnPresence.CLEANED_ONLY
        if self.cleaned is None:
            return ColumnPresence.ORIGINAL_ONLY
        return ColumnPresence.BOTH

    @property
    def difference(self) -> int | None:
        """Cleaned minus Original, only for a column present in both."""
        if self.original is None or self.cleaned is None:
            return None
        return self.cleaned - self.original


@dataclass(frozen=True)
class QualityImpact:
    """Original and Cleaned counts side by side; columns matched by exact name only."""

    original: QualityCounts
    cleaned: QualityCounts
    columns: tuple[ColumnMissingChange, ...] = ()

    def difference(self, metric: QualityMetric) -> int:
        """Cleaned minus Original."""
        return self.cleaned.value(metric) - self.original.value(metric)


@dataclass(frozen=True)
class DuplicateCounts:
    """Whole-row duplicates of one dataset (missing equals missing).

    ``repeated_rows`` repeat an earlier identical row (removing duplicates would delete
    them); ``rows_in_groups`` belong to a group of two or more identical rows, first
    occurrences included; each group keeps one row, so ``groups`` is their difference.
    """

    repeated_rows: int
    rows_in_groups: int

    @property
    def groups(self) -> int:
        return self.rows_in_groups - self.repeated_rows


class ColumnChange(StrEnum):
    """A column's structural status. A changed type is one status, never removed + added."""

    UNCHANGED = "Unchanged"
    TYPE_CHANGED = "Type changed"
    NOT_IN_CLEANED = "Not in Cleaned"
    ONLY_IN_CLEANED = "Only in Cleaned"


@dataclass(frozen=True)
class ColumnStructureChange:
    """One column name with its stored type in Original and Cleaned (None where absent)."""

    name: str
    original_type: str | None
    cleaned_type: str | None

    @property
    def change(self) -> ColumnChange:
        if self.original_type is None:
            return ColumnChange.ONLY_IN_CLEANED
        if self.cleaned_type is None:
            return ColumnChange.NOT_IN_CLEANED
        if self.original_type != self.cleaned_type:
            return ColumnChange.TYPE_CHANGED
        return ColumnChange.UNCHANGED


class RuleComparability(StrEnum):
    """On which datasets a rule could be evaluated. Only "both" compares violations."""

    BOTH = "Evaluated in both"
    ORIGINAL_ONLY = "Evaluated in Original only"
    CLEANED_ONLY = "Evaluated in Cleaned only"
    NEITHER = "Not evaluated in either"


@dataclass(frozen=True)
class RuleCheck:
    """The compact result of one rule revision on one dataset version.

    ``failed`` rows of ``checked`` rows failed. A rule that could not be evaluated has
    ``not_evaluated`` set to why (for example "column not found") and no counts: it is
    never shown as zero violations.
    """

    checked: int = 0
    failed: int = 0
    not_evaluated: str | None = None
    message: str | None = None

    @property
    def evaluated(self) -> bool:
        return self.not_evaluated is None


@dataclass(frozen=True)
class RuleComparison:
    """One rule's violations in Original and Cleaned (``rule_id`` at ``revision``)."""

    rule_id: str
    revision: int
    label: str
    rule_type: str
    column: str
    original: RuleCheck
    cleaned: RuleCheck

    @property
    def comparability(self) -> RuleComparability:
        if self.original.evaluated and self.cleaned.evaluated:
            return RuleComparability.BOTH
        if self.original.evaluated:
            return RuleComparability.ORIGINAL_ONLY
        if self.cleaned.evaluated:
            return RuleComparability.CLEANED_ONLY
        return RuleComparability.NEITHER

    @property
    def difference(self) -> int | None:
        """Cleaned minus Original failed rows, only for a rule evaluated in both."""
        if self.comparability is not RuleComparability.BOTH:
            return None
        return self.cleaned.failed - self.original.failed


class ConsistencyMetric(StrEnum):
    """What Consistency compares, each from one automatic check's Issue findings."""

    FORMATTING = "formatting"
    TYPE_MISMATCHES = "type_mismatches"

    @property
    def label(self) -> str:
        return {
            ConsistencyMetric.FORMATTING: "Formatting inconsistencies",
            ConsistencyMetric.TYPE_MISMATCHES: "Type mismatches",
        }[self]

    @property
    def check_label(self) -> str:
        """The automatic check that measures it (the same check on both datasets)."""
        return {
            ConsistencyMetric.FORMATTING: "Inconsistent Text",
            ConsistencyMetric.TYPE_MISMATCHES: "Mixed Types",
        }[self]


@dataclass(frozen=True)
class ColumnCheck:
    """One check on one column of one dataset: its affected cells (each counted once),
    or why the column was not measured (``cells`` is None, never 0)."""

    cells: int | None
    reason: str | None = None

    @property
    def measured(self) -> bool:
        return self.cells is not None


@dataclass(frozen=True)
class ColumnConsistency:
    """Both consistency checks on one column of one dataset.

    ``extra_space_cells`` are the formatting cells whose group has a single spelling with
    extra spaces (part of ``formatting``, not added to it).
    """

    name: str
    formatting: ColumnCheck
    type_mismatches: ColumnCheck
    extra_space_cells: int = 0

    def check(self, metric: ConsistencyMetric) -> ColumnCheck:
        if ConsistencyMetric(metric) is ConsistencyMetric.FORMATTING:
            return self.formatting
        return self.type_mismatches


class ConsistencyComparability(StrEnum):
    """Whether one metric of one column can be compared. Only "both" is compared."""

    BOTH = "Checked in both"
    ORIGINAL_ONLY = "Checked in Original only"
    CLEANED_ONLY = "Checked in Cleaned only"
    NEITHER = "Not checked in either"
    NOT_IN_CLEANED = "Not in Cleaned"
    ONLY_IN_CLEANED = "Only in Cleaned"


@dataclass(frozen=True)
class ColumnConsistencyChange:
    """One column name's consistency in Original and Cleaned (None where it is absent)."""

    name: str
    original: ColumnConsistency | None
    cleaned: ColumnConsistency | None

    def side(self, metric: ConsistencyMetric, cleaned: bool) -> ColumnCheck | None:
        column = self.cleaned if cleaned else self.original
        return None if column is None else column.check(metric)

    def comparability(self, metric: ConsistencyMetric) -> ConsistencyComparability:
        if self.cleaned is None:
            return ConsistencyComparability.NOT_IN_CLEANED
        if self.original is None:
            return ConsistencyComparability.ONLY_IN_CLEANED
        before = self.original.check(metric).measured
        after = self.cleaned.check(metric).measured
        if before and after:
            return ConsistencyComparability.BOTH
        if before:
            return ConsistencyComparability.ORIGINAL_ONLY
        if after:
            return ConsistencyComparability.CLEANED_ONLY
        return ConsistencyComparability.NEITHER

    def difference(self, metric: ConsistencyMetric) -> int | None:
        """Cleaned minus Original cells, only when the same check measured both."""
        if self.comparability(metric) is not ConsistencyComparability.BOTH:
            return None
        return self.cleaned.check(metric).cells - self.original.check(metric).cells
