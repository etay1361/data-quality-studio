"""Shared pytest fixtures."""

import io
from collections.abc import Callable
from pathlib import Path

import openpyxl
import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_TIMEOUT_SECONDS = 60


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture
def make_app() -> Callable[[], AppTest]:
    """Return a factory for a fresh, not-yet-run AppTest of the full application."""

    def factory() -> AppTest:
        return AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=APP_TIMEOUT_SECONDS)

    return factory


XlsxBuilder = Callable[[dict[str, list[list[object]]]], bytes]


@pytest.fixture(scope="session")
def make_xlsx() -> XlsxBuilder:
    """Return a builder of in-memory XLSX workbooks.

    The builder takes ``{sheet name: rows}``; each row is a list of cell values starting
    at column A, and the first row is worksheet row 1. ``None`` leaves a cell empty.
    """

    def build(sheets: dict[str, list[list[object]]]) -> bytes:
        workbook = openpyxl.Workbook()
        workbook.remove(workbook.active)
        for title, rows in sheets.items():
            sheet = workbook.create_sheet(title)
            for row_number, row in enumerate(rows, start=1):
                for column_number, value in enumerate(row, start=1):
                    if value is not None:
                        sheet.cell(row=row_number, column=column_number, value=value)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    return build
