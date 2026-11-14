"""Shared data contracts used by core processing, state managers, and the UI."""

from dataclasses import dataclass
from enum import StrEnum


class FileType(StrEnum):
    """Supported import formats (PRODUCT_SPEC.md, section 4)."""

    CSV = "csv"
    XLSX = "xlsx"

    @property
    def label(self) -> str:
        return self.value.upper()


class ColumnKind(StrEnum):
    """Column type as inferred at import time, in user-facing terms."""

    INTEGER = "Integer"
    DECIMAL = "Decimal"
    BOOLEAN = "Boolean"
    DATETIME = "Date/time"
    TEXT = "Text"
    MIXED = "Mixed"
    EMPTY = "Empty"
    OTHER = "Other"


class DatasetSource(StrEnum):
    """A managed dataset that read-only features can use (PRODUCT_SPEC.md, sections 5 and 6).

    Profiling and Quality use Cleaned by default and let the user switch to Original.
    """

    ORIGINAL = "original"
    CLEANED = "cleaned"

    @property
    def label(self) -> str:
        return self.value.capitalize()


class ImportType(StrEnum):
    """How a CSV column is stored on import (``core/ingestion/column_types.py``)."""

    TEXT = "Text"
    NUMBER = "Number"
    BOOLEAN = "Boolean"
    EMPTY = "Empty"


@dataclass(frozen=True)
class ImportOptions:
    """How a file is read.

    ``header_row`` is 1-based and counts rows as they appear in the file: for XLSX it
    is the worksheet row number; for CSV it is the record number, counting blank lines.
    ``sheet_name`` is required for XLSX and must be ``None`` for CSV.
    """

    header_row: int = 1
    sheet_name: str | None = None
    column_types: tuple[tuple[str, ImportType], ...] = ()
    """Types the user chose instead of the automatic ones, as (column name, type) pairs.

    Only CSV columns can be overridden; XLSX cells keep the types stored in the workbook.
    """


@dataclass(frozen=True)
class ColumnTypePlan:
    """How one column is imported, and which other types the user may choose.

    ``automatic`` is the conservative default; ``chosen`` is what the import uses.
    ``options`` lists every type the user may choose (empty when there is no choice).
    ``note`` explains the automatic type when it matters, for example why a column of
    numbers was kept as text. ``loss`` describes how the chosen type changes values,
    with ``loss_examples`` as (original, imported) pairs; both are empty when the
    chosen type keeps every value exactly.
    """

    position: int
    name: str
    automatic: ImportType
    chosen: ImportType
    options: tuple[ImportType, ...] = ()
    note: str | None = None
    loss: str | None = None
    loss_examples: tuple[tuple[str, str], ...] = ()

    @property
    def overridden(self) -> bool:
        return self.chosen is not self.automatic


@dataclass(frozen=True)
class ColumnSchema:
    """Name and inferred type of one imported column."""

    position: int
    name: str
    kind: ColumnKind
    dtype: str


class SemanticType(StrEnum):
    """What a column's values most likely represent, independent of how they are stored.

    See ``core/profiling/semantic_types.py`` for the decision rules.
    """

    NUMERIC = "Numeric"
    DATE = "Date"
    BOOLEAN = "Boolean"
    IDENTIFIER = "Identifier"
    TEXT = "Text"
    MIXED = "Mixed"
    EMPTY = "Empty"


class MismatchReason(StrEnum):
    """Why a value does not match a column's likely type."""

    NOT_A_NUMBER = "not a number"
    NOT_A_DATE = "not a date"
    OTHER_DATE_FORMAT = "different date format"
    AMBIGUOUS_DATE = "ambiguous day/month order"
    BLANK = "blank text"


@dataclass(frozen=True)
class MismatchCount:
    """How many values do not match for one reason.

    ``detail`` names the other date format for ``OTHER_DATE_FORMAT`` (for example
    ``"MM/DD/YYYY"``) and the two possible readings for ``AMBIGUOUS_DATE``; it is
    ``None`` otherwise.
    """

    reason: MismatchReason
    count: int
    detail: str | None = None

    @property
    def label(self) -> str:
        return f"{self.reason.value} ({self.detail})" if self.detail else self.reason.value


