"""Figures of the Visualizations work area, drawn only from a chart's chart data.

A figure is built from the bounded chart data and the chart's settings (never from the
source rows), so a live chart and a saved one are drawn the same way, and a saved one
is drawn again exactly from its snapshot. Shared styling comes from ``ui.charts``:
the dark tokens, palette slots in their fixed order (slot 1 for one series, never
cycled: the chart data holds at most 8 series, 3 on a scatter chart, Other included),
a legend whenever there are two or more series, and no 3D or animation. Labels from user
data are escaped. Values are exact in the chart data and hover text; only the plotted
copy is floating point. Dates are drawn at their local wall-clock time; the axis title
names the zone.

PNG: Plotly's own "Download plot as PNG" button renders the figure in the browser
(``png_config``), on the chart's own background, at twice the size.
"""

import math
import re
from decimal import Decimal
from typing import Any, Final

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from core.common.chart_types import BarMode, ChartConfig, ChartType, Orientation, XAxis
from ui.charts import CHART_CONFIG, base_layout, escape_label
from ui.styles import CHART_PALETTE, CORE_COLORS

HEIGHT: Final = 420
MARKER_PX: Final = 8


def png_config(title: str) -> dict[str, Any]:
    """The Plotly configuration with a PNG download named after the chart."""
    name = re.sub(r"[^A-Za-z0-9 _.-]+", "", title).strip()[:80] or "chart"
    return {
        **CHART_CONFIG,
        "toImageButtonOptions": {"format": "png", "filename": name, "scale": 2},
    }


def exact(value: object) -> str:
    """A value as stored, for hover text."""
    if value is None or value is pd.NA or value is pd.NaT:
        return "missing"
    if isinstance(value, float) and math.isnan(value):
        return "missing"
    if isinstance(value, bool | np.bool_):
        return str(bool(value))
    if isinstance(value, int | np.integer):
        return f"{int(value):,}"
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float | np.floating):
        return f"{float(value):,.10g}"
    if isinstance(value, pd.Timestamp):
        return value.isoformat(sep=" ")
    return str(value)


def _floats(values) -> list:
    out = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):  # too large values are not drawn
            number = math.nan
        out.append(None if math.isnan(number) or math.isinf(number) else number)
    return out


def _local(values: pd.Series) -> pd.Series:
    """Date/times at their local wall-clock time (the zone goes in the axis title)."""
    if isinstance(values.dtype, pd.DatetimeTZDtype):
        return values.dt.tz_localize(None)
    return values


def _layout(config: ChartConfig, *, x_title: str, y_title: str, legend: bool) -> dict:
    layout = base_layout(x_title=x_title, y_title=y_title, height=HEIGHT)
    layout.update(
        title={
            "text": escape_label(config.display_title),
            "x": 0,
            "font": {"size": 16, "color": CORE_COLORS["text_primary"]},
        },
        margin={"l": 8, "r": 16, "t": 56, "b": 8},
        paper_bgcolor=CORE_COLORS["background"],  # also the PNG's background
        plot_bgcolor=CORE_COLORS["background"],
        showlegend=legend,
        legend={"font": {"color": CORE_COLORS["text_muted"]}, "orientation": "h", "y": -0.2},
    )
    return layout


