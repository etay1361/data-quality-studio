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


@dataclass(frozen=True)
class ImportOptions:
    """How a file is read.

    ``header_row`` is 1-based and counts rows as they appear in the file: for XLSX it
    is the worksheet row number; for CSV it is the record number, counting blank lines.
    ``sheet_name`` is required for XLSX and must be ``None`` for CSV.
    """

    header_row: int = 1
    sheet_name: str | None = None


@dataclass(frozen=True)
class ColumnSchema:
    """Name and inferred type of one imported column."""

    position: int
    name: str
    kind: ColumnKind
    dtype: str
