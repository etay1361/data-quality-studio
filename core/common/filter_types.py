"""Contracts of Filters & Sorting (PRODUCT_SPEC.md, section 8.1; Phase 5, Milestone 5.2).

A ``FilterConfig`` is one global AND or OR over typed ``FilterCondition``s (no nested
groups) plus multi-column ``SortKey``s. Operators depend on the column's stored type
(``OPERATORS``), never on an inferred likely type: a text column holding numbers is
filtered as text, and Cleaning's Convert type is the way to filter it as numbers.

Values are typed: numbers are ``int``, ``float``, or ``Decimal`` (finite), text is
``str`` (exact: case and spaces kept), dates are ``date`` (a whole calendar day) or
``datetime`` (an exact moment; with an offset only for a column with a time zone).
``to_config`` / ``from_config`` turn a configuration into the frozen mapping stored
with results, and back.

Missing values (approved): only "is missing" and "is not missing" select missing
cells; every other condition, positive or negative, never matches one.
"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from core.common.analysis_types import frozen_config
from core.common.data_types import ColumnKind


class FilterLogic(StrEnum):
    AND = "and"
    OR = "or"

    @property
    def label(self) -> str:
        return "All conditions (AND)" if self is FilterLogic.AND else "Any condition (OR)"


class FilterOperator(StrEnum):
    IS_MISSING = "is_missing"
    IS_NOT_MISSING = "is_not_missing"
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    LESS_THAN = "less_than"
    AT_MOST = "at_most"
    GREATER_THAN = "greater_than"
    AT_LEAST = "at_least"
    BETWEEN = "between"
    ONE_OF = "one_of"
    NOT_ONE_OF = "not_one_of"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    IS_BLANK = "is_blank"
    IS_NOT_BLANK = "is_not_blank"
    IS_TRUE = "is_true"
    IS_FALSE = "is_false"
    ON = "on"
    BEFORE = "before"
    AFTER = "after"
    ON_OR_BEFORE = "on_or_before"
    ON_OR_AFTER = "on_or_after"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def operands(self) -> int:
        """0: no value; 1: one value; 2: two bounds (between); -1: a list of values."""
        if self in _NO_VALUE:
            return 0
        if self is FilterOperator.BETWEEN:
            return 2
        if self in (FilterOperator.ONE_OF, FilterOperator.NOT_ONE_OF):
            return -1
        return 1


_LABELS: Final = {
    FilterOperator.IS_MISSING: "is missing",
    FilterOperator.IS_NOT_MISSING: "is not missing",
    FilterOperator.EQUALS: "equals",
    FilterOperator.NOT_EQUALS: "does not equal",
    FilterOperator.LESS_THAN: "is less than",
    FilterOperator.AT_MOST: "is at most",
    FilterOperator.GREATER_THAN: "is greater than",
    FilterOperator.AT_LEAST: "is at least",
    FilterOperator.BETWEEN: "is between",
    FilterOperator.ONE_OF: "is one of",
    FilterOperator.NOT_ONE_OF: "is not one of",
    FilterOperator.CONTAINS: "contains",
    FilterOperator.NOT_CONTAINS: "does not contain",
    FilterOperator.STARTS_WITH: "starts with",
    FilterOperator.ENDS_WITH: "ends with",
    FilterOperator.IS_BLANK: "is blank",
    FilterOperator.IS_NOT_BLANK: "is not blank",
    FilterOperator.IS_TRUE: "is true",
    FilterOperator.IS_FALSE: "is false",
    FilterOperator.ON: "is on",
    FilterOperator.BEFORE: "is before",
    FilterOperator.AFTER: "is after",
    FilterOperator.ON_OR_BEFORE: "is on or before",
    FilterOperator.ON_OR_AFTER: "is on or after",
}
_NO_VALUE: Final = frozenset(
    {
        FilterOperator.IS_MISSING,
        FilterOperator.IS_NOT_MISSING,
        FilterOperator.IS_BLANK,
        FilterOperator.IS_NOT_BLANK,
        FilterOperator.IS_TRUE,
        FilterOperator.IS_FALSE,
    }
)
TEXT_OPERATORS: Final = frozenset(
    {
        FilterOperator.EQUALS,
        FilterOperator.NOT_EQUALS,
        FilterOperator.CONTAINS,
        FilterOperator.NOT_CONTAINS,
        FilterOperator.STARTS_WITH,
        FilterOperator.ENDS_WITH,
        FilterOperator.ONE_OF,
        FilterOperator.NOT_ONE_OF,
        FilterOperator.IS_BLANK,
        FilterOperator.IS_NOT_BLANK,
    }
)
_MISSING: Final = (FilterOperator.IS_MISSING, FilterOperator.IS_NOT_MISSING)
_TEXT: Final = (
    FilterOperator.EQUALS,
    FilterOperator.NOT_EQUALS,
    FilterOperator.CONTAINS,
    FilterOperator.NOT_CONTAINS,
    FilterOperator.STARTS_WITH,
    FilterOperator.ENDS_WITH,
    FilterOperator.ONE_OF,
    FilterOperator.NOT_ONE_OF,
    FilterOperator.IS_BLANK,
    FilterOperator.IS_NOT_BLANK,
)
_NUMBER: Final = (
    FilterOperator.EQUALS,
    FilterOperator.NOT_EQUALS,
    FilterOperator.LESS_THAN,
    FilterOperator.AT_MOST,
    FilterOperator.GREATER_THAN,
    FilterOperator.AT_LEAST,
    FilterOperator.BETWEEN,
    FilterOperator.ONE_OF,
    FilterOperator.NOT_ONE_OF,
)
_DATE: Final = (
    FilterOperator.ON,
    FilterOperator.BEFORE,
    FilterOperator.AFTER,
    FilterOperator.ON_OR_BEFORE,
    FilterOperator.ON_OR_AFTER,
    FilterOperator.BETWEEN,
)
# The approved operator table (Milestone 5.2, D1): by stored column type.
OPERATORS: Final[Mapping[ColumnKind, tuple[FilterOperator, ...]]] = {
    ColumnKind.INTEGER: (*_NUMBER, *_MISSING),
    ColumnKind.DECIMAL: (*_NUMBER, *_MISSING),
    ColumnKind.TEXT: (*_TEXT, *_MISSING),
    ColumnKind.BOOLEAN: (FilterOperator.IS_TRUE, FilterOperator.IS_FALSE, *_MISSING),
    ColumnKind.DATETIME: (*_DATE, *_MISSING),
    ColumnKind.MIXED: (*_TEXT, *_MISSING),  # text cells only (D4)
    ColumnKind.OTHER: (*_TEXT, *_MISSING),  # text cells only (D4)
    ColumnKind.EMPTY: _MISSING,
}


@dataclass(frozen=True)
class ColumnInfo:
    """What filtering needs to know about a column: its stored type and time zone."""

    name: str
    kind: ColumnKind
    timezone: str | None = None


@dataclass(frozen=True)
class FilterCondition:
    """One condition. ``value`` is the single value or a between's lower bound,
    ``upper`` a between's upper bound, ``values`` the list of "is one of"."""

    column: str
    operator: FilterOperator
    value: Any = None
    upper: Any = None
    values: tuple[Any, ...] = ()
    ignore_case: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.column, str) or not self.column:
            raise ValueError("a condition needs a column")
        operator = FilterOperator(self.operator)
        object.__setattr__(self, "operator", operator)
        object.__setattr__(self, "values", tuple(self.values))
        if not isinstance(self.ignore_case, bool):
            raise TypeError("ignore_case must be True or False")
        shape = operator.operands
        given = (self.value is not None, self.upper is not None, bool(self.values))
        expected = {0: (False, False, False), 1: (True, False, False), 2: (True, True, False)}
        if shape == -1:
            if given != (False, False, True):
                raise ValueError(f'"{operator.label}" needs a list of values')
        elif given != expected[shape]:
            raise ValueError(f'"{operator.label}" takes {_operand_text(shape)}')
        for value in (self.value, self.upper, *self.values):
            _check_value(value)
        # finite, immutable values only (NaN, infinities, and NaT are refused)
        frozen_config({"value": self.value, "upper": self.upper, "values": self.values})

    def describe(self) -> str:
        label = self.operator.label
        if self.operator.operands == 0:
            text = f"{self.column} {label}"
        elif self.operator is FilterOperator.BETWEEN:
            text = f"{self.column} {label} {_shown(self.value)} and {_shown(self.upper)}"
        elif self.operator.operands == -1:
            text = f"{self.column} {label} {', '.join(_shown(v) for v in self.values)}"
        else:
            text = f"{self.column} {label} {_shown(self.value)}"
        return text + (" (ignoring case)" if self.ignore_case else "")


