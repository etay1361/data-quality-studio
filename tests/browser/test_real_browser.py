"""Real-browser end-to-end tests (Milestone 6.5).

The application runs on Streamlit's own server and a real Chrome or Chromium drives it
through the DevTools protocol (``choreographer``, already installed with Kaleido; no
new dependency): clicks, typing, file uploads, page navigation, and real downloads,
saved by the browser to a folder and compared byte for byte (or value by value) with
the same export made in-process.

Opt-in, because they start a server and a browser and take about a minute or two:

    DQS_BROWSER_TESTS=1 python -m pytest tests/browser

They are skipped without that variable, or without Chrome or Chromium.
"""

import asyncio
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Final

import openpyxl
import pandas as pd
import pytest

from core.cleaning.duplicates import RemoveDuplicateRows
from core.common.data_types import DatasetSource, ImportOptions
from core.common.quality_types import QualityConfig
from core.exporting import chart_export, tabular_export
from core.ingestion.file_reader import SourceFile, list_worksheets, read_dataset
from state import cleaning_manager, dataset_manager, quality_manager, session_manager

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "sample_data" / "ecommerce_sample.csv"
ENABLED = os.environ.get("DQS_BROWSER_TESTS") == "1"
PNG_SECONDS: Final = chart_export.LOCK_WAIT_SECONDS + chart_export.TIMEOUT_SECONDS + 30

pytestmark = pytest.mark.skipif(
    not ENABLED or not chart_export.png_status().available,
    reason="real-browser tests are opt-in (DQS_BROWSER_TESTS=1) and need Chrome or Chromium",
)


# --- The server and the browser --------------------------------------------------------


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


START_SECONDS: Final = 120  # a cold start imports pandas, Plotly, and Streamlit


@pytest.fixture
def server(tmp_path_factory):
    """The application on Streamlit's server (this computer only). Its log is kept for
    failure reports; a server that exits or does not answer in time fails the test with
    its exit code and log, and it is always stopped (killed if it does not stop)."""
    port = free_port()
    log = tmp_path_factory.mktemp("server") / "streamlit.log"
    output = log.open("wb")
    started = time.monotonic()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "app.py"),
            "--server.headless=true",
            "--server.address=127.0.0.1",  # this computer only, never the network
            f"--server.port={port}",
            "--server.fileWatcherType=none",
            "--browser.gatherUsageStats=false",
        ],
        cwd=ROOT,
        stdout=output,
        stderr=subprocess.STDOUT,
    )
    os.environ["DQS_BROWSER_SERVER_LOG"] = str(log)
    url = f"http://127.0.0.1:{port}"
    try:
        while True:
            if process.poll() is not None:
                raise RuntimeError(
                    f"The Streamlit server exited with code {process.returncode} before it "
                    f"answered.\n{_tail(log)}"
                )
            try:
                urllib.request.urlopen(f"{url}/_stcore/health", timeout=2).close()
                break
            except OSError:
                if time.monotonic() - started > START_SECONDS:
                    raise RuntimeError(
                        f"The Streamlit server did not answer within {START_SECONDS} s "
                        f"(still running: {process.poll() is None}).\n{_tail(log)}"
                    ) from None
                time.sleep(0.5)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=20)
        output.close()


def _tail(log: Path) -> str:
    text = log.read_text(errors="replace") if log.is_file() else ""
    return f"Server log (last 3,000 characters):\n{text[-3000:] or '(empty)'}"


