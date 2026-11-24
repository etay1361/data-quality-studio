"""Contracts of the Analysis page (PRODUCT_SPEC.md, sections 8 and 9; ARCHITECTURE.md, 8, 9).

Sources and references. ``SourceRef`` names what an analysis reads: Original, Cleaned
(the default), a saved table, the Enriched workspace, or a temporary result (for
example the applied filters, which downstream work areas consume directly).

Provenance. Every table, result, and saved artifact carries a ``Provenance``: the input
it was read from, its direct dependencies (each with the identity it had then), and the
transformation steps applied. A temporary result also keeps its ``lineage``: the same
provenance with every dependency on another temporary result replaced by that result's
own lineage, so it names only durable things (datasets, saved artifacts, the Enriched
workspace). Saving a result stores its lineage, so a saved table stays a correct
historical record after the temporary results it came from are replaced.

Freshness is derived, never stored (``core.analysis.sources.evaluate_freshness``): a
result is Current only while every dependency still has the identity it recorded,
transitively. Nothing is ever recomputed automatically.

Immutability. Frozen dataclasses do not protect DataFrames or nested mappings, so data
is stored as snapshots (``core.cleaning.snapshots.make_snapshot``) and handed out as
isolated copies by ``state.workspace_manager``, and configurations are deep-frozen
(``frozen_config``): mappings become read-only, lists become tuples, and any other
mutable value is refused.
"""

import datetime as dt
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum, StrEnum
from types import MappingProxyType
from typing import Any, Final

import pandas as pd

from core.common.data_types import DatasetSource
from core.common.quality_types import Freshness, SourceIdentity

MiB: Final = 1024 * 1024
# A development default, not a validated production limit: about three full copies of
# a dataset at the 20 MB import limit (roughly 40 MiB in memory each), plus results.
DEFAULT_ANALYSIS_MAX_BYTES: Final = 128 * MiB


class WorkArea(StrEnum):
    """The five work areas, in the order they are presented."""

    FILTERS = "filters"
    GROUP_BY = "group_by"
    CALCULATED_COLUMNS = "calculated_columns"
    TRENDS = "trends"
    VISUALIZATIONS = "visualizations"

    @property
    def label(self) -> str:
        return {
            WorkArea.FILTERS: "Filters & Sorting",
            WorkArea.GROUP_BY: "Group By & Aggregations",
            WorkArea.CALCULATED_COLUMNS: "Calculated Columns",
            WorkArea.TRENDS: "Trend Analysis",
            WorkArea.VISUALIZATIONS: "Visualizations",
        }[self]

    @property
    def description(self) -> str:
        return {
            WorkArea.FILTERS: "Typed filter conditions combined with one AND or OR, "
            "multi-column sorting, and an explicit run with a preview.",
            WorkArea.GROUP_BY: "Group by one or more columns and aggregate measures: row "
            "count, non-null count, distinct count, sum, average, minimum, maximum, "
            "median, and standard deviation.",
            WorkArea.CALCULATED_COLUMNS: "Guided numeric, text, and date calculations "
            "in a separate Enriched workspace; Original and Cleaned never change.",
            WorkArea.TRENDS: "Aggregations by day, week, month, quarter, or year, with "
            "period-over-period change, moving averages, and missing and partial periods "
            "shown openly.",
            WorkArea.VISUALIZATIONS: "Bar, line, scatter, histogram, box, and donut "
            "charts, generated on request, with every category accounted for.",
        }[self]


class SourceKind(StrEnum):
    ORIGINAL = "original"
    CLEANED = "cleaned"
    SAVED_TABLE = "saved_table"
    ENRICHED = "enriched"
    RESULT = "result"  # a temporary result, such as the applied filters


_KEYED_KINDS: Final = frozenset({SourceKind.SAVED_TABLE, SourceKind.RESULT})


