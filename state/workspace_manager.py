"""Analysis workspace state: sources, temporary results, saved artifacts, Enriched data.

The only module that changes analysis state (ARCHITECTURE.md, sections 8 and 9). The
workspace is one frozen ``AnalysisWorkspace`` under a dataset-scoped key, replaced as a
whole on every change, so importing another dataset clears it with the other
dataset-scoped work, and a refused change leaves it exactly as it was.

Sources: Cleaned (the default), Original, the Enriched workspace when there is one, and
every saved table. ``resolve_source`` returns an ``AnalysisTable`` with an isolated copy
of the data and its provenance; Original and Cleaned are read through
``dataset_manager.get_source`` and never changed.

Ownership: results, saved artifacts, and the Enriched data are stored as snapshots
(``core.cleaning.snapshots.make_snapshot``) and handed out as isolated copies, so no
caller can change stored data through a returned frame.

Memory: every change that keeps data is checked first against the analysis budget
(``AnalysisLimits``, separate from the cleaning history's). The estimate counts the
memory analysis keeps alive beyond the managed datasets; a change that would exceed it
raises ``AnalysisLimitError`` and changes nothing. Saved artifacts are never evicted.

Freshness is derived (``core.analysis.sources``) from the current identities; nothing
is recomputed when the Cleaned data changes.
"""

import dataclasses
import uuid
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

import pandas as pd

from core.analysis.aggregations import aggregation_columns, group_by
from core.analysis.calculations import (
    available_columns,
    build,
    calculated_column,
    compute,
    dependents,
    extend,
    name_problems,
    rename_references,
)
from core.analysis.charts import chart_data
from core.analysis.filters import apply_filters, column_infos, sort_order
from core.analysis.sources import (
    EnrichedState,
    WorkspaceState,
    column_definition_problems,
    depends_on_enriched,
    derived_provenance,
    effective_input,
    evaluate_freshness,
    result_status,
)
from core.analysis.trends import trend
from core.cleaning.snapshots import frame_allocations, isolated_copy, make_snapshot
from core.common.aggregation_types import GroupConfig
from core.common.analysis_types import (
    AnalysisLimits,
    AnalysisResult,
    AnalysisTable,
    AnalysisUsage,
    ArtifactDependency,
    ArtifactKind,
    ArtifactSummary,
    CalculatedColumn,
    DatasetDependency,
    EnrichedDependency,
    EnrichedWorkspace,
    FreshnessStatus,
    InputChoice,
    Provenance,
    ResultDependency,
    ResultStatus,
    ResultSummary,
    SavedArtifact,
    SourceKind,
    SourceRef,
    TransformationStep,
    WorkArea,
)
from core.common.calculation_types import Calculation
from core.common.chart_types import ChartConfig, ChartSource, SourceChoice
from core.common.data_types import DatasetSource
from core.common.exceptions import (
    AnalysisConfigError,
    AnalysisDependencyError,
    AnalysisError,
    AnalysisLimitError,
    AnalysisSourceError,
    ArtifactNameError,
    NoActiveDatasetError,
    SnapshotDataError,
)
from core.common.filter_types import ColumnInfo, FilterConfig, SortKey
from core.common.quality_types import SourceIdentity
from core.common.trend_types import TrendConfig
from state import dataset_manager, session_manager

WORKSPACE_KEY: Final = session_manager.dataset_scoped_key("analysis.workspace")
# A session setting, not dataset work: it survives a dataset replacement.
LIMITS_KEY: Final = "dqs.analysis.limits"
# Column types and distinct values per source version (dataset-scoped, pruned).
DISCOVERY_KEY: Final = session_manager.dataset_scoped_key("analysis.discovery")
MAX_NAME_LENGTH: Final = 100
DISTINCT_LIMIT: Final = 200  # a pick-list is offered up to this many distinct values

Store = MutableMapping[str, Any]
Builder = Callable[[pd.DataFrame, tuple[CalculatedColumn, ...]], pd.DataFrame]


@dataclass(frozen=True)
class AnalysisWorkspace:
    """Everything the Analysis page keeps for the active dataset."""

    results: tuple[AnalysisResult, ...] = ()  # at most one per work area, in area order
    artifacts: tuple[SavedArtifact, ...] = ()  # in creation order
    enriched: EnrichedWorkspace | None = None

    def result(self, area: WorkArea) -> AnalysisResult | None:
        return next((r for r in self.results if r.area is WorkArea(area)), None)

    def artifact(self, artifact_id: str) -> SavedArtifact | None:
        return next((a for a in self.artifacts if a.artifact_id == artifact_id), None)


@dataclass(frozen=True)
class SourceOption:
    ref: SourceRef
    label: str


@dataclass(frozen=True)
class SourceSummary:
    """A source's label, size, and direct provenance, read without copying its data."""

    ref: SourceRef
    label: str
    rows: int
    columns: int
    provenance: Provenance


# --- Limits and usage ----------------------------------------------------------------


def get_limits(store: Mapping[str, Any]) -> AnalysisLimits:
    return store.get(LIMITS_KEY, AnalysisLimits())


def set_limits(store: Store, limits: AnalysisLimits) -> None:
    if not isinstance(limits, AnalysisLimits):
        raise TypeError("limits must be AnalysisLimits")
    store[LIMITS_KEY] = limits


def get_usage(store: Mapping[str, Any]) -> AnalysisUsage:
    workspace = _workspace(store)
    return AnalysisUsage(
        retained_bytes=_retained_bytes(store, workspace),
        max_retained_bytes=get_limits(store).max_retained_bytes,
        results=len(workspace.results),
        artifacts=len(workspace.artifacts),
        enriched=workspace.enriched is not None,
    )


# --- Sources -------------------------------------------------------------------------


def list_sources(store: Mapping[str, Any]) -> tuple[SourceOption, ...]:
    """The sources the page offers, Cleaned first (the default)."""
    _require_dataset(store)
    workspace = _workspace(store)
    options = [
        SourceOption(SourceRef.cleaned(), source_label(store, SourceRef.cleaned())),
        SourceOption(SourceRef.original(), source_label(store, SourceRef.original())),
    ]
    if workspace.enriched is not None:
        options.append(
            SourceOption(SourceRef.enriched(), source_label(store, SourceRef.enriched()))
        )
    options.extend(
        SourceOption(
            SourceRef.saved_table(a.artifact_id),
            source_label(store, SourceRef.saved_table(a.artifact_id)),
        )
        for a in workspace.artifacts
        if a.kind is ArtifactKind.TABLE
    )
    return tuple(options)


