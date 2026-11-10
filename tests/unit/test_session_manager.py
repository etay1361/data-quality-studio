"""Session lifecycle behavior, tested without a Streamlit server."""

from typing import Any

from state import session_manager


def test_initialize_session_creates_defaults() -> None:
    store: dict[str, Any] = {}
    session_manager.initialize_session(store)
    assert store[session_manager.SESSION_INITIALIZED_KEY] is True
    assert store[session_manager.ACTIVE_DATASET_KEY] is None


def test_initialize_session_is_idempotent_and_preserves_existing_values() -> None:
    sentinel = object()
    store: dict[str, Any] = {session_manager.ACTIVE_DATASET_KEY: sentinel, "unrelated": 1}
    session_manager.initialize_session(store)
    session_manager.initialize_session(store)
    assert store[session_manager.ACTIVE_DATASET_KEY] is sentinel
    assert store["unrelated"] == 1


def test_has_active_dataset_reflects_store_contents() -> None:
    store: dict[str, Any] = {}
    assert session_manager.has_active_dataset(store) is False
    session_manager.initialize_session(store)
    assert session_manager.has_active_dataset(store) is False
    store[session_manager.ACTIVE_DATASET_KEY] = object()
    assert session_manager.has_active_dataset(store) is True
