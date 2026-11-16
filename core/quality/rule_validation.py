"""Whether a custom rule's settings make sense, and whether it fits a dataset version.

Two separate questions:

- ``parameter_problems`` / ``validate_rule``: are the settings usable at all (for
  example a minimum not above the maximum)? This does not look at data, so a rule can
  be checked before it is saved.
- ``rule_validity``: can the rule be evaluated on this dataset version? The rule's
  column must exist (by exact name; a rule is never redirected to another column) and
  must be compatible with the rule type. Compatibility follows what values mean, as
  Profiling infers it (``core.profiling.semantic_types``), not only how they are
  stored:

  - Range: stored numbers, or text and mixed columns that are Likely Numeric.
  - Date: stored dates, or text and mixed columns. Without an explicit format, the
    column's detected date format is used, and only when it is unambiguous.
  - Text: text and mixed columns.
  - Required, Unique, Allowed Values: any column.

  A column without any value is compatible with every rule; there is just nothing to
  check, which is reported as Not Evaluated, not as Passed.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pandas as pd

from core.common.data_types import ColumnKind, SemanticInference, SemanticType
from core.common.exceptions import RuleDefinitionError
from core.common.rule_types import (
    VALID,
    AllowedValuesParams,
    DateParams,
    InvalidReason,
    QualityRule,
    RangeParams,
    RequiredParams,
    RuleType,
    RuleValidity,
    TextParams,
    UniqueParams,
)
from core.ingestion.schema_detection import detect_column_kind
from core.profiling.semantic_types import (
    DATE_FORMATS,
    LIKELY_SHARE,
    MIN_VALUES,
    infer_semantic_type,
)

DATE_FORMAT_CODES = tuple(date_format.code for date_format in DATE_FORMATS)
TEXT_KINDS = frozenset({ColumnKind.TEXT, ColumnKind.MIXED, ColumnKind.OTHER})
NUMBER_KINDS = frozenset({ColumnKind.INTEGER, ColumnKind.DECIMAL})


@dataclass(frozen=True, eq=False)
class ColumnContext:
    """The rule's column with its stored kind and semantic inference, computed once."""

    series: pd.Series
    stored: ColumnKind
    inference: SemanticInference


# --- Parameters ----------------------------------------------------------------------


def parameter_problems(rule: QualityRule) -> tuple[str, ...]:
    """Every reason the rule's settings cannot be used; empty when they are usable."""
    problems = [] if rule.column.strip() else ["Choose a column."]
    params = rule.params
    if isinstance(params, RangeParams):
        problems += _range_problems(params)
    elif isinstance(params, AllowedValuesParams):
        problems += _allowed_problems(params)
    elif isinstance(params, DateParams):
        problems += _date_problems(params)
    elif isinstance(params, TextParams):
        problems += _text_problems(params)
    return tuple(problems)


def validate_rule(rule: QualityRule) -> QualityRule:
    """Return the rule unchanged, or raise ``RuleDefinitionError`` listing every problem."""
    problems = parameter_problems(rule)
    if problems:
        raise RuleDefinitionError(problems)
    return rule


def _range_problems(params: RangeParams) -> list[str]:
    problems = []
    bounds = {"minimum": params.minimum, "maximum": params.maximum}
    for name, value in bounds.items():
        if value is not None and not _is_finite_number(value):
            problems.append(f"The {name} must be a finite number.")
    if params.minimum is None and params.maximum is None:
        problems.append("Enter a minimum, a maximum, or both.")
    elif (
        not problems
        and params.minimum is not None
        and params.maximum is not None
        and params.minimum > params.maximum
    ):
        problems.append("The minimum must not be greater than the maximum.")
    return problems


def _allowed_problems(params: AllowedValuesParams) -> list[str]:
    problems = []
    if not isinstance(params.values, tuple | list) or not params.values:
        return ["Enter at least one allowed value."]
    if any(_is_missing(value) for value in params.values):
        problems.append("Allowed values cannot include a missing value; use a Required rule.")
    if not _is_flag(params.ignore_case) or not _is_flag(params.trim):
        problems.append("Ignore case and trim must be on or off.")
    return problems


