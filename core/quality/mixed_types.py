"""Mixed Types check: values that do not fit their column's type.

Storage type and meaning are different things. A column stored as text may hold
identifiers, numbers kept as text on purpose (for example to keep leading zeros), or
plain text, so every text column is classified with the same semantic classifier as
Profiling (``core.profiling.semantic_types``). Suspected missing markers and blank text
are left out first: they belong to Missing Values and must not count twice.

Per column:

- Stored as Integer, Decimal, Boolean, or Date/time: every value already has that type;
  listed as conforming and not measured.
- Likely Identifier: protected from numeric or date expectations; not type-checked.
- Text, or too few values: no reliable expectation; nothing is invented.
- Likely Numeric: values that are not numbers are Issue findings.
- Likely Date with one format: values that are not dates in any recognized format are
  Issue findings; valid dates in another recognizable format, and dates whose day and
  month order is ambiguous, are Review findings (they may well be correct dates).
- Likely Date with an ambiguous day/month order for the whole column, and Mixed columns
  (no type reaches 90%): one Review finding each; no type is forced.
- Text columns holding Python values of different kinds (XLSX): one Review finding.

Score: relevant units are the non-missing cells (markers and blank text excluded) of
Likely Numeric and Likely Date columns with an established format; affected units are
their mismatching cells, each counted once. Nothing is converted.
"""

from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import (
    ColumnKind,
    MismatchExample,
    MismatchReason,
    SemanticInference,
    SemanticType,
)
from core.common.quality_types import (
    CheckId,
    CheckResult,
    Finding,
    FindingScope,
    ScoringUnit,
    Severity,
    SkippedColumn,
)
from core.ingestion.schema_detection import detect_column_kind
from core.profiling.profiler import value_classes
from core.profiling.semantic_types import infer_with_mismatches
from core.quality._shared import (
    PHASE_4_NOTE,
    ColumnAnalysis,
    column_names,
    marker_and_blank_masks,
    not_applicable,
    outcome,
    plural,
)

TYPED_KINDS: Final = frozenset(
    {ColumnKind.INTEGER, ColumnKind.DECIMAL, ColumnKind.BOOLEAN, ColumnKind.DATETIME}
)
_SEVERITY: Final = {
    MismatchReason.NOT_A_NUMBER: Severity.ISSUE,
    MismatchReason.NOT_A_DATE: Severity.ISSUE,
    MismatchReason.OTHER_DATE_FORMAT: Severity.REVIEW,
    MismatchReason.AMBIGUOUS_DATE: Severity.REVIEW,
}
_KIND: Final = {
    MismatchReason.NOT_A_NUMBER: "not_a_number",
    MismatchReason.NOT_A_DATE: "not_a_date",
    MismatchReason.OTHER_DATE_FORMAT: "other_date_format",
    MismatchReason.AMBIGUOUS_DATE: "ambiguous_date",
}


def without_markers(series: pd.Series) -> pd.Series:
    """The column with suspected missing markers and blank text treated as missing.

    A new series for classification only; the dataset is not changed.
    """
    marker, blank = marker_and_blank_masks(series)
    excluded = marker | blank
    if not excluded.any():
        return series
    return series.mask(pd.Series(excluded, index=series.index))