def provenance_label(provenance: Provenance) -> str:
    """The input a result was actually computed from, as recorded then (for example
    "Cleaned · v1" even after Cleaned has moved on)."""
    dependency = provenance.dependencies[0]
    if isinstance(dependency, DatasetDependency):
        return dependency.identity.label
    if isinstance(dependency, ArtifactDependency):
        return f"Saved table: {dependency.name}"
    if isinstance(dependency, EnrichedDependency):
        return f"Enriched workspace (revision {dependency.revision})"
    return f"{dependency.area.label} result"


def source_label(store: Mapping[str, Any], ref: SourceRef) -> str:
    """A user-facing name, for example "Cleaned · v3" or "Saved table: Paid orders"."""
    workspace = _workspace(store)
    if ref.dataset_source is not None:
        return dataset_manager.get_source(store, ref.dataset_source).label
    if ref.kind is SourceKind.ENRICHED:
        enriched = workspace.enriched
        if enriched is None:
            return "Enriched workspace (removed)"
        return f"Enriched workspace (based on {_base_label(store, enriched.base)})"
    if ref.kind is SourceKind.SAVED_TABLE:
        artifact = workspace.artifact(ref.key)
        return f"Saved table: {artifact.name}" if artifact else "Saved table (deleted)"
    result = next((r for r in workspace.results if r.result_id == ref.key), None)
    return f"{result.area.label} result" if result else "Result (replaced)"


def describe_source(store: Mapping[str, Any], ref: SourceRef) -> SourceSummary:
    """The source's label, size, and provenance; its data is not copied."""
    workspace = _workspace(store)
    if ref.dataset_source is not None:
        selected = dataset_manager.get_source(store, ref.dataset_source)
        identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
        provenance = Provenance(ref, (DatasetDependency(identity),))
        return SourceSummary(
            ref, selected.label, selected.row_count, selected.column_count, provenance
        )
    if ref.kind is SourceKind.ENRICHED and workspace.enriched is not None:
        frame = workspace.enriched.data
        dependency = EnrichedDependency(
            workspace.enriched.workspace_id, workspace.enriched.revision
        )
    elif ref.kind is SourceKind.SAVED_TABLE and (artifact := workspace.artifact(ref.key)):
        frame, dependency = artifact.data, ArtifactDependency(artifact.artifact_id, artifact.name)
    elif ref.kind is SourceKind.RESULT and (
        result := next((r for r in workspace.results if r.result_id == ref.key), None)
    ):
        frame, dependency = result.data, ResultDependency(result.result_id, result.area)
    else:
        raise AnalysisSourceError("This source no longer exists.")
    provenance = Provenance(ref, (dependency,))
    return SourceSummary(ref, source_label(store, ref), len(frame), len(frame.columns), provenance)


def resolve_source(store: Mapping[str, Any], ref: SourceRef) -> AnalysisTable:
    """The data of ``ref`` (an isolated copy) with its provenance and lineage."""
    workspace = _workspace(store)
    if ref.dataset_source is not None:
        selected = dataset_manager.get_source(store, ref.dataset_source)
        identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
        provenance = Provenance(ref, (DatasetDependency(identity),))
        return AnalysisTable(selected.label, selected.data, provenance, provenance)
    if ref.kind is SourceKind.ENRICHED:
        enriched = workspace.enriched
        if enriched is None:
            raise AnalysisSourceError("There is no Enriched workspace.")
        provenance = Provenance(
            ref, (EnrichedDependency(enriched.workspace_id, enriched.revision),)
        )
        return AnalysisTable(
            source_label(store, ref), isolated_copy(enriched.data), provenance, provenance
        )
    if ref.kind is SourceKind.SAVED_TABLE:
        artifact = workspace.artifact(ref.key)
        if artifact is None or artifact.kind is not ArtifactKind.TABLE:
            raise AnalysisSourceError("This saved table no longer exists.")
        provenance = Provenance(ref, (ArtifactDependency(artifact.artifact_id, artifact.name),))
        return AnalysisTable(
            source_label(store, ref), isolated_copy(artifact.data), provenance, provenance
        )
    result = next((r for r in workspace.results if r.result_id == ref.key), None)
    if result is None:
        raise AnalysisSourceError("This result was replaced or cleared; run it again.")
    provenance = Provenance(ref, (ResultDependency(result.result_id, result.area),))
    return AnalysisTable(
        source_label(store, ref), isolated_copy(result.data), provenance, result.lineage
    )


# --- Freshness -----------------------------------------------------------------------


def workspace_state(store: Mapping[str, Any]) -> WorkspaceState:
    """What exists now, for freshness (identities and provenance only)."""
    datasets = {}
    if session_manager.has_active_dataset(store):
        for source in DatasetSource:
            selected = dataset_manager.get_source(store, source)
            datasets[source] = SourceIdentity(selected.dataset_id, source, selected.version)
    workspace = _workspace(store)
    enriched = workspace.enriched
    return WorkspaceState(
        datasets=datasets,
        artifacts={a.artifact_id: a.provenance for a in workspace.artifacts},
        results={r.result_id: r.provenance for r in workspace.results},
        enriched=None
        if enriched is None
        else EnrichedState(enriched.workspace_id, enriched.revision, enriched.provenance),
    )


def freshness(store: Mapping[str, Any], provenance: Provenance) -> FreshnessStatus:
    return evaluate_freshness(provenance, workspace_state(store))


def get_result_status(
    store: Mapping[str, Any],
    area: WorkArea,
    *,
    selected_input: SourceRef,
    draft_config: Mapping[str, object] | None = None,
) -> ResultStatus | None:
    """How the area's latest result relates to the page now; None without a result."""
    result = _workspace(store).result(area)
    if result is None:
        return None
    return result_status(
        result.provenance,
        result.lineage,
        result.config,
        workspace_state(store),
        selected_input=selected_input,
        draft_config=draft_config,
    )


# --- Temporary results ---------------------------------------------------------------


def set_result(
    store: Store,
    area: WorkArea,
    table: AnalysisTable,
    *,
    config: Mapping[str, object],
    data: pd.DataFrame,
    label: str,
    details: Mapping[str, object] | None = None,
) -> AnalysisResult:
    """Keep ``data`` as the latest result of ``area``, computed from ``table``.

    Replaces the area's previous result only (results of other areas stay). Raises
    ``AnalysisLimitError`` (nothing changed) when it would exceed the memory budget.
    """
    _require_dataset(store)
    area = WorkArea(area)
    step = TransformationStep(area, config)
    provenance, lineage = derived_provenance(table.provenance, table.lineage, step)
    result = AnalysisResult(
        result_id=uuid.uuid4().hex,
        area=area,
        label=label,
        provenance=provenance,
        lineage=lineage,
        config=step.config,
        data=_snapshot(store, data),
        created_at=datetime.now(UTC),
        details=details or {},
    )
    workspace = _workspace(store)
    kept = [r for r in workspace.results if r.area is not area]
    results = sorted([*kept, result], key=lambda r: list(WorkArea).index(r.area))
    _commit(store, dataclasses.replace(workspace, results=tuple(results)))
    return _presented(result)


