"""Inconsistent Text check: the same value written in different ways.

Columns: text columns that the semantic classifier reports as Text (including small
ones). Identifiers, Likely Numeric, Likely Date, and Mixed columns are left to Mixed
Types; typed and empty columns are skipped. Suspected missing markers and blank text are
left to Missing Values. Only text cells are compared.

Formatting variants (Issue, scored): values are grouped by their normalized form
(``text_matching.normalize``: trimmed, single-spaced, case-folded). In each group the
most frequent spelling is the suggested standard (``choose_standard``). A cell is
affected when it differs from the standard or has spacing problems (leading, trailing,
or repeated whitespace). One finding per group with affected cells.

Possible spelling variants (Review, not scored): bounded fuzzy matching of the
normalized values (``text_matching.similar_pairs``). One finding per similar pair names
the rarer value as a possible variant of the more frequent one. Columns that are too
large, or that do not fit the run's comparison limit, are listed in the limitations.

Score: relevant units are the compared text cells; affected units are the distinct
cells with formatting variants. The suggested standard is informational only.
"""

import numpy as np
import pandas as pd

from core.common.data_types import ColumnKind, SemanticType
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
from core.profiling.semantic_types import infer_semantic_type
from core.quality._shared import (
    PHASE_4_NOTE,
    ColumnAnalysis,
    column_names,
    marker_and_blank_masks,
    not_applicable,
    outcome,
    plural,
    quote,
    text_mask,
)
from core.quality.mixed_types import TYPED_KINDS, without_markers
from core.quality.text_matching import (
    MAX_COMPARISONS,
    ComparisonBudget,
    choose_standard,
    has_spacing_problem,
    normalize,
    similar_pairs,
)

_SKIP_SEMANTIC = {
    SemanticType.IDENTIFIER: "Likely Identifier: identifiers and codes are not compared as text.",
    SemanticType.NUMERIC: "Likely Numeric: checked by Mixed Types.",
    SemanticType.DATE: "Likely Date: checked by Mixed Types.",
    SemanticType.MIXED: "Mixed: checked by Mixed Types.",
}


def check_inconsistent_text(
    data: pd.DataFrame,
    *,
    fuzzy_comparison_limit: int = MAX_COMPARISONS,
    analysis: ColumnAnalysis | None = None,
) -> CheckResult:
    """Formatting variants (Issue, scored) and possible spelling variants (Review)."""
    names = column_names(data)
    if not names or len(data) == 0:
        reason = "The dataset has no columns." if not names else "The dataset has no rows."
        return not_applicable(CheckId.INCONSISTENT_TEXT, ScoringUnit.CELL, reason)

    budget = ComparisonBudget(fuzzy_comparison_limit)
    findings: list[Finding] = []
    checked: list[str] = []
    skipped: list[SkippedColumn] = []
    limitations: list[str] = []
    relevant = affected = 0
    for index, name in enumerate(names):
        series = data.iloc[:, index]
        reason = _skip_reason(series, (analysis or {}).get(index))
        if reason is not None:
            skipped.append(SkippedColumn(name, reason))
            continue
        marker, blank = marker_and_blank_masks(series)
        positions = np.flatnonzero(text_mask(series) & ~marker & ~blank)
        if len(positions) == 0:
            skipped.append(SkippedColumn(name, "No text values to compare."))
            continue
        checked.append(name)
        values = series.iloc[positions].astype(str).to_numpy()
        relevant += len(values)
        column_findings, column_affected, standards, group_rows = _formatting_findings(
            name, values, positions
        )
        findings.extend(column_findings)
        affected += column_affected
        fuzzy, note = _fuzzy_findings(name, standards, group_rows, budget)
        findings.extend(fuzzy)
        if note:
            limitations.append(f"{name}: possible spelling variants not checked. {note}")

    if not checked:
        return not_applicable(
            CheckId.INCONSISTENT_TEXT,
            ScoringUnit.CELL,
            "No column holds text to compare.",
            skipped=tuple(skipped),
        )
    return CheckResult(
        check=CheckId.INCONSISTENT_TEXT,
        outcome=outcome(findings),
        findings=tuple(findings),
        unit=ScoringUnit.CELL,
        relevant_units=relevant,
        affected_units=affected,
        scored=True,
        columns_checked=tuple(checked),
        columns_skipped=tuple(skipped),
        limitations=tuple(limitations),
    )


def _skip_reason(series: pd.Series, cached: tuple | None = None) -> str | None:
    if series.isna().all():
        return "Completely empty: counted by Empty Columns."
    stored = detect_column_kind(series)
    if stored in TYPED_KINDS:
        return f"Stored as {stored.value}: not text."
    if stored not in (ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER):
        return "Not text."
    values = cached[0] if cached else without_markers(series)
    if values.isna().all():
        return "Only suspected missing markers or blank text; see Missing Values."
    inference = cached[1] if cached else infer_semantic_type(values, name=series.name)
    semantic = inference.semantic_type
    return _SKIP_SEMANTIC.get(semantic)


