"""Helpers shared by the automatic checks. Internal to ``core.quality``."""

from collections.abc import MutableMapping, Sequence
from typing import Final

import numpy as np
import pandas as pd

from core.common.data_types import SemanticInference
from core.common.quality_types import (
    CheckId,
    CheckOutcome,
    CheckResult,
    Finding,
    ScoringUnit,
    SkippedColumn,
)
from core.ingestion.column_types import MISSING_MARKERS

# Text that suggests a missing value without being one. Import's markers (the values
# pandas reads as missing by default) plus "unknown". Compared after trimming spaces and
# ignoring case. Import's own definition is reused unchanged, not modified.
QUALITY_MISSING_MARKERS: Final = MISSING_MARKERS | frozenset({"unknown"})

PHASE_4_NOTE: Final = "Cleaning (Phase 4) is where this can be handled; Quality never changes data."


# Per-run cache of each text column's classification, keyed by column position:
# (values with markers and blank text masked, inference). The runner passes one dict to
# Mixed Types, Inconsistent Text, and Outliers so each column is classified once per
# run. It must only be shared between checks of the same DataFrame.
ColumnAnalysis = MutableMapping[int, tuple[pd.Series, SemanticInference]]


def column_names(data: pd.DataFrame) -> list[str]:
    return [str(name) for name in data.columns]


def text_mask(series: pd.Series) -> np.ndarray:
    """Cells holding text (``str``) values; missing cells and other types are False."""
    present = series.notna().to_numpy()
    if pd.api.types.is_string_dtype(series.dtype) and not pd.api.types.is_object_dtype(
        series.dtype
    ):
        return present
    if not pd.api.types.is_object_dtype(series.dtype):
        return np.zeros(len(series), dtype=bool)
    return series.map(lambda value: isinstance(value, str)).to_numpy(dtype=bool) & present


def marker_and_blank_masks(series: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """Text cells that are suspected missing markers, and text cells that are blank.

    Blank means empty or whitespace-only text. Both are values, not missing cells.
    """
    marker = np.zeros(len(series), dtype=bool)
    blank = np.zeros(len(series), dtype=bool)
    is_text = text_mask(series)
    if not is_text.any():
        return marker, blank
    positions = np.flatnonzero(is_text)
    stripped = series.iloc[positions].astype(str).str.strip()
    blank[positions] = (stripped == "").to_numpy(dtype=bool)
    marker[positions] = stripped.str.casefold().isin(QUALITY_MISSING_MARKERS).to_numpy(dtype=bool)
    return marker, blank


def empty_column_positions(data: pd.DataFrame) -> list[int]:
    """Positions of columns without any non-missing value (none when there are no rows)."""
    if len(data) == 0:
        return []
    return [index for index in range(data.shape[1]) if data.iloc[:, index].isna().all()]


def outcome(findings: Sequence[Finding]) -> CheckOutcome:
    """Passed or Findings Detected for a completed, applicable check."""
    return CheckOutcome.FINDINGS_DETECTED if findings else CheckOutcome.PASSED


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    word = singular if count == 1 else (plural_form or f"{singular}s")
    return f"{count:,} {word}"


def quote(value: object, limit: int = 40) -> str:
    """A value for a title: quoted so spaces stay visible, shortened if long."""
    text = str(value)
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return f'"{text}"'


def not_applicable(
    check: CheckId, unit: ScoringUnit, reason: str, *, skipped: tuple[SkippedColumn, ...] = ()
) -> CheckResult:
    """A check that does not apply to this dataset: no findings, not scored."""
    return CheckResult(
        check=check,
        outcome=CheckOutcome.NOT_APPLICABLE,
        findings=(),
        unit=unit,
        relevant_units=0,
        affected_units=0,
        scored=False,
        not_scored_reason=reason,
        columns_skipped=skipped,
    )
