"""Session initialization and dataset-scoped state (state/session_manager.py)."""

import pytest

from state import session_manager


def test_initialize_session_creates_defaults() -> None:
    store: dict = {}
    session_manager.initialize_session(store)
    assert store[session_manager.SESSION_INITIALIZED_KEY] is True
    assert store[session_manager.ACTIVE_DATASET_KEY] is None
    assert session_manager.has_active_dataset(store) is False


def test_initialize_session_preserves_existing_state() -> None:
    sentinel = object()
    store = {session_manager.ACTIVE_DATASET_KEY: sentinel}
    session_manager.initialize_session(store)
    session_manager.initialize_session(store)
    assert store[session_manager.ACTIVE_DATASET_KEY] is sentinel
    assert session_manager.has_active_dataset(store) is True


def test_has_active_dataset_handles_empty_store() -> None:
    assert session_manager.has_active_dataset({}) is False


def test_dataset_scoped_keys_share_a_prefix() -> None:
    key = session_manager.dataset_scoped_key("cleaning.history")
    assert key == "dqs.dataset_scoped.cleaning.history"
    with pytest.raises(ValueError):
        session_manager.dataset_scoped_key("")


def test_reset_removes_only_dataset_scoped_state() -> None:
    store = {
        session_manager.ACTIVE_DATASET_KEY: "dataset",
        session_manager.SESSION_INITIALIZED_KEY: True,
        session_manager.dataset_scoped_key("quality.results"): [1],
        session_manager.dataset_scoped_key("analysis.charts"): [2],
        "import.source": "sample",
        42: "non-string key",
    }
    removed = session_manager.reset_dataset_scoped_state(store)
    assert sorted(removed) == [
        "dqs.dataset_scoped.analysis.charts",
        "dqs.dataset_scoped.quality.results",
    ]
    assert store == {
        session_manager.ACTIVE_DATASET_KEY: "dataset",
        session_manager.SESSION_INITIALIZED_KEY: True,
        "import.source": "sample",
        42: "non-string key",
    }
    assert session_manager.reset_dataset_scoped_state(store) == ()
