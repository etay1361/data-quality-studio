"""Column type inspection (core/ingestion/schema_detection.py)."""

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import ColumnKind, ColumnSchema
from core.ingestion.schema_detection import describe_columns, detect_column_kind


def objects(*values: object) -> pd.Series:
    """A column of Python objects, as a worksheet column with varied cells is read."""
    return pd.Series(list(values), dtype=object)


@pytest.mark.parametrize(
    ("series", "expected"),
    [
        (pd.Series([1, 2, 3]), ColumnKind.INTEGER),
        (pd.Series([1.5, np.nan, 2.0]), ColumnKind.DECIMAL),
        (pd.Series([True, False]), ColumnKind.BOOLEAN),
        (pd.Series(pd.to_datetime(["2025-01-01", None])), ColumnKind.DATETIME),
        (pd.Series(["a", None, "b"]), ColumnKind.TEXT),
        (pd.Series(["a", None], dtype="string"), ColumnKind.TEXT),
        (objects("a", None, "b"), ColumnKind.TEXT),
        (objects(None, np.nan), ColumnKind.EMPTY),
        (objects(1, "x", 3.5), ColumnKind.MIXED),
        (objects(date(2025, 1, 1), None), ColumnKind.DATETIME),
        (objects(datetime(2025, 1, 1), "n/a"), ColumnKind.MIXED),
        (objects(True, None, False), ColumnKind.BOOLEAN),
        (objects(b"raw", b"bytes"), ColumnKind.OTHER),
    ],
)
def test_column_kinds(series: pd.Series, expected: ColumnKind) -> None:
    assert detect_column_kind(series) is expected


def test_describe_columns_reports_positions_names_kinds_and_dtypes() -> None:
    data = pd.DataFrame({"id": [1, 2], "name": ["a", "b"], 2024: [1.5, None]})
    assert describe_columns(data) == (
        ColumnSchema(position=1, name="id", kind=ColumnKind.INTEGER, dtype="int64"),
        ColumnSchema(position=2, name="name", kind=ColumnKind.TEXT, dtype=str(data["name"].dtype)),
        ColumnSchema(position=3, name="2024", kind=ColumnKind.DECIMAL, dtype="float64"),
    )