@dataclass(frozen=True)
class SortKey:
    column: str
    descending: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.column, str) or not self.column:
            raise ValueError("a sort key needs a column")
        if not isinstance(self.descending, bool):
            raise TypeError("descending must be True or False")

    def describe(self) -> str:
        return f"{self.column} {'↓' if self.descending else '↑'}"


@dataclass(frozen=True)
class FilterConfig:
    """One global AND/OR over the conditions, then the sort keys in priority order."""

    logic: FilterLogic = FilterLogic.AND
    conditions: tuple[FilterCondition, ...] = ()
    sort: tuple[SortKey, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "logic", FilterLogic(self.logic))
        object.__setattr__(self, "conditions", tuple(self.conditions))
        object.__setattr__(self, "sort", tuple(self.sort))
        columns = [key.column for key in self.sort]
        if len(columns) != len(set(columns)):
            raise ValueError("each column can be sorted by only once")

    def describe(self) -> str:
        """For example "city is one of Paris, Rome AND amount is at least 10; sorted by …"."""
        if self.conditions:
            joiner = f" {self.logic.value.upper()} "
            text = joiner.join(condition.describe() for condition in self.conditions)
        else:
            text = "All rows"
        if self.sort:
            text += "; sorted by " + ", ".join(key.describe() for key in self.sort)
        return text

    def to_config(self) -> Mapping[str, Any]:
        """The frozen mapping stored with a result (the applied settings)."""
        return frozen_config(
            {
                "logic": self.logic.value,
                "conditions": [
                    {
                        "column": c.column,
                        "operator": c.operator.value,
                        "value": c.value,
                        "upper": c.upper,
                        "values": list(c.values),
                        "ignore_case": c.ignore_case,
                    }
                    for c in self.conditions
                ],
                "sort": [{"column": k.column, "descending": k.descending} for k in self.sort],
            }
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "FilterConfig":
        return cls(
            logic=FilterLogic(config.get("logic", FilterLogic.AND)),
            conditions=tuple(
                FilterCondition(
                    column=c["column"],
                    operator=FilterOperator(c["operator"]),
                    value=c.get("value"),
                    upper=c.get("upper"),
                    values=tuple(c.get("values", ())),
                    ignore_case=bool(c.get("ignore_case", False)),
                )
                for c in config.get("conditions", ())
            ),
            sort=tuple(
                SortKey(k["column"], bool(k.get("descending", False)))
                for k in config.get("sort", ())
            ),
        )


def _check_value(value: object) -> None:
    if value is None or isinstance(value, str):
        return
    if isinstance(value, bool):
        raise TypeError("true/false conditions use the operators is true and is false")
    if isinstance(value, int | float | Decimal | dt.date):
        return
    raise TypeError(f"{type(value).__name__} values cannot be used in a filter")


def _shown(value: object) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    return str(value)


def _operand_text(shape: int) -> str:
    return {0: "no value", 1: "one value", 2: "two values"}[shape]