def get_result(store: Mapping[str, Any], area: WorkArea) -> AnalysisResult | None:
    result = _workspace(store).result(area)
    return None if result is None else _presented(result)


def get_result_summary(store: Mapping[str, Any], area: WorkArea) -> ResultSummary | None:
    """The area's latest result without its data (no copy is made)."""
    result = _workspace(store).result(area)
    if result is None:
        return None
    return ResultSummary(
        result_id=result.result_id,
        area=result.area,
        label=result.label,
        provenance=result.provenance,
        lineage=result.lineage,
        config=result.config,
        rows=len(result.data),
        columns=len(result.data.columns),
        created_at=result.created_at,
        details=result.details,
    )


def get_result_rows(
    store: Mapping[str, Any], area: WorkArea, start: int, stop: int
) -> pd.DataFrame:
    """An isolated copy of rows ``start`` to ``stop`` of the area's result (one page)."""
    result = _workspace(store).result(area)
    if result is None:
        raise AnalysisSourceError("There is no result; run it first.")
    if not (0 <= start <= stop):
        raise ValueError("rows need 0 <= start <= stop")
    return isolated_copy(result.data.iloc[start:stop])


def get_result_preview(store: Mapping[str, Any], area: WorkArea, rows: int) -> pd.DataFrame | None:
    """An isolated copy of the first ``rows`` rows of the area's latest result only."""
    result = _workspace(store).result(area)
    return None if result is None else _preview(result.data, rows)


def clear_result(store: Store, area: WorkArea) -> None:
    workspace = _workspace(store)
    results = tuple(r for r in workspace.results if r.area is not WorkArea(area))
    if results != workspace.results:
        store[WORKSPACE_KEY] = dataclasses.replace(workspace, results=results)


# --- Saved artifacts (foundation; saving from the work areas follows) ----------------


def save_table(store: Store, area: WorkArea, name: str) -> SavedArtifact:
    """Save the area's latest result as a named table with its lineage (durable)."""
    workspace = _workspace(store)
    result = workspace.result(area)
    if result is None:
        raise AnalysisSourceError("There is no result to save; run it first.")
    artifact = SavedArtifact(
        artifact_id=uuid.uuid4().hex,
        name=_new_name(workspace, name),
        kind=ArtifactKind.TABLE,
        area=result.area,
        provenance=result.lineage,
        config=result.config,
        data=result.data,  # the result's snapshot: immutable, so shared
        created_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, artifacts=(*workspace.artifacts, artifact)))
    return _presented(artifact)


def get_artifacts(store: Mapping[str, Any]) -> tuple[SavedArtifact, ...]:
    return tuple(_presented(artifact) for artifact in _workspace(store).artifacts)


def list_artifact_summaries(store: Mapping[str, Any]) -> tuple[ArtifactSummary, ...]:
    """Every saved artifact without its data (no copy is made), in creation order."""
    return tuple(
        ArtifactSummary(
            artifact_id=a.artifact_id,
            name=a.name,
            kind=a.kind,
            area=a.area,
            provenance=a.provenance,
            config=a.config,
            rows=len(a.data),
            columns=len(a.data.columns),
            created_at=a.created_at,
        )
        for a in _workspace(store).artifacts
    )


def get_artifact_preview(store: Mapping[str, Any], artifact_id: str, rows: int) -> pd.DataFrame:
    """An isolated copy of the first ``rows`` rows of a saved artifact only."""
    artifact = _workspace(store).artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    return _preview(artifact.data, rows)


def get_artifact(store: Mapping[str, Any], artifact_id: str) -> SavedArtifact:
    artifact = _workspace(store).artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    return _presented(artifact)


# --- Saved artifact management ------------------------------------------------------


@dataclass(frozen=True)
class ArtifactUsers:
    """What depends on a saved artifact, directly or through others (transitively)."""

    artifacts: tuple[tuple[str, str], ...]  # (ID, name) of saved artifacts, in creation order
    results: tuple[str, ...]  # work-area labels of temporary results
    enriched: bool  # the Enriched workspace (its base or lineage)


@dataclass(frozen=True)
class DeletionImpact:
    """What deleting a saved artifact affects. Nothing else is deleted, recomputed, or
    relinked with it; its dependents keep their snapshots and become Outdated."""

    artifact_id: str
    name: str
    users: ArtifactUsers
    retained_bytes: int  # the analysis memory estimate now
    freed_bytes: int  # how much less it would be without the artifact (shared memory stays)


def get_artifact_rows(
    store: Mapping[str, Any], artifact_id: str, start: int, stop: int
) -> pd.DataFrame:
    """An isolated copy of rows ``start`` to ``stop`` of a saved artifact (one page)."""
    artifact = _workspace(store).artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    if not (0 <= start <= stop):
        raise ValueError("rows need 0 <= start <= stop")
    return isolated_copy(artifact.data.iloc[start:stop])


def artifact_users(store: Mapping[str, Any], artifact_id: str) -> ArtifactUsers:
    """Saved artifacts, temporary results, and the Enriched workspace that depend on the
    artifact, directly or through other saved artifacts and the Enriched workspace."""
    workspace = _workspace(store)
    affected = {artifact_id}
    enriched = workspace.enriched
    state = {"enriched": False}

    def depends(provenance: Provenance) -> bool:
        for dependency in provenance.dependencies:
            if isinstance(dependency, ArtifactDependency) and dependency.artifact_id in affected:
                return True
            if (
                isinstance(dependency, EnrichedDependency)
                and state["enriched"]
                and dependency.workspace_id == enriched.workspace_id
            ):
                return True
        return False

    changed = True
    while changed:  # lineage is acyclic: each pass adds at least one dependent or stops
        changed = False
        if (
            enriched is not None
            and not state["enriched"]
            and (
                enriched.base == SourceRef.saved_table(artifact_id) or depends(enriched.provenance)
            )
        ):
            state["enriched"] = changed = True
        for other in workspace.artifacts:
            if other.artifact_id not in affected and depends(other.provenance):
                affected.add(other.artifact_id)
                changed = True
    return ArtifactUsers(
        artifacts=tuple(
            (a.artifact_id, a.name)
            for a in workspace.artifacts
            if a.artifact_id in affected and a.artifact_id != artifact_id
        ),
        results=tuple(r.area.label for r in workspace.results if depends(r.lineage)),
        enriched=state["enriched"],
    )


def deletion_impact(store: Mapping[str, Any], artifact_id: str) -> DeletionImpact:
    """What deleting the artifact would affect, and the memory it would release."""
    workspace = _workspace(store)
    artifact = workspace.artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    retained = _retained_bytes(store, workspace)
    without = dataclasses.replace(
        workspace, artifacts=tuple(a for a in workspace.artifacts if a.artifact_id != artifact_id)
    )
    return DeletionImpact(
        artifact_id=artifact_id,
        name=artifact.name,
        users=artifact_users(store, artifact_id),
        retained_bytes=retained,
        freed_bytes=max(0, retained - _retained_bytes(store, without)),
    )