@dataclass(frozen=True)
class SourceRef:
    """What an analysis reads. ``key`` is the artifact ID or the result ID."""

    kind: SourceKind
    key: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", SourceKind(self.kind))
        keyed = self.kind in _KEYED_KINDS
        if keyed and not (isinstance(self.key, str) and self.key):
            raise ValueError(f"a {self.kind.value} source needs a key")
        if not keyed and self.key is not None:
            raise ValueError(f"a {self.kind.value} source has no key")

    @property
    def dataset_source(self) -> DatasetSource | None:
        """The managed dataset this names, for Original and Cleaned."""
        return {
            SourceKind.ORIGINAL: DatasetSource.ORIGINAL,
            SourceKind.CLEANED: DatasetSource.CLEANED,
        }.get(self.kind)

    @classmethod
    def original(cls) -> "SourceRef":
        return cls(SourceKind.ORIGINAL)

    @classmethod
    def cleaned(cls) -> "SourceRef":
        return cls(SourceKind.CLEANED)

    @classmethod
    def enriched(cls) -> "SourceRef":
        return cls(SourceKind.ENRICHED)

    @classmethod
    def saved_table(cls, artifact_id: str) -> "SourceRef":
        return cls(SourceKind.SAVED_TABLE, artifact_id)

    @classmethod
    def result(cls, result_id: str) -> "SourceRef":
        return cls(SourceKind.RESULT, result_id)


# --- Dependencies and provenance -----------------------------------------------------


@dataclass(frozen=True)
class DatasetDependency:
    """Original or Cleaned at the identity (dataset, source, version) it had."""

    identity: SourceIdentity


@dataclass(frozen=True)
class ArtifactDependency:
    """A saved artifact; its snapshot never changes, but it can be deleted or Outdated."""

    artifact_id: str
    name: str


@dataclass(frozen=True)
class EnrichedDependency:
    """The Enriched workspace at the revision it had."""

    workspace_id: str
    revision: int


@dataclass(frozen=True)
class ResultDependency:
    """A temporary result (for example the applied filters) that may be replaced."""

    result_id: str
    area: "WorkArea"


Dependency = DatasetDependency | ArtifactDependency | EnrichedDependency | ResultDependency
DURABLE_DEPENDENCIES: Final = (DatasetDependency, ArtifactDependency, EnrichedDependency)


@dataclass(frozen=True)
class TransformationStep:
    """One executed work-area configuration (frozen)."""

    area: WorkArea
    config: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "area", WorkArea(self.area))
        object.__setattr__(self, "config", frozen_config(self.config))


@dataclass(frozen=True)
class Provenance:
    """The input, the direct dependencies (with their identities then), and the steps."""

    input: SourceRef
    dependencies: tuple[Dependency, ...]
    steps: tuple[TransformationStep, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.input, SourceRef):
            raise TypeError("input must be a SourceRef")
        object.__setattr__(self, "dependencies", tuple(self.dependencies))
        object.__setattr__(self, "steps", tuple(self.steps))
        if not self.dependencies:
            raise ValueError("provenance needs at least one dependency")
        for dependency in self.dependencies:
            if not isinstance(dependency, Dependency):
                raise TypeError(f"not a dependency: {dependency!r}")
        for step in self.steps:
            if not isinstance(step, TransformationStep):
                raise TypeError(f"not a transformation step: {step!r}")

    @property
    def is_durable(self) -> bool:
        """Whether it names only datasets, saved artifacts, and the Enriched workspace."""
        return all(isinstance(d, DURABLE_DEPENDENCIES) for d in self.dependencies)


@dataclass(frozen=True)
class FreshnessStatus:
    """Current or Outdated, with every reason it is Outdated."""

    freshness: Freshness
    reasons: tuple[str, ...] = ()

    @property
    def is_current(self) -> bool:
        return self.freshness is Freshness.CURRENT


CURRENT: Final = FreshnessStatus(Freshness.CURRENT)


@dataclass(frozen=True)
class ResultStatus:
    """How a temporary result relates to what the page shows now (PRODUCT_SPEC 9).

    Three separate facts, never merged: its upstream data changed (``freshness``), it
    was computed from another input than the one selected now (``other_input``), and
    its work area's settings were changed without being run (``settings_changed``).
    """

    freshness: FreshnessStatus
    other_input: bool = False
    settings_changed: bool = False