def check_mixed_types(data: pd.DataFrame, *, analysis: ColumnAnalysis | None = None) -> CheckResult:
    """Values that do not fit their column's established or likely type.

    ``analysis`` (optional) receives each text column's classification for reuse by
    the other checks of the same run.
    """
    names = column_names(data)
    if not names or len(data) == 0:
        reason = "The dataset has no columns." if not names else "The dataset has no rows."
        return not_applicable(CheckId.MIXED_TYPES, ScoringUnit.CELL, reason)

    findings: list[Finding] = []
    checked: list[str] = []
    skipped: list[SkippedColumn] = []
    relevant = affected = 0
    for index, name in enumerate(names):
        series = data.iloc[:, index]
        if series.isna().all():
            skipped.append(SkippedColumn(name, "Completely empty: counted by Empty Columns."))
            continue
        stored = detect_column_kind(series)
        if stored in TYPED_KINDS:
            skipped.append(
                SkippedColumn(name, f"Stored as {stored.value}: every value already has this type.")
            )
            continue
        values = without_markers(series)
        if values.isna().all():
            skipped.append(
                SkippedColumn(
                    name, "Only suspected missing markers or blank text; see Missing Values."
                )
            )
            continue
        inference, mismatches = infer_with_mismatches(values, name=name)
        if analysis is not None:
            analysis[index] = (values, inference)
        reason = _skip_reason(inference)
        protected = inference.semantic_type is SemanticType.IDENTIFIER or (
            inference.insufficient_data
        )
        if reason is not None and (protected or stored is not ColumnKind.MIXED):
            skipped.append(SkippedColumn(name, reason))
            continue
        checked.append(name)
        semantic = inference.semantic_type
        if semantic is SemanticType.MIXED:
            findings.append(_no_dominant_type(name, inference, mismatches))
        elif semantic is SemanticType.DATE and inference.ambiguous_date_order:
            findings.append(_ambiguous_column(name, inference, values))
        elif inference.inferred and semantic in (SemanticType.NUMERIC, SemanticType.DATE):
            relevant += inference.evaluated
            affected += inference.mismatch_count
            findings.extend(_mismatch_findings(name, inference, mismatches))
        elif stored is ColumnKind.MIXED:
            findings.append(_mixed_value_kinds(name, series))
        else:  # defensive: every other case has a skip reason above
            checked.pop()
            skipped.append(SkippedColumn(name, reason or "No type expectation."))

    if not checked:
        return not_applicable(
            CheckId.MIXED_TYPES,
            ScoringUnit.CELL,
            "No column has a type that its values could fail.",
            skipped=tuple(skipped),
        )
    return CheckResult(
        check=CheckId.MIXED_TYPES,
        outcome=outcome(findings),
        findings=tuple(findings),
        unit=ScoringUnit.CELL,
        relevant_units=relevant,
        affected_units=affected,
        scored=relevant > 0,
        not_scored_reason=None
        if relevant > 0
        else "No column has an established type to measure against; the findings need review.",
        columns_checked=tuple(checked),
        columns_skipped=tuple(skipped),
    )


def _skip_reason(inference: SemanticInference) -> str | None:
    semantic = inference.semantic_type
    if semantic is SemanticType.IDENTIFIER:
        return "Likely Identifier: identifiers and codes are not type-checked."
    if inference.insufficient_data:
        return "Too few values to infer a type."
    if semantic is SemanticType.TEXT:
        return "Text: there is no type expectation to check."
    if semantic in (SemanticType.MIXED, SemanticType.NUMERIC, SemanticType.DATE):
        return None
    return f"{semantic.value}: not type-checked."


def _mismatch_findings(
    name: str, inference: SemanticInference, mismatches: tuple[MismatchExample, ...]
) -> list[Finding]:
    groups: dict[tuple[MismatchReason, str | None], list[MismatchExample]] = {}
    for mismatch in mismatches:
        groups.setdefault((mismatch.reason, mismatch.detail), []).append(mismatch)
    findings = []
    for (reason, detail), items in sorted(
        groups.items(), key=lambda item: (-len(item[1]), item[0][0].value, item[0][1] or "")
    ):
        findings.append(
            Finding(
                check=CheckId.MIXED_TYPES,
                kind=_KIND.get(reason, "type_mismatch"),
                severity=_SEVERITY.get(reason, Severity.REVIEW),
                scope=FindingScope.CELLS,
                columns=(name,),
                key=(name, reason.value, detail or ""),
                title=_mismatch_title(name, reason, detail, len(items)),
                explanation=_mismatch_explanation(inference, reason, detail),
                recommendation=_mismatch_recommendation(reason),
                row_positions=np.array([item.position for item in items]),
                cell_count=len(items),
                details={
                    "expected": inference.label,
                    "format": inference.date_format_label,
                    "reason": reason.value,
                    "detail": detail,
                    "examples": tuple(str(item.value) for item in items[:5]),
                },
            )
        )
    return findings


def _mismatch_title(name: str, reason: MismatchReason, detail: str | None, count: int) -> str:
    if reason is MismatchReason.NOT_A_NUMBER:
        return f"{name}: {plural(count, 'value')} {'is' if count == 1 else 'are'} not a number"
    if reason is MismatchReason.NOT_A_DATE:
        return f"{name}: {plural(count, 'value')} {'is' if count == 1 else 'are'} not a date"
    if reason is MismatchReason.OTHER_DATE_FORMAT:
        return f"{name}: {plural(count, 'date')} in another format ({detail})"
    if reason is MismatchReason.AMBIGUOUS_DATE:
        return f"{name}: {plural(count, 'date')} with an ambiguous day/month order"
    return f"{name}: {plural(count, 'value')} that do not match"


