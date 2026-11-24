"""Contracts of Group By & Aggregations (PRODUCT_SPEC.md, section 8.2; Milestone 5.3).

A ``GroupConfig`` names what it reads (``InputChoice``: the selected source, or that
source's applied filters), one or more grouping columns, and one or more ``Measure``s.
A measure is an aggregation function, the column it reads (none for Row count), and the
name of its output column. The input choice is part of the settings, so changing it is a
settings change (Milestone 5.2 review).

Functions by stored column type (``FUNCTIONS``), never by an inferred likely type, so
text holding numbers is not summed until Cleaning's Convert type makes it numbers:

- Row count: every row of the group, missing cells included (no column).
- Non-null count and Distinct count: any column.
- Sum, Average, Median, Standard deviation: Integer and Decimal columns.
- Minimum and Maximum: Integer, Decimal, and Date/time columns.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from core.common.analysis_types import InputChoice, frozen_config
from core.common.data_types import ColumnKind

MAX_OUTPUT_NAME: Final = 100


class AggFunction(StrEnum):
    ROW_COUNT = "row_count"
    NON_NULL_COUNT = "non_null_count"
    DISTINCT_COUNT = "distinct_count"
    SUM = "sum"
    MEAN = "mean"
    MIN = "min"
    MAX = "max"
    MEDIAN = "median"
    STD = "std"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def needs_column(self) -> bool:
        return self is not AggFunction.ROW_COUNT

    def default_name(self, column: str | None) -> str:
        """The output column's name unless one is given: "Sum of amount", "Row count"."""
        return self.label if column is None else f"{self.label} of {column}"


_LABELS: Final = {
    AggFunction.ROW_COUNT: "Row count",
    AggFunction.NON_NULL_COUNT: "Non-null count",
    AggFunction.DISTINCT_COUNT: "Distinct count",
    AggFunction.SUM: "Sum",
    AggFunction.MEAN: "Average",
    AggFunction.MIN: "Minimum",
    AggFunction.MAX: "Maximum",
    AggFunction.MEDIAN: "Median",
    AggFunction.STD: "Standard deviation",
}
_NUMBERS: Final = frozenset({ColumnKind.INTEGER, ColumnKind.DECIMAL})
_EVERY_KIND: Final = frozenset(ColumnKind)
# The column types each function accepts (by stored type).
FUNCTIONS: Final[Mapping[AggFunction, frozenset[ColumnKind]]] = {
    AggFunction.ROW_COUNT: frozenset(),  # no column
    AggFunction.NON_NULL_COUNT: _EVERY_KIND,
    AggFunction.DISTINCT_COUNT: _EVERY_KIND,
    AggFunction.SUM: _NUMBERS,
    AggFunction.MEAN: _NUMBERS,
    AggFunction.MEDIAN: _NUMBERS,
    AggFunction.STD: _NUMBERS,
    AggFunction.MIN: _NUMBERS | {ColumnKind.DATETIME},
    AggFunction.MAX: _NUMBERS | {ColumnKind.DATETIME},
}


def functions_for(kind: ColumnKind) -> tuple[AggFunction, ...]:
    """The functions that apply to a column of this stored type, in the standard order."""
    return tuple(f for f in AggFunction if ColumnKind(kind) in FUNCTIONS[f])


@dataclass(frozen=True)
class Measure:
    """One output column: ``function`` of ``column`` (None for Row count), named ``name``."""

    function: AggFunction
    column: str | None
    name: str

    def __post_init__(self) -> None:
        function = AggFunction(self.function)
        object.__setattr__(self, "function", function)
        if function.needs_column:
            if not isinstance(self.column, str) or not self.column:
                raise ValueError(f"{function.label} needs a column")
        elif self.column is not None:
            raise ValueError("Row count counts rows and takes no column")
        if not isinstance(self.name, str):
            raise TypeError("an output name must be text")

    def describe(self) -> str:
        default = self.function.default_name(self.column)
        return default if self.name == default else f"{default} as “{self.name}”"


@dataclass(frozen=True)
class GroupConfig:
    """Grouping columns in order, the measures in order, and the input read."""

    by: tuple[str, ...] = ()
    measures: tuple[Measure, ...] = ()
    input: InputChoice = InputChoice.SOURCE

    def __post_init__(self) -> None:
        object.__setattr__(self, "by", tuple(self.by))
        object.__setattr__(self, "measures", tuple(self.measures))
        object.__setattr__(self, "input", InputChoice(self.input))
        if any(not isinstance(column, str) or not column for column in self.by):
            raise ValueError("grouping columns are named by text")
        if len(self.by) != len(set(self.by)):
            raise ValueError("each column can be a grouping column only once")

    def describe(self) -> str:
        """For example "By city, region: Row count; Sum of amount · applied filters"."""
        by = ", ".join(self.by) or "(no grouping column)"
        measures = "; ".join(m.describe() for m in self.measures) or "(no measures)"
        reads = "applied filters" if self.input is InputChoice.APPLIED_FILTERS else "source"
        return f"By {by}: {measures} · reads the {reads}"

    def output_names(self) -> tuple[str, ...]:
        return (*self.by, *(m.name for m in self.measures))

    def to_config(self) -> Mapping[str, Any]:
        """The frozen mapping stored with a result (the applied settings)."""
        return frozen_config(
            {
                "input": self.input.value,
                "by": list(self.by),
                "measures": [
                    {"function": m.function.value, "column": m.column, "name": m.name}
                    for m in self.measures
                ],
            }
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "GroupConfig":
        return cls(
            by=tuple(config.get("by", ())),
            measures=tuple(
                Measure(AggFunction(m["function"]), m.get("column"), m["name"])
                for m in config.get("measures", ())
            ),
            input=InputChoice(config.get("input", InputChoice.SOURCE)),
        )
