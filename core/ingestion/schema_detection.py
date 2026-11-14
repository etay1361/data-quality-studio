"""Column type inspection for imported datasets (DEVELOPMENT_PLAN.md, task 2.2).

This reports the types the imported columns have: for CSV, the lossless types chosen
by ``core.ingestion.column_types``; for XLSX, the types stored in the workbook. It does
not convert values; type conversion is a Cleaning operation (Phase 4).
"""

import pandas as pd
from pandas.api import types as ptypes

from core.common.data_types import ColumnKind, ColumnSchema

# Results of pandas.api.types.infer_dtype for object columns.
_INFERRED_KINDS = {
    "string": ColumnKind.TEXT,
    "integer": ColumnKind.INTEGER,
    "floating": ColumnKind.DECIMAL,
    "mixed-integer-float": ColumnKind.DECIMAL,
    "decimal": ColumnKind.DECIMAL,
    "boolean": ColumnKind.BOOLEAN,
    "datetime": ColumnKind.DATETIME,
    "datetime64": ColumnKind.DATETIME,
    "date": ColumnKind.DATETIME,
    "time": ColumnKind.DATETIME,
    "mixed": ColumnKind.MIXED,
    "mixed-integer": ColumnKind.MIXED,
}


def detect_column_kind(series: pd.Series) -> ColumnKind:
    """Classify a column by the values pandas parsed, ignoring missing values."""
    if series.isna().all():
        return ColumnKind.EMPTY
    dtype = series.dtype
    if ptypes.is_bool_dtype(dtype):
        return ColumnKind.BOOLEAN
    if ptypes.is_integer_dtype(dtype):
        return ColumnKind.INTEGER
    if ptypes.is_float_dtype(dtype):
        return ColumnKind.DECIMAL
    if ptypes.is_datetime64_any_dtype(dtype):
        return ColumnKind.DATETIME
    if isinstance(dtype, pd.StringDtype):
        return ColumnKind.TEXT
    return _INFERRED_KINDS.get(ptypes.infer_dtype(series, skipna=True), ColumnKind.OTHER)


def describe_columns(data: pd.DataFrame) -> tuple[ColumnSchema, ...]:
    """Return the name, inferred kind, and pandas dtype of every column, in order."""
    columns = []
    for index, name in enumerate(data.columns):
        series = data.iloc[:, index]
        columns.append(
            ColumnSchema(
                position=index + 1,
                name=str(name),
                kind=detect_column_kind(series),
                dtype=str(series.dtype),
            )
        )
    return tuple(columns)