# --- Tables, results, artifacts, and the Enriched workspace --------------------------


@dataclass(frozen=True, eq=False)
class AnalysisTable:
    """Data to analyze with its provenance (direct) and lineage (durable)."""

    label: str
    data: pd.DataFrame = field(repr=False)
    provenance: Provenance
    lineage: Provenance

    def __post_init__(self) -> None:
        _check_data(self.data)
        if not self.lineage.is_durable:
            raise ValueError("a lineage names only durable dependencies")


@dataclass(frozen=True, eq=False)
class AnalysisResult:
    """The latest executed result of one work area (a temporary result)."""

    result_id: str
    area: WorkArea
    label: str
    provenance: Provenance
    lineage: Provenance
    config: Mapping[str, Any]
    data: pd.DataFrame = field(repr=False)
    created_at: dt.datetime
    details: Mapping[str, Any] = field(default_factory=dict)  # for example row counts

    def __post_init__(self) -> None:
        if not self.result_id:
            raise ValueError("result_id must not be empty")
        object.__setattr__(self, "area", WorkArea(self.area))
        object.__setattr__(self, "config", frozen_config(self.config))
        object.__setattr__(self, "details", frozen_config(self.details))
        _check_data(self.data)
        _check_aware(self.created_at)
        if not self.lineage.is_durable:
            raise ValueError("a lineage names only durable dependencies")


class ArtifactKind(StrEnum):
    TABLE = "table"
    CHART = "chart"


@dataclass(frozen=True, eq=False)
class SavedArtifact:
    """A named saved table or chart: a historical snapshot with durable provenance."""

    artifact_id: str
    name: str
    kind: ArtifactKind
    area: WorkArea
    provenance: Provenance
    config: Mapping[str, Any]
    data: pd.DataFrame = field(repr=False)
    created_at: dt.datetime

    def __post_init__(self) -> None:
        if not self.artifact_id:
            raise ValueError("artifact_id must not be empty")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("an artifact needs a name")
        object.__setattr__(self, "kind", ArtifactKind(self.kind))
        object.__setattr__(self, "area", WorkArea(self.area))
        object.__setattr__(self, "config", frozen_config(self.config))
        _check_data(self.data)
        _check_aware(self.created_at)
        if not self.provenance.is_durable:
            raise ValueError("a saved artifact names only durable dependencies")


@dataclass(frozen=True)
class ResultSummary:
    """A temporary result without its data: reading it copies nothing."""

    result_id: str
    area: WorkArea
    label: str
    provenance: Provenance
    lineage: Provenance
    config: Mapping[str, Any]  # already frozen
    rows: int
    columns: int
    created_at: dt.datetime
    details: Mapping[str, Any] = field(default_factory=dict)  # already frozen


@dataclass(frozen=True)
class ArtifactSummary:
    """A saved artifact without its data: reading it copies nothing."""

    artifact_id: str
    name: str
    kind: ArtifactKind
    area: WorkArea
    provenance: Provenance
    config: Mapping[str, Any]  # already frozen
    rows: int
    columns: int
    created_at: dt.datetime


class InputChoice(StrEnum):
    """What a downstream work area reads: the primary source itself, or the applied
    filters of that same source (never another source's, never Outdated ones)."""

    SOURCE = "source"
    APPLIED_FILTERS = "applied_filters"


class CalculationKind(StrEnum):
    NUMERIC = "numeric"
    TEXT = "text"
    DATE = "date"


@dataclass(frozen=True)
class CalculatedColumn:
    """One calculated column's definition (the calculations arrive with Calculated
    Columns). ``depends_on`` names the columns it reads: base columns or earlier
    calculated columns."""

    name: str
    kind: CalculationKind
    definition: Mapping[str, Any]
    depends_on: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("a calculated column needs a name")
        object.__setattr__(self, "kind", CalculationKind(self.kind))
        object.__setattr__(self, "definition", frozen_config(self.definition))
        object.__setattr__(self, "depends_on", tuple(self.depends_on))


