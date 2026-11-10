"""Shared pytest fixtures."""

from collections.abc import Callable
from pathlib import Path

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
