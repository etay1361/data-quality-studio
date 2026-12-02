"""Run the selected automatic checks on one source version (PRODUCT_SPEC.md, section 6).

``run_quality_checks`` validates the settings, runs each selected check in the fixed
check order, and isolates failures: an unexpected error in one check marks that check
Failed (never Passed, never scored) and the other checks still run. Invalid settings,
such as an unknown key column, raise ``QualityConfigError`` before anything runs.

The result is a ``QualityRun`` with the Quality Score, every finding with its identity
(``core.quality.identity``), and one findings table for the Issue Explorer. The data is
only read; nothing is changed.
"""

import logging
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Final

import pandas as pd

from core.common.diagnostics import log_failure
from core.common.exceptions import QualityConfigError
from core.common.quality_types import (
    CheckId,
    CheckResult,
    QualityConfig,
    QualityRun,
    SourceIdentity,
    TrackedFinding,
)
from core.quality.automatic_checks import CHECK_FUNCTIONS, SCORING_UNITS
from core.quality.duplicates import validate_key_columns
from core.quality.identity import track_findings
from core.quality.scoring import quality_score
from core.quality.text_matching import MAX_COMPARISONS

FAILED_MESSAGE: Final = (
    "The check could not complete because of an unexpected error. Its results are not "
    "shown or scored; the other checks are not affected."
)
COLUMN_SEPARATOR: Final = ""  # exact column filtering, even for names with commas
TABLE_COLUMNS: Final = (
    "finding_id",
    "check_id",
    "check",
    "severity",
    "kind",
    "columns",
    "column_keys",
    "title",
    "rows",
    "cells",
    "search",
)

logger = logging.getLogger(__name__)


def run_quality_checks(
    data: pd.DataFrame,
    config: QualityConfig,
    identity: SourceIdentity,
    *,
    fuzzy_comparison_limit: int = MAX_COMPARISONS,
    check_functions: Mapping[CheckId, Callable] | None = None,
) -> QualityRun:
    """Run the checks selected in ``config`` and return the complete run."""
    if not config.checks:
        raise QualityConfigError("Select at least one check to run.")
    if config.key_columns:
        validate_key_columns([str(name) for name in data.columns], config.key_columns)
    functions = CHECK_FUNCTIONS if check_functions is None else check_functions

    started_at = datetime.now(UTC)
    start = time.perf_counter()
    analysis: dict = {}  # each text column is classified once per run (shared below)
    results = tuple(
        _run_one(check, functions[check], data, config, fuzzy_comparison_limit, analysis)
        for check in CheckId
        if check in config.checks
    )
    findings = track_findings((f for result in results for f in result.findings), data)
    return QualityRun(
        run_id=uuid.uuid4().hex,
        identity=identity,
        config=config,
        results=results,
        score=quality_score(results, selected=config.checks),
        findings=findings,
        table=findings_table(findings),
        started_at=started_at,
        duration_s=time.perf_counter() - start,
        row_count=len(data),
        column_count=data.shape[1],
    )


def _run_one(
    check: CheckId,
    function: Callable,
    data: pd.DataFrame,
    config: QualityConfig,
    fuzzy_limit: int,
    analysis: dict,
) -> CheckResult:
    try:
        if check is CheckId.DUPLICATE_ROWS:
            return function(data, key_columns=config.key_columns)
        if check is CheckId.INCONSISTENT_TEXT:
            return function(data, fuzzy_comparison_limit=fuzzy_limit, analysis=analysis)
        if check in (CheckId.MIXED_TYPES, CheckId.OUTLIERS):
            return function(data, analysis=analysis)
        return function(data)
    except Exception as error:  # isolate the failure; never log cell values
        log_failure(logger, "Quality check %s failed", check.value, error=error)
        return CheckResult.failed(check, SCORING_UNITS[check], FAILED_MESSAGE)


def findings_table(findings: tuple[TrackedFinding, ...]) -> pd.DataFrame:
    """One row per finding, in run order, with a lower-case text for search.

    It holds descriptions and counts only, never cell data, so it stays small even for
    tens of thousands of findings.
    """
    rows = []
    for tracked in findings:
        finding = tracked.finding
        columns = ", ".join(finding.columns)
        rows.append(
            (
                tracked.finding_id,
                finding.check.value,
                finding.check.label,
                finding.severity.value,
                finding.kind,
                columns,
                COLUMN_SEPARATOR + COLUMN_SEPARATOR.join(finding.columns) + COLUMN_SEPARATOR,
                finding.title,
                finding.row_count,
                finding.cell_count,
                " ".join((finding.title, columns, finding.check.label, finding.kind)).casefold(),
            )
        )
    return pd.DataFrame(rows, columns=list(TABLE_COLUMNS))
