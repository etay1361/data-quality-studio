"""Active dataset lifecycle (ARCHITECTURE.md, sections 6 and 10).

An import creates a ``ManagedDataset`` holding:

- a protected Original dataset, which never changes after import;
- an initial Cleaned dataset with the same content, which later phases change only
  through approved, versioned cleaning operations;
- the dataset identity and import metadata;
- the initial version state (Original v1, Cleaned v1).

Ownership and copying. The imported table is deep-copied once, so the caller's
DataFrame and the managed data share nothing. pandas 3 always uses copy-on-write, so
the Cleaned dataset and every DataFrame returned by the accessors can be cheap
shallow copies: changing a returned DataFrame copies the affected data first and never
alters the managed datasets. Index objects are copied as well because their metadata
(for example ``.name``) is mutable in place.

Replacing an active dataset requires explicit confirmation. A confirmed replacement
clears all dataset-scoped session work; an unconfirmed one changes nothing.

Read-only features (Profiling, Quality) select Original or Cleaned with
``get_source``. It returns the data together with the dataset identity and version, so
results can record exactly what they were computed from.
"""

import uuid
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

import pandas as pd

from core.common.data_types import ColumnSchema, DatasetSource, FileType, ImportOptions
from core.common.exceptions import NoActiveDatasetError, ReplacementNotConfirmedError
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
    """The session's active dataset. Read it through this module's accessors."""

    metadata: DatasetMetadata
    versions: DatasetVersions
    original: pd.DataFrame = field(repr=False)
    cleaned: pd.DataFrame = field(repr=False)


@dataclass(frozen=True, eq=False)
class SourceData:
    """A managed dataset selected for read-only use, with what is needed to label results.

    ``data`` is a copy-on-write copy: changing it never affects the managed datasets.
    ``dataset_id``, ``source``, and ``version`` identify exactly what was read.
    """

    dataset_id: str
    source: DatasetSource
    version: int
    data: pd.DataFrame = field(repr=False)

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
    dataset = ManagedDataset(
        metadata=metadata,
        versions=DatasetVersions(original=INITIAL_VERSION, cleaned=INITIAL_VERSION),
        original=original,
        cleaned=_detached(original),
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
        data=_detached(data),
    )


def _active(store: Mapping[str, Any]) -> ManagedDataset:
    dataset = store.get(session_manager.ACTIVE_DATASET_KEY)
    if not isinstance(dataset, ManagedDataset):
        raise NoActiveDatasetError("No dataset is active. Import a dataset first.")
    return dataset


def _detached(data: pd.DataFrame) -> pd.DataFrame:
    """Return a copy-on-write copy that cannot change ``data`` or its axes."""
    copy = data.copy(deep=False)
    copy.index = data.index.copy()
    copy.columns = data.columns.copy()
    return copy
