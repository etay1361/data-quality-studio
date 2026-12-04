"""Contracts of Visualizations (PRODUCT_SPEC.md, section 8.5; Milestone 5.6).

A ``ChartConfig`` holds every setting of one chart: its type, what it reads
(``ChartSource``: the selected source, its applied filters, the latest Group By or
Trend Analysis result, or a saved table), its columns by role, an optional Group By
``Measure``, and the chart-specific options. Only the fields a chart type uses are
read; ``chart_problems`` (core.analysis.charts) says which are missing or do not fit.

A chart is drawn from its chart data (one bounded table computed on the server), which
is also what users see and export as the chart's underlying data and what a saved
chart keeps, so a saved figure can always be drawn again exactly.

Bar, Line, and Donut charts either calculate a measure (``PlotMode.MEASURE``: rows are
grouped and a Group By measure is computed per category) or plot existing values
(``PlotMode.VALUES``, v1.0.0: the ``y`` column is drawn as it is, one row per category,
so nothing is aggregated, combined, or changed). Saved settings without a plot mode are
measure charts, as they were.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from core.common.aggregation_types import AggFunction, Measure
from core.common.analysis_types import frozen_config
from core.common.trend_types import Period

MAX_SERIES: Final = 8  # palette slots, Other included
MAX_SCATTER_SERIES: Final = 3  # colours on a scatter chart, Other included
MAX_DONUT_SLICES: Final = 8  # Other included
MAX_SCATTER_POINTS: Final = 10_000
MAX_OUTLIER_POINTS: Final = 1_000
WINDOW_SIZES: Final = (5, 50)  # categories or groups shown at once
DEFAULT_WINDOW: Final = 20
BIN_COUNTS: Final = (5, 100)
MAX_BINS: Final = 500  # a bin width giving more bins is refused
SAMPLE_SEED: Final = 0  # reproducible sampling
MAX_TITLE: Final = 120


class ChartType(StrEnum):
    BAR = "bar"
    LINE = "line"
    SCATTER = "scatter"
    HISTOGRAM = "histogram"
    BOX = "box"
    DONUT = "donut"

    @property
    def label(self) -> str:
        return self.value.capitalize()


class SourceChoice(StrEnum):
    SOURCE = "source"  # the page's selected source
    APPLIED_FILTERS = "applied_filters"  # that source's current applied filters
    GROUP_BY = "group_by"  # the latest Group By result
    TRENDS = "trends"  # the latest Trend Analysis result
    SAVED_TABLE = "saved_table"  # a saved table, by ID


@dataclass(frozen=True)
class ChartSource:
    choice: SourceChoice = SourceChoice.SOURCE
    key: str | None = None  # the saved table's ID

    def __post_init__(self) -> None:
        object.__setattr__(self, "choice", SourceChoice(self.choice))
        keyed = self.choice is SourceChoice.SAVED_TABLE
        if keyed != (isinstance(self.key, str) and bool(self.key)):
            raise ValueError("only a saved table is named by an ID")


class PlotMode(StrEnum):
    VALUES = "values"  # draw a column's existing values, one row per category
    MEASURE = "measure"  # group rows and calculate a measure per category

    @property
    def label(self) -> str:
        return {"values": "Plot existing values", "measure": "Calculate a measure"}[self.value]


class Orientation(StrEnum):
    VERTICAL = "vertical"
    HORIZONTAL = "horizontal"


class BarMode(StrEnum):
    GROUPED = "grouped"
    STACKED = "stacked"


class SortOrder(StrEnum):
    VALUE = "value"  # largest first
    CATEGORY = "category"  # in category order (as an ascending sort)


class XAxis(StrEnum):
    DATE = "date"  # Trend Analysis periods
    NUMBER = "number"  # ascending numbers, repeated values aggregated


class Bins(StrEnum):
    AUTO = "auto"
    COUNT = "count"
    WIDTH = "width"


@dataclass(frozen=True)
class ChartConfig:
    """Every setting of one chart (see the module documentation)."""

    chart_type: ChartType = ChartType.BAR
    source: ChartSource = field(default_factory=ChartSource)
    title: str = ""
    category: str = ""  # Bar and Donut categories; Box groups (optional)
    series: str = ""  # Bar and Line series; Scatter colour (optional)
    x: str = ""  # Line and Scatter
    y: str = ""  # Scatter; and the values plotted by Bar, Line, and Donut in VALUES mode
    value: str = ""  # Histogram and Box
    measure: Measure | None = None  # Bar, Line, Donut in MEASURE mode
    plot: PlotMode = PlotMode.MEASURE  # Bar, Line, Donut
    x_axis: XAxis = XAxis.DATE  # Line
    period: Period = Period.MONTH  # Line with a date axis
    orientation: Orientation = Orientation.VERTICAL  # Bar
    bar_mode: BarMode = BarMode.GROUPED  # Bar with series
    sort: SortOrder = SortOrder.VALUE  # Bar and Box
    window: int = DEFAULT_WINDOW  # Bar and Box: categories shown at once
    window_start: int = 0  # Bar and Box: the first ranked category shown (0-based)
    include_other: bool = True  # Bar and Box: one Other for the categories not shown
    bins: Bins = Bins.AUTO  # Histogram
    bin_count: int = 20  # Histogram with Bins.COUNT
    bin_width: str = ""  # Histogram with Bins.WIDTH, as typed (exact)

    def __post_init__(self) -> None:
        for name, kind in (
            ("chart_type", ChartType),
            ("x_axis", XAxis),
            ("period", Period),
            ("orientation", Orientation),
            ("bar_mode", BarMode),
            ("sort", SortOrder),
            ("bins", Bins),
            ("plot", PlotMode),
        ):
            object.__setattr__(self, name, kind(getattr(self, name)))
        if not isinstance(self.source, ChartSource):
            raise TypeError("source must be a ChartSource")
        if self.measure is not None and not isinstance(self.measure, Measure):
            raise TypeError("measure must be a Measure")
        for name in ("title", "category", "series", "x", "y", "value", "bin_width"):
            if not isinstance(getattr(self, name), str):
                raise TypeError(f"{name} must be text")
        for name in ("window", "window_start", "bin_count"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be a whole number")
        if not isinstance(self.include_other, bool):
            raise TypeError("include_other is on or off")

    @property
    def plots_values(self) -> bool:
        """Whether this chart draws existing values (Bar, Line, Donut in VALUES mode)."""
        return self.plot is PlotMode.VALUES and self.chart_type in VALUE_CHARTS

    @property
    def value_name(self) -> str:
        """The name of the plotted values in the chart data (and the value axis)."""
        if self.plots_values:
            return self.y
        return self.measure.name if self.measure is not None else "Row count"

    def default_title(self) -> str:
        """A descriptive title from the settings: the values as named, never a measure
        name the settings do not have."""
        kind = self.chart_type
        if self.plots_values:
            what = self.y or "…"
        else:
            what = self.measure.name if self.measure is not None else "Rows"
        if kind is ChartType.BAR or kind is ChartType.DONUT:
            text = f"{what} by {self.category or '…'}"
        elif kind is ChartType.LINE:
            text = f"{what} over {self.x or '…'}"
        elif kind is ChartType.SCATTER:
            text = f"{self.y or '…'} against {self.x or '…'}"
        elif kind is ChartType.HISTOGRAM:
            text = f"Distribution of {self.value or '…'}"
        else:
            groups = f" by {self.category}" if self.category else ""
            text = f"Spread of {self.value or '…'}{groups}"
        if self.series and kind in (ChartType.BAR, ChartType.LINE, ChartType.SCATTER):
            text += f" and {self.series}"
        return text[:MAX_TITLE]

    @property
    def display_title(self) -> str:
        return self.title.strip() or self.default_title()

    def to_config(self) -> Mapping[str, Any]:
        measure = self.measure
        return frozen_config(
            {
                "chart_type": self.chart_type.value,
                "source": {"choice": self.source.choice.value, "key": self.source.key},
                "title": self.title,
                "category": self.category,
                "series": self.series,
                "x": self.x,
                "y": self.y,
                "value": self.value,
                "measure": None
                if measure is None
                else {
                    "function": measure.function.value,
                    "column": measure.column,
                    "name": measure.name,
                },
                "plot": self.plot.value,
                "x_axis": self.x_axis.value,
                "period": self.period.value,
                "orientation": self.orientation.value,
                "bar_mode": self.bar_mode.value,
                "sort": self.sort.value,
                "window": self.window,
                "window_start": self.window_start,
                "include_other": self.include_other,
                "bins": self.bins.value,
                "bin_count": self.bin_count,
                "bin_width": self.bin_width,
            }
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "ChartConfig":
        values = dict(config)
        source = values.pop("source", None) or {}
        measure = values.pop("measure", None)
        return cls(
            source=ChartSource(source.get("choice", SourceChoice.SOURCE), source.get("key")),
            measure=None
            if measure is None
            else Measure(AggFunction(measure["function"]), measure.get("column"), measure["name"]),
            **{name: value for name, value in values.items() if name in _FIELDS},
        )


_FIELDS: Final = frozenset(ChartConfig.__dataclass_fields__) - {"source", "measure"}
VALUE_CHARTS: Final = frozenset({ChartType.BAR, ChartType.LINE, ChartType.DONUT})


def measure_name(function: AggFunction, column: str | None) -> str:
    """A measure's default name for a chart. A column that already holds a measure (for
    example "Sum of unit_price" from Group By) is quoted, so the name says what is
    calculated: Sum of “Sum of unit_price”, not Sum of Sum of unit_price."""
    plain = function.default_name(column)
    if column is None:
        return plain
    labels = [f.label for f in AggFunction]
    aggregated = any(column == label or column.startswith(f"{label} of ") for label in labels)
    return f"{function.label} of “{column}”" if aggregated else plain