@dataclass(frozen=True, slots=True)
class MismatchExample:
    """One value that does not match the column's likely type.

    ``position`` is the 0-based position of the row in the profiled dataset; ``row``
    is the row's index label, which differs from the position when the dataset does
    not have a default index.
    """

    position: int
    row: object
    value: object
    reason: MismatchReason
    detail: str | None = None

    @property
    def reason_label(self) -> str:
        return f"{self.reason.value} ({self.detail})" if self.detail else self.reason.value


@dataclass(frozen=True)
class SemanticInference:
    """The stored type and the likely semantic type of one column.

    Counts consider non-missing values only (``evaluated``). ``recognized`` values
    match the likely type; ``mismatch_count`` values do not, summarized by reason with
    a few examples. Nothing in the column is converted or changed.
    """

    stored_kind: ColumnKind
    semantic_type: SemanticType
    inferred: bool
    evaluated: int
    recognized: int
    mismatch_count: int = 0
    mismatch_reasons: tuple[MismatchCount, ...] = ()
    mismatch_examples: tuple[MismatchExample, ...] = ()
    reference_type: SemanticType | None = None
    date_format: str | None = None
    date_format_label: str | None = None
    ambiguous_date_order: bool = False
    insufficient_data: bool = False
    identifier_signals: tuple[str, ...] = ()

    @property
    def recognition_pct(self) -> float | None:
        """Share of non-missing values that match the likely type, in percent."""
        return None if self.evaluated == 0 else 100 * self.recognized / self.evaluated

    @property
    def label(self) -> str:
        """User-facing name, for example "Likely Date" or "Numeric"."""
        if self.semantic_type is SemanticType.MIXED:
            return "Mixed"
        if self.inferred:
            return f"Likely {self.semantic_type.value}"
        return self.semantic_type.value


# --- Profiling results ---------------------------------------------------------------


class ConversionAction(StrEnum):
    """A type conversion that Cleaning (Phase 4) can perform."""

    TO_NUMERIC = "Convert to Numeric"
    TO_DATE = "Convert to Date"


@dataclass(frozen=True)
class ConversionRecommendation:
    """An informational suggestion for Cleaning; Profiling never converts values.

    ``convertible`` values would convert; ``not_convertible`` values would not and need
    attention first. Phase 4 can start its conversion workflow from these fields.
    """

    column: str
    action: ConversionAction
    convertible: int
    not_convertible: int
    date_format: str | None = None
    date_format_label: str | None = None


@dataclass(frozen=True)
class ValueCount:
    """How often a value occurs; ``pct`` is a percentage of the non-missing values."""

    value: object
    count: int
    pct: float


@dataclass(frozen=True)
class TopValues:
    """The most frequent values of a column, out of ``distinct`` distinct values."""

    values: tuple[ValueCount, ...]
    distinct: int
    non_missing: int


@dataclass(frozen=True)
class Histogram:
    """Bin edges (one more than the counts) and the number of values in each bin.

    Bins are closed on the left; the last bin also includes its right edge.
    """

    edges: tuple[float, ...]
    counts: tuple[int, ...]


@dataclass(frozen=True)
class FocusedRange:
    """A display-only histogram of the values between two percentiles.

    It never changes the data or the statistics: ``inside`` values lie between
    ``lower`` and ``upper`` (inclusive) and are drawn; ``below`` and ``above`` values
    lie outside and are reported, not drawn.
    """

    lower_pct: int
    upper_pct: int
    lower: float
    upper: float
    histogram: Histogram
    inside: int
    below: int
    above: int

    @property
    def outside(self) -> int:
        return self.below + self.above


