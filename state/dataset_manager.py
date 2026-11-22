"""Active dataset lifecycle (ARCHITECTURE.md, sections 6 and 10).

An import creates a ``ManagedDataset`` holding:

- a protected Original dataset, which never changes after import;
- an initial Cleaned dataset with the same content, which later phases change only
  through approved, versioned cleaning operations;
- the dataset identity and import metadata;
- the initial version state (Original v1, Cleaned v1).

Ownership and copying. The imported table is deep-copied once, so the caller's
DataFrame and the managed data share nothing. Every DataFrame the accessors return is an
``isolated_copy`` (``core.cleaning.snapshots``): it shares only immutable Arrow-backed
columns (imported text) with the managed data and copies everything else, together with
labels and ``attrs``. Changing a returned DataFrame in any way pandas offers, including
direct array writes such as ``Series.array[i] = x`` or a NumPy view made writable,
never alters Original, Cleaned, or the cleaning history. Only private pandas internals
or memory tricks (ctypes) lie outside this boundary. ``SourceData`` makes its copy
lazily, so reading only its identity copies nothing.

Replacing an active dataset requires explicit confirmation. A confirmed replacement
clears all dataset-scoped session work; an unconfirmed one changes nothing.

Read-only features (Profiling, Quality) select Original or Cleaned with
``get_source``. It returns the data together with the dataset identity and version, so
results can record exactly what they were computed from.

Cleaning (Phase 4). Every ``ManagedDataset`` holds its cleaning history
(``core.cleaning.history``), started on import with an initial step for Original. The
Cleaned dataset is always the history's current snapshot (the same object), so there
is one source of truth. ``commit_cleaning`` is the only way cleaning changes the
dataset: it builds a new ``ManagedDataset`` with the new history, Cleaned data, and
version, and installs it with a single assignment, so readers see either the old state
or the new one, never a mix. ``state.cleaning_manager`` decides what to commit.

Versions. The Cleaned version of a dataset only ever increases, and every change of
the Cleaned data gets a new one: it is the highest version issued for the dataset, so
the next one is always ``versions.cleaned + 1``, never derived from history steps (a
Restore makes an older step current, but the restored data gets a new version).
Results computed from a Cleaned version (Profiling, Quality, custom rules) record
``(dataset_id, source, version)`` and become Outdated as soon as it changes; Original
results are unaffected.
"""

import dataclasses
import uuid
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from typing import Any, Final

import pandas as pd

from core.cleaning.history import start_history
from core.cleaning.snapshots import isolated_copy
from core.common.cleaning_types import CleaningHistory
from core.common.data_types import ColumnSchema, DatasetSource, FileType, ImportOptions
from core.common.exceptions import (
    CleaningError,
    NoActiveDatasetError,
    ReplacementNotConfirmedError,
)
from core.ingestion.file_reader import ParsedDataset
from state import session_manager

INITIAL_VERSION: Final = 1
# Profiling, Quality, and Analysis use Cleaned unless the user selects Original.
DEFAULT_SOURCE: Final = DatasetSource.CLEANED


@dataclass(frozen=True)
class DatasetMetadata:
    """Identity and import details of the active dataset."""

    dataset_id: str
    source_name: str
    file_type: FileType
    file_size_bytes: int
    options: ImportOptions
    encoding: str | None
    row_count: int
    column_count: int
    columns: tuple[ColumnSchema, ...]
    notices: tuple[str, ...]
    is_sample: bool
    imported_at: datetime


@dataclass(frozen=True)
class DatasetVersions:
    """Current versions of the managed datasets. Both start at 1 on import."""

    original: int
    cleaned: int


@dataclass(frozen=True, eq=False)
class ManagedDataset:
    """The session's active dataset. Read it through this module's accessors.

    ``cleaned`` is ``history.current.snapshot`` (see the module documentation); both
    belong to the dataset and are never handed out directly.
    """

    metadata: DatasetMetadata
    versions: DatasetVersions
    original: pd.DataFrame = field(repr=False)
    cleaned: pd.DataFrame = field(repr=False)
    history: CleaningHistory = field(repr=False)


@dataclass(frozen=True, eq=False)
class SourceData:
    """A managed dataset selected for read-only use, with what is needed to label results.

    ``dataset_id``, ``source``, and ``version`` identify exactly what was read. ``data``
    is an isolated copy, made on first access and then reused by this object: changing
    it never affects the managed datasets. ``_stored`` is the managed frame itself;
    never read it outside this module.
    """

    dataset_id: str
    source: DatasetSource
    version: int
    _stored: pd.DataFrame = field(repr=False)

    @cached_property
    def data(self) -> pd.DataFrame:
        return _detached(self._stored)

    @property
    def row_count(self) -> int:
        return len(self._stored)

    @property
    def column_count(self) -> int:
        return len(self._stored.columns)

    def rows(self, start: int, stop: int) -> pd.DataFrame:
        """An isolated copy of the rows at positions ``start`` to ``stop`` (exclusive).

        Only those rows are copied, with every column, their names, dtypes, and row
        labels; changing the copy never affects the managed dataset. Positions past the
        end give fewer (or no) rows. Raises ``ValueError`` for a negative or reversed
        range.
        """
        if not (0 <= start <= stop):
            raise ValueError("rows need 0 <= start <= stop")
        return _detached(self._stored.iloc[start:stop])

    @property
    def label(self) -> str:
        """User-facing identification, for example "Cleaned · v1"."""
        return f"{self.source.label} · v{self.version}"


