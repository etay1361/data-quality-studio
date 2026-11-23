"""Shared Plotly styling and chart builders (DESIGN_SYSTEM.md, section 9).

Every chart uses the dark design tokens: plot areas on the page background, text in
the text tokens, hairline solid gridlines in the border color, and data marks in the
approved chart palette. Profiling charts show one series, so they use palette slot 1
and need no legend; the chart title names the series.

Bars follow the mark specification: rounded data ends, a small gap in the background
color between adjacent bars, and at most about 24 px thickness for ranked bars.

Labels from user data are untrusted. Plotly interprets a subset of HTML in text, so
labels are escaped, and long labels are shortened on the axis (the hover text and the
accompanying table show the full value).

Axis terminology (DESIGN_SYSTEM.md, section 12) is the same in charts, hover text, and
the tables beside them: numeric distributions plot the column against ``Frequency``;
category charts plot ``Count`` against the column; date distributions plot the time
unit (``Date``, ``Month``, ``Year``) against ``Record Count``.
"""

import html
from collections.abc import Sequence
from typing import Any, Final

import plotly.graph_objects as go
import streamlit as st

from core.common.data_types import Histogram, PeriodCount
from ui.styles import CHART_PALETTE, CORE_COLORS

SERIES_COLOR: Final = CHART_PALETTE[0]  # slot 1: single-series charts
FONT_FAMILY: Final = "Inter, sans-serif"
CHART_HEIGHT_PX: Final = 300
LABEL_LIMIT: Final = 32
BAR_CORNER_RADIUS_PX: Final = 4
RANKED_BAR_PX: Final = 22
MAX_BAR_PX: Final = 24
TYPICAL_PLOT_WIDTH_PX: Final = 800
# Interactions stay simple: hover, zoom by drag, double-click to reset.
CHART_CONFIG: Final = {"displaylogo": False, "modeBarButtonsToRemove": ["select2d", "lasso2d"]}
AXIS_TITLE_LIMIT: Final = 48

FREQUENCY: Final = "Frequency"
COUNT: Final = "Count"
RECORD_COUNT: Final = "Record Count"
TIME_UNIT_TITLES: Final = {"day": "Date", "month": "Month", "year": "Year"}


def time_unit_title(granularity: str) -> str:
    """Axis and table title for a date distribution period, for example "Month"."""
    return TIME_UNIT_TITLES.get(granularity, granularity.capitalize())


def escape_label(text: object) -> str:
    """Make user text safe for Plotly, which renders some HTML tags in labels."""
    return html.escape(str(text), quote=False)


def shorten(text: object, limit: int = LABEL_LIMIT) -> str:
    """Shorten text for an axis label, marking the cut with an ellipsis."""
    value = " ".join(str(text).split()) or "(blank)"
    return value if len(value) <= limit else value[: limit - 1] + "…"


def base_layout(*, x_title: str, y_title: str, height: int = CHART_HEIGHT_PX) -> dict[str, Any]:
    """Layout settings shared by every chart."""
    axis = {
        "showgrid": True,
        "gridcolor": CORE_COLORS["border"],
        "gridwidth": 1,
        "zeroline": False,
        "showline": True,
        "linecolor": CORE_COLORS["border"],
        "tickfont": {"color": CORE_COLORS["text_muted"], "size": 12},
        "title": {"font": {"color": CORE_COLORS["text_muted"], "size": 12}},
        "automargin": True,
    }
    return {
        "height": height,
        "margin": {"l": 8, "r": 16, "t": 8, "b": 8},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": FONT_FAMILY, "color": CORE_COLORS["text_primary"], "size": 13},
        "showlegend": False,
        "barcornerradius": BAR_CORNER_RADIUS_PX,
        "hoverlabel": {
            "bgcolor": CORE_COLORS["surface_elevated"],
            "bordercolor": CORE_COLORS["border"],
            "font": {"family": FONT_FAMILY, "color": CORE_COLORS["text_primary"], "size": 13},
        },
        "xaxis": {**axis, "title": {**axis["title"], "text": axis_title(x_title)}},
        "yaxis": {**axis, "title": {**axis["title"], "text": axis_title(y_title)}},
    }