class Page:
    """One browser tab on the application, driven as a user would."""

    def __init__(self, tab, downloads: Path) -> None:
        self.tab = tab
        self.downloads = downloads
        self.events: list[str] = []  # the browser's download events since the last click

    async def js(self, expression: str):
        response = await self.tab.send_command(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
        )
        result = response["result"]
        if "exceptionDetails" in result:
            raise AssertionError(f"JavaScript failed: {result['exceptionDetails']}")
        return result["result"].get("value")

    async def text(self) -> str:
        return await self.js(
            "(document.querySelector('[data-testid=\"stMain\"]') || document.body"
            " || {innerText: ''}).innerText"  # nothing yet while the page loads
        )

    async def idle(self) -> None:
        """Until the script run ends (Streamlit shows a Stop control while it runs)."""
        await asyncio.sleep(0.3)
        for _ in range(600):
            running = await self.js(
                "!!document.querySelector('[data-testid=\"stStatusWidget\"]')"
                " && document.querySelector('[data-testid=\"stStatusWidget\"]').innerText"
                ".includes('Stop')"
            )
            if not running:
                return
            await asyncio.sleep(0.1)
        raise AssertionError("The page kept running.")

    async def wait_for(self, *needles: str, timeout: float = 60) -> str:
        deadline = time.monotonic() + timeout
        while True:
            text = await self.text()
            if all(needle in text for needle in needles):
                return text
            if time.monotonic() > deadline:
                missing = [n for n in needles if n not in text]
                raise AssertionError(f"Not shown: {missing}\n---\n{text[:3000]}")
            await asyncio.sleep(0.25)

    async def click(self, selector_js: str, what: str, *, timeout: float = 30) -> None:
        """Click the element once it is shown (a page may still be drawing it)."""
        deadline = time.monotonic() + timeout
        while True:
            clicked = await self.js(
                f"(() => {{ const el = ({selector_js}); if (!el) return false;"
                " el.scrollIntoView({block: 'center'}); el.click(); return true; })()"
            )
            if clicked or time.monotonic() > deadline:
                break
            await asyncio.sleep(0.25)
        if not clicked:
            buttons = await self.js(
                "[...document.querySelectorAll('button')].map(b => b.innerText.trim()"
                " + (b.disabled ? ' [disabled]' : '')).filter(Boolean).join(' | ')"
            )
            text = await self.text()
            raise AssertionError(f"Not found: {what}\nButtons: {buttons}\n---\n{text[:2500]}")
        await self.idle()

    async def button(
        self, label: str, *, within: str | None = None, expander: str | None = None
    ) -> None:
        """The enabled button whose text ends with ``label``; with ``within``, only one
        between that subheader and the next (an Export page section); with ``expander``,
        only one inside that expander (collapsed expanders keep their widgets)."""
        root = "document" if expander is None else expander_js(expander)
        scope = "true"
        if within is not None:
            scope = (
                "(() => { const hs = [...document.querySelectorAll('h3')];"
                f" const i = hs.findIndex(x => x.innerText.trim() === {json.dumps(within)});"
                " if (i < 0) return false; const after = hs[i].compareDocumentPosition(b)"
                " & Node.DOCUMENT_POSITION_FOLLOWING; const next = hs[i + 1];"
                " return !!after && (!next || !!(b.compareDocumentPosition(next)"
                " & Node.DOCUMENT_POSITION_FOLLOWING)); })()"
            )
        await self.click(
            f"[...{root}.querySelectorAll('button')].find(b => b.innerText.trim()"
            f".endsWith({json.dumps(label)}) && !b.disabled && {scope})",
            f"button {label}" + (f" in {within}" if within else ""),
        )

    async def radio(self, option: str) -> None:
        await self.click(
            "[...document.querySelectorAll('[data-testid=\"stRadio\"] label')]"
            f".find(l => l.innerText.trim() === {option!r})",
            f"radio option {option}",
        )

    async def navigate(self, page: str) -> None:
        await self.click(
            "[...document.querySelectorAll('[data-testid=\"stSidebarNavLink\"]')]"
            f".find(a => a.innerText.trim().endsWith({page!r}))",
            f"page {page}",
        )

    async def expand(self, title: str) -> None:
        await self.click(
            "[...document.querySelectorAll('[data-testid=\"stExpander\"] summary')]"
            f".find(s => s.innerText.trim().endsWith({title!r}))",
            f"expander {title}",
        )

    async def type_into(self, label: str, value: str, *, expander: str | None = None) -> None:
        """Type into a text input as a user does (focus, keys, Enter to submit)."""
        root = "document" if expander is None else expander_js(expander)
        selector = json.dumps(f'input[aria-label="{label}"]')
        await self.click(f"{root}.querySelector({selector})", f"text input {label}")
        await self.js(f"{root}.querySelector({selector}).focus()")  # click() does not focus
        await self.tab.send_command("Input.insertText", {"text": value})
        for kind in ("keyDown", "keyUp"):
            await self.tab.send_command(
                "Input.dispatchKeyEvent",
                {"type": kind, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13},
            )
        await self.idle()

    async def upload(self, path: Path) -> None:
        """Choose ``path`` in the file uploader, as the file dialog would."""
        deadline = time.monotonic() + 30
        while True:  # the page may still be drawing its uploader
            found = await self.tab.send_command(
                "Runtime.evaluate", {"expression": "document.querySelector('input[type=file]')"}
            )
            handle = found["result"]["result"].get("objectId")
            if handle or time.monotonic() > deadline:
                break
            await asyncio.sleep(0.25)
        assert handle, f"No file input: {found}"
        response = await self.tab.send_command(
            "DOM.setFileInputFiles", {"files": [str(path)], "objectId": handle}
        )
        assert "error" not in response, response
        await self.idle()

    async def download(
        self,
        button_label: str,
        file_name: str,
        *,
        within: str | None = None,
        seconds: float = 60,
    ):
        """Click a download button and wait for the browser to save the file, at most
        ``seconds`` (a server-side PNG: the browser queue and drawing, PNG_SECONDS)."""
        target = self.downloads / file_name
        if target.exists():
            target.unlink()
        self.events.clear()
        await self.button(button_label, within=within)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            partial = list(self.downloads.glob("*.crdownload"))
            if target.exists() and not partial and target.stat().st_size > 0:
                return target.read_bytes()
            await asyncio.sleep(0.2)
        found = sorted(p.name for p in self.downloads.iterdir())
        alerts = await self.js(
            '[...document.querySelectorAll(\'[data-testid="stToast"], [role="alert"],'
            " [data-testid=\"stException\"]')].map(e => e.innerText.trim()).join(' | ')"
        )
        log = Path(os.environ.get("DQS_BROWSER_SERVER_LOG", ""))
        raise AssertionError(
            f"{file_name} was not downloaded within {seconds:.0f} s; found {found}\n"
            f"Browser download events: {self.events or 'none'}\nAlerts: {alerts}\n{_tail(log)}"
        )


