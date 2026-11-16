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

Custom quality rules (PRODUCT_SPEC.md, section 6) are managed in their own section below
and never touch automatic runs, the score, findings, or review statuses:

- Rule definitions are shared by Original and Cleaned and kept in creation order. They
  survive cleaning version changes; only a dataset replacement clears them. A rule keeps
  its ID for life; editing its definition increases its revision. Enabling or disabling
  is management only and changes neither the revision nor any result.
- Rules run only when asked: one rule explicitly (even a disabled one), or all enabled
  rules. Results are kept per source, as the latest result of each rule, together with
  the run time, which is stored beside the deterministic engine result.
- A result is Outdated when the source's dataset or version has changed since the run,
  or the rule was edited since. Validity is always judged on the selected source's
  current data, and a rule is never redirected to another column.
"""

import uuid
from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

from core.common.data_types import ColumnKind, DatasetSource
from core.common.exceptions import (
    NoActiveDatasetError,
    OutdatedResultsError,
    QualityConfigError,
    RuleDefinitionError,
    RuleNotFoundError,
)
from core.common.quality_types import (
    Freshness,
    KeyColumnSuggestion,
    QualityConfig,
    QualityRun,
    ReviewStatus,
    SourceIdentity,
)
from core.common.rule_types import QualityRule, RuleParams, RuleResult, RuleType, RuleValidity
from core.ingestion.schema_detection import detect_column_kind
from core.quality import custom_rules
from core.quality.duplicates import suggest_key_columns
from core.quality.rule_validation import column_compatibility
from core.quality.runner import run_quality_checks
from state import dataset_manager, session_manager

RUNS_KEY: Final = session_manager.dataset_scoped_key("quality.runs")
REVIEWS_KEY: Final = session_manager.dataset_scoped_key("quality.reviews")
HISTORY_KEY: Final = session_manager.dataset_scoped_key("quality.history")
SUGGESTIONS_KEY: Final = session_manager.dataset_scoped_key("quality.key_suggestions")
RULES_KEY: Final = session_manager.dataset_scoped_key("quality.rules")
RULE_RUNS_KEY: Final = session_manager.dataset_scoped_key("quality.rule_runs")
RULE_COLUMNS_KEY: Final = session_manager.dataset_scoped_key("quality.rule_columns")
RULE_VALIDITY_KEY: Final = session_manager.dataset_scoped_key("quality.rule_validity")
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


# --- Custom rules --------------------------------------------------------------------


@dataclass(frozen=True)
class RuleRun:
    """The latest evaluation of a rule on a source: the engine result and when it ran.

    ``result`` is deterministic and records the rule revision and the source, dataset,
    and version evaluated; ``run_at`` is kept beside it, never inside it.
    """

    result: RuleResult
    run_at: datetime


class RuleOutdatedReason(StrEnum):
    DATA_CHANGED = "The data has changed since this rule was run."
    RULE_CHANGED = "The rule was edited since it was run."


@dataclass(frozen=True)
class RuleFreshness:
    freshness: Freshness
    reason: RuleOutdatedReason | None = None


def list_rules(store: Store) -> tuple[QualityRule, ...]:
    """Saved rules in creation order."""
    return store.get(RULES_KEY, ())


def get_rule(store: Store, rule_id: str) -> QualityRule:
    """The saved rule with this ID; ``RuleNotFoundError`` if there is none."""
    for rule in list_rules(store):
        if rule.rule_id == rule_id:
            return rule
    raise RuleNotFoundError("This rule no longer exists. It may have been deleted.")


def create_rule(
    store: Store,
    rule_type: RuleType,
    column: str,
    params: RuleParams,
    *,
    name: str | None = None,
    enabled: bool = True,
) -> QualityRule:
    """Save a new rule (revision 1) at the end of the list, without running it.

    Raises ``RuleDefinitionError`` for unusable settings or a name already in use, and
    ``NoActiveDatasetError`` without an active dataset; nothing is saved then.
    """
    if dataset_manager.get_metadata(store) is None:
        raise NoActiveDatasetError("No dataset is active. Import a dataset first.")
    rule = QualityRule(
        uuid.uuid4().hex, 1, rule_type, column, params, enabled=enabled, name=_clean_name(name)
    )
    _check_definition(store, rule)
    store[RULES_KEY] = (*list_rules(store), rule)
    return rule


def update_rule(
    store: Store,
    rule_id: str,
    rule_type: RuleType,
    column: str,
    params: RuleParams,
    *,
    name: str | None = None,
) -> QualityRule:
    """Replace a rule's definition, keeping its ID, position, and enabled setting.

    The revision increases only when the definition changes, which makes results of the
    earlier revision Outdated. Nothing is run. Raises like ``create_rule``.
    """
    current = get_rule(store, rule_id)
    edited = QualityRule(
        rule_id,
        current.revision,
        rule_type,
        column,
        params,
        enabled=current.enabled,
        name=_clean_name(name),
    )
    if edited == current:
        return current
    edited = replace(edited, revision=current.revision + 1)
    _check_definition(store, edited)
    _replace_rule(store, edited)
    return edited


def set_rule_enabled(store: Store, rule_id: str, enabled: bool) -> QualityRule:
    """Enable or disable a rule. Its revision and results stay as they are."""
    rule = get_rule(store, rule_id)
    if rule.enabled is not bool(enabled):
        rule = replace(rule, enabled=bool(enabled))
        _replace_rule(store, rule)
    return rule


def delete_rule(store: Store, rule_id: str) -> None:
    """Delete a rule and its results on both sources."""
    get_rule(store, rule_id)
    store[RULES_KEY] = tuple(rule for rule in list_rules(store) if rule.rule_id != rule_id)
    for runs in store.get(RULE_RUNS_KEY, {}).values():
        runs.pop(rule_id, None)


@dataclass(frozen=True)
class RuleColumns:
    """Columns of a source version for the rule builder: stored kinds and, per rule type,
    the columns a rule of that type may target."""

    identity: SourceIdentity
    kinds: dict[str, ColumnKind]
    compatible: dict[RuleType, tuple[str, ...]]


def rule_columns(store: Store, source: DatasetSource) -> RuleColumns:
    """Column information for the source's current version, computed once per version."""
    selected = dataset_manager.get_source(store, source)
    identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
    cache = store.setdefault(RULE_COLUMNS_KEY, {})
    cached = cache.get(selected.source)
    if cached is None or cached.identity != identity:
        data = selected.data
        kinds = {
            str(name): detect_column_kind(data.iloc[:, position])
            for position, name in enumerate(data.columns)
        }
        cached = cache[selected.source] = RuleColumns(identity, kinds, column_compatibility(data))
    return cached


