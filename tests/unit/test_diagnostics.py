"""Failure logs without user data (Milestone 6.6)."""

import logging

from core.common.diagnostics import failure_summary, log_failure

SECRET = "Jane Doe, 4111 1111 1111 1111"


def fail() -> None:
    try:
        int(SECRET)  # a ValueError quoting the value
    except ValueError as error:
        raise RuntimeError(f"could not read {SECRET}") from error


def test_the_summary_names_types_and_places_never_messages() -> None:
    try:
        fail()
    except RuntimeError as error:
        summary = failure_summary(error)
    assert SECRET not in summary and "Jane" not in summary
    assert summary.startswith("builtins.RuntimeError at test_diagnostics.py:")
    assert "in fail" not in summary and " fail" in summary  # the function, by name
    assert "caused by builtins.ValueError" in summary


def test_failures_are_logged_without_their_message(caplog) -> None:
    logger = logging.getLogger("dqs.test")
    try:
        fail()
    except RuntimeError as error:
        with caplog.at_level(logging.ERROR):
            log_failure(logger, "Exporting %s failed", "artifact:42", error=error)
    (record,) = caplog.records
    assert record.levelno == logging.ERROR and record.exc_info is None
    assert "Exporting artifact:42 failed (builtins.RuntimeError at" in record.getMessage()
    assert SECRET not in caplog.text


def test_suppressed_contexts_are_not_followed() -> None:
    try:
        try:
            raise KeyError(SECRET)
        except KeyError:
            raise ValueError("neutral") from None
    except ValueError as error:
        summary = failure_summary(error)
    assert "KeyError" not in summary and "ValueError" in summary


def test_the_app_logs_its_failures_and_image_timings_once() -> None:
    import io

    import app

    app.configure_logging()
    app.configure_logging()  # every rerun calls it: one handler, not two
    handlers = []
    for package in app.APP_PACKAGES:
        found = [h for h in logging.getLogger(package).handlers if h.get_name() == "dqs"]
        assert len(found) == 1
        handlers += found
    buffer = io.StringIO()  # the handlers may be bound to an earlier test's stream
    previous = [handler.setStream(buffer) for handler in handlers]
    try:
        logging.getLogger("core.exporting.chart_export").info("PNG export: drawn in 1.0 s")
        logging.getLogger("state.export_manager").info("not shown: INFO of other modules")
        logging.getLogger("state.export_manager").warning("shown: a warning")
    finally:
        for handler, stream in zip(handlers, previous, strict=True):
            handler.setStream(stream)
    written = buffer.getvalue()
    assert "PNG export: drawn in 1.0 s" in written and "shown: a warning" in written
    assert "not shown" not in written