def _date_problems(params: DateParams) -> list[str]:
    problems = []
    if params.date_format is not None and params.date_format not in DATE_FORMAT_CODES:
        problems.append("Choose one of the supported date formats.")
    bounds = {"earliest": params.earliest, "latest": params.latest}
    for name, value in bounds.items():
        if value is not None and not isinstance(value, date):
            problems.append(f"The {name} date must be a date.")
    if (
        isinstance(params.earliest, date)
        and isinstance(params.latest, date)
        and _as_day(params.earliest) > _as_day(params.latest)
    ):
        problems.append("The earliest date must not be after the latest date.")
    return problems


def _text_problems(params: TextParams) -> list[str]:
    problems = []
    lengths = {"minimum length": params.min_length, "maximum length": params.max_length}
    for name, value in lengths.items():
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            problems.append(f"The {name} must be a whole number of 0 or more.")
    if (
        not problems
        and params.min_length is not None
        and params.max_length is not None
        and params.min_length > params.max_length
    ):
        problems.append("The minimum length must not be greater than the maximum length.")
    texts = {
        "contains": params.contains,
        "starts with": params.starts_with,
        "ends with": params.ends_with,
    }
    for name, value in texts.items():
        if value is not None and (not isinstance(value, str) or value == ""):
            problems.append(f'"{name.capitalize()}" needs some text, or leave it unset.')
    if not _is_flag(params.ignore_case):
        problems.append("Ignore case must be on or off.")
    conditions = [params.min_length, params.max_length, *texts.values()]
    if all(value is None for value in conditions):
        problems.append("Set at least one condition: a length or a text to match.")
    return problems


# --- Validity against data -----------------------------------------------------------


def find_column(data: pd.DataFrame, name: str) -> pd.Series | None:
    """The column with exactly this name, or None if there is not exactly one."""
    matches = [index for index, column in enumerate(data.columns) if str(column) == name]
    return data.iloc[:, matches[0]] if len(matches) == 1 else None


def rule_validity(rule: QualityRule, data: pd.DataFrame) -> RuleValidity:
    """Whether the rule can be evaluated on ``data`` (see module docs)."""
    return validity_and_context(rule, data)[0]


def validity_and_context(
    rule: QualityRule, data: pd.DataFrame
) -> tuple[RuleValidity, ColumnContext | None]:
    problems = parameter_problems(rule)
    if problems:
        return RuleValidity(InvalidReason.INVALID_PARAMETERS, " ".join(problems)), None
    names = [str(column) for column in data.columns]
    if names.count(rule.column) > 1:
        return RuleValidity(
            InvalidReason.INCOMPATIBLE_COLUMN,
            f'Several columns are named "{rule.column}", so the rule cannot tell which to check.',
        ), None
    series = find_column(data, rule.column)
    if series is None:
        return RuleValidity(
            InvalidReason.MISSING_COLUMN,
            f'Column "{rule.column}" was not found. It may have been renamed or removed; '
            "edit the rule to choose a column.",
        ), None
    stored = detect_column_kind(series)
    context = ColumnContext(series, stored, infer_semantic_type(series, name=rule.column))
    return _compatibility(rule, context), context


def column_compatibility(data: pd.DataFrame) -> dict[RuleType, tuple[str, ...]]:
    """For each rule type, the columns a new rule of that type may target, in order.

    Uses the same compatibility as ``rule_validity``, inferring each column once. A
    Date rule's column only needs to hold dates or text here: whether its format can be
    detected is reported by ``rule_validity`` for the actual settings. Columns whose
    name occurs more than once are never offered.
    """
    names = [str(column) for column in data.columns]
    probes = {
        RuleType.REQUIRED: RequiredParams(),
        RuleType.UNIQUE: UniqueParams(),
        RuleType.RANGE: RangeParams(minimum=0),
        RuleType.ALLOWED_VALUES: AllowedValuesParams(("probe",)),
        RuleType.DATE: DateParams(date_format=DATE_FORMAT_CODES[0]),
        RuleType.TEXT: TextParams(max_length=1),
    }
    compatible: dict[RuleType, list[str]] = {rule_type: [] for rule_type in RuleType}
    for position, name in enumerate(names):
        if names.count(name) > 1:
            continue
        series = data.iloc[:, position]
        context = ColumnContext(
            series, detect_column_kind(series), infer_semantic_type(series, name=name)
        )
        for rule_type, params in probes.items():
            probe = QualityRule("probe", 1, rule_type, name, params)
            if _compatibility(probe, context).is_valid:
                compatible[rule_type].append(name)
    return {rule_type: tuple(columns) for rule_type, columns in compatible.items()}