def expander_js(title: str) -> str:
    """JavaScript for the expander titled ``title``."""
    return (
        "[...document.querySelectorAll('[data-testid=\"stExpander\"]')].find(e =>"
        f" e.querySelector('summary').innerText.trim().endsWith({json.dumps(title)}))"
    )


async def with_browser(downloads: Path, url: str, journey) -> None:
    import choreographer

    browser = choreographer.Browser(headless=True)
    await browser.open()
    try:
        await browser.send_command(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(downloads), "eventsEnabled": True},
        )
        tab = browser.get_tab()
        await tab.send_command(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False},
        )
        page = Page(tab, downloads)

        async def record(event) -> None:
            params = event.get("params", {})
            page.events.append(
                f"{event.get('method', '?').split('.')[-1]}:"
                f"{params.get('suggestedFilename') or params.get('state', '')}"
            )

        for method in ("Browser.downloadWillBegin", "Browser.downloadProgress"):
            browser.subscribe(method, record)
        await tab.send_command("Page.navigate", {"url": url})
        # A new session opens on Home (Version 1.1.0).
        await page.wait_for("From Raw Data to Trusted Insights.", "One Complete Data Workflow")
        await journey(page)
    finally:
        await browser.close()


# --- Expected results, computed in-process -------------------------------------------


def session_with(name: str, content: bytes, options: ImportOptions | None = None) -> dict:
    store: dict = {}
    session_manager.initialize_session(store)
    parsed = read_dataset(SourceFile(name, content), options or ImportOptions())
    dataset_manager.import_dataset(store, parsed)
    return store


def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    return struct.unpack(">II", data[16:24])


def xlsx_rows(data: bytes) -> list[tuple]:
    sheet = openpyxl.load_workbook(io.BytesIO(data), read_only=True).worksheets[0]
    return [tuple(row) for row in sheet.iter_rows(values_only=True)]


# --- Journeys --------------------------------------------------------------------------


