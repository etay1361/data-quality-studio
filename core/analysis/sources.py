"""Provenance and derived freshness of analysis results (ARCHITECTURE.md, section 9).

Freshness is never stored: ``evaluate_freshness`` compares each dependency a result
recorded with what exists now (``WorkspaceState``), following saved artifacts, the
Enriched workspace, and temporary results transitively. A result is Outdated, with
every reason, when

- a managed dataset it read has another version, or the dataset was replaced;
- a saved artifact it read was deleted, or is itself Outdated;
- the Enriched workspace it read was rebuilt (another revision) or removed, or is
  itself Outdated;
- a temporary result it read (for example the applied filters) was replaced or
  cleared, or is itself Outdated.

Traversal is memoized and guarded against cycles: a dependency that leads back to
itself makes the result Outdated with an explanation instead of looping. Missing
references are reasons, never errors. Nothing here recomputes data.

The relationship between inputs (approved for Phase 5): the page's primary source is
Original, Cleaned (the default), the Enriched workspace, or a saved table. Filters are
applied to the primary source and produce a temporary result; downstream work areas
read either the primary source or that applied-filters result, never both, so data is
never filtered twice by accident. The Enriched workspace is built from Original,
Cleaned, or a saved table that does not itself depend on the Enriched workspace
(``depends_on_enriched``), so it can never depend on itself.

Pure functions; no Streamlit and no session state.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from core.common.analysis_types import (
    CURRENT,
    ArtifactDependency,
    CalculatedColumn,
    DatasetDependency,
    Dependency,
    EnrichedDependency,
    FreshnessStatus,
    Provenance,
    ResultDependency,
    ResultStatus,
    SourceRef,
    TransformationStep,
    frozen_config,
)
from core.common.data_types import DatasetSource
from core.common.quality_types import Freshness, SourceIdentity


@dataclass(frozen=True)
class EnrichedState:
    workspace_id: str
    revision: int
    provenance: Provenance


@dataclass(frozen=True)
class WorkspaceState:
    """What exists now, as freshness sees it (identities and provenance only, no data)."""

    datasets: Mapping[DatasetSource, SourceIdentity] = field(default_factory=dict)
    artifacts: Mapping[str, Provenance] = field(default_factory=dict)
    results: Mapping[str, Provenance] = field(default_factory=dict)
    enriched: EnrichedState | None = None


def evaluate_freshness(provenance: Provenance, state: WorkspaceState) -> FreshnessStatus:
    """Current, or Outdated with every reason (see the module documentation)."""
    return _Evaluator(state).provenance(provenance)


def derived_provenance(
    provenance: Provenance, lineage: Provenance, step: TransformationStep
) -> tuple[Provenance, Provenance]:
    """The provenance and lineage of a result computed by ``step`` from a table."""
    return (
        Provenance(provenance.input, provenance.dependencies, (*provenance.steps, step)),
        Provenance(lineage.input, lineage.dependencies, (*lineage.steps, step)),
    )


def result_status(
    provenance: Provenance,
    lineage: Provenance,
    config: Mapping[str, object],
    state: WorkspaceState,
    *,
    selected_input: SourceRef,
    draft_config: Mapping[str, object] | None = None,
) -> ResultStatus:
    """How a temporary result relates to the current page: three independent facts.

    - ``freshness``: from the direct provenance (for example, the applied filters it
      read were replaced, or Cleaned has a new version).
    - ``other_input``: whether its effective input differs from the selected source.
      The effective input is the input of its lineage, recorded when it ran: a Group
      By on the applied filters of Cleaned was computed from Cleaned, while a result
      read from a saved table or the Enriched workspace keeps that source (it is not
      followed back to Original or Cleaned). No lookup is needed, so replaced or
      missing results and cycles cannot affect it.
    - ``settings_changed``: whether the draft settings differ from the ones it ran with.
    """
    changed = draft_config is not None and frozen_config(draft_config) != config
    return ResultStatus(
        freshness=evaluate_freshness(provenance, state),
        other_input=effective_input(lineage) != selected_input,
        settings_changed=changed,
    )


def effective_input(lineage: Provenance) -> SourceRef:
    """The primary source a result was computed from, as recorded in its lineage."""
    return lineage.input


def depends_on_enriched(provenance: Provenance, state: WorkspaceState) -> bool:
    """Whether the data depends on the Enriched workspace, directly or through saved
    artifacts (it could then not become the Enriched workspace's base)."""
    seen: set[str] = set()
    pending: list[Dependency] = list(provenance.dependencies)
    while pending:
        dependency = pending.pop()
        if isinstance(dependency, EnrichedDependency):
            return True
        if isinstance(dependency, ArtifactDependency) and dependency.artifact_id not in seen:
            seen.add(dependency.artifact_id)
            upstream = state.artifacts.get(dependency.artifact_id)
            if upstream is not None:
                pending.extend(upstream.dependencies)
        if isinstance(dependency, ResultDependency) and dependency.result_id not in seen:
            seen.add(dependency.result_id)
            upstream = state.results.get(dependency.result_id)
            if upstream is not None:
                pending.extend(upstream.dependencies)
    return False


def column_definition_problems(
    base_columns: Iterable[object], columns: Iterable[CalculatedColumn]
) -> tuple[str, ...]:
    """Why calculated columns cannot be built on these base columns (empty when they can).

    Names must be new and unique, compared ignoring case (operands name columns
    exactly), and each column may read only base columns and calculated columns defined
    before it, so dependencies can never form a cycle.
    """
    available = {str(name) for name in base_columns}
    base = {name.casefold() for name in available}
    problems: list[str] = []
    seen: set[str] = set()
    for column in columns:
        name = column.name
        if name.casefold() in base:
            problems.append(f'"{name}" is already a column of the base data.')
        elif name.casefold() in seen:
            problems.append(f'"{name}" is defined more than once.')
        for needed in column.depends_on:
            if needed == name:
                problems.append(f'"{name}" cannot use itself.')
            elif needed not in available:
                problems.append(f'"{name}" uses "{needed}", which is not available before it.')
        seen.add(name.casefold())
        available.add(name)
    return tuple(problems)


class _Evaluator:
    def __init__(self, state: WorkspaceState) -> None:
        self.state = state
        self.memo: dict[tuple[str, str], FreshnessStatus] = {}
        self.active: set[tuple[str, str]] = set()

    def provenance(self, provenance: Provenance) -> FreshnessStatus:
        reasons: list[str] = []
        for dependency in provenance.dependencies:
            for reason in self.dependency(dependency):
                if reason not in reasons:
                    reasons.append(reason)
        return FreshnessStatus(Freshness.OUTDATED, tuple(reasons)) if reasons else CURRENT

    def dependency(self, dependency: Dependency) -> list[str]:
        state = self.state
        if isinstance(dependency, DatasetDependency):
            recorded = dependency.identity
            current = state.datasets.get(recorded.source)
            if current is None or current.dataset_id != recorded.dataset_id:
                return ["The dataset it was computed from was replaced."]
            if current.version != recorded.version:
                return [
                    f"{recorded.source.label} changed from v{recorded.version} "
                    f"to v{current.version}."
                ]
            return []
        if isinstance(dependency, ArtifactDependency):
            upstream = state.artifacts.get(dependency.artifact_id)
            if upstream is None:
                return [f'The saved table "{dependency.name}" it used was deleted.']
            return self.node(
                ("artifact", dependency.artifact_id),
                upstream,
                f'The saved table "{dependency.name}" it used is Outdated.',
            )
        if isinstance(dependency, EnrichedDependency):
            enriched = state.enriched
            if enriched is None or enriched.workspace_id != dependency.workspace_id:
                return ["The Enriched workspace it used was removed."]
            if enriched.revision != dependency.revision:
                return [
                    "The Enriched workspace it used was rebuilt (revision "
                    f"{dependency.revision} to {enriched.revision})."
                ]
            return self.node(
                ("enriched", dependency.workspace_id),
                enriched.provenance,
                "The Enriched workspace it used is Outdated.",
            )
        upstream = state.results.get(dependency.result_id)
        if upstream is None:
            return [f"The {dependency.area.label} result it used was replaced or cleared."]
        return self.node(
            ("result", dependency.result_id),
            upstream,
            f"The {dependency.area.label} result it used is Outdated.",
        )

    def node(self, key: tuple[str, str], provenance: Provenance, summary: str) -> list[str]:
        if key in self.active:
            return [f"A circular dependency was found ({key[0]} {key[1]})."]
        status = self.memo.get(key)
        if status is None:
            self.active.add(key)
            try:
                status = self.provenance(provenance)
            finally:
                self.active.discard(key)
            self.memo[key] = status
        return [] if status.is_current else [summary, *status.reasons]
