"""Duplicate Rows check, with optional key duplicates.

Exact duplicate rows use the same semantics as Profiling (``DataFrame.duplicated``):
every column must be equal, and missing values compare equal to each other. Rows are
grouped with an exact ``groupby`` over the duplicated rows only, so grouping never
relies on hashes that could collide. One Issue finding per group lists the first
occurrence and the rows that repeat it.

Score: relevant units are all rows; affected units are the rows that repeat an earlier
identical row (the rows that removing duplicates would delete, keeping the first). The
check needs at least two rows.

Key duplicates (optional, off unless key columns are given): rows whose values in the
chosen key columns repeat, although other columns may differ. One Review finding per
repeated key. Rows with a missing key value cannot be compared and are reported in one
Review finding. A repeated key whose rows are all identical is fully explained by exact
duplicate rows and is not reported again. Key duplicates never change the score.
"""

from collections.abc import Sequence
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import SemanticType
from core.common.exceptions import QualityConfigError
from core.common.quality_types import (
    CheckId,
    CheckResult,
    Finding,
    FindingScope,
    KeyColumnSuggestion,
    ScoringUnit,
    Severity,
)
from core.profiling.semantic_types import (
    IDENTIFIER_DISTINCT_SHARE,
    MIN_VALUES,
    identifier_name_hint,
    infer_semantic_type,
)
from core.quality._shared import PHASE_4_NOTE, column_names, not_applicable, outcome, plural

KEY_VALUE_LIMIT: Final = 40


def check_duplicate_rows(data: pd.DataFrame, *, key_columns: Sequence[str] = ()) -> CheckResult:
    """Exact duplicate rows (Issue), plus repeated keys (Review) when key columns are given."""
    names = column_names(data)
    keys = validate_key_columns(names, key_columns)
    if not names:
        return not_applicable(
            CheckId.DUPLICATE_ROWS, ScoringUnit.ROW, "The dataset has no columns."
        )
    if len(data) < 2:
        return not_applicable(
            CheckId.DUPLICATE_ROWS, ScoringUnit.ROW, "Duplicates need at least two rows."
        )

    findings, repeated = duplicate_row_groups(data)
    limitations: list[str] = []
    if keys:
        key_findings, notes = key_duplicates(data, keys)
        findings.extend(key_findings)
        limitations.extend(notes)
    return CheckResult(
        check=CheckId.DUPLICATE_ROWS,
        outcome=outcome(findings),
        findings=tuple(findings),
        unit=ScoringUnit.ROW,
        relevant_units=len(data),
        affected_units=repeated,
        scored=True,
        columns_checked=tuple(names),
        limitations=tuple(limitations),
    )


def duplicate_row_groups(data: pd.DataFrame) -> tuple[list[Finding], int]:
    """One finding per group of identical rows, and the number of repeated rows."""
    involved = np.flatnonzero(data.duplicated(keep=False).to_numpy())
    if len(involved) == 0:
        return [], 0
    labels = _group_labels(data.iloc[involved])
    findings = []
    repeated = 0
    for label in pd.unique(labels):  # in order of first occurrence
        rows = involved[labels == label]
        first, copies = int(rows[0]), [int(row) for row in rows[1:]]
        repeated += len(copies)
        findings.append(
            Finding(
                check=CheckId.DUPLICATE_ROWS,
                kind="duplicate_rows",
                severity=Severity.ISSUE,
                scope=FindingScope.ROWS,
                columns=(),
                key=(),  # identified by row content (Step 6), never by position
                title=(
                    f"Row {first + 1:,} is repeated {plural(len(copies), 'time')} "
                    f"({len(rows):,} identical rows)"
                ),
                explanation=(
                    "These rows have the same value in every column. Keeping the first "
                    f"occurrence, {plural(len(copies), 'row')} would be removed."
                ),
                recommendation=f"Remove the repeated rows, keeping the first. {PHASE_4_NOTE}",
                row_positions=rows,
                cell_count=0,
                details={
                    "first_row": first,
                    "repeated_rows": tuple(copies),
                    "group_size": len(rows),
                },
            )
        )
    return findings, repeated


