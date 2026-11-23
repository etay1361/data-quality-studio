"""Quality impact: the Original and Cleaned datasets counted and compared (Milestone 6C).

Counts follow Profiling's rules, so both pages agree: a missing cell is an actual
missing value (``isna``), so placeholder text such as "N/A" is not counted (Quality
reports it as a suspected marker); duplicate rows are rows that repeat an earlier
identical row (``profiler.count_duplicate_rows``). Nothing is scored or judged: the
comparison is counts and their differences. Columns are matched by exact name only; a
column missing on one side has no count there (None), never 0, and renames are not
inferred.

Pure functions: the data is only read, never changed.
"""

import pandas as pd

from core.common.cleaning_types import ColumnMissingChange, QualityCounts, QualityImpact
from core.profiling.profiler import count_duplicate_rows


def quality_counts(data: pd.DataFrame) -> QualityCounts:
    """Rows, columns, missing cells (in total and per column), and duplicate rows."""
    names = tuple(str(name) for name in data.columns)
    if names and len(data):
        per_column = tuple(int(count) for count in data.isna().to_numpy().sum(axis=0))
    else:
        per_column = (0,) * len(names)
    return QualityCounts(
        rows=len(data),
        columns=len(names),
        missing_cells=sum(per_column),
        duplicate_rows=count_duplicate_rows(data),
        missing_by_column=tuple(zip(names, per_column, strict=True)),
    )


def compare(original: QualityCounts, cleaned: QualityCounts) -> QualityImpact:
    """Original and Cleaned side by side, with every column name of either, in order:
    Original's columns first, then those only in Cleaned."""
    before, after = dict(original.missing_by_column), dict(cleaned.missing_by_column)
    names = [*before, *(name for name in after if name not in before)]
    return QualityImpact(
        original=original,
        cleaned=cleaned,
        columns=tuple(
            ColumnMissingChange(name, before.get(name), after.get(name)) for name in names
        ),
    )