def test_sample_journey_from_home_through_the_six_workflow_pages_with_real_downloads(
    server, tmp_path
) -> None:
    expected = session_with("ecommerce_sample.csv", SAMPLE.read_bytes())
    score = quality_manager.run_checks(expected, DatasetSource.CLEANED, QualityConfig()).score
    cleaning_manager.apply_preview(
        expected, cleaning_manager.create_preview(expected, RemoveDuplicateRows())
    )
    original = dataset_manager.get_original(expected)
    cleaned = dataset_manager.get_cleaned(expected)

    async def journey(page: Page) -> None:
        # Home -> Import with the sample chosen; it is imported only when confirmed there.
        await page.button("Try Sample Dataset")
        await page.wait_for("Import", "Upload a CSV or XLSX file", "Synthetic sample data")
        await page.button("Import dataset")
        await page.wait_for("Dataset Explorer", "1,000")
        # Profiling
        await page.navigate("Profiling")
        await page.wait_for("1,000 rows × 15 columns")
        # Quality: the score shown is the application's own
        await page.navigate("Quality")
        await page.button("Run Quality Checks")
        await page.wait_for("Quality Score", score.display, score.coverage)
        # Cleaning: remove duplicate rows (Cleaned v2)
        await page.navigate("Cleaning")
        await page.radio("Duplicates")
        await page.button("Preview")
        await page.button("Apply")
        await page.wait_for("985 rows × 15 columns")
        # Analysis: a bar chart, its browser-side PNG, and saving it
        await page.navigate("Analysis")
        await page.expand("Visualizations")
        await page.button("Generate chart", expander="Visualizations")
        await page.wait_for("Generated the")
        await page.click(
            "document.querySelector('.modebar-btn[data-title=\"Download plot as a PNG\"]')",
            "Plotly's PNG button",
        )
        deadline = time.monotonic() + 30
        while not list(page.downloads.glob("*.png")) and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
        (browser_png,) = list(page.downloads.glob("*.png"))
        assert png_size(browser_png.read_bytes())[0] > 0  # drawn by the browser
        browser_png.unlink()
        await page.type_into("Table name", "Orders chart", expander="Visualizations")
        await page.button("Save as table", expander="Visualizations")
        await page.wait_for("Saved “Orders chart”")
        # Export: real files, compared with the same exports made here
        await page.navigate("Export")
        await page.wait_for("Datasets", "Saved charts", "Data quality report")
        datasets = "Datasets"
        data = await page.download(
            "Download CSV", "ecommerce_sample_Original_v1.csv", within=datasets
        )
        assert data == tabular_export.build(original, "ecommerce_sample Original v1", "csv")
        await page.radio("Cleaned")
        data = await page.download(
            "Download CSV", "ecommerce_sample_Cleaned_v2.csv", within=datasets
        )
        assert data == tabular_export.build(cleaned, "ecommerce_sample Cleaned v2", "csv")
        data = await page.download(
            "Download XLSX", "ecommerce_sample_Cleaned_v2.xlsx", within=datasets
        )
        built = tabular_export.build(cleaned, "ecommerce_sample Cleaned v2", "xlsx")
        assert xlsx_rows(data) == xlsx_rows(built)
        charts = "Saved charts"
        data = await page.download("Download CSV", "Orders_chart_chart_data.csv", within=charts)
        chart_data = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
        assert int(chart_data.iloc[:, -1].sum()) == len(cleaned)  # every row counted once
        data = await page.download(
            "Download PNG", "Orders_chart.png", within=charts, seconds=PNG_SECONDS
        )
        assert png_size(data) == (chart_export.WIDTH * 2, chart_export.HEIGHT * 2)
        report = "Data quality report"
        data = await page.download(
            "Download PDF", "ecommerce_sample_quality_report_v2.pdf", within=report
        )
        assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
        assert len(re.findall(rb"/Type /Page\b(?!s)", data)) >= 3  # the sample: several pages
        # Reset Cleaning (v3): the saved chart becomes Outdated, and its files say so.
        await page.navigate("Cleaning")
        await page.button("Reset to Original")
        await page.button("Confirm reset")
        await page.wait_for("1,000 rows × 15 columns")
        await page.navigate("Export")
        await page.wait_for("This item is Outdated.", "Cleaned changed from v2 to v3.")
        data = await page.download(
            "Download PNG", "Orders_chart_Outdated.png", within=charts, seconds=PNG_SECONDS
        )
        assert png_size(data) == (chart_export.WIDTH * 2, chart_export.HEIGHT * 2)
        data = await page.download(
            "Download CSV", "Orders_chart_chart_data_Outdated.csv", within=charts
        )
        assert pd.read_csv(io.BytesIO(data), encoding="utf-8-sig").equals(chart_data)  # as saved
        await page.radio("Cleaned")
        data = await page.download(
            "Download CSV", "ecommerce_sample_Cleaned_v3.csv", within=datasets
        )
        assert data == tabular_export.build(original, "ecommerce_sample Cleaned v3", "csv")

    asyncio.run(with_browser(tmp_path, server, journey))