def axis_title(text: str) -> str:
    """An axis title from a fixed term or a column name: escaped and kept short."""
    return escape_label(shorten(text, AXIS_TITLE_LIMIT))


def ranked_bar_chart(
    labels: Sequence[object],
    counts: Sequence[int],
    shares: Sequence[float],
    *,
    category_title: str,
) -> go.Figure:
    """Horizontal bars, largest first, for the most frequent values of a column.

    The value axis is ``Count``; the category axis is titled with ``category_title``
    (the column name). Bars are positioned by rank rather than by label, so two long
    values that shorten to the same text never merge into one bar.
    """
    positions = list(range(len(labels)))
    figure = go.Figure(
        go.Bar(
            x=list(counts),
            y=positions,
            orientation="h",
            marker={"color": SERIES_COLOR},
            customdata=[
                [escape_label(label), f"{count:,}", f"{share:.1f}"]
                for label, count, share in zip(labels, counts, shares, strict=True)
            ],
            hovertemplate="%{customdata[0]}<br>Count: %{customdata[1]} (%{customdata[2]}%)"
            "<extra></extra>",
        )
    )
    layout = base_layout(
        x_title=COUNT, y_title=category_title, height=56 + 36 * max(1, len(labels))
    )
    layout["yaxis"].update(
        tickvals=positions,
        ticktext=[escape_label(shorten(label)) for label in labels],
        autorange="reversed",
        showgrid=False,
    )
    layout["bargap"] = 1 - RANKED_BAR_PX / 36
    figure.update_layout(**layout)
    return figure


def value_bar_chart(values: Sequence[object], counts: Sequence[int], *, x_title: str) -> go.Figure:
    """Vertical bars for exact values in their natural order (small integer columns).

    ``x_title`` is the column name; the vertical axis is ``Frequency``.
    """
    figure = go.Figure(
        go.Bar(
            x=[str(value) for value in values],
            y=list(counts),
            marker={"color": SERIES_COLOR},
            customdata=[f"{count:,}" for count in counts],
            hovertemplate="%{x}<br>Frequency: %{customdata}<extra></extra>",
        )
    )
    layout = base_layout(x_title=x_title, y_title=FREQUENCY)
    layout["xaxis"].update(type="category", showgrid=False)
    layout["bargap"] = bar_gap(len(values))
    figure.update_layout(**layout)
    return figure


def histogram_chart(histogram: Histogram, *, x_title: str) -> go.Figure:
    """Adjacent bins with a hairline gap; the hover shows each bin's range and frequency.

    ``x_title`` is the column name; the vertical axis is ``Frequency``.
    """
    edges = histogram.edges
    lefts, rights = edges[:-1], edges[1:]
    figure = go.Figure(
        go.Bar(
            x=[(left + right) / 2 for left, right in zip(lefts, rights, strict=True)],
            y=list(histogram.counts),
            width=[right - left for left, right in zip(lefts, rights, strict=True)],
            marker={"color": SERIES_COLOR},
            customdata=[
                [number_text(left), number_text(right), f"{count:,}"]
                for left, right, count in zip(lefts, rights, histogram.counts, strict=True)
            ],
            hovertemplate="%{customdata[0]} to %{customdata[1]}<br>Frequency: %{customdata[2]}"
            "<extra></extra>",
        )
    )
    layout = base_layout(x_title=x_title, y_title=FREQUENCY)
    layout["xaxis"].update(showgrid=False)
    layout["bargap"] = 0.04
    figure.update_layout(**layout)
    return figure


def period_chart(periods: Sequence[PeriodCount], *, granularity: str) -> go.Figure:
    """Counts per calendar period; empty periods appear as gaps at zero."""
    figure = go.Figure(
        go.Bar(
            x=[period.label for period in periods],
            y=[period.count for period in periods],
            marker={"color": SERIES_COLOR},
            customdata=[f"{period.count:,}" for period in periods],
            hovertemplate="%{x}<br>Record Count: %{customdata}<extra></extra>",
        )
    )
    layout = base_layout(x_title=time_unit_title(granularity), y_title=RECORD_COUNT)
    layout["xaxis"].update(type="category", showgrid=False)
    layout["bargap"] = bar_gap(len(periods))
    figure.update_layout(**layout)
    return figure