def delete_artifact(store: Store, artifact_id: str) -> str:
    """Delete one saved artifact and return its name.

    Only that artifact is removed. Results, saved artifacts, and the Enriched workspace
    that depend on it keep their snapshots and are never deleted, recomputed, or
    relinked; their freshness reports the deletion ("... it used was deleted").
    """
    workspace = _workspace(store)
    artifact = workspace.artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    store[WORKSPACE_KEY] = dataclasses.replace(
        workspace, artifacts=tuple(a for a in workspace.artifacts if a.artifact_id != artifact_id)
    )
    return artifact.name


def rename_artifact(store: Store, artifact_id: str, name: str) -> SavedArtifact:
    """Give a saved artifact a new name (unique ignoring case; a change of case of its own
    name is allowed). Its ID, snapshot, settings, and lineage are unchanged, so nothing
    that depends on it changes; dependents record the name it had when they were made."""
    workspace = _workspace(store)
    artifact = workspace.artifact(artifact_id)
    if artifact is None:
        raise AnalysisSourceError("This saved result no longer exists.")
    new = _new_name(workspace, name, renaming=artifact_id)
    if new == artifact.name:
        return _presented(artifact)
    renamed = dataclasses.replace(artifact, name=new)
    artifacts = tuple(renamed if a.artifact_id == artifact_id else a for a in workspace.artifacts)
    store[WORKSPACE_KEY] = dataclasses.replace(workspace, artifacts=artifacts)
    return _presented(renamed)


def dependency_label(store: Mapping[str, Any], dependency: object) -> str:
    """A dependency as recorded, with what it is now (renamed, deleted, or rebuilt)."""
    workspace = _workspace(store)
    if isinstance(dependency, DatasetDependency):
        return dependency.identity.label
    if isinstance(dependency, ArtifactDependency):
        current = workspace.artifact(dependency.artifact_id)
        if current is None:
            return f"Saved table “{dependency.name}” (deleted)"
        if current.name != dependency.name:
            return f"Saved table “{dependency.name}” (now named “{current.name}”)"
        return f"Saved table “{dependency.name}”"
    if isinstance(dependency, EnrichedDependency):
        enriched = workspace.enriched
        if enriched is None or enriched.workspace_id != dependency.workspace_id:
            return f"Enriched workspace, revision {dependency.revision} (removed)"
        if enriched.revision != dependency.revision:
            return f"Enriched workspace, revision {dependency.revision} (now {enriched.revision})"
        return f"Enriched workspace, revision {dependency.revision}"
    return f"{dependency.area.label} result"


# --- Enriched workspace (foundation; calculated columns follow) ----------------------


def create_enriched(store: Store, base: SourceRef) -> EnrichedWorkspace:
    """Start the dataset's Enriched workspace on ``base`` (no calculated columns yet).

    The base is Original, Cleaned, or a saved table that does not depend on the
    Enriched workspace. There is one workspace per dataset; an existing one must be
    discarded explicitly first.
    """
    workspace = _workspace(store)
    if workspace.enriched is not None:
        raise AnalysisError("An Enriched workspace already exists; discard it first.")
    if base.kind in (SourceKind.ENRICHED, SourceKind.RESULT):
        raise AnalysisDependencyError(
            "The Enriched workspace is built on Original, Cleaned, or a saved table."
        )
    table = resolve_source(store, base)
    if depends_on_enriched(table.lineage, workspace_state(store)):
        raise AnalysisDependencyError(
            "This saved table was computed from the Enriched workspace, which cannot be "
            "built on itself."
        )
    enriched = EnrichedWorkspace(
        workspace_id=uuid.uuid4().hex,
        revision=1,
        base=base,
        provenance=table.lineage,
        columns=(),
        data=_snapshot(store, table.data),
        built_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, enriched=enriched))
    return _presented(enriched)


def regenerate_enriched(store: Store, builder: Builder | None = None) -> EnrichedWorkspace:
    """Rebuild the Enriched workspace explicitly from the current data of its base.

    The calculated-column definitions are checked against the base first, then
    reapplied with ``builder(base_data, columns)`` (by default the calculations'
    ``build``, which checks each definition against the columns before it). Any failure
    raises and keeps the previous workspace unchanged; success gives a new revision.
    """
    workspace = _workspace(store)
    current = workspace.enriched
    if current is None:
        raise AnalysisSourceError("There is no Enriched workspace to regenerate.")
    try:
        table = resolve_source(store, current.base)
    except AnalysisSourceError as error:
        raise AnalysisDependencyError(
            f"The Enriched workspace's base is not available: {error}"
        ) from error
    problems = column_definition_problems(table.data.columns, current.columns)
    if problems:
        raise AnalysisDependencyError(" ".join(problems))
    try:
        data = (builder or build)(table.data, current.columns)
    except Exception as error:  # the builder's failure must not change the workspace
        raise AnalysisError(f"The Enriched workspace could not be rebuilt: {error}") from error
    if not isinstance(data, pd.DataFrame):
        raise AnalysisError("The Enriched workspace could not be rebuilt: no table was made.")
    rebuilt = dataclasses.replace(
        current,
        revision=current.revision + 1,
        provenance=table.lineage,
        data=_snapshot(store, data),
        built_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, enriched=rebuilt))
    return _presented(rebuilt)


def get_enriched(store: Mapping[str, Any]) -> EnrichedWorkspace | None:
    enriched = _workspace(store).enriched
    return None if enriched is None else _presented(enriched)


def discard_enriched(store: Store) -> None:
    workspace = _workspace(store)
    if workspace.enriched is not None:
        store[WORKSPACE_KEY] = dataclasses.replace(workspace, enriched=None)


# --- Calculated Columns --------------------------------------------------------------


@dataclass(frozen=True)
class EnrichedSummary:
    """The Enriched workspace without its data (reading it copies nothing)."""

    workspace_id: str
    revision: int
    base: SourceRef
    base_label: str  # as recorded when it was built, for example "Cleaned · v2"
    provenance: Provenance
    columns: tuple[CalculatedColumn, ...]
    rows: int
    column_count: int
    built_at: datetime
    freshness: FreshnessStatus


@dataclass(frozen=True, eq=False)
class CalculationPreview:
    """The first rows of a calculation (the columns it reads and the new one), counts
    over every row, and the workspace revision it was computed on."""

    workspace_id: str
    revision: int
    data: pd.DataFrame
    rows: int
    missing: int
    counts: Mapping[str, int]


