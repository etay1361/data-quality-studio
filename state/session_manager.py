"""Session-level lifecycle (ARCHITECTURE.md, section 10).

Functions accept the session store explicitly (``st.session_state`` in the app, a
plain dict in tests), so this module does not depend on a running Streamlit server.
"""

from collections.abc import Mapping, MutableMapping
from typing import Any, Final

SESSION_INITIALIZED_KEY: Final = "dqs.session_initialized"
ACTIVE_DATASET_KEY: Final = "dqs.active_dataset"

# Session work that belongs to the active dataset (cleaning history, quality rules and
# results, analysis workspaces, saved artifacts) is stored under keys with this prefix,
# so replacing the dataset can clear all of it in one place (ARCHITECTURE.md, 6.4).
DATASET_SCOPED_PREFIX: Final = "dqs.dataset_scoped."


def initialize_session(store: MutableMapping[str, Any]) -> None:
    """Create the default session entries. Safe to call on every rerun."""
    store.setdefault(ACTIVE_DATASET_KEY, None)
    store.setdefault(SESSION_INITIALIZED_KEY, True)


def has_active_dataset(store: Mapping[str, Any]) -> bool:
    """Return True when the session holds an active dataset."""
    return store.get(ACTIVE_DATASET_KEY) is not None


def dataset_scoped_key(name: str) -> str:
    """Return the session key for work that must be cleared when the dataset is replaced."""
    if not name:
        raise ValueError("name must not be empty")
    return f"{DATASET_SCOPED_PREFIX}{name}"


def reset_dataset_scoped_state(store: MutableMapping[str, Any]) -> tuple[str, ...]:
    """Remove all dataset-scoped session work and return the keys that were removed."""
    removed = tuple(
        key for key in list(store) if isinstance(key, str) and key.startswith(DATASET_SCOPED_PREFIX)
    )
    for key in removed:
        del store[key]
    return removed