def paired_bar_chart(
    labels: Sequence[object],
    first: Sequence[int | None],
    second: Sequence[int | None],
    *,
    names: tuple[str, str],
    value_title: str,
    absent_text: tuple[str, str],
    details: tuple[Sequence[str], Sequence[str]] | None = None,
    suffixes: Sequence[str] | None = None,
) -> go.Figure:
    """Horizontal bars of two series per label, in palette slots 1 and 2, with a legend.

    ``None`` means the label does not exist in that series: no bar is drawn and
    ``absent_text`` is written instead, so an absent value never looks like zero. A real
    zero is labelled "0", since a zero-length bar is invisible. Labels are escaped and
    shortened; bars are positioned by rank, so equal shortened labels never merge.
    ``details`` adds plain text after each exact value in the hover (per series).
    ``suffixes`` follow each label in full (only the label itself is shortened), so a
    status such as " · not in Cleaned" is never cut off.
    """
    positions = list(range(len(labels)))
    ends = list(suffixes) if suffixes is not None else [""] * len(labels)
    full = [f"{label}{end}" for label, end in zip(labels, ends, strict=True)]
    extras = details or ([""] * len(labels), [""] * len(labels))
    figure = go.Figure()
    for name, values, color, absent, extra in zip(
        names, (first, second), CHART_PALETTE[:2], absent_text, extras, strict=True
    ):
        figure.add_trace(
            go.Bar(
                name=escape_label(name),
                x=[0 if value is None else value for value in values],
                y=positions,
                orientation="h",
                marker={"color": color},
                text=[absent if value is None else ("0" if value == 0 else "") for value in values],
                textposition="outside",
                textfont={"color": CORE_COLORS["text_muted"], "size": 12},
                cliponaxis=False,
                customdata=[
                    [
                        escape_label(label),
                        absent if value is None else f"{value:,}",
                        "" if value is None else escape_label(detail),
                    ]
                    for label, value, detail in zip(full, values, extra, strict=True)
                ],
                hovertemplate=f"%{{customdata[0]}}<br>{escape_label(name)}: %{{customdata[1]}}"
                "%{customdata[2]}<extra></extra>",
            )
        )
    layout = base_layout(
        x_title=value_title, y_title="Column", height=72 + 44 * max(1, len(labels))
    )
    layout["yaxis"].update(
        tickvals=positions,
        ticktext=[
            escape_label(shorten(label)) + escape_label(end)
            for label, end in zip(labels, ends, strict=True)
        ],
        autorange="reversed",
        showgrid=False,
    )
    layout["xaxis"].update(rangemode="tozero")
    layout.update(
        showlegend=True,
        barmode="group",
        bargap=0.3,
        bargroupgap=0.1,
        legend={
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.0,
            "x": 0,
            "font": {"color": CORE_COLORS["text_primary"], "size": 12},
        },
        margin={"l": 8, "r": 120, "t": 32, "b": 8},  # room for "not in Cleaned"
    )
    figure.update_layout(**layout)
    return figure


def bar_gap(bar_count: int) -> float:
    """Gap fraction that keeps column bars near ``MAX_BAR_PX`` on a typical desktop plot.

    Plotly sizes bars relative to their slot, so the gap grows when there are few bars.
    Narrow screens get thinner bars; many bars keep at least a visible gap.
    """
    if bar_count <= 0:
        return 0.2
    slot = TYPICAL_PLOT_WIDTH_PX / bar_count
    return round(min(0.85, max(0.2, 1 - MAX_BAR_PX / slot)), 3)


def show(figure: go.Figure, *, alt: str, key: str | None = None) -> None:
    """Render a chart with the shared theme (Streamlit's own chart theme is disabled)."""
    st.plotly_chart(figure, theme=None, config=CHART_CONFIG, alt=alt, key=key)


def number_text(value: float) -> str:
    """A bin edge or range bound with up to four decimals, for hover text and tables."""
    return f"{value:,.4f}".rstrip("0").rstrip(".")
