"""Text normalization and bounded fuzzy matching for the Inconsistent Text check.

Normalization (for comparison only; stored values never change): surrounding
whitespace removed, every run of whitespace collapsed to one space, and case folded
(``str.casefold``, which also handles Unicode such as "ß" -> "ss").

Fuzzy matching compares normalized values with ``difflib.SequenceMatcher`` (standard
library, no new dependency). It is deliberately conservative and bounded:

- similarity of at least ``SIMILARITY`` (0.90);
- both values at least ``MIN_LENGTH`` (5) and at most ``MAX_LENGTH`` (60) characters;
- pairs that differ only in digits ("Store 1" / "Store 2") are never matched;
- columns with more than ``MAX_DISTINCT`` (200) distinct values are not compared;
- at most ``MAX_COMPARISONS`` (250,000) candidate pairs per run, shared by all columns
  through a ``ComparisonBudget``; a column whose pairs do not fit is skipped whole.

Cheap upper bounds (length ratio, ``real_quick_ratio``, ``quick_ratio``) reject most
pairs before the exact ratio is computed.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Final

import pandas as pd

SIMILARITY: Final = 0.90
MIN_LENGTH: Final = 5
MAX_LENGTH: Final = 60
MAX_DISTINCT: Final = 200
MAX_COMPARISONS: Final = 250_000

_DIGITS: Final = re.compile(r"\d")


def normalize(value: str) -> str:
    """Comparison form of a text value: trimmed, single-spaced, case-folded."""
    return " ".join(value.split()).casefold()


def normalize_all(values: pd.Series) -> pd.Series:
    """``normalize`` for a series of text values."""
    return values.map(normalize)


def has_spacing_problem(value: str) -> bool:
    """Leading or trailing whitespace, repeated whitespace, or tabs and line breaks."""
    return value != " ".join(value.split())


def choose_standard(variants: Mapping[str, int]) -> str:
    """The suggested standard spelling: the most frequent variant.

    Ties prefer a variant without spacing problems, then the alphabetically first one,
    so the choice is deterministic.
    """
    return min(variants, key=lambda value: (-variants[value], has_spacing_problem(value), value))


class ComparisonBudget:
    """The number of fuzzy candidate pairs still allowed in this run."""

    def __init__(self, limit: int = MAX_COMPARISONS) -> None:
        self.remaining = max(0, int(limit))

    def take(self, pairs: int) -> bool:
        """Reserve ``pairs`` comparisons; False (nothing reserved) if they do not fit."""
        if pairs > self.remaining:
            return False
        self.remaining -= pairs
        return True


@dataclass(frozen=True)
class SimilarPair:
    """Two normalized values that are probably spelling variants of each other."""

    first: str
    second: str
    similarity: float


@dataclass(frozen=True)
class FuzzyOutcome:
    """Similar pairs found in one column, or why the column was not compared."""

    pairs: tuple[SimilarPair, ...]
    skipped_reason: str | None = None


def similar_pairs(values: Sequence[str], budget: ComparisonBudget) -> FuzzyOutcome:
    """Pairs of distinct normalized values with similarity of at least ``SIMILARITY``."""
    distinct = sorted(set(values))
    if len(distinct) > MAX_DISTINCT:
        return FuzzyOutcome(
            (),
            f"{len(distinct):,} distinct values (fuzzy matching compares at most {MAX_DISTINCT}).",
        )
    candidates = [value for value in distinct if MIN_LENGTH <= len(value) <= MAX_LENGTH]
    count = len(candidates) * (len(candidates) - 1) // 2
    if not budget.take(count):
        return FuzzyOutcome((), "The fuzzy comparison limit for this run was reached.")
    pairs = []
    for index, first in enumerate(candidates):
        matcher = SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(first)
        for second in candidates[index + 1 :]:
            if 2 * min(len(first), len(second)) / (len(first) + len(second)) < SIMILARITY:
                continue
            if _DIGITS.sub("", first) == _DIGITS.sub("", second):
                continue  # differ only in digits, for example "store 1" and "store 2"
            matcher.set_seq1(second)
            if matcher.real_quick_ratio() < SIMILARITY or matcher.quick_ratio() < SIMILARITY:
                continue
            ratio = matcher.ratio()
            if ratio >= SIMILARITY:
                pairs.append(SimilarPair(first, second, ratio))
    return FuzzyOutcome(tuple(pairs))