@dataclass(frozen=True, eq=False)
class EnrichedWorkspace:
    """The dataset's one Enriched workspace: base data plus calculated columns.

    ``provenance`` is the base's lineage when it was built; ``revision`` rises with
    every build, so results read from an earlier revision become Outdated.
    """

    workspace_id: str
    revision: int
    base: SourceRef
    provenance: Provenance
    columns: tuple[CalculatedColumn, ...]
    data: pd.DataFrame = field(repr=False)
    built_at: dt.datetime

    def __post_init__(self) -> None:
        if not self.workspace_id:
            raise ValueError("workspace_id must not be empty")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise ValueError("revision must be an integer")
        if self.revision < 1:
            raise ValueError("revision must be at least 1")
        if self.base.kind in (SourceKind.ENRICHED, SourceKind.RESULT):
            raise ValueError("the Enriched base is Original, Cleaned, or a saved table")
        object.__setattr__(self, "columns", tuple(self.columns))
        if not self.provenance.is_durable:
            raise ValueError("the Enriched workspace names only durable dependencies")
        _check_data(self.data)
        _check_aware(self.built_at)


@dataclass(frozen=True)
class AnalysisLimits:
    """The analysis memory budget (separate from the cleaning history's)."""

    max_retained_bytes: int = DEFAULT_ANALYSIS_MAX_BYTES

    def __post_init__(self) -> None:
        value = self.max_retained_bytes
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("max_retained_bytes must be a positive integer")


@dataclass(frozen=True)
class AnalysisUsage:
    """The estimated memory analysis keeps alive (an estimate, not process memory)."""

    retained_bytes: int
    max_retained_bytes: int
    results: int
    artifacts: int
    enriched: bool


# --- Helpers -------------------------------------------------------------------------

_FROZEN_SCALARS: Final = (
    str,
    int,
    float,
    bool,
    Decimal,
    dt.date,
    dt.time,
    dt.timedelta,
    pd.Timestamp,
    pd.Timedelta,
    Enum,
    type(None),
)


def frozen_config(value: Mapping[str, Any]) -> Mapping[str, Any]:
    """A deep, read-only copy of a configuration mapping (see the module docs).

    Policy: mapping keys must be text at every level (other keys are refused, never
    converted, so two keys can never collide), and numbers must be finite: NaN,
    infinities, and NaT are refused, because a value that is not equal to itself would
    make unchanged settings look changed. A missing value is written as None, and
    missing-value conditions are named operations (for example "is missing"), so no
    configuration needs NaN.
    """
    if not isinstance(value, Mapping):
        raise TypeError("a configuration must be a mapping")
    return _frozen(value, "config")


def _frozen(value: Any, where: str) -> Any:
    if value is pd.NaT:
        raise ValueError(f"{where}: NaT cannot be stored in a configuration; use None")
    if isinstance(value, float | Decimal) and not _finite(value):
        raise ValueError(f"{where}: only finite numbers can be stored in a configuration")
    if isinstance(value, _FROZEN_SCALARS):
        return value
    if isinstance(value, Mapping):
        items = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{where}: configuration keys must be text, not {key!r}")
            items[key] = _frozen(item, f"{where}.{key}")
        return MappingProxyType(items)
    if isinstance(value, list | tuple):
        return tuple(_frozen(item, f"{where}[{i}]") for i, item in enumerate(value))
    if isinstance(value, set | frozenset):
        return frozenset(_frozen(item, where) for item in value)
    raise TypeError(f"{where}: {type(value).__name__} values cannot be stored in a configuration")


def _finite(value: float | Decimal) -> bool:
    return value.is_finite() if isinstance(value, Decimal) else math.isfinite(value)


def _check_data(data: object) -> None:
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame")


def _check_aware(moment: object) -> None:
    if not isinstance(moment, dt.datetime) or moment.tzinfo is None:
        raise ValueError("times must be time-zone-aware datetimes")