def key_duplicates(data: pd.DataFrame, keys: Sequence[str]) -> tuple[list[Finding], list[str]]:
    """Review findings for repeated key values, and notes about what was not reported."""
    names = column_names(data)
    positions = [names.index(key) for key in keys]
    key_frame = data.iloc[:, positions]
    has_missing = key_frame.isna().any(axis=1).to_numpy()
    findings: list[Finding] = []
    notes: list[str] = []
    if has_missing.any():
        findings.append(_missing_key_finding(keys, np.flatnonzero(has_missing)))

    complete = np.flatnonzero(~has_missing)
    candidates = (
        complete[key_frame.iloc[complete].duplicated(keep=False).to_numpy()]
        if len(complete)
        else complete
    )
    if len(candidates) == 0:
        return findings, notes
    # Group numbers follow first occurrence. Counting distinct full rows per key group
    # (exact grouping again) tells which repeats are fully explained by identical rows.
    labels = _group_labels(key_frame.iloc[candidates])
    distinct = pd.Series(_group_labels(data.iloc[candidates])).groupby(labels).nunique()
    order = np.argsort(labels, kind="stable")
    groups = np.split(candidates[order], np.flatnonzero(np.diff(labels[order])) + 1)
    first_rows = [int(rows[0]) for rows in groups]
    key_values = key_frame.iloc[first_rows].itertuples(index=False, name=None)
    explained = 0
    for label, (rows, values) in enumerate(zip(groups, key_values, strict=True)):
        distinct_rows = int(distinct.iloc[label])
        if distinct_rows == 1:  # the rows are identical: an exact duplicate, reported above
            explained += 1
            continue
        findings.append(_repeated_key_finding(keys, tuple(values), rows, distinct_rows))
    if explained:
        notes.append(
            f"{plural(explained, 'repeated key')} {'is' if explained == 1 else 'are'} fully "
            "explained by identical rows and reported as exact duplicates only."
        )
    return findings, notes


def suggest_key_columns(data: pd.DataFrame) -> tuple[KeyColumnSuggestion, ...]:
    """Columns that may identify records, in column order.

    Suggested: columns Profiling classifies as Likely Identifier, and columns named like
    identifiers (``identifier_name_hint``) whose non-missing values are at least 95%
    distinct. Any column can still be chosen as a key.
    """
    suggestions = []
    for index, name in enumerate(column_names(data)):
        series = data.iloc[:, index]
        present = int(series.notna().sum())
        if present == 0:
            continue
        share = series.nunique(dropna=True) / present
        inference = infer_semantic_type(series)
        if inference.semantic_type is SemanticType.IDENTIFIER:
            reason = "Looks like an identifier: " + "; ".join(inference.identifier_signals) + "."
        elif (
            identifier_name_hint(name)
            and present >= MIN_VALUES
            and share >= IDENTIFIER_DISTINCT_SHARE
        ):
            reason = (
                f'The name contains "{identifier_name_hint(name)}" and {share:.0%} of values '
                "are distinct."
            )
        else:
            continue
        suggestions.append(KeyColumnSuggestion(name, reason, 100 * share))
    return tuple(suggestions)


# --- Helpers -------------------------------------------------------------------------


def validate_key_columns(names: list[str], key_columns: Sequence[str]) -> tuple[str, ...]:
    keys = tuple(str(key) for key in key_columns)
    unknown = [key for key in keys if key not in names]
    if unknown:
        raise QualityConfigError(f'The dataset has no column named "{unknown[0]}".')
    if len(set(keys)) != len(keys):
        raise QualityConfigError("Each key column can be chosen only once.")
    return keys


def _group_labels(frame: pd.DataFrame) -> np.ndarray:
    """Exact group numbers for equal rows (missing values equal), by first occurrence."""
    relabelled = frame.set_axis(range(frame.shape[1]), axis=1).reset_index(drop=True)
    grouped = relabelled.groupby(list(relabelled.columns), dropna=False, sort=False)
    return grouped.ngroup().to_numpy()


def _key_text(keys: Sequence[str], values: Sequence[object]) -> str:
    parts = [f"{key} = {_short(value)}" for key, value in zip(keys, values, strict=True)]
    return ", ".join(parts)


def _short(value: object) -> str:
    text = str(value)
    return f'"{text if len(text) <= KEY_VALUE_LIMIT else text[: KEY_VALUE_LIMIT - 1] + "…"}"'


def _repeated_key_finding(
    keys: Sequence[str], values: tuple, rows: np.ndarray, distinct_rows: int
) -> Finding:
    return Finding(
        check=CheckId.DUPLICATE_ROWS,
        kind="repeated_key",
        severity=Severity.REVIEW,
        scope=FindingScope.ROWS,
        columns=tuple(keys),
        key=(*keys, *(repr(value) for value in values)),
        title=f"{_key_text(keys, values)} appears in {len(rows):,} rows",
        explanation=(
            f"The key repeats in {len(rows):,} rows that differ in other columns "
            f"({distinct_rows:,} distinct rows). Keys may legitimately repeat, for "
            "example several orders for one customer; check whether these are the "
            "same record."
        ),
        recommendation=None,
        row_positions=rows,
        cell_count=0,
        details={"key_values": values, "distinct_rows": distinct_rows},
    )


def _missing_key_finding(keys: Sequence[str], rows: np.ndarray) -> Finding:
    names = ", ".join(keys)
    return Finding(
        check=CheckId.DUPLICATE_ROWS,
        kind="missing_key",
        severity=Severity.REVIEW,
        scope=FindingScope.ROWS,
        columns=tuple(keys),
        key=tuple(keys),
        title=f"{plural(len(rows), 'row')} without a complete key ({names})",
        explanation=(
            "These rows have a missing value in a key column, so they cannot be compared "
            "for repeated keys."
        ),
        recommendation=None,
        row_positions=rows,
        cell_count=0,
        details={},
    )
