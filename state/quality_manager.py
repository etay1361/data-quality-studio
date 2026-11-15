"""Quality results and review statuses (ARCHITECTURE.md, sections 9.6 and 10).

Everything lives under dataset-scoped session keys, so replacing the dataset clears it.
Original and Cleaned are kept apart: each source has its own latest run, session
history, and review statuses.

- ``run_checks`` runs the selected checks on the selected source, only when asked, and
  stores the run as that source's latest result. Earlier runs are kept only as short
  summaries in the session history (no data, no findings).
- ``freshness`` reports Outdated when the source's dataset or version has changed since
  the run. Outdated results stay viewable; review actions on them are refused.
- Review statuses are stored per finding identity with the evidence they were set
  against (``core.quality.identity``). A status applies to a finding only while both the
  identity and the evidence match; otherwise the finding shows as Open and is marked as
  changed since review. Ambiguous findings never keep or accept a status.
- Nothing here changes Original or Cleaned, and review statuses never change the score.
"""

from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from core.common.data_types import DatasetSource
from core.common.exceptions import (
    NoActiveDatasetError,
    OutdatedResultsError,
    QualityConfigError,
)
from core.common.quality_types import (
    Freshness,
    KeyColumnSuggestion,
    QualityConfig,
    QualityRun,
    ReviewStatus,
    SourceIdentity,
)
from core.quality.duplicates import suggest_key_columns
from core.quality.runner import run_quality_checks
from state import dataset_manager, session_manager

RUNS_KEY: Final = session_manager.dataset_scoped_key("quality.runs")
REVIEWS_KEY: Final = session_manager.dataset_scoped_key("quality.reviews")
HISTORY_KEY: Final = session_manager.dataset_scoped_key("quality.history")
SUGGESTIONS_KEY: Final = session_manager.dataset_scoped_key("quality.key_suggestions")
HISTORY_LIMIT: Final = 10

Store = MutableMapping[str, Any]


@dataclass(frozen=True)
class ReviewRecord:
    """A review decision and the evidence of the finding it was made for."""

    status: ReviewStatus
    evidence: str
    updated_at: datetime


@dataclass(frozen=True)
class ReviewState:
    """The status to show for a finding in a run."""

    status: ReviewStatus
    changed_since_review: bool = False


@dataclass(frozen=True)
class RunSummary:
    """A run in the session history: what was checked and the outcome, without data."""

    run_id: str
    identity: SourceIdentity
    started_at: datetime
    score: str | None
    coverage: str
    finding_count: int


def current_identity(store: Store, source: DatasetSource) -> SourceIdentity:
    selected = dataset_manager.get_source(store, source)
    return SourceIdentity(selected.dataset_id, selected.source, selected.version)


def run_checks(store: Store, source: DatasetSource, config: QualityConfig, **options) -> QualityRun:
    """Run the selected checks on the source's current version and store the run.

    Raises ``QualityConfigError`` for invalid settings; nothing is stored then.
    """
    selected = dataset_manager.get_source(store, source)
    identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
    run = run_quality_checks(selected.data, config, identity, **options)
    store.setdefault(RUNS_KEY, {})[selected.source] = run
    history = store.setdefault(HISTORY_KEY, {})
    summary = RunSummary(
        run.run_id,
        identity,
        run.started_at,
        run.score.display,
        run.score.coverage,
        run.finding_count,
    )
    history[selected.source] = ((summary,) + history.get(selected.source, ()))[:HISTORY_LIMIT]
    return run


def get_run(store: Store, source: DatasetSource) -> QualityRun | None:
    return store.get(RUNS_KEY, {}).get(DatasetSource(source))


def history(store: Store, source: DatasetSource) -> tuple[RunSummary, ...]:
    """Summaries of this session's runs on the source, most recent first."""
    return store.get(HISTORY_KEY, {}).get(DatasetSource(source), ())


def freshness(store: Store, run: QualityRun) -> Freshness:
    """Current while the source still has the dataset and version the run used."""
    try:
        current = current_identity(store, run.identity.source)
    except NoActiveDatasetError:
        return Freshness.OUTDATED
    return Freshness.CURRENT if current == run.identity else Freshness.OUTDATED


def review_states(store: Store, run: QualityRun) -> list[ReviewState]:
    """The status to show for each finding of the run, in run order."""
    records = store.get(REVIEWS_KEY, {}).get(run.identity.source, {})
    states = []
    for tracked in run.findings:
        record = records.get(tracked.finding_id)
        if record is None or tracked.ambiguous:
            states.append(ReviewState(ReviewStatus.OPEN))
        elif record.evidence == tracked.evidence:
            states.append(ReviewState(record.status))
        else:
            states.append(ReviewState(ReviewStatus.OPEN, changed_since_review=True))
    return states


def set_review_status(
    store: Store, run: QualityRun, finding_ids: Iterable[str], status: ReviewStatus
) -> int:
    """Set the status of the given findings of the source's current run.

    Returns how many findings changed. Refused (``OutdatedResultsError``) when the run
    is Outdated or is no longer the source's latest run. Ambiguous findings and IDs not
    in the run are skipped. Setting Open removes the stored decision.
    """
    status = ReviewStatus(status)
    latest = get_run(store, run.identity.source)
    if latest is None or latest.run_id != run.run_id or freshness(store, run) is Freshness.OUTDATED:
        raise OutdatedResultsError(
            "These results are outdated, so their findings cannot be reviewed. Run the "
            "checks again for the current data."
        )
    wanted = set(finding_ids)
    records = store.setdefault(REVIEWS_KEY, {}).setdefault(run.identity.source, {})
    now = datetime.now(UTC)
    changed = 0
    for tracked in run.findings:
        if tracked.finding_id not in wanted or tracked.ambiguous:
            continue
        if status is ReviewStatus.OPEN:
            changed += records.pop(tracked.finding_id, None) is not None
        else:
            records[tracked.finding_id] = ReviewRecord(status, tracked.evidence, now)
            changed += 1
    return changed


def key_column_suggestions(store: Store, source: DatasetSource) -> tuple[KeyColumnSuggestion, ...]:
    """Suggested key columns for the source's current version (computed once per version)."""
    selected = dataset_manager.get_source(store, source)
    identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
    cache = store.setdefault(SUGGESTIONS_KEY, {})
    entry = cache.get(selected.source)
    if entry is None or entry[0] != identity:
        entry = cache[selected.source] = (identity, suggest_key_columns(selected.data))
    return entry[1]


__all__ = [
    "QualityConfigError",
    "ReviewRecord",
    "ReviewState",
    "RunSummary",
    "current_identity",
    "freshness",
    "get_run",
    "history",
    "key_column_suggestions",
    "review_states",
    "run_checks",
    "set_review_status",
]
