"""Server-side PNG chart export with Kaleido (Milestone 6.2)."""

import struct
import sys
import threading
import time

import numpy as np
import pandas as pd
import pytest

from core.analysis.charts import chart_data
from core.common.aggregation_types import AggFunction, Measure
from core.common.chart_types import ChartConfig, ChartType
from core.common.exceptions import ExportError
from core.exporting import chart_export
from ui.visualizations import export_figure

F = AggFunction
TEXT = pd.StringDtype(na_value=np.nan)
requires_browser = pytest.mark.skipif(
    not chart_export.png_status().available,
    reason="Kaleido or a Chrome/Chromium browser is not available here",
)
CONFIGS = {
    "bar": ChartConfig(
        ChartType.BAR, category="city", series="kind", measure=Measure(F.SUM, "v", "Total")
    ),
    "line": ChartConfig(ChartType.LINE, x="at", measure=Measure(F.SUM, "v", "Total")),
    "scatter": ChartConfig(ChartType.SCATTER, x="v", y="w", series="kind"),
    "histogram": ChartConfig(ChartType.HISTOGRAM, value="v"),
    "box": ChartConfig(ChartType.BOX, value="v", category="city"),
    "donut": ChartConfig(ChartType.DONUT, category="city", measure=Measure(F.ROW_COUNT, None, "n")),
}


@pytest.fixture
def data() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    rows = 300
    return pd.DataFrame(
        {
            "city": pd.Series(
                rng.choice(["Paris", "Rome", "Tel Aviv", "Zürich"], rows), dtype=TEXT
            ),
            "kind": pd.Series(rng.choice(["a", "b"], rows), dtype=TEXT),
            "v": rng.random(rows) * 100,
            "w": rng.random(rows),
            "at": pd.Series(pd.date_range("2024-01-01", periods=rows, freq="D", tz="Europe/Paris")),
        }
    )


@pytest.fixture
def status_reset():
    chart_export.png_status.cache_clear()
    yield
    chart_export.png_status.cache_clear()


@requires_browser
@pytest.mark.parametrize("kind", list(CONFIGS))
def test_every_chart_type_is_drawn_as_a_png(data: pd.DataFrame, kind: str) -> None:
    config = CONFIGS[kind]
    outcome = chart_data(data, config)
    image = chart_export.to_png(export_figure(config, outcome.data, outcome.details))
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", image[16:24])
    assert (width, height) == (2 * chart_export.WIDTH, 2 * chart_export.HEIGHT)
    assert len(image) > 20_000  # a drawn chart, not an empty canvas


def test_the_export_layout_keeps_the_chart_and_adds_room(data: pd.DataFrame) -> None:
    config = CONFIGS["bar"]
    outcome = chart_data(data, config)
    before = outcome.data.copy()
    exported = export_figure(config, outcome.data, outcome.details)
    assert (exported.layout.width, exported.layout.height) == (1200, 700)
    assert exported.layout.margin.l == 72 and exported.layout.title.text == "Total by city and kind"
    assert [t.name for t in exported.data] == ["a", "b"]  # the same series and colours
    assert outcome.data.equals(before)


def test_a_missing_browser_or_kaleido_is_reported_never_attempted(
    monkeypatch, status_reset
) -> None:
    from choreographer.browsers.chromium import Chromium

    monkeypatch.setattr(Chromium, "find_browser", staticmethod(lambda **_kwargs: None))
    status = chart_export.png_status()
    assert not status.available and "No Chrome or Chromium browser was found" in status.reason
    with pytest.raises(ExportError, match="No Chrome or Chromium"):
        chart_export.to_png({"data": [], "layout": {}})
    chart_export.png_status.cache_clear()
    monkeypatch.setitem(sys.modules, "kaleido", None)  # not installed
    assert "Kaleido, which draws chart images on the server, is not installed" in (
        chart_export.png_status().reason
    )


def test_anything_but_a_png_is_an_error(monkeypatch) -> None:
    import kaleido

    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))
    monkeypatch.setattr(kaleido, "calc_fig_sync", lambda *_a, **_k: b"<svg/>")
    with pytest.raises(ExportError, match="returned no PNG"):
        chart_export.to_png({"data": [], "layout": {}})


def test_one_image_is_drawn_at_a_time(monkeypatch) -> None:
    import kaleido

    running = {"now": 0, "most": 0}
    guard = threading.Lock()

    def slow(*_args, **_kwargs):
        with guard:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        time.sleep(0.05)
        with guard:
            running["now"] -= 1
        return b"\x89PNG\r\n\x1a\n" + b"0" * 32

    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))
    monkeypatch.setattr(kaleido, "calc_fig_sync", slow)
    threads = [
        threading.Thread(target=chart_export.to_png, args=({"data": [], "layout": {}},))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert running["most"] == 1  # one browser at a time, however many clicks


# --- Reliability (Milestone 6.6) -------------------------------------------------------


def test_a_request_waits_a_bounded_time_for_the_browser(monkeypatch) -> None:
    import kaleido

    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))
    monkeypatch.setattr(chart_export, "LOCK_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(kaleido, "calc_fig_sync", lambda *_a, **_k: pytest.fail("not drawn"))
    assert chart_export._LOCK.acquire(timeout=5)  # another image is being drawn
    try:
        started = time.monotonic()
        with pytest.raises(ExportError, match="busy drawing other chart images"):
            chart_export.to_png({"data": [], "layout": {}})
        assert time.monotonic() - started < 2
    finally:
        chart_export._LOCK.release()


def test_a_failed_drawing_frees_the_browser_and_logs_no_data(monkeypatch, caplog) -> None:
    import kaleido

    def broken(*_args, **_kwargs):
        raise RuntimeError("chart data: Jane Doe 4111")

    monkeypatch.setattr(chart_export, "png_status", lambda: chart_export.PngStatus(True))
    monkeypatch.setattr(kaleido, "calc_fig_sync", broken)
    with pytest.raises(ExportError, match="could not be drawn on the server") as raised:
        chart_export.to_png({"data": [], "layout": {}})
    assert raised.value.__cause__ is None  # nothing of the original message travels on
    assert chart_export._LOCK.acquire(blocking=False)  # released for the next request
    chart_export._LOCK.release()
    assert "PNG export failed after" in caplog.text and "RuntimeError at" in caplog.text
    assert "Jane" not in caplog.text


def test_the_limits_are_bounded() -> None:
    assert chart_export.TIMEOUT_SECONDS == 30 and chart_export.LOCK_WAIT_SECONDS == 30


@requires_browser
def test_a_drawing_that_times_out_closes_its_browser(data: pd.DataFrame, monkeypatch) -> None:
    config = CONFIGS["bar"]
    outcome = chart_data(data, config)
    figure = export_figure(config, outcome.data, outcome.details)
    monkeypatch.setattr(chart_export, "TIMEOUT_SECONDS", 0.05)  # far too short to draw
    with pytest.raises(ExportError, match="could not be drawn"):
        chart_export.to_png(figure)
    monkeypatch.setattr(chart_export, "TIMEOUT_SECONDS", 30)
    assert chart_export.to_png(figure).startswith(b"\x89PNG")  # nothing left held