def rule_validity(store: Store, rule: QualityRule, source: DatasetSource) -> RuleValidity:
    """Whether the rule can be evaluated on the selected source's current data.

    Cached per rule revision and source version, so showing the rule list does not
    re-infer column types on every page rerun. Entries that can never be used again
    (an older version of a source, a rule's earlier revision, a deleted rule) are pruned
    whenever a new entry is added, so the cache holds at most one entry per saved rule
    and source, however many Cleaned versions cleaning creates.
    """
    selected = dataset_manager.get_source(store, source)
    key = (
        rule.rule_id,
        rule.revision,
        SourceIdentity(selected.dataset_id, selected.source, selected.version),
    )
    cache = store.setdefault(RULE_VALIDITY_KEY, {})
    if key not in cache:
        _prune_rule_validity(store, cache)
        cache[key] = custom_rules.rule_validity(rule, selected.data)
    return cache[key]


def _prune_rule_validity(store: Store, cache: dict) -> None:
    current = {current_identity(store, source) for source in DatasetSource}
    saved = {(rule.rule_id, rule.revision) for rule in list_rules(store)}
    for stale in [key for key in cache if key[2] not in current or key[:2] not in saved]:
        del cache[stale]


def run_rule(store: Store, rule_id: str, source: DatasetSource) -> RuleRun:
    """Run one rule on the source's current version, even when it is disabled."""
    return _run(store, (get_rule(store, rule_id),), source)[0]


def run_enabled_rules(store: Store, source: DatasetSource) -> tuple[RuleRun, ...]:
    """Run every enabled rule on the source's current version, in list order.

    Disabled rules are skipped and keep their earlier results, if any.
    """
    return _run(store, tuple(rule for rule in list_rules(store) if rule.enabled), source)


def get_rule_run(store: Store, rule_id: str, source: DatasetSource) -> RuleRun | None:
    """The latest result of the rule on the source, or None if it has not run there."""
    return store.get(RULE_RUNS_KEY, {}).get(DatasetSource(source), {}).get(rule_id)


def rule_freshness(store: Store, run: RuleRun) -> RuleFreshness:
    """Current only while the source's data and the rule's revision are unchanged."""
    try:
        current = current_identity(store, run.result.identity.source)
    except NoActiveDatasetError:
        return RuleFreshness(Freshness.OUTDATED, RuleOutdatedReason.DATA_CHANGED)
    if current != run.result.identity:
        return RuleFreshness(Freshness.OUTDATED, RuleOutdatedReason.DATA_CHANGED)
    try:
        revision = get_rule(store, run.result.rule_id).revision
    except RuleNotFoundError:
        revision = None
    if revision != run.result.revision:
        return RuleFreshness(Freshness.OUTDATED, RuleOutdatedReason.RULE_CHANGED)
    return RuleFreshness(Freshness.CURRENT)


def _run(
    store: Store, rules: tuple[QualityRule, ...], source: DatasetSource
) -> tuple[RuleRun, ...]:
    selected = dataset_manager.get_source(store, source)
    identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
    results = custom_rules.evaluate_rules(rules, selected.data, identity, enabled_only=False)
    run_at = datetime.now(UTC)
    runs = tuple(RuleRun(result, run_at) for result in results)
    stored = store.setdefault(RULE_RUNS_KEY, {}).setdefault(selected.source, {})
    for run in runs:
        stored[run.result.rule_id] = run
    return runs


def _check_definition(store: Store, rule: QualityRule) -> None:
    custom_rules.validate_rule(rule)
    label = rule.label.casefold()
    for other in list_rules(store):
        if other.rule_id != rule.rule_id and other.label.casefold() == label:
            raise RuleDefinitionError(
                (f'A rule named "{other.label}" already exists. Choose a different name.',)
            )


def _replace_rule(store: Store, rule: QualityRule) -> None:
    store[RULES_KEY] = tuple(
        rule if existing.rule_id == rule.rule_id else existing for existing in list_rules(store)
    )


def _clean_name(name: str | None) -> str | None:
    return (name or "").strip() or None


__all__ = [
    "QualityConfigError",
    "ReviewRecord",
    "RuleColumns",
    "RuleFreshness",
    "RuleOutdatedReason",
    "RuleRun",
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
    "create_rule",
    "delete_rule",
    "get_rule",
    "get_rule_run",
    "list_rules",
    "rule_columns",
    "rule_freshness",
    "rule_validity",
    "run_enabled_rules",
    "run_rule",
    "set_rule_enabled",
    "update_rule",
]