@dataclass(frozen=True)
class EnrichedUsers:
    """What reads the Enriched workspace now and would become Outdated if it changed."""

    results: tuple[str, ...]  # work-area labels of current results
    tables: tuple[str, ...]  # names of current saved tables


def get_enriched_summary(store: Mapping[str, Any]) -> EnrichedSummary | None:
    enriched = _workspace(store).enriched
    if enriched is None:
        return None
    return EnrichedSummary(
        workspace_id=enriched.workspace_id,
        revision=enriched.revision,
        base=enriched.base,
        base_label=provenance_label(enriched.provenance),
        provenance=enriched.provenance,
        columns=enriched.columns,
        rows=len(enriched.data),
        column_count=len(enriched.data.columns),
        built_at=enriched.built_at,
        freshness=freshness(store, enriched.provenance),
    )


def enriched_base_options(store: Mapping[str, Any]) -> tuple[SourceOption, ...]:
    """Sources the Enriched workspace can be built on: Original, Cleaned, and saved
    tables that do not depend on the Enriched workspace."""
    state = workspace_state(store)
    options = []
    for option in list_sources(store):
        if option.ref.kind is SourceKind.ENRICHED:
            continue
        if option.ref.kind is SourceKind.SAVED_TABLE:
            artifact = _workspace(store).artifact(option.ref.key)
            if artifact is None or depends_on_enriched(artifact.provenance, state):
                continue
        options.append(option)
    return tuple(options)


def enriched_columns(store: Store) -> tuple[ColumnInfo, ...]:
    """Every column of the Enriched data with its stored type (cached per revision)."""
    return _discovered(store, SourceRef.enriched(), ("calculation columns",), available_columns)


def get_enriched_rows(store: Mapping[str, Any], start: int, stop: int) -> pd.DataFrame:
    """An isolated copy of rows ``start`` to ``stop`` of the Enriched data (one page)."""
    enriched = _workspace(store).enriched
    if enriched is None:
        raise AnalysisSourceError("There is no Enriched workspace.")
    if not (0 <= start <= stop):
        raise ValueError("rows need 0 <= start <= stop")
    return isolated_copy(enriched.data.iloc[start:stop])


def enriched_users(store: Mapping[str, Any]) -> EnrichedUsers:
    """Current results and saved tables computed from the Enriched workspace."""
    workspace = _workspace(store)
    state = workspace_state(store)
    if workspace.enriched is None:
        return EnrichedUsers((), ())
    results = tuple(
        r.area.label
        for r in workspace.results
        if depends_on_enriched(r.lineage, state) and freshness(store, r.provenance).is_current
    )
    tables = tuple(
        a.name
        for a in workspace.artifacts
        if depends_on_enriched(a.provenance, state) and freshness(store, a.provenance).is_current
    )
    return EnrichedUsers(results, tables)


def preview_calculation(
    store: Mapping[str, Any],
    name: str,
    calc: Calculation,
    *,
    replacing: str | None = None,
    rows: int = 25,
) -> CalculationPreview:
    """Compute a calculation on the Enriched data without changing anything.

    ``replacing`` names the calculated column being edited: the calculation may then
    read only the columns before it. Raises ``AnalysisConfigError`` with every problem.
    """
    enriched = _require_enriched(store)
    available, taken = _calculation_input(enriched, replacing)
    problems = name_problems(name, taken)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    outcome = compute(available, calc)  # read in place; nothing is changed
    shown = {ref: available[ref].head(rows).reset_index(drop=True) for ref in calc.references()}
    shown[name] = outcome.values.head(rows)
    return CalculationPreview(
        workspace_id=enriched.workspace_id,
        revision=enriched.revision,
        data=isolated_copy(pd.DataFrame(shown)),
        rows=len(available),
        missing=outcome.missing,
        counts=dict(outcome.counts),
    )


def add_calculated_column(store: Store, name: str, calc: Calculation) -> EnrichedWorkspace:
    """Add a calculated column at the end: a new revision, or nothing changed.

    The workspace must be current: after its base changed, it must be regenerated
    explicitly first, so a calculation never mixes old and new data.
    """
    workspace = _workspace(store)
    enriched = _require_current_enriched(store)
    problems = name_problems(name, [str(c) for c in enriched.data.columns])
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    outcome = compute(enriched.data, calc)
    data = enriched.data.copy(deep=False)  # Copy-on-Write: the stored data is not changed
    data[name] = outcome.values.set_axis(data.index)
    columns = (*enriched.columns, calculated_column(name, calc))
    return _install_columns(store, workspace, enriched, columns, data)


def update_calculated_column(
    store: Store, name: str, new_name: str, calc: Calculation
) -> EnrichedWorkspace:
    """Change a calculated column's definition or name, recomputing it and every column
    after it; columns that use it follow a rename. Refused as a whole (nothing changed)
    when the column itself fails, or when the change would break a column that uses it.
    """
    workspace = _workspace(store)
    enriched = _require_current_enriched(store)
    position = _column_position(enriched, name)
    available, taken = _calculation_input(enriched, name)
    problems = name_problems(new_name, taken)
    if problems:
        raise AnalysisConfigError(" ".join(problems))
    edited = calculated_column(new_name, calc)
    later = enriched.columns[position + 1 :]
    if new_name != name:
        later = rename_references(later, name, new_name)
    data = extend(available, (edited,))
    try:
        data = extend(data, later)
    except AnalysisConfigError as error:
        raise AnalysisDependencyError(
            f"This change would break a calculated column that uses “{name}”, so nothing "
            f"was changed. {error}"
        ) from error
    columns = (*enriched.columns[:position], edited, *later)
    return _install_columns(store, workspace, enriched, columns, data)


def remove_calculated_columns(
    store: Store, name: str, *, with_dependents: bool = False
) -> tuple[str, ...]:
    """Remove a calculated column (a new revision); returns the names removed.

    Columns that use it, directly or through others, are removed with it only when
    ``with_dependents`` is given; otherwise this refuses and names them.
    """
    workspace = _workspace(store)
    enriched = _require_enriched(store)
    _column_position(enriched, name)
    users = dependents(enriched.columns, name)
    if users and not with_dependents:
        raise AnalysisDependencyError(
            f"“{name}” is used by "
            + ", ".join(f"“{user}”" for user in users)
            + "; remove them together, or change them first."
        )
    removed = (name, *users)
    columns = tuple(c for c in enriched.columns if c.name not in removed)
    keep = [str(c) not in removed for c in enriched.data.columns]
    data = enriched.data.loc[:, keep]
    _install_columns(store, workspace, enriched, columns, data)
    return removed