def figure(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    """The figure of a chart from its chart data and settings."""
    build = {
        ChartType.BAR: _bar,
        ChartType.LINE: _line,
        ChartType.SCATTER: _scatter,
        ChartType.HISTOGRAM: _histogram,
        ChartType.BOX: _box,
        ChartType.DONUT: _donut,
    }[config.chart_type]
    return build(config, data, details)


def undrawn_values(config: ChartConfig, data: pd.DataFrame) -> int:
    """Bar and Line values that exist but cannot be drawn (beyond floating point, or not
    finite), so the page can say so instead of leaving them out silently."""
    if config.chart_type not in (ChartType.BAR, ChartType.LINE):
        return 0
    name = _measure_name(config)
    if name not in data.columns:
        return 0
    values = data[name]
    present = [
        v
        for v in values
        if not (v is None or v is pd.NA or (isinstance(v, float) and math.isnan(v)))
    ]
    return sum(1 for drawn in _floats(present) if drawn is None)


def export_figure(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    """The same figure laid out for a PNG file: room around the title, axes, and legend,
    on the chart's background (Kaleido draws it at 1,200 × 700, twice the resolution)."""
    exported = figure(config, data, details)
    exported.update_layout(
        width=1_200,
        height=700,
        margin={"l": 72, "r": 48, "t": 88, "b": 72},
        title={"x": 0.02, "xanchor": "left", "font": {"size": 22}},
        font={"size": 15},
        legend={"y": -0.16},
    )
    return exported


def _measure_name(config: ChartConfig) -> str:
    """The plotted values' column: a measure's name, or the column drawn as it is."""
    return config.value_name


def _series(
    data: pd.DataFrame, column: str, details: dict
) -> list[tuple[str | None, pd.DataFrame]]:
    if column not in data.columns:
        return [(None, data)]
    order = list(details.get("series_order") or dict.fromkeys(data[column].tolist()))
    return [(name, data[data[column] == name]) for name in order]


def _bar(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    measure = _measure_name(config)
    parts = _series(data, "Series", details)
    horizontal = config.orientation is Orientation.HORIZONTAL
    fig = go.Figure()
    for slot, (name, part) in enumerate(parts):
        labels = [escape_label(c) for c in part["Category"]]
        values = _floats(part[measure])
        hover = [
            f"{escape_label(c)}{'' if name is None else '<br>' + escape_label(name)}"
            f"<br>{escape_label(measure)}: {escape_label(exact(v))}"
            for c, v in zip(part["Category"], part[measure], strict=True)
        ]
        fig.add_bar(
            x=values if horizontal else labels,
            y=labels if horizontal else values,
            orientation="h" if horizontal else "v",
            name=escape_label(name) if name is not None else escape_label(measure),
            marker_color=CHART_PALETTE[slot],
            hovertext=hover,
            hoverinfo="text",
        )
    order = [escape_label(c) for c in details.get("category_order", [])]
    layout = _layout(
        config,
        x_title=measure if horizontal else config.category,
        y_title=config.category if horizontal else measure,
        legend=len(parts) > 1,
    )
    category_axis = {"type": "category", "categoryorder": "array", "categoryarray": order}
    if horizontal:
        layout["yaxis"].update(category_axis, autorange="reversed")
    else:
        layout["xaxis"].update(category_axis)
    layout["barmode"] = "stack" if config.bar_mode is BarMode.STACKED else "group"
    fig.update_layout(layout)
    return fig


def _line(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    measure = _measure_name(config)
    parts = _series(data, "Series", details)
    dated = config.x_axis is XAxis.DATE
    periods = "Status" in data.columns  # Trend periods; existing dates have no status
    fig = go.Figure()
    for slot, (name, part) in enumerate(parts):
        xs = _local(part["X"]) if dated else _floats(part["X"])
        hover = [
            f"{escape_label(label)}{'' if name is None else '<br>' + escape_label(name)}"
            f"<br>{escape_label(measure)}: {escape_label(exact(v))}"
            + (f"<br>{escape_label(status)}" if periods else "")
            for label, v, status in zip(
                part["X label"],
                part[measure],
                part["Status"] if periods else part["X label"],
                strict=True,
            )
        ]
        fig.add_scatter(
            x=list(xs),
            y=_floats(part[measure]),
            mode="lines+markers",
            name=escape_label(name) if name is not None else escape_label(measure),
            line={"color": CHART_PALETTE[slot], "width": 2},
            marker={"size": MARKER_PX, "color": CHART_PALETTE[slot]},
            connectgaps=False,  # a missing value is a gap, never a line through it
            hovertext=hover,
            hoverinfo="text",
        )
    zone = details.get("zone")
    x_title = f"{config.x} ({zone})" if dated and zone else config.x
    fig.update_layout(_layout(config, x_title=x_title, y_title=measure, legend=len(parts) > 1))
    return fig


def _scatter(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    parts = _series(data, "Color", details)
    fig = go.Figure()
    dated = pd.api.types.is_datetime64_any_dtype(data["X"].dtype)
    for slot, (name, part) in enumerate(parts):
        xs = list(_local(part["X"])) if dated else _floats(part["X"])
        hover = [
            f"Row {row:,}<br>{escape_label(config.x)}: {escape_label(exact(x))}"
            f"<br>{escape_label(config.y)}: {escape_label(exact(y))}"
            + ("" if name is None else f"<br>{escape_label(name)}")
            for row, x, y in zip(part["Row"], part["X"], part["Y"], strict=True)
        ]
        fig.add_scatter(
            x=xs,
            y=_floats(part["Y"]),
            mode="markers",
            name=escape_label(name) if name is not None else escape_label(config.y),
            marker={"size": MARKER_PX, "color": CHART_PALETTE[slot], "opacity": 0.8},
            hovertext=hover,
            hoverinfo="text",
        )
    fig.update_layout(_layout(config, x_title=config.x, y_title=config.y, legend=len(parts) > 1))
    return fig


def _histogram(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    hover = [
        f"{escape_label(b)}<br>Count: {c:,}<br>{s:.1f}% of values"
        for b, c, s in zip(data["Bin"], data["Count"], data["Share (%)"], strict=True)
    ]
    fig = go.Figure()
    fig.add_bar(
        x=list(data["Bin"]),
        y=_floats(data["Count"]),
        marker_color=CHART_PALETTE[0],
        hovertext=hover,
        hoverinfo="text",
    )
    layout = _layout(config, x_title=config.value, y_title="Count", legend=False)
    layout["xaxis"].update(type="category")
    layout["bargap"] = 0.05
    fig.update_layout(layout)
    return fig


def _box(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    stats = data[(data["Row type"] == "Statistics") & (data["Count"].fillna(0) > 0)]
    outliers = data[data["Row type"] == "Outlier"]
    fig = go.Figure()
    labels = [escape_label(g) for g in stats["Group"]]
    fig.add_box(
        x=labels,
        q1=_floats(stats["Q1"]),
        median=_floats(stats["Median"]),
        q3=_floats(stats["Q3"]),
        lowerfence=_floats(stats["Lower whisker"]),
        upperfence=_floats(stats["Upper whisker"]),
        mean=_floats(stats["Mean"]),
        boxpoints=False,
        name=escape_label(config.value),
        marker_color=CHART_PALETTE[0],
        line={"color": CHART_PALETTE[0]},
        fillcolor="rgba(57,135,229,0.25)",
        hoverinfo="x+y",
    )
    if len(outliers):
        fig.add_scatter(
            x=[escape_label(g) for g in outliers["Group"]],
            y=_floats(outliers["Value"]),
            mode="markers",
            name="Outliers",
            marker={"size": 6, "color": CHART_PALETTE[0], "opacity": 0.6},
            hovertext=[f"Outlier: {exact(v)}" for v in outliers["Value"]],
            hoverinfo="text",
        )
    layout = _layout(config, x_title=config.category or "", y_title=config.value, legend=False)
    order = [escape_label(g) for g in details.get("category_order", list(stats["Group"]))]
    layout["xaxis"].update(type="category", categoryorder="array", categoryarray=order)
    fig.update_layout(layout)
    return fig


def _donut(config: ChartConfig, data: pd.DataFrame, details: dict) -> go.Figure:
    measure = _measure_name(config)
    shown = data[data["Share (%)"].notna()]
    fig = go.Figure()
    fig.add_pie(
        labels=[escape_label(c) for c in shown["Category"]],
        values=_floats(shown["Share (%)"]),  # shares are always drawable
        hole=0.55,
        sort=False,
        direction="clockwise",
        marker={
            "colors": list(CHART_PALETTE[: len(shown)]),
            "line": {"color": CORE_COLORS["background"], "width": 2},
        },
        hovertext=[
            f"{escape_label(c)}<br>{escape_label(measure)}: {escape_label(exact(v))}"
            f"<br>{s:.1f}% of the total"
            for c, v, s in zip(shown["Category"], shown[measure], shown["Share (%)"], strict=True)
        ],
        hoverinfo="text",
        textinfo="percent",
    )
    fig.update_layout(_layout(config, x_title="", y_title="", legend=len(shown) > 1))
    return fig
