"""Failure diagnostics without user data (Milestone 6.6).

Exception messages can quote cell values, file contents, or names the user typed (a
pandas error quoting a value, for example), and server logs outlive the session. So
unexpected failures are logged with what is needed to investigate them, never with an
exception's message: the exception types (with their causes) and where they were
raised, as file names, line numbers, and function names.
"""

import logging
import traceback
from pathlib import PurePath
from typing import Final

_FRAMES: Final = 12


def failure_summary(error: BaseException) -> str:
    """The exception chain's types and the code locations they passed, no messages."""
    parts = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        frames = traceback.extract_tb(current.__traceback__)[-_FRAMES:]
        where = " <- ".join(
            f"{PurePath(frame.filename).name}:{frame.lineno} {frame.name}"
            for frame in reversed(frames)
        )
        parts.append(
            f"{type(current).__module__}.{type(current).__qualname__}"
            + (f" at {where}" if where else "")
        )
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return "; caused by ".join(parts)


def log_failure(logger: logging.Logger, message: str, *args: object, error: BaseException) -> None:
    """Log an unexpected failure at ERROR, with ``failure_summary`` in place of a
    traceback. ``message`` and ``args`` must not contain user data either."""
    logger.error(message + " (%s)", *args, failure_summary(error))
