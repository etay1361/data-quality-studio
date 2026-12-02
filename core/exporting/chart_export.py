"""Server-side PNG export of Plotly figures through Kaleido (Milestone 6.2).

Kaleido 1.x draws a figure in a headless Chrome or Chromium browser. It finds one with
``choreographer`` (the ``BROWSER_PATH`` environment variable, the Windows registry, or
``chrome``/``chromium`` on the ``PATH``; on Streamlit Community Cloud the ``chromium``
system package from ``packages.txt``). ``png_status`` says once per process whether that
works here, so a PNG download is offered only where it can be made.

Each image starts its own browser and closes it afterwards, one image at a time (a
lock): memory is bounded to one headless browser while an image is made (its whole
process tree measured at about 630 to 820 MiB locally, Milestone 6.6), nothing is kept
between images, and concurrent requests wait for each other instead of starting several
browsers. A request waits at most ``LOCK_WAIT_SECONDS`` for the browser and a drawing
takes at most ``TIMEOUT_SECONDS``; either failure, or any error while drawing, is logged
without the chart's content and raised as a plain ``ExportError``, and the lock and the
browser are released (Kaleido closes its browser on a timeout). The page uses the
plotly.js bundled with the installed Plotly package (the same version as the app) and no
MathJax, so nothing is downloaded from the internet. Images are 1,200 × 700 at twice the
resolution (2,400 × 1,400 pixels).

These functions never read session state: they may run on Streamlit's server thread.
"""

import functools
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from core.common.diagnostics import log_failure
from core.common.exceptions import ExportError

PNG_MIME: Final = "image/png"
logger = logging.getLogger(__name__)
WIDTH: Final = 1_200
HEIGHT: Final = 700
SCALE: Final = 2
TIMEOUT_SECONDS: Final = 30  # Kaleido's limit for one image (Milestone 6.6, D3)
LOCK_WAIT_SECONDS: Final = 30  # the longest a request waits for the browser (D3)
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_LOCK: Final = threading.Lock()  # one browser at a time


@dataclass(frozen=True)
class PngStatus:
    """Whether server-side PNG export works here, and why not when it does not."""

    available: bool
    reason: str = ""
    browser: str | None = None


@functools.cache
def png_status() -> PngStatus:
    """Kaleido and a Chrome or Chromium browser, found once per process."""
    try:
        import kaleido  # noqa: F401, PLC0415 (optional at import time: checked here)
        from choreographer.browsers.chromium import Chromium  # noqa: PLC0415
    except ImportError:
        return PngStatus(
            False, "Kaleido, which draws chart images on the server, is not installed."
        )
    browser = Chromium.find_browser(skip_local=False)
    if not browser:
        return PngStatus(
            False,
            "No Chrome or Chromium browser was found on the server, and Kaleido needs one "
            "to draw chart images.",
        )
    return PngStatus(True, browser=str(browser))


def to_png(figure: Any) -> bytes:
    """The figure as a PNG image (``ExportError`` when it cannot be made)."""
    status = png_status()
    if not status.available:
        raise ExportError(status.reason)
    import kaleido  # noqa: PLC0415
    import plotly  # noqa: PLC0415

    plotlyjs = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
    requested = time.monotonic()
    if not _LOCK.acquire(timeout=LOCK_WAIT_SECONDS):
        logger.warning("PNG export: no browser free after %.0f s; refused", LOCK_WAIT_SECONDS)
        raise ExportError("The server is busy drawing other chart images. Try again in a moment.")
    started = time.monotonic()
    try:
        image = kaleido.calc_fig_sync(
            figure.to_dict() if hasattr(figure, "to_dict") else figure,
            opts={"format": "png", "width": WIDTH, "height": HEIGHT, "scale": SCALE},
            kopts={
                "mathjax": False,
                "plotlyjs": plotlyjs.as_uri(),
                "timeout": TIMEOUT_SECONDS,
            },
        )
    except Exception as error:  # Kaleido's own errors and its timeout
        log_failure(
            logger,
            "PNG export failed after %.1f s (waited %.1f s for the browser)",
            time.monotonic() - started,
            started - requested,
            error=error,
        )
        raise ExportError("The chart image could not be drawn on the server.") from None
    finally:
        _LOCK.release()
    logger.info(
        "PNG export: drawn in %.1f s after waiting %.1f s for the browser",
        time.monotonic() - started,
        started - requested,
    )
    if not isinstance(image, bytes | bytearray) or not bytes(image).startswith(_PNG_SIGNATURE):
        raise ExportError("The chart image could not be made: Kaleido returned no PNG.")
    return bytes(image)
