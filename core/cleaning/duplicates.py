"""Duplicate-row removal (PRODUCT_SPEC.md, section 7: Duplicate Handling).

``RemoveDuplicateRows`` removes every row whose values equal those of an earlier row in
all columns, keeping the first occurrence; the remaining rows keep their order and
their row labels. Row labels themselves are not compared.

Values are compared exactly within each column's type (``core.cleaning.support``):
nothing is converted to text, all missing values of a typed column are equal to each
other, and in object columns ``1``, ``1.0``, ``True`` and ``"1"`` differ, as do the
missing markers ``None``, ``NaN``, ``pd.NA`` and ``NaT``. Only exact duplicates are
removed; there is no fuzzy or approximate matching.

Data without rows or without columns has nothing to compare and is left unchanged.
Resolved settings record how many rows were removed and how many distinct rows had
duplicates.
"""

from dataclasses import dataclass
from typing import ClassVar

import numpy as np
import pandas as pd

from core.cleaning.support import summarize, value_codes
from core.common.cleaning_types import OperationResult


@dataclass(frozen=True)
class RemoveDuplicateRows:
    """Remove exact duplicate rows, keeping the first occurrence of each."""

    operation_type: ClassVar[str] = "remove_duplicate_rows"

    @property
    def columns(self) -> tuple[str, ...]:
        return ()  # whole rows: every column is compared

    def describe(self) -> str:
        return "Remove duplicate rows, keeping the first occurrence"

    def apply(self, data: pd.DataFrame) -> OperationResult:
        rows, width = data.shape
        if not rows or not width:
            duplicate = np.zeros(rows, dtype=bool)
            groups = 0
        else:
            codes = pd.DataFrame(
                np.column_stack([value_codes(data.iloc[:, position]) for position in range(width)])
            )
            duplicate = codes.duplicated(keep="first").to_numpy()
            groups = int(codes[duplicate].drop_duplicates().shape[0])
        kept = np.flatnonzero(~duplicate)
        result = data if len(kept) == rows else data.iloc[kept]
        params = {"removed_rows": int(duplicate.sum()), "duplicated_rows_kept": groups}
        return OperationResult(result, summarize(data, result, kept_rows=kept), params)