def _compatibility(rule: QualityRule, context: ColumnContext) -> RuleValidity:
    stored, inference = context.stored, context.inference
    if stored is ColumnKind.EMPTY or rule.rule_type in (
        RuleType.REQUIRED,
        RuleType.UNIQUE,
        RuleType.ALLOWED_VALUES,
    ):
        return VALID
    if rule.rule_type is RuleType.RANGE:
        if stored in NUMBER_KINDS or (
            stored in TEXT_KINDS and inference.semantic_type is SemanticType.NUMERIC
        ):
            return VALID
        return _incompatible(rule, inference, "numbers")
    if rule.rule_type is RuleType.TEXT:
        return VALID if stored in TEXT_KINDS else _incompatible(rule, inference, "text")
    return _date_compatibility(rule, context)


def _date_compatibility(rule: QualityRule, context: ColumnContext) -> RuleValidity:
    stored, inference = context.stored, context.inference
    if stored is ColumnKind.DATETIME:
        return VALID
    if stored not in TEXT_KINDS:
        return _incompatible(rule, inference, "dates or text")
    if rule.params.date_format is not None:
        return VALID
    if inference.semantic_type is SemanticType.DATE and inference.ambiguous_date_order:
        return RuleValidity(
            InvalidReason.AMBIGUOUS_DATE_FORMAT,
            f'The dates in "{rule.column}" can be read as DD/MM/YYYY or MM/DD/YYYY. '
            "Choose the date format explicitly.",
        )
    if inference.semantic_type is SemanticType.DATE:
        return VALID
    return RuleValidity(
        InvalidReason.NO_DATE_FORMAT,
        f'No single date format was detected in "{rule.column}". Choose the date format '
        "explicitly.",
    )


def _incompatible(rule: QualityRule, inference: SemanticInference, expected: str) -> RuleValidity:
    message = (
        f'{rule.rule_type.label} rules need {expected}, but "{rule.column}" is {inference.label}.'
    )
    if expected == "numbers":
        message += _why_not_numeric(inference)
    return RuleValidity(InvalidReason.INCOMPATIBLE_COLUMN, message)


def _why_not_numeric(inference: SemanticInference) -> str:
    """Explain, with Profiling's own thresholds, why a column is not treated as numeric."""
    if inference.insufficient_data:
        return (
            f" It has only {inference.evaluated:,} non-missing "
            f"{'value' if inference.evaluated == 1 else 'values'}; at least {MIN_VALUES} are "
            "needed to recognize a column as numeric."
        )
    if inference.semantic_type is SemanticType.MIXED and (
        inference.reference_type is SemanticType.NUMERIC
    ):
        return (
            f" Only {inference.recognized:,} of its {inference.evaluated:,} non-missing values "
            f"({inference.recognized / inference.evaluated:.0%}) are numbers; at least "
            f"{LIKELY_SHARE:.0%} must be. Correct or remove the other values first."
        )
    if inference.semantic_type is SemanticType.IDENTIFIER:
        return " Its values look like codes (identifiers), which are not measured as numbers."
    return ""


# --- Helpers -------------------------------------------------------------------------


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool | np.bool_) or not isinstance(value, int | float | np.number):
        return False
    return math.isfinite(float(value))


def _is_flag(value: object) -> bool:
    return isinstance(value, bool)


def _is_missing(value: object) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # array-like values are not missing scalars
        return False


def _as_day(value: date) -> date:
    """The calendar day of a date or datetime."""
    return value.date() if isinstance(value, datetime) else value
