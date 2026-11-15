"""The six automatic quality checks (PRODUCT_SPEC.md, section 6).

This module is the public interface of ``core.quality``'s checks. Each check is a pure
function: it reads a DataFrame, never changes it, and returns a ``CheckResult``.

=====================  ================================================  ===========
Check                  Function                                          Score unit
=====================  ================================================  ===========
Missing Values         ``check_missing_values(data)``                    cell
Duplicate Rows         ``check_duplicate_rows(data, key_columns=())``    row
Mixed Types            ``check_mixed_types(data)``                       cell
Inconsistent Text      ``check_inconsistent_text(data, fuzzy_...)``      cell
Outliers               ``check_outliers(data)``                          value
Empty Columns          ``check_empty_columns(data)``                     column
=====================  ================================================  ===========

``suggest_key_columns(data)`` proposes columns for the optional key-duplicate check.
Running the selected checks together, isolating failures, and identifying findings
across runs belong to the quality runner (Milestone 2, Step 6).
"""

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Final

from core.common.quality_types import CheckId, ScoringUnit
from core.quality.completeness import check_empty_columns, check_missing_values
from core.quality.duplicates import check_duplicate_rows, suggest_key_columns
from core.quality.mixed_types import check_mixed_types
from core.quality.outliers import check_outliers
from core.quality.text_consistency import check_inconsistent_text

CHECK_FUNCTIONS: Final[Mapping[CheckId, Callable]] = MappingProxyType(
    {
        CheckId.MISSING_VALUES: check_missing_values,
        CheckId.DUPLICATE_ROWS: check_duplicate_rows,
        CheckId.MIXED_TYPES: check_mixed_types,
        CheckId.INCONSISTENT_TEXT: check_inconsistent_text,
        CheckId.OUTLIERS: check_outliers,
        CheckId.EMPTY_COLUMNS: check_empty_columns,
    }
)

SCORING_UNITS: Final[Mapping[CheckId, ScoringUnit]] = MappingProxyType(
    {
        CheckId.MISSING_VALUES: ScoringUnit.CELL,
        CheckId.DUPLICATE_ROWS: ScoringUnit.ROW,
        CheckId.MIXED_TYPES: ScoringUnit.CELL,
        CheckId.INCONSISTENT_TEXT: ScoringUnit.CELL,
        CheckId.OUTLIERS: ScoringUnit.VALUE,
        CheckId.EMPTY_COLUMNS: ScoringUnit.COLUMN,
    }
)

__all__ = [
    "CHECK_FUNCTIONS",
    "SCORING_UNITS",
    "check_duplicate_rows",
    "check_empty_columns",
    "check_inconsistent_text",
    "check_missing_values",
    "check_mixed_types",
    "check_outliers",
    "suggest_key_columns",
]