def import_dataset(
    store: MutableMapping[str, Any],
    parsed: ParsedDataset,
    *,
    is_sample: bool = False,
    confirm_replace: bool = False,
) -> DatasetMetadata:
    """Make a parsed file the active dataset and return its metadata.

    Raises ``ReplacementNotConfirmedError`` without changing the session when a
    dataset is already active and ``confirm_replace`` is False.
    """
    if session_manager.has_active_dataset(store) and not confirm_replace:
        raise ReplacementNotConfirmedError(
            "A dataset is already active. Confirm the replacement to import a new one."
        )

    # Build everything before touching the session, so a failure leaves it unchanged.
    original = parsed.data.copy(deep=True)
    metadata = DatasetMetadata(
        dataset_id=uuid.uuid4().hex,
        source_name=parsed.source_name,
        file_type=parsed.file_type,
        file_size_bytes=parsed.file_size_bytes,
        options=parsed.options,
        encoding=parsed.encoding,
        row_count=len(original),
        column_count=len(original.columns),
        columns=parsed.columns,
        notices=parsed.notices,
        is_sample=is_sample,
        imported_at=datetime.now(UTC),
    )
    history = start_history(original, version=INITIAL_VERSION, applied_at=metadata.imported_at)
    dataset = ManagedDataset(
        metadata=metadata,
        versions=DatasetVersions(original=INITIAL_VERSION, cleaned=INITIAL_VERSION),
        original=original,
        cleaned=history.current.snapshot,
        history=history,
    )

    session_manager.reset_dataset_scoped_state(store)
    store[session_manager.ACTIVE_DATASET_KEY] = dataset
    return metadata


def get_metadata(store: Mapping[str, Any]) -> DatasetMetadata | None:
    """Return the active dataset's metadata, or None when no dataset is active."""
    dataset = store.get(session_manager.ACTIVE_DATASET_KEY)
    return dataset.metadata if isinstance(dataset, ManagedDataset) else None


def get_versions(store: Mapping[str, Any]) -> DatasetVersions:
    """Return the current Original and Cleaned versions."""
    return _active(store).versions


def get_original(store: Mapping[str, Any]) -> pd.DataFrame:
    """Return the Original dataset. Changing the result never affects managed data."""
    return _detached(_active(store).original)


def get_cleaned(store: Mapping[str, Any]) -> pd.DataFrame:
    """Return the current Cleaned dataset. Changing the result never affects managed data."""
    return _detached(_active(store).cleaned)


def get_source(store: Mapping[str, Any], source: DatasetSource) -> SourceData:
    """Return the selected managed dataset with its identity and current version.

    Identity, version, and data are read from the same active dataset, so they always
    belong together. Raises ``NoActiveDatasetError`` when no dataset is active and
    ``ValueError`` for an unknown source.
    """
    selected = DatasetSource(source)
    dataset = _active(store)
    if selected is DatasetSource.ORIGINAL:
        data, version = dataset.original, dataset.versions.original
    else:
        data, version = dataset.cleaned, dataset.versions.cleaned
    return SourceData(
        dataset_id=dataset.metadata.dataset_id,
        source=selected,
        version=version,
        _stored=data,
    )


def get_dataset(store: Mapping[str, Any]) -> ManagedDataset:
    """The active ``ManagedDataset``, for state managers only.

    Its frames and history snapshots belong to the session: never change them or hand
    them to pages or operations (use the accessors, which return isolated copies).
    """
    return _active(store)


def commit_cleaning(
    store: MutableMapping[str, Any],
    base: ManagedDataset,
    history: CleaningHistory,
    *,
    new_version: bool,
) -> ManagedDataset:
    """Install ``history`` as the active dataset's cleaning history, atomically.

    ``base`` is the dataset the change was computed from; the change is refused
    (``CleaningError``, nothing changed) when another dataset or state is active by
    now. ``history`` must belong to the same Original. The Cleaned data becomes
    ``history.current.snapshot``. With ``new_version`` the Cleaned version becomes
    ``base.versions.cleaned + 1`` (the data changed); otherwise it stays (for example
    when only restore points were released). Returns the installed dataset.
    """
    if store.get(session_manager.ACTIVE_DATASET_KEY) is not base:
        raise CleaningError(
            "The active dataset changed while this cleaning action was prepared, so "
            "nothing was changed. Try again."
        )
    if history.initial.snapshot is not base.history.initial.snapshot:
        raise ValueError("the history does not belong to the active dataset")
    version = base.versions.cleaned + (1 if new_version else 0)
    if history.current.version > version:
        raise ValueError(
            f"the current step's version {history.current.version} exceeds the Cleaned "
            f"version {version}"
        )
    updated = dataclasses.replace(
        base,
        versions=DatasetVersions(base.versions.original, version),
        cleaned=history.current.snapshot,
        history=history,
    )
    store[session_manager.ACTIVE_DATASET_KEY] = updated  # the single, atomic change
    return updated


def _active(store: Mapping[str, Any]) -> ManagedDataset:
    dataset = store.get(session_manager.ACTIVE_DATASET_KEY)
    if not isinstance(dataset, ManagedDataset):
        raise NoActiveDatasetError("No dataset is active. Import a dataset first.")
    return dataset


def _detached(data: pd.DataFrame) -> pd.DataFrame:
    """Return a copy through which ``data`` cannot be changed (see the module docs)."""
    return isolated_copy(data)