def rows_by_value(values: np.ndarray, positions: np.ndarray) -> dict[str, np.ndarray]:
    """The row positions of every distinct value, computed in one pass."""
    codes, uniques = pd.factorize(values)
    order = np.argsort(codes, kind="stable")
    sorted_codes = codes[order]
    starts = np.concatenate(([0], np.flatnonzero(np.diff(sorted_codes)) + 1))
    groups = np.split(positions[order], starts[1:])
    return {
        str(uniques[sorted_codes[start]]): rows for start, rows in zip(starts, groups, strict=True)
    }


def _formatting_findings(
    name: str, values: np.ndarray, positions: np.ndarray
) -> tuple[list[Finding], int, dict[str, tuple[str, int]], dict[str, list[np.ndarray]]]:
    """Findings per normalized group, affected cells, each group's standard and size, and
    each group's rows (for fuzzy findings)."""
    by_value = rows_by_value(values, positions)
    groups: dict[str, dict[str, int]] = {}
    for raw, rows in by_value.items():
        groups.setdefault(normalize(raw), {})[raw] = len(rows)

    findings: list[Finding] = []
    affected = 0
    standards: dict[str, tuple[str, int]] = {}
    group_rows: dict[str, list[np.ndarray]] = {}
    for key in sorted(groups):
        variants = groups[key]
        standard = choose_standard(variants)
        standards[key] = (standard, sum(variants.values()))
        group_rows[key] = [by_value[raw] for raw in variants]
        bad = sorted(raw for raw in variants if raw != standard or has_spacing_problem(raw))
        if not bad:
            continue
        rows = np.concatenate([by_value[raw] for raw in bad])
        affected += len(rows)
        findings.append(_formatting_finding(name, key, standard, variants, bad, rows))
    return findings, affected, standards, group_rows


def _formatting_finding(
    name: str,
    key: str,
    standard: str,
    variants: dict[str, int],
    bad: list[str],
    rows: np.ndarray,
) -> Finding:
    spelled = len(variants) > 1
    shown = ", ".join(quote(raw) for raw in sorted(variants, key=lambda v: (-variants[v], v))[:5])
    if spelled:
        title = f"{name}: {plural(len(variants), 'spelling')} of {quote(standard.strip())}"
        explanation = (
            f"These values are the same apart from case or spacing: {shown}. The most "
            f"frequent form, {quote(standard)}, is the suggested standard."
        )
    else:
        title = f"{name}: {quote(standard)} has extra spaces"
        explanation = (
            "The value has spaces before or after it, or repeated spaces inside it, which "
            "makes it differ from the same value written normally."
        )
    return Finding(
        check=CheckId.INCONSISTENT_TEXT,
        kind="formatting_variants" if spelled else "extra_spaces",
        severity=Severity.ISSUE,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name, key),
        title=title,
        explanation=explanation,
        recommendation=f"Standardize the spelling, for example with trimming and case "
        f"normalization. {PHASE_4_NOTE}",
        row_positions=rows,
        cell_count=len(rows),
        details={
            "standard": standard,
            "variants": tuple(sorted(variants.items(), key=lambda item: (-item[1], item[0]))),
            "affected_variants": tuple(bad),
        },
    )


def _fuzzy_findings(
    name: str,
    standards: dict[str, tuple[str, int]],
    group_rows: dict[str, list[np.ndarray]],
    budget: ComparisonBudget,
) -> tuple[list[Finding], str | None]:
    result = similar_pairs(list(standards), budget)
    if result.skipped_reason:
        return [], result.skipped_reason
    findings = []
    for pair in result.pairs:
        (first, first_count), (second, second_count) = standards[pair.first], standards[pair.second]
        # The rarer value is the possible variant; ties keep alphabetical order.
        if (second_count, pair.second) > (first_count, pair.first):
            common_key, common, variant_key, variant = pair.second, second, pair.first, first
        else:
            common_key, common, variant_key, variant = pair.first, first, pair.second, second
        rows = np.concatenate(group_rows[variant_key])
        findings.append(
            Finding(
                check=CheckId.INCONSISTENT_TEXT,
                kind="possible_spelling_variant",
                severity=Severity.REVIEW,
                scope=FindingScope.CELLS,
                columns=(name,),
                key=(name, *sorted((pair.first, pair.second))),
                title=f"{name}: {quote(variant)} may be a spelling of {quote(common)}",
                explanation=(
                    f"The two values are {pair.similarity:.0%} similar. They may be the "
                    "same value spelled differently, or two different values that look "
                    "alike; only you can tell."
                ),
                recommendation=None,
                row_positions=rows,
                cell_count=len(rows),
                details={
                    "variant": variant,
                    "standard": common,
                    "similarity": round(pair.similarity, 4),
                    "normalized": (variant_key, common_key),
                },
            )
        )
    return findings, None
