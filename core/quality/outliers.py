"""Outliers check: values far outside the middle half of a numeric column (IQR × 1.5).

``IQR = Q3 − Q1``; values below ``Q1 − 1.5 × IQR`` or above ``Q3 + 1.5 × IQR`` are
outliers. Quartiles use linear interpolation, exactly as Profiling's numeric
statistics, so the bounds agree with the quartiles shown there.

Columns: stored numbers, and Likely Numeric text columns (their recognized numbers
only, as Profiling uses them). Excluded, with the reason: identifiers, booleans, dates,
text, empty columns, columns with fewer than ``MIN_VALUES`` finite values, columns with
two or fewer distinct values, and columns where IQR is 0. Infinite values are left out
of the calculation and disclosed.

Outliers are Review findings: a statistical outlier is not necessarily an error. They
still count toward the score, which measures statistical irregularity: relevant units
are the finite values of eligible columns, affected units the values outside the
bounds. Nothing is removed or changed.
"""

from typing import Final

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
from core.profiling.semantic_types import infer_semantic_type, recognized_values
from core.quality._shared import (
    PHASE_4_NOTE,
    ColumnAnalysis,
    column_names,
    not_applicable,
    outcome,
    plural,
)
from core.quality.mixed_types import without_markers

IQR_MULTIPLIER: Final = 1.5
MIN_VALUES: Final = 20  # the same minimum Profiling uses for its focused histogram
MIN_DISTINCT: Final = 3


def check_outliers(data: pd.DataFrame, *, analysis: ColumnAnalysis | None = None) -> CheckResult:
    """IQR outliers in suitable numeric columns (Review findings, scored)."""
    names = column_names(data)
    if not names or len(data) == 0:
        reason = "The dataset has no columns." if not names else "The dataset has no rows."
        return not_applicable(CheckId.OUTLIERS, ScoringUnit.VALUE, reason)

    findings: list[Finding] = []
    checked: list[str] = []
    skipped: list[SkippedColumn] = []
    limitations: list[str] = []
    relevant = affected = 0
    for index, name in enumerate(names):
        values, reason = numeric_values(data.iloc[:, index], (analysis or {}).get(index))
        if values is None:
            skipped.append(SkippedColumn(name, reason))
            continue
        array = values.to_numpy(dtype=float)
        present = ~np.isnan(array)
        finite = present & np.isfinite(array)
        infinite = int((present & ~finite).sum())
        if infinite:
            limitations.append(
                f"{name}: {plural(infinite, 'infinite value')} left out of the calculation."
            )
        unsuitable = _unsuitable(array[finite])
        if unsuitable is not None:
            skipped.append(SkippedColumn(name, unsuitable))
            continue
        q1, q3 = (float(q) for q in pd.Series(array[finite]).quantile([0.25, 0.75]))
        iqr = q3 - q1
        lower, upper = q1 - IQR_MULTIPLIER * iqr, q3 + IQR_MULTIPLIER * iqr
        below = finite & (array < lower)
        above = finite & (array > upper)
        outside = below | above
        checked.append(name)
        relevant += int(finite.sum())
        affected += int(outside.sum())
        if outside.any():
            findings.append(
                _finding(name, np.flatnonzero(outside), q1, q3, lower, upper, below, above)
            )

    if not checked:
        return not_applicable(
            CheckId.OUTLIERS,
            ScoringUnit.VALUE,
            "No numeric column is suitable for the IQR method.",
            skipped=tuple(skipped),
        )
    return CheckResult(
        check=CheckId.OUTLIERS,
        outcome=outcome(findings),
        findings=tuple(findings),
        unit=ScoringUnit.VALUE,
        relevant_units=relevant,
        affected_units=affected,
        scored=True,
        columns_checked=tuple(checked),
        columns_skipped=tuple(skipped),
        limitations=tuple(limitations),
    )


def numeric_values(series: pd.Series, cached: tuple | None = None) -> tuple[pd.Series | None, str]:
    """The numbers of a column aligned with its rows, or None and why it is unsuitable."""
    if series.isna().all():
        return None, "Completely empty: counted by Empty Columns."
    stored = detect_column_kind(series)
    if stored is ColumnKind.BOOLEAN:
        return None, "Boolean values have no outliers."
    if stored is ColumnKind.DATETIME:
        return None, "Dates are not checked for outliers."
    if stored in (ColumnKind.INTEGER, ColumnKind.DECIMAL):
        if infer_semantic_type(series).semantic_type is SemanticType.IDENTIFIER:
            return None, "Likely Identifier: identifiers are not measurements."
        return series.astype(float), ""
    values = cached[0] if cached else without_markers(series)
    inference = cached[1] if cached else infer_semantic_type(values, name=series.name)
    if inference.semantic_type is SemanticType.IDENTIFIER:
        return None, "Likely Identifier: identifiers are not measurements."
    if inference.semantic_type is not SemanticType.NUMERIC:
        return None, "Not numeric."
    recognized = recognized_values(values, inference)
    if recognized is None:  # defensive: Likely Numeric always has recognized values
        return None, "Not numeric."
    return recognized.astype(float), ""


def _unsuitable(finite: np.ndarray) -> str | None:
    if len(finite) < MIN_VALUES:
        return f"Only {len(finite):,} numeric values; the IQR method needs at least {MIN_VALUES}."
    if len(np.unique(finite)) < MIN_DISTINCT:
        return "Two or fewer distinct values; the IQR method does not apply."
    q1, q3 = np.quantile(finite, [0.25, 0.75])  # same linear method as pandas
    if q3 == q1:
        return "The middle half of the values are all equal (IQR is 0)."
    return None


def _finding(
    name: str,
    rows: np.ndarray,
    q1: float,
    q3: float,
    lower: float,
    upper: float,
    below: np.ndarray,
    above: np.ndarray,
) -> Finding:
    low, high = int(below.sum()), int(above.sum())
    return Finding(
        check=CheckId.OUTLIERS,
        kind="iqr_outliers",
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=(name,),
        key=(name,),
        title=f"{name}: {plural(len(rows), 'value')} outside {_n(lower)} to {_n(upper)}",
        explanation=(
            f"Q1 is {_n(q1)} and Q3 is {_n(q3)}, so values below {_n(lower)} or above "
            f"{_n(upper)} are far from the middle half of the data ({low:,} below, "
            f"{high:,} above). Outliers are statistically unusual, not necessarily wrong."
        ),
        recommendation=f"Check whether these values are correct. {PHASE_4_NOTE}",
        row_positions=rows,
        cell_count=len(rows),
        details={
            "q1": q1,
            "q3": q3,
            "iqr": q3 - q1,
            "lower_bound": lower,
            "upper_bound": upper,
            "below": low,
            "above": high,
            "multiplier": IQR_MULTIPLIER,
        },
    )


def _n(value: float) -> str:
    return f"{value:,.4f}".rstrip("0").rstrip(".")
