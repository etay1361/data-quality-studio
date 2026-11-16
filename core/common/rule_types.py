"""Shared contracts for custom quality rules (PRODUCT_SPEC.md, section 6).

A custom rule is a user-defined expectation for one column, for example "order_id is
unique" or "quantity is between 1 and 100". These types are produced by
``core.quality.custom_rules``, will be stored by ``state`` and displayed by ``ui``, so
they live in ``core.common``. They hold structure only; whether parameters make sense
(a minimum not above the maximum, a known date format) is decided by
``core.quality.rule_validation``, and invalid parameters are never evaluated.

Counting, per rule and per evaluated dataset version
----------------------------------------------------
Every row of the target column is counted exactly once:

- *Checked* values were tested: ``checked == passed + failed``.
- *Not Evaluated* values were not tested. Missing values are Not Evaluated for every
  rule except Required, whose purpose is to test them. When the whole rule is not
  evaluated (Invalid, or an evaluation error), every row is Not Evaluated.
- ``checked + not_evaluated == row_count``.

Outcome of a rule
-----------------
- ``PASSED``: at least one value was checked and none failed.
- ``FAILED``: at least one checked value failed.
- ``NOT_EVALUATED``: nothing was tested, with a reason that keeps three situations
  apart: the rule is Invalid for this data (``INVALID``), the evaluation itself broke
  (``ERROR``), or there was nothing to check (``NO_CHECKED_VALUES``, for example a
  column with only missing values). A rule with no checked values is never Passed.

Enabled and disabled is rule management, not validation: a disabled rule is simply
not run by "run all enabled rules"; it never counts as failed or invalid.

Row positions are 0-based positions in the evaluated dataset version, as for
automatic findings; they are valid only for that version.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

import numpy as np

from core.common.quality_types import SourceIdentity


class RuleType(StrEnum):
    """The six custom rule types, in the order they are presented."""

    REQUIRED = "required"
    UNIQUE = "unique"
    RANGE = "range"
    ALLOWED_VALUES = "allowed_values"
    DATE = "date"
    TEXT = "text"

    @property
    def label(self) -> str:
        return _RULE_LABELS[self]


_RULE_LABELS = {
    RuleType.REQUIRED: "Required",
    RuleType.UNIQUE: "Unique",
    RuleType.RANGE: "Range",
    RuleType.ALLOWED_VALUES: "Allowed Values",
    RuleType.DATE: "Date",
    RuleType.TEXT: "Text",
}


# --- Parameters ----------------------------------------------------------------------


@dataclass(frozen=True)
class RequiredParams:
    """Every value must be present. Only actual missing values fail; blank text and
    markers such as ``N/A`` are values (they are reported by the automatic checks)."""


@dataclass(frozen=True)
class UniqueParams:
    """Non-missing values must not repeat. Every occurrence of a repeated value fails,
    including the first. Text compares exactly (case and spaces matter)."""


@dataclass(frozen=True)
class RangeParams:
    """Numbers must lie within inclusive bounds; at least one bound is required."""

    minimum: float | int | None = None
    maximum: float | int | None = None


@dataclass(frozen=True)
class AllowedValuesParams:
    """Values must be one of ``values``.

    Comparison is type-aware: text matches text, numbers match numbers (``1`` equals
    ``1.0``), booleans match booleans, dates match dates; the text ``"1"`` never
    matches the number ``1``. ``ignore_case`` and ``trim`` apply to text only, on both
    sides of the comparison.
    """

    values: tuple[object, ...]
    ignore_case: bool = False
    trim: bool = False


@dataclass(frozen=True)
class DateParams:
    """Values must be dates, optionally within inclusive earliest and latest dates.

    ``date_format`` is a format code from ``core.profiling.semantic_types.DATE_FORMATS``
    (for example ``"%d/%m/%Y"``) applied to text values, or ``None`` to use the
    column's detected format. Detection is used only when it is unambiguous; a column
    whose day/month order is ambiguous makes the rule Invalid until a format is chosen.
    """

    date_format: str | None = None
    earliest: date | None = None
    latest: date | None = None


@dataclass(frozen=True)
class TextParams:
    """Text conditions; at least one is required. All given conditions must hold.

    Lengths count characters as stored (spaces included). ``contains``,
    ``starts_with``, and ``ends_with`` are literal text, never patterns.
    ``ignore_case`` applies to those three.
    """

    min_length: int | None = None
    max_length: int | None = None
    contains: str | None = None
    starts_with: str | None = None
    ends_with: str | None = None
    ignore_case: bool = False


RuleParams = (
    RequiredParams | UniqueParams | RangeParams | AllowedValuesParams | DateParams | TextParams
)

PARAMS_TYPES: dict[RuleType, type] = {
    RuleType.REQUIRED: RequiredParams,
    RuleType.UNIQUE: UniqueParams,
    RuleType.RANGE: RangeParams,
    RuleType.ALLOWED_VALUES: AllowedValuesParams,
    RuleType.DATE: DateParams,
    RuleType.TEXT: TextParams,
}


# --- Rules ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QualityRule:
    """One saved custom rule.

    ``rule_id`` is stable for the rule's lifetime; ``revision`` increases with every
    edit, so a result can be matched to the exact definition it evaluated. The rule
    names its column; it is never redirected to another column.
    """

    rule_id: str
    revision: int
    rule_type: RuleType
    column: str
    params: RuleParams
    enabled: bool = True
    name: str | None = None

    def __post_init__(self) -> None:
        if not self.rule_id:
            raise ValueError("rule_id must not be empty")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise ValueError("revision must be an integer")
        if self.revision < 1:
            raise ValueError("revision must be at least 1")
        object.__setattr__(self, "rule_type", RuleType(self.rule_type))
        if not isinstance(self.params, PARAMS_TYPES[self.rule_type]):
            raise ValueError(
                f"{self.rule_type.label} rules need {PARAMS_TYPES[self.rule_type].__name__}"
            )

    @property
    def label(self) -> str:
        """User-facing name: the given name, or for example "Unique · order_id"."""
        return self.name or f"{self.rule_type.label} · {self.column}"


# --- Validity ------------------------------------------------------------------------


class InvalidReason(StrEnum):
    """Why a rule cannot be evaluated on a dataset version."""

    INVALID_PARAMETERS = "invalid parameters"
    MISSING_COLUMN = "column not found"
    INCOMPATIBLE_COLUMN = "incompatible column"
    AMBIGUOUS_DATE_FORMAT = "ambiguous date format"
    NO_DATE_FORMAT = "no date format"


@dataclass(frozen=True)
class RuleValidity:
    """Whether a rule can be evaluated on a dataset version, and why not."""

    reason: InvalidReason | None = None
    message: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.reason is None


VALID = RuleValidity()


# --- Results -------------------------------------------------------------------------


class RuleOutcome(StrEnum):
    PASSED = "Passed"
    FAILED = "Failed"
    NOT_EVALUATED = "Not Evaluated"


class NotEvaluatedReason(StrEnum):
    INVALID = "invalid rule"
    ERROR = "evaluation error"
    NO_CHECKED_VALUES = "no values to check"


class FailureReason(StrEnum):
    """Why a checked value failed. One value can fail for several reasons (Text)."""

    MISSING = "missing value"
    DUPLICATE = "repeated value"
    NOT_A_NUMBER = "not a number"
    BELOW_MINIMUM = "below minimum"
    ABOVE_MAXIMUM = "above maximum"
    NOT_ALLOWED = "not an allowed value"
    NOT_A_DATE = "not a date"
    OTHER_DATE_FORMAT = "different date format"
    BEFORE_EARLIEST = "before earliest date"
    AFTER_LATEST = "after latest date"
    NOT_TEXT = "not text"
    TOO_SHORT = "shorter than minimum length"
    TOO_LONG = "longer than maximum length"
    MISSING_CONTAINS = "does not contain the text"
    MISSING_PREFIX = "does not start with the text"
    MISSING_SUFFIX = "does not end with the text"


@dataclass(frozen=True)
class FailureCount:
    reason: FailureReason
    count: int


@dataclass(frozen=True, eq=False)
class RuleResult:
    """The evaluation of one rule revision on one dataset version (see module docs)."""

    rule_id: str
    revision: int
    rule_type: RuleType
    column: str
    identity: SourceIdentity
    outcome: RuleOutcome
    row_count: int
    checked: int = 0
    passed: int = 0
    failed: int = 0
    not_evaluated: int = 0
    failing_rows: np.ndarray = field(default_factory=lambda: _positions(()), repr=False)
    failure_counts: tuple[FailureCount, ...] = ()
    not_evaluated_reason: NotEvaluatedReason | None = None
    validity: RuleValidity = VALID
    message: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "failing_rows", _positions(self.failing_rows))
        if self.checked != self.passed + self.failed:
            raise ValueError("checked must equal passed + failed")
        if self.checked + self.not_evaluated != self.row_count:
            raise ValueError("checked + not_evaluated must equal row_count")
        if len(self.failing_rows) != self.failed:
            raise ValueError("failing_rows must list every failed value")
        expected = _expected_outcome(self.checked, self.failed)
        if self.not_evaluated_reason is None and self.outcome is not expected:
            raise ValueError(f"outcome must be {expected.value} for these counts")
        if (self.outcome is RuleOutcome.NOT_EVALUATED) != (self.not_evaluated_reason is not None):
            raise ValueError("Not Evaluated outcomes, and only they, need a reason")


def _expected_outcome(checked: int, failed: int) -> RuleOutcome:
    if checked == 0:
        return RuleOutcome.NOT_EVALUATED
    return RuleOutcome.FAILED if failed else RuleOutcome.PASSED


def _positions(rows: Iterable[int] | np.ndarray) -> np.ndarray:
    positions = np.unique(np.asarray(rows, dtype=np.int64))
    positions.setflags(write=False)
    return positions
