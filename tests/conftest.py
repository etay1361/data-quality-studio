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


class Downloads:
    """The deferred downloads the pages registered, by file name (latest first wins).

    ``fetch`` runs one exactly as Streamlit's server does when the button is clicked: on
    another thread, outside the script run.
    """

    def __init__(self) -> None:
        self.registered: dict[str, Callable[[], bytes]] = {}

    def names(self) -> list[str]:
        return list(self.registered)

    def fetch(self, file_name: str) -> bytes:
        import threading

        result: dict[str, object] = {}

        def run() -> None:
            try:
                result["data"] = self.registered[file_name]()
            except Exception as error:  # reported to the test below
                result["error"] = error

        worker = threading.Thread(target=run, name="deferred-download")
        worker.start()
        worker.join()
        if "error" in result:
            raise result["error"]
        return result["data"]


@pytest.fixture
def downloads(monkeypatch: pytest.MonkeyPatch) -> Downloads:
    """Record every deferred download callable a page registers (Milestone 6.1)."""
    from streamlit.runtime.media_file_manager import MediaFileManager

    recorder = Downloads()
    original = MediaFileManager.add_deferred

    def add_deferred(self, data_callable, mimetype, coordinates, file_name=None, **kwargs):
        if file_name is not None:
            recorder.registered[file_name] = data_callable
        return original(self, data_callable, mimetype, coordinates, file_name=file_name, **kwargs)

    monkeypatch.setattr(MediaFileManager, "add_deferred", add_deferred)
    return recorder
