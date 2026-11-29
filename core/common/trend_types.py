"""Contracts of Trend Analysis (PRODUCT_SPEC.md, section 8.4; Milestone 5.5).

A ``TrendConfig`` names what it reads (``InputChoice``), a Date/time column, a period
(day, ISO week, month, quarter, or year), one or more Group By ``Measure``s computed per
period, and two optional derived results: period-over-period change (absolute and
percentage) and a trailing moving average over a number of periods.

The result has one row per period from the first dated period to the last, gaps
included, with fixed columns ``Period`` (its label), ``Period start``, and ``Status``
(Complete, Partial, or No data), then the measures, then the derived columns. Names of
derived columns follow from the measure names (``derived_names``).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import InputChoice, frozen_config

PERIOD_COLUMN: Final = "Period"
START_COLUMN: Final = "Period start"
STATUS_COLUMN: Final = "Status"
FIXED_COLUMNS: Final = (PERIOD_COLUMN, START_COLUMN, STATUS_COLUMN)
MAX_WINDOW: Final = 366
MAX_PERIODS: Final = 100_000


class Period(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"

    @property
    def label(self) -> str:
        return {
            Period.DAY: "Day",
            Period.WEEK: "Week (ISO, Monday to Sunday)",
            Period.MONTH: "Month",
            Period.QUARTER: "Quarter",
            Period.YEAR: "Year",
        }[self]

    @property
    def adjective(self) -> str:
        return {
            Period.DAY: "Daily",
            Period.WEEK: "Weekly",
            Period.MONTH: "Monthly",
            Period.QUARTER: "Quarterly",
            Period.YEAR: "Yearly",
        }[self]


class PeriodStatus(StrEnum):
    COMPLETE = "Complete"
    PARTIAL = "Partial"  # the data begins or ends inside it
    NO_DATA = "No data"  # no dated row falls in it


# Measures whose value over no rows is 0 (a count), not missing.
COUNTS: Final = frozenset(
    {AggFunction.ROW_COUNT, AggFunction.NON_NULL_COUNT, AggFunction.DISTINCT_COUNT}
)


def change_name(measure: str) -> str:
    return f"{measure} change"


def percent_name(measure: str) -> str:
    return f"{measure} % change"


def average_name(measure: str, window: int) -> str:
    return f"{measure} moving average ({window})"


@dataclass(frozen=True)
class TrendConfig:
    """The date column, period, measures, derived results, and the input read."""

    date_column: str = ""
    period: Period = Period.MONTH
    measures: tuple[Measure, ...] = ()
    changes: bool = False
    window: int = 0  # 0: no moving average; else 2 to MAX_WINDOW periods
    input: InputChoice = InputChoice.SOURCE

    def __post_init__(self) -> None:
        object.__setattr__(self, "period", Period(self.period))
        object.__setattr__(self, "measures", tuple(self.measures))
        object.__setattr__(self, "input", InputChoice(self.input))
        if not isinstance(self.date_column, str):
            raise TypeError("the date column is named by text")
        if not isinstance(self.changes, bool):
            raise TypeError("changes is on or off")
        if isinstance(self.window, bool) or not isinstance(self.window, int):
            raise TypeError("the moving-average window is a whole number")
        if self.window != 0 and not 2 <= self.window <= MAX_WINDOW:
            raise ValueError(f"a moving average covers 2 to {MAX_WINDOW} periods")
        for measure in self.measures:
            if not isinstance(measure, Measure):
                raise TypeError(f"not a measure: {measure!r}")

    def derived_names(self, numeric: Mapping[str, bool] | None = None) -> tuple[str, ...]:
        """The derived columns, in order, for the measures ``numeric`` marks as numbers
        (all measures when not given; Minimum and Maximum of dates get none)."""
        names: list[str] = []
        for measure in self.measures:
            if numeric is not None and not numeric.get(measure.name, False):
                continue
            if self.changes:
                names += [change_name(measure.name), percent_name(measure.name)]
            if self.window:
                names.append(average_name(measure.name, self.window))
        return tuple(names)

    def describe(self) -> str:
        """For example "Monthly by order date: Sum of amount · change · 3-period moving
        average · reads the source"."""
        measures = "; ".join(m.describe() for m in self.measures) or "(no measures)"
        parts = [f"{self.period.adjective} by {self.date_column or '(no date column)'}: {measures}"]
        if self.changes:
            parts.append("period-over-period change")
        if self.window:
            parts.append(f"{self.window}-period moving average")
        reads = "applied filters" if self.input is InputChoice.APPLIED_FILTERS else "source"
        parts.append(f"reads the {reads}")
        return " · ".join(parts)

    def to_config(self) -> Mapping[str, Any]:
        return frozen_config(
            {
                "input": self.input.value,
                "date_column": self.date_column,
                "period": self.period.value,
                "measures": [
                    {"function": m.function.value, "column": m.column, "name": m.name}
                    for m in self.measures
                ],
                "changes": self.changes,
                "window": self.window,
            }
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "TrendConfig":
        return cls(
            date_column=config.get("date_column", ""),
            period=Period(config.get("period", Period.MONTH)),
            measures=tuple(
                Measure(AggFunction(m["function"]), m.get("column"), m["name"])
                for m in config.get("measures", ())
            ),
            changes=bool(config.get("changes", False)),
            window=int(config.get("window", 0)),
            input=InputChoice(config.get("input", InputChoice.SOURCE)),
        )