def _mismatch_explanation(
    inference: SemanticInference, reason: MismatchReason, detail: str | None
) -> str:
    share = (
        f"{inference.recognized:,} of {inference.evaluated:,} values "
        f"({inference.recognition_pct:.1f}%) are "
    )
    if inference.semantic_type is SemanticType.NUMERIC:
        share += "numbers"
    else:
        share += f"dates in the format {inference.date_format_label}"
    if reason is MismatchReason.NOT_A_NUMBER:
        return f"{share}, so the column is Likely Numeric. These values cannot be read as numbers."
    if reason is MismatchReason.NOT_A_DATE:
        return (
            f"{share}, so the column is Likely Date. These values are not dates in any "
            "recognized format."
        )
    if reason is MismatchReason.OTHER_DATE_FORMAT:
        return (
            f"{share}. These are valid dates written as {detail}: probably correct, but "
            "inconsistent with the rest of the column."
        )
    return (
        f"{share}. These dates read as valid dates both as DD/MM/YYYY and as MM/DD/YYYY, "
        "so which day and month they mean needs your interpretation."
    )


def _mismatch_recommendation(reason: MismatchReason) -> str:
    if reason is MismatchReason.NOT_A_NUMBER:
        return f"Correct or remove these values before converting the column. {PHASE_4_NOTE}"
    if reason is MismatchReason.NOT_A_DATE:
        return f"Correct or remove these values before converting the column. {PHASE_4_NOTE}"
    if reason is MismatchReason.OTHER_DATE_FORMAT:
        return f"Convert them using their own format. {PHASE_4_NOTE}"
    return f"Decide which order these dates use before converting them. {PHASE_4_NOTE}"


def _no_dominant_type(
    name: str, inference: SemanticInference, mismatches: tuple[MismatchExample, ...]
) -> Finding:
    reference = "numbers" if inference.reference_type is SemanticType.NUMERIC else "dates"
    return Finding(
        check=CheckId.MIXED_TYPES,
        kind="no_dominant_type",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: no dominant type ({inference.recognition_pct:.0f}% {reference})",
        explanation=(
            f"{inference.recognized:,} of {inference.evaluated:,} values are {reference}; "
            "the rest are not. No type reaches 90%, so the column's intended type is "
            f"unclear. Listed: the values that are not {reference} ({len(mismatches):,})."
        ),
        recommendation=f"Decide what the column should contain. {PHASE_4_NOTE}",
        row_positions=np.array([item.position for item in mismatches]),
        cell_count=len(mismatches),
        details={
            "reference": reference,
            "recognized": inference.recognized,
            "evaluated": inference.evaluated,
        },
    )


def _ambiguous_column(name: str, inference: SemanticInference, values: pd.Series) -> Finding:
    rows = np.flatnonzero(values.notna().to_numpy())
    return Finding(
        check=CheckId.MIXED_TYPES,
        kind="ambiguous_date_order",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: dates with an undetermined day/month order",
        explanation=(
            f"{inference.recognized:,} of {inference.evaluated:,} values are dates written "
            "as DD/MM/YYYY or MM/DD/YYYY, and every day is 12 or less, so the order cannot "
            "be determined from the values."
        ),
        recommendation=f"Choose the day/month order when converting. {PHASE_4_NOTE}",
        row_positions=rows,
        cell_count=len(rows),
        details={"recognized": inference.recognized, "evaluated": inference.evaluated},
    )


def _mixed_value_kinds(name: str, series: pd.Series) -> Finding:
    kinds = value_classes(series)
    summary = ", ".join(f"{item.count:,} {item.value}" for item in kinds)
    rows = np.flatnonzero(series.notna().to_numpy())
    return Finding(
        check=CheckId.MIXED_TYPES,
        kind="mixed_value_kinds",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: values of different kinds ({summary})",
        explanation=(
            "The cells of this column hold different kinds of values as stored in the file, "
            "and no single type is clear enough to judge the others."
        ),
        recommendation=f"Decide what the column should contain. {PHASE_4_NOTE}",
        row_positions=rows,
        cell_count=len(rows),
        details={"kinds": tuple((item.value, item.count) for item in kinds)},
    )