def save_enriched_table(store: Store, name: str) -> SavedArtifact:
    """Save the Enriched data as a named table that records the exact workspace and
    revision it was saved from (so it becomes Outdated when the workspace changes)."""
    workspace = _workspace(store)
    enriched = _require_enriched(store)
    config = {
        "workspace_id": enriched.workspace_id,
        "revision": enriched.revision,
        "base": provenance_label(enriched.provenance),
        "columns": [
            {"name": c.name, "kind": c.kind.value, "definition": c.definition}
            for c in enriched.columns
        ],
    }
    step = TransformationStep(WorkArea.CALCULATED_COLUMNS, config)
    provenance = Provenance(
        SourceRef.enriched(),
        (EnrichedDependency(enriched.workspace_id, enriched.revision),),
        (step,),
    )
    artifact = SavedArtifact(
        artifact_id=uuid.uuid4().hex,
        name=_new_name(workspace, name),
        kind=ArtifactKind.TABLE,
        area=WorkArea.CALCULATED_COLUMNS,
        provenance=provenance,
        config=step.config,
        data=enriched.data,  # the workspace's snapshot: immutable, so shared
        created_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, artifacts=(*workspace.artifacts, artifact)))
    return _presented(artifact)


def _require_enriched(store: Mapping[str, Any]) -> EnrichedWorkspace:
    enriched = _workspace(store).enriched
    if enriched is None:
        raise AnalysisSourceError("There is no Enriched workspace; create it first.")
    return enriched


def _require_current_enriched(store: Mapping[str, Any]) -> EnrichedWorkspace:
    enriched = _require_enriched(store)
    status = freshness(store, enriched.provenance)
    if not status.is_current:
        raise AnalysisDependencyError(
            "The Enriched workspace is Outdated: "
            + " ".join(status.reasons)
            + " Regenerate it first, so calculations use the current data."
        )
    return enriched


def _column_position(enriched: EnrichedWorkspace, name: str) -> int:
    for position, column in enumerate(enriched.columns):
        if column.name == name:
            return position
    raise AnalysisConfigError(f"There is no calculated column “{name}”.")


def _calculation_input(
    enriched: EnrichedWorkspace, replacing: str | None
) -> tuple[pd.DataFrame, list[str]]:
    """The columns a calculation may read (all, or those before the edited column) and
    the names a new name must not repeat (every column but the edited one)."""
    names = [str(c) for c in enriched.data.columns]
    if replacing is None:
        return enriched.data, names
    position = _column_position(enriched, replacing)
    base_count = len(names) - len(enriched.columns)
    available = enriched.data.iloc[:, : base_count + position]
    return available, [n for n in names if n != replacing]


def _install_columns(
    store: Store,
    workspace: AnalysisWorkspace,
    enriched: EnrichedWorkspace,
    columns: tuple[CalculatedColumn, ...],
    data: pd.DataFrame,
) -> EnrichedWorkspace:
    """Keep ``data`` and ``columns`` as the next revision (same base and provenance), or
    raise and change nothing. Unchanged NumPy columns are shared with the previous
    revision's snapshot (``make_snapshot``); everything else is copied."""
    try:
        snapshot = make_snapshot(data, shared_with=[*_managed_frames(store), enriched.data])
    except SnapshotDataError as error:
        raise AnalysisError(f"The Enriched data cannot be kept: {error}") from error
    rebuilt = dataclasses.replace(
        enriched,
        revision=enriched.revision + 1,
        columns=tuple(columns),
        data=snapshot,
        built_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, enriched=rebuilt))
    return _presented(rebuilt)


# --- Filters & Sorting ---------------------------------------------------------------


def run_filters(store: Store, selected: SourceRef, config: FilterConfig) -> AnalysisResult:
    """Run the filters on the primary source and keep them as the applied filters.

    Filters always run on a source (Original, Cleaned, the Enriched workspace, or a saved
    table), never on a temporary result, so a result is never filtered twice. Any
    failure (invalid settings, the memory budget) raises and keeps the previous result
    and applied settings unchanged.
    """
    if selected.kind is SourceKind.RESULT:
        raise AnalysisConfigError(
            "Filters run on a source (Original, Cleaned, the Enriched workspace, or a saved "
            "table), not on another result."
        )
    table = resolve_source(store, selected)
    outcome = apply_filters(table.data, config)
    return set_result(
        store,
        WorkArea.FILTERS,
        table,
        config=config.to_config(),
        data=outcome.data,
        label="Filters & Sorting result",
        details={"input_rows": outcome.input_rows, "result_rows": outcome.result_rows},
    )


def remove_applied_filters(store: Store) -> None:
    """Remove the applied filters (the Filters result). Results computed from them become
    Outdated; saved tables keep their own history and stay as they are."""
    clear_result(store, WorkArea.FILTERS)


def resolve_analysis_input(
    store: Mapping[str, Any], selected: SourceRef, choice: InputChoice
) -> AnalysisTable:
    """What a downstream work area reads: the selected source, or its applied filters.

    Applied filters are used only when they were run on the selected source itself and
    are current; otherwise this raises ``AnalysisSourceError`` with what to do. It never
    falls back to another source or to the unfiltered data silently.
    """
    return resolve_source(store, analysis_input_ref(store, selected, choice))


def analysis_input_ref(
    store: Mapping[str, Any], selected: SourceRef, choice: InputChoice
) -> SourceRef:
    """What ``resolve_analysis_input`` reads, without reading data: the selected source,
    or its current applied filters (as a result reference). Raises
    ``AnalysisSourceError`` when the applied filters cannot be used, with what to do."""
    if InputChoice(choice) is InputChoice.SOURCE:
        return selected
    result = _workspace(store).result(WorkArea.FILTERS)
    if result is None:
        raise AnalysisSourceError(
            "No filters are applied. Run Filters & Sorting first, or use the source unfiltered."
        )
    if effective_input(result.lineage) != selected:
        raise AnalysisSourceError(
            f"The applied filters were run on {provenance_label(result.provenance)}, not on "
            f"{source_label(store, selected)}. Run them on the selected source, or use it "
            "unfiltered."
        )
    status = freshness(store, result.provenance)
    if not status.is_current:
        raise AnalysisSourceError(
            "The applied filters are Outdated: "
            + " ".join(status.reasons)
            + " Run them again, or use the source unfiltered."
        )
    return SourceRef.result(result.result_id)


def run_group_by(store: Store, selected: SourceRef, config: GroupConfig) -> AnalysisResult:
    """Group and aggregate what ``config.input`` names for the selected source, and keep
    it as the Group By result.

    The input is resolved by ``resolve_analysis_input``: the selected source, or its
    current applied filters, never a fallback; the result depends on that exact input
    (the filter run included), so re-running the filters makes it Outdated. Any failure
    (unusable input, invalid settings, the memory budget) raises and keeps the previous
    result unchanged.
    """
    if selected.kind is SourceKind.RESULT:
        raise AnalysisConfigError(
            "Group By reads a source (Original, Cleaned, the Enriched workspace, or a saved "
            "table) or its applied filters, not another result directly."
        )
    table = resolve_analysis_input(store, selected, config.input)
    outcome = group_by(table.data, config)
    return set_result(
        store,
        WorkArea.GROUP_BY,
        table,
        config=config.to_config(),
        data=outcome.data,
        label="Group By & Aggregations result",
        details={
            "input_rows": outcome.input_rows,
            "groups": outcome.groups,
            "unordered": outcome.unordered,
        },
    )