def test_csv_and_xlsx_uploads_round_trip_through_the_browser(server, tmp_path) -> None:
    csv = (
        "id,code,city,amount,note\n"
        '1,007,תל אביב,10.5,"=1+1"\n'
        '2,010,Zürich,,"a, ""quoted"" value"\n'
        "2,010,Zürich,,dup\n"
        "3,,Paris,7,\n"
    ).encode()
    csv_path = tmp_path / "upload" / "orders 2024.csv"
    csv_path.parent.mkdir()
    csv_path.write_bytes(csv)
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Orders"
    sheet.append(["id", "when", "amount", "label"])
    sheet.append([1, pd.Timestamp("2024-01-05").to_pydatetime(), 10.25, "first"])
    sheet.append([2, None, 3, "=not a formula"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    xlsx_path = tmp_path / "upload" / "book.xlsx"
    xlsx_path.write_bytes(buffer.getvalue())
    downloads = tmp_path / "downloads"
    downloads.mkdir()

    expected_csv = dataset_manager.get_original(session_with(csv_path.name, csv))
    sheet_name = list_worksheets(SourceFile(xlsx_path.name, buffer.getvalue()))[0]
    expected_xlsx = dataset_manager.get_original(
        session_with(xlsx_path.name, buffer.getvalue(), ImportOptions(sheet_name=sheet_name))
    )

    async def journey(page: Page) -> None:
        await page.button("Get Started")
        await page.wait_for("Import", "Upload a CSV or XLSX file")
        await page.upload(csv_path)
        await page.wait_for("orders 2024.csv")
        await page.button("Import dataset")
        await page.wait_for("Dataset Explorer")
        await page.navigate("Export")
        datasets = "Datasets"
        data = await page.download("Download CSV", "orders_2024_Original_v1.csv", within=datasets)
        assert data == tabular_export.build(expected_csv, "orders 2024 Original v1", "csv")
        assert "'=1+1" in data.decode("utf-8-sig")  # formula protection, as previewed
        assert ",007," in data.decode("utf-8-sig")  # leading zeros kept
        # Replace it with the workbook
        await page.navigate("Import")
        await page.upload(xlsx_path)
        await page.wait_for("book.xlsx")
        confirmation = (
            "[...document.querySelectorAll('input[type=checkbox]')].find(c => c.closest('label')"
            " && c.closest('label').innerText.includes('Replace the active dataset'))"
        )
        await page.click(confirmation, "the replacement confirmation")
        for _ in range(100):  # the confirmation is kept by the next script run
            if await page.js(f"({confirmation}).checked"):
                break
            await asyncio.sleep(0.1)
        await page.button("Replace and import")
        await page.wait_for("book.xlsx")
        await page.navigate("Export")
        await page.wait_for("2 rows × 4 columns")
        datasets = "Datasets"
        data = await page.download("Download XLSX", "book_Original_v1.xlsx", within=datasets)
        assert xlsx_rows(data) == xlsx_rows(
            tabular_export.build(expected_xlsx, "book Original v1", "xlsx")
        )

    asyncio.run(with_browser(downloads, server, journey))


# --- Home (Version 1.1.0) --------------------------------------------------------------

VIEWPORTS: Final = {"desktop": (1440, 1100), "tablet": (820, 1180), "mobile": (390, 844)}


async def set_viewport(page: Page, width: int, height: int) -> None:
    await page.tab.send_command(
        "Emulation.setDeviceMetricsOverride",
        {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 700},
    )
    await asyncio.sleep(1.0)  # the layout settles after a resize


def test_home_in_a_real_browser(server, tmp_path) -> None:
    """Home as served by Streamlit: the seven pages in order, the sections, the YouTube
    embed and its fallback link, layouts without horizontal overflow, keyboard use of
    Get Started, and a round trip through Home that keeps the imported dataset."""
    downloads = tmp_path / "downloads"
    downloads.mkdir()

    async def journey(page: Page) -> None:
        nav = await page.js(
            "[...document.querySelectorAll('[data-testid=\"stSidebarNavLink\"]')]"
            ".map(a => [a.innerText.trim(), a.getAttribute('aria-current') === 'page'])"
        )
        titles = [title.split("\n")[-1] for title, _ in nav]
        assert titles == [
            "Home",
            "Import",
            "Profiling",
            "Quality",
            "Cleaning",
            "Analysis",
            "Export",
        ]
        assert [current for _, current in nav] == [True] + [False] * 6

        sections = [
            "DATA QUALITY & ANALYSIS STUDIO",
            "From Raw Data to Trusted Insights.",
            "Get Started",
            "Try Sample Dataset",
            "See the Studio in Action",
            "Product Walkthrough · 6 min",
            "Watch on YouTube",
            "One Complete Data Workflow",
            "Cleaning actions",
            "Developed by Itay Nahum",
        ]
        text = await page.wait_for(*sections)  # the page may still be drawing
        positions = [text.find(section) for section in sections]
        assert positions == sorted(positions), list(zip(sections, positions, strict=True))

        video = await page.js(
            "(() => { const f = document.querySelector('iframe[data-testid=\"stVideo\"]');"
            " if (!f) return null; const r = f.getBoundingClientRect();"
            " return {src: f.src, fullscreen: f.allowFullscreen, allow: f.allow,"
            " width: r.width, height: r.height}; })()"
        )
        assert video is not None, "no YouTube iframe"
        assert video["src"] == "https://www.youtube.com/embed/FFuIBNGJGZ8"  # no autoplay
        assert video["fullscreen"] is True
        link = await page.js(
            "(() => { const a = [...document.querySelectorAll('a')]"
            ".find(a => a.innerText.includes('Watch on YouTube'));"
            " return a ? [a.href, a.target] : null; })()"
        )
        assert link == ["https://www.youtube.com/watch?v=FFuIBNGJGZ8", "_blank"]

        for name, (width, height) in VIEWPORTS.items():
            await set_viewport(page, width, height)
            layout = await page.js(
                "(() => { const f = document.querySelector('iframe[data-testid=\"stVideo\"]');"
                " const r = f.getBoundingClientRect(); const main ="
                " document.querySelector('[data-testid=\"stMain\"]');"
                " return {page: document.documentElement.scrollWidth -"
                " document.documentElement.clientWidth, main: main.scrollWidth -"
                " main.clientWidth, ratio: r.width / r.height, video: r.width,"
                " view: window.innerWidth}; })()"
            )
            assert layout["page"] <= 0 and layout["main"] <= 0, (name, layout)
            assert abs(layout["ratio"] - 16 / 9) < 0.02, (name, layout)
            assert layout["video"] <= min(880, layout["view"]), (name, layout)
        await set_viewport(page, *VIEWPORTS["desktop"])

        # Keyboard: Get Started is a native button, focused and activated with Enter.
        await page.js(
            "[...document.querySelectorAll('button')]"
            ".find(b => b.innerText.trim().endsWith('Get Started')).focus()"
        )
        focused = await page.js("document.activeElement.innerText.trim()")
        assert focused.endswith("Get Started"), focused
        enter = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        await page.tab.send_command(
            "Input.dispatchKeyEvent", {"type": "keyDown", "text": chr(13), **enter}
        )
        await page.tab.send_command("Input.dispatchKeyEvent", {"type": "keyUp", **enter})
        await page.idle()
        await page.wait_for("Upload a CSV or XLSX file", "1. Choose a source")

        # A dataset survives going Home and back.
        await page.radio("Sample dataset (synthetic)")
        await page.button("Import dataset")
        await page.wait_for("Dataset Explorer", "1,000")
        await page.navigate("Home")
        await page.wait_for("From Raw Data to Trusted Insights.", "A dataset is loaded")
        await page.navigate("Import")
        await page.wait_for("Active dataset", "ecommerce_sample.csv", "1,000")

    asyncio.run(with_browser(downloads, server, journey))
