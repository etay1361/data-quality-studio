"""Session-level lifecycle (ARCHITECTURE.md, section 10).

Functions accept the session store explicitly (``st.session_state`` in the app, a
plain dict in tests), so this module does not depend on a running Streamlit server.
Dataset storage, versions, and replacement are implemented in Phase 2.
"""

from collections.abc import Mapping, MutableMapping
from typing import Any, Final

SESSION_INITIALIZED_KEY: Final = "dqs.session_initialized"
ACTIVE_DATASET_KEY: Final = "dqs.active_dataset"


def initialize_session(store: MutableMapping[str, Any]) -> None:
    """Create the default session entries. Safe to call on every rerun."""
    store.setdefault(ACTIVE_DATASET_KEY, None)
    store.setdefault(SESSION_INITIALIZED_KEY, True)


def has_active_dataset(store: Mapping[str, Any]) -> bool:
    """Return True when the session holds an active dataset."""
    return store.get(ACTIVE_DATASET_KEY) is not None
