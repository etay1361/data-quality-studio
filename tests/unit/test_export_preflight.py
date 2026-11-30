"""Export preflight and builds (Milestone 6.1): what a file will be, known before it is."""

import io
from decimal import Decimal

import numpy as np
import openpyxl
import pandas as pd
import pytest

from core.exporting import tabular_export
from core.exporting.tabular_export import MAX_XLSX_CELLS, build, preflight


@pytest.fixture
def mixed() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "=total": [1, 2, 3, 4, 5],  # a column name that looks like a formula
            "big": np.array([1, 10**15, -(10**15), 10**16, -5], dtype=np.int64),
            "unsigned": np.array([1, 2, 3, 10**18, 0], dtype=np.uint64),
            "nullable": pd.array([1, None, 10**15, 2, 3], dtype="Int64"),
            "float": [1.0, np.inf, -np.inf, np.nan, 2.5],
            "flag": [True, False, True, False, True],
            "zoned": pd.to_datetime(["2024-01-01"] * 4 + [None]).tz_localize("UTC"),
            "naive": pd.to_datetime(["2024-01-01"] * 5),
            "text": pd.Series(
                ["=1", "a", None, "+x", " -y"], dtype=pd.StringDtype(na_value=np.nan)
            ),
            "objects": pd.Series(
                [
                    Decimal("1.2345678901234567"),
                    10**20,
                    "@sum",
                    None,
                    pd.Timestamp("2024-01-01", tz="UTC"),
                ],
                dtype=object,
            ),
        }
    )


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_preflight_announces_exactly_the_files_notes(mixed: pd.DataFrame, fmt: str) -> None:
    checked = preflight(mixed, "Orders · v2", fmt)
    written = (tabular_export.csv_export if fmt == "csv" else tabular_export.xlsx_export)(
        mixed, "Orders · v2"
    )
    assert checked.problems == ()
    assert (checked.notes, checked.file_name, checked.mime) == (
        written.notes,
        written.file_name,
        written.mime,
    )
    assert len(checked.notes) > 1  # escapes, long numbers, zones, and infinities were found


def test_builds_are_the_same_files_as_the_writers(mixed: pd.DataFrame) -> None:
    assert build(mixed, "x", "csv") == tabular_export.csv_export(mixed, "x").data
    book = openpyxl.load_workbook(io.BytesIO(build(mixed, "x", "xlsx", sheet_name="Rows")))
    assert book.sheetnames == ["Rows"]
    rows = list(book["Rows"].iter_rows(values_only=True))
    assert len(rows) == 6 and rows[0][0] == "=total"  # literal text, never a formula
    with pytest.raises(ValueError):
        build(mixed, "x", "pdf")


def test_xlsx_is_refused_above_the_cell_budget_and_csv_is_not() -> None:
    columns = 4
    rows = MAX_XLSX_CELLS // columns + 1
    wide = pd.DataFrame(np.zeros((rows, columns), dtype=np.int8))
    refused = preflight(wide, "wide", "xlsx")
    assert refused.notes == () and "limited to 2,000,000 cells" in refused.problems[0]
    with pytest.raises(tabular_export.ExportError, match="2,000,000 cells"):
        tabular_export.xlsx_export(wide, "wide")
    assert preflight(wide, "wide", "csv").problems == ()
    fits = preflight(wide.iloc[:-1], "fits", "xlsx")  # exactly the budget
    assert fits.problems == ()


def test_file_names_are_safe() -> None:
    assert preflight(
        pd.DataFrame({"a": [1]}), "../Paid: orders/2024 (Outdated)", "csv"
    ).file_name == ("Paid_orders_2024_Outdated.csv")