def run_trend(store: Store, selected: SourceRef, config: TrendConfig) -> AnalysisResult:
    """Compute the trend of what ``config.input`` names for the selected source, and keep
    it as the Trend Analysis result.

    The input is resolved as for Group By (``resolve_analysis_input``: the selected
    source, or its current applied filters, never a fallback), so the result depends on
    that exact input. Any failure raises and keeps the previous result unchanged.
    """
    if selected.kind is SourceKind.RESULT:
        raise AnalysisConfigError(
            "Trend Analysis reads a source (Original, Cleaned, the Enriched workspace, or a "
            "saved table) or its applied filters, not another result directly."
        )
    table = resolve_analysis_input(store, selected, config.input)
    outcome = trend(table.data, config)
    return set_result(
        store,
        WorkArea.TRENDS,
        table,
        config=config.to_config(),
        data=outcome.data,
        label="Trend Analysis result",
        details={
            "input_rows": outcome.input_rows,
            "undated_rows": outcome.undated_rows,
            "periods": outcome.periods,
            "empty_periods": outcome.empty_periods,
            "partial_periods": list(outcome.partial_periods),
            "zero_denominators": outcome.zero_denominators,
            "zone": outcome.zone,
        },
    )


# --- Visualizations ------------------------------------------------------------------


def chart_source_ref(
    store: Mapping[str, Any], selected: SourceRef, source: ChartSource
) -> SourceRef:
    """What a chart reads, without reading data: the selected source, its current
    applied filters, the latest Group By or Trend Analysis result, or a saved table.
    Raises ``AnalysisSourceError`` (with what to do) when it is not available; nothing
    falls back to another input."""
    choice = source.choice
    if choice is SourceChoice.SOURCE:
        return selected
    if choice is SourceChoice.APPLIED_FILTERS:
        return analysis_input_ref(store, selected, InputChoice.APPLIED_FILTERS)
    if choice in (SourceChoice.GROUP_BY, SourceChoice.TRENDS):
        area = WorkArea.GROUP_BY if choice is SourceChoice.GROUP_BY else WorkArea.TRENDS
        result = _workspace(store).result(area)
        if result is None:
            raise AnalysisSourceError(f"There is no {area.label} result; run it first.")
        return SourceRef.result(result.result_id)
    artifact = _workspace(store).artifact(source.key)
    if artifact is None or artifact.kind is not ArtifactKind.TABLE:
        raise AnalysisSourceError("This saved table no longer exists.")
    return SourceRef.saved_table(artifact.artifact_id)


def chart_status_input(store: Mapping[str, Any], selected: SourceRef, source: ChartSource):
    """The input a chart's "computed from another input" note compares with: the
    selected source, or the result or saved table the chart reads by its own choice."""
    if source.choice in (SourceChoice.SOURCE, SourceChoice.APPLIED_FILTERS):
        return selected
    if source.choice is SourceChoice.SAVED_TABLE:
        return SourceRef.saved_table(source.key)
    area = WorkArea.GROUP_BY if source.choice is SourceChoice.GROUP_BY else WorkArea.TRENDS
    result = _workspace(store).result(area)
    return selected if result is None else effective_input(result.lineage)


def run_chart(store: Store, selected: SourceRef, config: ChartConfig) -> AnalysisResult:
    """Generate the chart data of ``config`` and keep it as the Visualizations result.

    The chart reads exactly what ``config.source`` names (``chart_source_ref``); its
    result depends on that input, so a change upstream (including a new Group By or
    Trend Analysis run) makes it Outdated. Any failure raises and keeps the previous
    chart unchanged.
    """
    if selected.kind is SourceKind.RESULT:
        raise AnalysisConfigError(
            "Charts read a source (Original, Cleaned, the Enriched workspace, or a saved "
            "table), its applied filters, or a work area's result chosen for the chart."
        )
    table = resolve_source(store, chart_source_ref(store, selected, config.source))
    outcome = chart_data(table.data, config)
    return set_result(
        store,
        WorkArea.VISUALIZATIONS,
        table,
        config=config.to_config(),
        data=outcome.data,
        label=f"{config.chart_type.label} chart",
        details=outcome.details,
    )


def save_chart(store: Store, name: str) -> SavedArtifact:
    """Save the latest chart as a named chart: its exact settings, chart data (the
    figure's points, statistics, and counts), and lineage (durable). Saved charts are
    never recalculated; any number can be kept."""
    workspace = _workspace(store)
    result = workspace.result(WorkArea.VISUALIZATIONS)
    if result is None:
        raise AnalysisSourceError("There is no chart to save; generate it first.")
    artifact = SavedArtifact(
        artifact_id=uuid.uuid4().hex,
        name=_new_name(workspace, name),
        kind=ArtifactKind.CHART,
        area=WorkArea.VISUALIZATIONS,
        provenance=result.lineage,
        config={"settings": result.config, "details": result.details},
        data=result.data,  # the result's snapshot: immutable, so shared
        created_at=datetime.now(UTC),
    )
    _commit(store, dataclasses.replace(workspace, artifacts=(*workspace.artifacts, artifact)))
    return _presented(artifact)


def list_saved_charts(store: Mapping[str, Any]) -> tuple[ArtifactSummary, ...]:
    """Saved charts without their data, in creation order."""
    return tuple(a for a in list_artifact_summaries(store) if a.kind is ArtifactKind.CHART)


def source_columns(store: Store, ref: SourceRef) -> tuple[ColumnInfo, ...]:
    """Every column's name, stored type, and time zone (cached per source version)."""
    return _discovered(store, ref, ("columns",), column_infos)


def aggregation_source_columns(store: Store, ref: SourceRef) -> tuple[ColumnInfo, ...]:
    """Every column's name and stored type for Group By (cached per source version)."""
    return _discovered(store, ref, ("aggregation columns",), aggregation_columns)


def distinct_values(
    store: Store, ref: SourceRef, column: str, limit: int = DISTINCT_LIMIT
) -> tuple[object, ...] | None:
    """The column's distinct non-missing values in sort order, or None when there are
    more than ``limit`` (cached per source version; only small results are kept)."""

    def discover(frame: pd.DataFrame) -> tuple[object, ...] | None:
        names = [str(name) for name in frame.columns]
        if names.count(column) != 1:
            return None
        series = frame.iloc[:, names.index(column)].dropna()
        values = pd.unique(series.to_numpy(dtype=object))
        if len(values) > limit:
            return None
        try:
            frame_of_values = pd.DataFrame({"v": pd.Series(values, dtype=object)})
            positions = sort_order(frame_of_values, [SortKey("v")])
        except AnalysisConfigError:
            return tuple(values)
        return tuple(values[positions])

    return _discovered(store, ref, ("distinct", column, limit), discover)


