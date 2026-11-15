"""Empty Columns and Missing Values checks.

Empty Columns: a column is completely empty when every value is actually missing
(pandas ``isna``). Blank text such as ``"  "`` is a value, so a column of blank text is
not empty. One Issue finding per empty column; the unit is the column.

Missing Values:

- Actual missing cells (``isna``) are Issue findings, one per column.
- Suspected missing markers (``QUALITY_MISSING_MARKERS``, for example ``N/A``, ``NULL``,
  ``unknown``, compared after trimming and ignoring case) are Review findings, one per
  column and marker as written. They stay text and do not count as missing.
- Blank text (empty or whitespace-only) is a Review finding, one per column.
- Score: relevant units are the cells of columns that are not completely empty;
  affected units are the actual missing cells in those columns. Empty columns are
  counted by Empty Columns only.

Neither check changes the data.
"""

import numpy as np
import pandas as pd

from core.common.quality_types import (
    CheckId,
    CheckResult,
    Finding,
    FindingScope,
    ScoringUnit,
    Severity,
    SkippedColumn,
)
from core.quality._shared import (
    PHASE_4_NOTE,
    column_names,
    empty_column_positions,
    marker_and_blank_masks,
    not_applicable,
    outcome,
    plural,
    quote,
)


def check_empty_columns(data: pd.DataFrame) -> CheckResult:
    """One Issue finding per column without any non-missing value."""
    names = column_names(data)
    if not names or len(data) == 0:
        reason = "The dataset has no columns." if not names else "The dataset has no rows."
        return not_applicable(CheckId.EMPTY_COLUMNS, ScoringUnit.COLUMN, reason)
    empty = empty_column_positions(data)
    findings = tuple(
        Finding(
            check=CheckId.EMPTY_COLUMNS,
            kind="empty_column",
            severity=Severity.ISSUE,
            scope=FindingScope.COLUMN,
            columns=(names[index],),
            key=(names[index],),
            title=f"{names[index]}: the column is completely empty",
            explanation=(
                f"All {len(data):,} values are missing, so the column holds no information."
            ),
            recommendation=f"Consider removing the column. {PHASE_4_NOTE}",
            row_positions=np.empty(0, dtype=np.int64),
            cell_count=0,
            details={},
        )
        for index in empty
    )
    return CheckResult(
        check=CheckId.EMPTY_COLUMNS,
        outcome=outcome(findings),
        findings=findings,
        unit=ScoringUnit.COLUMN,
        relevant_units=len(names),
        affected_units=len(empty),
        scored=True,
        columns_checked=tuple(names),
    )


def check_missing_values(data: pd.DataFrame) -> CheckResult:
    """Actual missing cells (Issue), suspected markers and blank text (Review)."""
    names = column_names(data)
    if not names or len(data) == 0:
        reason = "The dataset has no columns." if not names else "The dataset has no rows."
        return not_applicable(CheckId.MISSING_VALUES, ScoringUnit.CELL, reason)
    empty = set(empty_column_positions(data))
    skipped = tuple(
        SkippedColumn(names[index], "Completely empty: counted by Empty Columns.")
        for index in sorted(empty)
    )
    checked = [index for index in range(len(names)) if index not in empty]
    if not checked:
        return not_applicable(
            CheckId.MISSING_VALUES,
            ScoringUnit.CELL,
            "Every column is completely empty; see Empty Columns.",
            skipped=skipped,
        )

    findings: list[Finding] = []
    affected = 0
    for index in checked:
        name, series = names[index], data.iloc[:, index]
        missing = series.isna().to_numpy()
        affected += int(missing.sum())
        if missing.any():
            findings.append(_missing_finding(name, missing, len(data)))
        marker, blank = marker_and_blank_masks(series)
        findings.extend(_marker_findings(name, series, marker))
        if blank.any():
            findings.append(_blank_finding(name, blank))

    return CheckResult(
        check=CheckId.MISSING_VALUES,
        outcome=outcome(findings),
        findings=tuple(findings),
        unit=ScoringUnit.CELL,
        relevant_units=len(checked) * len(data),
        affected_units=affected,
        scored=True,
        columns_checked=tuple(names[index] for index in checked),
        columns_skipped=skipped,
    )


def _missing_finding(name: str, missing: np.ndarray, rows: int) -> Finding:
    count = int(missing.sum())
    return Finding(
        check=CheckId.MISSING_VALUES,
        kind="missing_cells",
        severity=Severity.ISSUE,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: {plural(count, 'missing cell')}",
        explanation=(
            f"{plural(count, 'cell')} of {rows:,} {'has' if count == 1 else 'have'} no value."
        ),
        recommendation=f"Decide whether to fill, keep, or drop them. {PHASE_4_NOTE}",
        row_positions=np.flatnonzero(missing),
        cell_count=count,
        details={},
    )


def _marker_findings(name: str, series: pd.Series, marker: np.ndarray) -> list[Finding]:
    if not marker.any():
        return []
    positions = np.flatnonzero(marker)
    written = series.iloc[positions].astype(str).to_numpy()
    findings = []
    for value in sorted(set(written)):
        rows = positions[written == value]
        findings.append(
            Finding(
                check=CheckId.MISSING_VALUES,
                kind="suspected_marker",
                severity=Severity.REVIEW,
                scope=FindingScope.CELLS,
                columns=(name,),
                key=(name, value),
                title=f"{name}: {plural(len(rows), 'cell')} {quote(value)}",
                explanation=(
                    f"The text {quote(value)} is often used to mean that a value is missing. "
                    "It is kept as text and is not counted as a missing cell."
                ),
                recommendation=(
                    f"If it means 'no value', replace it with a missing value. {PHASE_4_NOTE}"
                ),
                row_positions=rows,
                cell_count=len(rows),
                details={"marker": value},
            )
        )
    return findings


def _blank_finding(name: str, blank: np.ndarray) -> Finding:
    count = int(blank.sum())
    return Finding(
        check=CheckId.MISSING_VALUES,
        kind="blank_text",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: {plural(count, 'cell')} with blank text",
        explanation=(
            "These cells contain only spaces, or empty text. They are values, not missing "
            "cells, but they carry no information."
        ),
        recommendation=f"If they mean 'no value', replace them with missing values. {PHASE_4_NOTE}",
        row_positions=np.flatnonzero(blank),
        cell_count=count,
    )