@dataclass(frozen=True)
class NumericSummary:
    """Descriptive statistics of the numeric values of a column.

    ``count`` values are included. ``excluded`` values were left out because they are
    not numbers (only for Likely Numeric text columns); ``infinite`` values were left
    out of the statistics and the distribution. Standard deviation is the sample
    standard deviation; quartiles use linear interpolation. Columns with a histogram
    also carry a display-only ``focused`` range, or ``focus_unavailable`` explaining why
    a focused view would not be meaningful.
    """

    count: int
    excluded: int
    infinite: int
    mean: float | None
    std: float | None
    minimum: float | None
    q1: float | None
    median: float | None
    q3: float | None
    maximum: float | None
    histogram: Histogram | None = None
    discrete: tuple[ValueCount, ...] | None = None
    focused: FocusedRange | None = None
    focus_unavailable: str | None = None


@dataclass(frozen=True)
class IdentifierSummary:
    """How often the identifiers of a column repeat.

    Identifiers may legitimately repeat (a customer with several orders). A repeated
    identifier is not a duplicate row: rows sharing an identifier can differ in every
    other column. ``repeated_identifiers`` counts distinct values that occur more than
    once; ``repeat_occurrences`` counts their occurrences after the first.
    ``top_repeated`` lists the most frequent repeated identifiers.
    """

    non_missing: int
    distinct: int
    repeated_identifiers: int
    repeat_occurrences: int
    top_repeated: tuple[ValueCount, ...]

    @property
    def uniqueness_pct(self) -> float | None:
        """Distinct identifiers as a percentage of non-missing values."""
        return None if self.non_missing == 0 else 100 * self.distinct / self.non_missing


@dataclass(frozen=True)
class PeriodCount:
    """Number of values in one calendar period, for example ``2025-03``."""

    label: str
    start: object
    count: int


@dataclass(frozen=True)
class DateSummary:
    """Range and distribution of the date values of a column.

    ``excluded`` values were left out because they do not match the column's date
    format (only for Likely Date text columns). Periods without values are included
    with a count of 0, so gaps stay visible.
    """

    count: int
    excluded: int
    earliest: object
    latest: object
    span_days: int
    granularity: str
    distribution: tuple[PeriodCount, ...]


@dataclass(frozen=True)
class ColumnProfile:
    """Everything Profiling reports about one column.

    ``mismatches`` lists every value that does not match the likely type, in row
    order (``semantic.mismatch_examples`` holds only the first few).
    """

    position: int
    name: str
    dtype: str
    row_count: int
    missing: int
    distinct: int
    semantic: SemanticInference
    numeric: NumericSummary | None = None
    dates: DateSummary | None = None
    top_values: TopValues | None = None
    identifier: IdentifierSummary | None = None
    value_classes: tuple[ValueCount, ...] = ()
    recommendation: ConversionRecommendation | None = None
    mismatches: tuple[MismatchExample, ...] = ()

    @property
    def stored_kind(self) -> ColumnKind:
        return self.semantic.stored_kind

    @property
    def non_missing(self) -> int:
        return self.row_count - self.missing

    @property
    def missing_pct(self) -> float:
        return 0.0 if self.row_count == 0 else 100 * self.missing / self.row_count

    @property
    def distinct_pct(self) -> float | None:
        """Distinct values as a percentage of non-missing values."""
        return None if self.non_missing == 0 else 100 * self.distinct / self.non_missing


@dataclass(frozen=True)
class TypeCount:
    label: str
    count: int


@dataclass(frozen=True)
class DatasetProfile:
    """Dataset-level overview plus a profile of every column, in column order.

    ``duplicate_rows`` counts rows that repeat an earlier row (the rows that removing
    duplicates would delete); ``duplicate_group_rows`` counts every row that belongs
    to a group of identical rows, including the first occurrence.
    """

    row_count: int
    column_count: int
    missing_cells: int
    duplicate_rows: int
    duplicate_group_rows: int
    stored_types: tuple[TypeCount, ...]
    semantic_types: tuple[TypeCount, ...]
    columns: tuple[ColumnProfile, ...]

    @property
    def cell_count(self) -> int:
        return self.row_count * self.column_count

    @property
    def missing_pct(self) -> float:
        return 0.0 if self.cell_count == 0 else 100 * self.missing_cells / self.cell_count