def _discovered(store: Store, ref: SourceRef, what: tuple, compute) -> Any:
    """A small fact about a source's current data, computed once per version.

    The data is read in place (never copied, never changed). Entries of other versions
    and of removed sources are dropped on each write, so the cache stays bounded.
    """
    token = _source_token(store, ref)
    cache = store.setdefault(DISCOVERY_KEY, {})
    key = (token, *what)
    if key in cache:
        return cache[key]
    value = compute(_stored_frame(store, ref))
    current = {_source_token(store, option.ref) for option in list_sources(store)}
    for stale in [k for k in cache if k[0] not in current]:
        del cache[stale]
    cache[key] = value
    return value


def _source_token(store: Mapping[str, Any], ref: SourceRef) -> tuple:
    """What identifies the data a source has now (it changes when the data changes)."""
    workspace = _workspace(store)
    if ref.dataset_source is not None:
        selected = dataset_manager.get_source(store, ref.dataset_source)
        return ("dataset", selected.dataset_id, ref.dataset_source.value, selected.version)
    if ref.kind is SourceKind.ENRICHED and workspace.enriched is not None:
        return ("enriched", workspace.enriched.workspace_id, workspace.enriched.revision)
    if ref.kind is SourceKind.SAVED_TABLE and workspace.artifact(ref.key) is not None:
        return ("artifact", ref.key)
    if ref.kind is SourceKind.RESULT:
        return ("result", ref.key)
    raise AnalysisSourceError("This source no longer exists.")


def stored_data(store: Mapping[str, Any], ref: SourceRef) -> pd.DataFrame:
    """The stored snapshot of a source, result, or saved artifact, for state managers
    only (the export manager's deferred downloads): read it, never change it or hand it
    to pages. Snapshots are immutable, so it is the data as it is now and stays so."""
    return _stored_frame(store, ref)


def _stored_frame(store: Mapping[str, Any], ref: SourceRef) -> pd.DataFrame:
    """The stored data of a source, for reading inside this module only (never returned)."""
    workspace = _workspace(store)
    if ref.dataset_source is not None:
        dataset = dataset_manager.get_dataset(store)
        return dataset.original if ref.kind is SourceKind.ORIGINAL else dataset.cleaned
    if ref.kind is SourceKind.ENRICHED and workspace.enriched is not None:
        return workspace.enriched.data
    if ref.kind is SourceKind.SAVED_TABLE and (artifact := workspace.artifact(ref.key)):
        return artifact.data
    if ref.kind is SourceKind.RESULT and (
        result := next((r for r in workspace.results if r.result_id == ref.key), None)
    ):
        return result.data
    raise AnalysisSourceError("This source no longer exists.")


# --- Internal ------------------------------------------------------------------------


def _workspace(store: Mapping[str, Any]) -> AnalysisWorkspace:
    return store.get(WORKSPACE_KEY) or AnalysisWorkspace()


def _require_dataset(store: Mapping[str, Any]) -> None:
    if not session_manager.has_active_dataset(store):
        raise NoActiveDatasetError("Import a dataset first.")


def _commit(store: Store, workspace: AnalysisWorkspace) -> None:
    """Install ``workspace`` if it fits the memory budget; otherwise change nothing."""
    retained = _retained_bytes(store, workspace)
    limit = get_limits(store).max_retained_bytes
    if retained > limit:
        raise AnalysisLimitError(
            f"Keeping this would use about {retained / 2**20:,.1f} MiB for analysis, over "
            f"the {limit / 2**20:,.0f} MiB budget. Nothing was changed and nothing saved "
            "was removed. Try a smaller result, for example with fewer rows or columns."
        )
    store[WORKSPACE_KEY] = workspace


def _frames(workspace: AnalysisWorkspace) -> list[pd.DataFrame]:
    frames = [r.data for r in workspace.results] + [a.data for a in workspace.artifacts]
    if workspace.enriched is not None:
        frames.append(workspace.enriched.data)
    return frames


def _managed_frames(store: Mapping[str, Any]) -> list[pd.DataFrame]:
    if not session_manager.has_active_dataset(store):
        return []
    dataset = dataset_manager.get_dataset(store)
    return [dataset.original, dataset.cleaned]


def _retained_bytes(store: Mapping[str, Any], workspace: AnalysisWorkspace) -> int:
    """Memory analysis keeps alive beyond the managed datasets (an estimate): each
    allocation counted once, however many results share it."""
    managed: set = set()
    for frame in _managed_frames(store):
        managed |= set(frame_allocations(frame))
    sizes: dict = {}
    for frame in _frames(workspace):
        sizes.update(frame_allocations(frame))
    return sum(size for key, size in sizes.items() if key not in managed)


def _snapshot(store: Mapping[str, Any], data: pd.DataFrame) -> pd.DataFrame:
    try:
        return make_snapshot(data, shared_with=_managed_frames(store))
    except SnapshotDataError as error:
        raise AnalysisError(f"This result cannot be kept: {error}") from error


def _preview(data: pd.DataFrame, rows: int) -> pd.DataFrame:
    if isinstance(rows, bool) or not isinstance(rows, int) or rows < 0:
        raise ValueError("rows must be a non-negative integer")
    return isolated_copy(data.head(rows))


def _presented(item: Any) -> Any:
    """The item with an isolated copy of its data, for callers."""
    return dataclasses.replace(item, data=isolated_copy(item.data))


def _new_name(workspace: AnalysisWorkspace, name: str, *, renaming: str | None = None) -> str:
    """A valid name, unique ignoring case; ``renaming`` is the artifact being renamed,
    which may keep its own name in another case."""
    cleaned = name.strip() if isinstance(name, str) else ""
    if not cleaned:
        raise ArtifactNameError("Give the saved result a name.")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ArtifactNameError(
            f"Names have at most {MAX_NAME_LENGTH} characters; this one has {len(cleaned)}."
        )
    clash = next(
        (
            a
            for a in workspace.artifacts
            if a.name.casefold() == cleaned.casefold() and a.artifact_id != renaming
        ),
        None,
    )
    if clash is not None:
        same = (
            "" if clash.name == cleaned else f' ("{clash.name}"; names are compared ignoring case)'
        )
        raise ArtifactNameError(f'A saved result named "{cleaned}" already exists{same}.')
    return cleaned


def _base_label(store: Mapping[str, Any], ref: SourceRef) -> str:
    try:
        return source_label(store, ref)
    except (NoActiveDatasetError, AnalysisError):
        return "a removed source"
